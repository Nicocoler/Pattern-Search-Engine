# -*- coding: utf-8 -*-
"""PSE 当时视角 / 事后视角 K 线重放（M1-11 / B17 / T08）。

- view='as_of'：严格消费冻结证据切片（<= as_of），先截断再聚合周/月，再算 BOLL/MACD/KDJ。
  追加未来大涨行情绝不影响历史指标与坐标范围。
- view='after'：读取当前数据库截至 to_date 的完整日线（事后视角），显式标注 cutoff。
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd

from backend.app.boll_pattern.pct_b import calc_pct_b
from backend.app.boll_pattern.repository import normalize_bar_period
from backend.app.chart_subpane import apply_chart_subpanes
from backend.app.core import db
from backend.app.indicator_engine.engine import apply_boll
from backend.app.market_pipeline import aggregate_ohlcv
from backend.app.pse.common import InvalidInputError, parse_date_strict
from backend.app.pse.evidence import get_market_evidence


def _num_or_none(val: Any, digits: int = 4) -> float | None:
    if val is None or pd.isna(val):
        return None
    return round(float(val), digits)


def _bars_list_to_df(bars: list[dict[str, Any]]) -> pd.DataFrame:
    if not bars:
        return pd.DataFrame()
    df = pd.DataFrame(bars)
    df["date"] = df["date"].map(lambda d: date.fromisoformat(str(d)[:10]))
    for col in ("open", "high", "low", "close"):
        df[col] = df[col].astype(float)
    if "volume" in df.columns:
        df["volume"] = df["volume"].fillna(0).astype(int)
    else:
        df["volume"] = 0
    if "amount" in df.columns:
        df["amount"] = df["amount"].fillna(0.0).astype(float)
    if "factor" in df.columns:
        df["factor"] = df["factor"].fillna(1.0).astype(float)
    return df.sort_values("date").reset_index(drop=True)


def _load_after_df(code: str, from_d: date, to_d: date | None) -> pd.DataFrame:
    with db.db_cursor(dict_cursor=True) as (_conn, cur):
        if to_d is not None:
            cur.execute(
                """
                SELECT date, open, high, low, close, volume, amount, factor
                FROM daily_bars
                WHERE code = %s AND date >= %s AND date <= %s
                ORDER BY date ASC;
                """,
                (code, from_d, to_d),
            )
        else:
            cur.execute(
                """
                SELECT date, open, high, low, close, volume, amount, factor
                FROM daily_bars
                WHERE code = %s AND date >= %s
                ORDER BY date ASC;
                """,
                (code, from_d),
            )
        rows = cur.fetchall()
    return _bars_list_to_df([dict(r) for r in rows])


def build_replay_bars(
    evidence_id: int,
    *,
    period: str = "daily",
    view: str = "as_of",
    from_date: date | str | None = None,
    to_date: date | str | None = None,
) -> dict[str, Any]:
    """构建当时视角或事后视角重放 K 线及指标序列。"""
    period_n = normalize_bar_period(period)
    view_n = str(view).strip().lower()
    if view_n not in ("as_of", "after"):
        raise InvalidInputError(f"无效 view 参数: {view}（仅支持 as_of / after）")

    ev = get_market_evidence(evidence_id, include_payload=True)
    as_of_d = date.fromisoformat(str(ev["as_of"])[:10])
    available_from_d = date.fromisoformat(str(ev["from_date"])[:10])
    req_from = parse_date_strict(from_date) if from_date else None
    req_to = parse_date_strict(to_date) if to_date else None

    if view_n == "as_of":
        payload_bars = list((ev.get("payload") or {}).get("bars") or [])
        df_daily = _bars_list_to_df(payload_bars)
        # 严格截断至 min(req_to, as_of_d)
        cutoff_d = min(req_to, as_of_d) if req_to is not None else as_of_d
        if not df_daily.empty:
            df_daily = df_daily[df_daily["date"] <= cutoff_d].reset_index(drop=True)
        mode_out = str(ev["mode"])
    else:
        cutoff_d = req_to
        df_daily = _load_after_df(str(ev["code"]), available_from_d, req_to)
        mode_out = "after"

    if df_daily.empty:
        return {
            "evidence_id": ev["evidence_id"],
            "code": ev["code"],
            "as_of": ev["as_of"],
            "mode": mode_out,
            "period": period_n,
            "view": view_n,
            "available_from": ev["from_date"],
            "cutoff": cutoff_d.isoformat() if cutoff_d else None,
            "bars": [],
        }

    # 先截断再聚合，最后算 BOLL / %B / MACD / KDJ（B17）
    agg = aggregate_ohlcv(df_daily, period_n)  # type: ignore[arg-type]
    if agg.empty:
        return {
            "evidence_id": ev["evidence_id"],
            "code": ev["code"],
            "as_of": ev["as_of"],
            "mode": mode_out,
            "period": period_n,
            "view": view_n,
            "available_from": ev["from_date"],
            "cutoff": cutoff_d.isoformat() if cutoff_d else None,
            "bars": [],
        }

    apply_boll(agg)
    if "boll_upper" in agg.columns and "boll_lower" in agg.columns:
        agg["pct_b"] = calc_pct_b(agg["close"], agg["boll_lower"], agg["boll_upper"])
    else:
        agg["pct_b"] = None
    agg = apply_chart_subpanes(agg)

    if req_from is not None:
        agg = agg[agg["date"] >= req_from].reset_index(drop=True)

    out_bars: list[dict[str, Any]] = []
    for _, r in agg.iterrows():
        d_val = r["date"]
        out_bars.append({
            "date": d_val.isoformat() if hasattr(d_val, "isoformat") else str(d_val)[:10],
            "open": _num_or_none(r.get("open"), 4),
            "high": _num_or_none(r.get("high"), 4),
            "low": _num_or_none(r.get("low"), 4),
            "close": _num_or_none(r.get("close"), 4),
            "volume": int(r["volume"]) if r.get("volume") is not None and not pd.isna(r.get("volume")) else 0,
            "boll_mid": _num_or_none(r.get("boll_mid"), 4),
            "boll_upper": _num_or_none(r.get("boll_upper"), 4),
            "boll_lower": _num_or_none(r.get("boll_lower"), 4),
            "pct_b": _num_or_none(r.get("pct_b"), 6),
            "dif": _num_or_none(r.get("dif"), 4),
            "dea": _num_or_none(r.get("dea"), 4),
            "macd": _num_or_none(r.get("macd"), 4),
            "k": _num_or_none(r.get("k"), 4),
            "d": _num_or_none(r.get("d"), 4),
            "j": _num_or_none(r.get("j"), 4),
        })

    return {
        "evidence_id": ev["evidence_id"],
        "code": ev["code"],
        "as_of": ev["as_of"],
        "mode": mode_out,
        "period": period_n,
        "view": view_n,
        "available_from": ev["from_date"],
        "cutoff": cutoff_d.isoformat() if cutoff_d else (out_bars[-1]["date"] if out_bars else None),
        "bars": out_bars,
    }
