from __future__ import annotations

import json
import os
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.blueprint.validator import validate_compiled_schema
from app.core.config import get_settings
from app.core.database import execute, fetch_one, get_conn, init_db, utc_now_iso
from app.services.skill_normalizer.models import SourceSpec
from app.services.skill_normalizer.pipeline import preview_draft


class TestNormalizerToCompilePipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._orig_llm_mock_mode = os.environ.get("LLM_MOCK_MODE")
        os.environ["LLM_MOCK_MODE"] = "true"
        get_settings.cache_clear()
        init_db()

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._orig_llm_mock_mode is None:
            os.environ.pop("LLM_MOCK_MODE", None)
        else:
            os.environ["LLM_MOCK_MODE"] = cls._orig_llm_mock_mode
        get_settings.cache_clear()

    def _insert_ready_doc(self, conn, *, title: str = "指南草案") -> str:
        doc_id = str(uuid.uuid4())
        chunk_id = str(uuid.uuid4())
        now = utc_now_iso()
        execute(
            conn,
            """
            INSERT INTO kb_documents(
              doc_id, doc_title, doc_type, upload_status, parse_status, index_status,
              created_at, is_searchable, kb_tier, visibility_scope
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE, %s, %s)
            """,
            (doc_id, title, "guideline", "done", "success", "done", now, "system", "system"),
        )
        execute(
            conn,
            """
            INSERT INTO kb_chunks(kb_chunk_id, doc_id, chunk_order, page_no, paragraph_id, chunk_text, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                chunk_id,
                doc_id,
                0,
                1,
                "p1",
                "围手术期抗菌药预防使用需结合手术分级、给药时机与疗程控制。",
                now,
            ),
        )
        return doc_id

    def test_pipeline_happy_path_persists_nl_authored_draft(self) -> None:
        with get_conn() as conn:
            doc_id = self._insert_ready_doc(conn, title="围手术期抗菌药指南")

            def fake_intent(*, prompt, context, output_model):  # noqa: ANN001
                return {
                    "task_goal": "病历质控：检查围手术期抗菌药预防使用是否规范",
                    "applicable_population": "围手术期住院患者",
                    "judgment_criteria": ["判断围手术期抗菌药选择、时机和疗程是否规范"],
                    "information_sources": ["医嘱单", "病程记录", "检验报告"],
                    "output_requirements": "输出逐项问题和改进建议",
                    "evidence_basis": "依据院内围手术期抗菌药管理规范",
                }

            def fake_ir(*, prompt, context, output_model):  # noqa: ANN001
                return {
                    "blueprint_version": "1.0",
                    "review_goal": "病历质控：检查围手术期抗菌药预防使用是否规范",
                    "applies_to_include": "围手术期住院患者",
                    "clinical_lines": [
                        {
                            "name": "围手术期抗菌药主线",
                            "judge": "判断围手术期抗菌药选择、时机和疗程是否规范",
                            "sections_required": ["医嘱单", "病程记录"],
                            "sections_optional": ["检验报告"],
                            "facts_required": ["用药清单", "检验结果"],
                            "facts_optional": [],
                            "applies_when": [],
                        }
                    ],
                }

            result = preview_draft(
                conn,
                nl_description="病历质控：检查围手术期抗菌药预防使用是否规范。",
                source=SourceSpec(type="guideline_doc", doc_ids=[doc_id]),
                applicable_review_type_hint="chart_qc_case_review",
                updated_by="author-1",
                owner_user_id="author-1",
                visibility_scope="user",
                user_id="author-1",
                is_admin=False,
                llm_intent_invoke=fake_intent,
                llm_ir_invoke=fake_ir,
            )

            self.assertTrue(result.draft_id)
            self.assertTrue(result.skill_id)
            self.assertTrue(result.publishable)
            self.assertEqual(result.method_readiness["method_type"], "chart_qc_case_review")
            self.assertEqual(result.method_readiness["support_status"], "existing_supported")
            self.assertEqual(result.method_readiness["publish_gate"], "existing_gate")
            self.assertIsNone(result.method_readiness["publish_blocked_reason"])
            self.assertEqual(validate_compiled_schema(result.reasoning_schema), [])

            version = fetch_one(
                conn,
                """
                SELECT is_published, authoring_source, method_source_doc_id, source_doc_ids_json,
                       authoring_meta_json, reasoning_schema_json, facts_contract_id, catalog_id,
                       catalog_version, catalog_hash, report_template_id, method_compile_hash,
                       preview_json, mapping_coverage_json
                  FROM skill_versions WHERE skill_version_id = %s
                """,
                (result.draft_id,),
            )
            self.assertEqual(version["is_published"], 0)
            self.assertEqual(version["authoring_source"], "nl_clinical_method_authoring_v1")
            self.assertEqual(version["method_source_doc_id"], doc_id)
            self.assertEqual(json.loads(version["source_doc_ids_json"]), [doc_id])
            authoring_meta = json.loads(version["authoring_meta_json"])
            self.assertEqual(authoring_meta["nl_input"], "病历质控：检查围手术期抗菌药预防使用是否规范。")
            self.assertIn("blueprint_yaml", authoring_meta)
            self.assertIn("method_source_selection_rationale", authoring_meta)
            self.assertEqual(authoring_meta["mapping_coverage"]["section_roles_missing"], [])
            self.assertEqual(version["facts_contract_id"], "chart_qc_inpatient_v2")
            self.assertEqual(version["catalog_id"], "chart_qc_shandong_inpatient_v1")
            self.assertEqual(version["catalog_version"], "1.0.0-draft")
            self.assertEqual(len(version["catalog_hash"]), 64)
            self.assertEqual(version["report_template_id"], "chart_qc_inpatient_v1")
            self.assertEqual(version["method_compile_hash"], result.hash_echo["method_compile_hash"])
            self.assertEqual(json.loads(version["preview_json"]), result.preview.model_dump())
            self.assertEqual(json.loads(version["mapping_coverage_json"]), result.mapping_coverage.model_dump())
            conn.rollback()

    def test_pipeline_marks_numeric_threshold_as_red_but_keeps_publishable(self) -> None:
        with get_conn() as conn:
            doc_id = self._insert_ready_doc(conn, title="肾功能用药调整规范")

            def fake_intent(*, prompt, context, output_model):  # noqa: ANN001
                return {
                    "task_goal": "病历质控：检查 eGFR < 60 患者是否调整剂量",
                    "applicable_population": "肾功能受损住院患者",
                    "judgment_criteria": ["判断 eGFR < 60 时是否完成剂量调整"],
                    "information_sources": ["医嘱单", "病程记录", "检验报告"],
                    "evidence_basis": "依据院内肾功能用药调整规范",
                }

            def fake_ir(*, prompt, context, output_model):  # noqa: ANN001
                return {
                    "blueprint_version": "1.0",
                    "review_goal": "病历质控：检查 eGFR < 60 患者是否调整剂量",
                    "applies_to_include": "肾功能受损住院患者",
                    "clinical_lines": [
                        {
                            "name": "肾功能剂量调整",
                            "judge": "判断 eGFR < 60 时是否完成剂量调整",
                            "sections_required": ["医嘱单", "病程记录"],
                            "facts_required": ["用药清单", "检验结果"],
                        }
                    ],
                }

            result = preview_draft(
                conn,
                nl_description="病历质控：检查 eGFR < 60 患者是否调整剂量。",
                source=SourceSpec(type="guideline_doc", doc_ids=[doc_id]),
                applicable_review_type_hint="chart_qc_case_review",
                user_id="author-1",
                is_admin=False,
                llm_intent_invoke=fake_intent,
                llm_ir_invoke=fake_ir,
            )

            warning_codes = [item["code"] for item in result.warnings]
            self.assertIn("numeric_threshold_downgraded", warning_codes)
            self.assertTrue(result.publishable)
            self.assertEqual(result.preview.degraded_markers[0].severity, "red")
            conn.rollback()

    def test_pipeline_marks_iterate_required_as_not_publishable(self) -> None:
        with get_conn() as conn:
            doc_id = self._insert_ready_doc(conn, title="抗菌药逐项审查规范")

            def fake_intent(*, prompt, context, output_model):  # noqa: ANN001
                return {
                    "task_goal": "病历质控：对每种抗菌药分别检查适应症",
                    "applicable_population": "住院感染患者",
                    "judgment_criteria": ["对每种抗菌药分别检查适应症是否成立"],
                    "information_sources": ["医嘱单", "病程记录"],
                    "evidence_basis": "依据抗菌药管理规范",
                }

            def fake_ir(*, prompt, context, output_model):  # noqa: ANN001
                return {
                    "blueprint_version": "1.0",
                    "review_goal": "病历质控：对每种抗菌药分别检查适应症",
                    "applies_to_include": "住院感染患者",
                    "clinical_lines": [
                        {
                            "name": "抗菌药适应症",
                            "judge": "对每种抗菌药分别检查适应症是否成立",
                            "sections_required": ["医嘱单", "病程记录"],
                            "facts_required": ["用药清单", "诊断列表"],
                        }
                    ],
                }

            result = preview_draft(
                conn,
                nl_description="病历质控：对每种抗菌药分别检查适应症。",
                source=SourceSpec(type="guideline_doc", doc_ids=[doc_id]),
                applicable_review_type_hint="chart_qc_case_review",
                user_id="author-1",
                is_admin=False,
                llm_intent_invoke=fake_intent,
                llm_ir_invoke=fake_ir,
            )

            self.assertIn("iterate_required", [item["code"] for item in result.warnings])
            self.assertFalse(result.publishable)
            conn.rollback()

    def test_pipeline_reports_insufficient_mapping_coverage(self) -> None:
        with get_conn() as conn:
            doc_id = self._insert_ready_doc(conn, title="术后恢复规范")

            def fake_intent(*, prompt, context, output_model):  # noqa: ANN001
                return {
                    "task_goal": "病历质控：检查术后恢复是否完整",
                    "applicable_population": "术后住院患者",
                    "judgment_criteria": ["判断术后恢复记录是否完整"],
                    "information_sources": ["麻醉记录", "医嘱单"],
                    "evidence_basis": "依据术后恢复规范",
                }

            def fake_ir(*, prompt, context, output_model):  # noqa: ANN001
                return {
                    "blueprint_version": "1.0",
                    "review_goal": "病历质控：检查术后恢复是否完整",
                    "applies_to_include": "术后住院患者",
                    "clinical_lines": [
                        {
                            "name": "术后恢复主线",
                            "judge": "判断术后恢复记录是否完整",
                            "sections_required": ["医嘱单"],
                            "facts_required": ["诊断列表"],
                        }
                    ],
                }

            result = preview_draft(
                conn,
                nl_description="病历质控：检查术后恢复是否完整。",
                source=SourceSpec(type="guideline_doc", doc_ids=[doc_id]),
                applicable_review_type_hint="chart_qc_case_review",
                user_id="author-1",
                is_admin=False,
                llm_intent_invoke=fake_intent,
                llm_ir_invoke=fake_ir,
            )

            mapping_warning = next(item for item in result.warnings if item["code"] == "insufficient_mapping_coverage")
            self.assertIn("麻醉记录", mapping_warning["missing_items"])
            self.assertFalse(result.publishable)
            conn.rollback()


if __name__ == "__main__":
    unittest.main()
