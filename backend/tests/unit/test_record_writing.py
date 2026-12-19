"""Whole-source writing: real budgets/validator, synthetic transport and DB boundaries."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import httpx

from app.services.material_blocks import record_writing as writing, full_read
from app.services.tool_loop_budget import ToolLoopBudget, ToolLoopBudgetExceeded
from app.services.tool_runtime.document_delivery import DocumentDelivery
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services import patient_record_result_contract as contract


def version():
    from app.services.material_blocks.templates import resolve_template
    template = resolve_template(dict(id='check_one_record', version=1, variant='general_record_check'))
    plan = template.default_plan()
    plan['reading_scope'] = dict(mode='full_bound_source')
    return dict(runtime_mode='deep_agent', execution_protocol='tool_runtime_v1', evidence_required=True,
        input_schema=template.catalog(privileged=True)['input_schema'],
        skill_config=dict(creation_intent=dict(kind='writing'), record_reading_contract='bound_document_v1',
        material_plan=plan,
        writing_section_requirements=dict(context='按原文说明活动背景。',ticketing='按原文说明票务安排。',
            handoff='按原文说明交接状态。')), output_schema=dict(result_contract={'kind': 'patient_record_report'}, author_shape=dict(
            kind='sections', sections=[dict(key='context', title='活动背景'),
                dict(key='ticketing', title='票务安排'), dict(key='handoff', title='场地交接')], show='all')))


def original(text, uid='u', ref='receipt'):
    return dict(text=text, source=dict(unit_id=uid, source_ref=ref, start=0, end=len(text),
        citation_eligible=True, source_role='object', source_kind='record', quality='readable',
        general_run_id='run', encounter_id='e', version_id='v', parse_run_id='p', upload_document_id='d', page_no=1))


def engine(materials):
    e = writing.RecordWriting.__new__(writing.RecordWriting)
    e.version = version(); e.shape = writing.declaration(e.version)
    e.prompt, e.user_input = '作者冻结背景', '按作者要求整理全文'
    e.context = dict(source_kind='pdf', encounter_id='e', version_id='v')
    e.conn = None; e.run_ctx = SimpleNamespace(run_id='run'); e.cancelled = lambda:False
    e.kwargs = dict(model='offline-synthetic', max_tokens=128)
    e.manifest = dict(manifest_id='frozen', manifest_complete=True, gaps=[], identity=dict(
        general_run_id='run', encounter_id='e', version_id='v', parse_run_id='p', document_id='d', source_kind='pdf'),
        total_chars=sum(len(o['text']) for o in materials), units=[dict(unit_id=o['source']['unit_id'],
            chars=len(o['text']), page_no=1, content_version=hashlib.md5(o['text'].encode()).hexdigest()) for o in materials])
    e.coverage = full_read.Coverage(e.manifest); e.coverage.observe(materials, stage='acquired')
    e.registry = HostReceiptRegistry(request_id='run', run_id='run', scope='skill_kb')
    e.registry.windowed_delivery = True
    for o in materials:
        s = o['source']
        e.registry.prepare_window(s['source_ref'], start=0, end=len(o['text']), text=o['text'], source=s)
        e.registry.return_window(s['source_ref'])
    e.budget = ToolLoopBudget(SimpleNamespace())
    e.steps, e.facts, e.fact_keys, e.rejected = [], [], {}, []
    e.delivery = DocumentDelivery(e.registry, e.budget, e.steps)
    e.prepared_rows, e.prepared_keys, e.fact_serial = [], {}, 0
    e.max_steps, e.logical_calls, e.tool_calls = 30, 0, 0
    e.originals, e.checks, e.sent_checks = deepcopy(materials), {}, set()
    e.source_claims, e.sources = {}, {}
    e.prose, e.segments, e.diagnostics, e.sections, e.issues = '', [], [], [], []
    e.review = dict(status='pending', batches=[])
    e.generation_mode, e.section_requirements = 'whole', None
    e.optional_missing_check = True
    e.semantic_review = True
    e.source_audit_receipts = {}
    e.generation_parts, e.active_generation_part = [], None
    e.draft_batches, e.draft_windows, e.section_plans = [], [], {}
    e.source_priority_fallback = False
    e.original_aliases, e.original_index = {}, {}
    e.run_input_rows, e.navigation_originals, e.navigation_ranges = {}, [], []
    e.run_input_items = []
    e.active_sent_refs = None
    e.stop_reason = e.pending_batch = e.pending_review = None
    e.tools = SimpleNamespace(schemas=[], executors={})
    e.reader = Mock(); e.progress = Mock(); e.save = Mock()
    e.batches = [e.batch(e.originals, set())]
    def observe(messages):
        e.delivery.input_sent(messages)
        e.input_sent(messages)
    e.budget.input_observer = observe
    return e


def sent(e):
    e.pending_batch = e.batches[0]
    e.budget.input_sent(e.generation_messages())


def add_table_gap(e):
    e.manifest.update(pages=[dict(page_no=1), dict(page_no=89)],
        gaps=[dict(code='table_original_unavailable', page_no=89, unit_id='table')])
    e.manifest['units'].append(dict(unit_id='table', page_no=89, unit_type='table',
        chars=0, content_version=hashlib.md5(b'').hexdigest()))
    e.coverage = full_read.Coverage(e.manifest)
    e.coverage.observe(e.originals)
    e.batches = [e.batch(e.originals, set())]


def record_resolver(e):
    def resolve(conn, run_id, claim, **kwargs):
        o = next((o for o in e.originals if o['source']['source_ref'] == claim['source_ref']), None)
        if o is None:
            return None, 'frozen_identity_mismatch'
        return dict(o['source'], excerpt=o['text']), None
    return patch.object(contract, '_record_ref', side_effect=resolve)


def supported(messages):
    p = json.loads(messages[1]['content'])
    return dict(candidate_hash=p['candidate']['candidate_hash'], evidence_hash=p['evidence_hash'],
        support_assessment='complete', answer_support='direct', task_completeness='complete',
        applicability_boundary='within_source_scope', segment_reviews=[dict(segment_id=s['segment_id'],
            verdict='supported', evidence_refs=s['evidence_unit_refs']) for s in p['candidate']['segments']], diagnostics=[])


def fake_model(e, change=None, observe=True):
    def model(messages, tools, **kwargs):
        if observe:
            e.budget.input_sent(messages)
        raw = supported(messages)
        if change:
            change(raw, json.loads(messages[1]['content']))
        return dict(content=writing.encoded(raw), finish_reason='stop')
    e.call_model = Mock(side_effect=model)


def detailed_supported(messages):
    """Current private writing receipt; original helpers retain legacy shape."""
    raw = supported(messages)
    payload = json.loads(messages[1]['content'])
    by_ref = {u['citation']:u for u in payload['evidence']}
    details = []
    for segment in payload['candidate']['segments']:
        supports = []
        for alias in segment['evidence_unit_refs']:
            unit = by_ref[alias]
            ranges = (unit.get('source_metadata') or {}).get('physical_unit_ranges')
            quotes = [unit['text'][r['start']:r['end']] for r in ranges] if ranges else [unit['text']]
            supports.extend(dict(ref=alias, quote=quote) for quote in quotes)
        details.append(dict(segment_id=segment['segment_id'], assertions=[dict(text=segment['text'],
            verdict='supported', supports=supports)]))
    raw['support_details'] = details
    return raw


def detailed_fake_model(e, change=None, observe=True):
    def current(raw, payload):
        raw['support_details'] = detailed_supported([{}, dict(content=writing.encoded(payload))])['support_details']
        if change is not None:
            change(raw, payload)
    fake_model(e, current, observe=observe)


def prose(e, body):
    sent(e)
    e.accept_prose(body)


class RecordWritingTests(unittest.TestCase):
    def test_large_writing_checkpoint_keeps_counts_without_copying_record(self):
        from app.services.check_result_completion import record_writing_parts, writing_reading_detail, writing_reading_notice

        sentinel = '合成原文片段不应进入检查点'
        materials = [original(sentinel, f'unit-{i}', f'receipt-{i}') for i in range(6400)]
        e = engine(materials)
        e.semantic_review = e.optional_missing_check = False
        for unit in e.manifest['units']:
            unit.update(locator=dict(snapshot_id='s' * 64, manifest_sha256='m' * 64,
                detail_id='det-' + unit['unit_id'], snapshot_sha256='d' * 64,
                detail_start=0, detail_end=len(sentinel)),
                document_ids=['doc-' + 'x' * 100], classification='classified')
        e.draft_batches = [e.batches[0]]
        e.conn = Mock()
        e.save = writing.RecordWriting.save.__get__(e)

        def report_owner(conn, run_id, draft, registry, **kwargs):
            return dict(output_object=deepcopy(draft), output='', audit=dict(rejections=[]), warnings=[])

        with patch('app.services.material_blocks.transaction.validate_report', side_effect=report_owner), \
                patch.object(writing, 'execute') as execute:
            e.save()
        encoded_checkpoint, _, encoded_author, _ = execute.call_args.args[2]
        encoded_checkpoint, encoded_author = encoded_checkpoint.encode(), encoded_author.encode()
        self.assertLessEqual(len(encoded_checkpoint), 5_000_000)
        self.assertLessEqual(len(encoded_checkpoint) + len(encoded_author), 5_000_000)
        self.assertNotIn(sentinel.encode(), encoded_checkpoint + encoded_author)
        e.conn.commit.assert_called_once()
        reading, complete, _, _ = record_writing_parts(json.loads(encoded_checkpoint), e.version)
        self.assertFalse(complete)
        self.assertEqual([reading[k] for k in ('total_chars', 'acquired_chars', 'delivered_chars', 'processed_chars')],
            [len(sentinel) * len(materials), len(sentinel) * len(materials), 0, 0])
        self.assertIn('本次只读完了不到一成', writing_reading_notice(reading))
        self.assertIn(f'未读 {reading["total_chars"]} 字', writing_reading_detail(reading))

    def test_compact_writing_replays_sealed_locators_without_releasing_invalid_sentences(self):
        from app.services import author_result_service as author
        from app.services.check_result_completion import for_saved_run
        from app.services.skill_result_view_service import author_view, completion_view

        sentinel = '合成原文保留在源端，不复制到写作报告。'
        o = original(sentinel)
        o['source'].update(representation='full_text', original_locations=[dict(start=10,
            end=10+len(sentinel), locator=dict(kind='snapshot_detail', detail_id='detail-1',
                unit_id='u', version_id='v', parse_run_id='p'))])
        e = engine([o])
        e.version['skill_version_id'] = 'skill-v1'
        e.semantic_review = e.optional_missing_check = False
        e.manifest['units'][0].update(representation='structured_row', row_complete=True)
        e.prepare_rows()
        external = '已选资料原文。' * 120
        source = dict(source_ref='kb-receipt', source_role='reference', origin_run_id='run',
            runtime_owner='tool_runtime', channel='search_skill_kb')
        e.registry.prepare_window('kb-receipt', start=0, end=len(external), text=external, source=source)
        payload = dict(results=[dict(source_ref='kb-receipt', text=external)])
        payload['writing_sources'] = e._tool_aliases(payload)
        e.delivery.returned('search_skill_kb', payload)
        e.budget.input_sent([dict(role='tool', content=writing.encoded(payload))])
        draft = '\n'.join('## '+s.title+'\n**场地小标题**\n合法正文。[S1]\n资料结论。[S2]\n错误出处正文。[S99]'
            for s in e.shape.sections)
        prose(e, draft)
        e.coverage.observe(e.originals, 'processed')
        e.generation_parts = [dict(response_attempts=[dict(raw_response=draft)])]
        with record_resolver(e):
            e.audit_prose()

        def report_owner(conn, run_id, draft, registry, **kwargs):
            return dict(output_object=deepcopy(draft), output='', audit=dict(rejections=[]), warnings=[])

        with patch('app.services.material_blocks.transaction.validate_report', side_effect=report_owner):
            report = e.validate()['output_object']
        self.assertNotIn(sentinel, writing.encoded(report))
        self.assertFalse(report['facts'])
        self.assertEqual(report['record_writing']['source_claims']['S1']['source_ref'], 'receipt')
        self.assertEqual(len(report['record_writing']['source_claims']), 2)
        saved_author = author.project_record_writing(e.version, json.loads(writing.encoded(report)))
        self.assertNotIn('response_attempts', saved_author['record_writing']['generation_parts'][0])
        self.assertEqual(saved_author['result_completion']['state'], 'complete')
        self.assertEqual(author_view(saved_author)['state'], 'done')
        citation = saved_author['refs'][saved_author['sources']['context'][0]]
        self.assertTrue(citation['checkpoint_locator_only'])
        self.assertEqual(citation['excerpt_sha256'], hashlib.sha256(sentinel.encode()).hexdigest())
        self.assertEqual(citation['original_locations'], o['source']['original_locations'])
        self.assertEqual(saved_author['refs'][saved_author['sources']['context'][1]]['quote'], external)
        self.assertIn('场地小标题', saved_author['sections']['context'])
        self.assertNotIn('错误出处正文', saved_author['sections']['context'])
        for wrong_identity in (dict(run_id='different-run', version_id='skill-v1'),
                               dict(run_id='run', version_id='different-version')):
            displayed = author_view(saved_author, **wrong_identity)
            self.assertFalse(displayed['refs'])
            section = next(s for s in displayed['sections'] if s['key'] == 'context')
            self.assertEqual(section['title'], '活动背景')
            self.assertNotIn('合法正文', section['text'])
            self.assertNotIn('场地小标题', section['text'])
            attached = completion_view(displayed, report, completion=saved_author['result_completion'])
            self.assertEqual(attached['result_completion']['state'], 'incomplete')
        saved = dict(status='success', run_id='different-run', skill_version_id='skill-v1',
            output_object_json=writing.encoded(report), skill_version_snapshot=e.version)
        self.assertEqual(for_saved_run(saved)['state'], 'incomplete')
        self.assertEqual(for_saved_run(dict(saved, run_id='run'))['state'], 'complete')

        for defect in ('missing_marker', 'unknown_marker', 'source', 'coverage', 'seal'):
            with self.subTest(defect=defect):
                broken = deepcopy(report)
                checkpoint = broken['record_writing']
                if defect == 'missing_marker':
                    checkpoint.pop('checkpoint_version')
                elif defect == 'unknown_marker':
                    checkpoint['reading']['range_encoding'] = 'unknown'
                elif defect == 'source':
                    checkpoint['sources']['S1']['source']['unit_id'] = 'another-unit'
                elif defect == 'coverage':
                    checkpoint['reading']['processed_chars'] -= 1
                else:
                    checkpoint.pop('checkpoint_seal')
                projected = author.project_record_writing(e.version, broken)
                self.assertEqual(projected['result_completion']['state'], 'incomplete')
                self.assertEqual(projected['sources']['context'], [])
                self.assertNotIn('合法正文', projected['sections']['context'])
                self.assertNotIn('错误出处正文', projected['sections']['context'])
        edited = deepcopy(saved_author)
        edited['record_writing'].pop('checkpoint_seal')
        edited['edits'] = {'sections.context': {}}
        edited['sections']['context'] = '人工整理的正文。【出处：R1】'
        displayed = author.saved_record_writing_presentation(edited)
        self.assertEqual(displayed['sections']['context'], edited['sections']['context'])
        self.assertEqual(displayed['sources']['context'], [])
        self.assertFalse(displayed['refs'])

    def test_section_shape_repair_continues_after_one_reask(self):
        e = engine([original('合成原文。')])
        e.generation_mode, e.section_requirements = 'sections', e.requirements()
        e.semantic_review = e.optional_missing_check = False
        wire = [
            '以下是本节正文：\n## **活动背景**：\n可核对的原文。[S1]',
            '标题前有事实。[S1]\n## 票务安排\n不应采用的正文。[S1]',
            '## 场地交接\n仍属于其他章节。[S1]',
            '## 场地交接\n可核对的原文。[S1]',
        ]
        requests = []
        def model(messages, tools, **kwargs):
            requests.append(deepcopy(messages))
            e.budget.input_sent(messages)
            return dict(content=wire[len(requests)-1], finish_reason='stop')
        e.call_model = model
        e.generate()
        self.assertEqual(len(requests), 4)
        self.assertEqual(requests[1][1], requests[2][1])
        self.assertIn('"## 票务安排"', requests[2][0]['content'])
        self.assertEqual([p['status'] for p in e.generation_parts], ['generated', 'failed', 'generated'])
        self.assertNotIn('不应采用', e.prose)
        self.assertIn('活动背景', e.prose)
        self.assertIn('场地交接', e.prose)
        self.assertEqual([r['raw_response'] for p in e.generation_parts for r in p['response_attempts']], wire)
        with record_resolver(e):
            e.audit_prose()
        def report_owner(conn, run_id, draft, registry, **kwargs):
            return dict(output_object=deepcopy(draft), audit=dict(rejections=[]))
        with patch('app.services.material_blocks.transaction.validate_report', side_effect=report_owner):
            result = e.validate()
        from app.services.author_result_service import project_record_writing
        author = project_record_writing(e.version, result['output_object'])
        self.assertEqual(result['status'], 'success')
        self.assertEqual(author['result_completion']['state'], 'incomplete')
        self.assertIn('这一节这次没写出来，请再试一次。', author['sections']['ticketing'])
        self.assertNotIn('raw_response', writing.encoded(author))

    def test_section_formatting_preserves_an_exact_authored_title(self):
        e = engine([original('合成原文。')])
        e.version['output_schema']['author_shape']['sections'][0]['title'] = '活动背景：'
        e.shape = writing.declaration(e.version)
        raw = '## 活动背景：\n正文内容。[S1]'
        self.assertEqual(e.require_section_prose(raw, 'context'), raw)
        self.assertEqual(e.require_section_prose('**一、票务安排**：\n正文内容。[S1]', 'ticketing'),
            '## 票务安排\n正文内容。[S1]')

    def test_frozen_step_title_repair_changes_only_the_first_heading(self):
        for subject in ('用药', '收费', '检验'):
            with self.subTest(subject=subject):
                e = engine([])
                key, other, third = [section.key for section in e.shape.sections]
                title, other_title, _ = [section.title for section in e.shape.sections]
                step = f'梳理{subject}明细'
                other_step = f'汇总{subject}凭据'
                requirements = {key: f'2. **{step}**：\n说明原文。',
                    other: f'3. **{other_step}**\n核对原文。', third: '说明原文。'}
                e.section_requirements = requirements
                body = '\r\n示例正文。[S1]\r\n第二条正文。[S2]'
                raw = '\r\n2. **' + step + '**' + body
                expected = '\r\n## ' + title + body
                repaired = e.repair_section_title(raw, key)
                self.assertEqual(repaired, expected)
                self.assertEqual(e.require_section_prose(repaired, key), expected)
                self.assertEqual(e.repair_section_title(expected, key), expected)
                for text in (f'{step}的说明{body}', f'## {other_title}{body}', f'**{step}** [S3]{body}',
                        f'**{step}**\n**{step}**{body}', f'**{step}**\n**{other_step}**{body}',
                        f'**{step}**\n## {other_title}{body}', f'**{step}**\n## {title}{body}'):
                    self.assertEqual(e.repair_section_title(text, key), text)
                e.section_requirements = dict(requirements, **{other: f'### {step}\n其他要求。'})
                self.assertEqual(e.repair_section_title(raw, key), raw)
                e.section_requirements = dict(requirements, **{key: '2. **已完成**\n其他要求。'})
                fact = '2. **已完成**\n' + body
                self.assertEqual(e.repair_section_title(fact, key), fact)
                e.section_requirements = requirements
                for suffix in ('', '\n[S1]', '\n。[S1]'):
                    with self.assertRaisesRegex(writing.SectionShapeError, writing.SECTION_SHAPE_ERROR):
                        e.require_section_prose(e.repair_section_title(f'**{step}**' + suffix, key), key)

    def test_large_source_is_packed_and_only_successful_windows_are_processed(self):
        from app.services.check_result_completion import writing_reading_detail, writing_reading_notice

        materials = [original(('活动背景：布置会场。' + '原文内容。' * 330), str(i), 'r'+str(i))
            for i in range(12)]
        e = engine(materials)
        e.semantic_review = e.optional_missing_check = False
        e.generation_mode = 'sections'
        e.section_requirements = e.requirements()
        e.budget.max_input = 6000
        e.reader.read.side_effect = [dict(items=[item], complete=True) for item in materials]
        e.context['source_kind'] = 'mda_medcase'
        e.originals = []
        e.prepare()
        seen = []

        def model(messages, tools, **kwargs):
            body = json.loads(messages[1]['content'])
            e.budget.input_sent(messages)
            if 'drafts' not in body:
                seen.extend(row['ref'] for row in body['materials'])
                if len(seen) >= len(materials):
                    raise ToolLoopBudgetExceeded('time_cap')
                ref = body['materials'][0]['ref']
                return dict(content=writing.encoded(dict(sections={
                    section.key:['布置会场。['+ref+']'] for section in e.shape.sections})), finish_reason='stop')
            ref = body['materials'][0]['ref']
            return dict(content='## '+body['sections'][0]['title']+'\n布置会场。['+ref+']', finish_reason='stop')

        e.call_model = model
        with record_resolver(e), self.assertRaisesRegex(ToolLoopBudgetExceeded, 'time_cap'):
            e.generate()
        reading = e.coverage.summary()
        self.assertEqual(len(set(seen)), len(materials))
        self.assertEqual(reading['delivered_chars'], reading['total_chars'])
        self.assertGreater(reading['processed_chars'], 0)
        self.assertLess(reading['processed_chars'], reading['delivered_chars'])
        self.assertIn('未读 0 字', writing_reading_detail(reading))
        self.assertIn('已送达待整理范围涉及第 1 页', writing_reading_detail(reading))
        self.assertIn('病历较长，本次只读完了', writing_reading_notice(reading))
        self.assertTrue(e.prose)
        self.assertTrue(all(s['completed'] for s in e.sections))

    def test_draft_packing_checks_only_nearby_candidates_and_keeps_exact_windows(self):
        materials = [original('合成原文甲😀，包含换行。\n' * 10, str(i), 'r'+str(i)) for i in range(512)]
        e = engine(materials)
        e.semantic_review = e.optional_missing_check = False
        e.generation_mode, e.section_requirements = 'sections', e.requirements()
        e.context['source_kind'] = 'mda_medcase'
        e.reader.read.side_effect = [dict(items=[item], complete=True) for item in materials]
        e.originals = []
        e.budget.max_input = 4500
        probes = []
        subset = e.subset

        def observed(full, refs):
            probes.append(len(refs))
            return subset(full, refs)

        e.subset = observed
        e.prepare()
        full = e.batches[0]
        refs = list(full['mapping'])
        target = min(writing.DRAFT_INPUT_TARGET, int(e.budget.max_input * .85))
        packed = [list(batch['mapping']) for batch in e.draft_batches]
        self.assertEqual([key for window in packed for key in window], refs)
        self.assertLessEqual(max(probes), 2 * max(map(len, packed)) + 2)
        position = 0
        for batch, window in zip(e.draft_batches, packed):
            self.assertEqual(batch, subset(full, window))
            self.assertLessEqual(e.request_size(e.draft_messages(batch)), target)
            position += len(window)
            if position < len(refs):
                self.assertGreater(e.request_size(e.draft_messages(subset(full, window+[refs[position]]))), target)

    def test_windowed_sections_bind_only_their_own_sent_sources_and_keep_audited_prefix(self):
        from app.services import author_result_service as author
        from app.services.check_result_completion import record_writing_parts
        from app.services.skill_result_view_service import author_view

        materials = [original(text + '原文。' * 1100, str(i), 'r'+str(i))
            for i, text in enumerate(('用药记录。', '收费记录。', '检查记录。'))]
        e = engine(materials)
        e.semantic_review = e.optional_missing_check = False
        e.generation_mode, e.section_requirements = 'sections', e.requirements()
        e.context['source_kind'] = 'mda_medcase'
        e.reader.read.side_effect = [dict(items=[item], complete=True) for item in materials]
        e.originals = []
        e.budget.max_input = 4500
        e.prepare()
        self.assertEqual(len(e.draft_batches), 3)

        def model(messages, tools, **kwargs):
            body = json.loads(messages[1]['content'])
            e.budget.input_sent(messages)
            ref = body['materials'][0]['ref']
            if 'drafts' not in body:
                index = int(ref[1:])-1
                section = e.shape.sections[index]
                return dict(content=writing.encoded(dict(sections={
                    section.key:[materials[index]['text'].split('。')[0]+'。['+ref+']']})), finish_reason='stop')
            section = body['sections'][0]
            if section['key'] == 'handoff':
                raise ToolLoopBudgetExceeded('time_cap')
            self.assertEqual(body['materials'][0]['text'], e.batches[0]['mapping'][ref]['text'])
            return dict(content='## '+section['title']+'\n'+body['drafts'][0] +
                '\n跨窗错误出处。[S3]\n缺少出处。', finish_reason='stop')

        e.call_model = model
        with record_resolver(e), self.assertRaisesRegex(ToolLoopBudgetExceeded, 'time_cap'):
            e.generate()
        e.stop_reason = 'time_cap'
        def original_report(conn, run_id, draft, registry, **kwargs):
            return dict(output_object=deepcopy(draft), output='', audit=dict(rejections=[]), warnings=[])
        with patch('app.services.material_blocks.transaction.validate_report', side_effect=original_report):
            result = e.validate()
        self.assertEqual(result['status'], 'success')
        report = json.loads(writing.encoded(result['output_object']))
        _, read_complete, parts, _ = record_writing_parts(report, e.version)
        self.assertTrue(read_complete)
        self.assertEqual([p['completed'] for p in parts], [True, True, False])
        projected = author.project_record_writing(e.version, report)
        self.assertEqual(projected['result_completion']['state'], 'incomplete')
        for key in ('context', 'ticketing'):
            self.assertIn('【出处：', projected['sections'][key])
            self.assertIn('标注的出处不在本次读取的病历内容里', projected['sections'][key])
            self.assertNotIn('跨窗错误出处', projected['sections'][key])
            self.assertIn('这句没有标出处', projected['sections'][key])
        self.assertEqual(projected['sections']['handoff'], '本节未生成')
        view = author_view(projected)
        self.assertEqual(view['state_label'], '部分完成')
        self.assertEqual(next(s['text'] for s in view['sections'] if s['key'] == 'handoff'), '本节未生成')
        self.assertIn('有 1 节正文尚未写完。', [
            message['text'] for message in view['attention'] if message['group'] == 'coverage'])

        report['record_writing']['draft_windows'][0]['sent_body_hash'] = 'changed'
        self.assertFalse(record_writing_parts(report, e.version)[1])
        report['record_writing']['generation_parts'][0]['input_refs'].append('S3')
        projected = author.project_record_writing(e.version, report)
        self.assertNotIn('跨窗错误出处', projected['sections']['context'])

    def test_windowed_single_section_splits_large_evidence_and_keeps_one_heading(self):
        materials = [original('记录原文。' * 1050, str(i), 'r'+str(i)) for i in range(3)]
        e = engine(materials)
        e.semantic_review = e.optional_missing_check = False
        e.generation_mode, e.section_requirements = 'sections', e.requirements()
        e.context['source_kind'] = 'mda_medcase'
        e.reader.read.side_effect = [dict(items=[item], complete=True) for item in materials]
        e.originals = []
        e.budget.max_input = 4500
        e.prepare()

        def model(messages, tools, **kwargs):
            body = json.loads(messages[1]['content'])
            e.budget.input_sent(messages)
            if 'drafts' not in body:
                claims = ['记录原文。['+row['ref']+']' for row in body['materials']]
                content = writing.encoded(dict(sections=dict(context=claims)))
            else:
                content = '## '+body['sections'][0]['title']+'\n'+'\n'.join(body['drafts'])
            return dict(content=content, finish_reason='stop')

        e.call_model = model
        with record_resolver(e):
            e.generate()
        self.assertGreater(e.section_plans['context']['expected'], 1)
        self.assertEqual(e.prose.count('## 活动背景'), 1)
        self.assertTrue(e.sections[0]['completed'])
        self.assertFalse(e.sections[1]['completed'])
        self.assertEqual([s['status'] for s in e.segments if s['kind'] == 'claim'], ['source_checked'] * 3)

    def test_saved_run_mode_is_read_once_and_invalid_options_do_not_default(self):
        seed=engine([original('完整原文。')])
        for options,expected in ((None,'whole'),({},'whole'),
                ({writing.GENERATION_MODE_OPTION:'sections'},'sections')):
            with patch.object(writing,'fetch_one',return_value=dict(options_json=writing.encoded(options))) as read, \
                    patch('app.services.material_blocks.full_read.build_manifest',return_value=seed.manifest), \
                    patch('app.services.tool_runtime.bound_record_reader.BoundRecordReader',return_value=seed.reader):
                host=writing.RecordWriting(conn=Mock(),run_ctx=SimpleNamespace(run_id='run',encounter_context=seed.context),
                    version=version(),tool_set=seed.tools,registry=seed.registry,budget=ToolLoopBudget(SimpleNamespace()),
                    prompt=seed.prompt,user_input=seed.user_input,call_model=Mock(),kwargs=seed.kwargs,
                    cancelled=lambda:False,max_steps=30)
                self.assertEqual(host.generation_mode,expected)
                self.assertEqual(read.call_count,1)
                self.assertEqual(read.call_args.args[1],'SELECT options_json, inputs_json, created_at FROM general_runs WHERE run_id=%s')
                self.assertEqual(read.call_args.args[2],('run',))
        for row,error in ((None,'options_unavailable'),(dict(options_json='[]'),'options_invalid'),
                (dict(options_json={writing.GENERATION_MODE_OPTION:'other'}),'mode_invalid')):
            with patch.object(writing,'fetch_one',return_value=row),self.assertRaisesRegex(ValueError,error):
                writing.generation_mode(Mock(),'run')

    def test_sections_requests_keep_whole_source_context_and_exact_author_requirements(self):
        e=engine([original('甲项目100单位，计划而非执行。','a','ra'),original('乙项目次日回查。','b','rb')])
        whole=deepcopy(e.batches[0]['body'])
        for section in e.shape.sections:
            messages=e.generation_messages(section.key)
            batch=e.generation_batch(section.key)
            body=json.loads(messages[1]['content'])
            self.assertEqual(body,batch['body'])
            self.assertEqual(body['materials'],whole['materials'])
            self.assertEqual(body['task_context'],e.prompt)
            self.assertEqual(body['user_request'],e.user_input)
            self.assertEqual(body['sections'],[dict(key=section.key,title=section.title,
                requirement=e.version['skill_config']['writing_section_requirements'][section.key])])
            self.assertFalse(batch['sent'])
            self.assertNotIn('[Q',messages[0]['content'])
        self.assertEqual(e.batches[0]['body'],whole)
        self.assertEqual(json.loads(e.generation_messages()[1]['content']),whole)
        for requirements in ({},{'context':'唯一要求'},
                {**e.version['skill_config']['writing_section_requirements'],'extra':'多项'},
                {**e.version['skill_config']['writing_section_requirements'],'handoff':' '}):
            e.version['skill_config']['writing_section_requirements']=requirements
            with self.assertRaisesRegex(ValueError,'requirements_invalid'):e.generation_messages('context')

    def test_sections_generation_saves_lossless_prefixes_then_reviews_with_one_budget(self):
        e=engine([original('活动筹备、票务待核、交接待完成。')])
        e.generation_mode='sections'; e.section_requirements=e.requirements()
        budget=e.budget; started=budget.started
        raw=['## '+s.title+'\n'+s.title+'待核。[S1]\n' for s in e.shape.sections]
        snapshots=[]; requests=[]
        def model(messages,tools,**kwargs):
            e.budget.reserve_attempt(e.budget.payload(messages,tools,kwargs))
            e.budget.input_sent(messages); requests.append(deepcopy(messages))
            body=json.loads(messages[1]['content'])
            if 'materials' in body:
                self.assertEqual(body,e.pending_batch['body'])
                self.assertTrue(e.pending_batch['sent'])
                self.assertEqual(body['materials'],e.batches[0]['body']['materials'])
                return dict(content=raw[len(e.generation_parts)-1],finish_reason='stop')
            return dict(content=writing.encoded(detailed_supported(messages)),finish_reason='stop')
        e.call_model=model
        e.save=Mock(side_effect=lambda:snapshots.append(deepcopy((e.prose,e.sections,e.diagnostics,e.generation_parts))))
        e.generate()
        self.assertIs(e.budget,budget); self.assertEqual(e.budget.started,started)
        self.assertEqual(e.prose,'\n\n'.join(raw))
        self.assertEqual(len(requests),3); self.assertEqual(e.logical_calls,3)
        self.assertEqual(e.budget.attempts,3)
        self.assertGreater(e.budget.total_input,0)
        self.assertEqual([x[0] for x in snapshots],['\n\n'.join(raw[:i]) for i in (1,2,3)])
        self.assertTrue(all(not x[2] for x in snapshots))
        self.assertEqual([s['status'] for s in snapshots[0][1]],['partial','pending','pending'])
        self.assertTrue(all(p['status']=='generated' and p['sent'] for p in e.generation_parts))
        self.assertTrue(all(p['body_hash']==p['sent_body_hash'] for p in e.generation_parts))
        self.assertTrue(all(len(p['request_hashes'])==1 for p in e.generation_parts))
        reading=e.coverage.summary()
        self.assertEqual(reading['delivered_chars'],len(e.originals[0]['text']))
        self.assertEqual(reading['processed_chars'],len(e.originals[0]['text']))
        self.assertFalse(any(s['completed'] for s in e.sections))
        with record_resolver(e):e.review_prose()
        self.assertTrue(all(s['completed'] for s in e.sections))
        self.assertEqual(e.logical_calls,4)
        with self.assertRaisesRegex(ValueError,'review_already_started'):e.accept_prose(e.prose)

    def test_sections_runtime_failure_keeps_prior_prefix_and_stops_later_sections(self):
        for fault in ('budget','cancel','transport','not_sent'):
            e=engine([original('完整来源，只是一份原文。')]); e.generation_mode='sections'
            e.section_requirements=e.requirements(); budget=e.budget; started=budget.started
            if fault=='budget':e.budget.max_attempts=2
            if fault=='cancel':e.cancelled=lambda:len(e.generation_parts)>1
            first='## 活动背景\n已取得候选。[S1]'
            saved=[]; e.save=Mock(side_effect=lambda:saved.append(e.prose))
            def model(messages,tools,**kwargs):
                index=len(e.generation_parts)
                if index==2:
                    if fault=='transport':raise httpx.ReadTimeout('synthetic')
                e.budget.reserve_attempt(e.budget.payload(messages,tools,kwargs))
                if index!=2 or fault!='not_sent':e.budget.input_sent(messages)
                second='## 票务安排\n未发请求的返回。[S1]'
                return dict(content=first if index==1 else second,finish_reason='stop')
            e.call_model=Mock(side_effect=model)
            with self.assertRaises((ValueError,ToolLoopBudgetExceeded,httpx.ReadTimeout)):e.generate()
            self.assertIs(e.budget,budget); self.assertEqual(e.budget.started,started)
            self.assertEqual(e.prose,first); self.assertEqual(saved,[first])
            self.assertEqual(e.call_model.call_count,1 if fault in ('budget','cancel') else 2)
            self.assertGreater(e.budget.total_input,0)
            self.assertEqual([p['status'] for p in e.generation_parts],['generated','failed'])
            self.assertEqual(e.sections[-1]['status'],'pending')
            self.assertEqual(e.review['batches'],[])
            self.assertIsNone(e.active_generation_part)

    def test_sections_preparation_uses_all_generation_lower_bound_without_another_allowance(self):
        e=engine([original('完整来源。')]); materials=deepcopy(e.originals)
        e.generation_mode='sections'; e.section_requirements=e.requirements()
        e.originals=[]; e.batches=[]; e.coverage=full_read.Coverage(e.manifest)
        e.reader.read.return_value=dict(items=materials,complete=True)
        e.prepare()
        packing=e.steps[-1]
        inputs=[e.budget.estimate_tokens(e.budget.payload(e.generation_messages(s.key),
            e.generation_tools(),e.kwargs)) for s in e.shape.sections]
        self.assertEqual(packing['minimum_calls'],4)
        self.assertEqual(packing['generation_inputs_estimated'],inputs)
        self.assertEqual(packing['generation_input_estimated'],sum(inputs))
        self.assertEqual(e.facts,[]); self.assertEqual(e.budget.attempts,0)
        self.assertEqual(len(e.batches),1)
        e.budget.max_total_input=sum(inputs)-1
        e.originals=[]; e.batches=[]; e.coverage=full_read.Coverage(e.manifest)
        with self.assertRaisesRegex(ToolLoopBudgetExceeded,'cumulative_input_cap'):e.prepare()

    def test_unknown_markers_mixed_with_valid_source_keep_the_whole_sentence_unreviewed(self):
        for marker in ('Q1','X9','S0','Sother',''):
            e=engine([original('真实原文。')])
            draft='活动背景\n有效改写。[S1]混合标记一句。[S1]['+marker+']尾句无引。'
            prose(e,draft); detailed_fake_model(e)
            claims=[s for s in e.segments if s['kind']=='claim']
            self.assertEqual(claims[1]['text'],'混合标记一句。[S1]['+marker+']')
            for entry in (e.review_request,e.review_batch):
                with self.assertRaisesRegex(ValueError,'unknown_citation'):entry([claims[1]])
            with record_resolver(e):e.review_prose()
            self.assertEqual([s['status'] for s in claims],['verified','unreviewed','unreviewed'])
            self.assertEqual(claims[1]['diagnostics'][0]['code'],'unknown_citation')
            self.assertIsNone(claims[1]['review_receipt'])
            self.assertEqual(e.prose,draft)
            self.assertEqual(''.join(s['text'] for s in e.segments),draft)

    def test_explicit_declaration_and_full_generation_shape(self):
        self.assertIsNone(writing.declaration({}))
        for field in ('material_plan','record_reading_contract'):
            v = version(); v['skill_config'].pop(field)
            with self.assertRaisesRegex(ValueError,'declaration_invalid'):writing.declaration(v)
        texts = ['# 对象甲\n数量=5mg；拟用，未执行。', '|项目|金额|\n|甲|100元|', '指标#1：<5单位；次日待回。']
        e = engine([original(t, 'u'+str(i), 'r'+str(i)) for i,t in enumerate(texts)])
        e.manifest['units'][0].update(representation='structured_row', row_complete=True)
        e.prepare_rows(); e.batches = [e.batch(e.originals,set())]
        messages = e.generation_messages(); body = json.loads(messages[1]['content'])
        self.assertEqual(body,e.batches[0]['body'])
        self.assertEqual([m['text'] for m in body['materials']],texts)
        self.assertEqual([m['ref'] for m in body['materials']],['S1','S2','S3'])
        self.assertEqual([s['title'] for s in body['sections']],['活动背景','票务安排','场地交接'])
        self.assertFalse(any('fact_id' in r or 'readonly' in r for r in body['materials']))
        self.assertEqual(e.facts,[])
        self.assertEqual(e.prepared_rows[0]['assertion'],texts[0])
        e.pending_batch=e.batches[0]
        with self.assertRaisesRegex(ValueError,'not_actually_sent'):e.accept_prose('活动背景\n内容[S1]')
        e.budget.input_sent([dict(role='user',content=writing.encoded({**body,'materials':[]}))])
        self.assertEqual(e.facts,[])
        e.budget.input_sent(messages)
        self.assertEqual(e.facts[0]['assertion'],texts[0])
        self.assertEqual(e.coverage.summary()['delivered_chars'],sum(map(len,texts)))
        self.assertEqual(e.coverage.summary()['processed_chars'],0)

    def test_prepare_admits_identical_complete_request_or_honest_too_large(self):
        for too_large in (False,True):
            e=engine([original('完整原文，数值100单位。')]); materials=deepcopy(e.originals)
            e.originals=[]; e.batches=[]; e.coverage=full_read.Coverage(e.manifest)
            e.reader.read.return_value=dict(items=materials,complete=True)
            e.budget.max_input=20 if too_large else 60000
            if too_large:
                with self.assertRaisesRegex(ToolLoopBudgetExceeded,'input_cap'):e.prepare()
            else:
                e.prepare()
                self.assertEqual(len(e.batches),1)
                actual=e.budget.payload(e.generation_messages(),e.generation_tools(),e.kwargs)
                self.assertEqual(e.steps[-1]['generation_input_estimated'],e.budget.estimate_tokens(actual))
                self.assertEqual(e.steps[-1]['batches'],1)
            self.assertEqual(e.facts,[])
            self.assertEqual(e.coverage.summary()['delivered_chars'],0)
            self.assertEqual(e.coverage.summary()['processed_chars'],0)

    def test_three_sections_generated_with_same_budget_and_processed_separate_from_content(self):
        from tests.unit.test_record_writing_projection import version as projection_version
        e=engine([original('活动已经登记；票务待核；交接未完成。')])
        e.version=projection_version(); e.shape=writing.declaration(e.version)
        e.batches=[e.batch(e.originals,set())]
        titles=[s.title for s in e.shape.sections]
        draft='\n\n'.join('## '+title+'\n记录待核。[S1]' for title in titles)
        def generate(messages,tools,**kwargs):
            e.budget.input_sent(messages)
            self.assertEqual(json.loads(messages[1]['content']),e.batches[0]['body'])
            return dict(content=draft,finish_reason='stop')
        e.call_model=Mock(side_effect=generate); e.generate()
        self.assertEqual(e.prose,draft)
        self.assertTrue(e.coverage.summary()['source_read_complete'])
        self.assertTrue(all(s['status']=='unreviewed' for s in e.segments if s['kind']=='claim'))
        self.assertFalse(any(s['completed'] for s in e.sections))
        detailed_fake_model(e)
        with record_resolver(e):e.review_prose()
        self.assertTrue(all(s['completed'] for s in e.sections))
        self.assertEqual(e.logical_calls,2)
        self.assertIsNotNone(e.review['batches'][0]['review']['review_hash'])

    def test_real_preparation_to_prose_review_projection_and_saved_readback_for_three_sections(self):
        from app.services import author_result_service as author
        from app.services.check_result_completion import for_saved_run
        from app.services.general_task_service import build_skill_version_snapshot
        from tests.unit.test_record_writing_projection import version as shaped_version
        materials=[original(t,'u'+str(i),'r'+str(i)) for i,t in enumerate(
            ['活动仍在筹备。','票务暂未结算。','场地交接待完成。'])]
        e=engine(materials); e.version=shaped_version(); e.shape=writing.declaration(e.version)
        e.originals=[]; e.batches=[]; e.coverage=full_read.Coverage(e.manifest)
        e.reader.read.return_value=dict(items=deepcopy(materials),complete=True)
        for unit in e.manifest['units']:unit.update(representation='structured_row',row_complete=True)
        draft='\n\n'.join('## '+section.title+'\n'+text for section,text in zip(e.shape.sections,
            ['活动处于筹备阶段。[S1]','票务款项尚待结算。[S2]','场地交接还未完成。[S3]']))
        requests=[]
        def model(messages,tools,**kwargs):
            e.budget.input_sent(messages); requests.append(deepcopy(messages))
            if 'materials' in json.loads(messages[1]['content']):
                return dict(content=draft,finish_reason='stop')
            return dict(content=writing.encoded(detailed_supported(messages)),finish_reason='stop')
        e.call_model=model
        # The DB-dependent literal-report owner is a boundary here. Writing's
        # real validate/save, source gates, shared review, projection and saved
        # completion reader all execute, with only synthetic original facts.
        def original_report(conn,run_id,draft,registry,**kwargs):
            return dict(output_object=deepcopy(draft),output='',audit=dict(rejections=[]),warnings=[])
        e.save=writing.RecordWriting.save.__get__(e)
        with record_resolver(e),patch('app.services.material_blocks.transaction.validate_report',side_effect=original_report):
            result=e.run()
        self.assertEqual(result['status'],'success')
        self.assertEqual(len(requests),2)
        self.assertEqual([m['text'] for m in json.loads(requests[0][1]['content'])['materials']],
            [o['text'] for o in materials])
        self.assertEqual([f['assertion'] for f in result['output_object']['facts']],[o['text'] for o in materials])
        self.assertEqual(result['output_object']['record_writing']['prose'],draft)
        self.assertEqual(set(result['author_result']['sections']),{'context','ticketing','handoff'})
        self.assertEqual(len(result['author_result']['refs']),3)
        self.assertIn('筹备阶段',result['author_result']['sections']['context'])
        self.assertIn('【出处：',result['output'])
        saved=dict(status='success',output_object_json=writing.encoded(result['output_object']),
            author_result_json=writing.encoded(result['author_result']),
            skill_version_snapshot_json=writing.encoded(build_skill_version_snapshot(e.version)))
        completion=for_saved_run(saved)
        self.assertEqual(completion['state'],'complete')
        self.assertEqual(completion['record_writing']['sections'],dict(expected=3,completed=3))
        self.assertIsNone(completion['record_writing']['judgements']['total'])
        self.assertEqual(json.loads(saved['output_object_json'])['record_writing']['prose'],draft)
        projected=author.project_record_writing(e.version,json.loads(saved['output_object_json']))
        self.assertEqual(projected['sections'],result['author_result']['sections'])

    def test_real_sections_generation_to_projection_and_saved_completion_uses_same_host_contract(self):
        from app.services import author_result_service as author
        from app.services.check_result_completion import for_saved_run
        from app.services.general_task_service import build_skill_version_snapshot
        from tests.unit.test_record_writing_projection import version as shaped_version
        materials=[original(t,'u'+str(i),'r'+str(i)) for i,t in enumerate(
            ['活动仍在筹备。','票务暂未结算。','场地交接待完成。'])]
        e=engine(materials); e.version=shaped_version(); e.shape=writing.declaration(e.version)
        e.generation_mode='sections'; e.section_requirements=e.requirements()
        e.originals=[]; e.batches=[]; e.coverage=full_read.Coverage(e.manifest)
        e.reader.read.return_value=dict(items=deepcopy(materials),complete=True)
        for unit in e.manifest['units']:unit.update(representation='structured_row',row_complete=True)
        draft='\n\n'.join('## '+section.title+'\n'+text for section,text in zip(e.shape.sections,
            ['活动处于筹备阶段。[S1]','票务款项尚待结算。[S2]','场地交接还未完成。[S3]']))
        parts={s.key:'## '+s.title+'\n'+text for s,text in zip(e.shape.sections,
            ['活动处于筹备阶段。[S1]','票务款项尚待结算。[S2]','场地交接还未完成。[S3]'])}
        requests=[]
        def model(messages,tools,**kwargs):
            e.budget.reserve_attempt(e.budget.payload(messages,tools,kwargs))
            e.budget.input_sent(messages); requests.append(deepcopy(messages))
            body=json.loads(messages[1]['content'])
            if 'materials' in body:
                self.assertEqual(body['materials'],e.batches[0]['body']['materials'])
                self.assertEqual(len(body['sections']),1)
                selected=body['sections'][0]
                self.assertEqual(selected['requirement'],e.section_requirements[selected['key']])
                return dict(content=parts[selected['key']],finish_reason='stop')
            return dict(content=writing.encoded(detailed_supported(messages)),finish_reason='stop')
        e.call_model=model
        # The DB-dependent literal-report owner is a boundary here. Writing's
        # real validate/save, source gates, shared review, projection and saved
        # completion reader all execute, with only synthetic original facts.
        def original_report(conn,run_id,draft,registry,**kwargs):
            return dict(output_object=deepcopy(draft),output='',audit=dict(rejections=[]),warnings=[])
        e.save=writing.RecordWriting.save.__get__(e)
        with record_resolver(e),patch('app.services.material_blocks.transaction.validate_report',side_effect=original_report):
            result=e.run()
        self.assertEqual(result['status'],'success')
        receipt=result['output_object']['record_writing']
        self.assertEqual(receipt['generation_mode'],'sections')
        self.assertEqual([p['section_key'] for p in receipt['generation_parts']],['context','ticketing','handoff'])
        self.assertTrue(all(p['sent'] and p['body_hash']==p['sent_body_hash'] for p in receipt['generation_parts']))
        self.assertEqual(len(requests),4)
        self.assertEqual(e.budget.attempts,4)
        self.assertEqual([m['text'] for m in json.loads(requests[0][1]['content'])['materials']],
            [o['text'] for o in materials])
        self.assertEqual([f['assertion'] for f in result['output_object']['facts']],[o['text'] for o in materials])
        self.assertEqual(result['output_object']['record_writing']['prose'],draft)
        self.assertEqual(set(result['author_result']['sections']),{'context','ticketing','handoff'})
        self.assertEqual(len(result['author_result']['refs']),3)
        self.assertIn('筹备阶段',result['author_result']['sections']['context'])
        self.assertIn('【出处：',result['output'])
        saved=dict(status='success',output_object_json=writing.encoded(result['output_object']),
            author_result_json=writing.encoded(result['author_result']),
            skill_version_snapshot_json=writing.encoded(build_skill_version_snapshot(e.version)))
        completion=for_saved_run(saved)
        self.assertEqual(completion['state'],'complete')
        self.assertEqual(completion['record_writing']['sections'],dict(expected=3,completed=3))
        self.assertIsNone(completion['record_writing']['judgements']['total'])
        self.assertEqual(json.loads(saved['output_object_json'])['record_writing']['prose'],draft)
        projected=author.project_record_writing(e.version,json.loads(saved['output_object_json']))
        self.assertEqual(projected['sections'],result['author_result']['sections'])

    def test_valid_rephrase_and_local_r34_for_three_object_types(self):
        cases=[('甲药建议复核；乙药100mg于次日使用。','甲药建议核对。[S1]','甲药100mg已使用。[S1]'),
            ('甲收费建议复核；乙项目100元已收费。','甲收费建议再核对。[S1]','甲收费100元已收取。[S1]'),
            ('甲检验计划待执行；乙标本结果100单位。','甲检验尚属计划。[S1]','甲检验结果100单位。[S1]')]
        for source,good,bad in cases:
            with self.subTest(source=source):
                e=engine([original(source)]); prose(e,'活动背景\n'+good+'\n'+bad)
                def change(raw,p):
                    raw.update(support_assessment='partial',answer_support='partial',task_completeness='partial')
                    raw['segment_reviews'][1]['verdict']='unsupported'
                    raw['diagnostics']=[dict(segment_id='segment-2',code='detail_unverified',message='本对象的数值或执行状态未被所引原文支持。')]
                detailed_fake_model(e,change)
                with record_resolver(e):e.review_prose()
                claims=[s for s in e.segments if s['kind']=='claim']
                self.assertEqual([s['status'] for s in claims],['verified','flagged'])
                self.assertEqual(claims[1]['text'],bad)
                self.assertTrue(claims[1]['review_receipt']['protocol_validated'])
                self.assertTrue(e.sections[0]['review_completed'])
                self.assertEqual(e.facts,[])  # Rewritten prose never becomes literal facts.

    def test_bad_source_blocks_just_one_sentence_other_prose_stays_reviewable(self):
        for ref in ('S999',):
            e=engine([original('真实原文。')]); prose(e,'活动背景\n有效改写。[S1]\n错误来源。['+ref+']')
            detailed_fake_model(e)
            with record_resolver(e):e.review_prose()
            claims=[s for s in e.segments if s['kind']=='claim']
            self.assertEqual([s['status'] for s in claims],['verified','blocked'])
            self.assertEqual(claims[1]['diagnostics'][0]['message'], '本句出处编号不存在。')
            self.assertEqual(set(e.sources),{'S1'})
            self.assertFalse(e.sections[0]['completed'])
        e=engine([original('真实原文。')]); prose(e,'活动背景\n未引用一句。\n已有原文。[S1]\n尾句不能借用。')
        detailed_fake_model(e)
        with record_resolver(e):e.review_prose()
        self.assertEqual([s['status'] for s in e.segments if s['kind']=='claim'],['unreviewed','verified','unreviewed'])
        self.assertEqual(len(e.call_model.call_args.args[0][1]['content'])>0,True)

    def test_real_basis_owner_requires_actual_delivery_and_original_ref(self):
        e=engine([original('来源原文。')]); sent(e)
        source=dict(source_ref='kb-receipt',source_role='reference',origin_run_id='run',runtime_owner='tool_runtime',channel='search_skill_kb')
        e.registry.prepare_window('kb-receipt',start=0,end=4,text='依据全文',source=source)
        e.registry.return_window('kb-receipt')
        e.registry._table_source_aliases=dict(reverse={'public-alias':'kb-receipt'})
        payload=dict(results=[dict(source_ref='public-alias',text='依据全文')])
        aliases=e._tool_aliases(payload)
        self.assertEqual(aliases,[dict(ref='S2',source_ref='kb-receipt')])
        with self.assertRaisesRegex(ValueError,'not_delivered'):e.source('S2')
        payload['writing_sources']=aliases; e.delivery.returned('search_skill_kb',payload,{})
        e.budget.input_sent([dict(role='tool',content=writing.encoded(payload))])
        self.assertEqual(e.source('S2')['text'],'依据全文')
        self.assertEqual(e.sources['S2']['source_kind'],'reference')

    def test_source_owner_failure_and_summary_are_never_semantically_reviewed(self):
        e=engine([original('导航原文。')]); e.source_claims['S1']['navigation_only']=True
        prose(e,'活动背景\n借导航为事实。[S1]'); detailed_fake_model(e)
        e.review_prose(); e.call_model.assert_not_called()
        self.assertEqual(e.segments[1]['status'],'blocked')
        self.assertEqual(e.segments[1]['diagnostics'][0]['message'], '本句仅导航材料不能作为事实出处。')
        for reason, message in (('frozen_identity_mismatch', '来源不属于本次病历'),
                ('frozen_document_mismatch', '来源不属于本次病历'),
                ('PATIENT_RECORD_SCOPE_INVALID', '来源超出本次允许范围'),
                ('ref_not_delivered', '出处未实际送达')):
            e=engine([original('被冻结原文。')]); prose(e,'活动背景\n改写。[S1]'); detailed_fake_model(e)
            with patch.object(contract,'_record_ref',return_value=(None,reason)):e.review_prose()
            e.call_model.assert_not_called()
            self.assertEqual(e.segments[1]['status'],'blocked')
            self.assertEqual(e.segments[1]['diagnostics'][0]['message'], '本句' + message + '。')
            self.assertIsNone(e.segments[1]['review_receipt'])
        e=engine([original('未发原文。')]); e.batches[0]['sent']=True
        e.accept_prose('活动背景\n改写。[S1]'); detailed_fake_model(e)
        with record_resolver(e):e.review_prose()
        e.call_model.assert_not_called()
        self.assertEqual(e.segments[1]['status'],'blocked')

    def test_review_identity_faults_still_stop_the_whole_review(self):
        mutations=[lambda r,p:r['segment_reviews'].reverse(),
            lambda r,p:r['segment_reviews'].__setitem__(1,deepcopy(r['segment_reviews'][0])),
            lambda r,p:r['segment_reviews'][0].update(segment_id='segment-99')]
        for change in mutations:
            e=engine([original('原文甲。','u1','r1'),original('原文乙。','u2','r2')])
            prose(e,'活动背景\n甲改写。[S1]\n乙改写。[S2]'); detailed_fake_model(e,change)
            with record_resolver(e),self.assertRaises(ValueError):e.review_prose()
            self.assertTrue(all(s['status']=='unreviewed' for s in e.segments if s['kind']=='claim'))
            self.assertTrue(all(s['review_receipt'] is None for s in e.segments if s['kind']=='claim'))
            self.assertEqual(e.review['batches'][0]['status'],'failed')

    def test_locatable_header_and_count_faults_leave_the_batch_unreviewed(self):
        mutations=[lambda r,p:r['segment_reviews'].pop(),
            lambda r,p:r.update(segment_reviews={}),
            lambda r,p:r.update(support_assessment='invented'),
            lambda r,p:r.update(support_assessment=[]),
            lambda r,p:r.update(applicability_boundary='invented'),
            lambda r,p:r.pop('support_assessment'),
            lambda r,p:r.update(fact_ids=['F1'])]
        for change in mutations:
            e=engine([original('原文甲。','u1','r1'),original('原文乙。','u2','r2')])
            prose(e,'活动背景\n甲改写。[S1]\n乙改写。[S2]'); detailed_fake_model(e,change)
            with record_resolver(e):e.review_prose()
            self.assertTrue(all(s['status']=='unreviewed' for s in e.segments if s['kind']=='claim'))
            self.assertTrue(all(s['review_receipt'] is None for s in e.segments if s['kind']=='claim'))
            self.assertEqual(e.review['batches'][0]['status'],'failed')

    def test_new_review_hash_echo_faults_do_not_override_host_binding(self):
        for field in ('candidate_hash','evidence_hash'):
            e=engine([original('原文甲。','u1','r1'),original('原文乙。','u2','r2')])
            prose(e,'活动背景\n甲改写。[S1]\n乙改写。[S2]')
            detailed_fake_model(e,lambda r,p:r.update({field:'sha256:wrong'}))
            with record_resolver(e):e.review_prose()
            self.assertTrue(all(s['status']=='verified' for s in e.segments if s['kind']=='claim'))
            self.assertEqual(e.review['batches'][0]['raw_review'][field],'sha256:wrong')
            self.assertEqual(e.review['batches'][0]['status'],'completed')

    def test_locatable_bad_review_rows_only_reject_their_original_slots_for_three_objects(self):
        mutations = [
            lambda rows: rows[0].update(evidence_refs=['S2']),
            lambda rows: rows[0].update(evidence_refs=['S999']),
            lambda rows: rows[0].update(verdict='partial'),
            lambda rows: rows[0].update(verdict='invented'),
            lambda rows: rows[0].update(verdict=[]),
            lambda rows: rows[0].update(evidence_refs=['S1', 'S1']),
            lambda rows: rows[0].update(evidence_refs=[{}]),
            lambda rows: rows[0].update(evidence_refs='S1'),
            lambda rows: rows[0].pop('segment_id'),
            lambda rows: rows[0].update(segment_id=None),
            lambda rows: rows[0].pop('verdict'),
            lambda rows: rows[0].update(extra='not allowed'),
            lambda rows: rows.__setitem__(0, None),
        ]
        for subject in ('用药', '收费', '检验'):
            for fault, mutate in enumerate(mutations):
                with self.subTest(subject=subject, fault=fault):
                    e=engine([original(subject+'甲记录10单位。','u1','r1'),
                        original(subject+'乙记录20单位。','u2','r2')])
                    body='活动背景\n'+subject+'甲记录10单位。[S1]\n'+subject+'乙记录20单位。[S2]'
                    prose(e, body)
                    claims=[s for s in e.segments if s['kind']=='claim']
                    before=deepcopy(claims); raw_reviews=[]
                    def change(raw,p):
                        mutate(raw['segment_reviews'])
                        raw['diagnostics']=[dict(segment_id='segment-1', code='detail_unverified',
                            message='模型可选说明不能替非法回执行授信。')]
                        raw['issues']=[dict(segment_id='segment-1', reason='可选说明。', missing_evidence='待核原文。')]
                        raw_reviews.append(deepcopy(raw))
                    detailed_fake_model(e, change)
                    with record_resolver(e):
                        frozen=e.review_request(claims)
                        e.review_prose()
                        self.assertEqual(e.review_request(claims), frozen)
                    self.assertEqual([s['status'] for s in claims], ['unreviewed', 'verified'])
                    self.assertIsNone(claims[0]['review_receipt'])
                    self.assertEqual(claims[0]['diagnostics'][0]['code'], 'review_rejected')
                    self.assertEqual(claims[0]['review_issues'], [])
                    self.assertNotIn('literal_audit', claims[0])
                    self.assertTrue(claims[1]['review_receipt']['protocol_validated'])
                    self.assertEqual(claims[1]['review_receipt']['verdict'], 'supported')
                    self.assertEqual(claims[1]['literal_audit']['unmatched'], [])
                    self.assertEqual([u['citation'] for u in claims[1]['literal_audit']['evidence_units']], ['S2'])
                    self.assertEqual(e.prose, body)
                    for old, new in zip(before, claims):
                        for key in ('text', 'start', 'end', 'evidence_refs', 'missing_check_ids'):
                            self.assertEqual(new[key], old[key])
                    batch=e.review['batches'][0]
                    self.assertEqual((batch['status'], batch['acceptance'], batch['rejected_count']),
                        ('completed', 'partial', 1))
                    self.assertEqual(batch['raw_review'], raw_reviews[0])
                    self.assertEqual(batch['host_review_input']['segment_reviews'][0],
                        dict(segment_id='segment-1', verdict='unknown', evidence_refs=[]))
                    self.assertEqual(batch['host_review_input']['segment_reviews'][1],
                        raw_reviews[0]['segment_reviews'][1])
                    self.assertEqual(batch['review']['segment_reviews'][0]['verdict'], 'unknown')
                    self.assertEqual(batch['review_input_kind'], 'host_conservative_copy')
                    rejection=batch['rejected_rows'][0]
                    self.assertEqual((rejection['row_index'], rejection['local_segment_id'],
                        rejection['global_segment_id']), (1, 'segment-1', claims[0]['segment_id']))
                    self.assertEqual(rejection['original_row'], raw_reviews[0]['segment_reviews'][0])
                    self.assertEqual(claims[0]['review_rejection'], rejection)
                    self.assertEqual(batch['candidate_hash'], frozen[0]['candidate_hash'])
                    self.assertEqual(batch['evidence_hash'], frozen[1])
                    self.assertEqual(e.call_model.call_count, 1)

    def test_all_rejected_rows_are_saved_unreviewed_without_a_supported_floor(self):
        e=engine([original('完整来源。')]); prose(e,'活动背景\n甲项待核。[S1]\n乙项待核。[S1]')
        detailed_fake_model(e, lambda raw,p:[row.update(verdict='partial') for row in raw['segment_reviews']])
        with record_resolver(e):e.review_prose()
        claims=[s for s in e.segments if s['kind']=='claim']
        self.assertTrue(all(s['status']=='unreviewed' and s['review_receipt'] is None for s in claims))
        self.assertEqual(e.review['batches'][0]['rejected_count'], 2)
        self.assertEqual(e.review['batches'][0]['status'], 'completed')
        self.assertEqual(e.review['status'], 'partial')
        self.assertTrue(e.save.called)

    def test_local_rejection_keeps_prior_and_later_batches_and_literal_checks(self):
        e=engine([original('项目记录10单位。')])
        prose(e,'活动背景\n首项10单位。[S1]\n中项10单位。[S1]\n末项20单位。[S1]')
        def change(raw,p):
            if e.call_model.call_count == 2:
                raw['segment_reviews'][0]['evidence_refs']=['S999']
        detailed_fake_model(e, change)
        with record_resolver(e), patch('app.services.document_source_limited_explanation_service.MAX_SEGMENTS', 1):
            e.review_prose()
        claims=[s for s in e.segments if s['kind']=='claim']
        self.assertEqual([s['status'] for s in claims], ['verified', 'unreviewed', 'unreviewed'])
        self.assertTrue(claims[0]['review_receipt']['protocol_validated'])
        self.assertIsNone(claims[1]['review_receipt'])
        self.assertTrue(claims[2]['review_receipt']['protocol_validated'])
        self.assertTrue(claims[2]['literal_audit']['unmatched'])
        self.assertEqual([b['status'] for b in e.review['batches']], ['completed'] * 3)
        self.assertEqual([b['rejected_count'] for b in e.review['batches']], [0, 1, 0])
        self.assertEqual(e.call_model.call_count, 3)

    def test_unresolved_source_check_stays_unreviewed_and_stops_with_original_error(self):
        for reason in ('writing_source_changed', 'snapshot_locator_changed', 'receipt_shape_invalid',
                'locator_or_quality_missing', 'receipt_identity_hash_or_eligibility', 'unknown_owner_error'):
            with self.subTest(reason=reason):
                e=engine([original('被冻结原文。')]); prose(e,'活动背景\n改写。[S1]'); detailed_fake_model(e)
                with patch.object(contract, '_record_ref', return_value=(None, reason)), \
                        self.assertRaisesRegex(ValueError, reason):
                    e.review_prose()
                self.assertEqual(e.segments[1]['status'], 'unreviewed')
                self.assertEqual(e.segments[1]['diagnostics'][0]['code'], 'source_unverified')
                self.assertEqual(e.segments[1]['diagnostics'][0]['reason'], 'writing_source_' + reason)
                self.assertIsNone(e.segments[1]['review_receipt'])
                e.call_model.assert_not_called()

    def test_shared_completion_mapping_is_saved_per_batch_without_duplicate_logs(self):
        for support, completeness in dict(direct='complete',partial='partial',
                none='not_answered',unknown='unknown').items():
            for previous in ('redundant_mismatch', completeness):
                with self.subTest(support=support, previous=previous):
                    e=engine([original('活动仍待安排。')]); prose(e,'活动背景\n活动尚待安排。[S1]')
                    def change(raw,p):
                        raw.update(support_assessment='partial',answer_support=support,task_completeness=previous)
                    detailed_fake_model(e,change)
                    with record_resolver(e):e.review_prose()
                    expected=[] if previous==completeness else [dict(role='support_review:1',
                        task_completeness=[previous,completeness])]
                    batch=e.review['batches'][0]
                    self.assertEqual(batch['verdict_normalizations'],expected)
                    self.assertEqual(batch['review']['task_completeness'],completeness)
                    self.assertEqual(batch['review']['segment_reviews'][0]['verdict'],'supported')
                    with patch('app.services.material_blocks.transaction.validate_report',return_value=dict(
                            output_object=dict(gaps=[]),output='',audit=dict(rejections=[]),warnings=[])):
                        saved=json.loads(writing.encoded(e.validate()['output_object']))
                    self.assertEqual(saved['record_writing']['review']['batches'][0]['verdict_normalizations'],expected)

    def test_illegal_answer_support_remains_rejected_without_completion_repair(self):
        for support in ('invented',None,[],{}):
            e=engine([original('原文。')]); prose(e,'活动背景\n正文。[S1]')
            detailed_fake_model(e,lambda raw,p:raw.update(answer_support=support,task_completeness='partial'))
            with record_resolver(e):e.review_prose()
            self.assertEqual(e.review['batches'][0]['verdict_normalizations'],[])
            self.assertEqual(e.review['batches'][0]['status'],'failed')
            self.assertEqual(e.segments[1]['status'],'unreviewed')
            self.assertIsNone(e.segments[1]['review_receipt'])

    def test_literal_backstop_is_local_for_three_object_types_and_keeps_supported_receipt(self):
        for subject, literal, source_value in (('用药','20mg','10mg'),
                ('收费','2026-11-17','2026-11-16'),('检验','3mmol/L','4mmol/L')):
            with self.subTest(subject=subject):
                e=engine([original(subject+'记录'+source_value+'。','u1','r1'),
                    original(subject+'记录'+literal+'。','u2','r2')])
                body='活动背景\n'+subject+'记录'+literal+'。[S1]\n'+subject+'记录'+literal+'。[S2]'
                prose(e,body); claims=[s for s in e.segments if s['kind']=='claim']
                frozen=[{k:deepcopy(s[k]) for k in ('text','start','end','evidence_refs','missing_check_ids')}
                    for s in claims]
                with record_resolver(e):
                    before=e.review_request(claims)
                    detailed_fake_model(e); e.review_prose()
                    after=e.review_request(claims)
                self.assertEqual([s['status'] for s in claims],['unreviewed','verified'])
                self.assertEqual([s['review_receipt']['verdict'] for s in claims],['supported','supported'])
                self.assertTrue(all(s['review_receipt']['protocol_validated'] for s in claims))
                self.assertEqual(before,after)
                self.assertEqual(e.prose,body)
                self.assertEqual([{k:s[k] for k in frozen[0]} for s in claims],frozen)
                missing=claims[0]['literal_audit']
                self.assertEqual([u['citation'] for u in missing['evidence_units']],['S1'])
                self.assertEqual(missing['evidence_units'][0]['range'],dict(start=0,end=len(e.originals[0]['text'])))
                for mention in missing['unmatched']:
                    self.assertEqual(claims[0]['text'][mention['start']:mention['end']],mention['text'])
                batch=e.review['batches'][0]
                self.assertEqual(batch['status'],'completed')
                self.assertEqual(batch['review']['segment_reviews'][0]['verdict'],'supported')
                self.assertEqual(claims[0]['review_receipt']['review_hash'],batch['review']['review_hash'])
                with patch('app.services.material_blocks.transaction.validate_report',return_value=dict(
                        output_object=dict(gaps=[]),output='',audit=dict(rejections=[]),warnings=[])):
                    saved=json.loads(writing.encoded(e.validate()['output_object']))
                from app.services.author_result_service import project_record_writing
                projected=project_record_writing(e.version,saved)
                self.assertIn(subject+'记录'+literal,projected['sections']['context'])
                self.assertEqual(projected['sections']['context'].count('（待核：'),1)
                self.assertEqual(saved['record_writing']['segments'][1]['literal_audit'],missing)

    def test_literal_backstop_uses_only_own_record_or_reference_and_never_proof_scope(self):
        e=engine([original('安排日期2026-11-16。','u1','r1'),
            original('其他日期2026-11-17。','u2','r2')]); sent(e)
        check=e.targeted_check(dict(target='日期2026-11-17',search_terms=['2026-11-17']))
        self.assertEqual(check['check_id'],'S3')
        e.budget.input_sent([dict(role='tool',content=writing.encoded(check))])
        source=dict(source_ref='reference-receipt',source_role='reference',origin_run_id='run',
            runtime_owner='tool_runtime',channel='search_skill_kb')
        text='依据日期2026-11-17。'
        e.registry.prepare_window('reference-receipt',start=0,end=len(text),text=text,source=source)
        e.registry.return_window('reference-receipt')
        payload=dict(source_ref='reference-receipt',text=text)
        payload['writing_sources']=e._tool_aliases(payload)
        e.delivery.returned('search_skill_kb',payload,{})
        e.budget.input_sent([dict(role='tool',content=writing.encoded(payload))])
        body=('活动背景\n日期2026-11-17。[S1][S3]\n依据日期2026-11-17。[S4]\n'
            '日期2026-11-17尚未核实。[S3]')
        e.accept_prose(body); detailed_fake_model(e)
        with record_resolver(e):e.review_prose()
        claims=[s for s in e.segments if s['kind']=='claim']
        self.assertEqual([s['status'] for s in claims],['unreviewed','verified','verified'])
        self.assertEqual([u['citation'] for u in claims[0]['literal_audit']['evidence_units']],['S1'])
        self.assertEqual(claims[0]['literal_audit']['unmatched'][0]['text'],'2026-11-17')
        self.assertEqual(claims[1]['literal_audit']['mentions'][0]['matched_refs'],['S4'])
        self.assertEqual(claims[2]['literal_audit']['status'],'skipped_proof_claim')
        self.assertEqual(claims[2]['literal_audit']['evidence_units'],[])
        self.assertTrue(e.checks['S3']['checked'])
        self.assertTrue(all(s['review_receipt']['verdict']=='supported' for s in claims))

    def test_relation_only_counterexample_remains_a_known_literal_limit(self):
        e=engine([original('既往史见记录。')])
        body='活动背景\n术后转康复，既往史见记录。[S1]'
        prose(e,body); detailed_fake_model(e)
        with record_resolver(e):e.review_prose()
        segment=e.segments[1]
        self.assertEqual(segment['status'],'verified')  # Model verdict still owns relations.
        self.assertEqual(segment['literal_audit']['mentions'],[])
        self.assertEqual(segment['literal_audit']['scope'],'detected_literal_mentions_only')
        self.assertEqual(segment['review_receipt']['verdict'],'supported')
        self.assertEqual(segment['text'],body[segment['start']:segment['end']])

    def test_batch_offsets_complete_units_and_local_number_mapping(self):
        e=engine([original('完整源'+('原'*2000))])
        body='活动背景\n'+''.join('第%d项待核。[S1]\n'%i for i in range(13))
        prose(e,body); detailed_fake_model(e)
        with record_resolver(e):e.review_prose()
        self.assertEqual(len(e.review['batches']),3)
        ids=[s['segment_id'] for s in e.segments if s['kind']=='claim']
        self.assertEqual([sid for b in e.review['batches'] for sid in b['segment_ids']],ids)
        for call,batch in zip(e.call_model.call_args_list,e.review['batches']):
            request=json.loads(call.args[0][1]['content'])
            self.assertEqual(request['evidence'][0]['text'],e.originals[0]['text'])
            self.assertEqual(request['candidate']['segments'][0]['segment_id'],'segment-1')
            for local,global_id in batch['local_to_global'].items():
                s=next(s for s in e.segments if s['segment_id']==global_id)
                self.assertEqual(body[s['start']:s['end']],s['text'])
                self.assertEqual(s['review_receipt']['local_segment_id'],local)
        self.assertEqual(''.join(s['text'] for s in e.segments),body)

    def test_review_capacity_keeps_atomic_claim_and_whole_evidence_unreviewed(self):
        e=engine([original('原'*9000,'u1','r1'),original('短原文。','u2','r2')])
        prose(e,'活动背景\n超大证据。[S1]\n可核句。[S2]\n'+('长'*1201)+'[S2]')
        e.budget.max_input=5000; detailed_fake_model(e)
        with record_resolver(e):e.review_prose()
        claims=[s for s in e.segments if s['kind']=='claim']
        self.assertEqual([s['status'] for s in claims],['unreviewed','verified','unreviewed'])
        self.assertEqual(claims[2]['text'],'长'*1201+'[S2]')
        self.assertEqual(e.call_model.call_count,1)
        self.assertFalse(e.sections[0]['review_completed'])

    def test_four_sourceqa_verdicts_without_optional_explanations(self):
        for verdict in ('supported', 'unsupported', 'conflict', 'unknown'):
            with self.subTest(verdict=verdict):
                e=engine([original('原文记录活动状态。')]); prose(e,'活动背景\n活动状态改写。[S1]')
                def change(raw,p):
                    raw.pop('diagnostics')
                    raw['segment_reviews'][0]['verdict']=verdict
                    if verdict!='supported':
                        raw.update(support_assessment='partial',answer_support='partial',task_completeness='partial')
                detailed_fake_model(e,change)
                with record_resolver(e):e.review_prose()
                segment=e.segments[1]
                self.assertEqual(segment['status'],'verified' if verdict=='supported' else 'unreviewed')
                self.assertEqual(segment['review_receipt']['verdict'],verdict)
                self.assertTrue(segment['review_receipt']['protocol_validated'])
                self.assertEqual(segment['diagnostics'],[])
                self.assertEqual(e.review['batches'][0]['status'],'completed')

    def test_mixed_four_value_batch_preserves_local_verdicts_offsets_and_optional_issues(self):
        e=engine([original('完整活动来源。')])
        body='活动背景\n第一项。[S1]\n第二项。[S1]\n第三项。[S1]\n第四项。[S1]'
        prose(e,body)
        def change(raw,p):
            raw.pop('diagnostics')
            raw.update(support_assessment='partial',answer_support='partial',task_completeness='partial')
            for row,verdict in zip(raw['segment_reviews'],('supported','unsupported','conflict','unknown')):
                row['verdict']=verdict
            raw['issues']=[dict(segment_id='segment-2',reason='缺少本项支持。',missing_evidence='本项完整原文。')]
        detailed_fake_model(e,change)
        with record_resolver(e):e.review_prose()
        claims=[s for s in e.segments if s['kind']=='claim']
        self.assertEqual([s['status'] for s in claims],['verified','unreviewed','unreviewed','unreviewed'])
        self.assertEqual([s['review_receipt']['verdict'] for s in claims],['supported','unsupported','conflict','unknown'])
        self.assertEqual(claims[1]['review_issues'][0]['reason'],'缺少本项支持。')
        self.assertEqual([len(s['review_issues']) for s in claims],[0,1,0,0])
        self.assertEqual(''.join(s['text'] for s in e.segments),body)
        self.assertTrue(all(body[s['start']:s['end']]==s['text'] for s in claims))
        self.assertEqual(e.review['batches'][0]['status'],'completed')

    def test_optional_r34_diagnostics_never_create_a_host_source_block(self):
        for code,expected in [('object_mismatch','unreviewed'),('detail_unverified','flagged'),
                ('support_unestablished','flagged'),('absence_unverified','unreviewed'),(None,'unreviewed')]:
            e=engine([original('乙对象原文。')]); prose(e,'活动背景\n甲对象已经执行。[S1]')
            def change(raw,p):
                raw.update(support_assessment='conflict',answer_support='none',task_completeness='not_answered')
                raw['segment_reviews'][0]['verdict']='conflict'
                if code:raw['diagnostics']=[dict(segment_id='segment-1',code=code,message='具体支持缺口',
                    **(dict(claim_object='甲对象',source_object='乙对象') if code=='object_mismatch' else {}))]
            detailed_fake_model(e,change)
            with record_resolver(e):e.review_prose()
            self.assertEqual(e.segments[1]['status'],expected)
            self.assertEqual(e.review['batches'][0]['status'],'completed')

    def test_invalid_optional_diagnostics_are_dropped_after_validating_core(self):
        invalid=[None,{},'bad',[None],
            [dict(segment_id='segment-1',message='没有原因码')],
            [dict(segment_id='segment-1',code='invented',message='原因')],
            [dict(segment_id='segment-1',code='object_mismatch',message='对象错')],
            [dict(segment_id='segment-1',code='object_mismatch',message='对象错',claim_object='句子',source_object='未提供')],
            [dict(segment_id='segment-999',code='detail_unverified',message='未知段')],
            [dict(segment_id=[],code='detail_unverified',message='非法段')],
            [dict(segment_id='segment-1',code=[],message='非法码')],
            [dict(segment_id='segment-1',code='detail_unverified',message=' ')],
            [dict(segment_id='segment-1',code='detail_unverified',message='原因',claim_object=12)]]
        for diagnostics in invalid:
            with self.subTest(diagnostics=diagnostics):
                e=engine([original('原文。')]); prose(e,'活动背景\n句子。[S1]')
                def change(raw,p):
                    raw.update(support_assessment='partial',answer_support='partial',task_completeness='partial',
                        diagnostics=deepcopy(diagnostics))
                    raw['segment_reviews'][0]['verdict']='unknown'
                detailed_fake_model(e,change)
                with record_resolver(e):e.review_prose()
                self.assertEqual(e.review['batches'][0]['status'],'completed')
                self.assertTrue(e.review['batches'][0]['diagnostic_drops'])
                self.assertEqual(e.segments[1]['review_receipt']['verdict'],'unknown')
                self.assertEqual(e.segments[1]['diagnostics'],[])
                self.assertEqual(e.segments[1]['status'],'unreviewed')

    def test_invalid_optional_sourceqa_issues_are_dropped_without_inventing_classification(self):
        valid=dict(segment_id='segment-1',reason='本项支持不足。',missing_evidence='本项原文。')
        for issues in (None,{},[None],[dict(valid,extra=True)],[dict(valid,segment_id='segment-999')],
                [dict(valid,segment_id=[])],[dict(valid,reason='')],[valid,valid]):
            e=engine([original('原文。')]); prose(e,'活动背景\n句子。[S1]')
            def change(raw,p):
                raw.update(support_assessment='partial',answer_support='partial',task_completeness='partial',
                    issues=deepcopy(issues))
                raw['segment_reviews'][0]['verdict']='unsupported'
            detailed_fake_model(e,change)
            with record_resolver(e):e.review_prose()
            self.assertEqual(e.review['batches'][0]['status'],'completed')
            self.assertTrue(e.review['batches'][0]['issue_diagnostics'])
            self.assertEqual(e.segments[1]['status'],'unreviewed')

    def test_zero_hits_missing_proof_needs_exact_scope_send_and_semantic_review(self):
        e=engine([original('原文明示尚未服用甲项目。')]); sent(e)
        check=e.targeted_check(dict(target='目标丙执行日期',search_terms=['目标丙']))
        self.assertEqual(check['matches'],[]); self.assertNotIn('source_ref',check)
        with self.assertRaisesRegex(ValueError,'missing_unchecked'):e.proof('S2')
        e.budget.input_sent([dict(role='tool',content=writing.encoded(check))])
        e.accept_prose('活动背景\n目标丙的执行日期未见记载。[S2]\n原文明示尚未服用甲项目。[S1]')
        self.assertTrue(all(s['status']=='unreviewed' for s in e.segments if s['kind']=='claim'))
        detailed_fake_model(e)
        with record_resolver(e):e.review_prose()
        p=json.loads(e.call_model.call_args.args[0][1]['content'])
        proof_unit=next(u for u in p['evidence'] if u['citation']=='S2')
        context=json.loads(proof_unit['text'])
        self.assertEqual(context['scope_context'][0]['text'],e.originals[0]['text'])
        self.assertEqual(context['receipt']['target'],'目标丙执行日期')
        self.assertEqual(e.segments[1]['missing_check_ids'],['S2'])
        self.assertEqual(set(e.sources),{'S1'})
        self.assertTrue(e.checks['S2']['checked'])
        self.assertRegex(e.checks['S2']['review_hash'],r'^sha256:[0-9a-f]{64}$')
        e.coverage.observe(e.originals,stage='processed')
        with patch('app.services.material_blocks.transaction.validate_report',return_value=dict(
                output_object=dict(gaps=[]),output='',audit=dict(rejections=[]),warnings=[])):
            result=e.validate()
        from app.services.author_result_service import project_record_writing
        projected=project_record_writing(e.version,result['output_object'])
        self.assertIn('执行日期未见记载',projected['sections']['context'])
        self.assertNotIn('[S2]',projected['sections']['context'])
        self.assertNotIn('尚未核实该项',projected['sections']['context'])
        from app.services.check_result_completion import _writing_missing_proof
        saved = result['output_object']['record_writing']
        self.assertTrue(_writing_missing_proof(saved, 'S2'))
        saved['reading']['source_table_gaps'] = [dict(page_no=89, unit_id='table', code='table_original_unavailable')]
        self.assertTrue(saved['reading']['source_read_complete'])
        self.assertFalse(_writing_missing_proof(saved, 'S2'))

    def test_proof_reference_and_record_share_one_alias_space_without_role_inference(self):
        e=engine([original('原文明确尚未使用甲项目。')]); sent(e)
        body=e.targeted_check(dict(target='目标日期',search_terms=['目标']))
        self.assertEqual(body['check_id'],'S2')
        self.assertEqual(e.source_claims['S2'],dict(source_kind='proof',check_id='S2'))
        source=dict(source_ref='reference-receipt',source_role='reference',origin_run_id='run',
            runtime_owner='tool_runtime',channel='search_skill_kb')
        e.registry.prepare_window('reference-receipt',start=0,end=4,text='依据全文',source=source)
        e.registry.return_window('reference-receipt')
        aliases=e._tool_aliases(dict(source_ref='reference-receipt',text='依据全文'))
        self.assertEqual(aliases,[dict(ref='S3',source_ref='reference-receipt')])
        self.assertEqual(e.targeted_check(dict(target='另一目标',search_terms=['另一']))['check_id'],'S4')
        self.assertEqual(set(e.source_claims),{'S1','S2','S3','S4'})
        with self.assertRaisesRegex(ValueError,'not_citable'):e.source('S2')
        with self.assertRaisesRegex(ValueError,'missing_unchecked'):e.proof('S1')
        e.accept_prose('活动背景\n目标未记载。[S2]\n明确尚未使用。[S1]')
        claims=[s for s in e.segments if s['kind']=='claim']
        self.assertEqual(claims[0]['evidence_refs'],[])
        self.assertEqual(claims[0]['missing_check_ids'],['S2'])
        self.assertEqual(claims[1]['evidence_refs'],['S1'])
        self.assertEqual(claims[1]['missing_check_ids'],[])
        borrowed=deepcopy(claims[0]); borrowed.update(evidence_refs=['S2'],missing_check_ids=[])
        with self.assertRaisesRegex(ValueError,'citation_binding_invalid'):e.review_request([borrowed])
        forged=deepcopy(claims[1]); forged.update(evidence_refs=[],missing_check_ids=['S1'])
        with self.assertRaisesRegex(ValueError,'citation_binding_invalid'):e.review_request([forged])
        self.assertNotIn('S2',e.sources)

    def test_proof_model_projection_keeps_text_once_and_binds_original_sent_body(self):
        materials=[original('合成完整原文甲'+('甲'*1500),'u1','r1'),
            original('合成完整原文乙'+('乙'*1500),'u2','r2')]
        for o in materials:
            o['source'].update(excerpt=o['text'], locator=dict(canonical_only='宿主完整定位'))
        e=engine(materials); sent(e)
        body=e.targeted_check(dict(target='合成目标',search_terms=['合成']))
        e.budget.input_sent([dict(role='tool',content=writing.encoded(body))])
        frozen=deepcopy((body,e.originals,e.source_claims))
        before_hash=e.checks['S3']['sent_hash']
        projected=writing.proof_projection(body,e.originals,e.source_claims,e.manifest['manifest_id'])
        self.assertEqual(projected,e.proof('S3'))
        model=json.loads(projected['text'])
        self.assertEqual(model['receipt']['body_hash'],before_hash)
        self.assertEqual(model['receipt']['matches'],[dict(ref='S1',range=dict(start=0,end=len(materials[0]['text']))),
            dict(ref='S2',range=dict(start=0,end=len(materials[1]['text'])))])
        self.assertEqual([row['text'] for row in model['scope_context']],[o['text'] for o in materials])
        for row,o in zip(model['scope_context'],materials):
            self.assertEqual(row['source_ref'],o['source']['source_ref'])
            self.assertEqual(row['unit_id'],o['source']['unit_id'])
            self.assertEqual(row['manifest_id'],'frozen')
            self.assertNotIn('source',row)
            self.assertEqual(projected['text'].count(o['text']),1)
        old=writing.encoded(dict(receipt=body,scope_context=[dict(source=o['source'],text=o['text']) for o in e.originals]))
        self.assertLess(len(projected['text']),len(old))
        self.assertEqual((body,e.originals,e.source_claims),frozen)
        e.accept_prose('活动背景\n针对目标尚未见记载。[S3]'); detailed_fake_model(e)
        e.review_prose()
        request=json.loads(e.call_model.call_args.args[0][1]['content'])
        self.assertEqual(request['evidence'][0]['text'],projected['text'])
        from app.services.source_qa_contract import digest
        self.assertEqual(request['evidence_hash'],'sha256:'+digest(request['evidence']))
        self.assertEqual(e.checks['S3']['body'],frozen[0])
        self.assertEqual(e.checks['S3']['sent_hash'],before_hash)
        self.assertTrue(e.checks['S3']['checked'])
        broken=deepcopy(body); broken['matches'][0]['text']='变动'
        with self.assertRaisesRegex(ValueError,'proof_mapping_invalid'):
            writing.proof_projection(broken,e.originals,e.source_claims,'frozen')

    def test_split_physical_unit_cannot_be_reviewed_through_any_entry_point(self):
        full=original('前半记载后半条件','split','full-ref')
        safe=original('独立完整原文。','safe','safe-ref')
        e=engine([full,safe]); cut=4
        parts=[]
        for begin,end,ref in ((0,cut,'first-window'),(cut,len(full['text']),'second-window')):
            part=dict(text=full['text'][begin:end],source=dict(full['source'],source_ref=ref,start=begin,end=end))
            parts.append(part)
            e.registry.prepare_window(ref,start=begin,end=end,text=part['text'],source=part['source'])
            e.registry.return_window(ref)
        e.originals=[*parts,safe]; e.source_claims={}
        e.original_aliases, e.original_index = {}, {}
        e.run_input_rows, e.navigation_originals, e.navigation_ranges = {}, [], []
        e.run_input_items = []
        e.coverage=full_read.Coverage(e.manifest); e.coverage.observe(e.originals,stage='acquired')
        e.batches=[e.batch(e.originals,set())]
        prose(e,'活动背景\n第一窗。[S1]\n第二窗。[S2]\n独立句。[S3]'); detailed_fake_model(e)
        first=[s for s in e.segments if s['kind']=='claim'][0]
        for entry in (e.review_request,e.review_batch):
            with self.assertRaisesRegex(ValueError,'atomic_unit_too_large'):entry([first])
        e.call_model.assert_not_called()
        with record_resolver(e):e.review_prose()
        claims=[s for s in e.segments if s['kind']=='claim']
        self.assertEqual([s['status'] for s in claims],['unreviewed','unreviewed','verified'])
        self.assertEqual(claims[0]['diagnostics'][0]['code'],'review_capacity')
        self.assertEqual(e.call_model.call_count,1)
        self.assertIsNone(claims[0]['review_receipt'])
        with self.assertRaisesRegex(ValueError,'review_already_started'):
            e.accept_prose('活动背景\n新稿。[S3]')
        e=engine([full,safe])
        e.originals=[*parts,safe]; e.source_claims={}
        e.original_aliases, e.original_index = {}, {}
        e.run_input_rows, e.navigation_originals, e.navigation_ranges = {}, [], []
        e.run_input_items = []
        e.coverage=full_read.Coverage(e.manifest); e.coverage.observe(e.originals,stage='acquired')
        for part in parts:
            source=part['source']
            e.registry.prepare_window(source['source_ref'],start=source['start'],end=source['end'],
                text=part['text'],source=source)
            e.registry.return_window(source['source_ref'])
        e.batches=[e.batch(e.originals,set())]; sent(e)
        check=e.targeted_check(dict(target='全范围目标',search_terms=['目标']))
        e.budget.input_sent([dict(role='tool',content=writing.encoded(check))])
        e.accept_prose('活动背景\n目标未见记载。[S4]'); detailed_fake_model(e)
        e.review_prose()
        e.call_model.assert_not_called()
        self.assertFalse(e.checks['S4']['checked'])
        with self.assertRaisesRegex(ValueError,'atomic_unit_too_large'):
            e.review_request([s for s in e.segments if s['kind']=='claim'])

    def test_complete_virtual_group_with_whole_physical_units_remains_reviewable(self):
        e=engine([original('甲\n乙','virtual','group-ref')])
        e.originals[0]['source']['physical_spans']=[dict(unit_id='physical-a',start=0,end=1,chunk_start=0,chunk_end=1),
            dict(unit_id='physical-b',start=0,end=1,chunk_start=2,chunk_end=3)]
        e.manifest['total_chars']=2
        e.manifest['units']=[dict(unit_id=uid,chars=1,page_no=1,content_version=hashlib.md5(text.encode()).hexdigest())
            for uid,text in (('physical-a','甲'),('physical-b','乙'))]
        e.coverage=full_read.Coverage(e.manifest); e.coverage.observe(e.originals,stage='acquired')
        e.batches=[e.batch(e.originals,set())]
        prose(e,'活动背景\n完整组合改写。[S1]'); detailed_fake_model(e)
        with record_resolver(e):e.review_prose()
        self.assertEqual(e.segments[1]['status'],'verified')
        self.assertEqual(e.call_model.call_count,1)

    def test_multiple_model_tools_obey_one_limit_and_returns_are_not_proof_send_receipts(self):
        e=engine([original('完整原文。')]); e.max_steps=1
        calls=[dict(id='c'+str(i),type='function',function=dict(name=writing.MISSING_TOOL,
            arguments=writing.encoded(dict(target='具体目标',search_terms=['目标'])))) for i in (1,2)]
        def model(messages,tools,**kwargs):
            e.budget.input_sent(messages)
            return dict(content=None,tool_calls=calls,finish_reason='tool_calls')
        e.call_model=Mock(side_effect=model)
        with self.assertRaisesRegex(ToolLoopBudgetExceeded,'max_steps'):e.generate()
        self.assertEqual(e.tool_calls,1)
        self.assertEqual(e.call_model.call_count,1)
        self.assertEqual(list(e.checks),['S2'])
        self.assertEqual(e.sent_checks,set())

    def test_transport_stub_failure_and_budget_do_not_grant_review_or_reset_allowance(self):
        e=engine([original('原文。')]); prose(e,'活动背景\n句子。[S1]'); detailed_fake_model(e,observe=False)
        with record_resolver(e),self.assertRaisesRegex(ValueError,'not_actually_sent'):e.review_prose()
        self.assertEqual(e.segments[1]['status'],'unreviewed')

    def test_missing_diagnostic_without_proof_is_not_explicit_negative_fact(self):
        e=engine([original('原文明示未使用甲项目。')])
        prose(e,'活动背景\n原文没有目标日期。[S1]\n甲项目尚未使用。[S1]')
        def change(raw,p):
            raw.update(support_assessment='partial',answer_support='partial',task_completeness='partial')
            raw['segment_reviews'][0]['verdict']='unknown'
            raw['diagnostics']=[dict(segment_id='segment-1',code='absence_unverified',message='缺失主张没有针对性完整范围证明。')]
        detailed_fake_model(e,change)
        with record_resolver(e):e.review_prose()
        claims=[s for s in e.segments if s['kind']=='claim']
        self.assertEqual([s['status'] for s in claims],['unreviewed','verified'])
        self.assertEqual(claims[0]['diagnostics'][0]['code'],'absence_unverified')
        self.assertEqual(e.checks,{})

    def test_proof_cannot_grant_from_keyword_zero_or_mutated_unsent_scope(self):
        for fault in ('unsent','scope','body','negative_review'):
            e=engine([original('完整原文，日期仍待核。')]); sent(e)
            body=e.targeted_check(dict(target='目标日期',search_terms=['不存在关键词']))
            if fault!='unsent':e.budget.input_sent([dict(role='tool',content=writing.encoded(body))])
            if fault=='scope':e.checks['S2']['body']['reading_scope']='foreign'
            if fault=='body':e.checks['S2']['body']['target']='其他目标'
            e.accept_prose('活动背景\n目标日期未见记载。[S2]')
            def change(raw,p):
                raw.update(support_assessment='unknown',answer_support='unknown',task_completeness='unknown')
                raw['segment_reviews'][0]['verdict']='unknown'
            detailed_fake_model(e,change)
            e.review_prose()
            self.assertFalse(e.checks['S2']['checked'])
            self.assertEqual(e.segments[1]['status'],'unreviewed')
            self.assertEqual(e.segments[1]['diagnostics'][0]['code'],'absence_unverified')
            self.assertEqual(e.call_model.call_count,1 if fault=='negative_review' else 0)

    def test_supported_with_conflicting_optional_explanations_keeps_core_and_audits_drops(self):
        e=engine([original('完整原文。')]); prose(e,'活动背景\n第一句。[S1]\n第二句。[S1]')
        detailed_fake_model(e,lambda raw,p:raw.update(issues=[dict(segment_id='segment-2',reason='与supported冲突',
            missing_evidence='待查原文')],diagnostics=[dict(segment_id='segment-2',
            code='detail_unverified',message='与supported冲突')]))
        with record_resolver(e):e.review_prose()
        self.assertTrue(all(s['status']=='verified' and s['diagnostics']==[] and s['review_issues']==[]
            for s in e.segments if s['kind']=='claim'))
        self.assertEqual(e.review['batches'][0]['issue_diagnostics'],[
            dict(segment_id='segment-2',reason='issue_targets_supported_segment')])
        self.assertEqual(e.review['batches'][0]['diagnostic_drops'],[
            dict(segment_id='segment-2',reason='diagnostic_targets_supported_segment')])

    def test_source_changed_after_request_and_budget_failure_grant_nothing(self):
        e=engine([original('完整原文。')]); prose(e,'活动背景\n第一句。[S1]\n第二句。[S1]'); detailed_fake_model(e)
        calls=0
        def resolve(conn,run_id,claim,**kwargs):
            nonlocal calls
            calls+=1
            return dict(e.originals[0]['source'],excerpt='漂移原文' if e.call_model.called else '完整原文。'),None
        with patch.object(contract,'_record_ref',side_effect=resolve),self.assertRaisesRegex(ValueError,'source_changed'):
            e.review_prose()
        self.assertTrue(all(s['status']=='unreviewed' for s in e.segments if s['kind']=='claim'))
        for mode in ('cancel','rounds','time','cumulative'):
            e=engine([original('原文。')]); detailed_fake_model(e)
            if mode=='cancel':e.cancelled=lambda:True
            if mode=='rounds':e.logical_calls=e.max_steps+6
            if mode=='time':e.budget.max_seconds=.001
            if mode=='cumulative':e.budget.max_total_input=1
            with self.assertRaises(ToolLoopBudgetExceeded):e.call([],phase='support_review:1')
            e.call_model.assert_not_called()
        e=engine([original('原文。')]); prose(e,'活动背景\n句子。[S1]')
        e.call_model=Mock(side_effect=httpx.ReadTimeout('private-body'))
        with record_resolver(e),self.assertRaises(httpx.ReadTimeout):e.review_prose()
        self.assertEqual(e.review['batches'][0]['error'],'ReadTimeout')
        self.assertEqual(e.segments[1]['status'],'unreviewed')

    def test_json_owner_repair_is_syntax_only_and_phase_contract_is_not_coerced(self):
        e=engine([original('原文。')]); prose(e,'活动背景\n句子。[S1]')
        def model(messages,tools,**kwargs):
            e.budget.input_sent(messages)
            return dict(content='```json\n'+writing.encoded(detailed_supported(messages))+'\n```')
        e.call_model=model
        with record_resolver(e),patch.object(writing.report_json,'repair',wraps=writing.report_json.repair) as repair:
            e.review_prose()
        self.assertFalse(repair.call_args.kwargs['unwrap'])
        self.assertTrue(any(s.get('repair_actions')==['strip_fences'] for s in e.steps))
        for raw in ('{"x":1,"x":2}','[{}]'):
            with patch.object(writing.report_json,'repair',side_effect=AssertionError('not syntax failure')):
                with self.assertRaises(ValueError):writing.unique_object(raw)

    def test_checkpoint_refreshes_completion_with_body_before_its_only_commit(self):
        from app.services import general_run_persistence as persistence
        from app.services.check_result_completion import for_saved_run
        from tests.unit.test_record_writing_projection import report, version as shaped_version

        class Connection:
            def __init__(self):
                self.row = dict(run_id='run', status='running', output_object_json=writing.encoded(report()),
                    trace_json='{}', agent_trace_json='{}', options_json='{}', inputs_json='{}',
                    skill_version_snapshot_json=writing.encoded(shaped_version()), completion_state='complete',
                    cancel_requested_at=None)
                self.events, self.commits, self.source_params = [], 0, None

            def execute(self, query, params=()):
                normalized = ' '.join(query.split())
                if normalized.startswith('UPDATE general_runs SET output_object_json='):
                    self.events.append('source')
                    self.source_params = params
                    self.row.update(output_object_json=params[0], output=params[1], author_result_json=params[2])
                elif normalized.startswith('SELECT run_id,'):
                    self.events.append('select_updated_source')
                    return SimpleNamespace(fetchone=lambda: {k:self.row[k] for k in ('run_id', *persistence.SOURCE_COLUMNS)})
                elif normalized.startswith('UPDATE general_runs SET completion_state='):
                    self.events.append('completion')
                    self.row.update(completion_state=params[0], limit_codes=params[1], completion_summary_json=params[2])
                else:
                    raise AssertionError('unexpected persistence query')

            def commit(self):
                self.events.append('commit')
                self.commits += 1

        e = engine([original('原文。')])
        e.version = shaped_version(); e.shape = writing.declaration(e.version)
        e.conn = Connection(); e.run_ctx = SimpleNamespace(run_id='run')
        e.sections = []; e.stop_reason = None; e.progress = Mock()
        partial = report()
        partial['record_writing'].update(status='partial', completed=False)
        partial['record_writing']['reading'].update(source_read_complete=False, completed=False,
            processed_chars=50, pending_assessment=[dict(unit_id='u',start=50,end=100)])
        partial['record_writing']['sections'][-1].update(status='partial', completed=False)
        expected_report = deepcopy(partial)
        e.validate = Mock(return_value=dict(status='failed', output='尚未投影的正文', audit=dict(rejections=[]), output_object=partial))

        def source_write(conn, query, params):
            self.assertIs(conn, e.conn)
            self.assertEqual(conn.commits, 0)
            self.assertIn("WHERE run_id=%s AND status='running'", query)
            self.assertIn('RETURNING general_runs.run_id AS _completion_run_id', query)
            conn.execute(query, params)
            return [dict(_completion_run_id='run')]

        # Only emulate the database's source-write result. The save adapter,
        # project_completion, for_saved_run and derive all run their real code.
        with patch.object(persistence, 'fetch_all', side_effect=source_write):
            result = writing.RecordWriting.save(e)
        self.assertEqual(e.conn.row['completion_state'], 'processing')
        self.assertEqual(e.conn.events, ['source','select_updated_source','completion','commit'])
        self.assertEqual(e.conn.commits, 1)
        self.assertEqual(e.conn.row['status'], 'running')
        self.assertEqual(json.loads(e.conn.source_params[0]), expected_report)
        self.assertEqual(e.conn.source_params[1], writing.render_author(result['author_result']))
        self.assertEqual(json.loads(e.conn.source_params[2]), result['author_result'])
        self.assertEqual(e.conn.source_params[3], 'run')
        summary = json.loads(e.conn.row['completion_summary_json'])
        self.assertFalse(summary['can_claim_clear'])
        # The list summary intentionally omits details; the real detail owner
        # must still expose the partial reading/section work as pending.
        completion = for_saved_run(e.conn.row)
        self.assertEqual(completion['state'], summary['state'])
        self.assertTrue(completion['pending'])
        self.assertFalse(completion['can_claim_clear'])


if __name__=='__main__':unittest.main()
