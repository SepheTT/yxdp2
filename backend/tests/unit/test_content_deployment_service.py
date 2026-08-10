from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services.content_deployment_service import (
    _acquire_content_write_fence,
    _allowed_actions,
    _evidence_hash,
    _mark_content_install_failed,
    _materialize_clinical_method,
    _materialize_workflow_v2,
    _post_activation_smoke,
    _release_content_write_fence_if_owned,
    _rebuild_clinical_method_kb_bindings,
    _renew_content_install_lease_or_raise,
    _ui_step,
    install_content_deployment,
    reconcile_content_deployment,
    reconcile_content_restore_evidence,
    recover_stale_installing_content_deployment,
    validate_content_deployment_asset,
)
from app.services.content_release_contract import ContentReleaseError
from app.services.sandbox_service import _build_sandbox_result
from app.services.skill_normalizer.publish_gate import _legacy_chart_qc_allowed
from app.services.skill_normalizer.registry import is_chart_qc_compatible


class _Conn:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    def execute(self, sql: str, params: object = None) -> None:
        self.calls.append((sql, params))


class ContentDeploymentServiceTests(unittest.TestCase):
    @patch("app.services.content_deployment_service._set_content_write_fence")
    @patch("app.services.content_deployment_service.fetch_one")
    def test_write_fence_release_is_owner_locked(self, fetch, set_fence) -> None:
        fetch.return_value = {
            "setting_value_json": json.dumps(
                {"active": True, "deployment_id": "other-deployment"}
            )
        }
        self.assertFalse(
            _release_content_write_fence_if_owned(_Conn(), "dep-1")
        )
        set_fence.assert_not_called()
        self.assertIn("FOR UPDATE", fetch.call_args.args[1])

    @patch("app.services.content_deployment_service._set_content_write_fence")
    @patch("app.services.content_deployment_service.fetch_one")
    def test_write_fence_acquire_rejects_other_owner(self, fetch, set_fence) -> None:
        fetch.return_value = {
            "setting_value_json": json.dumps(
                {"active": True, "deployment_id": "other-deployment"}
            )
        }
        with self.assertRaises(ContentReleaseError) as raised:
            _acquire_content_write_fence(_Conn(), "dep-1")
        self.assertEqual(raised.exception.code, "content_release_maintenance_busy")
        set_fence.assert_not_called()

    def test_install_lease_renewal_rejects_stale_owner(self) -> None:
        conn = MagicMock()
        conn.execute.return_value.rowcount = 0
        with self.assertRaises(ContentReleaseError) as raised:
            _renew_content_install_lease_or_raise(
                conn,
                "dep-1",
                generation=2,
                owner_token="content-install:dep-1:2",
            )
        self.assertEqual(raised.exception.code, "content_install_owner_lost")

    def test_full_sandbox_upload_path_is_allowed_during_maintenance(self) -> None:
        from app.main import _content_maintenance_mutation_allowed

        self.assertTrue(
            _content_maintenance_mutation_allowed("/api/v1/library/files/upload")
        )

    def test_real_sandbox_result_has_non_fake_provenance(self) -> None:
        result = _build_sandbox_result({"findings": [], "errors": [], "flags": {}})
        self.assertEqual(result["source"], "sandbox_service")

    def test_current_chart_qc_pilot_has_explicit_compatibility_and_republish_path(self) -> None:
        self.assertTrue(
            is_chart_qc_compatible(
                review_type="chart_qc_case_review",
                catalog_id="chart_qc_0603_rules_v1",
                facts_contract_id="chart_qc_0603_v1",
                report_template_id="chart_qc_0603_result_view",
                include_legacy=True,
            )
        )
        self.assertTrue(
            _legacy_chart_qc_allowed(
                {"skill_id": "target-id", "skill_code": "chart_qc_0603"},
                "chart_qc_0603_v1",
            )
        )

    def test_ui_steps_and_actions_have_one_forward_owner(self) -> None:
        self.assertEqual(_ui_step("uploaded"), 1)
        self.assertEqual(_ui_step("preflight_passed"), 2)
        self.assertEqual(_ui_step("indexing"), 3)
        self.assertEqual(_ui_step("ready_to_activate"), 4)
        self.assertEqual(_ui_step("activated"), 5)
        self.assertEqual(_allowed_actions("uploaded", []), ["preflight"])
        self.assertEqual(_allowed_actions("preflight_passed", []), ["install"])
        self.assertEqual(_allowed_actions("indexing", []), [])
        self.assertEqual(
            _allowed_actions("ready_to_activate", [{"status": "validated"}]),
            ["activate"],
        )
        self.assertEqual(_allowed_actions("activated", []), ["download_receipt"])
        self.assertEqual(
            _allowed_actions("activated_degraded", []),
            ["smoke_retry", "restore_handoff"],
        )

    @patch("app.services.content_deployment_service._release_content_write_fence_if_owned", return_value=True)
    @patch("app.services.content_deployment_service._load_deployment")
    def test_install_failure_releases_owned_fence(self, load, release) -> None:
        load.return_value = {
            "archive_path": "/tmp/release.zip",
            "result_json": json.dumps(
                {"maintenance": {"write_fence_active": True}}
            ),
        }
        conn = _Conn()
        _mark_content_install_failed(
            conn,
            "dep-1",
            ContentReleaseError("content_kb_enqueue_failed", detail="redis down"),
        )
        release.assert_called_once_with(conn, "dep-1")
        update_params = next(
            params for sql, params in conn.calls if "UPDATE skill_asset_imports" in sql
        )
        persisted = json.loads(update_params[2])
        self.assertFalse(persisted["maintenance"]["write_fence_active"])
        self.assertEqual(persisted["maintenance"]["ended_reason"], "content_kb_enqueue_failed")

    @patch("app.services.content_deployment_service._release_content_write_fence_if_owned")
    @patch("app.services.content_deployment_service._load_deployment")
    def test_stale_failure_cannot_overwrite_new_install_generation(self, load, release) -> None:
        load.return_value = {
            "status": "installing",
            "job_generation": 4,
            "result_json": "{}",
        }
        conn = _Conn()

        changed = _mark_content_install_failed(
            conn,
            "dep-1",
            ContentReleaseError("content_kb_enqueue_failed"),
            expected_generation=3,
            expected_statuses=frozenset({"installing", "indexing"}),
        )

        self.assertFalse(changed)
        self.assertEqual(conn.calls, [])
        release.assert_not_called()

    @patch("app.services.content_deployment_service.get_content_deployment", return_value={"status": "install_failed"})
    @patch("app.services.content_deployment_service._mark_content_install_failed")
    @patch("app.services.content_deployment_service.fetch_one")
    def test_expired_installing_lease_becomes_retryable_and_releases_fence(
        self,
        fetch,
        mark_failed,
        _get,
    ) -> None:
        fetch.return_value = {
            "archive_path": "/tmp/release.zip",
            "status": "installing",
            "job_generation": 3,
            "job_id": "content-install:dep-1:3",
            "lease_expired": True,
        }
        result = recover_stale_installing_content_deployment(
            _Conn(),
            "dep-1",
            generation=3,
            owner_token="content-install:dep-1:3",
        )
        self.assertEqual(result["status"], "install_failed")
        error = mark_failed.call_args.args[2]
        self.assertEqual(error.code, "content_install_lease_expired")

    @patch("app.services.content_deployment_service.get_content_deployment", return_value={"status": "validation_required"})
    @patch("app.services.content_deployment_service._materialize_workflow_v2")
    @patch("app.services.content_deployment_service._staged_target_refs_exist", return_value=True)
    @patch("app.services.content_deployment_service._manifest_asset", return_value={"payload_prefix": "payload/workflow"})
    @patch("app.services.content_deployment_service._items")
    @patch("app.services.content_deployment_service._read_json_file")
    @patch("app.services.content_deployment_service.extract_validated_content_archive")
    @patch("app.services.content_deployment_service.fetch_one")
    @patch("app.services.content_deployment_service._acquire_content_write_fence")
    @patch("app.services.content_deployment_service._load_deployment")
    def test_install_retry_reuses_persisted_staged_target_refs(
        self,
        load,
        _acquire_fence,
        fetch,
        _extract,
        read_json,
        items,
        _manifest_asset,
        _refs_exist,
        materialize_workflow,
        _get,
    ) -> None:
        refs = {
            "skill_id": "skill-target",
            "skill_version_id": "version-target",
            "skill_code": "ga_1abf081037716457cd092613",
            "unchanged": False,
        }
        item = {
            "asset_type": "workflow",
            "asset_key": "skill:ga_1abf081037716457cd092613",
            "family": "general_workflow_v2",
            "content_hash": "sha256:" + "a" * 64,
            "target_refs_json": json.dumps(refs),
        }
        items.return_value = [item]
        fetch.side_effect = [None, None]
        read_json.return_value = {"manifest_hash": "sha256:" + "b" * 64}
        with tempfile.TemporaryDirectory() as raw:
            archive = Path(raw) / "release.zip"
            archive.write_bytes(b"placeholder")
            load.return_value = {
                "status": "install_failed",
                "archive_path": str(archive),
                "manifest_hash": "sha256:" + "b" * 64,
                "target_environment_key": "hospital-a",
                "created_by": "admin-1",
                "job_generation": 1,
                "result_json": json.dumps({"preflight": {}}),
            }
            conn = MagicMock()
            conn.execute.return_value.rowcount = 1
            result = install_content_deployment(
                conn,
                "dep-1",
                maintenance_confirmed=True,
            )
        self.assertEqual(result["status"], "validation_required")
        materialize_workflow.assert_not_called()
        persisted_refs = [
            call.args[1][1]
            for call in conn.execute.call_args_list
            if "UPDATE content_deployment_items" in call.args[0]
            and "target_refs_json" in call.args[0]
        ]
        self.assertEqual(json.loads(persisted_refs[0])["skill_version_id"], "version-target")

    def test_stale_install_generation_rolls_back_without_marking_new_owner_failed(self) -> None:
        refs = {
            "skill_id": "skill-target",
            "skill_version_id": "version-target",
            "skill_code": "ga_1abf081037716457cd092613",
            "unchanged": False,
        }
        item = {
            "asset_type": "workflow",
            "asset_key": "skill:ga_1abf081037716457cd092613",
            "family": "general_workflow_v2",
            "content_hash": "sha256:" + "a" * 64,
            "target_refs_json": json.dumps(refs),
        }
        conn = MagicMock()

        def execute(sql, params=None):
            del params
            cursor = MagicMock()
            cursor.rowcount = 0 if "target_refs_json" in sql else 1
            return cursor

        conn.execute.side_effect = execute
        with tempfile.TemporaryDirectory() as raw:
            archive = Path(raw) / "release.zip"
            archive.write_bytes(b"placeholder")
            deployment = {
                "status": "install_failed",
                "archive_path": str(archive),
                "manifest_hash": "sha256:" + "b" * 64,
                "target_environment_key": "hospital-a",
                "created_by": "admin-1",
                "job_generation": 1,
                "result_json": json.dumps({"preflight": {}}),
            }
            with (
                patch("app.services.content_deployment_service._load_deployment", return_value=deployment),
                patch("app.services.content_deployment_service._acquire_content_write_fence"),
                patch("app.services.content_deployment_service.fetch_one", side_effect=[None, None]),
                patch("app.services.content_deployment_service.extract_validated_content_archive"),
                patch(
                    "app.services.content_deployment_service._read_json_file",
                    return_value={"manifest_hash": "sha256:" + "b" * 64},
                ),
                patch("app.services.content_deployment_service._items", return_value=[item]),
                patch(
                    "app.services.content_deployment_service._manifest_asset",
                    return_value={"payload_prefix": "payload/workflow"},
                ),
                patch("app.services.content_deployment_service._renew_content_install_lease_or_raise"),
                patch("app.services.content_deployment_service._staged_target_refs_exist", return_value=True),
                patch("app.services.content_deployment_service._mark_content_install_failed") as mark_failed,
                patch(
                    "app.services.content_deployment_service.get_content_deployment",
                    return_value={"status": "installing", "job_generation": 3},
                ),
            ):
                result = install_content_deployment(
                    conn,
                    "dep-1",
                    maintenance_confirmed=True,
                )

        self.assertEqual(result["job_generation"], 3)
        conn.rollback.assert_called_once_with()
        mark_failed.assert_not_called()

    @patch("app.services.skill_asset_import_service._materialize_method_package")
    def test_clinical_materialization_sets_system_visibility(self, materialize) -> None:
        materialize.return_value = {
            "skill_id": "skill-target",
            "skill_version_id": "version-target",
            "package_id": "package-target",
            "skill_code": "chart_qc_0603",
        }
        conn = _Conn()
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw) / "payload" / "clinical"
            method = root / "method"
            method.mkdir(parents=True)
            (root / "asset.json").write_text(
                json.dumps(
                    {
                        "schema_version": "yxdp2_clinical_method_asset/v1",
                        "authoring_source": "manual",
                    }
                ),
                encoding="utf-8",
            )
            (method / "skill.pkg.json").write_text("{}", encoding="utf-8")
            _materialize_clinical_method(
                conn,
                deployment_id="dep-1",
                item={"asset_key": "skill:chart_qc_0603"},
                asset={"payload_prefix": "payload/clinical"},
                staging_root=Path(raw),
                created_by="admin-1",
            )
        visibility = [
            params
            for sql, params in conn.calls
            if "UPDATE skills SET visibility_scope='system'" in sql
        ]
        self.assertEqual(visibility[0][1], "skill-target")

    @patch("app.services.kb_service.bind_existing_doc")
    def test_install_rebuilds_clinical_kb_binding_from_target_knowledge_ref(self, bind) -> None:
        bind.return_value = {"binding_id": "binding-target"}
        conn = MagicMock()
        conn.execute.return_value.rowcount = 1
        clinical_refs = {
            "skill_id": "skill-target",
            "kb_binding_dependencies": [
                {
                    "asset_key": "kb:doc-source",
                    "source_doc_id": "doc-source",
                    "binding_scope": "specific_skill",
                    "enabled": True,
                    "priority": 3,
                    "binding_role": "reference",
                }
            ],
        }
        _rebuild_clinical_method_kb_bindings(
            conn,
            deployment_id="dep-1",
            generation=2,
            owner_token="content-install:dep-1:2",
            item_refs=[
                (
                    {
                        "asset_type": "skill",
                        "asset_key": "skill:chart_qc_0603",
                        "family": "clinical_method_bundle",
                    },
                    clinical_refs,
                ),
                (
                    {
                        "asset_type": "knowledge",
                        "asset_key": "kb:doc-source",
                        "family": "uploaded_knowledge",
                    },
                    {"kb_doc_id": "doc-target"},
                ),
            ],
        )
        bind.assert_called_once_with(
            conn,
            "skill-target",
            "doc-target",
            binding_scope="specific_skill",
            enabled=True,
            priority=3,
            binding_role="reference",
        )
        self.assertEqual(clinical_refs["kb_binding_refs"][0]["target_doc_id"], "doc-target")

    def test_install_rejects_clinical_binding_without_target_knowledge_ref(self) -> None:
        with self.assertRaises(ContentReleaseError) as raised:
            _rebuild_clinical_method_kb_bindings(
                MagicMock(),
                deployment_id="dep-1",
                generation=2,
                owner_token="content-install:dep-1:2",
                item_refs=[
                    (
                        {
                            "asset_type": "skill",
                            "asset_key": "skill:chart_qc_0603",
                            "family": "clinical_method_bundle",
                        },
                        {
                            "skill_id": "skill-target",
                            "kb_binding_dependencies": [{"asset_key": "kb:missing"}],
                        },
                    )
                ],
            )
        self.assertEqual(raised.exception.code, "clinical_method_kb_dependency_missing")

    @patch("app.services.content_deployment_service.fetch_one")
    @patch("app.services.content_deployment_service._items")
    def test_post_activation_smoke_requires_system_visibility(self, items, fetch) -> None:
        items.return_value = [
            {
                "asset_type": "skill",
                "asset_key": "skill:chart_qc_0603",
                "target_refs_json": json.dumps(
                    {"skill_id": "skill-target", "skill_version_id": "version-target"}
                ),
            }
        ]
        fetch.return_value = {
            "status": "published",
            "visibility_scope": "user",
            "is_published": 1,
        }
        self.assertEqual(
            _post_activation_smoke(_Conn(), {"import_id": "dep-1"})["status"],
            "failed",
        )

    @patch("app.services.content_deployment_service._load_deployment")
    def test_reconcile_rejects_stale_generation_and_owner(self, load) -> None:
        load.return_value = {"job_generation": 2, "job_id": "owner-2", "status": "indexing"}
        self.assertEqual(
            reconcile_content_deployment(_Conn(), "dep", generation=1, owner_token="owner-1")["status"],
            "stale_generation_ignored",
        )
        self.assertEqual(
            reconcile_content_deployment(_Conn(), "dep", generation=2, owner_token="other")["status"],
            "stale_owner_ignored",
        )

    def test_workflow_materialization_preserves_authoring_and_validation_inputs(self) -> None:
        conn = _Conn()
        payload = {
            "schema_version": "yxdp2_workflow_v2_asset/v1",
            "skill": {
                "skill_name": "简洁回答生成器",
                "skill_code": "ga_portable",
                "execution_profile": "general_flexible",
            },
            "version": {
                "version_label": "v1",
                "authoring_source": "workflow_editor",
                "input_schema": {
                    "fields": [
                        {"key": "question", "required": True},
                        {"key": "tone", "required": False},
                    ]
                },
                "skill_config": {},
            },
            "editable_definition": {
                "format": "general_workflow_v2",
                "schema_version": 1,
                "nodes": [],
                "edges": [],
            },
        }
        with tempfile.TemporaryDirectory() as raw:
            with (
                patch("app.services.content_deployment_service._safe_staging_path", return_value=Path(raw) / "workflow.json"),
                patch("app.services.content_deployment_service._read_json_file", return_value=payload),
                patch("app.services.content_deployment_service.fetch_one", return_value=None),
                patch("app.services.skill_service.create_skill", return_value="skill-target"),
                patch("app.services.skill_service.create_skill_version", return_value="version-target"),
            ):
                result = _materialize_workflow_v2(
                    conn,
                    deployment_id="dep-1",
                    item={"asset_key": "skill:ga_portable"},
                    asset={"payload_prefix": "payload/workflows/ga_portable"},
                    staging_root=Path(raw),
                    created_by="admin-1",
                    managed=None,
                )
        self.assertEqual(result["validation_inputs"], {"question": "院内部署验证"})
        update_params = next(params for sql, params in conn.calls if "UPDATE skill_versions" in sql)
        self.assertEqual(update_params[2], "workflow_editor")

    @patch("app.services.content_deployment_service.get_content_deployment", return_value={"status": "validation_failed"})
    @patch("app.services.content_deployment_service.fetch_one")
    @patch("app.services.content_deployment_service._load_deployment", return_value={"status": "validation_required"})
    def test_clinical_validation_rejects_fake_sandbox(self, _load, fetch, _get) -> None:
        fetch.side_effect = [
            {
                "asset_key": "skill:chart_qc_0603",
                "family": "clinical_method_bundle",
                "status": "validation_required",
                "target_refs_json": json.dumps({"skill_version_id": "version-target"}),
            },
            {
                "sandbox_run_id": "sandbox-1",
                "skill_version_id": "version-target",
                "test_file_id": "file-1",
                "run_mode": "full",
                "passed": True,
                "response_json": json.dumps({"warnings": [], "hard_blockers": []}),
            },
        ]
        conn = _Conn()
        result = validate_content_deployment_asset(
            conn,
            "dep-1",
            asset_key="skill:chart_qc_0603",
            proof_run_id="sandbox-1",
        )
        self.assertEqual(result["status"], "validation_failed")
        params = [params for sql, params in conn.calls if "content_deployment_items" in sql][0]
        self.assertEqual(params[0], "clinical_full_sandbox_proof_fake")

    @patch("app.services.content_deployment_service.get_settings")
    def test_restore_reconciliation_rejects_unhashed_backup_receipt(self, settings) -> None:
        settings.return_value.content_environment_key = "hospital-a"
        handoff = {
            "schema_version": "yxdp2_content_restore_handoff/v1",
            "target_environment_key": "hospital-a",
            "to_backup_id": "backup-1",
            "backup_manifest_hash": "sha256:" + "a" * 64,
        }
        handoff["handoff_hash"] = _evidence_hash(handoff, "handoff_hash")
        backup = {
            "schema_version": "yxdp2_content_backup_receipt/v1",
            "status": "verified",
            "backup_id": "backup-1",
            "manifest_hash": handoff["backup_manifest_hash"],
            "target_environment_key": "hospital-a",
            "receipt_hash": "sha256:" + "0" * 64,
        }

        with self.assertRaises(ContentReleaseError) as caught:
            reconcile_content_restore_evidence(
                _Conn(),
                target_environment_key="hospital-a",
                handoff=handoff,
                backup_receipt=backup,
                restore_result={},
            )

        self.assertEqual(caught.exception.code, "restore_backup_receipt_hash_mismatch")

    @patch("app.services.content_deployment_service.get_settings")
    def test_restore_result_must_bind_handoff_and_backup_manifest(self, settings) -> None:
        settings.return_value.content_environment_key = "hospital-a"
        handoff = {
            "schema_version": "yxdp2_content_restore_handoff/v1",
            "target_environment_key": "hospital-a",
            "to_backup_id": "backup-1",
            "backup_manifest_hash": "sha256:" + "a" * 64,
        }
        handoff["handoff_hash"] = _evidence_hash(handoff, "handoff_hash")
        backup = {
            "schema_version": "yxdp2_content_backup_receipt/v1",
            "status": "verified",
            "backup_id": "backup-1",
            "manifest_hash": handoff["backup_manifest_hash"],
            "target_environment_key": "hospital-a",
        }
        backup["receipt_hash"] = _evidence_hash(backup, "receipt_hash")
        restored = {
            "schema_version": "yxdp2_restore_result/v1",
            "status": "success",
            "backup_id": "backup-1",
            "target_environment_key": "hospital-a",
            "handoff_hash": "sha256:" + "b" * 64,
            "backup_manifest_hash": backup["manifest_hash"],
        }
        restored["restore_result_hash"] = _evidence_hash(restored, "restore_result_hash")

        with self.assertRaises(ContentReleaseError) as caught:
            reconcile_content_restore_evidence(
                _Conn(),
                target_environment_key="hospital-a",
                handoff=handoff,
                backup_receipt=backup,
                restore_result=restored,
            )

        self.assertEqual(caught.exception.code, "restore_result_invalid")


if __name__ == "__main__":
    unittest.main()
