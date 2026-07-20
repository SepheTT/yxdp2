from __future__ import annotations

import unittest
from typing import Any
from unittest.mock import patch

from app.core.config import get_settings
from app.services.skill_runtime_policy import batch_resolve_runtime_policies, resolve_runtime_policy


def _skill(
    *,
    skill_id: str = "skill-1",
    visibility_scope: str = "user",
    owner_user_id: str = "owner-1",
    status: str = "published",
    archived_at: str | None = None,
    execution_profile: str = "general_flexible",
) -> dict[str, Any]:
    return {
        "skill_id": skill_id,
        "status": status,
        "archived_at": archived_at,
        "visibility_scope": visibility_scope,
        "owner_user_id": owner_user_id,
        "updated_by": owner_user_id,
        "execution_profile": execution_profile,
    }


def _version(
    version_id: str,
    *,
    skill_id: str = "skill-1",
    is_published: int = 1,
    runtime_mode: str = "default",
    runtime_status: str | None = None,
    runtime_adapter: str | None = None,
    bundle_status: str | None = None,
) -> dict[str, Any]:
    return {
        "skill_version_id": version_id,
        "skill_id": skill_id,
        "is_published": is_published,
        "runtime_mode": runtime_mode,
        "runtime_status": runtime_status,
        "runtime_adapter": runtime_adapter,
        "bundle_status": bundle_status,
    }


def _install(
    user_id: str,
    *,
    version_id: str | None = None,
    pin_version: bool = False,
) -> dict[str, Any]:
    return {
        "install_id": f"install-{user_id}",
        "install_user_id": user_id,
        "user_id": user_id,
        "installed_version_id": version_id,
        "pin_version": pin_version,
        "listing_id": "listing-1",
    }


def _fetchers(
    *,
    skill: dict[str, Any] | None,
    installs: list[dict[str, Any]] | None = None,
    versions: dict[str, dict[str, Any]] | None = None,
    latest_version_id: str | None = None,
):
    version_map = versions or {}

    def fetch_one(_conn, query: str, params: tuple[Any, ...] | None = None):
        sql = " ".join(str(query).split())
        params = params or ()
        if "FROM skills" in sql:
            return skill
        if "WHERE skill_version_id = %s" in sql:
            row = version_map.get(str(params[0]))
            if row and "AND is_published = 1" in sql and int(row.get("is_published") or 0) != 1:
                return None
            return row
        if "FROM skill_versions" in sql:
            if latest_version_id:
                row = version_map.get(latest_version_id)
                if row and "is_published = 1" in sql and int(row.get("is_published") or 0) != 1:
                    return None
                return row
            if version_map:
                row = next(iter(version_map.values()))
                if "is_published = 1" in sql and int(row.get("is_published") or 0) != 1:
                    return None
                return row
        return None

    def fetch_all(_conn, _query: str, _params: tuple[Any, ...] | None = None):
        return list(installs or [])

    return fetch_one, fetch_all


class SkillRuntimePolicyTests(unittest.TestCase):
    def test_batch_resolver_reuses_canonical_policy_without_per_skill_reads(self):
        rows = {
            "skill-1": _skill(skill_id="skill-1", visibility_scope="shared"),
            "skill-2": _skill(skill_id="skill-2", visibility_scope="system"),
        }
        versions = [
            _version("v1", skill_id="skill-1"),
            _version("v2", skill_id="skill-2"),
        ]
        calls: list[str] = []

        def fetch_all(_conn, query, _params=None):
            calls.append(" ".join(query.split()))
            if "FROM skill_installs" in query:
                return []
            if "FROM skill_versions" in query:
                return versions
            raise AssertionError(query)

        result = batch_resolve_runtime_policies(
            object(),
            ["skill-1", "skill-2"],
            user_id="member",
            prefetched_skills=rows,
            fetch_all_fn=fetch_all,
        )

        self.assertEqual(len(calls), 2)
        self.assertEqual(result["skill-1"]["relationship"], "shared_distribution")
        self.assertEqual(result["skill-2"]["relationship"], "system_distribution")

    def test_system_install_does_not_unlock_non_system_skill(self):
        fetch_one, fetch_all = _fetchers(
            skill=_skill(visibility_scope="user"),
            installs=[_install("system", version_id="v-system", pin_version=True)],
            versions={"v-system": _version("v-system"), "v-latest": _version("v-latest")},
            latest_version_id="v-latest",
        )

        decision = resolve_runtime_policy(
            object(),
            "skill-1",
            user_id="user-1",
            fetch_one_fn=fetch_one,
            fetch_all_fn=fetch_all,
        )

        self.assertFalse(decision["can_run"])
        self.assertEqual(decision["reason"], "install_required")
        self.assertFalse(decision["is_installed"])

    def test_system_actor_system_install_does_not_unlock_non_system_skill(self):
        fetch_one, fetch_all = _fetchers(
            skill=_skill(visibility_scope="user"),
            installs=[_install("system", version_id="v-system", pin_version=True)],
            versions={"v-system": _version("v-system")},
            latest_version_id="v-system",
        )

        decision = resolve_runtime_policy(
            object(),
            "skill-1",
            user_id="system",
            fetch_one_fn=fetch_one,
            fetch_all_fn=fetch_all,
        )

        self.assertFalse(decision["can_run"])
        self.assertEqual(decision["reason"], "install_required")

    def test_system_distribution_can_run_without_install(self):
        fetch_one, fetch_all = _fetchers(
            skill=_skill(visibility_scope="system"),
            installs=[],
            versions={"v-latest": _version("v-latest")},
            latest_version_id="v-latest",
        )

        decision = resolve_runtime_policy(
            object(),
            "skill-1",
            user_id="user-1",
            fetch_one_fn=fetch_one,
            fetch_all_fn=fetch_all,
        )

        self.assertTrue(decision["can_run"])
        self.assertEqual(decision["relationship"], "system_distribution")
        self.assertEqual(decision["version_id"], "v-latest")
        self.assertEqual(decision["effective_install_source"], "system_distribution")

    def test_system_distribution_honors_system_pin(self):
        fetch_one, fetch_all = _fetchers(
            skill=_skill(visibility_scope="system"),
            installs=[_install("system", version_id="v-pin", pin_version=True)],
            versions={"v-pin": _version("v-pin"), "v-latest": _version("v-latest")},
            latest_version_id="v-latest",
        )

        decision = resolve_runtime_policy(
            object(),
            "skill-1",
            user_id="user-1",
            fetch_one_fn=fetch_one,
            fetch_all_fn=fetch_all,
        )

        self.assertTrue(decision["can_run"])
        self.assertEqual(decision["version_id"], "v-pin")
        self.assertTrue(decision["used_system_distribution_pin"])
        self.assertEqual(decision["effective_install_source"], "system")

    def test_user_install_unlocks_private_skill_and_uses_user_pin(self):
        fetch_one, fetch_all = _fetchers(
            skill=_skill(visibility_scope="user"),
            installs=[_install("user-1", version_id="v-user", pin_version=True)],
            versions={"v-user": _version("v-user"), "v-latest": _version("v-latest")},
            latest_version_id="v-latest",
        )

        decision = resolve_runtime_policy(
            object(),
            "skill-1",
            user_id="user-1",
            fetch_one_fn=fetch_one,
            fetch_all_fn=fetch_all,
        )

        self.assertTrue(decision["can_run"])
        self.assertEqual(decision["relationship"], "user_install")
        self.assertEqual(decision["version_id"], "v-user")
        self.assertTrue(decision["is_installed"])

    def test_user_install_pin_to_unpublished_version_is_rejected(self):
        fetch_one, fetch_all = _fetchers(
            skill=_skill(visibility_scope="user"),
            installs=[_install("user-1", version_id="v-draft", pin_version=True)],
            versions={"v-draft": _version("v-draft", is_published=0), "v-latest": _version("v-latest")},
            latest_version_id="v-latest",
        )

        decision = resolve_runtime_policy(
            object(),
            "skill-1",
            user_id="user-1",
            fetch_one_fn=fetch_one,
            fetch_all_fn=fetch_all,
        )

        self.assertFalse(decision["can_run"])
        self.assertEqual(decision["reason"], "no_published_version")

    def test_user_install_pin_without_version_is_rejected(self):
        fetch_one, fetch_all = _fetchers(
            skill=_skill(visibility_scope="user"),
            installs=[_install("user-1", version_id="", pin_version=True)],
            versions={"v-latest": _version("v-latest")},
            latest_version_id="v-latest",
        )

        decision = resolve_runtime_policy(
            object(),
            "skill-1",
            user_id="user-1",
            fetch_one_fn=fetch_one,
            fetch_all_fn=fetch_all,
        )

        self.assertFalse(decision["can_run"])
        self.assertEqual(decision["reason"], "no_published_version")
        self.assertEqual(decision["relationship"], "user_install")

    def test_system_distribution_pin_to_unpublished_version_is_rejected(self):
        fetch_one, fetch_all = _fetchers(
            skill=_skill(visibility_scope="system"),
            installs=[_install("system", version_id="v-draft", pin_version=True)],
            versions={"v-draft": _version("v-draft", is_published=0), "v-latest": _version("v-latest")},
            latest_version_id="v-latest",
        )

        decision = resolve_runtime_policy(
            object(),
            "skill-1",
            user_id="user-1",
            fetch_one_fn=fetch_one,
            fetch_all_fn=fetch_all,
        )

        self.assertFalse(decision["can_run"])
        self.assertEqual(decision["reason"], "no_published_version")
        self.assertTrue(decision["used_system_distribution_pin"])

    def test_system_distribution_pin_without_version_is_rejected(self):
        fetch_one, fetch_all = _fetchers(
            skill=_skill(visibility_scope="system"),
            installs=[_install("system", version_id="", pin_version=True)],
            versions={"v-latest": _version("v-latest")},
            latest_version_id="v-latest",
        )

        decision = resolve_runtime_policy(
            object(),
            "skill-1",
            user_id="user-1",
            fetch_one_fn=fetch_one,
            fetch_all_fn=fetch_all,
        )

        self.assertFalse(decision["can_run"])
        self.assertEqual(decision["reason"], "no_published_version")
        self.assertEqual(decision["relationship"], "system_distribution")
        self.assertTrue(decision["used_system_distribution_pin"])

    def test_shared_skill_without_install_uses_shared_distribution(self):
        fetch_one, fetch_all = _fetchers(
            skill=_skill(visibility_scope="shared"),
            installs=[],
            versions={"v-latest": _version("v-latest")},
            latest_version_id="v-latest",
        )

        decision = resolve_runtime_policy(
            object(),
            "skill-1",
            user_id="user-1",
            fetch_one_fn=fetch_one,
            fetch_all_fn=fetch_all,
        )

        self.assertTrue(decision["can_run"])
        self.assertFalse(decision["requires_install"])
        self.assertEqual(decision["relationship"], "shared_distribution")
        self.assertEqual(decision["effective_install_source"], "shared_distribution")

    def test_owner_can_run_private_skill_without_install(self):
        fetch_one, fetch_all = _fetchers(
            skill=_skill(visibility_scope="user", owner_user_id="owner-1"),
            installs=[],
            versions={"v-latest": _version("v-latest")},
            latest_version_id="v-latest",
        )

        decision = resolve_runtime_policy(
            object(),
            "skill-1",
            user_id="owner-1",
            fetch_one_fn=fetch_one,
            fetch_all_fn=fetch_all,
        )

        self.assertTrue(decision["can_run"])
        self.assertEqual(decision["relationship"], "owner")
        self.assertEqual(decision["version_id"], "v-latest")

    def test_shadow_mode_allows_legacy_system_install_and_marks_mismatch(self):
        fetch_one, fetch_all = _fetchers(
            skill=_skill(visibility_scope="user"),
            installs=[_install("system", version_id="v-system", pin_version=True)],
            versions={"v-system": _version("v-system"), "v-latest": _version("v-latest")},
            latest_version_id="v-latest",
        )

        with patch.dict("os.environ", {"RUNTIME_POLICY_ENFORCEMENT": "shadow"}):
            get_settings.cache_clear()
            try:
                with self.assertLogs("app.services.skill_runtime_policy", level="WARNING") as logs:
                    decision = resolve_runtime_policy(
                        object(),
                        "skill-1",
                        user_id="user-1",
                        fetch_one_fn=fetch_one,
                        fetch_all_fn=fetch_all,
                    )
            finally:
                get_settings.cache_clear()

        self.assertTrue(decision["can_run"])
        self.assertEqual(decision["enforcement_mode"], "shadow")
        self.assertEqual(decision["relationship"], "legacy_system_install")
        self.assertEqual(decision["version_id"], "v-system")
        self.assertTrue(decision["legacy_runtime_policy_mismatch"])
        self.assertTrue(any("runtime_policy_shadow_mismatch" in line for line in logs.output))

    def test_off_mode_allows_legacy_system_install(self):
        fetch_one, fetch_all = _fetchers(
            skill=_skill(visibility_scope="user"),
            installs=[_install("system", version_id="v-system", pin_version=True)],
            versions={"v-system": _version("v-system"), "v-latest": _version("v-latest")},
            latest_version_id="v-latest",
        )

        with patch.dict("os.environ", {"RUNTIME_POLICY_ENFORCEMENT": "off"}):
            get_settings.cache_clear()
            try:
                decision = resolve_runtime_policy(
                    object(),
                    "skill-1",
                    user_id="user-1",
                    fetch_one_fn=fetch_one,
                    fetch_all_fn=fetch_all,
                )
            finally:
                get_settings.cache_clear()

        self.assertTrue(decision["can_run"])
        self.assertEqual(decision["enforcement_mode"], "off")
        self.assertEqual(decision["relationship"], "legacy_system_install")
        self.assertTrue(decision["legacy_runtime_policy_mismatch"])

    def test_off_mode_legacy_pin_to_unpublished_version_is_rejected(self):
        fetch_one, fetch_all = _fetchers(
            skill=_skill(visibility_scope="user"),
            installs=[_install("system", version_id="v-draft", pin_version=True)],
            versions={"v-draft": _version("v-draft", is_published=0), "v-latest": _version("v-latest")},
            latest_version_id="v-latest",
        )

        with patch.dict("os.environ", {"RUNTIME_POLICY_ENFORCEMENT": "off"}):
            get_settings.cache_clear()
            try:
                decision = resolve_runtime_policy(
                    object(),
                    "skill-1",
                    user_id="user-1",
                    fetch_one_fn=fetch_one,
                    fetch_all_fn=fetch_all,
                )
            finally:
                get_settings.cache_clear()

        self.assertFalse(decision["can_run"])
        self.assertEqual(decision["reason"], "no_published_version")
        self.assertEqual(decision["relationship"], "legacy_system_install")

    def test_off_mode_legacy_pin_without_version_is_rejected(self):
        fetch_one, fetch_all = _fetchers(
            skill=_skill(visibility_scope="user"),
            installs=[_install("system", version_id="", pin_version=True)],
            versions={"v-latest": _version("v-latest")},
            latest_version_id="v-latest",
        )

        with patch.dict("os.environ", {"RUNTIME_POLICY_ENFORCEMENT": "off"}):
            get_settings.cache_clear()
            try:
                decision = resolve_runtime_policy(
                    object(),
                    "skill-1",
                    user_id="user-1",
                    fetch_one_fn=fetch_one,
                    fetch_all_fn=fetch_all,
                )
            finally:
                get_settings.cache_clear()

        self.assertFalse(decision["can_run"])
        self.assertEqual(decision["reason"], "no_published_version")
        self.assertEqual(decision["relationship"], "legacy_system_install")

    def test_shadow_mode_legacy_pin_without_version_is_rejected(self):
        fetch_one, fetch_all = _fetchers(
            skill=_skill(visibility_scope="user"),
            installs=[_install("system", version_id="", pin_version=True)],
            versions={"v-latest": _version("v-latest")},
            latest_version_id="v-latest",
        )

        with patch.dict("os.environ", {"RUNTIME_POLICY_ENFORCEMENT": "shadow"}):
            get_settings.cache_clear()
            try:
                with self.assertLogs("app.services.skill_runtime_policy", level="WARNING") as logs:
                    decision = resolve_runtime_policy(
                        object(),
                        "skill-1",
                        user_id="user-1",
                        fetch_one_fn=fetch_one,
                        fetch_all_fn=fetch_all,
                    )
            finally:
                get_settings.cache_clear()

        self.assertFalse(decision["can_run"])
        self.assertEqual(decision["reason"], "no_published_version")
        self.assertEqual(decision["relationship"], "legacy_system_install")
        self.assertTrue(any("runtime_policy_shadow_mismatch" in line for line in logs.output))


if __name__ == "__main__":
    unittest.main()
