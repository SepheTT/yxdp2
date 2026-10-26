"""The published-source lookup runs against the real schema (its query was never executed by the faked tests)."""
from tests.support import test_env  # noqa: F401
import unittest

from app.core.database import get_conn
from app.services.supplemental_answer_source_service import load_published_source
from tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema


class PublishedSourceQueryPG(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix="supsrc")

    @classmethod
    def tearDownClass(cls):
        tear_down_temp_pg_schema(cls)

    def test_an_unknown_message_is_not_found_rather_than_a_query_error(self):
        with get_conn() as conn:
            with self.assertRaisesRegex(ValueError, "independent_source_not_found"):
                load_published_source(conn, session_id="session-1", message_id="message-1",
                                      source_ref="ref-1", actor="user-1")


if __name__ == "__main__":
    unittest.main()
