"""Lease fencing for canonical document ingest: renewal, latching, activation.

A single parse can burn most of the 1800s job timeout while the lease TTL is
2100s, so the lease is only safe if it is renewed *while* the stage runs, and if
losing it stops the owning worker before its next durable write. These tests
cover both halves — the renewal loop and the gate in front of every stage write —
plus the end guarantee they exist for: a worker that lost the lease cannot
activate a parse run.
"""
from __future__ import annotations

import contextlib
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services import canonical_ingest_service as canonical
from app.services import document_ingest_contract as contract
from app.services import document_ingest_request_service as requests


class _Cursor:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row

    def fetchall(self):
        return [self._row] if self._row else []


class _FakeConn:
    """psycopg-shaped connection that answers by query fragment, in order."""

    def __init__(self, routes: list[tuple[str, object]] | None = None):
        self._routes = routes or []
        self.queries: list[tuple[str, tuple]] = []
        self.commits = 0
        self.rollbacks = 0

    def execute(self, query, params=()):
        flat = " ".join(str(query).split())
        self.queries.append((flat, params))
        for fragment, row in self._routes:
            if fragment in flat:
                return _Cursor(row)
        return _Cursor(None)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def wrote(self, fragment: str) -> bool:
        return any(fragment in sql for sql, _ in self.queries)


@contextlib.contextmanager
def _factory_for(conn):
    yield conn


class LeaseRenewalTests(unittest.TestCase):
    def _heartbeat(self, *, renewed_row, **kwargs):
        conn = _FakeConn([("UPDATE document_ingest_requests", renewed_row)])
        heartbeat = requests.LeaseHeartbeat(
            request_id="req-1",
            lease_owner_token="tok-1",
            lease_epoch=3,
            conn_factory=lambda: _factory_for(conn),
            **kwargs,
        )
        return heartbeat, conn

    def test_ttl_and_renew_interval_match_the_frozen_contract(self):
        self.assertEqual(contract.LEASE_TTL_SECONDS, 2100)
        self.assertEqual(contract.LEASE_RENEW_INTERVAL_SECONDS, 60)

    def test_renewal_extends_the_ttl_for_the_owning_token_and_epoch(self):
        heartbeat, conn = self._heartbeat(renewed_row={"request_id": "req-1"})

        self.assertTrue(heartbeat.renew_once())

        sql, params = conn.queries[-1]
        self.assertIn("lease_expires_at = NOW() + INTERVAL '2100 seconds'", sql)
        self.assertIn("WHERE request_id = %s AND lease_owner_token = %s AND lease_epoch = %s", sql)
        self.assertEqual(params[1:], ("req-1", "tok-1", 3))
        self.assertIsNone(heartbeat.lost)
        heartbeat.check()

    def test_renewal_uses_its_own_connection_never_the_caller_s(self):
        heartbeat, renewal_conn = self._heartbeat(renewed_row={"request_id": "req-1"})
        caller_conn = _FakeConn([])

        heartbeat.renew_once()

        self.assertEqual(caller_conn.queries, [])
        self.assertEqual(len(renewal_conn.queries), 1)

    def test_background_loop_keeps_renewing_until_stopped(self):
        heartbeat, conn = self._heartbeat(
            renewed_row={"request_id": "req-1"}, interval_seconds=0.01
        )

        with heartbeat:
            deadline = time.monotonic() + 5
            while len(conn.queries) < 3 and time.monotonic() < deadline:
                time.sleep(0.01)
            renewals_while_running = len(conn.queries)

        self.assertGreaterEqual(renewals_while_running, 3)
        # stop() joins the thread: no renewal may outlive the attempt it fences.
        after_stop = len(conn.queries)
        time.sleep(0.05)
        self.assertEqual(len(conn.queries), after_stop)
        self.assertFalse(any(thread.name.startswith("lease-heartbeat") for thread in threading.enumerate()))

    def test_lost_lease_is_latched_and_fences_before_the_next_write(self):
        # The renewal UPDATE matching no row means another epoch owns the request.
        heartbeat, _ = self._heartbeat(renewed_row=None)

        self.assertFalse(heartbeat.renew_once())
        self.assertIsInstance(heartbeat.lost, requests.LeaseLost)
        with self.assertRaises(requests.LeaseLost):
            heartbeat.check()

        write_conn = _FakeConn([])
        with self.assertRaises(requests.LeaseLost):
            heartbeat.fence(write_conn)
        # Latched loss fails on its own; the fence never gets as far as a query.
        self.assertEqual(write_conn.queries, [])

    def test_transient_renewal_error_is_retried_not_latched(self):
        @contextlib.contextmanager
        def broken_factory():
            raise RuntimeError("pool exhausted")
            yield  # pragma: no cover

        heartbeat = requests.LeaseHeartbeat(
            request_id="req-1", lease_owner_token="tok-1", lease_epoch=3, conn_factory=broken_factory
        )

        self.assertTrue(heartbeat.renew_once())
        self.assertIsNone(heartbeat.lost)
        heartbeat.check()

    def test_fence_re_reads_the_lease_row_while_still_owned(self):
        heartbeat, _ = self._heartbeat(renewed_row={"request_id": "req-1"})
        write_conn = _FakeConn(
            [("SELECT * FROM document_ingest_requests", {"request_id": "req-1", "request_status": "running"})]
        )

        self.assertEqual(heartbeat.fence(write_conn)["request_id"], "req-1")
        self.assertEqual(len(write_conn.queries), 1)

    def test_fence_fails_when_the_lease_row_moved_on_even_without_a_latch(self):
        heartbeat, _ = self._heartbeat(renewed_row={"request_id": "req-1"})
        write_conn = _FakeConn([])  # no row matches this (token, epoch)

        with self.assertRaises(requests.LeaseLost):
            heartbeat.fence(write_conn)


class ActivationFencingTests(unittest.TestCase):
    """A lost lease must make activation impossible, not merely unlikely."""

    def _activate(self, lease_row):
        conn = _FakeConn(
            [
                (
                    "FROM kb_documents WHERE doc_id = %s FOR UPDATE",
                    {
                        "doc_id": "doc-1",
                        "source_file_id": "file-1",
                        "active_parse_run_id": None,
                        "current_ingest_request_id": "req-1",
                    },
                ),
                ("SELECT * FROM document_ingest_requests", lease_row),
            ]
        )
        with patch("app.retrieval.pg_fts.set_retrieval_chunks_searchable_by_run") as flip:
            with self.assertRaises(requests.LeaseLost) as caught:
                canonical.activate_parse_run(
                    conn,
                    request_id="req-1",
                    lease_owner_token="tok-1",
                    lease_epoch=3,
                    doc_id="doc-1",
                    parse_run_id="run-1",
                    write_token="wt-1",
                    projection_hash="ph-1",
                    warning_codes=[],
                    graph_status="not_applicable",
                )
        return conn, flip, caught.exception

    def _assert_nothing_was_activated(self, conn, flip):
        self.assertFalse(conn.wrote("UPDATE kb_chunks SET projection_status = 'verified'"))
        self.assertFalse(conn.wrote("SET active_parse_run_id = %s"))
        flip.assert_not_called()

    def test_activation_is_refused_when_another_epoch_owns_the_request(self):
        conn, flip, exc = self._activate(None)

        self.assertEqual(exc.reason, "lease_lost")
        self._assert_nothing_was_activated(conn, flip)

    def test_activation_is_refused_when_the_request_already_terminated(self):
        conn, flip, exc = self._activate({"request_id": "req-1", "request_status": contract.REQUEST_FAILED})

        self.assertEqual(exc.reason, "request_terminal")
        self._assert_nothing_was_activated(conn, flip)

    def test_activation_receipt_contains_optional_reconciliation_result(self):
        lease_row = {
            "request_id": "req-1",
            "request_status": contract.REQUEST_RUNNING,
        }
        conn = _FakeConn(
            [
                (
                    "FROM kb_documents WHERE doc_id = %s FOR UPDATE",
                    {
                        "doc_id": "doc-1",
                        "source_file_id": "file-1",
                        "active_parse_run_id": None,
                        "current_ingest_request_id": "req-1",
                    },
                ),
                ("SELECT * FROM document_ingest_requests", lease_row),
            ]
        )
        reconciliation = {
            "status": "rebound",
            "document_id": "workbench-1",
            "old_source_document_id": "old-doc",
            "new_source_document_id": "doc-1",
        }
        with patch(
            "app.retrieval.pg_fts.set_retrieval_chunks_searchable_by_run"
        ), patch(
            "app.services.document_distillation_lifecycle_service.reconcile_reuploaded_source_document",
            return_value=reconciliation,
        ), patch.object(requests, "record_stage", return_value={}) as record_stage, patch.object(
            requests, "finish_request"
        ):
            result = canonical.activate_parse_run(
                conn,
                request_id="req-1",
                lease_owner_token="tok-1",
                lease_epoch=3,
                doc_id="doc-1",
                parse_run_id="run-1",
                write_token="wt-1",
                projection_hash="ph-1",
                warning_codes=[],
                graph_status="not_applicable",
            )

        self.assertEqual(reconciliation, result["document_knowledge_reconciliation"])
        self.assertEqual(
            reconciliation,
            record_stage.call_args.kwargs["outputs"]["document_knowledge_reconciliation"],
        )


class CanonicalIngestFenceWiringTests(unittest.TestCase):
    """Every stage that writes has to be preceded by the fence, in order."""

    def _run(self, *, fence_error: Exception | None = None):
        trace: list[str] = []
        claimed = {
            "request_id": "req-1",
            "lease_owner_token": "tok-1",
            "lease_epoch": 3,
            "source_document_id": "doc-1",
            "operation_kind": contract.OPERATION_ENSURE,
            "created_by": "system",
            "target_parse_run_id": None,
        }
        document = {
            "doc_id": "doc-1",
            "source_file_id": "file-1",
            "file_sha256": "sha-1",
            "parse_strategy": "fast",
            "visibility_scope": "user",
            "owner_user_id": None,
            "folder_id": None,
            "doc_title": "T",
            "doc_version": "uploaded",
            "doc_type": "unknown",
            "source_channel": "kb_upload",
        }
        projection = {
            "chunks": [{"chunk_id": "c1", "text_hash": "th-1"}],
            "projection_hash": "ph-1",
            "parse_run_id": "run-1",
        }
        conn = _FakeConn([("UPDATE document_ingest_requests SET request_status = 'running'", claimed)])
        resolve_kwargs: dict = {}

        class _StubHeartbeat:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

            def start(self):
                trace.append("heartbeat:start")
                return self

            def stop(self):
                trace.append("heartbeat:stop")

            def check(self):
                if fence_error is not None:
                    raise fence_error

            def fence(self, _conn):
                trace.append("fence")
                self.check()
                return {}

        def _step(name, value):
            def _inner(*_args, **_kwargs):
                trace.append(name)
                return value

            return _inner

        def _resolve(*_args, **kwargs):
            resolve_kwargs.update(kwargs)
            trace.append("resolve_parse_run")
            return "run-1", {"document_ir": {"ir_hash": "ir-1"}}, True, "synthetic-parse-fact-hash"

        with patch.object(requests, "LeaseHeartbeat", _StubHeartbeat), \
             patch.object(requests, "record_stage", return_value={}), \
             patch.object(requests, "finish_request"), \
             patch.object(canonical, "_load_document", return_value=document), \
             patch.object(canonical, "_source_path", return_value=Path("/tmp/a.pdf")), \
             patch("app.services.system_settings_service.get_kb_default_pdf_parse_strategy",
                   return_value="fast"), \
             patch.object(canonical, "resolve_parse_policy", return_value={
                 "snapshot": {"external_transmission_authorized": False},
                 "warning_codes": [],
                 "effective_strategy": "fast",
                 "structure_capability_degraded": False,
                 "policy": {"mode": "disabled"},
             }), \
             patch.object(canonical, "_resolve_parse_run", side_effect=_resolve), \
             patch.object(canonical, "build_document_retrieval_projection", return_value=projection), \
             patch.object(canonical, "_stage_local_chunks", side_effect=_step("stage:local", 1)), \
             patch.object(canonical, "_stage_remote_projection",
                          side_effect=_step("stage:remote", {"pg_rows": 1, "qdrant_points": 1})), \
             patch.object(canonical, "_stage_graph",
                          side_effect=_step("stage:graph", {"graph_status": "not_applicable"})), \
             patch.object(canonical, "_verify_three_way", side_effect=_step("verify", {"local_count": 1})), \
             patch.object(canonical, "structured_tables_trustworthy", return_value=True), \
             patch.object(canonical, "cutover_allowed", return_value=True), \
             patch.object(contract, "unified_ingest_mode", return_value=contract.MODE_ACTIVE), \
             patch.object(canonical, "activate_parse_run", side_effect=_step(
                 "activate", {
                     "availability_state": "ready",
                     "excluded_page_numbers": [],
                     "active_parse_run_id": "run-1",
                     "document_knowledge_reconciliation": {"status": "no_candidate"},
                 })):
            result = canonical.run_canonical_ingest(conn, request_id="req-1")

        return result, trace, conn, resolve_kwargs

    def test_each_writing_stage_is_fenced_immediately_before_it_writes(self):
        result, trace, _, resolve_kwargs = self._run()

        self.assertEqual(result["status"], "success")
        self.assertEqual(
            trace,
            [
                "heartbeat:start",
                "resolve_parse_run",
                "fence",
                "fence",
                "stage:local",
                "fence",
                "stage:remote",
                "fence",
                "stage:graph",
                "verify",
                "fence",
                "activate",
                "heartbeat:stop",
            ],
        )
        # The parse stage fences on the same heartbeat, after OCR has returned.
        self.assertIn("heartbeat", resolve_kwargs)

    def test_lost_lease_stops_the_run_before_any_stage_write_or_activation(self):
        result, trace, conn, _ = self._run(fence_error=requests.LeaseLost("req-1"))

        self.assertEqual(result["status"], "fenced")
        self.assertEqual(result["reason"], "lease_lost")
        self.assertEqual(trace, ["heartbeat:start", "resolve_parse_run", "fence", "heartbeat:stop"])
        self.assertNotIn("stage:local", trace)
        self.assertNotIn("activate", trace)
        self.assertEqual(conn.rollbacks, 1)


if __name__ == "__main__":
    unittest.main()
