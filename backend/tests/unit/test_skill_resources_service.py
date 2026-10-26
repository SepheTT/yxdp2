from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.services.skill_resources_service import SkillResourcesError, get_skill_resources


def _skill_row(**overrides):
    row = {
        "skill_id": "skill-1",
        "skill_name": "PPI Table Batch",
        "owner_user_id": "doctor-owner",
        "updated_by": None,
        "visibility_scope": "private",
        "department_id": "dept-a",
    }
    row.update(overrides)
    return row


def _version_row(**overrides):
    row = {
        "skill_version_id": "version-1",
        "version_label": "v1",
        "is_published": True,
        "package_id": None,
        "compiled_dsl_json": None,
        "reasoning_schema_json": None,
        "launch_contract_json": None,
        "runtime_adapter": "clinical_table_batch",
        "bundle_root_path": None,
    }
    row.update(overrides)
    return row


class SkillResourcesServiceTests(unittest.TestCase):
    def test_kb_read_survives_binding_flag_off(self) -> None:
        def fake_fetch_one(conn, query, params):
            if "FROM skills" in query:
                return _skill_row(visibility_scope="shared")
            if "FROM skill_versions" in query:
                return _version_row()
            self.fail(f"unexpected fetch_one query: {query}")

        with patch("app.services.skill_resources_service.fetch_one", side_effect=fake_fetch_one), \
            patch("app.services.skill_resources_service.fetch_all", return_value=[{"doc_id": "doc-1", "is_searchable": True}]), \
            patch(
                "app.services.skill_resources_service.list_skill_bindings",
                return_value=[
                    {
                        "binding_id": "bind-1",
                        "doc_id": "doc-1",
                        "doc_title": "PPI Guideline",
                        "doc_type": "guideline",
                        "version_label": "2026",
                        "index_status": "success",
                        "binding_role": "reference",
                        "enabled": True,
                        "source_file_id": "file-1",
                    }
                ],
            ), \
            patch(
                "app.services.skill_resources_service.get_settings",
                return_value=SimpleNamespace(feature_kb_flex_binding=False),
            ):
            result = get_skill_resources(
                object(),
                "skill-1",
                viewer_user_id="doctor-2",
                role="admin",
            )

        groups = {group["kind"]: group for group in result["groups"]}
        kb_group = groups["kb_document"]
        self.assertEqual(kb_group["actions"]["read"]["state"], "ready")
        self.assertEqual(kb_group["actions"]["bind"]["state"], "disabled")
        self.assertEqual(kb_group["actions"]["bind"]["reason_code"], "feature_disabled")
        self.assertEqual(kb_group["items"][0]["actions"]["read"]["state"], "ready")
        self.assertEqual(kb_group["items"][0]["file_id"], "file-1")
        self.assertEqual(kb_group["items"][0]["actions"]["preview"]["state"], "ready")
        self.assertEqual(kb_group["items"][0]["actions"]["bind"]["reason_code"], "feature_disabled")

    def test_package_files_and_published_rule_assets_are_ready_read_only(self) -> None:
        def fake_fetch_one(conn, query, params):
            if "FROM skills" in query:
                return _skill_row(visibility_scope="shared")
            if "FROM skill_versions" in query:
                return _version_row(
                    package_id="pkg-1",
                    compiled_dsl_json=json.dumps({"rules": [{"rule_id": "rule-1"}]}),
                )
            self.fail(f"unexpected fetch_one query: {query}")

        with patch("app.services.skill_resources_service.fetch_one", side_effect=fake_fetch_one), \
            patch(
                "app.services.skill_resources_service.fetch_all",
                return_value=[
                    {
                        "rule_id": "rule-1",
                        "collection_id": "collection-1",
                        "collection_name": "PPI Rules",
                        "rule_code": "PPI-001",
                        "rule_name": "Indication check",
                        "capability_type": "clinical_rule",
                        "scope": "system",
                        "severity": "medium",
                        "rule_card_json": json.dumps({"judgment_instruction": "check indication"}),
                        "status": "published",
                    }
                ],
            ), \
            patch("app.services.skill_resources_service.list_skill_bindings", return_value=[]), \
            patch(
                "app.services.skill_resources_service.get_skill_package",
                return_value={"package_id": "pkg-1", "bundle_root_path": "/tmp/pkg-1"},
            ), \
            patch(
                "app.services.skill_resources_service.list_skill_package_files",
                return_value={
                    "files": [
                        {
                            "path": "compiled/compiled_dsl.json",
                            "filename": "compiled_dsl.json",
                            "directory": "compiled",
                            "size_bytes": 42,
                            "extension": ".json",
                        }
                    ]
                },
            ), \
            patch(
                "app.services.skill_resources_service.get_settings",
                return_value=SimpleNamespace(feature_kb_flex_binding=True),
            ):
            result = get_skill_resources(
                object(),
                "skill-1",
                viewer_user_id="doctor-2",
                role="viewer",
            )

        groups = {group["kind"]: group for group in result["groups"]}
        package_group = groups["package_file"]
        self.assertEqual(package_group["state"], "ready")
        self.assertEqual(package_group["actions"]["edit"]["state"], "disabled")
        self.assertEqual(package_group["items"][0]["resource_id"], "pkg-1:compiled/compiled_dsl.json")
        self.assertEqual(package_group["items"][0]["actions"]["preview"]["state"], "ready")

        rule_group = groups["rule_asset"]
        self.assertEqual(rule_group["state"], "ready")
        self.assertEqual(rule_group["items"][0]["rule_id"], "rule-1")
        self.assertEqual(rule_group["items"][0]["severity"], "medium")
        self.assertEqual(rule_group["items"][0]["rule_card_json"]["judgment_instruction"], "check indication")
        self.assertEqual(rule_group["items"][0]["actions"]["read"]["state"], "ready")
        self.assertEqual(rule_group["items"][0]["actions"]["preview"]["state"], "ready")
        self.assertEqual(rule_group["actions"]["preview"]["state"], "ready")
        self.assertEqual(rule_group["items"][0]["actions"]["edit"]["reason_code"], "read_only_resource")

    def test_private_skill_hidden_from_non_owner(self) -> None:
        with patch(
            "app.services.skill_resources_service.fetch_one",
            return_value=_skill_row(visibility_scope="private"),
        ):
            with self.assertRaises(SkillResourcesError) as raised:
                get_skill_resources(
                    object(),
                    "skill-1",
                    viewer_user_id="doctor-2",
                    role="viewer",
                )

        self.assertEqual(raised.exception.code, "skill_not_found")

    def test_package_group_reports_missing_bundle_path(self) -> None:
        def fake_fetch_one(conn, query, params):
            if "FROM skills" in query:
                return _skill_row(visibility_scope="shared")
            if "FROM skill_versions" in query:
                return _version_row(bundle_root_path="/tmp/does-not-exist-yxdp2-bundle")
            self.fail(f"unexpected fetch_one query: {query}")

        with patch("app.services.skill_resources_service.fetch_one", side_effect=fake_fetch_one), \
            patch("app.services.skill_resources_service.fetch_all", return_value=[]), \
            patch("app.services.skill_resources_service.list_skill_bindings", return_value=[]), \
            patch(
                "app.services.skill_resources_service.get_settings",
                return_value=SimpleNamespace(feature_kb_flex_binding=True),
            ):
            result = get_skill_resources(
                object(),
                "skill-1",
                viewer_user_id="doctor-2",
                role="viewer",
            )

        package_group = {group["kind"]: group for group in result["groups"]}["package_file"]
        self.assertEqual(package_group["state"], "blocked")
        self.assertEqual(package_group["reason_code"], "bundle_missing")

    def test_package_group_falls_back_to_version_bundle_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle_root = Path(tmp) / "bundle"
            (bundle_root / "scripts").mkdir(parents=True)
            (bundle_root / "scripts" / "scan_inputs.py").write_text("print('ok')\n", encoding="utf-8")

            def fake_fetch_one(conn, query, params):
                if "FROM skills" in query:
                    return _skill_row(visibility_scope="shared")
                if "FROM skill_versions" in query:
                    return _version_row(bundle_root_path=str(bundle_root))
                self.fail(f"unexpected fetch_one query: {query}")

            with patch("app.services.skill_resources_service.fetch_one", side_effect=fake_fetch_one), \
                patch("app.services.skill_resources_service.fetch_all", return_value=[]), \
                patch("app.services.skill_resources_service.list_skill_bindings", return_value=[]), \
                patch(
                    "app.services.skill_resources_service.get_settings",
                    return_value=SimpleNamespace(feature_kb_flex_binding=True),
                ):
                result = get_skill_resources(
                    object(),
                    "skill-1",
                    viewer_user_id="doctor-2",
                    role="viewer",
                )

        package_group = {group["kind"]: group for group in result["groups"]}["package_file"]
        self.assertEqual(package_group["state"], "ready")
        self.assertEqual(package_group["items"][0]["path"], "scripts/scan_inputs.py")


if __name__ == "__main__":
    unittest.main()
