"""Apply the existing real-PG concurrency/cancellation suite to the v9 asset."""
from unittest.mock import patch
from tests.unit import test_ppi_v7_pg as v7
from app.services.ppi_review_workflow import fixed_definition


class ConcurrentTableV9PG(v7.ConcurrentTablePG):
    def configure(self, count=8, concurrency=6):
        def v9_definition(*args, **kwargs):
            kwargs['content_version']='v9'
            return fixed_definition(*args, **kwargs)
        with patch.object(v7,'fixed_definition',side_effect=v9_definition):
            super().configure(count=count,concurrency=concurrency)

    def test_explicit_v9_import_compiles_private_draft(self):
        import importlib.util
        import json
        import os
        from pathlib import Path
        from app.core.config import get_settings
        from app.services.ppi_review_workflow import definition_content_version
        root = Path(__file__).resolve().parents[3]
        spec = importlib.util.spec_from_file_location('ppi_import_v9',root/'scripts/import_ppi_review_workflow.py')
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
                    result=module.import_draft(conn,user_id=self.owner,doc_ids=[doc_id],skill_code='v9-'+self.sid,content_version='v9')
                finally:
                    get_settings.cache_clear()
            skill=conn.execute('SELECT * FROM skills WHERE skill_id=%s',(result['skill_id'],)).fetchone()
            version=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(result['skill_version_id'],)).fetchone()
            self.assertEqual((skill['status'],skill['visibility_scope'],version['is_published']),('draft','user',0))
            definition=json.loads(version['compiled_dsl_json'])
            self.assertEqual(definition_content_version(definition),'v9')
            self.assertEqual(definition['nodes'][2]['config']['max_concurrency'],6)
            self.assertEqual(version['version_label'],'ppi-v9-20261006')
            self.assertEqual(version['validation_result'],'pass')
            self.assertFalse(result['published'])

    def test_real_forms_freeze_preview_hash_rebuild_resume_and_matcher_drift(self):
        from copy import deepcopy
        from types import SimpleNamespace
        from openpyxl import load_workbook
        from tests.unit.test_table_review_pg import ORIGINAL_READ_MATERIAL
        from app.services import table_review_service as table
        from app.services.table_prescription_material import prepare_table_prescriptions
        from tests.unit.test_ppi_review_s1s2 import MAPPING
        from app.services.terminology_vocabulary import load_seed, MATCHER_V2
        from app.services.ppi_review_content import clinical_policy_facts
        from app.services.general_workflow_v2_executors import NodeFailure
        import json
        self.configure(count=1, concurrency=1)
        wb = load_workbook(self.path)
        for coordinate, value in {'C2':'反流性食管炎', 'E2':'雷贝拉唑肠溶片', 'F2':'10mg',
                                  'G2':'7粒', 'H2':'10mg', 'I2':'qd', 'J2':'口服(口服)'}.items():
            wb.active[coordinate] = value
        wb.save(self.path); wb.close()
        self.material = prepare_table_prescriptions(self.path, file_id='synthetic', sheet='synthetic',
            header_rows=[1], data_start_row=2, column_mapping=MAPPING)
        original = deepcopy(self.material)
        self.ctx.runtime_options = {'table_material_hash': table.digest(original)}
        with self.connection() as conn:
            conn.execute('DELETE FROM workflow_v2_iteration_items WHERE parent_run_id=%s', (self.parent,))
            conn.execute("UPDATE general_runs SET inputs_json='{}' WHERE run_id=%s", (self.parent,))
        items = table.freeze(self.ctx, self.material)
        self.assertEqual(json.loads(items[0]['judgement'])['institution_policy_facts']['dose_policy']['required_verdict'], '合理')
        with self.connection() as conn:
            row, marker = table.marker_for(conn, self.parent)
            self.assertEqual(marker['matcher_version'], MATCHER_V2)
            self.assertEqual(marker['preview_material_hash'], table.digest(original))
            self.assertNotEqual(marker['material_hash'], marker['preview_material_hash'])
            with patch('app.services.patient_record_run_context.load_user', return_value=SimpleNamespace(role='member')), \
                 patch('app.services.general_task_service._resolve_runtime_files', return_value=[{'stored_path':str(self.path)}]):
                rebuilt = ORIGINAL_READ_MATERIAL(conn, self.inputs, self.owner, marker)
            self.assertEqual(rebuilt, self.material)
            table.revalidate(conn, row, marker, material=rebuilt)
            wrong = dict(marker, matcher_version='whole-cell/v1')
            with self.assertRaises(NodeFailure): table.revalidate(conn, row, wrong, material=rebuilt)
        saved = json.loads(self.rows()[0]['frozen_input_json'])
        self.assertEqual(saved['matcher_version'], MATCHER_V2)
        self.assertEqual(saved['medications'][0]['supply_days']['terminology']['route']['concept_id'], 'oral')
        self.assertEqual(clinical_policy_facts(saved, 'v9')['dose_policy']['required_verdict'], '合理')
        table.freeze(self.ctx, self.material)
        table.execute_items(self.ctx, self.value)
        table.execute_items(self.ctx, lambda *a:self.fail('saved v9 success re-executed'))
