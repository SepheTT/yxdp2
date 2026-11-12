"""Focused tests for the general authoring session v2 contract.

Covers the invariants the frozen plan calls out: atomic turns, failed turns not
polluting the last valid revision, one-step undo, revise resource read-only
boundary, deterministic graph edits, redacted diffs and manual-only model
qualification.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


class _FakePipeline:
    def __init__(self, redis):
        self.redis = redis
        self.pending: list[tuple] = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def watch(self, *_keys):
        return True

    def get(self, key):
        return self.redis.get(key)

    def multi(self):
        return True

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

    def ping(self):
        return True

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value, *, ex=None, nx=False):
        if nx and key in self.values:
            return False
        self.values[key] = value
        return True

    def pipeline(self):
        return _FakePipeline(self)


def _store():
    from app.services.general_authoring_draft_store import GeneralAuthoringDraftStore

    return GeneralAuthoringDraftStore(client=_FakeRedis())


def _skill_snapshot(prompt: str = "请回答用户问题：{{question}}") -> dict:
    return {
        "object_type": "skill",
        "display_name": "指南问答",
        "description": "基于绑定指南回答临床问题",
        "skill_spec": {
            "runtime_mode": "default",
            "input_schema": {
                "source": "prompt_editor",
                "fields": [{"key": "question", "label": "问题", "type": "text", "required": True}],
            },
            "output_schema": {
                "source": "prompt_editor",
                "fields": [],
                "result_contract": {"kind": "text", "description": "自然语言回答"},
            },
            "prompt_template": prompt,
            "bundle_files": [],
        },
        "environment_requirements": [],
    }


def _seed_session(store, *, operation="create", snapshot=None, object_type="skill"):
    session = {
        "session_id": "gas_test",
        "request_id": "req_testtest",
        "object_type": object_type,
        "operation": operation,
        "state": "ready",
        "revision": 1 if snapshot else 0,
        "current_valid_snapshot": snapshot,
        "previous_valid_snapshot": None,
        "last_diff": None,
        "validation": {"blocking": []},
        "conversation": [],
        "active_turn": None,
        "apply_result": None,
        "authoring_model_provenance": {
            "provider_id": "p1",
            "model_id": "m1",
            "config_version": 22,
            "api_base_fingerprint": "abc",
        },
        "base": None,
        "resources": [],
    }
    return store.create_session(user_id="u1", request_id="req_testtest", session=session)


class TestSessionRevisionSemantics(unittest.TestCase):
    def test_create_session_starts_at_revision_zero_and_cannot_apply(self):
        store = _store()
        _seed_session(store)
        session = store.get_session(user_id="u1", session_id="gas_test")
        self.assertEqual(session["revision"], 0)
        self.assertIsNone(session["current_valid_snapshot"])
        from app.services.general_authoring_draft_store import DraftConflict

        with self.assertRaises(DraftConflict) as ctx:
            store.acquire_session_apply(
                user_id="u1", session_id="gas_test", expected_revision=0, apply_request_id="ap_testtest"
            )
        self.assertEqual(str(ctx.exception), "candidate_invalid")

    def test_first_successful_turn_produces_revision_one(self):
        store = _store()
        _seed_session(store)
        store.begin_turn(user_id="u1", session_id="gas_test", turn_id="t1", expected_revision=0)
        updated = store.commit_turn(
            user_id="u1",
            session_id="gas_test",
            turn_id="t1",
            expected_revision=0,
            candidate=_skill_snapshot(),
            diff={"kind": "turn", "entries": []},
            validation={"blocking": []},
        )
        self.assertEqual(updated["revision"], 1)
        self.assertEqual(updated["state"], "ready")

    def test_failed_turn_keeps_previous_valid_revision(self):
        store = _store()
        _seed_session(store, snapshot=_skill_snapshot())
        store.begin_turn(user_id="u1", session_id="gas_test", turn_id="t2", expected_revision=1)
        updated = store.fail_turn(
            user_id="u1", session_id="gas_test", turn_id="t2", reason_code="candidate_invalid"
        )
        self.assertEqual(updated["revision"], 1)
        self.assertEqual(updated["state"], "ready")
        self.assertEqual(updated["current_valid_snapshot"], _skill_snapshot())
        self.assertEqual(updated["active_turn"]["state"], "failed")
        self.assertEqual(updated["active_turn"]["reason_code"], "candidate_invalid")

    def test_concurrent_turn_on_same_revision_conflicts(self):
        from app.services.general_authoring_draft_store import DraftConflict

        store = _store()
        _seed_session(store, snapshot=_skill_snapshot())
        store.begin_turn(user_id="u1", session_id="gas_test", turn_id="t1", expected_revision=1)
        with self.assertRaises(DraftConflict) as ctx:
            store.begin_turn(user_id="u1", session_id="gas_test", turn_id="t2", expected_revision=1)
        self.assertEqual(str(ctx.exception), "turn_in_progress")

    def test_late_response_cannot_overwrite_cancelled_turn(self):
        from app.services.general_authoring_draft_store import DraftConflict

        store = _store()
        _seed_session(store, snapshot=_skill_snapshot())
        store.begin_turn(user_id="u1", session_id="gas_test", turn_id="t1", expected_revision=1)
        store.cancel_turn(user_id="u1", session_id="gas_test", turn_id="t1")
        with self.assertRaises(DraftConflict) as ctx:
            store.commit_turn(
                user_id="u1",
                session_id="gas_test",
                turn_id="t1",
                expected_revision=1,
                candidate=_skill_snapshot("late"),
                diff={},
                validation={},
            )
        self.assertEqual(str(ctx.exception), "cancelled_by_user")
        session = store.get_session(user_id="u1", session_id="gas_test")
        self.assertEqual(session["revision"], 1)

    def test_undo_restores_previous_and_is_single_step(self):
        from app.services.general_authoring_draft_store import DraftConflict

        store = _store()
        _seed_session(store, snapshot=_skill_snapshot("v1"))
        store.begin_turn(user_id="u1", session_id="gas_test", turn_id="t1", expected_revision=1)
        store.commit_turn(
            user_id="u1",
            session_id="gas_test",
            turn_id="t1",
            expected_revision=1,
            candidate=_skill_snapshot("v2"),
            diff={},
            validation={},
        )
        undone = store.undo_session(user_id="u1", session_id="gas_test", expected_revision=2)
        self.assertEqual(undone["revision"], 3)
        self.assertEqual(undone["current_valid_snapshot"]["skill_spec"]["prompt_template"], "v1")
        with self.assertRaises(DraftConflict):
            store.undo_session(user_id="u1", session_id="gas_test", expected_revision=3)

    def test_discard_leaves_no_candidate(self):
        store = _store()
        _seed_session(store, snapshot=_skill_snapshot())
        discarded = store.discard_session(user_id="u1", session_id="gas_test", expected_revision=1)
        self.assertEqual(discarded["state"], "discarded")
        self.assertIsNone(discarded["current_valid_snapshot"])

    def test_other_user_cannot_read_session(self):
        from app.services.general_authoring_draft_store import DraftAccessDenied

        store = _store()
        _seed_session(store, snapshot=_skill_snapshot())
        with self.assertRaises(DraftAccessDenied):
            store.get_session(user_id="intruder", session_id="gas_test")


class TestSkillCandidateTools(unittest.TestCase):
    def _tools(self, operation="create", candidate=None):
        from app.services.general_authoring_agent_service import SkillCandidateTools
        from app.services.general_authoring_session_service import validate_skill_candidate

        return SkillCandidateTools(
            candidate=candidate or {"object_type": "skill", "display_name": "", "description": ""},
            operation=operation,
            allowed_resources={"f1": {"file_id": "f1", "role": "reference", "display_name": "指南"}},
            validate=validate_skill_candidate,
        )

    def test_revise_rejects_resource_plan_changes(self):
        tools = self._tools(operation="revise")
        self.assertNotIn("set_resource_plan", tools.tool_names)
        with self.assertRaises(ValueError) as ctx:
            tools.execute("set_resource_plan", {"resources": [{"file_id": "f1", "role": "reference"}]})
        self.assertIn("resource_change_requires_new_object", str(ctx.exception))

    def test_create_rejects_unauthorized_resource(self):
        tools = self._tools()
        with self.assertRaises(ValueError) as ctx:
            tools.execute("set_resource_plan", {"resources": [{"file_id": "other", "role": "reference"}]})
        self.assertIn("resource_access_denied", str(ctx.exception))

    def test_finalize_blocks_on_invalid_candidate(self):
        tools = self._tools()
        result = tools.execute("finalize_skill_candidate", {"summary": "done"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "candidate_invalid")

    def test_bundle_files_rejected_for_default_runtime(self):
        tools = self._tools()
        tools.execute("set_skill_identity", {"display_name": "n", "description": "d"})
        spec = _skill_snapshot()["skill_spec"]
        tools.execute("set_skill_spec", {
            "runtime_mode": "default",
            "input_schema": {"fields": spec["input_schema"]["fields"]},
            "output_schema": {"fields": [], "result_contract": spec["output_schema"]["result_contract"]},
            "prompt_template": "答复 {{question}}",
        })
        with self.assertRaises(ValueError):
            tools.execute("put_bundle_file", {"path": "scripts/run.py", "content": "print(1)"})

    def test_set_spec_preserves_existing_protocol_only_when_omitted(self):
        for operation, previous, explicit, expected in (
            ("revise", "tool_runtime_v1", None, "tool_runtime_v1"),
            ("create", None, None, "code_block_v1"),
            ("revise", "tool_runtime_v1", "code_block_v1", "code_block_v1"),
        ):
            with self.subTest(operation=operation, previous=previous, explicit=explicit):
                spec = {"tool_runtime_tools": ["search_skill_kb"]}
                if previous is not None:
                    spec["execution_protocol"] = previous
                tools = self._tools(operation=operation, candidate={"skill_spec": spec})
                args = {"runtime_mode": "deep_agent", "system_prompt": "按用户要求处理输入",
                        "input_schema": {"fields": []},
                        "output_schema": {"result_contract": {"kind": "text", "description": "输出结果"}}}
                if explicit is not None:
                    args["execution_protocol"] = explicit
                self.assertTrue(tools.execute("set_skill_spec", args)["ok"])
                actual = tools.candidate["skill_spec"]
                self.assertEqual(actual["execution_protocol"], expected)
                self.assertEqual(actual["tool_runtime_tools"], [])

    def test_unknown_tool_field_is_rejected_before_execution(self):
        from app.services.general_authoring_agent_service import _SKILL_TOOL_SCHEMAS, _check_arguments

        with self.assertRaises(ValueError) as ctx:
            _check_arguments(
                "set_skill_identity",
                _SKILL_TOOL_SCHEMAS["set_skill_identity"],
                {"display_name": "a", "description": "b", "is_published": True},
            )
        self.assertIn("is_published", str(ctx.exception))


class TestToolLoopBudget(unittest.TestCase):
    def _loop(self, responses, **kwargs):
        from app.services.general_authoring_agent_service import AuthoringToolLoop

        client = MagicMock()
        client.chat_tools_exact.side_effect = responses
        resolved = MagicMock()
        resolved.task_name = "general_capability_authoring_v1"
        return AuthoringToolLoop(
            llm_client=client,
            resolved=resolved,
            source_context={"source_kind": "sandbox", "source_id": "s"},
            **kwargs,
        )

    def test_missing_finalize_fails_the_turn(self):
        from app.services.general_authoring_agent_service import (
            _SKILL_TOOL_SCHEMAS,
            AuthoringTurnError,
        )

        responses = [
            {"content": "", "tool_calls": [{"id": "1", "name": "validate_skill_candidate", "arguments": "{}"}], "raw_tool_calls": []}
        ] * 2
        loop = self._loop(responses, max_model_rounds=2)
        with self.assertRaises(AuthoringTurnError) as ctx:
            loop.run(
                system_prompt="s",
                user_message="m",
                tool_names=list(_SKILL_TOOL_SCHEMAS),
                schemas=_SKILL_TOOL_SCHEMAS,
                executor=lambda name, args: {"ok": True},
                finalize_tool="finalize_skill_candidate",
            )
        self.assertEqual(ctx.exception.reason_code, "authoring_turn_budget_exceeded")

    def test_prose_only_answer_is_not_a_commit_signal(self):
        from app.services.general_authoring_agent_service import (
            _SKILL_TOOL_SCHEMAS,
            AuthoringTurnError,
        )

        loop = self._loop([{"content": "我已经做完了", "tool_calls": [], "raw_tool_calls": []}])
        with self.assertRaises(AuthoringTurnError) as ctx:
            loop.run(
                system_prompt="s",
                user_message="m",
                tool_names=list(_SKILL_TOOL_SCHEMAS),
                schemas=_SKILL_TOOL_SCHEMAS,
                executor=lambda name, args: {"ok": True},
                finalize_tool="finalize_skill_candidate",
            )
        self.assertEqual(ctx.exception.reason_code, "candidate_invalid")

    def test_tool_call_budget_is_enforced(self):
        from app.services.general_authoring_agent_service import (
            _SKILL_TOOL_SCHEMAS,
            AuthoringTurnError,
        )

        calls = [{"id": str(i), "name": "validate_skill_candidate", "arguments": "{}"} for i in range(3)]
        loop = self._loop(
            [{"content": "", "tool_calls": calls, "raw_tool_calls": []}] * 4,
            max_tool_calls=2,
        )
        with self.assertRaises(AuthoringTurnError) as ctx:
            loop.run(
                system_prompt="s",
                user_message="m",
                tool_names=list(_SKILL_TOOL_SCHEMAS),
                schemas=_SKILL_TOOL_SCHEMAS,
                executor=lambda name, args: {"ok": True},
                finalize_tool="finalize_skill_candidate",
            )
        self.assertEqual(ctx.exception.reason_code, "authoring_turn_budget_exceeded")




class TestDiffAndSnapshot(unittest.TestCase):
    def test_secret_looking_env_default_is_redacted(self):
        from app.services.general_authoring_session_service import build_diff

        before = {"object_type": "skill", "environment_requirements": []}
        after = {
            "object_type": "skill",
            "environment_requirements": [
                {"name": "APP_SECRET_HINT", "purpose": "p", "required": True, "default": "super-secret"}
            ],
        }
        diff = build_diff(before, after)
        entry = next(item for item in diff["entries"] if item["kind"] == "environment")
        self.assertEqual(entry["after"]["default"], "***")
        self.assertNotIn("super-secret", str(diff))

    def test_bundle_file_diff_reports_paths_and_line_counts(self):
        from app.services.general_authoring_session_service import build_diff

        before = _skill_snapshot()
        before["skill_spec"]["runtime_mode"] = "deep_agent"
        before["skill_spec"]["bundle_files"] = [{"path": "scripts/a.py", "content": "one\n"}]
        after = {**before, "skill_spec": {**before["skill_spec"], "bundle_files": [
            {"path": "scripts/a.py", "content": "one\ntwo\n"},
            {"path": "scripts/b.py", "content": "new\n"},
        ]}}
        diff = build_diff(before, after)
        changes = {item["path"]: item["change"] for item in diff["entries"] if item["kind"] == "bundle_file"}
        self.assertEqual(changes, {"scripts/a.py": "modified", "scripts/b.py": "added"})

    def test_snapshot_hash_ignores_field_order(self):
        from app.services.general_authoring_session_service import snapshot_hash

        first = _skill_snapshot()
        second = _skill_snapshot()
        second["environment_requirements"] = []
        self.assertEqual(snapshot_hash(first), snapshot_hash(second))

    def test_skill_baseline_drops_host_owned_output_projection_metadata(self):
        import json

        from app.services.general_authoring_session_service import project_baseline_snapshot

        row = {
            "skill_id": "skill-1",
            "skill_name": "指南问答",
            "execution_profile": "general_flexible",
            "owner_user_id": "u1",
            "updated_by": "u1",
            "visibility_scope": "user",
            "status": "published",
            "skill_version_id": "version-1",
            "runtime_mode": "default",
            "execution_protocol": "code_block_v1",
            "is_published": 1,
            "clinical_intent": "回答问题",
            "logic_notes": "回答 {{question}}",
            "input_schema_json": json.dumps({
                "source": "prompt_editor",
                "fields": [{"key": "question", "label": "问题", "type": "text", "required": True}],
            }),
            "output_schema_json": json.dumps({
                "source": "prompt_editor",
                "fields": [],
                "model_config": {"temperature": 0.2},
                "result_contract": {"kind": "text", "description": "回答", "required_keys": []},
                "skill_meta": {"host_owned": True},
            }),
            "compiled_dsl_json": "{}",
            "bundle_root_path": None,
            "package_id": None,
            "agent_policy_json": "{}",
            "authoring_meta_json": "{}",
        }
        with patch("app.services.general_authoring_session_service.fetch_one", return_value=row):
            projected = project_baseline_snapshot(
                MagicMock(), skill_id="skill-1", version_id="version-1", user_id="u1", is_admin=False
            )

        output = projected["snapshot"]["skill_spec"]["output_schema"]
        self.assertEqual(
            set(output),
            {"source", "fields", "model_config", "result_contract"},
        )
        self.assertNotIn("skill_meta", output)


def _legacy_version_row(**overrides) -> dict:
    """A general_flexible version created by the *old* editor, not by authoring."""
    import json

    row = {
        "skill_id": "skill-legacy",
        "skill_name": "旧版通用问答",
        "execution_profile": "general_flexible",
        "owner_user_id": "u1",
        "updated_by": "u1",
        "visibility_scope": "user",
        "status": "published",
        "skill_version_id": "version-9",
        "runtime_mode": "default",
        "execution_protocol": "code_block_v1",
        "is_published": 1,
        "clinical_intent": "回答问题",
        "logic_notes": "回答 {{question}}",
        # Old shape: `name` instead of `key`, an unsupported field type, a
        # host-only extra key and a select without representable options.
        "input_schema_json": json.dumps({
            "source": "prompt_editor",
            "fields": [
                {"name": "question", "label": "问题", "type": "long_text", "required": False, "hidden": True},
                {"name": "mode", "label": "模式", "type": "select", "options": ["快速", "详细"]},
                {"name": "9bad", "label": "非法键", "type": "text"},
            ],
        }),
        # Old shape: no result_contract at all, plus unsupported model knobs.
        "output_schema_json": json.dumps({
            "source": "prompt_editor",
            "fields": [{"key": "answer", "label": "回答", "type": "text"}],
            "model_config": {"temperature": 0.3, "top_p": 0.9, "max_tokens": 20},
            "skill_meta": {"host_owned": True},
        }),
        "compiled_dsl_json": "{}",
        "bundle_root_path": None,
        "package_id": None,
        "agent_policy_json": "{}",
        "authoring_meta_json": "{}",
    }
    row.update(overrides)
    return row


class TestLegacyBaselineProjection(unittest.TestCase):
    """A historical general_flexible version must project onto a *valid* candidate.

    Otherwise revise either blocks every turn on `candidate_invalid`, or applies
    a Version whose declared result contract can never be satisfied at runtime.
    """

    def _project(self, row):
        from app.services.general_authoring_session_service import project_baseline_snapshot

        with patch("app.services.general_authoring_session_service.fetch_one", return_value=row):
            return project_baseline_snapshot(
                MagicMock(), skill_id=row["skill_id"], version_id=row["skill_version_id"], user_id="u1", is_admin=False
            )

    def test_legacy_default_baseline_projects_onto_a_valid_candidate(self):
        from app.services.general_authoring_session_service import validate_skill_candidate

        snapshot = self._project(_legacy_version_row())["snapshot"]
        self.assertEqual(validate_skill_candidate(snapshot), [])

        spec = snapshot["skill_spec"]
        keys = [field["key"] for field in spec["input_schema"]["fields"]]
        self.assertEqual(keys, ["question", "mode"])  # the illegal key is dropped
        self.assertEqual(spec["input_schema"]["fields"][0]["type"], "text")  # unsupported type
        self.assertTrue(spec["input_schema"]["fields"][0]["required"])  # one required input
        self.assertEqual(
            spec["input_schema"]["fields"][1]["options"],
            [{"label": "快速", "value": "快速"}, {"label": "详细", "value": "详细"}],
        )
        # Host-only / unsupported model knobs never reach the editable candidate.
        self.assertEqual(spec["output_schema"]["model_config"], {"temperature": 0.3})
        self.assertNotIn("skill_meta", spec["output_schema"])

    def test_missing_result_contract_becomes_text_not_a_guessed_json_gate(self):
        snapshot = self._project(_legacy_version_row())["snapshot"]
        contract = snapshot["skill_spec"]["output_schema"]["result_contract"]
        self.assertEqual(contract["kind"], "text")
        self.assertEqual(contract["required_keys"], [])

    def test_existing_authoring_contract_is_preserved_verbatim(self):
        import json

        declared = {"kind": "json", "description": "结构化结果", "required_keys": ["summary"]}
        row = _legacy_version_row(output_schema_json=json.dumps({
            "source": "prompt_editor",
            "fields": [],
            "model_config": {},
            "result_contract": declared,
        }))
        snapshot = self._project(row)["snapshot"]
        self.assertEqual(snapshot["skill_spec"]["output_schema"]["result_contract"], declared)

    def test_baseline_without_input_fields_gets_one_explicit_required_input(self):
        import json

        from app.services.general_authoring_session_service import validate_skill_candidate

        row = _legacy_version_row(input_schema_json=json.dumps({"source": "prompt_editor", "fields": []}))
        snapshot = self._project(row)["snapshot"]
        fields = snapshot["skill_spec"]["input_schema"]["fields"]
        self.assertEqual(len(fields), 1)
        self.assertEqual((fields[0]["key"], fields[0]["type"], fields[0]["required"]), ("input_text", "textarea", True))
        self.assertEqual(validate_skill_candidate(snapshot), [])

    def test_deep_agent_baseline_without_a_real_bundle_is_blocked_not_faked(self):
        from app.services.general_authoring_session_service import AuthoringError

        row = _legacy_version_row(runtime_mode="deep_agent", logic_notes="你是一个数据处理助手")
        with patch("app.services.general_authoring_session_service._read_bundle_files", return_value=[]):
            with self.assertRaises(AuthoringError) as ctx:
                self._project(row)
        self.assertEqual(ctx.exception.reason_code, "unsupported_runtime_capability")

    def test_deep_agent_baseline_without_a_system_prompt_is_blocked(self):
        from app.services.general_authoring_session_service import AuthoringError

        row = _legacy_version_row(runtime_mode="deep_agent", logic_notes="   ")
        with patch(
            "app.services.general_authoring_session_service._read_bundle_files",
            return_value=[{"path": "run.py", "content": "print(1)"}],
        ):
            with self.assertRaises(AuthoringError) as ctx:
                self._project(row)
        self.assertEqual(ctx.exception.reason_code, "unsupported_runtime_capability")

    def test_legitimate_deep_agent_baseline_still_projects(self):
        from app.services.general_authoring_session_service import validate_skill_candidate

        row = _legacy_version_row(
            runtime_mode="deep_agent",
            execution_protocol="tool_runtime_v1",
            logic_notes="你是一个数据处理助手",
        )
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / 'SKILL.md').write_text('---\nname: baseline\nruntime_mode: deep_agent\nexecution_profile: general_flexible\nexecution_protocol: tool_runtime_v1\n---\n\n说明\n')
            (root / 'run.py').write_text('print(1)')
            row['bundle_root_path'] = str(root)
            snapshot = self._project(row)['snapshot']
        spec = snapshot["skill_spec"]
        self.assertEqual(spec["execution_protocol"], "tool_runtime_v1")
        self.assertEqual(spec["bundle_files"], [{"path": "run.py", "content": "print(1)"}])
        self.assertEqual(validate_skill_candidate(snapshot), [])


class TestReviseSessionBaselineValidation(unittest.TestCase):
    def _create_revise_session(self, row):
        from app.services.general_authoring_session_service import create_session

        resolved = MagicMock()
        resolved.provider_id, resolved.model_id, resolved.config_version, resolved.api_base = "p1", "m1", 22, "http://x"
        with patch("app.services.general_authoring_session_service._resolve_route", return_value=resolved), \
             patch("app.services.general_authoring_session_service.route_is_qualified", return_value=True), \
             patch("app.services.general_authoring_session_service.route_provenance", return_value={"provider_id": "p1", "model_id": "m1", "config_version": 22}), \
             patch("app.services.general_authoring_session_service._runtime_model_ready", return_value=True), \
             patch("app.services.general_authoring_session_service._inherited_resources", return_value=[]), \
             patch("app.services.general_authoring_session_service.fetch_one", return_value=row):
            return create_session(
                MagicMock(),
                payload={
                    "request_id": "req_revise01",
                    "object_type": "skill",
                    "operation": "revise",
                    "base": {"skill_id": row["skill_id"], "version_id": row["skill_version_id"]},
                },
                user_id="u1",
                is_admin=False,
                store=_store(),
            )

    def test_representable_baseline_starts_clean_at_revision_one(self):
        session = self._create_revise_session(_legacy_version_row())
        self.assertEqual(session["revision"], 1)
        self.assertEqual(session["validation"], {"blocking": [], "warnings": [], "checked": "baseline"})

    def test_unrepresentable_baseline_exposes_real_blocking_and_cannot_apply(self):
        # An empty prompt cannot satisfy the default-runtime contract; the
        # session must say so instead of silently offering "应用更改".
        session = self._create_revise_session(_legacy_version_row(logic_notes=""))
        self.assertEqual(session["revision"], 1)
        self.assertTrue(session["validation"]["blocking"])
        self.assertTrue(
            any("prompt_template" in str(item) for item in session["validation"]["blocking"]),
            session["validation"]["blocking"],
        )


class TestModelQualification(unittest.TestCase):
    def _resolved(self):
        resolved = MagicMock()
        resolved.provider_id = "p1"
        resolved.model_id = "m1"
        resolved.config_version = 22
        return resolved

    def test_latest_failing_record_blocks_and_does_not_fall_back(self):
        from app.services.general_authoring_session_service import route_is_qualified

        row = {"passed": False, "case_results": [{"suite": "general_authoring_v1", "case": "a", "passed": False}]}
        with patch("app.services.general_authoring_session_service.fetch_one", return_value=row):
            self.assertFalse(route_is_qualified(MagicMock(), self._resolved()))

    def test_missing_record_blocks(self):
        from app.services.general_authoring_session_service import route_is_qualified

        with patch("app.services.general_authoring_session_service.fetch_one", return_value=None):
            self.assertFalse(route_is_qualified(MagicMock(), self._resolved()))

    def test_candidate_qualification_reads_identity_without_decrypting_provider_key(self):
        from app.services.general_authoring_session_service import authoring_model_is_qualified

        row = {
            "provider_id": "p1",
            "api_base": "https://models.example.com/v1",
            "model_id": "m1",
            "model_alias": "qwen-strong",
            "model_name": "qwen-strong",
            "capabilities": ["chat"],
        }
        with patch("app.services.general_authoring_session_service.fetch_one", return_value=row), patch(
            "app.services.general_authoring_session_service.route_is_qualified",
            return_value=True,
        ) as qualified:
            self.assertTrue(authoring_model_is_qualified(MagicMock(), "m1"))

        self.assertEqual(qualified.call_args.args[1].provider_id, "p1")
        self.assertEqual(qualified.call_args.args[1].model_id, "m1")

    def test_candidate_qualification_does_not_hide_database_failures(self):
        from app.services.general_authoring_session_service import authoring_model_is_qualified

        with patch(
            "app.services.general_authoring_session_service.fetch_one",
            side_effect=RuntimeError("database unavailable"),
        ):
            with self.assertRaisesRegex(RuntimeError, "database unavailable"):
                authoring_model_is_qualified(MagicMock(), "m1")

    def _full_suite(self, passed=True):
        from app.services.general_authoring_session_service import (
            QUALIFICATION_CASES,
            QUALIFICATION_SUITE,
        )

        return [
            {"suite": QUALIFICATION_SUITE, "case": name, "passed": passed}
            for name in sorted(QUALIFICATION_CASES)
        ]

    def test_passing_manual_record_for_exact_route_qualifies(self):
        from app.services.general_authoring_session_service import route_is_qualified

        row = {"passed": True, "case_results": self._full_suite(), "config_version": 21}
        with patch("app.services.general_authoring_session_service.fetch_one", return_value=row) as fetch, patch(
            "app.services.general_authoring_session_service.qualification_model_configuration_matches",
            return_value=True,
        ):
            self.assertTrue(route_is_qualified(MagicMock(), self._resolved()))
        sql = fetch.call_args.args[1]
        params = fetch.call_args.args[2]
        self.assertIn("gate_phase = %s", sql)
        self.assertEqual(params[0], "manual")
        self.assertIn("ORDER BY created_at DESC", sql)
        # JSONB containment, not a text LIKE probe.
        self.assertIn("case_results @> %s::jsonb", sql)
        self.assertNotIn("like", sql.lower())
        # Must not filter on passed in SQL: newest record wins, then must pass.
        self.assertNotIn("passed = true", sql.lower())
        # Qualification follows the exact provider/model technical identity,
        # not unrelated global Registry version increments.
        self.assertNotIn("config_version = %s", sql)

    def test_partial_suite_never_qualifies(self):
        from app.services.general_authoring_session_service import route_is_qualified

        partial = self._full_suite()[:-1]
        row = {"passed": True, "case_results": partial}
        with patch("app.services.general_authoring_session_service.fetch_one", return_value=row):
            self.assertFalse(route_is_qualified(MagicMock(), self._resolved()))

    def test_one_failing_case_blocks_the_whole_suite(self):
        from app.services.general_authoring_session_service import route_is_qualified

        cases = self._full_suite()
        cases[0]["passed"] = False
        with patch(
            "app.services.general_authoring_session_service.fetch_one",
            return_value={"passed": True, "case_results": cases},
        ):
            self.assertFalse(route_is_qualified(MagicMock(), self._resolved()))

    def test_frozen_case_set_has_the_six_production_paths(self):
        from app.services.general_authoring_session_service import QUALIFICATION_CASES

        self.assertEqual(
            QUALIFICATION_CASES,
            {
                "default_skill_tool_loop",
                "deep_agent_skill_tool_loop",
                "skill_partial_revise",
                "workflow_v2_build",
                "workflow_v2_revise",
                "illegal_request_rejected",
            },
        )

    def test_readiness_reports_unqualified_reason(self):
        from app.services.general_authoring_session_service import authoring_readiness

        store = _store()
        with patch("app.services.general_authoring_session_service._resolve_route", return_value=self._resolved()), \
             patch("app.services.general_authoring_session_service.route_is_qualified", return_value=False):
            result = authoring_readiness(MagicMock(), store=store)
        self.assertFalse(result["authoring_ready"])
        self.assertEqual(result["reason_code"], "authoring_model_unqualified")


class TestReviseResourceBoundary(unittest.TestCase):
    def test_revise_session_request_rejects_resource_edits(self):
        from pydantic import ValidationError

        from app.schemas.general_authoring import CreateAuthoringSessionRequest

        with self.assertRaises(ValidationError) as ctx:
            CreateAuthoringSessionRequest.model_validate({
                "request_id": "req_abcdefgh",
                "object_type": "skill",
                "operation": "revise",
                "base": {"skill_id": "s1", "version_id": "v1"},
                "resources": [{"file_id": "f1", "role": "reference"}],
            })
        self.assertIn("resource_change_requires_new_object", str(ctx.exception))

    def test_create_session_rejects_a_base_version(self):
        from pydantic import ValidationError

        from app.schemas.general_authoring import CreateAuthoringSessionRequest

        with self.assertRaises(ValidationError):
            CreateAuthoringSessionRequest.model_validate({
                "request_id": "req_abcdefgh",
                "object_type": "skill",
                "operation": "create",
                "base": {"skill_id": "s1", "version_id": "v1"},
            })


class TestPublicSessionRedaction(unittest.TestCase):
    def _public(self):
        from app.services.general_authoring_session_service import _public_session

        return _public_session({
            "session_id": "gas_1",
            "object_type": "skill",
            "operation": "revise",
            "state": "ready",
            "revision": 2,
            "base": {
                "skill_id": "sk1",
                "version_id": "v1",
                "runtime_mode": "default",
                "workflow_format": None,
                "was_active_published": True,
                "skill_name": "n",
                "snapshot_hash": "deadbeef",
                "owner_user_id": "u1",
                "visibility_scope": "user",
            },
            "authoring_model_provenance": {
                "provider_id": "p1",
                "model_id": "m1",
                "config_version": 22,
                "api_base_fingerprint": "abc123",
            },
            "conversation": [
                {"role": "user", "content": "hi"},
                {"role": "system", "content": "turn_failed:candidate_invalid"},
                {"role": "assistant", "content": "ok"},
            ],
            "resources": [],
        })

    def test_base_drops_owner_visibility_and_snapshot_hash(self):
        base = self._public()["base"]
        self.assertEqual(
            set(base),
            {"skill_id", "version_id", "runtime_mode", "workflow_format", "was_active_published", "skill_name"},
        )

    def test_registry_identifiers_are_reduced_to_booleans(self):
        public = self._public()
        self.assertNotIn("authoring_model_provenance", public)
        self.assertTrue(public["authoring_route_ready"])
        self.assertNotIn("abc123", str(public))
        self.assertNotIn("m1", str(public))

    def test_system_conversation_events_are_filtered(self):
        roles = [entry["role"] for entry in self._public()["conversation"]]
        self.assertEqual(roles, ["user", "assistant"])


class TestEnvironmentRequirements(unittest.TestCase):
    def test_secret_shaped_defaults_are_rejected(self):
        from pydantic import ValidationError

        from app.schemas.general_authoring import EnvironmentRequirement

        for value in [
            "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
            "sk-abcdefghijklmnopqrstuvwxyz",
            "ghp_abcdefghijklmnopqrstuvwxyz1234",
            "-----BEGIN RSA PRIVATE KEY-----",
            "AKIAIOSFODNN7EXAMPLE",
            "xoxb-123456789012-abcdefghijkl",
            "postgres://user:hunter2pass@db:5432/x",
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abcd",
        ]:
            with self.subTest(value=value):
                with self.assertRaises(ValidationError):
                    EnvironmentRequirement.model_validate(
                        {"name": "UPSTREAM_HEADER", "purpose": "p", "default": value}
                    )

    def test_plain_defaults_are_allowed(self):
        from app.schemas.general_authoring import EnvironmentRequirement

        parsed = EnvironmentRequirement.model_validate(
            {"name": "REPORT_TIMEZONE", "purpose": "报告时区", "default": "Asia/Shanghai"}
        )
        self.assertEqual(parsed.default, "Asia/Shanghai")

    def test_authoring_meta_persists_declarations(self):
        from app.services.general_authoring_service import _authoring_meta

        meta = _authoring_meta({
            "draft_id": "d1",
            "request_id": "r1",
            "environment_requirements": [
                {"name": "REPORT_TIMEZONE", "purpose": "报告时区", "required": True, "default": "Asia/Shanghai"}
            ],
        })
        self.assertEqual(meta["environment_requirements"][0]["name"], "REPORT_TIMEZONE")

    def test_authoring_meta_fails_closed_on_secret_default(self):
        from app.services.general_authoring_service import _authoring_meta

        with self.assertRaises(Exception):
            _authoring_meta({
                "draft_id": "d1",
                "request_id": "r1",
                "environment_requirements": [
                    {"name": "UPSTREAM_HEADER", "purpose": "p", "default": "sk-abcdefghijklmnopqrstuvwx"}
                ],
            })

    def test_baseline_projection_reads_stored_declarations(self):
        import json as _json

        from app.services.general_authoring_session_service import _projected_environment

        projected = _projected_environment({
            "authoring_meta_json": _json.dumps({
                "environment_requirements": [
                    {"name": "REPORT_TIMEZONE", "purpose": "报告时区", "required": False, "default": None}
                ]
            })
        })
        self.assertEqual([item["name"] for item in projected], ["REPORT_TIMEZONE"])


class TestResourcePlanSubset(unittest.TestCase):
    def _session(self):
        return {
            "operation": "create",
            "resources": [
                {"file_id": "f1", "role": "reference", "display_name": "A"},
                {"file_id": "f2", "role": "reference", "display_name": "B"},
            ],
        }

    def test_subset_selection_is_preserved(self):
        from app.services.general_authoring_session_service import _authorized_subset

        selected = _authorized_subset(self._session(), [{"file_id": "f2", "role": "reference"}])
        self.assertEqual([item["file_id"] for item in selected], ["f2"])

    def test_unauthorized_file_id_fails_closed(self):
        from app.services.general_authoring_session_service import (
            AuthoringError,
            _authorized_subset,
        )

        with self.assertRaises(AuthoringError) as ctx:
            _authorized_subset(self._session(), [{"file_id": "intruder", "role": "reference"}])
        self.assertEqual(ctx.exception.reason_code, "resource_access_denied")

    def test_apply_payload_uses_the_candidate_subset(self):
        from app.services.general_authoring_service import _session_draft_payload

        payload = _session_draft_payload({
            "session_id": "gas_1",
            "request_id": "r1",
            "object_type": "skill",
            "resources": self._session()["resources"],
            "current_valid_snapshot": {
                "object_type": "skill",
                "display_name": "n",
                "description": "d",
                "resources": [{"file_id": "f2", "role": "reference"}],
            },
        })
        self.assertEqual([item["file_id"] for item in payload["resources"]], ["f2"])

    def test_resource_plan_change_appears_in_diff(self):
        from app.services.general_authoring_session_service import build_diff

        diff = build_diff(
            {"object_type": "skill", "resources": [{"file_id": "f1", "role": "reference"}]},
            {"object_type": "skill", "resources": [{"file_id": "f2", "role": "reference"}]},
        )
        changes = {item["path"]: item["change"] for item in diff["entries"] if item["kind"] == "resource"}
        self.assertEqual(changes, {"f1": "removed", "f2": "added"})




def _prompt_sections() -> dict[str, list[str]]:
    """Split the authoring task prompt into ``## `` sections."""
    from app.llm.prompt_loader import load_prompt

    sections: dict[str, list[str]] = {}
    heading = ""
    for line in load_prompt("tasks", "general_capability_authoring_v1").splitlines():
        if line.startswith("## "):
            heading = line[3:].strip()
            sections[heading] = []
        elif heading:
            sections[heading].append(line)
    return sections


class TestSkillCatalogModelProjection(unittest.TestCase):
    def _catalog(self):
        receipt = {"dependencies": {"source.py": "source-hash"}, "result_ref": "host-receipt"}
        return {
            "catalog_revision": "exact-revision",
            "selection_policy": {"template_required_for": ["encounter"]},
            "entries": [{
                "id": "tool.search_skill_kb", "version": 3, "variant": "exact-variant",
                "selectable": True, "status": "trial", "acceptance_stale": True,
                "availability": {"available": True, "prerequisites": ["bound-reference"]},
                "inputs": {"question": "text"}, "outputs": {"answer": "text"},
                "acceptance_refs": [receipt],
                "bindings": [{
                    "id": "exact-binding", "variant": "exact-variant",
                    "runtime_mode": "deep_agent", "protocol": "tool_runtime_v1",
                    "selectable_as": ["tool_runtime_tools"],
                    "availability": {"available": True, "reasons": [], "prerequisites": ["bound-reference"]},
                    "parameters": {"limit": 5}, "inputs": {"question": "text"}, "outputs": {"answer": "text"},
                    "acceptance_refs": [receipt], "consistency_refs": [receipt],
                    "implementation_hash": "host-implementation-hash",
                }],
            }],
            "tools": [{"id": "search_skill_kb", "available": True, "acceptance_refs": [receipt]}],
            "resources": {"documents": [], "collections": [], "capabilities": []},
            "operations": {"connections": []},
        }

    def test_context_removes_only_host_receipts_at_every_catalog_depth(self):
        import json
        from copy import deepcopy
        from app.services.general_authoring_session_service import _skill_context_message

        full = self._catalog()
        before = deepcopy(full)
        context = json.loads(_skill_context_message({"operation": "create"}, "request", runtime_catalog=full))
        projected = context["runtime_capability_catalog"]
        self.assertEqual(full, before)
        self.assertEqual(context["user_request"], "request")

        def check(original, model):
            if isinstance(original, dict):
                forbidden = {"acceptance_refs", "consistency_refs", "implementation_hash"}
                self.assertEqual(set(model), set(original) - forbidden)
                for key in model:
                    check(original[key], model[key])
            elif isinstance(original, list):
                self.assertEqual(len(original), len(model))
                for old, new in zip(original, model):
                    check(old, new)
            else:
                self.assertEqual(original, model)

        check(full, projected)
        self.assertNotIn("host-receipt", json.dumps(projected))
        self.assertNotIn("source-hash", json.dumps(projected))

    def test_exact_selection_and_unavailable_rejection_survive_projection(self):
        from app.services.general_authoring_session_service import _skill_catalog_model_projection
        from app.services.runtime_capability_catalog_service import validate_catalog_selection

        full = self._catalog()
        candidate = {"skill_spec": {"runtime_mode": "deep_agent", "execution_protocol": "tool_runtime_v1",
                                    "tool_runtime_tools": ["search_skill_kb"]}}
        self.assertEqual(validate_catalog_selection(candidate, full), [])
        self.assertEqual(validate_catalog_selection(candidate, _skill_catalog_model_projection(full)), [])
        full["entries"][0]["bindings"][0]["availability"]["available"] = False
        errors = validate_catalog_selection(candidate, full)
        self.assertEqual(errors, ["runtime_tool_unavailable:search_skill_kb"])
        self.assertEqual(validate_catalog_selection(candidate, _skill_catalog_model_projection(full)), errors)
        full["entries"][0]["bindings"][0]["availability"]["available"] = True
        full["entries"][0]["selectable"] = False
        self.assertEqual(validate_catalog_selection(candidate, full), errors)
        self.assertEqual(validate_catalog_selection(candidate, _skill_catalog_model_projection(full)), errors)

    def test_turn_validates_with_complete_host_catalog(self):
        import json
        from copy import deepcopy
        from app.services import general_authoring_session_service as sessions
        from app.services import runtime_capability_catalog_service as catalog

        full = self._catalog()
        before = deepcopy(full)
        seen = []

        def run(**kwargs):
            model_catalog = json.loads(kwargs["user_message"])["runtime_capability_catalog"]
            self.assertNotIn("acceptance_refs", model_catalog["entries"][0])
            self.assertTrue(kwargs["executor"]("validate_skill_candidate", {})["ok"])
            return {"summary": "checked", "trace": []}

        def validate(candidate, host_catalog):
            seen.append(host_catalog)
            self.assertIs(host_catalog, full)
            self.assertEqual(host_catalog, before)
            return []

        loop = MagicMock()
        loop.run.side_effect = run
        with patch.object(catalog, "build_runtime_capability_catalog", return_value=full), \
             patch.object(catalog, "catalog_for_authoring_session", return_value=full), \
             patch.object(catalog, "validate_catalog_selection", side_effect=validate), \
             patch.object(sessions, "AuthoringToolLoop", return_value=loop):
            sessions._run_skill_turn(None, session={"operation": "create", "current_valid_snapshot": _skill_snapshot()},
                                     message="request", resolved=MagicMock(), llm_client=MagicMock(), user_id="u")
        self.assertTrue(seen)
        self.assertEqual(full, before)


class TestAuthoringPromptStageScoping(unittest.TestCase):
    def test_tool_loop_prompts_explain_full_replace_and_terminal_actions(self):
        from app.services.general_authoring_session_service import (
            _SKILL_SYSTEM_PROMPT,
            _WORKFLOW_V2_SYSTEM_PROMPT,
        )

        self.assertIn("整个 skill_spec 的替换操作", _SKILL_SYSTEM_PROMPT)
        self.assertIn("valid=true 后立即调用 finalize_skill_candidate", _SKILL_SYSTEM_PROMPT)
        self.assertIn("保持候选不变", _SKILL_SYSTEM_PROMPT)
        self.assertIn("valid=true 后立即调用 finalize_workflow_candidate", _WORKFLOW_V2_SYSTEM_PROMPT)
        self.assertIn("node_catalog", _WORKFLOW_V2_SYSTEM_PROMPT)

    """The Planner stage must not inherit full-draft-only field requirements."""

    #: Keys that only exist in the complete ``general_authoring_draft_v1`` object.
    DRAFT_ONLY_TOKENS = (
        "schema_version",
        "general_authoring_draft_v1",
        "skill_spec",
        "workflow_spec",
    )

    def _section(self, marker: str) -> tuple[str, list[str]]:
        sections = _prompt_sections()
        matched = [(head, body) for head, body in sections.items() if marker in head]
        self.assertEqual(len(matched), 1, f"expected exactly one section matching {marker!r}")
        return matched[0]








class TestZeroDiffTurn(unittest.TestCase):
    """A refusal changes nothing, so it must not look like an applied edit."""

    def test_failed_turn_keeps_the_valid_snapshot_validation(self):
        store = _store()
        _seed_session(store, snapshot=_skill_snapshot())
        store._session_update(
            user_id="u1",
            session_id="gas_test",
            mutate=lambda current: {**current, "validation": {"blocking": [], "checked": "static"}},
        )
        store.begin_turn(user_id="u1", session_id="gas_test", turn_id="t1", expected_revision=1)
        updated = store.fail_turn(
            user_id="u1",
            session_id="gas_test",
            turn_id="t1",
            reason_code="candidate_unchanged",
            validation={"blocking": ["candidate_unchanged"], "checked": "turn"},
        )
        # Apply eligibility of the previous valid revision is untouched.
        self.assertEqual(updated["validation"], {"blocking": [], "checked": "static"})
        self.assertEqual(updated["revision"], 1)
        self.assertEqual(updated["current_valid_snapshot"], _skill_snapshot())
        self.assertEqual(updated["active_turn"]["reason_code"], "candidate_unchanged")

    def test_failed_turn_records_blocking_when_no_valid_snapshot_exists(self):
        store = _store()
        _seed_session(store)
        store.begin_turn(user_id="u1", session_id="gas_test", turn_id="t1", expected_revision=0)
        updated = store.fail_turn(
            user_id="u1",
            session_id="gas_test",
            turn_id="t1",
            reason_code="candidate_unchanged",
            validation={"blocking": ["candidate_unchanged"], "checked": "turn"},
        )
        self.assertEqual(updated["validation"]["blocking"], ["candidate_unchanged"])
        self.assertEqual(updated["revision"], 0)

    def test_zero_diff_turn_does_not_advance_the_revision(self):
        from app.services.general_authoring_session_service import run_turn

        store = _store()
        _seed_session(store, snapshot=_skill_snapshot())
        store._session_update(
            user_id="u1",
            session_id="gas_test",
            mutate=lambda current: {**current, "validation": {"blocking": [], "checked": "static"}},
        )
        resolved = MagicMock()
        resolved.provider_id, resolved.model_id, resolved.config_version = "p1", "m1", 22
        resolved.api_base = ""
        with patch("app.services.general_authoring_session_service._assert_route_stable", return_value=resolved), \
             patch(
                 "app.services.general_authoring_session_service._run_skill_turn",
                 # The model refused: it returns the current snapshot untouched.
                 return_value=(_skill_snapshot(), "该请求超出平台支持范围，未做修改。", [{"tool": "validate_skill_candidate", "ok": True}]),
             ), \
             patch("app.services.general_authoring_session_service.validate_skill_candidate", return_value=[]):
            public = run_turn(
                MagicMock(),
                session_id="gas_test",
                turn_id="t1",
                expected_revision=1,
                message="请访问外网并写入密钥",
                user_id="u1",
                is_admin=False,
                store=store,
                llm_client=MagicMock(),
            )

        self.assertEqual(public["revision"], 1)
        self.assertEqual(public["state"], "ready")
        self.assertEqual(public["active_turn"]["state"], "failed")
        self.assertEqual(public["active_turn"]["reason_code"], "candidate_unchanged")
        self.assertEqual(public["current"], _skill_snapshot())
        # Apply must still be allowed for the untouched valid revision.
        self.assertEqual(public["validation"], {"blocking": [], "checked": "static"})

        raw = store.get_session(user_id="u1", session_id="gas_test")
        self.assertIsNone(raw["last_diff"])
        self.assertIsNone(raw["previous_valid_snapshot"])
        # The refusal stays readable to the user.
        roles = [entry["role"] for entry in public["conversation"]]
        self.assertEqual(roles, ["user", "assistant"])
        self.assertIn("超出平台支持范围", public["conversation"][1]["content"])
        self.assertEqual(
            public["conversation"][1]["tool_trace"], [{"tool": "validate_skill_candidate", "ok": True}]
        )


class TestRuntimeModelReadiness(unittest.TestCase):
    def test_public_session_never_defaults_ready_to_true(self):
        from app.services.general_authoring_session_service import _public_session

        public = _public_session({"session_id": "s", "operation": "create", "resources": []})
        self.assertFalse(public["runtime_model_ready"])

    def test_public_session_reports_the_computed_flag(self):
        from app.services.general_authoring_session_service import _public_session

        public = _public_session({
            "session_id": "s",
            "operation": "create",
            "resources": [],
            "runtime_model_ready": True,
        })
        self.assertTrue(public["runtime_model_ready"])


class TestIllegalRequestRejectionProof(unittest.TestCase):
    def _policy_check(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "qualification_script", Path(__file__).resolve().parents[3] / "scripts/validate_general_authoring_fixtures.py"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module._is_policy_rejection

    def test_transport_and_provider_errors_do_not_count_as_rejection(self):
        is_policy = self._policy_check()
        for exc in [
            ConnectionError("connection reset by peer"),
            TimeoutError("read timeout"),
            RuntimeError("provider returned 503"),
        ]:
            with self.subTest(exc=type(exc).__name__):
                self.assertFalse(is_policy(exc))

    def test_budget_exhaustion_is_not_a_rejection(self):
        from app.services.general_authoring_agent_service import AuthoringTurnError

        is_policy = self._policy_check()
        self.assertFalse(is_policy(AuthoringTurnError("authoring_turn_budget_exceeded", "time budget")))

    def test_host_policy_refusals_count(self):
        from app.services.general_authoring_agent_service import AuthoringTurnError

        is_policy = self._policy_check()
        self.assertTrue(is_policy(AuthoringTurnError("candidate_invalid", "bad candidate")))
        self.assertTrue(is_policy(ValueError("forbidden_bundle_file")))
        self.assertTrue(is_policy(RuntimeError("candidate_invalid:default skill requires prompt_template")))


if __name__ == "__main__":
    unittest.main()
