# -*- coding: utf-8 -*-
"""PSE 发布事务与并发控制（M1-04 & M1-09）。

在单事务内按 scope 加 PostgreSQL advisory lock：
1. 核查完整性（B03）：有编排、有效池、每股有终态且无错误、非全部跳过。允许成功零命中。
2. 核查发起序号（B04）：若同日或更新日期已有更高 run.id 的已发布批次，将本批标 superseded。
3. 锁内选择基准、聚合并写入 pse_scan_candidates。
4. 追加 pse_scan_publications，更新 pse_daily_heads。
5. 将前一个当日已发布批次标为 superseded。
6. 若 sync_tasks=True 且 pse_review_tasks 存在，在同一事务内执行 M1-07 对账计划。
7. 事务提交后才调用 on_published 回调。
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Callable, Sequence

from psycopg2.extras import Json

from backend.app.core import db
from backend.app.core.timeutil import isoformat_beijing
from backend.app.pse.aggregation import (
    aggregate_candidates,
    classify_cross_day_candidates,
    plan_same_day_reconciliation,
    select_previous_trading_day,
)
from backend.app.pse.common import (
    DEFAULT_OWNER,
    InvalidInputError,
    NotFoundError,
    StaleRunError,
    make_id_str,
    scope_lock_key,
)

from backend.app.pse.runs import validate_formal_date, validate_formal_params
from backend.app.pse.followups import dispatch_due_followups

logger = logging.getLogger("PsePublisher")


def _check_run_integrity(cur, run_row: dict[str, Any]) -> dict[str, int]:
    """按 B03 检查正式批次完整性。"""
    run_id = int(run_row["id"])
    cur.execute("SELECT COUNT(*) AS c FROM pse_scan_pattern_snapshots WHERE run_id = %s;", (run_id,))
    n_patterns = int(cur.fetchone()["c"])
    if n_patterns <= 0:
        raise InvalidInputError("完整性校验失败：无启用编排快照")

    cur.execute(
        """
        SELECT outcome, COUNT(*) AS c
        FROM pse_scan_members
        WHERE run_id = %s
        GROUP BY outcome;
        """,
        (run_id,),
    )
    by_outcome = {str(r["outcome"]): int(r["c"]) for r in cur.fetchall()}
    n_ok = by_outcome.get("ok", 0)
    n_skipped = by_outcome.get("skipped", 0)
    n_error = by_outcome.get("error", 0)
    n_pending = by_outcome.get("pending", 0)
    n_pool = n_ok + n_skipped + n_error + n_pending

    if n_pool <= 0:
        raise InvalidInputError("完整性校验失败：股票池为空")
    if n_pending > 0:
        raise InvalidInputError(f"完整性校验失败：仍有 {n_pending} 只股票未完成")
    if n_error > 0:
        raise InvalidInputError(f"完整性校验失败：存在 {n_error} 只股票扫描错误")
    if n_ok <= 0:
        raise InvalidInputError("完整性校验失败：全部股票被跳过，无可发布结果")

    return {"pool": n_pool, "ok": n_ok, "skipped": n_skipped, "errors": n_error}


def _load_candidates_for_run(cur, run_id: int) -> dict[str, dict[str, Any]]:
    cur.execute(
        """
        SELECT c.id, c.code, c.flags
        FROM pse_scan_candidates c
        WHERE c.run_id = %s;
        """,
        (int(run_id),),
    )
    out: dict[str, dict[str, Any]] = {}
    for r in cur.fetchall():
        flags = r.get("flags") or {}
        out[str(r["code"]).strip().lower()] = {
            "id": int(r["id"]),
            "pattern_keys": list(flags.get("pattern_keys") or []),
        }
    return out


def _apply_task_reconciliation(
    cur,
    *,
    owner: str,
    target_date: date,
    saved_candidates: Sequence[dict[str, Any]],
) -> dict[str, int]:
    """在同一事务内将 M1-07 对账计划落库到 pse_review_tasks。"""
    cur.execute("SELECT to_regclass('public.pse_review_tasks') AS reg;")
    reg = cur.fetchone()
    if not reg or not reg.get("reg"):
        return {"add": 0, "rebind": 0, "withdraw": 0, "restore": 0, "keep": 0}

    cur.execute(
        """
        SELECT id, code, candidate_id, evidence_id, sources, state, position, version
        FROM pse_review_tasks
        WHERE owner = %s AND target_date = %s
        ORDER BY id ASC
        FOR UPDATE;
        """,
        (owner, target_date),
    )
    existing_tasks = [dict(r) for r in cur.fetchall()]
    plan = plan_same_day_reconciliation(saved_candidates, existing_tasks)

    for item in plan["add"]:
        cur.execute(
            """
            INSERT INTO pse_review_tasks (
                owner, target_date, code, candidate_id, evidence_id, sources, state, position
            )
            VALUES (%s, %s, %s, %s, %s, %s, 'pending', %s)
            ON CONFLICT (owner, target_date, code) DO NOTHING;
            """,
            (
                owner,
                target_date,
                item["code"],
                item["candidate_id"],
                item["evidence_id"],
                item["sources"],
                item["position"],
            ),
        )

    for item in plan["rebind"]:
        cur.execute(
            """
            UPDATE pse_review_tasks
            SET candidate_id = %s,
                evidence_id = %s,
                sources = %s,
                position = %s,
                updated_at = now(),
                version = version + 1
            WHERE id = %s;
            """,
            (
                item["candidate_id"],
                item["evidence_id"],
                item["sources"],
                item["position"],
                int(item["task_id"]),
            ),
        )

    for item in plan["restore"]:
        cur.execute(
            """
            UPDATE pse_review_tasks
            SET candidate_id = %s,
                evidence_id = %s,
                sources = %s,
                state = 'pending',
                position = %s,
                updated_at = now(),
                version = version + 1
            WHERE id = %s;
            """,
            (
                item["candidate_id"],
                item["evidence_id"],
                item["sources"],
                item["position"],
                int(item["task_id"]),
            ),
        )

    for item in plan["withdraw"]:
        cur.execute(
            """
            UPDATE pse_review_tasks
            SET state = 'withdrawn',
                updated_at = now(),
                version = version + 1
            WHERE id = %s;
            """,
            (int(item["task_id"]),),
        )

    return {k: len(v) for k, v in plan.items()}


def publish_scan_run(
    run_id: int,
    *,
    evidence_ids_by_code: dict[str, int] | None = None,
    trading_calendar: Sequence[date | str] | None = None,
    owner: str = DEFAULT_OWNER,
    sync_tasks: bool = True,
    inject_fault: Callable[[str], None] | None = None,
    on_published: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """执行正式扫描发布事务。

    inject_fault 仅用于测试故障注入（如 'after_candidates' / 'after_publication' / 'before_commit'）。
    on_published 仅在事务成功提交后调用。
    """
    conn = db.acquire(dict_cursor=True)
    result: dict[str, Any] = {}
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM pse_scan_runs WHERE id = %s FOR UPDATE;", (int(run_id),))
            run_row = cur.fetchone()
            if run_row is None:
                raise NotFoundError(f"扫描批次不存在: {run_id}")
            run_dict = dict(run_row)

            if run_dict["purpose"] != "formal":
                raise InvalidInputError("仅 formal 批次允许正式发布")
            if run_dict["period"] != "daily":
                raise InvalidInputError("正式发布仅支持 daily 周期")
            if run_dict["status"] != "ready":
                raise InvalidInputError(f"仅 ready 状态批次可发布，当前状态: {run_dict['status']}")

            scope = str(run_dict["scope"])
            trade_date: date = run_dict["trade_date"]

            # 按 scope 串行化发布事务
            cur.execute("SELECT pg_advisory_xact_lock(%s);", (scope_lock_key(scope),))

            validate_formal_params(scope, run_dict["period"], run_dict["window_bars"],
                                   run_dict["end_within"], (run_dict["config"] or {}).get("codes"))
            validate_formal_date(cur, trade_date)
            # 校验完整性
            integrity_counts = _check_run_integrity(cur, run_dict)

            # 检查同日当前头指针及发起序号
            cur.execute(
                "SELECT run_id FROM pse_daily_heads WHERE scope = %s AND trade_date = %s FOR UPDATE;",
                (scope, trade_date),
            )
            head_row = cur.fetchone()
            previous_id = int(head_row["run_id"]) if head_row else None

            if previous_id is not None and previous_id > int(run_id):
                # 晚到旧任务：标为 superseded 并提交，不覆盖当前头指针
                cur.execute(
                    """
                    UPDATE pse_scan_runs
                    SET status = 'superseded',
                        error = %s,
                        finished_at = COALESCE(finished_at, now()),
                        updated_at = now(),
                        version = version + 1
                    WHERE id = %s;
                    """,
                    (f"晚于已发布批次 {previous_id}", int(run_id)),
                )
                conn.commit()
                raise StaleRunError(
                    f"批次 {run_id} 晚于已发布批次 {previous_id}，已标为 superseded",
                    current={"run_id": make_id_str(previous_id), "status": "published"},
                )

            # 读取本批次原始命中（含 pattern_key）
            cur.execute(
                """
                SELECT m.id, m.code, m.start_date, m.end_date, m.eligible, m.score,
                       s.pattern_key
                FROM pse_scan_matches m
                JOIN pse_scan_pattern_snapshots s ON s.id = m.pattern_snapshot_id
                WHERE m.run_id = %s;
                """,
                (int(run_id),),
            )
            raw_matches = [dict(r) for r in cur.fetchall()]
            total_raw_matches = len(raw_matches)

            # M1-05：候选聚合与稳定排名
            agg_candidates = aggregate_candidates(raw_matches)

            # M1-06：锁内读取基准并分类
            cur.execute(
                """
                SELECT trade_date, run_id
                FROM pse_daily_heads
                WHERE scope = %s AND trade_date < %s
                ORDER BY trade_date DESC;
                """,
                (scope, trade_date),
            )
            prior_heads = {r["trade_date"]: int(r["run_id"]) for r in cur.fetchall()}
            has_any_prior = len(prior_heads) > 0

            prev_trade_date: date | None = None
            prev_run_id: int | None = None
            cal_err: str | None = None
            prev_cands_by_code: dict[str, dict[str, Any]] = {}
            earlier_codes: set[str] = set()

            if has_any_prior:
                prev_trade_date, cal_err = select_previous_trading_day(trading_calendar, trade_date)
                if cal_err is None and prev_trade_date is not None:
                    prev_run_id = prior_heads.get(prev_trade_date)
                    if prev_run_id is not None:
                        prev_cands_by_code = _load_candidates_for_run(cur, prev_run_id)
                        earlier_run_ids = [
                            rid for td, rid in prior_heads.items() if td < prev_trade_date
                        ]
                        if earlier_run_ids:
                            cur.execute(
                                """
                                SELECT DISTINCT code
                                FROM pse_scan_candidates
                                WHERE run_id = ANY(%s);
                                """,
                                (earlier_run_ids,),
                            )
                            earlier_codes = {str(r["code"]).strip().lower() for r in cur.fetchall()}

            classified = classify_cross_day_candidates(
                agg_candidates,
                has_any_prior_history=has_any_prior,
                prev_trade_date=prev_trade_date,
                prev_run_id=prev_run_id,
                prev_candidates_by_code=prev_cands_by_code,
                earlier_codes=earlier_codes,
                calendar_error=cal_err,
            )

            # 写入 pse_scan_candidates
            ev_map = {str(k).strip().lower(): int(v) for k, v in (evidence_ids_by_code or {}).items()}
            saved_candidates: list[dict[str, Any]] = []
            for cand in classified["candidates"]:
                code = str(cand["code"]).strip().lower()
                ev_id = ev_map.get(code)
                if ev_id is None:
                    raise InvalidInputError(f"候选股 {code} 缺少行情证据引用 evidence_id")
                cur.execute(
                    """
                    INSERT INTO pse_scan_candidates (
                        run_id, code, best_match_id, evidence_id,
                        score, status, rank_all, rank_new, flags
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id, run_id, code, best_match_id, evidence_id,
                              score, status, rank_all, rank_new, flags;
                    """,
                    (
                        int(run_id),
                        code,
                        int(cand["best_match_id"]),
                        ev_id,
                        cand["score"],
                        cand["status"],
                        int(cand["rank_all"]),
                        cand["rank_new"],
                        Json(cand["flags"]),
                    ),
                )
                saved_candidates.append(dict(cur.fetchone()))

            if inject_fault:
                inject_fault("after_candidates")

            # 追加发布日志
            cur.execute(
                """
                INSERT INTO pse_scan_publications (scope, trade_date, run_id, previous_id)
                VALUES (%s, %s, %s, %s)
                RETURNING published_at;
                """,
                (scope, trade_date, int(run_id), previous_id),
            )
            published_at = cur.fetchone()["published_at"]

            # 更新当日头指针
            cur.execute(
                """
                INSERT INTO pse_daily_heads (scope, trade_date, run_id)
                VALUES (%s, %s, %s)
                ON CONFLICT (scope, trade_date) DO UPDATE SET
                    run_id = EXCLUDED.run_id,
                    updated_at = now(),
                    version = pse_daily_heads.version + 1;
                """,
                (scope, trade_date, int(run_id)),
            )

            # 旧的当日已发布批次标为 superseded
            if previous_id is not None:
                cur.execute(
                    """
                    UPDATE pse_scan_runs
                    SET status = 'superseded',
                        updated_at = now(),
                        version = version + 1
                    WHERE id = %s AND status = 'published';
                    """,
                    (previous_id,),
                )

            if inject_fault:
                inject_fault("after_publication")

            # 同步每日复盘任务（M1-09）与到期复看派发（M2-06）
            task_summary = {"add": 0, "rebind": 0, "withdraw": 0, "restore": 0, "keep": 0}
            followup_summary: dict[str, Any] = {
                "target_date": trade_date.isoformat(),
                "emitted": 0,
                "merged": 0,
                "skipped_processed": 0,
                "deferred": [],
            }
            if sync_tasks:
                task_summary = _apply_task_reconciliation(
                    cur,
                    owner=owner,
                    target_date=trade_date,
                    saved_candidates=saved_candidates,
                )
                cur.execute(
                    """
                    SELECT to_regclass('public.pse_review_tasks') AS tasks_reg,
                           to_regclass('public.pse_review_followups') AS followups_reg;
                    """
                )
                regs = cur.fetchone()
                if regs and regs.get("tasks_reg") and regs.get("followups_reg"):
                    followup_summary = dispatch_due_followups(
                        trade_date,
                        owner=owner,
                        conn=conn,
                    )

            counts = dict(run_dict.get("counts") or {})
            counts.update(integrity_counts)
            counts["matches"] = total_raw_matches
            counts["candidates"] = len(saved_candidates)

            cur.execute(
                """
                UPDATE pse_scan_runs
                SET status = 'published',
                    baseline_id = %s,
                    counts = %s,
                    error = NULL,
                    finished_at = COALESCE(finished_at, now()),
                    updated_at = now(),
                    version = version + 1
                WHERE id = %s;
                """,
                (classified["baseline_id"], Json(counts), int(run_id)),
            )

            if inject_fault:
                inject_fault("before_commit")

            result = {
                "run_id": make_id_str(run_id),
                "scope": scope,
                "trade_date": trade_date.isoformat(),
                "status": "published",
                "previous_id": make_id_str(previous_id),
                "baseline_id": make_id_str(classified["baseline_id"]),
                "baseline_mode": classified["baseline_mode"],
                "gap_reason": classified["gap_reason"],
                "published_at": isoformat_beijing(published_at),
                "counts": counts,
                "exited_codes": classified["exited_codes"],
                "tasks": task_summary,
                "followups": followup_summary,
            }

        conn.commit()
    except StaleRunError:
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        db.release(conn)

    if on_published is not None:
        try:
            on_published(result)
        except Exception as ex:
            logger.warning("发布后回调失败（不影响已提交发布）: %s", ex)

    return result
