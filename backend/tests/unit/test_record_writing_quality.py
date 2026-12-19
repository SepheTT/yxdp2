"""Record-writing reader quality: run rows, navigation, citations, tables, hidden lines, budget reserve."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import hashlib
import unittest
from unittest.mock import patch

from app.services import author_result_service as author
from app.services.check_result_completion import (
    _writing_window_coverage, writing_reading_detail, writing_reading_notice,
)
from app.services.material_blocks import record_writing as writing, full_read
from app.services.patient_record_sourceqa_enhanced import (
    CITATION_PARSE_VERSION, writing_citations, writing_segments, writing_table_structure,
)
from app.services.skill_result_view_service import (
    NO_KNOWLEDGE_DOCS, WRITING_NO_KNOWLEDGE, with_run_warnings,
)
from backend.tests.unit.test_record_writing import detailed_fake_model, engine, original, prose, record_resolver, version


class CitationReadingTests(unittest.TestCase):
    def test_one_reading_splits_lists_keeps_prose_brackets_and_flags_other_markers(self):
        rows = {item['token']: (item['kind'], item['refs']) for item in writing_citations(
            '甲[S1, S2]乙[S3、S4]丙[待核实]丁[如无则填写无][S_user][user_request][链接](http://a)[]')}
        self.assertEqual(rows['[S1, S2]'], ('refs', ['S1', 'S2']))
        self.assertEqual(rows['[S3、S4]'], ('refs', ['S3', 'S4']))
        self.assertEqual(rows['[待核实]'][0], 'text')
        self.assertEqual(rows['[如无则填写无]'][0], 'text')
        self.assertEqual(rows['[链接]'][0], 'text')
        for token in ('[S_user]', '[user_request]', '[]'):
            self.assertEqual(rows[token][0], 'unknown')
        self.assertEqual(writing_segments('一句。[S1, S2]')[0]['evidence_refs'], ['S1', 'S2'])

    def test_new_runs_use_the_shared_reading_and_old_runs_keep_their_audited_one(self):
        text = '甲项。[S1][待核实]'
        self.assertEqual(writing.citation_tokens(text, dict(citation_parse_version=CITATION_PARSE_VERSION)),
                         (['S1'], []))
        self.assertEqual(writing.citation_tokens(text, {}), (['S1', '待核实'], ['待核实']))


class TableTests(unittest.TestCase):
    TABLE = '| 名称 | 数量 |\n| :--- | --- |\n| 甲 | 1。2 |[S1]\n| 乙 | 3 |\n'

    def test_header_and_separator_are_layout_and_each_row_is_one_claim(self):
        rows = writing_segments(self.TABLE)
        self.assertEqual([r['kind'] for r in rows], ['structure', 'structure', 'claim', 'claim'])
        self.assertEqual(rows[2]['evidence_refs'], ['S1'])
        # A pipe line without a following separator is ordinary text and keeps its own check.
        self.assertEqual(writing_segments('| 甲 | 结论 |\n下一行。')[0]['kind'], 'claim')
        self.assertFalse(writing_table_structure('| 甲 | 结论 |[S1]', '| --- | --- |'))
        self.assertTrue(writing_table_structure('| 名称 | 备注[选填] |', '| --- | --- |'))
        self.assertFalse(writing_table_structure('| 甲 | 结论 |', '\n| --- | --- |'))
        self.assertEqual(writing._support_text('[S1, S2]'), '')

    def test_source_and_mark_stay_inside_the_last_cell(self):
        body, tail = author._writing_table_annotated('| 甲 | 1 |', '【出处：R1】', '')
        self.assertEqual(body + '（待核）' + tail, '| 甲 | 1【出处：R1】（待核） |')
        self.assertEqual(author._writing_table_annotated('普通一句。', '【出处：R1】', ''), ('普通一句。【出处：R1】', ''))
        hidden = author._writing_hidden_line('| 甲 | 1 | 2 |\n', '标注的出处在本病历中不存在')
        self.assertEqual(hidden, '| 此行已隐去，请核对 | | |\n')


class TableConsumerTests(unittest.TestCase):
    PARTS = [dict(text='| 名称 | 数量 |\n| :--- | --- |\n'),
             dict(text='| 甲 | 1【出处：R1】', source_ids=['R1'], reason='所引原文中没有找到 1'), dict(text=' |\n')]

    def view(self):
        return dict(refs=dict(R1=dict(source_kind='record', quote='原文', document_name='合成文书')),
                    sections=[dict(key='s1', title='清单', text=''.join(p['text'] for p in self.PARTS),
                                   reader_parts=deepcopy(self.PARTS))])

    def test_workspace_units_and_batch_summary_keep_the_cell_boundary_after_the_link(self):
        from app.services.authoring_workspace_writing import project_result
        from app.services.report_blueprint_batch import _writing_paragraph
        unit = project_result('run', self.view())[0]
        self.assertEqual(unit['source_ids'], ['R1'])
        self.assertEqual([p.get('source_ids') for p in unit['reader_parts']], [None, ['R1'], None])
        paragraph = _writing_paragraph(self.view()['sections'][0], self.view()['refs'], {})
        self.assertIn('| 甲 | 1（出处：合成文书）（待核） |', paragraph)


class HiddenLineTests(unittest.TestCase):
    def test_hidden_line_keeps_list_marker_label_and_line_end_without_the_value(self):
        line = author._writing_hidden_line('*   **记录编号：** A123[S9]\n', '标注的出处在本病历中不存在')
        self.assertEqual(line, '*   **记录编号：** （此句已隐去：标注的出处在本病历中不存在，请核对）\n')
        self.assertNotIn('A123', line)
        # A label carrying a number is not kept; only the marker and the plain words stay.
        self.assertEqual(author._writing_hidden_line('- 第2次结果：阳性[S9]', '这句的出处没能核对'),
                         '- （此句已隐去：这句的出处没能核对，请核对）')

    def test_reason_words_are_plain_for_new_and_old_saved_messages(self):
        for message, words in (('本句出处编号不存在。', '标注的出处在本病历中不存在'),
                               ('本句仅导航材料不能作为事实出处。', '标注的出处是病历摘要，不能作为依据'),
                               ('本句出处未送达本次成文。', '标注的出处不在本次读取的病历内容里'),
                               ('', '这句的出处没能核对')):
            claim = dict(diagnostics=[dict(code='source_invalid', message=message)] if message else [])
            self.assertEqual(author._writing_block_words(claim), words)


class AliasSeriesTests(unittest.TestCase):
    def test_only_own_long_or_cited_alias_lists_leave_the_text(self):
        drop = author._writing_without_alias_series
        self.assertEqual(drop('检验报告单（S1-S130）、病案首页（出处：S7）。', 200), '检验报告单、病案首页。')
        self.assertEqual(drop('记录（S135-S140, S145, S149）', 200), '记录')
        for kept in ('影像（S1-S2）', '心音（S1、S2）', '范围（S1-S500）', '听诊可见S1增强，未见S2分裂。',
                     'MRI见S1神经根受压。', '心电图见S1Q3T3。', '依据S1S2判断。', '腰骶（S1-S9999999999）'):
            self.assertEqual(drop(kept, 200), kept)
        self.assertEqual(drop('见原文：S3、S4。', 200), '。')


class SectionTrimTests(unittest.TestCase):
    def engine(self):
        e = engine([original('原文。')])
        e.generation_mode, e.section_requirements = 'sections', e.requirements()
        e.active_generation_part = dict(response_attempts=[{}])
        return e

    def test_text_under_a_later_frozen_title_is_trimmed_with_an_audit_note(self):
        e = self.engine()
        prose = e.section_prose('## 票务安排\n票务已安排。[S1]\n\n**场地交接：**\n交接待完成。[S1]\n', 'ticketing')
        self.assertEqual(prose, '## 票务安排\n票务已安排。[S1]\n\n')
        self.assertEqual(e.active_generation_part['response_attempts'][-1]['later_sections_trimmed']['title'], '场地交接')

    def test_an_earlier_title_or_an_empty_kept_part_is_still_refused(self):
        e = self.engine()
        with self.assertRaises(writing.SectionShapeError):
            e.section_prose('## 票务安排\n票务已安排。[S1]\n## 活动背景\n背景。[S1]\n', 'ticketing')
        with self.assertRaises(writing.SectionShapeError):
            e.section_prose('## 票务安排\n## 场地交接\n交接待完成。[S1]\n', 'ticketing')

    def test_numbered_bold_requirement_title_with_a_parenthetic_note_is_repaired(self):
        e = self.engine()
        e.section_requirements = dict(e.section_requirements, ticketing='**二、票务清单（表格形式）**\n按原文列出。')
        prose = e.section_prose('二、票务清单（表格形式）\n票务已安排。[S1]\n', 'ticketing')
        self.assertTrue(prose.startswith('## 票务安排\n'))


class RunInputTests(unittest.TestCase):
    def test_answers_and_run_time_become_citable_rows_outside_originals(self):
        v = version()
        v['input_schema'] = dict(fields=[dict(key='ask_0123abcd', label='补充情况', type='text', asked_at_run=True)])
        texts = writing.run_input_texts(v, dict(inputs_json=dict(general_input=dict(ask_0123abcd='家属补充一项')),
                                                created_at='2026-12-09T10:30:00+08:00'))
        self.assertEqual([key for key, _ in texts], ['answers', 'run_time'])
        self.assertEqual(texts[0][1], '补充情况：家属补充一项')
        self.assertTrue(texts[1][1].startswith('报告生成时间（程序运行时刻，不是就诊或住院时间）：2026-12-09'))
        self.assertEqual([key for key, _ in writing.run_input_texts(version(), {})], ['run_time'])

        e = engine([original('原文。')])
        e.run_input_items = texts
        e.add_run_inputs(e.batches[0])
        materials = e.batches[0]['body']['materials']
        self.assertEqual([row.get('document_type') for row in materials[:2]], ['使用者填写', '运行时间'])
        self.assertEqual(len(e.batches[0]['originals']), 1)
        answer = materials[0]['ref']
        self.assertEqual(e.source_claims[answer]['source_kind'], writing.RUN_INPUT_KIND)
        subset = e.subset(e.batches[0], [])
        self.assertEqual([row['ref'] for row in subset['body']['materials']], [answer, materials[1]['ref']])
        resolved = e.source(answer, input_refs=[answer])
        self.assertEqual(resolved['text'], '补充情况：家属补充一项')
        saved = writing._checkpoint_source(e.sources[answer])
        self.assertEqual(saved, dict(source_kind=writing.RUN_INPUT_KIND, source=dict(
            source_ref='run_input:answers', source_kind=writing.RUN_INPUT_KIND, document_name='使用者填写',
            excerpt='补充情况：家属补充一项')))
        drafts, diagnostics = e.draft_claims(dict(sections=dict(context=['家属补充一项。[' + answer + ']'])),
                                             {answer, *e.batches[0]['mapping']}, keys=['context'])
        self.assertEqual(drafts['context'][0]['refs'], [answer])
        self.assertEqual(diagnostics, [])
        e.run_input_rows[answer]['text'] = '被改动的填写'
        with self.assertRaisesRegex(ValueError, 'writing_source_invalid'):
            e.source(answer)


class RunTimeCitationTests(unittest.TestCase):
    """The run-time row backs only a sentence that writes its own date/time."""

    def host(self):
        from backend.tests.unit.test_record_writing_deterministic import host
        e = host()
        e.run_input_items = [('answers', '补充情况：家属补充一项'),
                             ('run_time', writing.RUN_TIME_TEXT_PREFIX + '2026-12-09 10:30')]
        e.add_run_inputs(e.batches[0])
        by_ref = {claim['source_ref']: alias for alias, claim in e.source_claims.items()}
        return e, by_ref['receipt'], by_ref['run_input:run_time'], by_ref['run_input:answers']

    def audited(self, lines):
        from backend.tests.unit.test_record_writing_deterministic import generated
        e, rec, rt, ans = self.host()
        texts = [line.format(rec=rec, rt=rt, ans=ans) for line in lines]
        generated(e, '\n'.join('## ' + s.title + '\n' + t for s, t in zip(e.shape.sections, texts)))
        with record_resolver(e):
            e.audit_prose()
        rows = {s['section_key']: s for s in e.segments if s['kind'] == 'claim'}
        return e, rows, (rec, rt, ans)

    def test_undated_run_time_citation_is_dropped_dated_and_mixed_ones_keep_their_sources(self):
        e, rows, (rec, rt, ans) = self.audited([
            '请整粒吞服。[{rt}]', '报告生成时间：2026-12-09 10:30[{rt}]', '甲项已执行。[{rec}][{rt}]'])
        undated, dated, mixed = rows['context'], rows['ticketing'], rows['handoff']
        self.assertEqual(undated['status'], 'unreviewed')
        self.assertEqual([d['code'] for d in undated['diagnostics']], ['citation_missing'])
        self.assertEqual(undated['deterministic_audit']['valid_source_refs'], [])
        self.assertEqual(dated['status'], 'source_checked')
        self.assertEqual(dated['deterministic_audit']['valid_source_refs'], [rt])
        self.assertEqual(mixed['status'], 'source_checked')
        self.assertEqual(mixed['deterministic_audit']['valid_source_refs'], [rec])
        # The saved non-compact readback recomputes the same decision from the frozen marker.
        state = e.source_audit_state()
        self.assertEqual(state['run_time_citation_rule'], writing.RUN_TIME_CITATION_RULE)
        for segment in (undated, dated, mixed):
            self.assertTrue(writing.saved_writing_source_audit(
                state, segment, manifest_hash=state['audit_manifest_hash'])['completed'])

    def test_answers_row_is_untouched_and_runs_without_the_marker_keep_their_old_decision(self):
        e, rows, (rec, rt, ans) = self.audited(['家属补充一项。[{ans}]', '请整粒吞服。[{rt}]', '甲项已执行。[{rec}]'])
        self.assertEqual(rows['context']['status'], 'source_checked')
        self.assertEqual(rows['context']['deterministic_audit']['valid_source_refs'], [ans])
        legacy = dict(e.source_audit_state())
        legacy.pop('run_time_citation_rule')
        old = writing.writing_source_audit_decision(legacy, rows['ticketing'], manifest_hash=legacy['audit_manifest_hash'])
        self.assertEqual((old['result'], old['valid_source_refs']), ('source_available', [rt]))
        self.assertEqual(writing.run_time_refs_without_date(
            old['literal_audit'], [rt, ans], e.source_claims), [rt])

    def test_both_prompts_say_the_run_time_row_is_not_the_visit_time(self):
        for prompt in (writing.GENERATION, writing.DRAFT_GENERATION):
            self.assertIn('不是就诊时间', prompt)
            self.assertIn('只有写报告日期时才引用它', prompt)
            self.assertNotIn('需要当前日期时', prompt)


class NavigationTests(unittest.TestCase):
    def test_summary_unit_is_not_sent_but_its_range_completes_coverage(self):
        materials = [original('摘要：甲。', 'nav', 'r-nav'), original('原文正文。', 'u1', 'r1')]
        e = engine(materials)
        e.source_claims, e.original_aliases, e.original_index = {}, {}, {}
        full = e.batch(e.originals, {'nav'})
        self.assertEqual([row['text'] for row in full['body']['materials']], ['原文正文。'])
        self.assertEqual(len(e.navigation_originals), 1)
        e.coverage.observe(e.navigation_originals, stage='delivered')
        e.coverage.observe(e.navigation_originals, stage='processed')
        nav_ranges = e.coverage.receipt_ranges(e.navigation_originals, flattened=True)
        sent = [o for o in e.originals if o['source']['unit_id'] == 'u1']
        e.coverage.observe(sent, stage='delivered')
        e.coverage.observe(sent, stage='processed')
        reading = e.coverage.compact_summary()
        self.assertTrue(reading['source_read_complete'])
        drafts = {}
        window = dict(index=1, status='processed', sent=True, body_hash='h', sent_body_hash='h', request_hashes=['x'],
                      response_hash='r', drafts=drafts, drafts_hash=writing._support_hash(drafts),
                      ranges=e.coverage.receipt_ranges(sent, flattened=True))
        saved = dict(windowed_writing_version=writing.WINDOWED_WRITING_VERSION, draft_windows=[window])
        self.assertFalse(_writing_window_coverage(saved, reading, compact=True))
        self.assertTrue(_writing_window_coverage(dict(saved, navigation_ranges=nav_ranges), reading, compact=True))


class NavigationSendTests(unittest.TestCase):
    def test_direct_request_never_records_the_unsent_summary_as_sent(self):
        materials = [original('摘要：甲。', 'nav', 'r-nav'), original('原文正文。', 'u1', 'r1')]
        e = engine(materials)
        e.source_claims, e.original_aliases, e.original_index = {}, {}, {}
        e.batches = [e.batch(e.originals, {'nav'})]
        self.assertEqual([o['source']['source_ref'] for o in e.batches[0]['originals']], ['r1'])
        e.pending_batch = e.batches[0]
        e.budget.input_sent(e.generation_messages())
        self.assertTrue(e.batches[0]['sent'])
        self.assertTrue(e.registry.delivery_windows['r1']['actually_sent'])
        self.assertFalse(e.registry.delivery_windows['r-nav']['actually_sent'])

    def test_full_coverage_check_accepts_navigation_ranges_only_on_navigation_units(self):
        reading = dict(total_chars=4, manifest=dict(units=[dict(unit_id='nav', chars=2, navigation_only=True),
                                                            dict(unit_id='u1', chars=2)]))
        drafts = {}
        window = dict(index=1, status='processed', sent=True, body_hash='h', sent_body_hash='h', request_hashes=['x'],
                      response_hash='r', drafts=drafts, drafts_hash=writing._support_hash(drafts),
                      ranges=[dict(unit_id='u1', start=0, end=2)])
        saved = dict(windowed_writing_version=writing.WINDOWED_WRITING_VERSION, draft_windows=[window])
        self.assertTrue(_writing_window_coverage(dict(saved, navigation_ranges=[dict(unit_id='nav', start=0, end=2)]), reading))
        empty = dict(saved, draft_windows=[dict(window, ranges=[])])
        self.assertFalse(_writing_window_coverage(dict(empty, navigation_ranges=[
            dict(unit_id='nav', start=0, end=2), dict(unit_id='u1', start=0, end=2)]), reading))


class SemanticReviewTests(unittest.TestCase):
    def test_review_path_reads_lists_prose_brackets_and_checks_run_answers_literally(self):
        e = engine([original('甲项已完成。')])
        e.run_input_items = [('answers', '补充用量：50mg')]
        e.add_run_inputs(e.batches[0])
        draft = '活动背景\n甲项已完成。[S1, S1]\n备注[待核实]甲项已完成。[S1]\n补充用量50mg。[S2]\n补充用量70mg。[S2]\n'
        prose(e, draft)
        detailed_fake_model(e)
        with record_resolver(e):
            e.review_prose()
        claims = {s['text'].strip(): s for s in e.segments if s['kind'] == 'claim'}
        self.assertEqual(claims['甲项已完成。[S1, S1]']['status'], 'verified')
        self.assertEqual(claims['备注[待核实]甲项已完成。[S1]']['status'], 'verified')
        self.assertEqual(claims['补充用量50mg。[S2]']['status'], 'verified')
        wrong = claims['补充用量70mg。[S2]']
        self.assertEqual(wrong['status'], 'unreviewed')
        self.assertTrue(wrong['literal_audit']['unmatched'])


class MaterialLabelTests(unittest.TestCase):
    def test_his_rows_carry_the_record_document_type(self):
        e = engine([original('长期一项。', 'u1', 'r1')])
        e.manifest['identity']['source_kind'] = 'mda_medcase'
        e.manifest['units'][0]['data_source'] = 'LONGTERM_ORDER'
        e.source_claims, e.original_aliases, e.original_index = {}, {}, {}
        row = e.batch(e.originals, set())['body']['materials'][0]
        self.assertEqual(list(row), ['ref', 'document_type', 'text'])
        self.assertEqual(row['document_type'], '医嘱单（长期）')

    def test_pdf_rows_use_the_directory_document_name(self):
        e = engine([original('入院一段。', 'u1', 'r1')])
        e.context['directory'] = dict(items=[dict(document_id='d1', document_type='入院记录', unit_ids=['u1'])])
        e.source_claims, e.original_aliases, e.original_index = {}, {}, {}
        self.assertEqual(e.batch(e.originals, set())['body']['materials'][0]['document_type'], '入院记录')


class CompositionReserveTests(unittest.TestCase):
    def test_reserve_follows_measured_section_prompts_not_one_full_request_each(self):
        materials = [original(('布置会场。' + '原文内容。' * 330), str(i), 'r' + str(i)) for i in range(12)]
        e = engine(materials)
        e.semantic_review = e.optional_missing_check = False
        e.generation_mode, e.section_requirements = 'sections', e.requirements()
        e.budget.max_input = 6000
        e.reader.read.side_effect = [dict(items=[item], complete=True) for item in materials]
        e.context['source_kind'] = 'mda_medcase'
        e.originals = []
        e.prepare()
        self.assertTrue(e.draft_batches)
        size = e.request_size(e.draft_messages(e.draft_batches[0]))
        sections = len(e.shape.sections)
        reserve = e.composition_reserve()
        self.assertLess(reserve, sections * e.budget.max_input)
        e.budget.max_total_input = size + sections * e.budget.max_input - 1
        self.assertIsNone(e.draft_limit(size))  # the old fixed reservation stopped here
        e.budget.max_total_input = size + reserve - 1
        self.assertEqual(e.draft_limit(size), 'cumulative_input_cap')
        # Drafts already read raise the projected reservation.
        refs = list(e.draft_batches[0]['mapping'])
        drafts = {s.key: ['布置会场。[' + refs[0] + ']'] for s in e.shape.sections}
        e.draft_windows.append(dict(status='processed', drafts={k: [dict(text=v[0], refs=[refs[0]])]
                                                                for k, v in drafts.items()}))
        e.coverage.observe(e.draft_batches[0]['originals'], stage='delivered')
        e.coverage.observe(e.draft_batches[0]['originals'], stage='processed')
        self.assertGreater(e.composition_reserve(), reserve)

    def test_attempt_limit_allows_exactly_the_last_needed_call(self):
        e = engine([original('原文。')])
        e.budget.max_attempts = 1 + len(e.shape.sections)
        with patch.object(writing.RecordWriting, 'composition_reserve', return_value=0):
            self.assertIsNone(e.draft_limit(1))
            e.budget.attempts = 1
            self.assertEqual(e.draft_limit(1), 'model_attempt_cap')


class ReaderNoticeTests(unittest.TestCase):
    def test_unread_notice_is_one_plain_sentence_and_positions_stay_in_detail(self):
        reading = dict(manifest_complete=True, total_chars=1000, delivered_chars=420, processed_chars=400,
                       pending_read=[[3, 9]], pending_position_kind='unit', range_encoding=writing.CHECKPOINT_VERSION)
        self.assertEqual(writing_reading_notice(reading),
                         '病历较长，本次只读完了约4成，没读到的部分可能有遗漏；请重新运行或联系管理员。')
        self.assertNotIn('段', writing_reading_notice(reading))
        full = dict(reading, delivered_chars=1000, processed_chars=1000)
        self.assertNotIn('成', writing_reading_notice(full))
        self.assertNotIn('10', writing_reading_notice(full))
        self.assertIn('第 3 至 8 段原文', writing_reading_detail(reading))

    def test_running_result_does_not_conclude_how_much_was_read(self):
        # A mid-run checkpoint has read only part of the record; the share is a conclusion only once the run stops.
        from app.services.check_result_completion import derive
        from app.services.skill_result_view_service import completion_view
        reading = dict(manifest_complete=True, total_chars=1000, delivered_chars=50, processed_chars=50)
        notice = writing_reading_notice(reading)
        view = dict(kind='sections', notes=[notice, '别的说明'], sections=[], fields=[], refs={})
        report = dict(record_writing=dict(reading=reading))
        running = completion_view(view, report, completion=dict(state='processing', label='运行中', pending=[],
            manual=[], record_writing={}))
        self.assertEqual(running['notes'], ['别的说明'])
        self.assertNotIn(notice, str(running['attention']))
        stopped = completion_view(view, report, completion=dict(state='incomplete', label='未完成', pending=[],
            manual=[], record_writing={}))
        self.assertIn(notice, stopped['notes'])
        with patch('app.services.check_result_completion.record_writing_parts',
                   return_value=(reading, False, [], [])), \
                patch('app.services.material_blocks.record_writing.windowed_writing_present', return_value=True):
            active = derive(dict(record_writing=dict(reading=reading)), status='running')
            failed = derive(dict(record_writing=dict(reading=reading)), status='failed')
            finished = derive(dict(record_writing=dict(reading=reading)), status='success')
        self.assertNotIn('只读完了', str(active['pending']))
        self.assertIn('只读完了', str(failed['pending']))
        # A run that ended without reading everything keeps the notice and is not complete.
        self.assertIn('只读完了', str(finished['pending']))
        self.assertNotEqual(finished['state'], 'complete')

    def test_writing_without_reference_scope_says_so_only_when_a_sentence_lacks_a_source(self):
        view = dict(writing_metrics={}, sections=[dict(reader_parts=[dict(text='判断一句。', reason='这句没有标出处')])],
                    record_writing=dict(semantic_review=False))
        shown = with_run_warnings(view, [NO_KNOWLEDGE_DOCS], empty_knowledge_scope=True)
        self.assertIn(WRITING_NO_KNOWLEDGE, shown['warning_messages'])
        quiet = deepcopy(view)
        quiet['sections'][0]['reader_parts'] = [dict(text='一句。', source_ids=['R1'])]
        self.assertEqual(with_run_warnings(quiet, [NO_KNOWLEDGE_DOCS], empty_knowledge_scope=True)['warning_messages'], [])
        admin = with_run_warnings(view, [], admin=True, empty_knowledge_scope=True)
        self.assertIn(writing.SEMANTIC_REVIEW_NOTICE, admin['attention_technical'])
        self.assertFalse(any(writing.SEMANTIC_REVIEW_NOTICE in item['text'] for item in admin['attention']))



class EmptySectionReaskTests(unittest.TestCase):
    def test_an_empty_section_reask_asks_for_a_titled_one_sentence_statement(self):
        e = engine([original('合成原文。')])
        e.generation_mode, e.section_requirements = 'sections', e.requirements()
        e.semantic_review = e.optional_missing_check = False
        wire = ['## 活动背景\n', '## 活动背景\n可核对的原文。[S1]',
            '## 票务安排\n可核对的原文。[S1]', '## 场地交接\n可核对的原文。[S1]']
        requests = []

        def model(messages, tools, **kwargs):
            requests.append(deepcopy(messages))
            e.budget.input_sent(messages)
            return dict(content=wire[len(requests) - 1], finish_reason='stop')

        e.call_model = model
        e.generate()
        self.assertEqual(len(requests), 4)
        self.assertNotIn('确无符合要求的内容时，也要写出标题', requests[0][0]['content'])
        self.assertIn('确无符合要求的内容时，也要写出标题', requests[1][0]['content'])
        self.assertEqual([p['status'] for p in e.generation_parts], ['generated'] * 3)


if __name__ == '__main__':
    unittest.main()
