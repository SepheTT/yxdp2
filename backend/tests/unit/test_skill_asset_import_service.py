from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class _Cursor:
    def __init__(self, row=None):
        self._row = row

    def fetchone(self):
        return self._row


class _RecordingConn:
    def __init__(self):
        self.calls: list[tuple[str, tuple]] = []
        self.commits = 0

    def execute(self, query, params=()):
        self.calls.append((str(query), tuple(params)))
        return _Cursor({"ok": True})

    def commit(self):
        self.commits += 1


class _AutocommitConn:
    def __init__(self):
        self.autocommit = False
        self.calls: list[tuple[str, tuple]] = []

    def execute(self, query, params=()):
        self.calls.append((str(query), tuple(params)))
        return _Cursor()


class _ConnectionContext:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakePool:
    def __init__(self, conn):
        self.conn = conn

    def connection(self):
        return _ConnectionContext(self.conn)


def _settings(root: Path):
    return SimpleNamespace(
        skill_asset_repo_root=root,
        uploads_dir=root / "uploads",
        storage_root=root / "storage",
    )


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _write_file(root: Path, rel_path: str, payload: bytes) -> None:
    path = root / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def _write_valid_asset_package(root: Path) -> Path:
    from app.services import skill_asset_import_service as service
    from app.services.portable_method_package_contract import build_checksums_manifest

    method_manifest = {
        "schema_version": "portable-skill-package/v1",
        "export_kind": "portable_method_package",
        "pack_format": "clinical_method_bundle",
        "source_skill": {
            "skill_id": "source-skill",
            "skill_code": "demo_skill",
            "skill_name": "Demo Skill",
            "execution_profile": "medical_strict",
            "skill_kind": "package",
            "domain_engine": "clinical",
        },
        "source_version": {
            "skill_version_id": "source-version",
            "version_label": "v1",
            "method_version": "m1",
            "method_compile_hash": "sha256:method",
        },
        "method": {
            "method_type": "demo_review",
            "runtime_adapter": "clinical_case",
            "capability_type": "evaluate",
        },
        "package_hash": "sha256:method-package",
    }
    skill_md = "\n".join(
        [
            "---",
            'name: "Demo Skill"',
            'description: "Demo"',
            'execution_profile: "medical_strict"',
            'category: "general"',
            'review_type: "demo_review"',
            "---",
            "",
            "# Demo Skill",
            "",
        ]
    ).encode("utf-8")
    method_files = {
        "SKILL.md": skill_md,
        "skill.pkg.json": _json_bytes(method_manifest),
    }
    method_files["checksums.json"] = _json_bytes(build_checksums_manifest(method_files))

    asset_path = "skills/demo_skill/v1"
    files = {
        f"{asset_path}/method/{path}": payload
        for path, payload in method_files.items()
    }
    skill_checksums = build_checksums_manifest(
        {path.removeprefix(f"{asset_path}/"): payload for path, payload in files.items()}
    )
    files[f"{asset_path}/checksums.json"] = _json_bytes(skill_checksums)
    manifest = {
        "schema_version": "skill-asset-export/v1",
        "export_type": "release",
        "export_id": "export-1",
        "source_env": "prod",
        "target_env": "test",
        "created_at": "2026-05-31T00:00:00+00:00",
        "created_by": "admin",
        "package_hash": "sha256:pending",
        "skills": [
            {
                "skill_id": "source-skill",
                "skill_code": "demo_skill",
                "skill_version_id": "source-version",
                "version_label": "v1",
                "asset_path": asset_path,
                "asset_skill_hash": service._asset_skill_hash(skill_checksums),
                "external_interface_exported": False,
                "kb_docs": [],
                "data_tables": [],
                "method_package_hash": "sha256:method-package",
                "required": True,
            }
        ],
    }
    manifest["package_hash"] = service._manifest_package_hash(manifest)
    files["manifest.json"] = _json_bytes(manifest)
    files["checksums.json"] = _json_bytes(build_checksums_manifest(files))
    for rel_path, payload in files.items():
        _write_file(root, rel_path, payload)
    return root / "manifest.json"


class TestSkillAssetImportService(unittest.TestCase):
    def test_manifest_path_must_stay_under_asset_repo(self):
        from app.services import skill_asset_import_service as service

        with tempfile.TemporaryDirectory() as repo_tmp:
            with tempfile.TemporaryDirectory() as outside_tmp:
                outside = Path(outside_tmp) / "manifest.json"
                outside.write_text("{}", encoding="utf-8")
                with patch.object(service, "get_settings", return_value=_settings(Path(repo_tmp))):
                    with self.assertRaisesRegex(service.SkillAssetImportError, "manifest_path_outside_asset_repo"):
                        service._resolve_manifest_path(str(outside))

    def test_manifest_path_rejects_symlink(self):
        from app.services import skill_asset_import_service as service

        with tempfile.TemporaryDirectory() as repo_tmp:
            repo = Path(repo_tmp)
            real = repo / "real.json"
            link = repo / "manifest.json"
            real.write_text("{}", encoding="utf-8")
            try:
                link.symlink_to(real)
            except OSError:
                self.skipTest("symlink creation is not available")
            with patch.object(service, "get_settings", return_value=_settings(repo)):
                with self.assertRaisesRegex(service.SkillAssetImportError, "manifest_path_symlink_not_allowed"):
                    service._resolve_manifest_path(str(link))

    def test_manifest_path_allows_symlink_repo_root(self):
        from app.services import skill_asset_import_service as service

        with tempfile.TemporaryDirectory() as real_tmp:
            with tempfile.TemporaryDirectory() as link_parent_tmp:
                real_root = Path(real_tmp)
                link_root = Path(link_parent_tmp) / "asset-repo"
                (real_root / "manifest.json").write_text("{}", encoding="utf-8")
                try:
                    link_root.symlink_to(real_root, target_is_directory=True)
                except OSError:
                    self.skipTest("symlink creation is not available")
                with patch.object(service, "get_settings", return_value=_settings(link_root)):
                    resolved = service._resolve_manifest_path("manifest.json")

        self.assertEqual(resolved.name, "manifest.json")

    def test_root_checksum_mismatch_fails_closed(self):
        from app.services import skill_asset_import_service as service

        with tempfile.TemporaryDirectory() as repo_tmp:
            repo = Path(repo_tmp)
            manifest_path = _write_valid_asset_package(repo)
            (repo / "checksums.json").write_text('{"schema_version":"portable-package-checksums/v1","files":[]}', encoding="utf-8")
            with patch.object(service, "get_settings", return_value=_settings(repo)):
                with self.assertRaisesRegex(service.SkillAssetImportError, "package_checksum_invalid"):
                    service._load_verified_package(str(manifest_path))

    def test_preflight_summarizes_verified_package_without_writes(self):
        from app.services import skill_asset_import_service as service

        with tempfile.TemporaryDirectory() as repo_tmp:
            repo = Path(repo_tmp)
            _write_valid_asset_package(repo)
            with patch.object(service, "get_settings", return_value=_settings(repo)):
                manifest = json.loads((repo / "manifest.json").read_text(encoding="utf-8"))
                row = {
                    "import_id": "import-1",
                    "manifest_path": "manifest.json",
                    "package_hash": manifest["package_hash"],
                    "status": "pending",
                }
                with patch.object(service, "fetch_one", return_value=row):
                    with patch.object(service, "validate_portable_package_files", return_value=[]):
                        summary = service.preflight_skill_asset_import(object(), "import-1")

        self.assertTrue(summary["ok"])
        self.assertTrue(summary["dry_run"])
        self.assertEqual(summary["source_export_id"], "export-1")
        self.assertEqual(summary["skills"][0]["skill_code"], "demo_skill")
        self.assertEqual(summary["skills"][0]["kb_doc_count"], 0)

    def test_preflight_fails_closed_when_pinned_package_hash_changes(self):
        from app.services import skill_asset_import_service as service

        with tempfile.TemporaryDirectory() as repo_tmp:
            repo = Path(repo_tmp)
            _write_valid_asset_package(repo)
            row = {
                "import_id": "import-1",
                "manifest_path": "manifest.json",
                "package_hash": "sha256:old-package",
                "status": "pending",
            }
            with patch.object(service, "get_settings", return_value=_settings(repo)):
                with patch.object(service, "fetch_one", return_value=row):
                    with patch.object(service, "validate_portable_package_files", return_value=[]):
                        with self.assertRaisesRegex(service.SkillAssetImportError, "import_package_hash_mismatch"):
                            service.preflight_skill_asset_import(object(), "import-1")

    def test_mark_import_failed_autocommit_preserves_installed_checkpoint(self):
        from app.services import skill_asset_import_service as service

        conn = _AutocommitConn()
        with patch.object(service, "get_pool", return_value=_FakePool(conn)):
            with patch.object(service, "utc_now_iso", return_value="2026-05-31T00:00:00+00:00"):
                service._mark_import_failed_autocommit("import-1", "activate failed")

        self.assertFalse(conn.autocommit)
        self.assertEqual(len(conn.calls), 1)
        sql, params = conn.calls[0]
        self.assertIn("status = 'failed'", sql)
        self.assertIn("status NOT IN ('installed', 'activated')", sql)
        self.assertEqual(params[1:], ("2026-05-31T00:00:00+00:00", "import-1"))

    def test_enqueue_imported_kb_docs_creates_a_canonical_ingest_request(self):
        """Phase 3.2: asset import is a canonical ingest entry point.

        It must persist a request and deliver `doc_id + request_id`, not a bare
        doc-only job — otherwise a replayed delivery would create a second parse
        version of the same imported document.
        """
        from app.services import skill_asset_import_service as service

        conn = MagicMock()
        result = {"skills": [{"kb_docs": [{"doc_id": "doc-1"}]}]}
        row = {"doc_id": "doc-1", "index_status": "pending", "is_searchable": False, "active_job_id": None}
        with patch.object(service, "fetch_one", return_value=row):
            with patch(
                "app.services.kb_service.enqueue_canonical_ingest",
                return_value={"doc_id": "doc-1", "request_id": "dir_1", "status": "queued"},
            ) as mock_enqueue:
                warnings = service._enqueue_imported_kb_docs(conn, result)

        self.assertEqual(warnings, [])
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["doc_id"], "doc-1")
        self.assertEqual(kwargs["operation_kind"], "ensure")
        self.assertEqual(kwargs["job_action"], "asset-import")

    def test_enqueue_imported_kb_docs_skips_a_document_another_request_owns(self):
        """A document already claimed by a live request must not get a second one."""
        from app.services import skill_asset_import_service as service
        from app.services.document_ingest_request_service import IngestRequestConflict

        conn = MagicMock()
        result = {"skills": [{"kb_docs": [{"doc_id": "doc-1"}]}]}
        row = {"doc_id": "doc-1", "index_status": "pending", "is_searchable": False, "active_job_id": None}
        with patch.object(service, "fetch_one", return_value=row):
            with patch(
                "app.services.kb_service.enqueue_canonical_ingest",
                side_effect=IngestRequestConflict("doc-1", "dir_existing", "reparse"),
            ):
                warnings = service._enqueue_imported_kb_docs(conn, result)

        self.assertEqual(warnings, [])
        conn.rollback.assert_called_once()

    def test_import_kb_docs_rejects_sqlite_metadata_original_name_before_register(self):
        from app.services import skill_asset_import_service as service

        with tempfile.TemporaryDirectory() as repo_tmp:
            repo = Path(repo_tmp)
            metadata_path = "skills/demo_skill/v1/kb_docs/doc1/metadata.json"
            payload_path = "skills/demo_skill/v1/kb_docs/doc1/source.txt"
            payload = b"not sqlite, but metadata name is"
            _write_file(repo, payload_path, payload)
            package = {
                "package_root": repo,
                "files": {
                    metadata_path: _json_bytes({"original_name": "encounter.sqlite", "doc_type": "guideline"}),
                    payload_path: payload,
                },
            }
            item = {"kb_docs": [{"metadata_path": metadata_path}]}

            with patch.object(service, "register_copied_file") as mock_register:
                with patch.object(service, "create_pending_kb_document") as mock_create:
                    with self.assertRaisesRegex(service.SkillAssetImportError, "structured_runtime_file_not_document"):
                        service._import_kb_docs(MagicMock(), package=package, item=item, skill_id="skill-1", created_by="admin")

            mock_register.assert_not_called()
            mock_create.assert_not_called()

    def test_import_kb_docs_rejects_sqlite_payload_path_before_register(self):
        from app.services import skill_asset_import_service as service

        with tempfile.TemporaryDirectory() as repo_tmp:
            repo = Path(repo_tmp)
            metadata_path = "skills/demo_skill/v1/kb_docs/doc1/metadata.json"
            payload_path = "skills/demo_skill/v1/kb_docs/doc1/encounter.db"
            payload = b"SQLite format 3\x00"
            _write_file(repo, payload_path, payload)
            package = {
                "package_root": repo,
                "files": {
                    metadata_path: _json_bytes({"original_name": "encounter", "doc_type": "guideline"}),
                    payload_path: payload,
                },
            }
            item = {"kb_docs": [{"metadata_path": metadata_path}]}

            with patch.object(service, "register_copied_file") as mock_register:
                with patch.object(service, "create_pending_kb_document") as mock_create:
                    with self.assertRaisesRegex(service.SkillAssetImportError, "structured_runtime_file_not_document"):
                        service._import_kb_docs(MagicMock(), package=package, item=item, skill_id="skill-1", created_by="admin")

            mock_register.assert_not_called()
            mock_create.assert_not_called()

    def test_import_kb_docs_stages_file_and_doc_as_personal(self):
        from app.services import skill_asset_import_service as service

        with tempfile.TemporaryDirectory() as repo_tmp:
            repo = Path(repo_tmp)
            metadata_path = "skills/demo_skill/v1/kb_docs/doc1/metadata.json"
            payload_path = "skills/demo_skill/v1/kb_docs/doc1/guideline.txt"
            _write_file(repo, payload_path, b"guideline")
            package = {
                "package_root": repo,
                "files": {
                    metadata_path: _json_bytes({"original_name": "guideline.txt", "doc_type": "guideline", "kb_tier": "system"}),
                    payload_path: b"guideline",
                },
            }
            item = {"kb_docs": [{"metadata_path": metadata_path}]}

            with patch.object(service, "register_copied_file", return_value={
                "file_id": "file-1",
                "original_name": "guideline.txt",
                "visibility_scope": "user",
                "owner_user_id": "admin",
            }) as mock_register:
                with patch.object(service, "create_pending_kb_document", return_value={
                    "doc_id": "doc-1",
                    "index_status": "pending",
                    "is_searchable": False,
                }) as mock_create:
                    with patch.object(service, "bind_existing_doc"):
                        docs = service._import_kb_docs(MagicMock(), package=package, item=item, skill_id="skill-1", created_by="admin")

        self.assertEqual(docs[0]["file_id"], "file-1")
        self.assertEqual(mock_register.call_args.kwargs["visibility_scope"], "user")
        self.assertEqual(mock_create.call_args.kwargs["kb_tier"], "personal")

    def test_import_data_tables_stages_source_file_as_user(self):
        from app.services import skill_asset_import_service as service

        with tempfile.TemporaryDirectory() as repo_tmp:
            repo = Path(repo_tmp)
            metadata_path = "skills/demo_skill/v1/data_tables/table1/metadata.json"
            payload_path = "skills/demo_skill/v1/data_tables/table1/data.csv"
            payload = b"a,b\n1,2\n"
            _write_file(repo, payload_path, payload)
            package = {
                "package_root": repo,
                "files": {
                    metadata_path: _json_bytes({"original_name": "data", "table_id": "source-table"}),
                    payload_path: payload,
                },
            }
            item = {"data_tables": [{"metadata_path": metadata_path}]}

            with patch.object(service, "register_copied_file", return_value={
                "file_id": "file-data",
                "original_name": "data.csv",
                "visibility_scope": "user",
                "owner_user_id": "admin",
            }) as mock_register:
                with patch.object(service, "import_csv_as_table", return_value=[{
                    "table_id": "table-1",
                    "pg_table_name": "skill_table_1",
                    "row_count": 1,
                }]):
                    tables = service._import_data_tables(MagicMock(), package=package, item=item, skill_id="skill-1", created_by="admin")

        self.assertEqual(mock_register.call_args.kwargs["visibility_scope"], "user")
        self.assertEqual(tables[0]["source_file_id"], "file-data")

    def test_materialize_new_skill_defaults_private(self):
        from app.services import skill_asset_import_service as service

        item = {
            "asset_path": "skills/demo_skill/v1",
            "method_files": {"SKILL.md": b"# Demo Skill\n"},
            "method_manifest": {
                "source_skill": {"skill_code": "demo_skill", "skill_name": "Demo Skill"},
                "source_version": {"version_label": "v1"},
                "method": {"runtime_adapter": "clinical_case"},
            },
        }
        conn = _RecordingConn()

        with patch.object(service, "import_local_skill_package", return_value={"package_id": "package-1"}):
            with patch.object(service, "fetch_one", side_effect=[{"bundle_root_path": "/tmp/bundle"}, None]):
                with patch.object(service, "create_skill", return_value="skill-1") as mock_create_skill:
                    with patch.object(service, "create_skill_version", return_value="version-1"):
                        with patch.object(service, "_apply_portable_method_payload_to_version"):
                            with patch.object(service, "update_skill_package_materialization"):
                                result = service._materialize_method_package(
                                    conn,
                                    package={},
                                    item=item,
                                    import_id="import-1",
                                    created_by="admin",
                                )

        self.assertEqual(result["skill_id"], "skill-1")
        self.assertEqual(mock_create_skill.call_args.args[1]["visibility_scope"], "user")

    def test_import_enqueue_runs_after_activation_commit_without_failed_downgrade(self):
        from app.services import skill_asset_import_service as service

        conn = MagicMock()
        installed_result = {
            "schema_version": "skill-asset-import-result/v1",
            "ok": True,
            "activated": False,
            "skills": [{"skill_id": "skill-1", "skill_version_id": "version-1", "kb_docs": [{"doc_id": "doc-1"}]}],
            "warnings": [],
        }
        row = {
            "import_id": "import-1",
            "status": "installed",
            "created_by": "admin",
            "result_json": json.dumps(installed_result),
        }

        with patch.object(service, "_load_import_row", return_value=row):
            with patch.object(service, "activate_verified_package_version", return_value=[]):
                with patch.object(service, "_enqueue_imported_kb_docs", return_value=["imported KB enqueue failed: doc-1"]):
                    with patch.object(service, "_persist_import_result") as mock_persist:
                        result = service.import_skill_asset_import(conn, "import-1", activate=True)

        self.assertTrue(result["activated"])
        self.assertEqual(result["warnings"], ["imported KB enqueue failed: doc-1"])
        self.assertEqual(mock_persist.call_count, 2)
        self.assertGreaterEqual(conn.commit.call_count, 2)

    def test_activate_verified_package_requires_installed_import(self):
        from app.services import skill_asset_import_service as service

        with patch.object(service, "_load_import_row", return_value={"status": "pending", "result_json": None}):
            with self.assertRaisesRegex(service.SkillAssetImportError, "verified_activation_requires_installed_import"):
                service.activate_verified_package_version(
                    object(),
                    import_id="import-1",
                    skill_id="skill-1",
                    version_id="version-1",
                )

    def test_activate_verified_package_rejects_publish_restricted_skill(self):
        from app.services import skill_asset_import_service as service

        conn = _RecordingConn()
        import_row = {
            "status": "installed",
            "result_json": json.dumps({"skills": [{"skill_id": "skill-1", "skill_version_id": "version-1"}]}),
        }
        version = {
            "skill_version_id": "version-1",
            "package_id": "package-1",
            "source_type": "skill_asset_import",
            "launch_contract_json": json.dumps({"schema_version": "launch-contract/v1"}),
            "logic_notes": "",
            "runtime_mode": "default",
        }
        skill = {
            "skill_id": "skill-1",
            "skill_code": "demo_skill",
            "status": "draft",
            "execution_profile": "medical_strict",
            "publish_restricted": True,
        }

        def fake_fetch_one(conn_arg, query, params=()):
            del conn_arg, params
            if "FROM skill_asset_imports" in query:
                return import_row
            if "FROM skill_versions" in query:
                return version
            if "FROM skills" in query:
                return skill
            return None

        with patch.object(service, "fetch_one", side_effect=fake_fetch_one):
            with self.assertRaisesRegex(service.SkillAssetImportError, "verified_activation_publish_restricted"):
                service.activate_verified_package_version(
                    conn,
                    import_id="import-1",
                    skill_id="skill-1",
                    version_id="version-1",
                    activated_by="admin",
                )

        sql = "\n".join(call[0] for call in conn.calls)
        self.assertNotIn("UPDATE skill_versions SET is_published = 0", sql)

    def test_activate_verified_package_uses_internal_publish_side_effects(self):
        from app.services import skill_asset_import_service as service

        conn = _RecordingConn()
        import_row = {
            "status": "installed",
            "result_json": json.dumps({"skills": [{"skill_id": "skill-1", "skill_version_id": "version-1"}]}),
        }
        version = {
            "skill_version_id": "version-1",
            "package_id": "package-1",
            "source_type": "skill_asset_import",
            "launch_contract_json": json.dumps({"schema_version": "launch-contract/v1"}),
            "logic_notes": "",
            "runtime_mode": "default",
        }
        skill = {
            "skill_id": "skill-1",
            "skill_code": "demo_skill",
            "status": "draft",
            "execution_profile": "medical_strict",
        }

        def fake_fetch_one(conn_arg, query, params=()):
            del conn_arg, params
            if "FROM skill_asset_imports" in query:
                return import_row
            if "FROM skill_versions" in query:
                return version
            if "FROM skills" in query:
                return skill
            if "COUNT(1)" in query:
                return {"cnt": 1}
            return None

        with patch.object(service, "fetch_one", side_effect=fake_fetch_one):
            with patch("app.services.skill_snapshot_service.create_version_snapshot", return_value={}):
                with patch.object(service, "_run_external_interface_profile_publish_hook", return_value=None):
                    warnings = service.activate_verified_package_version(
                        conn,
                        import_id="import-1",
                        skill_id="skill-1",
                        version_id="version-1",
                        activated_by="admin",
                    )

        self.assertEqual(warnings, [])
        sql = "\n".join(call[0] for call in conn.calls)
        self.assertIn("UPDATE skill_versions SET is_published = 0", sql)
        self.assertIn("SET is_published = 1", sql)
        self.assertIn("UPDATE skills SET status", sql)

    def test_distribute_promotes_activated_import_resources_and_writes_idempotent_receipt(self):
        from app.services import skill_asset_import_service as service

        conn = _RecordingConn()
        previous_receipt = {"command_id": "skill_asset_distribution:import-1:system:sha256:pkg", "stale": True}
        result_json = {
            "schema_version": "skill-asset-import-result/v1",
            "ok": True,
            "import_id": "import-1",
            "package_hash": "sha256:pkg",
            "activated": True,
            "skills": [
                {
                    "skill_id": "skill-1",
                    "skill_version_id": "version-1",
                    "kb_docs": [{"doc_id": "doc-1", "file_id": "file-kb"}],
                    "data_tables": [{"table_id": "table-1", "source_file_id": "file-data"}],
                }
            ],
            "distribution_receipts": [previous_receipt],
        }
        row = {
            "import_id": "import-1",
            "status": "activated",
            "package_hash": "sha256:pkg",
            "result_json": json.dumps(result_json),
        }

        with patch.object(service, "_load_import_row", return_value=row):
            with patch.object(
                service,
                "fetch_one",
                side_effect=[{"visibility_scope": "user"}, {"owner_user_id": "admin"}],
            ):
                updated = service.distribute_skill_asset_import(
                    conn,
                    "import-1",
                    distribution_scope="system",
                    distributed_by="admin",
                )

        self.assertTrue(updated["distributed"])
        self.assertEqual(updated["distribution_scope"], "system")
        self.assertEqual(len(updated["distribution_receipts"]), 1)
        receipt = updated["distribution_receipts"][0]
        self.assertEqual(receipt["schema_version"], service.SKILL_ASSET_DISTRIBUTION_RECEIPT_SCHEMA_VERSION)
        self.assertEqual(receipt["actor_user_id"], "admin")
        self.assertEqual(receipt["skills"][0]["previous_visibility_scope"], "user")
        self.assertEqual(
            receipt["skills"][0]["data_table_owner_changes"],
            [{"table_id": "table-1", "previous_owner_user_id": "admin", "new_owner_user_id": "system"}],
        )
        sql = "\n".join(call[0] for call in conn.calls)
        self.assertIn("UPDATE skills", sql)
        self.assertIn("visibility_scope = 'system'", sql)
        self.assertIn("UPDATE kb_documents", sql)
        self.assertIn("kb_tier = 'system'", sql)
        self.assertIn("UPDATE skill_data_tables SET owner_user_id = 'system'", sql)
        self.assertIn("UPDATE files SET visibility_scope = 'system'", sql)
        self.assertGreaterEqual(conn.commits, 1)


if __name__ == "__main__":
    unittest.main()
