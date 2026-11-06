"""EX-026: reversible subtree hiding, ACL and durable lifecycle audit."""
from tests.support import test_env  # noqa: F401
import json
import unittest
import uuid
from unittest.mock import patch
from app.services import library_folder_service as folders
from app.services.library_file_service import list_library_files
from tests.unit import test_patient_record_api as fixture


class FolderArchivePG(unittest.TestCase):
    setUpClass=classmethod(fixture.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass=classmethod(fixture.PatientRecordApiTests.tearDownClass.__func__)
    connection=fixture.PatientRecordApiTests.connection

    def setUp(self):
        self.user='folder-'+uuid.uuid4().hex
        with self.connection() as conn:
            self.root=folders.create_folder(conn,user_id=self.user,folder_name='项目')
            self.child=folders.create_folder(conn,user_id=self.user,folder_name='子目录',parent_folder_id=self.root['folder_id'])
            for status in ('active','archived'):
                conn.execute('''INSERT INTO files(file_id,original_name,folder_id,visibility_scope,owner_user_id,lifecycle_status,created_at,storage_key,storage_status,file_sha256,file_size_bytes)
                    VALUES(%s,%s,%s,'user',%s,%s,'2026-11-06T00:00:00Z',%s,'available','synthetic-hash',10)''',(uuid.uuid4().hex,status+'.txt',self.child['folder_id'],self.user,status,self.user+'/'+status+'.txt'))

    def test_archive_hides_subtree_and_default_files_restore_preserves_file_states(self):
        with self.connection() as conn:
            folders.set_folder_lifecycle(conn,folder_id=self.root['folder_id'],user_id=self.user,action='archive')
            self.assertFalse(folders.list_folders(conn,user_id=self.user))
            archived=folders.list_folders(conn,user_id=self.user,include_archived=True)
            self.assertEqual(len(archived),2)
            with patch('app.services.library_file_service.refresh_storage_status_for_rows',side_effect=lambda c,r:r):
                self.assertEqual(list_library_files(conn,user_id=self.user)['total'],0)
            folders.set_folder_lifecycle(conn,folder_id=self.root['folder_id'],user_id=self.user,action='restore')
            self.assertEqual(len(folders.list_folders(conn,user_id=self.user)),2)
            self.assertEqual([r['lifecycle_status'] for r in conn.execute('SELECT lifecycle_status FROM files WHERE folder_id=%s ORDER BY lifecycle_status',(self.child['folder_id'],))],['active','archived'])
            row=conn.execute('SELECT lifecycle_history_json FROM library_folders WHERE folder_id=%s',(self.root['folder_id'],)).fetchone()
            self.assertEqual([e['action'] for e in json.loads(row['lifecycle_history_json'])],['archive','restore'])

    def test_other_member_cannot_archive(self):
        with self.connection() as conn:
            with self.assertRaises(ValueError):
                folders.set_folder_lifecycle(conn,folder_id=self.root['folder_id'],user_id='other',action='archive')
