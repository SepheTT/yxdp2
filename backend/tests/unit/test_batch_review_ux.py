"""Synthetic input hints, future naming, and unchanged legacy workbook contract."""
from tests.support import test_env  # noqa: F401
from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
from io import BytesIO
import json
import hashlib
from openpyxl import load_workbook, Workbook
from app.services.table_review_entry_service import inspect_table
from app.services.table_review_export_service import workbook_bytes
from app.services.authoring_table_batch_service import materialize_table_batch_after_publish


class BatchReviewUXTests(TestCase):
    def test_download_names_are_profile_specific(self):
        from app.api.v1.skill_runs import export_table_review_endpoint
        from app.schemas.auth import CurrentUser
        actor=CurrentUser('synthetic-user','member','test','test')
        for kind in ('user_table_review/v1','ppi_table_review/v1'):
            with patch('app.services.table_review_service.summary',return_value={'kind':kind}), \
                 patch('app.services.table_review_export_service.workbook_bytes',return_value=b'xlsx'), \
                 patch('app.services.batch_export_presentation.register_export',return_value=Path('/tmp/synthetic.xlsx')):
                response=export_table_review_endpoint('synthetic-run',None,actor)
                self.assertEqual(response.headers['access-control-expose-headers'], 'Content-Disposition')
                disposition=response.headers['content-disposition']
                if kind=='ppi_table_review/v1':
                    self.assertIn('ppi-review.xlsx',disposition)
                else:
                    from urllib.parse import unquote
                    self.assertRegex(unquote(disposition),r'表格审核结果-\d{8}-\d{4}\.xlsx')

    def test_duplicate_identifier_hints_are_bounded_to_nonempty_values(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'synthetic.csv'
            path.write_text('处方号,另一编号,价格,规格\nSYN-001,x,1,20mg\nSYN-002,y,1,20mg\nSYN-002,y,1,20mg\n,,1,20mg\n,,1,20mg\n')
            view = inspect_table(path, generic=True)
            self.assertEqual(view['mapping']['group_key_field'], None)
            self.assertEqual(list(view['duplicate_values']), ['A','B'])
            self.assertEqual(view['duplicate_values']['A'], [dict(value='SYN-002',rows=[3,4])])
            self.assertNotIn('duplicate_values', inspect_table(path, generic=False))

    def test_duplicate_hint_uses_merged_identifier_and_ignores_formula(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'synthetic.xlsx'; book=Workbook(); sheet=book.active
            for row in [('订单ID','项目'),('SYN-001','a'),(None,'b'),('=1+1','c'),('=1+1','d')]: sheet.append(row)
            sheet.merge_cells('A2:A3'); book.save(path); book.close()
            view=inspect_table(path,generic=True)
            self.assertEqual(view['duplicate_values']['A'],[dict(value='SYN-001',rows=[2,3])])

    def test_new_batch_name_and_description_inherit_single_skill(self):
        row=dict(authoring_meta_json=json.dumps(dict(schema_version='general_authoring_apply_v1',table_batch_intent=dict(draft_id='draft'))),
            input_schema_json=json.dumps(dict(fields=[dict(key='input',type='text')])),is_published=True,owner_user_id='synthetic-owner',skill_name='合成审核技能')
        with patch('app.services.authoring_table_batch_service.fetch_one',side_effect=[row,{'role':'member'}]), \
             patch('app.services.authoring_table_batch_service.execute'), \
             patch('app.services.general_authoring_service._find_existing_apply',return_value=None), \
             patch('app.services.general_authoring_service.apply_general_workflow_v2_draft',return_value=dict(skill_id='batch',version_id='batch-v')) as apply:
            materialize_table_batch_after_publish(None,skill_id='single',version_id='single-v')
            draft=apply.call_args.kwargs['draft']
            self.assertEqual(draft['display_name'],'合成审核技能·表格批量')
            self.assertIn('「合成审核技能」',draft['description'])

    def test_existing_batch_is_reused_without_renaming(self):
        row=dict(authoring_meta_json=json.dumps(dict(schema_version='general_authoring_apply_v1',table_batch_intent=dict(draft_id='draft'))),
            input_schema_json=json.dumps(dict(fields=[dict(key='input',type='text')])),is_published=True,owner_user_id='synthetic-owner')
        with patch('app.services.authoring_table_batch_service.fetch_one',side_effect=[row,{'role':'member'}]), \
             patch('app.services.authoring_table_batch_service.execute'), \
             patch('app.services.general_authoring_service._find_existing_apply',return_value=dict(skill_id='existing',version_id='old')), \
             patch('app.services.general_authoring_service.apply_general_workflow_v2_draft') as apply:
            link=materialize_table_batch_after_publish(None,skill_id='single',version_id='single-v')
            self.assertEqual(link['skill_id'],'existing'); apply.assert_not_called()

    def test_content_release_never_synthesizes_or_renames_batch(self):
        row=dict(authoring_meta_json=json.dumps(dict(content_release=dict(schema_version='content_release_general_install/v1'),table_batch_entry={'skill_id':'transported'})))
        with patch('app.services.authoring_table_batch_service.fetch_one',return_value=row), \
             patch('app.services.general_authoring_service.apply_general_workflow_v2_draft') as apply:
            self.assertEqual(materialize_table_batch_after_publish(None,skill_id='single',version_id='single-v'),{'skill_id':'transported'})
            apply.assert_not_called()

    def test_legacy_ppi_workbook_matches_frozen_baseline(self):
        from tests.unit.test_ppi_review_s5 import rows_fixture
        from app.services.table_review_projection import project
        book=load_workbook(BytesIO(workbook_bytes(project(rows_fixture()))))
        try:
            snapshot=[dict(name=s.title,rows=[[dict(value=c.value,type=c.data_type,link=c.hyperlink.target if c.hyperlink else None) for c in row] for row in s]) for s in book]
            digest=hashlib.sha256(json.dumps(snapshot,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
            self.assertEqual(digest,'83b532afa4baac5ced9b744f474183818a214738f624fd5afa1556a5b3c8c620')
        finally:
            book.close()
