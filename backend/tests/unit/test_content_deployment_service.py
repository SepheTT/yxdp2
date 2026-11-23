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
    _materialize_workflow_v2,
    _post_activation_smoke,
    _release_content_write_fence_if_owned,
    _renew_content_install_lease_or_raise,
    _ui_step,
    install_content_deployment,
    reconcile_content_deployment,
    reconcile_content_restore_evidence,
    recover_stale_installing_content_deployment,
    validate_content_deployment_asset,
)
from app.services.content_release_contract import ContentReleaseError


class _Conn:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    def execute(self, sql: str, params: object = None) -> None:
        self.calls.append((sql, params))


class ContentDeploymentServiceTests(unittest.TestCase):
    def test_validation_endpoint_passes_submitting_admin_identity(self):
        from types import SimpleNamespace
        from app.api.v1 import skill_assets as api
        conn = MagicMock()
        with patch.object(api, 'validate_content_deployment_asset', return_value={'status': 'validated'}) as validate:
            api.validate_content_deployment_asset_endpoint('dep', 'skill:s',
                api.ContentDeploymentValidationRequest(proof_run_id='target-run'),
                conn=conn, current_user=SimpleNamespace(user_id='reviewing-admin'))
        validate.assert_called_once_with(conn, 'dep', asset_key='skill:s', proof_run_id='target-run',
                actor_user_id='reviewing-admin', result_correct=False, reviewed_version_id=None, reviewed_basis_hash=None)

    def test_current_release_distinguishes_recovery_and_latest_smoke(self):
        from app.services import content_deployment_service as service

        row = dict(import_id="import", target_environment_key="target", release_id="release",
                   desired_state_hash="state", status="activated")
        receipt = dict(deployment_id="import", target_environment_key="target", release_id="release",
                       desired_state_hash="state", receipt_kind="activated", smoke={"status": "pass"},
                       activated_at="2026-11-22T04:12:00+08:00")
        restored = {**receipt, "receipt_kind": "restored", "restored_at": "2026-11-22T09:34:00+08:00"}
        for evidence, changes, final_check, status in (
            (receipt, {}, "pass", "confirmed"),
            (receipt, {}, "fail", "check_failed"),
            (receipt, {"status": "activated_degraded"}, "fail", "check_failed"),
            (receipt, {"status": "activated_pending_smoke"}, "pass", "changing"),
            (restored, {}, "fail", "confirmed"),
            ({**receipt, "desired_state_hash": "another"}, {}, "pass", "unconfirmed"),
            (receipt, {"fence_active": True, "fence_environment": "target", "fence_status": "restore_required"}, "pass", "restore_required"),
            (receipt, {"fence_active": True, "fence_environment": None}, "pass", "unconfirmed"),
        ):
            with self.subTest(status=status, kind=evidence["receipt_kind"]):
                result = {"receipt": {**evidence, "receipt_hash": service._receipt_hash(evidence)}, "post_activation_smoke": {"status": final_check}}
                with patch.object(service, "fetch_all", return_value=[{**row, **changes, "result_json": result}]) as fetch:
                    actual = service.get_current_content_release(object(), "target")
                fetch.assert_called_once()
                self.assertEqual(actual["status"], status)
                self.assertEqual("release" in actual, status == "confirmed")
                if status == "confirmed":
                    self.assertEqual(actual["release"]["receipt_kind"], evidence["receipt_kind"])

    def test_current_release_refuses_missing_broken_or_duplicate_evidence(self):
        from app.services import content_deployment_service as service

        cases = [
            ([{"import_id": None}], "empty"),
            ([{"import_id": "present", "status": "activated", "result_json": {"receipt": {"receipt_hash": "broken"}}}], "unconfirmed"),
            ([{"import_id": "one"}, {"import_id": "two"}], "unconfirmed"),
        ]
        for rows, status in cases:
            with self.subTest(status=status), patch.object(service, "fetch_all", return_value=rows):
                self.assertEqual(service.get_current_content_release(object(), "target"), {
                    "target_environment_key": "target", "status": status,
                })

    def test_current_release_endpoint_requires_admin(self):
        from types import SimpleNamespace
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user, get_db
        from app.api.v1 import skill_assets as api

        app = FastAPI()
        app.include_router(api.router)
        app.dependency_overrides[get_db] = lambda: object()
        client = TestClient(app)
        url = "/skill-assets/content-environment/current-release"
        self.assertEqual(client.get(url).status_code, 401)
        for role in ("viewer", "member", "admin"):
            app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(role=role)
            with patch.object(api, "get_current_content_release", return_value={"status": "empty"}) as read:
                response = client.get(url)
            self.assertEqual(response.status_code, 200 if role == "admin" else 403)
            if role == "admin":
                self.assertEqual(response.headers["Cache-Control"], "private, no-store")
                read.assert_called_once()
            else:
                read.assert_not_called()

    def test_rollback_requires_this_deployment_generation_and_actual_publication(self):
        from app.services import content_deployment_service as service
        row = dict(import_id='current', job_generation=2, result_json='{}')
        before = [dict(skill_version_id='previous', version_label='v1')]
        owned = dict(stage='published', deployment_id='current', generation=2, before=before, after='new')
        cases = [
            (owned, False, True),
            ({**owned, 'deployment_id': 'older-deployment'}, False, False),
            ({**owned, 'generation': 1}, False, False),
            ({k: v for k, v in owned.items() if k != 'deployment_id'}, False, False),
            ({**owned, 'after': 'another-version'}, False, False),
            (owned, True, False),
        ]
        for publication, unchanged, should_rollback in cases:
            with self.subTest(publication=publication, unchanged=unchanged):
                item = dict(asset_key='skill:s', family='general_skill', target_refs_json=json.dumps(dict(
                    skill_id='s', skill_version_id='new', publication=publication, unchanged=unchanged)))
                with patch.object(service, '_items', return_value=[item]), \
                     patch.object(service, '_restore_replacements'), \
                     patch.object(service, 'fetch_all', return_value=[dict(skill_version_id='previous')]), \
                     patch.object(service, '_published_versions', return_value=before), \
                     patch('app.services.skill_service.rollback_skill') as rollback:
                    service._rollback_general_publications(MagicMock(), row)
                self.assertEqual(rollback.call_count, int(should_rollback))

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
                "import_id": "dep-1",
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
                "import_id": "dep-1",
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
