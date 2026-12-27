# -*- coding: utf-8 -*-
"""通达信 Chart Subpane MACD/KDJ：公式手算 golden + 不变量。"""

import unittest

import numpy as np
import pandas as pd

from backend.app.chart_subpane import apply_chart_subpanes, apply_kdj, apply_macd, tdx_ema, tdx_sma


class TestTdxEmaSma(unittest.TestCase):
    def test_ema_hand_steps(self):
        # EMA(X,3): Y=(2X+(3-1)Y')/(3+1)
        s = pd.Series([10.0, 11.0, 12.0])
        out = tdx_ema(s, 3)
        self.assertAlmostEqual(out.iloc[0], 10.0)
        self.assertAlmostEqual(out.iloc[1], (2 * 11 + 2 * 10) / 4)  # 10.5
        self.assertAlmostEqual(out.iloc[2], (2 * 12 + 2 * 10.5) / 4)  # 11.25

    def test_sma_hand_steps(self):
        # SMA(X,3,1): Y=(1*X+(3-1)Y')/3
        s = pd.Series([10.0, 11.0, 12.0])
        out = tdx_sma(s, 3, 1)
        self.assertAlmostEqual(out.iloc[0], 10.0)
        self.assertAlmostEqual(out.iloc[1], (1 * 11 + 2 * 10) / 3)
        y1 = (1 * 11 + 2 * 10) / 3
        self.assertAlmostEqual(out.iloc[2], (1 * 12 + 2 * y1) / 3)


class TestMacdKdjInvariants(unittest.TestCase):
    def _ohlc_frame(self, n: int = 80) -> pd.DataFrame:
        rng = np.random.default_rng(42)
        close = 10.0 + np.cumsum(rng.normal(0, 0.2, size=n))
        high = close + rng.uniform(0.05, 0.4, size=n)
        low = close - rng.uniform(0.05, 0.4, size=n)
        open_ = close + rng.normal(0, 0.05, size=n)
        return pd.DataFrame(
            {
                "date": pd.date_range("2024-01-01", periods=n, freq="B"),
                "open": open_,
                "high": high,
                "low": low,
                "close": close,
                "volume": np.full(n, 1000.0),
            }
        )

    def test_macd_柱乘2(self):
        df = apply_macd(self._ohlc_frame())
        np.testing.assert_allclose(
            df["macd"].to_numpy(),
            ((df["dif"] - df["dea"]) * 2.0).to_numpy(),
            rtol=0,
            atol=1e-12,
        )

    def test_kdj_j_identity(self):
        df = apply_kdj(self._ohlc_frame())
        valid = df["k"].notna() & df["d"].notna()
        np.testing.assert_allclose(
            df.loc[valid, "j"].to_numpy(),
            (3.0 * df.loc[valid, "k"] - 2.0 * df.loc[valid, "d"]).to_numpy(),
            rtol=0,
            atol=1e-12,
        )

    def test_kdj_flat_range_rsv_zero(self):
        # 9 日高低相等 → RSV=0 → K/D/J 向 0 收敛
        rows = []
        for i in range(20):
            rows.append(
                {
                    "date": f"2024-01-{i+1:02d}",
                    "open": 5.0,
                    "high": 5.0,
                    "low": 5.0,
                    "close": 5.0,
                    "volume": 1.0,
                }
            )
        df = apply_kdj(pd.DataFrame(rows))
        self.assertAlmostEqual(df["k"].iloc[-1], 0.0, places=6)
        self.assertAlmostEqual(df["d"].iloc[-1], 0.0, places=6)
        self.assertAlmostEqual(df["j"].iloc[-1], 0.0, places=6)

    def test_macd_golden_short_params(self):
        """短参数手算：SHORT=2 LONG=3 MID=2，锁定 DIF/DEA/MACD。"""
        close = [10.0, 11.0, 12.0, 11.5, 13.0]
        df = pd.DataFrame(
            {
                "close": close,
                "high": close,
                "low": close,
                "open": close,
                "volume": [1] * 5,
            }
        )
        # EMA2
        e2 = [10.0]
        e2.append((2 * 11 + 1 * 10) / 3)  # 10.666...
        e2.append((2 * 12 + 1 * e2[1]) / 3)
        e2.append((2 * 11.5 + 1 * e2[2]) / 3)
        e2.append((2 * 13 + 1 * e2[3]) / 3)
        # EMA3
        e3 = [10.0]
        e3.append((2 * 11 + 2 * 10) / 4)  # 10.5
        e3.append((2 * 12 + 2 * e3[1]) / 4)
        e3.append((2 * 11.5 + 2 * e3[2]) / 4)
        e3.append((2 * 13 + 2 * e3[3]) / 4)
        dif = [a - b for a, b in zip(e2, e3)]
        dea = [dif[0]]
        dea.append((2 * dif[1] + 1 * dea[0]) / 3)
        dea.append((2 * dif[2] + 1 * dea[1]) / 3)
        dea.append((2 * dif[3] + 1 * dea[2]) / 3)
        dea.append((2 * dif[4] + 1 * dea[3]) / 3)
        macd = [(d - e) * 2 for d, e in zip(dif, dea)]

        out = apply_macd(df, short=2, long=3, mid=2)
        for i in range(5):
            self.assertAlmostEqual(out["dif"].iloc[i], dif[i], places=10)
            self.assertAlmostEqual(out["dea"].iloc[i], dea[i], places=10)
            self.assertAlmostEqual(out["macd"].iloc[i], macd[i], places=10)

    def test_apply_chart_subpanes_columns(self):
        df = apply_chart_subpanes(self._ohlc_frame(40))
        for col in ("dif", "dea", "macd", "k", "d", "j"):
            self.assertIn(col, df.columns)
            self.assertTrue(df[col].notna().any())


if __name__ == "__main__":
    unittest.main()
