# -*- coding: utf-8 -*-
"""PSE 市场行情不可变证据切片（M1-03）。

按 (code, as_of, digest) 内容摘要去重存储，禁止覆盖历史证据。
区分 mode='frozen'（扫描当时冻结切片）与 mode='rebuilt'（事后重建切片）。
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd
from psycopg2.extras import Json

from backend.app.core import db
from backend.app.core.timeutil import isoformat_beijing
from backend.app.pse.common import (
    SCHEMA_VERSION,
    VALID_EVIDENCE_MODES,
    InvalidInputError,
    NotFoundError,
    canonical_sha256,
    make_id_str,
    parse_date_strict,
)


def _date_iso(val: Any) -> str:
    if isinstance(val, date):
        return val.isoformat()
    if hasattr(val, "date") and callable(val.date):
        return val.date().isoformat()
    return str(val)[:10]


def _float_or_none(val: Any) -> float | None:
    if val is None or pd.isna(val):
        return None
    return round(float(val), 6)


def _int_or_zero(val: Any) -> int:
    if val is None or pd.isna(val):
        return 0
    return int(val)


def build_evidence_payload_from_frame(
    df_bars: pd.DataFrame,
    *,
    as_of: date,
    source_version: str = "daily_bars_qfq_v1",
    adjust: str = "qfq",
    indicator_config: dict[str, Any] | None = None,
) -> tuple[date, dict[str, Any], str]:
    """从截断至 as_of 的日线 DataFrame 构建规范化 payload 与 SHA-256 摘要。

    返回 (from_date, payload, digest)。
    """
    if df_bars is None or df_bars.empty:
        raise InvalidInputError("构建证据切片的行情帧不能为空")
    work = df_bars.copy()
    work["_d"] = work["date"].apply(_date_iso)
    as_of_s = as_of.isoformat()
    # 严格截断：禁止未来日期混入证据切片
    work = work[work["_d"] <= as_of_s].sort_values("_d").reset_index(drop=True)
    if work.empty:
        raise InvalidInputError(f"截至 {as_of_s} 无可用行情用于构建证据切片")

    bars: list[dict[str, Any]] = []
    for _, r in work.iterrows():
        bars.append({
            "date": str(r["_d"]),
            "open": round(float(r["open"]), 4),
            "high": round(float(r["high"]), 4),
            "low": round(float(r["low"]), 4),
            "close": round(float(r["close"]), 4),
            "volume": _int_or_zero(r.get("volume")),
            "amount": round(float(r["amount"]), 4) if "amount" in work.columns and not pd.isna(r.get("amount")) else 0.0,
            "factor": _float_or_none(r.get("factor")) if "factor" in work.columns else 1.0,
        })

    from_date = date.fromisoformat(bars[0]["date"])
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "adjust": adjust,
        "source_version": source_version,
        "as_of": as_of_s,
        "from_date": from_date.isoformat(),
        "bar_count": len(bars),
        "indicator_config": indicator_config or {"boll": {"window": 20, "k": 2}},
        "bars": bars,
    }
    digest = canonical_sha256(payload)
    return from_date, payload, digest


def save_market_evidence(
    *,
    code: str,
    as_of: date | str,
    from_date: date | str,
    payload: dict[str, Any],
    mode: str = "frozen",
    source_version: str = "daily_bars_qfq_v1",
    digest: str | None = None,
    conn=None,
) -> dict[str, Any]:
    """按 (code, as_of, digest) 插入不可变行情证据，已存在则返回既有记录。"""
    code_n = str(code).strip().lower()
    as_of_d = parse_date_strict(as_of)
    from_d = parse_date_strict(from_date)
    if from_d > as_of_d:
        raise InvalidInputError("from_date 不得晚于 as_of")
    mode_n = str(mode).strip().lower()
    if mode_n not in VALID_EVIDENCE_MODES:
        raise InvalidInputError(f"无效证据模式: {mode}")
    dig = digest or canonical_sha256(payload)

    owns_conn = conn is None
    if owns_conn:
        conn = db.acquire(dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO pse_market_evidence (
                    code, as_of, from_date, mode, source_version, digest, payload
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (code, as_of, digest) DO NOTHING
                RETURNING id, code, as_of, from_date, mode, source_version, digest, created_at;
                """,
                (code_n, as_of_d, from_d, mode_n, source_version, dig, Json(payload)),
            )
            row = cur.fetchone()
            if row is None:
                cur.execute(
                    """
                    SELECT id, code, as_of, from_date, mode, source_version, digest, created_at
                    FROM pse_market_evidence
                    WHERE code = %s AND as_of = %s AND digest = %s;
                    """,
                    (code_n, as_of_d, dig),
                )
                row = cur.fetchone()
        if owns_conn:
            conn.commit()
        r = dict(row)
        return {
            "id": int(r["id"]),
            "evidence_id": make_id_str(r["id"]),
            "code": r["code"],
            "as_of": isoformat_beijing(r["as_of"]),
            "from_date": isoformat_beijing(r["from_date"]),
            "mode": r["mode"],
            "source_version": r["source_version"],
            "digest": r["digest"],
            "created_at": isoformat_beijing(r["created_at"]),
        }
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            db.release(conn)


def get_market_evidence(evidence_id: int, *, include_payload: bool = True, conn=None) -> dict[str, Any]:
    cols = "id, code, as_of, from_date, mode, source_version, digest, created_at"
    if include_payload:
        cols += ", payload"
    owns_conn = conn is None
    if owns_conn:
        conn = db.acquire(dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT {cols} FROM pse_market_evidence WHERE id = %s;", (int(evidence_id),))
            row = cur.fetchone()
        if row is None:
            raise NotFoundError(f"行情证据不存在: {evidence_id}")
        r = dict(row)
        out = {
            "id": int(r["id"]),
            "evidence_id": make_id_str(r["id"]),
            "code": r["code"],
            "as_of": isoformat_beijing(r["as_of"]),
            "from_date": isoformat_beijing(r["from_date"]),
            "mode": r["mode"],
            "source_version": r["source_version"],
            "digest": r["digest"],
            "created_at": isoformat_beijing(r["created_at"]),
        }
        if include_payload:
            out["payload"] = r["payload"]
        return out
    finally:
        if owns_conn:
            db.release(conn)
