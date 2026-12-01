from tests.support import test_env  # noqa: F401

from copy import deepcopy
from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches
from PIL import Image

from app.schemas.report_blueprint import ReportBlueprint, default_blueprint
from app.services import general_task_service as tasks
from app.services.report_blueprint_service import SOURCE_GAP, render
from app.services.report_blueprint_word import WordTemplateError, render_word, sanitize_template


def template_fixture(*, dotx=False, external=False):
    document = Document()
    document.add_paragraph('旧正文')
    section = document.sections[0]
    section.top_margin = Inches(1.25)
    document.styles.add_style('合成模板样式', WD_STYLE_TYPE.PARAGRAPH)
    document.styles['Heading 1'].font.bold = True
    header = section.header.paragraphs[0]
    header.add_run('合成页眉 {{技')
    header.add_run('能名}} {{生成日期}}').bold = True
    image = BytesIO()
    Image.new('RGB', (2, 2), (40, 80, 120)).save(image, format='PNG')
    image.seek(0)
    header.add_run().add_picture(image)
    footer = section.footer.paragraphs[0]
    footer.text = '合成页脚'
    field = OxmlElement('w:fldSimple')
    field.set(qn('w:instr'), 'PAGE')
    footer._p.append(field)
    data = BytesIO()
    document.save(data)
    parts = unzip(data.getvalue())
    parts['word/comments.xml'] = b'<comments>Old secret comment</comments>'
    parts['word/embeddings/old.bin'] = b'Old embedded content'
    if dotx:
        parts['[Content_Types].xml'] = parts['[Content_Types].xml'].replace(
            b'wordprocessingml.document.main+xml', b'wordprocessingml.template.main+xml')
    if external:
        parts['word/_rels/document.xml.rels'] = parts['word/_rels/document.xml.rels'].replace(
            b'</Relationships>', b'<Relationship Id="rId999" Target="https://example.invalid" '
            b'TargetMode="External" Type="external"/></Relationships>')
    output = BytesIO()
    with ZipFile(output, 'w') as archive:
        for name, value in parts.items():
            archive.writestr(name, value)
    return output.getvalue()


def unzip(data):
    with ZipFile(BytesIO(data)) as archive:
        return {path: archive.read(path) for path in archive.namelist()}


def frozen_report(label, check, citation, *, rejected=False):
    item = dict(object_id='r1', object_label=label, check_id='alpha', check_label=check,
                conclusion_code='issue', conclusion='需处理', reason='合成原因', recommendation='合成建议',
                basis=[dict(role='object_original', source_ref='synthetic-ref', source_kind='table_object',
                            row=2,
                            source={'source_kind': 'table_object', 'source_ref': 'synthetic-ref',
                                    'document_name': '合成原件'}, quote=citation)])
    other = dict(object_id='r1', object_label=label, check_id='beta', check_label='第二项', conclusion_code='no_concern')
    if rejected:
        other.update(adoption_status='rejected', reason='不可发布')
    return dict(schema_version='check_items/v1', items=[item, other], completion={'status': 'complete'})


class ReportBlueprintTests(unittest.TestCase):
    def test_three_frozen_check_results_render_only_saved_conclusions_and_original_fields(self):
        cases = [
            ('用药记录', '剂量核对', '原始剂量记录', 'structured', 'MEDICATION', {'dose': '原始剂量记录'}),
            ('医保收费', '收费核对', '表内原始收费', 'table', None, {'entry': '表内原始收费'}),
            ('检查检验', '项目上限', '原始检验结果', 'structured', 'LAB_ITEM', {'value': '原始检验结果'}),
        ]
        for label, check, citation, source, row_type, original in cases:
            with self.subTest(source=label):
                raw = default_blueprint().model_dump()
                raw['single']['parts'].insert(0, dict(kind='source_table', id='original', title='原始资料',
                    source=source, row_type=row_type))
                raw['single']['parts'][1].update(check_ids=['alpha'], statuses=['issue', 'no_concern'],
                                                labels={'issue': '需跟进'})
                ledger = raw['single']['parts'][2]
                ledger.update(judgment_columns=[dict(key='beta', title='第二项结论')], statuses=['issue'],
                              labels={'not_checked': '缺少检查'})
                blueprint = ReportBlueprint.model_validate(raw)
                report = frozen_report(label, check, citation, rejected=True)
                self.assertEqual(render(blueprint, report)['blocks'][0]['note'], SOURCE_GAP)
                view = render(blueprint, report,
                              sources={(source, row_type): ({key: '原始值' for key in original}, [original])})
                self.assertEqual([block['id'] for block in view['blocks']], ['original', 'counts', 'findings'])
                self.assertEqual(view['blocks'][0]['rows'], [[citation]])
                self.assertEqual(view['blocks'][1]['rows'], [['需跟进', 1], ['未见问题', 0]])
                self.assertEqual(view['blocks'][2]['rows'][0][1], check)
                self.assertEqual(view['blocks'][2]['rows'][0][-1], '缺少检查')
                self.assertIn(citation, view['blocks'][2]['rows'][0][-2])
                self.assertIn('原表 · 第 2 行', view['blocks'][2]['rows'][0][-2])
                self.assertNotIn('不可发布', str(view))

    def test_prose_is_pooled_counted_and_only_marks_the_unverifiable_sentence(self):
        from app.services.report_blueprint_read import _safe_prose

        original = default_blueprint().model_dump()
        without = dict(output_schema={'report_blueprint': original})
        report = frozen_report('合成对象', '合成项目', '来自原件的文字')

        raw = deepcopy(original)
        raw['single']['parts'].extend(dict(kind='prose', id=key, title='合成段落', requirement='说明既有结论')
                                     for key in ('first', 'second'))
        version = dict(output_schema={'report_blueprint': raw})
        blueprint = ReportBlueprint.model_validate(raw)

        def model(messages, tools):
            request = json.loads(messages[1]['content'])
            self.assertEqual([part['id'] for part in request['parts']], ['first', 'second'])
            self.assertEqual(tools, [])
            return {'content': json.dumps({'first': [{'text': '沿用检查结果。', 'refs': ['P1'], 'judgments': []},
                                                      {'text': '异常引用 B99。', 'refs': ['B99']}],
                                            'second': [{'text': '建议保留原始记录。', 'refs': ['P1'], 'judgments': []}]})}

        callback = Mock(side_effect=model)
        with patch.object(tasks, '_result_text_model', return_value=callback) as prepare, \
                patch.object(tasks, '_author_result_json') as legacy:
            self.assertIsNone(tasks._single_result_json(without, {'output_object': report}, run_id='offline'))
            prepare.assert_not_called()
            saved = json.loads(tasks._single_result_json(version, {'output_object': report}, run_id='offline'))['prose']
            view = render(blueprint, report, prose=_safe_prose(report, saved))
            render_word(view)
            self.assertEqual(view, render(blueprint, report, prose=_safe_prose(report, saved)))
            self.assertEqual(prepare.call_count, 1)
            self.assertEqual(callback.call_count, 1)
            legacy.assert_not_called()
        good, bad = view['blocks'][2]['sentences']
        self.assertIsNone(good['note'])
        self.assertIn('来自原件的文字', good['refs'][0])
        self.assertEqual(bad['note'], '出处不成立')
        self.assertIsNone(view['blocks'][3]['sentences'][0]['note'])
        revoked = _safe_prose({'schema_version': report['schema_version'], 'items': []}, saved)
        self.assertEqual(revoked['first']['sentences'][0]['note'], '出处待核对')
        saved['first']['sentences'].append(dict(text='没有出处但包含受限内容。', refs=[], note='出处待核对'))
        restricted = _safe_prose(report, saved, restricted_context=True)
        self.assertNotIn('包含受限内容', str(restricted))
        self.assertTrue(all(not sentence['refs'] for part in restricted.values() for sentence in part['sentences']))
        changed = blueprint.model_copy(deep=True)
        changed.single.parts[2].requirement = '新的段落要求'
        self.assertEqual(render(changed, report, prose=saved)['blocks'][2]['sentences'], [])

    def test_word_uses_a_clean_rebuilt_template_and_stable_page_content(self):
        view = render(default_blueprint(), frozen_report('合成对象', '合成检查', '合成原文'))
        for dotx in (False, True):
            extension = 'dotx' if dotx else 'docx'
            with self.subTest(extension=extension):
                clean = sanitize_template(template_fixture(dotx=dotx), f'template.{extension}')
                exported = unzip(render_word(view, template=clean, skill_name='合成技能'))
                self.assertEqual(exported, unzip(render_word(view, template=clean, skill_name='合成技能')))
                self.assertIn('合成模板样式'.encode(), exported['word/styles.xml'])
                self.assertIn('合成技能'.encode(), exported['word/header1.xml'])
                self.assertNotIn('{{'.encode(), exported['word/header1.xml'])
                self.assertIn(b'PAGE', exported['word/footer1.xml'])
                self.assertIn('检查结果'.encode(), exported['word/document.xml'])
                self.assertIn(b'w:top="1800"', exported['word/document.xml'])
                self.assertNotIn('旧正文'.encode(), exported['word/document.xml'])
                self.assertNotIn('word/comments.xml', exported)
                self.assertNotIn('word/embeddings/old.bin', exported)
                self.assertIn('word/media/image1.png', exported)
        for name, data in [('macro.docm', template_fixture()), ('external.docx', template_fixture(external=True))]:
            with self.subTest(name=name), self.assertRaises(WordTemplateError):
                sanitize_template(data, name)

    def test_source_table_preserves_zero_false_and_empty_text_in_view_and_word(self):
        raw = default_blueprint().model_dump()
        raw['single']['parts'] = [dict(kind='source_table', id='original', title='原始资料',
                                     source='structured', row_type='LAB_ITEM')]
        blueprint = ReportBlueprint.model_validate(raw)
        fields = {key: key for key in ('zero', 'false', 'empty', 'null', 'absent')}
        row = dict(zero=0, false=False, empty='', null=None)
        view = render(blueprint, frozen_report('合成对象', '合成检查', '合成原文'),
                      sources={('structured', 'LAB_ITEM'): (fields, [row])})
        expected = ['0', 'False', '', '待核对', '待核对']
        self.assertEqual(view['blocks'][0]['rows'], [expected])
        self.assertEqual(view['blocks'][0]['note'], SOURCE_GAP)
        document = Document(BytesIO(render_word(view)))
        self.assertEqual([cell.text for cell in document.tables[0].rows[1].cells], expected)

    def test_valid_source_does_not_authorize_a_conflicting_prose_judgment(self):
        from app.services.report_blueprint_read import _safe_prose
        from app.services.report_blueprint_service import generate_prose

        raw = default_blueprint().model_dump()
        raw['single']['parts'].append(dict(kind='prose', id='summary', title='说明', requirement='概述检查'))
        blueprint = ReportBlueprint.model_validate(raw)
        report = frozen_report('合成对象', '合成检查', '可核对的原文')
        sentences = [
            dict(text='台账判定见下。该项未见问题。', refs=['P1'],
                 judgments=[dict(object_id='r1', check_id='alpha', status='no_concern')]),
            dict(text='建议保留原始记录。', refs=['P1'], judgments=[]),
            dict(text='该项未见问题。', refs=['P1']),
        ]
        saved = generate_prose(blueprint, report,
                               call_model=lambda _: {'content': json.dumps({'summary': sentences})})
        view = render(blueprint, report, prose=_safe_prose(report, saved))
        conflict, narrative, legacy = view['blocks'][-1]['sentences']
        self.assertEqual(conflict['note'], '段落判定与检查结果不一致，以检查结果为准')
        self.assertIn('合成检查：有问题', conflict['checks'])
        self.assertIn('可核对的原文', conflict['refs'][0])
        self.assertIsNone(narrative['note'])
        self.assertIn('合成检查：有问题', legacy['checks'])
        self.assertEqual(legacy['note'], '段落判定未经核对，以检查结果为准')
        document = Document(BytesIO(render_word(view)))
        paragraphs = [paragraph.text for paragraph in document.paragraphs]
        self.assertTrue(any('该项未见问题。' in text and conflict['note'] in text
                            for text in paragraphs))
        self.assertIn('合成检查：有问题', paragraphs)
        self.assertNotIn('台账判定', '\n'.join(paragraphs))
        self.assertTrue(any('建议保留原始记录。' in text and '不一致' not in text for text in paragraphs))

    def test_word_removes_invisible_header_and_footer_content_and_keeps_final_revisions(self):
        document = Document()
        section = document.sections[0]
        header = section.header.paragraphs[0]
        header.add_run('合成固定页眉')
        for tag, text in [('moveFrom', '被移出旧文字'), ('del', '已删除旧文字'),
                          ('moveTo', '移动后保留'), ('ins', '插入后保留')]:
            revision = OxmlElement('w:' + tag)
            revision.append(header.add_run(text)._r)
            header._p.append(revision)
        start, end = OxmlElement('w:moveFromRangeStart'), OxmlElement('w:moveFromRangeEnd')
        start.set(qn('w:id'), '7')
        end.set(qn('w:id'), '7')
        header._p.append(start)
        header.add_run('移动范围内的可见文字')
        header._p.append(end)
        for tag in ('vanish', 'webHidden'):
            run = header.add_run('隐藏旧文字' + tag)
            run._r.get_or_add_rPr().append(OxmlElement('w:' + tag))
        style = document.styles.add_style('合成隐藏样式', WD_STYLE_TYPE.CHARACTER)
        style.font.hidden = True
        derived = document.styles.add_style('合成派生样式', WD_STYLE_TYPE.CHARACTER)
        derived.base_style = style
        header.add_run('继承隐藏旧文字', style=derived)
        visible = header.add_run('显式可见文字', style=derived)
        visible.font.hidden = False
        footer = section.footer.paragraphs[0]
        footer.add_run('隐藏旧页脚').font.hidden = True
        field = OxmlElement('w:fldSimple')
        field.set(qn('w:instr'), 'PAGE')
        footer._p.append(field)
        data = BytesIO()
        document.save(data)
        view = render(default_blueprint(), frozen_report('合成对象', '合成检查', '合成原文'))
        for template in (sanitize_template(data.getvalue(), 'template.docx'), data.getvalue()):
            exported = unzip(render_word(view, template=template))
            header_xml, footer_xml = exported['word/header1.xml'], exported['word/footer1.xml']
            self.assertFalse('旧文字'.encode() in header_xml)
            self.assertFalse('旧页脚'.encode() in footer_xml)
            self.assertNotIn(b'moveFromRange', header_xml)
            for text in ('合成固定页眉', '移动后保留', '插入后保留', '显式可见文字', '移动范围内的可见文字'):
                self.assertIn(text.encode(), header_xml)
            self.assertIn(b'PAGE', footer_xml)

    def test_prose_backfills_the_cited_check_when_the_declared_check_differs(self):
        from app.services.report_blueprint_read import _safe_prose
        from app.services.report_blueprint_service import generate_prose

        raw = default_blueprint().model_dump()
        raw['single']['parts'].append(dict(kind='prose', id='summary', title='说明', requirement='概述检查'))
        blueprint = ReportBlueprint.model_validate(raw)
        report = frozen_report('合成对象', '甲项', '甲项原始记录')
        report['items'][1]['check_label'] = '乙项'
        sentences = [dict(text='本次检查见原文。', refs=['P1'],
                          judgments=[dict(object_id='r1', check_id='beta', status='no_concern')])]
        saved = generate_prose(blueprint, report,
                               call_model=lambda _: {'content': json.dumps({'summary': sentences})})
        view = render(blueprint, report, prose=_safe_prose(report, saved))
        sentence = view['blocks'][-1]['sentences'][0]
        self.assertEqual(sentence['checks'], ['甲项：有问题'])
        self.assertIn('与出处不一致', sentence['note'])
        self.assertIn('甲项原始记录', sentence['refs'][0])

    def test_word_removes_hidden_table_style_text_from_header(self):
        document = Document()
        section = document.sections[0]
        section.header.paragraphs[0].add_run('固定页眉')
        paragraph_base = document.styles.add_style('Hidden paragraph base', WD_STYLE_TYPE.PARAGRAPH)
        paragraph_base.font.hidden = True
        paragraph_style = document.styles.add_style('Hidden paragraph derived', WD_STYLE_TYPE.PARAGRAPH)
        paragraph_style.base_style = paragraph_base
        section.header.add_paragraph('段落样式隐藏旧文字', style=paragraph_style)
        base = document.styles.add_style('Hidden table base', WD_STYLE_TYPE.TABLE)
        base.font.hidden = True
        style = document.styles.add_style('Hidden table derived', WD_STYLE_TYPE.TABLE)
        style.base_style = base
        table = section.header.add_table(1, 1, Inches(3))
        table.style = style
        paragraph = table.cell(0, 0).paragraphs[0]
        paragraph.add_run('表格样式隐藏旧文字')
        paragraph.add_run('表格显式可见文字').font.hidden = False
        field = OxmlElement('w:fldSimple')
        field.set(qn('w:instr'), 'PAGE')
        section.footer.paragraphs[0]._p.append(field)
        data = BytesIO()
        document.save(data)

        template = sanitize_template(data.getvalue(), 'template.docx')
        for parts in (unzip(template), unzip(render_word({'blocks': []}, template=template)),
                      unzip(render_word({'blocks': []}, template=data.getvalue()))):
            header = parts['word/header1.xml']
            self.assertNotIn('表格样式隐藏旧文字'.encode(), header)
            self.assertNotIn('段落样式隐藏旧文字'.encode(), header)
            self.assertIn('表格显式可见文字'.encode(), header)
            self.assertIn('固定页眉'.encode(), header)
            self.assertIn(b'PAGE', parts['word/footer1.xml'])
