"""Real existing file ACL in a disposable *_test PG schema, synthetic headers."""
from tests.support import test_env  # noqa: F401
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from tests.unit import test_patient_record_api as pg_fixture
from app.schemas.authoring_dependencies import SampleSelection
from app.services.authoring_dependency_service import read_sample_structure


class DependencyAclTests(TestCase):
    setUpClass = classmethod(pg_fixture.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(pg_fixture.PatientRecordApiTests.tearDownClass.__func__)
    connection = pg_fixture.PatientRecordApiTests.connection

    def setUp(self):
        self.tmp = TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'synthetic.csv'; self.path.write_text('年龄\n')
        self.selection = SampleSelection(file_id='synthetic', role='input_sample', sheet='CSV', header_rows=(1,))
        with self.connection() as conn:
            conn.execute('DELETE FROM files')
            conn.execute('''INSERT INTO files(file_id,original_name,storage_key,stored_path,file_sha256,file_size_bytes,
                created_at,uploaded_by,owner_user_id,visibility_scope,source_channel,lifecycle_status)
                VALUES('synthetic','synthetic.csv','synthetic.csv',%s,%s,%s,'now','owner','owner','user','upload','active')''',
                (str(self.path), hashlib.sha256(self.path.read_bytes()).hexdigest(), self.path.stat().st_size))

    def read(self, user='owner', admin=False):
        with self.connection() as conn:
            return read_sample_structure(conn, self.selection, user_id=user, is_admin=admin)

    def test_real_owner_and_admin_acl(self):
        self.assertEqual(self.read().status, 'confirmed')
        # Admin follows the same existing owner policy; no new override.
        self.assertEqual(self.read('admin', True).status, 'denied')

    def test_other_user_denied_before_inspection(self):
        with patch('app.services.table_review_entry_service.inspect_table', side_effect=AssertionError('denied read')):
            s = self.read('other')
        self.assertEqual(s.status, 'denied'); self.assertIsNone(s.selection)

    def test_lifecycle_revocation_prevents_reuse(self):
        self.assertEqual(self.read().status, 'confirmed')
        with self.connection() as conn: conn.execute("UPDATE files SET lifecycle_status='deleted'")
        self.assertEqual(self.read().status, 'denied')

    def test_missing_file_and_private_channel_are_not_empty_headers(self):
        self.path.unlink(); self.assertEqual(self.read().status, 'read_failed')
        self.path.write_text('年龄\n')
        with self.connection() as conn: conn.execute("UPDATE files SET source_channel='patient_record_upload'")
        self.assertEqual(self.read().status, 'denied')
