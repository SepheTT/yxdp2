"""Library ↔ task-queue split: availability, queue eligibility and scan bounds.

Three contracts are pinned here, each of which was a real way to get this wrong:

* `available` must mean "chat can actually resolve this document", not "a parse
  succeeded" — otherwise the library offers 问答 on a file that errors on click.
* a saved target only leaves the queue while its snapshot still matches; a
  re-reviewed target has no new result row, so comparing status alone would
  retire work that is not finished.
* the library page must never walk the workbench directory, no matter how the
  summary is assembled.
"""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services import document_knowledge_availability_service as availability
from app.services import document_distillation_workspace_service as workspace


def _run(**overrides):
    base = {
        "run_id": "trun_1",
        "run_kind": "targeted_derivation",
        "targeted_status": "review_pending",
        "stage": "review",
        "status": "review_pending",
        "source_run_id": "srun_1",
        "source_parse_run_id": "prun_1",
        "source_document_ir_hash": "irhash_1",
        "current_scope_hash": "scope_1",
        "current_decisions_hash": "dec_1",
        "objective_text": "目标 A",
        "updated_at": "2026-07-30T00:00:00Z",
        "progress_percent": 100,
    }
    base.update(overrides)
    return base


def _result(**overrides):
    base = {
        "target_run_id": "trun_1",
        "status": "saved",
        "scope_hash": "scope_1",
        "decisions_hash": "dec_1",
    }
    base.update(overrides)
    return base


_SOURCE = {"source_run_id": "srun_1", "parse_run_id": "prun_1", "document_ir_hash": "irhash_1"}


class QueueEligibilityTests(unittest.TestCase):
    def test_saved_with_matching_snapshot_leaves_the_queue(self):
        self.assertEqual(workspace._target_pair_status(_run(), _result(), source=_SOURCE), "saved")

    def test_changed_decisions_return_the_target_to_review(self):
        status = workspace._target_pair_status(
            _run(current_decisions_hash="dec_2"), _result(), source=_SOURCE
        )
        self.assertEqual(status, "review_pending")

    def test_changed_scope_returns_the_target_to_review(self):
        status = workspace._target_pair_status(
            _run(current_scope_hash="scope_2"), _result(), source=_SOURCE
        )
        self.assertEqual(status, "review_pending")

    def test_unreadable_snapshot_is_not_treated_as_unchanged(self):
        """`None` means the snapshot could not be read. It is not agreement."""
        for missing in ("current_scope_hash", "current_decisions_hash"):
            with self.subTest(missing=missing):
                status = workspace._target_pair_status(
                    _run(**{missing: None}), _result(), source=_SOURCE
                )
                self.assertEqual(status, "review_pending")

    def test_empty_decisions_hash_still_matches_a_first_save(self):
        """`""` is the real hash of "no decisions file yet" and must compare equal,
        not be mistaken for the unreadable case."""
        status = workspace._target_pair_status(
            _run(current_decisions_hash=""), _result(decisions_hash=""), source=_SOURCE
        )
        self.assertEqual(status, "saved")

    def test_source_anchor_drift_outranks_a_saved_result(self):
        status = workspace._target_pair_status(
            _run(source_document_ir_hash="irhash_2"), _result(), source=_SOURCE
        )
        self.assertEqual(status, "stale")

    def test_no_saved_result_stays_in_review(self):
        self.assertEqual(workspace._target_pair_status(_run(), None, source=_SOURCE), "review_pending")


class QueueTabTests(unittest.TestCase):
    def test_finished_and_stale_targets_never_occupy_a_tab(self):
        for status in ("saved", "stale", "discarded", "cancelled"):
            with self.subTest(status=status):
                self.assertIsNone(workspace._queue_tab_for_target(status))

    def test_unfinished_targets_map_to_their_tab(self):
        self.assertEqual(workspace._queue_tab_for_target("running"), workspace.QUEUE_TAB_RUNNING)
        self.assertEqual(workspace._queue_tab_for_target("prepared"), workspace.QUEUE_TAB_RUNNING)
        self.assertEqual(workspace._queue_tab_for_target("review_pending"), workspace.QUEUE_TAB_REVIEW)
        self.assertEqual(workspace._queue_tab_for_target("failed"), workspace.QUEUE_TAB_ATTENTION)


class AvailabilityTests(unittest.TestCase):
    """`available` is exactly `resolve_chat_context` succeeding."""

    def _classify(self, error: Exception | None, *, source_ok: bool = True):
        conn = MagicMock()
        chat = MagicMock(side_effect=error) if error else MagicMock(return_value={})
        source = MagicMock() if source_ok else MagicMock(side_effect=ValueError("source_run_not_ready"))
        with patch.object(availability, "resolve_chat_context", chat), \
             patch.object(availability, "resolve_current_source_run", source):
            return availability.classify_document_availability(conn, "doc_1")

    def test_resolvable_context_is_available(self):
        self.assertEqual(self._classify(None)[0], availability.AVAILABILITY_AVAILABLE)

    def test_parsed_but_empty_source_index_is_not_available(self):
        """parse 成功 + source_chunk_count=0 → building, never available."""
        state, reason = self._classify(ValueError("document_source_index_unavailable"))
        self.assertEqual(state, availability.AVAILABILITY_BUILDING)
        self.assertEqual(reason, "document_source_index_unavailable")

    def test_current_version_projection_gate_blocks_availability(self):
        """The kb_documents projection gate — index_status/is_searchable — is part
        of chat resolution, so a version that fails it is not 具备文档知识."""
        state, reason = self._classify(ValueError("distilled_document_projection_unavailable"))
        self.assertIn(state, {availability.AVAILABILITY_BUILDING, availability.AVAILABILITY_FAILED})
        self.assertNotEqual(state, availability.AVAILABILITY_AVAILABLE)
        self.assertEqual(reason, "distilled_document_projection_unavailable")

    def test_non_consumable_binding_blocks_availability(self):
        state, _ = self._classify(ValueError("distilled_version_no_consumable_items"))
        self.assertEqual(state, availability.AVAILABILITY_FAILED)

    def test_unparsed_document_is_failed_not_building(self):
        state, _ = self._classify(ValueError("source_run_not_ready"), source_ok=False)
        self.assertEqual(state, availability.AVAILABILITY_FAILED)

    def test_filter_values_are_validated(self):
        self.assertEqual(availability.normalize_document_knowledge_filter(None), "all")
        self.assertEqual(availability.normalize_document_knowledge_filter(" Available "), "available")
        with self.assertRaises(ValueError):
            availability.normalize_document_knowledge_filter("ready")

    def test_available_file_ids_only_returns_answerable_files(self):
        ids = availability.available_file_ids(
            {
                "f1": {"availability": "available"},
                "f2": {"availability": "building"},
                "f3": {"availability": "failed"},
            }
        )
        self.assertEqual(ids, {"f1"})


class ScanBoundaryTests(unittest.TestCase):
    def test_library_listing_never_scans_the_workbench(self):
        """The library page must not pay for a workbench walk — not for the filter
        and not for the per-row summary."""
        from app.services import library_file_service

        conn = MagicMock()
        with patch.object(workspace, "_scan_runs", side_effect=AssertionError("_scan_runs called")), \
             patch.object(library_file_service, "resolve_document_knowledge_availability", return_value={}), \
             patch.object(library_file_service, "fetch_one", return_value={"total": 0}), \
             patch.object(library_file_service, "fetch_all", return_value=[]), \
             patch.object(library_file_service, "_visibility_where", return_value=("TRUE", [])), \
             patch.object(library_file_service, "refresh_storage_status_for_rows", return_value=[]):
            result = library_file_service.list_library_files(
                conn, user_id="u1", is_admin=True, document_knowledge="available"
            )
        self.assertEqual(result["items"], [])

    def test_summary_is_attached_without_payload(self):
        from app.services.library_file_service import _attach_document_knowledge_summary

        items = [{"file_id": "f1"}, {"file_id": "f2"}]
        _attach_document_knowledge_summary(
            items,
            {"f1": {"document_id": "doc_1", "availability": "available", "chat_status": "ready"}},
        )
        self.assertEqual(items[0]["document_knowledge_summary"]["availability"], "available")
        self.assertEqual(items[0]["document_knowledge_summary"]["document_id"], "doc_1")
        # A file with no distilled document says so explicitly.
        self.assertEqual(items[1]["document_knowledge_summary"]["availability"], "none")
        for item in items:
            self.assertNotIn("result_items_json", item["document_knowledge_summary"])


class ExactBindingTests(unittest.TestCase):
    """具备文档知识 must follow the exact file→document binding, never a digest.

    Two files with identical bytes are still two files. Inheriting a document
    through `file_sha256` is what the relationship resolver refuses as
    `identity_unproven`, and doing it here would let file B advertise 问答 on the
    strength of file A's parse.
    """

    def test_binding_query_uses_parse_run_source_file_id(self):
        captured: dict[str, str] = {}

        def _fetch_all(_conn, sql, *args, **kwargs):
            captured["sql"] = " ".join(str(sql).split())
            return []

        with patch.object(availability, "fetch_all", side_effect=_fetch_all):
            availability.resolve_document_knowledge_availability(MagicMock())
        sql = captured["sql"]
        self.assertIn("document_parse_runs", sql)
        self.assertIn("source_file_id", sql)
        self.assertNotIn("file_sha256", sql)
        self.assertNotIn("logical_source_key", sql)

    def test_same_digest_other_file_does_not_inherit_the_document(self):
        """Only the bound file appears in the map; its twin is absent."""
        rows = [{"document_id": "doc-1", "file_id": "file-bound"}]
        with patch.object(availability, "fetch_all", return_value=rows), \
             patch.object(availability, "classify_document_availability", return_value=("available", "ready")):
            result = availability.resolve_document_knowledge_availability(MagicMock())
        self.assertEqual(set(result), {"file-bound"})
        self.assertNotIn("file-same-bytes", result)


class NoneFilterTests(unittest.TestCase):
    def test_none_excludes_every_file_that_has_document_knowledge(self):
        """未建立 means no knowledge exists — not "not answerable yet". A building
        or failed document has been established and must not invite the user to
        start it again."""
        from app.services import library_file_service

        captured: dict[str, tuple] = {}

        def _fetch_one(_conn, sql, params=()):
            captured["sql"] = " ".join(str(sql).split())
            captured["params"] = tuple(params)
            return {"total": 0}

        knowledge_map = {
            "file-available": {"availability": "available", "document_id": "d1"},
            "file-building": {"availability": "building", "document_id": "d2"},
            "file-failed": {"availability": "failed", "document_id": "d3"},
        }
        with patch.object(library_file_service, "resolve_document_knowledge_availability", return_value=knowledge_map), \
             patch.object(library_file_service, "fetch_one", side_effect=_fetch_one), \
             patch.object(library_file_service, "fetch_all", return_value=[]), \
             patch.object(library_file_service, "_visibility_where", return_value=("TRUE", [])), \
             patch.object(library_file_service, "refresh_storage_status_for_rows", return_value=[]):
            library_file_service.list_library_files(
                MagicMock(), user_id="u1", is_admin=True, document_knowledge="none"
            )
        self.assertIn("NOT IN", captured["sql"])
        for file_id in knowledge_map:
            self.assertIn(file_id, captured["params"])


class QueueReasonTests(unittest.TestCase):
    """A queue row's tab has to come from why chat refused, not from the source
    run's status: a published version that stopped being consumable leaves the
    source run at `source_ready`, and filing that under 进行中 makes the page poll
    every five seconds for a job that does not exist."""

    def _source_task(self, chat_error, source_run, *, source_resolvable=True):
        """Drive the *real* chain: resolve_chat_context → classify_document_availability
        → _document_availability → list_workspace_tasks.

        Only `resolve_chat_context` and `resolve_current_source_run` are stubbed —
        they are the boundary this module does not own. Patching
        `_document_availability` instead (as an earlier version of this test did)
        let a wrong classification pass, because the test was asserting against a
        value it had supplied itself.
        """
        conn = MagicMock()
        documents = [{"document_id": "doc-1", "title": "共识", "updated_at": "2026-07-30"}]
        chat = MagicMock(side_effect=chat_error) if chat_error else MagicMock(return_value={})
        current_source = (
            MagicMock(return_value={"source_run_id": "s1", "source_chunk_count": 9})
            if source_resolvable
            else MagicMock(side_effect=ValueError("source_run_not_ready"))
        )
        with patch.object(workspace, "_scan_runs", return_value=[source_run] if source_run else []), \
             patch.object(workspace, "fetch_all", return_value=documents), \
             patch.object(workspace, "resolve_current_source_run", return_value={"source_run_id": "s1"}), \
             patch.object(workspace, "list_all_target_results", return_value={}), \
             patch.object(availability, "resolve_chat_context", chat), \
             patch.object(availability, "resolve_current_source_run", current_source):
            result = workspace.list_workspace_tasks(conn, Path("/unused"))
        return next((row for row in result["tasks"] if row["task_kind"] == "source"), None)

    _READY_SOURCE = {
        "run_kind": "source_ingest", "run_id": "s1", "document_id": "doc-1",
        "status": "completed", "stage": "source_ready", "updated_at": "2026-07-30",
    }

    def test_unconsumable_published_version_is_attention_not_running(self):
        task = self._source_task(
            ValueError("distilled_version_no_consumable_items"), self._READY_SOURCE
        )
        self.assertIsNotNone(task)
        self.assertEqual(task["queue_tab"], workspace.QUEUE_TAB_ATTENTION)
        self.assertEqual(task["queue_reason"], "distilled_version_no_consumable_items")

    def test_projection_gate_failure_is_attention_even_with_a_ready_source(self):
        """The regression this file exists for.

        A published version whose KB projection is missing leaves the source run
        at `source_ready`. Nothing will advance it, so it must not sit in 进行中
        being polled — and the classification has to produce that on its own, not
        because the test said so.
        """
        task = self._source_task(
            ValueError("distilled_document_projection_unavailable"), self._READY_SOURCE
        )
        self.assertEqual(task["queue_reason"], "distilled_document_projection_unavailable")
        self.assertEqual(
            task["queue_tab"],
            workspace.QUEUE_TAB_ATTENTION,
            "a source_ready document with a broken projection has no job to wait for",
        )

    def test_still_indexing_source_stays_in_running(self):
        building_source = {
            "run_kind": "source_ingest", "run_id": "s1", "document_id": "doc-1",
            "status": "running", "stage": "parsing", "updated_at": "2026-07-30",
        }
        task = self._source_task(
            ValueError("document_source_index_unavailable"), building_source
        )
        self.assertEqual(task["queue_tab"], workspace.QUEUE_TAB_RUNNING)
        self.assertEqual(task["queue_reason"], "document_source_index_unavailable")

    def test_unparsed_document_is_attention(self):
        task = self._source_task(
            ValueError("source_run_not_ready"), None, source_resolvable=False
        )
        self.assertEqual(task["queue_tab"], workspace.QUEUE_TAB_ATTENTION)

    def test_answerable_document_produces_no_source_task(self):
        self.assertIsNone(self._source_task(None, None))


class DetailHydrationTests(unittest.TestCase):
    """The file *detail* response must carry the knowledge summary too.

    The client hydrates the detail over the list row it already has, so a detail
    payload without the summary silently erases it — and the panel falls back to
    offering 问答 on a document that cannot answer. Nothing in the list-level
    tests can catch that, because the list response was correct all along.
    """

    def test_detail_endpoint_attaches_the_same_summary_as_the_list(self):
        import inspect

        from app.api.v1 import library as library_api

        source = inspect.getsource(library_api.get_file)
        self.assertIn("_attach_document_knowledge_summary", source)
        self.assertIn("resolve_document_knowledge_availability", source)

    def test_detail_and_list_use_one_resolver(self):
        """Two resolvers would drift; the detail must reuse the list's map."""
        from app.api.v1 import library as library_api
        from app.services import library_file_service

        self.assertIs(
            library_api.resolve_document_knowledge_availability,
            library_file_service.resolve_document_knowledge_availability,
        )


class LazyStaleSyncTests(unittest.TestCase):
    def test_task_queue_does_not_close_stale_state(self):
        """The global queue stopped walking finished documents, so it is also no
        longer the place that converges their anchors — it must not write."""
        import inspect

        source = inspect.getsource(workspace.list_workspace_tasks)
        self.assertNotIn("apply_source_anchor_rule", source)
        self.assertNotIn("staled_target_runs", source)

    def test_workspace_endpoint_no_longer_syncs_stale_runs(self):
        import inspect

        from app.api.v1 import document_distillation as api

        source = inspect.getsource(api.api_document_distillation_workspace)
        self.assertIn("list_workspace_tasks", source)
        self.assertNotIn("_sync_staled_target_runs", source)
        # Read-only: a queue render must not commit.
        self.assertIn("rollback", source)

    def test_single_document_workspace_still_syncs(self):
        """Lazy sync has to land somewhere — the single-document view keeps it."""
        import inspect

        from app.api.v1 import document_distillation as api

        source = inspect.getsource(api.api_document_distillation_document_workspace)
        self.assertIn("_sync_staled_target_runs", source)


if __name__ == "__main__":
    unittest.main()
