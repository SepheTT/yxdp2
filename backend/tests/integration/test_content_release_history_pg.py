"""Exercise history registration against PostgreSQL transactions and locks."""

from tests.support import test_env  # noqa: F401

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from app.core.config import get_settings
from app.core.database import dumps_json, loads_json
from app.services import content_release_history_service as history
from app.services import content_release_service as release
from app.services.content_release_contract import (
    CONTENT_RECEIPT_SCHEMA_VERSION,
    ContentReleaseError,
    build_checksums,
    build_manifest,
    canonical_json_bytes,
    sha256_file,
    sha256_uri,
    validate_content_archive,
)
from tests.support.pg_temp_schema import set_up_temp_pg_schema


class ContentReleaseHistoryPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix="content_history")

    def setUp(self):
        self.source = get_settings().content_environment_key
        self.target = f"history-test-{uuid4()}"
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.evidence = self.directory / "registered-evidence.json"
        self.evidence.write_text('{"synthetic":true}', encoding="utf-8")
        filename = "payload/sample/metadata.json"
        data = b'{"synthetic":true}'
        self.payload = release.ContentAssetPayload(
            manifest={
                "asset_type": "knowledge", "asset_key": "kb:test", "family": "uploaded_knowledge",
                "content_hash": sha256_uri(data), "required": True, "dependencies": [],
            },
            files={filename: data},
        )

    def connection(self):
        return psycopg.connect(get_settings().pg_dsn, row_factory=dict_row, connect_timeout=5)

    def fixture(self, base=None, *, source=None):
        files = [
            {"path": p, "sha256": sha256_uri(data), "size_bytes": len(data)}
            for p, data in self.payload.files.items()
        ]
        rid = str(uuid4())
        manifest = build_manifest(
            release_id=rid, source_environment_key=source or self.source, target_environment_key=self.target,
            created_at="2026-11-20T01:00:00Z", target_git_commit_sha="1" * 40,
            target_schema_capabilities=["content_release_v1"], assets=[self.payload.manifest],
            files=files, based_on=base,
        )
        path = self.directory / f"{rid}.zip"
        release._write_deterministic_zip(path, {
            **self.payload.files,
            "manifest.json": canonical_json_bytes(manifest),
            "CHECKSUMS.json": canonical_json_bytes(build_checksums(files)),
        })
        receipt = {
            "schema_version": CONTENT_RECEIPT_SCHEMA_VERSION, "receipt_kind": "activated",
            "receipt_id": str(uuid4()), "deployment_id": str(uuid4()), "release_id": rid,
            "target_environment_key": self.target, "previous_receipt_id": (base or {}).get("receipt_id"),
            "manifest_hash": manifest["manifest_hash"], "desired_state_hash": manifest["desired_state_hash"],
            "package_hash": sha256_file(path), "assets": [dict(self.payload.manifest)], "smoke": {"status": "pass"},
        }
        receipt["receipt_hash"] = release._receipt_hash(receipt)
        deployment = {
            **{key: receipt[key] for key in (
                "deployment_id", "release_id", "target_environment_key", "manifest_hash", "desired_state_hash"
            )},
            "status": "activated", "is_current": True, "archive_sha256": receipt["package_hash"],
        }
        return {
            "archive_path": path, "evidence_path": self.evidence, "receipt": receipt, "deployment": deployment,
            "source_environment_key": self.source, "target_environment_key": self.target, "operator": "test",
            "queried_address": "test-target /state-receipt", "queried_at": "2026-11-20T01:01:00Z",
        }

    def register(self, inputs, *, dry_run=False):
        with self.connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            result = history.register_historical_content_release(conn, **inputs, dry_run=dry_run)
            if dry_run:
                self.assertEqual(conn.execute("SHOW transaction_read_only").fetchone()["transaction_read_only"], "on")
                self.assertEqual(conn.execute(
                    "SELECT count(*) AS n FROM pg_locks WHERE pid=pg_backend_pid() AND locktype='advisory'"
                ).fetchone()["n"], 0)
                conn.rollback()
            return result

    def rows(self):
        with self.connection() as conn:
            return conn.execute("SELECT * FROM skill_asset_exports WHERE target_environment_key=%s ORDER BY export_id",
                                (self.target,)).fetchall()

    def head(self):
        return [row["accepted_receipt_id"] for row in self.rows() if row["is_receipt_head"]]

    def add_export(self, conn, inputs):
        values = inputs["receipt"]
        conn.execute("""INSERT INTO skill_asset_exports
            (export_id,export_type,source_env,target_environment_key,status,items_json,created_at,updated_at,
             manifest_hash,desired_state_hash,package_hash)
            VALUES (%s,'content_release_v1',%s,%s,'exported','[]','fixture','fixture',%s,%s,%s)""",
            (values["release_id"], self.source, self.target, values["manifest_hash"],
             values["desired_state_hash"], values["package_hash"]))

    def base(self, inputs):
        return {key: inputs["receipt"][key] for key in ("receipt_id", "desired_state_hash")}

    def test_dry_run_and_first_registration(self):
        inputs = self.fixture()
        self.assertTrue(self.register(inputs, dry_run=True)["would_write"])
        self.assertEqual(self.rows(), [])
        self.assertTrue(self.register(inputs)["written"])
        row, = self.rows()
        self.assertTrue(row["is_receipt_head"])
        self.assertEqual(row["accepted_receipt_id"], inputs["receipt"]["receipt_id"])
        self.assertEqual(row["created_at"], "2026-11-20T01:00:00Z")
        self.assertIsNone(row["manifest_path"])
        self.assertEqual(row["items_json"], "[]")
        result = loads_json(row["result_json"], {})
        self.assertEqual(result["provenance"]["kind"], "historical_archive_registration")
        self.assertEqual(result["provenance"]["evidence_hash"], sha256_file(self.evidence))
        self.assertEqual(result["provenance"]["original_zip_hash"], sha256_file(inputs["archive_path"]))
        self.assertEqual(result["manifest"]["release_id"], row["export_id"])
        self.assertFalse(set(result) & {"archive_path", "checksum_path", "manifest_preview", "sealed_collection"})
        with self.connection() as conn:
            self.assertFalse(release.get_content_release(conn, row["export_id"])["download_ready"])
            with self.assertRaisesRegex(ContentReleaseError, "content_release_archive_missing"):
                release.content_release_download_path(conn, row["export_id"])

    def test_duplicate_does_not_change_rows_or_rewind_a_new_head(self):
        first = self.fixture()
        self.register(first)
        first_rows = self.rows()
        self.assertTrue(self.register(first)["duplicate"])
        self.assertEqual(self.rows(), first_rows)
        second = self.fixture(self.base(first))
        self.register(second)
        second_rows = self.rows()
        self.assertTrue(self.register(first)["duplicate"])
        self.assertEqual(self.head(), [second["receipt"]["receipt_id"]])
        self.assertEqual(self.rows(), second_rows)
        first["receipt"]["smoke"]["unexpected"] = True
        first["receipt"]["receipt_hash"] = release._receipt_hash(first["receipt"])
        with self.assertRaisesRegex(ContentReleaseError, "historical_release_registration_conflict"):
            self.register(first)
        self.assertEqual(self.rows(), second_rows)

    def test_source_archive_receipt_and_deployment_rejections(self):
        for label, change, expected in (
            ("source", {"source_environment_key": "wrong"}, "historical_environment_mismatch"),
            ("target", {"target_environment_key": "wrong"}, "historical_environment_mismatch"),
            ("evidence", {"evidence_path": self.directory / "missing"}, "historical_evidence_unreadable"),
        ):
            with self.subTest(label=label), self.assertRaisesRegex(ContentReleaseError, expected):
                self.register({**self.fixture(), **change})
        inputs = self.fixture()
        inputs["archive_path"].write_bytes(b"not a zip")
        with self.assertRaisesRegex(ContentReleaseError, "archive_invalid"):
            self.register(inputs)
        for field, value, error, reseal in (
            ("receipt_hash", "wrong", "content_receipt_hash_mismatch", False),
            ("receipt_kind", "restored", "historical_receipt_not_activated", True),
            ("package_hash", "wrong", "content_receipt_release_identity_mismatch", True),
            ("previous_receipt_id", "forked", "content_receipt_chain_stale_or_forked", True),
            ("smoke", {"status": "fail"}, "content_receipt_smoke_not_passed", True),
            ("assets", [{**self.payload.manifest, "content_hash": sha256_uri(b"other")}],
             "historical_receipt_assets_mismatch", True),
            ("deployment_id", "other", "historical_target_deployment_mismatch", True),
        ):
            inputs = self.fixture()
            inputs["receipt"][field] = value
            if reseal:
                inputs["receipt"]["receipt_hash"] = release._receipt_hash(inputs["receipt"])
            with self.subTest(field=field), self.assertRaisesRegex(ContentReleaseError, error):
                self.register(inputs)
        inputs = self.fixture()
        inputs["deployment"]["is_current"] = False
        with self.assertRaisesRegex(ContentReleaseError, "historical_target_deployment_mismatch"):
            self.register(inputs)
        self.assertEqual(self.rows(), [])

    def test_wrong_predecessor_and_base_with_existing_head(self):
        first = self.fixture()
        self.register(first)
        base = self.base(first)
        wrong_base = {**base, "desired_state_hash": sha256_uri(b"wrong")}
        with self.assertRaisesRegex(ContentReleaseError, "historical_release_base_mismatch"):
            self.register(self.fixture(wrong_base))
        inputs = self.fixture(base)
        inputs["receipt"]["previous_receipt_id"] = "wrong"
        inputs["receipt"]["receipt_hash"] = release._receipt_hash(inputs["receipt"])
        with self.assertRaisesRegex(ContentReleaseError, "content_receipt_chain_stale_or_forked"):
            self.register(inputs)
        self.assertEqual(self.head(), [first["receipt"]["receipt_id"]])

    def test_release_collision_and_receipt_owned_by_different_release(self):
        inputs = self.fixture()
        with self.connection() as conn:
            self.add_export(conn, inputs)
            conn.execute("UPDATE skill_asset_exports SET export_type='legacy' WHERE export_id=%s",
                         (inputs["receipt"]["release_id"],))
        with self.assertRaisesRegex(ContentReleaseError, "historical_release_registration_conflict"):
            self.register(inputs)
        other = self.fixture()
        with self.connection() as conn:
            self.add_export(conn, other)
            release.import_content_target_receipt(conn, receipt=other["receipt"], imported_by="test")
        colliding = self.fixture()
        colliding["receipt"]["receipt_id"] = other["receipt"]["receipt_id"]
        colliding["receipt"]["receipt_hash"] = release._receipt_hash(colliding["receipt"])
        with self.assertRaisesRegex(ContentReleaseError, "historical_release_registration_conflict"):
            self.register(colliding)
        self.assertEqual(self.head(), [other["receipt"]["receipt_id"]])

    def test_transaction_failure_after_receipt_import_rolls_back_both_writes(self):
        first = self.fixture()
        self.register(first)
        old_rows = self.rows()

        def fail_after_import(*args, **kwargs):
            release.import_content_target_receipt(*args, **kwargs)
            raise RuntimeError("after receipt write")

        with patch.object(history, "import_content_target_receipt", side_effect=fail_after_import):
            with self.connection() as conn:
                conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                with self.assertRaisesRegex(RuntimeError, "after receipt write"):
                    history.register_historical_content_release(
                        conn, **self.fixture(self.base(first)), dry_run=False
                    )
                # The caller can commit unrelated work without committing either failed write.
                conn.commit()
        self.assertEqual(self.rows(), old_rows)

    def test_caller_controls_commit_after_success(self):
        inputs = self.fixture()
        with self.connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            self.assertTrue(history.register_historical_content_release(conn, **inputs, dry_run=False)["written"])
            self.assertEqual(self.rows(), [])
            conn.rollback()
        self.assertEqual(self.rows(), [])

    def test_normal_export_and_archive_use_new_head(self):
        inputs = self.fixture()
        self.register(inputs)
        with self.connection() as conn, patch.object(release, "_portable_uploaded_knowledge", return_value=self.payload):
            new = release.create_content_release(
                conn, source_environment_key=self.source, target_environment_key=self.target,
                target_git_commit_sha="2" * 40, target_schema_capabilities=["content_release_v1"],
                selections=[{"family": "uploaded_knowledge", "doc_id": "synthetic"}], created_by="test",
            )
            rid = new["release_id"]
            self.assertEqual(new["based_on_receipt_id"], inputs["receipt"]["receipt_id"])
            self.assertEqual(release.preflight_content_release(conn, rid)["status"], "preflight_passed")
            self.assertTrue(release.export_content_release(conn, rid)["download_ready"])
            archive = validate_content_archive(release.content_release_download_path(conn, rid))
            self.assertEqual(archive.manifest["based_on"], self.base(inputs))

    def assert_wait_and_compete(self, *, existing_head, first_is_normal):
        base = None
        if existing_head:
            seed = self.fixture()
            self.register(seed)
            base = self.base(seed)
        first, second = self.fixture(base), self.fixture(base)
        second_pid = Queue()

        def compete():
            with self.connection() as conn:
                conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                second_pid.put(conn.info.backend_pid)
                if first_is_normal or not existing_head:
                    return history.register_historical_content_release(conn, **second, dry_run=False)
                return release.import_content_target_receipt(conn, receipt=second["receipt"], imported_by="test")

        with ThreadPoolExecutor(max_workers=1) as pool, self.connection() as winner:
            winner.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            if not first_is_normal and existing_head:
                self.add_export(winner, second)
                winner.commit()
                winner.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            if first_is_normal:
                self.add_export(winner, first)
                release.import_content_target_receipt(winner, receipt=first["receipt"], imported_by="test")
            else:
                history.register_historical_content_release(winner, **first, dry_run=False)
            pid = winner.info.backend_pid
            loser = pool.submit(compete)
            blocked = second_pid.get(timeout=4)
            with self.connection() as probe:
                expires = monotonic() + 4
                while pid not in probe.execute("SELECT pg_blocking_pids(%s) AS pids", (blocked,)).fetchone()["pids"]:
                    if monotonic() > expires:
                        self.fail("concurrent transaction never waited for the owner's lock")
                    sleep(0.01)
            winner.commit()
            with self.assertRaisesRegex(ContentReleaseError, "historical_release_base_mismatch|content_receipt_chain_stale_or_forked"):
                loser.result(timeout=5)
        self.assertEqual(self.head(), [first["receipt"]["receipt_id"]])

    def test_concurrent_first_history_registrations_only_one_wins(self):
        self.assert_wait_and_compete(existing_head=False, first_is_normal=False)

    def test_concurrent_normal_import_moves_head_before_historical_registration(self):
        self.assert_wait_and_compete(existing_head=True, first_is_normal=True)

    def test_concurrent_normal_first_import_blocks_competing_history_registration(self):
        self.assert_wait_and_compete(existing_head=False, first_is_normal=True)

    def test_concurrent_historical_registration_moves_head_before_normal_import(self):
        self.assert_wait_and_compete(existing_head=True, first_is_normal=False)
