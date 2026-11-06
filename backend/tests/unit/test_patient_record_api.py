"""M1.2/M1.5 API and storage contracts in an isolated PostgreSQL schema."""
from tests.support import test_env  # noqa: F401

import io
import os
import uuid
import unittest
from dataclasses import replace
from unittest.mock import patch

import fitz
import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, UploadFile
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.api.deps import get_current_user, get_db
from app.core import database_pg as db
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from app.services.library_file_service import (
    get_file_or_raise, list_duplicate_file_groups, list_library_files,
)
from app.services.upload_service import MAX_FILE_SIZE_BYTES, UPLOAD_CHUNK_SIZE, save_uploaded_files, _find_existing_file


def _pdf():
    document = fitz.open()
    document.new_page()
    payload = document.tobytes()
    document.close()
    return payload


class PatientRecordApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ["TEST_PG_DSN"]
        test_env.validate_test_pg_dsn(cls.dsn)
        cls.schema = "prp_m12_" + uuid.uuid4().hex
        url = cls.dsn.replace("postgresql://", "postgresql+psycopg://", 1)
        cls.admin_engine = create_engine(url)
        with cls.admin_engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {cls.schema}"))
        cls._schema_cleaned = False
        cls.addClassCleanup(PatientRecordApiTests.tearDownClass.__func__, cls)
        cls.engine = create_engine(url, connect_args={"options": f"-csearch_path={cls.schema}"})
        with patch.object(db, "get_engine", return_value=cls.engine), patch.object(
            db, "get_settings", return_value=replace(get_settings(), pg_schema=cls.schema)
        ):
            db.init_pg_tables()
        cls.pdf = _pdf()

    @classmethod
    def tearDownClass(cls):
        if cls.__dict__.get("_schema_cleaned", False):
            return
        if engine := getattr(cls, "engine", None):
            engine.dispose()
        # Each fixture contains the full platform schema. Dropping it in one
        # transaction locks every table/index and can exhaust the shared PG
        # lock table during full discovery. Keep cleanup transactions bounded;
        # this schema is private to the test class and has no atomicity need.
        with cls.admin_engine.connect() as conn:
            tables = conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname=:schema"),
                                  {"schema": cls.schema}).scalars().all()
        quote = cls.admin_engine.dialect.identifier_preparer.quote
        for table in tables:
            with cls.admin_engine.begin() as conn:
                conn.execute(text(f"DROP TABLE {quote(cls.schema)}.{quote(table)} CASCADE"))
        with cls.admin_engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {cls.schema} CASCADE"))
        cls.admin_engine.dispose()
        cls._schema_cleaned = True

    def setUp(self):
        self.owner = "owner-" + uuid.uuid4().hex
        self.other = "other-" + uuid.uuid4().hex

    def connection(self):
        return psycopg.connect(self.dsn, options=f"-csearch_path={self.schema}", row_factory=dict_row)

    def client(self, user_id=None, role="member", profile="standard", include_library=False):
        from app.api.v1.patient_records import router

        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        if include_library:
            from app.api.v1.library import router as library_router
            app.include_router(library_router, prefix="/api/v1")
        actor = CurrentUser(user_id or self.owner, role, "test", "test", profile)
        app.dependency_overrides[get_current_user] = lambda: actor

        def db_conn():
            with self.connection() as conn:
                try:
                    yield conn
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise

        app.dependency_overrides[get_db] = db_conn
        return TestClient(app, raise_server_exceptions=False)

    def upload(self, client=None, *, key=None, payload=None):
        client = client or self.client()
        return client.post(
            "/api/v1/patient-records/uploads",
            headers={"Idempotency-Key": key or uuid.uuid4().hex},
            files={"file": ("record.pdf", self.pdf if payload is None else payload, "application/pdf")},
        )

    def encounter(self, version_ids):
        encounter_id = str(uuid.uuid4())
        with self.connection() as conn:
            conn.execute("INSERT INTO encounters(encounter_id,uploaded_by,created_at) VALUES(%s,%s,%s)",
                         (encounter_id, self.owner, "now"))
            for sequence, version_id in enumerate(version_ids, 1):
                conn.execute("UPDATE encounter_versions SET encounter_id=%s,upload_sequence=%s WHERE version_id=%s",
                             (encounter_id, sequence, version_id))
            conn.execute("UPDATE encounters SET latest_active_version_id=%s,default_readable_version_id=%s WHERE encounter_id=%s",
                         (version_ids[-1], version_ids[-1], encounter_id))
        return encounter_id

    def test_versions_without_status_returns_all_versions(self):
        first = self.upload().json()['data']['version_id']
        second = self.upload().json()['data']['version_id']
        eid = self.encounter([first, second])
        response = self.client().post(f'/api/v1/patient-records/versions/{first}/void', json={'revision': 1})
        self.assertEqual(response.status_code, 200, response.text)
        url = f'/api/v1/patient-records/encounters/{eid}/versions'
        response = self.client().get(url)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual({r['version_id'] for r in response.json()['data']['items']}, {first, second})
        active = self.client().get(url, params={'status': 'active'})
        self.assertEqual(active.status_code, 200, active.text)
        self.assertEqual([r['version_id'] for r in active.json()['data']['items']], [second])

    def test_upload_page_count_resolves_storage_key_when_shadow_path_is_obsolete(self):
        from app.api.v1 import patient_records
        original = patient_records.save_uploaded_files

        def obsolete_shadow(*args, **kwargs):
            result = original(*args, **kwargs)
            result.uploaded[0]['stored_path'] = '/obsolete/storage/record.pdf'
            return result

        with patch.object(patient_records, 'save_uploaded_files', side_effect=obsolete_shadow):
            response = self.upload()
        self.assertEqual(response.status_code, 200, response.status_code)
        self.assertEqual(response.json()['data']['page_count'], 1)

    def test_duplicate_upload_mints_versions_and_retry_reuses_one(self):
        client = self.client()
        first = self.upload(client, key=uuid.uuid4().hex)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.headers["Cache-Control"], "private, no-store")
        self.assertEqual(first.json()["data"]["page_count"], 1)
        first_id = first.json()["data"]["version_id"]
        second = self.upload(client, key=uuid.uuid4().hex)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertNotEqual(first_id, second.json()["data"]["version_id"])
        retry = self.upload(client, key=first.json()["data"]["idempotency_key"])
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(retry.json()["data"]["version_id"], first_id)
        self.assertEqual(self.upload(client, key=first.json()["data"]["idempotency_key"], payload=b"different").status_code, 409)
        with self.connection() as conn:
            rows = conn.execute("""SELECT v.version_id,v.encounter_id,v.file_sha256,d.owner_kind,f.source_channel
                FROM encounter_versions v JOIN documents d ON d.document_id=v.document_id
                JOIN files f ON f.file_id=v.file_id WHERE v.uploaded_by=%s""", (self.owner,)).fetchall()
            self.assertEqual(len(rows), 2)
            self.assertEqual(len({r["file_sha256"] for r in rows}), 1)
            self.assertTrue(all(r["encounter_id"] is None and r["owner_kind"] == "encounter"
                                and r["source_channel"] == "patient_record_upload" for r in rows))
            self.assertEqual(conn.execute("""SELECT count(*) AS n FROM kb_documents
                WHERE source_file_id IN (SELECT file_id FROM encounter_versions WHERE uploaded_by=%s)""",
                (self.owner,)).fetchone()["n"], 0)
            self.assertEqual(list_library_files(conn, user_id=self.owner, is_admin=True)["total"], 0)
            self.assertEqual(list_duplicate_file_groups(conn, user_id=self.owner)["groups"], [])
            file_id = conn.execute("SELECT file_id FROM encounter_versions WHERE version_id=%s", (first_id,)).fetchone()["file_id"]
            with self.assertRaises(ValueError):
                get_file_or_raise(conn, file_id=file_id, user_id=self.owner, is_admin=True)

    def test_record_then_library_upload_keeps_separate_files(self):
        client = self.client(include_library=True)
        record = self.upload(client)
        self.assertEqual(record.status_code, 200, record.text)
        with self.connection() as conn:
            record_file_id = conn.execute(
                "SELECT file_id FROM encounter_versions WHERE version_id=%s",
                (record.json()["data"]["version_id"],),
            ).fetchone()["file_id"]
            self.assertIsNone(_find_existing_file(
                conn, sha256=conn.execute("SELECT file_sha256 FROM files WHERE file_id=%s",
                                              (record_file_id,)).fetchone()["file_sha256"],
                visibility_scope="user", owner_user_id=self.owner,
            ))
        with patch("app.api.v1.library.enqueue_library_ingest", return_value={"status": "queued"}), patch(
            "app.services.ingest_service._is_worker_alive", return_value=True
        ):
            library = client.post("/api/v1/library/files/upload", files={
                "files": ("record.pdf", self.pdf, "application/pdf"),
            })
        self.assertEqual(library.status_code, 200, library.text)
        with self.connection() as conn:
            rows = conn.execute("SELECT file_id,source_channel FROM files WHERE owner_user_id=%s",
                                (self.owner,)).fetchall()
            library_ids = {row["file_id"] for row in rows if row["source_channel"] == "library_upload"}
            self.assertEqual(len(library_ids), 1)
            self.assertNotIn(record_file_id, library_ids)
            listed = list_library_files(conn, user_id=self.owner, is_admin=True)
            self.assertEqual(listed["total"], 1)
            self.assertNotIn(record_file_id, {row["file_id"] for row in listed["items"]})

    def test_record_file_is_rejected_by_binding_and_general_task(self):
        from app.services.file_binding_service import _resolve_file_doc
        from app.services.general_task_service import _resolve_runtime_files_with_warnings

        record = self.upload()
        self.assertEqual(record.status_code, 200, record.text)
        with self.connection() as conn:
            file_id = conn.execute("SELECT file_id FROM encounter_versions WHERE version_id=%s",
                                   (record.json()["data"]["version_id"],)).fetchone()["file_id"]
            with self.assertRaisesRegex(ValueError, "FILE_NOT_FOUND"):
                _resolve_file_doc(conn, file_id=file_id, user_id=self.owner)
            with self.assertRaises(ValueError):
                _resolve_runtime_files_with_warnings(conn, [file_id], self.owner)

    def test_record_limit_is_separate_from_general_limit_and_streamed(self):
        class Generated(io.RawIOBase):
            def __init__(self, size):
                self.remaining = size
                self.largest_read = 0

            def read(self, size=-1):
                if size < 0:
                    raise AssertionError("unbounded read")
                self.largest_read = max(self.largest_read, size)
                n = min(self.remaining, size)
                self.remaining -= n
                return b"x" * n

        settings = replace(get_settings(), patient_record_max_file_size_bytes=16)
        with patch("app.services.upload_service.MAX_FILE_SIZE_BYTES", 8), patch(
            "app.services.upload_service.get_settings", return_value=settings
        ):
            with self.connection() as conn:
                stream = Generated(12)
                result = save_uploaded_files(conn, files=[UploadFile(file=stream, filename="record.pdf")],
                                             user_id=self.owner, source_channel="patient_record_upload",
                                             skip_dedup=False)
                self.assertEqual(result.uploaded[0]["file_size_bytes"], 12)
                self.assertLessEqual(stream.largest_read, UPLOAD_CHUNK_SIZE)
                from pathlib import Path
                Path(result.uploaded[0]["stored_path"]).unlink()
                conn.rollback()
            with self.connection() as conn:
                with self.assertRaisesRegex(ValueError, "FILE_TOO_LARGE"):
                    save_uploaded_files(conn, files=[UploadFile(file=Generated(12), filename="generic.pdf")],
                                        user_id=self.owner, source_channel="library_upload")
            with self.connection() as conn:
                with self.assertRaisesRegex(ValueError, "FILE_TOO_LARGE"):
                    save_uploaded_files(conn, files=[UploadFile(file=Generated(17), filename="record.pdf")],
                                        user_id=self.owner, source_channel="patient_record_upload")

    def test_record_api_and_idempotent_retry_use_record_limit(self):
        settings = replace(get_settings(), patient_record_max_file_size_bytes=len(self.pdf))
        with patch("app.services.upload_service.MAX_FILE_SIZE_BYTES", 8), patch(
            "app.services.upload_service.get_settings", return_value=settings
        ), patch("app.api.v1.patient_records.get_settings", return_value=settings):
            client = self.client()
            key = uuid.uuid4().hex
            first = self.upload(client, key=key)
            self.assertEqual(first.status_code, 200, first.text)
            retry = self.upload(client, key=key)
            self.assertEqual(retry.status_code, 200, retry.text)
            self.assertEqual(retry.json()["data"]["version_id"], first.json()["data"]["version_id"])

        smaller = replace(settings, patient_record_max_file_size_bytes=len(self.pdf) - 1)
        with patch("app.services.upload_service.get_settings", return_value=smaller), patch(
            "app.api.v1.patient_records.get_settings", return_value=smaller
        ):
            self.assertEqual(self.upload(self.client(), key=uuid.uuid4().hex).status_code, 413)
            self.assertEqual(self.upload(self.client(), key=key).status_code, 413)

    def test_streaming_storage_accepts_100mb_with_bounded_reads(self):
        class Generated(io.RawIOBase):
            def __init__(self):
                self.remaining = MAX_FILE_SIZE_BYTES
                self.largest_read = 0

            def read(self, size=-1):
                if size < 0:
                    raise AssertionError("unbounded read")
                self.largest_read = max(self.largest_read, size)
                n = min(self.remaining, size)
                self.remaining -= n
                return b"x" * n

        stream = Generated()
        with self.connection() as conn:
            result = save_uploaded_files(conn, files=[UploadFile(file=stream, filename="large.pdf")],
                                         user_id=self.owner, owner_user_id=self.owner,
                                         source_channel="patient_record_upload", skip_dedup=False)
            self.assertEqual(result.uploaded[0]["file_size_bytes"], MAX_FILE_SIZE_BYTES)
            self.assertLessEqual(stream.largest_read, UPLOAD_CHUNK_SIZE)
            from pathlib import Path
            Path(result.uploaded[0]["stored_path"]).unlink()
            conn.rollback()

    def test_reader_permissions_and_voided_old_links(self):
        version = self.upload().json()["data"]["version_id"]
        base = f"/api/v1/patient-records/versions/{version}"
        self.assertEqual(self.client().get(base + "/original").content, self.pdf)
        for suffix in ("", "/original", "/pages/1.png"):
            self.assertEqual(self.client(self.other).get(base + suffix).status_code, 404)
            self.assertEqual(self.client(self.owner, profile="chat_first").get(base + suffix).status_code, 403)
            self.assertEqual(self.client(self.owner, role="viewer").get(base + suffix).status_code, 200)
            self.assertEqual(self.client("admin", role="admin").get(base + suffix).status_code, 200)
        self.assertEqual(self.client(self.other).get("/api/v1/patient-records/versions").json()["data"]["total"], 0)
        self.assertEqual(self.client("admin", role="admin").get("/api/v1/patient-records/versions", params={"uploaded_by": self.owner}).json()["data"]["total"], 1)
        self.assertEqual(self.client().get("/api/v1/patient-records/versions", params={"uploaded_by": self.other}).status_code, 403)
        self.assertEqual(self.client(self.owner, role="viewer").post(
            "/api/v1/patient-records/uploads", headers={"Idempotency-Key": uuid.uuid4().hex},
            files={"file": ("record.pdf", self.pdf, "application/pdf")}).status_code, 403)
        self.assertEqual(self.upload(self.client(self.owner, profile="chat_first")).status_code, 403)
        self.assertEqual(self.client().post(base + "/void", json={"revision": 1}).status_code, 200)
        self.assertTrue(self.client().get(base).json()["data"]["voided"])
        self.assertEqual(self.client().get(base + "/original").headers["X-Patient-Record-Voided"], "true")
        self.assertEqual(self.client().get(base + "/pages/1.png").headers["X-Patient-Record-Voided"], "true")
        self.assertEqual(self.client().get("/api/v1/patient-records/versions").json()["data"]["total"], 0)
        self.assertEqual(self.client().get("/api/v1/patient-records/versions", params={"status": "voided"}).json()["data"]["total"], 1)
        self.assertEqual(self.client(self.owner, role="viewer").post(base + "/restore", json={"revision": 2}).status_code, 403)

    def test_single_and_whole_encounter_lifecycle_with_revisions(self):
        client = self.client()
        a = self.upload(client).json()["data"]["version_id"]
        b = self.upload(client).json()["data"]["version_id"]
        encounter_id = self.encounter([a, b])
        root = "/api/v1/patient-records"
        self.assertEqual(client.get(root + "/encounters").json()["data"]["total"], 1)
        self.assertEqual(client.post(root + f"/versions/{a}/void", json={"revision": 1}).status_code, 200)
        self.assertEqual(client.post(root + f"/versions/{a}/restore", json={"revision": 1}).status_code, 409)
        self.assertEqual(client.post(root + f"/versions/{a}/restore", json={"revision": 2}).status_code, 200)
        revision = client.get(root + f"/encounters/{encounter_id}").json()["data"]["revision"]
        self.assertEqual(client.post(root + f"/encounters/{encounter_id}/void", json={"revision": revision}).status_code, 200)
        self.assertEqual(client.post(root + f"/encounters/{encounter_id}/void", json={"revision": revision}).status_code, 409)
        self.assertEqual(client.get(root + "/encounters").json()["data"]["total"], 0)
        self.assertEqual(client.get(root + "/encounters", params={"status": "voided"}).json()["data"]["total"], 1)
        self.assertTrue(client.get(root + f"/encounters/{encounter_id}").json()["data"]["voided"])
        self.assertEqual(client.post(root + f"/versions/{a}/restore", json={"revision": 4}).status_code, 200)
        self.assertEqual(client.get(root + "/encounters").json()["data"]["total"], 1)
        with self.connection() as conn:
            events = conn.execute("""SELECT action,affected_version_ids_json FROM encounter_lifecycle_events
                WHERE actor_id=%s ORDER BY created_at,event_id""", (self.owner,)).fetchall()
            self.assertEqual([e["action"] for e in events], ["void", "restore", "void", "restore"])
            self.assertIn(a, events[2]["affected_version_ids_json"])
            self.assertIn(b, events[2]["affected_version_ids_json"])
        self.assertEqual(self.client(self.other).get(root + f"/encounters/{encounter_id}").status_code, 404)
        self.assertEqual(self.client(self.other).post(root + f"/encounters/{encounter_id}/void", json={"revision": 1}).status_code, 404)
        self.assertEqual(self.client(self.owner, profile="chat_first").get(root + "/encounters").status_code, 403)
        self.assertEqual(self.client(self.owner, profile="chat_first").get(root + f"/encounters/{encounter_id}").status_code, 403)
        self.assertEqual(self.client(self.owner, profile="chat_first").get(root + f"/encounters/{encounter_id}/versions").status_code, 403)
        self.assertEqual(self.client(self.owner, profile="chat_first").get(root + "/versions").status_code, 403)
        self.assertEqual(self.client(self.owner, profile="chat_first").post(
            root + f"/encounters/{encounter_id}/void", json={"revision": 1}).status_code, 403)
        self.assertEqual(self.client(self.owner, role="viewer").post(
            root + f"/encounters/{encounter_id}/void", json={"revision": 1}).status_code, 403)

    def test_admin_can_manage_other_upload_without_changing_owner(self):
        version_id = self.upload().json()["data"]["version_id"]
        endpoint = f"/api/v1/patient-records/versions/{version_id}"
        admin = self.client("administrator", role="admin")
        self.assertEqual(admin.post(endpoint + "/void", json={"revision": 1}).status_code, 200)
        self.assertEqual(admin.post(endpoint + "/restore", json={"revision": 2}).status_code, 200)
        self.assertEqual(admin.get(endpoint).json()["data"]["uploaded_by"], self.owner)
        self.assertEqual(self.client(self.other).get(endpoint).status_code, 404)


if __name__ == "__main__":
    unittest.main()
