# -*- coding: utf-8 -*-
"""布林编排转移边条件（Pattern Edge）单测。"""

import unittest

from backend.app.boll_pattern.edges import (
    apply_edge_filter_to_matches,
    get_limit_pct,
    is_limit_up,
    normalize_edges,
    validate_edges_against_regex,
    validate_pattern_edges,
)


class TestLimitUp(unittest.TestCase):
    def test_limit_pct_by_prefix(self):
        self.assertEqual(get_limit_pct("sz000001"), 0.10)
        self.assertEqual(get_limit_pct("sz300001"), 0.20)
        self.assertEqual(get_limit_pct("sh688001"), 0.20)
        self.assertAlmostEqual(get_limit_pct("bj430001"), 0.30)

    def test_main_board_limit_up(self):
        self.assertTrue(is_limit_up("sz000001", 11.0, 10.0))
        # 按当前分位涨停价规则，不能放宽到 9.9%。
        self.assertFalse(is_limit_up("sz000001", 10.991, 10.0))
        self.assertFalse(is_limit_up("sz000001", 11.05, 10.05))
        self.assertTrue(is_limit_up("sz000001", 11.06, 10.05))
        self.assertTrue(is_limit_up("sz000001", 1.11, 1.01))
        self.assertFalse(is_limit_up("sz000001", 10.5, 10.0))

    def test_chi_next_limit_up(self):
        self.assertTrue(is_limit_up("sz300001", 12.0, 10.0))
        self.assertFalse(is_limit_up("sz300001", 11.0, 10.0))


class TestNormalizeAndValidate(unittest.TestCase):
    def test_empty_edges_ok(self):
        self.assertEqual(normalize_edges(None), [])
        self.assertEqual(normalize_edges([]), [])
        validate_edges_against_regex("L+H*M{3,}", [])

    def test_reject_unknown_when(self):
        with self.assertRaises(ValueError):
            normalize_edges([{"from": "L", "to": "M", "when": "volume_up"}])

    def test_adjacent_ok(self):
        edges = validate_pattern_edges(
            "L+M{3,}",
            [{"from": "L", "to": "M", "when": "limit_up"}],
        )
        self.assertEqual(edges[0]["from"], "L")

    def test_reject_third_zone_between(self):
        with self.assertRaises(ValueError) as ctx:
            validate_pattern_edges(
                "L+H*M{3,}",
                [{"from": "L", "to": "M", "when": "limit_up"}],
            )
        self.assertIn("隔开", str(ctx.exception))

    def test_reject_missing_adjacent(self):
        with self.assertRaises(ValueError):
            validate_pattern_edges(
                "M{5,}U{2,}",
                [{"from": "L", "to": "M", "when": "limit_up"}],
            )


class TestEdgeFilter(unittest.TestCase):
    def test_no_edges_passthrough(self):
        matches = [{"start_idx": 0, "end_idx": 3, "matched_states": "LLM"}]
        out = apply_edge_filter_to_matches(
            matches,
            code="sz000001",
            raw_zones=list("LLM"),
            closes=[10.0, 10.1, 10.2],
            dates=["2024-01-01", "2024-01-02", "2024-01-03"],
            edges=[],
        )
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["edge_hits"], [])

    def test_require_limit_up_on_l_to_m(self):
        # L L M M；第三次为 Arrival；closes 在 Arrival 涨停
        raw = list("LLMM")
        closes = [10.0, 10.0, 11.0, 11.1]  # day2: +10%
        dates = [f"2024-01-0{i}" for i in range(1, 5)]
        edges = [{"from": "L", "to": "M", "when": "limit_up"}]
        ok = [{"start_idx": 0, "end_idx": 4, "matched_states": "LLMM"}]
        kept = apply_edge_filter_to_matches(
            ok,
            code="sz000001",
            raw_zones=raw,
            closes=closes,
            dates=dates,
            edges=edges,
        )
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["edge_hits"][0]["date"], "2024-01-03")
        self.assertEqual(kept[0]["edge_hits"][0]["when"], "limit_up")

        # 同结构但 Arrival 未涨停 → 否决
        soft = [10.0, 10.0, 10.3, 10.4]
        dropped = apply_edge_filter_to_matches(
            [{"start_idx": 0, "end_idx": 4, "matched_states": "LLMM"}],
            code="sz000001",
            raw_zones=raw,
            closes=soft,
            dates=dates,
            edges=edges,
        )
        self.assertEqual(dropped, [])

    def test_via_h_has_no_adjacent_l_m(self):
        # 原始串 L H M：无相邻 L→M，即使 H 日涨停也不过
        raw = list("LHM")
        closes = [10.0, 11.0, 11.2]
        dates = ["2024-01-01", "2024-01-02", "2024-01-03"]
        kept = apply_edge_filter_to_matches(
            [{"start_idx": 0, "end_idx": 3, "matched_states": "LHM"}],
            code="sz000001",
            raw_zones=raw,
            closes=closes,
            dates=dates,
            edges=[{"from": "L", "to": "M", "when": "limit_up"}],
        )
        self.assertEqual(kept, [])

    def test_any_of_multiple_same_edge(self):
        # L M L M：两次 L→M，第二次涨停即可
        raw = list("LMLM")
        closes = [10.0, 10.2, 10.1, 11.11]
        dates = [f"2024-01-0{i}" for i in range(1, 5)]
        kept = apply_edge_filter_to_matches(
            [{"start_idx": 0, "end_idx": 4, "matched_states": "LMLM"}],
            code="sz000001",
            raw_zones=raw,
            closes=closes,
            dates=dates,
            edges=[{"from": "L", "to": "M", "when": "limit_up"}],
        )
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["edge_hits"][0]["date"], "2024-01-04")


if __name__ == "__main__":
    unittest.main()
