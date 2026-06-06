import unittest


class ChartQc0603LlmSchemaToleranceTests(unittest.TestCase):
    def test_review_evidence_ref_accepts_common_source_kind_aliases(self):
        from app.llm.structured_output import ChartQc0603ReviewResult

        parsed = ChartQc0603ReviewResult.model_validate(
            {
                "results": [
                    {
                        "code": "2.2.3",
                        "status": "pass",
                        "summary": "符合",
                        "reasoning": "已找到上级医师查房计划。",
                        "evidence_refs": [
                            {
                                "source_kin": "document",
                                "document_id": "doc_0005",
                                "quote_text": "上级医师查房后拟继续当前治疗。",
                            },
                            {
                                "sourceKind": "inventory",
                                "inventoryLabel": "出院记录",
                            },
                        ],
                    }
                ]
            }
        ).model_dump()

        refs = parsed["results"][0]["evidence_refs"]
        self.assertEqual(refs[0]["source_kind"], "document_quote")
        self.assertEqual(refs[0]["doc_id"], "doc_0005")
        self.assertEqual(refs[0]["quote"], "上级医师查房后拟继续当前治疗。")
        self.assertEqual(refs[1]["source_kind"], "medical_record_map")
        self.assertEqual(refs[1]["inventory_label"], "出院记录")

    def test_chart_qc_0603_schema_fallback_does_not_claim_mock_mode(self):
        from app.llm.client import LLMClient

        client = object.__new__(LLMClient)
        fallback = client._schema_validation_fallback_response(
            "chart_qc_0603_review",
            {"rules": [{"code": "2.2.3"}, {"rule_code": "3.1.2"}]},
        )

        self.assertIsNotNone(fallback)
        summaries = [item["summary"] for item in fallback["results"]]
        self.assertEqual([item["code"] for item in fallback["results"]], ["2.2.3", "3.1.2"])
        self.assertTrue(all("mock mode" not in summary for summary in summaries))
        self.assertTrue(all(item["status"] == "review_needed" for item in fallback["results"]))


if __name__ == "__main__":
    unittest.main()
