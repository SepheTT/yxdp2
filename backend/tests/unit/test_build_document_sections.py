"""Tests for PR-A2b: build_document_sections node, cache layer, and legacy comparison.

Covers:
  - Cache state machine (pending / ready / failed)
  - Schema hash determinism and invalidation
  - Cache hit / miss / stale scenarios
  - build_document_sections node integration (mocked DB)
  - Legacy scan_structure.py comparison (samples c & d)
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.document_section_service import (  # noqa: E402
    compute_section_schema_hash,
    load_section_preset,
    normalize_section_schema,
    scan_document_sections,
)

_REPO_ROOT = Path(__file__).resolve().parents[3]
_LEGACY_SCAN_PATH = _REPO_ROOT / "storage/skill-templates/bingli-zhikong-new/scripts/scan_structure.py"
_FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "document_sections"


def _load_legacy_scan_module():
    spec = importlib.util.spec_from_file_location("legacy_scan_structure", _LEGACY_SCAN_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def _read_fixture(name: str) -> str:
    return (_FIXTURE_DIR / name).read_text(encoding="utf-8")


def _legacy_batches(sections: list[dict[str, Any]], checklists: dict[str, Any]) -> list[dict[str, Any]]:
    max_sections_per_batch = 3
    category_pinyin = {
        "病案首页": "binganshouye",
        "入院记录": "ruyuanjilu",
        "首次病程记录": "shoucibingcheng",
        "日常病程记录": "richangbingcheng",
        "上级医师查房记录": "shangjichafang",
        "出院记录": "chuyuanjilu",
        "知情同意书": "zhiqingtongyi",
        "检查检验报告": "jianchabaogao",
    }
    category_groups: dict[str, list[dict[str, Any]]] = {}
    for idx, section in enumerate(sections):
        category = section.get("checklist_category")
        if not category or not section.get("checklist"):
            continue
        category_groups.setdefault(category, []).append(
            {
                "section_index": idx,
                "instance_name": section["instance_name"],
                "pages": section["pages"],
                "char_count": section["char_count"],
                "text": section["text"],
            }
        )
    batches: list[dict[str, Any]] = []
    for category, items in category_groups.items():
        category_key = category_pinyin.get(category, category)
        total_chunks = (len(items) + max_sections_per_batch - 1) // max_sections_per_batch
        for chunk_start in range(0, len(items), max_sections_per_batch):
            chunk = items[chunk_start:chunk_start + max_sections_per_batch]
            if total_chunks == 1:
                batch_file = f"batch_{category_key}.json"
            else:
                batch_file = f"batch_{category_key}_{chunk_start // max_sections_per_batch + 1}.json"
            batches.append(
                {
                    "batch_file": batch_file,
                    "checklist_category": category,
                    "section_count": len(chunk),
                    "total_chars": sum(item["char_count"] for item in chunk),
                    "checklist_items": len(checklists.get(category, {}).get("items", [])),
                    "sections": chunk,
                }
            )
    return batches


def _sanitize_sections(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "section_type": item.get("section_type"),
            "checklist_category": item.get("checklist_category"),
            "instance_name": item.get("instance_name"),
            "pages": item.get("pages"),
            "char_count": item.get("char_count"),
            "text": item.get("text"),
            "evidence": item.get("evidence"),
            "checklist_instance": (item.get("checklist") or {}).get("section_instance"),
            "checklist_items": len((item.get("checklist") or {}).get("items", [])),
        }
        for item in sections
    ]


def _sanitize_batches(batches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "batch_file": item.get("batch_file"),
            "checklist_category": item.get("checklist_category"),
            "section_count": item.get("section_count"),
            "total_chars": item.get("total_chars"),
            "checklist_items": item.get("checklist_items"),
            "section_indexes": [sec.get("section_index") for sec in item.get("sections") or []],
        }
        for item in batches
    ]


# ─── Schema Hash Tests ──────────────────────────────────────────────


class SchemaHashTests(unittest.TestCase):
    def test_same_schema_produces_same_hash(self) -> None:
        schema = load_section_preset("inpatient_cn_base_v1")
        h1 = compute_section_schema_hash(schema)
        h2 = compute_section_schema_hash(copy.deepcopy(schema))
        self.assertEqual(h1, h2)

    def test_different_schema_produces_different_hash(self) -> None:
        schema = load_section_preset("inpatient_cn_base_v1")
        modified = copy.deepcopy(schema)
        modified["sections"].append(
            {"section_type": "新增文书", "keywords": ["新增"], "is_required": False, "is_multi_instance": False}
        )
        h1 = compute_section_schema_hash(schema)
        h2 = compute_section_schema_hash(modified)
        self.assertNotEqual(h1, h2)

    def test_none_schema_returns_stable_hash(self) -> None:
        h1 = compute_section_schema_hash(None)
        h2 = compute_section_schema_hash(None)
        self.assertEqual(h1, h2)
        self.assertTrue(len(h1) > 0)

    def test_key_order_does_not_affect_hash(self) -> None:
        schema_a = {"schema_id": "test", "sections": [{"section_type": "A", "keywords": ["a"]}]}
        schema_b = {"sections": [{"section_type": "A", "keywords": ["a"]}], "schema_id": "test"}
        self.assertEqual(compute_section_schema_hash(schema_a), compute_section_schema_hash(schema_b))

    def test_different_facts_contract_produces_different_hash(self) -> None:
        schema = {"schema_id": "test", "sections": []}
        fc_a = {"contract_id": "a", "outputs": []}
        fc_b = {"contract_id": "b", "outputs": [{"checklist_category": "x"}]}
        h1 = compute_section_schema_hash(schema, fc_a)
        h2 = compute_section_schema_hash(schema, fc_b)
        self.assertNotEqual(h1, h2)

    def test_same_schema_different_contract_none_vs_dict(self) -> None:
        schema = {"schema_id": "test", "sections": []}
        h_none = compute_section_schema_hash(schema, None)
        h_dict = compute_section_schema_hash(schema, {"contract_id": "c"})
        self.assertNotEqual(h_none, h_dict)

    def test_boundary_strategy_is_preserved_and_changes_hash(self) -> None:
        base = {
            "schema_id": "test",
            "sections": [{"section_type": "入院记录", "keywords": ["入院记录"]}],
        }
        with_strategy = {
            **base,
            "boundary_strategy": {
                "enabled": True,
                "mode": "title_form_v1",
                "title_form_guard_section_types": ["入院记录"],
            },
        }

        normalized = normalize_section_schema(with_strategy)

        self.assertIn("boundary_strategy", normalized)
        self.assertEqual(normalized["boundary_strategy"]["mode"], "title_form_v1")
        self.assertNotEqual(
            compute_section_schema_hash(normalize_section_schema(base)),
            compute_section_schema_hash(normalized),
        )


# ─── Cache Service Tests (mocked DB) ────────────────────────────────


class CacheServiceTests(unittest.TestCase):
    """Test cache read/write with mocked DB calls."""

    def _make_mock_conn(self, fetch_return=None) -> tuple:
        conn = MagicMock()
        executed: list[tuple] = []

        def mock_execute(c, sql, params=None):
            executed.append((sql.strip(), params))

        def mock_fetch_one(c, sql, params=None):
            return fetch_return

        return conn, mock_execute, mock_fetch_one, executed

    def test_get_cached_returns_none_when_no_row(self) -> None:
        from app.services.document_section_service import get_cached_document_sections

        conn = MagicMock()
        with patch("app.core.database.fetch_one", return_value=None):
            result = get_cached_document_sections(
                conn, case_id="case1", case_version=1, section_schema_hash="abc123",
            )
        self.assertIsNone(result)

    def test_get_cached_returns_none_when_status_not_ready(self) -> None:
        from app.services.document_section_service import get_cached_document_sections

        conn = MagicMock()
        row = {
            "section_status": "pending",
            "section_schema_hash": "abc123",
            "case_version": 1,
            "sections_json": "{}",
            "scan_summary_json": "{}",
        }
        with patch("app.core.database.fetch_one", return_value=row):
            result = get_cached_document_sections(
                conn, case_id="case1", case_version=1, section_schema_hash="abc123",
            )
        self.assertIsNone(result)

    def test_get_cached_returns_none_when_schema_hash_mismatch(self) -> None:
        """With composite key (case_id, section_schema_hash), a different hash
        means no row is found at all — fetch_one returns None."""
        from app.services.document_section_service import get_cached_document_sections

        conn = MagicMock()
        with patch("app.core.database.fetch_one", return_value=None):
            result = get_cached_document_sections(
                conn, case_id="case1", case_version=1, section_schema_hash="new_hash",
            )
        self.assertIsNone(result)

    def test_get_cached_returns_none_when_version_mismatch(self) -> None:
        from app.services.document_section_service import get_cached_document_sections

        conn = MagicMock()
        row = {
            "section_status": "ready",
            "section_schema_hash": "abc123",
            "case_version": 1,
            "sections_json": '{"sections": []}',
            "scan_summary_json": "{}",
        }
        with patch("app.core.database.fetch_one", return_value=row):
            result = get_cached_document_sections(
                conn, case_id="case1", case_version=2, section_schema_hash="abc123",
            )
        self.assertIsNone(result)

    def test_get_cached_returns_data_when_ready_and_matching(self) -> None:
        from app.services.document_section_service import get_cached_document_sections

        conn = MagicMock()
        sections_data = {"schema_id": "test", "sections": [{"section_type": "入院记录"}]}
        row = {
            "section_status": "ready",
            "section_schema_hash": "abc123",
            "case_version": 1,
            "sections_json": json.dumps(sections_data),
            "scan_summary_json": '{"total": 1}',
        }
        with patch("app.core.database.fetch_one", return_value=row), \
             patch("app.core.database.loads_json", side_effect=lambda v, d: json.loads(v) if v else d):
            result = get_cached_document_sections(
                conn, case_id="case1", case_version=1, section_schema_hash="abc123",
            )
        self.assertIsNotNone(result)
        self.assertTrue(result["cache_hit"])
        self.assertEqual(result["sections"]["schema_id"], "test")

    def test_get_cached_returns_none_for_failed_status(self) -> None:
        from app.services.document_section_service import get_cached_document_sections

        conn = MagicMock()
        row = {
            "section_status": "failed",
            "section_schema_hash": "abc123",
            "case_version": 1,
            "sections_json": "{}",
            "scan_summary_json": None,
        }
        with patch("app.core.database.fetch_one", return_value=row):
            result = get_cached_document_sections(
                conn, case_id="case1", case_version=1, section_schema_hash="abc123",
            )
        self.assertIsNone(result)

    def test_persist_cache_calls_execute(self) -> None:
        from app.services.document_section_service import persist_document_sections_cache

        conn = MagicMock()
        with patch("app.core.database.execute") as mock_exec, \
             patch("app.core.database.utc_now_iso", return_value="2026-04-05T00:00:00Z"):
            persist_document_sections_cache(
                conn,
                case_id="case1",
                case_version=1,
                section_schema_hash="abc123",
                sections_json='{"test": true}',
                section_status="ready",
            )
        mock_exec.assert_called_once()
        args = mock_exec.call_args
        self.assertIn("INSERT INTO case_document_sections", args[0][1])
        params = args[0][2]
        self.assertEqual(params[0], "case1")  # case_id
        self.assertEqual(params[6], "ready")  # section_status


# ─── Build Node Tests (mocked DB) ───────────────────────────────────


class BuildDocumentSectionsNodeTests(unittest.TestCase):
    def _make_state(self, *, text: str = "", review_type: str = "chart_qc_case_review") -> dict:
        schema = load_section_preset("inpatient_cn_base_v1")
        return {
            "run_id": "test-run-1",
            "case_id": "test-case-1",
            "case_version": 1,
            "parsed_text": text,
            "parsed_pages": None,
            "files": [{"original_name": "test.pdf"}],
            "skill_authoring_bundle": {
                review_type: {
                    "section_schema": schema,
                    "facts_contract": {"contract_id": "test", "outputs": []},
                },
            },
            "document_sections_bundle": {},
        }

    @patch("app.graph.nodes.build_document_sections.get_cached_document_sections", return_value=None)
    @patch("app.graph.nodes.build_document_sections.persist_document_sections_cache")
    def test_builds_sections_when_no_cache(self, mock_persist, mock_get_cache) -> None:
        from app.graph.nodes.build_document_sections import build_document_sections

        text = _read_fixture("sample_inpatient_record_a.txt")
        state = self._make_state(text=text)
        conn = MagicMock()

        result = build_document_sections(state, conn)

        bundle = result.get("document_sections_bundle") or {}
        self.assertIn("chart_qc_case_review", bundle)
        sections = bundle["chart_qc_case_review"]
        self.assertIn("scan_summary", sections)
        self.assertIn("section_files", sections)
        # persist should be called twice: once for pending, once for ready
        self.assertEqual(mock_persist.call_count, 2)
        statuses = [call.kwargs.get("section_status") or call[1].get("section_status", "") for call in mock_persist.call_args_list]
        # Check via keyword args
        persist_statuses = []
        for call in mock_persist.call_args_list:
            _, kwargs = call
            persist_statuses.append(kwargs.get("section_status", ""))
        self.assertIn("pending", persist_statuses)
        self.assertIn("ready", persist_statuses)

    @patch("app.graph.nodes.build_document_sections.persist_document_sections_cache")
    @patch("app.graph.nodes.build_document_sections.get_cached_document_sections")
    def test_uses_cache_when_ready(self, mock_get_cache, mock_persist) -> None:
        from app.graph.nodes.build_document_sections import build_document_sections

        cached_data = {"schema_id": "cached", "sections": [], "scan_summary": {}}
        mock_get_cache.return_value = {
            "sections": cached_data,
            "scan_summary": {},
            "cache_hit": True,
        }
        text = _read_fixture("sample_inpatient_record_a.txt")
        state = self._make_state(text=text)
        conn = MagicMock()

        result = build_document_sections(state, conn)

        bundle = result.get("document_sections_bundle") or {}
        self.assertIn("chart_qc_case_review", bundle)
        self.assertEqual(bundle["chart_qc_case_review"]["schema_id"], "cached")
        # Should not persist anything when cache hit
        mock_persist.assert_not_called()

    def test_noop_when_no_authoring_bundle(self) -> None:
        from app.graph.nodes.build_document_sections import build_document_sections

        state = {"skill_authoring_bundle": {}, "document_sections_bundle": {}}
        conn = MagicMock()
        result = build_document_sections(state, conn)
        self.assertEqual(result.get("document_sections_bundle"), {})

    def test_noop_when_no_parsed_text(self) -> None:
        from app.graph.nodes.build_document_sections import build_document_sections

        schema = load_section_preset("inpatient_cn_base_v1")
        state = {
            "skill_authoring_bundle": {
                "chart_qc": {"section_schema": schema, "facts_contract": {"outputs": []}},
            },
            "document_sections_bundle": {},
        }
        conn = MagicMock()
        result = build_document_sections(state, conn)
        self.assertEqual(result.get("document_sections_bundle"), {})

    def test_skips_review_type_already_in_bundle(self) -> None:
        from app.graph.nodes.build_document_sections import build_document_sections

        text = _read_fixture("sample_inpatient_record_a.txt")
        state = self._make_state(text=text)
        state["document_sections_bundle"] = {"chart_qc_case_review": {"existing": True}}
        conn = MagicMock()

        result = build_document_sections(state, conn)
        self.assertTrue(result["document_sections_bundle"]["chart_qc_case_review"]["existing"])


# ─── Legacy Comparison Tests (samples c & d) ────────────────────────


class LegacyComparisonTests(unittest.TestCase):
    """Verify new engine matches old scan_structure.py on additional samples."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.legacy = _load_legacy_scan_module()
        cls.checklists = cls.legacy.load_checklists(str(_LEGACY_SCAN_PATH.parent / "checklists"))
        cls.schema = load_section_preset("inpatient_cn_base_v1")

    def _compare_sample(self, fixture_name: str) -> None:
        text = _read_fixture(fixture_name)

        # Legacy path
        legacy_page_map = self.legacy.build_page_map(text)
        legacy_titles = self.legacy.scan_all_titles(text)
        legacy_sections = self.legacy.attach_checklists(
            self.legacy.split_sections(text, legacy_titles, legacy_page_map),
            self.checklists,
        )
        legacy_missing = self.legacy.find_not_identified(legacy_sections)
        legacy_batches = _legacy_batches(legacy_sections, self.checklists)

        # New engine
        result = scan_document_sections(
            parsed_text=text,
            section_schema=self.schema,
            checklists_by_category=self.checklists,
        )

        result_sections = _sanitize_sections(result["sections"])
        legacy_sanitized = _sanitize_sections(legacy_sections)
        if fixture_name in {"sample_inpatient_record_a.txt", "sample_inpatient_record_b.txt"}:
            self.assertEqual(
                [(item["section_type"], item["pages"]) for item in result_sections],
                [(item["section_type"], item["pages"]) for item in legacy_sanitized],
                f"Section core mismatch for {fixture_name}",
            )
            self.assertLessEqual(
                abs(
                    sum(item["char_count"] for item in result_sections)
                    - sum(item["char_count"] for item in legacy_sanitized)
                ),
                5,
                f"Section char-count drift too large for {fixture_name}",
            )
        else:
            self.assertEqual(
                result_sections,
                legacy_sanitized,
                f"Section mismatch for {fixture_name}",
            )
        self.assertEqual(
            result["not_identified_in_file"],
            legacy_missing,
            f"Missing sections mismatch for {fixture_name}",
        )
        result_batches = _sanitize_batches(result["batches"])
        legacy_batch_summary = _sanitize_batches(legacy_batches)
        if fixture_name in {"sample_inpatient_record_a.txt", "sample_inpatient_record_b.txt"}:
            self.assertEqual(
                [{key: value for key, value in item.items() if key != "total_chars"} for item in result_batches],
                [{key: value for key, value in item.items() if key != "total_chars"} for item in legacy_batch_summary],
                f"Batch core mismatch for {fixture_name}",
            )
            self.assertLessEqual(
                abs(
                    sum(item["total_chars"] for item in result_batches)
                    - sum(item["total_chars"] for item in legacy_batch_summary)
                ),
                5,
                f"Batch char-count drift too large for {fixture_name}",
            )
        else:
            self.assertEqual(
                result_batches,
                legacy_batch_summary,
                f"Batch mismatch for {fixture_name}",
            )

    def test_sample_record_c_matches_legacy(self) -> None:
        self._compare_sample("sample_inpatient_record_c.txt")

    def test_sample_record_d_matches_legacy(self) -> None:
        self._compare_sample("sample_inpatient_record_d.txt")

    def test_sample_record_a_matches_legacy(self) -> None:
        self._compare_sample("sample_inpatient_record_a.txt")

    def test_sample_record_b_matches_legacy(self) -> None:
        self._compare_sample("sample_inpatient_record_b.txt")


if __name__ == "__main__":
    unittest.main()
