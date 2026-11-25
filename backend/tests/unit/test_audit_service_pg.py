"""Exercise the audit reads against a temporary schema with synthetic records."""
from __future__ import annotations

import json
import os
import unittest

import psycopg
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from app.api.deps import get_current_user, get_db
from app.api.v1.audits import router
from app.schemas.auth import CurrentUser
from app.services.audit_service import list_audits, list_general_task_audits
from tests.support.pg_temp_schema import set_up_temp_pg_schema


class AuditServicePostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix="admin_audit_closure")

    def setUp(self):
        self.conn = psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)

    def test_current_audit_orders_equal_timestamps_by_run_id_across_pages(self):
        self.conn.execute("""
            INSERT INTO skills(skill_id, skill_code, skill_name, skill_category,
                               applicable_review_type, created_at, updated_at)
            VALUES ('audit-synthetic', 'audit-synthetic', '合成能力', 'general',
                    'general_task', '2026-11-01', '2026-11-01')
        """)
        with self.conn.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO general_runs(run_id, skill_id, input_text, status, created_at, run_purpose)
                VALUES (%s, 'audit-synthetic', '', 'success', %s, 'production_review')
            """, [
                ("run-z", "2026-11-01"),
                ("run-b", "2026-11-02"),
                ("run-c", "2026-11-02"),
                ("run-a", "2026-11-03"),
            ])

        pages = [
            list_general_task_audits(self.conn, skill_id="audit-synthetic", page=page, page_size=2)
            for page in (1, 2)
        ]
        self.assertEqual([page["total"] for page in pages], [4, 4])
        self.assertEqual(
            [[row["run_id"] for row in page["items"]] for page in pages],
            [["run-a", "run-c"], ["run-b", "run-z"]],
        )

    def test_audit_skill_options_use_exact_visible_audit_history_and_hide_retired_skills(self):
        with self.conn.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO skills(skill_id, skill_code, skill_name, skill_category, applicable_review_type,
                                   status, archived_at, replaced_by_skill_id, created_at, updated_at)
                VALUES (%s, %s, %s, 'general', 'general_task', %s, %s, %s, 'fixture', 'fixture')
            """, [(key, key, name, state, archived, replaced) for key, name, state, archived, replaced in [
                ("current", "正式能力", "published", None, None),
                ("history", "历史能力", "published", None, None),
                ("missing", "没有运行", "published", None, None),
                ("trial", "只有试跑", "draft", None, None),
                ("child", "只有子运行", "published", None, None),
                ("outside", "只有外部运行", "published", None, None),
                ("archived", "已归档", "archived", None, None),
                ("legacy-archived", "已归档的旧记录", "published", "fixture", None),
                ("replaced", "已由新版替换", "published", None, "current"),
            ]])
            cursor.executemany("""
                INSERT INTO general_runs(run_id, skill_id, input_text, status, created_at, run_purpose,
                                         parent_run_id, external_run_id)
                VALUES (%s, %s, '', 'success', 'fixture', %s, %s, %s)
            """, [
                ("run-current", "current", "production_review", None, None),
                ("run-archived", "archived", "production_review", None, None),
                ("run-legacy-archived", "legacy-archived", "production_review", None, None),
                ("run-replaced", "replaced", "production_review", None, None),
                ("run-trial", "trial", "studio_eval", None, None),
                ("run-child", "child", "production_review", "run-current", None),
                ("run-outside", "outside", "production_review", None, "external-fixture"),
            ])
            cursor.execute("INSERT INTO review_cases(case_id,case_name,patient_id_masked,created_at) VALUES ('filter-case','合成病例','***','fixture')")
            cursor.executemany("""
                INSERT INTO review_runs(run_id,case_id,review_types_json,status,created_at)
                VALUES (%s,'filter-case','["general_task"]','success','fixture')
            """, [(run,) for run in ("review-history", "review-other", "review-unbound")])
            cursor.executemany("""
                INSERT INTO audit_runs(audit_id,run_id,skill_version_bundle_json,kb_snapshot_id,model_name,created_at)
                VALUES (%s,%s,%s,'fixture','synthetic','fixture')
            """, [
                ("audit-history", "review-history", json.dumps([{"skill_id": "history"}, {"skill_id": "archived"}])),
                ("audit-other", "review-other", json.dumps([{"skill_id": "missing-deleted-id"}])),
                ("audit-unbound", "review-unbound", "invalid-old-json"),
            ])
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: self.conn
        actor = "member"
        def current_user():
            return CurrentUser(user_id="audit-user", role=actor, display_name="合成账号", auth_method="test")
        app.dependency_overrides[get_current_user] = current_user
        with TestClient(app) as client:
            self.assertEqual(client.get("/audits/skills?kind=general").status_code, 403)
            actor = "admin"
            self.assertEqual(client.get("/audits/skills?kind=invalid").status_code, 422)
            self.assertEqual(client.get("/audits/skills?kind=general").json()["data"],
                             [{"skill_id": "current", "skill_name": "正式能力"}])
            self.assertEqual(client.get("/audits/skills?kind=review").json()["data"],
                             [{"skill_id": "history", "skill_name": "历史能力"}])
        self.assertEqual(list_audits(self.conn)["total"], 3)
        self.assertEqual([row["run_id"] for row in list_audits(self.conn, skill_id="history")["items"]],
                         ["review-history"])
        self.assertEqual(list_general_task_audits(self.conn, skill_id="archived")["total"], 1)

    def test_historical_audit_projects_operator_and_only_the_masked_object(self):
        self.conn.execute("""INSERT INTO users(user_id,username,password_hash,role,display_name,created_at,updated_at)
            VALUES('operator','operator','test-only','member','合成运行人','fixture','fixture')""")
        self.conn.execute("""INSERT INTO review_cases(case_id,case_name,patient_id_masked,created_at)
            VALUES('case','PRIVATE_CASE_NAME','MC04***','fixture')""")
        self.conn.execute("""INSERT INTO review_runs(run_id,case_id,review_types_json,status,owner_user_id,created_at)
            VALUES('review','case','[]','success','operator','2026-11-19')""")
        rows = list_audits(self.conn, page_size=20)['items']
        by_id = {row['run_id']: row for row in rows}
        self.assertEqual(by_id['review']['operator_display_name'], '合成运行人')
        self.assertEqual(by_id['review']['object_display_name'], 'MC04***')
        self.assertNotIn('PRIVATE_CASE_NAME', json.dumps(by_id['review']))

    def test_general_audit_masks_short_and_long_record_numbers_and_private_filenames(self):
        self.conn.execute("""INSERT INTO users(user_id,username,password_hash,role,display_name,created_at,updated_at)
            VALUES('operator','operator','test-only','member','合成运行人','fixture','fixture')""")
        self.conn.execute("""INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,
            created_at,updated_at) VALUES('synthetic','合成能力','synthetic','general','general_task','fixture','fixture')""")
        with self.conn.cursor() as cursor:
            cursor.executemany("""INSERT INTO files(file_id,original_name,source_channel,file_sha256,
                file_size_bytes,storage_key,created_at) VALUES(%s,%s,%s,%s,100,%s,'fixture')""", [
                ('file-upload', 'PRIVATE_UPLOAD.pdf', 'patient_record_upload', 'a' * 64, 'fixture/upload'),
                ('file-snapshot', 'PRIVATE_SNAPSHOT.json', 'patient_record_snapshot', 'b' * 64, 'fixture/snapshot'),
                ('file-table', '合成收费表.xlsx', None, 'c' * 64, 'fixture/table'),
            ])
            cursor.executemany("""INSERT INTO general_runs(run_id,skill_id,user_id,input_text,input_files_json,
                status,created_at,run_purpose) VALUES(%s,'synthetic','operator','',%s,'success','2026-11-19','production_review')""", [
                ('long-run', None), ('short-run', None),
                ('upload-run', '["file-upload"]'), ('snapshot-run', '["file-snapshot"]'), ('table-run', '["file-table"]'),
            ])
        for encounter, number, file_id, kind in (
            ('long', 'MC040000', 'file-upload', 'pdf'), ('short', 'ABCD', 'file-snapshot', 'mda_medcase'),
        ):
            self.conn.execute("INSERT INTO encounters(encounter_id,uploaded_by,created_at) VALUES(%s,'operator','fixture')",
                              (encounter,))
            self.conn.execute("INSERT INTO documents(document_id,owner_kind,created_at) VALUES(%s,'encounter','fixture')",
                              (encounter,))
            self.conn.execute("""INSERT INTO encounter_versions(version_id,encounter_id,document_id,file_id,
                file_sha256,uploaded_by,upload_sequence,idempotency_key,created_at,source_kind)
                VALUES(%s,%s,%s,%s,'fixture','operator',1,%s,'fixture',%s)""",
                (encounter, encounter, encounter, file_id, encounter, kind))
            self.conn.execute("""INSERT INTO encounter_identifiers(identifier_id,encounter_id,identifier_type,
                raw_value,normalized_value,source,source_version_id,confirmed_by,confirmed_at)
                VALUES(%s,%s,'medical_record_no',%s,%s,'manual',%s,'operator','fixture')""",
                (encounter, encounter, number, number, encounter))
            self.conn.execute("""INSERT INTO encounter_run_bindings(run_id,encounter_id,version_id,context_json,created_at)
                VALUES(%s,%s,%s,'{}','fixture')""", (encounter + '-run', encounter, encounter))

        result = list_general_task_audits(self.conn, skill_id='synthetic', page_size=20)
        self.assertEqual(result['total'], 5)
        self.assertEqual({row['operator_display_name'] for row in result['items']}, {'合成运行人'})
        self.assertEqual({row['run_id']: row['object_display_name'] for row in result['items']}, {
            'long-run': '病案号 MC04***', 'short-run': '病案号 ***', 'upload-run': '病历原件',
            'snapshot-run': '病历原件', 'table-run': '合成收费表.xlsx',
        })
        encoded = json.dumps(result)
        for private in ('MC040000', 'ABCD', 'PRIVATE_UPLOAD', 'PRIVATE_SNAPSHOT'):
            self.assertNotIn(private, encoded)

    def test_document_audit_response_masks_case_name_but_keeps_kb_source(self):
        with self.conn.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO files(file_id, original_name, file_sha256, file_size_bytes, storage_key, created_at)
                VALUES (%s, %s, %s, %s, %s, '2026-11-01')
            """, [
                ("case-file", "SYNTHETIC_PRIVATE_CASE_UPLOAD.pdf", "a" * 64, 512, "synthetic/case.pdf"),
                ("kb-file", "合成知识资料.pdf", "b" * 64, 1024, "synthetic/kb.pdf"),
            ])
            cursor.execute("""
                INSERT INTO documents(document_id, owner_kind, created_at)
                VALUES ('kb-document', 'knowledge', '2026-11-01')
            """)
            cursor.execute("""
                INSERT INTO kb_documents(doc_id, doc_title, doc_type, source_file_id, upload_status,
                                         parse_status, index_status, created_at)
                VALUES ('kb-document', '合成资料标题', 'guideline', 'kb-file',
                        'success', 'success', 'success', '2026-11-01')
            """)
            cursor.executemany("""
                INSERT INTO review_document_access_log(access_id, run_id, user_id, source_kind,
                                                       source_id, requested_page_no, access_type, created_at)
                VALUES (%s, 'audit-run', 'audit-admin', %s, %s, %s, 'download', '2026-11-02')
            """, [
                ("audit-case", "case", "case-file", 3),
                ("audit-deleted-case", "case", "missing-case-file", 2),
                ("audit-kb", "kb", "kb-document", 4),
            ])

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: self.conn
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="audit-admin", role="admin", display_name="Synthetic Admin", auth_method="test",
        )
        with TestClient(app) as client:
            response = client.get("/audits/document-access", params={"run_id": "audit-run"})
        self.assertEqual(response.status_code, 200)
        payload = response.json()["data"]
        self.assertEqual(payload["total"], 3)
        items = {row["access_id"]: row for row in payload["items"]}
        self.assertNotIn("SYNTHETIC_PRIVATE_CASE_UPLOAD", response.text)
        case = items["audit-case"]
        self.assertEqual(case["source_name"], "病历原件")
        self.assertEqual(case["source_id"], "case-file")
        self.assertEqual(case["requested_page_no"], 3)
        self.assertEqual(case["source_file_size_bytes"], 512)
        self.assertEqual(items["audit-deleted-case"]["source_name"], "病历原件")
        self.assertEqual(items["audit-kb"]["source_name"], "合成知识资料.pdf")
