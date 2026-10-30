"""Skill KB search: rank-only fusion and non-citable locator context.

Fixture data mirror the 2026-10-21 record acceptance: near-tied lexical scores
let raw-score fusion drop the verbatim clause (lexical #1); a table footnote was
returned without saying which table/section it belongs to.
"""
from tests.support import test_env  # noqa: F401
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.retrieval.pg_qdrant_stack import _merge_hybrid_hits


def _channels():
    # Lexical #1 is the long clause; semantic never ranks it (as observed).
    lexical = [{"chunk_id": "clause", "doc_id": "g", "text": "第⑦条", "_lexical_score": 0.907}]
    lexical += [{"chunk_id": f"row-{i}", "doc_id": "g", "text": "表格行",
                 "_lexical_score": 0.885 - i / 1000} for i in range(49)]
    semantic = [{"chunk_id": f"row-{i}", "doc_id": "g", "text": "表格行",
                 "_semantic_score": 0.72 - i / 1000} for i in reversed(range(49))]
    return lexical, semantic


def _bundle(hits):
    return SimpleNamespace(candidates=tuple(hits), trace={"provider": {"provider": "hybrid"}},
                           receipt={"retrieval_status": "complete"}, limitations=())


SCOPE = dict(doc_id="guide", retrieval_tier="canonical", active_parse_run_id="parse",
             active_projection_id="proj")
FOOTNOTE = "表注：备注:a非胃食管反流;b反流性食管炎"
TITLE = "表3-1 质子泵抑制剂口服剂的标准剂量"
SECTION = ["3 常用质子泵抑制剂的适应证和注意事项"]


def _footnote_hit():
    return dict(doc_id="guide", doc_title="指导原则", chunk_id="note", page_no=4, text=FOOTNOTE,
                retrieval_score=1.0, exact_evidence_scope=dict(SCOPE), section_path_json=list(SECTION),
                source_ref={"unit_kind": "table_footnote", "table_id": "t31", "page_no": 4})


def _row_hit():
    text = f"表题：{TITLE}\n表格行：奥美拉唑；20 mg"
    return dict(doc_id="guide", doc_title="指导原则", chunk_id="row", page_no=4, text=text,
                retrieval_score=0.9, exact_evidence_scope=dict(SCOPE), section_path_json=list(SECTION),
                source_ref={"unit_kind": "table_row", "table_id": "t31", "page_no": 4})


IR = {"source_document_id": "guide",
      "document_ir": {"tables": [{"table_id": "t31", "caption": [TITLE]}]}}


class RankOnlyFusionTests(unittest.TestCase):
    def test_lexical_head_is_dropped_by_raw_scores_but_kept_by_rank_fusion(self):
        lexical, semantic = _channels()
        raw = [h["chunk_id"] for h in _merge_hybrid_hits(lexical, semantic, top_k=5)]
        self.assertNotIn("clause", raw)
        fused = [h["chunk_id"] for h in _merge_hybrid_hits(lexical, semantic, top_k=5, rank_only_fusion=True)]
        self.assertIn("clause", fused)
        # 1/(r+1) per channel: only the semantic head can outscore a lexical
        # head absent from the semantic list, so it stays within the top 3.
        self.assertLess(fused.index("clause"), 3)

    @patch("app.services.document_retrieval_gateway.search", return_value=_bundle([]))
    def test_skill_search_path_requests_rank_only_fusion(self, search):
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_payload_executor
        execute = build_search_skill_kb_payload_executor(object(), skill_id="s", bound_doc_ids=["guide"],
                                                         linearrag_trace=[], actor_user_id="u")
        execute({"query": "双联抗血小板", "_runtime_general_run_id": "run"})
        self.assertIs(search.call_args.kwargs["rank_only_fusion"], True)
        self.assertEqual(search.call_args.kwargs["context_token_budget"], 0)


class LocatorContextTests(unittest.TestCase):
    def search(self, hits, minter=None, ir=IR):
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_payload_executor
        with patch("app.services.document_retrieval_gateway.search", return_value=_bundle(hits)), \
                patch("app.services.document_ir_repository_service.load_document_ir_view",
                      side_effect=ir if callable(ir) else (lambda conn, parse_run_id, **_: ir)):
            execute = build_search_skill_kb_payload_executor(
                object(), skill_id="s", bound_doc_ids=["guide"], linearrag_trace=[],
                receipt_minter=minter, actor_user_id="u")
            return execute({"query": "表3-1 表注", "top_k": 5, "_runtime_general_run_id": "run"})

    def test_hits_carry_section_path_and_footnote_gets_table_title(self):
        payload = self.search([_footnote_hit(), _row_hit()])
        note, row = payload["results"]
        self.assertEqual(note["content"], FOOTNOTE)
        self.assertEqual(note["section_path"], SECTION)
        self.assertEqual(note["table_title"], TITLE)
        # The row already states its caption in the citable text: no duplicate.
        self.assertEqual(row["section_path"], SECTION)
        self.assertNotIn("table_title", row)

    def test_title_lookup_failure_or_foreign_ir_omits_only_the_label(self):
        def boom(conn, parse_run_id, **_):
            raise RuntimeError("ir unavailable")
        for ir in (boom, {**IR, "source_document_id": "other"}):
            with self.subTest(ir=ir):
                payload = self.search([_footnote_hit()], ir=ir)
                self.assertEqual(payload["results"][0]["content"], FOOTNOTE)
                self.assertNotIn("table_title", payload["results"][0])

    def test_locator_context_is_never_a_citable_sent_range(self):
        from app.services.deep_agent_tool_runtime_service import _build_generic_kb_receipt_minter
        from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
        from app.services.patient_record_result_contract import _basis_ref
        from app.services.tool_loop_budget import ToolLoopBudget
        from app.services.tool_runtime.document_delivery import DocumentDelivery
        from app.services.tool_runtime.search_skill_kb_tool import model_visible_search_payload

        registry = HostReceiptRegistry(request_id="run", run_id="run", scope=SCOPE_SKILL_KB)
        registry.windowed_delivery = True
        budget = ToolLoopBudget(SimpleNamespace())
        delivery = DocumentDelivery(registry, budget, [])
        budget.bind_delivery(delivery)
        payload = model_visible_search_payload(
            {"ok": True, **self.search([_footnote_hit()], minter=_build_generic_kb_receipt_minter(registry))})
        item = payload["results"][0]
        self.assertEqual((item["section_path"], item["table_title"]), (SECTION, TITLE))
        ref = item["source_ref"]
        delivery.returned("search_skill_kb", payload)
        budget.input_sent([dict(role="tool", content=json.dumps(payload, ensure_ascii=False))])
        window = registry.delivery_windows[ref]
        self.assertEqual(window["text"], FOOTNOTE)
        self.assertEqual(window["sent_ranges"], [[0, len(FOOTNOTE)]])
        basis, reason = _basis_ref(registry, "run", {"source_ref": ref})
        self.assertIsNone(reason)
        self.assertEqual(basis["excerpt"], FOOTNOTE)
        self.assertEqual(basis["sent_ranges"], [[0, len(FOOTNOTE)]])
        for context in (TITLE, SECTION[0]):
            self.assertEqual(registry.resolve_window(ref, quote=context)[1], "quote_not_literal_in_sent_range")


if __name__ == "__main__":
    unittest.main()
