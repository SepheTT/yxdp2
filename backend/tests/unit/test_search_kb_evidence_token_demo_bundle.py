from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.tool_runtime.evidence_contract import validate_result_json_evidence_contract_content
from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext
from app.services.tool_runtime.tool_authority import normalize_tool_runtime_tools


ROOT = Path(__file__).resolve().parents[3]
DEMO_DIR = ROOT / "storage" / "skill-templates" / "search-kb-evidence-token-demo-v1"
DRUG_LABEL_QA_DIR = ROOT / "storage" / "skill-templates" / "authoring-trial-drug-label-kb-qa-v1"


def _manifest(bundle_dir: Path = DEMO_DIR) -> dict:
    return json.loads((bundle_dir / "skill.pkg.json").read_text(encoding="utf-8"))


class TestSearchKbEvidenceTokenDemoBundle(unittest.TestCase):
    def test_manifest_declares_tool_runtime_search_skill_kb(self):
        manifest = _manifest()
        from app.services.launch_contract_service import validate_launch_contract

        self.assertEqual(manifest["pack_format"], "deep_agent_bundle")
        self.assertEqual(manifest["suggested_runtime_mode"], "deep_agent")
        self.assertEqual(manifest["suggested_execution_protocol"], "tool_runtime_v1")
        self.assertEqual(manifest["tool_runtime_tools"], ["search_skill_kb"])
        self.assertIsNotNone(validate_launch_contract(manifest["launch_contract"]))
        self.assertEqual(manifest["launch_contract"]["mode"], "job")
        self.assertEqual(manifest["launch_contract"]["result_surface"], "artifact_preview")
        self.assertEqual(
            normalize_tool_runtime_tools(
                manifest["tool_runtime_tools"],
                runtime_mode=manifest["suggested_runtime_mode"],
                execution_protocol=manifest["suggested_execution_protocol"],
            ),
            {
                "schema_version": "tool_runtime_tools_v1",
                "enabled_tools": ["search_skill_kb"],
            },
        )

    def test_skill_prompt_and_output_contract_require_token_only_evidence(self):
        skill_md = (DEMO_DIR / "SKILL.md").read_text(encoding="utf-8")
        contract = (DEMO_DIR / "references" / "output_contract.md").read_text(encoding="utf-8")

        for text in (skill_md, contract):
            self.assertIn("evidence_token_id", text)
            self.assertRegex(text, r"(Do not|must not)")
            self.assertIn("quote_text", text)
            self.assertIn("doc_title", text)

    def test_runtime_tool_set_mints_token_for_declared_demo_tool(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        manifest = _manifest()
        canonical = normalize_tool_runtime_tools(
            manifest["tool_runtime_tools"],
            runtime_mode=manifest["suggested_runtime_mode"],
            execution_protocol=manifest["suggested_execution_protocol"],
        )
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        with patch(
            "app.services.tool_runtime.search_skill_kb_tool.build_search_skill_kb_payload_executor",
            return_value=lambda _args: {
                "results": [{
                    "doc_title": "平台指南.pdf",
                    "page_no": 7,
                    "content": "平台 KB 原文",
                    "source_chunk_id": "chunk-7",
                    "score": 0.92,
                }],
                "total": 1,
            },
        ):
            builder = build_search_skill_kb_runtime_tool(
                object(),
                skill_id="sk-demo",
                user_id="u1",
                is_admin=False,
                kb_scope=None,
                linearrag_trace=[],
                bound_doc_ids=["doc-1"],
            )
        self.assertIsNotNone(builder)
        dispatch_ctx = SandboxDispatchContext(
            session=object(),
            warnings=[],
            trace_steps=[],
            emit=lambda *a, **k: None,
            strategy={},
            version_meta={
                "skill_id": "sk-demo",
                "tool_runtime_tools_json": json.dumps(canonical, ensure_ascii=False),
            },
            host_conn=object(),
        )

        with patch(
            "app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool",
            return_value=builder,
        ), patch(
            "app.services.deep_agent_tool_runtime_service.get_settings",
            return_value=SimpleNamespace(tool_runtime_evidence_tokens_enabled=True),
        ):
            tool_set = _build_tool_runtime_tool_set(
                run_ctx=RunToolContext(run_id="run-demo", user_id="u1", is_admin=False),
                dispatch_ctx=dispatch_ctx,
            )

        payload = tool_set.dispatch("search_skill_kb", {"query": "PPI"}).payload
        token_id = payload["results"][0]["evidence_token_id"]

        self.assertTrue(token_id.startswith("evtk_"))
        self.assertIsNotNone(dispatch_ctx.evidence_ledger.resolve(token_id))

    def test_demo_fixture_is_valid_token_only_result(self):
        ledger = EvidenceTokenLedger(run_id="run-demo")
        token = ledger.mint(
            tool_name="search_skill_kb",
            query="PPI",
            result_index=0,
            doc_title="平台指南.pdf",
            page_no=7,
            quote_text="平台 KB 原文",
            source_chunk_id="chunk-7",
            retrieval_score=0.92,
        )
        raw = (DEMO_DIR / "tests" / "fixtures" / "token_only_result.json").read_text(encoding="utf-8")
        raw = raw.replace("__TOKEN__", token.token_id)

        check = validate_result_json_evidence_contract_content(raw, ledger=ledger)

        self.assertTrue(check.ok, check.error)
        evidence = check.rewritten["findings"][0]["evidence"][0]
        self.assertNotIn("evidence_token_id", evidence)
        self.assertEqual(evidence["quote_text"], "平台 KB 原文")
        self.assertEqual(evidence["doc_title"], "平台指南.pdf")
        self.assertEqual(evidence["note"], "This note is agent-authored and should be preserved.")

    def test_drug_label_kb_qa_manifest_declares_search_skill_kb(self):
        manifest = _manifest(DRUG_LABEL_QA_DIR)
        from app.services.launch_contract_service import validate_launch_contract

        self.assertEqual(manifest["pack_format"], "deep_agent_bundle")
        self.assertEqual(manifest["suggested_runtime_mode"], "deep_agent")
        self.assertEqual(manifest["suggested_execution_protocol"], "tool_runtime_v1")
        self.assertEqual(manifest["tool_runtime_tools"], ["search_skill_kb"])
        self.assertIsNotNone(validate_launch_contract(manifest["launch_contract"]))
        self.assertEqual(manifest["launch_contract"]["mode"], "job")
        self.assertEqual(manifest["launch_contract"]["result_surface"], "artifact_preview")
        self.assertTrue(manifest["launch_contract"]["needs_kb_docs"])
        self.assertEqual(
            normalize_tool_runtime_tools(
                manifest["tool_runtime_tools"],
                runtime_mode=manifest["suggested_runtime_mode"],
                execution_protocol=manifest["suggested_execution_protocol"],
            ),
            {
                "schema_version": "tool_runtime_tools_v1",
                "enabled_tools": ["search_skill_kb"],
            },
        )

    def test_drug_label_kb_qa_prompt_and_contract_require_token_only_evidence(self):
        skill_md = (DRUG_LABEL_QA_DIR / "SKILL.md").read_text(encoding="utf-8")
        contract = (DRUG_LABEL_QA_DIR / "references" / "output_contract.md").read_text(encoding="utf-8")

        for text in (skill_md, contract):
            self.assertIn("evidence_token_id", text)
            self.assertRegex(text, r"(Do not|must not)")
            self.assertIn("quote_text", text)
            self.assertIn("doc_title", text)
        self.assertIn("do **not** rely on your own medical knowledge", skill_md)
        self.assertIn("Do not invent an `evidence_token_id`", contract)

    def test_drug_label_kb_qa_fixture_is_valid_token_only_result(self):
        ledger = EvidenceTokenLedger(run_id="run-drug-label-qa")
        token = ledger.mint(
            tool_name="search_skill_kb",
            query="药品说明书 禁忌",
            result_index=0,
            doc_title="药品说明书.pdf",
            page_no=3,
            quote_text="说明书禁忌原文",
            source_chunk_id="drug-label-chunk-3",
            retrieval_score=0.88,
        )
        raw = (DRUG_LABEL_QA_DIR / "tests" / "fixtures" / "token_only_result.json").read_text(encoding="utf-8")
        raw = raw.replace("__TOKEN__", token.token_id)

        check = validate_result_json_evidence_contract_content(raw, ledger=ledger)

        self.assertTrue(check.ok, check.error)
        evidence = check.rewritten["findings"][0]["evidence"][0]
        self.assertNotIn("evidence_token_id", evidence)
        self.assertEqual(evidence["quote_text"], "说明书禁忌原文")
        self.assertEqual(evidence["doc_title"], "药品说明书.pdf")
        self.assertEqual(evidence["note"], "This note is agent-authored and should be preserved.")


if __name__ == "__main__":
    unittest.main()
