# -*- coding: utf-8 -*-
"""M2-02～M2-07 综合测试：复盘任务、四级评价、幂等/冲突、撤销、复看计划/派发与每日统计（T11～T15）。"""

from __future__ import annotations

import unittest
from datetime import date, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.core import db
from backend.app.core.config import settings
from backend.app.main import app
from backend.app.pse.followups import advance_trading_sessions, dispatch_due_followups
from backend.app.pse.migrations import apply_migrations
from backend.app.pse.runner import run_post_sync_pse_scan
from tests.pse_test_db import apply_legacy_init_sql, isolated_test_db


def _seed_ten_stocks(conn, end_day: date) -> tuple[date, list[str]]:
    cal: list[date] = []
    d = end_day - timedelta(days=120)
    while len(cal) < 65:
        if d.weekday() < 5:
            cal.append(d)
        d += timedelta(days=1)
    codes = [f"sz0000{i:02d}" for i in range(1, 11)]
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO boll_patterns (id, name, regex, min_total_days, enabled, period) VALUES ('p_all', '测试', '[LMHU]+', 3, true, 'daily');"
        )
        for i, code in enumerate(codes):
            cur.execute(
                "INSERT INTO stocks (code, name, is_st, is_suspended) VALUES (%s, %s, false, false);",
                (code, f"测试股{i+1}"),
            )
            for idx, day in enumerate(cal):
                base = 10.0 + i + (idx % 8) * 0.2
                cur.execute(
                    "INSERT INTO daily_bars (code, date, open, high, low, close, volume, amount, factor) VALUES (%s, %s, %s, %s, %s, %s, 1000, 10000, 1.0);",
                    (code, day, base, base + 0.3, base - 0.2, base + 0.1),
                )
    conn.commit()
    return cal[-1], codes


class TestPseM2ReviewsAndStats(unittest.TestCase):
    def test_weekend_advance_sessions(self):
        # 2026-12-18 是周五；+1 交易日应顺延到周一 2026-12-21
        fri = date(2026, 12, 18)
        self.assertEqual(advance_trading_sessions(fri, 1), date(2026, 12, 21))
        self.assertEqual(advance_trading_sessions(fri, 3), date(2026, 12, 23))

    def test_m2_full_flow_t11_to_t15(self):
        with isolated_test_db("m2_full"):
            with db.db_conn() as conn:
                apply_legacy_init_sql(conn)
                td, codes = _seed_ten_stocks(conn, date(2026, 12, 18))  # 周五
            apply_migrations()

            with patch.object(settings, "PSE_PUBLICATION_ENABLED", True):
                run = run_post_sync_pse_scan(f"daily_sync:{td.isoformat()}", origin="daemon", trade_date=td)
            self.assertEqual(run["status"], "published")
            run_id = run["run_id"]

            client = TestClient(app)

            # 零评价分母为 null（T15）
            st0 = client.get(f"/api/pse/v1/stats/daily?target_date={td.isoformat()}&scope=workload").json()["data"]
            self.assertEqual(st0["total"], 10)
            self.assertIsNone(st0["approval"])
            self.assertIsNone(st0["perfect_rate"])

            # T11 偏好默认 false
            pref = client.get("/api/pse/v1/preferences").json()["data"]
            self.assertFalse(pref["auto_near"])
            self.assertFalse(pref["blind"])
            self.assertEqual(pref["version"], 1)

            # 拉取 10 个任务
            rev_resp = client.get(f"/api/pse/v1/reviews?target_date={td.isoformat()}&group=today&limit=50").json()["data"]
            tasks = rev_resp["items"]
            self.assertEqual(len(tasks), 10)
            self.assertEqual(rev_resp["resume_task_id"], tasks[0]["task_id"])

            def act(task, payload):
                base = {
                    "expected_version": task["version"],
                    "target_date": task["target_date"],
                    "code": task["code"],
                    "candidate_id": task["candidate_id"],
                    "evidence_id": task["evidence_id"],
                    "client": "web",
                }
                base.update(payload)
                return client.post(f"/api/pse/v1/reviews/{task['task_id']}/actions", json=base)

            # T12 错股零写入
            r_mis = act(tasks[0], {
                "op_id": "10000000-0000-0000-0000-000000000001",
                "code": "sz999999",
                "action": "rate",
                "grade": "perfect",
            })
            self.assertEqual(r_mis.status_code, 409)
            self.assertEqual(r_mis.json()["error"]["code"], "TARGET_MISMATCH")

            # T12 同键重试仅生效一次 + 同键异体冲突
            op_dup = "10000000-0000-0000-0000-000000000002"
            r_ok1 = act(tasks[0], {"op_id": op_dup, "action": "rate", "grade": "perfect"})
            self.assertEqual(r_ok1.status_code, 200)
            r_ok2 = act(tasks[0], {"op_id": op_dup, "action": "rate", "grade": "perfect"})
            self.assertEqual(r_ok2.status_code, 200)
            self.assertEqual(r_ok1.json()["data"]["revision_id"], r_ok2.json()["data"]["revision_id"])
            r_conf = act(tasks[0], {"op_id": op_dup, "action": "rate", "grade": "reject"})
            self.assertEqual(r_conf.status_code, 409)
            self.assertEqual(r_conf.json()["error"]["code"], "IDEMPOTENCY_CONFLICT")

            # 按 05 验收案例完成 10 只：完美2 符合2 差一点1 不符合3 跳过1 未处理1
            tasks[0] = r_ok1.json()["data"]["task"]
            grades_plan = [
                (1, "rate", "perfect"),
                (2, "rate", "good"),
                (3, "rate", "good"),
                (4, "rate", "near"),
                (5, "rate", "reject"),
                (6, "rate", "reject"),
                (7, "rate", "reject"),
                (8, "skip", None),
            ]
            for idx, act_name, g in grades_plan:
                pl = {"op_id": f"20000000-0000-0000-0000-0000000000{idx:02d}", "action": act_name}
                if g is not None:
                    pl["grade"] = g
                res = act(tasks[idx], pl)
                self.assertEqual(res.status_code, 200)
                tasks[idx] = res.json()["data"]["task"]

            # 插入一条主动历史案例，不应影响日常统计（T15 / B13）
            with db.db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO pse_review_samples (owner, task_id, code, as_of, origin, grade, state)
                        VALUES ('local', NULL, %s, %s, 'manual_history', 'perfect', 'active');
                        """,
                        (tasks[0]["code"], td),
                    )
                conn.commit()

            st1 = client.get(f"/api/pse/v1/stats/daily?target_date={td.isoformat()}&scope=workload").json()["data"]
            self.assertEqual(st1["completion"], 0.9)
            self.assertEqual(st1["coverage"], 0.8)
            self.assertEqual(st1["approval"], 0.5)
            self.assertEqual(st1["perfect_rate"], 0.25)

            # 将 1 只符合（tasks[2]）改为完美 -> 认可率不变 0.5，完美率变为 0.375
            r_up = act(tasks[2], {"op_id": "30000000-0000-0000-0000-000000000001", "action": "rate", "grade": "perfect"})
            self.assertEqual(r_up.status_code, 200)
            tasks[2] = r_up.json()["data"]["task"]
            up_rev_id = r_up.json()["data"]["revision_id"]

            st2 = client.get(f"/api/pse/v1/stats/daily?target_date={td.isoformat()}&scope=workload").json()["data"]
            self.assertEqual(st2["approval"], 0.5)
            self.assertEqual(st2["perfect_rate"], 0.375)

            # 排名统计（固定批次与原始席位）
            st_new = client.get(f"/api/pse/v1/stats/daily?target_date={td.isoformat()}&scope=new&run_id={run_id}").json()["data"]
            self.assertEqual(st_new["run_id"], run_id)
            self.assertEqual(st_new["top"][0]["k"], 10)
            self.assertEqual(st_new["top"][0]["slots"], 10)

            # T13 撤销刚刚的改评 -> 回到 good，完美率回到 0.25
            r_undo = act(tasks[2], {
                "op_id": "30000000-0000-0000-0000-000000000002",
                "action": "undo",
                "revision_id": up_rev_id,
            })
            self.assertEqual(r_undo.status_code, 200)
            tasks[2] = r_undo.json()["data"]["task"]
            self.assertEqual(tasks[2]["grade"], "good")
            st3 = client.get(f"/api/pse/v1/stats/daily?target_date={td.isoformat()}&scope=workload").json()["data"]
            self.assertEqual(st3["perfect_rate"], 0.25)

            # T13 上一只补注不会影响当前股
            r_note = act(tasks[0], {
                "op_id": "30000000-0000-0000-0000-000000000003",
                "action": "annotate",
                "note": "中轨拐头漂亮",
            })
            self.assertEqual(r_note.status_code, 200)
            self.assertEqual(client.get(f"/api/pse/v1/reviews/{tasks[0]['task_id']}").json()["data"]["sample"]["note"], "中轨拐头漂亮")
            self.assertEqual(client.get(f"/api/pse/v1/reviews/{tasks[1]['task_id']}").json()["data"]["sample"]["note"], "")

            # T14 开启自动复看 + 手动复看；改评离开 near 只取消自动、不取消手动
            p_upd = client.patch("/api/pse/v1/preferences", json={
                "op_id": "40000000-0000-0000-0000-000000000001",
                "expected_version": 1,
                "auto_near": True,
            })
            self.assertEqual(p_upd.status_code, 200)
            self.assertTrue(p_upd.json()["data"]["auto_near"])

            # 在 tasks[9] (pending) 上先手动安排一次，再评 near 触发自动
            r_man = act(tasks[9], {
                "op_id": "40000000-0000-0000-0000-000000000002",
                "action": "schedule",
                "kind": "once",
                "offset_sessions": 1,
            })
            self.assertEqual(r_man.status_code, 200)
            tasks[9] = r_man.json()["data"]["task"]

            r_near = act(tasks[9], {
                "op_id": "40000000-0000-0000-0000-000000000003",
                "action": "rate",
                "grade": "near",
            })
            self.assertEqual(r_near.status_code, 200)
            self.assertIn("auto_followup", r_near.json()["data"])
            tasks[9] = r_near.json()["data"]["task"]

            # 改评为 good -> 自动取消、手动保留
            r_good = act(tasks[9], {
                "op_id": "40000000-0000-0000-0000-000000000004",
                "action": "rate",
                "grade": "good",
            })
            self.assertEqual(r_good.status_code, 200)
            detail9 = client.get(f"/api/pse/v1/reviews/{tasks[9]['task_id']}").json()["data"]
            self.assertEqual(len(detail9["followups"]), 1)
            self.assertFalse(detail9["followups"][0]["is_auto"])

            # 次交易日（周一）派发复看：无行情则 deferred，有行情则生成独立证据任务
            next_mon = advance_trading_sessions(td, 1)
            disp_deferred = dispatch_due_followups(next_mon)
            self.assertEqual(disp_deferred["emitted"], 0)
            self.assertEqual(len(disp_deferred["deferred"]), 1)

            with db.db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO daily_bars (code, date, open, high, low, close, volume, amount, factor) VALUES (%s, %s, 20, 21, 19.5, 20.5, 5000, 100000, 1.0);",
                        (tasks[9]["code"], next_mon),
                    )
                conn.commit()
            disp_ok = dispatch_due_followups(next_mon)
            self.assertEqual(disp_ok["emitted"], 1)
            # 重复派发不重复生成
            disp_dup = dispatch_due_followups(next_mon)
            self.assertEqual(disp_dup["emitted"], 0)


if __name__ == "__main__":
    unittest.main()
