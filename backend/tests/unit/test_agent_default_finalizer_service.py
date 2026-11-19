from __future__ import annotations

from types import SimpleNamespace
import unittest

from app.services.agent_default_finalizer_service import (
    COMPOSABLE_ANSWER_EXECUTION_FAILED,
    KB_CURRENT_RUN_EVIDENCE_REQUIRED_CODE,
    KB_CURRENT_RUN_EVIDENCE_REQUIRED_TEXT,
    KB_EVIDENCE_BINDING_FAILED_CODE,
    KB_EVIDENCE_BINDING_FAILED_TEXT,
    _composable_answer_error,
    _finalize_generic_candidate,
    _has_current_run_usable_kb_evidence,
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


class ComposableAnswerErrorTests(unittest.TestCase):
    @staticmethod
    def guarded(status, reason=None, **publication):
        return {
            "publication": {"status": status, **publication},
            "retrieval_meta": {"failure_kind": reason},
        }

    def test_committed_answer_and_interaction_take_precedence_over_technical_failure(self):
        failed = self.guarded("selection_invalid", "limited_explanation_review_decisions_invalid")
        for topic in ("用药依据", "医保收费条款", "检验标本要求"):
            with self.subTest(topic=topic):
                partial = self.guarded("published", segments=[{"text": topic}])
                self.assertIsNone(_composable_answer_error(
                    [failed, partial], ordinary=None, capability_status=None, failed_local_count=1,
                ))
        self.assertIsNone(_composable_answer_error(
            [failed], ordinary={"text": "已交付结果"}, capability_status=None, failed_local_count=1,
        ))
        self.assertIsNone(_composable_answer_error(
            [failed], ordinary=None, capability_status={"kind": "selection_required"}, failed_local_count=0,
        ))
        self.assertIsNone(_composable_answer_error(
            [failed, self.guarded("clarification_required")],
            ordinary=None, capability_status=None, failed_local_count=0,
        ))

    def test_technical_causes_and_ordinary_citation_audit_survive_without_an_answer(self):
        for results, ordinary, failed_local_count, expected in [
            ([], {"text": "核验通知", "citation_audit_error_code": KB_CURRENT_RUN_EVIDENCE_REQUIRED_CODE},
             0, KB_CURRENT_RUN_EVIDENCE_REQUIRED_CODE),
            ([self.guarded("no_qualified_excerpt", "agent_controlled_terminal_input_budget_exhausted")],
             None, 0, "agent_controlled_terminal_input_budget_exhausted"),
            ([self.guarded("no_qualified_excerpt", "agent_controlled_repeated_query_no_progress")],
             None, 0, "agent_controlled_repeated_query_no_progress"),
            ([self.guarded("source_invalid", "model-controlled detail")],
             None, 0, COMPOSABLE_ANSWER_EXECUTION_FAILED),
            ([self.guarded("source_invalid", "publication_commit_validation_failed"),
              self.guarded("retrieval_failed", "retrieval_deadline_exceeded")],
             None, 0, COMPOSABLE_ANSWER_EXECUTION_FAILED),
            ([], None, 1, COMPOSABLE_ANSWER_EXECUTION_FAILED),
            ([self.guarded("review_failed", "limited_explanation_not_supported")], None, 0, None),
        ]:
            with self.subTest(expected=expected, results=results):
                self.assertEqual(expected, _composable_answer_error(
                    results, ordinary=ordinary, capability_status=None, failed_local_count=failed_local_count,
                ))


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


def _current_evidence_row(
    *,
    receipt_status: str = "succeeded",
    job_state: str = "terminal",
    audit_status: str = "success",
    audit_results: list[dict] | None = None,
    include_host_finalizer: bool = True,
    include_source_receipt: bool = True,
    source_origin_run_id: str = "phase1-run",
    run_id: str = "phase1-run",
    attempt_id: str = "phase1-attempt",
) -> dict:
    registry = _registry()
    source_receipts = []
    if include_source_receipt:
        source_receipts.append(
            registry.mint(
                document_id="current-doc",
                document_name="当前轮指南.pdf",
                usage=USAGE_CITATION,
                runtime_owner=RUNTIME_OWNER_TOOL_RUNTIME,
                chunk_id="current-chunk",
                page_no=6,
                exact_evidence_scope={
                    "retrieval_tier": "canonical",
                    "doc_id": "current-doc",
                    "active_parse_run_id": "current-parse",
                    "active_projection_id": "current-projection",
                },
                evidence_text_hash="c" * 64,
                origin_run_id=source_origin_run_id,
            ).to_public()
        )
    private = {
        "kb_search_audit": [
            {
                "status": audit_status,
                "results": (
                    [{"doc_title": "当前轮指南.pdf", "page_no": 6}]
                    if audit_results is None
                    else audit_results
                ),
            }
        ],
        "source_receipts": source_receipts,
    }
    return {
        "invocation_id": "00000000-0000-0000-0000-000000000120",
        "run_id": run_id,
        "attempt_id": attempt_id,
        "tool_name": "search_skill_kb",
        "receipt_id": "receipt-current-search",
        "job_state": job_state,
        "status": receipt_status,
        "effect_committed": receipt_status == "succeeded",
        "result_json": {"_host_finalizer": private} if include_host_finalizer else {},
    }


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

    def test_current_run_evidence_requires_complete_authoritative_chain(self) -> None:
        valid = _current_evidence_row()
        self.assertTrue(
            _has_current_run_usable_kb_evidence(
                [valid], run_id="phase1-run", attempt_id="phase1-attempt",
            )
        )

        invalid_cases = {
            "no_search": [],
            "failed_receipt": [_current_evidence_row(receipt_status="failed")],
            "non_terminal_job": [_current_evidence_row(job_state="running")],
            "audit_error": [_current_evidence_row(audit_status="error")],
            "audit_timeout": [_current_evidence_row(audit_status="error")],
            "audit_empty": [_current_evidence_row(audit_status="empty", audit_results=[])],
            "host_finalizer_missing": [_current_evidence_row(include_host_finalizer=False)],
            "source_receipts_empty": [_current_evidence_row(include_source_receipt=False)],
            "old_run_source_receipt": [
                _current_evidence_row(source_origin_run_id="phase1-old-run")
            ],
            "wrong_run_row": [_current_evidence_row(run_id="phase1-old-run")],
            "wrong_attempt_row": [_current_evidence_row(attempt_id="phase1-old-attempt")],
            "result_not_model_visible": [
                _current_evidence_row(
                    audit_results=[{"doc_title": "其他指南.pdf", "page_no": 6}],
                )
            ],
        }
        for label, rows in invalid_cases.items():
            with self.subTest(label=label):
                self.assertFalse(
                    _has_current_run_usable_kb_evidence(
                        rows, run_id="phase1-run", attempt_id="phase1-attempt",
                    )
                )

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
            current_run_kb_evidence_available=False,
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
            current_run_kb_evidence_available=True,
        )

        self.assertIsNone(result.error_code)
        self.assertEqual(result.final_text, existing_audit_text)
        self.assertIn(KB_CITATION_UNVERIFIED_NOTICE, result.final_text)

    def test_failed_or_empty_search_cannot_release_stale_citation_body(self) -> None:
        candidate = (
            "历史医学结论仍然存在。\n"
            f"{_citation('旧轮指南.pdf', 8)}"
        )
        for status in ("error", "empty"):
            with self.subTest(status=status):
                result = _finalize_generic_candidate(
                    candidate,
                    registry=_registry(),
                    kb_events=[{"status": status, "results": []}],
                    current_run_kb_evidence_available=False,
                )
                self.assertEqual(result.error_code, KB_CURRENT_RUN_EVIDENCE_REQUIRED_CODE)
                self.assertEqual(result.final_text, KB_CURRENT_RUN_EVIDENCE_REQUIRED_TEXT)
                self.assertIsNone(result.knowledge_grounding)
                self.assertNotIn("历史医学结论", result.final_text)

    def test_old_run_receipt_cannot_be_adopted_as_current_evidence(self) -> None:
        registry = _registry()
        registry.mint(
            document_id="old-doc",
            document_name="旧轮指南.pdf",
            usage=USAGE_CITATION,
            runtime_owner=RUNTIME_OWNER_TOOL_RUNTIME,
            chunk_id="old-chunk",
            page_no=8,
            exact_evidence_scope={
                "retrieval_tier": "canonical",
                "doc_id": "old-doc",
                "active_parse_run_id": "old-parse",
                "active_projection_id": "old-projection",
            },
            evidence_text_hash="d" * 64,
            origin_run_id="phase1-old-run",
        )
        candidate = (
            "历史医学结论仍然存在。\n"
            f"{_citation('旧轮指南.pdf', 8)}"
        )
        result = _finalize_generic_candidate(
            candidate,
            registry=registry,
            kb_events=_events(("旧轮指南.pdf", 8)),
            current_run_kb_evidence_available=False,
        )

        self.assertEqual(result.error_code, KB_CURRENT_RUN_EVIDENCE_REQUIRED_CODE)
        self.assertEqual(result.final_text, KB_CURRENT_RUN_EVIDENCE_REQUIRED_TEXT)
        self.assertIsNone(result.knowledge_grounding)


if __name__ == "__main__":
    unittest.main()
