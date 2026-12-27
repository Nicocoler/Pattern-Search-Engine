"""M4.6 旧入口兼容性。只用临时 PostgreSQL、合成行情和进程内桥接队列。"""
from datetime import date
import unittest
from unittest.mock import patch

from backend.app import stock_favorites, tdx_bridge
from backend.app.boll_pattern import favorites
from backend.app.boll_pattern.scanner import BollPatternScanner
from backend.app.core import db
from backend.app.data_center.sync import DataCenterSync
from backend.app.pse.trading_days import sessions_between
from tests.pse_test_db import apply_legacy_init_sql, isolated_test_db


class TestLegacyFlows(unittest.TestCase):
    def test_offline_market_scan_and_favorites(self):
        self.enterContext(isolated_test_db("legacy_flows"))
        days = sessions_between(date(2022, 1, 1), date(2026, 9, 30))
        code = "sz000001"
        with db.db_conn() as conn:
            apply_legacy_init_sql(conn)
            with conn.cursor() as cur:
                cur.execute("INSERT INTO stocks(code,name,is_st,is_suspended) VALUES (%s,'测试',false,false)", (code,))
                cur.execute("""
                    INSERT INTO daily_bars(code,date,open,high,low,close,volume,amount,factor)
                    SELECT %s,d,10,12,9,10+(i %% 13)*0.1,1000,10000,1
                    FROM unnest(%s::date[]) WITH ORDINALITY AS cal(d,i)
                """, (code, days))
                for period in ("daily", "weekly", "monthly"):
                    cur.execute("""
                        INSERT INTO boll_patterns(id,name,regex,min_total_days,enabled,period)
                        VALUES (%s,%s,'[LMHU]+',3,true,%s)
                    """, ("p_" + period, period, period))
            conn.commit()
        sync = DataCenterSync()
        with patch.object(sync, "fetch_with_retry") as fetch:
            self.assertTrue(sync.sync_single_stock_daily_bars(
                code, expected_latest=sync.calendar_expected_latest(date(2026, 10, 5)),
            ))
            fetch.assert_not_called()
        scanner = BollPatternScanner()
        for period in ("daily", "weekly", "monthly"):
            with self.subTest(period=period):
                result = scanner.run_scan(codes=[code], period=period, scan_date=days[-1], max_workers=1)
                self.assertEqual((result["scanned"], result["errors"]), (1, 0))
                self.assertGreater(result["match_rows_upserted"], 0)
        stock_favorites.ensure_stock_favorite_table()
        stock_favorites.add_stock_favorite(code=code, name="测试")
        self.assertEqual(stock_favorites.list_stock_favorite_codes(), [code])
        self.assertTrue(stock_favorites.delete_stock_favorite(code))
        item = favorites.add_favorite({
            "code": code, "pattern_id": "p_daily", "start_date": days[-3], "end_date": days[-1],
            "pattern_name": "测试", "matched_states": "MMM", "scan_date": days[-1], "window_days": 60,
        })
        self.assertEqual(favorites.list_favorites()[1], 1)
        self.assertTrue(favorites.delete_favorite(item["id"]))

    def test_bridge_memory_queue_only(self):
        with patch.object(tdx_bridge, "_pending", None):
            job = tdx_bridge.push_job(["sz000001", "sz000001", "sh600000"])
            self.assertEqual(tdx_bridge.peek_job()["code_count"], 2)
            self.assertTrue(tdx_bridge.ack_job(job["id"]))
            self.assertIsNone(tdx_bridge.peek_job())
