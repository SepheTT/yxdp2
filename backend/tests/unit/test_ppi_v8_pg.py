"""Apply the existing real-PG concurrency/cancellation suite to the v8 asset."""
from unittest.mock import patch
from tests.unit import test_ppi_v7_pg as v7
from app.services.ppi_review_workflow import fixed_definition


class ConcurrentTableV8PG(v7.ConcurrentTablePG):
    def configure(self, count=8, concurrency=6):
        def v8_definition(*args, **kwargs):
            kwargs['content_version']='v8'
            return fixed_definition(*args, **kwargs)
        with patch.object(v7,'fixed_definition',side_effect=v8_definition):
            super().configure(count=count,concurrency=concurrency)

    def test_explicit_v8_import_compiles_private_draft(self):
        import importlib.util
        import json
        import os
        from pathlib import Path
        from app.core.config import get_settings
        from app.services.ppi_review_workflow import definition_content_version
        root = Path(__file__).resolve().parents[3]
        spec = importlib.util.spec_from_file_location('ppi_import_v8',root/'scripts/import_ppi_review_workflow.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s",(self.owner,))
            doc_id,file_id='doc-'+self.sid,'file-'+self.sid
            conn.execute("INSERT INTO files(file_id,original_name,file_sha256,file_size_bytes,owner_user_id,storage_key,created_at) VALUES(%s,'synthetic-guideline.pdf','synthetic',1,%s,'synthetic-key','fixture')",(file_id,self.owner))
            conn.execute("INSERT INTO documents(document_id,owner_kind,created_at) VALUES(%s,'knowledge','fixture')",(doc_id,))
            conn.execute("""INSERT INTO kb_documents(doc_id,doc_title,doc_type,source_file_id,upload_status,parse_status,index_status,is_searchable,active_parse_run_id,created_at)
                VALUES(%s,'合成指南','guideline',%s,'success','success','success',true,'synthetic-parse','fixture')""",(doc_id,file_id))
            conn.commit()
            with patch.dict(os.environ,{'FEATURE_GENERAL_ENGINE':'true','FEATURE_GENERAL_WORKFLOW_V2':'true'}):
                get_settings.cache_clear()
                try:
                    result=module.import_draft(conn,user_id=self.owner,doc_ids=[doc_id],skill_code='v8-'+self.sid,content_version='v8')
                finally:
                    get_settings.cache_clear()
            skill=conn.execute('SELECT * FROM skills WHERE skill_id=%s',(result['skill_id'],)).fetchone()
            version=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(result['skill_version_id'],)).fetchone()
            self.assertEqual((skill['status'],skill['visibility_scope'],version['is_published']),('draft','user',0))
            definition=json.loads(version['compiled_dsl_json'])
            self.assertEqual(definition_content_version(definition),'v8')
            self.assertEqual(definition['nodes'][2]['config']['max_concurrency'],6)
            self.assertEqual(version['version_label'],'ppi-v8-20261006')
            self.assertEqual(version['validation_result'],'pass')
            self.assertFalse(result['published'])
