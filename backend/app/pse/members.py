# -*- coding: utf-8 -*-
"""PSE 扫描成员与原始命中记录（M1-03）。"""

from __future__ import annotations

from datetime import date
from typing import Any, Sequence

from psycopg2.extras import Json, execute_values

from backend.app.core import db
from backend.app.pse.common import (
    SCHEMA_VERSION,
    VALID_MEMBER_OUTCOMES,
    InvalidInputError,
    parse_date_strict,
)


def upsert_scan_members(
    run_id: int,
    members: Sequence[dict[str, Any]],
    *,
    conn=None,
) -> int:
    """批量写入扫描成员终态（pending/ok/skipped/error + reason）。"""
    if not members:
        return 0
    rows = []
    for m in members:
        code = str(m["code"]).strip().lower()
        name = str(m.get("name") or "")
        outcome = str(m["outcome"]).strip().lower()
        if outcome not in VALID_MEMBER_OUTCOMES:
            raise InvalidInputError(f"无效成员 outcome: {outcome}")
        reason = m.get("reason")
        if reason is not None:
            reason = str(reason)[:500]
        rows.append((int(run_id), code, name, outcome, reason))

    sql = """
        INSERT INTO pse_scan_members (run_id, code, name, outcome, reason)
        VALUES %s
        ON CONFLICT (run_id, code) DO UPDATE SET
            name = EXCLUDED.name,
            outcome = EXCLUDED.outcome,
            reason = EXCLUDED.reason,
            updated_at = now(),
            version = pse_scan_members.version + 1;
    """
    owns_conn = conn is None
    if owns_conn:
        conn = db.acquire(dict_cursor=False)
    try:
        with conn.cursor() as cur:
            execute_values(cur, sql, rows, template="(%s, %s, %s, %s, %s)", page_size=500)
        if owns_conn:
            conn.commit()
        return len(rows)
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            db.release(conn)


def upsert_raw_matches(
    run_id: int,
    code: str,
    matches: Sequence[dict[str, Any]],
    *,
    snapshot_map: dict[str, dict[str, Any]],
    eligible_end_dates: set[date],
    conn=None,
) -> list[dict[str, Any]]:
    """写入原始命中（近端过滤前全部命中），以 eligible 标记是否落在近端结束窗口内。"""
    if not matches:
        return []
    code_n = str(code).strip().lower()
    rows = []
    for m in matches:
        pkey = str(m.get("pattern_id") or m.get("pattern_key") or "").strip()
        snap = snapshot_map.get(pkey)
        if snap is None:
            raise InvalidInputError(f"未找到编排 {pkey} 在批次 {run_id} 中的规则快照")
        start_d = parse_date_strict(m["start_date"])
        end_d = parse_date_strict(m["end_date"])
        eligible = bool(m["eligible"]) if "eligible" in m else (end_d in eligible_end_dates)
        score_raw = m.get("score")
        score_val = float(score_raw) if score_raw is not None else None
        details = {
            "schema_version": SCHEMA_VERSION,
            "matched_states": str(m.get("matched_states") or ""),
            "score_detail": dict(m.get("score_detail") or {}),
            "edge_hits": list(m.get("edge_hits") or []),
            "indicator_hits": list(m.get("indicator_hits") or []),
        }
        rows.append((
            int(run_id),
            code_n,
            int(snap["id"]),
            start_d,
            end_d,
            eligible,
            score_val,
            Json(details),
        ))

    sql = """
        INSERT INTO pse_scan_matches (
            run_id, code, pattern_snapshot_id, start_date, end_date,
            eligible, score, details
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (run_id, code, pattern_snapshot_id, start_date, end_date) DO UPDATE SET
            eligible = EXCLUDED.eligible,
            score = EXCLUDED.score,
            details = EXCLUDED.details
        RETURNING id, run_id, code, pattern_snapshot_id, start_date, end_date, eligible, score, details;
    """
    saved: list[dict[str, Any]] = []
    owns_conn = conn is None
    if owns_conn:
        conn = db.acquire(dict_cursor=True)
    try:
        with conn.cursor() as cur:
            for row_tuple in rows:
                cur.execute(sql, row_tuple)
                saved.append(dict(cur.fetchone()))
        if owns_conn:
            conn.commit()
        return saved
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            db.release(conn)


def list_scan_members(run_id: int, *, outcome: str | None = None, conn=None) -> list[dict[str, Any]]:
    owns_conn = conn is None
    if owns_conn:
        conn = db.acquire(dict_cursor=True)
    try:
        with conn.cursor() as cur:
            if outcome:
                cur.execute(
                    """
                    SELECT code, name, outcome, reason
                    FROM pse_scan_members
                    WHERE run_id = %s AND outcome = %s
                    ORDER BY code ASC;
                    """,
                    (int(run_id), str(outcome).strip().lower()),
                )
            else:
                cur.execute(
                    """
                    SELECT code, name, outcome, reason
                    FROM pse_scan_members
                    WHERE run_id = %s
                    ORDER BY code ASC;
                    """,
                    (int(run_id),),
                )
            return [dict(r) for r in cur.fetchall()]
    finally:
        if owns_conn:
            db.release(conn)


def list_raw_matches(run_id: int, *, code: str | None = None, conn=None) -> list[dict[str, Any]]:
    owns_conn = conn is None
    if owns_conn:
        conn = db.acquire(dict_cursor=True)
    try:
        with conn.cursor() as cur:
            if code:
                cur.execute(
                    """
                    SELECT m.*, s.pattern_key, s.name AS pattern_name, s.definition AS pattern_definition, s.digest AS pattern_digest
                    FROM pse_scan_matches m
                    JOIN pse_scan_pattern_snapshots s ON s.id = m.pattern_snapshot_id
                    WHERE m.run_id = %s AND m.code = %s
                    ORDER BY m.score DESC NULLS LAST, m.end_date DESC, m.id ASC;
                    """,
                    (int(run_id), str(code).strip().lower()),
                )
            else:
                cur.execute(
                    """
                    SELECT m.*, s.pattern_key, s.name AS pattern_name, s.definition AS pattern_definition, s.digest AS pattern_digest
                    FROM pse_scan_matches m
                    JOIN pse_scan_pattern_snapshots s ON s.id = m.pattern_snapshot_id
                    WHERE m.run_id = %s
                    ORDER BY m.code ASC, m.score DESC NULLS LAST, m.end_date DESC, m.id ASC;
                    """,
                    (int(run_id),),
                )
            return [dict(r) for r in cur.fetchall()]
    finally:
        if owns_conn:
            db.release(conn)
