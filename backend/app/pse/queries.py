# -*- coding: utf-8 -*-
"""PSE 候选列表与明细只读查询（M1-08）。"""

from __future__ import annotations

from typing import Any

from backend.app.core import db
from backend.app.core.timeutil import isoformat_beijing
from backend.app.pse.common import InvalidInputError, NotFoundError, make_id_str


def list_run_candidates(
    run_id: int,
    *,
    group: str = "all",
    limit: int = 50,
    offset: int = 0,
    conn=None,
) -> dict[str, Any]:
    """按队列分组分页查询已发布（或研究完成）批次的候选列表。"""
    group_n = str(group).strip().lower()
    if group_n not in ("all", "new", "initial", "gap"):
        raise InvalidInputError(f"无效 group 参数: {group}")
    if limit < 1 or limit > 200:
        raise InvalidInputError("limit 范围必须为 1～200")
    if offset < 0:
        raise InvalidInputError("offset 必须 >= 0")

    owns_conn = conn is None
    if owns_conn:
        conn = db.acquire(dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, status, purpose FROM pse_scan_runs WHERE id = %s;", (int(run_id),))
            run_row = cur.fetchone()
            if run_row is None:
                raise NotFoundError(f"扫描批次不存在: {run_id}")
            if run_row["purpose"] == "formal" and run_row["status"] not in ("published", "superseded"):
                raise NotFoundError(f"批次 {run_id} 尚未发布，不可读取候选列表")

            conds = ["c.run_id = %s"]
            params: list[Any] = [int(run_id)]
            order_sql = "c.rank_all ASC, c.id ASC"
            if group_n == "new":
                conds.append("c.status IN ('first', 'returning')")
                order_sql = "c.rank_new ASC NULLS LAST, c.rank_all ASC, c.id ASC"
            elif group_n == "initial":
                conds.append("c.status = 'initial'")
                order_sql = "c.rank_new ASC NULLS LAST, c.rank_all ASC, c.id ASC"
            elif group_n == "gap":
                conds.append("c.status = 'gap'")
                order_sql = "c.rank_new ASC NULLS LAST, c.rank_all ASC, c.id ASC"

            where_sql = " AND ".join(conds)
            cur.execute(
                f"SELECT COUNT(*) AS total FROM pse_scan_candidates c WHERE {where_sql};",
                tuple(params),
            )
            total = int(cur.fetchone()["total"])

            cur.execute(
                f"""
                SELECT c.id, c.run_id, c.code, COALESCE(mem.name, '') AS name,
                       c.status, c.score, c.rank_all, c.rank_new, c.evidence_id, c.flags,
                       (
                           SELECT COUNT(*)
                           FROM pse_scan_matches m
                           WHERE m.run_id = c.run_id AND m.code = c.code AND m.eligible = TRUE
                       ) AS match_count
                FROM pse_scan_candidates c
                LEFT JOIN pse_scan_members mem ON mem.run_id = c.run_id AND mem.code = c.code
                WHERE {where_sql}
                ORDER BY {order_sql}
                LIMIT %s OFFSET %s;
                """,
                tuple(params) + (int(limit), int(offset)),
            )
            rows = cur.fetchall()
        items = [
            {
                "candidate_id": make_id_str(r["id"]),
                "run_id": make_id_str(r["run_id"]),
                "code": r["code"],
                "name": r["name"],
                "status": r["status"],
                "score": float(r["score"]) if r.get("score") is not None else None,
                "rank_all": int(r["rank_all"]),
                "rank_new": int(r["rank_new"]) if r.get("rank_new") is not None else None,
                "match_count": int(r["match_count"] or 0),
                "evidence_id": make_id_str(r["evidence_id"]),
                "flags": r.get("flags") or {},
            }
            for r in rows
        ]
        return {
            "items": items,
            "total": total,
            "limit": int(limit),
            "offset": int(offset),
        }
    finally:
        if owns_conn:
            db.release(conn)


def get_candidate_detail(candidate_id: int, *, conn=None) -> dict[str, Any]:
    """查询单条候选及全部原始命中明细（含规则快照、区间、eligible、分项与证据）。"""
    owns_conn = conn is None
    if owns_conn:
        conn = db.acquire(dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT c.id, c.run_id, c.code, COALESCE(mem.name, '') AS name,
                       c.status, c.score, c.rank_all, c.rank_new, c.evidence_id, c.best_match_id, c.flags,
                       r.trade_date, r.period, r.status AS run_status
                FROM pse_scan_candidates c
                JOIN pse_scan_runs r ON r.id = c.run_id
                LEFT JOIN pse_scan_members mem ON mem.run_id = c.run_id AND mem.code = c.code
                WHERE c.id = %s;
                """,
                (int(candidate_id),),
            )
            row = cur.fetchone()
            if row is None:
                raise NotFoundError(f"候选记录不存在: {candidate_id}")

            cur.execute(
                """
                SELECT m.id, m.start_date, m.end_date, m.eligible, m.score, m.details,
                       s.id AS snapshot_id, s.pattern_key, s.name AS pattern_name,
                       s.definition AS pattern_definition, s.digest AS pattern_digest
                FROM pse_scan_matches m
                JOIN pse_scan_pattern_snapshots s ON s.id = m.pattern_snapshot_id
                WHERE m.run_id = %s AND m.code = %s
                ORDER BY m.eligible DESC, m.score DESC NULLS LAST, m.end_date DESC, m.id ASC;
                """,
                (int(row["run_id"]), row["code"]),
            )
            match_rows = cur.fetchall()

        matches = []
        eligible_count = 0
        for m in match_rows:
            if m["eligible"]:
                eligible_count += 1
            details = m.get("details") or {}
            matches.append({
                "match_id": make_id_str(m["id"]),
                "pattern_snapshot_id": make_id_str(m["snapshot_id"]),
                "pattern_key": m["pattern_key"],
                "pattern_name": m["pattern_name"],
                "pattern_digest": m["pattern_digest"],
                "pattern_definition": m["pattern_definition"],
                "start_date": isoformat_beijing(m["start_date"]),
                "end_date": isoformat_beijing(m["end_date"]),
                "eligible": bool(m["eligible"]),
                "score": float(m["score"]) if m.get("score") is not None else None,
                "matched_states": details.get("matched_states", ""),
                "score_detail": details.get("score_detail") or {},
                "edge_hits": details.get("edge_hits") or [],
                "indicator_hits": details.get("indicator_hits") or [],
                "is_best": int(m["id"]) == int(row["best_match_id"]),
            })

        return {
            "candidate_id": make_id_str(row["id"]),
            "run_id": make_id_str(row["run_id"]),
            "trade_date": isoformat_beijing(row["trade_date"]),
            "period": row["period"],
            "code": row["code"],
            "name": row["name"],
            "status": row["status"],
            "score": float(row["score"]) if row.get("score") is not None else None,
            "rank_all": int(row["rank_all"]),
            "rank_new": int(row["rank_new"]) if row.get("rank_new") is not None else None,
            "match_count": eligible_count,
            "evidence_id": make_id_str(row["evidence_id"]),
            "flags": row.get("flags") or {},
            "matches": matches,
        }
    finally:
        if owns_conn:
            db.release(conn)
