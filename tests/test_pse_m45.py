"""M4.5 跨页、发布口径、日历、重放与附件恢复回归。"""
import base64
from datetime import date, timedelta
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
from backend.app.core import db
from backend.app.core.config import settings
from backend.app.main import app
from backend.app.pse.common import InvalidInputError
from backend.app.pse.followups import advance_trading_sessions
from backend.app.pse.trading_days import expected_latest
from backend.app.pse.migrations import apply_migrations
from backend.app.pse.runner import load_trading_calendar_as_of
from scripts.pse_backup_verify import export_pse_m1_bundle, restore_pse_m1_bundle, verify_pse_m1_bundle
from tests.pse_test_db import apply_legacy_init_sql, isolated_test_db
from tests.test_pse_m4_history_samples import _seed


class TestStability(unittest.TestCase):
    def setUp(self):
        self.enterContext(isolated_test_db("stability"))
        self.enterContext(patch.object(settings, "PSE_PUBLICATION_ENABLED", True))
        with db.db_conn() as conn:
            apply_legacy_init_sql(conn)
            _, self.day = _seed(conn, date(2026, 12, 18))
        apply_migrations()
        self.client = TestClient(app)

    def sample(self, day):
        r = self.client.post("/api/pse/v1/samples", json={
            "code": "sz000001", "grade": "perfect", "as_of": day.isoformat(),
        })
        self.assertEqual(r.status_code, 201)
        return "/api/pse/v1/samples/" + r.json()["data"]["sample_id"]

    def test_late_pending_and_filtered_resume(self):
        with db.db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    WITH ev AS (
                        INSERT INTO pse_market_evidence(code,as_of,from_date,mode,source_version,digest,payload)
                        SELECT 'sz'||(100000+v)::text,%s,%s,'frozen','v','digest','{}'
                        FROM generate_series(1,202) v RETURNING id, code, as_of)
                    INSERT INTO pse_review_tasks(owner,target_date,code,evidence_id,sources,state,position)
                    SELECT 'local',as_of,code,id,
                        CASE WHEN code='sz100201' THEN ARRAY['first'] ELSE ARRAY['followup'] END,
                        CASE WHEN code>'sz100200' THEN 'pending' ELSE 'skipped' END,
                        RIGHT(code,3)::integer FROM ev
                """, (self.day, self.day))
            conn.commit()
        def query(**kw):
            return self.client.get("/api/pse/v1/reviews", params={
                "limit": 200, "pending_first": True, **kw,
            }).json()["data"]
        a, b = query(), query(offset=200)
        self.assertEqual(a["items"][0]["code"], "sz100202")
        self.assertEqual(len({t["task_id"] for t in a["items"] + b["items"]}), 202)
        self.assertEqual(a["followup_total"], 201)
        self.assertEqual(query(state="done")["total"], 200)
        new = query(source="new")
        self.assertEqual(new["total"], 1)
        self.assertEqual(new["resume_task_id"], new["items"][0]["task_id"])
        self.assertEqual(query(source="followup")["processed_total"], 200)
        self.assertIsNone(query(pattern_key="absent")["resume_task_id"])

    def test_formal_contract_and_retry(self):
        url = "/api/pse/v1/runs"
        req = {"op_id": str(uuid4()), "purpose": "formal"}
        for change in ({"end_within": 3}, {"window_bars": 59},
                       {"trade_date": (self.day - timedelta(days=1)).isoformat()}):
            with self.subTest(change=change):
                self.assertEqual(self.client.post(url, json=req | change).status_code, 422)
        result = self.client.post(url, json=req)
        self.assertEqual(result.status_code, 202, result.text)
        self.assertEqual(self.client.post(url, json=req).json()["data"]["run_id"],
                         result.json()["data"]["run_id"])
        with db.db_cursor() as (_, cur):
            cur.execute("SELECT COUNT(*) FROM pse_scan_runs")
            self.assertEqual(cur.fetchone()[0], 1)

    def test_failed_publication_keeps_current_head(self):
        from backend.app.pse.runner import run_post_sync_pse_scan
        run = run_post_sync_pse_scan("complete", trade_date=self.day)
        self.assertEqual(run["status"], "published")
        with db.db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM daily_bars WHERE date=%s AND code='sz000001'", (self.day,))
            conn.commit()
        with self.assertRaises(InvalidInputError):
            run_post_sync_pse_scan("incomplete", trade_date=self.day)
        with db.db_cursor() as (_, cur):
            cur.execute("SELECT run_id FROM pse_daily_heads")
            self.assertEqual(cur.fetchall(), [(int(run["run_id"]),)])

    def test_market_moves_while_queued(self):
        from backend.app.pse.runner import execute_scan_run
        with patch("backend.app.pse.router.BackgroundTasks.add_task"):
            res = self.client.post("/api/pse/v1/runs", json={"op_id": str(uuid4()), "purpose": "formal"})
        run_id = int(res.json()["data"]["run_id"])
        with db.db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO daily_bars(code,date,open,high,low,close,volume,amount,factor)
                    VALUES ('sz000001',%s,10,11,9,10,1,10,1)
                """, (self.day + timedelta(days=1),))
            conn.commit()
        with self.assertRaises(InvalidInputError):
            execute_scan_run(run_id)
        with db.db_cursor() as (_, cur):
            cur.execute("SELECT COUNT(*) FROM pse_daily_heads")
            self.assertEqual(cur.fetchone()[0], 0)

    def test_sessions_and_missing_day(self):
        self.assertEqual(expected_latest(date(2026, 10, 5)), date(2026, 9, 30))
        self.assertEqual(advance_trading_sessions(date(2026, 9, 30), 3), date(2026, 10, 12))
        missing = self.day - timedelta(days=1)
        with db.db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM daily_bars WHERE date=%s", (missing,))
            conn.commit()
        self.assertIn(missing, load_trading_calendar_as_of(self.day))
        url = self.sample(self.day)
        self.client.put(url + "/intervals", json={"intervals": [
            {"kind": "ideal", "start_date": missing.isoformat(), "end_date": self.day.isoformat()}
        ]})
        days = self.client.post(url + "/replay", json={}).json()["data"]["days"]
        self.assertEqual([d["status"] for d in days], ["insufficient_data", "covered"])

    def test_replay_old_match_and_partial_warmup(self):
        with db.db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE boll_patterns SET regex='[LMHU]+(?=[LMHU])'")
                cur.execute("SELECT date FROM daily_bars WHERE code='sz000001' ORDER BY date OFFSET 22 LIMIT 5")
                days = [r[0] for r in cur.fetchall()]
            conn.commit()
        url = self.sample(self.day)
        result = self.client.post(url + "/replay", json={}).json()["data"]
        self.assertEqual(result["overall_status"], "missed")
        self.assertFalse(result["days"][0]["hits"])
        self.assertTrue(result["days"][0]["earlier_hits"])
        self.client.put(url + "/intervals", json={"intervals": [
            {"kind": "ideal", "start_date": days[0].isoformat(), "end_date": days[-1].isoformat()}
        ]})
        replay = self.client.post(url + "/replay", json={}).json()["data"]
        self.assertEqual(replay["overall_status"], "insufficient_data")

    def test_late_hit_does_not_change_coverage(self):
        url = self.sample(self.day)
        ideal = (self.day - timedelta(days=1)).isoformat()
        self.client.put(url + "/intervals", json={"intervals": [
            {"kind": "ideal", "start_date": ideal, "end_date": ideal}
        ]})
        hit = {"pattern_id": "p", "pattern_name": "测试", "matched_states": "HHH",
               "start_date": ideal, "end_date": self.day, "score": 80}
        with patch("backend.app.pse.history_samples.match_window", side_effect=[[], [hit]]):
            result = self.client.post(url + "/replay", json={}).json()["data"]
        self.assertIsNone(result["first_hit_date"])
        self.assertEqual(result["first_late_hit"]["date"], self.day.isoformat())
        self.assertEqual(result["overall_status"], "missed")
        self.assertEqual(len(result["days"]), 1)

    def test_attachment_roundtrip_and_integrity(self):
        tmp = Path(self.enterContext(TemporaryDirectory()))
        url = self.sample(self.day)
        content = b"\x89PNG\r\n\x1a\nsynthetic"
        with patch.dict(os.environ, {"PSE_ATTACHMENT_DIR": str(tmp / "source")}):
            a = self.client.post(url + "/attachments", json={
                "filename": "chart.png", "content_type": "image/png",
                "content_base64": base64.b64encode(content).decode(),
                "source": "original_screenshot", "contains_future": True,
            }).json()["data"]
            with db.db_conn() as conn:
                bundle = json.loads(json.dumps(export_pse_m1_bundle(conn, include_m2=True)))
        with isolated_test_db("m45_restore"), patch.dict(os.environ, {"PSE_ATTACHMENT_DIR": str(tmp / "dest")}):
            apply_migrations()
            with db.db_conn() as conn:
                key = next(iter(bundle["attachment_files"]))
                bad = {**bundle, "attachment_files": {key: "ZmFrZQ=="}}
                with self.assertRaises(ValueError):
                    restore_pse_m1_bundle(conn, bad)
                restore_pse_m1_bundle(conn, bundle)
                self.assertTrue(verify_pse_m1_bundle(conn, bundle)["ok"])
                r = self.client.get("/api/pse/v1/attachments/" + a["attachment_id"])
                self.assertEqual(r.content, content)
                file = next((tmp / "dest").rglob("*.png"))
                file.write_bytes(b"corrupt")
                self.assertFalse(verify_pse_m1_bundle(conn, bundle)["ok"])
                file.unlink()
                self.assertFalse(verify_pse_m1_bundle(conn, bundle)["ok"])


class TestCalendarExtension(unittest.TestCase):
    def test_year_boundary_and_unavailable_days(self):
        from backend.app.pse import trading_days as cal
        end = cal.XSHGExchangeCalendar.bound_max().date()
        year = end.year + 1
        start = date(year, 1, 1)
        # 模拟休市一周，不依赖任何真实未来安排。
        closed = [(start + timedelta(days=i)).isoformat() for i in range(7)]
        cal._calendar.cache_clear()
        self.addCleanup(cal._calendar.cache_clear)
        with patch.dict(os.environ, {"PSE_XSHG_HOLIDAYS": "{}"}):
            with self.assertRaises(InvalidInputError):
                advance_trading_sessions(end, 3)
        cal._calendar.cache_clear()
        with patch.dict(os.environ, {"PSE_XSHG_HOLIDAYS": json.dumps({str(year): closed})}):
            future = [start + timedelta(days=i) for i in range(7, 20)]
            opened = [d for d in future if d.weekday() < 5]
            self.assertEqual(advance_trading_sessions(end, 3), opened[2])
            self.assertEqual(advance_trading_sessions(end, 5), opened[4])


class TestMiniQueue(unittest.TestCase):
    def test_one_row_uses_filtered_server_totals_and_never_regrades(self):
        # 只调用刷新逻辑，绝不创建窗口、调用通达信或发送板块指令。
        with patch.dict(sys.modules, {"tdx_controller": MagicMock(), "tkinter": MagicMock()}):
            from scripts.tdx_bridge.pse_mini_window import PseMiniWindow
            window = MagicMock()
            window.pattern_key_filter = "pattern"
            window.source_filter = ""
            window.last_action = None
            task = {
                "state": "pending",
                "task_id": "201",
                "code": "sz000001",
                "target_date": "2026-12-18",
                "sources": ["continuing"],
            }
            data = {
                "trade_date": "2026-12-18",
                "total": 201,
                "processed_total": 200,
                "counts": {"total": 300},
                "items": [task],
            }
            window._api.return_value = 200, {"success": True, "data": data}
            PseMiniWindow.refresh_and_flush(window)
            self.assertIn("pending_first=true", window._api.call_args.args[1])
            self.assertEqual(window.current_task, task)
            self.assertIn("200/201", window.info_label.config.call_args.kwargs["text"])
            self.assertIn("持续", window.info_label.config.call_args.kwargs["text"])
            task["state"] = "rated"
            data["processed_total"] = 201
            PseMiniWindow.refresh_and_flush(window)
            self.assertIsNone(window.current_task)
            self.assertIn("201/201", window.info_label.config.call_args.kwargs["text"])
            self.assertIn("2026-12-18", window.info_label.config.call_args.kwargs["text"])
            window._set_notice.assert_not_called()


class TestFormalStaleGuard(unittest.TestCase):
    def _run_with_bars(self, pool, bars_by_code, trade_date=date(2026, 12, 30)):
        import pandas as pd
        from backend.app.pse import runner

        run_state = {
            "run_id": "99",
            "status": "queued",
            "period": "daily",
            "purpose": "formal",
            "window_bars": 60,
            "end_within": 1,
            "trade_date": trade_date.isoformat(),
            "config": {},
        }
        scanner = MagicMock()
        scanner.enabled_patterns = [{"id": "p1", "name": "t", "regex": "U+", "period": "daily"}]

        def fake_prepare(code, td, period="daily", lookback_bars=0):
            return bars_by_code.get(code, pd.DataFrame())

        transitions = []
        members_saved = []

        def fake_transition(run_id, status, **kw):
            transitions.append((status, kw))
            run_state["status"] = status

        with (
            patch.object(runner, "get_scan_run", side_effect=lambda _rid: dict(run_state)),
            patch.object(runner, "transition_run_status", side_effect=fake_transition),
            patch.object(runner, "save_pattern_snapshots", return_value={"p1": 1}),
            patch.object(runner, "_list_pool_with_names", return_value=pool),
            patch.object(runner, "_update_run_progress_counts"),
            patch.object(runner, "prepare_scan_bars", side_effect=fake_prepare),
            patch.object(runner, "match_window", return_value=[]),
            patch.object(runner, "upsert_scan_members", side_effect=lambda _rid, rows: members_saved.extend(rows)),
            patch.object(runner, "upsert_raw_matches"),
            patch.object(runner, "publish_scan_run") as mock_pub,
        ):
            try:
                runner.execute_scan_run(
                    99,
                    trading_calendar=[trade_date],
                    scanner=scanner,
                )
            except InvalidInputError:
                return transitions, members_saved, mock_pub, True
        return transitions, members_saved, mock_pub, False

    def test_empty_history_and_small_stale_ratio_skip_and_publish(self):
        import pandas as pd

        td = date(2026, 12, 30)
        ok_df = pd.DataFrame({"date": [date(2026, 11, 1) + timedelta(days=i) for i in range(29)] + [td]})
        stale_df = pd.DataFrame({"date": [date(2026, 11, 1) + timedelta(days=i) for i in range(29)] + [date(2026, 12, 29)]})
        # 20 只有历史股票中 1 只停牌缺当日 (5.0% <= 5%) + 2 只无历史行情
        pool = [(f"sz0000{i:02d}", f"股{i}") for i in range(20)] + [("sz999901", "空1"), ("sz999902", "空2")]
        bars = {f"sz0000{i:02d}": ok_df for i in range(19)}
        bars["sz000019"] = stale_df

        transitions, members_saved, mock_pub, raised = self._run_with_bars(pool, bars, td)
        self.assertFalse(raised)
        mock_pub.assert_called_once()
        by_code = {m["code"]: m for m in members_saved}
        self.assertEqual(by_code["sz000019"]["outcome"], "skipped")
        self.assertEqual(by_code["sz999901"]["outcome"], "skipped")
        self.assertEqual(sum(1 for m in members_saved if m["outcome"] == "error"), 0)
        ready_kw = next(kw for st, kw in transitions if st == "ready")
        self.assertEqual(ready_kw["counts"]["ok"], 19)
        self.assertEqual(ready_kw["counts"]["skipped"], 3)
        self.assertEqual(ready_kw["counts"]["errors"], 0)

    def test_high_stale_ratio_fails_before_publish(self):
        import pandas as pd

        td = date(2026, 12, 30)
        ok_df = pd.DataFrame({"date": [date(2026, 11, 1) + timedelta(days=i) for i in range(29)] + [td]})
        stale_df = pd.DataFrame({"date": [date(2026, 11, 1) + timedelta(days=i) for i in range(29)] + [date(2026, 12, 29)]})
        # 10 只有历史股票中 2 只缺当日 (20% > 5%) -> 阻断发布
        pool = [(f"sz0000{i:02d}", f"股{i}") for i in range(10)]
        bars = {f"sz0000{i:02d}": ok_df for i in range(8)}
        bars["sz000008"] = stale_df
        bars["sz000009"] = stale_df

        transitions, members_saved, mock_pub, raised = self._run_with_bars(pool, bars, td)
        self.assertTrue(raised)
        mock_pub.assert_not_called()
        self.assertEqual(len(members_saved), 10)
        self.assertTrue(any(st == "failed" for st, _ in transitions))
