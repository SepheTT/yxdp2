from __future__ import annotations

from types import SimpleNamespace
import unittest

from app.services.agent_default_finalizer_service import (
    KB_CURRENT_RUN_EVIDENCE_REQUIRED_CODE,
    KB_CURRENT_RUN_EVIDENCE_REQUIRED_TEXT,
    KB_EVIDENCE_BINDING_FAILED_CODE,
    KB_EVIDENCE_BINDING_FAILED_TEXT,
    _finalize_generic_candidate,
    has_kb_projection_rejection,
)
from app.services.knowledge_source_projection_service import (
    RUNTIME_OWNER_TOOL_RUNTIME,
    SCOPE_SYSTEM_KB,
    USAGE_CITATION,
    HostReceiptRegistry,
)
from app.services.tool_runtime.kb_citation_audit import (
    KB_CITATION_UNVERIFIED_NOTICE,
    audit_kb_citations,
    project_audited_kb_citations,
)


def _registry() -> HostReceiptRegistry:
    return HostReceiptRegistry(
        request_id="phase1-finalizer",
        scope=SCOPE_SYSTEM_KB,
        run_id="phase1-run",
        registry_token="phase1",
    )


def _mint(
    registry: HostReceiptRegistry,
    *,
    document_id: str,
    document_name: str,
    page_no: int,
    evidence_text_hash: str,
) -> None:
    registry.mint(
        document_id=document_id,
        document_name=document_name,
        usage=USAGE_CITATION,
        runtime_owner=RUNTIME_OWNER_TOOL_RUNTIME,
        chunk_id=f"chunk-{document_id}",
        page_no=page_no,
        exact_evidence_scope={
            "retrieval_tier": "canonical",
            "doc_id": document_id,
            "active_parse_run_id": f"parse-{document_id}",
            "active_projection_id": f"projection-{document_id}",
        },
        evidence_text_hash=evidence_text_hash,
        origin_run_id="phase1-run",
    )


def _events(*sources: tuple[str, int]) -> list[dict]:
    return [
        {
            "status": "success",
            "results": [
                {"doc_title": document_name, "page_no": page_no}
                for document_name, page_no in sources
            ],
        }
    ]


def _citation(document_name: str, page_no: int) -> str:
    return f"依据：《{document_name}》第 {page_no} 页。"


def _ambiguous_result(candidate: str):
    registry = _registry()
    for ordinal, digest in ((1, "a" * 64), (2, "b" * 64)):
        _mint(
            registry,
            document_id=f"ambiguous-{ordinal}",
            document_name="同名共识.pdf",
            page_no=9,
            evidence_text_hash=digest,
        )
    return _finalize_generic_candidate(
        candidate,
        registry=registry,
        kb_events=_events(("同名共识.pdf", 9), ("同名共识.pdf", 9)),
    )


class AgentDefaultFinalizerPhase1Tests(unittest.TestCase):
    def assert_failed_closed(self, result, *forbidden: str) -> None:
        self.assertEqual(result.error_code, KB_EVIDENCE_BINDING_FAILED_CODE)
        self.assertEqual(result.final_text, KB_EVIDENCE_BINDING_FAILED_TEXT)
        self.assertEqual(
            result.knowledge_grounding,
            {"status": "not_used", "scope": SCOPE_SYSTEM_KB, "sources": []},
        )
        serialized = str(result.knowledge_grounding)
        self.assertNotIn("rejected_citations", serialized)
        self.assertNotIn("ambiguous_document_name", serialized)
        for value in forbidden:
            self.assertNotIn(value, result.final_text)

    def test_trigger_contract_requires_dict_trace_and_non_empty_list(self) -> None:
        self.assertEqual(KB_EVIDENCE_BINDING_FAILED_CODE, "kb_evidence_binding_failed")
        self.assertEqual(
            KB_EVIDENCE_BINDING_FAILED_TEXT,
            "⚠️ 本轮知识库来源无法唯一绑定，当前不能提供可核验的回答。\n"
            "请选择具体文档后重新提问，或直接查看相关原文。",
        )
        cases = (
            (None, False),
            (SimpleNamespace(trace=None), False),
            (SimpleNamespace(trace=[]), False),
            (SimpleNamespace(trace={}), False),
            (SimpleNamespace(trace={"rejected_citations": None}), False),
            (SimpleNamespace(trace={"rejected_citations": {}}), False),
            (SimpleNamespace(trace={"rejected_citations": []}), False),
            (SimpleNamespace(trace={"rejected_citations": [None]}), True),
        )
        for grounding, expected in cases:
            with self.subTest(grounding=grounding):
                self.assertIs(has_kb_projection_rejection(grounding), expected)

    def test_A_unique_receipt_preserves_answer_and_used_source(self) -> None:
        registry = _registry()
        _mint(
            registry,
            document_id="unique-1",
            document_name="唯一指南.pdf",
            page_no=3,
            evidence_text_hash="a" * 64,
        )
        candidate = f"建议按指南处理。{_citation('唯一指南.pdf', 3)}"

        result = _finalize_generic_candidate(
            candidate,
            registry=registry,
            kb_events=_events(("唯一指南.pdf", 3)),
        )

        self.assertIsNone(result.error_code)
        self.assertEqual(result.final_text, candidate)
        self.assertEqual(result.knowledge_grounding["status"], "used")
        self.assertEqual(
            result.knowledge_grounding["sources"][0]["document_id"],
            "unique-1",
        )

    def test_B_F_G_ambiguous_receipts_fail_closed_without_sha_collapsing(self) -> None:
        for label, hashes in (
            ("F_same_sha_two_doc_ids", ("a" * 64, "a" * 64)),
            ("G_same_name_different_sha", ("a" * 64, "b" * 64)),
        ):
            with self.subTest(label=label):
                registry = _registry()
                for ordinal, digest in enumerate(hashes, start=1):
                    _mint(
                        registry,
                        document_id=f"doc-{ordinal}",
                        document_name="同名共识.pdf",
                        page_no=9,
                        evidence_text_hash=digest,
                    )
                events = _events(("同名共识.pdf", 9), ("同名共识.pdf", 9))
                candidate = (
                    "成人建议每次 20 mg。"
                    f"{_citation('同名共识.pdf', 9)}"
                )
                audit = audit_kb_citations(candidate, events)
                grounding = project_audited_kb_citations(audit, registry, events)
                self.assertEqual(
                    [item["reason"] for item in grounding.trace["rejected_citations"]],
                    ["ambiguous_document_name"],
                )

                result = _finalize_generic_candidate(
                    candidate,
                    registry=registry,
                    kb_events=events,
                )

                self.assert_failed_closed(
                    result,
                    "成人建议",
                    "20 mg",
                    "同名共识.pdf",
                    "第 9 页",
                )

    def test_C_mixed_accepted_and_rejected_drops_every_public_source(self) -> None:
        registry = _registry()
        _mint(
            registry,
            document_id="accepted",
            document_name="唯一指南.pdf",
            page_no=1,
            evidence_text_hash="a" * 64,
        )
        for ordinal in (1, 2):
            _mint(
                registry,
                document_id=f"ambiguous-{ordinal}",
                document_name="同名指南.pdf",
                page_no=2,
                evidence_text_hash=str(ordinal) * 64,
            )
        events = _events(
            ("唯一指南.pdf", 1),
            ("同名指南.pdf", 2),
            ("同名指南.pdf", 2),
        )
        candidate = (
            f"结论一。{_citation('唯一指南.pdf', 1)}\n"
            f"结论二。{_citation('同名指南.pdf', 2)}"
        )
        audit = audit_kb_citations(candidate, events)
        grounding = project_audited_kb_citations(audit, registry, events)
        self.assertEqual(len(grounding.knowledge_grounding["sources"]), 1)
        self.assertEqual(len(grounding.trace["rejected_citations"]), 1)

        result = _finalize_generic_candidate(
            candidate,
            registry=registry,
            kb_events=events,
        )

        self.assert_failed_closed(result, "结论一", "结论二", "唯一指南.pdf", "同名指南.pdf")
        self.assertNotIn("accepted", str(result.knowledge_grounding))

    def test_D_page_not_served_projection_rejection_fails_closed(self) -> None:
        registry = _registry()
        _mint(
            registry,
            document_id="page-3",
            document_name="页码指南.pdf",
            page_no=3,
            evidence_text_hash="a" * 64,
        )
        events = _events(("页码指南.pdf", 4))
        candidate = f"页码结论。{_citation('页码指南.pdf', 4)}"
        audit = audit_kb_citations(candidate, events)
        grounding = project_audited_kb_citations(audit, registry, events)
        self.assertEqual(
            grounding.trace["rejected_citations"][0]["reason"],
            "page_not_served",
        )

        result = _finalize_generic_candidate(
            candidate,
            registry=registry,
            kb_events=events,
        )

        self.assert_failed_closed(result, "页码结论", "页码指南.pdf", "第 4 页")

    def test_E_unknown_document_projection_rejection_fails_closed(self) -> None:
        registry = _registry()
        _mint(
            registry,
            document_id="other",
            document_name="其他指南.pdf",
            page_no=1,
            evidence_text_hash="a" * 64,
        )
        events = _events(("未知指南.pdf", 7))
        candidate = f"未知来源结论。{_citation('未知指南.pdf', 7)}"
        audit = audit_kb_citations(candidate, events)
        grounding = project_audited_kb_citations(audit, registry, events)
        self.assertEqual(
            grounding.trace["rejected_citations"][0]["reason"],
            "unknown_document_name",
        )

        result = _finalize_generic_candidate(
            candidate,
            registry=registry,
            kb_events=events,
        )

        self.assert_failed_closed(result, "未知来源结论", "未知指南.pdf", "第 7 页")

    def test_H_dosage_answer_is_atomically_replaced(self) -> None:
        candidate = (
            "成人剂量每次 20 mg，每日 2 次，疗程 14 天；"
            "儿童剂量 1 mg/kg。"
            f"{_citation('同名共识.pdf', 9)}"
        )
        result = _ambiguous_result(candidate)
        self.assert_failed_closed(
            result,
            "成人剂量",
            "儿童剂量",
            "20 mg",
            "每日 2 次",
            "14 天",
            "1 mg/kg",
        )

    def test_I_non_dosage_medical_answer_is_atomically_replaced(self) -> None:
        candidate = (
            "该患者存在严重相互作用风险，建议立即停药。"
            f"{_citation('同名共识.pdf', 9)}"
        )
        result = _ambiguous_result(candidate)
        self.assert_failed_closed(result, "严重相互作用", "立即停药")

    def test_J_nonmedical_kb_answer_is_atomically_replaced(self) -> None:
        candidate = (
            "该制度于周一生效，申请窗口为三个工作日。"
            f"{_citation('同名共识.pdf', 9)}"
        )
        result = _ambiguous_result(candidate)
        self.assert_failed_closed(result, "周一生效", "三个工作日")

    def test_K_no_citation_preserves_current_generic_behavior(self) -> None:
        registry = _registry()
        _mint(
            registry,
            document_id="served",
            document_name="已检索指南.pdf",
            page_no=1,
            evidence_text_hash="a" * 64,
        )
        candidate = "没有引用的原回答。"

        result = _finalize_generic_candidate(
            candidate,
            registry=registry,
            kb_events=_events(("已检索指南.pdf", 1)),
        )

        self.assertIsNone(result.error_code)
        self.assertEqual(result.final_text, candidate)
        self.assertEqual(
            result.knowledge_grounding,
            {"status": "not_used", "scope": SCOPE_SYSTEM_KB, "sources": []},
        )

    def test_L_first_stage_rejection_only_keeps_existing_audit_result(self) -> None:
        registry = _registry()
        _mint(
            registry,
            document_id="served",
            document_name="已返回指南.pdf",
            page_no=1,
            evidence_text_hash="a" * 64,
        )
        candidate = f"保留正文。{_citation('未返回标题.pdf', 7)}"
        events = _events(("已返回指南.pdf", 1))
        existing_audit_text = audit_kb_citations(candidate, events).new_text

        result = _finalize_generic_candidate(
            candidate,
            registry=registry,
            kb_events=events,
        )

        self.assertIsNone(result.error_code)
        self.assertNotEqual(result.final_text, KB_EVIDENCE_BINDING_FAILED_TEXT)
        self.assertEqual(result.final_text, existing_audit_text)
        self.assertIn(KB_CITATION_UNVERIFIED_NOTICE, result.final_text)
        self.assertNotIn("未返回标题.pdf", result.final_text)
        self.assertEqual(result.knowledge_grounding["status"], "not_used")

    def test_O_rejection_without_receipts_omits_public_projection(self) -> None:
        candidate = f"无权威身份的结论。{_citation('未铸造来源.pdf', 5)}"
        result = _finalize_generic_candidate(
            candidate,
            registry=_registry(),
            kb_events=_events(("未铸造来源.pdf", 5)),
        )

        self.assertEqual(result.error_code, KB_EVIDENCE_BINDING_FAILED_CODE)
        self.assertEqual(result.final_text, KB_EVIDENCE_BINDING_FAILED_TEXT)
        self.assertIsNone(result.knowledge_grounding)
        self.assertNotIn("无权威身份的结论", result.final_text)
        self.assertNotIn("未铸造来源.pdf", result.final_text)

    def test_non_kb_answer_has_no_public_projection_and_is_unchanged(self) -> None:
        candidate = "完全未访问知识库的回答。"
        result = _finalize_generic_candidate(
            candidate,
            registry=_registry(),
            kb_events=[],
        )

        self.assertIsNone(result.error_code)
        self.assertEqual(result.final_text, candidate)
        self.assertIsNone(result.knowledge_grounding)

    def test_stale_citation_without_current_run_kb_access_is_atomically_replaced(self) -> None:
        candidate = (
            "历史医学结论仍然存在。"
            f"{_citation('旧轮指南.pdf', 8)}"
        )
        result = _finalize_generic_candidate(
            candidate,
            registry=_registry(),
            kb_events=[],
            current_run_kb_access=False,
        )

        self.assertEqual(result.error_code, KB_CURRENT_RUN_EVIDENCE_REQUIRED_CODE)
        self.assertEqual(result.final_text, KB_CURRENT_RUN_EVIDENCE_REQUIRED_TEXT)
        self.assertIsNone(result.knowledge_grounding)
        self.assertNotIn("历史医学结论", result.final_text)
        self.assertNotIn("旧轮指南", result.final_text)

    def test_current_run_kb_access_preserves_existing_audit_behavior(self) -> None:
        candidate = f"保留正文。{_citation('未返回标题.pdf', 7)}"
        existing_audit_text = audit_kb_citations(candidate, []).new_text
        result = _finalize_generic_candidate(
            candidate,
            registry=_registry(),
            kb_events=[],
            current_run_kb_access=True,
        )

        self.assertIsNone(result.error_code)
        self.assertEqual(result.final_text, existing_audit_text)
        self.assertIn(KB_CITATION_UNVERIFIED_NOTICE, result.final_text)


if __name__ == "__main__":
    unittest.main()
