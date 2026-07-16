from __future__ import annotations

import unittest

from app.services import document_distillation_scope as scope


class DocumentDistillationScopeCoverageTests(unittest.TestCase):
    def test_trusted_header_and_table_roles_override_heading_heuristics(self):
        packet = {
            "source_id": "source-1",
            "source_title": "表格共识",
            "blocks": [
                {
                    "block_id": "header-1",
                    "page_no": 1,
                    "locator": "page:1;item:0",
                    "text": "1 期刊页眉",
                    "role_hint": "header",
                },
                {
                    "block_id": "references",
                    "page_no": 3,
                    "locator": "page:3;item:0",
                    "text": "参考文献\n[1] 示例文献",
                    "role_hint": "body",
                },
                {
                    "block_id": "table-a-row-1",
                    "page_no": 1,
                    "locator": "table:table-a;row:1",
                    "text": "1 推荐左乙拉西坦",
                    "role_hint": "table_candidate",
                    "source_ref": {"table_id": "table-a", "row_id": "row-a-1", "row_index": 1},
                },
                {
                    "block_id": "table-a-row-2",
                    "page_no": 2,
                    "locator": "table:table-a;row:2",
                    "text": "2 避免丙戊酸",
                    "role_hint": "table_candidate",
                    "source_ref": {"table_id": "table-a", "row_id": "row-a-2", "row_index": 2},
                },
                {
                    "block_id": "table-b-row-1",
                    "page_no": 2,
                    "locator": "table:table-b;row:1",
                    "text": "1 监测血药浓度",
                    "role_hint": "table_candidate",
                    "source_ref": {"table_id": "table-b", "row_id": "row-b-1", "row_index": 1},
                },
            ],
        }
        structural_packet, structure_map = scope.build_structure_artifacts(packet)
        roles = {block["parent_page_block_id"]: block["source_role"] for block in structural_packet["blocks"]}
        self.assertEqual(roles["header-1"], "header")
        self.assertEqual(roles["references"], "bibliography")
        self.assertEqual(roles["table-a-row-1"], "table_candidate")
        self.assertEqual(roles["table-a-row-2"], "table_candidate")
        table_nodes = [node for node in structure_map["nodes"] if node["role"] == "table_candidate"]
        self.assertEqual(len(table_nodes), 2)
        self.assertEqual(sorted(len(node["structural_block_ids"]) for node in table_nodes), [1, 2])

    def test_numbered_body_sentence_is_not_promoted_to_section_boundary(self):
        text = "1 这是一条正文编号句，包含完整临床建议，不是章节标题。"
        packet = {
            "source_id": "doc-1",
            "source_title": "Guideline",
            "blocks": [{"block_id": "block-1", "page_no": 1, "locator": "page:1", "text": text}],
        }
        _structural, structure_map = scope.build_structure_artifacts(packet)
        self.assertEqual(len(structure_map["nodes"]), 1)
        self.assertEqual(structure_map["nodes"][0]["label"], "Page 1 body")

    def test_long_body_with_metadata_marker_is_not_wholly_excluded(self):
        text = "正文临床内容。" * 120 + "利益冲突声明见文末。"
        packet = {
            "source_id": "doc-1",
            "source_title": "Guideline",
            "blocks": [{"block_id": "block-1", "page_no": 1, "locator": "page:1", "text": text}],
        }
        _structural, structure_map = scope.build_structure_artifacts(packet)
        self.assertEqual(structure_map["nodes"][0]["role"], "explanatory_body")

    def test_metadata_block_does_not_poison_following_clinical_body(self):
        packet = {
            "source_id": "doc-1",
            "source_title": "Guideline",
            "blocks": [
                {
                    "block_id": "body-1",
                    "page_no": 1,
                    "order_index": 1,
                    "locator": "page:1;item:1",
                    "text": "初始单药治疗失败后可评估联合治疗。",
                },
                {
                    "block_id": "metadata-1",
                    "page_no": 1,
                    "order_index": 2,
                    "locator": "page:1;item:2",
                    "text": "通信作者：示例作者",
                },
                {
                    "block_id": "body-2",
                    "page_no": 1,
                    "order_index": 3,
                    "locator": "page:1;item:3",
                    "text": "妊娠或计划妊娠女性患者应优先评估单药治疗。",
                },
            ],
        }

        structural_packet, _structure_map = scope.build_structure_artifacts(packet)
        roles = {
            block["parent_page_block_id"]: block["source_role"]
            for block in structural_packet["blocks"]
        }

        self.assertEqual(roles["metadata-1"], "metadata")
        self.assertEqual(roles["body-2"], "explanatory_body")

    def test_document_order_uses_numeric_order_index_before_locator_text(self):
        packet = {
            "source_id": "doc-1",
            "source_title": "Guideline",
            "blocks": [
                {
                    "block_id": "later",
                    "page_no": 1,
                    "order_index": 10,
                    "locator": "page:1;item:10",
                    "text": "后出现的正文",
                },
                {
                    "block_id": "earlier",
                    "page_no": 1,
                    "order_index": 2,
                    "locator": "page:1;item:2",
                    "text": "先出现的正文",
                },
            ],
        }

        structural_packet, _structure_map = scope.build_structure_artifacts(packet)

        self.assertEqual(
            [block["parent_page_block_id"] for block in structural_packet["blocks"]],
            ["earlier", "later"],
        )

    def test_parser_section_heading_starts_new_eligible_body_node(self):
        packet = {
            "source_id": "doc-1",
            "source_title": "Guideline",
            "blocks": [
                {
                    "block_id": "heading",
                    "page_no": 2,
                    "order_index": 1,
                    "locator": "page:2;item:1",
                    "block_kind": "section_heading",
                    "text": "何时启动联合治疗",
                },
                {
                    "block_id": "body",
                    "page_no": 2,
                    "order_index": 2,
                    "locator": "page:2;item:2",
                    "text": "第1种药物部分有效且耐受良好时可考虑联合治疗。",
                },
            ],
        }

        structural_packet, structure_map = scope.build_structure_artifacts(packet)
        heading_node = next(node for node in structure_map["nodes"] if node["label"] == "何时启动联合治疗")
        roles = {
            block["parent_page_block_id"]: block["source_role"]
            for block in structural_packet["blocks"]
        }

        self.assertTrue(heading_node["eligible_for_distillation"])
        self.assertEqual(roles["body"], "explanatory_body")

    def test_exact_span_allows_nfkc_and_whitespace_but_returns_raw_text(self):
        raw = "剂量为 １０ mg，\n每日一次。"
        verified = scope.verify_evidence_span(raw, "剂量为 10 mg， 每日一次。")
        self.assertEqual(verified["quote_text"], raw)
        self.assertEqual(verified["quote_hash"], scope.sha256_uri(raw))

    def test_exact_span_rejects_paraphrase_ambiguity_and_overlong_quote(self):
        with self.assertRaisesRegex(ValueError, "evidence_span_not_exact"):
            scope.verify_evidence_span("应监测血药浓度。", "建议定期监测血药浓度。")
        with self.assertRaisesRegex(ValueError, "evidence_span_ambiguous"):
            scope.verify_evidence_span("应监测。再次应监测。", "应监测。")
        with self.assertRaisesRegex(ValueError, "evidence_span_too_long"):
            scope.verify_evidence_span("A" * 20, "A" * 20, max_quote_chars=10)

    def test_server_evidence_fragments_preserve_raw_pdf_line_breaks(self):
        block = {"block_id": "block-1", "text": "秘书\n组应监测。下一条建议。"}
        fragments = scope.build_evidence_fragments(block)
        self.assertEqual(fragments[0]["quote_text"], "秘书\n组应监测。")
        self.assertEqual(fragments[0]["quote_hash"], scope.sha256_uri("秘书\n组应监测。"))
        self.assertTrue(fragments[0]["evidence_span_id"].startswith("espan_"))

    def test_large_structure_node_is_split_into_bounded_child_units(self):
        text = "".join(f"第{index}条临床信息。" for index in range(20))
        block = {
            "block_id": "block-1",
            "text": text,
            "page_no": 1,
        }
        structural_packet = {"blocks": [block]}
        structure_map = {
            "structure_map_hash": "map-hash",
            "nodes": [
                {
                    "structure_node_id": "node-1",
                    "role": "recommendation",
                    "label": "推荐意见 1",
                    "eligible_for_distillation": True,
                    "structural_block_ids": ["block-1"],
                }
            ],
        }
        contract = {
            "scope_hash": "scope-hash",
            "structure_map_hash": "map-hash",
            "selected_structure_node_ids": ["node-1"],
        }
        units = scope.build_structure_units(
            {"source_file_sha256": "source", "prompt_version": "v1"},
            structural_packet,
            structure_map,
            contract,
        )
        self.assertGreater(len(units), 1)
        self.assertTrue(all(len(unit["evidence_fragment_ids"]) <= 6 for unit in units))
        self.assertEqual({unit["structure_node_id"] for unit in units}, {"node-1"})

        narrower_units = scope.build_structure_units(
            {
                "source_file_sha256": "source",
                "prompt_version": "v1",
                "structure_node_fragment_limits": {"node-1": 3},
            },
            structural_packet,
            structure_map,
            contract,
        )
        self.assertGreater(len(narrower_units), len(units))
        self.assertTrue(all(len(unit["evidence_fragment_ids"]) <= 3 for unit in narrower_units))

    def test_child_unit_exposes_only_blocks_backing_its_fragment_batch(self):
        structural_packet = {
            "blocks": [
                {"block_id": "block-1", "text": "第一条证据。", "page_no": 1},
                {"block_id": "block-2", "text": "第二条证据。", "page_no": 2},
            ]
        }
        structure_map = {
            "structure_map_hash": "map-hash",
            "nodes": [
                {
                    "structure_node_id": "node-1",
                    "role": "recommendation",
                    "label": "推荐",
                    "eligible_for_distillation": True,
                    "structural_block_ids": ["block-1", "block-2"],
                }
            ],
        }
        units = scope.build_structure_units(
            {
                "source_file_sha256": "source",
                "prompt_version": "v1",
                "structure_node_fragment_limits": {"node-1": 1},
            },
            structural_packet,
            structure_map,
            {
                "scope_hash": "scope-hash",
                "structure_map_hash": "map-hash",
                "selected_structure_node_ids": ["node-1"],
            },
        )
        self.assertEqual([unit["evidence_block_ids"] for unit in units], [["block-1"], ["block-2"]])
        self.assertEqual([unit["block_ids"] for unit in units], [["block-1"], ["block-2"]])

    def test_missing_recommendation_candidate_blocks_review(self):
        structure_map = {
            "structure_map_hash": "structure-hash",
            "metrics": {"clinical_question_count": 1, "numbered_recommendation_count": 1},
            "nodes": [
                {
                    "structure_node_id": "question",
                    "role": "clinical_question",
                    "eligible_for_distillation": False,
                },
                {
                    "structure_node_id": "recommendation",
                    "role": "recommendation",
                    "eligible_for_distillation": True,
                },
            ],
        }
        scope_contract = {
            "scope_hash": "scope-hash",
            "selected_structure_node_ids": ["recommendation"],
        }
        ledger = scope.build_coverage_ledger(structure_map, scope_contract, [], {})
        self.assertFalse(ledger["review_ready"])
        self.assertEqual(ledger["metrics"]["blocked_needs_human_count"], 1)
        self.assertEqual(ledger["metrics"]["numbered_recommendations_accounted"], 1)

    def test_complete_generic_document_can_be_review_ready_without_numbered_recommendations(self):
        structure_map = {
            "structure_map_hash": "structure-hash",
            "metrics": {"clinical_question_count": 0, "numbered_recommendation_count": 0},
            "nodes": [
                {
                    "structure_node_id": "body",
                    "role": "explanatory_body",
                    "eligible_for_distillation": True,
                }
            ],
        }
        scope_contract = {"scope_hash": "scope-hash", "selected_structure_node_ids": ["body"]}
        item = {"item_id": "item-1", "structure_node_id": "body", "source_refs": [{"quote_hash": "sha256:x"}]}
        ledger = scope.build_coverage_ledger(structure_map, scope_contract, [item], {"body": {"model_call_ids": ["call-1"]}})
        self.assertTrue(ledger["review_ready"])
        self.assertEqual(ledger["metrics"]["numbered_recommendations_detected"], 0)

    def test_resolution_accepts_only_server_proposed_boundaries(self):
        structure_map = {
            "structure_map_hash": "structure-hash",
            "nodes": [
                {
                    "structure_node_id": "node-1",
                    "candidate_boundary_ids": ["boundary-1"],
                }
            ],
        }
        contract = {"scope_hash": "scope-hash"}
        with self.assertRaisesRegex(ValueError, "resolution_boundary_unknown"):
            scope.validate_resolution_payload(
                structure_map,
                contract,
                {
                    "expected_structure_map_hash": "structure-hash",
                    "expected_scope_hash": "scope-hash",
                    "decisions": [
                        {
                            "structure_node_id": "node-1",
                            "action": "confirm_boundary",
                            "candidate_boundary_id": "arbitrary-offset",
                        }
                    ],
                },
                reviewer_id="user",
                reviewed_at="now",
            )


if __name__ == "__main__":
    unittest.main()
