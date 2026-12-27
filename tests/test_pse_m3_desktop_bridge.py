# -*- coding: utf-8 -*-
"""M3 桌面复盘助手测试：独立板块同步/对账、防错股握手（含迟到响应丢弃）与并发幂等（M3.1～M3.4）。"""

from __future__ import annotations

import unittest
from datetime import date, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import tdx_bridge
from backend.app.core import db
from backend.app.core.config import settings
from backend.app.main import app
from backend.app.pse.desktop_bridge import FocusHandshakeState, reconcile_block_codes
from backend.app.pse.migrations import apply_migrations
from backend.app.pse.runner import run_post_sync_pse_scan
from tests.pse_test_db import apply_legacy_init_sql, isolated_test_db


def _seed(conn, end_day: date) -> date:
    cal: list[date] = []
    d = end_day - timedelta(days=120)
    while len(cal) < 65:
        if d.weekday() < 5:
            cal.append(d)
        d += timedelta(days=1)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO boll_patterns (id, name, regex, min_total_days, enabled, period) VALUES ('p_all', '测试', '[LMHU]+', 3, true, 'daily');"
        )
        for i, code in enumerate(["sz000001", "sz000002", "sh600000"]):
            cur.execute("INSERT INTO stocks (code, name, is_st, is_suspended) VALUES (%s, %s, false, false);", (code, f"股{i}"))
            for idx, day in enumerate(cal):
                base = 10.0 + i + (idx % 8) * 0.2
                cur.execute(
                    "INSERT INTO daily_bars (code, date, open, high, low, close, volume, amount, factor) VALUES (%s, %s, %s, %s, %s, %s, 1000, 10000, 1.0);",
                    (code, day, base, base + 0.3, base - 0.2, base + 0.1),
                )
    conn.commit()
    return cal[-1]


class TestPseM3DesktopBridge(unittest.TestCase):
    def test_m3_3_acceptance_mismatch_and_late_response_dropped(self):
        # 05 验收案例：网页选择 A，通达信仍显示 B -> 禁止快捷提交；
        # 随后改选 C，A 的迟到响应不得改变当前任务。
        hs = FocusHandshakeState()
        s1 = hs.select_task(task_id="1", code="sz000001", target_date="2026-12-18", expected_version=1)
        self.assertEqual(s1["link_state"], "switching")
        self.assertFalse(s1["can_submit_shortcut"])

        r_mis = hs.report_observed(request_seq=s1["request_seq"], observed_code="sz000002")
        self.assertEqual(r_mis["link_state"], "mismatch")
        self.assertFalse(r_mis["can_submit_shortcut"])

        # 改选 C
        s2 = hs.select_task(task_id="3", code="sh600000", target_date="2026-12-18", expected_version=1)
        self.assertEqual(s2["expected_code"], "sh600000")

        # A 的迟到确认响应到达 -> 必须丢弃，不得改写 C
        r_late = hs.report_observed(request_seq=s1["request_seq"], observed_code="sz000001")
        self.assertTrue(r_late["ignored"])
        self.assertEqual(hs.snapshot()["task_id"], "3")
        self.assertEqual(hs.snapshot()["expected_code"], "sh600000")

        # 无法读取代码 -> manual_confirm；人工确认后才允许提交
        r_un = hs.report_observed(request_seq=s2["request_seq"], status="unreadable")
        self.assertEqual(r_un["link_state"], "manual_confirm")
        self.assertFalse(r_un["can_submit_shortcut"])
        r_mc = hs.report_observed(request_seq=s2["request_seq"], manual_confirmed=True)
        self.assertEqual(r_mc["link_state"], "confirmed")
        self.assertTrue(r_mc["can_submit_shortcut"])

    def test_m3_1_block_sync_reconcile_and_m3_4_concurrent_conflict(self):
        self.assertTrue(
            reconcile_block_codes(["sz000001", "sz000002", "sz000001"], ["sz000001", "sz000002"])["in_sync"]
        )
        rep = reconcile_block_codes(["sz000001", "sz000002"], ["sz000001", "sz000001", "sh600000"])
        self.assertFalse(rep["in_sync"])
        self.assertEqual(rep["missing_in_block"], ["sz000002"])
        self.assertEqual(rep["extra_in_block"], ["sh600000"])
        self.assertEqual(rep["actual_duplicates"], 1)

        with isolated_test_db("m3_bridge"):
            with db.db_conn() as conn:
                apply_legacy_init_sql(conn)
                td = _seed(conn, date(2026, 12, 18))
            apply_migrations()
            with patch.object(settings, "PSE_PUBLICATION_ENABLED", True):
                run_post_sync_pse_scan(f"daily_sync:{td.isoformat()}", origin="daemon", trade_date=td)

            client = TestClient(app)
            # L1 独立板块预览与推送（不修改任何用户自建板块）
            prev = client.get(f"/api/pse/v1/desktop/blocks/preview?kind=pending&target_date={td.isoformat()}").json()["data"]
            self.assertEqual(prev["block_name"], "PSE待看")
            self.assertEqual(prev["code_count"], 3)

            push = client.post("/api/pse/v1/desktop/blocks/push", json={"kind": "new", "target_date": td.isoformat()}).json()["data"]
            self.assertTrue(push["pushed"])
            self.assertEqual(push["block_name"], "PSE新增")
            job = tdx_bridge.peek_job()
            self.assertIsNotNone(job)
            self.assertEqual(job["block_name"], "PSE新增")
            tdx_bridge.ack_job(job["id"])

            # 对账接口
            rec = client.post("/api/pse/v1/desktop/blocks/reconcile", json={
                "kind": "pending",
                "target_date": td.isoformat(),
                "actual_codes": prev["codes"],
            }).json()["data"]
            self.assertTrue(rec["in_sync"])

            # M3.4 断线重试幂等 + 并发改评版本冲突不静默覆盖
            task = client.get(f"/api/pse/v1/reviews?target_date={td.isoformat()}").json()["data"]["items"][0]
            op_retry = "60000000-0000-0000-0000-000000000001"
            r1 = client.post(f"/api/pse/v1/reviews/{task['task_id']}/actions", json={
                "op_id": op_retry,
                "expected_version": task["version"],
                "target_date": task["target_date"],
                "code": task["code"],
                "candidate_id": task["candidate_id"],
                "evidence_id": task["evidence_id"],
                "client": "desktop",
                "action": "rate",
                "grade": "good",
            })
            self.assertEqual(r1.status_code, 200)
            # 重连重发相同 op_id 仅生效一次
            r2 = client.post(f"/api/pse/v1/reviews/{task['task_id']}/actions", json={
                "op_id": op_retry,
                "expected_version": task["version"],
                "target_date": task["target_date"],
                "code": task["code"],
                "candidate_id": task["candidate_id"],
                "evidence_id": task["evidence_id"],
                "client": "desktop",
                "action": "rate",
                "grade": "good",
            })
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r1.json()["data"]["revision_id"], r2.json()["data"]["revision_id"])

            # 另一个客户端用旧版本并发提交 -> 409 VERSION_CONFLICT，不静默覆盖
            r_stale = client.post(f"/api/pse/v1/reviews/{task['task_id']}/actions", json={
                "op_id": "60000000-0000-0000-0000-000000000002",
                "expected_version": task["version"],
                "target_date": task["target_date"],
                "code": task["code"],
                "candidate_id": task["candidate_id"],
                "evidence_id": task["evidence_id"],
                "client": "web",
                "action": "rate",
                "grade": "reject",
            })
            self.assertEqual(r_stale.status_code, 409)
            self.assertEqual(r_stale.json()["error"]["code"], "VERSION_CONFLICT")


if __name__ == "__main__":
    unittest.main()
