"""Runtime semantics of required section roles (role-wise AND, Phase E).

Guarantees:
  - _select_sections reports which required roles weren't covered by any
    section, carrying both semantic_role and display_name so the caller can
    write a doctor-readable rationale.
  - When a reasoning unit has unmet required section roles, its checkpoints
    resolve to `insufficient` without firing the LLM.
"""
from __future__ import annotations

import unittest
from unittest.mock import patch

from app.graph.nodes.run_reasoning_units import (
    _select_sections,
    execute_review_unit_standalone,
)


def _orders_only_sections() -> list[dict]:
    return [
        {"section_type": "医嘱单", "text": "阿司匹林 100mg qd"},
    ]


def _role_map() -> dict[str, list[str]]:
    # Mirror the real inpatient_cn_base_v1 preset well enough for these tests
    return {
        "医嘱单": ["orders"],
        "病程记录": ["daily_progress_note"],
        "出院记录": ["discharge_summary"],
        "护理记录": ["nursing_note"],
        "检查检验报告": ["diagnostic_report"],
    }


class SelectSectionsMissingRolesTests(unittest.TestCase):
    def test_returns_missing_required_role_with_display_name(self):
        """必看 role 在 section_files 里没有对应段时，应出现在 missing 列表里。"""
        unit = {
            "unit_id": "u1",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
                {"by": "semantic_role", "values": ["daily_progress_note"], "required": True, "display_name": "病程记录"},
            ],
        }
        result = _select_sections(unit, _orders_only_sections(), _role_map())

        # 新返回形状：(text, ids, missing_required_roles)
        self.assertEqual(len(result), 3, f"expected 3-tuple, got {result}")
        text, ids, missing = result

        # 医嘱单命中
        self.assertIn("阿司匹林", text)

        # 病程记录缺失，必须带 semantic_role + 原始中文名
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["semantic_role"], "daily_progress_note")
        self.assertEqual(missing[0]["display_name"], "病程记录")

    def test_all_required_roles_present_returns_empty_missing(self):
        unit = {
            "unit_id": "u1",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
            ],
        }
        _text, _ids, missing = _select_sections(unit, _orders_only_sections(), _role_map())
        self.assertEqual(missing, [])

    def test_optional_role_missing_is_not_reported(self):
        """参考 role 没命中不计入 missing — 参考只是加分项。"""
        unit = {
            "unit_id": "u1",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
                {"by": "semantic_role", "values": ["diagnostic_report"], "required": False, "display_name": "影像报告"},
            ],
        }
        _text, _ids, missing = _select_sections(unit, _orders_only_sections(), _role_map())
        self.assertEqual(missing, [])


class ExecuteReviewUnitMissingRolesTests(unittest.TestCase):
    def _unit(self) -> dict:
        return {
            "unit_id": "抗栓主线",
            "unit_name": "抗栓主线单元",
            "unit_type": "review",
            "task_template": "请只判断一个问题：抗栓主线是否合理",
            "section_selectors": [
                {"by": "semantic_role", "values": ["orders"], "required": True, "display_name": "医嘱单"},
                {"by": "semantic_role", "values": ["daily_progress_note"], "required": True, "display_name": "病程记录"},
            ],
            "fact_selectors": [],
            "checkpoints": [
                {"id": "CL-01", "check": "抗栓主线是否与病因匹配", "severity": "需关注"},
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }

    def test_missing_required_role_produces_insufficient_without_calling_llm(self):
        """缺 required role → 直接 insufficient，不跑 LLM，rationale 带中文 + 英文 role。"""
        unit = self._unit()

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            findings, outcomes, llm_events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=_orders_only_sections(),  # missing daily_progress_note
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="卒中住院药学点评",
                logic_notes="",
                review_type="clinical_review",
                state={},
                settings=object(),
                total_units=1,
            )

            mock_llm.assert_not_called()

        # 每个 checkpoint 必须各产出一条 insufficient outcome
        self.assertEqual(len(outcomes), 1)
        o = outcomes[0]
        self.assertEqual(o["status"], "insufficient")
        self.assertEqual(o["source"], "completion_policy")
        # rationale 必须同时包含中文原名和 semantic_role，方便医生/作者回看
        self.assertIn("病程记录", o["rationale"])
        self.assertIn("daily_progress_note", o["rationale"])
        # missing_required_inputs 里也要挂上，下游统计用
        self.assertTrue(
            any("daily_progress_note" in str(m) or "病程记录" in str(m)
                for m in o.get("missing_required_inputs") or []),
            f"missing_required_inputs should flag the unmet role, got {o.get('missing_required_inputs')}",
        )

    def test_all_required_roles_present_still_runs_llm(self):
        """所有必看 role 都命中时，不应被这个短路挡住。"""
        unit = self._unit()
        sections = [
            {"section_type": "医嘱单", "text": "阿司匹林 100mg qd"},
            {"section_type": "病程记录", "text": "患者生命体征稳定"},
        ]

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            mock_llm.return_value = (
                '{"results":[{"id":"CL-01","result":"pass","reasoning":"ok","recommendation":""}]}',
                {"parse_ok": True, "checkpoint_ids": ["CL-01"], "batch_id": "1/1"},
            )
            _findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="",
                logic_notes="",
                review_type="clinical_review",
                state={},
                settings=object(),
                total_units=1,
            )
            mock_llm.assert_called()


if __name__ == "__main__":
    unittest.main()
