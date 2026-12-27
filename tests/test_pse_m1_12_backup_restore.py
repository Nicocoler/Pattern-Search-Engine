# -*- coding: utf-8 -*-
"""M1-12 测试：独立副本备份恢复与摘要核对（T10）。"""

from __future__ import annotations

import json
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from backend.app.core import db
from backend.app.core.config import settings
from backend.app.pse.migrations import apply_migrations
from backend.app.pse.replay import build_replay_bars
from backend.app.pse.runner import run_post_sync_pse_scan
from scripts.pse_backup_verify import (
    export_pse_m1_bundle,
    restore_pse_m1_bundle,
    verify_pse_m1_bundle,
)
from tests.pse_test_db import apply_legacy_init_sql, isolated_test_db


def _seed_src_db(conn, end_day: date) -> date:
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


class TestPseM112BackupRestore(unittest.TestCase):
    def test_t10_backup_restore_and_checksum_verify(self):
        # 1. 在源隔离库生成真实批次、候选、快照、冻结证据与任务并导出
        with isolated_test_db("m112_src"):
            with db.db_conn() as conn:
                apply_legacy_init_sql(conn)
                td = _seed_src_db(conn, date(2026, 12, 16))
            apply_migrations()
            with patch.object(settings, "PSE_PUBLICATION_ENABLED", True):
                run = run_post_sync_pse_scan(f"daily_sync:{td.isoformat()}", origin="daemon", trade_date=td)
            self.assertEqual(run["status"], "published")
            with db.db_conn() as conn:
                bundle = export_pse_m1_bundle(conn)
                # 通过 JSON 往返模拟落盘与重新读取
                bundle_json = json.dumps(bundle, ensure_ascii=False)
                ev_id = int(bundle["tables"]["pse_market_evidence"][0]["id"])
                orig_bars = build_replay_bars(ev_id, period="daily", view="as_of")["bars"]

        # 2. 在全新的目标隔离库恢复并核对全部表行数、摘要与重放结果
        with isolated_test_db("m112_dst"):
            apply_migrations()
            loaded_bundle = json.loads(bundle_json)
            with db.db_conn() as conn:
                restore_pse_m1_bundle(conn, loaded_bundle)
                check = verify_pse_m1_bundle(conn, loaded_bundle)
            self.assertTrue(check["ok"], f"恢复校验失败: {check['mismatches']}")
            self.assertEqual(check["counts"]["pse_daily_heads"], 1)
            self.assertEqual(check["counts"]["pse_scan_candidates"], 1)
            self.assertEqual(check["counts"]["pse_review_tasks"], 1)

            restored_bars = build_replay_bars(ev_id, period="daily", view="as_of")["bars"]
            self.assertEqual(orig_bars, restored_bars)


if __name__ == "__main__":
    unittest.main()
