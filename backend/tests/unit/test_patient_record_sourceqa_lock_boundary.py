"""Real isolated PG: slow projection/vector work must not own version/parse rows."""
from tests.support import test_env  # noqa: F401
import time
from unittest.mock import patch
from tests.unit import test_patient_record_facts_storage as fixture
from app.services import patient_record_sourceqa_jobs as jobs
from app.services import patient_record_sourceqa_index as index


class LockBoundaryTests(fixture.FactStorageTests):
    def assert_rows_available(self, version_id, parse_run_id):
        started=time.monotonic()
        with self.connection() as peer:
            peer.execute("SET LOCAL lock_timeout='900ms'")
            peer.execute('SELECT parse_run_id FROM document_parse_runs WHERE parse_run_id=%s FOR UPDATE',(parse_run_id,))
            peer.execute('SELECT version_id FROM encounter_versions WHERE version_id=%s FOR UPDATE',(version_id,))
        self.assertLess(time.monotonic()-started,1)

    def test_projection_preparation_releases_both_rows_and_deduplicates(self):
        v,run,gid=self.create_facts()
        original=index.index_context
        calls=[]
        def slow(conn,version):
            calls.append(version['version_id'])
            self.assert_rows_available(v,run)
            jobs.prepare_index(v)  # Same-version peer must skip, even without row ownership.
            return original(conn,version)
        with self.connection() as conn:
            conn.execute('DELETE FROM patient_record_sourceqa_indexes WHERE version_id=%s',(v,))
        with patch.object(jobs,'get_conn',self.connection),patch.object(index,'index_context',side_effect=slow):
            jobs.prepare_index(v)
        self.assertEqual(calls,[v])
        with self.connection() as conn:
            self.assertEqual(index.index_row(conn,v)['status'],'pending')

    def test_vector_work_releases_both_rows(self):
        v,run,gid=self.create_facts()
        user=self.client_user()
        def vector(chunks,**kw):
            self.assert_rows_available(v,run)
            return len(chunks)
        with self.connection() as conn,patch.object(index,'authorize_retrieval_transmission'), \
             patch('app.retrieval.pg_fts.upsert_retrieval_chunks',side_effect=lambda chunks,**kw:len(chunks)), \
             patch('app.retrieval.vector_qdrant.upsert_semantic_chunks',side_effect=vector):
            index.build_index(conn,v,user)
        with self.connection() as conn:
            self.assertEqual(index.index_row(conn,v)['status'],'complete')

    def test_worker_artifact_validation_releases_both_rows(self):
        v,run,gid=self.create_facts()
        original=jobs.structures.current_row
        def slow(conn,version_id,parse_run_id):
            self.assert_rows_available(v,run)
            return original(conn,version_id,parse_run_id)
        with patch.object(jobs,'get_conn',self.connection), \
             patch.object(jobs.structures,'current_row',side_effect=slow), \
             patch.object(index,'load_user',return_value=self.client_user()), \
             patch.object(index,'build_index') as build:
            jobs.process_index(v)
        build.assert_called_once()
        self.assertIn('lease',build.call_args.kwargs)

    def test_projection_version_change_is_not_scheduled(self):
        v,run,gid=self.create_facts()
        original=index.index_context
        def change(conn,version):
            context=original(conn,version)
            with self.connection() as peer:
                peer.execute('UPDATE encounter_versions SET revision=revision+1 WHERE version_id=%s',(v,))
            return context
        with self.connection() as conn:
            conn.execute('DELETE FROM patient_record_sourceqa_indexes WHERE version_id=%s',(v,))
        with patch.object(jobs,'get_conn',self.connection),patch.object(index,'index_context',side_effect=change):
            jobs.prepare_index(v)
        with self.connection() as conn:
            self.assertIsNone(index.index_row(conn,v))

    def test_vector_version_directory_or_lease_change_cannot_publish(self):
        for change in ('version','directory','lease'):
            with self.subTest(change=change):
                v,run,gid=self.create_facts()
                with patch.object(jobs,'get_conn',self.connection):job=jobs.claim(v)
                self.assertIsNotNone(job)
                def vector(chunks,**kw):
                    self.assert_rows_available(v,run)
                    with self.connection() as peer:
                        if change=='version':
                            peer.execute('UPDATE encounter_versions SET revision=revision+1 WHERE version_id=%s',(v,))
                        elif change=='directory':
                            peer.execute("UPDATE patient_record_structures SET result_json=result_json::jsonb || '{\"changed\":true}'::jsonb WHERE version_id=%s",(v,))
                        else:
                            peer.execute("UPDATE patient_record_sourceqa_indexes SET lease_token='new-owner' WHERE version_id=%s",(v,))
                    return len(chunks)
                with self.connection() as conn,patch.object(index,'authorize_retrieval_transmission'), \
                     patch('app.retrieval.pg_fts.upsert_retrieval_chunks',side_effect=lambda chunks,**kw:len(chunks)), \
                     patch('app.retrieval.vector_qdrant.upsert_semantic_chunks',side_effect=vector), \
                     self.assertRaisesRegex(ValueError,'PATIENT_RECORD_CONTENT_CHANGED_RETRY'):
                    index.build_index(conn,v,self.client_user(),lease=job)
                with self.connection() as conn:
                    self.assertEqual(index.index_row(conn,v)['status'],'running')

    def client_user(self):
        from app.schemas.auth import CurrentUser
        return CurrentUser(user_id=self.owner,role='member',display_name='test',access_profile='standard',auth_method='test')


# Keep only this suite's tests; the fact regression suite is run separately.
for name in dir(fixture.FactStorageTests):
    if name.startswith('test_'):setattr(LockBoundaryTests,name,None)
