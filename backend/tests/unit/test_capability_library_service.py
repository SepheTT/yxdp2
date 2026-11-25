from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services.capability_library_service import (
    _card_description,
    _latest_unpublished_version_map,
    derive_editor_contract,
    list_capability_library,
)


def agent_profile() -> dict:
    return {
        "schema_version": "agent_product_profile_v1",
        "agent_enabled": True,
        "display_name": "处方点评智能体",
        "short_description": "按院内规则完成处方点评。",
        "use_cases": ["处方复核"],
        "product_category": "medication_review",
        "tags": ["药学"],
    }


def skill(
    skill_id: str,
    *,
    scope: str,
    owner: str = "other",
    profile=None,
    status: str = "published",
    skill_kind: str | None = None,
) -> dict:
    return {
        "skill_id": skill_id,
        "skill_name": f"能力 {skill_id}",
        "skill_category": "general",
        "status": status,
        "archived_at": None,
        "replaced_by_skill_id": None,
        "visibility_scope": scope,
        "owner_user_id": owner,
        "updated_by": owner,
        "updated_at": "2026-07-20T00:00:00Z",
        "execution_profile": "general_flexible",
        "skill_kind": skill_kind,
        "agent_product_profile_json": profile,
        "published_version_count": 1,
    }


def runtime(skill_id: str, *, relationship: str, installed: bool = False) -> dict:
    return {
        "can_run": True,
        "reason": None,
        "relationship": relationship,
        "is_installed": installed,
        "active_install_id": f"install-{skill_id}" if installed else None,
        "active_installed_at": "2026-07-20T01:00:00Z" if installed else None,
        "version_id": f"version-{skill_id}",
        "version": {
            "skill_id": skill_id,
            "skill_version_id": f"version-{skill_id}",
            "is_published": 1,
            "clinical_intent": f"{skill_id} 的已发布用途",
            "runtime_mode": "default",
            "runtime_status": "ready",
            "bundle_status": "ready",
            "entry_shell_policy": "chat",
            "launch_contract_json": '{"mode":"chat","result_surface":"chat_session","runner_scope":"general"}',
            "output_object_types_json": '["text"]',
        },
    }


def draft_version(skill_id: str, *, runtime_mode: str = "default", fmt: str | None = None) -> dict:
    return {
        "skill_id": skill_id,
        "skill_version_id": f"draft-{skill_id}",
        "is_published": 0,
        "runtime_mode": runtime_mode,
        "runtime_adapter": None,
        "compiled_dsl_json": f'{{"format":"{fmt}","nodes":[],"edges":[]}}' if fmt else "{}",
        "clinical_intent": f"{skill_id} 的草稿用途",
        "created_at": "2026-07-21T00:00:00Z",
    }


class CapabilityLibraryServiceTests(unittest.TestCase):
    def setUp(self):
        numbers = patch("app.services.published_version_display.published_version_numbers", return_value={})
        self.version_numbers = numbers.start()
        self.addCleanup(numbers.stop)

    def test_editor_contract_role_and_specialized_editor_matrix(self):
        from app.schemas.capability_library import CapabilityAuthoring

        cases = [
            # A general version the form did not build (e.g. imported) is edited in the form, runtime kept.
            ('admin', 'skill', {}, {}, 'form', '/skill-studio/create?skill_id=a%2Fb&version_id=v%2F1'),
            ('member', 'skill', {}, {}, 'form', '/skill-studio/create?skill_id=a%2Fb&version_id=v%2F1'),
            ('admin', 'skill', {}, {'runtime_mode': 'deep_agent'}, 'form', '/skill-studio/create?skill_id=a%2Fb&version_id=v%2F1'),
            ('admin', 'skill', {}, {'authoring_meta_json': '{"schema_version":"general_authoring_apply_v1","form_source":{"form_draft_id":"f"}}'}, 'form', '/skill-studio/create?skill_id=a%2Fb&version_id=v%2F1'),
            ('member', 'skill', {}, {'authoring_meta_json': '{"schema_version":"general_authoring_apply_v1","form_source":{"form_draft_id":"f"}}'}, 'form', '/skill-studio/create?skill_id=a%2Fb&version_id=v%2F1'),
            ('admin', 'skill', {'skill_scope': 'case', 'execution_profile': 'medical_strict'}, {'runtime_adapter': 'clinical_case'}, 'none', None),
            ('member', 'skill', {'skill_scope': 'case', 'execution_profile': 'medical_strict'}, {'runtime_adapter': 'clinical_case'}, 'none', None),
            ('admin', 'workflow', {}, {'compiled_dsl_json': '{"format":"general_workflow_v2","nodes":[]}'}, 'workflow_v2', '/skill-studio/flow/a%2Fb?format=general_workflow_v2&version_id=v%2F1'),
            ('member', 'workflow', {}, {'compiled_dsl_json': '{"format":"general_workflow_v2","nodes":[]}'}, 'workflow_v2', '/skill-studio/flow/a%2Fb?format=general_workflow_v2&version_id=v%2F1'),
            ('admin', 'workflow', {}, {'compiled_dsl_json': '{"format":"general_workflow_v1"}'}, 'none', None),
        ]
        for role, kind, skill_fields, version_fields, expected_kind, expected_url in cases:
            with self.subTest(role=role, kind=expected_kind):
                result = derive_editor_contract(
                    {**skill('a/b', scope='user'), **skill_fields}, ability_kind=kind,
                    editable_version={**draft_version('a/b'), 'skill_version_id': 'v/1', **version_fields},
                    role=role, can_manage=True,
                )
                self.assertEqual(result['editor_kind'], expected_kind)
                self.assertEqual(result['editor_url'], expected_url)
                CapabilityAuthoring.model_validate(result)

    def test_prompt_editor_preserves_management_and_version_gates(self):
        for role in ('admin', 'member', 'viewer'):
            with self.subTest(role=role):
                result = derive_editor_contract(skill('s', scope='shared'), ability_kind='skill',
                    editable_version=draft_version('s'), role=role, can_manage=False)
                self.assertIsNone(result['editor_url'])
                self.assertEqual(result['blocked_reason'], 'not_owner')
        result = derive_editor_contract(skill('s', scope='user'), ability_kind='skill',
            editable_version=None, role='admin', can_manage=True)
        self.assertEqual(result['blocked_reason'], 'no_editable_draft')

    def test_unpublished_selector_requires_a_version_newer_than_current_publish(self):
        selected = {
            "skill_id": "skill-new-draft",
            "skill_version_id": "draft-after-publish",
            "created_at": "2026-08-12T10:00:00Z",
        }
        with patch(
            "app.services.capability_library_service.fetch_all",
            return_value=[selected],
        ) as fetch:
            result = _latest_unpublished_version_map(object(), ["skill-new-draft", "skill-old-version"])

        self.assertEqual(result, {"skill-new-draft": selected})
        sql = fetch.call_args.args[1]
        self.assertIn("MAX(published.created_at)", sql)
        self.assertIn("candidate.created_at > current_publish.published_created_at", sql)
        self.assertEqual(fetch.call_args.args[2], (["skill-new-draft", "skill-old-version"],))

    def call(self, *, subject=None, candidates=None, runtimes=None, listings=None, editables=None, version_numbers=None, **kwargs):
        subject = subject or {"user_id": "member-1", "role": "member"}
        candidates = candidates or []
        runtimes = runtimes or {}
        listings = listings or []
        with (
            patch("app.services.published_version_display.published_version_numbers", return_value=version_numbers or {}),
            patch("app.services.capability_library_service._candidate_rows", return_value=candidates),
            patch("app.services.capability_library_service._latest_unpublished_version_map", return_value=editables or {}),
            patch("app.services.capability_library_service.batch_resolve_runtime_policies", return_value=runtimes) as batch,
            patch("app.services.capability_library_service.fetch_all", return_value=listings) as fetch,
            patch("app.services.capability_library_service.get_settings", return_value=SimpleNamespace(feature_agent_catalog_v1=True)),
        ):
            result = list_capability_library(object(), subject=subject, **kwargs)
        return result, batch, fetch

    def test_owner_workflow_draft_is_visible_once_but_not_launchable(self):
        row = skill(
            "workflow-draft",
            scope="user",
            owner="member-1",
            status="draft",
            skill_kind="workflow",
        )
        editable = draft_version("workflow-draft", runtime_mode="workflow", fmt="general_workflow_v2")
        result, _, _ = self.call(
            candidates=[row],
            runtimes={"workflow-draft": {"can_run": False, "reason": "not_published", "version": None}},
            editables={"workflow-draft": editable},
        )

        self.assertEqual(result["total"], 1)
        item = result["items"][0]
        self.assertEqual(item["ability_kind"], "workflow")
        self.assertEqual(item["lifecycle"]["status"], "draft")
        self.assertEqual(item["lifecycle"]["editable_version_id"], "draft-workflow-draft")
        self.assertIsNone(item["lifecycle"]["runnable_version_id"])
        self.assertFalse(item["availability"]["can_launch"])
        self.assertEqual(item["availability"]["reason"], "draft_not_published")
        self.assertEqual(item["authoring"]["editor_kind"], "workflow_v2")
        self.assertIn("version_id=draft-workflow-draft", item["authoring"]["editor_url"])

    def test_published_with_new_draft_runs_published_and_edits_draft(self):
        row = skill("dual", scope="user", owner="member-1")
        editable = draft_version("dual")
        result, _, _ = self.call(
            candidates=[row],
            runtimes={"dual": runtime("dual", relationship="owner")},
            editables={"dual": editable},
        )

        item = result["items"][0]
        self.assertEqual(item["lifecycle"]["status"], "published")
        self.assertTrue(item["lifecycle"]["has_unpublished_changes"])
        self.assertEqual(item["lifecycle"]["editable_version_id"], "draft-dual")
        self.assertEqual(item["lifecycle"]["runnable_version_id"], "version-dual")
        self.assertEqual(item["resolved_version_id"], "version-dual")
        self.assertIn("version_id=draft-dual", item["authoring"]["editor_url"])
        self.assertEqual(item["updated_at"], "2026-07-21T00:00:00Z")

    def test_unrecoverable_card_offers_a_real_published_form_or_a_new_capability(self):
        row = skill("recover", scope="user", owner="member-1")
        editable = draft_version("recover")
        editable["authoring_meta"] = {"schema_version": "general_authoring_apply_v1",
                                     "form_source": {"form_draft_id": "missing"}}
        policy = runtime("recover", relationship="owner")
        policy["version"]["authoring_meta"] = {"schema_version": "general_authoring_apply_v1",
                                              "form_source": {"form_draft_id": "published"}}
        for draft_ok, published_ok, action, suffix in (
            (True, False, None, "version_id=draft-recover"),
            (False, True, "published", "version_id=version-recover"),
            (False, False, "new", "/skill-studio/create"),
        ):
            with self.subTest(action=action), patch(
                "app.services.authoring_form_service.can_restore_saved_form_version",
                side_effect=[draft_ok, published_ok],
            ) as can_restore:
                result, _, _ = self.call(candidates=[row], runtimes={"recover": policy},
                                         editables={"recover": editable})
                self.assertEqual(can_restore.call_count, 1 if draft_ok else 2)
            contract = result["items"][0]["authoring"]
            self.assertEqual(contract.get("recovery_action"), action)
            self.assertTrue(contract["editor_url"].endswith(suffix), contract)

    def test_published_without_post_publish_draft_revises_published_version_in_form(self):
        # Like a form-built version, a published general version without a later
        # draft is revised from that exact version; the form keeps its runtime.
        row = skill("published-only", scope="user", owner="member-1")
        result, _, _ = self.call(
            candidates=[row],
            runtimes={"published-only": runtime("published-only", relationship="owner")},
            editables={},
        )

        item = result["items"][0]
        self.assertFalse(item["lifecycle"]["has_unpublished_changes"])
        self.assertIsNone(item["lifecycle"]["editable_version_id"])
        self.assertEqual(item["authoring"]["editor_kind"], "form")
        self.assertEqual(item["authoring"]["editor_url"], "/skill-studio/create?skill_id=published-only&version_id=version-published-only")
        self.assertEqual(item["updated_at"], row["updated_at"])

    def test_published_workflow_without_draft_opens_exact_published_version(self):
        row = skill("wf-published", scope="user", owner="member-1", skill_kind="workflow")
        policy = runtime("wf-published", relationship="owner")
        policy["version"].update(runtime_mode="workflow", compiled_dsl_json='{"format":"general_workflow_v2","nodes":[],"edges":[]}')
        result, _, _ = self.call(candidates=[row], runtimes={row["skill_id"]: policy})
        item = result["items"][0]
        self.assertFalse(item["lifecycle"]["has_unpublished_changes"])
        self.assertIsNone(item["lifecycle"]["editable_version_id"])
        self.assertEqual(item["authoring"]["editor_url"], "/skill-studio/flow/wf-published?format=general_workflow_v2&version_id=version-wf-published")

    def test_admin_other_owner_ordinary_cards_keep_main_boundary(self):
        for form_source in (False, True):
            for published_only in (False, True):
                with self.subTest(form_source=form_source, published_only=published_only):
                    row = skill('admin-other', scope='shared')
                    policy = runtime(row['skill_id'], relationship='shared')
                    draft = draft_version(row['skill_id'])
                    if form_source:
                        meta = {'schema_version': 'general_authoring_apply_v1',
                                'form_source': {'form_draft_id': 'f', 'source_revision': 0}}
                        draft['authoring_meta'] = meta
                        policy['version']['authoring_meta'] = meta
                    result, _, _ = self.call(subject={'role': 'admin', 'user_id': 'admin-1'},
                        candidates=[row], runtimes={row['skill_id']: policy},
                        editables={} if published_only else {row['skill_id']: draft})
                    contract = result['items'][0]['authoring']
                    # main has can_manage=True but hides other authors' ordinary
                    # draft versions, so no card editor is added in this closure.
                    self.assertEqual(contract['blocked_reason'], 'no_editable_draft')
                    self.assertIsNone(contract['editor_url'])

    def test_workflow_admin_gets_visible_other_owner_draft(self):
        row = skill("wf-admin", scope="system", skill_kind="workflow")
        draft = draft_version("wf-admin", runtime_mode="workflow", fmt="general_workflow_v2")
        draft["compiled_dsl_json"] = '{"format":"general_workflow_v2","nodes":[],"edges":[]}'
        with (
            patch("app.services.capability_library_service._candidate_rows", return_value=[row]),
            patch("app.services.capability_library_service._latest_unpublished_version_map", return_value={row["skill_id"]: draft}) as drafts,
            patch("app.services.capability_library_service.batch_resolve_runtime_policies", return_value={}),
            patch("app.services.capability_library_service.fetch_all", return_value=[]),
            patch("app.services.capability_library_service.get_settings", return_value=SimpleNamespace(feature_agent_catalog_v1=True)),
        ):
            result = list_capability_library(object(), subject={"role": "admin", "user_id": "admin-1"})
        self.assertEqual(drafts.call_args.args[1], [row["skill_id"]])
        self.assertIn("version_id=draft-wf-admin", result["items"][0]["authoring"]["editor_url"])

    def test_fixed_workflow_and_non_owner_have_view_entry_with_reason(self):
        for fixed, can_manage, reason in [(True, True, "fixed_workflow_read_only"), (False, False, "not_owner")]:
            with self.subTest(fixed=fixed, can_manage=can_manage):
                version = {"skill_version_id": "published", "compiled_dsl": {"format": "general_workflow_v2", "nodes": [
                    {"type": "start_input", "config": {"fields": [{"type": "list<encounter>" if fixed else "text"}]}}
                ]}}
                contract = derive_editor_contract(skill("wf", scope="system"), ability_kind="workflow", editable_version=None,
                    runnable_version=version, role="member", can_manage=can_manage)
                self.assertIsNone(contract["editor_url"])
                self.assertIn("version_id=published&view=readonly", contract["view_url"])
                self.assertEqual(contract["blocked_reason"], reason)

    def test_private_install_does_not_offer_an_unreadable_versions_route(self):
        contract = derive_editor_contract(skill("installed-private", scope="user"), ability_kind="workflow",
            editable_version=None, runnable_version={"skill_version_id": "published", "compiled_dsl": {"format": "general_workflow_v2", "nodes": []}},
            role="member", can_manage=False)
        self.assertIsNone(contract["editor_url"])
        self.assertIsNone(contract["view_url"])
        self.assertEqual(contract["blocked_reason"], "not_owner")


    def test_backend_form_types_match_existing_frontend_inspector_types(self):
        from pathlib import Path
        import re
        from app.services.general_workflow_v2_registry import FORM_EDITABLE_NODE_TYPES
        source = (Path(__file__).resolve().parents[3] / "frontend/src/components/skill-editor/workflow-mode/v2/workflow-v2-definition.ts").read_text()
        types = source.split("export const WORKFLOW_V2_NODE_TYPES = [", 1)[1].split("] as const", 1)[0]
        self.assertEqual(FORM_EDITABLE_NODE_TYPES, frozenset(re.findall(r'"([a-z_]+)"', types)))

    def test_fixed_nested_and_unknown_nodes_remain_view_only(self):
        for nodes in [[{"type": "future_node", "config": {}}], [{"type": "iteration", "config": {"body": {"nodes": [{"type": "encounter_binding", "config": {}}]}}}]]:
            with self.subTest(nodes=nodes):
                contract = derive_editor_contract(skill("wf", scope="user"), ability_kind="workflow",
                    editable_version={"skill_version_id": "draft", "compiled_dsl": {"format": "general_workflow_v2", "nodes": nodes}}, role="admin", can_manage=True)
                self.assertEqual(contract["blocked_reason"], "fixed_workflow_read_only")
                self.assertIsNotNone(contract["view_url"])

    def test_kind_filter_and_facets_use_ability_kind_not_agent_presentation(self):
        workflow_row = skill("wf", scope="system", skill_kind="workflow")
        skill_row = skill("agent-skill", scope="system", profile=agent_profile())
        result, _, _ = self.call(
            candidates=[workflow_row, skill_row],
            runtimes={
                "wf": {**runtime("wf", relationship="system_distribution"), "version": {
                    **runtime("wf", relationship="system_distribution")["version"],
                    "runtime_mode": "workflow",
                    "compiled_dsl_json": '{"format":"general_workflow_v2"}',
                }},
                "agent-skill": runtime("agent-skill", relationship="system_distribution"),
            },
            kind="workflow",
        )

        self.assertEqual([item["skill_id"] for item in result["items"]], ["wf"])
        self.assertEqual(result["kind_facets"], {"all": 2, "skill": 1, "workflow": 1})
        self.assertEqual(result["facets"]["agent"], 1)

    def test_legacy_workflow_editor_uses_exact_editable_version(self):
        row = skill("legacy", scope="user", owner="member-1", skill_kind="workflow")
        editable = draft_version("legacy", runtime_mode="workflow", fmt="general_workflow_v1")
        result, _, _ = self.call(
            candidates=[row],
            runtimes={"legacy": runtime("legacy", relationship="owner")},
            editables={"legacy": editable},
        )

        authoring = result["items"][0]["authoring"]
        self.assertEqual(authoring["editor_kind"], "none")
        self.assertIsNone(authoring["editor_url"])
        self.assertEqual(authoring["blocked_reason"], "workflow_format_unsupported")

    def test_chart_editor_never_leaks_admin_route_to_member(self):
        row = skill("chart", scope="user", owner="member-1")
        row.update({"skill_scope": "case", "execution_profile": "medical_strict"})
        contract = derive_editor_contract(
            row,
            ability_kind="skill",
            editable_version={**draft_version("chart"), 'runtime_adapter': 'clinical_case'},
            role="member",
            can_manage=True,
        )
        self.assertEqual(contract["editor_kind"], "none")
        self.assertIsNone(contract["editor_url"])
        self.assertEqual(contract["blocked_reason"], "non_form_authoring_unsupported")

    def test_agent_and_skill_share_one_deduplicated_library_and_facets(self):
        rows = [
            skill("agent-1", scope="shared", profile=agent_profile()),
            skill("skill-1", scope="system"),
            skill("skill-1", scope="system"),
        ]
        result, _, _ = self.call(
            candidates=rows,
            runtimes={
                "agent-1": runtime("agent-1", relationship="shared_distribution"),
                "skill-1": runtime("skill-1", relationship="system_distribution"),
            },
        )

        self.assertEqual(result["total"], 2)
        self.assertEqual(result["facets"], {
            "all": 2, "agent": 1, "skill": 1, "created": 0,
            "installed": 0, "system": 1, "shared": 1,
        })
        agent = next(item for item in result["items"] if item["presentation"] == "agent")
        self.assertTrue(agent["availability"]["can_launch"])
        self.assertEqual(agent["display"]["name"], "处方点评智能体")

    def test_filters_search_category_and_pagination_are_server_side(self):
        rows = [skill("agent-1", scope="shared", profile=agent_profile()), skill("skill-1", scope="system")]
        result, _, _ = self.call(
            candidates=rows,
            runtimes={
                "agent-1": runtime("agent-1", relationship="shared_distribution"),
                "skill-1": runtime("skill-1", relationship="system_distribution"),
            },
            presentation="agent",
            relation="shared",
            query="处方",
            category="medication_review",
            page=1,
            page_size=1,
        )
        self.assertEqual(result["total"], 1)
        self.assertEqual([item["skill_id"] for item in result["items"]], ["agent-1"])
        self.assertEqual(result["facets"]["agent"], 1)

    def test_cards_prefer_public_summary_then_first_task_sentence(self):
        cases = [
            ("用于整理已确认记录。", "预计执行另外一项。", "用于整理已确认记录。"),
            (None, "能力 c：## 角色设定\n你是一名资深专家。\n核对相邻两条记录。之后再归档。", "核对相邻两条记录。"),
            ("你是一名专业助手。", "你的任务是汇总已读文本。另给一行提示。", "汇总已读文本。"),
            (None, "你是一名资深专家。", None),
        ]
        for summary, intent, expected in cases:
            with self.subTest(summary=summary, intent=intent):
                rt = runtime("c", relationship="system_distribution")
                rt["version"]["clinical_intent"] = intent
                result, _, _ = self.call(candidates=[skill("c", scope="system")], runtimes={"c": rt},
                    listings=[{"skill_id": "c", "display_description": summary}])
                self.assertEqual(result["items"][0]["display"]["description"], expected)
                self.assertEqual(rt["version"]["clinical_intent"], intent)

    def test_cards_skip_short_labels_only_before_more_content(self):
        description = "本次检查：适应证、剂量频次、静脉转口服、疗程。"
        cases = (
            ("检查方面\n" + description, description),
            ("根据住院病历\n\n", "根据住院病历"),
            ("你是一名资深专家。\n检查方面\n" + description, description),
            ("## 检查方面\n" + description, description),
            ("你是专家。做记录\n" + description, "做记录"),
            ("根据住院病历\n## 说明\n你是一名资深专家。", "根据住院病历"),
            ("查库存。\n" + description, "查库存。"),
            ("先核对同一个对象的记录\n" + description, "先核对同一个对象的记录"),
        )
        for task, expected in cases:
            with self.subTest(task=task):
                self.assertEqual(_card_description(None, task, "合成能力"), expected)

    def test_viewer_browses_but_never_launches(self):
        row = skill("shared-1", scope="shared")
        result, _, _ = self.call(
            subject={"user_id": "viewer-1", "role": "viewer"},
            candidates=[row],
            runtimes={"shared-1": runtime("shared-1", relationship="shared_distribution")},
        )
        self.assertTrue(result["items"][0]["availability"]["can_browse"])
        self.assertFalse(result["items"][0]["availability"]["can_launch"])
        self.assertEqual(result["items"][0]["availability"]["reason"], "viewer_browse_only")

    def test_active_install_projection_is_personal_and_uninstallable(self):
        row = skill("private-1", scope="user")
        result, _, _ = self.call(
            candidates=[row],
            runtimes={"private-1": runtime("private-1", relationship="user_install", installed=True)},
        )
        item = result["items"][0]
        self.assertTrue(item["relations"]["installed"])
        self.assertEqual(item["install"]["install_id"], "install-private-1")
        self.assertTrue(item["lifecycle"]["can_uninstall"])

    def test_payload_omits_internal_skill_and_runtime_fields(self):
        row = skill("safe-1", scope="system")
        row.update({"skill_code": "secret-code", "domain_profile_json": {"secret": True}})
        result, _, _ = self.call(
            candidates=[row],
            runtimes={"safe-1": runtime("safe-1", relationship="system_distribution")},
        )
        serialized = repr(result["items"][0])
        for forbidden in ["skill_code", "compiled_dsl", "agent_policy", "runtime_adapter", "bundle_root_path"]:
            self.assertNotIn(forbidden, serialized)

    def test_projection_uses_one_batch_resolver_call_and_one_listing_read(self):
        rows = [skill(f"skill-{index}", scope="system") for index in range(40)]
        runtimes = {row["skill_id"]: runtime(row["skill_id"], relationship="system_distribution") for row in rows}
        _, batch, fetch = self.call(candidates=rows, runtimes=runtimes)
        batch.assert_called_once()
        self.assertEqual(fetch.call_count, 1)

    def test_auto_select_fact_is_stable_across_query_filters(self):
        row = skill("artifact-1", scope="system")
        resolved = runtime("artifact-1", relationship="system_distribution")
        resolved["version"].update({
            "validation_result": "pass",
            "bundle_status": "ready",
            "default_agent_auto_select_enabled": True,
            "entry_shell_policy": None,
            "launch_contract_json": (
                '{"mode":"workspace","result_surface":"workspace_editor",'
                '"runner_scope":"general"}'
            ),
        })

        all_result, _, _ = self.call(
            candidates=[row],
            runtimes={"artifact-1": resolved},
        )
        filtered_result, _, _ = self.call(
            candidates=[row],
            runtimes={"artifact-1": resolved},
            query="已发布用途",
        )

        self.assertEqual(all_result["total"], 1)
        self.assertEqual(filtered_result["total"], 1)
        self.assertTrue(all_result["items"][0]["availability"]["can_auto_select"])
        self.assertTrue(filtered_result["items"][0]["availability"]["can_auto_select"])
        self.assertEqual(all_result["items"][0]["resolved_version_id"], "version-artifact-1")
        self.assertEqual(all_result["items"][0]["execution_route"], "child_run")

    def test_chat_launch_surface_remains_an_inline_child_run_candidate(self):
        row = skill("chat-artifact", scope="system")
        resolved = runtime("chat-artifact", relationship="system_distribution")
        resolved["version"].update({
            "validation_result": "pass",
            "default_agent_auto_select_enabled": True,
        })

        result, _, _ = self.call(
            candidates=[row],
            runtimes={"chat-artifact": resolved},
        )

        item = result["items"][0]
        self.assertIsNone(item["preferred_entry_shell"])
        self.assertEqual(item["execution_route"], "child_run")
        self.assertTrue(item["availability"]["can_auto_select"])

    def test_multiword_query_matches_any_relevant_public_search_token(self):
        row = skill("pptx-artifact", scope="system")
        resolved = runtime("pptx-artifact", relationship="system_distribution")
        resolved["version"]["clinical_intent"] = "Generate polished PPTX decks."

        result, _, _ = self.call(
            candidates=[row],
            runtimes={"pptx-artifact": resolved},
            query="PPTX presentation",
        )

        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["skill_id"], "pptx-artifact")

    def test_unknown_enum_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "capability_presentation_invalid"):
            list_capability_library(object(), subject={"user_id": "member", "role": "member"}, presentation="department")


if __name__ == "__main__":
    unittest.main()


class TableBatchRunEntryTests(unittest.TestCase):
    def test_one_object_table_skill_points_at_its_runnable_batch_entry(self):
        from app.services import capability_library_service as svc
        single = {"authoring_meta_json": '{"table_batch_entry": {"skill_id": "batch-1"}}'}
        batch = {"can_run": True, "version": {"skill_version_id": "bv1"}}
        with patch.object(svc, "_is_table_review_entry", return_value=True):
            self.assertEqual(svc._table_batch_run_entry(single, {"batch-1": batch}),
                             "/skills/batch-1/run?skill_version_id=bv1")
            # A batch entry the viewer cannot run, or one not listed, is not offered.
            self.assertIsNone(svc._table_batch_run_entry(single, {"batch-1": {**batch, "can_run": False}}))
            self.assertIsNone(svc._table_batch_run_entry(single, {}))
        with patch.object(svc, "_is_table_review_entry", return_value=False):
            self.assertIsNone(svc._table_batch_run_entry(single, {"batch-1": batch}))
        self.assertIsNone(svc._table_batch_run_entry({"authoring_meta_json": "{}"}, {"batch-1": batch}))
