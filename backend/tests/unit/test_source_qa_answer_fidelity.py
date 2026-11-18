"""Source-QA answer fidelity: deterministic, source-local checks only."""
import unittest
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.source_qa_contract import (
    ANSWER_FIDELITY_POLICY, digest, freeze, generation_system,
    name_citation_violations, annotate_name_violations, validate_frozen,
)


class NameCitationTests(unittest.TestCase):
    def setUp(self):
        self.sources = {
            "S3": {"text": "表3 CURXO 评分[58]。动脉血pH值<7.30；收缩压<90 mmHg。"},
            "S5": {"text": "CURB-65评分可用于病情严重程度评估。"},
        }

    def test_real_q2_wrong_name_is_not_saved_by_other_source(self):
        body = "指南表3中列出了CURB-65评分，符合1项主要指标或2项以上次要指标[S3]。"
        got = name_citation_violations(body, "重症CAP的诊断标准是什么？", self.sources)
        self.assertEqual([(v["name"], v["refs"]) for v in got], [("CURB-65", ["S3"])])
        marked = annotate_name_violations(body, got)
        self.assertIn("〔名称“CURB-65”未见于所引原文 S3，请核对〕", marked)
        self.assertIn("[S3]", marked)

    def test_supported_question_and_uncited_names(self):
        self.assertEqual(name_citation_violations("CURB-65评分[S5]。", "重症CAP标准？", self.sources), [])
        self.assertEqual(name_citation_violations("CURB-65评分[S3]。", "CURB-65评分是什么？", self.sources), [])
        self.assertEqual(name_citation_violations("CURB-65评分。", "重症CAP标准？", self.sources), [])
        self.assertEqual(name_citation_violations("H1N1 见原文[S3]。", "重症CAP标准？", self.sources)[0]["name"], "H1N1")

    def test_correction_success_or_exhaustion(self):
        from app.services.source_qa_service import name_citation_outcome, parse_with_name_fallback
        wrong = "CURB-65评分[S3]。"
        violations = name_citation_violations(wrong, "重症CAP标准？", self.sources)
        self.assertTrue(violations)
        corrected = "CURXO评分[S3]。"
        self.assertFalse(name_citation_violations(corrected, "重症CAP标准？", self.sources))
        self.assertEqual(annotate_name_violations(wrong, violations).count("请核对"), 1)
        frozen = freeze(question="重症CAP标准？", actor="u", session_id="s",
                        context={}, history=[], scope={})
        answer = {"kind": "answer", "body": wrong, "completeness": "answered",
                  "source_ids": ["S3"]}
        pending, feedback = name_citation_outcome(answer, frozen, self.sources, can_correct=True)
        self.assertIsNone(pending)
        self.assertIn("CURB-65 不在 [S3] 原文中", feedback["mechanical_error"])
        approved, no_feedback = name_citation_outcome({**answer, "body": corrected}, frozen,
                                                      self.sources, can_correct=False)
        self.assertEqual(approved["body"], corrected)
        self.assertIsNone(no_feedback)
        published, no_feedback = name_citation_outcome(answer, frozen, self.sources,
                                                       can_correct=False)
        self.assertIn("请核对", published["body"])
        self.assertEqual(published["name_citation_violations"][0]["refs"], ["S3"])
        self.assertIsNone(no_feedback)
        malformed, used = parse_with_name_fallback("{broken", self.sources, frozen, answer)
        self.assertTrue(used)
        self.assertIn("请核对", malformed["body"])
        self.assertEqual(malformed["source_ids"], ["S3"])
        with self.assertRaises(ValueError):
            parse_with_name_fallback("{broken", self.sources, frozen, None)

    def test_normalization_and_versioned_prompt(self):
        sources = {"S1": {"text": "ＳＭＡＲＴ－ＣＯＰ；H_{1}N_{1}"}}
        self.assertFalse(name_citation_violations("SMART-COP、H1N1[S1]。", "风险？", sources))
        f = freeze(question="q", actor="u", session_id="s", context={}, history=[], scope={})
        validate_frozen(f)
        self.assertEqual(f["answer_fidelity_policy"], ANSWER_FIDELITY_POLICY)
        new = generation_system(f["version"], f["operation_notice_policy"],
                                f["evidence_policy"], f["answer_fidelity_policy"])
        old = generation_system(f["version"], f["operation_notice_policy"], f["evidence_policy"])
        self.assertIn("只回答当前问题所问的内容", new)
        self.assertNotIn("只回答当前问题所问的内容", old)
        # G1: a listed point without a same-named clause is looked up across sections.
        self.assertIn("问题列出多个要点时逐点回应", new)
        self.assertIn("直立性低血压", new)
        self.assertNotIn("问题列出多个要点时逐点回应", old)
        legacy = dict(f)
        legacy.pop("answer_fidelity_policy")
        legacy.pop("hash")
        legacy["hash"] = digest(legacy)
        validate_frozen(legacy)

    def test_unit_aware_policy_preserves_real_names_and_source_locality(self):
        from app.services.source_qa_contract import UNIT_AWARE_ANSWER_FIDELITY_POLICY
        from app.services.source_qa_service import name_citation_outcome
        cases = (
            ("滴注速度？", "给药为 30 ｍＬ⋅ｋｇ⁻¹∙ｈ−1，另有 q8h 与 X-12[S1]。", "给药速度有区分。", ["X-12"]),
            ("收费如何计算？", "按 5 元/日计。核对标准 2 H-1、L-1 和收费编码 DRG-2[S1]。", "收费表的编码是 DRG-3。", ["H-1", "L-1", "DRG-2"]),
            ("检验浓度与标准？", r"限值 4 μmol\cdot L^{-1}，另见 10 mg/ALT-2 与 Q2H[S1]。", "本条原文仅有浓度条件。", ["ALT-2", "Q2H"]),
        )
        for question, body, cited, expected in cases:
            with self.subTest(question=question):
                sources = {"S1": {"text": cited}, "S2": {"text": "X-12 H-1 L-1 DRG-2 ALT-2 Q2H"}}
                frozen = freeze(question=question, actor="u", session_id="s", context={}, history=[], scope={},
                                answer_fidelity_policy=UNIT_AWARE_ANSWER_FIDELITY_POLICY)
                validate_frozen(frozen)
                answer = {"kind": "answer", "body": body, "completeness": "answered", "source_ids": ["S1"]}
                published, _ = name_citation_outcome(answer, frozen, sources, can_correct=False)
                self.assertEqual([v["name"] for v in published["name_citation_violations"]], expected)
                self.assertEqual(published["body"].split("[S1]")[0], body.split("[S1]")[0])
                self.assertEqual(published["source_ids"], ["S1"])

    def test_unit_mismatch_correction_is_only_skipped_by_new_policy(self):
        from app.services.source_qa_contract import UNIT_AWARE_ANSWER_FIDELITY_POLICY
        from app.services.source_qa_service import name_citation_outcome
        question = "如何调整？"
        sources = {"S1": {"text": r"30 mL\cdot kg^{-1}\cdot h^{-1}"}}
        answer = {"kind": "answer", "body": "当 30 mL·kg⁻¹·h⁻¹ 时依所引 S1[S1]。",
                  "completeness": "answered", "source_ids": ["S1"]}
        old, feedback = name_citation_outcome(answer, {"question": question,
            "answer_fidelity_policy": ANSWER_FIDELITY_POLICY}, sources, can_correct=True)
        self.assertIsNone(old)
        self.assertIn("kg-1", feedback["mechanical_error"])
        self.assertEqual(name_citation_outcome(answer, {"question": question,
            "answer_fidelity_policy": UNIT_AWARE_ANSWER_FIDELITY_POLICY}, sources, can_correct=True), (answer, None))

    def test_ambiguous_unit_codes_and_trailing_period(self):
        sources = {"S1": {"text": "该资料未记录编码或速率。"}}
        for body, expected in (
            ("所见节段 L2/L3[S1]。", ["L2", "L3"]),
            ("两处节段 2 L2/L3[S1]。", ["L2", "L3"]),
            ("收费编码 L-1/L-2[S1]。", ["L-1", "L-2"]),
            ("治疗剂量 30 mL·kg⁻¹·h⁻¹. [S1]", []),
            ("速率单位 mL·kg⁻¹·h⁻¹. [S1]", []),
        ):
            with self.subTest(body=body):
                violations = name_citation_violations(body, "如何调整？", sources, exclude_measurements=True)
                self.assertEqual([v["name"] for v in violations], expected)

    def test_real_job_loop_bad_name_correction_keeps_annotated_answer(self):
        from app.services import source_qa_service as qa
        frozen = freeze(question="重症CAP的诊断标准是什么？", actor="u", session_id="s",
                        context={"documents": [{"source_document_id": "d"}]},
                        history=[], scope={})
        turn = {"state": "accepted", "dispatch_context_json": {"source_qa": frozen,
                "runtime_run_id": "r"}, "client_message_id": "c"}
        target = SimpleNamespace(model_name="qwen3.8-27b", qwen36_thinking_mode="off",
            api_base="https://unused.invalid", task_name="default_agent_turn_v1",
            exact_route=True, resolved=SimpleNamespace(model_name="qwen3.8-27b", config_version="fixture", provider_id="fixture"))
        wrong = json.dumps({"kind": "answer", "body": "CURB-65评分[S3]。",
                            "completeness": "answered"}, ensure_ascii=False)
        outputs = iter([wrong, "{invalid"])
        async def fake_stream(*_args, **_kwargs):
            yield SimpleNamespace(type="text", data=next(outputs))
            yield SimpleNamespace(type="terminal_receipt", data={"stop_reason": "stop"})
        cm = MagicMock()
        cm.__enter__.return_value = MagicMock()
        def issue(_frozen, sources, _units):
            sources.update(self.sources)
        with patch.object(qa, "get_conn", return_value=cm), \
             patch.object(qa, "fetch_one", return_value=turn), \
             patch.object(qa, "execute"), patch.object(qa, "checkpoint"), \
             patch.object(qa, "revalidate"), \
             patch.object(qa, "retrieve", return_value=([], {"reads": []})), \
             patch.object(qa, "admit_units", side_effect=issue), \
             patch.object(qa, "model_sources", return_value=[]), \
             patch.object(qa, "finish") as finish, \
             patch("app.services.source_qa_service.resolve_source_qa_target", return_value=target), \
             patch("app.llm.chat_stream.stream_chat_completion_to_target", side_effect=fake_stream):
            result = asyncio.run(qa.run_source_qa_job({}, "turn"))
        self.assertEqual(result, {"completed": True})
        published = finish.call_args.args[2]
        self.assertIn("请核对", published["body"])
        self.assertEqual(published["name_citation_violations"][0]["refs"], ["S3"])
        self.assertEqual(published["source_ids"], ["S3"])


if __name__ == "__main__":
    unittest.main()
