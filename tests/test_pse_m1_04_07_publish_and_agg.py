# -*- coding: utf-8 -*-
"""M1-04 / M1-05 / M1-06 / M1-07 测试：聚合排序、跨日识别、重扫对账与发布事务并发（T03~T07）。"""

from __future__ import annotations

import unittest
from datetime import date

from backend.app.core import db
from backend.app.pse.aggregation import (
    aggregate_candidates,
    classify_cross_day_candidates,
    plan_same_day_reconciliation,
    recent_end_dates_as_of,
    select_previous_trading_day,
)
from backend.app.pse.common import InvalidInputError, StaleRunError, make_manual_request_id
from backend.app.pse.evidence import save_market_evidence
from backend.app.pse.members import upsert_raw_matches, upsert_scan_members
from backend.app.pse.migrations import apply_migrations
from backend.app.pse.publisher import publish_scan_run
from backend.app.pse.runs import create_or_get_scan_run, get_scan_run, transition_run_status
from backend.app.pse.snapshots import save_pattern_snapshots
from tests.pse_test_db import isolated_test_db, seed_latest_day


def _make_ready_run(
    op_uuid: str,
    trade_date: date,
    *,
    members: list[dict],
    matches_by_code: dict[str, list[dict]] | None = None,
    patterns: list[dict] | None = None,
) -> tuple[int, dict[str, int]]:
    seed_latest_day(trade_date)
    r, _ = create_or_get_scan_run(
        request_id=make_manual_request_id(op_uuid),
        origin="manual",
        purpose="formal",
        trade_date=trade_date,
    )
    run_id = int(r["run_id"])
    transition_run_status(run_id, "running")
    pats = patterns if patterns is not None else [
        {"id": "p1", "name": "编排1", "regex": "L+M+", "period": "daily"},
        {"id": "p2", "name": "编排2", "regex": "M+H+", "period": "daily"},
    ]
    snaps = save_pattern_snapshots(run_id, pats, period="daily") if pats else {}
    upsert_scan_members(run_id, members)
    ev_ids: dict[str, int] = {}
    for m in members:
        if m["outcome"] != "ok":
            continue
        code = m["code"]
        ev = save_market_evidence(
            code=code,
            as_of=trade_date,
            from_date=trade_date,
            payload={"schema_version": 1, "bars": [{"date": trade_date.isoformat(), "open": 10, "high": 10.5, "low": 9.8, "close": 10.2, "volume": 100}]},
        )
        ev_ids[code] = int(ev["id"])
    if matches_by_code:
        for code, ms in matches_by_code.items():
            upsert_raw_matches(
                run_id,
                code,
                ms,
                snapshot_map=snaps,
                eligible_end_dates={trade_date},
            )
    transition_run_status(run_id, "ready")
    return run_id, ev_ids


class TestPseAggregationAndReconciliation(unittest.TestCase):
    def test_t05_dedup_eligible_and_stable_ranking(self):
        # 同股：82、91、空分、过期 99（eligible=False）
        raw = [
            {"id": 1, "code": "sz000001", "pattern_key": "p1", "end_date": date(2026, 12, 16), "eligible": True, "score": 82.0},
            {"id": 2, "code": "sz000001", "pattern_key": "p2", "end_date": date(2026, 12, 15), "eligible": True, "score": 91.0},
            {"id": 3, "code": "sz000001", "pattern_key": "p3", "end_date": date(2026, 12, 16), "eligible": True, "score": None},
            {"id": 4, "code": "sz000001", "pattern_key": "p4", "end_date": date(2026, 12, 10), "eligible": False, "score": 99.0},
            # 并列 91 分：end_date 较近者优先；同日按 code 升序
            {"id": 5, "code": "sh600001", "pattern_key": "p1", "end_date": date(2026, 12, 16), "eligible": True, "score": 91.0},
            {"id": 6, "code": "sh600000", "pattern_key": "p1", "end_date": date(2026, 12, 16), "eligible": True, "score": 91.0},
            # 空分股排最后
            {"id": 7, "code": "sz000002", "pattern_key": "p1", "end_date": date(2026, 12, 16), "eligible": True, "score": None},
        ]
        agg = aggregate_candidates(raw)
        self.assertEqual([c["code"] for c in agg], ["sh600000", "sh600001", "sz000001", "sz000002"])
        sz1 = next(c for c in agg if c["code"] == "sz000001")
        self.assertEqual(sz1["score"], 91.0)
        self.assertEqual(sz1["best_match_id"], 2)
        self.assertEqual(sz1["match_count"], 3)
        self.assertEqual([c["rank_all"] for c in agg], [1, 2, 3, 4])

    def test_recent_end_dates_bounded_by_trade_date(self):
        cal = [date(2026, 12, 11), date(2026, 12, 14), date(2026, 12, 15), date(2026, 12, 16), date(2026, 12, 17)]
        self.assertEqual(
            recent_end_dates_as_of(cal, date(2026, 12, 15), end_within=3),
            [date(2026, 12, 15), date(2026, 12, 14), date(2026, 12, 11)],
        )

    def test_t06_cross_day_and_gap_classification(self):
        # 缺日历 -> 不可猜前一交易日
        prev_d, err = select_previous_trading_day(None, date(2026, 12, 14))
        self.assertIsNone(prev_d)
        self.assertEqual(err, "missing_calendar")

        # 首次建库 -> initial
        res_init = classify_cross_day_candidates(
            [{"code": "sz000001", "rank_all": 1, "match_count": 1, "pattern_keys": ["p1"]}],
            has_any_prior_history=False,
            prev_trade_date=None,
            prev_run_id=None,
            prev_candidates_by_code=None,
            earlier_codes=set(),
        )
        self.assertEqual(res_init["baseline_mode"], "initial")
        self.assertEqual(res_init["candidates"][0]["status"], "initial")

        # 有历史但缺前日发布 -> gap
        res_gap = classify_cross_day_candidates(
            [{"code": "sz000001", "rank_all": 1, "match_count": 1, "pattern_keys": ["p1"]}],
            has_any_prior_history=True,
            prev_trade_date=date(2026, 12, 15),
            prev_run_id=None,
            prev_candidates_by_code=None,
            earlier_codes={"sz000001"},
        )
        self.assertEqual(res_gap["baseline_mode"], "gap")
        self.assertEqual(res_gap["candidates"][0]["status"], "gap")

        # 正常跨日：昨 B,C，更早 A；今 A,C,D -> A returning, C continuing, D first, B exited
        res_cmp = classify_cross_day_candidates(
            [
                {"code": "sz000001", "rank_all": 1, "match_count": 1, "pattern_keys": ["p1"]},  # A
                {"code": "sz000003", "rank_all": 2, "match_count": 2, "pattern_keys": ["p1", "p2"]},  # C
                {"code": "sz000004", "rank_all": 3, "match_count": 1, "pattern_keys": ["p2"]},  # D
            ],
            has_any_prior_history=True,
            prev_trade_date=date(2026, 12, 14),
            prev_run_id=10,
            prev_candidates_by_code={
                "sz000002": {"pattern_keys": ["p1"]},  # B exited
                "sz000003": {"pattern_keys": ["p1"]},  # C continuing + p2 added
            },
            earlier_codes={"sz000001"},
        )
        by_code = {c["code"]: c for c in res_cmp["candidates"]}
        self.assertEqual(by_code["sz000001"]["status"], "returning")
        self.assertEqual(by_code["sz000003"]["status"], "continuing")
        self.assertEqual(by_code["sz000003"]["flags"]["added_patterns"], ["p2"])
        self.assertEqual(by_code["sz000004"]["status"], "first")
        self.assertEqual(res_cmp["exited_codes"], ["sz000002"])

    def test_t07_reconciliation_plan_and_idempotency(self):
        new_cands = [
            {"id": 101, "code": "a", "evidence_id": 1, "status": "first", "rank_new": 1, "rank_all": 1},
            {"id": 102, "code": "b", "evidence_id": 2, "status": "continuing", "rank_new": None, "rank_all": 2},
            {"id": 103, "code": "c", "evidence_id": 3, "status": "first", "rank_new": 2, "rank_all": 3},
            {"id": 104, "code": "d", "evidence_id": 4, "status": "returning", "rank_new": 3, "rank_all": 4},
        ]
        existing_tasks = [
            {"id": 1, "code": "a", "candidate_id": 11, "evidence_id": 1, "sources": ["first"], "state": "pending", "position": 1},
            {"id": 2, "code": "c", "candidate_id": 12, "evidence_id": 3, "sources": ["first"], "state": "rated", "position": 2},
            {"id": 3, "code": "e", "candidate_id": 13, "evidence_id": 5, "sources": ["first"], "state": "pending", "position": 3},
            {"id": 4, "code": "f", "candidate_id": None, "evidence_id": 6, "sources": ["followup"], "state": "pending", "position": 0},
            {"id": 5, "code": "d", "candidate_id": 14, "evidence_id": 4, "sources": ["returning"], "state": "withdrawn", "position": 4},
        ]
        plan = plan_same_day_reconciliation(new_cands, existing_tasks)
        self.assertEqual([x["code"] for x in plan["add"]], ["b"])  # continuing also enters daily review
        self.assertEqual(plan["add"][0]["sources"], ["continuing"])
        self.assertEqual(plan["add"][0]["position"], 5)  # max_rank_new(3) + rank_all(2)
        self.assertEqual([x["code"] for x in plan["rebind"]], ["a"])
        self.assertEqual([x["code"] for x in plan["restore"]], ["d"])
        self.assertEqual([x["code"] for x in plan["withdraw"]], ["e"])
        self.assertEqual({x["code"] for x in plan["keep"]}, {"c", "f"})

        # withdrawn 的 continuing 重扫后仍可恢复为 pending，且排在新增之后
        plan_restore = plan_same_day_reconciliation(
            [{"id": 201, "code": "b", "evidence_id": 2, "status": "continuing", "rank_new": None, "rank_all": 2}],
            [{"id": 9, "code": "b", "candidate_id": 199, "evidence_id": 2, "sources": ["continuing"], "state": "withdrawn", "position": 2}],
        )
        self.assertEqual([x["code"] for x in plan_restore["restore"]], ["b"])
        self.assertEqual(plan_restore["restore"][0]["state"], "pending")
        self.assertEqual(plan_restore["restore"][0]["sources"], ["continuing"])


class TestPsePublishTransaction(unittest.TestCase):
    def test_publish_integrity_rollback_and_multi_day_flow(self):
        with isolated_test_db("m104_pub"):
            apply_migrations()  # 含 0006_pse_review_tasks
            cal = [
                date(2026, 12, 11),  # 周五
                date(2026, 12, 14),  # 周一
                date(2026, 12, 15),  # 周二
                date(2026, 12, 16),  # 周三
            ]
            members_ab = [
                {"code": "sz000001", "name": "A", "outcome": "ok"},
                {"code": "sz000002", "name": "B", "outcome": "ok"},
                {"code": "sz000003", "name": "C", "outcome": "ok"},
                {"code": "sz000004", "name": "D", "outcome": "ok"},
            ]

            # 1. 错误批次不可发布（T03）
            err_run, err_ev = _make_ready_run(
                "30000000-0000-0000-0000-000000000001",
                date(2026, 12, 11),
                members=[{"code": "sz000001", "name": "A", "outcome": "error", "reason": "超时"}],
            )
            with self.assertRaises(InvalidInputError):
                publish_scan_run(err_run, evidence_ids_by_code=err_ev, trading_calendar=cal)

            # 2. 周五发布 A, B（initial）
            fri_run, fri_ev = _make_ready_run(
                "30000000-0000-0000-0000-000000000002",
                date(2026, 12, 11),
                members=members_ab,
                matches_by_code={
                    "sz000001": [{"pattern_id": "p1", "start_date": date(2026, 12, 8), "end_date": date(2026, 12, 11), "matched_states": "LM", "score": 80}],
                    "sz000002": [{"pattern_id": "p1", "start_date": date(2026, 12, 8), "end_date": date(2026, 12, 11), "matched_states": "LM", "score": 85}],
                },
            )
            # 故障注入测试：完全回滚，不触发 on_published，批次仍为 ready
            cb_called = []
            with self.assertRaises(RuntimeError):
                publish_scan_run(
                    fri_run,
                    evidence_ids_by_code=fri_ev,
                    trading_calendar=cal,
                    inject_fault=lambda stage: (_ for _ in ()).throw(RuntimeError("boom")) if stage == "after_publication" else None,
                    on_published=lambda info: cb_called.append(info),
                )
            self.assertEqual(cb_called, [])
            self.assertEqual(get_scan_run(fri_run)["status"], "ready")

            # 正式重试发布成功
            res_fri = publish_scan_run(
                fri_run,
                evidence_ids_by_code=fri_ev,
                trading_calendar=cal,
                on_published=lambda info: cb_called.append(info),
            )
            self.assertEqual(res_fri["status"], "published")
            self.assertEqual(res_fri["baseline_mode"], "initial")
            self.assertEqual(len(cb_called), 1)
            self.assertEqual(res_fri["tasks"]["add"], 2)

            # 3. 周一发布 B(双编排), C(首次)
            mon_run1, mon_ev1 = _make_ready_run(
                "30000000-0000-0000-0000-000000000003",
                date(2026, 12, 14),
                members=members_ab,
                matches_by_code={
                    "sz000002": [
                        {"pattern_id": "p1", "start_date": date(2026, 12, 10), "end_date": date(2026, 12, 14), "matched_states": "LM", "score": 80},
                        {"pattern_id": "p2", "start_date": date(2026, 12, 10), "end_date": date(2026, 12, 14), "matched_states": "MH", "score": 90},
                    ],
                    "sz000003": [{"pattern_id": "p1", "start_date": date(2026, 12, 10), "end_date": date(2026, 12, 14), "matched_states": "LM", "score": 88}],
                },
            )
            # 先创建周一第 2 个批次（模拟并发晚到场景：run2 先发布，run1 晚到应被 superseded）
            mon_run2, mon_ev2 = _make_ready_run(
                "30000000-0000-0000-0000-000000000004",
                date(2026, 12, 14),
                members=members_ab,
                matches_by_code={
                    "sz000002": [
                        {"pattern_id": "p1", "start_date": date(2026, 12, 10), "end_date": date(2026, 12, 14), "matched_states": "LM", "score": 80},
                    ],
                    "sz000003": [{"pattern_id": "p1", "start_date": date(2026, 12, 10), "end_date": date(2026, 12, 14), "matched_states": "LM", "score": 88}],
                    "sz000004": [{"pattern_id": "p2", "start_date": date(2026, 12, 10), "end_date": date(2026, 12, 14), "matched_states": "MH", "score": 77}],
                },
            )
            res_mon2 = publish_scan_run(mon_run2, evidence_ids_by_code=mon_ev2, trading_calendar=cal)
            self.assertEqual(res_mon2["status"], "published")
            self.assertEqual(res_mon2["baseline_id"], str(fri_run))

            # 晚到的 mon_run1 必须被标为 superseded，不覆盖 mon_run2
            with self.assertRaises(StaleRunError):
                publish_scan_run(mon_run1, evidence_ids_by_code=mon_ev1, trading_calendar=cal)
            self.assertEqual(get_scan_run(mon_run1)["status"], "superseded")
            self.assertEqual(get_scan_run(mon_run2)["status"], "published")

            # 4. 周二发布有效零命中（允许发布）
            tue_run, tue_ev = _make_ready_run(
                "30000000-0000-0000-0000-000000000005",
                date(2026, 12, 15),
                members=members_ab,
                matches_by_code={},
            )
            res_tue = publish_scan_run(tue_run, evidence_ids_by_code=tue_ev, trading_calendar=cal)
            self.assertEqual(res_tue["status"], "published")
            self.assertEqual(res_tue["counts"]["candidates"], 0)

            # 5. 周三 A 再出现 -> returning（因为周二是有效空集合）
            wed_run, wed_ev = _make_ready_run(
                "30000000-0000-0000-0000-000000000006",
                date(2026, 12, 16),
                members=members_ab,
                matches_by_code={
                    "sz000001": [{"pattern_id": "p1", "start_date": date(2026, 12, 12), "end_date": date(2026, 12, 16), "matched_states": "LM", "score": 92}],
                },
            )
            res_wed = publish_scan_run(wed_run, evidence_ids_by_code=wed_ev, trading_calendar=cal)
            self.assertEqual(res_wed["baseline_id"], str(tue_run))
            with db.db_cursor(dict_cursor=True) as (_conn, cur):
                cur.execute("SELECT code, status FROM pse_scan_candidates WHERE run_id = %s;", (wed_run,))
                rows = cur.fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["code"], "sz000001")
            self.assertEqual(rows[0]["status"], "returning")


if __name__ == "__main__":
    unittest.main()
