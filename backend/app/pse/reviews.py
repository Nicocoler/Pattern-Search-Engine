# -*- coding: utf-8 -*-
"""PSE M2 每日复盘任务查询、偏好与事务动作服务（M2-02 / M2-03 / M2-04 / M2-05）。"""

from __future__ import annotations

from datetime import date
from typing import Any

from psycopg2.extras import Json

from backend.app.core import db
from backend.app.core.timeutil import isoformat_beijing
from backend.app.pse.common import (
    DEFAULT_OWNER,
    IdempotencyConflictError,
    InvalidInputError,
    NotFoundError,
    TargetMismatchError,
    VersionConflictError,
    canonical_sha256,
    make_id_str,
    parse_date_strict,
)
from backend.app.pse.followups import _format_followup_row, advance_trading_sessions
from backend.app.pse.review_constants import (
    VALID_ACTIONS,
    VALID_CLIENTS,
    VALID_FOLLOWUP_KINDS,
    VALID_GRADES,
)


def _format_task_item(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "task_id": make_id_str(row["id"]),
        "target_date": isoformat_beijing(row["target_date"]),
        "code": row["code"],
        "name": row.get("name") or "",
        "version": int(row.get("version") or 1),
        "candidate_id": make_id_str(row.get("candidate_id")),
        "evidence_id": make_id_str(row["evidence_id"]),
        "sources": list(row.get("sources") or []),
        "state": row["state"],
        "grade": row.get("grade"),
        "note": row.get("note") or "",
        "position": int(row.get("position") or 0),
        "processed_at": isoformat_beijing(row.get("processed_at")),
        "score": float(row["score"]) if row.get("score") is not None else None,
        "rank_all": int(row["rank_all"]) if row.get("rank_all") is not None else None,
        "rank_new": int(row["rank_new"]) if row.get("rank_new") is not None else None,
        "candidate_status": row.get("candidate_status"),
        "best_pattern_key": row.get("best_pattern_key"),
        "best_pattern_name": row.get("best_pattern_name"),
        "match_start_date": isoformat_beijing(row.get("match_start_date")),
        "match_end_date": isoformat_beijing(row.get("match_end_date")),
        "pattern_keys": list((row.get("candidate_flags") or {}).get("pattern_keys") or [])
        if row.get("candidate_flags")
        else ([row["best_pattern_key"]] if row.get("best_pattern_key") else []),
    }


def _compute_counts(cur, owner: str, target_date: date | None) -> dict[str, int]:
    if target_date is not None:
        cur.execute(
            """
            SELECT t.state, s.grade, COUNT(*) AS c
            FROM pse_review_tasks t
            LEFT JOIN pse_review_samples s ON s.task_id = t.id AND s.state = 'active'
            WHERE t.owner = %s AND t.target_date = %s AND t.state <> 'withdrawn'
            GROUP BY t.state, s.grade;
            """,
            (owner, target_date),
        )
    else:
        cur.execute(
            """
            SELECT t.state, s.grade, COUNT(*) AS c
            FROM pse_review_tasks t
            LEFT JOIN pse_review_samples s ON s.task_id = t.id AND s.state = 'active'
            WHERE t.owner = %s AND t.state <> 'withdrawn'
            GROUP BY t.state, s.grade;
            """,
            (owner,),
        )
    counts = {
        "total": 0,
        "pending": 0,
        "skipped": 0,
        "rated": 0,
        "perfect": 0,
        "good": 0,
        "near": 0,
        "reject": 0,
    }
    for r in cur.fetchall():
        c = int(r["c"])
        counts["total"] += c
        st = str(r["state"])
        if st in ("pending", "skipped", "rated"):
            counts[st] += c
        if st == "rated" and r.get("grade") in VALID_GRADES:
            counts[str(r["grade"])] += c
    return counts


def _latest_published_date(cur) -> date | None:
    cur.execute("SELECT MAX(trade_date) AS d FROM pse_daily_heads;")
    row = cur.fetchone()
    return row["d"] if row and row.get("d") else None


def get_preferences(owner: str = DEFAULT_OWNER, *, conn=None) -> dict[str, Any]:
    owns_conn = conn is None
    if owns_conn:
        conn = db.acquire(dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO pse_review_preferences (owner)
                VALUES (%s)
                ON CONFLICT (owner) DO NOTHING;
                """,
                (owner,),
            )
            cur.execute(
                "SELECT * FROM pse_review_preferences WHERE owner = %s;",
                (owner,),
            )
            row = dict(cur.fetchone())
        if owns_conn:
            conn.commit()
        return {
            "auto_near": bool(row["auto_near"]),
            "blind": bool(row["blind"]),
            "layout": row.get("layout") or {},
            "version": int(row["version"]),
        }
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            db.release(conn)


def update_preferences(
    *,
    op_id: str,
    expected_version: int,
    auto_near: bool | None = None,
    blind: bool | None = None,
    layout: dict[str, Any] | None = None,
    owner: str = DEFAULT_OWNER,
) -> dict[str, Any]:
    req_hash = canonical_sha256({
        "kind": "patch_preferences",
        "expected_version": int(expected_version),
        "auto_near": auto_near,
        "blind": blind,
        "layout": layout,
    })
    conn = db.acquire(dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT request_hash, response FROM pse_review_operations WHERE owner = %s AND op_id = %s;",
                (owner, str(op_id)),
            )
            op_row = cur.fetchone()
            if op_row is not None:
                if str(op_row["request_hash"]) != req_hash:
                    raise IdempotencyConflictError("相同 op_id 但偏好请求内容不一致")
                conn.commit()
                return dict(op_row["response"])

            cur.execute(
                "INSERT INTO pse_review_preferences (owner) VALUES (%s) ON CONFLICT (owner) DO NOTHING;",
                (owner,),
            )
            cur.execute(
                "SELECT * FROM pse_review_preferences WHERE owner = %s FOR UPDATE;",
                (owner,),
            )
            pref = dict(cur.fetchone())
            if int(pref["version"]) != int(expected_version):
                raise VersionConflictError(
                    "偏好版本已变化",
                    current={
                        "auto_near": bool(pref["auto_near"]),
                        "blind": bool(pref["blind"]),
                        "layout": pref.get("layout") or {},
                        "version": int(pref["version"]),
                    },
                )
            new_auto = bool(auto_near) if auto_near is not None else bool(pref["auto_near"])
            new_blind = bool(blind) if blind is not None else bool(pref["blind"])
            new_layout = dict(layout) if layout is not None else dict(pref.get("layout") or {})
            cur.execute(
                """
                UPDATE pse_review_preferences
                SET auto_near = %s,
                    blind = %s,
                    layout = %s,
                    updated_at = now(),
                    version = version + 1
                WHERE owner = %s
                RETURNING *;
                """,
                (new_auto, new_blind, Json(new_layout), owner),
            )
            updated = dict(cur.fetchone())
            resp = {
                "auto_near": bool(updated["auto_near"]),
                "blind": bool(updated["blind"]),
                "layout": updated.get("layout") or {},
                "version": int(updated["version"]),
            }
            cur.execute(
                """
                INSERT INTO pse_review_operations (owner, op_id, request_hash, response)
                VALUES (%s, %s, %s, %s);
                """,
                (owner, str(op_id), req_hash, Json(resp)),
            )
        conn.commit()
        return resp
    except Exception:
        conn.rollback()
        raise
    finally:
        db.release(conn)


def list_reviews(
    *,
    target_date: date | str | None = None,
    state: str | None = None,
    source: str | None = None,
    pattern_key: str | None = None,
    group: str = "today",
    pending_first: bool = False,
    limit: int = 50,
    offset: int = 0,
    owner: str = DEFAULT_OWNER,
) -> dict[str, Any]:
    if limit < 1 or limit > 200:
        raise InvalidInputError("limit 范围必须为 1～200")
    if offset < 0:
        raise InvalidInputError("offset 必须 >= 0")
    group_n = str(group).strip().lower()
    if group_n not in ("today", "backlog", "all"):
        raise InvalidInputError(f"无效 group 参数: {group}")

    conn = db.acquire(dict_cursor=True)
    try:
        with conn.cursor() as cur:
            latest_pub = _latest_published_date(cur)
            if target_date is not None:
                td = parse_date_strict(target_date)
            else:
                if latest_pub is not None:
                    td = latest_pub
                else:
                    cur.execute("SELECT MAX(target_date) AS d FROM pse_review_tasks WHERE owner = %s;", (owner,))
                    r = cur.fetchone()
                    td = r["d"] if r and r.get("d") else None

            conds = ["t.owner = %s", "t.state <> 'withdrawn'"]
            params: list[Any] = [owner]

            if group_n == "today":
                if td is None:
                    return {
                        "trade_date": None,
                        "resume_task_id": None,
                        "stale": False,
                        "counts": _compute_counts(cur, owner, None),
                        "items": [],
                        "total": 0,
                        "processed_total": 0,
                        "followup_total": 0,
                        "pattern_groups": [],
                        "limit": int(limit),
                        "offset": int(offset),
                    }
                conds.append("t.target_date = %s")
                params.append(td)
            elif group_n == "backlog":
                if td is not None:
                    conds.append("t.target_date < %s")
                    params.append(td)
                conds.append("t.state = 'pending'")

            if state == "done":
                conds.append("t.state IN ('rated','skipped')")
            elif state is not None:
                conds.append("t.state = %s")
                params.append(str(state).strip().lower())
            if source == "new":
                conds.append("t.sources && ARRAY['initial','first','returning','gap']")
            elif source is not None:
                conds.append("%s = ANY(t.sources)")
                params.append(str(source).strip().lower())

            # 计算未按 pattern_key 过滤前的规则分组统计（供左侧分类筛选）
            base_where_sql = " AND ".join(conds)
            cur.execute(
                f"""
                SELECT bs.pattern_key, bs.name AS pattern_name, COUNT(*) AS cnt
                FROM pse_review_tasks t
                LEFT JOIN pse_scan_candidates c ON c.id = t.candidate_id
                LEFT JOIN pse_scan_matches bm ON bm.id = c.best_match_id
                LEFT JOIN pse_scan_pattern_snapshots bs ON bs.id = bm.pattern_snapshot_id
                WHERE {base_where_sql} AND bs.pattern_key IS NOT NULL
                GROUP BY bs.pattern_key, bs.name
                ORDER BY cnt DESC, bs.pattern_key ASC;
                """,
                tuple(params),
            )
            pattern_groups = [
                {
                    "pattern_key": str(pg["pattern_key"]),
                    "pattern_name": str(pg["pattern_name"]),
                    "count": int(pg["cnt"]),
                }
                for pg in cur.fetchall()
            ]

            if pattern_key is not None and str(pattern_key).strip():
                pk = str(pattern_key).strip()
                conds.append("bs.pattern_key = %s")
                params.append(pk)

            where_sql = " AND ".join(conds)
            priority = "CASE WHEN 'followup' = ANY(t.sources) THEN 0 ELSE 1 END, t.target_date DESC, t.position, t.id"
            order = ("(t.state = 'pending') DESC, " if pending_first else "") + priority
            cur.execute(
                f"""
                SELECT COUNT(*) AS total,
                       COUNT(*) FILTER (WHERE t.state IN ('rated','skipped')) AS processed_total,
                       COUNT(*) FILTER (WHERE 'followup' = ANY(t.sources)) AS followup_total,
                       (array_agg(t.id ORDER BY {priority}) FILTER (WHERE t.state = 'pending'))[1] AS resume_id
                FROM pse_review_tasks t
                LEFT JOIN pse_scan_candidates c ON c.id = t.candidate_id
                LEFT JOIN pse_scan_matches bm ON bm.id = c.best_match_id
                LEFT JOIN pse_scan_pattern_snapshots bs ON bs.id = bm.pattern_snapshot_id
                WHERE {where_sql};
                """,
                tuple(params),
            )
            summary = cur.fetchone()
            total = int(summary["total"])

            cur.execute(
                f"""
                SELECT t.*,
                       s.grade,
                       s.note,
                       c.score,
                       c.rank_all,
                       c.rank_new,
                       c.status AS candidate_status,
                       c.flags AS candidate_flags,
                       bs.pattern_key AS best_pattern_key,
                       bs.name AS best_pattern_name,
                       bm.start_date AS match_start_date,
                       bm.end_date AS match_end_date,
                       COALESCE(st.name, '') AS name
                FROM pse_review_tasks t
                LEFT JOIN pse_review_samples s ON s.task_id = t.id AND s.state = 'active'
                LEFT JOIN pse_scan_candidates c ON c.id = t.candidate_id
                LEFT JOIN pse_scan_matches bm ON bm.id = c.best_match_id
                LEFT JOIN pse_scan_pattern_snapshots bs ON bs.id = bm.pattern_snapshot_id
                LEFT JOIN stocks st ON st.code = t.code
                WHERE {where_sql}
                ORDER BY {order}
                LIMIT %s OFFSET %s;
                """,
                tuple(params) + (int(limit), int(offset)),
            )
            rows = cur.fetchall()

            counts = _compute_counts(cur, owner, td if group_n == "today" else None)
            stale = bool(latest_pub is not None and td is not None and td < latest_pub)

        return {
            "trade_date": td.isoformat() if td else None,
            "resume_task_id": make_id_str(summary["resume_id"]),
            "processed_total": int(summary["processed_total"]),
            "followup_total": int(summary["followup_total"]),
            "stale": stale,
            "counts": counts,
            "pattern_groups": pattern_groups,
            "items": [_format_task_item(dict(r)) for r in rows],
            "total": total,
            "limit": int(limit),
            "offset": int(offset),
        }
    finally:
        db.release(conn)


def get_review_detail(task_id: int, *, owner: str = DEFAULT_OWNER) -> dict[str, Any]:
    with db.db_cursor(dict_cursor=True) as (_conn, cur):
        cur.execute(
            """
            SELECT t.*,
                   s.id AS sample_id,
                   s.grade,
                   s.note,
                   s.state AS sample_state,
                   s.view_state,
                   c.score,
                   c.rank_all,
                   c.rank_new,
                   c.status AS candidate_status,
                   c.flags AS candidate_flags,
                   bs.pattern_key AS best_pattern_key,
                   bs.name AS best_pattern_name,
                   bm.start_date AS match_start_date,
                   bm.end_date AS match_end_date,
                   COALESCE(st.name, '') AS name
            FROM pse_review_tasks t
            LEFT JOIN pse_review_samples s ON s.task_id = t.id
            LEFT JOIN pse_scan_candidates c ON c.id = t.candidate_id
            LEFT JOIN pse_scan_matches bm ON bm.id = c.best_match_id
            LEFT JOIN pse_scan_pattern_snapshots bs ON bs.id = bm.pattern_snapshot_id
            LEFT JOIN stocks st ON st.code = t.code
            WHERE t.id = %s AND t.owner = %s;
            """,
            (int(task_id), owner),
        )
        row = cur.fetchone()
        if row is None:
            raise NotFoundError(f"复盘任务不存在: {task_id}")
        r = dict(row)

        cur.execute(
            """
            SELECT * FROM pse_review_followups
            WHERE owner = %s AND (source_task_id = %s OR code = %s) AND state = 'active'
            ORDER BY due_date ASC, id ASC;
            """,
            (owner, int(task_id), r["code"]),
        )
        followups = [_format_followup_row(dict(f)) for f in cur.fetchall()]

        cur.execute(
            """
            SELECT id, action, client, before_data, after_data, undo_of, created_at
            FROM pse_review_revisions
            WHERE task_id = %s
            ORDER BY id DESC
            LIMIT 10;
            """,
            (int(task_id),),
        )
        revisions = [
            {
                "revision_id": make_id_str(rev["id"]),
                "action": rev["action"],
                "client": rev["client"],
                "before_data": rev["before_data"],
                "after_data": rev["after_data"],
                "undo_of": make_id_str(rev.get("undo_of")),
                "created_at": isoformat_beijing(rev["created_at"]),
            }
            for rev in cur.fetchall()
        ]

    task_item = _format_task_item(r)
    sample = None
    if r.get("sample_id") is not None:
        sample = {
            "sample_id": make_id_str(r["sample_id"]),
            "grade": r.get("grade"),
            "note": r.get("note") or "",
            "state": r.get("sample_state"),
            "view_state": r.get("view_state") or {},
        }
    return {
        "task": task_item,
        "sample": sample,
        "followups": followups,
        "revisions": revisions,
    }


def list_review_history(
    task_id: int,
    *,
    limit: int = 50,
    offset: int = 0,
    owner: str = DEFAULT_OWNER,
) -> dict[str, Any]:
    if limit < 1 or limit > 200:
        raise InvalidInputError("limit 范围必须为 1～200")
    if offset < 0:
        raise InvalidInputError("offset 必须 >= 0")
    with db.db_cursor(dict_cursor=True) as (_conn, cur):
        cur.execute("SELECT id FROM pse_review_tasks WHERE id = %s AND owner = %s;", (int(task_id), owner))
        if cur.fetchone() is None:
            raise NotFoundError(f"复盘任务不存在: {task_id}")
        cur.execute("SELECT COUNT(*) AS total FROM pse_review_revisions WHERE task_id = %s;", (int(task_id),))
        total = int(cur.fetchone()["total"])
        cur.execute(
            """
            SELECT id, action, client, before_data, after_data, undo_of, created_at
            FROM pse_review_revisions
            WHERE task_id = %s
            ORDER BY id DESC
            LIMIT %s OFFSET %s;
            """,
            (int(task_id), int(limit), int(offset)),
        )
        items = [
            {
                "revision_id": make_id_str(rev["id"]),
                "action": rev["action"],
                "client": rev["client"],
                "before_data": rev["before_data"],
                "after_data": rev["after_data"],
                "undo_of": make_id_str(rev.get("undo_of")),
                "created_at": isoformat_beijing(rev["created_at"]),
            }
            for rev in cur.fetchall()
        ]
    return {"items": items, "total": total, "limit": int(limit), "offset": int(offset)}


def _find_next_pending_task_id(cur, owner: str, target_date: date, current_task_id: int) -> str | None:
    cur.execute(
        """
        SELECT id FROM pse_review_tasks
        WHERE owner = %s AND target_date = %s AND state = 'pending' AND id <> %s
        ORDER BY CASE WHEN 'followup' = ANY(sources) THEN 0 ELSE 1 END ASC,
                 position ASC, id ASC
        LIMIT 1;
        """,
        (owner, target_date, int(current_task_id)),
    )
    row = cur.fetchone()
    return make_id_str(row["id"]) if row else None


def _load_sample_for_task(cur, task_id: int) -> dict[str, Any] | None:
    cur.execute("SELECT * FROM pse_review_samples WHERE task_id = %s FOR UPDATE;", (int(task_id),))
    row = cur.fetchone()
    return dict(row) if row else None


def _cancel_auto_followups_for_task(cur, owner: str, task_id: int) -> None:
    cur.execute(
        """
        UPDATE pse_review_followups
        SET state = 'cancelled',
            updated_at = now(),
            version = version + 1
        WHERE owner = %s
          AND source_task_id = %s
          AND auto_revision_id IS NOT NULL
          AND state = 'active';
        """,
        (owner, int(task_id)),
    )


def perform_review_action(
    task_id: int,
    *,
    op_id: str,
    expected_version: int,
    target_date: date | str,
    code: str,
    candidate_id: str | int | None,
    evidence_id: str | int,
    client: str,
    action: str,
    grade: str | None = None,
    note: str | None = None,
    view_state: dict[str, Any] | None = None,
    revision_id: str | int | None = None,
    kind: str | None = None,
    offset_sessions: int | None = None,
    due_date: date | str | None = None,
    followup_id: str | int | None = None,
    owner: str = DEFAULT_OWNER,
) -> dict[str, Any]:
    """执行单一任务写操作（单事务：幂等检查 -> 锁任务 -> 校验 -> 更新 -> 修订 -> 存储响应）。"""
    action_n = str(action).strip().lower()
    if action_n not in VALID_ACTIONS:
        raise InvalidInputError(f"无效 action: {action}")
    client_n = str(client).strip().lower()
    if client_n not in VALID_CLIENTS:
        raise InvalidInputError(f"无效 client: {client}")
    td = parse_date_strict(target_date)
    code_n = str(code).strip().lower()
    cand_id_int = int(candidate_id) if candidate_id is not None else None
    ev_id_int = int(evidence_id)

    req_hash = canonical_sha256({
        "task_id": int(task_id),
        "expected_version": int(expected_version),
        "target_date": td.isoformat(),
        "code": code_n,
        "candidate_id": cand_id_int,
        "evidence_id": ev_id_int,
        "client": client_n,
        "action": action_n,
        "grade": grade,
        "note": note,
        "view_state": view_state,
        "revision_id": int(revision_id) if revision_id is not None else None,
        "kind": kind,
        "offset_sessions": int(offset_sessions) if offset_sessions is not None else None,
        "due_date": parse_date_strict(due_date).isoformat() if due_date else None,
        "followup_id": int(followup_id) if followup_id is not None else None,
    })

    conn = db.acquire(dict_cursor=True)
    try:
        with conn.cursor() as cur:
            # 1. 幂等检查
            cur.execute(
                "SELECT request_hash, response FROM pse_review_operations WHERE owner = %s AND op_id = %s;",
                (owner, str(op_id)),
            )
            op_existing = cur.fetchone()
            if op_existing is not None:
                if str(op_existing["request_hash"]) != req_hash:
                    raise IdempotencyConflictError("相同 op_id 但请求内容不一致")
                conn.commit()
                return dict(op_existing["response"])

            # 2. 锁定任务
            cur.execute(
                "SELECT * FROM pse_review_tasks WHERE id = %s AND owner = %s FOR UPDATE;",
                (int(task_id), owner),
            )
            t_row = cur.fetchone()
            if t_row is None:
                raise NotFoundError(f"复盘任务不存在: {task_id}")
            task = dict(t_row)

            # 3. 版本与目标一致性校验（防错股写入与陈旧覆盖）
            cur_sample = _load_sample_for_task(cur, int(task_id))
            cur_task_view = {
                "task_id": make_id_str(task["id"]),
                "target_date": isoformat_beijing(task["target_date"]),
                "code": task["code"],
                "version": int(task["version"]),
                "candidate_id": make_id_str(task.get("candidate_id")),
                "evidence_id": make_id_str(task["evidence_id"]),
                "state": task["state"],
                "grade": cur_sample.get("grade") if cur_sample and cur_sample.get("state") == "active" else None,
            }
            if int(task["version"]) != int(expected_version):
                raise VersionConflictError("任务版本已变化，请刷新核对", current=cur_task_view)

            task_cand_id = int(task["candidate_id"]) if task.get("candidate_id") is not None else None
            if (
                task["code"] != code_n
                or task["target_date"] != td
                or task_cand_id != cand_id_int
                or int(task["evidence_id"]) != ev_id_int
            ):
                raise TargetMismatchError("请求目标证券/日期/候选/证据与当前任务不符", current=cur_task_view)

            before_data = {
                "task_state": task["state"],
                "sample_state": cur_sample["state"] if cur_sample else None,
                "grade": cur_sample.get("grade") if cur_sample else None,
                "note": cur_sample.get("note", "") if cur_sample else "",
            }

            # 先插入操作记录以获取 operation_id（失败随事务回滚）
            cur.execute(
                """
                INSERT INTO pse_review_operations (owner, op_id, request_hash, response)
                VALUES (%s, %s, %s, '{}'::jsonb)
                RETURNING id;
                """,
                (owner, str(op_id), req_hash),
            )
            operation_id = int(cur.fetchone()["id"])

            sample_id: int | None = int(cur_sample["id"]) if cur_sample else None
            new_task_state = task["state"]
            new_processed_at_sql = "processed_at"
            after_data = dict(before_data)
            undo_of_id: int | None = None
            auto_followup_created: dict[str, Any] | None = None
            advance_default = False

            if action_n == "rate":
                grade_n = str(grade or "").strip().lower()
                if grade_n not in VALID_GRADES:
                    raise InvalidInputError(f"无效评价等级: {grade}")
                origin_val = "followup" if ("followup" in list(task.get("sources") or []) and cand_id_int is None) else "daily"
                new_note = note if note is not None else (cur_sample.get("note", "") if cur_sample else "")
                new_view = view_state if view_state is not None else (cur_sample.get("view_state") if cur_sample else {})
                if cur_sample is None:
                    cur.execute(
                        """
                        INSERT INTO pse_review_samples (
                            owner, task_id, candidate_id, evidence_id, code, as_of,
                            origin, grade, note, view_state, state
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'active')
                        RETURNING id;
                        """,
                        (
                            owner,
                            int(task_id),
                            cand_id_int,
                            ev_id_int,
                            code_n,
                            td,
                            origin_val,
                            grade_n,
                            new_note,
                            Json(new_view or {}),
                        ),
                    )
                    sample_id = int(cur.fetchone()["id"])
                else:
                    cur.execute(
                        """
                        UPDATE pse_review_samples
                        SET grade = %s,
                            note = %s,
                            view_state = %s,
                            state = 'active',
                            updated_at = now(),
                            version = version + 1
                        WHERE id = %s;
                        """,
                        (grade_n, new_note, Json(new_view or {}), sample_id),
                    )
                new_task_state = "rated"
                new_processed_at_sql = "now()"
                after_data = {"task_state": "rated", "sample_state": "active", "grade": grade_n, "note": new_note}
                advance_default = True
                # 改评离开 near 时取消未执行的自动复看计划，不动手动计划
                if grade_n != "near":
                    _cancel_auto_followups_for_task(cur, owner, int(task_id))

            elif action_n == "skip":
                new_task_state = "skipped"
                new_processed_at_sql = "now()"
                if cur_sample is not None:
                    cur.execute(
                        """
                        UPDATE pse_review_samples
                        SET grade = NULL, state = 'inactive', updated_at = now(), version = version + 1
                        WHERE id = %s;
                        """,
                        (sample_id,),
                    )
                _cancel_auto_followups_for_task(cur, owner, int(task_id))
                after_data = {"task_state": "skipped", "sample_state": "inactive" if cur_sample else None, "grade": None, "note": before_data["note"]}
                advance_default = True

            elif action_n == "reopen":
                new_task_state = "pending"
                new_processed_at_sql = "NULL"
                if cur_sample is not None:
                    cur.execute(
                        """
                        UPDATE pse_review_samples
                        SET grade = NULL, state = 'inactive', updated_at = now(), version = version + 1
                        WHERE id = %s;
                        """,
                        (sample_id,),
                    )
                _cancel_auto_followups_for_task(cur, owner, int(task_id))
                after_data = {"task_state": "pending", "sample_state": "inactive" if cur_sample else None, "grade": None, "note": before_data["note"]}

            elif action_n == "annotate":
                if note is None:
                    raise InvalidInputError("annotate 需要传入 note")
                if cur_sample is None:
                    origin_val = "followup" if ("followup" in list(task.get("sources") or []) and cand_id_int is None) else "daily"
                    cur.execute(
                        """
                        INSERT INTO pse_review_samples (
                            owner, task_id, candidate_id, evidence_id, code, as_of,
                            origin, grade, note, view_state, state
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, NULL, %s, '{}'::jsonb, 'inactive')
                        RETURNING id;
                        """,
                        (owner, int(task_id), cand_id_int, ev_id_int, code_n, td, origin_val, note),
                    )
                    sample_id = int(cur.fetchone()["id"])
                else:
                    cur.execute(
                        """
                        UPDATE pse_review_samples
                        SET note = %s, updated_at = now(), version = version + 1
                        WHERE id = %s;
                        """,
                        (note, sample_id),
                    )
                after_data = dict(before_data)
                after_data["note"] = note

            elif action_n == "undo":
                if revision_id is None:
                    raise InvalidInputError("undo 需要传入 revision_id")
                target_rev_id = int(revision_id)
                cur.execute(
                    "SELECT id, action, before_data, undo_of FROM pse_review_revisions WHERE task_id = %s ORDER BY id DESC LIMIT 1;",
                    (int(task_id),),
                )
                latest_rev = cur.fetchone()
                if latest_rev is None or int(latest_rev["id"]) != target_rev_id or latest_rev["undo_of"] is not None:
                    raise VersionConflictError("只能撤销当前任务最新的一条有效操作", current=cur_task_view)
                prev = dict(latest_rev["before_data"] or {})
                new_task_state = str(prev.get("task_state") or "pending")
                new_processed_at_sql = "NULL" if new_task_state == "pending" else "now()"
                if cur_sample is not None:
                    prev_s_state = prev.get("sample_state") or "inactive"
                    prev_grade = prev.get("grade")
                    prev_note = prev.get("note", "")
                    cur.execute(
                        """
                        UPDATE pse_review_samples
                        SET state = %s, grade = %s, note = %s, updated_at = now(), version = version + 1
                        WHERE id = %s;
                        """,
                        (prev_s_state, prev_grade, prev_note, sample_id),
                    )
                _cancel_auto_followups_for_task(cur, owner, int(task_id))
                undo_of_id = target_rev_id
                after_data = prev

            elif action_n == "schedule":
                kind_n = str(kind or "once").strip().lower()
                if kind_n not in VALID_FOLLOWUP_KINDS:
                    raise InvalidInputError(f"无效复看类型 kind: {kind}")
                if due_date is not None:
                    target_due = parse_date_strict(due_date)
                elif offset_sessions is not None:
                    if int(offset_sessions) not in (1, 3, 5):
                        raise InvalidInputError("offset_sessions 仅支持 1 / 3 / 5")
                    target_due = advance_trading_sessions(td, int(offset_sessions))
                else:
                    raise InvalidInputError("schedule 需要传 due_date 或 offset_sessions")
                cur.execute(
                    """
                    INSERT INTO pse_review_followups (
                        owner, code, source_task_id, due_date, kind, state
                    )
                    VALUES (%s, %s, %s, %s, %s, 'active')
                    RETURNING *;
                    """,
                    (owner, code_n, int(task_id), target_due, kind_n),
                )
                created_fu = dict(cur.fetchone())
                after_data = dict(before_data)
                after_data["scheduled_followup_id"] = make_id_str(created_fu["id"])
                after_data["scheduled_due_date"] = target_due.isoformat()
                after_data["scheduled_kind"] = kind_n

            elif action_n == "cancel_schedule":
                if followup_id is None:
                    raise InvalidInputError("cancel_schedule 需要传入 followup_id")
                cur.execute(
                    """
                    UPDATE pse_review_followups
                    SET state = 'cancelled', updated_at = now(), version = version + 1
                    WHERE id = %s AND owner = %s AND state = 'active'
                    RETURNING id;
                    """,
                    (int(followup_id), owner),
                )
                if cur.fetchone() is None:
                    raise NotFoundError(f"未找到可取消的复看计划: {followup_id}")
                after_data = dict(before_data)
                after_data["cancelled_followup_id"] = make_id_str(followup_id)

            # 更新任务状态与版本
            cur.execute(
                f"""
                UPDATE pse_review_tasks
                SET state = %s,
                    processed_at = {new_processed_at_sql},
                    updated_at = now(),
                    version = version + 1
                WHERE id = %s
                RETURNING *;
                """,
                (new_task_state, int(task_id)),
            )
            updated_task = dict(cur.fetchone())

            # 追加修订记录
            cur.execute(
                """
                INSERT INTO pse_review_revisions (
                    operation_id, task_id, sample_id, action, client, before_data, after_data, undo_of
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id;
                """,
                (
                    operation_id,
                    int(task_id),
                    sample_id,
                    action_n,
                    client_n,
                    Json(before_data),
                    Json(after_data),
                    undo_of_id,
                ),
            )
            rev_id = int(cur.fetchone()["id"])

            # 自动复看：仅在 auto_near=True 且 grade='near' 时创建
            if action_n == "rate" and str(grade).strip().lower() == "near":
                cur.execute("SELECT auto_near FROM pse_review_preferences WHERE owner = %s;", (owner,))
                p_row = cur.fetchone()
                if p_row and bool(p_row["auto_near"]):
                    due = advance_trading_sessions(td, 1)
                    cur.execute(
                        """
                        INSERT INTO pse_review_followups (
                            owner, code, source_task_id, due_date, kind, state, auto_revision_id
                        )
                        VALUES (%s, %s, %s, %s, 'once', 'active', %s)
                        RETURNING *;
                        """,
                        (owner, code_n, int(task_id), due, rev_id),
                    )
                    auto_followup_created = _format_followup_row(dict(cur.fetchone()))

            next_task_id = _find_next_pending_task_id(cur, owner, td, int(task_id)) if advance_default else None
            counts = _compute_counts(cur, owner, td)

            task_out = {
                "task_id": make_id_str(updated_task["id"]),
                "target_date": isoformat_beijing(updated_task["target_date"]),
                "code": updated_task["code"],
                "version": int(updated_task["version"]),
                "candidate_id": make_id_str(updated_task.get("candidate_id")),
                "evidence_id": make_id_str(updated_task["evidence_id"]),
                "sources": list(updated_task.get("sources") or []),
                "state": updated_task["state"],
                "grade": after_data.get("grade") if updated_task["state"] == "rated" else None,
                "note": after_data.get("note", ""),
                "position": int(updated_task.get("position") or 0),
                "processed_at": isoformat_beijing(updated_task.get("processed_at")),
            }
            resp = {
                "task": task_out,
                "sample_id": make_id_str(sample_id),
                "revision_id": make_id_str(rev_id),
                "next_task_id": next_task_id,
                "counts": counts,
            }
            if auto_followup_created is not None:
                resp["auto_followup"] = auto_followup_created

            cur.execute(
                "UPDATE pse_review_operations SET response = %s WHERE id = %s;",
                (Json(resp), operation_id),
            )
        conn.commit()
        return resp
    except Exception:
        conn.rollback()
        raise
    finally:
        db.release(conn)
