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

    def grouping_hint(self, text):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'synthetic.csv'
            path.write_text(text)
            view = inspect_table(path, generic=True)
            self.assertEqual(view['mapping']['group_key_field'], None)
            self.assertEqual(inspect_table(path, generic=False)['group_suggestion'], view['group_suggestion'])
            return view['group_suggestion']

    def test_grouping_hint_needs_continuation_or_consecutive_runs(self):
        # Continuation rows outrank a column whose values merely run together, and an
        # identifier outranks a running count (序号) that partitions the rows the same way.
        self.assertEqual(self.grouping_hint('序号,处方号,医生工号,药品\n1,SYN-001,D1,a\n,,D1,b\n2,SYN-002,D1,c\n,,D1,d\n,,D1,e\n'),
                         dict(column='B', value='SYN-002', rows=[4, 5, 6], continuation=True))
        # An operator number repeating across objects is no grouping, wherever it stands.
        self.assertIsNone(self.grouping_hint('处方号,医生工号,药品\nSYN-001,D1,a\nSYN-002,D2,b\nSYN-003,D1,c\n'))
        self.assertEqual(self.grouping_hint('处方号,医生工号,药品\nSYN-001,D1,a\nSYN-001,D1,b\nSYN-002,D2,c\nSYN-003,D1,d\n'),
                         dict(column='A', value='SYN-001', rows=[2, 3], continuation=False))
        # A value recurring apart, or a blank row before any value, is no grouping either.
        self.assertIsNone(self.grouping_hint('处方号,药品\nSYN-001,a\nSYN-002,b\nSYN-001,c\n'))
        self.assertIsNone(self.grouping_hint('处方号,药品\n,a\nSYN-001,b\n,c\n'))

    def test_grouping_hint_reads_merged_identifiers_and_never_formulas(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'synthetic.xlsx'; book=Workbook(); sheet=book.active
            for row in [('订单ID','项目'),('SYN-001','a'),(None,'b'),('SYN-002','c')]: sheet.append(row)
            sheet.merge_cells('A2:A3'); book.save(path); book.close()
            self.assertEqual(inspect_table(path,generic=True)['group_suggestion'],
                             dict(column='A', value='SYN-001', rows=[2, 3], continuation=False))
            formula=Path(tmp)/'formula.xlsx'; book=Workbook(); sheet=book.active
            for row in [('订单ID','项目'),('SYN-001','a'),('=1+1','b'),('=1+1','c')]: sheet.append(row)
            book.save(formula); book.close()
            self.assertIsNone(inspect_table(formula,generic=True)['group_suggestion'])

    def test_new_batch_name_and_description_inherit_single_skill(self):
        row=dict(authoring_meta_json=json.dumps(dict(schema_version='general_authoring_apply_v1',table_batch_intent=dict(draft_id='draft'))),
            input_schema_json=json.dumps(dict(fields=[dict(key='input',type='text')])),is_published=True,owner_user_id='synthetic-owner',skill_name='合成审核技能')
        with patch('app.services.authoring_table_batch_service.fetch_one',side_effect=[row,{'role':'member'}]), \
             patch('app.services.authoring_table_batch_service._batch_needs_test_publish',return_value=True), \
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
             patch('app.services.authoring_table_batch_service._batch_needs_test_publish',return_value=True), \
             patch('app.services.authoring_table_batch_service.execute'), \
             patch('app.services.general_authoring_service._find_existing_apply',return_value=dict(skill_id='existing',version_id='old')), \
             patch('app.services.general_authoring_service.apply_general_workflow_v2_draft') as apply:
            link=materialize_table_batch_after_publish(None,skill_id='single',version_id='single-v')
            self.assertEqual(link['skill_id'],'existing'); apply.assert_not_called()

    def test_content_release_never_synthesizes_or_renames_batch(self):
        row=dict(authoring_meta_json=json.dumps(dict(content_release=dict(schema_version='content_release_general_install/v1'),table_batch_entry={'skill_id':'transported'})))
        with patch('app.services.authoring_table_batch_service.fetch_one',return_value=row), \
             patch('app.services.authoring_table_batch_service._batch_needs_test_publish') as follow, \
             patch('app.services.general_authoring_service.apply_general_workflow_v2_draft') as apply:
            self.assertEqual(materialize_table_batch_after_publish(None,skill_id='single',version_id='single-v'),{'skill_id':'transported'})
            apply.assert_not_called()
            follow.assert_not_called()
