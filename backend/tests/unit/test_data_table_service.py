from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch


class TestDataTableService(unittest.TestCase):
    def test_sanitize_table_name_uses_file_id_to_avoid_same_name_collisions(self):
        from app.services.data_table_service import _sanitize_table_name

        table_a = _sanitize_table_name("skill-12345678", "file-a")
        table_b = _sanitize_table_name("skill-12345678", "file-b")

        self.assertNotEqual(table_a, table_b)
        self.assertTrue(table_a.startswith("sdt_skill"))

    def test_query_data_table_rejects_non_sdt_system_table_access(self):
        from app.services.data_table_service import query_data_table

        conn = MagicMock()
        with patch(
            "app.services.data_table_service.fetch_all",
            return_value=[{"table_id": "t-1", "pg_table_name": "sdt_demo"}],
        ):
            with self.assertRaises(ValueError) as ctx:
                query_data_table(
                    conn,
                    "skill-1",
                    "SELECT s.skill_id FROM skills s JOIN sdt_demo t ON true",
                )

        self.assertIn("非数据表标识符", str(ctx.exception))

    def test_query_data_table_allows_cte_aliases(self):
        from app.services.data_table_service import query_data_table

        conn = MagicMock()
        query_result = MagicMock()
        query_result.fetchall.return_value = [{"name": "张三"}]
        conn.execute.return_value = query_result

        with patch(
            "app.services.data_table_service.fetch_all",
            return_value=[{"table_id": "t-1", "pg_table_name": "sdt_demo"}],
        ):
            result = query_data_table(
                conn,
                "skill-1",
                "WITH dept AS (SELECT * FROM sdt_demo) SELECT * FROM dept",
            )

        self.assertTrue(result["success"])
        self.assertEqual(result["row_count"], 1)


if __name__ == "__main__":
    unittest.main()
