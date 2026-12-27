"""M5 样本、日报与试验共用同一组对账数据。"""

import unittest
from datetime import date, timedelta
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app.core import db
from backend.app.core.config import settings
from backend.app.main import app
from backend.app.pse.migrations import apply_migrations
from backend.app.pse.runner import run_post_sync_pse_scan
from tests.pse_test_db import apply_legacy_init_sql, isolated_test_db
from tests.test_pse_m4_history_samples import _seed

API = "/api/pse/v1"


def seed_research(client):
    with db.db_conn() as conn:
        _, day = _seed(conn, date(2026, 12, 18))
        with conn.cursor() as cur:
            cur.execute("CREATE TABLE next_day AS SELECT * FROM daily_bars WHERE date=%s", (day,))
            cur.execute("DELETE FROM daily_bars WHERE date=%s", (day,))
            cur.execute("""INSERT INTO boll_patterns (id,name,regex,min_total_days,enabled,period)
                         VALUES ('other','重叠','[LMHU]+',3,true,'daily')""")
        conn.commit()
    apply_migrations()
    with patch.object(settings, "PSE_PUBLICATION_ENABLED", True):
        for td, grade in [(day - timedelta(days=1), "perfect"), (day, "reject")]:
            if td == day:
                with db.db_cursor() as (conn, cur):
                    cur.execute("INSERT INTO daily_bars SELECT * FROM next_day")
                    conn.commit()
            run = run_post_sync_pse_scan(f"daily_sync:{td}", origin="daemon", trade_date=td)
            assert run["status"] == "published", run
            if td == day:
                # 模拟当天到期、无新增候选的跟进
                with db.db_cursor() as (conn, cur):
                    cur.execute(
                        """INSERT INTO pse_review_tasks(owner,target_date,code,evidence_id,sources,state)
                        SELECT t.owner,%s,c.code,c.evidence_id,ARRAY['followup'],'pending'
                        FROM pse_scan_candidates c JOIN pse_review_tasks t ON t.code=c.code
                        WHERE c.run_id=%s ON CONFLICT DO NOTHING""",
                        (day, run["run_id"]),
                    )
                    conn.commit()
            task = client.get(f"{API}/reviews?target_date={td}").json()["data"]["items"][0]
            body = {k: task[k] for k in ("code", "candidate_id", "evidence_id", "target_date")}
            result = client.post(
                f"{API}/reviews/{task['task_id']}/actions",
                json={
                    **body,
                    "op_id": str(uuid4()),
                    "expected_version": task["version"],
                    "action": "rate",
                    "grade": grade,
                    "note": "回看",
                },
            )
            assert result.status_code == 200, result.text
    for grade in ("good", "near"):
        response = client.post(
            API + "/samples",
            json={
                "code": "sz000001",
                "as_of": str(day),
                "grade": grade,
            },
        )
        assert response.status_code == 201
    return day


class ResearchTest(unittest.TestCase):
    def test_reconcile(self):
        with isolated_test_db("m5"):
            with db.db_conn() as conn:
                apply_legacy_init_sql(conn)
            client = TestClient(app)
            day = seed_research(client)
            url = API + "/research"
            rows = client.get(url, params={"stock": "平安"}).json()["data"]
            self.assertEqual(rows["total"], 4)
            self.assertEqual(rows["stocks"], 1)
            for item in rows["items"]:
                self.assertEqual(rows["groups"][item["grade"]]["latest"], item["sample_id"])
            filtered = client.get(url, params={"grade":"perfect", "origin":"daily"}).json()["data"]
            self.assertEqual(set(filtered["groups"]), {"perfect"})
            ids = [r["sample_id"] for r in rows["items"]]
            report = client.get(url + "/quality", params={"day": str(day - timedelta(days=1))}).json()["data"]
            self.assertEqual(report["all"]["total"], 1)
            self.assertEqual(report["all"]["top"][0]["approval"], 1)
            self.assertEqual(report["overlap"][0]["count"], 1)
            self.assertEqual([p["unique"] for p in report["patterns"]], [0, 0])
            query = {"digest": report["patterns"][0]["digest"], "grade": "perfect"}
            query["pattern"] = report["patterns"][0]["name"]
            self.assertEqual(client.get(url, params=query).json()["data"]["total"], 1)
            self.assertEqual(client.get(url, params={"origin": "followup"}).json()["data"]["total"], 1)
            with db.db_cursor() as (conn, cur):
                cur.execute("""INSERT INTO pse_sample_attachments
                    (sample_id,owner,filename,content_type,byte_size,sha256,storage_rel_path,source,contains_future)
                    SELECT id,owner,'future.png','image/png',10,'abc','future.png','original_screenshot',true
                    FROM pse_review_samples WHERE grade='good'""")
                conn.commit()
            body = {"ids": ids}
            samples = client.post(url + "/export", json=body).json()["data"]["samples"]
            daily = next(r for r in samples if r["grade"] == "perfect")
            self.assertTrue(daily["revision_id"] and daily["source_version"])
            self.assertEqual(len(daily["matches"]), 2)
            manual = next(r for r in samples if r["grade"] == "good")
            self.assertFalse(manual["attachments"])
            self.assertNotIn("url", manual["after_attachments"][0])
            self.assertTrue(manual["source_version"].startswith("rebuilt:"))
            for s in samples:
                bar = s["chart"]["bars"][-1]
                self.assertEqual(bar["date"][:10], s["as_of"])
                for indicator in ("macd", "dif", "dea", "k", "d", "j"):
                    self.assertIsNotNone(bar[indicator])
                self.assertAlmostEqual(
                    bar["pct_b"],
                    (bar["close"] - bar["boll_lower"]) / (bar["boll_upper"] - bar["boll_lower"]),
                    places=3,
                )
            with db.db_cursor() as (conn, cur):
                cur.execute(
                    """INSERT INTO daily_bars(code,date,open,high,low,close,volume,amount,factor)
                            VALUES('sz000001',%s,91,92,90,91,1000,10000,1)""",
                    (day + timedelta(days=1),),
                )
                conn.commit()
            self.assertEqual(client.post(url + "/export", json=body).json()["data"]["samples"], samples)
            for period in ("weekly", "monthly"):
                bundle = client.post(url + "/export", json={**body, "period": period}).json()["data"]
                for row in bundle["samples"]:
                    self.assertEqual(row["chart"]["bars"][-1]["date"][:10], row["as_of"])
            key = report["patterns"][0]["key"]
            self.assertEqual(
                client.post(url + "/experiment", json={**body, "key": key, "regex": "(L+)+"}).status_code, 422
            )
            lab = client.post(
                url + "/experiment",
                json={**body, "key": report["patterns"][0]["key"], "regex": "LLLLLLLLLLLL"},
            ).json()["data"]
            self.assertEqual(lab["lost_perfect"], 1)
            self.assertEqual(lab["removed_reject"], 1)
            self.assertEqual(client.get(url + "/rules").json()["data"][0]["regex"], "[LMHU]+")
            self.assertEqual(client.post(url + "/export", json={"ids": ["999999"]}).status_code, 404)
            self.assertEqual(
                client.get(url, params={"start": str(day), "end": "2020-01-01"}).status_code, 422
            )

    def test_fixed_seats(self):
        from tests.test_pse_m2_02_07_reviews_stats import _seed_ten_stocks

        with isolated_test_db("m5_seats"):
            with db.db_conn() as conn:
                apply_legacy_init_sql(conn)
                td, _ = _seed_ten_stocks(conn, date(2026, 12, 18))
                with conn.cursor() as cur:
                    cur.execute("""INSERT INTO stocks(code,name,is_st,is_suspended)
                        SELECT 'sz0000'||n,'补充'||n,false,false FROM generate_series(11,21) n""")
                    cur.execute("""INSERT INTO daily_bars(code,date,open,high,low,close,volume,amount,factor)
                        SELECT 'sz0000'||n,date,open,high,low,close,volume,amount,factor
                        FROM daily_bars CROSS JOIN generate_series(11,21) n WHERE code='sz000001'""")
                conn.commit()
            apply_migrations()
            with patch.object(settings, "PSE_PUBLICATION_ENABLED", True):
                run_post_sync_pse_scan(f"daily_sync:{td}", origin="daemon", trade_date=td)
            client = TestClient(app)
            with db.db_cursor(dict_cursor=True) as (_, cur):
                cur.execute("""SELECT t.id,t.version,t.code,t.candidate_id,t.evidence_id,c.rank_all
                    FROM pse_review_tasks t JOIN pse_scan_candidates c ON c.id=t.candidate_id
                    WHERE c.rank_all IN (1,11,21)""")
                tasks = cur.fetchall()
            for t in tasks:
                payload = {
                    "op_id": str(uuid4()),
                    "code": t["code"],
                    "target_date": str(td),
                    "expected_version": t["version"],
                    "candidate_id": str(t["candidate_id"]),
                    "evidence_id": str(t["evidence_id"]),
                    "action": "skip",
                }
                if t["rank_all"] != 1:
                    payload.update(action="rate", grade="reject" if t["rank_all"] == 11 else "perfect")
                res = client.post(f"{API}/reviews/{t['id']}/actions", json=payload)
                self.assertEqual(res.status_code, 200, res.text)
            report = client.get(API + "/research/quality").json()["data"]
            for scope in ("new", "all"):
                stats = report[scope]
                self.assertEqual((stats["skipped"], stats["pending"], stats["rated"]), (1, 18, 2))
                self.assertIsNone(stats["top"][0]["approval"])
                self.assertEqual(stats["top"][1]["approval"], 0)
                self.assertEqual(stats["approval"], 0.5)
            self.assertEqual(report["patterns"][0]["unique"], 21)
            self.assertEqual(report["patterns"][0]["unique_approved"], 1)
            rated = client.get(API + "/research?grade=rated").json()["data"]
            self.assertEqual(rated["total"], 2)
            self.assertEqual(rated["groups"]["pending"]["count"], 18)
            self.assertTrue(all(r["sample_id"] for r in rated["items"]))
            rows = client.get(API + "/research?limit=1&offset=20").json()["data"]
            self.assertEqual((rows["total"], rows["skipped"], len(rows["items"])), (21, 1, 1))
