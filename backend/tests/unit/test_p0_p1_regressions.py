from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class P0P1RegressionTests(unittest.TestCase):
    def test_issue_not_downgraded_when_reasoning_contains_unreasonable(self) -> None:
        from app.graph.nodes.finding_postprocess import postprocess_findings

        finding = {
            "finding_id": "f-1",
            "finding_type": "issue",
            "risk_level": "high",
            "reasoning_path": "病历显示阿司匹林100mg持续使用，当前判定不合理，存在出血风险。",
            "recommendation": "建议立即复核并调整方案。",
            "trigger_conditions": {
                "requires_medication": True,
                "title": "抗栓核查",
                "dedupe_key": "k1",
                "target_medications": ["阿司匹林"],
                "evidence_spans": ["阿司匹林100mg每日一次"],
            },
        }

        out = postprocess_findings([finding])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["finding_type"], "issue")
        self.assertEqual(out[0]["risk_level"], "high")

    @patch("app.services.kb_service.fetch_all")
    def test_bound_doc_ids_scope_uses_global_or_selected(self, mock_fetch_all) -> None:
        from app.services.kb_service import list_bound_doc_ids_for_skills

        mock_fetch_all.return_value = [
            {"doc_id": "d1", "created_at": "2026-02-25T00:00:00Z"},
            {"doc_id": "d2", "created_at": "2026-02-24T00:00:00Z"},
            {"doc_id": "d1", "created_at": "2026-02-23T00:00:00Z"},
        ]

        out = list_bound_doc_ids_for_skills(object(), ["skill-1"], include_all_bound=False)
        self.assertEqual(out, ["d1", "d2"])

        sql = mock_fetch_all.call_args[0][1]
        params = mock_fetch_all.call_args[0][2]
        self.assertIn("binding_scope = 'global' OR skb.skill_id IN", sql)
        self.assertEqual(params, ("skill-1",))

    @patch("app.services.kb_service.fetch_all")
    def test_bound_doc_ids_all_bound_fallback_uses_unscoped_query(self, mock_fetch_all) -> None:
        from app.services.kb_service import list_bound_doc_ids_for_skills

        mock_fetch_all.return_value = [{"doc_id": "d9", "created_at": "2026-02-25T00:00:00Z"}]
        out = list_bound_doc_ids_for_skills(object(), ["skill-1"], include_all_bound=True)
        self.assertEqual(out, ["d9"])

        sql = mock_fetch_all.call_args[0][1]
        params = mock_fetch_all.call_args[0][2]
        self.assertIn("WHERE (1=1)", sql)
        self.assertEqual(params, tuple())

    def test_normalize_rules_supports_imported_check_condition_action_fields(self) -> None:
        from app.graph.nodes.load_skill_version import normalize_rules

        rules = [
            {
                "id": "md_rule_1",
                "check": "抗栓治疗核查",
                "condition": "缺血性卒中患者需评估抗血小板适应证",
                "action": "结合出血风险给出调整建议",
                "severity": "high",
            },
            {
                "id": "md_rule_2",
                "check": "信息完整性核查",
                "condition": "请核对年龄 性别 NIHSS",
                "action": "补充缺失信息",
            },
        ]

        out = normalize_rules(rules)

        self.assertEqual(out[0]["rule_id"], "md_rule_1")
        self.assertEqual(out[0]["checkpoint"], "抗栓治疗核查")
        self.assertIn("指南 推荐", out[0]["retrieval_query_template"])
        self.assertTrue(out[0].get("requires_medication"))
        self.assertFalse(out[1].get("emits_finding", True))

    def test_query_term_cleanup_and_medication_extract(self) -> None:
        from app.graph.nodes.retrieve_evidence import _extract_medication_name, _normalize_query_terms

        terms = _normalize_query_terms(
            ["md_import_rule", "rule_id", "skill", "阿司匹林", "抗血小板", "condition", "指南 推荐"],
            max_items=20,
            max_term_len=40,
        )
        self.assertIn("阿司匹林", terms)
        self.assertIn("抗血小板", terms)
        self.assertNotIn("md_import_rule", terms)
        self.assertNotIn("skill", terms)

        med = _extract_medication_name(
            {
                "trigger_conditions": {
                    "target_medications": ["氯吡格雷", "阿司匹林"],
                    "title": "抗栓核查",
                }
            }
        )
        self.assertEqual(med, "氯吡格雷")

    def test_kb_noise_filter_drops_author_style_chunks(self) -> None:
        from app.graph.nodes.retrieve_evidence import _filter_noisy_kb_hits

        hits = [
            {"chunk_id": "c1", "_evidence_source": "case", "text": "医嘱：阿司匹林100mg qd", "_adjusted_score": 1.2},
            {
                "chunk_id": "k1",
                "_evidence_source": "kb",
                "text": "Smith John, Brown Alice, White Bob, Green Carol, Black David. Journal Vol. 12 Issue 3.",
                "_adjusted_score": 1.1,
            },
            {"chunk_id": "k2", "_evidence_source": "kb", "text": "指南推荐抗血小板用于缺血性卒中二级预防。", "_adjusted_score": 1.0},
        ]

        filtered, removed = _filter_noisy_kb_hits(hits)
        ids = [item["chunk_id"] for item in filtered]
        self.assertEqual(removed, 1)
        self.assertIn("c1", ids)
        self.assertIn("k2", ids)
        self.assertNotIn("k1", ids)


if __name__ == "__main__":
    unittest.main()
