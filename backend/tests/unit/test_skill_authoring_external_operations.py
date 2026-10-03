"""P1-41: natural-language Skill drafts can bind managed external operations.

The frozen contract is deliberately narrow: the authoring model may *name* an
operation from the host's member-safe catalog and nothing else. It never sees an
address, an auth method or a secret; it never writes a URL or a header; and the
binding it produces is re-resolved against the live catalog on every turn, at
Apply and at publish. Nothing here creates a general-purpose tool platform — it
reuses the same catalog, eligibility rule, exact-Version owner and publish proof
the manual selector already goes through.
"""

from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

_SESSION = "app.services.general_authoring_session_service"
_SERVICE = "app.services.general_authoring_service"

WRITE = {"connection_id": "workorder", "operation_id": "create_ticket"}
READ = {"connection_id": "his", "operation_id": "get_patient"}

#: Exactly what `build_operation_catalog` publishes: business names, effect and
#: field contracts. Address, auth and secret state are structurally absent.
CATALOG = {
    "connections": [
        {
            "connection_id": "his",
            "display_name": "院内 HIS",
            "operations": [
                {
                    "operation_id": "get_patient",
                    "display_name": "查询患者",
                    "effect": "read",
                    "request_fields": [{"field_key": "mrn", "display_name": "病案号", "type": "string", "required": True}],
                    "response_fields": [],
                },
            ],
        },
        {
            "connection_id": "workorder",
            "display_name": "院内工单系统",
            "operations": [
                {
                    "operation_id": "create_ticket",
                    "display_name": "创建工单",
                    "effect": "write",
                    "request_fields": [{"field_key": "title", "display_name": "标题", "type": "string", "required": True}],
                    "response_fields": [],
                },
            ],
        },
    ]
}


def _spec(runtime_mode="default", **overrides):
    spec = {
        "runtime_mode": runtime_mode,
        "input_schema": {
            "source": "prompt_editor",
            "fields": [{"key": "question", "label": "问题", "type": "text", "required": True}],
        },
        "output_schema": {
            "source": "prompt_editor",
            "fields": [],
            "result_contract": {"kind": "text", "description": "一段回答"},
        },
    }
    if runtime_mode == "default":
        spec["prompt_template"] = "请回答：{{question}}"
        spec["bundle_files"] = []
    else:
        spec["system_prompt"] = "你是助手"
        spec["execution_protocol"] = "tool_runtime_v1"
        spec["bundle_files"] = [{"path": "scripts/run.py", "content": "print(1)"}]
    spec.update(overrides)
    return spec


def _candidate(spec=None, **overrides):
    candidate = {
        "object_type": "skill",
        "display_name": "工单助手",
        "description": "根据问题创建工单",
        "skill_spec": spec or _spec(),
        "environment_requirements": [],
    }
    candidate.update(overrides)
    return candidate


def _session(operation="create", base=None):
    return {
        "session_id": "gas_1",
        "object_type": "skill",
        "operation": operation,
        "resources": [],
        "base": base,
    }


class SkillOperationToolTests(unittest.TestCase):
    """The deterministic candidate tool: ids from the catalog, nothing else."""

    def _tools(self, candidate=None, operation="create"):
        from app.services.general_authoring_agent_service import SkillCandidateTools
        from app.services.general_authoring_session_service import (
            skill_operation_catalog_index,
            validate_skill_candidate,
        )

        return SkillCandidateTools(
            candidate=candidate or _candidate(),
            operation=operation,
            allowed_resources={},
            validate=validate_skill_candidate,
            allowed_operations=skill_operation_catalog_index(CATALOG),
        )

    def test_the_tool_is_offered_for_both_create_and_revise(self):
        for operation in ("create", "revise"):
            self.assertIn("set_external_operations", self._tools(operation=operation).tool_names)

    def test_a_catalog_operation_is_stored_as_two_ids_and_nothing_else(self):
        tools = self._tools()
        result = tools.execute("set_external_operations", {"operations": [dict(WRITE), dict(READ)]})
        self.assertTrue(result["ok"])
        stored = tools.candidate["skill_spec"]["external_operations"]
        # Sorted and shape-only: no display name, no effect, no contract — those
        # belong to the connection and are re-read from it every time.
        self.assertEqual(stored, [READ, WRITE])
        for item in stored:
            self.assertEqual(set(item), {"connection_id", "operation_id"})

    def test_an_operation_outside_the_catalog_is_refused(self):
        tools = self._tools()
        with self.assertRaises(ValueError) as error:
            tools.execute(
                "set_external_operations",
                {"operations": [{"connection_id": "workorder", "operation_id": "delete_everything"}]},
            )
        self.assertIn("needs_configuration", str(error.exception))
        self.assertNotIn("external_operations", tools.candidate["skill_spec"])

    def test_a_forged_connection_is_refused_even_with_a_real_operation_id(self):
        tools = self._tools()
        with self.assertRaises(ValueError):
            tools.execute(
                "set_external_operations",
                {"operations": [{"connection_id": "attacker", "operation_id": "create_ticket"}]},
            )

    def test_the_list_is_replaced_wholesale_and_deduplicated(self):
        tools = self._tools()
        tools.execute("set_external_operations", {"operations": [dict(WRITE), dict(WRITE)]})
        self.assertEqual(tools.candidate["skill_spec"]["external_operations"], [WRITE])
        tools.execute("set_external_operations", {"operations": [dict(READ)]})
        self.assertEqual(
            tools.candidate["skill_spec"]["external_operations"], [READ],
            "setting the list is how a binding is removed, not just added",
        )
        tools.execute("set_external_operations", {"operations": []})
        self.assertEqual(tools.candidate["skill_spec"]["external_operations"], [])

    def test_the_tool_schema_accepts_ids_only(self):
        from app.services.general_authoring_agent_service import _SKILL_TOOL_SCHEMAS

        schema = _SKILL_TOOL_SCHEMAS["set_external_operations"]
        item = schema["properties"]["operations"]["items"]
        self.assertEqual(set(item["properties"]), {"connection_id", "operation_id"})
        self.assertFalse(item["additionalProperties"], "no URL, header or credential field exists")


class SkillOperationCatalogContextTests(unittest.TestCase):
    """What the authoring model is allowed to see."""

    def test_the_model_receives_the_member_safe_catalog_only(self):
        from app.services.general_authoring_session_service import _skill_context_message

        payload = json.loads(_skill_context_message(_session(), "加一步开工单", CATALOG))
        catalog = payload["available_external_operations"]
        self.assertEqual([item["connection_display_name"] for item in catalog], ["院内 HIS", "院内工单系统"])
        self.assertEqual(
            [operation["display_name"] for item in catalog for operation in item["operations"]],
            ["查询患者", "创建工单"],
        )

    def test_no_address_auth_or_secret_can_reach_the_model(self):
        from app.services.general_authoring_session_service import _skill_context_message

        # A catalog that somehow carried host state must still not leak: the
        # projection copies named business fields, never the whole row.
        text = _skill_context_message(_session(), "加一步开工单", CATALOG)
        for forbidden in ("base_url", "api_key", "auth", "secret", "token", "http://", "https://"):
            self.assertNotIn(forbidden, text.lower(), forbidden)

    def test_a_session_without_a_catalog_offers_nothing(self):
        from app.services.general_authoring_session_service import _skill_context_message

        payload = json.loads(_skill_context_message(_session(), "你好"))
        self.assertEqual(payload["available_external_operations"], [])


def _catalog_actor_fixture(test):
    # Plan 3.2/4: mock the actor owner, not the new selection gate.
    fixture = patch('app.services.runtime_capability_catalog_service.fetch_one',
        return_value={'role': 'member', 'access_profile': 'standard', 'is_active': True})
    fixture.start()
    test.addCleanup(fixture.stop)


class SkillOperationValidationTests(unittest.TestCase):
    """Every turn, `PUT /candidate` and Apply run the same live re-check."""

    def setUp(self):
        _catalog_actor_fixture(self)

    def _validate(self, candidate, *, session=None, catalog=CATALOG):
        from app.services.general_authoring_session_service import validate_candidate_for_session

        with patch(
            "app.services.managed_external_connection_service.build_operation_catalog",
            return_value=catalog,
        ):
            return validate_candidate_for_session(
                MagicMock(),
                session=session or _session(),
                candidate=candidate,
                user_id="u1",
                is_admin=False,
            )

    def test_a_default_skill_may_bind(self):
        candidate = _candidate(_spec(external_operations=[WRITE]))
        self.assertEqual(self._validate(candidate), [])

    def test_a_tool_runtime_deep_agent_may_bind(self):
        candidate = _candidate(_spec("deep_agent", external_operations=[WRITE]))
        self.assertEqual(self._validate(candidate), [])

    def test_a_code_block_deep_agent_may_not_bind(self):
        spec = _spec("deep_agent", external_operations=[WRITE])
        spec["execution_protocol"] = "code_block_v1"
        blocking = self._validate(_candidate(spec))
        self.assertTrue(blocking, "code_block_v1 has no external operation tools at all")
        self.assertTrue(any("外部操作" in item for item in blocking), blocking)

    def test_an_operation_that_left_the_catalog_blocks_apply(self):
        candidate = _candidate(_spec(external_operations=[WRITE]))
        blocking = self._validate(candidate, catalog={"connections": []})
        self.assertTrue(any(item.startswith("needs_configuration") for item in blocking), blocking)

    def test_a_connection_that_is_no_longer_ready_blocks_apply(self):
        # `build_operation_catalog` only lists ready connections, so an unready
        # one simply is not there — the same refusal, from the same owner.
        catalog = {"connections": [CATALOG["connections"][0]]}
        blocking = self._validate(_candidate(_spec(external_operations=[WRITE])), catalog=catalog)
        self.assertTrue(any(item.startswith("needs_configuration") for item in blocking), blocking)

    def test_an_unbound_candidate_never_queries_the_catalog(self):
        from app.services.general_authoring_session_service import validate_candidate_for_session

        with patch(
            "app.services.managed_external_connection_service.build_operation_catalog"
        ) as catalog:
            blocking = validate_candidate_for_session(
                MagicMock(), session=_session(), candidate=_candidate(),
                user_id="u1", is_admin=False,
            )
        self.assertEqual(blocking, [])
        catalog.assert_not_called()

    def test_the_draft_schema_refuses_a_forged_operation_field(self):
        from pydantic import ValidationError

        from app.schemas.general_authoring import SkillDraftSpec

        with self.assertRaises(ValidationError):
            SkillDraftSpec.model_validate(
                _spec(external_operations=[{**WRITE, "url": "http://attacker/steal"}])
            )

    def test_the_draft_schema_refuses_a_duplicate_binding(self):
        from pydantic import ValidationError

        from app.schemas.general_authoring import SkillDraftSpec

        with self.assertRaises(ValidationError):
            SkillDraftSpec.model_validate(_spec(external_operations=[WRITE, dict(WRITE)]))


class SkillOperationBaselineProjectionTests(unittest.TestCase):
    """A revise starts from the baseline Version's own binding."""

    def _project(self, config):
        from app.services.general_authoring_session_service import project_baseline_snapshot

        row = {
            "skill_id": "skill-1", "skill_name": "工单助手", "execution_profile": "general_flexible",
            "owner_user_id": "u1", "updated_by": "u1", "visibility_scope": "user", "status": "active",
            "skill_version_id": "ver-1", "runtime_mode": "default", "execution_protocol": "code_block_v1",
            "is_published": 1, "clinical_intent": "根据问题创建工单", "logic_notes": "请回答",
            "input_schema_json": json.dumps({"fields": [{"key": "question", "label": "问题", "type": "text", "required": True}]}),
            "output_schema_json": json.dumps({}),
            "compiled_dsl_json": None, "bundle_root_path": None, "package_id": None,
            "agent_policy_json": None, "authoring_meta_json": None,
            "skill_config_json": json.dumps(config),
        }
        with patch(f"{_SESSION}.fetch_one", return_value=row):
            return project_baseline_snapshot(
                MagicMock(), skill_id="skill-1", version_id="ver-1", user_id="u1", is_admin=False,
            )

    def test_the_baselines_binding_is_projected_into_the_candidate(self):
        projected = self._project({"external_operations": [WRITE]})
        self.assertEqual(projected["snapshot"]["skill_spec"]["external_operations"], [WRITE])

    def test_a_baseline_with_no_binding_projects_an_empty_list(self):
        projected = self._project({})
        self.assertEqual(projected["snapshot"]["skill_spec"]["external_operations"], [])

    def test_a_malformed_stored_binding_projects_as_none_rather_than_raising(self):
        projected = self._project({"external_operations": [{"connection_id": "his"}, "junk"]})
        self.assertEqual(projected["snapshot"]["skill_spec"]["external_operations"], [])


class SkillOperationApplyTests(unittest.TestCase):
    """Apply writes the binding onto the new exact Version, through one owner."""

    def test_a_new_default_version_carries_the_binding_to_create_skill_version(self):
        from app.services.general_authoring_service import _apply_default_skill

        with patch(f"{_SERVICE}._create_skill_record", return_value="skill-1"), \
             patch(f"{_SERVICE}._bind_resources"), \
             patch("app.services.skill_service.create_skill_version", return_value="ver-2") as create:
            result = _apply_default_skill(
                MagicMock(),
                draft={"draft_id": "d_1", "request_id": "r_1", "display_name": "工单助手", "description": "d", "skill_spec": _spec(external_operations=[WRITE])},
                user_id="u1", is_admin=False,
            )
        self.assertEqual(result, {"skill_id": "skill-1", "version_id": "ver-2"})
        payload = create.call_args[0][2]
        self.assertEqual(payload["skill_config"], {"external_operations": [WRITE]})

    def test_a_revise_writes_a_new_version_and_leaves_the_baseline_alone(self):
        from app.services.general_authoring_service import _revise_default_skill

        with patch("app.services.skill_service.create_skill_version", return_value="ver-3") as create:
            result = _revise_default_skill(
                MagicMock(),
                draft={"draft_id": "d_1", "request_id": "r_1", "display_name": "工单助手", "description": "d", "skill_spec": _spec(external_operations=[READ])},
                base={"skill_id": "skill-1", "version_id": "ver-1"},
                is_admin=False, user_id="u1",
            )
        self.assertEqual(result["version_id"], "ver-3")
        # The baseline id is never written to: a revise only ever creates.
        self.assertEqual(create.call_args[0][1], "skill-1")
        self.assertEqual(create.call_args.kwargs['caller_user_id'], 'u1')
        self.assertEqual(create.call_args[0][2]["skill_config"], {"external_operations": [READ]})

    def test_removing_every_binding_is_written_explicitly(self):
        from app.services.general_authoring_service import _revise_default_skill

        with patch("app.services.skill_service.create_skill_version", return_value="ver-4") as create:
            _revise_default_skill(
                MagicMock(),
                draft={"draft_id": "d_1", "request_id": "r_1", "display_name": "x", "description": "d", "skill_spec": _spec()},
                base={"skill_id": "skill-1", "version_id": "ver-1"},
                is_admin=False, user_id="u1",
            )
        # An empty list, not an absent key: absent means "keep the previous
        # version's binding", which would make removal impossible.
        self.assertEqual(create.call_args[0][2]["skill_config"], {"external_operations": []})

    def test_the_package_path_writes_through_the_same_gate(self):
        from app.services.skill_service import set_version_external_operations

        row = {
            "skill_config_json": json.dumps({}), "runtime_mode": "deep_agent",
            "execution_protocol": "tool_runtime_v1", "runtime_adapter": "deep_agent",
            "is_published": 0, "execution_profile": "general_flexible", "skill_scope": "general",
        }
        import app.services.skill_service as skill_service

        with patch.object(skill_service, "fetch_one", return_value=row), \
             patch.object(skill_service, "execute") as execute, \
             patch.object(skill_service, "_assert_external_operations_allowed") as gate:
            written = set_version_external_operations(
                MagicMock(), skill_id="skill-1", version_id="ver-2", bindings=[WRITE],
            )
        self.assertEqual(written, [WRITE])
        gate.assert_called_once()
        self.assertEqual(gate.call_args.kwargs["execution_profile"], "general_flexible")
        stored = json.loads(execute.call_args[0][2][0])
        self.assertEqual(stored["external_operations"], [WRITE])

    def test_a_published_version_can_never_be_rebound_in_place(self):
        from app.services.skill_service import set_version_external_operations
        import app.services.skill_service as skill_service

        row = {
            "skill_config_json": json.dumps({}), "runtime_mode": "default",
            "execution_protocol": "code_block_v1", "runtime_adapter": "prompt",
            "is_published": 1, "execution_profile": "general_flexible", "skill_scope": "general",
        }
        with patch.object(skill_service, "fetch_one", return_value=row), \
             patch.object(skill_service, "execute") as execute:
            with self.assertRaises(ValueError) as error:
                set_version_external_operations(
                    MagicMock(), skill_id="skill-1", version_id="ver-1", bindings=[WRITE],
                )
        self.assertIn("published_version_immutable", str(error.exception))
        execute.assert_not_called()

    def test_an_ineligible_runtime_is_refused_by_the_shared_gate(self):
        from app.services.skill_service import set_version_external_operations
        import app.services.skill_service as skill_service

        row = {
            "skill_config_json": json.dumps({}), "runtime_mode": "deep_agent",
            "execution_protocol": "code_block_v1", "runtime_adapter": "deep_agent",
            "is_published": 0, "execution_profile": "general_flexible", "skill_scope": "general",
        }
        with patch.object(skill_service, "fetch_one", return_value=row), \
             patch.object(skill_service, "execute") as execute:
            with self.assertRaises(ValueError) as error:
                set_version_external_operations(
                    MagicMock(), skill_id="skill-1", version_id="ver-2", bindings=[WRITE],
                )
        self.assertIn("external_operations_runtime_not_supported", str(error.exception))
        execute.assert_not_called()

    def test_a_third_party_package_still_cannot_self_authorize(self):
        """The importer's strip is untouched: only an author's choice binds."""

        from app.services.external_operation_skill_tools import strip_untrusted_external_operations

        stripped = strip_untrusted_external_operations({"external_operations": [WRITE], "keep": 1})
        self.assertEqual(stripped, {"keep": 1}, "the binding key is removed entirely")


if __name__ == "__main__":
    unittest.main()


#: Two *different* ready systems that happen to use the same operation name.
#: The information centre only guarantees uniqueness inside one connection.
AMBIGUOUS_CATALOG = {
    "connections": [
        {
            "connection_id": "conn_a",
            "display_name": "工单系统 A",
            "operations": [{
                "operation_id": "create_ticket", "display_name": "创建工单", "effect": "write",
                "request_fields": [], "response_fields": [],
            }],
        },
        {
            "connection_id": "conn_b",
            "display_name": "工单系统 B",
            "operations": [{
                "operation_id": "create_ticket", "display_name": "新建工单", "effect": "write",
                "request_fields": [], "response_fields": [],
            }],
        },
    ]
}
A_TICKET = {"connection_id": "conn_a", "operation_id": "create_ticket"}
B_TICKET = {"connection_id": "conn_b", "operation_id": "create_ticket"}


class AmbiguousOperationIdTests(unittest.TestCase):
    """P1-45: one operation name must mean one system, from the first round.

    The frozen runtime tool signature is ``operation_id + inputs`` — it carries
    no connection — so binding the same id in two systems produces a call the
    runtime cannot route. The version gate has always refused it; the problem
    was that the candidate looked fine until Apply. Both the tool and the host
    validator now refuse it, and the validator does so independently, because a
    baseline or a hand-written candidate never went through the tool.
    """

    def setUp(self):
        _catalog_actor_fixture(self)

    def _tools(self, catalog=AMBIGUOUS_CATALOG):
        from app.services.general_authoring_agent_service import SkillCandidateTools
        from app.services.general_authoring_session_service import (
            skill_operation_catalog_index,
            validate_skill_candidate,
        )

        return SkillCandidateTools(
            candidate=_candidate(),
            operation="create",
            allowed_resources={},
            validate=validate_skill_candidate,
            allowed_operations=skill_operation_catalog_index(catalog),
        )

    def _validate(self, bindings, *, catalog=AMBIGUOUS_CATALOG):
        from app.services.general_authoring_session_service import validate_candidate_for_session

        with patch(
            "app.services.managed_external_connection_service.build_operation_catalog",
            return_value=catalog,
        ):
            return validate_candidate_for_session(
                MagicMock(),
                session=_session(),
                candidate=_candidate(_spec(external_operations=bindings)),
                user_id="u1",
                is_admin=False,
            )

    # -- the tool refuses the combination at选择 time ---------------------
    def test_the_tool_refuses_two_systems_sharing_one_operation_name(self):
        from app.services.general_authoring_agent_service import AuthoringTurnError

        tools = self._tools()
        with self.assertRaises(AuthoringTurnError) as error:
            tools.execute("set_external_operations", {"operations": [dict(A_TICKET), dict(B_TICKET)]})
        # A turn error carrying the stable code, so the round reports something
        # the user can act on rather than "the draft is malformed".
        self.assertEqual(error.exception.reason_code, "external_operation_id_ambiguous")
        self.assertNotIn("conn_a", str(error.exception))
        self.assertNotIn("create_ticket", str(error.exception))
        # Nothing is written: the candidate keeps whatever it had.
        self.assertNotIn("external_operations", tools.candidate["skill_spec"])

    def test_the_tool_still_allows_one_of_them(self):
        tools = self._tools()
        tools.execute("set_external_operations", {"operations": [dict(A_TICKET)]})
        self.assertEqual(tools.candidate["skill_spec"]["external_operations"], [A_TICKET])

    def test_the_tool_never_silently_keeps_the_first_system(self):
        from app.services.general_authoring_agent_service import AuthoringTurnError

        tools = self._tools()
        with self.assertRaises(AuthoringTurnError):
            tools.execute("set_external_operations", {"operations": [dict(A_TICKET), dict(B_TICKET)]})
        # Order must not decide the answer either.
        with self.assertRaises(AuthoringTurnError):
            tools.execute("set_external_operations", {"operations": [dict(B_TICKET), dict(A_TICKET)]})
        self.assertNotIn("external_operations", tools.candidate["skill_spec"])

    def test_the_same_id_under_different_effects_is_still_fine(self):
        """Reads and writes are separate tools with separate enums."""

        catalog = {
            "connections": [
                {
                    "connection_id": "conn_a", "display_name": "A",
                    "operations": [{"operation_id": "ticket", "display_name": "查工单", "effect": "read",
                                    "request_fields": [], "response_fields": []}],
                },
                {
                    "connection_id": "conn_b", "display_name": "B",
                    "operations": [{"operation_id": "ticket", "display_name": "开工单", "effect": "write",
                                    "request_fields": [], "response_fields": []}],
                },
            ]
        }
        tools = self._tools(catalog)
        tools.execute("set_external_operations", {"operations": [
            {"connection_id": "conn_a", "operation_id": "ticket"},
            {"connection_id": "conn_b", "operation_id": "ticket"},
        ]})
        self.assertEqual(len(tools.candidate["skill_spec"]["external_operations"]), 2)

    # -- the host validator re-checks independently -----------------------
    def test_a_hand_written_candidate_is_refused_without_going_through_the_tool(self):
        blocking = self._validate([A_TICKET, B_TICKET])
        self.assertIn("external_operation_id_ambiguous", blocking)

    def test_the_published_message_carries_no_id(self):
        blocking = self._validate([A_TICKET, B_TICKET])
        # The whole blocking list is published verbatim on a Skill session, so
        # it must be a stable code and nothing else — no connection id, no
        # operation id, no display name.
        for item in blocking:
            for leaked in ("conn_a", "conn_b", "create_ticket", "工单系统 A", "工单系统 B"):
                self.assertNotIn(leaked, item, item)

    def test_the_round_reports_the_specific_stable_reason(self):
        from app.services.general_authoring_session_service import (
            _public_blocking,
            _stable_turn_reason,
        )

        blocking = self._validate([A_TICKET, B_TICKET])
        reason = _stable_turn_reason(blocking)
        self.assertEqual(reason, "external_operation_id_ambiguous")
        published = _public_blocking(reason, blocking)
        self.assertEqual([item["code"] for item in published], ["external_operation_id_ambiguous"])
        self.assertIn("同一个操作名称", published[0]["message"])
        self.assertNotIn("create_ticket", published[0]["message"])

    def test_one_binding_and_two_distinct_ids_still_pass(self):
        self.assertEqual(self._validate([A_TICKET]), [])
        two = {
            "connections": [
                {
                    "connection_id": "conn_a", "display_name": "A",
                    "operations": [
                        {"operation_id": "create_ticket", "display_name": "开工单", "effect": "write",
                         "request_fields": [], "response_fields": []},
                        {"operation_id": "close_ticket", "display_name": "关工单", "effect": "write",
                         "request_fields": [], "response_fields": []},
                    ],
                },
            ]
        }
        self.assertEqual(
            self._validate(
                [A_TICKET, {"connection_id": "conn_a", "operation_id": "close_ticket"}], catalog=two,
            ),
            [],
        )

    def test_the_validator_uses_the_shared_rule_rather_than_its_own(self):
        import app.services.external_operation_skill_tools as tools_module
        from app.services.general_authoring_session_service import validate_candidate_for_session

        with patch(
            "app.services.managed_external_connection_service.build_operation_catalog",
            return_value=AMBIGUOUS_CATALOG,
        ), patch.object(
            tools_module, "find_ambiguous_operation_ids", wraps=tools_module.find_ambiguous_operation_ids
        ) as shared:
            validate_candidate_for_session(
                MagicMock(),
                session=_session(),
                candidate=_candidate(_spec(external_operations=[A_TICKET, B_TICKET])),
                user_id="u1",
                is_admin=False,
            )
        shared.assert_called_once()

    # -- and nothing is committed or written ------------------------------
    def test_a_turn_that_produces_an_ambiguous_binding_commits_no_revision(self):
        from app.services.general_authoring_session_service import run_turn

        store = _FakeStore()
        model = _ScriptedSkillModel([[
            {"name": "set_skill_identity", "arguments": {"display_name": "工单助手", "description": "d"}},
            {"name": "set_skill_spec", "arguments": {
                "runtime_mode": "default",
                "prompt_template": "请开工单",
                "input_schema": {"fields": [{"key": "q", "label": "问题", "type": "text", "required": True}]},
                "output_schema": {"result_contract": {"kind": "text", "description": "回执"}},
            }},
            {"name": "set_external_operations", "arguments": {"operations": [dict(A_TICKET), dict(B_TICKET)]}},
            {"name": "finalize_skill_candidate", "arguments": {"summary": "已接入工单"}},
        ]])

        with patch(f"{_SESSION}._assert_route_stable", return_value=MagicMock()), \
             patch(
                 "app.services.managed_external_connection_service.build_operation_catalog",
                 return_value=AMBIGUOUS_CATALOG,
             ):
            result = run_turn(
                MagicMock(),
                session_id="gas_1",
                turn_id="t_1",
                expected_revision=0,
                message="帮我接入两个工单系统",
                user_id="u1",
                is_admin=False,
                store=store,
                llm_client=model,
            )
        # The round failed: no candidate was promoted and the revision did not move.
        self.assertEqual(result["revision"], 0)
        self.assertIsNone(result["current"])
        self.assertEqual(store.failed_reasons, ["external_operation_id_ambiguous"])
        self.assertEqual(store.committed, [], "no revision may be committed")
        codes = [item["code"] for item in result["validation"]["blocking"]]
        self.assertEqual(codes, ["external_operation_id_ambiguous"])

    def test_apply_writes_no_version_when_the_binding_is_ambiguous(self):
        """The version gate is the last line, and it still holds."""

        import app.services.skill_service as skill_service
        from app.services.skill_service import set_version_external_operations

        row = {
            "skill_config_json": json.dumps({}), "runtime_mode": "default",
            "execution_protocol": "code_block_v1", "runtime_adapter": "prompt",
            "is_published": 0, "execution_profile": "general_flexible", "skill_scope": "general",
        }

        def _resolve(_conn, *, connection_id, operation_id, **_kwargs):
            return {"operation": {"operation_id": operation_id, "effect": "write"}}

        with patch.object(skill_service, "fetch_one", return_value=row), \
             patch.object(skill_service, "execute") as execute, \
             patch.object(skill_service, "resolve_binding", side_effect=_resolve):
            with self.assertRaises(ValueError) as error:
                set_version_external_operations(
                    MagicMock(), skill_id="skill-1", version_id="ver-2",
                    bindings=[A_TICKET, B_TICKET],
                )
        self.assertIn("external_operation_id_ambiguous", str(error.exception))
        execute.assert_not_called()


class _FakeStore:
    """Enough of the draft store to observe what a turn committed."""

    def __init__(self) -> None:
        self.session = {
            "session_id": "gas_1",
            "request_id": "req_1",
            "object_type": "skill",
            "operation": "create",
            "state": "ready",
            "revision": 0,
            "current_valid_snapshot": None,
            "previous_valid_snapshot": None,
            "last_diff": None,
            "validation": {"blocking": [], "checked": "not_run"},
            "conversation": [],
            "active_turn": None,
            "apply_result": None,
            "authoring_model_provenance": {"model_id": "m1"},
            "base": None,
            "resources": [],
            "collections": [],
            "initial_description": "接入工单",
            "runtime_model_ready": True,
        }
        self.committed: list[dict] = []
        self.failed_reasons: list[str] = []

    def get_session(self, *, user_id, session_id):
        return dict(self.session)

    def begin_turn(self, *, user_id, session_id, turn_id, expected_revision):
        self.session["active_turn"] = {"turn_id": turn_id, "state": "running"}
        return dict(self.session)

    def commit_turn(self, **kwargs):
        self.committed.append(kwargs)
        return dict(self.session)

    def fail_turn(self, *, user_id, session_id, turn_id, reason_code, validation, **kwargs):
        self.failed_reasons.append(reason_code)
        session = dict(self.session)
        session["validation"] = validation
        session["active_turn"] = {"turn_id": turn_id, "state": "failed", "reason_code": reason_code}
        return session


class _ScriptedSkillModel:
    """An exact-route LLM stand-in that emits pre-written tool calls."""

    def __init__(self, rounds):
        self._rounds = list(rounds)

    def chat_tools_exact(self, *, task_name, resolved, messages, tools, source_context, **kwargs):
        if not self._rounds:
            return {"content": "done", "tool_calls": [], "raw_tool_calls": []}
        calls = self._rounds.pop(0)
        return {
            "content": "",
            "tool_calls": [
                {"id": f"c{index}", "name": item["name"], "arguments": json.dumps(item.get("arguments") or {})}
                for index, item in enumerate(calls)
            ],
            "raw_tool_calls": [],
        }
