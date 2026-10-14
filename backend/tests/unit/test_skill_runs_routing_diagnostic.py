import re
import unittest
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[2]
APP_ROOT = BACKEND_ROOT / "app"


def _source(relative_path: str) -> str:
    return (BACKEND_ROOT / relative_path).read_text(encoding="utf-8")


def _router_endpoints(relative_path: str) -> list[tuple[str, str]]:
    source = _source(relative_path)
    pattern = re.compile(r'@router\.(get|post|patch|put|delete)\("([^"]*)"')
    return [(method.upper(), route) for method, route in pattern.findall(source)]


class SkillRunsRoutingDiagnosticTests(unittest.TestCase):
    def test_run_router_mounts_remain_distinct(self):
        main_source = _source("app/main.py")
        legacy_run_source = _source("app/api/v1/skill_run.py")
        unified_runs_source = _source("app/api/v1/skill_runs.py")
        reviews_source = _source("app/api/v1/reviews.py")

        self.assertIn('APIRouter(prefix="/skills", tags=["skill-run"])', legacy_run_source)
        self.assertIn('APIRouter(prefix="/skill-runs", tags=["skill-runs"])', unified_runs_source)
        self.assertIn('APIRouter(prefix="/reviews", tags=["reviews"])', reviews_source)
        self.assertIn("from app.api.v1.skill_runs import router as skill_runs_router", main_source)
        self.assertIn("from app.api.v1.skill_run import router as skill_run_router", main_source)
        self.assertIn("app.include_router(skill_runs_router, prefix=settings.api_prefix)", main_source)
        self.assertIn("app.include_router(skill_run_router, prefix=settings.api_prefix)", main_source)

    def test_unified_skill_runs_endpoint_roster_matches_diagnostic(self):
        expected = [
            ("POST", ""),
            ("GET", "/batch-check/readiness"),
            ("POST", "/batch-check"),
            ("GET", "/{run_id}/batch-check"),
            ("GET", "/{run_id}/batch-check/export"),
            ("GET", "/maintenance-status"),
            ("GET", ""),
            ("GET", "/{run_id}"),
            ("GET", "/{run_id}/events"),
            ("GET", "/{run_id}/progress"),
            ("GET", "/{run_id}/chart-qc-0603/recognition"),
            ("GET", "/{run_id}/controls"),
            ("POST", "/{run_id}/rerun"),
            ("POST", "/{run_id}/cancel"),
            ("POST", "/{run_id}/continue"),
            ("GET", "/{run_id}/case-processing/summary"),
            ("GET", "/{run_id}/case-processing/pages"),
            ("GET", "/{run_id}/case-processing/document-sections"),
            ("GET", "/{run_id}/case-processing/structured-facts"),
            ("GET", "/{run_id}/case-processing/evidence"),
            ("GET", "/{run_id}/findings/{finding_id}/evidence-anchor"),
            ("GET", "/{run_id}/case-detail"),
            ("GET", "/{run_id}/case-skill-runs"),
            ("GET", "/{run_id}/evidence-links/{evidence_id}/kb-chunk-preview"),
            ("GET", "/{run_id}/document-sources/{source_kind}/{source_id}/meta"),
            ("GET", "/{run_id}/document-sources/{source_kind}/{source_id}/download"),
            ("GET", "/{run_id}/export"),
            ("POST", "/{run_id}/approve"),
            ("POST", "/{run_id}/retry"),
            ("POST", "/{run_id}/case-skill-runs/{case_skill_run_id}/retry"),
            ("PATCH", "/{run_id}/visibility"),
            ("GET", "/{run_id}/supplement-sources/{source_ref}"),
            ("GET", "/{run_id}/supplement-sources/{source_ref}/download"),
            ("GET", "/{run_id}/table-review/summary"),
            ("POST", "/table-review/inspect"),
            ("POST", "/table-review/preview"),
            ("POST", "/table-review/start"),
            ("GET", "/{run_id}/table-review/mapping"),
            ("GET", "/{run_id}/table-review/export"),
        ]

        self.assertEqual(expected, _router_endpoints("app/api/v1/skill_runs.py"))

    def test_production_skill_runs_view_consumer_roster_matches_diagnostic(self):
        expected_counts = {
            "api/v1/chat.py": 1,
            "services/audit_service.py": 2,
            "services/run_artifact_service.py": 1,
            "api/v1/skill_test.py": 1,
            "services/skill_lifecycle_service.py": 1,
            "services/skill_normalizer/ops_scan.py": 1,
            "services/skill_run_router_service.py": 4,
        }
        actual_counts: dict[str, int] = {}
        for path in APP_ROOT.rglob("*.py"):
            rel = path.relative_to(APP_ROOT).as_posix()
            if rel == "core/database_pg.py":
                continue
            count = len(re.findall(r"\bproduction_skill_runs_view\b", path.read_text(encoding="utf-8")))
            if count:
                actual_counts[rel] = count

        self.assertEqual(expected_counts, actual_counts)

    def test_general_tasks_api_is_indirect_view_consumer(self):
        api_source = _source("app/api/v1/general_tasks.py")
        service_source = _source("app/services/general_task_service.py")

        self.assertNotIn("production_skill_runs_view", api_source)
        self.assertIn("from app.services.general_task_service import create_general_task, get_general_task", api_source)
        self.assertIn("APIRouter(prefix=\"/general-tasks\"", api_source)
        # Fixed-skill chat uses the shared view, with explicit purpose and
        # internal-origin admission; the default remains production-only.
        import ast
        module = ast.parse(service_source)
        function = next(node for node in module.body if isinstance(node, ast.FunctionDef) and node.name == 'get_general_task')
        query = next(node.value for node in ast.walk(function) if isinstance(node, ast.Constant)
                     and isinstance(node.value, str) and 'FROM skill_runs_view srv' in node.value)
        self.assertEqual(function.args.kwonlyargs[0].arg, 'include_pinned_chat')
        self.assertIs(function.args.kw_defaults[0].value, False)
        self.assertIn("srv.runner_scope = 'general'", query)
        self.assertIn("srv.run_purpose = 'production_review'", query)
        self.assertIn("%s AND srv.run_purpose = 'pinned_skill_chat'", query)
        self.assertIn("gr.runtime_origin = 'internal' AND gr.external_run_id IS NULL", query)

    def test_skill_run_artifacts_source_boundary_is_explicit(self):
        database_source = _source("app/core/database_pg.py")
        run_artifact_source = _source("app/services/run_artifact_service.py")
        session_artifact_source = _source("app/services/session_artifact_service.py")
        external_source = _source("app/services/external_skill_facade_service.py")

        self.assertIn('review_artifact = Table(\n    "review_artifact"', database_source)
        self.assertIn("CREATE TABLE IF NOT EXISTS session_artifacts", database_source)
        self.assertIn("CREATE TABLE IF NOT EXISTS artifact_versions", database_source)
        self.assertIn('external_run_artifacts = Table(\n    "external_run_artifacts"', database_source)
        self.assertIn('Path(settings.storage_root) / "artifacts" / run_id', run_artifact_source)
        self.assertIn('Path(get_settings().storage_root) / "artifacts" / run_id', session_artifact_source)
        self.assertIn("INSERT INTO external_run_artifacts", external_source)


class PatientRecordSkillRoutingTests(unittest.TestCase):
    def test_outer_transport_retries_use_exact_route_and_audit_without_legacy_fallback(self):
        from contextlib import ExitStack, nullcontext
        from dataclasses import replace
        from unittest.mock import MagicMock, patch
        import httpx
        from app.core.config import get_settings
        from app.services import general_task_service as task, patient_record_models as models
        from app.services import patient_record_run_context as contexts, llm_registry_service as registry
        from app.llm import registry_runtime as transport
        settings = replace(get_settings(), llm_enabled=True, llm_mock_mode=False, llm_api_key='',
                           model_registry_enabled='false', llm_retry_attempts=1)
        resolved = MagicMock(model_name=models.MODEL, task_name=models.SKILL_RUN_TASK, capability='chat',
                             api_base='http://127.0.0.1:9999/v1', api_key='test-only')
        response = MagicMock(status_code=200)
        response.json.return_value = {'choices': [{'message': {'content': '完成'}, 'finish_reason': 'stop'}], 'usage': {}}
        with ExitStack() as stack:
            stack.enter_context(patch.object(task, 'get_settings', return_value=settings))
            stack.enter_context(patch.object(models, 'get_conn', return_value=nullcontext(MagicMock())))
            stack.enter_context(patch.object(models, 'fetch_all', return_value=[{'model_id': 'fixture'}]))
            exact = stack.enter_context(patch.object(registry, 'resolve_provider_for_exact_task_route', return_value=resolved))
            stack.enter_context(patch.object(contexts, 'start_run_context', return_value=({}, {}, {})))
            stack.enter_context(patch('app.services.patient_record_processing.processing_policy', return_value={}))
            stack.enter_context(patch('app.services.patient_record_identity._authorize_transmission'))
            stack.enter_context(patch.object(transport, 'resolve_chat_completion_target', side_effect=AssertionError('fallback')))
            client = stack.enter_context(patch.object(task.httpx, 'Client')).return_value.__enter__.return_value
            client.post.side_effect = [httpx.ReadTimeout('offline retry'), response]
            audit = stack.enter_context(patch.object(transport, 'record_chat_completion_attempt'))
            stack.enter_context(patch.object(task.time, 'sleep'))
            result = task._call_llm_with_tools([{'role': 'user', 'content': 'fixture'}], [],
                model='wrong-model', patient_record_run_id='run', source_context={'run_id': 'run'})
        self.assertEqual(result['content'], '完成')
        self.assertEqual(exact.call_args.kwargs['task_name'], models.SKILL_RUN_TASK)
        self.assertEqual(client.post.call_count, 2)
        self.assertTrue(all(call.kwargs['json']['model'] == models.MODEL for call in client.post.call_args_list))
        self.assertEqual([call.kwargs['retry_index'] for call in audit.call_args_list], [0, 1])
        self.assertTrue(all(call.args[0].task_name == models.SKILL_RUN_TASK and call.args[0].exact_route for call in audit.call_args_list))

    def test_nested_qa_resolver_uses_same_route_for_every_operation(self):
        import asyncio
        import time
        from contextlib import ExitStack, nullcontext
        from unittest.mock import MagicMock, patch
        from app.services import patient_record_sourceqa_service as qa
        from app.services import patient_record_models as models
        from app.services import patient_record_sourceqa_reading as reading
        context = {'general_run_id': 'run', 'qa_run_id': 'qa', 'version_id': 'version', 'user_id': 'owner'}
        state = {'question': 'fixture', 'recent': []}
        targets = []
        async def probe(frozen, **kwargs):
            for operation in ('default_agent_turn_v1', 'document_rag_answerability', 'default_agent_turn_v1'):
                targets.append(kwargs['resolve_target'](task_name=operation, source_context={}))
            result = await kwargs['enhanced'].before_generate({'S1': {'text': 'fixture'}}, time.monotonic() + 10)
            self.assertEqual(result, {'answerability': 'none'})
            self.assertTrue(all(step['task_name'] == models.SKILL_RUN_TASK for step in kwargs['enhanced'].receipt['steps']))
        def assess(**kwargs):
            kwargs['call_fn']({})
            kwargs['retry_call_fn']({})
            return {'answerability': 'none'}, {}
        target = MagicMock(task_name=models.SKILL_RUN_TASK, model_name=models.MODEL, qwen36_thinking_mode='disabled', qwen36_thinking_source='patient_record_required')
        with ExitStack() as stack:
            stack.enter_context(patch.object(qa, 'get_conn', return_value=nullcontext(MagicMock())))
            stack.enter_context(patch.object(reading, 'freeze_context', return_value={'question': 'fixture', 'deadline_seconds': 10, 'max_input_bytes': 24000, 'patient_record_context': context}))
            stack.enter_context(patch.object(reading, 'live', return_value=(context, {}, {})))
            stack.enter_context(patch.object(reading, 'warm_reranker'))
            stack.enter_context(patch.object(qa, 'fetch_one', return_value={'cancel_requested': False, 'state_json': '{"status":"running"}'}))
            stack.enter_context(patch.object(qa, 'execute'))
            stack.enter_context(patch.object(qa.index.processing, 'processing_policy', return_value={}))
            stack.enter_context(patch.object(qa, 'model_target', side_effect=AssertionError('old QA resolver')))
            resolver = stack.enter_context(patch.object(models, 'skill_run_target', return_value=target))
            stack.enter_context(patch('app.services.document_dual_layer_rag_service._assess_answerability_legacy', side_effect=assess))
            structured = stack.enter_context(patch('app.llm.client.get_llm_client')).return_value.call_structured
            structured.return_value = ({}, {})
            asyncio.run(qa.execute_run(None, None, 'qa', (context, state, {}), execute_source_qa_fn=probe))
        self.assertEqual(len(targets), 3)
        self.assertTrue(all(t.task_name == models.SKILL_RUN_TASK for t in targets))
        self.assertTrue(all(call.kwargs['run_id'] == 'run' for call in resolver.call_args_list))
        self.assertEqual(resolver.call_count, 5)
        self.assertEqual(structured.call_count, 2)
        self.assertTrue(all(call.kwargs['route_task_name'] == models.SKILL_RUN_TASK for call in structured.call_args_list))

    def test_structured_qa_keeps_prompt_but_routes_and_audits_27b_on_retry(self):
        from contextlib import nullcontext
        from dataclasses import replace
        from unittest.mock import MagicMock, patch
        import httpx
        from app.core.config import get_settings
        from app.llm.client import LLMClient
        from app.services.patient_record_models import MODEL, SKILL_RUN_TASK
        from app.services.document_dual_layer_rag_service import DocumentRagAnswerabilityResult, ANSWERABILITY_TASK
        client = LLMClient()
        self.addCleanup(client._http.close)
        client.settings = replace(get_settings(), llm_retry_attempts=1)
        resolved = MagicMock(task_name=SKILL_RUN_TASK, model_name=MODEL, capability='chat', api_base='http://127.0.0.1:9999/v1', api_key='test-only')
        response = MagicMock(status_code=200)
        response.json.return_value = {'choices': [{'message': {'content': '{"resolved_claims":[]}', 'tool_calls': []}}]}
        client._http = MagicMock()
        client._http.post.side_effect = [httpx.ReadTimeout('offline retry'), response]
        with patch('app.llm.client.get_conn', return_value=nullcontext(MagicMock())), patch(
                'app.llm.client.record_llm_call_with_policy') as audit, patch('app.llm.client.time.sleep'):
            result, _ = client.call_structured(task_name=ANSWERABILITY_TASK, context={}, output_model=DocumentRagAnswerabilityResult,
                model_override=MODEL, exact_resolved=resolved, route_task_name=SKILL_RUN_TASK,
                thinking_mode_override='disabled', source_context_override={'run_id': 'run'})
        self.assertIn('resolved_claims', result)
        self.assertEqual([call.kwargs['task_name'] for call in audit.call_args_list], [SKILL_RUN_TASK, SKILL_RUN_TASK])
        self.assertTrue(all(call.kwargs['json']['model'] == MODEL for call in client._http.post.call_args_list))
        # A route alias cannot bypass the exact-provider contract.
        with self.assertRaises(Exception):
            client.call_structured(task_name=ANSWERABILITY_TASK, context={}, output_model=DocumentRagAnswerabilityResult,
                model_override=MODEL, exact_resolved=resolved, route_task_name='general_task')
