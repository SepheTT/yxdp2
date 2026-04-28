from __future__ import annotations

import os
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import execute, fetch_one, get_conn, init_db, utc_now_iso
from app.services.skill_normalizer.alerting import check_and_alert
from app.services.skill_normalizer.models import SourceSpec
from app.services.skill_normalizer.pipeline import preview_draft, publish_draft
from app.services.skill_normalizer.restriction import grant_approval_token, resolve_alert


class TestAlertResolveToRollback(unittest.TestCase):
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

    def _insert_version_pair(self, conn) -> tuple[str, str, str]:
        skill_id = str(uuid.uuid4())
        previous_version_id = str(uuid.uuid4())
        current_version_id = str(uuid.uuid4())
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
                "rollback skill",
                f"rollback_{uuid.uuid4().hex[:8]}",
                "record",
                "chart_qc_case_review",
                "published",
                "owner-1",
                "owner-1",
                now,
                now,
            ),
        )
        execute(
            conn,
            """
            INSERT INTO skill_versions(
              skill_version_id, skill_id, version_label, is_published, created_at
            ) VALUES (%s, %s, %s, %s, %s)
            """,
            (previous_version_id, skill_id, "v1", 0, "2026-04-17T00:00:00+00:00"),
        )
        execute(
            conn,
            """
            INSERT INTO skill_versions(
              skill_version_id, skill_id, version_label, is_published, created_at
            ) VALUES (%s, %s, %s, %s, %s)
            """,
            (current_version_id, skill_id, "v2", 1, "2026-04-18T00:00:00+00:00"),
        )
        return skill_id, previous_version_id, current_version_id

    def _insert_doc(self, conn, *, title: str) -> str:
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
            (chunk_id, doc_id, 0, 1, "p1", f"{title} 内容摘要。", now),
        )
        return doc_id

    def _mark_dryrun_approved(self, conn, *, draft_id: str, review_type: str) -> None:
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

    def test_resolve_alert_rolls_back_to_previous_version(self) -> None:
        with get_conn() as conn:
            _, previous_version_id, current_version_id = self._insert_version_pair(conn)
            alert = check_and_alert(
                conn,
                metric_name="empty_evidence_ratio",
                value=0.6,
                threshold=0.3,
                version_id=current_version_id,
                notifier=lambda user_id, task_name, payload: None,
            )

            result = resolve_alert(
                conn,
                alert_id=alert["alert_id"],
                action="rollback_to_prev",
                note="manual rollback",
                resolved_by="reviewer-1",
                notifier=lambda user_id, task_name, payload: None,
            )

            current_row = fetch_one(
                conn,
                "SELECT is_published FROM skill_versions WHERE skill_version_id = %s",
                (current_version_id,),
            )
            previous_row = fetch_one(
                conn,
                "SELECT is_published FROM skill_versions WHERE skill_version_id = %s",
                (previous_version_id,),
            )
            self.assertEqual(current_row["is_published"], 0)
            self.assertEqual(previous_row["is_published"], 1)
            self.assertEqual(result["switched_to_version_id"], previous_version_id)
            conn.rollback()

    def test_rollback_never_publishes_newer_unapproved_draft(self) -> None:
        """Regression: rollback_to_prev previously selected the newest sibling
        version by created_at, regardless of whether it was older or had ever
        been published. With current=v2 (published) plus a newer draft v3,
        resolving the v2 alert would publish v3 — promoting an unapproved
        draft. Pick must be bounded by created_at < current.created_at and
        prefer previously-published versions."""
        with get_conn() as conn:
            skill_id, previous_version_id, current_version_id = self._insert_version_pair(conn)
            # Mark v1 as previously published — most realistic prod state
            execute(
                conn,
                "UPDATE skill_versions SET method_version = %s WHERE skill_version_id = %s",
                ("1.0.0", previous_version_id),
            )
            newer_draft_version_id = str(uuid.uuid4())
            execute(
                conn,
                """
                INSERT INTO skill_versions(
                  skill_version_id, skill_id, version_label, is_published, created_at
                ) VALUES (%s, %s, %s, %s, %s)
                """,
                # v3 is newer than v2 and never approved/published
                (newer_draft_version_id, skill_id, "v3", 0, "2026-04-19T00:00:00+00:00"),
            )

            alert = check_and_alert(
                conn,
                metric_name="empty_evidence_ratio",
                value=0.6,
                threshold=0.3,
                version_id=current_version_id,
                notifier=lambda user_id, task_name, payload: None,
            )
            result = resolve_alert(
                conn,
                alert_id=alert["alert_id"],
                action="rollback_to_prev",
                note="manual rollback",
                resolved_by="reviewer-1",
                notifier=lambda user_id, task_name, payload: None,
            )

            self.assertEqual(result["switched_to_version_id"], previous_version_id)
            newer_row = fetch_one(
                conn,
                "SELECT is_published FROM skill_versions WHERE skill_version_id = %s",
                (newer_draft_version_id,),
            )
            self.assertEqual(
                newer_row["is_published"], 0,
                "rollback must never publish a newer / unapproved draft",
            )
            conn.rollback()

    def test_restricted_publish_requires_and_consumes_token(self) -> None:
        with get_conn() as conn:
            doc_id = self._insert_doc(conn, title="围手术期抗菌药指南")
            result = preview_draft(
                conn,
                nl_description="病历质控：检查围手术期抗菌药使用是否规范",
                source=SourceSpec(type="guideline_doc", doc_ids=[doc_id]),
                applicable_review_type_hint="chart_qc_case_review",
                updated_by="author-1",
                owner_user_id="author-1",
                user_id="author-1",
                is_admin=True,
                llm_intent_invoke=self._fake_intent("病历质控：检查围手术期抗菌药使用是否规范"),
                llm_ir_invoke=self._fake_ir("病历质控：检查围手术期抗菌药使用是否规范"),
            )
            self._mark_dryrun_approved(conn, draft_id=result.draft_id, review_type="chart_qc_case_review")
            execute(
                conn,
                "UPDATE skills SET publish_restricted = TRUE WHERE skill_id = %s",
                (result.skill_id,),
            )

            with self.assertRaises(ValueError) as ctx:
                publish_draft(
                    conn,
                    draft_id=result.draft_id,
                    method_version="1.0.0",
                    release_note="release",
                    current_user_id="author-1",
                    is_admin=True,
                )
            self.assertIn("publish_restricted_requires_approval_token", str(ctx.exception))

            token = grant_approval_token(conn, skill_id=result.skill_id, granted_by="head-1")
            publish_result = publish_draft(
                conn,
                draft_id=result.draft_id,
                method_version="1.0.0",
                release_note="release",
                current_user_id="author-1",
                is_admin=True,
                approval_token_id=token["token_id"],
            )
            token_row = fetch_one(
                conn,
                "SELECT consumed_at FROM skill_publish_approval_tokens WHERE token_id = %s",
                (token["token_id"],),
            )
            self.assertEqual(publish_result.status, "published")
            self.assertTrue(token_row["consumed_at"])
            conn.rollback()
