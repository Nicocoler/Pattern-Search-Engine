# -*- coding: utf-8 -*-
"""PSE M2 复看计划计算与派发合并（M2-05 / M2-06 / B11 / B12）。"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Sequence

from backend.app.core import db
from backend.app.core.timeutil import isoformat_beijing
from backend.app.pse.common import DEFAULT_OWNER, make_id_str
from backend.app.pse.evidence import build_evidence_payload_from_frame, save_market_evidence


def advance_trading_sessions(
    base_date: date,
    offset_sessions: int,
    *,
    trading_calendar: Sequence[date] | None = None,
) -> date:
    """按交易日历向后推进 offset_sessions 个交易日。

    若未提供可靠交易日历，则按工作日（跳过周六/周日）顺延。
    """
    n = max(1, int(offset_sessions))
    if trading_calendar:
        future = sorted({d for d in trading_calendar if d > base_date})
        if len(future) >= n:
            return future[n - 1]
    cur = base_date
    remaining = n
    while remaining > 0:
        cur = cur + timedelta(days=1)
        if cur.weekday() < 5:
            remaining -= 1
    return cur


def _format_followup_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "followup_id": make_id_str(row["id"]),
        "code": row["code"],
        "source_task_id": make_id_str(row["source_task_id"]),
        "due_date": isoformat_beijing(row["due_date"]),
        "kind": row["kind"],
        "state": row["state"],
        "is_auto": row.get("auto_revision_id") is not None,
        "auto_revision_id": make_id_str(row.get("auto_revision_id")),
        "last_emitted": isoformat_beijing(row.get("last_emitted")),
        "version": int(row.get("version") or 1),
    }


def dispatch_due_followups(
    target_date: date,
    *,
    owner: str = DEFAULT_OWNER,
    conn=None,
) -> dict[str, Any]:
    """在指定有效行情日派发到期复看计划（M2-06 / B11 / B12）。

    - 非命中股票也会生成当日独立行情证据切片。
    - 停牌/无当日行情的股票不派发、不给旧图打今日标签，计入 deferred。
    - 同日同股已有任务时仅合并 'followup' 来源，不重复建任务，不动已处理状态。
    """
    owns_conn = conn is None
    if owns_conn:
        conn = db.acquire(dict_cursor=True)
    emitted = 0
    merged = 0
    skipped_processed = 0
    deferred: list[dict[str, str]] = []
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT *
                FROM pse_review_followups
                WHERE owner = %s
                  AND state = 'active'
                  AND due_date <= %s
                  AND (kind = 'once' OR last_emitted IS NULL OR last_emitted < %s)
                ORDER BY due_date ASC, id ASC
                FOR UPDATE;
                """,
                (owner, target_date, target_date),
            )
            due_rows = [dict(r) for r in cur.fetchall()]

            for fu in due_rows:
                code = str(fu["code"]).strip().lower()
                # 检查当日是否有真实行情（禁止给旧图打今日标签）
                cur.execute(
                    """
                    SELECT date, open, high, low, close, volume, amount, factor
                    FROM daily_bars
                    WHERE code = %s AND date <= %s AND date >= (%s::date - interval '320 days')
                    ORDER BY date ASC;
                    """,
                    (code, target_date, target_date),
                )
                bar_rows = [dict(r) for r in cur.fetchall()]
                if not bar_rows or bar_rows[-1]["date"] != target_date:
                    deferred.append({"followup_id": str(fu["id"]), "code": code, "reason": "no_bar_on_target_date"})
                    continue

                # 检查是否已有同日同股任务
                cur.execute(
                    """
                    SELECT id, sources, state, position
                    FROM pse_review_tasks
                    WHERE owner = %s AND target_date = %s AND code = %s
                    FOR UPDATE;
                    """,
                    (owner, target_date, code),
                )
                existing_task = cur.fetchone()
                if existing_task is not None:
                    ex_state = str(existing_task["state"])
                    ex_sources = list(existing_task.get("sources") or [])
                    if ex_state in ("rated", "skipped"):
                        skipped_processed += 1
                    else:
                        new_sources = ex_sources if "followup" in ex_sources else ["followup"] + ex_sources
                        new_state = "pending" if ex_state == "withdrawn" else ex_state
                        cur.execute(
                            """
                            UPDATE pse_review_tasks
                            SET sources = %s,
                                state = %s,
                                position = 0,
                                updated_at = now(),
                                version = version + 1
                            WHERE id = %s;
                            """,
                            (new_sources, new_state, int(existing_task["id"])),
                        )
                        merged += 1
                else:
                    import pandas as pd

                    df_bars = pd.DataFrame(bar_rows)
                    from_d, payload, digest = build_evidence_payload_from_frame(df_bars, as_of=target_date)
                    ev = save_market_evidence(
                        code=code,
                        as_of=target_date,
                        from_date=from_d,
                        payload=payload,
                        mode="frozen",
                        digest=digest,
                        conn=conn,
                    )
                    cur.execute(
                        """
                        INSERT INTO pse_review_tasks (
                            owner, target_date, code, candidate_id, evidence_id, sources, state, position
                        )
                        VALUES (%s, %s, %s, NULL, %s, ARRAY['followup'], 'pending', 0);
                        """,
                        (owner, target_date, code, int(ev["id"])),
                    )
                    emitted += 1

                if fu["kind"] == "once":
                    cur.execute(
                        """
                        UPDATE pse_review_followups
                        SET state = 'done',
                            last_emitted = %s,
                            updated_at = now(),
                            version = version + 1
                        WHERE id = %s;
                        """,
                        (target_date, int(fu["id"])),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE pse_review_followups
                        SET last_emitted = %s,
                            updated_at = now(),
                            version = version + 1
                        WHERE id = %s;
                        """,
                        (target_date, int(fu["id"])),
                    )

        if owns_conn:
            conn.commit()
        return {
            "target_date": target_date.isoformat(),
            "emitted": emitted,
            "merged": merged,
            "skipped_processed": skipped_processed,
            "deferred": deferred,
        }
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            db.release(conn)
