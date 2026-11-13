"""Confirmed creation entries: real isolated PG, no outbound model calls."""
from tests.support import test_env  # noqa: F401

from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import MagicMock, patch

from app.core.config import get_settings
from app.services import authoring_model_governance as governance
from app.services import general_authoring_session_service as authoring
from app.services import user_table_review as table
from app.services.llm_registry_service import ProviderNotConfigured
from tests.unit import test_patient_record_api as pg
from tests.unit.test_general_authoring_session import _store


REQUIREMENTS = "每次输入一张PPI处方，按用户提供的八项检查及判定规则逐项点评。\n" + "\n".join(
    f"{i}. 保留用户检查要求、例外和输出字段；没有实际资料依据时写需人工，不估算。" for i in range(1, 9)
) + "\n补充原文：" + "保留剂量单位与否定条件。" * 180


class MissingAuthoringRouteTests(unittest.TestCase):
    def test_none_route_identity_has_stable_error(self):
        with self.assertRaisesRegex(ProviderNotConfigured, "route_unavailable"):
            governance.route_identity(None, None)

    def test_none_resolver_result_has_readable_error(self):
        with patch.object(authoring, "resolve_provider_for_exact_task_route", return_value=None):
            with self.assertRaises(authoring.AuthoringError) as caught:
                authoring._resolve_route(None)
        self.assertEqual(caught.exception.reason_code, "route_unavailable")
        self.assertIn("模型", caught.exception.detail)

    def test_mismatched_model_draft_is_rejected_by_choice_contract(self):
        from app.services.skill_brief import choice_errors
        from tests.unit.test_general_authoring_session import _skill_snapshot
        candidate = _skill_snapshot()
        candidate["skill_spec"]["output_schema"]["result_contract"] = {
            "kind": "json", "description": "处方检查结果", "required_keys": ["findings"]}
        # A valid shape can still contradict the confirmed page-text selection.
        self.assertEqual(authoring.validate_skill_candidate(candidate), [])
        errors = choice_errors({"choices": {"object": "question", "source": "runtime", "result": "text"},
            "route": {"object_type": "skill"}}, candidate)
        self.assertEqual(errors, ["brief_result_not_connected"])

    def test_fixed_question_builder_does_not_replace_other_routes(self):
        from app.services.skill_brief import can_build_question_candidate
        session = {"operation": "create", "object_type": "skill", "brief": {"choices": {
            "object": "question", "source": "runtime", "result": "text", "multiple_steps": False}}}
        self.assertTrue(can_build_question_candidate(session))
        for field, value in (("source", "operation"), ("result", "file"), ("multiple_steps", True)):
            changed = json.loads(json.dumps(session))
            changed["brief"]["choices"][field] = value
            self.assertFalse(can_build_question_candidate(changed))
        session["operation"] = "revise"
        self.assertFalse(can_build_question_candidate(session))


class ConfirmedDraftPG(unittest.TestCase):
    setUpClass = classmethod(pg.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(pg.PatientRecordApiTests.tearDownClass.__func__)
    connection = pg.PatientRecordApiTests.connection

    def setUp(self):
        self.user = uuid.uuid4().hex
        self.store = _store()
        self.settings = replace(get_settings(), feature_general_engine=True, feature_general_workflow_v2=True,
            deep_agent_tool_runtime_enabled=True)
        self.route = SimpleNamespace(provider_id="offline-provider", model_id="offline-model", model_name="offline-model",
            api_base="https://example.invalid/v1", api_base_fingerprint="offline", config_version=1)
        for owner in ("app.core.config", "app.services.runtime_capability_catalog_service"):
            self.enterContext(patch(owner + ".get_settings", return_value=self.settings))
        self.enterContext(patch.object(authoring, "_resolve_route", return_value=self.route))
        self.enterContext(patch.object(authoring, "route_is_available", return_value=True))
        self.enterContext(patch.object(governance, "qualification_model_configuration_fingerprint", return_value="offline-config"))
        for owner in ("app.services.general_authoring_service", "app.services.general_authoring_session_service"):
            self.enterContext(patch(owner + "._runtime_model_ready", return_value=True))
        self.model = MagicMock()
        self.model.chat_tools_exact.side_effect = AssertionError("confirmed simple entry needs no build model")
        with self.connection() as conn:
            conn.execute("INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at) VALUES(%s,%s,'test','admin','test','test')", (self.user, self.user))

    def create_confirm_apply(self, conn, obj, *, source="runtime", resources=()):
        reviewer = None
        if obj == 'table':
            from tests.support.s4_reviewer import seed_reviewer
            reviewer = seed_reviewer(conn, self.user)
        session = authoring.create_session(conn, payload=dict(request_id=uuid.uuid4().hex,
            object_type="workflow" if obj == "table" else "skill", operation="create", description=REQUIREMENTS,
            brief_choices=dict(object=obj, source=source, result="json" if obj == "table" else "text", multiple_steps=False, batch_child=reviewer),
            resources=list(resources), collections=[]), user_id=self.user, is_admin=True, store=self.store)
        self.assertEqual(session["brief"]["platform_gaps"], [])
        generated = authoring.confirm_brief(conn, session_id=session["session_id"], payload=dict(expected_revision=0,
            expected_brief_revision=1, content_hash=session["brief"]["content_hash"], turn_id=uuid.uuid4().hex),
            user_id=self.user, is_admin=True, store=self.store, llm_client=self.model)
        self.assertEqual(generated["revision"], 1, generated.get("turn_validation"))
        self.assertEqual(generated["validation"]["blocking"], [])
        self.assertEqual(generated["coverage"]["structural_check"], "passed")
        stored = self.store.get_session(user_id=self.user, session_id=session["session_id"])
        self.assertEqual(stored["authoring_model_provenance"]["model_id"], self.route.model_id)
        self.model.chat_tools_exact.assert_not_called()
        applied = authoring.apply_session(conn, session_id=session["session_id"], expected_revision=1,
            apply_request_id=uuid.uuid4().hex, user_id=self.user, is_admin=True, store=self.store,
            brief_review_hash=generated["coverage"]["candidate_hash"])
        self.assertEqual(applied["state"], "applied_unpublished")
        row = conn.execute("SELECT * FROM skill_versions WHERE skill_version_id=%s", (applied["apply_result"]["skill_version_id"],)).fetchone()
        if obj == "table":
            self.assertEqual(row["validation_result"], "pass")
        else:
            self.assertEqual(row["runtime_status"], "ready")
        self.assertFalse(row["is_published"])
        return generated, applied, row

    def test_table_long_requirement_to_applied_skill_and_mock_trial(self):
        from tests.support.workflow_v2_graphs import workflow_v2_harness, run
        from app.services.general_workflow_v2_service import workflow_v2_hashes
        with self.connection() as conn:
            generated, applied, row = self.create_confirm_apply(conn, "table")
            graph = json.loads(row["compiled_dsl_json"])
            self.assertTrue(table.qualified_definition(graph))
            prompt = graph["nodes"][2]["config"]["body"]["nodes"][0]["config"]["template"]
            self.assertIn(REQUIREMENTS, prompt)
            run_id = uuid.uuid4().hex
            conn.execute("INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,created_at,inputs_json) VALUES(%s,%s,%s,%s,'','running','test','{}')",
                (run_id, row["skill_id"], row["skill_version_id"], self.user))
            conn.commit()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "prescriptions.csv"
            path.write_text("处方,药品\na,PPI\nb,PPI\n", encoding="utf-8")
            mapping = dict(mapping_version="user-table-coordinates/v1", sheet="CSV", header_rows=[1],
                data_start_row=2, column_mapping={"处方": "A", "药品": "B"}, group_key_field="处方")
            response = "总体结论：不合理\n1. 核对：不合理\n缺少判断依据"
            with workflow_v2_harness(model_snapshot={"mode": "mock"}) as h, \
                patch("app.services.table_review_entry_service.file_path", return_value=path), \
                patch("app.services.general_workflow_v2_service.prepare_workflow_v2_run", return_value=(graph, graph["frozen_dependencies"], workflow_v2_hashes(graph))), \
                patch("app.services.general_task_service.get_conn", side_effect=self.connection), \
                patch("app.services.general_task_service._build_skill_runtime_tools", return_value=([],{},[])), \
                patch("app.services.general_task_service._call_llm_raw", return_value=response) as model:
                result = run(h, graph, parent_skill_id=row["skill_id"], skill_version_id=row["skill_version_id"],
                    version_is_published=False,
                    parent_run_id=run_id, user_id=self.user, is_admin=True, conn_factory=self.connection,
                    workflow_inputs={"file": "synthetic-file", "mapping": json.dumps(mapping)},
                    runtime_file_ids=["synthetic-file"], runtime_files=[{"file_id": "synthetic-file", "stored_path": str(path)}])
            self.assertIsNone(result["error"], result)
            self.assertEqual(model.call_count, 2)
            self.assertEqual(len(result["output_object"]["reports"]), 2)
            self.assertEqual({r["status"] for r in result["output_object"]["reports"]}, {"success"})
            self.assertTrue(all(r["result"]["evidence_authority"] == "child_evidence_floor" for r in result["output_object"]["reports"]))

    def test_question_runtime_text_to_applied_skill_and_mock_trial(self):
        from app.services import general_task_service as runtime
        with self.connection() as conn:
            generated, applied, row = self.create_confirm_apply(conn, "question")
            self.assertEqual(row["runtime_mode"], "deep_agent")
            self.assertEqual(row["execution_protocol"], "tool_runtime_v1")
            self.assertIn(REQUIREMENTS, row["logic_notes"])
            self.assertEqual(json.loads(row["output_schema_json"])["result_contract"]["kind"], "text")
            run_id = uuid.uuid4().hex
            conn.execute("INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,created_at,inputs_json) VALUES(%s,%s,%s,%s,'','running','test','{}')",
                (run_id, row["skill_id"], row["skill_version_id"], self.user))
            conn.commit()
            with patch.object(runtime, "_call_llm_with_tools", return_value={"content": "需人工：未绑定依据资料。", "tool_calls": []}) as model, \
                patch("app.services.sandbox_backend_adapter.create_sandbox_session", side_effect=AssertionError("search-only trial needs no sandbox")):
                result = runtime._execute_deep_agent(run_id, row, "处方a：PPI，每日一次", None, conn=conn,
                    run_user_id=self.user, run_is_admin=True, run_purpose="studio_eval")
            self.assertIn("需人工", result["output"])
            self.assertIn("处方a", str(model.call_args))
            messages = model.call_args.args[0]
            self.assertIn(REQUIREMENTS, "\n".join(m["content"] for m in messages if isinstance(m.get("content"), str)))

    def test_question_bound_references_survive_apply_and_offer_retrieval(self):
        from app.services import general_task_service as runtime
        with self.connection() as conn:
            file_id, doc_id = uuid.uuid4().hex, uuid.uuid4().hex
            conn.execute("INSERT INTO files(file_id,original_name,stored_path,storage_key,file_sha256,file_size_bytes,source_channel,created_at,owner_user_id,visibility_scope) VALUES(%s,'synthetic-guideline.md','/tmp/synthetic-guideline.md','synthetic-guideline.md',%s,20,'library_upload','test',%s,'user')", (file_id, file_id, self.user))
            conn.execute("INSERT INTO documents(document_id,owner_kind,created_at) VALUES(%s,'knowledge','test')", (doc_id,))
            conn.execute("INSERT INTO kb_documents(doc_id,doc_title,doc_type,source_file_id,upload_status,parse_status,index_status,is_searchable,created_at) VALUES(%s,'合成指南','guideline',%s,'success','success','success',true,'test')", (doc_id, file_id))
            generated, applied, row = self.create_confirm_apply(conn, "question", source="bound", resources=[{"file_id": file_id, "role": "reference"}])
            binding = conn.execute("SELECT * FROM skill_kb_bindings WHERE skill_id=%s AND doc_id=%s", (row["skill_id"], doc_id)).fetchone()
            self.assertEqual(binding["binding_role"], "reference")
            self.assertTrue(binding["enabled"])
            tools, executors, _ = runtime._build_skill_runtime_tools(conn, row["skill_id"], user_id=self.user, is_admin=True)
            self.assertIn("search_skill_kb", executors)
            self.assertIn("search_skill_kb", [t["function"]["name"] for t in tools])
            run_id = uuid.uuid4().hex
            conn.execute("INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,created_at,inputs_json) VALUES(%s,%s,%s,%s,'','running','test','{}')",
                (run_id, row["skill_id"], row["skill_version_id"], self.user))
            conn.commit()
            search = MagicMock(return_value={"results": []})
            responses = [{"content": "", "tool_calls": [{"id": "search-1", "function": {
                "name": "search_skill_kb", "arguments": json.dumps({"query": "PPI处方"})}}]},
                {"content": "绑定资料未覆盖，需人工。", "tool_calls": []}]
            responses.append({"content": "绑定资料未覆盖，需人工。", "tool_calls": []})  # One source correction, same gap.
            with patch("app.services.tool_runtime.search_skill_kb_tool.build_search_skill_kb_payload_executor", return_value=search) as builder, \
                patch.object(runtime, "_call_llm_with_tools", side_effect=responses), \
                patch("app.services.sandbox_backend_adapter.create_sandbox_session", side_effect=AssertionError("no sandbox")):
                result = runtime._execute_deep_agent(run_id, row, "本次PPI处方", None, conn=conn,
                    run_user_id=self.user, run_is_admin=True, run_purpose="studio_eval")
            self.assertIn("需人工", result["output"])
            search.assert_called_once()
            self.assertEqual(search.call_args.args[0]["query"], "PPI处方")
            self.assertIn(doc_id, builder.call_args.kwargs["bound_doc_ids"])

    def test_search_only_preflight_needs_no_sandbox_but_script_still_does(self):
        from app.services import skill_service
        with self.connection() as conn:
            _, _, row = self.create_confirm_apply(conn, "question")
            with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="none"), \
                patch("subprocess.run", return_value=MagicMock(returncode=1)) as subprocess:
                self.assertEqual(skill_service._run_deep_agent_preflight(conn, row["skill_version_id"], row), ("ready", None))
                subprocess.assert_not_called()
                scripts = Path(row["bundle_root_path"]) / "scripts"
                scripts.mkdir()
                (scripts / "check.py").write_text("print(1)")
                status, detail = skill_service._run_deep_agent_preflight(conn, row["skill_version_id"], row)
                self.assertEqual(status, "failed")
                self.assertIn("sandbox", detail)
                subprocess.assert_called_once()
