from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services.capability_library_service import list_capability_library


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


def skill(skill_id: str, *, scope: str, owner: str = "other", profile=None) -> dict:
    return {
        "skill_id": skill_id,
        "skill_name": f"能力 {skill_id}",
        "skill_category": "general",
        "status": "published",
        "archived_at": None,
        "replaced_by_skill_id": None,
        "visibility_scope": scope,
        "owner_user_id": owner,
        "updated_by": owner,
        "updated_at": "2026-07-20T00:00:00Z",
        "execution_profile": "general_flexible",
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


class CapabilityLibraryServiceTests(unittest.TestCase):
    def call(self, *, subject=None, candidates=None, runtimes=None, listings=None, **kwargs):
        subject = subject or {"user_id": "member-1", "role": "member"}
        candidates = candidates or []
        runtimes = runtimes or {}
        listings = listings or []
        with (
            patch("app.services.capability_library_service._candidate_rows", return_value=candidates),
            patch("app.services.capability_library_service.batch_resolve_runtime_policies", return_value=runtimes) as batch,
            patch("app.services.capability_library_service.fetch_all", return_value=listings) as fetch,
            patch("app.services.capability_library_service.get_settings", return_value=SimpleNamespace(feature_agent_catalog_v1=True)),
        ):
            result = list_capability_library(object(), subject=subject, **kwargs)
        return result, batch, fetch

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
        self.assertEqual(item["preferred_entry_shell"], "chat")
        self.assertEqual(item["execution_route"], "child_run")
        self.assertTrue(item["availability"]["can_auto_select"])

    def test_multiword_query_matches_tokens_across_public_search_text(self):
        row = skill("pptx-artifact", scope="system")
        resolved = runtime("pptx-artifact", relationship="system_distribution")
        resolved["version"]["clinical_intent"] = "Generate PPTX decks and polished presentation files."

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
