from __future__ import annotations

import os
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_one, get_conn, init_db, utc_now_iso
from app.services.skill_normalizer.fixtures_registry import Fixture


def _capability_for_review_type(review_type: str) -> str:
    if review_type == "chart_qc_case_review":
        return "chart_qc"
    if review_type in {"medication_analysis_case_review", "stroke_medication_review"}:
        return "medication_analysis"
    if review_type == "followup_plan":
        return "clinical_method"
    if review_type == "insurance_appeal":
        return "hybrid_method"
    return "clinical_method"


class TestSkillNormalizerDryrun(unittest.TestCase):
    @patch("app.services.skill_normalizer.dryrun_service._enqueue_review_workflow_job")
    @patch("app.services.skill_normalizer.dryrun_service.register_copied_file")
    @patch("app.services.skill_normalizer.dryrun_service.load_fixture")
    @patch("app.services.skill_normalizer.dryrun_service._ensure_review_case")
    @patch("app.services.skill_normalizer.dryrun_service._resolve_review_approval_and_dept")
    @patch("app.services.skill_normalizer.dryrun_service.resolve_readable_doc_ids")
    @patch("app.services.skill_normalizer.dryrun_service.get_kb_default_pdf_parse_strategy")
    @patch("app.services.skill_normalizer.dryrun_service._materialize_reference_bindings")
    @patch("app.services.skill_normalizer.dryrun_service._assert_draft_access")
    @patch("app.services.skill_normalizer.dryrun_service._load_draft_for_dryrun")
    @patch("app.services.skill_normalizer.dryrun_service.fetch_one")
    @patch("app.services.skill_normalizer.dryrun_service.execute")
    def test_run_dryrun_inserts_authoring_run_purpose_and_enqueues(
        self,
        mock_execute,
        mock_fetch_one,
        mock_load_draft,
        mock_assert_access,
        mock_materialize_bindings,
        mock_parse_strategy,
        mock_resolve_docs,
        mock_resolve_approval,
        mock_ensure_case,
        mock_load_fixture,
        mock_register_file,
        mock_enqueue,
    ) -> None:
        """run_dryrun must persist a queued review_run with run_purpose=authoring_dryrun
        and enqueue a worker job. It must NOT execute the engine inline — that's the
        worker's job, gated by the V2 takeover settings override (PR-C runtime)."""
        from app.services.skill_normalizer.dryrun_service import run_dryrun

        mock_load_draft.return_value = {
            "skill_version_id": "draft-1",
            "skill_id": "skill-1",
            "is_published": 0,
            "source_doc_ids_json": '["doc-1"]',
            "owner_user_id": "member-1",
            "updated_by": "member-1",
            "facts_contract_id": "chart_qc_inpatient_v2",
            "catalog_id": "chart_qc_generic_inpatient_v1",
            "catalog_version": "1.0.0-dev",
            "catalog_hash": "catalog-hash-1",
            "report_template_id": "chart_qc_inpatient_v1",
            "method_compile_hash": "method-hash-1",
        }
        mock_fetch_one.return_value = {
            "skill_id": "skill-1",
            "applicable_review_type": "chart_qc_case_review",
            "execution_profile": "medical_strict",
            "department_id": None,
        }
        mock_load_fixture.return_value = Fixture.model_validate(
            {
                "fixture_id": "fixture-1",
                "title": "Canonical",
                "scenario_kind": "canonical_case",
                "category": "chart_qc",
                "status": "ready",
                "compliance_notice": "synthetic",
                "patient_record_text": "主诉：咳嗽发热。",
                "expected_sections": [],
                "expected_facts": [],
                "expert_baseline_findings": [],
            }
        )
        mock_parse_strategy.return_value = "text_layer_only"
        mock_resolve_docs.return_value = ["doc-1"]
        mock_resolve_approval.return_value = ("none", None)
        mock_ensure_case.return_value = ("case-1", 1)
        mock_register_file.return_value = {"file_id": "file-1"}
        # _enqueue_review_workflow_job is async; the production code wraps it in
        # asyncio.run() so we simply provide an awaitable-compatible coroutine here.
        async def _noop_enqueue(*_a, **_kw):
            return None

        mock_enqueue.side_effect = _noop_enqueue
        conn = MagicMock()

        result = run_dryrun(
            conn,
            draft_version_id="draft-1",
            fixture_id="fixture-1",
            current_user_id="member-1",
            is_admin=False,
        )

        self.assertEqual(result.run_purpose, "authoring_dryrun")
        # Status returned to the API caller is 'queued' — the worker will move it
        # through running → success/failed/blocked asynchronously.
        self.assertEqual(result.status, "queued")
        self.assertEqual(result.findings_count, 0)
        self.assertEqual(result.method_run_assertion["assertion_version"], 1)
        self.assertEqual(result.method_run_assertion["run_status"], "queued")
        self.assertEqual(result.method_run_assertion["status"], "failed")
        self.assertIn("run_not_completed", result.method_run_assertion["blocking_reasons"])
        self.assertEqual(result.method_run_assertion["task_archetype"], "chart_qc_case_review")
        self.assertEqual(result.method_run_assertion["llm_budget_actual"]["source"], "llm_call_audit")
        self.assertEqual(result.method_run_assertion["llm_budget_actual"]["attempt_count"], 0)
        # The review_runs INSERT must include run_purpose=authoring_dryrun,
        # and method_dryrun_runs must be created in the same request path.
        review_insert = next(
            call for call in mock_execute.call_args_list
            if "INSERT INTO review_runs" in call.args[1]
        )
        insert_sql = review_insert.args[1]
        insert_params = review_insert.args[2]
        self.assertIn("run_purpose", insert_sql)
        self.assertIn("authoring_dryrun", insert_params)
        method_insert = next(
            call for call in mock_execute.call_args_list
            if "INSERT INTO method_dryrun_runs" in call.args[1]
        )
        self.assertIn("dryrun_status", method_insert.args[1])
        self.assertIn("chart_qc_generic_inpatient_v1", method_insert.args[2])
        self.assertIn("1.0.0-dev", method_insert.args[2])
        self.assertIn("catalog-hash-1", method_insert.args[2])
        self.assertIn("chart_qc_inpatient_v2", method_insert.args[2])
        self.assertIn("chart_qc_inpatient_v1", method_insert.args[2])
        self.assertIn("method-hash-1", method_insert.args[2])
        self.assertIn("pending", method_insert.args[2])
        mock_materialize_bindings.assert_called_once_with(conn, skill_id="skill-1", doc_ids=["doc-1"])
        mock_assert_access.assert_called_once()
        # enqueue must have been called exactly once (no V1 sync execution).
        self.assertEqual(mock_enqueue.call_count, 1)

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

    def test_approve_dryrun_marks_version(self) -> None:
        from app.services.skill_normalizer.dryrun_service import approve_dryrun

        with get_conn() as conn:
            skill_id = str(uuid.uuid4())
            draft_id = str(uuid.uuid4())
            run_id = str(uuid.uuid4())
            case_id = str(uuid.uuid4())
            now = utc_now_iso()

            execute(
                conn,
                """
                INSERT INTO users(user_id, username, display_name, email, password_hash, role, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                ("member-1", f"member_{uuid.uuid4().hex[:8]}", "Member", f"member_{uuid.uuid4().hex[:8]}@example.com", "pw", "member", now, now),
            )
            execute(
                conn,
                """
                INSERT INTO skills(
                  skill_id, skill_name, skill_code, skill_category, applicable_review_type,
                  status, owner_user_id, updated_by, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    skill_id,
                    "dryrun skill",
                    f"dryrun_{uuid.uuid4().hex[:8]}",
                    "record",
                    "chart_qc_case_review",
                    "draft",
                    "member-1",
                    "member-1",
                    now,
                    now,
                ),
            )
            execute(
                conn,
                """
                INSERT INTO skill_versions(
                  skill_version_id, skill_id, version_label, source_type, authoring_source, is_published, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    draft_id,
                    skill_id,
                    "v0.1",
                    "guideline_doc",
                    "nl_clinical_method_authoring_v1",
                    0,
                    now,
                ),
            )
            execute(
                conn,
                "INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at) VALUES (%s, %s, %s, %s)",
                (case_id, "fixture", "P001", now),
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
                    '["chart_qc_case_review"]',
                    dumps_json([skill_id]),
                    dumps_json([
                        {
                            "skill_id": skill_id,
                            "skill_version_id": draft_id,
                            "version_label": "v0.1",
                            "capability_type": "chart_qc",
                            "review_type": "chart_qc_case_review",
                            "sequence_no": 0,
                            "attempt_no": 1,
                        }
                    ]),
                    "case",
                    skill_id,
                    "success",
                    "normal",
                    now,
                    "authoring_dryrun",
                ),
            )
            qc_run_id = str(uuid.uuid4())
            execute(
                conn,
                """
                INSERT INTO qc_run(
                  qc_run_id, review_run_id, run_type, skill_id, capability_type,
                  status, sequence_no, attempt_no, is_active, execution_path
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    qc_run_id, run_id, "full", skill_id, "chart_qc",
                    "succeeded", 0, 1, True, "v2_declarative",
                ),
            )
            execute(
                conn,
                """
                INSERT INTO method_dryrun_runs(
                  run_id, skill_version_id, facts_contract_id, dryrun_status,
                  blocking_reasons_json, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, NOW(), NOW())
                """,
                (run_id, draft_id, "chart_qc_inpatient_v1", "pending", "[]"),
            )

            result = approve_dryrun(
                conn,
                draft_version_id=draft_id,
                run_id=run_id,
                current_user_id="member-1",
                is_admin=False,
            )

            self.assertEqual(result.run_id, run_id)
            row = fetch_one(
                conn,
                """
                SELECT last_dryrun_run_id, dryrun_approved_at
                FROM skill_versions
                WHERE skill_version_id = %s
                """,
                (draft_id,),
            )
            self.assertEqual(row["last_dryrun_run_id"], run_id)
            self.assertTrue(row["dryrun_approved_at"])
            method_row = fetch_one(
                conn,
                """
                SELECT dryrun_status, approved_at, approved_by, assertion_payload_json
                FROM method_dryrun_runs
                WHERE run_id = %s
                """,
                (run_id,),
            )
            self.assertEqual(method_row["dryrun_status"], "approved")
            self.assertTrue(method_row["approved_at"])
            self.assertEqual(method_row["approved_by"], "member-1")
            self.assertIn("succeeded", method_row["assertion_payload_json"])
            conn.rollback()

    def _seed_approvable_run(
        self,
        conn,
        *,
        review_type: str = "chart_qc_case_review",
    ) -> tuple[str, str, str, str]:
        """Insert a skill + draft + review_run + qc_run shaped exactly like a
        real successful V2 authoring dryrun. Tests then mutate one field to
        exercise a single rejection branch in approve_dryrun."""
        skill_id = str(uuid.uuid4())
        draft_id = str(uuid.uuid4())
        run_id = str(uuid.uuid4())
        case_id = str(uuid.uuid4())
        now = utc_now_iso()
        capability_type = _capability_for_review_type(review_type)

        execute(
            conn,
            """
            INSERT INTO skills(
              skill_id, skill_name, skill_code, skill_category, applicable_review_type,
              status, owner_user_id, updated_by, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                skill_id,
                "dryrun skill",
                f"dryrun_{uuid.uuid4().hex[:8]}",
                "record",
                review_type,
                "draft",
                "member-1",
                "member-1",
                now,
                now,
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
            (
                draft_id, skill_id, "v0.1", "guideline_doc",
                "nl_clinical_method_authoring_v1", 0, now,
            ),
        )
        execute(
            conn,
            "INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at) VALUES (%s, %s, %s, %s)",
            (case_id, "fixture", "P001", now),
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
                run_id, case_id, dumps_json([review_type]), dumps_json([skill_id]),
                dumps_json([
                    {
                        "skill_id": skill_id,
                        "skill_version_id": draft_id,
                        "version_label": "v0.1",
                        "capability_type": capability_type,
                        "review_type": review_type,
                        "sequence_no": 0,
                        "attempt_no": 1,
                    }
                ]),
                "case", skill_id, "success", "normal", now, "authoring_dryrun",
            ),
        )
        qc_run_id = str(uuid.uuid4())
        execute(
            conn,
            """
            INSERT INTO qc_run(
              qc_run_id, review_run_id, run_type, skill_id, capability_type,
              status, sequence_no, attempt_no, is_active, execution_path
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                qc_run_id, run_id, "full", skill_id, capability_type,
                "succeeded", 0, 1, True, "v2_declarative",
            ),
        )
        return skill_id, draft_id, run_id, qc_run_id

    def _seed_assertion_run(
        self,
        conn,
        *,
        review_type: str,
        run_status: str = "success",
        final_outcome: str = "normal",
    ) -> tuple[str, str, str]:
        skill_id = str(uuid.uuid4())
        draft_id = str(uuid.uuid4())
        run_id = str(uuid.uuid4())
        case_id = str(uuid.uuid4())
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
                skill_id,
                "assertion skill",
                f"assertion_{uuid.uuid4().hex[:8]}",
                "record",
                review_type,
                "draft",
                "member-1",
                "member-1",
                now,
                now,
            ),
        )
        execute(
            conn,
            "INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at) VALUES (%s, %s, %s, %s)",
            (case_id, "assertion fixture", "P001", now),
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
                dumps_json([review_type]),
                dumps_json([skill_id]),
                dumps_json([
                    {
                        "skill_id": skill_id,
                        "skill_version_id": draft_id,
                        "version_label": "v0.1",
                        "capability_type": _capability_for_review_type(review_type),
                        "review_type": review_type,
                        "sequence_no": 0,
                        "attempt_no": 1,
                    }
                ]),
                "case",
                skill_id,
                run_status,
                final_outcome,
                now,
                "authoring_dryrun",
            ),
        )
        qc_run_id = str(uuid.uuid4())
        execute(
            conn,
            """
            INSERT INTO qc_run(
              qc_run_id, review_run_id, run_type, skill_id, capability_type,
              status, sequence_no, attempt_no, is_active, execution_path
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                qc_run_id,
                run_id,
                "full",
                skill_id,
                _capability_for_review_type(review_type),
                "succeeded" if run_status in {"success", "succeeded", "completed"} else "queued",
                0,
                1,
                True,
                "v2_declarative",
            ),
        )
        return skill_id, draft_id, run_id

    def _insert_assertion_finding(
        self,
        conn,
        *,
        run_id: str,
        finding_type: str = "medication_issue",
        risk_level: str = "medium",
        blocked: int = 0,
        trigger_conditions: dict | None = None,
    ) -> str:
        finding_id = str(uuid.uuid4())
        qc_run = fetch_one(
            conn,
            "SELECT qc_run_id, capability_type FROM qc_run WHERE review_run_id = %s ORDER BY attempt_no DESC LIMIT 1",
            (run_id,),
        ) or {}
        execute(
            conn,
            """
            INSERT INTO findings(
              finding_id, run_id, finding_type, risk_level,
              trigger_conditions_json, blocked, case_skill_run_id, capability_type, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                finding_id,
                run_id,
                finding_type,
                risk_level,
                dumps_json(trigger_conditions or {}),
                blocked,
                str(qc_run.get("qc_run_id") or ""),
                str(qc_run.get("capability_type") or "medication_analysis"),
                utc_now_iso(),
            ),
        )
        return finding_id

    def _insert_assertion_evidence(
        self,
        conn,
        *,
        finding_id: str,
        source_scope: str,
        source_kind: str,
        source_id: str | None = None,
        source_chunk_id: str | None = None,
        kb_chunk_id: str | None = None,
    ) -> None:
        execute(
            conn,
            """
            INSERT INTO evidence_links(
              evidence_id, finding_id, quote_text, source_scope, source_kind, source_id,
              source_chunk_id, kb_chunk_id, anchor_owner_kind, anchor_owner_id, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(uuid.uuid4()),
                finding_id,
                "证据摘录",
                source_scope,
                source_kind,
                source_id or str(uuid.uuid4()),
                source_chunk_id,
                kb_chunk_id,
                "finding",
                finding_id,
                utc_now_iso(),
            ),
        )

    def _insert_kb_doc(
        self,
        conn,
        *,
        doc_type: str = "guideline",
        kb_tier: str = "system",
    ) -> tuple[str, str]:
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
            (
                doc_id,
                "policy doc" if doc_type == "policy" else "kb doc",
                doc_type,
                "done",
                "success",
                "done",
                now,
                kb_tier,
                "system",
            ),
        )
        execute(
            conn,
            """
            INSERT INTO kb_chunks(kb_chunk_id, doc_id, chunk_order, page_no, paragraph_id, chunk_text, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (chunk_id, doc_id, 0, 1, "p1", "政策条款", now),
        )
        return doc_id, chunk_id

    def _insert_hybrid_artifacts(
        self,
        conn,
        *,
        run_id: str,
        case_skill_run_id: str | None = None,
        missing: set[str] | None = None,
        status: str = "completed",
    ) -> None:
        qc_run_id = case_skill_run_id or ""
        if not qc_run_id:
            qc_run = fetch_one(
                conn,
                "SELECT qc_run_id FROM qc_run WHERE review_run_id = %s ORDER BY attempt_no DESC LIMIT 1",
                (run_id,),
            ) or {}
            qc_run_id = str(qc_run.get("qc_run_id") or "")
        now = utc_now_iso()
        for artifact_kind, title in (
            ("appeal_letter", "申诉正文"),
            ("evidence_appendix", "证据附录"),
            ("structured_findings", "结构化问题点"),
        ):
            if artifact_kind in (missing or set()):
                continue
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
                    status,
                    "{}",
                    now,
                    now,
                ),
            )

    def _insert_llm_audit_attempt(
        self,
        conn,
        *,
        run_id: str,
        logical_call_id: str,
        retry_index: int,
        task_name: str = "phase1_assertion_test",
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        status_code: int = 200,
        audit_run_id: str | None = None,
        source_kind: str = "review_run",
        source_id: str | None = None,
        qc_run_id: str | None = None,
    ) -> None:
        execute(
            conn,
            """
            INSERT INTO llm_call_audit(
              audit_call_id, logical_call_id, retry_index, source_kind, source_id, run_id, qc_run_id,
              task_name, capability, provider_id, provider_name, api_base_fingerprint,
              model_id, model_alias, model_name, config_version, status_code, prompt_tokens, completion_tokens
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(uuid.uuid4()),
                logical_call_id,
                retry_index,
                source_kind,
                source_id or run_id,
                run_id if audit_run_id is None else audit_run_id,
                qc_run_id,
                task_name,
                "reasoning",
                "test-provider",
                "Test Provider",
                "test-base",
                "test-model",
                "test-model",
                "test-model",
                1,
                status_code,
                prompt_tokens,
                completion_tokens,
            ),
        )

    def _insert_reasoning_budget_attempts(self, conn, *, run_id: str, attempt_count: int) -> None:
        logical_call_id = str(uuid.uuid4())
        for retry_index in range(attempt_count):
            self._insert_llm_audit_attempt(
                conn,
                run_id=run_id,
                logical_call_id=logical_call_id,
                retry_index=retry_index,
                task_name="run_reasoning_units",
                prompt_tokens=1,
                completion_tokens=0,
            )

    def _insert_reasoning_budget_logical_calls(self, conn, *, run_id: str, call_count: int) -> None:
        for _ in range(call_count):
            self._insert_llm_audit_attempt(
                conn,
                run_id=run_id,
                logical_call_id=str(uuid.uuid4()),
                retry_index=0,
                task_name="run_reasoning_units",
                prompt_tokens=1,
                completion_tokens=0,
            )

    def test_method_run_assertion_passes_medication_analysis_with_required_evidence(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            skill_id, draft_id, run_id = self._seed_assertion_run(
                conn,
                review_type="medication_analysis_case_review",
            )
            finding_id = self._insert_assertion_finding(conn, run_id=run_id)
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="chart_section",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb",
            )
            logical_call_id = str(uuid.uuid4())
            self._insert_llm_audit_attempt(
                conn,
                run_id=run_id,
                logical_call_id=logical_call_id,
                retry_index=0,
                task_name="run_reasoning_units",
                prompt_tokens=100,
                completion_tokens=40,
            )
            self._insert_llm_audit_attempt(
                conn,
                run_id=run_id,
                logical_call_id=logical_call_id,
                retry_index=1,
                task_name="run_reasoning_units",
                prompt_tokens=30,
                completion_tokens=10,
            )
            self._insert_llm_audit_attempt(
                conn,
                run_id=run_id,
                logical_call_id=str(uuid.uuid4()),
                retry_index=0,
                task_name="generate_report",
                prompt_tokens=20,
                completion_tokens=8,
            )

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["skill_id"], skill_id)
            self.assertEqual(assertion["skill_version_id"], draft_id)
            self.assertEqual(assertion["task_archetype"], "medication_analysis_case_review")
            self.assertEqual(assertion["status"], "succeeded")
            self.assertEqual(assertion["run_status"], "success")
            self.assertEqual(assertion["finding_count"], 1)
            self.assertEqual(assertion["non_insufficient_finding_count"], 1)
            self.assertEqual(assertion["evidence_link_count"], 2)
            self.assertEqual(assertion["findings_without_patient_evidence_count"], 0)
            self.assertEqual(assertion["findings_without_required_knowledge_evidence_count"], 0)
            self.assertFalse(assertion["fallback_only"])
            self.assertEqual(assertion["llm_call_count_actual"], 2)
            self.assertEqual(assertion["llm_attempt_count_actual"], 3)
            self.assertEqual(assertion["llm_budget_actual"]["retry_inflation"], 1)
            self.assertEqual(assertion["llm_budget_actual"]["prompt_tokens"], 150)
            self.assertEqual(assertion["llm_budget_actual"]["completion_tokens"], 58)
            by_category = {
                item["category"]: item
                for item in assertion["llm_budget_actual"]["categories"]
            }
            self.assertEqual(by_category["reasoning"]["logical_call_count"], 1)
            self.assertEqual(by_category["reasoning"]["attempt_count"], 2)
            self.assertEqual(by_category["reasoning"]["retry_inflation"], 1)
            self.assertEqual(by_category["reporting"]["logical_call_count"], 1)
            self.assertEqual(by_category["reporting"]["attempt_count"], 1)
            self.assertEqual(assertion["blocking_reasons"], [])
            self.assertEqual(assertion["next_action"]["code"], "approve")
            conn.rollback()

    def test_method_run_assertion_passes_stroke_medication_review_with_required_evidence(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="stroke_medication_review",
            )
            finding_id = self._insert_assertion_finding(conn, run_id=run_id)
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb",
            )

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["task_archetype"], "stroke_medication_review")
            self.assertEqual(assertion["status"], "succeeded")
            self.assertEqual(assertion["findings_without_patient_evidence_count"], 0)
            self.assertEqual(assertion["findings_without_required_knowledge_evidence_count"], 0)
            self.assertEqual(assertion["blocking_reasons"], [])
            conn.rollback()

    def test_method_run_assertion_allows_medication_analysis_at_budget_limit(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="medication_analysis_case_review",
            )
            finding_id = self._insert_assertion_finding(conn, run_id=run_id)
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb",
            )
            self._insert_reasoning_budget_attempts(conn, run_id=run_id, attempt_count=30)

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["status"], "succeeded")
            self.assertFalse(assertion["budget_exceeded"])
            self.assertNotIn("budget_exceeded", assertion["blocking_reasons"])
            by_category = {
                item["category"]: item
                for item in assertion["llm_budget_actual"]["categories"]
            }
            self.assertFalse(by_category["reasoning"]["budget_exceeded"])
            self.assertEqual(by_category["reasoning"]["attempt_count"], 30)
            self.assertEqual(by_category["reasoning"]["exceeded_limits"], [])
            conn.rollback()

    def test_method_run_assertion_blocks_medication_analysis_budget_exceeded(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="medication_analysis_case_review",
            )
            finding_id = self._insert_assertion_finding(conn, run_id=run_id)
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb",
            )
            self._insert_reasoning_budget_attempts(conn, run_id=run_id, attempt_count=31)

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["status"], "failed")
            self.assertTrue(assertion["budget_exceeded"])
            self.assertTrue(assertion["llm_budget_actual"]["budget_exceeded"])
            self.assertIn("budget_exceeded", assertion["blocking_reasons"])
            self.assertEqual(assertion["next_action"]["code"], "reduce_complexity")
            by_category = {
                item["category"]: item
                for item in assertion["llm_budget_actual"]["categories"]
            }
            self.assertTrue(by_category["reasoning"]["budget_exceeded"])
            self.assertEqual(by_category["reasoning"]["attempt_count"], 31)
            self.assertEqual(
                by_category["reasoning"]["exceeded_limits"][0]["code"],
                "reasoning_attempt_count_budget_exceeded",
            )
            conn.rollback()

    def test_method_run_assertion_blocks_medication_analysis_logical_call_budget_exceeded(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="medication_analysis_case_review",
            )
            finding_id = self._insert_assertion_finding(conn, run_id=run_id)
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb",
            )
            self._insert_reasoning_budget_logical_calls(conn, run_id=run_id, call_count=21)

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["status"], "failed")
            self.assertTrue(assertion["budget_exceeded"])
            self.assertIn("budget_exceeded", assertion["blocking_reasons"])
            by_category = {
                item["category"]: item
                for item in assertion["llm_budget_actual"]["categories"]
            }
            self.assertTrue(by_category["reasoning"]["budget_exceeded"])
            self.assertEqual(by_category["reasoning"]["logical_call_count"], 21)
            self.assertEqual(by_category["reasoning"]["attempt_count"], 21)
            self.assertEqual(
                by_category["reasoning"]["exceeded_limits"][0]["code"],
                "reasoning_logical_call_count_budget_exceeded",
            )
            conn.rollback()

    def test_method_run_assertion_does_not_block_chart_qc_budget_observation(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="chart_qc_case_review",
            )
            finding_id = self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="chart_qc_issue",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            self._insert_reasoning_budget_attempts(conn, run_id=run_id, attempt_count=31)

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["task_archetype"], "chart_qc_case_review")
            self.assertEqual(assertion["status"], "succeeded")
            self.assertFalse(assertion["budget_exceeded"])
            self.assertFalse(assertion["llm_budget_actual"]["budget_exceeded"])
            self.assertEqual(assertion["blocking_reasons"], [])
            by_category = {
                item["category"]: item
                for item in assertion["llm_budget_actual"]["categories"]
            }
            self.assertEqual(by_category["reasoning"]["attempt_count"], 31)
            self.assertFalse(by_category["reasoning"]["budget_exceeded"])
            conn.rollback()

    def test_method_run_assertion_counts_review_run_source_llm_audit(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="medication_analysis_case_review",
            )
            finding_id = self._insert_assertion_finding(conn, run_id=run_id)
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb",
            )
            self._insert_llm_audit_attempt(
                conn,
                run_id=run_id,
                audit_run_id="",
                source_kind="review_run",
                source_id=run_id,
                logical_call_id=str(uuid.uuid4()),
                retry_index=0,
                task_name="extract_patient_facts",
                prompt_tokens=80,
                completion_tokens=20,
            )

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["status"], "succeeded")
            self.assertEqual(assertion["llm_call_count_actual"], 1)
            self.assertEqual(assertion["llm_attempt_count_actual"], 1)
            self.assertEqual(assertion["llm_budget_actual"]["total_tokens"], 100)
            by_category = {
                item["category"]: item
                for item in assertion["llm_budget_actual"]["categories"]
            }
            self.assertEqual(by_category["preprocessing"]["logical_call_count"], 1)
            self.assertEqual(by_category["preprocessing"]["attempt_count"], 1)
            self.assertEqual(by_category["preprocessing"]["total_tokens"], 100)
            conn.rollback()

    def test_method_run_assertion_counts_qc_run_linked_llm_audit(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="chart_qc_case_review",
            )
            finding_id = self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="chart_qc_issue",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            qc_run = fetch_one(
                conn,
                "SELECT qc_run_id FROM qc_run WHERE review_run_id = %s ORDER BY attempt_no DESC LIMIT 1",
                (run_id,),
            ) or {}
            qc_run_id = str(qc_run.get("qc_run_id") or "")
            self.assertTrue(qc_run_id)
            self._insert_llm_audit_attempt(
                conn,
                run_id=run_id,
                audit_run_id="",
                source_kind="unknown",
                source_id="unrelated-source",
                qc_run_id=qc_run_id,
                logical_call_id=str(uuid.uuid4()),
                retry_index=0,
                task_name="extract_patient_facts",
                prompt_tokens=60,
                completion_tokens=15,
            )
            self._insert_llm_audit_attempt(
                conn,
                run_id=run_id,
                audit_run_id="",
                source_kind="qc_run",
                source_id=qc_run_id,
                logical_call_id=str(uuid.uuid4()),
                retry_index=0,
                task_name="run_reasoning_units",
                prompt_tokens=50,
                completion_tokens=25,
            )

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["task_archetype"], "chart_qc_case_review")
            self.assertEqual(assertion["status"], "succeeded")
            self.assertEqual(assertion["llm_call_count_actual"], 2)
            self.assertEqual(assertion["llm_attempt_count_actual"], 2)
            self.assertEqual(assertion["llm_budget_actual"]["total_tokens"], 150)
            by_category = {
                item["category"]: item
                for item in assertion["llm_budget_actual"]["categories"]
            }
            self.assertEqual(by_category["preprocessing"]["logical_call_count"], 1)
            self.assertEqual(by_category["preprocessing"]["total_tokens"], 75)
            self.assertEqual(by_category["reasoning"]["logical_call_count"], 1)
            self.assertEqual(by_category["reasoning"]["total_tokens"], 75)
            conn.rollback()

    def test_method_run_assertion_accepts_real_bind_evidence_source_literals(self) -> None:
        from app.services.skill_normalizer.dryrun_service import (
            _CASE_SOURCE_KINDS,
            _KB_SOURCE_KINDS,
            build_method_run_assertion,
        )
        from app.tools.bind_evidence import bind_evidence

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="medication_analysis_case_review",
            )
            finding_id = self._insert_assertion_finding(
                conn,
                run_id=run_id,
                trigger_conditions={"target_medications": ["阿司匹林"]},
            )
            bound = bind_evidence(
                {
                    "finding_id": finding_id,
                    "finding_type": "medication_issue",
                    "target_medication": "阿司匹林",
                    "trigger_conditions": {"target_medications": ["阿司匹林"]},
                },
                [
                    {
                        "chunk_id": "case-bind-1",
                        "_evidence_source": "case",
                        "file_id": "file-case-bind-1",
                        "doc_title": "病历记录",
                        "paragraph_id": "c1",
                        "page_no": 1,
                        "text": "入院后医嘱阿司匹林肠溶片100mg qd口服，诊疗经过记录需观察消化道出血风险。",
                        "retrieval_score": 0.91,
                    },
                    {
                        "chunk_id": "kb-bind-1",
                        "_evidence_source": "kb",
                        "doc_id": "doc-kb-bind-1",
                        "doc_title": "缺血性卒中二级预防指南",
                        "paragraph_id": "g1",
                        "page_no": 3,
                        "text": "指南推荐缺血性卒中二级预防使用抗血小板治疗，并需结合出血风险进行用药评估。",
                        "retrieval_score": 0.95,
                    },
                ],
            )
            case_items = [
                item for item in bound
                if str(item.get("source_scope") or item.get("source_kind") or "").lower() in _CASE_SOURCE_KINDS
            ]
            kb_items = [
                item for item in bound
                if str(item.get("source_scope") or item.get("source_kind") or "").lower() in _KB_SOURCE_KINDS
            ]
            self.assertTrue(case_items, bound)
            self.assertTrue(kb_items, bound)

            for item in case_items[:1] + kb_items[:1]:
                scope = str(item.get("source_scope") or "").lower()
                kind = str(item.get("source_kind") or "").lower()
                accepted_sources = _CASE_SOURCE_KINDS if item in case_items else _KB_SOURCE_KINDS
                self.assertTrue(scope in accepted_sources or kind in accepted_sources, item)
                self._insert_assertion_evidence(
                    conn,
                    finding_id=finding_id,
                    source_scope=scope,
                    source_kind=kind,
                )

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["status"], "succeeded")
            self.assertEqual(assertion["findings_without_patient_evidence_count"], 0)
            self.assertEqual(assertion["findings_without_required_knowledge_evidence_count"], 0)
            self.assertEqual(assertion["blocking_reasons"], [])
            conn.rollback()

    def test_method_run_assertion_blocks_medication_analysis_missing_knowledge_evidence(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="medication_analysis_case_review",
            )
            finding_id = self._insert_assertion_finding(conn, run_id=run_id)
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["status"], "failed")
            self.assertEqual(assertion["findings_without_patient_evidence_count"], 0)
            self.assertEqual(assertion["findings_without_required_knowledge_evidence_count"], 1)
            self.assertIn("knowledge_evidence_missing", assertion["blocking_reasons"])
            self.assertEqual(assertion["next_action"]["code"], "bind_evidence")
            conn.rollback()

    def test_method_run_assertion_blocks_stroke_medication_review_missing_knowledge_evidence(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="stroke_medication_review",
            )
            finding_id = self._insert_assertion_finding(conn, run_id=run_id)
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["status"], "failed")
            self.assertEqual(assertion["findings_without_patient_evidence_count"], 0)
            self.assertEqual(assertion["findings_without_required_knowledge_evidence_count"], 1)
            self.assertIn("knowledge_evidence_missing", assertion["blocking_reasons"])
            conn.rollback()

    def test_method_run_assertion_does_not_require_kb_evidence_for_chart_qc(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="chart_qc_case_review",
            )
            finding_id = self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="chart_qc_issue",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["task_archetype"], "chart_qc_case_review")
            self.assertEqual(assertion["status"], "succeeded")
            self.assertEqual(assertion["findings_without_required_knowledge_evidence_count"], 0)
            self.assertEqual(assertion["blocking_reasons"], [])
            conn.rollback()

    def test_method_run_assertion_passes_followup_plan_with_patient_evidence(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="followup_plan",
            )
            finding_id = self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="followup_item",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["task_archetype"], "followup_plan")
            self.assertEqual(assertion["status"], "succeeded")
            self.assertEqual(assertion["findings_without_patient_evidence_count"], 0)
            self.assertEqual(assertion["findings_without_required_knowledge_evidence_count"], 0)
            conn.rollback()

    def test_method_run_assertion_blocks_followup_plan_missing_patient_evidence(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="followup_plan",
            )
            self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="followup_item",
            )

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["status"], "failed")
            self.assertIn("patient_evidence_missing", assertion["blocking_reasons"])
            self.assertNotIn("knowledge_evidence_missing", assertion["blocking_reasons"])
            conn.rollback()

    def test_method_run_assertion_passes_insurance_appeal_with_policy_evidence_and_artifacts(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="insurance_appeal",
            )
            finding_id = self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="insurance_appeal_issue",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            policy_doc_id, _ = self._insert_kb_doc(conn, doc_type="policy")
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb",
                source_id=policy_doc_id,
            )
            self._insert_hybrid_artifacts(conn, run_id=run_id)

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["task_archetype"], "insurance_appeal")
            self.assertEqual(assertion["status"], "succeeded")
            self.assertEqual(assertion["findings_without_patient_evidence_count"], 0)
            self.assertEqual(assertion["findings_without_required_knowledge_evidence_count"], 0)
            self.assertEqual(assertion["findings_without_policy_evidence_count"], 0)
            self.assertEqual(assertion["blocking_reasons"], [])
            self.assertEqual(assertion["hybrid_gate_assertion"]["status"], "succeeded")
            self.assertEqual(set(assertion["hybrid_gate_assertion"]["present_artifact_kinds"]), {
                "appeal_letter",
                "evidence_appendix",
                "structured_findings",
            })
            self.assertEqual(assertion["next_action"]["code"], "approve")
            conn.rollback()

    def test_method_run_assertion_accepts_policy_kb_chunk_evidence(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="insurance_appeal",
            )
            finding_id = self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="insurance_appeal_issue",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            _, policy_chunk_id = self._insert_kb_doc(conn, doc_type="policy")
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb_chunk",
                source_id=policy_chunk_id,
            )
            self._insert_hybrid_artifacts(conn, run_id=run_id)

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["status"], "succeeded")
            self.assertEqual(assertion["findings_without_policy_evidence_count"], 0)
            self.assertEqual(assertion["blocking_reasons"], [])
            conn.rollback()

    def test_method_run_assertion_accepts_policy_kb_tier_marker(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="insurance_appeal",
            )
            finding_id = self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="insurance_appeal_issue",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            policy_doc_id, _ = self._insert_kb_doc(conn, doc_type="guideline", kb_tier="policy")
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb",
                source_id=policy_doc_id,
            )
            self._insert_hybrid_artifacts(conn, run_id=run_id)

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["status"], "succeeded")
            self.assertEqual(assertion["findings_without_policy_evidence_count"], 0)
            self.assertEqual(assertion["blocking_reasons"], [])
            conn.rollback()

    def test_method_run_assertion_accepts_policy_doc_type_aliases(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        for doc_type in ("payer_policy", "insurance_policy", "medical_insurance_policy"):
            with self.subTest(doc_type=doc_type):
                with get_conn() as conn:
                    _, _, run_id = self._seed_assertion_run(
                        conn,
                        review_type="insurance_appeal",
                    )
                    finding_id = self._insert_assertion_finding(
                        conn,
                        run_id=run_id,
                        finding_type="insurance_appeal_issue",
                    )
                    self._insert_assertion_evidence(
                        conn,
                        finding_id=finding_id,
                        source_scope="case",
                        source_kind="case",
                    )
                    policy_doc_id, _ = self._insert_kb_doc(conn, doc_type=doc_type)
                    self._insert_assertion_evidence(
                        conn,
                        finding_id=finding_id,
                        source_scope="kb",
                        source_kind="kb",
                        source_id=policy_doc_id,
                    )
                    self._insert_hybrid_artifacts(conn, run_id=run_id)

                    assertion = build_method_run_assertion(conn, run_id=run_id)

                    self.assertEqual(assertion["status"], "succeeded")
                    self.assertEqual(assertion["findings_without_policy_evidence_count"], 0)
                    self.assertEqual(assertion["blocking_reasons"], [])
                    conn.rollback()

    def test_method_run_assertion_accepts_policy_chunk_reference_fields(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        for field_name in ("kb_chunk_id", "source_chunk_id"):
            with self.subTest(field_name=field_name):
                with get_conn() as conn:
                    _, _, run_id = self._seed_assertion_run(
                        conn,
                        review_type="insurance_appeal",
                    )
                    finding_id = self._insert_assertion_finding(
                        conn,
                        run_id=run_id,
                        finding_type="insurance_appeal_issue",
                    )
                    self._insert_assertion_evidence(
                        conn,
                        finding_id=finding_id,
                        source_scope="case",
                        source_kind="case",
                    )
                    _, policy_chunk_id = self._insert_kb_doc(conn, doc_type="policy")
                    self._insert_assertion_evidence(
                        conn,
                        finding_id=finding_id,
                        source_scope="kb",
                        source_kind="kb",
                        **{field_name: policy_chunk_id},
                    )
                    self._insert_hybrid_artifacts(conn, run_id=run_id)

                    assertion = build_method_run_assertion(conn, run_id=run_id)

                    self.assertEqual(assertion["status"], "succeeded")
                    self.assertEqual(assertion["findings_without_policy_evidence_count"], 0)
                    self.assertEqual(assertion["blocking_reasons"], [])
                    conn.rollback()

    def test_method_run_assertion_blocks_insurance_appeal_missing_policy_evidence(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="insurance_appeal",
            )
            finding_id = self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="insurance_appeal_issue",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            self._insert_hybrid_artifacts(conn, run_id=run_id)

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["status"], "failed")
            self.assertEqual(assertion["findings_without_patient_evidence_count"], 0)
            self.assertEqual(assertion["findings_without_policy_evidence_count"], 1)
            self.assertIn("policy_evidence_missing", assertion["blocking_reasons"])
            self.assertNotIn("knowledge_evidence_missing", assertion["blocking_reasons"])
            self.assertEqual(assertion["hybrid_gate_assertion"]["status"], "failed")
            policy_check = next(
                check for check in assertion["hybrid_gate_assertion"]["checks"]
                if check["code"] == "policy_evidence"
            )
            self.assertEqual(policy_check["status"], "failed")
            self.assertEqual(assertion["next_action"]["code"], "bind_evidence")
            conn.rollback()

    def test_method_run_assertion_blocks_insurance_appeal_with_non_policy_kb_evidence(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="insurance_appeal",
            )
            finding_id = self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="insurance_appeal_issue",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            guideline_doc_id, _ = self._insert_kb_doc(conn, doc_type="guideline")
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb",
                source_id=guideline_doc_id,
            )
            self._insert_hybrid_artifacts(conn, run_id=run_id)

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["status"], "failed")
            self.assertEqual(assertion["findings_without_policy_evidence_count"], 1)
            self.assertIn("policy_evidence_missing", assertion["blocking_reasons"])
            conn.rollback()

    def test_method_run_assertion_blocks_insurance_appeal_missing_artifacts(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="insurance_appeal",
            )
            finding_id = self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="insurance_appeal_issue",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            policy_doc_id, _ = self._insert_kb_doc(conn, doc_type="policy")
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb",
                source_id=policy_doc_id,
            )
            self._insert_hybrid_artifacts(conn, run_id=run_id, missing={"evidence_appendix"})

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["status"], "failed")
            self.assertIn("artifact_output_missing", assertion["blocking_reasons"])
            self.assertEqual(assertion["hybrid_gate_assertion"]["status"], "failed")
            self.assertEqual(assertion["hybrid_gate_assertion"]["missing_artifact_kinds"], ["evidence_appendix"])
            self.assertEqual(assertion["hybrid_gate_assertion"]["missing_artifact_labels"], ["证据附录"])
            self.assertEqual(assertion["next_action"]["code"], "complete_hybrid_gate")
            conn.rollback()

    def test_method_run_assertion_ignores_inactive_insurance_appeal_artifacts(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            skill_id, _, run_id = self._seed_assertion_run(
                conn,
                review_type="insurance_appeal",
            )
            inactive_qc_run = fetch_one(
                conn,
                "SELECT qc_run_id FROM qc_run WHERE review_run_id = %s ORDER BY attempt_no DESC LIMIT 1",
                (run_id,),
            ) or {}
            inactive_qc_run_id = str(inactive_qc_run.get("qc_run_id") or "")
            execute(conn, "UPDATE qc_run SET is_active = FALSE WHERE qc_run_id = %s", (inactive_qc_run_id,))
            execute(
                conn,
                """
                INSERT INTO qc_run(
                  qc_run_id, review_run_id, run_type, skill_id, capability_type,
                  status, sequence_no, attempt_no, is_active, execution_path
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    str(uuid.uuid4()),
                    run_id,
                    "full",
                    skill_id,
                    _capability_for_review_type("insurance_appeal"),
                    "succeeded",
                    0,
                    2,
                    True,
                    "v2_declarative",
                ),
            )
            finding_id = self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="insurance_appeal_issue",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            policy_doc_id, _ = self._insert_kb_doc(conn, doc_type="policy")
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb",
                source_id=policy_doc_id,
            )
            self._insert_hybrid_artifacts(
                conn,
                run_id=run_id,
                case_skill_run_id=inactive_qc_run_id,
            )

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["status"], "failed")
            self.assertIn("artifact_output_missing", assertion["blocking_reasons"])
            self.assertEqual(
                assertion["hybrid_gate_assertion"]["missing_artifact_kinds"],
                ["appeal_letter", "evidence_appendix", "structured_findings"],
            )
            conn.rollback()

    def test_method_run_assertion_ignores_draft_insurance_appeal_artifacts(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="insurance_appeal",
            )
            finding_id = self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="insurance_appeal_issue",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            policy_doc_id, _ = self._insert_kb_doc(conn, doc_type="policy")
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb",
                source_id=policy_doc_id,
            )
            self._insert_hybrid_artifacts(conn, run_id=run_id, status="draft")

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["status"], "failed")
            self.assertIn("artifact_output_missing", assertion["blocking_reasons"])
            self.assertEqual(
                assertion["hybrid_gate_assertion"]["missing_artifact_kinds"],
                ["appeal_letter", "evidence_appendix", "structured_findings"],
            )
            conn.rollback()

    def test_method_run_assertion_flags_fallback_only(self) -> None:
        from app.services.skill_normalizer.dryrun_service import build_method_run_assertion

        with get_conn() as conn:
            _, _, run_id = self._seed_assertion_run(
                conn,
                review_type="medication_analysis_case_review",
            )
            self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="insufficient",
                risk_level="low",
                trigger_conditions={"rule_id": "system_fallback", "rule_type": "system"},
            )

            assertion = build_method_run_assertion(conn, run_id=run_id)

            self.assertEqual(assertion["status"], "failed")
            self.assertTrue(assertion["fallback_only"])
            self.assertIn("fallback_only", assertion["blocking_reasons"])
            self.assertEqual(assertion["next_action"]["code"], "revise")
            conn.rollback()

    def test_approve_medication_analysis_requires_passing_method_run_assertion(self) -> None:
        from app.services.skill_normalizer.dryrun_service import approve_dryrun

        with get_conn() as conn:
            _, draft_id, run_id, _ = self._seed_approvable_run(
                conn,
                review_type="medication_analysis_case_review",
            )
            finding_id = self._insert_assertion_finding(conn, run_id=run_id)
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )

            with self.assertRaises(ValueError) as ctx:
                approve_dryrun(
                    conn,
                    draft_version_id=draft_id,
                    run_id=run_id,
                    current_user_id="member-1",
                    is_admin=False,
                )

            self.assertIn("method_run_assertion_failed", str(ctx.exception))
            self.assertIn("knowledge_evidence_missing", str(ctx.exception))
            conn.rollback()

    def test_approve_medication_analysis_marks_version_when_assertion_passes(self) -> None:
        from app.services.skill_normalizer.dryrun_service import approve_dryrun

        with get_conn() as conn:
            _, draft_id, run_id, _ = self._seed_approvable_run(
                conn,
                review_type="medication_analysis_case_review",
            )
            finding_id = self._insert_assertion_finding(conn, run_id=run_id)
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb",
            )

            result = approve_dryrun(
                conn,
                draft_version_id=draft_id,
                run_id=run_id,
                current_user_id="member-1",
                is_admin=False,
            )

            self.assertEqual(result.run_id, run_id)
            row = fetch_one(
                conn,
                """
                SELECT last_dryrun_run_id, dryrun_approved_at
                FROM skill_versions
                WHERE skill_version_id = %s
                """,
                (draft_id,),
            )
            self.assertEqual(row["last_dryrun_run_id"], run_id)
            self.assertTrue(row["dryrun_approved_at"])
            conn.rollback()

    def test_approve_followup_plan_marks_version_when_assertion_passes(self) -> None:
        from app.services.skill_normalizer.dryrun_service import approve_dryrun

        with get_conn() as conn:
            _, draft_id, run_id, _ = self._seed_approvable_run(
                conn,
                review_type="followup_plan",
            )
            finding_id = self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="followup_item",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )

            result = approve_dryrun(
                conn,
                draft_version_id=draft_id,
                run_id=run_id,
                current_user_id="member-1",
                is_admin=False,
            )

            self.assertEqual(result.run_id, run_id)
            row = fetch_one(
                conn,
                """
                SELECT last_dryrun_run_id, dryrun_approved_at
                FROM skill_versions
                WHERE skill_version_id = %s
                """,
                (draft_id,),
            )
            self.assertEqual(row["last_dryrun_run_id"], run_id)
            self.assertTrue(row["dryrun_approved_at"])
            conn.rollback()

    def test_approve_followup_plan_rejects_budget_exceeded(self) -> None:
        from app.services.skill_normalizer.dryrun_service import approve_dryrun

        with get_conn() as conn:
            _, draft_id, run_id, _ = self._seed_approvable_run(
                conn,
                review_type="followup_plan",
            )
            finding_id = self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="followup_item",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            self._insert_reasoning_budget_attempts(conn, run_id=run_id, attempt_count=31)

            with self.assertRaises(ValueError) as ctx:
                approve_dryrun(
                    conn,
                    draft_version_id=draft_id,
                    run_id=run_id,
                    current_user_id="member-1",
                    is_admin=False,
                )

            self.assertIn("method_run_assertion_failed", str(ctx.exception))
            self.assertIn("budget_exceeded", str(ctx.exception))
            conn.rollback()

    def test_approve_insurance_appeal_marks_version_when_hybrid_assertion_passes(self) -> None:
        from app.services.skill_normalizer.dryrun_service import approve_dryrun

        with get_conn() as conn:
            _, draft_id, run_id, _ = self._seed_approvable_run(
                conn,
                review_type="insurance_appeal",
            )
            finding_id = self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="insurance_appeal_issue",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            policy_doc_id, _ = self._insert_kb_doc(conn, doc_type="policy")
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb",
                source_id=policy_doc_id,
            )
            self._insert_hybrid_artifacts(conn, run_id=run_id)

            result = approve_dryrun(
                conn,
                draft_version_id=draft_id,
                run_id=run_id,
                current_user_id="member-1",
                is_admin=False,
            )

            self.assertEqual(result.run_id, run_id)
            row = fetch_one(
                conn,
                """
                SELECT last_dryrun_run_id, dryrun_approved_at
                FROM skill_versions
                WHERE skill_version_id = %s
                """,
                (draft_id,),
            )
            self.assertEqual(row["last_dryrun_run_id"], run_id)
            self.assertTrue(row["dryrun_approved_at"])
            conn.rollback()

    def test_approve_insurance_appeal_rejects_missing_hybrid_artifact(self) -> None:
        from app.services.skill_normalizer.dryrun_service import approve_dryrun

        with get_conn() as conn:
            _, draft_id, run_id, _ = self._seed_approvable_run(
                conn,
                review_type="insurance_appeal",
            )
            finding_id = self._insert_assertion_finding(
                conn,
                run_id=run_id,
                finding_type="insurance_appeal_issue",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            policy_doc_id, _ = self._insert_kb_doc(conn, doc_type="policy")
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb",
                source_id=policy_doc_id,
            )

            with self.assertRaises(ValueError) as ctx:
                approve_dryrun(
                    conn,
                    draft_version_id=draft_id,
                    run_id=run_id,
                    current_user_id="member-1",
                    is_admin=False,
                )

            self.assertIn("method_run_assertion_failed", str(ctx.exception))
            self.assertIn("artifact_output_missing", str(ctx.exception))
            conn.rollback()

    def test_approve_medication_analysis_rejects_budget_exceeded(self) -> None:
        from app.services.skill_normalizer.dryrun_service import approve_dryrun

        with get_conn() as conn:
            _, draft_id, run_id, _ = self._seed_approvable_run(
                conn,
                review_type="medication_analysis_case_review",
            )
            finding_id = self._insert_assertion_finding(conn, run_id=run_id)
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb",
            )
            self._insert_reasoning_budget_attempts(conn, run_id=run_id, attempt_count=31)

            with self.assertRaises(ValueError) as ctx:
                approve_dryrun(
                    conn,
                    draft_version_id=draft_id,
                    run_id=run_id,
                    current_user_id="member-1",
                    is_admin=False,
                )

            self.assertIn("method_run_assertion_failed", str(ctx.exception))
            self.assertIn("budget_exceeded", str(ctx.exception))
            conn.rollback()

    def test_approve_medication_analysis_uses_run_review_types_when_selected_entry_omits_review_type(self) -> None:
        from app.services.skill_normalizer.dryrun_service import approve_dryrun

        with get_conn() as conn:
            skill_id, draft_id, run_id, _ = self._seed_approvable_run(
                conn,
                review_type="medication_analysis_case_review",
            )
            execute(
                conn,
                "UPDATE review_runs SET selected_skills_json = %s WHERE run_id = %s",
                (
                    dumps_json([
                        {
                            "skill_id": skill_id,
                            "skill_version_id": draft_id,
                            "version_label": "v0.1",
                            "capability_type": "medication_analysis",
                        }
                    ]),
                    run_id,
                ),
            )
            finding_id = self._insert_assertion_finding(conn, run_id=run_id)
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="case",
                source_kind="case",
            )
            self._insert_assertion_evidence(
                conn,
                finding_id=finding_id,
                source_scope="kb",
                source_kind="kb",
            )

            result = approve_dryrun(
                conn,
                draft_version_id=draft_id,
                run_id=run_id,
                current_user_id="member-1",
                is_admin=False,
            )

            self.assertEqual(result.run_id, run_id)
            conn.rollback()

    def test_approve_rejects_when_selected_skills_pins_other_version(self) -> None:
        from app.services.skill_normalizer.dryrun_service import approve_dryrun

        with get_conn() as conn:
            skill_id, draft_id, run_id, _ = self._seed_approvable_run(conn)
            execute(
                conn,
                "UPDATE review_runs SET selected_skills_json = %s WHERE run_id = %s",
                (
                    dumps_json([{"skill_id": skill_id, "skill_version_id": "other-version"}]),
                    run_id,
                ),
            )
            with self.assertRaises(ValueError) as ctx:
                approve_dryrun(
                    conn, draft_version_id=draft_id, run_id=run_id,
                    current_user_id="member-1", is_admin=False,
                )
            self.assertIn("dryrun_run_version_mismatch", str(ctx.exception))
            conn.rollback()

    def test_approve_rejects_when_run_review_type_mismatches_draft(self) -> None:
        from app.services.skill_normalizer.dryrun_service import approve_dryrun

        with get_conn() as conn:
            skill_id, draft_id, run_id, _ = self._seed_approvable_run(
                conn,
                review_type="medication_analysis_case_review",
            )
            execute(
                conn,
                """
                UPDATE review_runs
                   SET review_types_json = %s,
                       selected_skills_json = %s
                 WHERE run_id = %s
                """,
                (
                    dumps_json(["chart_qc_case_review"]),
                    dumps_json([
                        {
                            "skill_id": skill_id,
                            "skill_version_id": draft_id,
                            "version_label": "v0.1",
                            "capability_type": "chart_qc",
                            "review_type": "chart_qc_case_review",
                        }
                    ]),
                    run_id,
                ),
            )

            with self.assertRaises(ValueError) as ctx:
                approve_dryrun(
                    conn,
                    draft_version_id=draft_id,
                    run_id=run_id,
                    current_user_id="member-1",
                    is_admin=False,
                )

            self.assertIn("dryrun_run_review_type_mismatch", str(ctx.exception))
            conn.rollback()

    def test_approve_rejects_blocked_or_insufficient_outcome(self) -> None:
        from app.services.skill_normalizer.dryrun_service import approve_dryrun

        with get_conn() as conn:
            _, draft_id, run_id, _ = self._seed_approvable_run(conn)
            execute(
                conn,
                "UPDATE review_runs SET final_outcome = %s WHERE run_id = %s",
                ("insufficient_info", run_id),
            )
            with self.assertRaises(ValueError) as ctx:
                approve_dryrun(
                    conn, draft_version_id=draft_id, run_id=run_id,
                    current_user_id="member-1", is_admin=False,
                )
            self.assertIn("dryrun_run_outcome_not_approvable", str(ctx.exception))
            conn.rollback()

    def test_approve_rejects_when_no_v2_declarative_qc_run(self) -> None:
        from app.services.skill_normalizer.dryrun_service import approve_dryrun

        with get_conn() as conn:
            _, draft_id, run_id, qc_run_id = self._seed_approvable_run(conn)
            execute(
                conn,
                "UPDATE qc_run SET execution_path = %s WHERE qc_run_id = %s",
                ("v1", qc_run_id),
            )
            with self.assertRaises(ValueError) as ctx:
                approve_dryrun(
                    conn, draft_version_id=draft_id, run_id=run_id,
                    current_user_id="member-1", is_admin=False,
                )
            self.assertIn("dryrun_run_not_v2_declarative", str(ctx.exception))
            conn.rollback()

    def test_approve_rejects_when_qc_run_not_succeeded(self) -> None:
        from app.services.skill_normalizer.dryrun_service import approve_dryrun

        with get_conn() as conn:
            _, draft_id, run_id, qc_run_id = self._seed_approvable_run(conn)
            execute(
                conn,
                "UPDATE qc_run SET status = %s WHERE qc_run_id = %s",
                ("failed", qc_run_id),
            )
            with self.assertRaises(ValueError) as ctx:
                approve_dryrun(
                    conn, draft_version_id=draft_id, run_id=run_id,
                    current_user_id="member-1", is_admin=False,
                )
            self.assertIn("dryrun_run_qc_not_succeeded", str(ctx.exception))
            conn.rollback()

    def test_run_dryrun_rejects_blank_review_type(self) -> None:
        """Regression: the prior guard only rejected non-empty review_types
        not in the supported set. A skill row with blank applicable_review_type
        slipped through and the worker force-enabled V2 anyway via run_purpose=
        authoring_dryrun, dispatching a run with review_types_json=[""].
        Blank must fail closed too — same semantics as
        _nl_authoring_supports_review_type."""
        from app.services.skill_normalizer.dryrun_service import run_dryrun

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
                # applicable_review_type='' simulates a legacy row that lost
                # its review_type at some point.
                (
                    skill_id, "blank review_type", f"blank_{uuid.uuid4().hex[:8]}",
                    "record", "", "draft", "member-1", "member-1", now, now,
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
                (
                    draft_id, skill_id, "v0.1", "guideline_doc",
                    "nl_clinical_method_authoring_v1", 0, now,
                ),
            )
            with self.assertRaises(ValueError) as ctx:
                run_dryrun(
                    conn, draft_version_id=draft_id, fixture_id="fixture-1",
                    current_user_id="member-1", is_admin=False,
                )
            self.assertIn("applicable_review_type_not_supported_by_nl_authoring", str(ctx.exception))
            conn.rollback()

    def test_run_dryrun_rejects_manual_draft(self) -> None:
        """Regression: /skill-normalize/dryrun forces V2 via run_purpose=
        authoring_dryrun in the worker. _load_draft_for_dryrun must therefore
        refuse drafts whose authoring_source isn't nl_clinical_method_authoring_v1
        — otherwise a manual / imported chart_qc draft could ride the NL
        authoring V2 override and later get approved when its qc_run succeeds."""
        from app.services.skill_normalizer.dryrun_service import run_dryrun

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
                    "record", "chart_qc_case_review", "draft", "member-1", "member-1", now, now,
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
                # authoring_source='manual' simulates a markdown-imported draft
                (draft_id, skill_id, "v0.1", "guideline_doc", "manual", 0, now),
            )
            with self.assertRaises(ValueError) as ctx:
                run_dryrun(
                    conn, draft_version_id=draft_id, fixture_id="fixture-1",
                    current_user_id="member-1", is_admin=False,
                )
            self.assertIn("draft_not_nl_authored", str(ctx.exception))
            conn.rollback()

    def test_approve_rejects_manual_draft(self) -> None:
        """Regression: even if a non-NL draft somehow has a successful run row
        attached (manual fixture insert, leftover dryrun fields from a prior
        flow), approve_dryrun must reject it because _load_draft_for_dryrun
        gates on authoring_source. Otherwise approve would bless a foreign
        draft and let it travel to publish."""
        from app.services.skill_normalizer.dryrun_service import approve_dryrun

        with get_conn() as conn:
            skill_id, draft_id, run_id, _ = self._seed_approvable_run(conn)
            execute(
                conn,
                "UPDATE skill_versions SET authoring_source = %s WHERE skill_version_id = %s",
                ("manual", draft_id),
            )
            with self.assertRaises(ValueError) as ctx:
                approve_dryrun(
                    conn, draft_version_id=draft_id, run_id=run_id,
                    current_user_id="member-1", is_admin=False,
                )
            self.assertIn("draft_not_nl_authored", str(ctx.exception))
            conn.rollback()

    def test_approve_rejects_when_only_system_fallback_finding(self) -> None:
        from app.services.skill_normalizer.dryrun_service import approve_dryrun

        with get_conn() as conn:
            skill_id, draft_id, run_id, qc_run_id = self._seed_approvable_run(conn)
            execute(
                conn,
                """
                INSERT INTO findings(
                  finding_id, run_id, case_skill_run_id, capability_type,
                  finding_type, risk_level, trigger_conditions_json, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    str(uuid.uuid4()), run_id, qc_run_id, "chart_qc",
                    "insufficient", "low",
                    dumps_json({"rule_id": "system_fallback", "rule_type": "system"}),
                    utc_now_iso(),
                ),
            )
            with self.assertRaises(ValueError) as ctx:
                approve_dryrun(
                    conn, draft_version_id=draft_id, run_id=run_id,
                    current_user_id="member-1", is_admin=False,
                )
            self.assertIn("dryrun_run_fallback_only", str(ctx.exception))
            conn.rollback()
