from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class _PortableExport:
    package_hash = "sha256:method"
    files = {
        "SKILL.md": b"# Demo\n",
        "skill.pkg.json": b'{"schema_version":"portable-skill-package/v1"}',
    }


class _Cursor:
    def __init__(self, rows=None, description=None):
        self._rows = rows or []
        self.description = description or []

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


class _Desc:
    def __init__(self, name: str):
        self.name = name


class _TableConn:
    def __init__(self):
        self.queries: list[str] = []

    def execute(self, query, params=()):
        self.queries.append(str(query))
        if "LIMIT 0" in str(query):
            return _Cursor(description=[_Desc("name"), _Desc("value")])
        return _Cursor(rows=[
            {"name": "b", "value": "2"},
            {"name": "a", "value": "1"},
        ])


class _RecordingConn:
    def __init__(self):
        self.calls: list[tuple[str, tuple]] = []
        self.commit_count = 0

    def execute(self, query, params=()):
        self.calls.append((str(query), tuple(params)))
        return _Cursor()

    def commit(self):
        self.commit_count += 1


class _RollbackRecordingConn(_RecordingConn):
    def __init__(self):
        super().__init__()
        self.rollback_count = 0

    def rollback(self):
        self.rollback_count += 1


class _CommitFailingConn(_RollbackRecordingConn):
    def commit(self):
        raise RuntimeError("commit failed")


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


def _settings(root: Path, *, max_file_bytes: int = 50 * 1024 * 1024):
    return SimpleNamespace(
        storage_root=root,
        skill_asset_repo_root=root,
        skill_asset_max_file_bytes=max_file_bytes,
        skill_asset_max_total_bytes=500 * 1024 * 1024,
        skill_asset_max_file_count=2000,
    )


class TestSkillAssetExportService(unittest.TestCase):
    def test_data_table_csv_bytes_sorts_by_all_columns_and_quotes_identifiers(self):
        from app.services.skill_asset_export_service import _data_table_csv_bytes

        conn = _TableConn()
        payload, columns, row_count = _data_table_csv_bytes(
            conn,
            {"pg_table_name": 'sdt_demo"table', "column_names": []},
        )

        self.assertEqual(columns, ["name", "value"])
        self.assertEqual(row_count, 2)
        self.assertEqual(payload.decode("utf-8"), "name,value\r\nb,2\r\na,1\r\n")
        self.assertIn('SELECT * FROM "sdt_demo""table" ORDER BY "name", "value"', conn.queries[-1])

    def test_build_payload_includes_manifest_hash_asset_hash_and_admin_only_fields(self):
        from app.services import skill_asset_export_service as service

        portable_calls: list[str] = []

        def fake_portable_export(conn, *, skill_id, version_id, exported_at=None):
            del conn, skill_id, version_id
            portable_calls.append(exported_at)
            exported_at_payload = json.dumps({"exported_at": exported_at}, sort_keys=True).encode("utf-8")
            return SimpleNamespace(
                package_hash=f"sha256:{exported_at}",
                files={
                    "SKILL.md": b"# Demo\n",
                    "skill.pkg.json": exported_at_payload,
                },
            )

        export_row = {
            "export_id": "export-1",
            "export_type": "release",
            "source_env": "dev",
            "target_env": "test",
            "status": "draft",
            "strict": True,
            "created_at": "2026-05-31T00:00:00+00:00",
            "created_by": "admin",
            "items_json": json.dumps([{"skill_id": "skill-1", "skill_version_id": "version-1"}]),
        }
        skill_row = {
            "skill_id": "skill-1",
            "skill_code": "demo_skill",
            "skill_version_id": "version-1",
            "version_label": "v1",
            "is_published": 1,
            "snapshot_digest": "sha256:snapshot",
        }
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(service, "get_settings", return_value=_settings(Path(tmp))):
                with patch.object(service, "_load_export_row", return_value=export_row):
                    with patch.object(service, "_load_skill_version_for_item", return_value=skill_row):
                        with patch.object(service, "export_portable_method_package", side_effect=fake_portable_export):
                            with patch.object(service, "_is_externally_exposed", return_value=False):
                                with patch.object(service, "_external_interface_for_version", return_value={"interface_json": {"schema_version": "external-interface/v1"}}):
                                    with patch.object(service, "_load_kb_docs", return_value=([], [])):
                                        with patch.object(service, "_load_data_tables", return_value=[]):
                                            payload = service.build_skill_asset_export_payload(object(), "export-1")
                                            second_payload = service.build_skill_asset_export_payload(object(), "export-1")

        manifest = payload["manifest"]
        self.assertEqual(manifest["schema_version"], "skill-asset-export/v1")
        self.assertEqual(manifest["package_hash"][:7], "sha256:")
        skill = manifest["skills"][0]
        self.assertEqual(skill["asset_skill_hash"][:7], "sha256:")
        self.assertIn("manifest.json", payload["files"])
        self.assertIn("checksums.json", payload["files"])
        self.assertIn("skills/demo_skill/v1/external_interface.json", payload["files"])
        self.assertEqual(portable_calls, ["2026-05-31T00:00:00+00:00", "2026-05-31T00:00:00+00:00"])
        self.assertEqual(manifest["package_hash"], second_payload["manifest"]["package_hash"])
        self.assertEqual(skill["asset_skill_hash"], second_payload["manifest"]["skills"][0]["asset_skill_hash"])

    def test_export_writes_asset_tree_and_updates_export_row(self):
        from app.services import skill_asset_export_service as service

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            conn = _RecordingConn()
            payload = {
                "export": {"export_type": "release"},
                "manifest": {"package_hash": "sha256:manifest"},
                "summary": {"file_count": 2, "total_size_bytes": 5, "skill_count": 1},
                "files": {
                    "manifest.json": b"{}",
                    "checksums.json": b"{}",
                    "skills/demo/v1/method/SKILL.md": b"# Demo",
                },
            }
            with patch.object(service, "get_settings", return_value=_settings(root)):
                with patch.object(service, "build_skill_asset_export_payload", return_value=payload):
                    result = service.export_skill_asset_export(conn, "export-1")

            manifest_path = root / "releases" / "export-1" / "manifest.json"
            self.assertTrue(manifest_path.exists())
            self.assertEqual(result["manifest_path"], str(manifest_path))
            self.assertTrue(any("pg_advisory_xact_lock" in call[0] for call in conn.calls))
            self.assertFalse(any("pg_advisory_unlock" in call[0] for call in conn.calls))
            self.assertEqual(conn.commit_count, 1)
            update_calls = [call for call in conn.calls if "UPDATE skill_asset_exports" in call[0]]
            self.assertTrue(update_calls)
            self.assertIn("exported", update_calls[0][0])

    def test_mark_export_failed_autocommit_uses_real_guard_and_restores_autocommit(self):
        from app.services import skill_asset_export_service as service

        conn = _AutocommitConn()
        with patch.object(service, "get_pool", return_value=_FakePool(conn)):
            with patch.object(service, "utc_now_iso", return_value="2026-05-31T00:00:00+00:00"):
                service._mark_export_failed_autocommit("export-1", "late failure")

        self.assertFalse(conn.autocommit)
        self.assertEqual(len(conn.calls), 1)
        sql, params = conn.calls[0]
        self.assertIn("status = 'failed'", sql)
        self.assertIn("status <> 'exported'", sql)
        self.assertEqual(params, ("late failure", "2026-05-31T00:00:00+00:00", "export-1"))

    def test_write_payload_files_rejects_path_escape(self):
        from app.services import skill_asset_export_service as service

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(service.SkillAssetExportError, "unsafe_asset_path"):
                service._write_payload_files(Path(tmp), {"../escape.txt": b"nope"})

            with self.assertRaisesRegex(service.SkillAssetExportError, "unsafe_asset_path"):
                service._write_payload_files(Path(tmp), {"/tmp/escape.txt": b"nope"})

    def test_kb_local_path_must_stay_under_storage_root(self):
        from app.services import skill_asset_export_service as service

        with tempfile.TemporaryDirectory() as storage_tmp:
            with tempfile.TemporaryDirectory() as outside_tmp:
                outside = Path(outside_tmp) / "secret.pdf"
                outside.write_bytes(b"secret")
                with patch.object(service, "get_settings", return_value=_settings(Path(storage_tmp))):
                    with patch.object(service, "require_local_path", return_value=outside):
                        with self.assertRaisesRegex(service.SkillAssetExportError, "kb_source_path_outside_storage"):
                            service._storage_scoped_local_path({"doc_id": "doc-1"})

    def test_load_skill_version_rejects_unpublished_version(self):
        from app.services import skill_asset_export_service as service

        row = {"skill_id": "skill-1", "skill_version_id": "version-1", "is_published": False}
        with patch.object(service, "fetch_one", return_value=row):
            with self.assertRaisesRegex(service.SkillAssetExportError, "skill_version_not_published"):
                service._load_skill_version_for_item(object(), skill_id="skill-1", version_id="version-1")

    def test_exposed_skill_without_external_interface_fails_closed(self):
        from app.services import skill_asset_export_service as service

        skill_row = {
            "skill_id": "skill-1",
            "skill_code": "demo_skill",
            "skill_version_id": "version-1",
            "version_label": "v1",
            "snapshot_digest": "sha256:snapshot",
        }
        with patch.object(service, "export_portable_method_package", return_value=_PortableExport()):
            with patch.object(service, "_is_externally_exposed", return_value=True):
                with patch.object(service, "_external_interface_for_version", return_value=None):
                    with self.assertRaisesRegex(service.SkillAssetExportError, "external_interface_missing_for_exposed_skill"):
                        service._build_skill_asset_files(
                            object(),
                            skill_row=skill_row,
                            export_created_at="2026-05-31T00:00:00+00:00",
                            required=True,
                            total={"bytes": 0, "count": 0},
                        )

    def test_add_file_rejects_size_cap_and_duplicate_path(self):
        from app.services import skill_asset_export_service as service

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(service, "get_settings", return_value=_settings(Path(tmp), max_file_bytes=1)):
                with self.assertRaisesRegex(service.SkillAssetExportError, "skill_asset_file_too_large"):
                    service._add_file({}, "large.bin", b"xx", total={"bytes": 0, "count": 0})

            with patch.object(service, "get_settings", return_value=_settings(Path(tmp))):
                with self.assertRaisesRegex(service.SkillAssetExportError, "duplicate_asset_path"):
                    service._add_file({"dup.bin": b"a"}, "dup.bin", b"b", total={"bytes": 0, "count": 0})

    def test_build_skill_files_rejects_missing_kb_source_file(self):
        from app.services import skill_asset_export_service as service

        skill_row = {
            "skill_id": "skill-1",
            "skill_code": "demo_skill",
            "skill_version_id": "version-1",
            "version_label": "v1",
            "snapshot_digest": "sha256:snapshot",
        }
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.pdf"
            with patch.object(service, "get_settings", return_value=_settings(Path(tmp))):
                with patch.object(service, "export_portable_method_package", return_value=_PortableExport()):
                    with patch.object(service, "_is_externally_exposed", return_value=False):
                        with patch.object(service, "_external_interface_for_version", return_value=None):
                            with patch.object(service, "_load_kb_docs", return_value=([{"doc_id": "doc-1", "original_name": "missing.pdf"}], [])):
                                with patch.object(service, "_storage_scoped_local_path", return_value=missing):
                                    with self.assertRaisesRegex(service.SkillAssetExportError, "kb_source_file_missing"):
                                        service._build_skill_asset_files(
                                            object(),
                                            skill_row=skill_row,
                                            export_created_at="2026-05-31T00:00:00+00:00",
                                            required=True,
                                            total={"bytes": 0, "count": 0},
                                        )

    def test_create_export_rejects_duplicate_skill_version_before_insert(self):
        from app.services import skill_asset_export_service as service

        skill_row = {
            "skill_id": "skill-1",
            "skill_code": "demo_skill",
            "skill_version_id": "version-1",
            "version_label": "v1",
            "is_published": True,
            "snapshot_digest": "sha256:snapshot",
        }
        conn = _RecordingConn()
        with patch.object(service, "_load_skill_version_for_item", return_value=skill_row):
            with self.assertRaisesRegex(service.SkillAssetExportError, "duplicate_skill_version_in_export"):
                service.create_skill_asset_export(
                    conn,
                    export_type="backup",
                    source_env="prod",
                    target_env=None,
                    strict=True,
                    items=[
                        {"skill_id": "skill-1", "skill_version_id": "version-1"},
                        {"skill_id": "skill-1", "skill_version_id": "version-1"},
                    ],
                    created_by="admin",
                )
        self.assertFalse(any("INSERT INTO skill_asset_exports" in call[0] for call in conn.calls))

    def test_export_failure_rolls_back_and_persists_failed_status_outside_current_tx(self):
        from app.services import skill_asset_export_service as service

        conn = _RollbackRecordingConn()
        persisted: list[tuple[str, str]] = []

        with patch.object(service, "build_skill_asset_export_payload", side_effect=service.SkillAssetExportError("boom")):
            with patch.object(service, "_mark_export_failed_autocommit", side_effect=lambda export_id, error_text: persisted.append((export_id, error_text))):
                with self.assertRaisesRegex(service.SkillAssetExportError, "boom"):
                    service.export_skill_asset_export(conn, "export-1")

        self.assertEqual(conn.rollback_count, 1)
        self.assertEqual(persisted, [("export-1", "boom")])

    def test_export_commit_failure_persists_failed_status_for_observable_retry(self):
        from app.services import skill_asset_export_service as service

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            conn = _CommitFailingConn()
            payload = {
                "export": {"export_type": "release"},
                "manifest": {"package_hash": "sha256:manifest", "skills": []},
                "summary": {"file_count": 2, "total_size_bytes": 5, "skill_count": 0},
                "files": {"manifest.json": b"{}", "checksums.json": b"{}"},
            }
            persisted: list[tuple[str, str]] = []
            with patch.object(service, "get_settings", return_value=_settings(root)):
                with patch.object(service, "build_skill_asset_export_payload", return_value=payload):
                    with patch.object(service, "_mark_export_failed_autocommit", side_effect=lambda export_id, error_text: persisted.append((export_id, error_text))):
                        with self.assertRaisesRegex(RuntimeError, "commit failed"):
                            service.export_skill_asset_export(conn, "export-1")

            self.assertTrue((root / "releases" / "export-1" / "manifest.json").exists())
            self.assertEqual(conn.rollback_count, 1)
            self.assertEqual(persisted, [("export-1", "commit failed")])

    def test_export_recovers_existing_matching_directory(self):
        from app.services import skill_asset_export_service as service

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            final_dir = root / "releases" / "export-1"
            final_dir.mkdir(parents=True)
            files = {"manifest.json": b'{"package_hash":"sha256:manifest"}', "checksums.json": b"{}"}
            for name, payload in files.items():
                (final_dir / name).write_bytes(payload)
            conn = _RecordingConn()
            payload = {
                "export": {"export_type": "release"},
                "manifest": {"package_hash": "sha256:manifest", "skills": []},
                "summary": {"file_count": 2, "total_size_bytes": 5, "skill_count": 0},
                "files": files,
            }
            with patch.object(service, "get_settings", return_value=_settings(root)):
                with patch.object(service, "build_skill_asset_export_payload", return_value=payload):
                    with patch.object(service, "_load_export_row", return_value={"export_id": "export-1", "status": "failed"}):
                        result = service.export_skill_asset_export(conn, "export-1")

            self.assertTrue(result["ok"])
            self.assertEqual(result["manifest_path"], str(final_dir / "manifest.json"))
            self.assertEqual(conn.commit_count, 1)
            self.assertTrue(any("UPDATE skill_asset_exports" in call[0] and "exported" in call[0] for call in conn.calls))


if __name__ == "__main__":
    unittest.main()
