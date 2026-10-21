"""A "一份材料" capability cannot read the table files its input description promises."""
from tests.support import test_env  # noqa: F401

import unittest

from app.schemas.authoring_form import AuthoringFormInput
from app.services import authoring_form_compile_service as compile
from tests.unit import test_authoring_form_external_operations as external


class MaterialTableInputTests(unittest.TestCase):
    catalog = external.FormExternalOperationTests.catalog

    def codes(self, processing, input_text):
        form = AuthoringFormInput(name='处方点评', purpose='点评处方', input=input_text, output='列出问题', processing=processing)
        errors, notices, _, _ = compile.deterministic_form_checks(form, self.catalog(), [], bundle=[], asset_errors=[])
        return [e['code'] for e in errors], notices

    def test_material_with_a_spreadsheet_input_must_change(self):
        for text in ('上传处方 PDF 或 xlsx 表格', '一张 Excel 处方表', '导出的 CSV'):
            with self.subTest(text=text):
                codes, _ = self.codes('material', text)
                self.assertIn('form_material_table_input', codes)

    def test_pdf_material_and_table_processing_pass(self):
        self.assertNotIn('form_material_table_input', self.codes('material', '上传处方 PDF，含用药表格')[0])
        self.assertNotIn('form_material_table_input', self.codes('table', '上传 xlsx 处方表')[0])

    def test_no_unconditional_no_limit_assurance(self):
        _, notices = self.codes('material', '上传处方 PDF')
        self.assertFalse(any('未发现平台硬限制' in n for n in notices))


if __name__ == '__main__':
    unittest.main()
