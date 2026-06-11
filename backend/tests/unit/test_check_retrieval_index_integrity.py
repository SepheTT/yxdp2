"""Judgment-matrix tests for scripts/check_retrieval_index_integrity.py.

The decision logic (decide) is a pure function over the PG/Qdrant summaries,
so the matrix is tested with mocked counts - no DB/Qdrant required.

Contract under test (PR4 / offline verify receipt):
  - no KB docs                          -> warn (empty index acceptable)
  - docs exist but chunks missing       -> fail
  - searchable doc without kb chunks    -> fail
  - queued/pending docs                 -> never pass (warn)
  - parse/index failed docs             -> fail + reindex next_action
  - Qdrant unreachable / disabled       -> skipped (PG-side fail still wins)
  - Qdrant points missing for kb chunks -> fail
  - point/chunk count mismatch          -> warn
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

    def test_qdrant_unreachable_is_skipped_when_pg_side_healthy(self) -> None:
        status, reasons, _ = integrity.decide(
            pg_summary(),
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

    def test_pg_unreachable_fails(self) -> None:
        status, reasons, _ = integrity.decide(
            {"reachable": False, "error": "connection refused"},
            qdrant_summary(),
        )
        self.assertEqual(status, "fail")
        self.assertTrue(any("PostgreSQL unreachable" in r for r in reasons))


if __name__ == "__main__":
    unittest.main()
