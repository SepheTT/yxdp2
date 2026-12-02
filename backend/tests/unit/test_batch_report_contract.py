"""Report requirements are version content, and detail cells never infer numeric types."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from io import BytesIO
import unittest
from openpyxl import load_workbook
from app.schemas.authoring_form import AuthoringFormInput
from app.schemas.author_shape import AuthorShape, ShapeConfirmation, output_hash, shape_hash
from app.schemas.general_authoring import AuthoringOutputSchema
from app.services.authoring_form_assembler import assemble_form_candidate, form_shape
from app.services.general_authoring_service import _output_schema
from app.services.skill_result_view_service import table_object_attributes, author_rows_xlsx
from app.services.general_skill_release_codec import general_skill_content_hash, project_general_skill_content
from tests.unit.test_general_skill_release_codec import fixture

SHAPE = dict(kind='row', conclusion=dict(label='结果', options=['完成']), fields=[], sections=[])


class BatchReportContractTests(unittest.TestCase):
    def test_detail_same_multi_zero_and_leading_zero_are_text(self):
        attributes = table_object_attributes(dict(rows=[dict(fields={'工号': '0012', '科室': '内科', '金额': 0}),
            dict(fields={'工号': '0012', '科室': '外科', '金额': 0})]))
        self.assertEqual(attributes, {'原表·工号': '0012', '原表·科室': '内科；外科', '原表·金额': '0'})
        sheet = load_workbook(BytesIO(author_rows_xlsx(SHAPE, [dict(label='01', display='完成', object_attributes=attributes)]))).active
        self.assertEqual(sheet.title, '明细')
        self.assertEqual([c.value for c in sheet[2]][-3:], ['0012', '内科；外科', '0'])
        self.assertTrue(all(c.data_type == 's' for row in sheet for c in row if c.value is not None))

    def test_only_historical_requirement_survives_content_projection(self):
        form = AuthoringFormInput(name='汇总', purpose='统计汇总', processing='encounter', output='输出结果', batch_report={'requirement': '按科室统计'})
        shape = AuthorShape.model_validate(SHAPE)
        form.author_shape = shape
        form.author_shape_confirmation = ShapeConfirmation(shape_hash=shape_hash(shape), output_hash=output_hash(form.output, form.batch_report))
        spec = assemble_form_candidate(form, checks=[], bundle_files=[dict(path="README.md", content="使用说明")], resources=[])['skill_spec']
        normalized = _output_schema(spec)
        self.assertNotIn('batch_report', normalized)
        historical = {**normalized, 'batch_report': {'requirement': '按科室统计'}}
        self.assertEqual(AuthoringOutputSchema.model_validate(historical).batch_report.requirement, '按科室统计')
        p = fixture(); p['version']['output_schema'] = historical
        self.assertEqual(project_general_skill_content(p)['version']['output_schema']['batch_report'], {'requirement': '按科室统计'})
        changed = deepcopy(p); changed['version']['output_schema']['batch_report']['requirement'] = '按状态统计'
        self.assertNotEqual(general_skill_content_hash(p), general_skill_content_hash(changed))
        form.batch_report.requirement = '新要求'
        self.assertIsNone(form_shape(form))

    def test_old_hash_stays_valid_and_blank_requirement_is_explicit_content(self):
        shape = AuthorShape.model_validate(SHAPE)
        form = AuthoringFormInput(name='旧版本', output='结果', author_shape=shape,
            author_shape_confirmation=ShapeConfirmation(shape_hash=shape_hash(shape), output_hash=output_hash('结果')))
        self.assertIsNotNone(form_shape(form))
        self.assertNotEqual(output_hash('结果'), output_hash('结果', {'requirement': ''}))
