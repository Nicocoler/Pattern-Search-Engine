# -*- coding: utf-8 -*-
"""PSE 编排规则快照（M1-02）。

绑定扫描实际加载的编排规则及有效尺子（阈值、去噪、edges、indicators、正则、周期）。
独立存储于 pse_scan_pattern_snapshots，不级联当前 boll_patterns 表。
"""

from __future__ import annotations

from typing import Any, Sequence

from psycopg2.extras import Json

from backend.app.boll_pattern.loader import thresholds_to_jsonable
from backend.app.boll_pattern.repository import normalize_bar_period
from backend.app.core import db
from backend.app.core.timeutil import isoformat_beijing
from backend.app.pse.common import (
    SCHEMA_VERSION,
    InvalidInputError,
    canonical_sha256,
    make_id_str,
)


def build_pattern_snapshot_definition(pattern: dict[str, Any], *, expected_period: str) -> dict[str, Any]:
    """构建规范化编排规则快照定义。"""
    period = normalize_bar_period(pattern.get("period"), default="daily")
    if period != expected_period:
        raise InvalidInputError(
            f"编排 {pattern.get('id')} 周期 {period} 与批次周期 {expected_period} 不一致"
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "pattern_key": str(pattern["id"]),
        "name": str(pattern.get("name") or pattern["id"]),
        "regex": str(pattern.get("regex") or ""),
        "period": period,
        "min_total_days": int(pattern.get("min_total_days") or 0),
        "zone_thresholds": thresholds_to_jsonable(pattern.get("zone_thresholds") or {}) if pattern.get("zone_thresholds") else {},
        "denoise_min_len": int(pattern.get("denoise_min_len") or 0),
        "edges": list(pattern.get("edges") or []),
        "indicators": list(pattern.get("indicators") or []),
        "priority": int(pattern.get("priority") or 0),
        "enabled": bool(pattern.get("enabled", True)),
    }


def save_pattern_snapshots(
    run_id: int,
    patterns: Sequence[dict[str, Any]],
    *,
    period: str,
    conn=None,
) -> dict[str, dict[str, Any]]:
    """保存批次加载的全部编排快照，返回 {pattern_key: snapshot_dict}。"""
    period_n = normalize_bar_period(period)
    owns_conn = conn is None
    if owns_conn:
        conn = db.acquire(dict_cursor=True)
    result: dict[str, dict[str, Any]] = {}
    try:
        with conn.cursor() as cur:
            for pat in patterns:
                defn = build_pattern_snapshot_definition(pat, expected_period=period_n)
                pkey = defn["pattern_key"]
                name = defn["name"]
                digest = canonical_sha256(defn)
                cur.execute(
                    """
                    INSERT INTO pse_scan_pattern_snapshots (
                        run_id, pattern_key, name, definition, digest
                    )
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (run_id, pattern_key) DO UPDATE SET
                        name = EXCLUDED.name,
                        definition = EXCLUDED.definition,
                        digest = EXCLUDED.digest
                    RETURNING id, run_id, pattern_key, name, definition, digest, created_at;
                    """,
                    (int(run_id), pkey, name, Json(defn), digest),
                )
                row = dict(cur.fetchone())
                result[pkey] = {
                    "id": int(row["id"]),
                    "snapshot_id": make_id_str(row["id"]),
                    "run_id": make_id_str(row["run_id"]),
                    "pattern_key": row["pattern_key"],
                    "name": row["name"],
                    "definition": row["definition"],
                    "digest": row["digest"],
                    "created_at": isoformat_beijing(row["created_at"]),
                }
        if owns_conn:
            conn.commit()
        return result
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            db.release(conn)


def list_pattern_snapshots(run_id: int, *, conn=None) -> list[dict[str, Any]]:
    """查询指定批次保存的全部编排规则快照。"""
    owns_conn = conn is None
    if owns_conn:
        conn = db.acquire(dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, run_id, pattern_key, name, definition, digest, created_at
                FROM pse_scan_pattern_snapshots
                WHERE run_id = %s
                ORDER BY pattern_key ASC;
                """,
                (int(run_id),),
            )
            rows = cur.fetchall()
        return [
            {
                "id": int(r["id"]),
                "snapshot_id": make_id_str(r["id"]),
                "run_id": make_id_str(r["run_id"]),
                "pattern_key": r["pattern_key"],
                "name": r["name"],
                "definition": r["definition"],
                "digest": r["digest"],
                "created_at": isoformat_beijing(r["created_at"]),
            }
            for r in rows
        ]
    finally:
        if owns_conn:
            db.release(conn)
