from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestToolRuntimeEvidenceTokens(unittest.TestCase):
    def _settings(self, env: dict):
        clean = {
            k: v
            for k, v in os.environ.items()
            if k != "TOOL_RUNTIME_EVIDENCE_TOKENS_ENABLED"
        }
        clean.update(env)
        with patch("app.core.config._load_env_file"), patch.dict(os.environ, clean, clear=True):
            from app.core.config import get_settings

            get_settings.cache_clear()
            try:
                return get_settings()
            finally:
                get_settings.cache_clear()

    def test_setting_defaults_off(self):
        self.assertFalse(self._settings({}).tool_runtime_evidence_tokens_enabled)

    def test_setting_can_be_enabled(self):
        self.assertTrue(
            self._settings({"TOOL_RUNTIME_EVIDENCE_TOKENS_ENABLED": "true"}).tool_runtime_evidence_tokens_enabled
        )

    def test_mint_and_resolve_token(self):
        from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger

        ledger = EvidenceTokenLedger(run_id="run-1")
        token = ledger.mint(
            tool_name="search_skill_kb",
            query="ppi",
            result_index=0,
            doc_title="指南.pdf",
            page_no=8,
            quote_text="原文依据",
            source_chunk_id="chunk-1",
            retrieval_score=0.42,
        )

        self.assertTrue(token.token_id.startswith("evtk_"))
        self.assertIs(ledger.resolve(token.token_id), token)
        self.assertIsNone(ledger.resolve("evtk_forged"))

    def test_public_trace_summary_does_not_include_full_quote(self):
        from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger

        ledger = EvidenceTokenLedger(run_id="run-1")
        ledger.mint(
            tool_name="search_skill_kb",
            query="ppi",
            result_index=0,
            doc_title="指南.pdf",
            page_no=8,
            quote_text="这是一段不应该进入 trace 的完整原文",
        )

        summary = ledger.public_trace_summary()
        text = repr(summary)
        self.assertEqual(summary["minted_token_count"], 1)
        self.assertIn("quote_hash", text)
        self.assertNotIn("这是一段不应该进入 trace 的完整原文", text)

    def test_expand_token_preserves_non_source_fields_and_overwrites_source_fields(self):
        from app.services.tool_runtime.evidence_tokens import (
            EvidenceTokenLedger,
            expand_token_to_evidence_item,
        )

        ledger = EvidenceTokenLedger(run_id="run-1")
        token = ledger.mint(
            tool_name="search_skill_kb",
            query="ppi",
            result_index=0,
            doc_title="平台指南.pdf",
            page_no=9,
            quote_text="平台原文",
            source_chunk_id="chunk-9",
            retrieval_score=0.9,
        )

        expanded = expand_token_to_evidence_item(
            token,
            original_item={
                "evidence_token_id": token.token_id,
                "doc_title": "agent 手写标题",
                "quote_text": "agent 手写原文",
                "note": "这条证据用于说明适应证",
                "provenance": {"agent_note": "keep"},
            },
        )

        self.assertEqual(expanded["source_type"], "platform_kb_token")
        self.assertEqual(expanded["doc_title"], "平台指南.pdf")
        self.assertEqual(expanded["quote_text"], "平台原文")
        self.assertEqual(expanded["note"], "这条证据用于说明适应证")
        self.assertEqual(expanded["provenance"]["agent_note"], "keep")
        self.assertEqual(expanded["provenance"]["evidence_token_id"], token.token_id)

    def test_canonicalizes_search_result(self):
        from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger

        ledger = EvidenceTokenLedger(run_id="run-1")
        token = ledger.mint_search_result(
            tool_name="search_skill_kb",
            query="ppi",
            result_index=2,
            result={
                "doc_title": "指南.pdf",
                "page_no": 5,
                "content": "content excerpt",
                "source_chunk_id": "chunk-5",
                "score": 0.1234,
            },
        )

        self.assertEqual(token.result_index, 2)
        self.assertEqual(token.quote_text, "content excerpt")
        self.assertEqual(token.source_chunk_id, "chunk-5")
        self.assertEqual(token.retrieval_score, 0.1234)


if __name__ == "__main__":
    unittest.main()
