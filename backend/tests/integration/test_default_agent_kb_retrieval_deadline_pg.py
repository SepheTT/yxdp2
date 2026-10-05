from __future__ import annotations

import os
import time
import unittest

from app.core.database import get_conn
from app.services.document_retrieval_gateway import (
    _DeadlineBudget, _RetrievalDeadlineExceeded, _deadline_connection,
)


@unittest.skipUnless(
    os.getenv("DEFAULT_AGENT_KB_RETRIEVAL_PG_INTEGRATION") == "1",
    "set DEFAULT_AGENT_KB_RETRIEVAL_PG_INTEGRATION=1",
)
class DefaultAgentKbRetrievalDeadlinePgTests(unittest.TestCase):
    def test_pg_statement_is_cancelled_and_connection_remains_usable(self) -> None:
        with get_conn() as conn:
            started = time.monotonic()
            proxy = _deadline_connection(conn, _DeadlineBudget(started + 0.05))
            with self.assertRaises(_RetrievalDeadlineExceeded):
                proxy.execute("SELECT pg_sleep(1)").fetchone()
            elapsed = time.monotonic() - started

            self.assertLess(elapsed, 0.5)
            row = conn.execute("SELECT 1 AS ok").fetchone()
            self.assertEqual(int(row["ok"]), 1)


if __name__ == "__main__":
    unittest.main()
