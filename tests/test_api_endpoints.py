# -*- coding: utf-8 -*-
"""
Pattern Search Engine (PSE) - FastAPI 核心接口微服务 TDD 单元测试与端到端联调
"""

import unittest
from fastapi.testclient import TestClient
import psycopg2

from tests.pse_test_db import apply_legacy_init_sql, isolated_test_db
from backend.app.main import app

class TestAPIEndpoints(unittest.TestCase):

    def setUp(self):
        """
        初始化 FastAPI 测试客户端，并注入所需的基本面股票。
        """
        self.client = TestClient(app)
        self.db_url, _ = self.enterContext(isolated_test_db("legacy_api"))
        conn = psycopg2.connect(self.db_url)
        try:
            apply_legacy_init_sql(conn)
        finally:
            conn.close()
        
        # 确保 stocks 表中有万科A和贵州茅台（含拼音首字母，供搜索用例）
        from backend.app.core.pinyin_abbr import ensure_stocks_pinyin_column, name_to_pinyin_abbr

        ensure_stocks_pinyin_column(backfill=False)
        conn = psycopg2.connect(self.db_url)
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO stocks (code, name, name_pinyin_abbr, list_date, board, industry, is_st, is_suspended)
            VALUES 
            ('sz000002', '万科A', %s, '1991-01-29', '主板', '房地产', FALSE, FALSE),
            ('sh600519', '贵州茅台', %s, '2001-08-27', '主板', '白酒', FALSE, FALSE),
            ('sz002028', '思源电气', %s, '2004-08-05', '主板', '电气设备', FALSE, FALSE)
            ON CONFLICT (code) DO UPDATE SET
                name = EXCLUDED.name,
                name_pinyin_abbr = EXCLUDED.name_pinyin_abbr,
                is_st = FALSE,
                is_suspended = FALSE;
        """, (
            name_to_pinyin_abbr("万科A"),
            name_to_pinyin_abbr("贵州茅台"),
            name_to_pinyin_abbr("思源电气"),
        ))
        conn.commit()
        cursor.close()
        conn.close()

    def test_stock_search_and_bars_pct_b(self):
        """验证股票模糊搜索与 bars 返回 pct_b。"""
        res_name = self.client.get("/api/stocks/search", params={"q": "茅台", "limit": 10})
        self.assertEqual(res_name.status_code, 200)
        name_json = res_name.json()
        self.assertTrue(name_json["success"])
        items = name_json["data"]["items"]
        self.assertGreaterEqual(len(items), 1)
        self.assertLessEqual(len(items), 10)
        self.assertTrue(any(i["code"] == "sh600519" for i in items))

        res_code = self.client.get("/api/stocks/search", params={"q": "600519", "limit": 10})
        self.assertEqual(res_code.status_code, 200)
        code_items = res_code.json()["data"]["items"]
        self.assertTrue(any(i["code"] == "sh600519" for i in code_items))

        # search 不应被 /stocks/{symbol} 吞掉
        res_search_as_symbol = self.client.get("/api/stocks/search", params={"q": "万科"})
        self.assertEqual(res_search_as_symbol.status_code, 200)
        self.assertTrue(res_search_as_symbol.json()["success"])

        # 拼音首字母：sydq → 思源电气；wka → 万科A；gzmt → 贵州茅台
        res_py = self.client.get("/api/stocks/search", params={"q": "sydq", "limit": 10})
        self.assertEqual(res_py.status_code, 200)
        py_items = res_py.json()["data"]["items"]
        self.assertTrue(any(i["code"] == "sz002028" for i in py_items), py_items)
        self.assertEqual(py_items[0]["code"], "sz002028")

        res_wka = self.client.get("/api/stocks/search", params={"q": "wka", "limit": 10})
        self.assertTrue(any(i["code"] == "sz000002" for i in res_wka.json()["data"]["items"]))

        res_gzmt = self.client.get("/api/stocks/search", params={"q": "gzmt", "limit": 10})
        self.assertTrue(any(i["code"] == "sh600519" for i in res_gzmt.json()["data"]["items"]))

        # 单字母不启用拼音条件（仍可走名称/代码）
        res_single = self.client.get("/api/stocks/search", params={"q": "s", "limit": 10})
        self.assertEqual(res_single.status_code, 200)
        self.assertTrue(res_single.json()["success"])

        bars_res = self.client.get("/api/stocks/sh600519/bars", params={"lookback_days": 60})
        self.assertEqual(bars_res.status_code, 200)
        bars_json = bars_res.json()
        if bars_json.get("success") and bars_json["data"].get("bars"):
            sample = bars_json["data"]["bars"][-1]
            self.assertIn("pct_b", sample)
            for key in ("dif", "dea", "macd", "k", "d", "j"):
                self.assertIn(key, sample)

if __name__ == "__main__":
    unittest.main()
