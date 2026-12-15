# -*- coding: utf-8 -*-
"""
布林编排二次打分（纯价格 + 布林带，不依赖成交量）：不影响是否命中，仅用于排序。

根据命中段末段分区自动识别剧本模式：
- breakout（冲刺型，结尾落在 U / H）：
    末端冲刺 0.35 + 蓄力收口 0.30 + 中轨趋势 0.20 + 新鲜度 0.15
- pullback（回踩/筑底型，结尾落在 M / L）：
    落脚企稳 0.35 + 前序强势/收口 0.30 + 中轨趋势 0.20 + 新鲜度 0.15
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from backend.app.boll_pattern.zone import DEFAULT_ZONE_THRESHOLDS, INVALID_ZONE

WEIGHT_ACTION = 0.35
WEIGHT_SETUP = 0.30
WEIGHT_TREND = 0.20
WEIGHT_RECENCY = 0.15

_STRENGTH_ORDER = ("U", "H")


def _is_finite(x: Any) -> bool:
    if x is None:
        return False
    try:
        v = float(x)
    except (TypeError, ValueError):
        return False
    return not (math.isnan(v) or math.isinf(v))


def _clip(x: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return float(max(lo, min(hi, x)))


def _mapped_clip(x: float, x0: float, x1: float, y0: float, y1: float) -> float:
    """线性映射 [x0, x1] -> [y0, y1]，结果严格夹在 [min(y0, y1), max(y0, y1)]。"""
    lo_y, hi_y = (y0, y1) if y0 <= y1 else (y1, y0)
    if x1 == x0:
        return float(y0)
    t = (x - x0) / (x1 - x0)
    return _clip(y0 + t * (y1 - y0), lo_y, hi_y)


def _last_run(zones: Sequence[str], label: str) -> tuple[int, int] | None:
    """末段连续 label 的 [start, end) 下标；没有则 None。"""
    end = None
    for i in range(len(zones) - 1, -1, -1):
        if zones[i] == label:
            end = i + 1
            break
    if end is None:
        return None
    start = end - 1
    while start > 0 and zones[start - 1] == label:
        start -= 1
    return start, end


def _longest_run(zones: Sequence[str], label: str) -> tuple[int, int] | None:
    best_start, best_len, i = None, 0, 0
    n = len(zones)
    while i < n:
        if zones[i] != label:
            i += 1
            continue
        j = i
        while j < n and zones[j] == label:
            j += 1
        if j - i > best_len:
            best_len = j - i
            best_start = i
        i = j
    if best_start is None or best_len <= 0:
        return None
    return best_start, best_start + best_len


def _resolve_mode(zones: Sequence[str]) -> tuple[str, str | None]:
    """根据命中段末尾有效分区自动判断模式：U/H -> breakout，M/L -> pullback。"""
    for z in reversed(zones):
        if z == INVALID_ZONE:
            continue
        if z in ("U", "H"):
            return "breakout", z
        if z in ("M", "L"):
            return "pullback", z
    return "breakout", None


def _extract_zone_bounds(
    zone_thresholds: Mapping[str, Sequence[float]] | None,
) -> dict[str, tuple[float, float]]:
    bounds: dict[str, tuple[float, float]] = dict(DEFAULT_ZONE_THRESHOLDS)
    if not zone_thresholds:
        return bounds
    for k in ("L", "M", "H", "U"):
        pair = zone_thresholds.get(k)
        if pair is not None and len(pair) == 2:
            try:
                bounds[k] = (float(pair[0]), float(pair[1]))
            except (TypeError, ValueError):
                pass
    return bounds


def _peak_pct_b_score(
    vals: Sequence[float],
    peak_zone: str,
    bounds: Mapping[str, tuple[float, float]],
) -> float:
    if not vals:
        return 45.0
    mx = max(vals)
    if peak_zone == "U":
        u_lo = bounds["U"][0]
        if math.isinf(u_lo):
            u_lo = 0.95
        return _mapped_clip(mx, u_lo, u_lo + 0.25, 45.0, 100.0)
    h_lo, h_hi = bounds["H"]
    if math.isinf(h_lo):
        h_lo = 0.65
    if math.isinf(h_hi) or h_hi <= h_lo:
        h_hi = h_lo + 0.30
    return _mapped_clip(mx, h_lo, max(h_hi, h_lo + 0.20), 45.0, 100.0)


def _bar_close_pos(
    o: float | None,
    h: float | None,
    l: float | None,
    c: float | None,
    prev_c: float | None = None,
) -> float | None:
    if not (_is_finite(h) and _is_finite(l) and _is_finite(c)):
        return None
    hf, lf, cf = float(h), float(l), float(c)
    span = hf - lf
    if span <= 1e-12:
        if _is_finite(prev_c):
            pf = float(prev_c)
            if cf > pf:
                return 1.0
            if cf < pf:
                return 0.15
        if _is_finite(o) and cf < float(o):
            return 0.30
        return 0.80
    return _clip((cf - lf) / span, 0.0, 1.0)


def _candle_finish_score(
    opens: Sequence[float | None] | None,
    highs: Sequence[float | None] | None,
    lows: Sequence[float | None] | None,
    closes: Sequence[float | None] | None,
    start: int,
    end: int,
    *,
    mode: str,
    prev_close_before_start: float | None = None,
) -> float | None:
    """评估区间内 K 线收盘站稳度（避免冲高回落长上影 / 鼓励回踩下影止跌）。"""
    if not (highs is not None and lows is not None and closes is not None):
        return None
    n = len(closes)
    if start < 0 or end > n or start >= end:
        return None

    bar_scores: list[float] = []
    for idx in range(start, end):
        o_v = opens[idx] if opens is not None and idx < len(opens) else None
        h_v = highs[idx] if idx < len(highs) else None
        l_v = lows[idx] if idx < len(lows) else None
        c_v = closes[idx]
        prev_c = closes[idx - 1] if idx > 0 else prev_close_before_start
        pos = _bar_close_pos(o_v, h_v, l_v, c_v, prev_c=prev_c)
        if pos is None:
            continue
        if mode == "breakout":
            sc = _mapped_clip(pos, 0.20, 0.95, 30.0, 100.0)
            if _is_finite(o_v) and _is_finite(c_v) and float(c_v) < float(o_v):
                sc = max(20.0, sc - 10.0)
        else:
            sc = _mapped_clip(pos, 0.15, 0.85, 25.0, 100.0)
        bar_scores.append(sc)

    if not bar_scores:
        return None
    if len(bar_scores) == 1:
        return bar_scores[0]
    # 末根 K 线权重更高，直接反映当前站稳/止跌状态
    return 0.60 * bar_scores[-1] + 0.40 * (sum(bar_scores) / len(bar_scores))


def _flatness_score(pct_vals: Sequence[float]) -> float | None:
    if not pct_vals:
        return None
    if len(pct_vals) < 2:
        return 65.0
    std = float(np.std(pct_vals, ddof=0))
    if std <= 0.0:
        return 100.0
    if std <= 0.08:
        return _mapped_clip(std, 0.0, 0.08, 100.0, 40.0)
    return _mapped_clip(std, 0.08, 0.15, 40.0, 20.0)


def score_action(
    zones: Sequence[str],
    pct_b: Sequence[float | None],
    *,
    mode: str,
    end_zone: str | None,
    bounds: Mapping[str, tuple[float, float]],
    opens: Sequence[float | None] | None = None,
    highs: Sequence[float | None] | None = None,
    lows: Sequence[float | None] | None = None,
    closes: Sequence[float | None] | None = None,
    prev_close_before_match: float | None = None,
) -> float:
    """
    末端动作得分（35%）：
    - breakout：末段 U/H 突破高度 + 收盘站稳度（防长上影）
    - pullback：末段 M 贴中轨精准度+企稳度，或 L 下轨支撑+止跌形态
    """
    if end_zone is None:
        return 45.0
    run = _last_run(zones, end_zone)
    if run is None:
        return 45.0
    r_start, r_end = run

    run_pcts = [float(p) for p in pct_b[r_start:r_end] if _is_finite(p)]
    prev_c = closes[r_start - 1] if (closes is not None and r_start > 0) else prev_close_before_match
    finish = _candle_finish_score(
        opens, highs, lows, closes, r_start, r_end,
        mode=mode, prev_close_before_start=prev_c,
    )

    if mode == "breakout":
        height = _peak_pct_b_score(run_pcts, end_zone, bounds)
        if finish is None:
            return height
        return _clip(0.65 * height + 0.35 * finish)

    # pullback 模式
    if end_zone == "M":
        if not run_pcts:
            precision = 55.0
        else:
            m_lo, m_hi = bounds["M"]
            m_mid = 0.5 * (m_lo + m_hi) if not (math.isinf(m_lo) or math.isinf(m_hi)) else 0.5
            m_half = max(0.08, 0.5 * (m_hi - m_lo)) if not (math.isinf(m_lo) or math.isinf(m_hi)) else 0.15
            # 重点看末根收盘贴中轨距离，兼顾整段贴轨程度
            d_last = abs(run_pcts[-1] - m_mid)
            d_mean = sum(abs(x - m_mid) for x in run_pcts) / len(run_pcts)
            dist = 0.65 * d_last + 0.35 * d_mean
            precision = _mapped_clip(dist, 0.0, m_half, 100.0, 45.0)

        flat = _flatness_score(run_pcts) if len(run_pcts) >= 2 else None
        if flat is not None and finish is not None:
            stabilize = 0.55 * flat + 0.45 * finish
        elif flat is not None:
            stabilize = flat
        elif finish is not None:
            stabilize = finish
        else:
            stabilize = 60.0
        return _clip(0.50 * precision + 0.50 * stabilize)

    # end_zone == "L"：深蹲回踩下轨企稳
    if not run_pcts:
        support = 55.0
    else:
        last_p = run_pcts[-1]
        if last_p < 0.0:
            # 跌破下轨越深，接飞刀风险越高
            support = _mapped_clip(last_p, -0.35, 0.0, 30.0, 85.0)
        elif last_p <= 0.20:
            # 下轨附近精准止跌甜区
            support = _mapped_clip(last_p, 0.0, 0.20, 85.0, 100.0)
        else:
            l_hi = bounds["L"][1]
            if math.isinf(l_hi) or l_hi <= 0.20:
                l_hi = 0.35
            support = _mapped_clip(last_p, 0.20, l_hi, 100.0, 75.0)

    if finish is None:
        return support
    return _clip(0.50 * support + 0.50 * finish)


def score_squeeze(
    bw_arr: np.ndarray | None,
    anchor_full_idx: int,
    end_full_idx: int,
    *,
    breakout: bool,
) -> float | None:
    """
    布林带宽收口度（相对个股自身近 60 根历史分位，跨板块/跨周期自适应）。
    """
    if bw_arr is None or len(bw_arr) == 0:
        return None
    n = len(bw_arr)
    if end_full_idx < 0 or end_full_idx >= n:
        return None
    anchor_full_idx = max(0, min(anchor_full_idx, end_full_idx))

    hist_start = max(0, end_full_idx - 59)
    hist_slice = bw_arr[hist_start : end_full_idx + 1]
    hist = hist_slice[np.isfinite(hist_slice) & (hist_slice > 0)]
    if len(hist) < 10:
        return None

    if breakout:
        # 突破前最多 5 根的最窄带宽：衡量是否“收口憋大招”
        pre_start = max(0, anchor_full_idx - 5)
        pre_end = min(anchor_full_idx + 1, end_full_idx + 1)
        pre_slice = bw_arr[pre_start:pre_end]
        pre_valid = pre_slice[np.isfinite(pre_slice) & (pre_slice > 0)]
        if len(pre_valid) == 0:
            return None
        target_bw = float(np.min(pre_valid))
    else:
        # 筑底/横盘看末端近 3 根平均带宽
        tail_start = max(0, end_full_idx - 2)
        tail_slice = bw_arr[tail_start : end_full_idx + 1]
        tail_valid = tail_slice[np.isfinite(tail_slice) & (tail_slice > 0)]
        if len(tail_valid) == 0:
            return None
        target_bw = float(np.mean(tail_valid))

    pct_rank = float(np.mean(hist <= target_bw))
    base = _mapped_clip(pct_rank, 0.05, 0.85, 100.0, 25.0)

    # 突破型若末端已明显张口，给小幅顺势加分
    if breakout and np.isfinite(bw_arr[end_full_idx]) and bw_arr[end_full_idx] > target_bw * 1.05:
        expand_ratio = float(bw_arr[end_full_idx] / target_bw)
        bonus = _mapped_clip(expand_ratio, 1.05, 1.35, 0.0, 6.0)
        base = min(100.0, base + bonus)
    return float(base)


def score_setup(
    zones: Sequence[str],
    pct_b: Sequence[float | None],
    *,
    mode: str,
    end_zone: str | None,
    bounds: Mapping[str, tuple[float, float]],
    bw_arr: np.ndarray | None = None,
    full_offset: int = 0,
    start_idx: int = 0,
    end_idx: int | None = None,
) -> tuple[float, str]:
    """
    蓄力 / 前序强度得分（30%），同时返回 setup_kind 供前端展示准确标签：
    - breakout：横盘 M 平整度 + 布林收口度（无 M 段时权重全给收口度，不浪费）
    - pullback（前面有 U/H）：前序拉升强势度（强股回踩）
    - pullback（无 U/H，纯筑底）：布林收口度 + M 平整度
    """
    match_len = len(zones)
    if end_idx is None:
        end_idx = start_idx + match_len
    end_full_idx = full_offset + end_idx - 1

    if mode == "pullback":
        # 查找末段回踩之前是否存在强攻段（U > H）
        tail_run = _last_run(zones, end_zone) if end_zone else None
        prior_end = tail_run[0] if tail_run is not None else match_len
        prior_zones = zones[:prior_end]
        prior_pcts_seq = pct_b[:prior_end]
        prior_peak = None
        present = set(prior_zones)
        for z in _STRENGTH_ORDER:
            if z in present:
                prior_peak = z
                break
        if prior_peak is not None:
            vals = [
                float(p)
                for z, p in zip(prior_zones, prior_pcts_seq)
                if z == prior_peak and _is_finite(p)
            ]
            return _peak_pct_b_score(vals, prior_peak, bounds), "prior_strength"

        # 纯筑底/横盘（无前序 U/H）：用收口度 + M 平整度
        m_run = _longest_run(zones, "M")
        m_vals = (
            [float(p) for p in pct_b[m_run[0] : m_run[1]] if _is_finite(p)]
            if m_run is not None
            else []
        )
        flat = _flatness_score(m_vals) if len(m_vals) >= 2 else None
        sq = score_squeeze(bw_arr, full_offset + start_idx, end_full_idx, breakout=False)
        if sq is not None and flat is not None:
            return _clip(0.55 * sq + 0.45 * flat), "squeeze_flat"
        if sq is not None:
            return sq, "squeeze"
        if flat is not None:
            return flat, "flatness"
        return 55.0, "neutral"

    # breakout 模式：蓄力 = M 段平整度 + 突破前布林收口度
    tail_run = _last_run(zones, end_zone) if end_zone else None
    anchor_local = tail_run[0] if tail_run is not None else 0
    anchor_full = full_offset + start_idx + anchor_local

    # 优先看突破前的 M 段，若无则看整段最长 M 段
    m_run = _longest_run(zones[:anchor_local], "M") if anchor_local > 0 else None
    if m_run is None:
        m_run = _longest_run(zones, "M")
    m_vals = (
        [float(p) for p in pct_b[m_run[0] : m_run[1]] if _is_finite(p)]
        if m_run is not None
        else []
    )
    flat = _flatness_score(m_vals) if len(m_vals) >= 2 else None
    sq = score_squeeze(bw_arr, anchor_full, end_full_idx, breakout=True)

    if flat is not None and sq is not None:
        return _clip(0.50 * flat + 0.50 * sq), "squeeze_flat"
    if sq is not None:
        return sq, "squeeze"
    if flat is not None:
        return flat, "flatness"
    return 55.0, "neutral"


def score_trend(
    mid_arr: np.ndarray | None,
    upper_arr: np.ndarray | None,
    lower_arr: np.ndarray | None,
    end_full_idx: int,
) -> float:
    """
    中轨跑道方向得分（20%）：用当前带宽归一化中轨斜率，跨价格/跨周期自适应。
    """
    if mid_arr is None or upper_arr is None or lower_arr is None:
        return 55.0
    n = len(mid_arr)
    if end_full_idx <= 0 or end_full_idx >= n:
        return 55.0

    mid_t = mid_arr[end_full_idx]
    up_t = upper_arr[end_full_idx]
    lo_t = lower_arr[end_full_idx]
    if not (np.isfinite(mid_t) and np.isfinite(up_t) and np.isfinite(lo_t)):
        return 55.0
    bw = float(up_t - lo_t)
    if bw <= 1e-12:
        return 55.0

    k5 = min(5, end_full_idx)
    mid_prev5 = mid_arr[end_full_idx - k5]
    if not np.isfinite(mid_prev5):
        return 55.0
    slope5 = float((mid_t - mid_prev5) / bw) * (5.0 / k5)

    k2 = min(2, end_full_idx)
    mid_prev2 = mid_arr[end_full_idx - k2]
    if k2 >= 1 and np.isfinite(mid_prev2):
        slope2 = float((mid_t - mid_prev2) / bw) * (5.0 / k2)
        slope = 0.65 * slope5 + 0.35 * slope2
    else:
        slope = slope5

    if slope <= 0.0:
        return _mapped_clip(slope, -0.15, 0.0, 20.0, 55.0)
    return _mapped_clip(slope, 0.0, 0.20, 55.0, 100.0)


def score_recency(bars_ago: int) -> float:
    """
    新鲜度得分（15%）：距窗口末根 K 线越近越高。
    0 根 -> 100，3 根 -> ~83，10 根 -> ~55，20 根 -> ~34，极限地板 15。
    """
    ago = max(0, int(bars_ago))
    return _clip(15.0 + 85.0 * math.exp(-0.075 * ago), 15.0, 100.0)


def compute_pattern_score(
    zones: Sequence[str],
    pct_b: Sequence[float | None],
    *,
    opens: Sequence[float | None] | None = None,
    highs: Sequence[float | None] | None = None,
    lows: Sequence[float | None] | None = None,
    closes: Sequence[float | None] | None = None,
    prev_close_before_match: float | None = None,
    zone_thresholds: Mapping[str, Sequence[float]] | None = None,
    bw_arr: np.ndarray | None = None,
    mid_arr: np.ndarray | None = None,
    upper_arr: np.ndarray | None = None,
    lower_arr: np.ndarray | None = None,
    full_offset: int = 0,
    start_idx: int = 0,
    end_idx: int | None = None,
    bars_ago: int = 0,
) -> dict[str, Any]:
    """
    纯价格 + 布林带综合打分（0～100），返回总分与结构化分项。
    """
    if len(zones) != len(pct_b):
        raise ValueError("zones 与 pct_b 长度必须一致")
    if end_idx is None:
        end_idx = start_idx + len(zones)

    mode, end_zone = _resolve_mode(zones)
    bounds = _extract_zone_bounds(zone_thresholds)

    action = score_action(
        zones,
        pct_b,
        mode=mode,
        end_zone=end_zone,
        bounds=bounds,
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        prev_close_before_match=prev_close_before_match,
    )
    setup, setup_kind = score_setup(
        zones,
        pct_b,
        mode=mode,
        end_zone=end_zone,
        bounds=bounds,
        bw_arr=bw_arr,
        full_offset=full_offset,
        start_idx=start_idx,
        end_idx=end_idx,
    )
    end_full_idx = full_offset + end_idx - 1
    trend = score_trend(mid_arr, upper_arr, lower_arr, end_full_idx)
    recency = score_recency(bars_ago)

    total = (
        WEIGHT_ACTION * action
        + WEIGHT_SETUP * setup
        + WEIGHT_TREND * trend
        + WEIGHT_RECENCY * recency
    )
    return {
        "score": round(_clip(total), 4),
        "mode": mode,
        "action": round(action, 1),
        "setup": round(setup, 1),
        "setup_kind": setup_kind,
        "trend": round(trend, 1),
        "recency": round(recency, 1),
        "bars_ago": max(0, int(bars_ago)),
    }


def _resolve_full_offset(window_df: pd.DataFrame, bars_df: pd.DataFrame | None) -> int:
    """将 window_df 下标对齐到完整 bars_df 下标（O(1) 快路径，无 iterrows）。"""
    if bars_df is None or bars_df.empty or window_df.empty:
        return 0
    n_full = len(bars_df)
    n_win = len(window_df)
    if n_full >= n_win and "date" in bars_df.columns and "date" in window_df.columns:
        offset = n_full - n_win
        if (
            bars_df["date"].iloc[offset] == window_df["date"].iloc[0]
            and bars_df["date"].iloc[-1] == window_df["date"].iloc[-1]
        ):
            return offset
        # 非尾部对齐时，按首日期查找
        first_d = window_df["date"].iloc[0]
        matches = bars_df.index[bars_df["date"] == first_d]
        if len(matches) > 0:
            return int(bars_df.index.get_loc(matches[0]))
    return 0


def _extract_boll_arrays(
    df: pd.DataFrame | None,
) -> tuple[np.ndarray | None, np.ndarray | None, np.ndarray | None, np.ndarray | None]:
    if df is None or df.empty:
        return None, None, None, None
    if not {"boll_upper", "boll_lower", "boll_mid"}.issubset(df.columns):
        return None, None, None, None
    up = pd.to_numeric(df["boll_upper"], errors="coerce").to_numpy(dtype=float)
    lo = pd.to_numeric(df["boll_lower"], errors="coerce").to_numpy(dtype=float)
    mid = pd.to_numeric(df["boll_mid"], errors="coerce").to_numpy(dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        bw = np.where((mid > 0) & np.isfinite(mid), (up - lo) / mid, np.nan)
    return bw, mid, up, lo


def score_match_detail_from_window(
    match: dict,
    window_df: pd.DataFrame,
    bars_df: pd.DataFrame | None = None,
    *,
    zones_override: Sequence[str] | None = None,
    zone_thresholds: Mapping[str, Sequence[float]] | None = None,
) -> dict[str, Any]:
    """
    用扫描窗口 DataFrame 与含暖机的完整 bars_df 为单次命中打分，返回总分与分项详情。
    """
    start_idx = int(match["start_idx"])
    end_idx = int(match["end_idx"])
    win_len = len(window_df)
    bars_ago = max(0, win_len - end_idx)

    if zones_override is not None:
        zones = [str(z) for z in zones_override[start_idx:end_idx]]
    else:
        zones = [str(z) for z in window_df["zone"].iloc[start_idx:end_idx].tolist()]

    pct_raw = window_df["pct_b"].iloc[start_idx:end_idx].tolist()
    pct_list: list[float | None] = [
        float(p) if _is_finite(p) else None for p in pct_raw
    ]

    opens = (
        [float(v) if _is_finite(v) else None for v in window_df["open"].iloc[start_idx:end_idx].tolist()]
        if "open" in window_df.columns
        else None
    )
    highs = (
        [float(v) if _is_finite(v) else None for v in window_df["high"].iloc[start_idx:end_idx].tolist()]
        if "high" in window_df.columns
        else None
    )
    lows = (
        [float(v) if _is_finite(v) else None for v in window_df["low"].iloc[start_idx:end_idx].tolist()]
        if "low" in window_df.columns
        else None
    )
    closes = (
        [float(v) if _is_finite(v) else None for v in window_df["close"].iloc[start_idx:end_idx].tolist()]
        if "close" in window_df.columns
        else None
    )

    ref_df = bars_df if (bars_df is not None and not bars_df.empty) else window_df
    full_offset = _resolve_full_offset(window_df, bars_df) if ref_df is bars_df else 0

    prev_close = None
    if "close" in ref_df.columns:
        prev_full_idx = full_offset + start_idx - 1
        if 0 <= prev_full_idx < len(ref_df):
            pv = ref_df["close"].iloc[prev_full_idx]
            if _is_finite(pv):
                prev_close = float(pv)

    bw_arr, mid_arr, upper_arr, lower_arr = _extract_boll_arrays(ref_df)

    return compute_pattern_score(
        zones,
        pct_list,
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        prev_close_before_match=prev_close,
        zone_thresholds=zone_thresholds,
        bw_arr=bw_arr,
        mid_arr=mid_arr,
        upper_arr=upper_arr,
        lower_arr=lower_arr,
        full_offset=full_offset,
        start_idx=start_idx,
        end_idx=end_idx,
        bars_ago=bars_ago,
    )


def score_match_from_window(
    match: dict,
    window_df: pd.DataFrame,
    bars_df: pd.DataFrame | None = None,
    *,
    zones_override: Sequence[str] | None = None,
    zone_thresholds: Mapping[str, Sequence[float]] | None = None,
) -> float:
    """兼容入口：仅返回标量总分（0～100）。"""
    result = score_match_detail_from_window(
        match,
        window_df,
        bars_df,
        zones_override=zones_override,
        zone_thresholds=zone_thresholds,
    )
    return float(result["score"])
