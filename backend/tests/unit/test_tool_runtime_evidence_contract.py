from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.tool_runtime.evidence_contract import (
    finalize_result_json_evidence_contract,
    validate_result_json_evidence_contract_content,
)
from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


class FakeSession:
    def __init__(self, content: str | None):
        self.files = {}
        if content is not None:
            self.files["/output/result.json"] = content

    def read_text_file(self, path: str, max_chars: int = 12000, offset: int = 0):
        if path not in self.files:
            return False, "not found"
        content = self.files[path]
        return True, content[offset:offset + max_chars]

    def write_text_file(self, path: str, content: str, append: bool = False):
        self.files[path] = self.files.get(path, "") + content if append else content
        return True, ""


def _ledger() -> tuple[EvidenceTokenLedger, str]:
    ledger = EvidenceTokenLedger(run_id="run-1")
    token = ledger.mint(
        tool_name="search_skill_kb",
        query="ppi",
        result_index=0,
        doc_title="指南A",
        page_no=3,
        quote_text="平台铸造的引用原文",
        source_chunk_id="chunk-1",
        retrieval_score=0.91,
    )
    return ledger, token.token_id


class TestToolRuntimeEvidenceContract(unittest.TestCase):
    def test_token_only_evidence_expands_and_preserves_non_source_fields(self):
        ledger, token_id = _ledger()
        raw = json.dumps({
            "findings": [{
                "status": "reasonable",
                "conclusion": "agent conclusion stays untouched",
                "evidence": [{
                    "evidence_token_id": token_id,
                    "note": "agent rationale",
                    "evidence_role": "primary",
                    "provenance": {"agent_note": "kept"},
                }]
            }]
        }, ensure_ascii=False)

        check = validate_result_json_evidence_contract_content(raw, ledger=ledger)

        self.assertTrue(check.ok)
        self.assertEqual(check.rewritten["findings"][0]["status"], "reasonable")
        self.assertEqual(check.rewritten["findings"][0]["conclusion"], "agent conclusion stays untouched")
        item = check.rewritten["findings"][0]["evidence"][0]
        self.assertEqual(item["quote_text"], "平台铸造的引用原文")
        self.assertEqual(item["doc_title"], "指南A")
        self.assertEqual(item["note"], "agent rationale")
        self.assertEqual(item["evidence_role"], "primary")
        self.assertEqual(item["provenance"]["agent_note"], "kept")
        self.assertEqual(item["provenance"]["evidence_token_id"], token_id)
        self.assertNotIn("evidence_token_id", item)
        self.assertEqual(check.summary["expanded_evidence_count"], 1)

    def test_token_with_handwritten_quote_fails_closed(self):
        ledger, token_id = _ledger()
        raw = json.dumps({"evidence": [{"evidence_token_id": token_id, "quote_text": "agent quote"}]}, ensure_ascii=False)

        check = validate_result_json_evidence_contract_content(raw, ledger=ledger)

        self.assertFalse(check.ok)
        self.assertEqual(check.summary["token_source_conflict_count"], 1)
        self.assertIn("token_with_agent_source_fields", check.error)

    def test_token_with_handwritten_source_hidden_in_provenance_fails_closed(self):
        ledger, token_id = _ledger()
        raw = json.dumps({
            "evidence": [{
                "evidence_token_id": token_id,
                "provenance": {"quote_text": "agent quote"},
            }]
        }, ensure_ascii=False)

        check = validate_result_json_evidence_contract_content(raw, ledger=ledger)

        self.assertFalse(check.ok)
        self.assertEqual(check.summary["token_source_conflict_count"], 1)
        self.assertIn("token_with_agent_source_fields", check.error)

    def test_unknown_token_fails_closed(self):
        ledger, _ = _ledger()
        raw = json.dumps({"evidence": [{"evidence_token_id": "evtk_forged"}]}, ensure_ascii=False)

        check = validate_result_json_evidence_contract_content(raw, ledger=ledger)

        self.assertFalse(check.ok)
        self.assertEqual(check.summary["unknown_token_count"], 1)
        self.assertIn("unknown_evidence_token", check.error)

    def test_legacy_source_without_token_fails_closed(self):
        ledger, _ = _ledger()
        raw = json.dumps({"evidence": [{"doc_title": "指南A", "quote_text": "agent quote"}]}, ensure_ascii=False)

        check = validate_result_json_evidence_contract_content(raw, ledger=ledger)

        self.assertFalse(check.ok)
        self.assertEqual(check.summary["legacy_reference_count"], 1)
        self.assertIn("legacy_source_without_token", check.error)

    def test_finalize_rewrites_output_result_json_in_place_without_full_quote_in_summary(self):
        ledger, token_id = _ledger()
        raw = json.dumps({"nested": {"evidence": [{"evidence_token_id": token_id, "usage": "support"}]}}, ensure_ascii=False)
        session = FakeSession(raw)

        summary = finalize_result_json_evidence_contract(session=session, ledger=ledger)

        self.assertEqual(summary["status"], "passed")
        self.assertTrue(summary["rewritten"])
        rewritten = json.loads(session.files["/output/result.json"])
        self.assertEqual(rewritten["nested"]["evidence"][0]["quote_text"], "平台铸造的引用原文")
        self.assertNotIn("平台铸造的引用原文", json.dumps(summary, ensure_ascii=False))

    def test_missing_result_json_is_non_blocking_scope_boundary(self):
        ledger, _ = _ledger()
        summary = finalize_result_json_evidence_contract(session=FakeSession(None), ledger=ledger)

        self.assertEqual(summary["status"], "not_found")
        self.assertEqual(summary["minted_token_count"], 1)

    def test_both_on_guard_only_triggers_when_this_run_has_evidence_ledger(self):
        from app.services.deep_agent_tool_runtime_service import _ensure_evidence_contract_not_combined_with_ecl
        from app.services.general_agent_runtime_service import DeepAgentError

        ctx = SandboxDispatchContext(
            session=FakeSession(None),
            warnings=[],
            trace_steps=[],
            emit=lambda *a, **k: None,
            strategy={},
            version_meta={},
        )
        _ensure_evidence_contract_not_combined_with_ecl(
            dispatch_ctx=ctx,
            evidence_convergence={"enabled": True},
        )

        ctx.evidence_ledger = EvidenceTokenLedger(run_id="run-1")
        with self.assertRaisesRegex(DeepAgentError, "cannot be enabled together"):
            _ensure_evidence_contract_not_combined_with_ecl(
                dispatch_ctx=ctx,
                evidence_convergence={"enabled": True},
            )


if __name__ == "__main__":
    unittest.main()
