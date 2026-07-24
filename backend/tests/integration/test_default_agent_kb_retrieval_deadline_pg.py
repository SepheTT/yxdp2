from __future__ import annotations

import os
import time
import unittest

from app.core.database import get_conn
from app.services.document_dual_layer_rag_service import (
    _run_retrieval_adapter_with_deadline,
)


@unittest.skipUnless(
    os.getenv("DEFAULT_AGENT_KB_RETRIEVAL_PG_INTEGRATION") == "1",
    "set DEFAULT_AGENT_KB_RETRIEVAL_PG_INTEGRATION=1",
)
class DefaultAgentKbRetrievalDeadlinePgTests(unittest.TestCase):
    def test_pg_statement_is_cancelled_and_connection_remains_usable(self) -> None:
        with get_conn() as conn:
            started = time.monotonic()
            result, timed_out = _run_retrieval_adapter_with_deadline(
                conn,
                deadline_monotonic=started + 0.05,
                call=lambda: conn.execute("SELECT pg_sleep(1)").fetchone(),
                fallback=None,
            )
            elapsed = time.monotonic() - started

            self.assertIsNone(result)
            self.assertTrue(timed_out)
            self.assertLess(elapsed, 0.5)
            row = conn.execute("SELECT 1 AS ok").fetchone()
            self.assertEqual(int(row["ok"]), 1)


if __name__ == "__main__":
    unittest.main()
