from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi import HTTPException

from app.api.v1.review_artifacts import (
    _merge_editable_content_json,
    _validate_content_json,
    render_artifact_markdown,
)
from app.graph.nodes.generate_artifact_from_blueprint import generate_artifact_from_blueprint
from app.skill_runtime.blueprints import BLUEPRINT_REGISTRY


class _FakeLLM:
    def __init__(self, content_json: dict):
        self.content_json = content_json

    def call_structured(self, **_kwargs):
        return {"content_json": self.content_json}, {"model_name": "unit-test-model"}


class ArtifactFirstV0Tests(unittest.TestCase):
    def _valid_artifact_content(self) -> dict:
        return {
            "_meta": {
                "blueprint_id": "inpatient_medication_record",
                "blueprint_version": 1,
                "generated_at": "2026-05-06T01:02:03Z",
                "model_name": "unit-test-model",
                "source_case_id": "case-1",
                "source_run_id": "run-1",
                "source_case_skill_run_id": "csr-1",
            },
            "sections": [
                {
                    "section_id": "summary",
                    "block_type": "narrative",
                    "title": "摘要",
                    "data": {"text": "ok"},
                }
            ],
        }

    def test_blueprint_registry_has_v0_products(self):
        self.assertIn("inpatient_medication_record", BLUEPRINT_REGISTRY)
        self.assertIn("medication_review_report", BLUEPRINT_REGISTRY)
        self.assertIn("treatment_plan_assessment", BLUEPRINT_REGISTRY)
        self.assertIn("medication_reconciliation", BLUEPRINT_REGISTRY)
        for blueprint in BLUEPRINT_REGISTRY.values():
            self.assertEqual(blueprint["blueprint_id"], blueprint["artifact_kind"])
            self.assertGreaterEqual(len(blueprint.get("sections") or []), 1)
            for section in blueprint["sections"]:
                self.assertTrue(section.get("section_id"))
                self.assertTrue(section.get("title"))
                self.assertTrue(section.get("block_type"))

    def test_generate_artifact_from_blueprint_writes_platform_document_output(self):
        blueprint = BLUEPRINT_REGISTRY["inpatient_medication_record"]
        generated = {
            "sections": [
                {
                    "section_id": item["section_id"],
                    "block_type": item["block_type"],
                    "title": item["title"],
                    "data": {"text": "ok"} if item["block_type"] == "narrative" else {},
                }
                for item in blueprint["sections"]
            ]
        }
        state = {
            "run_id": "run-1",
            "case_id": "case-1",
            "current_case_skill_run_id": "csr-1",
            "review_types": ["medication_analysis_case_review"],
            "skill_meta_bundle": {
                "medication_analysis_case_review": {
                    "skill_id": "skill-1",
                    "output_object_types": ["review_artifact"],
                }
            },
            "skill_authoring_bundle": {
                "medication_analysis_case_review": {"artifact_blueprint": blueprint}
            },
            "patient_facts": {},
            "parsed_text": "测试病历文本",
        }
        with patch(
            "app.graph.nodes.generate_artifact_from_blueprint.get_llm_client",
            return_value=_FakeLLM(generated),
        ):
            result = generate_artifact_from_blueprint(state)
        outputs = result.get("platform_document_outputs") or []
        self.assertEqual(len(outputs), 1)
        self.assertEqual(outputs[0]["artifact_kind"], "inpatient_medication_record")
        self.assertFalse(outputs[0].get("error"))
        self.assertEqual(result["report"]["final_outcome"], "normal")
        content = outputs[0]["output"]
        self.assertEqual(content["_meta"]["source_case_skill_run_id"], "csr-1")
        self.assertEqual(len(content["sections"]), len(blueprint["sections"]))

    def test_review_artifact_content_meta_fields_must_be_non_empty(self):
        content = self._valid_artifact_content()
        content["_meta"]["source_case_skill_run_id"] = ""

        with self.assertRaises(HTTPException) as raised:
            _validate_content_json(content)

        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(raised.exception.detail["code"], "empty_meta_fields")
        self.assertIn("source_case_skill_run_id", raised.exception.detail["fields"])

    def test_review_artifact_section_title_must_be_non_empty(self):
        content = self._valid_artifact_content()
        content["sections"][0]["title"] = " "

        with self.assertRaises(HTTPException) as raised:
            _validate_content_json(content)

        self.assertEqual(raised.exception.status_code, 422)
        self.assertIn("sections[0].title must be non-empty", str(raised.exception.detail))

    def test_review_artifact_patch_preserves_generated_at_and_adds_last_edited_at(self):
        old_content = self._valid_artifact_content()
        new_content = self._valid_artifact_content()
        new_content["_meta"]["generated_at"] = "2099-01-01T00:00:00Z"
        new_content["sections"][0]["data"] = {"text": "edited"}

        merged = _merge_editable_content_json(
            old_content=old_content,
            new_content=new_content,
            edited_at="2026-05-06T02:03:04Z",
        )

        self.assertEqual(merged["_meta"]["generated_at"], "2026-05-06T01:02:03Z")
        self.assertEqual(merged["_meta"]["last_edited_at"], "2026-05-06T02:03:04Z")
        self.assertEqual(merged["sections"][0]["data"]["text"], "edited")

    def test_review_artifact_patch_rejects_immutable_meta_changes(self):
        old_content = self._valid_artifact_content()
        new_content = self._valid_artifact_content()
        new_content["_meta"]["blueprint_id"] = "other_blueprint"

        with self.assertRaises(HTTPException) as raised:
            _merge_editable_content_json(
                old_content=old_content,
                new_content=new_content,
                edited_at="2026-05-06T02:03:04Z",
            )

        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(raised.exception.detail["code"], "blueprint_id_immutable")
        self.assertEqual(raised.exception.detail["field"], "blueprint_id")

    def test_artifact_markdown_renderer_handles_table_sections(self):
        markdown = render_artifact_markdown(
            {
                "artifact_id": "a1",
                "artifact_kind": "inpatient_medication_record",
                "title": "住院药历",
                "content_json": {
                    "_meta": {},
                    "_warnings": [],
                    "sections": [
                        {
                            "section_id": "medication_timeline",
                            "block_type": "table",
                            "title": "住院用药时间轴",
                            "data": {"rows": [{"time": "D1", "medication": "阿司匹林"}]},
                        }
                    ],
                },
            }
        )
        self.assertIn("# 住院药历", markdown)
        self.assertIn("| time | medication |", markdown)
        self.assertIn("| D1 | 阿司匹林 |", markdown)


if __name__ == "__main__":
    unittest.main()
