"""An ingest request that ends never leaves its own parse run stuck in `queued`."""
import unittest
from unittest.mock import MagicMock, patch

from app.services import document_ingest_contract as contract
from app.services import document_ingest_request_service as requests
from app.services import kb_service


class _Conn:
    """Records statements; the fenced terminal UPDATE returns the given row."""

    def __init__(self, finish_row):
        self.queries = []
        self._finish_row = finish_row

    def execute(self, query, params=()):
        sql = " ".join(query.split())
        self.queries.append((sql, params))
        cursor = MagicMock()
        row = self._finish_row if sql.startswith("UPDATE document_ingest_requests") else None
        cursor.fetchone.return_value = row
        cursor.fetchall.return_value = []
        return cursor

    def settle_calls(self):
        return [(sql, params) for sql, params in self.queries if sql.startswith("UPDATE document_parse_runs")]


class SettleOwnParseRunTests(unittest.TestCase):
    def test_failed_request_settles_its_unfinished_parse_run_in_the_same_transaction(self):
        conn = _Conn({"request_id": "req-1"})
        requests.finish_request_fenced(
            conn, request_id="req-1", lease_owner_token="owner-1", lease_epoch=3,
            status=contract.REQUEST_FAILED, failure_code="parse_failed",
        )
        settles = conn.settle_calls()
        self.assertEqual(len(settles), 1)
        sql, params = settles[0]
        self.assertIn("SET parse_status = 'failed'", sql)
        self.assertIn("r.parse_status IN ('queued','running')", sql)
        self.assertIn("q.request_id = r.origin_ingest_request_id", sql)
        self.assertIn("q.request_status IN ('success','partial','failed')", sql)
        self.assertEqual(params[-1], "req-1")
        order = [sql.split(" SET")[0] for sql, _ in conn.queries]
        self.assertLess(order.index("UPDATE document_ingest_requests"), order.index("UPDATE document_parse_runs AS r"))

    def test_stale_writer_does_not_settle_the_parse_run(self):
        conn = _Conn(None)
        with self.assertRaises(requests.LeaseLost):
            requests.finish_request_fenced(
                conn, request_id="req-1", lease_owner_token="stale", lease_epoch=2,
                status=contract.REQUEST_FAILED,
            )
        self.assertEqual(conn.settle_calls(), [])

    def test_queue_delivery_failure_also_settles(self):
        conn = _Conn(None)
        requests.fail_request_enqueue(conn, request_id="req-2", reason="redis down")
        self.assertEqual([params[-1] for _, params in conn.settle_calls()], ["req-2"])

    def test_startup_repair_sweeps_runs_left_by_already_ended_requests(self):
        conn = MagicMock()
        with patch.object(requests, "settle_unfinished_parse_runs", return_value=3) as settle, patch.object(
            kb_service, "fetch_all", return_value=[]
        ), patch.object(kb_service, "fetch_one", return_value=None), patch.object(
            kb_service, "_recover_expired_ingest_requests", return_value=0
        ):
            kb_service._do_repair(conn)
        settle.assert_called_once_with(conn)

    def test_sweep_without_request_id_has_no_request_filter(self):
        conn = _Conn(None)
        requests.settle_unfinished_parse_runs(conn)
        sql, params = conn.settle_calls()[0]
        self.assertNotIn("q.request_id = %s", sql)
        self.assertEqual(len(params), 1)


if __name__ == "__main__":
    unittest.main()
