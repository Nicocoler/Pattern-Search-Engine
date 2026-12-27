# -*- coding: utf-8 -*-
"""M1-02 与 M1-03 测试：规则快照独立性、周期约束、成员终态、原始命中与行情证据（T02、T03）。"""

from __future__ import annotations

import unittest
from datetime import date, timedelta

import pandas as pd
import psycopg2

from backend.app.core import db
from backend.app.pse.common import InvalidInputError, make_manual_request_id
from backend.app.pse.evidence import (
    build_evidence_payload_from_frame,
    get_market_evidence,
    save_market_evidence,
)
from backend.app.pse.members import list_raw_matches, list_scan_members, upsert_raw_matches, upsert_scan_members
from backend.app.pse.migrations import apply_migrations
from backend.app.pse.runs import create_or_get_scan_run
from backend.app.pse.snapshots import list_pattern_snapshots, save_pattern_snapshots
from tests.pse_test_db import isolated_test_db, seed_latest_day


def _sample_df(end_day: date, days: int = 30) -> pd.DataFrame:
    rows = []
    for i in range(days):
        d = end_day - timedelta(days=days - 1 - i)
        rows.append({
            "date": d,
            "open": 10.0 + i * 0.1,
            "high": 10.5 + i * 0.1,
            "low": 9.8 + i * 0.1,
            "close": 10.2 + i * 0.1,
            "volume": 1000 + i * 10,
            "amount": 10200.0 + i * 100,
            "factor": 1.0,
        })
    return pd.DataFrame(rows)


class TestPseM102And03(unittest.TestCase):
    def test_snapshot_isolation_and_period_check(self):
        with isolated_test_db("m102_snap"):
            apply_migrations(up_to="0003_pse_members_evidence_matches")
            seed_latest_day(date(2026, 12, 16))
            r1, _ = create_or_get_scan_run(
                request_id=make_manual_request_id("11111111-1111-1111-1111-111111111111"),
                origin="manual",
                purpose="formal",
                trade_date=date(2026, 12, 16),
                period="daily",
            )
            run_id = int(r1["run_id"])
            pat = {
                "id": "pat_a",
                "name": "原始编排A",
                "regex": "L+M+H+",
                "period": "daily",
                "min_total_days": 5,
                "zone_thresholds": {"L": [float("-inf"), 0.2], "M": [0.2, 0.65], "H": [0.65, 0.95], "U": [0.95, float("inf")]},
                "denoise_min_len": 1,
                "edges": [{"from": "M", "to": "H", "when": "limit_up"}],
                "indicators": [{"name": "kdj_golden_cross"}],
            }
            snaps = save_pattern_snapshots(run_id, [pat], period="daily")
            self.assertIn("pat_a", snaps)
            orig_digest = snaps["pat_a"]["digest"]

            # 不同周期混入应拒绝
            with self.assertRaises(InvalidInputError):
                save_pattern_snapshots(
                    run_id,
                    [{"id": "pat_w", "name": "周编排", "regex": "L+", "period": "weekly"}],
                    period="daily",
                )

            # 修改内存中配置不影响已保存快照
            pat["name"] = "改名后"
            pat["regex"] = "U+"
            loaded = list_pattern_snapshots(run_id)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["name"], "原始编排A")
            self.assertEqual(loaded[0]["definition"]["regex"], "L+M+H+")
            self.assertEqual(loaded[0]["digest"], orig_digest)

    def test_members_raw_matches_evidence_and_cross_run_fk(self):
        with isolated_test_db("m103_mem"):
            apply_migrations(up_to="0003_pse_members_evidence_matches")
            seed_latest_day(date(2026, 12, 16))
            r1, _ = create_or_get_scan_run(
                request_id=make_manual_request_id("22222222-2222-2222-2222-222222222221"),
                origin="manual",
                purpose="formal",
                trade_date=date(2026, 12, 16),
            )
            seed_latest_day(date(2026, 12, 17))
            r2, _ = create_or_get_scan_run(
                request_id=make_manual_request_id("22222222-2222-2222-2222-222222222222"),
                origin="manual",
                purpose="formal",
                trade_date=date(2026, 12, 17),
            )
            run1 = int(r1["run_id"])
            run2 = int(r2["run_id"])

            snaps1 = save_pattern_snapshots(
                run1,
                [{"id": "p1", "name": "编排1", "regex": "L+M+", "period": "daily"}],
                period="daily",
            )
            save_pattern_snapshots(
                run2,
                [{"id": "p1", "name": "编排1", "regex": "L+M+", "period": "daily"}],
                period="daily",
            )

            upsert_scan_members(run1, [
                {"code": "sz000001", "name": "平安银行", "outcome": "ok"},
                {"code": "sz000002", "name": "万科A", "outcome": "skipped", "reason": "上市不足暖机(12<25)"},
                {"code": "sh600000", "name": "浦发银行", "outcome": "error", "reason": "数据库超时"},
            ])
            self.assertEqual(len(list_scan_members(run1, outcome="skipped")), 1)
            self.assertEqual(len(list_scan_members(run1, outcome="error")), 1)

            # 原始命中：包含过期命中（eligible=False）与合格命中（eligible=True）
            upsert_raw_matches(
                run1,
                "sz000001",
                [
                    {
                        "pattern_id": "p1",
                        "start_date": date(2026, 12, 1),
                        "end_date": date(2026, 12, 10),
                        "matched_states": "LLMMM",
                        "score": 99.0,
                        "score_detail": {"a": 99},
                    },
                    {
                        "pattern_id": "p1",
                        "start_date": date(2026, 12, 10),
                        "end_date": date(2026, 12, 16),
                        "matched_states": "LLMM",
                        "score": 88.5,
                        "score_detail": {"a": 88.5},
                    },
                ],
                snapshot_map=snaps1,
                eligible_end_dates={date(2026, 12, 16), date(2026, 12, 15), date(2026, 12, 14)},
            )
            raw = list_raw_matches(run1, code="sz000001")
            self.assertEqual(len(raw), 2)
            by_end = {m["end_date"]: m for m in raw}
            self.assertFalse(by_end[date(2026, 12, 10)]["eligible"])
            self.assertTrue(by_end[date(2026, 12, 16)]["eligible"])

            # 跨批引用规则快照应被外键拒绝（T01）
            upsert_scan_members(run2, [{"code": "sz000001", "name": "平安银行", "outcome": "ok"}])
            with self.assertRaises(psycopg2.IntegrityError):
                with db.db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO pse_scan_matches (
                                run_id, code, pattern_snapshot_id, start_date, end_date, eligible
                            ) VALUES (%s, 'sz000001', %s, '2026-12-10', '2026-12-16', true);
                            """,
                            (run2, snaps1["p1"]["id"]),
                        )

            # 证据切片严格截断未来数据，并按摘要去重
            df_with_future = _sample_df(date(2026, 12, 20), days=35)
            from_d, payload, digest = build_evidence_payload_from_frame(
                df_with_future, as_of=date(2026, 12, 16),
            )
            self.assertEqual(payload["bars"][-1]["date"], "2026-12-16")
            ev1 = save_market_evidence(
                code="sz000001", as_of=date(2026, 12, 16), from_date=from_d, payload=payload, digest=digest,
            )
            ev2 = save_market_evidence(
                code="sz000001", as_of=date(2026, 12, 16), from_date=from_d, payload=payload, digest=digest,
            )
            self.assertEqual(ev1["evidence_id"], ev2["evidence_id"])
            loaded_ev = get_market_evidence(int(ev1["evidence_id"]))
            self.assertEqual(loaded_ev["digest"], digest)
            self.assertEqual(loaded_ev["mode"], "frozen")


if __name__ == "__main__":
    unittest.main()
