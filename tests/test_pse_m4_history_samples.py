# -*- coding: utf-8 -*-
"""M4 历史形态采集测试：草稿录入、日常统计隔离、精细区间、标签、附件、逐日规则重放与防穿越（M4.1～M4.4）。"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.core import db
from backend.app.core.config import settings
from backend.app.main import app
from backend.app.pse.migrations import apply_migrations
from backend.app.pse.runner import run_post_sync_pse_scan
from tests.pse_test_db import apply_legacy_init_sql, isolated_test_db


def _seed(conn, end_day: date) -> tuple[date, date]:
    cal: list[date] = []
    d = end_day - timedelta(days=120)
    while len(cal) < 65:
        if d.weekday() < 5:
            cal.append(d)
        d += timedelta(days=1)
    with conn.cursor() as cur:
        cur.execute("INSERT INTO stocks (code, name, is_st, is_suspended) VALUES ('sz000001', '平安银行', false, false);")
        cur.execute("INSERT INTO stocks (code, name, is_st, is_suspended) VALUES ('sz000002', '新股不足暖机', false, false);")
        cur.execute(
            "INSERT INTO boll_patterns (id, name, regex, min_total_days, enabled, period) VALUES ('p_all', '全覆盖测试', '[LMHU]+', 3, true, 'daily');"
        )
        for idx, day in enumerate(cal):
            base = 10.0 + (idx % 8) * 0.2
            cur.execute(
                "INSERT INTO daily_bars (code, date, open, high, low, close, volume, amount, factor) VALUES ('sz000001', %s, %s, %s, %s, %s, 1000, 10000, 1.0);",
                (day, base, base + 0.3, base - 0.2, base + 0.1),
            )
        # sz000002 仅给 10 根 K 线，不足暖机
        for idx, day in enumerate(cal[-10:]):
            cur.execute(
                "INSERT INTO daily_bars (code, date, open, high, low, close, volume, amount, factor) VALUES ('sz000002', %s, 10, 10.5, 9.8, 10.2, 1000, 10000, 1.0);",
                (day,),
            )
    conn.commit()
    return cal[-5], cal[-1]


class TestPseM4HistorySamples(unittest.TestCase):
    def test_m4_1_to_m4_4_full_flow(self):
        with tempfile.TemporaryDirectory() as tmp_attach_dir:
            with patch.dict(os.environ, {"PSE_ATTACHMENT_DIR": tmp_attach_dir}):
                with isolated_test_db("m4_samples"):
                    with db.db_conn() as conn:
                        apply_legacy_init_sql(conn)
                        d_start, d_end = _seed(conn, date(2026, 12, 18))
                    apply_migrations()

                    # 先跑一批日常正式扫描，用于验证主动案例不影响日常统计
                    with patch.object(settings, "PSE_PUBLICATION_ENABLED", True):
                        run = run_post_sync_pse_scan(f"daily_sync:{d_end.isoformat()}", origin="daemon", trade_date=d_end)
                    self.assertEqual(run["status"], "published")

                    client = TestClient(app)
                    st_before = client.get(f"/api/pse/v1/stats/daily?target_date={d_end.isoformat()}&scope=workload").json()["data"]

                    # M4.1 草稿允许缺日期
                    r_draft = client.post("/api/pse/v1/samples", json={"code": "sz000001", "note": "待补日期"})
                    self.assertEqual(r_draft.status_code, 201)
                    self.assertEqual(r_draft.json()["data"]["state"], "draft")
                    self.assertIsNone(r_draft.json()["data"]["as_of"])

                    # 录入有效样本（同股可多条）
                    r_s1 = client.post("/api/pse/v1/samples", json={
                        "code": "sz000001",
                        "as_of": d_end.isoformat(),
                        "grade": "perfect",
                        "note": "理想启动",
                    })
                    self.assertEqual(r_s1.status_code, 201)
                    sid1 = r_s1.json()["data"]["sample_id"]
                    self.assertEqual(r_s1.json()["data"]["state"], "active")

                    # 日常统计必须完全不变！
                    st_after = client.get(f"/api/pse/v1/stats/daily?target_date={d_end.isoformat()}&scope=workload").json()["data"]
                    self.assertEqual(st_before, st_after)

                    # M4.2 三个精细区间独立保存
                    r_iv = client.put(f"/api/pse/v1/samples/{sid1}/intervals", json={
                        "intervals": [
                            {"kind": "visible", "start_date": (d_start - timedelta(days=30)).isoformat(), "end_date": d_end.isoformat()},
                            {"kind": "focus", "start_date": d_start.isoformat(), "end_date": d_end.isoformat()},
                            {"kind": "ideal", "start_date": d_start.isoformat(), "end_date": d_end.isoformat()},
                        ]
                    })
                    self.assertEqual(r_iv.status_code, 200)
                    self.assertEqual(len(r_iv.json()["data"]["items"]), 3)

                    # 标签创建与关联
                    r_tag = client.post("/api/pse/v1/tags", json={"name": "中轨拐头"})
                    self.assertEqual(r_tag.status_code, 201)
                    tid = r_tag.json()["data"]["tag_id"]
                    r_st = client.put(f"/api/pse/v1/samples/{sid1}/tags", json={"tag_ids": [tid]})
                    self.assertEqual(r_st.status_code, 200)
                    self.assertEqual(r_st.json()["data"]["items"][0]["name"], "中轨拐头")

                    # 截图附件上传与读取（标记 contains_future=True）
                    import base64

                    png_bytes = b"\x89PNG\r\n\x1a\nfake-png-content"
                    r_att = client.post(
                        f"/api/pse/v1/samples/{sid1}/attachments",
                        json={
                            "filename": "future_chart.png",
                            "content_type": "image/png",
                            "content_base64": base64.b64encode(png_bytes).decode("ascii"),
                            "source": "original_screenshot",
                            "contains_future": True,
                        },
                    )
                    self.assertEqual(r_att.status_code, 201)
                    att_id = r_att.json()["data"]["attachment_id"]
                    self.assertTrue(r_att.json()["data"]["contains_future"])
                    r_get_att = client.get(f"/api/pse/v1/attachments/{att_id}")
                    self.assertEqual(r_get_att.status_code, 200)
                    self.assertEqual(r_get_att.content, png_bytes)

                    # M4.3 规则逐日重放：covered（sz000001）与 insufficient_data（sz000002），不触发日常任务
                    with db.db_cursor(dict_cursor=True) as (_c, cur):
                        cur.execute("SELECT COUNT(*) AS c FROM pse_review_tasks;")
                        tasks_before = cur.fetchone()["c"]
                        cur.execute("SELECT COUNT(*) AS c FROM pse_daily_heads;")
                        heads_before = cur.fetchone()["c"]

                    r_rep1 = client.post(f"/api/pse/v1/samples/{sid1}/replay", json={"window_bars": 60})
                    self.assertEqual(r_rep1.status_code, 200)
                    self.assertEqual(r_rep1.json()["data"]["overall_status"], "covered")

                    r_s2 = client.post("/api/pse/v1/samples", json={
                        "code": "sz000002",
                        "as_of": d_end.isoformat(),
                        "grade": "good",
                    })
                    sid2 = r_s2.json()["data"]["sample_id"]
                    r_rep2 = client.post(f"/api/pse/v1/samples/{sid2}/replay", json={"window_bars": 60})
                    self.assertEqual(r_rep2.status_code, 200)
                    self.assertEqual(r_rep2.json()["data"]["overall_status"], "insufficient_data")

                    # 模拟重放不得写日常任务或头指针
                    with db.db_cursor(dict_cursor=True) as (_c, cur):
                        cur.execute("SELECT COUNT(*) AS c FROM pse_review_tasks;")
                        self.assertEqual(cur.fetchone()["c"], tasks_before)
                        cur.execute("SELECT COUNT(*) AS c FROM pse_daily_heads;")
                        self.assertEqual(cur.fetchone()["c"], heads_before)

                    # M4.4 追加未来大涨行情后，as_of 视角仍严格截断未来数据
                    bars_before = client.get(f"/api/pse/v1/samples/{sid1}/bars?period=daily&view=as_of").json()["data"]
                    with db.db_conn() as conn:
                        with conn.cursor() as cur:
                            for off in range(1, 5):
                                fd = d_end + timedelta(days=off)
                                cur.execute(
                                    "INSERT INTO daily_bars (code, date, open, high, low, close, volume, amount, factor) VALUES ('sz000001', %s, 80, 99, 79, 95, 99999, 9999999, 1.0);",
                                    (fd,),
                                )
                        conn.commit()
                    bars_after = client.get(f"/api/pse/v1/samples/{sid1}/bars?period=daily&view=as_of").json()["data"]
                    self.assertEqual(bars_before["bars"], bars_after["bars"])
                    self.assertEqual(bars_after["cutoff"], d_end.isoformat())

                    after_view = client.get(f"/api/pse/v1/samples/{sid1}/bars?period=daily&view=after").json()["data"]
                    self.assertGreater(len(after_view["bars"]), len(bars_after["bars"]))
                    self.assertEqual(after_view["bars"][-1]["close"], 95.0)


if __name__ == "__main__":
    unittest.main()
