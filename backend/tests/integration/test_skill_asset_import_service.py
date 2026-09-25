"""Opt-in PG integration coverage for skill asset import activation.

Run with:
    SKILL_ASSET_IMPORT_PG_INTEGRATION=1 python3 -m unittest \
        backend.tests.integration.test_skill_asset_import_service -v
"""
from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

PG_DSN = os.environ.get(
    "PG_DSN",
    DEFAULT_TEST_PG_DSN,
)
RUN_INTEGRATION = os.environ.get("SKILL_ASSET_IMPORT_PG_INTEGRATION", "") == "1"


def _pg_available() -> bool:
    if not RUN_INTEGRATION:
        return False
    try:
        import psycopg

        with psycopg.connect(PG_DSN, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _dsn_with_search_path(dsn: str, schema: str) -> str:
    parts = urlsplit(dsn)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query.append(("options", f"-csearch_path={schema}"))
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
    )


def _clear_runtime_caches() -> None:
    from app.core import database, database_pg
    from app.core.config import get_settings

    database.close_pool()
    get_settings.cache_clear()
    database_pg.get_engine.cache_clear()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _sha256_hex(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


@unittest.skipUnless(
    _pg_available(),
    "Set SKILL_ASSET_IMPORT_PG_INTEGRATION=1 + PG available",
)
class SkillAssetImportServiceIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        import psycopg
        from psycopg import sql
        from psycopg.rows import dict_row

        self.schema = f"test_skill_asset_import_{uuid.uuid4().hex[:12]}"
        self.root_dir = Path(tempfile.mkdtemp(prefix="skill-asset-import-"))
        self.storage_root = self.root_dir / "storage"
        self.asset_repo_root = self.root_dir / "asset-repo"
        self.schema_dsn = _dsn_with_search_path(PG_DSN, self.schema)
        self._orig_env = {
            key: os.environ.get(key)
            for key in (
                "PG_DSN",
                "STORAGE_ROOT",
                "SKILL_ASSET_REPO_ROOT",
                "LLM_MOCK_MODE",
                "FILE_RESOLVER_MODE",
            )
        }

        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))

        os.environ["PG_DSN"] = self.schema_dsn
        os.environ["STORAGE_ROOT"] = str(self.storage_root)
        os.environ["SKILL_ASSET_REPO_ROOT"] = str(self.asset_repo_root)
        os.environ["LLM_MOCK_MODE"] = "true"
        os.environ["FILE_RESOLVER_MODE"] = "legacy"
        _clear_runtime_caches()

        from app.core.database import init_db

        init_db()
        self.conn = psycopg.connect(self.schema_dsn, row_factory=dict_row)

    def tearDown(self) -> None:
        import psycopg
        from psycopg import sql

        try:
            self.conn.close()
        finally:
            _clear_runtime_caches()
            for key, value in self._orig_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            _clear_runtime_caches()
            with psycopg.connect(PG_DSN, autocommit=True) as conn:
                conn.execute(
                    sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(self.schema))
                )
            shutil.rmtree(self.root_dir, ignore_errors=True)

    def _write_storage_file(self, name: str, payload: bytes) -> tuple[str, Path]:
        file_id = str(uuid.uuid4())
        storage_key = f"uploads/{file_id}-{name}"
        path = self.storage_root / storage_key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        return file_id, path

    def _insert_file_record(
        self,
        *,
        original_name: str,
        payload: bytes,
        source_channel: str = "integration_source",
    ) -> tuple[str, Path]:
        from app.core.database import utc_now_iso

        file_id, path = self._write_storage_file(original_name, payload)
        storage_key = path.relative_to(self.storage_root).as_posix()
        self.conn.execute(
            """
            INSERT INTO files(
              file_id, original_name, stored_path, file_sha256, file_size_bytes,
              uploaded_by, created_at,
              storage_backend, storage_key, storage_status, storage_last_checked_at,
              visibility_scope, owner_user_id, source_channel, lifecycle_status
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'local', %s, 'available', %s,
                    'system', %s, %s, 'active')
            """,
            (
                file_id,
                original_name,
                str(path),
                _sha256_hex(payload),
                len(payload),
                "admin",
                utc_now_iso(),
                storage_key,
                utc_now_iso(),
                "admin",
                source_channel,
            ),
        )
        return file_id, path

    def _insert_source_skill_with_assets(self) -> dict[str, str]:
        from psycopg import sql

        from app.core.database import utc_now_iso

        now = utc_now_iso()
        skill_id = str(uuid.uuid4())
        version_id = str(uuid.uuid4())
        doc_id = str(uuid.uuid4())
        table_id = str(uuid.uuid4())
        code_suffix = uuid.uuid4().hex[:8]
        skill_code = f"asset_import_it_{code_suffix}"

        kb_payload = b"Acme Guide: use evidence-backed recommendations.\n"
        kb_file_id, _ = self._insert_file_record(original_name="guide.txt", payload=kb_payload)

        csv_payload = b"drug,dose\naspirin,100mg\nmetformin,500mg\n"
        table_file_id, _ = self._insert_file_record(original_name="source-table.csv", payload=csv_payload)
        source_pg_table = f"sdt_source_{code_suffix}"

        self.conn.execute(
            """
            INSERT INTO skills(
              skill_id, skill_name, skill_code, skill_category, applicable_review_type,
              skill_scope, capability_type, status, execution_profile, skill_kind,
              domain_engine, updated_by, owner_user_id, visibility_scope, created_at, updated_at
            )
            VALUES (%s, %s, %s, 'record', 'medication_analysis_case_review',
                    'case', 'medication_analysis', 'published', 'medical_strict',
                    'package', 'clinical', 'admin', 'admin', 'system', %s, %s)
            """,
            (skill_id, "Asset Import Integration", skill_code, now, now),
        )
        self.conn.execute(
            """
            INSERT INTO kb_documents(
              doc_id, doc_title, doc_type, version_label, source_file_id,
              upload_status, parse_status, index_status,
              total_pages, ocr_pages, parse_failed_pages, quality_score, created_at,
              visibility_scope, owner_user_id, source_channel, is_searchable,
              status_updated_at, kb_tier
            )
            VALUES (%s, 'Acme Guide', 'guideline', 'v1', %s,
                    'uploaded', 'success', 'success',
                    1, 0, 0, 1.0, %s,
                    'system', 'admin', 'integration_source', TRUE, NOW(), 'system')
            """,
            (doc_id, kb_file_id, now),
        )
        self.conn.execute(
            """
            INSERT INTO skill_kb_bindings(
              binding_id, skill_id, doc_id, binding_scope, enabled,
              priority, binding_role, created_at
            )
            VALUES (%s, %s, %s, 'specific_skill', TRUE, 7, 'reference', %s)
            """,
            (str(uuid.uuid4()), skill_id, doc_id, now),
        )

        self.conn.execute(
            sql.SQL("CREATE TABLE {} (drug TEXT, dose TEXT)").format(
                sql.Identifier(source_pg_table)
            )
        )
        self.conn.execute(
            sql.SQL("INSERT INTO {} (drug, dose) VALUES (%s, %s), (%s, %s)").format(
                sql.Identifier(source_pg_table)
            ),
            ("aspirin", "100mg", "metformin", "500mg"),
        )
        self.conn.execute(
            """
            INSERT INTO skill_data_tables(
              table_id, skill_id, source_file_id, pg_table_name, original_name,
              sheet_name, column_names, row_count, enabled, owner_user_id,
              created_at, updated_at
            )
            VALUES (%s, %s, %s, %s, 'source-table.csv',
                    NULL, %s, 2, TRUE, 'admin', %s, %s)
            """,
            (table_id, skill_id, table_file_id, source_pg_table, _json(["drug", "dose"]), now, now),
        )

        launch_contract = {
            "contract_schema_version": "v2",
            "mode": "job",
            "entry_label": "Run",
            "result_surface": "review_detail",
            "supports_inline_edit": False,
            "export_formats": [],
            "history_mode": "runs",
            "runner_scope": "case",
            "accepts_file_types": ["pdf"],
            "requires_upload": True,
            "max_files_per_run": 1,
            "max_file_size_mb": 50,
            "needs_kb_docs": False,
            "needs_rule_assets": False,
            "generates_rule_assets": False,
            "uses_legacy_rule_reasoner": True,
            "needs_case_pdf": True,
        }
        section_schema = {"schema_id": "asset_import_section_v1", "sections": []}
        facts_contract = {"contract_id": "asset_import_facts_v1", "facts": []}
        report_template = {"template_id": "asset_import_report_v1", "sections": []}
        reasoning_schema = {"reasoning_units": [{"unit_id": "u1", "title": "Check"}]}
        authoring_meta = {"source": "skill_asset_import_integration"}
        runtime_bundle = {
            "bundle_type": "clinical_method_bundle",
            "runtime_adapter": "clinical_case",
            "source": "skill_asset_import_integration",
            "authoring_bundle": {
                "section_schema": section_schema,
                "facts_contract": facts_contract,
                "report_template": report_template,
                "authoring_meta": authoring_meta,
                "reasoning_schema": reasoning_schema,
            },
        }
        skill_config = {"required_case_views": ["patient_facts"]}

        self.conn.execute(
            """
            INSERT INTO skill_versions(
              skill_version_id, skill_id, version_label, clinical_intent, logic_notes,
              input_schema_json, output_schema_json, skill_config_json,
              section_schema_json, facts_contract_json, report_template_json,
              authoring_meta_json, reasoning_schema_json, compiled_dsl_json,
              validation_result, validation_messages_json, is_published, release_note,
              runtime_mode, execution_protocol, runtime_adapter, runtime_bundle_json,
              authoring_bundle_json, launch_contract_json, method_source_doc_id,
              source_doc_ids_json, method_version, method_compile_hash, created_at
            )
            VALUES (%s, %s, 'v1', 'Integration intent', 'Integration logic notes',
                    %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s,
                    'ok', %s, 1, 'source published',
                    'default', 'code_block_v1', 'clinical_case', %s,
                    %s, %s, %s,
                    %s, 'asset-import-method-v1', 'sha256:asset-import-method', %s)
            """,
            (
                version_id,
                skill_id,
                _json({"type": "object"}),
                _json({"type": "object"}),
                _json(skill_config),
                _json(section_schema),
                _json(facts_contract),
                _json(report_template),
                _json(authoring_meta),
                _json(reasoning_schema),
                _json({"source": "integration"}),
                _json(["compiled_dsl_supplied"]),
                _json(runtime_bundle),
                _json(runtime_bundle["authoring_bundle"]),
                _json(launch_contract),
                doc_id,
                _json([doc_id]),
                now,
            ),
        )

        external_interface = {
            "schema_version": "external-interface/v1",
            "accepts_text": True,
            "accepts_files": False,
            "files_required": False,
            "file_count": {"min": 0, "max": 0},
            "file_policy": {"allowed_content_types": [], "max_file_size_bytes": 52428800},
            "domain_shape": "case_review",
            "result_shape": "clinical_findings",
            "caller_supplied_fields": ["case_text"],
            "admin_fixed_fields": [],
        }
        self.conn.execute(
            """
            INSERT INTO skill_version_external_interfaces(
              skill_version_id, skill_id, schema_version, interface_json,
              source, created_by, created_at, updated_at
            )
            VALUES (%s, %s, 'external-interface/v1', %s::jsonb,
                    'manual', 'admin', NOW(), NOW())
            """,
            (version_id, skill_id, _json(external_interface)),
        )
        self.conn.commit()
        return {
            "skill_id": skill_id,
            "version_id": version_id,
            "skill_code": skill_code,
        }

    def _export_source_package(self) -> dict[str, str]:
        from app.services.skill_asset_export_service import (
            create_skill_asset_export,
            export_skill_asset_export,
        )

        source = self._insert_source_skill_with_assets()
        export_row = create_skill_asset_export(
            self.conn,
            export_type="release",
            source_env="prod",
            target_env="test",
            strict=True,
            items=[
                {
                    "skill_id": source["skill_id"],
                    "skill_version_id": source["version_id"],
                    "required": True,
                }
            ],
            created_by="admin",
        )
        exported = export_skill_asset_export(self.conn, str(export_row["export_id"]))
        return {
            **source,
            "export_id": str(export_row["export_id"]),
            "manifest_path": str(exported["manifest_path"]),
        }

    def _create_import(self, manifest_path: str) -> str:
        from app.services.skill_asset_import_service import create_skill_asset_import

        row = create_skill_asset_import(
            self.conn,
            manifest_path=manifest_path,
            source_git_repo="git@example.com:assets.git",
            source_git_commit_sha="abc123",
            created_by="admin",
        )
        return str(row["import_id"])

    def _count_imported_versions(self, skill_id: str) -> int:
        row = self.conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM skill_versions
            WHERE skill_id = %s AND source_type = 'skill_asset_import'
            """,
            (skill_id,),
        ).fetchone()
        return int(row["count"])

    def test_import_activate_restores_kb_table_interface_and_publishes_real_code(self) -> None:
        from psycopg import sql

        from app.services.skill_asset_import_service import import_skill_asset_import

        package = self._export_source_package()
        import_id = self._create_import(package["manifest_path"])

        with patch("app.services.kb_service._sync_enqueue") as enqueue_mock:
            with patch(
                "app.services.skill_asset_import_service._run_external_interface_profile_publish_hook",
                return_value=None,
            ):
                result = import_skill_asset_import(self.conn, import_id, activate=True)

        self.assertTrue(result["activated"])
        self.assertEqual(result["skills"][0]["skill_code"], package["skill_code"])
        imported_skill_id = result["skills"][0]["skill_id"]
        imported_version_id = result["skills"][0]["skill_version_id"]

        version_row = self.conn.execute(
            """
            SELECT s.skill_code, sv.is_published, sv.source_type, sv.launch_contract_json
            FROM skill_versions sv
            JOIN skills s ON s.skill_id = sv.skill_id
            WHERE sv.skill_version_id = %s
            """,
            (imported_version_id,),
        ).fetchone()
        self.assertEqual(version_row["skill_code"], package["skill_code"])
        self.assertEqual(int(version_row["is_published"]), 1)
        self.assertEqual(version_row["source_type"], "skill_asset_import")
        self.assertTrue(json.loads(version_row["launch_contract_json"]))

        import_row = self.conn.execute(
            "SELECT status, package_hash, result_json FROM skill_asset_imports WHERE import_id = %s",
            (import_id,),
        ).fetchone()
        self.assertEqual(import_row["status"], "activated")
        persisted_result = json.loads(import_row["result_json"])
        self.assertTrue(persisted_result["activated"])
        self.assertEqual(import_row["package_hash"], persisted_result["package_hash"])

        kb_row = self.conn.execute(
            """
            SELECT d.doc_id, d.index_status, d.is_searchable, d.active_job_id,
                   f.source_channel, skb.enabled
            FROM skill_kb_bindings skb
            JOIN kb_documents d ON d.doc_id = skb.doc_id
            JOIN files f ON f.file_id = d.source_file_id
            WHERE skb.skill_id = %s AND f.source_channel = 'skill_asset_import'
            """,
            (imported_skill_id,),
        ).fetchone()
        self.assertIsNotNone(kb_row)
        self.assertEqual(kb_row["index_status"], "pending")
        self.assertFalse(bool(kb_row["is_searchable"]))
        self.assertTrue(kb_row["active_job_id"])
        self.assertTrue(bool(kb_row["enabled"]))
        enqueue_mock.assert_called_once()

        table_row = self.conn.execute(
            """
            SELECT table_id, pg_table_name, row_count, enabled
            FROM skill_data_tables
            WHERE skill_id = %s
              AND source_file_id IN (
                SELECT file_id FROM files WHERE source_channel = 'skill_asset_import'
              )
            """,
            (imported_skill_id,),
        ).fetchone()
        self.assertIsNotNone(table_row)
        self.assertEqual(int(table_row["row_count"]), 2)
        self.assertTrue(bool(table_row["enabled"]))
        row_count = self.conn.execute(
            sql.SQL("SELECT COUNT(*) AS count FROM {}").format(
                sql.Identifier(table_row["pg_table_name"])
            )
        ).fetchone()
        self.assertEqual(int(row_count["count"]), 2)

        interface_row = self.conn.execute(
            """
            SELECT schema_version, interface_json, source
            FROM skill_version_external_interfaces
            WHERE skill_version_id = %s
            """,
            (imported_version_id,),
        ).fetchone()
        self.assertEqual(interface_row["schema_version"], "external-interface/v1")
        self.assertEqual(interface_row["source"], "skill_asset_import")
        self.assertEqual(interface_row["interface_json"]["result_shape"], "clinical_findings")

        # The import should reuse the package's real skill_code path, not create a
        # random skill code that would break external API mappings.
        self.assertEqual(imported_skill_id, package["skill_id"])

    def test_installed_checkpoint_retry_does_not_duplicate_imported_version(self) -> None:
        from app.services.skill_asset_import_service import (
            SkillAssetImportError,
            import_skill_asset_import,
        )

        package = self._export_source_package()
        import_id = self._create_import(package["manifest_path"])

        with patch("app.services.kb_service._sync_enqueue"):
            installed_result = import_skill_asset_import(self.conn, import_id, activate=False)

        imported_skill_id = installed_result["skills"][0]["skill_id"]
        self.assertEqual(self._count_imported_versions(imported_skill_id), 1)

        with patch(
            "app.services.skill_asset_import_service.activate_verified_package_version",
            side_effect=SkillAssetImportError("activation boom"),
        ):
            with self.assertRaisesRegex(SkillAssetImportError, "activation boom"):
                import_skill_asset_import(self.conn, import_id, activate=True)

        status_after_failure = self.conn.execute(
            "SELECT status FROM skill_asset_imports WHERE import_id = %s",
            (import_id,),
        ).fetchone()
        self.assertEqual(status_after_failure["status"], "installed")
        self.assertEqual(self._count_imported_versions(imported_skill_id), 1)

        with patch("app.services.kb_service._sync_enqueue") as enqueue_mock:
            with patch(
                "app.services.skill_asset_import_service._run_external_interface_profile_publish_hook",
                return_value=None,
            ):
                activated_result = import_skill_asset_import(self.conn, import_id, activate=True)

        self.assertTrue(activated_result["activated"])
        self.assertEqual(self._count_imported_versions(imported_skill_id), 1)
        # The install-only pass already queued the pending imported KB document,
        # so retry activation should not require another resource import.
        enqueue_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
