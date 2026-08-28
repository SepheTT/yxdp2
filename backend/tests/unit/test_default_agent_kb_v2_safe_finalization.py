from __future__ import annotations

from copy import deepcopy
import unittest

from app.services.agent_runtime_contracts import canonical_sha256
from app.services.knowledge_source_projection_service import (
    LOCATOR_KIND_CHUNK,
    RUNTIME_OWNER_TOOL_RUNTIME,
    SCOPE_SYSTEM_KB,
    USAGE_CITATION,
    HostReceiptRegistry,
)
from app.services.tool_runtime.default_agent_kb_v2 import (
    CLAIM_EVIDENCE_CONTRACT_VERSION,
    CLAIM_UNCOVERED_REASON,
    FINALIZER_INVALID_CODE,
    KB_CONFLICT_TEXT,
    KB_EMPTY_TEXT,
    KB_NUMERIC_NONE_TEXT,
    KB_RETRIEVAL_FAILURE_TEXT,
    KB_V2_PUBLIC_PAYLOAD_MAX_BYTES,
    DefaultAgentKbEvidenceContext,
    DefaultAgentKbV2ContractError,
    DurableKbToken,
    build_default_agent_kb_no_evidence_terminal,
    build_default_agent_kb_v2_terminal,
    extract_high_risk_claim_atoms,
    normalize_claim_atom_text,
    redact_default_agent_kb_v2_result,
    revalidate_default_agent_kb_v2_terminal,
    validate_claim_evidence_coverage,
)


QUESTION = "药物甲应如何使用？"
QUESTION_SPAN = "药物甲应如何使用"
TARGET = "药物甲"


def _context(*quotes: str) -> DefaultAgentKbEvidenceContext:
    registry = HostReceiptRegistry(
        request_id="kb-v2-unit",
        scope=SCOPE_SYSTEM_KB,
        run_id="run-1",
    )
    tokens: dict[str, DurableKbToken] = {}
    invocation_ids: list[str] = []
    for index, quote in enumerate(quotes, start=1):
        invocation_id = f"search-{index}"
        token_id = f"evtk_{index}"
        candidate_id = f"candidate-{index}"
        chunk_id = f"chunk-{index}"
        receipt = registry.mint(
            document_id=f"doc-{index}",
            document_name=f"文档{index}",
            usage=USAGE_CITATION,
            runtime_owner=RUNTIME_OWNER_TOOL_RUNTIME,
            locator_kind=LOCATOR_KIND_CHUNK,
            chunk_id=chunk_id,
            page_no=index,
            excerpt=quote,
            origin_run_id="run-1",
            channel="search_skill_kb",
        )
        tokens[token_id] = DurableKbToken(
            token_id=token_id,
            source_invocation_id=invocation_id,
            candidate_id=candidate_id,
            quote_text=quote,
            source_chunk_id=chunk_id,
            source_ref=receipt.source_ref,
            result_index=0,
            document_id=f"doc-{index}",
            page_no=index,
        )
        invocation_ids.append(invocation_id)
    return DefaultAgentKbEvidenceContext(
        run_id="run-1",
        attempt_id="attempt-1",
        search_invocation_ids=tuple(invocation_ids),
        tokens=tokens,
        registry=registry,
    )


def _citation(index: int, quote: str) -> dict[str, str]:
    return {
        "candidate_id": f"candidate-{index}",
        "exact_quote": quote,
        "evidence_token_id": f"evtk_{index}",
        "evidence_subject": TARGET,
        "target_relation": "same_target",
    }


def _claim(text: str, *citations: dict[str, str]) -> dict:
    return {
        "text": text,
        "question_span": QUESTION_SPAN,
        "target_text": TARGET,
        "supports": list(citations),
    }


def _raw(*claims: dict, disposition: str = "none", unresolved: list[dict] | None = None) -> dict:
    return {
        "question_targets": [TARGET],
        "retrieval_focus_terms": [],
        "disposition_hint": disposition,
        "clarifying_question": "",
        "resolved_claims": list(claims),
        "unresolved_claims": list(unresolved or []),
    }


class ClaimAtomContractTests(unittest.TestCase):
    def test_extracts_all_eight_high_risk_atom_types(self) -> None:
        text = (
            "药物甲至少按0.6～0.8 mg/(kg·d)静脉滴注，每12小时1次，"
            "连续10～14天，使用干混悬剂并按体积量取。"
        )
        types = {item.atom_type for item in extract_high_risk_claim_atoms(text)}
        self.assertEqual(
            types,
            {
                "dose_amount",
                "unit",
                "frequency",
                "duration",
                "route",
                "formulation",
                "preparation_method",
                "quantitative_threshold",
            },
        )

    def test_normalization_is_layout_only(self) -> None:
        self.assertEqual(normalize_claim_atom_text("３０ MG x ２"), "30mg×2")
        self.assertEqual(normalize_claim_atom_text("0.6 — 0.8 mg／(kg•d)"), "0.6～0.8mg/(kg·d)")
        self.assertNotEqual(normalize_claim_atom_text("1000 mg"), normalize_claim_atom_text("1 g"))
        self.assertNotEqual(normalize_claim_atom_text("每日2次"), normalize_claim_atom_text("bid"))

    def test_year_page_reference_version_and_ids_are_not_atoms(self) -> None:
        text = "2024年，第12页，参考文献[3]，版本2.1，candidate-7，evtk_9。"
        self.assertEqual(extract_high_risk_claim_atoms(text), ())

    def test_composite_atoms_are_indivisible(self) -> None:
        samples = {
            "30 mg×2片": "30 mg×2片",
            "45 mg + 15 mg": "45 mg + 15 mg",
            "两种规格组合": "两种规格组合",
            "10 mg/mL溶液按6 mL体积量取": "10 mg/mL溶液按6 mL体积量取",
            "总剂量60 mg拆分成2次": "总剂量60 mg拆分成2次",
            "将片剂换算为混悬液": "片剂换算为混悬液",
        }
        for text, expected in samples.items():
            with self.subTest(text=text):
                composites = [
                    item.source_text
                    for item in extract_high_risk_claim_atoms(text)
                    if item.composite
                ]
                self.assertTrue(any(expected in value for value in composites), composites)


class ClaimEvidenceCoverageTests(unittest.TestCase):
    def test_direct_quote_covers_dose_frequency_duration_route_and_formulation(self) -> None:
        quote = "药物甲推荐口服胶囊30 mg，每日2次，连续7天。"
        context = _context(quote)
        result = validate_claim_evidence_coverage(
            claim_text=quote,
            citations=[_citation(1, quote)],
            durable_tokens=context.tokens,
        )
        self.assertEqual(result["contract_version"], CLAIM_EVIDENCE_CONTRACT_VERSION)
        self.assertEqual(result["status"], "valid")
        self.assertEqual(result["uncovered_atom_count"], 0)
        self.assertEqual(result["supporting_token_ids"], ["evtk_1"])

    def test_cross_quote_multiplication_is_rejected(self) -> None:
        quote_1 = "药物甲有30 mg规格。"
        quote_2 = "药物甲每次可使用2片。"
        context = _context(quote_1, quote_2)
        result = validate_claim_evidence_coverage(
            claim_text="药物甲可使用30 mg×2片。",
            citations=[_citation(1, quote_1), _citation(2, quote_2)],
            durable_tokens=context.tokens,
        )
        self.assertEqual(result["status"], "invalid")
        self.assertTrue(
            any(item["composite"] and not item["covered"] for item in result["atoms"])
        )

    def test_separate_specifications_do_not_prove_addition(self) -> None:
        quote_1 = "药物甲目录列有45 mg规格。"
        quote_2 = "药物甲目录列有15 mg规格。"
        context = _context(quote_1, quote_2)
        result = validate_claim_evidence_coverage(
            claim_text="药物甲可用45 mg+15 mg组合。",
            citations=[_citation(1, quote_1), _citation(2, quote_2)],
            durable_tokens=context.tokens,
        )
        self.assertEqual(result["status"], "invalid")
        self.assertGreater(result["uncovered_atom_count"], 0)

    def test_volume_operation_requires_same_exact_quote(self) -> None:
        context = _context("药物甲为10 mg/mL溶液。", "药物甲推荐剂量为60 mg。")
        rejected = validate_claim_evidence_coverage(
            claim_text="药物甲可按6 mL体积量取。",
            citations=[
                _citation(1, "药物甲为10 mg/mL溶液。"),
                _citation(2, "药物甲推荐剂量为60 mg。"),
            ],
            durable_tokens=context.tokens,
        )
        self.assertEqual(rejected["status"], "invalid")

        direct_quote = "药物甲10 mg/mL溶液按6 mL体积量取。"
        direct_context = _context(direct_quote)
        accepted = validate_claim_evidence_coverage(
            claim_text=direct_quote,
            citations=[_citation(1, direct_quote)],
            durable_tokens=direct_context.tokens,
        )
        self.assertEqual(accepted["status"], "valid")

    def test_unknown_token_candidate_and_quote_are_rejected(self) -> None:
        quote = "药物甲推荐30 mg。"
        context = _context(quote)
        cases = [
            {**_citation(1, quote), "evidence_token_id": "evtk_unknown"},
            {**_citation(1, quote), "candidate_id": "candidate-other"},
            {**_citation(1, quote), "exact_quote": "药物甲推荐60 mg。"},
        ]
        for citation in cases:
            with self.subTest(citation=citation):
                result = validate_claim_evidence_coverage(
                    claim_text="药物甲推荐30 mg。",
                    citations=[citation],
                    durable_tokens=context.tokens,
                )
                self.assertEqual(result["status"], "invalid")

    def test_claim_cannot_borrow_an_undeclared_other_claim_token(self) -> None:
        quote = "药物甲推荐30 mg。"
        context = _context(quote)
        result = validate_claim_evidence_coverage(
            claim_text="药物甲推荐30 mg。",
            citations=[],
            durable_tokens=context.tokens,
        )
        self.assertEqual(result["status"], "invalid")
        self.assertIn("claim_citation_required", result["rejection_codes"])


class KbV2TerminalTests(unittest.TestCase):
    def test_partial_keeps_only_supported_claim_and_its_token(self) -> None:
        accepted_quote = "药物甲推荐口服30 mg，每日2次。"
        rejected_quote = "药物甲有15 mg规格。"
        context = _context(accepted_quote, rejected_quote)
        terminal = build_default_agent_kb_v2_terminal(
            question=QUESTION,
            raw_result=_raw(
                _claim(accepted_quote, _citation(1, accepted_quote)),
                _claim("药物甲可用15 mg×2片。", _citation(2, rejected_quote)),
            ),
            context=context,
        )
        self.assertEqual(terminal["answerability"], "partial")
        self.assertEqual(len(terminal["resolved_claims"]), 1)
        self.assertEqual(terminal["evidence_refs"], ["evtk_1"])
        self.assertNotIn("15 mg×2", terminal["output"])
        self.assertEqual(terminal["unresolved_claims"][0]["reason"], CLAIM_UNCOVERED_REASON)
        self.assertEqual(
            revalidate_default_agent_kb_v2_terminal(
                question=QUESTION,
                payload=terminal,
                context=context,
            ),
            terminal,
        )

    def test_all_rejected_becomes_fixed_none_without_medical_claim(self) -> None:
        quote = "药物甲有30 mg规格。"
        context = _context(quote)
        terminal = build_default_agent_kb_v2_terminal(
            question=QUESTION,
            raw_result=_raw(_claim("药物甲可用30 mg×2片。", _citation(1, quote))),
            context=context,
        )
        self.assertEqual(terminal["answerability"], "none")
        self.assertEqual(terminal["output"], KB_NUMERIC_NONE_TEXT)
        self.assertEqual(terminal["resolved_claims"], [])
        self.assertEqual(terminal["evidence_refs"], [])

    def test_claim_without_high_risk_atom_preserves_v2_behavior(self) -> None:
        quote = "药物甲不建议与食物同服。"
        context = _context(quote)
        terminal = build_default_agent_kb_v2_terminal(
            question=QUESTION,
            raw_result=_raw(_claim(quote, _citation(1, quote))),
            context=context,
        )
        self.assertEqual(terminal["answerability"], "direct")
        self.assertEqual(terminal["output"], quote)
        self.assertEqual(terminal["evidence_refs"], ["evtk_1"])

    def test_conflict_uses_fixed_renderer_text(self) -> None:
        terminal = build_default_agent_kb_v2_terminal(
            question=QUESTION,
            raw_result=_raw(disposition="conflict"),
            context=_context(),
        )
        self.assertEqual(terminal["answerability"], "conflict")
        self.assertEqual(terminal["output"], KB_CONFLICT_TEXT)
        self.assertEqual(terminal["resolved_claims"], [])

    def test_empty_and_error_are_v2_terminals(self) -> None:
        empty = build_default_agent_kb_no_evidence_terminal(outcome="empty")
        error = build_default_agent_kb_no_evidence_terminal(
            outcome="error",
            error_code="search_deadline",
        )
        self.assertEqual(empty["terminal_reason"], "default_agent_kb_v2")
        self.assertEqual(empty["output"], KB_EMPTY_TEXT)
        self.assertEqual(error["terminal_reason"], "default_agent_kb_v2")
        self.assertEqual(error["output"], KB_RETRIEVAL_FAILURE_TEXT)
        self.assertEqual(error["trace_step"]["retrieval_error_code"], "search_deadline")

    def test_failure_terminal_binds_all_previously_visible_tokens(self) -> None:
        context = _context("药物甲推荐30 mg。")
        terminal = build_default_agent_kb_no_evidence_terminal(
            outcome="error",
            error_code="search_limit_reached",
            model_visible_token_ids=context.model_visible_token_ids,
        )
        self.assertEqual(
            revalidate_default_agent_kb_v2_terminal(
                question=QUESTION,
                payload=terminal,
                context=context,
            ),
            terminal,
        )
        stale = build_default_agent_kb_no_evidence_terminal(
            outcome="error",
            error_code="search_limit_reached",
        )
        with self.assertRaisesRegex(
            DefaultAgentKbV2ContractError,
            FINALIZER_INVALID_CODE,
        ):
            revalidate_default_agent_kb_v2_terminal(
                question=QUESTION,
                payload=stale,
                context=context,
            )

    def test_finalizer_rejects_claim_quote_token_output_and_hash_tampering(self) -> None:
        quote = "药物甲推荐口服30 mg，每日2次。"
        context = _context(quote)
        terminal = build_default_agent_kb_v2_terminal(
            question=QUESTION,
            raw_result=_raw(_claim(quote, _citation(1, quote))),
            context=context,
        )
        mutations = []
        claim_changed = deepcopy(terminal)
        claim_changed["resolved_claims"][0]["text"] = "药物甲推荐口服60 mg，每日2次。"
        mutations.append(claim_changed)
        quote_changed = deepcopy(terminal)
        quote_changed["resolved_claims"][0]["supports"][0]["exact_quote"] = "药物甲推荐口服60 mg。"
        mutations.append(quote_changed)
        token_changed = deepcopy(terminal)
        token_changed["resolved_claims"][0]["supports"][0]["evidence_token_id"] = "evtk_unknown"
        mutations.append(token_changed)
        output_changed = deepcopy(terminal)
        output_changed["output"] += " 另加60 mg。"
        mutations.append(output_changed)
        hash_changed = deepcopy(terminal)
        hash_changed["result_hash"] = "0" * 64
        mutations.append(hash_changed)
        for payload in mutations:
            with self.subTest(payload=payload):
                with self.assertRaisesRegex(DefaultAgentKbV2ContractError, FINALIZER_INVALID_CODE):
                    revalidate_default_agent_kb_v2_terminal(
                        question=QUESTION,
                        payload=payload,
                        context=context,
                    )

    def test_public_trace_redaction_has_no_claim_or_atom_ledger(self) -> None:
        quote = "药物甲推荐30 mg。"
        terminal = build_default_agent_kb_v2_terminal(
            question=QUESTION,
            raw_result=_raw(_claim(quote, _citation(1, quote))),
            context=_context(quote),
        )
        redacted = redact_default_agent_kb_v2_result(terminal)
        self.assertNotIn("question_targets", redacted)
        self.assertNotIn("resolved_claims", redacted)
        self.assertNotIn("unresolved_claims", redacted)
        self.assertNotIn("output", redacted)
        self.assertNotIn("atoms", str(redacted))
        self.assertNotIn(quote, str(redacted))

    def test_payload_over_128_kib_fails_closed(self) -> None:
        huge_quote = "药物甲" + ("说明" * KB_V2_PUBLIC_PAYLOAD_MAX_BYTES)
        with self.assertRaisesRegex(
            DefaultAgentKbV2ContractError,
            "default_agent_kb_v2_payload_too_large",
        ):
            build_default_agent_kb_v2_terminal(
                question=QUESTION,
                raw_result=_raw(_claim(huge_quote, _citation(1, huge_quote))),
                context=_context(huge_quote),
            )

    def test_result_hash_covers_renderer_and_exact_claim_set(self) -> None:
        quote = "药物甲推荐30 mg。"
        terminal = build_default_agent_kb_v2_terminal(
            question=QUESTION,
            raw_result=_raw(_claim(quote, _citation(1, quote))),
            context=_context(quote),
        )
        core_keys = (
            "contract_version",
            "decision_status",
            "answerability",
            "question_targets",
            "resolved_claims",
            "unresolved_claims",
            "evidence_refs",
            "claim_set_hash",
            "model_visible_token_set_hash",
            "output",
            "terminal_origin",
            "trace_step",
        )
        self.assertEqual(
            terminal["result_hash"],
            canonical_sha256({key: terminal.get(key) for key in core_keys}),
        )


if __name__ == "__main__":
    unittest.main()
