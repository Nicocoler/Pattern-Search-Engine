# -*- coding: utf-8 -*-
"""M1-01 测试：增量迁移幂等性、校验和保护、scan_runs 幂等键与状态机（T01）。"""

from __future__ import annotations

import unittest
from datetime import date

from backend.app.core import db
from backend.app.pse.common import (
    IdempotencyConflictError,
    InvalidInputError,
    make_auto_request_id,
    make_manual_request_id,
)
from backend.app.pse.migrations import (
    Migration,
    MigrationChecksumError,
    apply_migrations,
    list_applied_migrations,
)
from backend.app.pse.runs import (
    create_or_get_scan_run,
    get_scan_run,
    transition_run_status,
)
from tests.pse_test_db import apply_legacy_init_sql, isolated_test_db, seed_latest_day


class TestPseM101MigrationsAndRuns(unittest.TestCase):
    def test_empty_db_migration_idempotent_and_checksum_guard(self):
        with isolated_test_db("m101_empty"):
            applied1 = apply_migrations(up_to="0001_pse_scan_runs")
            self.assertEqual(applied1, ["0001_pse_scan_runs"])

            applied2 = apply_migrations(up_to="0001_pse_scan_runs")
            self.assertEqual(applied2, [])

            migs = list_applied_migrations()
            self.assertEqual([m["migration_key"] for m in migs], ["0001_pse_scan_runs"])

            tampered = (Migration(key="0001_pse_scan_runs", sql="SELECT 1;"),)
            with self.assertRaises(MigrationChecksumError):
                apply_migrations(migrations=tampered)

    def test_legacy_db_migration_preserves_existing_rows(self):
        with isolated_test_db("m101_legacy"):
            with db.db_conn() as conn:
                apply_legacy_init_sql(conn)
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO stocks (code, name) VALUES ('sz000001', '平安银行');"
                    )
                    cur.execute(
                        """
                        INSERT INTO boll_patterns (id, name, regex, period)
                        VALUES ('p1', '测试编排', 'L+M+', 'daily');
                        """
                    )
                conn.commit()

            apply_migrations(up_to="0001_pse_scan_runs")
            apply_migrations(up_to="0001_pse_scan_runs")

            with db.db_cursor(dict_cursor=True) as (_conn, cur):
                cur.execute("SELECT COUNT(*) AS c FROM stocks;")
                self.assertEqual(cur.fetchone()["c"], 1)
                cur.execute("SELECT COUNT(*) AS c FROM boll_patterns;")
                self.assertEqual(cur.fetchone()["c"], 1)

    def test_scan_runs_idempotency_and_state_machine(self):
        with isolated_test_db("m101_runs"):
            apply_migrations(up_to="0001_pse_scan_runs")

            seed_latest_day(date(2026, 12, 16))
            req_id = make_auto_request_id("sync-2026-12-16-01")
            r1, created1 = create_or_get_scan_run(
                request_id=req_id,
                origin="daemon",
                purpose="formal",
                trade_date=date(2026, 12, 16),
            )
            self.assertTrue(created1)
            self.assertEqual(r1["status"], "queued")
            self.assertEqual(r1["counts"]["pool"], 0)

            # 同键同体复用
            r2, created2 = create_or_get_scan_run(
                request_id=req_id,
                origin="daemon",
                purpose="formal",
                trade_date="2026-12-16",
            )
            self.assertFalse(created2)
            self.assertEqual(r2["run_id"], r1["run_id"])

            # 同键异体拒绝
            with self.assertRaises(IdempotencyConflictError):
                create_or_get_scan_run(
                    request_id=req_id,
                    origin="daemon",
                    purpose="formal",
                    trade_date=date(2026, 12, 17),
                )

            # 正式批次仅允许 daily 且禁止 codes 子集
            with self.assertRaises(InvalidInputError):
                create_or_get_scan_run(
                    request_id=make_manual_request_id("00000000-0000-0000-0000-000000000001"),
                    origin="manual",
                    purpose="formal",
                    trade_date=date(2026, 12, 16),
                    period="weekly",
                )
            with self.assertRaises(InvalidInputError):
                create_or_get_scan_run(
                    request_id=make_manual_request_id("00000000-0000-0000-0000-000000000002"),
                    origin="manual",
                    purpose="formal",
                    trade_date=date(2026, 12, 16),
                    codes=["sz000001"],
                )

            # 状态机合法与非法迁移
            run_id = int(r1["run_id"])
            running = transition_run_status(run_id, "running")
            self.assertEqual(running["status"], "running")
            self.assertEqual(running["version"], 2)

            with self.assertRaises(InvalidInputError):
                transition_run_status(run_id, "published")

            ready = transition_run_status(run_id, "ready", counts={"pool": 10, "ok": 10})
            self.assertEqual(ready["status"], "ready")
            self.assertEqual(ready["counts"]["pool"], 10)

            failed = transition_run_status(run_id, "failed", error="模拟失败", finished=True)
            self.assertEqual(failed["status"], "failed")
            self.assertIsNotNone(failed["finished_at"])

            # 终态不可再迁移
            with self.assertRaises(InvalidInputError):
                transition_run_status(run_id, "running")

            # 事务回滚测试：未提交写入不可见
            with db.db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO pse_scan_runs (
                            request_id, request_hash, origin, purpose, scope,
                            trade_date, period, window_bars, end_within, status
                        ) VALUES ('rollback-key', 'h', 'manual', 'research', 'research_1',
                                  '2026-12-16', 'daily', 60, 3, 'queued');
                        """
                    )
                conn.rollback()
            self.assertEqual(get_scan_run(run_id)["run_id"], r1["run_id"])
            with db.db_cursor(dict_cursor=True) as (_conn, cur):
                cur.execute("SELECT COUNT(*) AS c FROM pse_scan_runs WHERE request_id = 'rollback-key';")
                self.assertEqual(cur.fetchone()["c"], 0)


if __name__ == "__main__":
    unittest.main()
