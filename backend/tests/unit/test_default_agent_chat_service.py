from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestDefaultAgentChatService(unittest.TestCase):
    def _assert_artifact_output_rules(self, text: str) -> None:
        self.assertIn("/output/<descriptive-name>.md", text)
        self.assertIn("/output/<descriptive-name>.txt", text)
        self.assertIn("call write_file before the final answer", text)
        self.assertIn("15 lines or 1200 characters", text)
        self.assertIn("with write_file instead of pasted in full", text)
        self.assertIn("Do not rely on the final answer or platform projection", text)
        self.assertIn("Use Markdown for normal tables", text)
        self.assertIn("Use HTML only when the user explicitly asks", text)
        self.assertIn("/output/artifact_manifest.json", text)
        self.assertIn("create_rich_artifact", text)
        self.assertIn("Do not hand-write /output/artifact_manifest.json", text)
        self.assertIn("not JSON-encoded strings", text)
        self.assertIn("complete durable result", text)
        self.assertIn("fallback file is mandatory", text)
        self.assertIn("pass fallback_path and complete fallback_markdown", text)
        self.assertIn("do not pre-create the same fallback path with write_file", text)
        self.assertNotIn("first write a complete fallback file", text)
        self.assertIn("downloadable text outputs such as CSV", text)
        self.assertIn('artifact_type "file"', text)
        self.assertIn("pass output_path and file_content", text)
        self.assertIn("Binary deliverables such as PPTX, DOCX, XLSX, and PDF", text)
        self.assertIn("Never pass a short text note or placeholder through file_content with a binary extension", text)
        self.assertIn("create the real binary file first and call create_rich_artifact with file_path", text)
        self.assertIn("Do not only call write_file for a downloadable deliverable", text)
        self.assertIn("Use table.v1 when the user should inspect an on-screen table", text)
        self.assertIn("Use file.v1 when the user asked for a downloadable file", text)
        self.assertIn("Use document.v1 for readable narrative reports", text)
        self.assertIn("Do not use file.v1 for a report just because it is long", text)
        self.assertIn("Use chart.v1 for comparisons, proportions, rankings, and trends", text)
        self.assertIn("Use bar for category comparison, pie for composition/share, and line for time series", text)
        self.assertIn('"series":"..."', text)
        self.assertIn("make the most useful surface primary", text)
        self.assertNotIn("Only if create_rich_artifact is unavailable", text)
        self.assertNotIn("yxdp2.rich_artifact.v1", text)
        self.assertNotIn("primary_artifact_id", text)
        self.assertNotIn("medication-category-chart", text)
        self.assertIn('"output_path":"/output/medication-details.csv"', text)
        self.assertIn("JSON numbers, not quoted strings", text)
        self.assertIn("do not paste the full artifact body again", text)
        self.assertIn("writing the /output file fails", text)
        self.assertIn("retry once", text)
        self.assertIn("do not hand-write artifact_manifest.json", text)
        self.assertIn("do not keep retrying write_file", text)
        self.assertIn("full useful content visible", text)

    def _assert_kb_grounding_rules(self, text: str) -> None:
        self.assertIn("Knowledge base grounding policy:", text)
        self.assertIn("use search_skill_kb before the final answer", text)
        self.assertIn("medical and non-medical documents alike", text)
        self.assertIn("Document-content Q&A takes precedence over capability discovery", text)
        self.assertIn("Use the user's original question as the search query", text)
        self.assertIn("Search at most once per turn", text)
        self.assertIn("answer naturally by summarizing and combining", text)
        self.assertIn("do not call it \"not found\"", text)
        self.assertIn("Do not call search_skill_kb for greetings", text)
        self.assertIn("依据：《{doc_title}》第 {page_no} 页", text)
        self.assertIn("Copy doc_title exactly as returned", text)
        self.assertIn("本回答未引用知识库资料", text)
        self.assertIn("知识库检索失败", text)
        self.assertIn("当前会话未接入知识库", text)
        self.assertIn("Capability questions", text)
        self.assertIn("Length alone is not enough to create an Artifact", text)
        self.assertIn("use web_search/web_fetch when those tools are available", text)
        self.assertIn("联网实时检索不可用", text)
        self.assertIn("Web grounding policy:", text)
        self.assertIn("Do not claim web access unless a web tool actually succeeded", text)
        self.assertIn("Do not invent document titles, page numbers", text)
        self.assertIn("Only cite titles/pages returned by search_skill_kb", text)
        self.assertIn("If update_rich_document_draft is available", text)
        self.assertIn("Do not call both update_rich_document_draft(finish)", text)

    def test_default_agent_prompt_contains_native_artifact_output_rules(self) -> None:
        from app.services.default_agent_chat_service import _DEFAULT_AGENT_SKILL_MD

        self._assert_artifact_output_rules(_DEFAULT_AGENT_SKILL_MD)

    def test_default_agent_prompt_requires_focused_complete_discovery(self) -> None:
        from app.services.default_agent_chat_service import _DEFAULT_AGENT_SKILL_MD

        self.assertIn("focused semantic keyword", _DEFAULT_AGENT_SKILL_MD)
        self.assertIn("truncated list_skills result is incomplete", _DEFAULT_AGENT_SKILL_MD)
        self.assertIn(
            "incomplete because it is truncated or empty",
            _DEFAULT_AGENT_SKILL_MD,
        )

    def test_default_agent_prompt_contains_kb_grounding_rules(self) -> None:
        from app.services.default_agent_chat_service import _DEFAULT_AGENT_SKILL_MD

        self._assert_kb_grounding_rules(_DEFAULT_AGENT_SKILL_MD)
        self.assertIn("Document-content Q&A takes precedence over capability discovery", _DEFAULT_AGENT_SKILL_MD)
        self.assertIn("Asking what a document says is not a request to execute a Skill", _DEFAULT_AGENT_SKILL_MD)

    def test_bootstrap_refreshes_logic_notes_and_skill_md_with_artifact_rules(self) -> None:
        from app.services import default_agent_chat_service as service

        captured: dict[str, list] = {"queries": [], "params": [], "version_payloads": [], "version_queries": []}

        def fake_execute(_conn, _query, params=()):
            captured["queries"].append(_query)
            captured["params"].append(params)
            if isinstance(params, dict) and params.get("skill_version_id"):
                captured["version_payloads"].append(params)
                captured["version_queries"].append(_query)

        def fake_fetch_one(_conn, _query, _params=()):
            payload = captured["version_payloads"][-1]
            return {
                "skill_id": payload["skill_id"],
                "skill_version_id": payload["skill_version_id"],
                "logic_notes": payload["logic_notes"],
                "skill_md_path": payload["skill_md_path"],
                "tool_runtime_tools_json": payload["tool_runtime_tools_json"],
                "agent_policy_json": payload["agent_policy_json"],
            }

        with tempfile.TemporaryDirectory() as tmpdir, \
            patch.object(service, "get_settings", return_value=SimpleNamespace(storage_root=tmpdir)), \
            patch.object(service, "execute", side_effect=fake_execute), \
            patch.object(service, "fetch_one", side_effect=fake_fetch_one):
            row = service.ensure_default_agent_chat_skill(object())
            service.ensure_default_agent_chat_skill(object())
            logic_notes = row["logic_notes"]
            skill_md = Path(row["skill_md_path"]).read_text(encoding="utf-8")

        self.assertEqual(logic_notes, skill_md)
        self._assert_artifact_output_rules(logic_notes)
        self._assert_artifact_output_rules(skill_md)
        self._assert_kb_grounding_rules(logic_notes)
        self._assert_kb_grounding_rules(skill_md)
        self.assertEqual(len(captured["version_payloads"]), 2)
        self.assertEqual(
            {payload["skill_version_id"] for payload in captured["version_payloads"]},
            {service.DEFAULT_AGENT_VERSION_ID},
        )
        self.assertTrue(service.DEFAULT_AGENT_VERSION_ID.endswith("-v2"))
        self.assertEqual(
            captured["version_payloads"][0]["method_compile_hash"],
            captured["version_payloads"][1]["method_compile_hash"],
        )
        self.assertEqual(len(captured["version_payloads"][0]["method_compile_hash"]), 64)
        for payload in captured["version_payloads"]:
            agent_policy = json.loads(payload["agent_policy_json"])
            self.assertEqual(agent_policy["max_steps"], 300)
            self.assertIs(agent_policy["web_tools_enabled"], True)
            self.assertIs(agent_policy["network_enabled"], False)
            tool_runtime_tools = json.loads(payload["tool_runtime_tools_json"])
            self.assertEqual(tool_runtime_tools["schema_version"], "tool_runtime_tools_v1")
            self.assertEqual(tool_runtime_tools["enabled_tools"], ["search_skill_kb"])
        self.assertIn(
            "tool_runtime_tools_json = EXCLUDED.tool_runtime_tools_json",
            captured["version_queries"][0],
        )
        self.assertNotIn("tool_runtime_tools_json = NULL", captured["version_queries"][0])
        self.assertIn("'system', 'system', 'system'", captured["queries"][0])
        self.assertIn("visibility_scope = 'system'", captured["queries"][0])
        row_policy = json.loads(row["agent_policy_json"])
        self.assertEqual(row_policy["max_steps"], 300)
        self.assertIs(row_policy["web_tools_enabled"], True)
        self.assertIs(row_policy["network_enabled"], False)


if __name__ == "__main__":
    unittest.main()
