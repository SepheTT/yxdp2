from __future__ import annotations

import os
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import execute, fetch_one, get_conn, init_db, utc_now_iso
from app.services.skill_normalizer.dryrun_service import approve_dryrun
from app.services.skill_normalizer.models import SourceSpec
from app.services.skill_normalizer.pipeline import preview_draft, publish_draft
from app.services.skill_service import publish_version


class TestNLAuthoredSkillPublish(unittest.TestCase):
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

    def _insert_doc(
        self,
        conn,
        *,
        title: str,
        kb_tier: str = "system",
        doc_type: str = "guideline",
    ) -> str:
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
            (doc_id, title, doc_type, "done", "success", "done", now, kb_tier, "system"),
        )
        execute(
            conn,
            """
            INSERT INTO kb_chunks(kb_chunk_id, doc_id, chunk_order, page_no, paragraph_id, chunk_text, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (chunk_id, doc_id, 0, 1, "p1", f"{title} 内容摘要。", now),
        )
        return doc_id

    def _mark_dryrun_approved(self, conn, *, draft_id: str, review_type: str) -> str:
        case_id = str(uuid.uuid4())
        run_id = str(uuid.uuid4())
        now = utc_now_iso()
        execute(
            conn,
            "INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at) VALUES (%s, %s, %s, %s)",
            (case_id, "case", "P001", now),
        )
        execute(
            conn,
            """
            INSERT INTO review_runs(run_id, case_id, review_types_json, status, created_at, run_purpose)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (run_id, case_id, f'["{review_type}"]', "success", now, "authoring_dryrun"),
        )
        execute(
            conn,
            """
            UPDATE skill_versions
               SET last_dryrun_run_id = %s,
                   dryrun_approved_at = %s
             WHERE skill_version_id = %s
            """,
            (run_id, now, draft_id),
        )
        return run_id

    def _approve_assertion_run(
        self,
        conn,
        *,
        skill_id: str,
        draft_id: str,
        review_type: str = "medication_analysis_case_review",
        capability_type: str = "medication_analysis",
        finding_type: str = "medication_issue",
        include_kb_evidence: bool = True,
        include_hybrid_artifacts: bool = False,
    ) -> str:
        case_id = str(uuid.uuid4())
        run_id = str(uuid.uuid4())
        qc_run_id = str(uuid.uuid4())
        finding_id = str(uuid.uuid4())
        now = utc_now_iso()
        execute(
            conn,
            "INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at) VALUES (%s, %s, %s, %s)",
            (case_id, "medication fixture", "P001", now),
        )
        execute(
            conn,
            """
            INSERT INTO review_runs(
              run_id, case_id, review_types_json, skill_ids_json, selected_skills_json,
              runner_scope, primary_skill_id, status, final_outcome, created_at, run_purpose
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                run_id,
                case_id,
                f'["{review_type}"]',
                f'["{skill_id}"]',
                (
                    '[{"skill_id":"%s","skill_version_id":"%s","version_label":"v0.1",'
                    '"capability_type":"%s","review_type":"%s",'
                    '"sequence_no":0,"attempt_no":1}]'
                ) % (skill_id, draft_id, capability_type, review_type),
                "case",
                skill_id,
                "success",
                "normal",
                now,
                "authoring_dryrun",
            ),
        )
        execute(
            conn,
            """
            INSERT INTO qc_run(
              qc_run_id, review_run_id, run_type, skill_id, capability_type,
              status, sequence_no, attempt_no, is_active, execution_path
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (qc_run_id, run_id, "full", skill_id, capability_type, "succeeded", 0, 1, True, "v2_declarative"),
        )
        execute(
            conn,
            """
            INSERT INTO findings(
              finding_id, run_id, case_skill_run_id, capability_type,
              finding_type, risk_level, trigger_conditions_json, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                finding_id,
                run_id,
                qc_run_id,
                capability_type,
                finding_type,
                "medium",
                "{}",
                now,
            ),
        )
        evidence_sources = [("case", "case")]
        kb_source_id = str(uuid.uuid4())
        if include_kb_evidence:
            if review_type == "insurance_appeal":
                kb_source_id = self._insert_doc(conn, title="医保申诉政策规范", doc_type="policy")
            evidence_sources.append(("kb", "kb"))
        for source_scope, source_kind in evidence_sources:
            execute(
                conn,
                """
                INSERT INTO evidence_links(
                  evidence_id, finding_id, quote_text, source_scope, source_kind, source_id,
                  anchor_owner_kind, anchor_owner_id, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    str(uuid.uuid4()),
                    finding_id,
                    "证据摘录",
                    source_scope,
                    source_kind,
                    kb_source_id if source_kind == "kb" else str(uuid.uuid4()),
                    "finding",
                    finding_id,
                    now,
                ),
            )
        if include_hybrid_artifacts:
            for artifact_kind, title in (
                ("appeal_letter", "申诉正文"),
                ("evidence_appendix", "证据附录"),
                ("structured_findings", "结构化问题点"),
            ):
                execute(
                    conn,
                    """
                    INSERT INTO review_artifact(
                      artifact_id, review_run_id, case_skill_run_id, artifact_kind,
                      title, status, content_json, created_at, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        str(uuid.uuid4()),
                        run_id,
                        qc_run_id,
                        artifact_kind,
                        title,
                        "completed",
                        "{}",
                        now,
                        now,
                    ),
                )
        approve_dryrun(
            conn,
            draft_version_id=draft_id,
            run_id=run_id,
            current_user_id="author-1",
            is_admin=True,
        )
        return run_id

    def _hash_echo_kwargs(self, result) -> dict:
        echo = result.hash_echo or {}
        return {
            "catalog_hash_at_preview": echo.get("catalog_hash"),
            "facts_contract_id_at_preview": echo.get("facts_contract_id"),
            "report_template_id_at_preview": echo.get("report_template_id"),
            "method_compile_hash_at_preview": echo.get("method_compile_hash"),
        }

    def _fake_intent(self, nl: str):
        def _fn(*, prompt, context, output_model):  # noqa: ANN001
            return {
                "task_goal": nl,
                "applicable_population": "住院患者",
                "judgment_criteria": ["判断围手术期抗菌药使用是否规范"],
                "information_sources": ["医嘱单", "病程记录"],
                "evidence_basis": "依据规范",
            }

        return _fn

    def _fake_ir(self, nl: str):
        def _fn(*, prompt, context, output_model):  # noqa: ANN001
            return {
                "blueprint_version": "1.0",
                "review_goal": nl,
                "applies_to_include": "住院患者",
                "clinical_lines": [
                    {
                        "name": "围手术期抗菌药主线",
                        "judge": "判断围手术期抗菌药使用是否规范",
                        "sections_required": ["医嘱单", "病程记录"],
                        "facts_required": ["用药清单"],
                    }
                ],
            }

        return _fn

    def test_guideline_doc_publish_persists_hash_and_bindings(self) -> None:
        with get_conn() as conn:
            doc_id = self._insert_doc(conn, title="围手术期抗菌药指南")
            result = preview_draft(
                conn,
                nl_description="创建一个用药点评 Method：检查围手术期抗菌药使用是否规范",
                source=SourceSpec(type="guideline_doc", doc_ids=[doc_id]),
                applicable_review_type_hint="medication_analysis_case_review",
                updated_by="author-1",
                owner_user_id="author-1",
                user_id="author-1",
                is_admin=True,
                llm_intent_invoke=self._fake_intent("创建一个用药点评 Method：检查围手术期抗菌药使用是否规范"),
                llm_ir_invoke=self._fake_ir("创建一个用药点评 Method：检查围手术期抗菌药使用是否规范"),
            )
            self._approve_assertion_run(
                conn,
                skill_id=result.skill_id,
                draft_id=result.draft_id,
            )

            publish_result = publish_draft(
                conn,
                draft_id=result.draft_id,
                method_version="1.0.0",
                release_note="release",
                current_user_id="author-1",
                is_admin=True,
                **self._hash_echo_kwargs(result),
            )

            self.assertEqual(publish_result.status, "published")
            version = fetch_one(
                conn,
                """
                SELECT is_published, method_version, method_compile_hash, authoring_source
                  FROM skill_versions WHERE skill_version_id = %s
                """,
                (result.draft_id,),
            )
            self.assertEqual(version["is_published"], 1)
            self.assertEqual(version["method_version"], "1.0.0")
            self.assertTrue(version["method_compile_hash"])
            self.assertEqual(version["authoring_source"], "nl_clinical_method_authoring_v1")
            binding = fetch_one(
                conn,
                """
                SELECT enabled, binding_scope, binding_role
                  FROM skill_kb_bindings WHERE skill_id = %s AND doc_id = %s
                """,
                (publish_result.skill_id, doc_id),
            )
            self.assertTrue(binding["enabled"])
            self.assertEqual(binding["binding_scope"], "specific_skill")
            self.assertEqual(binding["binding_role"], "reference")
            conn.rollback()

    def test_clinical_experience_publish_returns_draft_only(self) -> None:
        with get_conn() as conn:
            result = preview_draft(
                conn,
                nl_description="基于经验总结围手术期抗菌药常见问题",
                source=SourceSpec(type="clinical_experience", doc_ids=[]),
                applicable_review_type_hint="chart_qc_case_review",
                updated_by="author-1",
                owner_user_id="author-1",
                user_id="author-1",
                is_admin=True,
                llm_intent_invoke=self._fake_intent("基于经验总结围手术期抗菌药常见问题"),
                llm_ir_invoke=self._fake_ir("基于经验总结围手术期抗菌药常见问题"),
            )
            self._mark_dryrun_approved(conn, draft_id=result.draft_id, review_type="chart_qc_case_review")

            publish_result = publish_draft(
                conn,
                draft_id=result.draft_id,
                method_version="1.0.0",
                release_note="release",
                current_user_id="author-1",
                is_admin=True,
                **self._hash_echo_kwargs(result),
            )

            self.assertEqual(publish_result.status, "draft_only")
            version = fetch_one(
                conn,
                "SELECT is_published FROM skill_versions WHERE skill_version_id = %s",
                (result.draft_id,),
            )
            self.assertEqual(version["is_published"], 0)
            conn.rollback()

    def test_preview_readiness_for_medication_analysis_does_not_emit_chart_qc_warning(self) -> None:
        # Phase 1 exposes medication_analysis_case_review as the first V2
        # method type. It should now persist a draft so the dry-run assertion
        # path can validate it before approve/publish.
        with get_conn() as conn:
            doc_id = self._insert_doc(conn, title="围手术期抗菌药指南")
            result = preview_draft(
                conn,
                nl_description="创建一个用药点评 Method",
                source=SourceSpec(type="guideline_doc", doc_ids=[doc_id]),
                applicable_review_type_hint="medication_analysis_case_review",
                updated_by="author-1",
                owner_user_id="author-1",
                user_id="author-1",
                is_admin=True,
                llm_intent_invoke=self._fake_intent("创建一个用药点评 Method"),
                llm_ir_invoke=self._fake_ir("创建一个用药点评 Method"),
            )

            self.assertIsNotNone(result.draft_id)
            self.assertIsNotNone(result.skill_id)
            self.assertTrue(result.publishable)
            warning_codes = {item.get("code") for item in result.warnings}
            self.assertNotIn("applicable_review_type_not_supported_by_nl_authoring", warning_codes)
            readiness = result.method_readiness
            self.assertEqual(readiness["method_type"], "medication_analysis_case_review")
            self.assertIsNone(readiness["domain_variant"])
            self.assertEqual(readiness["support_status"], "v2_mvp_supported")
            self.assertEqual(readiness["publish_gate"], "after_dryrun")
            self.assertFalse(readiness["publish_allowed_now"])
            self.assertEqual(readiness["publish_blocked_reason"], "awaiting_dryrun")
            version = fetch_one(
                conn,
                """
                SELECT section_schema_json, facts_contract_json, report_template_json
                FROM skill_versions
                WHERE skill_version_id = %s
                """,
                (result.draft_id,),
            )
            self.assertTrue(version["section_schema_json"])
            self.assertIn("generic_clinical_facts_contract_v1", version["facts_contract_json"])
            self.assertIn("medication_analysis_case_review_v1", version["report_template_json"])
            conn.rollback()

    def test_preview_readiness_for_stroke_domain_variant_persists_pilot_review_type(self) -> None:
        with get_conn() as conn:
            doc_id = self._insert_doc(conn, title="脑卒中用药点评指南")
            result = preview_draft(
                conn,
                nl_description="创建一个脑卒中用药点评 Method",
                source=SourceSpec(type="guideline_doc", doc_ids=[doc_id]),
                updated_by="author-1",
                owner_user_id="author-1",
                user_id="author-1",
                is_admin=True,
                llm_intent_invoke=self._fake_intent("创建一个脑卒中用药点评 Method"),
                llm_ir_invoke=self._fake_ir("创建一个脑卒中用药点评 Method"),
            )

            self.assertIsNotNone(result.draft_id)
            self.assertTrue(result.publishable)
            self.assertEqual(result.applicable_review_type, "stroke_medication_review")
            readiness = result.method_readiness
            self.assertEqual(readiness["method_type"], "medication_analysis_case_review")
            self.assertEqual(readiness["domain_variant"], "stroke_medication_review")
            self.assertEqual(readiness["support_status"], "v2_mvp_supported")
            self.assertEqual(readiness["publish_gate"], "after_dryrun")
            self.assertEqual(readiness["publish_blocked_reason"], "awaiting_dryrun")
            readiness_warning_codes = {item.get("code") for item in readiness["warnings"]}
            self.assertIn("domain_variant_registry_pilot", readiness_warning_codes)
            self.assertNotIn("domain_variant_not_optimized", readiness_warning_codes)
            top_level_warning_codes = {item.get("code") for item in result.warnings}
            self.assertNotIn("applicable_review_type_not_supported_by_nl_authoring", top_level_warning_codes)
            self.assertNotIn("domain_variant_not_optimized", top_level_warning_codes)
            skill = fetch_one(
                conn,
                "SELECT applicable_review_type, capability_type FROM skills WHERE skill_id = %s",
                (result.skill_id,),
            )
            self.assertEqual(skill["applicable_review_type"], "stroke_medication_review")
            self.assertEqual(skill["capability_type"], "medication_analysis")
            conn.rollback()

    def test_phase2_non_publishable_types_render_preview_without_persisting(self) -> None:
        cases = [
            {
                "review_type": "insurance_audit",
                "description": "创建一个医保审核 Method",
                "support_status": "planned",
                "publish_blocked_reason": "type_not_publishable",
                "next_action_code": "planned_type",
                "message": "已列入路线图",
                "capability_status": "planned",
            },
            {
                "review_type": "custom_clinical_method",
                "description": "创建一个自定义临床方法 Method",
                "support_status": "candidate",
                "publish_blocked_reason": "method_type_not_confirmed",
                "next_action_code": "confirm_type",
                "message": "尚未确认或缺少配置",
                "capability_status": "missing",
            },
        ]
        with get_conn() as conn:
            for case in cases:
                with self.subTest(review_type=case["review_type"]):
                    doc_id = self._insert_doc(conn, title=f"{case['description']} 规范")
                    result = preview_draft(
                        conn,
                        nl_description=case["description"],
                        source=SourceSpec(type="guideline_doc", doc_ids=[doc_id]),
                        applicable_review_type_hint=case["review_type"],
                        updated_by="author-1",
                        owner_user_id="author-1",
                        user_id="author-1",
                        is_admin=True,
                        llm_intent_invoke=self._fake_intent(case["description"]),
                        llm_ir_invoke=self._fake_ir(case["description"]),
                    )

                    self.assertIsNone(result.draft_id)
                    self.assertIsNone(result.skill_id)
                    self.assertFalse(result.publishable)
                    self.assertEqual(result.applicable_review_type, case["review_type"])
                    warning_codes = {item.get("code") for item in result.warnings}
                    self.assertIn("applicable_review_type_not_supported_by_nl_authoring", warning_codes)
                    readiness = result.method_readiness
                    self.assertEqual(readiness["method_type"], case["review_type"])
                    self.assertEqual(readiness["support_status"], case["support_status"])
                    self.assertEqual(readiness["publish_gate"], "never")
                    self.assertEqual(readiness["publish_blocked_reason"], case["publish_blocked_reason"])
                    self.assertEqual(readiness["next_action"]["code"], case["next_action_code"])
                    self.assertEqual(readiness["capability_chain"][1]["status"], case["capability_status"])
                    if case.get("hybrid_contract_id"):
                        self.assertEqual(readiness["hybrid_contract"]["contract_id"], case["hybrid_contract_id"])
                    readiness_warning_codes = {item.get("code") for item in readiness["warnings"]}
                    self.assertIn("method_type_not_publishable", readiness_warning_codes)
                    self.assertIn("facts_contract_missing", readiness_warning_codes)
                    not_publishable = next(
                        item for item in readiness["warnings"]
                        if item.get("code") == "method_type_not_publishable"
                    )
                    self.assertIn(case["message"], not_publishable["message"])
            conn.rollback()

    def test_insurance_appeal_persists_for_dryrun_but_publish_stays_closed(self) -> None:
        with get_conn() as conn:
            doc_id = self._insert_doc(conn, title="医保申诉政策规范")
            result = preview_draft(
                conn,
                nl_description="创建一个医保申诉 Method",
                source=SourceSpec(type="guideline_doc", doc_ids=[doc_id]),
                applicable_review_type_hint="insurance_appeal",
                updated_by="author-1",
                owner_user_id="author-1",
                user_id="author-1",
                is_admin=True,
                llm_intent_invoke=self._fake_intent("创建一个医保申诉 Method"),
                llm_ir_invoke=self._fake_ir("创建一个医保申诉 Method"),
            )

            self.assertEqual(result.applicable_review_type, "insurance_appeal")
            self.assertIsNotNone(result.skill_id)
            self.assertIsNotNone(result.draft_id)
            self.assertFalse(result.publishable)
            readiness = result.method_readiness
            self.assertEqual(readiness["method_type"], "insurance_appeal")
            self.assertEqual(readiness["support_status"], "planned_hybrid")
            self.assertEqual(readiness["publish_gate"], "never")
            self.assertEqual(readiness["publish_blocked_reason"], "type_not_publishable")
            self.assertEqual(readiness["facts_contract_id"], "generic_clinical_facts_contract_v1")
            self.assertEqual(readiness["hybrid_contract"]["contract_id"], "insurance_appeal_hybrid_v1")

            version_before = fetch_one(
                conn,
                """
                SELECT facts_contract_json, report_template_json, skill_config_json, output_object_types_json
                  FROM skill_versions
                 WHERE skill_version_id = %s
                """,
                (result.draft_id,),
            )
            self.assertIn("generic_clinical_facts_contract_v1", version_before["facts_contract_json"])
            self.assertIn("insurance_appeal_v1", version_before["report_template_json"])
            self.assertIn("persist_artifact", version_before["skill_config_json"])
            self.assertIn("review_artifact", version_before["output_object_types_json"])

            run_id = self._approve_assertion_run(
                conn,
                skill_id=result.skill_id,
                draft_id=result.draft_id,
                review_type="insurance_appeal",
                capability_type="hybrid_method",
                finding_type="insurance_appeal_issue",
                include_kb_evidence=True,
                include_hybrid_artifacts=True,
            )
            version_after_approve = fetch_one(
                conn,
                """
                SELECT last_dryrun_run_id, dryrun_approved_at
                  FROM skill_versions
                 WHERE skill_version_id = %s
                """,
                (result.draft_id,),
            )
            self.assertEqual(version_after_approve["last_dryrun_run_id"], run_id)
            self.assertTrue(version_after_approve["dryrun_approved_at"])

            with self.assertRaises(ValueError) as ctx:
                publish_draft(
                    conn,
                    draft_id=result.draft_id,
                    method_version="1.0.0",
                    release_note="release",
                    current_user_id="author-1",
                    is_admin=True,
                    **self._hash_echo_kwargs(result),
                )
            self.assertIn("method_type_not_publishable", str(ctx.exception))
            conn.rollback()

    def test_followup_plan_publish_succeeds_after_approved_assertion_run(self) -> None:
        with get_conn() as conn:
            doc_id = self._insert_doc(conn, title="出院随访计划规范")
            result = preview_draft(
                conn,
                nl_description="创建一个随访计划 Method",
                source=SourceSpec(type="guideline_doc", doc_ids=[doc_id]),
                applicable_review_type_hint="followup_plan",
                updated_by="author-1",
                owner_user_id="author-1",
                user_id="author-1",
                is_admin=True,
                llm_intent_invoke=self._fake_intent("创建一个随访计划 Method"),
                llm_ir_invoke=self._fake_ir("创建一个随访计划 Method"),
            )
            self.assertEqual(result.applicable_review_type, "followup_plan")
            self.assertIsNotNone(result.skill_id)
            self.assertIsNotNone(result.draft_id)
            self.assertTrue(result.publishable)
            readiness = result.method_readiness
            self.assertEqual(readiness["method_type"], "followup_plan")
            self.assertEqual(readiness["support_status"], "v2_mvp_supported")
            self.assertEqual(readiness["publish_gate"], "after_dryrun")
            self.assertEqual(readiness["publish_blocked_reason"], "awaiting_dryrun")
            self.assertEqual(readiness["facts_contract_id"], "generic_clinical_facts_contract_v1")
            version_before = fetch_one(
                conn,
                """
                SELECT facts_contract_json, report_template_json
                  FROM skill_versions
                 WHERE skill_version_id = %s
                """,
                (result.draft_id,),
            )
            self.assertIn("generic_clinical_facts_contract_v1", version_before["facts_contract_json"])
            self.assertIn("followup_plan_v1", version_before["report_template_json"])

            run_id = self._approve_assertion_run(
                conn,
                skill_id=result.skill_id,
                draft_id=result.draft_id,
                review_type="followup_plan",
                capability_type="clinical_method",
                finding_type="followup_item",
                include_kb_evidence=False,
            )

            publish_result = publish_draft(
                conn,
                draft_id=result.draft_id,
                method_version="1.0.0",
                release_note="release",
                current_user_id="author-1",
                is_admin=True,
                **self._hash_echo_kwargs(result),
            )

            self.assertEqual(publish_result.status, "published")
            skill = fetch_one(
                conn,
                """
                SELECT applicable_review_type, status
                  FROM skills WHERE skill_id = %s
                """,
                (result.skill_id,),
            )
            self.assertEqual(skill["applicable_review_type"], "followup_plan")
            self.assertEqual(skill["status"], "published")
            version_after = fetch_one(
                conn,
                """
                SELECT is_published, method_version, last_dryrun_run_id
                  FROM skill_versions WHERE skill_version_id = %s
                """,
                (result.draft_id,),
            )
            self.assertEqual(version_after["is_published"], 1)
            self.assertEqual(version_after["method_version"], "1.0.0")
            self.assertEqual(version_after["last_dryrun_run_id"], run_id)
            conn.rollback()

    def test_stroke_medication_review_publish_succeeds_after_approved_assertion_run(self) -> None:
        with get_conn() as conn:
            doc_id = self._insert_doc(conn, title="脑卒中用药点评指南")
            result = preview_draft(
                conn,
                nl_description="创建一个脑卒中用药点评 Method",
                source=SourceSpec(type="guideline_doc", doc_ids=[doc_id]),
                applicable_review_type_hint="stroke_medication_review",
                updated_by="author-1",
                owner_user_id="author-1",
                user_id="author-1",
                is_admin=True,
                llm_intent_invoke=self._fake_intent("创建一个脑卒中用药点评 Method"),
                llm_ir_invoke=self._fake_ir("创建一个脑卒中用药点评 Method"),
            )
            self.assertEqual(result.applicable_review_type, "stroke_medication_review")
            self.assertIsNotNone(result.skill_id)
            self.assertIsNotNone(result.draft_id)
            self.assertTrue(result.publishable)
            readiness = result.method_readiness
            self.assertEqual(readiness["method_type"], "medication_analysis_case_review")
            self.assertEqual(readiness["domain_variant"], "stroke_medication_review")
            self.assertEqual(readiness["support_status"], "v2_mvp_supported")
            self.assertEqual(readiness["publish_gate"], "after_dryrun")
            self.assertEqual(readiness["publish_blocked_reason"], "awaiting_dryrun")
            self.assertEqual(readiness["facts_contract_id"], "generic_clinical_facts_contract_v1")
            readiness_warning_codes = {item["code"] for item in readiness["warnings"]}
            self.assertIn("domain_variant_registry_pilot", readiness_warning_codes)
            self.assertNotIn("domain_variant_not_optimized", readiness_warning_codes)
            version_before = fetch_one(
                conn,
                """
                SELECT facts_contract_json, report_template_json
                  FROM skill_versions
                 WHERE skill_version_id = %s
                """,
                (result.draft_id,),
            )
            self.assertIn("generic_clinical_facts_contract_v1", version_before["facts_contract_json"])
            self.assertIn("medication_analysis_case_review_v1", version_before["report_template_json"])

            run_id = self._approve_assertion_run(
                conn,
                skill_id=result.skill_id,
                draft_id=result.draft_id,
                review_type="stroke_medication_review",
                capability_type="medication_analysis",
                finding_type="medication_issue",
                include_kb_evidence=True,
            )

            publish_result = publish_draft(
                conn,
                draft_id=result.draft_id,
                method_version="1.0.0",
                release_note="release",
                current_user_id="author-1",
                is_admin=True,
                **self._hash_echo_kwargs(result),
            )

            self.assertEqual(publish_result.status, "published")
            skill = fetch_one(
                conn,
                """
                SELECT applicable_review_type, capability_type, status
                  FROM skills WHERE skill_id = %s
                """,
                (result.skill_id,),
            )
            self.assertEqual(skill["applicable_review_type"], "stroke_medication_review")
            self.assertEqual(skill["capability_type"], "medication_analysis")
            self.assertEqual(skill["status"], "published")
            version_after = fetch_one(
                conn,
                """
                SELECT is_published, method_version, last_dryrun_run_id
                  FROM skill_versions WHERE skill_version_id = %s
                """,
                (result.draft_id,),
            )
            self.assertEqual(version_after["is_published"], 1)
            self.assertEqual(version_after["method_version"], "1.0.0")
            self.assertEqual(version_after["last_dryrun_run_id"], run_id)
            conn.rollback()

    def test_medication_analysis_publish_succeeds_after_approved_assertion_run(self) -> None:
        with get_conn() as conn:
            doc_id = self._insert_doc(conn, title="合理用药指南")
            result = preview_draft(
                conn,
                nl_description="创建一个用药点评 Method",
                source=SourceSpec(type="guideline_doc", doc_ids=[doc_id]),
                applicable_review_type_hint="medication_analysis_case_review",
                updated_by="author-1",
                owner_user_id="author-1",
                user_id="author-1",
                is_admin=True,
                llm_intent_invoke=self._fake_intent("创建一个用药点评 Method"),
                llm_ir_invoke=self._fake_ir("创建一个用药点评 Method"),
            )
            self.assertEqual(result.applicable_review_type, "medication_analysis_case_review")
            self.assertIsNotNone(result.skill_id)
            self.assertIsNotNone(result.draft_id)

            run_id = self._approve_assertion_run(
                conn,
                skill_id=result.skill_id,
                draft_id=result.draft_id,
            )
            version_before_publish = fetch_one(
                conn,
                """
                SELECT last_dryrun_run_id, dryrun_approved_at
                  FROM skill_versions
                 WHERE skill_version_id = %s
                """,
                (result.draft_id,),
            )
            self.assertEqual(version_before_publish["last_dryrun_run_id"], run_id)
            self.assertTrue(version_before_publish["dryrun_approved_at"])

            publish_result = publish_draft(
                conn,
                draft_id=result.draft_id,
                method_version="1.0.0",
                release_note="release",
                current_user_id="author-1",
                is_admin=True,
                **self._hash_echo_kwargs(result),
            )

            self.assertEqual(publish_result.status, "published")
            skill = fetch_one(
                conn,
                """
                SELECT applicable_review_type, status
                  FROM skills WHERE skill_id = %s
                """,
                (result.skill_id,),
            )
            self.assertEqual(skill["applicable_review_type"], "medication_analysis_case_review")
            self.assertEqual(skill["status"], "published")
            version = fetch_one(
                conn,
                """
                SELECT is_published, method_version, method_compile_hash, last_dryrun_run_id
                  FROM skill_versions WHERE skill_version_id = %s
                """,
                (result.draft_id,),
            )
            self.assertEqual(version["is_published"], 1)
            self.assertEqual(version["method_version"], "1.0.0")
            self.assertTrue(version["method_compile_hash"])
            self.assertEqual(version["last_dryrun_run_id"], run_id)
            conn.rollback()

    def test_publish_draft_refuses_non_nl_authored_draft(self) -> None:
        """Regression: /skill-normalize/publish previously stamped
        authoring_source='nl_clinical_method_authoring_v1' onto whatever draft
        you handed it, then ran NL publish validation. That let any caller
        provenance-convert a manual / imported draft after the fact. The
        endpoint must now reject drafts whose authoring_source isn't already
        the NL authoring source."""
        with get_conn() as conn:
            skill_id = str(uuid.uuid4())
            draft_id = str(uuid.uuid4())
            now = utc_now_iso()
            execute(
                conn,
                """
                INSERT INTO skills(
                  skill_id, skill_name, skill_code, skill_category, applicable_review_type,
                  status, owner_user_id, updated_by, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    skill_id, "manual import", f"manual_{uuid.uuid4().hex[:8]}",
                    "record", "chart_qc_case_review", "draft", "author-1", "author-1", now, now,
                ),
            )
            execute(
                conn,
                """
                INSERT INTO skill_versions(
                  skill_version_id, skill_id, version_label, source_type, authoring_source,
                  is_published, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                # authoring_source='manual' → must NOT be reclassified by publish
                (draft_id, skill_id, "v0.1", "guideline_doc", "manual", 0, now),
            )

            with self.assertRaises(ValueError) as ctx:
                publish_draft(
                    conn,
                    draft_id=draft_id,
                    method_version="1.0.0",
                    release_note="release",
                    current_user_id="author-1",
                    is_admin=True,
                )
            self.assertIn("draft_not_nl_authored", str(ctx.exception))

            # Verify authoring_source was NOT touched
            row = fetch_one(
                conn,
                "SELECT authoring_source FROM skill_versions WHERE skill_version_id = %s",
                (draft_id,),
            )
            self.assertEqual(row["authoring_source"], "manual")
            conn.rollback()

    def test_direct_publish_version_still_blocks_clinical_experience(self) -> None:
        with get_conn() as conn:
            result = preview_draft(
                conn,
                nl_description="基于经验总结围手术期抗菌药常见问题",
                source=SourceSpec(type="clinical_experience", doc_ids=[]),
                applicable_review_type_hint="chart_qc_case_review",
                updated_by="author-1",
                owner_user_id="author-1",
                user_id="author-1",
                is_admin=True,
                llm_intent_invoke=self._fake_intent("基于经验总结围手术期抗菌药常见问题"),
                llm_ir_invoke=self._fake_ir("基于经验总结围手术期抗菌药常见问题"),
            )
            self._mark_dryrun_approved(conn, draft_id=result.draft_id, review_type="chart_qc_case_review")
            execute(
                conn,
                """
                UPDATE skill_versions
                   SET method_version = %s,
                       method_compile_hash = %s
                 WHERE skill_version_id = %s
                """,
                ("1.0.0", "hash-1", result.draft_id),
            )

            with self.assertRaises(ValueError) as ctx:
                publish_version(
                    conn,
                    result.skill_id,
                    result.draft_id,
                    "release",
                    user_id="author-1",
                    is_admin=True,
                )
            self.assertIn("clinical_experience_production_forbidden", str(ctx.exception))
            conn.rollback()


if __name__ == "__main__":
    unittest.main()
