from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.schemas.authoring_form import parse_form, FormDescribeOutput
from app.services import nl_batch_flow_service as flow
from app.services import authoring_form_service as forms
from tests.unit import test_authoring_form_compile_pg as fixture


def batch_form(requirement='按科室统计', version='batch-single-version'):
    return parse_form(dict(mode='workflow', name='逐行检查再汇总', purpose='每行按已发布技能检查，最后按科室统计',
        cards=dict(schema_version='workflow_cards/v1', form_revision=0),
        batch_plan=dict(original_text='每行按已发布技能检查，最后按科室统计', object_kind='table', grouping='row',
            child_skill_id='batch-single', child_version_id=version, summary_requirement=requirement, confirmed=True)))


class BatchFlowSchemaTests(unittest.TestCase):
    def test_plain_words_and_summary_roundtrip_without_graph_authoring(self):
        f = batch_form()
        self.assertEqual(parse_form(f.model_dump()).batch_plan.original_text, f.batch_plan.original_text)
        suggestion = FormDescribeOutput(processing='table', multi_step=True, name='逐项检查', batch_plan=dict(
            object_kind='table', grouping='row', child_query='已发布技能', summary_requirement='按科室统计'))
        self.assertEqual(suggestion.batch_plan.summary_requirement, '按科室统计')

    def test_scope_and_missing_dependency_fail_before_construction(self):
        for patch_value, code in [({'unsupported_reason':'需要发消息'},'batch_flow_out_of_scope'),
            ({'confirmed':False},'batch_flow_confirm_single_required'), ({'grouping':'unspecified'},'batch_flow_grouping_required')]:
            f = batch_form(); f.batch_plan = f.batch_plan.model_copy(update=patch_value)
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, code):
                flow.assemble(None, f, user_id='u', is_admin=False)


class BatchFlowPGTests(unittest.TestCase):
    setUpClass = classmethod(fixture.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.FormCompilePGTests.tearDownClass.__func__)
    connection = fixture.FormCompilePGTests.connection
    setUp = fixture.FormCompilePGTests.setUp
    prepare = fixture.FormCompilePGTests.prepare
    generate = fixture.FormCompilePGTests.generate
    row = fixture.FormCompilePGTests.row

    def single(self):
        from app.services.batch_report_service import report_requirement
        with self.connection() as conn:
            conn.execute("""INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,
                execution_profile,status,visibility_scope,owner_user_id,created_at,updated_at)
                VALUES('batch-single','单对象检查','batch-single','general','general_task','general_flexible',
                'published','shared',%s,'fixture','fixture')""", (self.user,))
            shape = dict(version=1,kind='row',conclusion=dict(label='结论',options=['通过','问题']), fields=[],sections=[])
            conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,is_published,runtime_mode,
                runtime_status,input_schema_json,output_schema_json,created_at) VALUES('batch-single-version','batch-single',
                '正式单份',1,'deep_agent','ready',%s,%s,'fixture')""", (json.dumps({'fields':[dict(key='input',type='text',required=True)]}),
                json.dumps({'author_shape':shape,'batch_report':{'requirement':'子技能要求不变'}})))

    def test_form_generates_exact_wrapper_idempotently_and_keeps_parent_summary(self):
        from app.services.user_table_review import qualified_definition
        self.single()
        with self.connection() as conn:
            f = forms.create_form(conn, create_request_id=str(uuid4()), form=batch_form(), user_id=self.user, is_admin=True)
        p = self.prepare(f); self.assertFalse(p['issues'],p)
        a = self.generate(f,p); b = self.generate(f,p)
        self.assertEqual(a,b)
        v = self.row(a)
        self.assertTrue(qualified_definition(json.loads(v['compiled_dsl_json'])))
        self.assertEqual(json.loads(v['output_schema_json'])['batch_report'], {'requirement':'按科室统计'})
        with self.connection() as conn:
            other = forms.create_form(conn, create_request_id=str(uuid4()), form=batch_form('按问题统计'), user_id=self.user, is_admin=True)
        other_result = self.generate(other,self.prepare(other))
        self.assertNotEqual(a['skill_id'],other_result['skill_id'])
        self.assertEqual(json.loads(self.row(other_result)['output_schema_json'])['batch_report']['requirement'],'按问题统计')
        with self.connection() as conn:
            child = conn.execute("SELECT output_schema_json,authoring_meta_json FROM skill_versions WHERE skill_version_id='batch-single-version'").fetchone()
            self.assertEqual(json.loads(child['output_schema_json'])['batch_report']['requirement'],'子技能要求不变')
            self.assertNotIn('table_batch_entry',json.loads(child.get('authoring_meta_json') or '{}'))


if __name__ == '__main__': unittest.main()
