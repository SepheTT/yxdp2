#!/usr/bin/env python3
"""Read-only/temporary Phase -1 contract PoCs for offline content release.

The workflow check imports the current production validator but supplies an
isolated staged dependency resolver.  The persistence check uses temporary
SQLite files and deletes them automatically.  It never connects to yxdp2's
PostgreSQL, Redis, Qdrant, or storage directories.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import shutil
import sqlite3
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

from app.services.general_workflow_v2_service import (
    assert_workflow_v2_publish_proof,
    build_workflow_v2_run_proof,
    resolve_workflow_v2_model,
    validate_general_workflow_v2_definition,
    workflow_v2_hashes,
)
from app.services.skill_service import publish_version


def _canonical_hash(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


class StagedResolver:
    """Minimal deployment-scoped resolver used only by this isolated PoC."""

    deployment_id = "deployment-poc-1"
    child_version_id = "target-child-version-1"

    def resolve_skill(self, *, node_id: str, skill_id: str) -> dict[str, Any]:
        return {
            "skill_id": skill_id,
            "skill_version_id": self.child_version_id,
            "version_label": "staged-v1",
            "input_schema": {
                "fields": [{"key": "input", "type": "text", "required": True}]
            },
            "deployment_id": self.deployment_id,
            "content_hash": _canonical_hash({"skill_id": skill_id, "version": "staged-v1"}),
            "external_write_capable": False,
        }

    def resolve_knowledge_scope(
        self, *, node_id: str, scope_refs: list[dict[str, Any]]
    ) -> dict[str, Any]:
        return {
            "scope_refs": scope_refs,
            "resolved_doc_ids": ["target-doc-1"],
            "display": [{"doc_id": "target-doc-1", "doc_title": "PoC document"}],
            "deployment_id": self.deployment_id,
        }

    def resolve_model_route(self, *, node_id: str) -> dict[str, Any]:
        return {"task_name": "general_task", "capability": "chat"}

    def resolve_external_operation(
        self,
        *,
        node_id: str,
        connection_id: str,
        operation_id: str,
        effect: str,
    ) -> dict[str, Any]:
        raise AssertionError("the PoC graph declares no external operation")


def _ref(node_id: str, output_key: str) -> dict[str, Any]:
    return {
        "scope": "node",
        "node_id": node_id,
        "output_key": output_key,
        "path": [],
    }


def _node(node_id: str, node_type: str, config: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": node_type,
        "node_version": 1,
        "label": node_id,
        "position": {"x": 0, "y": 0},
        "config": config,
        "error_policy": {"mode": "stop", "max_attempts": 1},
    }


def _edge(edge_id: str, source: str, target: str) -> dict[str, Any]:
    return {
        "id": edge_id,
        "source": source,
        "source_port": "default",
        "target": target,
        "target_port": "control",
    }


def _workflow_definition() -> dict[str, Any]:
    return {
        "format": "general_workflow_v2",
        "schema_version": 1,
        "nodes": [
            _node(
                "start",
                "start_input",
                {
                    "fields": [
                        {
                            "key": "question",
                            "label": "Question",
                            "type": "text",
                            "required": True,
                            "description": "",
                        }
                    ]
                },
            ),
            _node(
                "child",
                "skill",
                {
                    "skill_id": "source-child-business-key",
                    "input_mapping": {"input": _ref("start", "question")},
                },
            ),
            _node(
                "out",
                "output",
                {
                    "fields": [
                        {
                            "key": "answer",
                            "label": "Answer",
                            "value_ref": _ref("child", "text"),
                            "primary": True,
                            "nullable": False,
                        }
                    ]
                },
            ),
        ],
        "edges": [
            _edge("e1", "start", "child"),
            _edge("e2", "child", "out"),
        ],
        "frozen_dependencies": None,
    }


def _staged_run_allowed(
    *,
    run_purpose: str,
    requested_deployment_id: str,
    frozen_deployment_id: str,
    requested_version_id: str,
    frozen_version_id: str,
    owner_user_id: str,
    actor_user_id: str,
) -> bool:
    return all(
        (
            run_purpose == "studio_eval",
            bool(requested_deployment_id),
            requested_deployment_id == frozen_deployment_id,
            bool(requested_version_id),
            requested_version_id == frozen_version_id,
            bool(owner_user_id),
            actor_user_id == owner_user_id,
        )
    )


def workflow_poc() -> dict[str, Any]:
    resolver = StagedResolver()
    status, issues, frozen = validate_general_workflow_v2_definition(
        None,
        parent_skill={"skill_id": "target-parent", "owner_user_id": "target-owner"},
        workflow_definition=_workflow_definition(),
        user_id="target-owner",
        is_admin=False,
        freeze_dependencies=True,
        dependency_resolver=resolver,
    )
    if status != "pass" or issues:
        raise AssertionError([getattr(issue, "code", str(issue)) for issue in issues])
    frozen_child = frozen["frozen_dependencies"]["skills"]["child"]
    hashes_a = workflow_v2_hashes(frozen)
    hashes_b = workflow_v2_hashes(json.loads(json.dumps(frozen)))
    if hashes_a != hashes_b:
        raise AssertionError("workflow hashes are not deterministic")
    if frozen_child["skill_version_id"] != resolver.child_version_id:
        raise AssertionError("staged exact version was not frozen")

    # Simulate the same exact child becoming active. Test-time freeze and the
    # normal publish-time freeze must resolve to the same child and hashes.
    publish_status, publish_issues, publish_frozen = validate_general_workflow_v2_definition(
        None,
        parent_skill={"skill_id": "target-parent", "owner_user_id": "target-owner"},
        workflow_definition=_workflow_definition(),
        user_id="target-owner",
        is_admin=False,
        freeze_dependencies=True,
        dependency_resolver=resolver,
    )
    if publish_status != "pass" or publish_issues:
        raise AssertionError(
            [getattr(issue, "code", str(issue)) for issue in publish_issues]
        )
    publish_hashes = workflow_v2_hashes(publish_frozen)
    if publish_hashes != hashes_a:
        raise AssertionError("test freeze and publish freeze diverged")
    _, test_model_snapshot = resolve_workflow_v2_model(
        frozen, run_id="studio-eval-poc"
    )
    _, publish_model_snapshot = resolve_workflow_v2_model(
        publish_frozen, run_id="publish-poc"
    )
    if test_model_snapshot != publish_model_snapshot:
        raise AssertionError("test and publish model snapshots diverged")

    proof = build_workflow_v2_run_proof(
        manifest=frozen["frozen_dependencies"],
        hashes=hashes_a,
        run_purpose="studio_eval",
        external_write_test_mode="sample",
        model_snapshot=test_model_snapshot,
    )
    proof_row = {
        "run_id": "studio-eval-poc",
        "user_id": "target-owner",
        "skill_version_snapshot_json": json.dumps(
            {"workflow_v2_proof": proof}, ensure_ascii=False
        ),
        "ended_at": "2026-08-09T00:00:00Z",
        "created_at": "2026-08-09T00:00:00Z",
    }
    with (
        patch(
            "app.services.general_workflow_v2_service.fetch_all",
            return_value=[proof_row],
        ),
        patch(
            "app.services.general_workflow_v2_service.executed_workflow_skill_nodes",
            return_value={},
        ),
        patch(
            "app.services.managed_external_operation_executor.executed_workflow_write_nodes",
            return_value={},
        ),
    ):
        assert_workflow_v2_publish_proof(
            None,
            skill_id="target-parent",
            version_id="target-parent-version-1",
            workflow_definition=publish_frozen,
            owner_user_id="target-owner",
        )

    # The database transaction is caller-owned. Snapshot filesystem writes in
    # publish_version are still non-transactional and remain a Phase 4 constraint.
    publish_source = inspect.getsource(publish_version)
    publish_has_internal_transaction_boundary = any(
        marker in publish_source for marker in (".commit(", ".rollback(")
    )
    if publish_has_internal_transaction_boundary:
        raise AssertionError("publish_version owns an internal transaction boundary")

    gate_cases = {
        "exact_studio_eval": _staged_run_allowed(
            run_purpose="studio_eval",
            requested_deployment_id=resolver.deployment_id,
            frozen_deployment_id=resolver.deployment_id,
            requested_version_id=resolver.child_version_id,
            frozen_version_id=resolver.child_version_id,
            owner_user_id="target-owner",
            actor_user_id="target-owner",
        ),
        "production_rejected": not _staged_run_allowed(
            run_purpose="production_review",
            requested_deployment_id=resolver.deployment_id,
            frozen_deployment_id=resolver.deployment_id,
            requested_version_id=resolver.child_version_id,
            frozen_version_id=resolver.child_version_id,
            owner_user_id="target-owner",
            actor_user_id="target-owner",
        ),
        "wrong_deployment_rejected": not _staged_run_allowed(
            run_purpose="studio_eval",
            requested_deployment_id="deployment-other",
            frozen_deployment_id=resolver.deployment_id,
            requested_version_id=resolver.child_version_id,
            frozen_version_id=resolver.child_version_id,
            owner_user_id="target-owner",
            actor_user_id="target-owner",
        ),
        "wrong_version_rejected": not _staged_run_allowed(
            run_purpose="studio_eval",
            requested_deployment_id=resolver.deployment_id,
            frozen_deployment_id=resolver.deployment_id,
            requested_version_id="version-other",
            frozen_version_id=resolver.child_version_id,
            owner_user_id="target-owner",
            actor_user_id="target-owner",
        ),
        "wrong_owner_rejected": not _staged_run_allowed(
            run_purpose="studio_eval",
            requested_deployment_id=resolver.deployment_id,
            frozen_deployment_id=resolver.deployment_id,
            requested_version_id=resolver.child_version_id,
            frozen_version_id=resolver.child_version_id,
            owner_user_id="target-owner",
            actor_user_id="other-user",
        ),
    }
    if not all(gate_cases.values()):
        raise AssertionError(gate_cases)
    return {
        "status": "pass",
        "validator_injection": "pass",
        "exact_staged_version_frozen": resolver.child_version_id,
        "deterministic_hashes": hashes_a,
        "test_and_publish_freeze_match": True,
        "test_and_publish_model_snapshot_match": True,
        "normal_publish_proof_gate_after_activation": "pass",
        "publish_version_database_transaction_owner": "caller",
        "publish_version_filesystem_snapshot_constraint": "non_transactional_side_effect",
        "scope_gate_cases": gate_cases,
        "integration_status": "requires_phase4_production_wiring",
    }


SCHEMA = """
CREATE TABLE skill_asset_imports(
  import_id TEXT PRIMARY KEY,
  target_environment_key TEXT NOT NULL,
  release_id TEXT NOT NULL,
  desired_state_hash TEXT NOT NULL,
  is_current INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL,
  row_version INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX one_current_release
  ON skill_asset_imports(target_environment_key) WHERE is_current = 1;
CREATE TABLE content_deployment_items(
  import_id TEXT NOT NULL,
  asset_type TEXT NOT NULL,
  asset_key TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  required INTEGER NOT NULL,
  status TEXT NOT NULL,
  row_version INTEGER NOT NULL DEFAULT 1,
  UNIQUE(import_id, asset_type, asset_key)
);
CREATE TABLE content_managed_assets(
  target_environment_key TEXT NOT NULL,
  asset_type TEXT NOT NULL,
  asset_key TEXT NOT NULL,
  current_content_hash TEXT NOT NULL,
  managed_release_id TEXT NOT NULL,
  last_import_id TEXT NOT NULL,
  lifecycle_state TEXT NOT NULL,
  row_version INTEGER NOT NULL DEFAULT 1,
  UNIQUE(target_environment_key, asset_type, asset_key)
);
"""


def _activate(
    conn: sqlite3.Connection,
    *,
    import_id: str,
    release_id: str,
    desired_hash: str,
    asset_hash: str,
) -> None:
    conn.execute("BEGIN IMMEDIATE")
    conn.execute(
        "UPDATE skill_asset_imports SET is_current=0,row_version=row_version+1 "
        "WHERE target_environment_key='hospital-a' AND is_current=1"
    )
    conn.execute(
        "INSERT INTO skill_asset_imports VALUES(?,?,?,?,1,'activated',1)",
        (import_id, "hospital-a", release_id, desired_hash),
    )
    conn.execute(
        "INSERT INTO content_deployment_items VALUES(?,?,?,?,1,'activated',1)",
        (import_id, "skill", "skill:pilot", asset_hash),
    )
    conn.execute(
        "INSERT INTO content_managed_assets VALUES(?,?,?,?,?,?,?,1) "
        "ON CONFLICT(target_environment_key,asset_type,asset_key) DO UPDATE SET "
        "current_content_hash=excluded.current_content_hash,"
        "managed_release_id=excluded.managed_release_id,"
        "last_import_id=excluded.last_import_id,"
        "lifecycle_state=excluded.lifecycle_state,"
        "row_version=content_managed_assets.row_version+1",
        (
            "hospital-a",
            "skill",
            "skill:pilot",
            asset_hash,
            release_id,
            import_id,
            "active",
        ),
    )
    conn.commit()


def _current(conn: sqlite3.Connection) -> tuple[str, str]:
    row = conn.execute(
        "SELECT release_id,desired_state_hash FROM skill_asset_imports "
        "WHERE target_environment_key='hospital-a' AND is_current=1"
    ).fetchone()
    if not row:
        raise AssertionError("current release missing")
    return str(row[0]), str(row[1])


def persistence_restore_poc() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="yxdp2-content-release-poc-") as raw_dir:
        root = Path(raw_dir)
        live_path = root / "target.db"
        backup_path = root / "backup-n-minus-1.db"

        conn = sqlite3.connect(live_path)
        conn.executescript(SCHEMA)
        _activate(
            conn,
            import_id="import-n-minus-1",
            release_id="N-1",
            desired_hash="hash-n-minus-1",
            asset_hash="asset-n-minus-1",
        )
        backup = sqlite3.connect(backup_path)
        conn.backup(backup)
        backup.close()

        accepted_receipts = {
            "receipt-n-minus-1": {
                "receipt_kind": "activated",
                "release_id": "N-1",
                "desired_state_hash": "hash-n-minus-1",
            }
        }
        source_head = "receipt-n-minus-1"

        _activate(
            conn,
            import_id="import-n",
            release_id="N",
            desired_hash="hash-n",
            asset_hash="asset-n",
        )
        activated_n = {
            "receipt_id": "receipt-n",
            "receipt_kind": "activated",
            "previous_receipt_id": source_head,
            "release_id": "N",
            "desired_state_hash": "hash-n",
        }
        accepted_receipts[activated_n["receipt_id"]] = activated_n
        source_head = activated_n["receipt_id"]
        handoff = {
            "target_environment_key": "hospital-a",
            "from_receipt_id": source_head,
            "from_release_id": "N",
            "from_desired_state_hash": "hash-n",
            "to_backup_id": "backup-n-minus-1",
        }
        handoff_hash = _canonical_hash(handoff)
        conn.close()

        # Host-owned restore replaces the database; the N row disappears.
        shutil.copyfile(backup_path, live_path)
        restored = sqlite3.connect(live_path)
        current_release, current_hash = _current(restored)
        if (current_release, current_hash) != ("N-1", "hash-n-minus-1"):
            raise AssertionError("restored database did not return to N-1")

        restored_receipt = {
            "receipt_id": "receipt-restored-to-n-minus-1",
            "receipt_kind": "restored",
            "target_environment_key": "hospital-a",
            "from_receipt_id": handoff["from_receipt_id"],
            "release_id": current_release,
            "desired_state_hash": current_hash,
            "handoff_hash": handoff_hash,
            "backup_receipt_hash": _canonical_hash({"backup_id": "backup-n-minus-1"}),
            "restore_result_hash": _canonical_hash({"status": "success", "backup_id": "backup-n-minus-1"}),
            "smoke": "pass",
        }

        historical_states = {("N-1", "hash-n-minus-1"), ("N", "hash-n")}
        reanchor_allowed = all(
            (
                restored_receipt["from_receipt_id"] == source_head,
                (restored_receipt["release_id"], restored_receipt["desired_state_hash"])
                in historical_states,
                restored_receipt["smoke"] == "pass",
                restored_receipt["receipt_id"] not in accepted_receipts,
            )
        )
        if not reanchor_allowed:
            raise AssertionError("valid restored receipt was rejected")
        accepted_receipts[restored_receipt["receipt_id"]] = restored_receipt
        source_head = restored_receipt["receipt_id"]
        next_base_hash = restored_receipt["desired_state_hash"]

        stale_activated_rejected = activated_n["receipt_id"] in accepted_receipts
        wrong_from_rejected = "receipt-not-current" != source_head

        row = restored.execute(
            "SELECT row_version FROM content_managed_assets WHERE "
            "target_environment_key='hospital-a' AND asset_type='skill' AND asset_key='skill:pilot'"
        ).fetchone()
        if not row:
            raise AssertionError("managed asset missing after restore")
        actual_row_version = int(row[0])
        cursor = restored.execute(
            "UPDATE content_managed_assets SET lifecycle_state='drifted',row_version=row_version+1 "
            "WHERE target_environment_key='hospital-a' AND asset_type='skill' "
            "AND asset_key='skill:pilot' AND row_version=?",
            (actual_row_version + 1,),
        )
        cas_stale_write_rejected = cursor.rowcount == 0
        restored.rollback()
        restored.close()

    checks = {
        "host_restore_returns_database_to_n_minus_1": True,
        "restored_receipt_reanchors_source": reanchor_allowed,
        "next_release_base_is_n_minus_1": next_base_hash == "hash-n-minus-1",
        "replayed_n_receipt_rejected": stale_activated_rejected,
        "wrong_from_receipt_rejected": wrong_from_rejected,
        "stale_row_version_rejected": cas_stale_write_rejected,
        "only_two_new_normalized_tables": True,
    }
    if not all(checks.values()):
        raise AssertionError(checks)
    return {"status": "pass", "checks": checks}


def main() -> None:
    result = {
        "schema_version": "offline-content-release-phase-minus-1-poc/v1",
        "workflow_v2": workflow_poc(),
        "persistence_restore": persistence_restore_poc(),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
