import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from docx import Document
from docx.oxml import OxmlElement

from app.services import ordinary_file_material as material


class OrdinaryFileMaterialTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.file = dict(original_name='doc.txt', source_channel='library_upload', file_id='file')
        self.actor = SimpleNamespace(user_id='actor', role='member')

    def prepare(self, filename, raw=None):
        path = self.root / filename
        if raw is not None:
            path.write_bytes(raw)
        self.file.update(original_name=filename, file_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        self.path = path

    def open(self):
        with patch('app.services.patient_record_run_context.load_user', return_value=self.actor), \
             patch('app.services.material_blocks.supplements.readable_file', return_value=(self.file, self.path)) as acl:
            result = material.open_material(None, file_id='file', user_id='actor')
        acl.assert_called_once_with(None, 'file', self.actor)
        return result

    def test_text_never_uses_inline_context_and_can_read_unchanged_tail(self):
        raw = '首段。\n\n  原格式' + '甲' * 9000
        self.prepare('doc.txt', raw.encode())
        self.file['inline_context'] = '其他文件正文'
        opened = self.open()
        self.assertEqual(opened.manifest(), self.open().manifest())
        self.assertNotIn('其他文件正文', repr(opened))
        self.assertNotIn('原格式', repr(opened.manifest()))
        position = (2, 0)
        collected = []
        while position:
            unit, start, end, position = opened.slice(*position)
            self.assertLessEqual(end - start, 4000)
            collected.append(unit.text[start:end])
        self.assertEqual(''.join(collected), raw.split('\n\n')[1])
        for bad in [(2, -1), (2, len(unit.text)), (3, 0), (True, 0)]:
            with self.assertRaisesRegex(ValueError, 'ordinary_file_cursor_invalid'):
                opened.slice(*bad)
        self.path.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'ordinary_file_source_changed'):
            self.open()

    def test_markdown_headings_and_literal_code_stay_in_original_order(self):
        raw = '# 第一节\n原文段落\n## 第二节\n\n~~~\n# 代码里的行\n~~~\n\n最后一段'
        self.prepare('doc.md', raw.encode())
        opened = self.open()
        self.assertEqual([unit.locator['kind'] for unit in opened.units],
                         ['heading', 'paragraph', 'heading', 'paragraph', 'paragraph'])
        self.assertEqual([unit.locator['title'] for unit in opened.units], ['第一节', '第一节', '第二节', '第二节', '第二节'])
        self.assertEqual(opened.units[3].text, '~~~\n# 代码里的行\n~~~')
        self.assertEqual(opened.gaps, ())

    def test_docx_keeps_body_order_tables_and_marks_nested_unrepresented_units(self):
        doc = Document()
        doc.add_heading('标题', 1)
        doc.add_paragraph('表前')
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).merge(table.cell(1, 0)).text = '合并项'
        table.cell(0, 1).text = '右上'
        table.cell(1, 1).text = '右下'
        nested = table.cell(1, 1).add_table(rows=1, cols=1)
        nested.cell(0, 0).text = '内嵌值'
        doc.add_paragraph('表后').add_run()._element.append(OxmlElement('w:drawing'))
        doc.save(self.root / 'doc.docx')
        self.prepare('doc.docx')
        opened = self.open()
        self.assertEqual([unit.text.strip() for unit in opened.units], ['标题', '表前', '合并项', '右上', '右下', '表后'])
        self.assertEqual([(unit.locator['row'], unit.locator['column']) for unit in opened.units if unit.locator['kind'] == 'table_cell'],
                         [(1, 1), (1, 2), (2, 2)])
        self.assertEqual([gap['kind'] for gap in opened.gaps], ['unrepresented_docx_content', 'unrepresented_docx_content'])

    def test_pdf_without_projection_returns_only_pinned_rejection_locations(self):
        from app.services import document_retrieval_gateway as gateway

        self.prepare('doc.pdf', b'not an inline parse source')
        identity = dict(exact=dict(doc_id='doc', active_parse_run_id='rejected', active_projection_id=None))
        gaps = [dict(page_no=page, identity=identity, reason='ocr_page_unreliable') for page in (1, 2)]
        with patch.object(material, 'fetch_all', return_value=[dict(doc_id='doc')]), \
             patch.object(gateway, 'resolve_retrieval_scope', side_effect=gateway.DocumentRetrievalGatewayError('missing')), \
             patch.object(gateway, 'open_canonical_children') as window, \
             patch.object(material.quality, 'unavailable_page_gaps', return_value=gaps) as unavailable:
            opened = self.open()
            self.assertEqual(opened.units, ())
            self.assertEqual([gap['page_no'] for gap in opened.gaps], [1, 2])
            unavailable.assert_called_once_with(None, user_id='actor', is_admin=False, file_id='file', doc_id='doc')
            window.assert_not_called()
            unavailable.return_value = []
            with self.assertRaisesRegex(ValueError, 'ordinary_file_pdf_projection_required'):
                self.open()

    def test_authoring_form_sample_cannot_be_promoted_to_main_input(self):
        self.prepare('doc.txt', b'sample')
        for channel in ('authoring_form_upload', 'chat_upload', 'patient_record_upload'):
            with self.subTest(channel=channel):
                self.file['source_channel'] = channel
                with self.assertRaisesRegex(ValueError, 'ordinary_file_library_selection_required'):
                    self.open()
