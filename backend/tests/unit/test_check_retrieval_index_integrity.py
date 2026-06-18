"""Judgment-matrix tests for scripts/check_retrieval_index_integrity.py.

The decision logic (decide) is a pure function over the PG/Qdrant summaries,
so the matrix is tested with mocked counts - no DB/Qdrant required.

Contract under test (PR4 / offline verify receipt):
  - no KB docs                          -> warn (empty index acceptable)
  - docs exist but chunks missing       -> fail
  - searchable doc without kb chunks    -> fail
  - queued/pending/running docs         -> never pass (warn)
  - parse/index failed docs             -> fail + reindex next_action
  - Qdrant unreachable / disabled       -> skipped (PG-side fail still wins)
  - Qdrant kb-scope count call failed   -> skipped with the error attributed
  - Qdrant points missing for kb chunks -> fail
  - point/chunk count mismatch          -> warn
  - next_actions stay deduplicated      -> REINGEST_WAIT appears at most once
"""
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

_SCRIPT_PATH = (
    Path(__file__).resolve().parents[3] / "scripts" / "check_retrieval_index_integrity.py"
)
_SPEC = importlib.util.spec_from_file_location("check_retrieval_index_integrity", _SCRIPT_PATH)
assert _SPEC and _SPEC.loader
integrity = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(integrity)


def pg_summary(**overrides) -> dict:
    base = {
        "reachable": True,
        "error": None,
        "docs_total": 3,
        "searchable_docs": 3,
        "pending_docs": 0,
        "failed_docs": 0,
        "chunks_total": 120,
        "kb_chunks": 100,
        "chunks_table_exists": True,
        "searchable_docs_without_chunks": 0,
    }
    base.update(overrides)
    return base


def qdrant_summary(**overrides) -> dict:
    base = {
        "enabled": True,
        "reachable": True,
        "url": "http://qdrant:6333",
        "collection": "pharmacy_review_chunks",
        "collection_exists": True,
        "points_total": 130,
        "kb_points": 100,
        "error": None,
    }
    base.update(overrides)
    return base


class TestRetrievalIndexJudgmentMatrix(unittest.TestCase):
    def test_healthy_index_passes(self) -> None:
        status, reasons, _ = integrity.decide(pg_summary(), qdrant_summary())
        self.assertEqual(status, "pass")
        self.assertTrue(reasons)

    def test_no_kb_docs_is_warn_not_fail(self) -> None:
        status, reasons, _ = integrity.decide(
            pg_summary(docs_total=0, searchable_docs=0, kb_chunks=0, chunks_total=0),
            qdrant_summary(points_total=0, kb_points=0),
        )
        self.assertEqual(status, "warn")
        self.assertTrue(any("没有 KB 文档" in r for r in reasons))

    def test_docs_without_any_chunks_fails(self) -> None:
        status, _, next_actions = integrity.decide(
            pg_summary(kb_chunks=0, chunks_total=0, searchable_docs_without_chunks=3),
            qdrant_summary(points_total=0, kb_points=0),
        )
        self.assertEqual(status, "fail")
        self.assertTrue(any("reindex_kb.py --all" in a for a in next_actions))
        # next_action must spell out the reingest prerequisites.
        self.assertTrue(any("kb-worker" in a and "Redis" in a for a in next_actions))

    def test_searchable_doc_without_chunks_fails_even_if_totals_nonzero(self) -> None:
        status, reasons, _ = integrity.decide(
            pg_summary(searchable_docs_without_chunks=1),
            qdrant_summary(),
        )
        self.assertEqual(status, "fail")
        self.assertTrue(any("没有任何 chunk" in r for r in reasons))

    def test_pending_docs_never_pass(self) -> None:
        status, reasons, next_actions = integrity.decide(
            pg_summary(pending_docs=2),
            qdrant_summary(),
        )
        self.assertEqual(status, "warn")
        self.assertTrue(any("已入队但尚未完成" in r for r in reasons))
        self.assertTrue(any("is_searchable=true" in a for a in next_actions))

    def test_running_docs_never_pass(self) -> None:
        # kb_worker.py sets parse_status='running' / index_status='running'
        # while processing; the in-flight predicate must include them so the
        # overall status can never be pass while a doc is actively running.
        self.assertIn("running", integrity.IN_FLIGHT_PARSE_STATUSES)
        self.assertIn("running", integrity.IN_FLIGHT_INDEX_STATUSES)
        status, reasons, next_actions = integrity.decide(
            pg_summary(
                pending_docs=1,
                pending_samples=[{
                    "doc_id": "doc-1",
                    "doc_title": "运行中文档",
                    "parse_status": "running",
                    "index_status": "running",
                }],
            ),
            qdrant_summary(),
        )
        self.assertNotEqual(status, "pass")
        self.assertEqual(status, "warn")
        self.assertTrue(any("已入队但尚未完成" in r for r in reasons))
        self.assertTrue(any("is_searchable=true" in a for a in next_actions))

    def test_reingest_wait_not_duplicated_when_failed_and_pending(self) -> None:
        # failed-docs branch already appends REINGEST_WAIT via _need_reingest;
        # the pending branch must not append it a second time.
        _, _, next_actions = integrity.decide(
            pg_summary(failed_docs=1, pending_docs=2),
            qdrant_summary(),
        )
        self.assertEqual(
            next_actions.count(integrity.REINGEST_WAIT), 1,
            f"REINGEST_WAIT duplicated in next_actions: {next_actions}",
        )

    def test_failed_docs_fail_with_next_action(self) -> None:
        status, reasons, next_actions = integrity.decide(
            pg_summary(failed_docs=1),
            qdrant_summary(),
        )
        self.assertEqual(status, "fail")
        self.assertTrue(any("failed" in r for r in reasons))
        self.assertTrue(any("kb-worker" in a for a in next_actions))

    def test_failed_beats_pending_and_skipped(self) -> None:
        status, _, _ = integrity.decide(
            pg_summary(failed_docs=1, pending_docs=2),
            qdrant_summary(reachable=False, error="connection refused"),
        )
        self.assertEqual(status, "fail")

    def test_qdrant_unverifiable_with_searchable_docs_fails(self) -> None:
        # Qdrant is the vector backend but unverifiable (unreachable / auth
        # failure) AND there are searchable KB docs that require vectors:
        # must FAIL, not silently skip (else verify passes with broken vectors).
        for err in ("connection refused", "Qdrant auth failed (HTTP 403); set QDRANT_API_KEY"):
            status, reasons, next_actions = integrity.decide(
                pg_summary(),
                qdrant_summary(reachable=False, collection_exists=False,
                               points_total=None, kb_points=None, error=err),
            )
            self.assertEqual(status, "fail", err)
            self.assertTrue(any("无法验证" in r for r in reasons), err)
            self.assertTrue(any("QDRANT_API_KEY" in a for a in next_actions), err)

    def test_qdrant_unreachable_without_searchable_docs_is_skipped(self) -> None:
        # No searchable KB docs -> nothing requires vectors -> skip is fine.
        status, reasons, _ = integrity.decide(
            pg_summary(docs_total=0, searchable_docs=0, kb_chunks=0, chunks_total=0),
            qdrant_summary(reachable=False, collection_exists=False,
                           points_total=None, kb_points=None,
                           error="connection refused"),
        )
        self.assertEqual(status, "skipped")
        self.assertTrue(any("不可达" in r for r in reasons))

    def test_qdrant_disabled_is_skipped_with_reason(self) -> None:
        status, reasons, _ = integrity.decide(
            pg_summary(),
            qdrant_summary(enabled=False, reachable=False,
                           collection_exists=False, points_total=None,
                           kb_points=None, error="vector retrieval disabled"),
        )
        self.assertEqual(status, "skipped")
        self.assertTrue(any("跳过" in r for r in reasons))

    def test_missing_collection_with_searchable_docs_fails(self) -> None:
        status, reasons, _ = integrity.decide(
            pg_summary(),
            qdrant_summary(collection_exists=False, points_total=None, kb_points=None),
        )
        self.assertEqual(status, "fail")
        self.assertTrue(any("不存在" in r for r in reasons))

    def test_kb_count_error_is_skipped_with_error_attributed(self) -> None:
        # Collection GET succeeded (reachable, exists) but the kb-scope
        # points/count call failed (e.g. timeout): the count is unknown,
        # not proven missing -> skipped, with the Qdrant error in the reason.
        status, reasons, _ = integrity.decide(
            pg_summary(),
            qdrant_summary(
                kb_points=None,
                error="Qdrant kb-scope count failed: timed out",
            ),
        )
        self.assertEqual(status, "skipped")
        self.assertTrue(any("timed out" in r for r in reasons))
        self.assertTrue(any("点数未知" in r for r in reasons))
        self.assertFalse(any("points=unknown" in r for r in reasons))

    def test_zero_kb_points_with_chunks_fails(self) -> None:
        status, _, next_actions = integrity.decide(
            pg_summary(),
            qdrant_summary(points_total=30, kb_points=0),
        )
        self.assertEqual(status, "fail")
        self.assertTrue(any("reindex_kb.py --all" in a for a in next_actions))

    def test_count_mismatch_beyond_tolerance_warns(self) -> None:
        status, reasons, _ = integrity.decide(
            pg_summary(kb_chunks=100),
            qdrant_summary(kb_points=50),
        )
        self.assertEqual(status, "warn")
        self.assertTrue(any("不匹配" in r for r in reasons))

    def test_count_mismatch_within_tolerance_passes(self) -> None:
        status, _, _ = integrity.decide(
            pg_summary(kb_chunks=100),
            qdrant_summary(kb_points=95),
        )
        self.assertEqual(status, "pass")

    def test_skipped_placeholder_docs_do_not_block_index_pass(self) -> None:
        # Runtime seeds may include optional placeholder KB rows with no source
        # file. Once reindex_kb.py marks them skipped, they should be visible
        # in the report but not treated as in-flight work.
        status, reasons, _ = integrity.decide(
            pg_summary(
                docs_total=7,
                searchable_docs=2,
                pending_docs=0,
                skipped_docs=5,
                kb_chunks=25,
                chunks_total=25,
            ),
            qdrant_summary(kb_points=23),
        )
        self.assertEqual(status, "pass")
        self.assertTrue(any("KB docs=7" in r for r in reasons))

    def test_pg_unreachable_fails(self) -> None:
        status, reasons, _ = integrity.decide(
            {"reachable": False, "error": "connection refused"},
            qdrant_summary(),
        )
        self.assertEqual(status, "fail")
        self.assertTrue(any("PostgreSQL unreachable" in r for r in reasons))


if __name__ == "__main__":
    unittest.main()
