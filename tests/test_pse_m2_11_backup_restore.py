# -*- coding: utf-8 -*-
"""M2-11 测试：备份与恢复扩展至评价、修订、操作日志、复看计划与偏好（T10）。"""

from __future__ import annotations

import json
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.core import db
from backend.app.core.config import settings
from backend.app.main import app
from backend.app.pse.migrations import apply_migrations
from backend.app.pse.runner import run_post_sync_pse_scan
from scripts.pse_backup_verify import (
    export_pse_m1_bundle,
    restore_pse_m1_bundle,
    verify_pse_m1_bundle,
)
from tests.pse_test_db import apply_legacy_init_sql, isolated_test_db


def _seed(conn, end_day: date) -> date:
    cal: list[date] = []
    d = end_day - timedelta(days=120)
    while len(cal) < 65:
        if d.weekday() < 5:
            cal.append(d)
        d += timedelta(days=1)
    with conn.cursor() as cur:
        cur.execute("INSERT INTO stocks (code, name, is_st, is_suspended) VALUES ('sz000001', '平安银行', false, false);")
        cur.execute(
            "INSERT INTO boll_patterns (id, name, regex, min_total_days, enabled, period) VALUES ('p_all', '测试', '[LMHU]+', 3, true, 'daily');"
        )
        for idx, day in enumerate(cal):
            base = 10.0 + (idx % 8) * 0.2
            cur.execute(
                "INSERT INTO daily_bars (code, date, open, high, low, close, volume, amount, factor) VALUES ('sz000001', %s, %s, %s, %s, %s, 1000, 10000, 1.0);",
                (day, base, base + 0.3, base - 0.2, base + 0.1),
            )
    conn.commit()
    return cal[-1]


class TestPseM211BackupRestore(unittest.TestCase):
    def test_m2_backup_restore_and_continue_review(self):
        with isolated_test_db("m211_src"):
            with db.db_conn() as conn:
                apply_legacy_init_sql(conn)
                td = _seed(conn, date(2026, 12, 18))
            apply_migrations()
            with patch.object(settings, "PSE_PUBLICATION_ENABLED", True):
                run_post_sync_pse_scan(f"daily_sync:{td.isoformat()}", origin="daemon", trade_date=td)
            client = TestClient(app)
            task = client.get(f"/api/pse/v1/reviews?target_date={td.isoformat()}").json()["data"]["items"][0]
            client.patch("/api/pse/v1/preferences", json={
                "op_id": "50000000-0000-0000-0000-000000000001",
                "expected_version": 1,
                "auto_near": True,
                "blind": True,
            })
            r = client.post(f"/api/pse/v1/reviews/{task['task_id']}/actions", json={
                "op_id": "50000000-0000-0000-0000-000000000002",
                "expected_version": task["version"],
                "target_date": task["target_date"],
                "code": task["code"],
                "candidate_id": task["candidate_id"],
                "evidence_id": task["evidence_id"],
                "client": "web",
                "action": "rate",
                "grade": "near",
                "note": "待观察",
            })
            self.assertEqual(r.status_code, 200)
            with db.db_conn() as conn:
                bundle = export_pse_m1_bundle(conn, include_m2=True)
                bundle_json = json.dumps(bundle, ensure_ascii=False)

        with isolated_test_db("m211_dst"):
            apply_migrations()
            loaded = json.loads(bundle_json)
            with db.db_conn() as conn:
                restore_pse_m1_bundle(conn, loaded)
                check = verify_pse_m1_bundle(conn, loaded)
            self.assertTrue(check["ok"], f"M2 恢复校验失败: {check['mismatches']}")
            self.assertEqual(check["counts"]["pse_review_samples"], 1)
            self.assertEqual(check["counts"]["pse_review_revisions"], 1)
            self.assertEqual(check["counts"]["pse_review_followups"], 1)
            self.assertEqual(check["counts"]["pse_review_preferences"], 1)


if __name__ == "__main__":
    unittest.main()
