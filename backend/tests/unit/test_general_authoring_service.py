from __future__ import annotations

import json
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from pydantic import ValidationError


def _default_model_draft() -> dict:
    return {
        "schema_version": "general_authoring_draft_v1",
        "object_type": "skill",
        "display_name": "制度问答",
        "description": "根据制度资料回答问题",
        "skill_spec": {
            "runtime_mode": "default",
            "input_schema": {
                "source": "prompt_editor",
                "fields": [{"key": "question", "label": "问题", "type": "textarea", "required": True}],
            },
            "output_schema": {
                "source": "prompt_editor",
                "fields": [],
                "model_config": {"temperature": 0.2, "max_tokens": 2048},
                "result_contract": {"kind": "text", "description": "回答", "required_keys": []},
            },
            "prompt_template": "回答 {{question}}",
            "knowledge_policy": {"use_bound_references_when_relevant": True},
            "bundle_files": [],
        },
        "environment_requirements": [],
    }


class _FakePipeline:
    def __init__(self, redis):
        self.redis = redis
        self.pending = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def watch(self, *_keys):
        return None

    def get(self, key):
        return self.redis.get(key)

    def multi(self):
        return None

    def set(self, key, value, **kwargs):
        self.pending.append((key, value, kwargs))

    def execute(self):
        for key, value, kwargs in self.pending:
            self.redis.set(key, value, **kwargs)
        self.pending.clear()
        return []


class _FakeRedis:
    def __init__(self):
        self.values: dict[str, str] = {}
        self.expiries: dict[str, int] = {}

    def ping(self):
        return True

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value, *, ex=None, nx=False):
        if nx and key in self.values:
            return False
        self.values[key] = value
        if ex is not None:
            self.expiries[key] = int(ex)
        return True

    def pipeline(self):
        return _FakePipeline(self)


class TestAuthoringSchemas(unittest.TestCase):
    def test_default_contract_is_strict_and_host_model_free(self):
        from app.schemas.general_authoring import GeneralAuthoringModelDraft

        parsed = GeneralAuthoringModelDraft.model_validate(_default_model_draft())
        payload = parsed.model_dump(by_alias=True)
        self.assertEqual(payload["skill_spec"]["output_schema"]["model_config"]["max_tokens"], 2048)
        self.assertNotIn("model", payload["skill_spec"]["output_schema"]["model_config"])

    def test_rejects_model_override_and_invalid_token_budget(self):
        from app.schemas.general_authoring import GeneralAuthoringModelDraft

        payload = _default_model_draft()
        payload["skill_spec"]["output_schema"]["model_config"] = {
            "model": "forbidden-client-choice",
            "max_tokens": 4097,
        }
        with self.assertRaises(ValidationError):
            GeneralAuthoringModelDraft.model_validate(payload)

    def test_rejects_secret_environment_requirement(self):
        from app.schemas.general_authoring import GeneralAuthoringModelDraft

        payload = _default_model_draft()
        payload["environment_requirements"] = [{
            "name": "OPENAI_API_KEY",
            "purpose": "外部调用",
            "required": True,
        }]
        with self.assertRaises(ValidationError):
            GeneralAuthoringModelDraft.model_validate(payload)


class TestExactAuthoringRoute(unittest.TestCase):
    @patch("app.services.llm_registry_service.fetch_one", return_value=None)
    def test_missing_exact_route_never_queries_default(self, mock_fetch_one):
        from app.services.llm_registry_service import ProviderNotConfigured, resolve_provider_for_exact_task_route

        with self.assertRaises(ProviderNotConfigured):
            resolve_provider_for_exact_task_route(
                MagicMock(), task_name="general_capability_authoring_v1", capability="chat"
            )
        self.assertEqual(mock_fetch_one.call_count, 1)
        sql = mock_fetch_one.call_args.args[1]
        self.assertIn("llm_task_routing", sql)
        self.assertNotIn("is_default", sql)

    def test_authoring_has_exact_8000_token_budget(self):
        from app.llm.client import _task_max_tokens

        self.assertEqual(_task_max_tokens("general_capability_authoring_v1", 2000), 8000)

    @patch("app.llm.client.load_prompt", return_value="prompt")
    def test_exact_structured_call_propagates_schema_error_without_fallback(self, _mock_prompt):
        from app.llm.client import LLMClient
        from app.schemas.general_authoring import GeneralAuthoringModelDraft

        client = LLMClient.__new__(LLMClient)
        client.settings = SimpleNamespace(llm_max_tokens=2000, llm_deterministic_temperature=0.0, llm_deterministic_top_p=1.0, llm_deterministic_seed=1)
        client._remote_response = MagicMock(return_value=({"schema_version": "general_authoring_draft_v1"}, [], []))
        resolved = SimpleNamespace(
            task_name="general_capability_authoring_v1",
            model_name="strong-model",
            model_id="model-1",
            model_alias="strong",
            provider_id="provider-1",
            config_version=3,
        )
        with self.assertRaises(ValidationError):
            client.call_structured_exact(
                task_name="general_capability_authoring_v1",
                context={
                    "object_type": "skill",
                    "runtime_context": {
                        "source_kind": "sandbox",
                        "source_id": "general_authoring:req-1",
                    },
                },
                output_model=GeneralAuthoringModelDraft,
                resolved=resolved,
                deterministic=True,
            )
        self.assertTrue(client._remote_response.call_args.kwargs["force_audit"])
        schema = client._remote_response.call_args.kwargs["response_json_schema"]
        self.assertNotIn("$defs", schema)
        self.assertNotIn("skill_spec", schema["required"])
        self.assertEqual(schema["properties"]["turn_type"]["enum"], ["draft", "ask", "refuse"])
        self.assertNotIn("workflow_spec", schema["properties"])
        self.assertEqual(schema["properties"]["object_type"]["const"], "skill")

    @patch("app.llm.client.load_prompt", return_value="prompt")
    def test_authoring_route_accepts_table_check_organizing_schema_only(self, _mock_prompt):
        from pydantic import BaseModel
        from app.services.llm_registry_service import ProviderNotConfigured
        from app.llm.client import LLMClient
        from app.schemas.general_authoring import TableChecksOrganizeOutput

        client = LLMClient.__new__(LLMClient)
        client.settings = SimpleNamespace(llm_max_tokens=2000, llm_deterministic_temperature=0.0, llm_deterministic_top_p=1.0, llm_deterministic_seed=1)
        client._remote_response = MagicMock(return_value=({"turn_type": "checks", "checks": [
            {"label": "重复用药", "instruction": "是否同时开了两种PPI", "source_quote": "是否同时开了两种PPI"}]}, [], []))
        resolved = SimpleNamespace(task_name="general_capability_authoring_v1", model_name="m", model_id="model-1",
                                   model_alias="m", provider_id="provider-1", config_version=3)
        out, _ = client.call_structured_exact(task_name="general_capability_authoring_v1",
            context={"object_type": "table_checks"}, output_model=TableChecksOrganizeOutput, resolved=resolved, deterministic=True)
        self.assertEqual(out["checks"][0]["label"], "重复用药")
        schema = client._remote_response.call_args.kwargs["response_json_schema"]
        self.assertNotIn("$defs", schema)
        self.assertEqual(schema["properties"]["turn_type"]["enum"], ["checks", "ask"])

        class Other(BaseModel):
            value: str
        with self.assertRaises(ProviderNotConfigured):
            client.call_structured_exact(task_name="general_capability_authoring_v1",
                context={"object_type": "skill"}, output_model=Other, resolved=resolved, deterministic=True)

    def test_structured_authoring_refuses_legacy_workflow_contract(self):
        from app.llm.client import _general_authoring_tool_schema
        from app.schemas.general_authoring import GeneralAuthoringModelDraft
        with self.assertRaisesRegex(ValueError, "must be skill"):
            _general_authoring_tool_schema(GeneralAuthoringModelDraft.model_json_schema(), object_type="workflow")


class TestDraftStore(unittest.TestCase):
    def test_owner_revision_ttl_and_request_object_type_are_enforced(self):
        from app.services.general_authoring_draft_store import (
            AUTHORING_DRAFT_TTL_SECONDS,
            DraftAccessDenied,
            DraftConflict,
            GeneralAuthoringDraftStore,
        )

        redis = _FakeRedis()
        store = GeneralAuthoringDraftStore(redis)
        request = store.create_request(user_id="u1", request_id="request-1", object_type="skill")
        self.assertEqual(request["state"], "generating")
        self.assertEqual(store.create_request(user_id="u1", request_id="request-1", object_type="skill"), request)
        with self.assertRaises(DraftConflict):
            store.create_request(user_id="u1", request_id="request-1", object_type="workflow")
        draft = store.complete_request(
            user_id="u1",
            request_id="request-1",
            draft={"draft_id": "draft-1", "request_id": "request-1", "object_type": "skill"},
        )
        self.assertEqual(draft["revision"], 1)
        self.assertEqual(redis.expiries[store.draft_key("draft-1")], AUTHORING_DRAFT_TTL_SECONDS)
        with self.assertRaises(DraftAccessDenied):
            store.get_draft(user_id="u2", draft_id="draft-1")
        updated = store.update_draft(user_id="u1", draft_id="draft-1", revision=1, patch={"description": "new"})
        self.assertEqual(updated["revision"], 2)
        with self.assertRaises(DraftConflict):
            store.update_draft(user_id="u1", draft_id="draft-1", revision=1, patch={"description": "stale"})


class _LateCancelStore:
    def create_request(self, **_kwargs):
        return {"state": "generating"}

    def complete_request(self, **_kwargs):
        from app.services.general_authoring_draft_store import DraftConflict

        raise DraftConflict("cancelled")

    def fail_request(self, **_kwargs):
        raise AssertionError("a late cancel must remain the winning terminal state")


class TestAuthoringService(unittest.TestCase):
    @patch("app.services.general_authoring_service._runtime_model_ready", return_value=True)
    @patch("app.services.general_authoring_service.resolve_provider_for_exact_task_route", return_value=SimpleNamespace())
    @patch("app.services.general_authoring_session_service.route_is_qualified", return_value=True)
    @patch("app.services.general_authoring_service._resolve_resources", return_value=[])
    def test_late_cancel_rejects_model_result(self, _resources, _qualified, _resolver, _runtime):
        from app.schemas.general_authoring import GenerateAuthoringDraftRequest
        from app.services.general_authoring_service import generate_authoring_draft

        llm = MagicMock()
        llm.call_structured_exact.return_value = (_default_model_draft(), {"model_id": "m1"})
        with self.assertRaisesRegex(ValueError, "request_cancelled"):
            generate_authoring_draft(
                MagicMock(),
                payload=GenerateAuthoringDraftRequest(
                    request_id="request-123",
                    object_type="skill",
                    description="create a skill",
                    resources=[],
                ),
                user_id="u1",
                is_admin=False,
                store=_LateCancelStore(),
                llm_client=llm,
            )

    @patch("app.services.general_authoring_service._runtime_model_ready", return_value=True)
    @patch("app.services.general_authoring_service._resolve_resources", return_value=[])
    @patch("app.services.general_authoring_service._find_existing_apply", return_value=None)
    @patch("app.services.general_authoring_service._apply_default_skill", return_value={"skill_id": "skill-1", "version_id": "version-1"})
    def test_apply_creates_one_unpublished_result_and_never_publishes(self, apply_default, _existing, _resources, _runtime):
        from app.services.general_authoring_service import apply_authoring_draft

        draft = {
            **_default_model_draft(),
            "draft_id": "draft-1",
            "request_id": "request-1",
            "state": "generated",
            "revision": 1,
            "resources": [],
        }
        store = MagicMock()
        store.get_draft.return_value = draft
        store.acquire_apply.return_value = {**draft, "state": "applying", "revision": 2}
        store.finish_apply.return_value = {
            **draft,
            "state": "applied_unpublished",
            "skill_id": "skill-1",
            "skill_version_id": "version-1",
        }
        conn = MagicMock()
        conn.transaction.return_value = nullcontext()
        with patch("app.services.skill_service.publish_version") as publish:
            result = apply_authoring_draft(
                conn,
                draft_id="draft-1",
                revision=1,
                user_id="u1",
                is_admin=False,
                store=store,
            )
        self.assertEqual(result["state"], "applied_unpublished")
        apply_default.assert_called_once()
        publish.assert_not_called()


class TestApplyBoundaryValidation(unittest.TestCase):
    """Apply re-runs the host validator instead of trusting the Redis snapshot."""

    def _session(self, snapshot, *, operation="revise"):
        return {
            "session_id": "gas_apply",
            "request_id": "req_applyapply",
            "object_type": "skill",
            "operation": operation,
            "current_valid_snapshot": snapshot,
            "authoring_model_provenance": {"provider_id": "p1", "model_id": "m1", "config_version": 22},
            "base": {"skill_id": "skill-1", "version_id": "version-1", "snapshot_hash": "h"},
            "resources": [],
        }

    def _invalid_snapshot(self):
        # Exactly the shape a legacy baseline used to project to: a version-level
        # result contract that declares nothing, which every run would then fail.
        return {
            "object_type": "skill",
            "display_name": "旧版通用问答",
            "description": "回答问题",
            "skill_spec": {
                "runtime_mode": "default",
                "input_schema": {"source": "prompt_editor", "fields": []},
                "output_schema": {"source": "prompt_editor", "fields": [], "model_config": {}, "result_contract": {}},
                "prompt_template": "回答 {{question}}",
                "bundle_files": [],
            },
            "environment_requirements": [],
        }

    def test_invalid_candidate_is_rejected_before_any_write(self):
        from app.services.general_authoring_service import apply_session_candidate

        conn = MagicMock()
        conn.transaction.return_value = nullcontext()
        with patch("app.services.general_authoring_service._revise_default_skill") as revise, \
             patch("app.services.general_authoring_service._apply_default_skill") as create:
            with self.assertRaisesRegex(ValueError, "candidate_invalid"):
                apply_session_candidate(
                    conn, session=self._session(self._invalid_snapshot()), user_id="u1", is_admin=False
                )
        revise.assert_not_called()
        create.assert_not_called()

    def test_reason_code_stays_stable_for_the_api_layer(self):
        from app.services.general_authoring_service import _reason_code

        self.assertEqual(_reason_code(ValueError("candidate_invalid: skill_spec ...")), "candidate_invalid")

    def test_valid_revise_candidate_still_creates_exactly_one_new_version(self):
        from app.services.general_authoring_service import apply_session_candidate

        snapshot = {
            "object_type": "skill",
            "display_name": "制度问答",
            "description": "根据制度资料回答问题",
            "skill_spec": _default_model_draft()["skill_spec"],
            "environment_requirements": [],
        }
        conn = MagicMock()
        conn.transaction.return_value = nullcontext()
        with patch("app.services.general_authoring_service._find_existing_apply", return_value=None), \
             patch("app.services.general_authoring_service._runtime_model_ready", return_value=True), \
             patch("app.services.general_authoring_service._assert_baseline_unchanged"), \
             patch(
                 "app.services.general_authoring_service._revise_default_skill",
                 return_value={"skill_id": "skill-1", "version_id": "version-2"},
             ) as revise:
            result = apply_session_candidate(
                conn, session=self._session(snapshot), user_id="u1", is_admin=False
            )
        self.assertEqual(revise.call_count, 1)
        self.assertEqual(result["version_id"], "version-2")
        # Apply must deep-link to the exact new Version, not just the Skill.
        self.assertIn("version_id=version-2", result["editor_url"])
        self.assertTrue(result["editor_url"].startswith("/skill-studio/ai-create?"))
        self.assertEqual(result["editor_kind"], "conversation")

    def test_idempotent_replay_deep_links_to_the_same_exact_version(self):
        from app.services.general_authoring_service import apply_session_candidate

        conn = MagicMock()
        conn.transaction.return_value = nullcontext()
        snapshot = {
            "object_type": "skill",
            "display_name": "制度问答",
            "description": "根据制度资料回答问题",
            "skill_spec": _default_model_draft()["skill_spec"],
            "environment_requirements": [],
        }
        # A revise commits its Version on the existing Skill, so the replay
        # lookup is the revise-side one; the create-side stable skill_code could
        # never find such a Version.
        with patch(
            "app.services.general_authoring_service._find_existing_revise_apply",
            return_value={"skill_id": "skill-1", "version_id": "version-2"},
        ):
            result = apply_session_candidate(
                conn, session=self._session(snapshot), user_id="u1", is_admin=False
            )
        self.assertIn("version_id=version-2", result["editor_url"])
        self.assertTrue(result["editor_url"].startswith("/skill-studio/ai-create?"))


class TestEditorDeepLink(unittest.TestCase):
    def test_skill_url_carries_the_exact_version(self):
        from app.services.general_authoring_service import _editor_url

        self.assertEqual(
            _editor_url("skill", "skill-1", "version-2"),
            "/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=skill-1&version_id=version-2",
        )

    def test_workflow_url_keeps_the_format_and_adds_the_version(self):
        from app.services.general_authoring_service import _editor_url

        self.assertEqual(
            _editor_url("workflow", "skill-1", "version-2", "general_workflow_v2"),
            "/skill-studio/flow/skill-1"
            "?format=general_workflow_v2&from=general_authoring&version_id=version-2",
        )

    def test_version_id_is_url_encoded_and_optional(self):
        from app.services.general_authoring_service import _editor_url

        self.assertIn("version_id=a%2Fb%3Fc", _editor_url("skill", "skill-1", "a/b?c"))
        self.assertEqual(
            _editor_url("skill", "skill-1"),
            "/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=skill-1&version_id=",
        )

    def test_legacy_draft_store_finish_apply_uses_the_same_deep_link(self):
        store_module = __import__(
            "app.services.general_authoring_draft_store", fromlist=["_editor_url_for"]
        )
        self.assertEqual(
            store_module._editor_url_for("workflow", "skill-1", "version-2"),
            "/skill-studio/flow/skill-1"
            "?format=general_workflow_v2&from=general_authoring&version_id=version-2",
        )


class TestLegacyDraftQualificationGate(unittest.TestCase):
    """The compatibility one-shot adapter shares the session's qualification gate."""

    @patch("app.services.general_authoring_service._runtime_model_ready", return_value=True)
    @patch("app.services.general_authoring_service.resolve_provider_for_exact_task_route", return_value=SimpleNamespace())
    @patch("app.services.general_authoring_session_service.route_is_qualified", return_value=False)
    @patch("app.services.general_authoring_service._resolve_resources", return_value=[])
    def test_unqualified_route_blocks_generation_before_the_model_is_called(
        self, _resources, _qualified, _resolver, _runtime
    ):
        from app.schemas.general_authoring import GenerateAuthoringDraftRequest
        from app.services.general_authoring_service import generate_authoring_draft

        llm = MagicMock()
        store = MagicMock()
        store.create_request.return_value = {"state": "generating"}
        with self.assertRaisesRegex(ValueError, "authoring_model_unqualified"):
            generate_authoring_draft(
                MagicMock(),
                payload=GenerateAuthoringDraftRequest(
                    request_id="request-123",
                    object_type="skill",
                    description="create a skill",
                    resources=[],
                ),
                user_id="u1",
                is_admin=False,
                store=store,
                llm_client=llm,
            )
        llm.call_structured_exact.assert_not_called()
        store.fail_request.assert_called_once()
        self.assertEqual(
            store.fail_request.call_args.kwargs["reason_code"], "authoring_model_unqualified"
        )


class TestAuthoringResultContract(unittest.TestCase):
    def test_json_contract_requires_parseable_object_and_required_keys(self):
        from app.services.general_task_service import _validate_general_authoring_result_contract

        version = {
            "authoring_meta_json": json.dumps({"schema_version": "general_authoring_apply_v1"}),
            "output_schema_json": json.dumps({
                "result_contract": {"kind": "json", "required_keys": ["summary", "items"]}
            }),
        }
        _validate_general_authoring_result_contract(
            version, {"output": json.dumps({"summary": "ok", "items": []}), "artifacts": []}
        )
        with self.assertRaisesRegex(ValueError, "authoring_result_json_missing_keys"):
            _validate_general_authoring_result_contract(version, {"output": '{"summary":"ok"}', "artifacts": []})
        with self.assertRaisesRegex(ValueError, "authoring_result_json_invalid"):
            _validate_general_authoring_result_contract(version, {"output": "not json", "artifacts": []})

    def test_non_authoring_versions_keep_existing_open_result_behavior(self):
        from app.services.general_task_service import _validate_general_authoring_result_contract

        _validate_general_authoring_result_contract(
            {"authoring_meta_json": json.dumps({"schema_version": "manual"})},
            {"output": "", "artifacts": []},
        )


if __name__ == "__main__":
    unittest.main()
