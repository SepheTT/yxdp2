"""Exercise the HTTP launch and persisted version with local PostgreSQL."""
from contextlib import contextmanager
from dataclasses import replace
import unittest
import uuid
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.api.v1.skill_run import router as run_config_router
from app.api.v1.skill_runs import router
from app.api.v1.skills import router as skill_detail_router
from app.core.config import get_settings
from app.core.database import get_conn
from app.schemas.auth import CurrentUser


class CaseSkillRunInstallPGTests(unittest.TestCase):
    @contextmanager
    def launch_fixture(self, *, scope="case", case_shell=False, visibility="user", pinned=False):
        engine = "clinical" if case_shell else "general"
        mode = "chat" if case_shell else "default"
        skill_id, version_a, version_b, member, owner, listing = (uuid.uuid4().hex for _ in range(6))
        with get_conn() as conn:
            conn.execute("""INSERT INTO skills
                (skill_id,skill_code,skill_name,skill_category,applicable_review_type,
                 skill_scope,execution_profile,domain_engine,status,visibility_scope,owner_user_id,created_at,updated_at)
                VALUES (%s,%s,'fixture','general','general_task',%s,'general_flexible',
                        %s,'published',%s,%s,'2026-10-01','2026-10-01')""",
                (skill_id, skill_id, scope, engine, visibility, owner))
            conn.execute("UPDATE skills SET capability_type='chart_qc' WHERE skill_id=%s", (skill_id,))
            for version, label, date in ((version_a, "A", "2026-10-01"), (version_b, "newer private version", "2026-10-02")):
                # Private B uses a different launch contract. Routing must take
                # its metadata from A as well as writing A into the run.
                version_mode = "default" if visibility == "user" and version == version_b else mode
                conn.execute("""INSERT INTO skill_versions
                    (skill_version_id,skill_id,version_label,runtime_adapter,runtime_mode,is_published,created_at,skill_config_json)
                    VALUES (%s,%s,%s,'prompt',%s,1,%s,%s)""",
                    (version, skill_id, label, version_mode, date, '{"required_assets":["rule_assets"]}'))
            conn.execute("""INSERT INTO skill_market_listings
                (listing_id,skill_id,version_id,created_at,updated_at)
                VALUES (%s,%s,%s,'2026-10-01','2026-10-01')""", (listing, skill_id, version_a))
            conn.execute("""INSERT INTO skill_installs
                (install_id,user_id,listing_id,installed_skill_id,installed_version_id,
                 pin_version,installed_at,updated_at)
                VALUES (%s,%s,%s,%s,%s,%s,'2026-10-01','2026-10-01')""",
                (listing, member, listing, skill_id, version_a, pinned))
            conn.commit()
        self.addCleanup(self._cleanup_fixture, skill_id, listing)

        def test_db():
            with get_conn() as conn:
                yield conn

        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        app.include_router(run_config_router, prefix="/api/v1")
        app.include_router(skill_detail_router, prefix="/api/v1")
        app.dependency_overrides[get_db] = test_db
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(member, "member", "fixture", "test")
        settings = replace(get_settings(), feature_general_engine=True, skill_runs_create_accept=True,
                           feature_launch_contract_v2_infer=True)
        with (
            patch("app.api.v1.skill_runs.get_settings", return_value=settings),
            patch("app.api.v1.skill_run.get_settings", return_value=settings),
            patch("app.services.skill_run_router_service.get_settings", return_value=settings),
            patch("app.services.general_task_service.get_settings", return_value=settings),
            patch("app.services.general_task_service._EXECUTOR"),
            TestClient(app) as client,
        ):
            yield client, skill_id, version_a, version_b, owner

    def test_library_default_config_directory_and_creation_resolve_the_same_version(self):
        for scope, shell in (("case", False), ("general", True), ("general", False)):
            for visibility, pinned in (("shared", False), ("shared", True), ("user", False), ("user", True)):
                with self.subTest(scope=scope, case_shell=shell, visibility=visibility, pinned=pinned):
                    with self.launch_fixture(scope=scope, case_shell=shell, visibility=visibility, pinned=pinned) as (
                        client, skill_id, version_a, version_b, _,
                    ):
                        base = f"/api/v1/skills/{skill_id}"
                        body = {"skill_id": skill_id, "input_text": "合成测试"}
                        expected = version_b if visibility == "shared" and not pinned else version_a
                        config = client.get(f"{base}/run-config-v2")
                        self.assertEqual(200, config.status_code, config.text)
                        payload = config.json()
                        self.assertTrue(payload["can_run"], payload)
                        self.assertFalse(payload["version_pinned"])
                        self.assertEqual(expected, payload["selected_version_id"])
                        if shell:
                            self.assertEqual("case_workspace", payload["preferred_entry_shell"])
                        exact = client.get(f"{base}/run-config-v2", params={"version_id": expected})
                        self.assertEqual(200, exact.status_code, exact.text)
                        self.assertTrue(exact.json()["version_pinned"])
                        self.assertEqual(expected, exact.json()["selected_version_id"])
                        if scope == "case" or shell:
                            for params in ({}, {"version_id": payload["selected_version_id"]}):
                                directory = client.get(f"{base}/run-rule-collections", params=params)
                                self.assertEqual(200, directory.status_code, directory.text)
                                self.assertEqual(expected, directory.json()["data"]["skill_version_id"])
                        for version in ({}, {"skill_version_id": payload["selected_version_id"]}):
                            response = client.post("/api/v1/skill-runs", json={**body, **version})
                            self.assertEqual(200, response.status_code, response.text)
                            with get_conn() as conn:
                                run = conn.execute("SELECT skill_version_id FROM general_runs WHERE run_id=%s",
                                                   (response.json()["data"]["run_id"],)).fetchone()
                            self.assertEqual(expected, run["skill_version_id"])
                        if visibility == "user":
                            if scope == "case" or shell:
                                forbidden_directory = client.get(f"{base}/run-rule-collections",
                                                                 params={"version_id": version_b})
                                self.assertEqual(404, forbidden_directory.status_code, forbidden_directory.text)
                            denied = client.post("/api/v1/skill-runs", json={**body, "skill_version_id": version_b})
                            self.assertEqual(404, denied.status_code, denied.text)

    def test_paused_private_install_does_not_expose_an_otherwise_runnable_version(self):
        with self.launch_fixture(pinned=True) as (client, skill_id, version_a, version_b, owner):
            base = f"/api/v1/skills/{skill_id}/run-config-v2"

            def prerequisite(version, **_):
                if version["skill_version_id"] == version_a:
                    return {"code": "PATIENT_RECORD_FACTS_PAUSED", "message": "暂时无法检查"}

            with patch("app.services.patient_record_run_context.version_prerequisite", side_effect=prerequisite):
                member_response = client.get(base)
                self.assertEqual(200, member_response.status_code, member_response.text)
                self.assertEqual("PATIENT_RECORD_FACTS_PAUSED", member_response.json()["block_reason"])
                self.assertEqual(version_a, member_response.json()["selected_version_id"])
                self.assertEqual([], member_response.json()["alternative_versions"])
                self.assertNotIn(version_b, member_response.text)
                self.assertNotIn("newer private version", member_response.text)
                self.assertEqual(404, client.get(base, params={"version_id": version_b}).status_code)

                client.app.dependency_overrides[get_current_user] = lambda: CurrentUser(owner, "member", "fixture", "test")
                control = client.get(base, params={"version_id": version_a})
                self.assertEqual(200, control.status_code, control.text)
                self.assertEqual([{"version_id": version_b, "label": "newer private version"}],
                                 control.json()["alternative_versions"])

    def test_blocked_form_fallback_stays_within_private_install(self):
        with self.launch_fixture(scope="general", pinned=True) as (client, skill_id, version_a, version_b, _):
            with get_conn() as conn:
                conn.execute("UPDATE skill_versions SET bundle_status='failed' WHERE skill_version_id=%s", (version_a,))
                conn.commit()
            response = client.get(f"/api/v1/skills/{skill_id}/run-config-v2")
            self.assertEqual(200, response.status_code, response.text)
            self.assertFalse(response.json()["can_run"])
            self.assertIn(response.json()["selected_version_id"], {None, version_a})
            self.assertNotIn(version_b, response.text)
            self.assertNotIn("newer private version", response.text)

    def test_department_head_cannot_see_or_launch_another_users_unpublished_skill(self):
        with self.launch_fixture() as (client, skill_id, version_a, _, owner):
            base = f"/api/v1/skills/{skill_id}"
            viewer = replace(client.app.dependency_overrides[get_current_user](), role="viewer")
            client.app.dependency_overrides[get_current_user] = lambda: viewer
            with self.subTest(role="viewer", installed=True):
                self.assertEqual(404, client.get(base).status_code)
                self.assertEqual(404, client.get(f"{base}/run-config-v2").status_code)

            identity = "synthetic draft identity"
            skill_code = f"synthetic_draft_{skill_id}"
            description = "synthetic draft description"
            with get_conn() as conn:
                conn.execute("DELETE FROM skill_installs WHERE installed_skill_id=%s", (skill_id,))
                conn.execute(
                    "UPDATE skills SET department_id='fixture-dept', skill_name=%s, skill_code=%s "
                    "WHERE skill_id=%s",
                    (identity, skill_code, skill_id),
                )
                conn.commit()
            head = CurrentUser(uuid.uuid4().hex, "member", "fixture", "test",
                               department="fixture-dept", is_department_head=True)
            client.app.dependency_overrides[get_current_user] = lambda: head
            self.assertEqual(200, client.get(base).status_code)
            self.assertEqual(403, client.get(f"{base}/run-rule-collections", params={"version_id": version_a}).status_code)
            with get_conn() as conn:
                conn.execute("UPDATE skill_versions SET is_published=0, clinical_intent=%s WHERE skill_id=%s",
                             (description, skill_id))
                conn.execute("UPDATE skills SET status='draft' WHERE skill_id=%s", (skill_id,))
                conn.commit()

            for method, path, kwargs in [
                ("GET", base, {}),
                ("GET", f"{base}/run-config", {}),
                ("GET", f"{base}/run-config-v2", {}),
                ("GET", f"{base}/run-config-v2", {"params": {"version_id": version_a}}),
                ("GET", f"{base}/run-rule-collections", {}),
                ("GET", f"{base}/run-rule-collections", {"params": {"version_id": version_a}}),
                ("POST", "/api/v1/skill-runs", {"json": {"skill_id": skill_id, "input_text": "合成测试"}}),
                ("POST", "/api/v1/skill-runs", {"json": {"skill_id": skill_id, "skill_version_id": version_a,
                                                       "input_text": "合成测试"}}),
            ]:
                with self.subTest(method=method, path=path, **kwargs):
                    response = client.request(method, path, **kwargs)
                    self.assertEqual(404, response.status_code, response.text)
                    for secret in (identity, skill_code, description):
                        self.assertNotIn(secret, response.text)

            client.app.dependency_overrides[get_current_user] = lambda: CurrentUser(owner, "member", "fixture", "test")
            self.assertEqual(200, client.get(base).status_code)
            config = client.get(f"{base}/run-config-v2")
            self.assertEqual(200, config.status_code, config.text)
            self.assertFalse(config.json()["can_run"])
            self.assertEqual(description, config.json()["description"])

    @staticmethod
    def _cleanup_fixture(skill_id, listing):
        with get_conn() as conn:
            conn.execute("DELETE FROM general_run_events WHERE run_id IN (SELECT run_id FROM general_runs WHERE skill_id=%s)", (skill_id,))
            conn.execute("DELETE FROM general_runs WHERE skill_id=%s", (skill_id,))
            conn.execute("DELETE FROM skill_installs WHERE listing_id=%s", (listing,))
            conn.execute("DELETE FROM skill_market_listings WHERE listing_id=%s", (listing,))
            conn.execute("DELETE FROM skill_versions WHERE skill_id=%s", (skill_id,))
            conn.execute("DELETE FROM skills WHERE skill_id=%s", (skill_id,))
            conn.commit()
