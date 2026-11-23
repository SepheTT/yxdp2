"""Scheduling API admission and history against a private PostgreSQL schema."""
from tests.support import test_env  # noqa: F401

import json
import unittest
import uuid
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.api.v1.scheduled_tasks import router
from app.api.v1.skill_runs import router as skill_runs_router
from app.api.v1.skills import router as skills_router
from app.schemas.auth import CurrentUser
from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER
from tests.unit import test_patient_record_api


ROOT = "/api/v1/scheduled-tasks"


class ScheduledSelectabilityPG(unittest.TestCase):
    setUpClass = classmethod(test_patient_record_api.PatientRecordApiTests.setUpClass.__func__)
    connection = test_patient_record_api.PatientRecordApiTests.connection

    def setUp(self):
        self.actor = uuid.uuid4().hex
        self.other = uuid.uuid4().hex
        self.role = "member"
        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        app.include_router(skills_router, prefix="/api/v1")
        app.include_router(skill_runs_router, prefix="/api/v1")
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id=self.actor, role=self.role, display_name="合成账号", department="合成部门", auth_method="debug",
        )
        app.dependency_overrides[get_db] = self.route_connection
        self.client = TestClient(app)
        self.enterContext(patch("app.api.v1.scheduled_tasks.get_conn", self.connection))
        self.enterContext(patch("app.services.scheduled_task_service._publish_crud_event"))

    def route_connection(self):
        with self.connection() as conn:
            yield conn

    def skill(self, scope="shared", fields=None, *, owner=None, adapter=None):
        key = uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute(
                """INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,
                   execution_profile,skill_scope,status,owner_user_id,visibility_scope,created_at,updated_at)
                   VALUES(%s,'合成能力',%s,'general','general','general_flexible','general','published',%s,%s,'fixture','fixture')""",
                (key, key, owner or self.other, scope),
            )
        return key, self.version(key, fields, adapter=adapter)

    def version(self, key, fields=None, *, adapter=None, created="2026-01-01"):
        version = uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute(
                """INSERT INTO skill_versions(skill_version_id,skill_id,version_label,runtime_mode,runtime_status,
                   is_published,input_schema_json,runtime_adapter,created_at)
                   VALUES(%s,%s,'合成版','default','ready',1,%s,%s,%s)""",
                (version, key, json.dumps({"fields": fields or []}), adapter, created),
            )
        return version

    def create(self, skill_id, pin=None, **kwargs):
        return self.client.post(ROOT, json={
            "task_name": "合成定时任务", "skill_id": skill_id, "skill_version_id": pin,
            "trigger_type": "interval", "interval_seconds": 3600, "input_text": "固定要求", **kwargs,
        })

    def catalog(self, target=None):
        params = dict(zip(("skill_id", "skill_version_id"), target)) if target else None
        response = self.client.get(ROOT + "/selectable-skills", params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return {item["skill_id"]: item for item in response.json()}

    def test_member_shared_and_denied_targets_match_catalog_post_and_patch(self):
        shared = self.skill()
        owned = self.skill("user", owner=self.actor)
        hidden = self.skill(adapter=DEFAULT_AGENT_RUNTIME_ADAPTER)
        private = self.skill("user")
        material = self.skill(fields=[{"key": "record", "type": "encounter", "required": False}])
        unavailable = self.skill("system")
        legacy = self.skill("user")
        installed = self.skill("user")
        with self.connection() as conn:
            for (skill, version), user in ((legacy, "system"), (installed, self.actor)):
                conn.execute("""INSERT INTO skill_market_listings(listing_id,skill_id,created_at,updated_at)
                              VALUES(%s,%s,'fixture','fixture')""", (skill, skill))
                conn.execute("""INSERT INTO skill_installs(install_id,user_id,listing_id,installed_skill_id,
                              installed_version_id,installed_at,updated_at,pin_version)
                              VALUES(%s,%s,%s,%s,%s,'fixture','fixture',TRUE)""",
                             (skill, user, skill, skill, version))
            conn.execute("UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s", (unavailable[1],))
        with patch("app.services.skill_runtime_policy._runtime_policy_enforcement_mode", return_value="off"):
            catalog = self.catalog()
            for good in (shared, owned, installed):
                self.assertIn(good[0], catalog)
            task = self.create(*shared)
            self.assertEqual(task.status_code, 200, task.text)
            task_url = ROOT + "/" + task.json()["task_id"]
            for bad in (hidden, private, material, unavailable, legacy):
                with self.subTest(target=bad):
                    self.assertNotIn(bad[0], catalog)
                    self.assertEqual(self.catalog(bad), {})
                    self.assertEqual(self.create(*bad).status_code, 422)
                    self.assertEqual(self.client.patch(task_url, json={"skill_id": bad[0]}).status_code, 422)
            saved = self.client.get(task_url).json()
            self.assertEqual((saved["skill_id"], saved["skill_version_id"]), shared)
            self.assertEqual(self.client.get(ROOT).json()["total"], 1)
        self.assertEqual(self.create(*shared, network_enabled=True).status_code, 403)
        self.assertEqual(self.client.patch(task_url, json={"network_enabled": True}).status_code, 403)
        self.assertEqual(self.client.get(ROOT+"/selectable-skills", params={"skill_id": shared[0]}).status_code, 422)
        self.role = "viewer"
        self.assertEqual(self.client.get(ROOT + "/selectable-skills").status_code, 403)
        self.role, self.actor = "member", self.other
        for method, url in [("get", task_url), ("delete", task_url), ("post", task_url + "/run")]:
            self.assertEqual(self.client.request(method, url).status_code, 403)

    def test_old_text_pin_survives_edit_when_default_version_needs_material(self):
        skill, pin = self.skill(fields=[{"type": "text", "required": True}])
        saved = self.create(skill, pin)
        task_url = ROOT + "/" + saved.json()["task_id"]
        self.version(skill, [{"type": "file", "required": True}], created="2026-02-01")
        self.assertNotIn(skill, self.catalog())
        self.assertTrue(self.catalog((skill, pin))[skill]["requires_input_text"])
        self.assertEqual(self.client.patch(task_url, json={"input_text": " "}).status_code, 422)
        patched = self.client.patch(task_url, json={"skill_id": skill, "task_name": "新的合成名称"})
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(patched.json()["skill_version_id"], pin)
        self.assertEqual(patched.json()["input_text"], "固定要求")
        replacement = self.skill()
        self.assertIsNone(self.client.patch(task_url, json={"skill_id": replacement[0]}).json()["skill_version_id"])

    def test_archived_paused_task_moves_to_history_through_pagination(self):
        archived_skill = self.skill()
        current_skill = self.skill()
        old = self.create(*archived_skill).json()["task_id"]
        active = self.create(*current_skill).json()["task_id"]
        old_url = ROOT + "/" + old
        self.assertEqual(self.client.post(old_url + "/pause").status_code, 200)
        with self.connection() as conn:
            conn.execute("UPDATE skills SET status='archived',archived_at='fixture' WHERE skill_id=%s", (archived_skill[0],))
        for filter_name, task_id in (("current", active), ("history", old)):
            view = self.client.get(ROOT, params={"status": filter_name, "limit": 1})
            self.assertEqual(view.status_code, 200, view.text)
            self.assertEqual((view.json()["total"], view.json()["items"][0]["task_id"]), (1, task_id))
        self.assertEqual(self.client.get(old_url).json()["config_error_reason"], "skill_archived")
        self.assertNotIn(archived_skill[0], self.catalog())

    def queue_retry(self, skill, version):
        response = self.create(skill, version)
        self.assertEqual(response.status_code, 200, response.text)
        task_id = response.json()["task_id"]
        run_id = uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute(
                "UPDATE scheduled_tasks SET current_run_id=%s WHERE task_id=%s",
                (run_id, task_id),
            )
            conn.execute(
                """INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,
                   created_at,scheduled_task_id,run_purpose,options_json)
                   VALUES(%s,%s,%s,%s,'固定要求','queued','fixture',%s,'scheduled_task','{"retry_attempt":1}')""",
                (run_id, skill, version, self.actor, task_id),
            )
        return task_id, run_id

    def test_denied_retry_finishes_the_same_run_in_task_detail(self):
        from app import scheduled_worker as worker

        skill, version = self.skill()
        task_id, run_id = self.queue_retry(skill, version)
        with self.connection() as conn:
            conn.execute("UPDATE skills SET status='archived' WHERE skill_id=%s", (skill,))

        with (
            patch.object(worker, "get_conn", self.connection),
            patch.object(worker, "_run_skill") as run,
            patch.object(worker, "_notify_if_needed") as notify,
        ):
            worker._execute_sync(task_id, run_id, 1)
        run.assert_not_called()
        detail = self.client.get(ROOT + "/" + task_id).json()
        previous = detail["recent_runs"][0]
        self.assertEqual((previous["run_id"], previous["status"], previous["retry_attempt"]), (run_id, "failed", 1))
        self.assertEqual(previous["error"], "这个能力已下线，请另选一个能力。")
        notify.assert_called_once()
        self.assertEqual(notify.call_args.args[1], {"status": "failed", "error": previous["error"]})
        self.assertIsNone(detail["current_run_id"])
        self.assertEqual(detail["last_run_id"], run_id)
        with self.connection() as conn:
            self.assertIsNotNone(conn.execute("SELECT ended_at FROM general_runs WHERE run_id=%s", (run_id,)).fetchone()["ended_at"])

    def test_archiving_skill_finishes_paused_interval_retry_in_task_detail(self):
        from app import scheduled_worker as worker

        skill, version = self.skill(owner=self.actor)
        task_id, run_id = self.queue_retry(skill, version)
        task_url = ROOT + "/" + task_id
        archived = self.client.patch(f"/api/v1/skills/{skill}/archive", json={"reason": "合成归档"})
        self.assertEqual(archived.status_code, 200, archived.text)
        paused = self.client.get(task_url).json()
        self.assertFalse(paused["is_active"])
        self.assertEqual(paused["config_error_reason"], "skill_archived")
        self.assertEqual(paused["recent_runs"][0]["status"], "queued")

        with patch.object(worker, "get_conn", self.connection), patch.object(worker, "_run_skill") as run:
            worker._execute_sync(task_id, run_id, 1)
        run.assert_not_called()
        detail = self.client.get(task_url).json()
        previous = detail["recent_runs"][0]
        self.assertEqual(
            (previous["run_id"], previous["status"], previous["error"], previous["retry_attempt"]),
            (run_id, "failed", "任务已暂停，后续重试已停止", 1),
        )
        self.assertIsNone(detail["current_run_id"])
        with self.connection() as conn:
            self.assertIsNotNone(conn.execute(
                "SELECT ended_at FROM general_runs WHERE run_id=%s", (run_id,),
            ).fetchone()["ended_at"])

    def test_denied_retry_preserves_run_cancelled_by_user(self):
        from app import scheduled_worker as worker

        skill, version = self.skill(owner=self.actor)
        task_id, run_id = self.queue_retry(skill, version)
        cancelled = self.client.post(f"/api/v1/skill-runs/{run_id}/cancel")
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        before_task = self.client.get(ROOT + "/" + task_id).json()
        self.assertEqual(before_task["current_run_id"], run_id)
        run_state_sql = "SELECT status, error_text, ended_at FROM general_runs WHERE run_id=%s"
        with self.connection() as conn:
            before = conn.execute(run_state_sql, (run_id,)).fetchone()
            conn.execute("UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s", (version,))
        self.assertEqual((before["status"], before["error_text"]), ("cancelled", "user_stop"))
        self.assertIsNotNone(before["ended_at"])

        with (
            patch.object(worker, "get_conn", self.connection),
            patch.object(worker, "_notify_if_needed") as notify,
            patch.object(worker, "_run_skill") as run,
        ):
            worker._execute_sync(task_id, run_id, 1)
        run.assert_not_called()
        detail = self.client.get(ROOT + "/" + task_id).json()
        previous = detail["recent_runs"][0]
        self.assertEqual((previous["run_id"], previous["status"], previous["error"]), (run_id, "cancelled", "user_stop"))
        with self.connection() as conn:
            self.assertEqual(conn.execute(run_state_sql, (run_id,)).fetchone(), before)
        self.assertIsNone(detail["current_run_id"])
        for key in ("last_run_id", "last_run_at", "last_run_status", "total_runs", "total_failures"):
            self.assertEqual(detail[key], before_task[key], key)
        notify.assert_not_called()

    def test_late_retry_does_not_settle_a_run_already_closed_by_janitor(self):
        from app import scheduled_worker as worker
        from app.services.general_task_service import janitor_cleanup_stale_general_runs

        skill, version = self.skill(owner=self.actor)
        task_id, run_id = self.queue_retry(skill, version)
        task_url = ROOT + "/" + task_id
        paused = self.client.post(task_url + "/pause")
        self.assertEqual(paused.status_code, 200, paused.text)
        with self.connection() as conn:
            conn.execute(
                "UPDATE general_runs SET created_at='2000-01-01T00:00:00+00:00' WHERE run_id=%s", (run_id,),
            )
            self.assertEqual(janitor_cleanup_stale_general_runs(conn), 1)
        detail = self.client.get(task_url).json()
        self.assertIsNone(detail["current_run_id"])
        self.assertEqual((detail["total_runs"], detail["total_failures"]), (1, 1))
        self.assertEqual(detail["last_run_id"], run_id)
        self.assertEqual(detail["recent_runs"][0]["status"], "failed")
        settled_fields = ("total_runs", "total_failures", "last_run_id", "last_run_at", "last_run_status", "recent_runs")

        for current_run_id in (None, uuid.uuid4().hex):
            with self.subTest(current_run_id=current_run_id):
                if current_run_id:
                    with self.connection() as conn:
                        conn.execute(
                            "UPDATE scheduled_tasks SET current_run_id=%s WHERE task_id=%s", (current_run_id, task_id),
                        )
                with (
                    patch.object(worker, "get_conn", self.connection),
                    patch.object(worker, "_run_skill") as run,
                    patch.object(worker, "_notify_if_needed") as notify,
                ):
                    worker._execute_sync(task_id, run_id, 1)
                run.assert_not_called()
                notify.assert_not_called()
                after = self.client.get(task_url).json()
                self.assertEqual({key: after[key] for key in settled_fields}, {key: detail[key] for key in settled_fields})
                self.assertEqual(after["current_run_id"], current_run_id)

    def test_plain_text_history_requires_matching_task_actor_skill_and_version(self):
        from app import scheduled_worker as worker

        skill, version = self.skill()
        task = self.create(skill).json()
        run_id = uuid.uuid4().hex
        previous = uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute(
                """INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,
                   created_at,scheduled_task_id,run_purpose,output)
                   VALUES(%s,%s,%s,%s,'固定要求','success','fixture',%s,'scheduled_task','同一任务的结果')""",
                (previous, skill, version, self.actor, task["task_id"]),
            )

        def executed_input():
            with self.connection() as conn:
                conn.execute("UPDATE scheduled_tasks SET current_run_id=%s WHERE task_id=%s", (run_id, task["task_id"]))
            with (
                patch.object(worker, "get_conn", self.connection),
                patch.object(worker, "_sync_lease_and_stamp"),
                patch.object(worker, "_notify_if_needed"),
                patch("app.services.general_task_service.run_skill_sync", return_value={"run_id": run_id}) as run,
            ):
                worker._execute_sync(task["task_id"], run_id, 0)
            return run.call_args.kwargs["input_text"]

        self.assertEqual(executed_input(), "固定要求")
        with self.connection() as conn:
            conn.execute("UPDATE scheduled_tasks SET last_run_id=%s WHERE task_id=%s", (previous, task["task_id"]))
        self.assertIn("同一任务的结果", executed_input())
        alternative_version = self.version(skill, created="2025-01-01")
        other_skill, other_version = self.skill()
        other_task = self.create(other_skill, other_version).json()
        for column, original, unrelated in (
            ("scheduled_task_id", task["task_id"], other_task["task_id"]),
            ("user_id", self.actor, self.other),
            ("skill_version_id", version, alternative_version),
        ):
            with self.subTest(column=column):
                with self.connection() as conn:
                    conn.execute(f"UPDATE general_runs SET {column}=%s WHERE run_id=%s", (unrelated, previous))
                    conn.execute("UPDATE scheduled_tasks SET last_run_id=%s WHERE task_id=%s", (previous, task["task_id"]))
                self.assertEqual(executed_input(), "固定要求")
                with self.connection() as conn:
                    conn.execute(f"UPDATE general_runs SET {column}=%s WHERE run_id=%s", (original, previous))

        url = ROOT + "/" + task["task_id"]
        self.assertEqual(self.client.patch(url, json={"skill_id": other_skill}).status_code, 200)
        with self.connection() as conn:
            conn.execute("UPDATE scheduled_tasks SET last_run_id=%s WHERE task_id=%s", (previous, task["task_id"]))
        self.assertEqual(executed_input(), "固定要求")

    def test_existing_code_block_task_exposes_network_setting_and_admin_can_switch_it_off(self):
        self.role = "admin"
        skill, version = self.skill(owner=self.actor)
        with self.connection() as conn:
            conn.execute(
                """UPDATE skill_versions SET runtime_mode='deep_agent',execution_protocol='code_block_v1',
                   bundle_root_path='/synthetic/bundle' WHERE skill_version_id=%s""",
                (version,),
            )
        task = self.create(skill, version, network_enabled=True, timeout_seconds=425)
        self.assertEqual(task.status_code, 200, task.text)
        url = ROOT + "/" + task.json()["task_id"]
        previous = self.client.get(url).json()
        self.assertTrue(previous["supports_sandbox_settings"])
        self.assertTrue(self.catalog((skill, version))[skill]["supports_sandbox_settings"])
        self.assertTrue(previous["network_enabled"])
        self.assertEqual(previous["timeout_seconds"], 425)
        self.assertEqual(self.client.patch(url, json={"network_enabled": False}).status_code, 200)
        self.assertFalse(self.client.get(url).json()["network_enabled"])
        self.role = "member"
        self.assertEqual(self.client.patch(url, json={"network_enabled": True}).status_code, 403)
        self.assertFalse(self.client.get(url).json()["network_enabled"])
