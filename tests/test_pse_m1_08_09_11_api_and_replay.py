# -*- coding: utf-8 -*-
"""M1-08 / M1-09 / M1-11 测试：API 契约、发布开关、任务幂等生成与当时视角重放（T04、T08、T09、T11）。"""

from __future__ import annotations

import unittest
from datetime import date, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.core import db
from backend.app.core.config import settings
from backend.app.main import app
from backend.app.pse.common import make_auto_request_id, make_manual_request_id
from backend.app.pse.evidence import build_evidence_payload_from_frame, save_market_evidence
from backend.app.pse.migrations import apply_migrations
from backend.app.pse.replay import build_replay_bars
from backend.app.pse.runner import execute_scan_run, run_post_sync_pse_scan
from backend.app.pse.runs import create_or_get_scan_run
from tests.pse_test_db import apply_legacy_init_sql, isolated_test_db


def _seed_market_data(conn, *, end_day: date, days: int = 80) -> list[date]:
    cal: list[date] = []
    cur_d = end_day - timedelta(days=days * 2)
    while len(cal) < days:
        if cur_d.weekday() < 5:
            cal.append(cur_d)
        cur_d += timedelta(days=1)

    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO stocks (code, name, is_st, is_suspended)
            VALUES ('sz000001', '平安银行', false, false),
                   ('sz000002', '万科A', false, false);
            """
        )
        cur.execute(
            """
            INSERT INTO boll_patterns (id, name, regex, min_total_days, enabled, period, edges, indicators)
            VALUES ('any_move', '任意测试编排', '[LMHU]+', 3, true, 'daily', '[]'::jsonb, '[]'::jsonb)
            ON CONFLICT (id) DO NOTHING;
            """
        )
        # 造出波动行情，让 %B 和 BOLL 有真实值
        for idx, d in enumerate(cal):
            base = 10.0 + (idx % 10) * 0.25 + idx * 0.02
            cur.execute(
                """
                INSERT INTO daily_bars (code, date, open, high, low, close, volume, amount, factor)
                VALUES ('sz000001', %s, %s, %s, %s, %s, 10000, 100000, 1.0),
                       ('sz000002', %s, %s, %s, %s, %s, 20000, 200000, 1.0);
                """,
                (
                    d, base, base + 0.3, base - 0.2, base + 0.1,
                    d, base * 1.5, base * 1.5 + 0.4, base * 1.5 - 0.3, base * 1.5 + 0.15,
                ),
            )
    conn.commit()
    return cal


class TestPseM1ApiAndReplay(unittest.TestCase):
    def test_api_contract_publication_disabled_and_research_isolation(self):
        with isolated_test_db("m108_api"):
            with db.db_conn() as conn:
                apply_legacy_init_sql(conn)
                cal = _seed_market_data(conn, end_day=date(2026, 12, 16), days=80)
            apply_migrations()
            latest_td = cal[-1]

            client = TestClient(app)

            # 1. 正式发布开关关闭时拒绝，且不占用 op_id
            op_formal = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
            with patch.object(settings, "PSE_PUBLICATION_ENABLED", False):
                resp = client.post("/api/pse/v1/runs", json={
                    "op_id": op_formal,
                    "purpose": "formal",
                    "period": "daily",
                    "window_bars": 60,
                })
                self.assertEqual(resp.status_code, 409)
                body = resp.json()
                self.assertFalse(body["success"])
                self.assertEqual(body["error"]["code"], "PUBLICATION_DISABLED")

            with db.db_cursor(dict_cursor=True) as (_conn, cur):
                cur.execute("SELECT COUNT(*) AS c FROM pse_scan_runs;")
                self.assertEqual(cur.fetchone()["c"], 0)

            # 2. 未知字段拒绝
            resp_bad = client.post("/api/pse/v1/runs", json={
                "op_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                "purpose": "research",
                "unknown_field": 123,
            })
            self.assertEqual(resp_bad.status_code, 422)

            # 3. 研究批次运行隔离（不写 daily_heads / review_tasks）
            with patch("backend.app.pse.router.BackgroundTasks.add_task"):
                r_res = client.post("/api/pse/v1/runs", json={
                    "op_id": "cccccccc-cccc-cccc-cccc-cccccccccccc",
                    "purpose": "research",
                    "period": "daily",
                    "window_bars": 60,
                    "codes": ["sz000001"],
                })
            self.assertEqual(r_res.status_code, 202)
            res_run_id = int(r_res.json()["data"]["run_id"])
            execute_scan_run(res_run_id, trading_calendar=cal)

            with db.db_cursor(dict_cursor=True) as (_conn, cur):
                cur.execute("SELECT COUNT(*) AS c FROM pse_daily_heads;")
                self.assertEqual(cur.fetchone()["c"], 0)
                cur.execute("SELECT COUNT(*) AS c FROM pse_review_tasks;")
                self.assertEqual(cur.fetchone()["c"], 0)

            # 4. 正式批次通过 runner 执行 + 双入口同键幂等（T04 / T11）
            with patch.object(settings, "PSE_PUBLICATION_ENABLED", True):
                run_a = run_post_sync_pse_scan(
                    f"daily_sync:{latest_td.isoformat()}",
                    origin="daemon",
                    trade_date=latest_td,
                )
                self.assertIsNotNone(run_a)
                self.assertEqual(run_a["status"], "published")
                run_b = run_post_sync_pse_scan(
                    f"daily_sync:{latest_td.isoformat()}",
                    origin="daemon",
                    trade_date=latest_td,
                )
                self.assertEqual(run_b["run_id"], run_a["run_id"])

            run_id_str = run_a["run_id"]
            # 查询批次列表、详情、候选列表与候选明细
            r_list = client.get("/api/pse/v1/runs")
            self.assertEqual(r_list.status_code, 200)
            self.assertTrue(r_list.json()["success"])
            self.assertGreaterEqual(r_list.json()["data"]["total"], 2)

            r_detail = client.get(f"/api/pse/v1/runs/{run_id_str}")
            self.assertEqual(r_detail.status_code, 200)
            self.assertTrue(r_detail.json()["data"]["is_current"])

            r_cands = client.get(f"/api/pse/v1/runs/{run_id_str}/candidates?group=initial&limit=50&offset=0")
            self.assertEqual(r_cands.status_code, 200)
            items = r_cands.json()["data"]["items"]
            self.assertEqual(len(items), 2)

            cand_id = items[0]["candidate_id"]
            evidence_id = items[0]["evidence_id"]
            r_cand = client.get(f"/api/pse/v1/candidates/{cand_id}")
            self.assertEqual(r_cand.status_code, 200)
            self.assertGreaterEqual(len(r_cand.json()["data"]["matches"]), 1)

            # 5. 非法 ID / 未知 ID
            self.assertEqual(client.get("/api/pse/v1/runs/not_a_number").status_code, 422)
            self.assertEqual(client.get("/api/pse/v1/runs/999999").status_code, 404)

            # 6. T08 当时视角重放：追加未来大涨行情后，as_of 指标和坐标范围绝不变化！
            as_of_daily_before = client.get(f"/api/pse/v1/evidence/{evidence_id}/bars?period=daily&view=as_of").json()["data"]
            as_of_weekly_before = client.get(f"/api/pse/v1/evidence/{evidence_id}/bars?period=weekly&view=as_of").json()["data"]

            with db.db_conn() as conn:
                with conn.cursor() as cur:
                    for offset in range(1, 6):
                        fd = latest_td + timedelta(days=offset)
                        cur.execute(
                            """
                            INSERT INTO daily_bars (code, date, open, high, low, close, volume, amount, factor)
                            VALUES (%s, %s, 50.0, 60.0, 49.0, 58.0, 999999, 50000000, 1.0);
                            """,
                            (items[0]["code"], fd),
                        )
                conn.commit()

            as_of_daily_after = client.get(f"/api/pse/v1/evidence/{evidence_id}/bars?period=daily&view=as_of").json()["data"]
            as_of_weekly_after = client.get(f"/api/pse/v1/evidence/{evidence_id}/bars?period=weekly&view=as_of").json()["data"]
            self.assertEqual(as_of_daily_before["bars"], as_of_daily_after["bars"])
            self.assertEqual(as_of_weekly_before["bars"], as_of_weekly_after["bars"])
            self.assertEqual(as_of_daily_after["mode"], "frozen")
            self.assertEqual(as_of_daily_after["cutoff"], latest_td.isoformat())
            last_bar = as_of_daily_after["bars"][-1]
            for col in ("boll_mid", "boll_upper", "boll_lower", "dif", "dea", "macd", "k", "d", "j"):
                self.assertIsNotNone(last_bar[col], f"{col} 不应为空")

            # after 视角应包含未来大涨数据并标记 mode=after
            after_view = client.get(f"/api/pse/v1/evidence/{evidence_id}/bars?period=daily&view=after").json()["data"]
            self.assertEqual(after_view["mode"], "after")
            self.assertEqual(after_view["view"], "after")
            self.assertGreater(len(after_view["bars"]), len(as_of_daily_after["bars"]))
            self.assertEqual(after_view["bars"][-1]["close"], 58.0)


if __name__ == "__main__":
    unittest.main()
