"""An imported draft can complete the existing trial and publish lifecycle over HTTP."""
from tests.support import test_env  # noqa: F401

import json
import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.api.v1 import capability_library, skill_runs, skill_test, skills
from app.core import database
from app.core.config import reset_runtime_caches
from app.core.request_transaction import RequestTransactionMiddleware
from app.services.auth_service import create_api_token
from tests.unit import test_patient_record_api as fixture
from tests.support.workflow_v2_graphs import definition, edge, output, start


class ImportedSkillTrialHttpTests(unittest.TestCase):
    setUpClass = classmethod(fixture.PatientRecordApiTests.setUpClass.__func__)
    connection = fixture.PatientRecordApiTests.connection

    def test_imported_draft_trial_gate_publish_and_formal_run(self):
        self._check_lifecycle(workflow=False)

    def test_imported_workflow_trial_gate_publish_and_formal_run(self):
        self._check_lifecycle(workflow=True)

    def _check_lifecycle(self, *, workflow):
        self.addCleanup(reset_runtime_caches)
        self.enterContext(patch.dict(os.environ, {"FEATURE_GENERAL_ENGINE": "true"}))
        reset_runtime_caches()
        api = FastAPI()
        api.add_middleware(RequestTransactionMiddleware)
        for module in (skills, capability_library, skill_test, skill_runs):
            api.include_router(module.router, prefix="/api/v1")
        with self.connection() as conn:
            headers = {}
            for user_id, role in (("owner", "member"), ("other", "member"), ("admin", "admin")):
                conn.execute(
                    """INSERT INTO users(user_id,username,password_hash,role,is_active,created_at,updated_at)
                       VALUES(%s,%s,'synthetic',%s,true,'now','now') ON CONFLICT(user_id) DO NOTHING""",
                    (user_id, user_id, role),
                )
                _, token = create_api_token(conn, user_id)
                headers[user_id] = {"Authorization": f"Bearer {token}"}

        calls = []

        def model(_system_prompt, user_message, **_options):
            calls.append(user_message)
            return "合成结果"

        with (
            ConnectionPool(self.dsn, min_size=1, max_size=6,
                           kwargs={"options": f"-csearch_path={self.schema}", "row_factory": dict_row}) as pool,
            patch.object(database, "_pool", pool),
            patch("app.services.general_task_service._call_llm_raw", new=model),
            TestClient(api, headers=headers["owner"]) as http,
        ):
            files = [
                ("files", ("SKILL.md", b"---\nname: text-echo\ndescription: Echo a text sample.\n---\nEcho the input.", "text/markdown")),
            ]
            paths = ["SKILL.md"]
            if workflow:
                graph = definition([start(), output()], [edge("e1", "start", "out")])
                files.append(("files", ("definition.json", json.dumps(graph).encode(), "application/json")))
                paths.append("workflow/definition.json")
            imported = http.post("/api/v1/skills/packages/import-local", files=files, data={"relative_paths[]": paths})
            self.assertEqual(imported.status_code, 200, imported.text)
            package_id = imported.json()["data"]["package"]["package_id"]
            draft = http.post(f"/api/v1/skills/packages/{package_id}/materialize")
            self.assertEqual(draft.status_code, 200, draft.text)
            skill_id, version_id = (draft.json()["data"][key] for key in ("skill_id", "version_id"))
            editor_url = f"/api/v1/capability-library/{skill_id}/editor?version_id={version_id}"
            preview_url = f"/api/v1/skill-editor/{skill_id}/versions/{version_id}/preview-stream"
            gate_url = f"/api/v1/skills/{skill_id}/versions/{version_id}/decision/publish-gate"
            publish_url = f"/api/v1/skills/{skill_id}/publish"
            production_input = dict(skill_id=skill_id, skill_version_id=version_id,
                                    input_text="正式输入", runtime_options={"stream": True})
            trial_input = {"question" if workflow else "input": "试跑输入"}
            if workflow:
                production_input["inputs"] = {"question": "正式输入"}

            editor = http.get(editor_url)
            self.assertEqual(editor.status_code, 200, editor.text)
            self.assertEqual(editor.json()["data"]["trial_import_version_id"], version_id)
            if not workflow:
                self.assertEqual(editor.json()["data"]["blocked_reason"], "imported_read_only")
            self.assertEqual(http.get(editor_url, headers=headers["admin"]).json()["data"]["trial_import_version_id"], version_id)
            outsider = http.get(editor_url, headers=headers["other"])
            self.assertEqual(outsider.status_code, 200, outsider.text)
            self.assertEqual(outsider.json()["data"]["blocked_reason"], "not_owner")
            self.assertNotIn("trial_import_version_id", outsider.json()["data"])
            self.assertEqual(http.post(preview_url, json={"inputs": trial_input},
                                       headers=headers["other"]).status_code, 404)
            self.assertEqual(http.post(publish_url, json={"version_id": version_id},
                                       headers=headers["other"]).status_code, 403)
            denied = http.post("/api/v1/skill-runs", json=production_input)
            self.assertEqual(denied.status_code, 422, denied.text)
            self.assertEqual(denied.json()["detail"]["error"], "not_published")

            trial = http.post(preview_url, json={"inputs": trial_input})
            self.assertEqual(trial.status_code, 200, trial.text)
            trial_run_id = trial.headers["X-Run-Id"]
            saved = http.get(f"/api/v1/skill-editor/previews/{trial_run_id}")
            self.assertEqual(saved.status_code, 200, saved.text)
            report = saved.json()
            self.assertEqual((report["skill_version_id"], report["run_purpose"], report["status"], report["output"]),
                             (version_id, "studio_eval", "success", "试跑输入" if workflow else "合成结果"))
            gate = http.get(gate_url)
            self.assertEqual(gate.status_code, 200, gate.text)
            self.assertIs(gate.json()["data"]["ready"], True)

            published = http.post(publish_url, json={"version_id": version_id})
            self.assertEqual(published.status_code, 200, published.text)
            self.assertEqual(published.json()["data"]["status"], "published")
            self.assertNotIn("trial_import_version_id", http.get(editor_url).json()["data"])
            run = http.post("/api/v1/skill-runs", json=production_input)
            self.assertEqual(run.status_code, 200, run.text)
            with self.connection() as conn:
                formal = conn.execute(
                    "SELECT skill_version_id,status,run_purpose,output FROM general_runs WHERE run_id=%s",
                    (run.headers["X-Run-Id"],),
                ).fetchone()
            self.assertEqual(formal, dict(skill_version_id=version_id, status="success",
                                          run_purpose="production_review", output="正式输入" if workflow else "合成结果"))
            if workflow:
                self.assertEqual(calls, [])
            else:
                self.assertEqual(len(calls), 2)
                self.assertIn("试跑输入", calls[0])
                self.assertIn("正式输入", calls[1])
