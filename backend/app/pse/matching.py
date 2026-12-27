"""PSE 正式扫描和历史模拟共用的单股窗口匹配。保留近端筛选前的全部证据。"""
from typing import Any, Sequence

import pandas as pd

from backend.app.boll_pattern.edges import apply_edge_filter_to_matches
from backend.app.boll_pattern.indicators import apply_indicator_filter_to_matches
from backend.app.boll_pattern.matcher import find_patterns_with_dates
from backend.app.boll_pattern.repository import normalize_bar_period
from backend.app.boll_pattern.scoring import score_match_detail_from_window
from backend.app.boll_pattern.zone import apply_denoise_to_states, state_string, zones_from_series
from backend.app.chart_subpane import apply_kdj


def match_window(
    code: str, df_full: pd.DataFrame, patterns: Sequence[dict[str, Any]], *,
    period: str, window_bars: int,
) -> list[dict[str, Any]]:
    need_kdj = any(bool(p.get("indicators")) for p in patterns)
    if need_kdj:
        apply_kdj(df_full)

    win = df_full.tail(window_bars).copy().reset_index(drop=True)
    dates = list(win["date"].tolist())
    closes = [float(x) for x in win["close"].tolist()]
    ks = list(win["k"].tolist()) if "k" in win.columns else []
    ds = list(win["d"].tolist()) if "d" in win.columns else []
    js = list(win["j"].tolist()) if "j" in win.columns else []
    pct_series = win["pct_b"]

    all_hits: list[dict[str, Any]] = []
    for pat in patterns:
        if normalize_bar_period(pat.get("period"), default="daily") != period:
            continue
        raw_zones = zones_from_series(pct_series, pat["zone_thresholds"])
        match_zones = apply_denoise_to_states(raw_zones, int(pat["denoise_min_len"]))
        s = state_string(match_zones)
        hits = find_patterns_with_dates(s, dates, [pat])
        edges = pat.get("edges") or []
        if period == "daily" and edges:
            hits = apply_edge_filter_to_matches(
                hits, code=code, raw_zones=raw_zones, closes=closes, dates=dates, edges=edges,
            )
        else:
            for m in hits:
                m.setdefault("edge_hits", [])
        indicators = pat.get("indicators") or []
        if indicators:
            if not ks or len(ks) != len(dates):
                hits = []
            else:
                hits = apply_indicator_filter_to_matches(
                    hits, ks=ks, ds=ds, js=js, dates=dates, indicators=indicators,
                )
        else:
            for m in hits:
                m.setdefault("indicator_hits", [])
        for m in hits:
            try:
                detail = score_match_detail_from_window(
                    m, win, df_full, zones_override=match_zones, zone_thresholds=pat["zone_thresholds"],
                )
                m["score"] = float(detail["score"])
                m["score_detail"] = {k: v for k, v in detail.items() if k != "score"}
            except Exception:
                m["score"] = None
                m["score_detail"] = {}
            all_hits.append(m)
    return all_hits
