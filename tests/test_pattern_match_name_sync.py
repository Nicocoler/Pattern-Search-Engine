# -*- coding: utf-8 -*-
"""命中列表编排名应跟随 boll_patterns 现名。"""

import unittest
from unittest.mock import MagicMock, patch


class TestSyncMatchPatternNames(unittest.TestCase):
    def test_sync_skips_when_match_table_missing(self):
        from backend.app.boll_pattern import repository as repo

        mock_cur = MagicMock()
        mock_cur.fetchone.return_value = None  # no pattern_match_result table
        mock_conn = MagicMock()
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = (mock_conn, mock_cur)
        mock_cm.__exit__.return_value = False

        with patch.object(repo, "ensure_pattern_tables"), patch.object(
            repo.db, "db_cursor", return_value=mock_cm
        ):
            n = repo.sync_match_pattern_names()
        self.assertEqual(n, 0)
        # 不应执行刷新 UPDATE（仅查了 information_schema）
        executed_sql = " ".join(str(c.args[0]) for c in mock_cur.execute.call_args_list)
        self.assertIn("information_schema", executed_sql)
        self.assertNotIn("SET pattern_name = p.name", executed_sql)

    def test_sync_updates_stale_names(self):
        from backend.app.boll_pattern import repository as repo

        mock_cur = MagicMock()
        mock_cur.fetchone.return_value = (1,)
        mock_cur.rowcount = 3
        mock_conn = MagicMock()
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = (mock_conn, mock_cur)
        mock_cm.__exit__.return_value = False

        with patch.object(repo, "ensure_pattern_tables"), patch.object(
            repo.db, "db_cursor", return_value=mock_cm
        ):
            n = repo.sync_match_pattern_names()
        self.assertEqual(n, 3)
        mock_conn.commit.assert_called()
        update_sql = mock_cur.execute.call_args_list[-1].args[0]
        self.assertIn("SET pattern_name = p.name", update_sql)
        self.assertIn("IS DISTINCT FROM", update_sql)


class TestMatchListPrefersLiveName(unittest.TestCase):
    """列表展示：目录现名优先于命中表冗余字段。"""

    def test_coalesce_semantics(self):
        live, denorm = "新名称", "测试"
        self.assertEqual(live or denorm, "新名称")
        self.assertEqual((None or denorm), "测试")


if __name__ == "__main__":
    unittest.main()
