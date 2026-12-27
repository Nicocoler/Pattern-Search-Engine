# -*- coding: utf-8 -*-
"""PSE M2 每日统计服务（M2-07 / B13 / B14 / B15 / T15）。"""

from __future__ import annotations

from datetime import date
from typing import Any

from backend.app.core import db
from backend.app.pse.common import (
    DEFAULT_OWNER,
    InvalidInputError,
    NotFoundError,
    make_id_str,
    parse_date_strict,
)
from backend.app.pse.review_constants import APPROVED_GRADES, VALID_GRADES


def _ratio(num: int, den: int) -> float | None:
    if den <= 0:
        return None
    return round(num / den, 6)


def compute_daily_stats(
    *,
    target_date: date | str | None = None,
    scope: str = "workload",
    run_id: int | None = None,
    owner: str = DEFAULT_OWNER,
) -> dict[str, Any]:
    scope_n = str(scope).strip().lower()
    if scope_n not in ("workload", "new", "all"):
        raise InvalidInputError(f"无效 stats scope: {scope}（仅支持 workload / new / all）")

    with db.db_cursor(dict_cursor=True) as (_conn, cur):
        if target_date is not None:
            td = parse_date_strict(target_date)
        else:
            cur.execute("SELECT MAX(trade_date) AS d FROM pse_daily_heads;")
            r = cur.fetchone()
            if r and r.get("d"):
                td = r["d"]
            else:
                cur.execute("SELECT MAX(target_date) AS d FROM pse_review_tasks WHERE owner = %s;", (owner,))
                r2 = cur.fetchone()
                td = r2["d"] if r2 and r2.get("d") else None

        if scope_n == "workload":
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
            if td is not None:
                cur.execute(
                    """
                    SELECT t.state, s.grade, COUNT(*) AS c
                    FROM pse_review_tasks t
                    LEFT JOIN pse_review_samples s
                        ON s.task_id = t.id AND s.state = 'active' AND s.origin <> 'manual_history'
                    WHERE t.owner = %s AND t.target_date = %s AND t.state <> 'withdrawn'
                    GROUP BY t.state, s.grade;
                    """,
                    (owner, td),
                )
                for row in cur.fetchall():
                    c = int(row["c"])
                    counts["total"] += c
                    st = str(row["state"])
                    if st in ("pending", "skipped", "rated"):
                        counts[st] += c
                    if st == "rated" and row.get("grade") in VALID_GRADES:
                        counts[str(row["grade"])] += c

            approved = counts["perfect"] + counts["good"]
            return {
                "target_date": td.isoformat() if td else None,
                "scope": "workload",
                "run_id": None,
                **counts,
                "completion": _ratio(counts["rated"] + counts["skipped"], counts["total"]),
                "coverage": _ratio(counts["rated"], counts["total"]),
                "approval": _ratio(approved, counts["rated"]),
                "perfect_rate": _ratio(counts["perfect"], counts["rated"]),
                "top": [],
            }

        # scope == 'new' 或 'all'：固定单一批次与原始席位（跳过不补位）
        resolved_run_id: int | None = int(run_id) if run_id is not None else None
        if resolved_run_id is None:
            if td is None:
                raise NotFoundError("无已发布批次可供排名统计")
            cur.execute(
                "SELECT run_id FROM pse_daily_heads WHERE trade_date = %s ORDER BY id DESC LIMIT 1;",
                (td,),
            )
            h_row = cur.fetchone()
            if h_row is None:
                raise NotFoundError(f"{td.isoformat()} 无已发布正式批次")
            resolved_run_id = int(h_row["run_id"])
        else:
            cur.execute("SELECT id, trade_date FROM pse_scan_runs WHERE id = %s;", (resolved_run_id,))
            r_row = cur.fetchone()
            if r_row is None:
                raise NotFoundError(f"扫描批次不存在: {resolved_run_id}")
            if td is None:
                td = r_row["trade_date"]

        if scope_n == "new":
            cur.execute(
                """
                SELECT c.id AS candidate_id, c.rank_new AS seat, s.grade, t.state AS task_state
                FROM pse_scan_candidates c
                LEFT JOIN pse_review_samples s
                    ON s.candidate_id = c.id AND s.owner = %s AND s.state = 'active' AND s.origin <> 'manual_history'
                LEFT JOIN pse_review_tasks t ON t.candidate_id = c.id AND t.owner = %s
                WHERE c.run_id = %s AND c.rank_new IS NOT NULL
                ORDER BY c.rank_new ASC;
                """,
                (owner, owner, resolved_run_id),
            )
        else:
            cur.execute(
                """
                SELECT c.id AS candidate_id, c.rank_all AS seat, s.grade, t.state AS task_state
                FROM pse_scan_candidates c
                LEFT JOIN pse_review_samples s
                    ON s.candidate_id = c.id AND s.owner = %s AND s.state = 'active' AND s.origin <> 'manual_history'
                LEFT JOIN pse_review_tasks t ON t.candidate_id = c.id AND t.owner = %s
                WHERE c.run_id = %s
                ORDER BY c.rank_all ASC;
                """,
                (owner, owner, resolved_run_id),
            )

        rows = [dict(r) for r in cur.fetchall()]
        counts = {
            "total": len(rows),
            "pending": 0,
            "skipped": 0,
            "rated": 0,
            "perfect": 0,
            "good": 0,
            "near": 0,
            "reject": 0,
        }
        for row in rows:
            g = row.get("grade")
            st = row.get("task_state")
            if g in VALID_GRADES:
                counts["rated"] += 1
                counts[str(g)] += 1
            elif st == "skipped":
                counts["skipped"] += 1
            else:
                counts["pending"] += 1

        top_out: list[dict[str, Any]] = []
        for k in (10, 20):
            slice_rows = [r for r in rows if r["seat"] is not None and int(r["seat"]) <= k]
            rated_k = sum(1 for r in slice_rows if r.get("grade") in VALID_GRADES)
            approved_k = sum(1 for r in slice_rows if r.get("grade") in APPROVED_GRADES)
            top_out.append({
                "k": k,
                "slots": len(slice_rows),
                "rated": rated_k,
                "approved": approved_k,
                "approval": _ratio(approved_k, rated_k),
            })

        approved = counts["perfect"] + counts["good"]
        return {
            "target_date": td.isoformat() if td else None,
            "scope": scope_n,
            "run_id": make_id_str(resolved_run_id),
            **counts,
            "completion": _ratio(counts["rated"] + counts["skipped"], counts["total"]),
            "coverage": _ratio(counts["rated"], counts["total"]),
            "approval": _ratio(approved, counts["rated"]),
            "perfect_rate": _ratio(counts["perfect"], counts["rated"]),
            "top": top_out,
        }
