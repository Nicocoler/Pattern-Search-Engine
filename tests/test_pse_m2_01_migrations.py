# -*- coding: utf-8 -*-
"""M2-01 测试：评价模型与迁移幂等性（T01、T11）。"""

from __future__ import annotations

import unittest

import psycopg2

from backend.app.core import db
from backend.app.pse.migrations import apply_migrations, list_applied_migrations
from tests.pse_test_db import isolated_test_db


class TestPseM201Migrations(unittest.TestCase):
    def test_m2_migration_idempotent_and_constraints(self):
        with isolated_test_db("m201_mig"):
            applied = apply_migrations()
            self.assertIn("0007_pse_review_models", applied)
            # 重复执行无新增
            self.assertEqual(apply_migrations(), [])
            keys = [m["migration_key"] for m in list_applied_migrations()]
            self.assertIn("0007_pse_review_models", keys)

            # 创建一条证据与任务，验证单任务单样本唯一约束 + 主动历史样本允许多条空 task_id
            with db.db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO pse_market_evidence (code, as_of, from_date, mode, source_version, digest, payload)
                        VALUES ('sz000001', '2026-12-16', '2026-12-16', 'frozen', 'v1', 'd1', '{}'::jsonb)
                        RETURNING id;
                        """
                    )
                    ev_id = cur.fetchone()[0]
                    cur.execute(
                        """
                        INSERT INTO pse_review_tasks (owner, target_date, code, evidence_id, sources, state, position)
                        VALUES ('local', '2026-12-16', 'sz000001', %s, ARRAY['first'], 'pending', 1)
                        RETURNING id;
                        """,
                        (ev_id,),
                    )
                    task_id = cur.fetchone()[0]
                    cur.execute(
                        """
                        INSERT INTO pse_review_samples (owner, task_id, evidence_id, code, as_of, origin, grade, state)
                        VALUES ('local', %s, %s, 'sz000001', '2026-12-16', 'daily', 'perfect', 'active');
                        """,
                        (task_id, ev_id),
                    )
                    # 主动历史样本允许 task_id=NULL 且同股多条
                    cur.execute(
                        """
                        INSERT INTO pse_review_samples (owner, task_id, code, as_of, origin, grade, state)
                        VALUES ('local', NULL, 'sz000001', '2026-10-01', 'manual_history', 'perfect', 'draft'),
                               ('local', NULL, 'sz000001', '2026-11-01', 'manual_history', 'good', 'draft');
                        """
                    )
                conn.commit()

            # 重复挂接同一个 task_id 必须拒绝
            with self.assertRaises(psycopg2.IntegrityError):
                with db.db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO pse_review_samples (owner, task_id, evidence_id, code, as_of, origin, grade, state)
                            VALUES ('local', %s, %s, 'sz000001', '2026-12-16', 'daily', 'good', 'active');
                            """,
                            (task_id, ev_id),
                        )

            # 偏好默认 false
            with db.db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("INSERT INTO pse_review_preferences (owner) VALUES ('local') RETURNING auto_near, blind;")
                    auto_near, blind = cur.fetchone()
                    self.assertFalse(auto_near)
                    self.assertFalse(blind)
                conn.commit()


if __name__ == "__main__":
    unittest.main()
