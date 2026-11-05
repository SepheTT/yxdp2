from tests.support import test_env  # noqa: F401
from io import BytesIO
import unittest
from openpyxl import load_workbook
from app.services.skill_result_view_service import author_rows_xlsx


class ExportSourceTests(unittest.TestCase):
    def test_shared_source_is_written_once_with_all_field_labels(self):
        source = dict(document_id='d', document_name='资料.pdf', page_no=2,
                      unit_id='u', start=0, end=4, quote='原文甲段')
        shape = dict(version=1, kind='row', fields=[dict(key=k, label=v, type='text') for k,v in (('f1','结论甲'), ('f2','结论乙'))])
        view = dict(fields=[dict(key='f1', value='甲', sources=['B1']),
                            dict(key='f2', value='乙', sources=['B1', 'B2', 'B3'])],
                    sections=[], conclusion=None, refs={'B1': source, 'B2': dict(source),
                    'B3': dict(source, unit_id='v', quote='另一段原文')})
        sheet = load_workbook(BytesIO(author_rows_xlsx(shape, [dict(label='对象', display='完成', view=view)]))).active
        values = list(sheet.values)
        cell = values[1][values[0].index('出处')]
        self.assertEqual(cell.count('原文甲段'), 1)
        self.assertIn('结论甲、结论乙', cell)
        self.assertIn('另一段原文', cell)

