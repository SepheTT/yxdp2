"""Retired execution profiles may enter the archive, but never become usable."""
from __future__ import annotations

import json
import unittest
import uuid
from dataclasses import replace
from unittest.mock import patch

import psycopg
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.api.v1.skills import router
from app.core import database_pg
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from app.services import skill_lifecycle_service as lifecycle
from tests.unit import test_patient_record_api as fixture


RESTORE_MESSAGE = "这项技能属于已停用的旧执行方式，不能恢复为可用；如需查看历史仍可在已归档中打开"


class RetiredProfileArchivePG(unittest.TestCase):
    setUpClass = classmethod(fixture.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.PatientRecordApiTests.tearDownClass.__func__)
    connection = fixture.PatientRecordApiTests.connection

    def ensure_schema(self):
        with patch.object(database_pg, "get_engine", return_value=self.engine), patch.object(
            database_pg, "get_settings", return_value=replace(get_settings(), pg_schema=self.schema)
        ):
            database_pg.init_pg_tables()

    def constraint(self):
        with self.connection() as conn:
            return conn.execute("""SELECT oid, convalidated, pg_get_constraintdef(oid) AS definition
                FROM pg_constraint WHERE conrelid='skills'::regclass
                AND conname='ck_skills_execution_profile'""").fetchone()

    def insert_skill(self, conn, *, profile="general_flexible", status="draft", name="合成技能"):
        skill_id = uuid.uuid4().hex
        conn.execute("""INSERT INTO skills(skill_id,skill_code,skill_name,skill_category,
            applicable_review_type,skill_scope,execution_profile,status,archived_from_status,
            updated_by,created_at,updated_at)
            VALUES(%s,%s,%s,'general','general',%s,%s,%s,%s,'admin','fixture','fixture')""",
            (skill_id, skill_id, name, "case" if profile != "general_flexible" else "general",
             profile, status, "draft" if status == "archived" else None))
        version_id = uuid.uuid4().hex
        conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,
            is_published,created_at) VALUES(%s,%s,'v1',%s,'fixture')""",
            (version_id, skill_id, int(status == "published")))
        return skill_id

    def seed_legacy(self, *, status="draft", name="合成技能", check="execution_profile = 'general_flexible'"):
        # Simulate an existing row grandfathered by a NOT VALID constraint.
        # Only this test class's private schema is changed.
        with self.connection() as conn:
            conn.execute("ALTER TABLE skills DROP CONSTRAINT IF EXISTS ck_skills_execution_profile")
            skill_id = self.insert_skill(conn, profile="medical_strict", status=status, name=name)
            conn.execute("ALTER TABLE skills ADD CONSTRAINT ck_skills_execution_profile CHECK (" + check + ") NOT VALID")
        return skill_id

    def add_dependents(self, conn, skill_id):
        listing_id, task_id = uuid.uuid4().hex, uuid.uuid4().hex
        conn.execute("""INSERT INTO skill_market_listings(listing_id,skill_id,status,created_at,updated_at)
            VALUES(%s,%s,'published','fixture','fixture')""", (listing_id, skill_id))
        conn.execute("""INSERT INTO scheduled_tasks(task_id,task_name,skill_id,is_active,next_run_at,
            config_updated_at,created_at,updated_at)
            VALUES(%s,'synthetic',%s,true,'next','fixture','fixture','fixture')""", (task_id, skill_id))
        return listing_id, task_id

    def snapshot(self, conn, skill_id):
        return {
            "skill": conn.execute("SELECT * FROM skills WHERE skill_id=%s", (skill_id,)).fetchone(),
            "versions": conn.execute("SELECT * FROM skill_versions WHERE skill_id=%s ORDER BY skill_version_id", (skill_id,)).fetchall(),
            "runs": conn.execute("SELECT * FROM general_runs WHERE skill_id=%s ORDER BY run_id", (skill_id,)).fetchall(),
            "listings": conn.execute("SELECT * FROM skill_market_listings WHERE skill_id=%s ORDER BY listing_id", (skill_id,)).fetchall(),
            "tasks": conn.execute("SELECT * FROM scheduled_tasks WHERE skill_id=%s ORDER BY task_id", (skill_id,)).fetchall(),
        }

    def test_fresh_schema_and_repeated_startup_keep_target_constraint_oid(self):
        with self.connection() as conn:
            conn.execute("ALTER TABLE skills DROP CONSTRAINT ck_skills_execution_profile")
        self.ensure_schema()
        first = self.constraint()
        self.assertIn("'archived'", first["definition"])
        self.assertFalse(first["convalidated"])
        for _ in range(2):
            self.ensure_schema()
            self.assertEqual(self.constraint(), first)

    def test_existing_constraints_upgrade_without_reinterpreting_legacy_rows(self):
        for check in ("execution_profile = 'general_flexible'",
                      "execution_profile IN ('general_flexible', 'medical_strict')"):
            with self.subTest(check=check):
                skill_id = self.seed_legacy(check=check)
                with self.connection() as conn:
                    before = self.snapshot(conn, skill_id)
                self.ensure_schema()
                migrated = self.constraint()
                self.assertIn("'archived'", migrated["definition"])
                self.assertFalse(migrated["convalidated"])
                self.ensure_schema()
                self.assertEqual(self.constraint(), migrated)
                with self.connection() as conn:
                    self.assertEqual(self.snapshot(conn, skill_id), before)

    def test_retired_draft_and_published_archive_keep_side_effects_and_history(self):
        for name in ("用药合成技能", "收费合成技能", "检查合成技能"):
            for status in ("draft", "published"):
                with self.subTest(name=name, status=status):
                    skill_id = self.seed_legacy(status=status, name=name)
                    self.ensure_schema()
                    with self.connection() as conn:
                        listing_id, task_id = self.add_dependents(conn, skill_id)
                        version_id = conn.execute("SELECT skill_version_id FROM skill_versions WHERE skill_id=%s", (skill_id,)).fetchone()["skill_version_id"]
                        conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,
                            input_text,engine_profile,status,run_purpose,created_at)
                            VALUES(%s,%s,%s,'admin','synthetic','general_flexible','success','studio_eval','fixture')""",
                            (uuid.uuid4().hex, skill_id, version_id))
                        before = self.snapshot(conn, skill_id)
                        archived = lifecycle.archive_skill(conn, skill_id, archived_by="admin", reason="已退役")
                        skill = archived["skill"]
                        self.assertEqual(skill["status"], "archived")
                        self.assertEqual(skill["execution_profile"], "medical_strict")
                        self.assertEqual(skill["archived_from_status"], status)
                        self.assertTrue(skill["archived_at"])
                        self.assertEqual(skill["archived_by"], "admin")
                        self.assertEqual(skill["archived_reason"], "已退役")
                        self.assertEqual(json.loads(skill["lifecycle_history_json"])[-1]["action"], "archive")
                        after = self.snapshot(conn, skill_id)
                        self.assertEqual(after["versions"], before["versions"])
                        self.assertEqual(after["runs"], before["runs"])
                        self.assertEqual(after["listings"][0]["listing_id"], listing_id)
                        self.assertEqual(after["listings"][0]["status"], "archived")
                        self.assertEqual(after["tasks"][0]["task_id"], task_id)
                        self.assertFalse(after["tasks"][0]["is_active"])
                        self.assertIsNone(after["tasks"][0]["next_run_at"])

    def test_retired_restore_and_snapshot_restore_are_rejected_before_writes(self):
        skill_id = self.seed_legacy(status="archived")
        self.ensure_schema()
        with self.connection() as conn:
            self.add_dependents(conn, skill_id)
            before = self.snapshot(conn, skill_id)
            for previous_state in (None, {"skill": {"status": "draft"}}, {"skill": {"status": "published"}}):
                with self.subTest(previous_state=previous_state):
                    with self.assertRaisesRegex(ValueError, RESTORE_MESSAGE):
                        lifecycle.restore_skill(conn, skill_id, previous_state=previous_state)
                    self.assertEqual(self.snapshot(conn, skill_id), before)

    def test_retired_restore_http_returns_explicit_business_error(self):
        skill_id = self.seed_legacy(status="archived")
        self.ensure_schema()
        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        app.dependency_overrides[get_current_user] = lambda: CurrentUser("admin", "admin", "test", "test")

        def db_conn():
            with self.connection() as conn:
                yield conn

        app.dependency_overrides[get_db] = db_conn
        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.patch(f"/api/v1/skills/{skill_id}/restore")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"], RESTORE_MESSAGE)

    def test_general_profile_archive_and_both_restore_paths_keep_behavior(self):
        self.ensure_schema()
        for status in ("draft", "published"):
            for use_snapshot in (False, True):
                with self.subTest(status=status, use_snapshot=use_snapshot), self.connection() as conn:
                    skill_id = self.insert_skill(conn, status=status)
                    self.add_dependents(conn, skill_id)
                    before = self.snapshot(conn, skill_id)
                    previous = lifecycle.capture_lifecycle_state(conn, skill_id)
                    lifecycle.archive_skill(conn, skill_id, archived_by="admin")
                    restored = lifecycle.restore_skill(conn, skill_id, previous_state=previous if use_snapshot else None)
                    self.assertEqual(restored["status"], status)
                    self.assertEqual(restored["execution_profile"], "general_flexible")
                    after = self.snapshot(conn, skill_id)
                    self.assertEqual(after["versions"], before["versions"])
                    if use_snapshot:
                        self.assertEqual(after["listings"], before["listings"])
                        self.assertEqual(after["tasks"], before["tasks"])

    def test_constraint_still_rejects_non_archived_retired_profiles(self):
        self.ensure_schema()
        with self.connection() as conn:
            skill_id = self.insert_skill(conn, profile="medical_strict", status="archived")
            for status in ("draft", "published"):
                with self.subTest(operation="update", status=status):
                    with self.assertRaises(psycopg.errors.CheckViolation), conn.transaction():
                        conn.execute("UPDATE skills SET status=%s WHERE skill_id=%s", (status, skill_id))
                with self.subTest(operation="insert", status=status):
                    with self.assertRaises(psycopg.errors.CheckViolation), conn.transaction():
                        self.insert_skill(conn, profile="medical_strict", status=status)
