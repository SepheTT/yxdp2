"""Frozen schema_version=1 contract snapshot for the thirteen V2 nodes.

The expected values below are transcribed from
``tasks/workflow-v2-node-contract-and-rag-wiring-freeze-2026-08-07.md`` §2.
Any drift between that contract, the registry and the member-safe catalog must
fail here rather than surface as an invented field at implementation time.
"""

from __future__ import annotations

import unittest

from app.services.general_workflow_v2_registry import NODE_SPECS, build_safe_node_catalog

CONTRACT_SNAPSHOT: dict[str, dict] = {
    "start_input": {
        "user_label": "开始",
        "category": "input",
        "config_keys": ["fields"],
        "required_config_keys": ["fields"],
        "input_ports": [],
        "output_ports": ["default"],
        "output_schema": [],
        "output_resolution": "start_fields",
        "side_effect": "none",
        "supports_sample_test": True,
        "retryable_error_codes": [],
        "error_codes": ["workflow_input_invalid", "workflow_input_file_unreadable"],
    },
    "document_extract": {
        "user_label": "读取文档",
        "category": "document",
        "config_keys": ["file_ref", "input_mode"],
        "required_config_keys": ["file_ref", "input_mode"],
        "input_ports": ["control"],
        "output_ports": ["default"],
        "output_schema": [],
        "output_resolution": "extract_mode",
        "side_effect": "read",
        "supports_sample_test": True,
        "retryable_error_codes": [],
        "error_codes": [
            "workflow_document_unreadable",
            "workflow_document_not_parsed",
            "workflow_document_extract_failed",
        ],
    },
    "grounded_structure_extract": {
        "user_label": "结构化事实抽取",
        "category": "document",
        "config_keys": ["file_ref", "schema_ref", "scope", "exact_only"],
        "required_config_keys": ["file_ref", "schema_ref", "scope", "exact_only"],
        "input_ports": ["control"],
        "output_ports": ["default"],
        "output_schema": [
            {"key": "object", "type": "object", "nullable": False, "user_label": "结构化结果"},
            {"key": "records", "type": "list<object>", "nullable": False, "user_label": "事实记录"},
            {"key": "source_refs", "type": "list<text>", "nullable": False, "user_label": "可引用的来源"},
            {"key": "coverage", "type": "object", "nullable": False, "user_label": "抽取覆盖"},
            {"key": "unresolved", "type": "list<object>", "nullable": False, "user_label": "待处理项"},
        ],
        "output_resolution": "static",
        "side_effect": "read",
        "supports_sample_test": True,
        "retryable_error_codes": ["workflow_grounded_extraction_unavailable"],
        "error_codes": [
            "workflow_grounded_extraction_invalid",
            "workflow_grounded_extraction_unavailable",
            "workflow_grounded_extraction_budget_exceeded",
            "workflow_grounded_extraction_failed",
        ],
    },
    "knowledge_retrieval": {
        "user_label": "知识检索",
        "category": "knowledge",
        "config_keys": ["query_ref", "scope_refs"],
        "required_config_keys": ["query_ref", "scope_refs"],
        "input_ports": ["control"],
        "output_ports": ["default"],
        "output_schema": [
            {"key": "text", "type": "text", "nullable": False, "user_label": "文本内容"},
            {"key": "hits", "type": "list<object>", "nullable": False, "user_label": "找到的资料"},
            {"key": "source_refs", "type": "list<text>", "nullable": False, "user_label": "可引用的来源"},
        ],
        "output_resolution": "static",
        "side_effect": "read",
        "supports_sample_test": True,
        "retryable_error_codes": ["workflow_retrieval_unavailable"],
        "error_codes": [
            "workflow_knowledge_scope_empty",
            "workflow_knowledge_unreadable",
            "workflow_knowledge_not_indexed",
            "workflow_retrieval_unavailable",
            "workflow_retrieval_failed",
        ],
    },
    "llm": {
        "user_label": "生成或判断",
        "category": "generate",
        "config_keys": ["prompt_template", "inputs", "output", "generation"],
        "required_config_keys": ["prompt_template", "inputs", "output", "generation"],
        "input_ports": ["control"],
        "output_ports": ["default"],
        "output_schema": [],
        "output_resolution": "llm_mode",
        "side_effect": "none",
        "supports_sample_test": True,
        "retryable_error_codes": ["workflow_llm_failed"],
        "error_codes": [
            "workflow_llm_route_unavailable",
            "workflow_llm_failed",
            "workflow_llm_output_invalid",
            "workflow_llm_source_ref_invalid",
        ],
    },
    "template_transform": {
        "user_label": "组合内容",
        "category": "content",
        "config_keys": ["template", "inputs"],
        "required_config_keys": ["template", "inputs"],
        "input_ports": ["control"],
        "output_ports": ["default"],
        "output_schema": [{"key": "text", "type": "text", "nullable": False, "user_label": "文本内容"}],
        "output_resolution": "static",
        "side_effect": "none",
        "supports_sample_test": True,
        "retryable_error_codes": [],
        "error_codes": ["workflow_template_invalid", "workflow_template_value_missing"],
    },
    "list_operator": {
        "user_label": "处理列表",
        "category": "content",
        "config_keys": ["list_ref", "filter", "sort", "slice", "unique_by"],
        "required_config_keys": ["list_ref"],
        "input_ports": ["control"],
        "output_ports": ["default"],
        "output_schema": [],
        "output_resolution": "list_element",
        "side_effect": "none",
        "supports_sample_test": True,
        "retryable_error_codes": [],
        "error_codes": [
            "workflow_list_input_invalid",
            "workflow_list_rule_invalid",
            "workflow_list_value_missing",
        ],
    },
    "skill": {
        "user_label": "调用能力",
        "category": "capability",
        "config_keys": ["skill_id", "skill_version_id", "input_mapping", "input_encoding"],
        "required_config_keys": ["skill_id", "input_mapping"],
        "input_ports": ["control"],
        "output_ports": ["default"],
        "output_schema": [
            {"key": "text", "type": "text", "nullable": True, "user_label": "文本内容"},
            {"key": "object", "type": "object", "nullable": True, "user_label": "结构化结果"},
            {"key": "artifacts", "type": "list<artifact>", "nullable": False, "user_label": "生成的文件"},
            {"key": "source_refs", "type": "list<text>", "nullable": False, "user_label": "可引用的来源"},
        ],
        "output_resolution": "static",
        "side_effect": "read",
        "supports_sample_test": True,
        "retryable_error_codes": [],
        "error_codes": [
            "workflow_skill_unavailable",
            "workflow_skill_version_drift",
            "workflow_skill_input_invalid",
            "workflow_skill_run_failed",
            "workflow_skill_source_invalid",
        ],
    },
    "condition": {
        "user_label": "条件判断",
        "category": "control",
        "config_keys": ["left_ref", "cases", "else_label"],
        "required_config_keys": ["left_ref", "cases", "else_label"],
        "input_ports": ["control"],
        "output_ports": ["else"],
        "output_schema": [
            {"key": "matched_case", "type": "text", "nullable": False, "user_label": "命中的分支"},
            {"key": "matched", "type": "boolean", "nullable": False, "user_label": "是否命中"},
        ],
        "output_resolution": "static",
        "side_effect": "none",
        "supports_sample_test": True,
        "retryable_error_codes": [],
        "error_codes": [
            "workflow_condition_input_missing",
            "workflow_condition_type_mismatch",
            "workflow_condition_invalid",
        ],
    },
    "merge": {
        "user_label": "汇总分支",
        "category": "control",
        "config_keys": ["mode", "inputs"],
        "required_config_keys": ["mode", "inputs"],
        "input_ports": ["control"],
        "output_ports": ["default"],
        "output_schema": [],
        "output_resolution": "merge_mode",
        "side_effect": "none",
        "supports_sample_test": True,
        "retryable_error_codes": [],
        "error_codes": [
            "workflow_merge_invalid",
            "workflow_merge_no_active_input",
            "workflow_merge_multiple_active_inputs",
            "workflow_merge_upstream_failed",
        ],
    },
    "iteration": {
        "user_label": "逐项处理",
        "category": "control",
        "config_keys": ["items_ref", "max_concurrency", "body"],
        "required_config_keys": ["items_ref", "max_concurrency", "body"],
        "input_ports": ["control"],
        "output_ports": ["default"],
        "output_schema": [],
        "output_resolution": "iteration_element",
        "side_effect": "none",
        "supports_sample_test": True,
        "retryable_error_codes": [],
        "error_codes": [
            "workflow_iteration_input_invalid",
            "workflow_iteration_limit_exceeded",
            "workflow_iteration_body_invalid",
            "workflow_iteration_item_failed",
        ],
    },
    "external_action": {
        "user_label": "获取外部数据或写入外部系统",
        "category": "external",
        "config_keys": ["connection_id", "operation_id", "effect", "input_mapping"],
        "required_config_keys": ["connection_id", "operation_id", "effect", "input_mapping"],
        "input_ports": ["control"],
        "output_ports": ["default"],
        "output_schema": [
            {"key": "data", "type": "object", "nullable": False, "user_label": "返回的数据"},
            {"key": "status", "type": "text", "nullable": False, "user_label": "执行结果"},
            {"key": "operation_record", "type": "object", "nullable": False, "user_label": "操作记录"},
        ],
        "output_resolution": "static",
        "side_effect": "write",
        "supports_sample_test": True,
        "retryable_error_codes": [],
        "error_codes": [],
    },
    "output": {
        "user_label": "输出",
        "category": "output",
        "config_keys": ["fields"],
        "required_config_keys": ["fields"],
        "input_ports": ["control"],
        "output_ports": [],
        "output_schema": [],
        "output_resolution": "static",
        "side_effect": "none",
        "supports_sample_test": False,
        "retryable_error_codes": [],
        "error_codes": [
            "workflow_output_missing",
            "workflow_output_type_invalid",
            "workflow_output_source_invalid",
        ],
    },
}


CONTRACT_SNAPSHOT.update({
    'document_prepare': {'user_label': '准备文档章节对象', 'category': 'material',
        'config_keys': [], 'required_config_keys': [], 'input_ports': ['control'], 'output_ports': ['default'],
        'output_schema': [{'key': 'items', 'type': 'list<object>', 'nullable': False, 'user_label': '条目列表'}],
        'output_resolution': 'static', 'side_effect': 'read', 'supports_sample_test': True,
        'retryable_error_codes': [], 'error_codes': ['document_section_identity_drift']},
    'document_merge': {'user_label': '汇总章节整理表格', 'category': 'material',
        'config_keys': ['items_ref'], 'required_config_keys': ['items_ref'], 'input_ports': ['control'], 'output_ports': ['default'],
        'output_schema': [{'key': 'object', 'type': 'object', 'nullable': False, 'user_label': '结构化结果'}],
        'output_resolution': 'static', 'side_effect': 'read', 'supports_sample_test': True,
        'retryable_error_codes': [], 'error_codes': ['document_section_identity_drift']},
    'table_prepare': {'user_label': '表格输入与分组', 'category': 'material',
        'config_keys': ['file_ref', 'mapping_ref', 'mode'], 'required_config_keys': ['file_ref', 'mapping_ref'],
        'input_ports': ['control'], 'output_ports': ['default'],
        'output_schema': [{'key': 'items', 'type': 'list<object>', 'nullable': False, 'user_label': '条目列表'},
                          {'key': 'preview', 'type': 'object', 'nullable': False, 'user_label': '结果'}],
        'output_resolution': 'static', 'side_effect': 'read', 'supports_sample_test': True,
        'retryable_error_codes': [], 'error_codes': ['workflow_table_input_invalid', 'workflow_table_freeze_drift']},
    'table_review_result': {'user_label': '展示子结果', 'category': 'transform',
        'config_keys': ['mode', 'prescription_ref', 'result_format', 'result_ref', 'review_mode'], 'required_config_keys': ['prescription_ref', 'result_ref'],
        'input_ports': ['control'], 'output_ports': ['default'],
        'output_schema': [{'key': 'object', 'type': 'object', 'nullable': False, 'user_label': '结构化结果'}],
        'output_resolution': 'static', 'side_effect': 'none', 'supports_sample_test': True,
        'retryable_error_codes': [], 'error_codes': ['workflow_table_input_invalid', 'workflow_table_freeze_drift']},
})


class TestNodeContractSnapshots(unittest.TestCase):
    def test_snapshot_covers_every_node_type(self) -> None:
        self.assertEqual(set(CONTRACT_SNAPSHOT), set(NODE_SPECS))

    def test_registry_matches_the_frozen_contract(self) -> None:
        for node_type, expected in CONTRACT_SNAPSHOT.items():
            spec = NODE_SPECS[node_type]
            with self.subTest(node_type=node_type):
                actual = {
                    "user_label": spec.user_label,
                    "category": spec.category,
                    "config_keys": sorted(spec.config_keys),
                    "required_config_keys": sorted(spec.required_config_keys),
                    "input_ports": list(spec.input_ports),
                    "output_ports": list(spec.output_ports),
                    "output_schema": [item.as_dict() for item in spec.output_schema],
                    "output_resolution": spec.output_resolution,
                    "side_effect": spec.side_effect,
                    "supports_sample_test": spec.supports_sample_test,
                    "retryable_error_codes": list(spec.retryable_error_codes),
                    "error_codes": list(spec.error_codes),
                }
                self.assertEqual(
                    actual,
                    {
                        **expected,
                        "config_keys": sorted(expected["config_keys"]),
                        "required_config_keys": sorted(expected["required_config_keys"]),
                    },
                )

    def test_safe_catalog_matches_the_same_contract(self) -> None:
        catalog = {item["type"]: item for item in build_safe_node_catalog()["nodes"]}
        self.assertEqual(set(catalog), set(CONTRACT_SNAPSHOT))
        for node_type, expected in CONTRACT_SNAPSHOT.items():
            item = catalog[node_type]
            with self.subTest(node_type=node_type):
                self.assertEqual(item["user_label"], expected["user_label"])
                self.assertEqual(item["category"], expected["category"])
                self.assertEqual(item["input_ports"], expected["input_ports"])
                self.assertEqual(item["output_ports"], expected["output_ports"])
                self.assertEqual(item["output_schema"], expected["output_schema"])
                self.assertEqual(item["error_codes"], expected["error_codes"])
                self.assertEqual(item["retryable_error_codes"], expected["retryable_error_codes"])
                self.assertEqual(item["side_effect"], expected["side_effect"])
                self.assertEqual(item["supports_sample_test"], expected["supports_sample_test"])
                self.assertEqual(sorted(item["config_schema"]["fields"]), sorted(expected["config_keys"]))

    def test_only_condition_owns_dynamic_control_ports(self) -> None:
        dynamic = {node_type for node_type, spec in NODE_SPECS.items() if spec.dynamic_output_ports}
        self.assertEqual(dynamic, {"condition"})

    def test_only_external_action_derives_its_effect_from_config(self) -> None:
        from_config = {node_type for node_type, spec in NODE_SPECS.items() if spec.side_effect_from_config}
        self.assertEqual(from_config, {"external_action"})


if __name__ == "__main__":
    unittest.main()
