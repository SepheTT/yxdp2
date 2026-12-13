"""Offline replay of the Phase 0 document, table and synthetic record outputs."""
import hashlib
import json
import unittest
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch

from app.services import authoring_review_facts as facts
from app.services import authoring_workspace_checking as checking
from app.services import authoring_review_loop as loop
from app.services import authoring_workspace_document as document
from app.services.authoring_workspace_core import result_digest
from app.services import authoring_workspace_identity as identity
from app.services import authoring_workspace_service as workspace
from app.services import authoring_workspace_table as table
from app.services import authoring_workspace_workflow as workflow
from app.services import authoring_workspace_writing as writing
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from app.services.tool_runtime.document_delivery import DocumentDelivery

FROZEN = json.loads((Path(__file__).parents[1] / 'fixtures' / 'authoring_review_phase0.json').read_text())
ORIGINALS = FROZEN['originals']
CHECKPOINTS = {hashlib.sha256(text.encode()).hexdigest(): text for text in ORIGINALS}
MATERIAL = {'material_id': 'frozen-material', 'material_revision': 'r1'}


def table_preview(tag):
    recorded = FROZEN['ppi']['runs'][tag]
    items = recorded['items']
    # The fixture retains the report contents, with envelope fields minimized.
    report = dict(schema_version='check_items/v1', table_ref=recorded['table_ref'], items=items,
                  completion={'expected_pairs': len(items)})
    trace = {'steps': [{'step': 'document_delivery_snapshot', 'windows': recorded.get('windows', [])}]}
    return dict(status='success', output_object=report, workspace_result=report, trace=trace,
                result_completion={'state': 'complete', 'coverage_known': True})


def fixed_workflow_preview(tag):
    preview = FROZEN[tag]
    return dict(preview, workspace_result=dict(kind=workflow.materials.CHAIN, report=preview['output_object'], complete=True))


def saved_feedback(*marks, route='requirements'):
    return dict(marks=list(marks), changes=[], review_choices={mark['mark_id']: dict(
        route=route, item_key=mark.get('item_key')) for mark in marks})


def mark(mark_id, unit_id, text, *, item_key=None):
    return dict(mark_id=mark_id, unit_id=unit_id, text=text, item_key=item_key)


def citation_pairs(sources):
    return {(source['page'], source['quote']) for source in sources if source['quote']}


class Replay:
    """Supply frozen store reads to the production authoring and administrator services."""

    def __init__(self, adapter, before, after, *repeats, feedback=None, earlier=None, previews=None):
        self.adapter = adapter
        self.conn = Mock()
        self.conn.execute.side_effect = self.fetch_run
        self.previews = {}
        self.published = False
        self.file_texts = {}
        self.state = dict(root_id='root', skill_id='skill', adapter_key=adapter.KEY, workspace_revision=0,
                          materials={}, active_attempt_key=None, shape=None, attempts={}, feedback=feedback or {},
                          current=None, review_target=None)
        self.form = dict(name='合成测试', authoring_entry={'original_text': '合成工作要求'})
        self.actor = dict(root_id='root', user_id='author')
        self.fixture = previews or FROZEN
        if earlier:
            self.add(earlier, version=1, purpose='initial')
        baseline_version = 2 if earlier else 1
        self.add(before, version=baseline_version, purpose='revision' if earlier else 'initial', base=earlier)
        self.add(after, version=baseline_version + 1, purpose='revision', base=before)
        self.state['current'] = {field: self.state['attempts'][after][field] for field in ('run_id', 'version_id')}
        for tag in repeats:
            self.add(tag, version=baseline_version + 1, purpose='repeat', base=after)
        for tag, saved in self.state['feedback'].items():
            self.save_feedback(tag, saved)

    def save_feedback(self, tag, saved):
        units = self.adapter.project_preview(tag, self.previews[tag])
        digests = {unit['unit_id']: unit['unit_digest'] for unit in units}
        digests[None] = result_digest(tag, units)
        self.state['feedback'][tag] = dict(saved, marks=[dict(
            mark, run_id=tag, unit_digest=digests[mark['unit_id']]) for mark in saved['marks']])

    def add(self, tag, *, version, purpose, base=None, preview=None, material=MATERIAL):
        self.state['attempts'][tag] = dict(run_id=tag, skill_id='skill', version_id=f'v{version}', sequence=
            len(self.state['attempts']) + 1, material=material, purpose=purpose, base={'run_id': base} if base else None)
        self.previews[tag] = dict(preview or self.fixture[tag], run_id=tag)
        if self.adapter == document:
            frozen = self.previews[tag]
            if 'table_rows' not in frozen['result_view']:
                rows = [dict(id=row['unit_id'], values=row['cells'], sources=[])
                        for row in frozen['output_object']['units']]
                frozen['result_view'] = dict(frozen['result_view'], table_rows=rows)

    def root(self):
        return dict(self.state['current'], form_draft_id='root', owner_user_id='author', state='draft',
                    workspace=self.state, form_json=self.form, assist_json={'workspace': self.state})

    def fetch_run(self, sql, args):
        if 'FROM encounter_run_bindings' in sql:
            return Mock(**{'fetchone.return_value': None})  # Synthetic records carry no HIS binding.
        assert 'FROM general_runs' in sql, sql
        tag, version_id = args
        attempt = self.state['attempts'][tag]
        assert attempt['version_id'] == version_id
        preview = self.previews[tag]
        row = dict(run_id=tag, skill_version_id=version_id, status=preview['status'],
                   output_object_json=preview.get('output_object'), trace_json=preview.get('trace'),
                   agent_trace_json=None, process_cleared_at=None, options_json=None)
        return Mock(**{'fetchone.return_value': row})

    def read(self, *, review_run_id=None, review_only=False):
        with ExitStack() as context:
            self.mock_store(context)
            result = workspace._project_workspace(self.conn, self.root(), user_id='author', is_admin=False,
                advance=False, review_only=review_only, review_run_id=review_run_id)
        return result if review_only else result[0]

    def mock_store(self, context):
        context.enter_context(patch('app.services.patient_record_access.saved_writing_excerpt_reader',
            return_value=lambda ref: CHECKPOINTS.get(ref.get('excerpt_sha256'))))
        context.enter_context(patch.object(workspace, '_preview', side_effect=lambda _conn, attempt, **_:
            self.previews[attempt['run_id']]))
        context.enter_context(patch.object(workspace, '_review_eligible', side_effect=lambda _conn, ws, adapter,
            attempt, preview: attempt['version_id'] == ws['current']['version_id'] and loop.complete(adapter, preview)))
        context.enter_context(patch.object(workspace, 'get_settings', return_value=Mock(feature_authoring_workspace_writes=True)))
        context.enter_context(patch.object(workspace, 'fetch_one', side_effect=lambda _, sql, *__:
            {'is_published': 1} if self.published and 'SELECT is_published' in sql else None))
        # The minimized archive lacks the version source form and original ACL rows.
        context.enter_context(patch.object(workspace, '_resolve_attempt_source', side_effect=KeyError('source form')))
        context.enter_context(patch('app.services.report_blueprint_workspace.project', return_value={}))
        # Nor does it keep the original files behind ordinary file trials.
        context.enter_context(patch.object(facts, '_material_texts', side_effect=lambda *_: self.file_texts))

    def update(self, **changes):
        def persist(_conn, _row, state, **_):
            self.state = deepcopy(state)

        with ExitStack() as context:
            self.mock_store(context)
            context.enter_context(patch.object(workspace.forms, '_owned', side_effect=lambda *_, **__: self.root()))
            context.enter_context(patch.object(workspace.forms, 'validate_file_references'))
            context.enter_context(patch.object(workspace.forms, 'get_form', side_effect=lambda *_, **__:
                {'workspace': self.read()}))
            context.enter_context(patch.object(workspace, '_write', side_effect=persist))
            context.enter_context(patch('app.services.report_blueprint_workspace.confirm'))
            return workspace.update_workspace(self.conn, **self.actor,
                expected_workspace_revision=self.state['workspace_revision'], **changes)['workspace']

    def admin(self):
        with ExitStack() as context:
            self.mock_store(context)
            context.enter_context(patch.object(identity, 'version_root', return_value=self.root()))
            context.enter_context(patch.object(identity, 'fetch_one', return_value={}))
            return identity.review_readiness(self.conn, {'skill_id': 'skill',
                'skill_version_id': self.state['current']['version_id']})


class ReviewPhase0(unittest.TestCase):
    def assert_submitted(self, replay, trial, rows):
        replay.update(review_run_id=trial)
        receipt = replay.admin()
        self.assertTrue(receipt['ready'], receipt)
        self.assertEqual(receipt['run_id'], trial)
        self.assertEqual(receipt['review_items'], rows)
        return receipt['review_items']

    def test_ppi_07_removes_one_original_without_changing_production_result(self):
        old, new = ('7afd1400', '1f0c600d')
        replay = Replay(table, old, new, previews={tag: table_preview(tag) for tag in (old, new)})
        for tag in (old, new):
            self.assertEqual(replay.previews[tag]['workspace_result']['table_ref']['row_indices'], [11, 12, 13])
        state = replay.read()['review_loop']
        changed, = self.assert_submitted(replay, new, state['review_items'])
        self.assertEqual(changed['review_reasons'], ['changed'])
        self.assertFalse(changed['result_changed'])
        self.assertTrue(changed['source_changed'])
        before, after = changed['before']['result'], changed['runs'][0]['result']
        self.assertEqual(before['value'], '资料 · 检查项 · 未见问题')
        self.assertEqual(after['value'], before['value'])
        recorded = replay.previews[old]['workspace_result']['items']
        check, = [item for item in recorded if item['check_id'] == 'check_7']
        stem = FROZEN['ppi']['registered_originals'][1]
        expected, = [source['quote'] for source in check['basis'] if source.get('quote', '').startswith(stem)]
        lost, = {quote for _, quote in citation_pairs(before['basis']) - citation_pairs(after['basis'])}
        self.assertEqual(lost, expected)
        self.assertIn('中度', lost)
        self.assertEqual([len(citation_pairs(part['basis'])) for part in (before, after)], [3, 2])

    def test_ppi_simple_group_has_distinct_check_4_and_check_5_changes(self):
        old, new = ('3b9362e8', '2886ae83')
        replay = Replay(table, old, new, previews={tag: table_preview(tag) for tag in (old, new)})
        state = replay.read()['review_loop']
        changes = self.assert_submitted(replay, new, state['review_items'])
        by_check = {row['before']['result']['unit_id'].rsplit(':', 1)[-1]: row for row in changes}
        self.assertEqual(set(by_check), {'check_4', 'check_5'})
        self.assertFalse(by_check['check_4']['result_changed'])
        self.assertTrue(by_check['check_4']['source_changed'])
        changed = by_check['check_5']
        self.assertTrue(changed['result_changed'])
        self.assertTrue(changed['source_changed'])
        before, after = changed['before']['result'], changed['runs'][0]['result']
        self.assertEqual(before['value'], '资料 · 检查项 · 未见问题')
        self.assertEqual(after['value'], '资料 · 检查项 · 需人工核对')
        (_, source), = citation_pairs(before['basis'])
        self.assertIn('GORD', source)
        self.assertIn('维持治疗', source)
        self.assertEqual(citation_pairs(after['basis']), set())

    def assert_sentence(self, column, sentence, page, quote):
        claims = column['result']['claims']
        hit, = [claim for claim in claims if sentence in claim['text']]
        self.assertEqual(citation_pairs(hit['basis']), {(page, quote)})

    def test_r2_both_body_to_heading_changes_reach_admin_with_originals(self):
        old, new, repeat = ('B-write-old1', 'B-write-new1', 'B-write-new2')
        feedback = {old: saved_feedback(mark('r2', **FROZEN['r2_mark']))}
        replay = Replay(writing, old, new, repeat, feedback=feedback)
        state = replay.read()['review_loop']
        self.assertTrue(state['can_review'])
        submitted = self.assert_submitted(replay, new, state['review_items'])
        card, = [row for row in submitted if row['key'] == 'part:material']
        self.assertTrue(card['result_changed'])
        self.assertTrue(card['source_changed'])
        for previous, first, second, page, original, title in (
            ('S3：出院用药信息', '包含出院用药及服用时点信息。', '包含出院用药及记录范围说明。',
             1, ORIGINALS[2], ORIGINALS[0]),
            ('S8：院内临时医嘱信息', '包含院内临时医嘱及合成条目信息。', '包含院内临时医嘱记录。',
             2, ORIGINALS[7], ORIGINALS[5]),
        ):
            with self.subTest(sentence=previous):
                self.assert_sentence(card['before'], previous, page, original)
                self.assert_sentence(card['runs'][0], first, page, title)
                self.assert_sentence(card['runs'][1], second, page, title)
        feedback_entries = [mark for row in submitted for mark in row['feedback']]
        self.assertIn((old, FROZEN['r2_mark']['text']), [(item['run_id'], item['text']) for item in feedback_entries])

    def assert_r3_pair(self, card, base, trial):
        first_base = base == 'B-write-new1'
        after, = [column for column in (*card['runs'], *card['other_runs']) if column['run_id'] == trial]
        self.assertEqual(card['before']['run_id'], base)
        self.assertTrue(card['result_changed'])
        self.assertTrue(after['section_fallback'])
        for first, second, replacement, page, title in (
            ('包含出院用药及服用时点信息。', '包含出院用药及记录范围说明。',
             '出院记录：提供本次就诊的出院记录原文。', 1, ORIGINALS[0]),
            ('包含院内临时医嘱及合成条目信息。', '包含院内临时医嘱记录。',
             '临时医嘱：提供另一页临时医嘱原文。', 2, ORIGINALS[5]),
        ):
            with self.subTest(base=base, trial=trial, original=replacement):
                previous = first if first_base else second
                self.assert_sentence(card['before'], previous, page, title)
                self.assert_sentence(after, replacement, page, title)
                self.assertNotIn(previous, after['result']['value'])

    def test_r3_both_lost_sentences_from_each_baseline_and_incomplete_repeat(self):
        complete, incomplete = ('B-r3-new1', 'B-r3-new2')
        for base in ('B-write-new1', 'B-write-new2'):
            with self.subTest(base=base):
                feedback = {base: saved_feedback(mark('r3', **FROZEN['r3_mark'], item_key='material:0'))}
                replay = Replay(writing, base, complete, feedback=feedback, earlier='B-write-old1')
                state = replay.read()['review_loop']
                self.assertTrue(state['can_review'])
                submitted = self.assert_submitted(replay, complete, state['review_items'])
                card, = [row for row in submitted if row['key'] == 'part:material']
                self.assert_r3_pair(card, base, complete)
                self.assertEqual(card['runs'][0]['version_number'], 3)
                self.assertEqual(card['before']['version_number'], 2)
                feedback_entries = [item for row in submitted for item in row['feedback']]
                self.assertIn((base, 'material:0', FROZEN['r3_mark']['text']),
                    [(item['run_id'], item['unit_id'], item['text']) for item in feedback_entries])
                self.assertEqual(FROZEN[incomplete]['status'], 'success')
                replay.add(incomplete, version=3, purpose='repeat', base=complete)
                updated = replay.read()
                state = updated['review_loop']
                self.assertFalse(state['can_review'])
                self.assertIn('出院用药', str(state['incomplete_trials']))
                self.assertEqual(updated['review_target']['status'], 'needs_update')
                card, = [row for row in state['recheck_rows'] if row['key'] == 'part:material']
                self.assert_r3_pair(card, base, incomplete)
                self.assertFalse(replay.admin()['ready'])
                self.assertEqual(replay.admin()['review_items'], submitted)

    def test_writing_feedback_keeps_unique_paragraph_anchor_after_its_position_changes(self):
        old, new = 'B-write-new1', 'reordered'
        revised = deepcopy(FROZEN[old])
        section, = [section for section in revised['result_view']['sections'] if section['key'] == 'material']
        section['reader_parts'].insert(0, {'text': '新增段落。\n'})
        section['text'] = '新增段落。\n\n' + section['text']
        replay = Replay(writing, old, new, previews={old: FROZEN[old], new: revised})
        units = writing.project_preview(old, replay.previews[old])
        anchor, = [unit for unit in units if '包含出院用药及服用时点信息。' in unit['text']]
        unit_id = anchor['unit_id']
        replay.update(feedback_run_id=old, marks=[dict(mark('moved', unit_id, '核对原段'),
                                                      run_id=old, unit_digest=anchor['unit_digest'])])
        replay.update(feedback_run_id=old, review_choice=dict(
            mark_id='moved', route='requirements', item_key=unit_id))
        state = replay.read()['review_loop']
        card, = [row for row in state['review_items'] if row['key'] == 'part:material']
        self.assertEqual(card['feedback'][0]['unit_id'], unit_id)
        self.assertEqual(card['feedback'][0]['run_id'], old)
        after, = card['runs']
        self.assertFalse(after.get('section_fallback', False))
        self.assertNotEqual(after['matched_unit_id'], unit_id)
        sentence, = [claim for claim in after['result']['claims'] if claim['unit_id'] == after['matched_unit_id']]
        self.assertIn('包含出院用药及服用时点信息。', sentence['text'])
        self.assertEqual(citation_pairs(sentence['basis']), {(1, ORIGINALS[0])})

    def test_two_writing_feedbacks_keep_their_own_paragraph_and_sentence_sources(self):
        old, new, repeat = 'B-write-old1', 'B-write-new1', 'B-write-new2'
        replay = Replay(writing, old, new, repeat)
        expected = [(old, 'S3：出院用药信息', ORIGINALS[2]), (new, '包含出院用药及服用时点信息。', ORIGINALS[0])]
        for tag, sentence, _ in expected:
            unit, = [unit for unit in writing.project_preview(tag, replay.previews[tag]) if sentence in unit['text']]
            replay.save_feedback(tag, saved_feedback(mark(tag, unit['unit_id'], '核对本段')))
        rows = replay.read()['review_loop']['review_items']
        card, = [row for row in self.assert_submitted(replay, new, rows) if row['key'] == 'part:material']
        self.assertEqual([entry['run_id'] for entry in card['feedback']], [old, new])
        for entry, (tag, sentence, original) in zip(card['feedback'], expected):
            self.assertEqual(entry['result']['unit_id'], entry['unit_id'])
            self.assert_sentence(entry, sentence, 1, original)

    def test_fixed_workflow_ignores_citation_order_in_step_two(self):
        tag = 'B-chain-seeded-new1'
        before = fixed_workflow_preview(tag)
        after = deepcopy(before)
        new_refs = after['workspace_result']['report']['steps'][1]['paragraphs'][0]['source_refs']
        self.assertGreater(len(new_refs), 1)
        new_refs.reverse()
        replay = Replay(workflow, tag, 'reordered', previews={tag: before, 'reordered': after})
        unit_id = workflow.project_preview(tag, before)[-1]['unit_id']
        replay.save_feedback(tag, saved_feedback(mark('step', unit_id, '核对第二步')))
        row, = replay.read()['review_loop']['review_items']
        self.assertFalse(row['result_changed'])
        self.assertFalse(row['source_changed'])
        self.assertNotEqual(row['before']['result']['value'], row['runs'][0]['result']['value'])
        self.assertEqual([part['text'] for part in row['before']['result']['claims']],
                         [part['text'] for part in row['runs'][0]['result']['claims']])

    def assert_same_check_with_different_reasons(self, adapter):
        first, second = '原文有合成标签。', '从原文可找到合成标签。'
        report = dict(schema_version='check_items/v1', completion={'expected_pairs': 1},
            display={'labels': {'manual_required': '未标记'}},
            items=[dict(object_id='object', check_id='label', check_label='合成检查',
                conclusion_code='manual_required', reason=first, basis=[dict(page=1, quote='合成标签丙')])])
        before = dict(status='success', output_object=report, workspace_result=report,
                      result_completion={'state': 'complete', 'coverage_known': True})
        after = deepcopy(before)
        after['workspace_result']['items'][0]['reason'] = second
        replay = Replay(adapter, 'before', 'after', previews={'before': before, 'after': after})
        replay.save_feedback('before', saved_feedback(mark('check', 'object:label', '核对结论')))
        row, = replay.read()['review_loop']['review_items']
        left, right = row['before']['result'], row['runs'][0]['result']
        self.assertFalse(row['result_changed'])
        self.assertFalse(row['source_changed'])
        self.assertIn('未标记', left['value'])
        self.assertIn('未标记', right['value'])
        self.assertIn(first, left['value'])
        self.assertIn(second, right['value'])
        self.assertEqual(citation_pairs(right['basis']), {(1, '合成标签丙')})
        after['workspace_result']['items'][0]['conclusion_code'] = 'issue'
        changed, = replay.read()['review_loop']['review_items']
        self.assertTrue(changed['result_changed'])
        self.assertFalse(changed['source_changed'])

    def assert_calculation_witness_move_is_listed(self, adapter):
        witnesses = [dict(page=1, quote='合成日期甲'), dict(page=1, quote='合成日期乙')]
        report = dict(schema_version='check_items/v1', completion={'expected_pairs': 1},
            display={'labels': {'done': '未见问题'}},
            items=[dict(object_id='object', check_id='days', check_label='合成疗程', conclusion_code='done',
                        basis=[dict(quote='', calculation_witnesses=witnesses)])])
        before = dict(status='success', output_object=report, workspace_result=report,
                      result_completion={'state': 'complete', 'coverage_known': True})
        after = deepcopy(before)
        after['workspace_result']['items'][0]['basis'][0]['calculation_witnesses'][1]['page'] = 2
        replay = Replay(adapter, 'before', 'after', previews={'before': before, 'after': after})
        row, = replay.read()['review_loop']['review_items']
        self.assertFalse(row['result_changed'])
        self.assertTrue(row['source_changed'])
        self.assertEqual(citation_pairs(row['runs'][0]['result']['basis']), {(1, '合成日期甲'), (2, '合成日期乙')})

    def test_record_checking_lists_a_moved_calculation_witness(self):
        self.assert_calculation_witness_move_is_listed(checking)

    def test_table_checking_lists_a_moved_calculation_witness(self):
        self.assert_calculation_witness_move_is_listed(table)

    def test_fixed_workflow_lists_a_changed_pending_paragraph_without_feedback(self):
        tag = 'B-chain-seeded-new1'
        before = deepcopy(fixed_workflow_preview(tag))
        pending = before['workspace_result']['report']['steps'][1]['paragraphs'][0]
        pending.update(state='unverified', reason='见第 1 页')
        after = deepcopy(before)
        after['workspace_result']['report']['steps'][1]['paragraphs'][0]['reason'] = '见第 2 页'
        replay = Replay(workflow, tag, 'changed', previews={tag: before, 'changed': after})
        row, = replay.read()['review_loop']['review_items']
        self.assertTrue(row['result_changed'])
        self.assertEqual(row['runs'][0]['result']['claims'][0]['text'], '待人工核对：见第 2 页')

    def test_table_batch_reports_a_page_only_change_as_a_source_change(self):
        def preview(page):
            report = dict(items=[dict(item_index=0, item_key='group', row_indices=[1], result=dict(verdict='不合理',
                findings=[dict(verdict='不合理', reason='合成剂量超出', basis=[dict(
                    document_name='合成说明书', document_id='doc', page_no=page, excerpt='合成用量原句')])]))])
            return dict(status='success', result_completion={'state': 'complete'}, result_view={},
                        output_object=report, workspace_result=dict(kind=workflow.materials.TABLE, report=report))
        replay = Replay(workflow, 'before', 'after', previews={'before': preview(1), 'after': preview(2)})
        row, = replay.read()['review_loop']['review_items']
        self.assertFalse(row['result_changed'])
        self.assertTrue(row['source_changed'])
        claim = row['runs'][0]['result']['claims'][0]
        self.assertIn('合成剂量超出', claim['text'])
        self.assertEqual(citation_pairs(claim['basis']), {(2, '合成用量原句')})

    def test_record_checking_only_compares_conclusion_and_original(self):
        self.assert_same_check_with_different_reasons(checking)

    def test_table_checking_only_compares_conclusion_and_original(self):
        self.assert_same_check_with_different_reasons(table)

    def test_document_ignores_explanation_outside_cell_value_and_keeps_originals(self):
        tag = 'B-doc-new1'
        before = deepcopy(FROZEN[tag])
        after = deepcopy(before)
        for unit in after['output_object']['units']:
            for source in unit.get('citations', []):
                source['document_name'] = '新版查看说明'
        replay = Replay(document, tag, 'relabelled', previews={tag: before, 'relabelled': after})
        old_items = replay.read()['review_loop']['review_items']
        self.assertEqual(old_items, [])
        unit_id = document.project_preview(tag, replay.previews[tag])[0]['unit_id']
        replay.save_feedback(tag, saved_feedback(mark('cell', unit_id, '核对结果')))
        rows = replay.read()['review_loop']['review_items']
        self.assertTrue(rows)
        for row in rows:
            self.assertFalse(row['result_changed'])
            self.assertFalse(row['source_changed'])

    def test_writing_ignores_reference_labels_with_same_sentence_and_original(self):
        tag = 'B-write-new1'
        before = deepcopy(FROZEN[tag])
        after = deepcopy(before)
        view = after['result_view']
        renamed = {ref: f'copy-{ref}' for ref in view['refs']}
        view['refs'] = {renamed[ref]: source for ref, source in view['refs'].items()}
        for section in view['sections']:
            for part in section.get('reader_parts', []):
                ids = part.get('source_ids') or []
                if ids:
                    updated = [renamed[ref] for ref in ids]
                    part['text'] = part['text'].replace(f"【出处：{'、'.join(ids)}】", f"【出处：{'、'.join(updated)}】")
                    part['source_ids'] = updated
        replay = Replay(writing, tag, 'renamed', previews={tag: before, 'renamed': after})
        unit, = [unit for unit in writing.project_preview(tag, before) if '包含出院用药及服用时点信息。' in unit['text']]
        replay.save_feedback(tag, saved_feedback(mark('paragraph', unit['unit_id'], '核对原文')))
        row, = replay.read()['review_loop']['review_items']
        self.assertFalse(row['result_changed'])
        self.assertFalse(row['source_changed'])
        self.assertNotEqual(row['before']['result']['value'], row['runs'][0]['result']['value'])

    def test_eight_frozen_document_cells_survive_row_binding_change_without_false_flags(self):
        previous, current = ('B-doc-new1', 'B-doc-new2')
        original_rows = FROZEN[previous]['output_object']['units']
        current_rows = FROZEN[current]['output_object']['units']
        marks = [mark(f'{index}/{field}', row['unit_id'], f'核对{field}') for index, row in enumerate(original_rows)
                 for field in row['cell_claims']]
        replay = Replay(document, previous, current)
        with ExitStack() as context:
            replay.mock_store(context)
            before = facts.run_facts(replay.conn, document, replay.state['attempts'][previous], FROZEN[previous], [],
                                     user_id='author')
        for entry in marks:
            field = entry['mark_id'].split('/')[-1]
            entry['item_key'], = [key for key, item in before.items()
                                  if item['unit_id'] == entry['unit_id'] and key.endswith(f':{field}')]
        replay.save_feedback(previous, saved_feedback(*marks))
        rows = replay.read()['review_loop']['recheck_rows']
        self.assertEqual(len(rows), 8)
        for row in rows:
            entry, = row['feedback']
            index, field = entry['mark_id'].split('/')
            original_row, current_row = original_rows[int(index)], current_rows[int(index)]
            with self.subTest(row=index, field=field):
                self.assertFalse(row['result_changed'])
                self.assertFalse(row['source_changed'])
                self.assertFalse(row['row_source_changed'])
                self.assertTrue(row['row_sources_unbound'])
                left, right = row['before']['result'], row['runs'][0]['result']
                self.assertEqual(left['value'], original_row['cell_claims'][field]['text'])
                self.assertEqual(right['value'], left['value'])
                self.assertEqual(left['basis_scope'], 'item')
                self.assertEqual(right['basis_scope'], 'row')
                self.assertEqual({source['quote'] for source in left['basis']},
                                 {source['quote'] for source in original_row['cell_claims'][field]['citations']})
                self.assertEqual({source['quote'] for source in right['basis']},
                                 {source['quote'] for source in current_row['citations']})

    def test_fixed_workflow_keeps_step_text_and_literal_verdict(self):
        tags = [f'B-chain-seeded-{tag}' for tag in ('old1', 'new1', 'new2')]
        replay = Replay(workflow, *tags, previews={tag: fixed_workflow_preview(tag) for tag in tags})
        state = replay.read()['review_loop']
        self.assertTrue(state['can_review'])
        step = next(row for row in state['recheck_rows'] if row['key'] == 'part:step_2:deliverable')
        self.assertTrue(step['result_changed'])
        self.assertIn('建议每日服用1片', step['runs'][0]['result']['value'])

    def test_live_receipt_uses_saved_agent_trace_and_only_lists_actual_sends(self):
        trace = {'trace_json': {'agent_trace': FROZEN['B-doc-old1']['trace']},
                 'agent_trace_json': None, 'process_cleared_at': None}
        result = facts.document_delivery(facts._run_trace(trace))
        self.assertTrue(result['entries'])
        self.assertTrue(all(entry['ranges'] for entry in result['entries']))
        self.assertFalse(facts.document_delivery(facts._run_trace(dict(trace, process_cleared_at='cleared')))['entries'])
        returned = {'steps': [dict(step='document_delivery_snapshot', windows=[
            dict(source_ref='B1-not-sent', actually_sent=False, sent_ranges=[[0, 2]])])]}
        self.assertFalse(facts.document_delivery(returned)['entries'])
        saved = {'steps': [
            dict(step='document_delivery_actual_send', windows=[dict(source_ref='B1-sent', start=3, end=5)]),
            dict(step='document_delivery_snapshot', windows=[
                dict(source_ref='B1-sent', actually_sent=True, sent_ranges=[[3, 5]], start=0, text='头未送原文尾未送'),
                dict(source_ref='B1-not-sent', actually_sent=False, sent_ranges=[[0, 3]], start=0, text='另一段')]),
        ]}
        delivery = facts.document_delivery(saved)
        window, = delivery['entries']
        self.assertEqual(window['ranges'], [[3, 5]])
        self.assertEqual(window['_originals'], ['原文'])
        item = dict(label='合成结果', value='有原文', basis=[], unit_id='row', delivery=delivery)
        result, = facts.mark_facts({'field': item}, 'row')
        public, = result['delivery']['entries']
        self.assertEqual(public['ref'], 'B1-sent')
        self.assertEqual(public['excerpt'], '原文')
        self.assertNotIn('_originals', public)

    def test_one_shot_uses_actual_phase_and_check_scope(self):
        run_id = 'B1-table-receipt'
        registry = HostReceiptRegistry(request_id=run_id, scope=SCOPE_SKILL_KB, run_id=run_id)
        delivery = DocumentDelivery(registry, None, [])
        for ref, source in (
            ('row', {'object_id': 'B1-group'}), ('own', {}), ('other', {}), ('repair', {}), ('not-sent', {}),
        ):
            registry.prepare_window(ref, start=0, end=2, text='原文', source=dict(source, general_run_id=run_id))
            registry.return_window(ref)

        def message(entries):
            return {'role': 'user', 'content': json.dumps({'results': entries}, ensure_ascii=False)}

        def entry(ref, checks=()):
            return dict(source_ref=ref, text='原文', check_ids=list(checks))

        first = message([entry('row'), entry('own', ['A']), entry('other', ['B'])])
        delivery.input_sent([first])
        repair = message([entry('repair', ['A'])])
        not_sent = message([entry('not-sent', ['A'])])
        calls = {'first': {'delivery': deepcopy(registry.export_delivery_windows()), 'material': {'prepared': {
            'parts': [('rows', first), ('reference_data', not_sent)]}}}}
        delivery.input_sent([repair])
        calls['repair'] = {'delivery': registry.export_delivery_windows(), 'material': {'prepared': {
            'parts': [('rows', first), ('kb', repair)]}}, 'pairs': [['B1-group', 'A', []]]}
        row = {'run_id': run_id}
        trace = {'steps': delivery.steps}
        a = facts._one_shot_delivery(calls, row, {'object_id': 'B1-group', 'check_id': 'A'}, trace)
        b = facts._one_shot_delivery(calls, row, {'object_id': 'B1-group', 'check_id': 'B'}, trace)
        self.assertEqual([(e['ref'], e['phase'], e['shared']) for e in a['entries']], [
            ('row', 'first', True), ('own', 'first', False), ('repair', 'repair', False)])
        self.assertEqual([(e['ref'], e['phase']) for e in b['entries']], [('row', 'first'), ('other', 'first')])
