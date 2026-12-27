# -*- coding: utf-8 -*-
"""布林编排二次打分（纯价格 + 布林带，无成交量）单测。"""

from datetime import date, timedelta
import unittest

import numpy as np
import pandas as pd

from backend.app.boll_pattern.scoring import (
    compute_pattern_score,
    score_match_detail_from_window,
    score_match_from_window,
    score_recency,
)


def _make_bars(
    n: int,
    *,
    mid_start: float = 10.0,
    mid_step: float = 0.02,
    bw_values: list[float] | None = None,
    pct_b_values: list[float] | None = None,
    close_pos: float = 0.9,
    bearish_last: bool = False,
) -> pd.DataFrame:
    start = date(2026, 1, 1)
    dates = [start + timedelta(days=i) for i in range(n)]
    mids = [mid_start + i * mid_step for i in range(n)]
    if bw_values is None:
        bw_values = [0.10] * n
    if pct_b_values is None:
        pct_b_values = [0.50] * n

    rows = []
    for i in range(n):
        m = mids[i]
        bw = bw_values[i]
        half = 0.5 * bw * m
        up = m + half
        lo = m - half
        pb = pct_b_values[i]
        close = lo + pb * (up - lo)
        # 构造 K 线实体与上下影线
        bar_range = max(0.05, 0.04 * m)
        low = close - close_pos * bar_range
        high = low + bar_range
        open_p = close - 0.3 * bar_range
        if bearish_last and i == n - 1:
            open_p = high - 0.05 * bar_range
        rows.append({
            "date": dates[i],
            "open": open_p,
            "high": high,
            "low": low,
            "close": close,
            "volume": 0,  # 故意全 0，验证打分完全不依赖成交量
            "boll_mid": m,
            "boll_upper": up,
            "boll_lower": lo,
            "pct_b": pb,
        })
    return pd.DataFrame(rows)


class TestBollPatternScoring(unittest.TestCase):
    def test_volume_has_no_effect(self):
        df1 = _make_bars(70, pct_b_values=[0.5] * 67 + [0.5, 0.52, 1.12])
        df2 = df1.copy()
        df2["volume"] = 999_999_999
        win1 = df1.tail(40).reset_index(drop=True)
        win2 = df2.tail(40).reset_index(drop=True)
        zones = ["M"] * 39 + ["U"]
        match = {"start_idx": 35, "end_idx": 40}

        r1 = score_match_detail_from_window(match, win1, df1, zones_override=zones)
        r2 = score_match_detail_from_window(match, win2, df2, zones_override=zones)
        self.assertEqual(r1, r2)
        self.assertEqual(r1["mode"], "breakout")
        self.assertNotIn("volume", r1)

    def test_breakout_solid_candle_beats_long_upper_shadow(self):
        pct = [0.5] * 68 + [1.10, 1.10]
        df_solid = _make_bars(70, pct_b_values=pct, close_pos=0.95)
        df_wick = _make_bars(70, pct_b_values=pct, close_pos=0.15, bearish_last=True)
        win_s = df_solid.tail(40).reset_index(drop=True)
        win_w = df_wick.tail(40).reset_index(drop=True)
        zones = ["M"] * 38 + ["U", "U"]
        match = {"start_idx": 34, "end_idx": 40}

        rs = score_match_detail_from_window(match, win_s, df_solid, zones_override=zones)
        rw = score_match_detail_from_window(match, win_w, df_wick, zones_override=zones)
        self.assertGreater(rs["action"], rw["action"])
        self.assertGreater(rs["score"], rw["score"])

    def test_breakout_squeeze_beats_wide_band(self):
        pct = [0.5] * 69 + [1.10]
        # 收口：前 60 根较宽(0.20)，突破前压紧到 0.05，最后微张到 0.07
        bw_squeeze = [0.20] * 60 + [0.05] * 9 + [0.07]
        # 宽幅：前 60 根较窄(0.06)，突破前已经很宽(0.25)
        bw_wide = [0.06] * 60 + [0.25] * 10
        df_sq = _make_bars(70, bw_values=bw_squeeze, pct_b_values=pct)
        df_wd = _make_bars(70, bw_values=bw_wide, pct_b_values=pct)
        win_sq = df_sq.tail(40).reset_index(drop=True)
        win_wd = df_wd.tail(40).reset_index(drop=True)
        # 无 M 段，验证纯收口度也能拉开差距
        zones = ["L"] * 38 + ["H", "U"]
        match = {"start_idx": 35, "end_idx": 40}

        r_sq = score_match_detail_from_window(match, win_sq, df_sq, zones_override=zones)
        r_wd = score_match_detail_from_window(match, win_wd, df_wd, zones_override=zones)
        self.assertEqual(r_sq["setup_kind"], "squeeze")
        self.assertGreater(r_sq["setup"], r_wd["setup"])
        self.assertGreater(r_sq["score"], r_wd["score"])

    def test_uptrend_mid_beats_downtrend_mid(self):
        pct = [0.5] * 69 + [1.08]
        df_up = _make_bars(70, mid_start=10.0, mid_step=0.06, pct_b_values=pct)
        df_dn = _make_bars(70, mid_start=15.0, mid_step=-0.06, pct_b_values=pct)
        win_up = df_up.tail(40).reset_index(drop=True)
        win_dn = df_dn.tail(40).reset_index(drop=True)
        zones = ["M"] * 39 + ["U"]
        match = {"start_idx": 35, "end_idx": 40}

        r_up = score_match_detail_from_window(match, win_up, df_up, zones_override=zones)
        r_dn = score_match_detail_from_window(match, win_dn, df_dn, zones_override=zones)
        self.assertGreater(r_up["trend"], r_dn["trend"])
        self.assertGreater(r_up["score"], r_dn["score"])

    def test_pullback_mode_auto_detected_and_prior_strength(self):
        # 冲高回踩中轨：U U H M M
        pct_strong = [0.5] * 65 + [1.18, 1.20, 0.80, 0.52, 0.50]
        pct_weak = [0.5] * 65 + [0.96, 0.96, 0.72, 0.62, 0.64]
        df_s = _make_bars(70, pct_b_values=pct_strong, close_pos=0.80)
        df_w = _make_bars(70, pct_b_values=pct_weak, close_pos=0.25)
        win_s = df_s.tail(40).reset_index(drop=True)
        win_w = df_w.tail(40).reset_index(drop=True)
        zones = ["M"] * 35 + ["U", "U", "H", "M", "M"]
        match = {"start_idx": 35, "end_idx": 40}

        rs = score_match_detail_from_window(match, win_s, df_s, zones_override=zones)
        rw = score_match_detail_from_window(match, win_w, df_w, zones_override=zones)
        self.assertEqual(rs["mode"], "pullback")
        self.assertEqual(rs["setup_kind"], "prior_strength")
        self.assertGreater(rs["action"], rw["action"])
        self.assertGreater(rs["setup"], rw["setup"])
        self.assertGreater(rs["score"], rw["score"])

    def test_recency_rewards_fresher_match(self):
        self.assertEqual(score_recency(0), 100.0)
        self.assertGreater(score_recency(1), score_recency(5))
        self.assertGreater(score_recency(5), score_recency(20))
        self.assertGreaterEqual(score_recency(100), 15.0)

        df = _make_bars(80, pct_b_values=[0.5] * 80)
        win = df.tail(50).reset_index(drop=True)
        zones = ["M"] * 50
        # 同一段形态，靠后的更新鲜
        r_old = score_match_detail_from_window({"start_idx": 5, "end_idx": 10}, win, df, zones_override=zones)
        r_new = score_match_detail_from_window({"start_idx": 45, "end_idx": 50}, win, df, zones_override=zones)
        self.assertEqual(r_new["bars_ago"], 0)
        self.assertEqual(r_old["bars_ago"], 40)
        self.assertGreater(r_new["recency"], r_old["recency"])
        self.assertGreater(r_new["score"], r_old["score"])

    def test_custom_zone_thresholds_never_drop_below_floor(self):
        # 自定义 U 下界为 0.85；%B = 0.88 是合法 U，不应低于 45 分地板
        custom_zt = {
            "L": (-float("inf"), 0.30),
            "M": (0.30, 0.60),
            "H": (0.60, 0.85),
            "U": (0.85, float("inf")),
        }
        res = compute_pattern_score(
            ["M", "M", "U"],
            [0.45, 0.46, 0.88],
            zone_thresholds=custom_zt,
            bars_ago=0,
        )
        self.assertEqual(res["mode"], "breakout")
        self.assertGreaterEqual(res["action"], 45.0)
        self.assertLessEqual(res["score"], 100.0)

    def test_scalar_compat_wrapper(self):
        df = _make_bars(70, pct_b_values=[0.5] * 69 + [1.10])
        win = df.tail(40).reset_index(drop=True)
        win["zone"] = ["M"] * 39 + ["U"]
        sc = score_match_from_window({"start_idx": 35, "end_idx": 40}, win, df)
        self.assertIsInstance(sc, float)
        self.assertGreater(sc, 0.0)
        self.assertLessEqual(sc, 100.0)


if __name__ == "__main__":
    unittest.main()
