import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services import authoring_review_compare as compare
from app.services import authoring_review_facts as facts
from app.services import authoring_review_loop as loop
from app.services import authoring_workspace_checking as checking
from app.services import authoring_workspace_identity as identity
from app.services import authoring_workspace_writing as writing
from app.services import authoring_workspace_workflow as workflow
from app.services.authoring_workspace_core import edit_scope


def receipt(ref, text, **location):
    return dict(ref=ref, ranges=[[0, len(text)]], locator=location, _originals=[text])


def document_item(kind, *, value='同一句。', quote='合成页标题'):
    return dict(label='合成项', value=value, evidence_ok=True, delivered=True,
                basis=[facts.source_fact(dict(quote=quote), 'A')],
                delivery=facts.document_delivery({'steps': [dict(step='document_delivery_snapshot', windows=[
                    dict(source_ref='A', source={'block_kind': kind}, actually_sent=True,
                         start=0, text=quote, sent_ranges=[[0, len(quote)]])])]}, complete=True))


def writing_result(*paragraphs):
    items = facts.items('record-writing', {'result_view': {'sections': [
        {'key': 'material', 'title': '记录范围'}], 'refs': {'A': {'quote': '已送达的原文'}}}}, [
        dict(unit_id=f'material:{index}', text=text, source_ids=['A'],
             reader_parts=[dict(text=text, source_ids=['A'])])
        for index, text in enumerate(paragraphs)
    ])
    for part in items['part:material']['paragraphs']:
        part['delivery'] = facts.delivery_fact('writing', [receipt('A', '已送达的原文')])
    return items


class AuthoringReviewCorrections(unittest.TestCase):
    def test_document_fields_display_every_explicitly_bound_citation(self):
        name = dict(quote='通用名称：合成名称', page_no=1)
        second_name = dict(quote='通用名称：另一合成名称', page_no=2)
        rows = [dict(unit_id=f'r{index}', pairable=True, citations=[source], cell_claims={
            'name': dict(text=value, citations=[source], state='verified'),
            'form': dict(text='未标注', citations=[source], state='verified'),
            'other': dict(text='缺项', state='unverified'),
        }) for index, (value, source) in enumerate((('合成名称', name), ('另一合成名称', second_name)), 1)]
        labels = [dict(key=key, label=label) for key, label in (
            ('name', '通用名称'), ('form', '剂型'), ('other', '其他'))]
        preview = dict(output_object=dict(units=rows), result_view=dict(fields=labels))
        projected = facts.items('document-file', preview, [])
        for index, source in enumerate((name, second_name), 1):
            with self.subTest(row=index):
                items = facts.mark_facts(projected, f'r{index}')
                self.assertEqual([[cite['quote'] for cite in item['basis']] for item in items],
                                 [[source['quote']], [source['quote']], []])

    def test_legacy_document_row_citations_are_not_displayed_as_field_bindings(self):
        row = dict(unit_id='r1', pairable=True, state='verified',
                   cells={'name': '合成名称', 'form': '未标注'}, citations=[dict(quote='通用名称：合成名称')])
        projected = facts.items('document-file', dict(output_object=dict(units=[row])), [])
        self.assertTrue(projected['field:r1:name']['evidence_ok'])
        self.assertEqual([item['basis'] for item in facts.mark_facts(projected, 'r1')], [[], []])

    def test_document_fields_keep_shared_quote_for_source_and_converted_values(self):
        citation = dict(quote='1000克', page_no=1)
        row = dict(unit_id='row', pairable=True, cell_claims={
            'source': dict(text='1000克', state='verified', citations=[citation]),
            'converted': dict(text='1 kg', state='verified', citations=[citation]),
        })
        projected = facts.items('document-file', dict(output_object=dict(units=[row])), [])
        self.assertEqual([[source['quote'] for source in item['basis']]
                          for item in facts.mark_facts(projected, 'row')], [['1000克'], ['1000克']])

    def test_document_field_keeps_bound_quote_with_transformed_value_and_sibling_name(self):
        name = dict(quote='样品甲', page_no=1)
        weight = dict(quote='样品甲净重1000克', page_no=1)
        row = dict(unit_id='row', pairable=True, cell_claims={
            'name': dict(text='样品甲', state='verified', citations=[name]),
            'weight': dict(text='1 kg', state='verified', citations=[weight]),
        })
        preview = dict(output_object=dict(units=[row]))
        for shared in (False, True):
            with self.subTest(shared=shared):
                if shared:
                    row['cell_claims']['name']['citations'].append(weight)
                    row['cell_claims']['weight']['citations'].insert(0, name)
                items = facts.items('document-file', preview, [])
                self.assertEqual([source['quote'] for source in compare._public(items['field:row:weight'])['basis']],
                                 [name['quote'], weight['quote']] if shared else [weight['quote']])
                self.assertEqual([source['quote'] for source in facts.mark_facts(items, 'row')[0]['basis']],
                                 [name['quote'], weight['quote']] if shared else [name['quote']])

    def test_current_and_base_feedback_rows_are_scoped_without_duplicate_other_rows(self):
        material = dict(material_id='sample')
        old = dict(run_id='old', version_id='v1', purpose='initial', sequence=0, material=material, skill_id='sample')
        new = dict(run_id='new', version_id='v2', purpose='revision', sequence=1, material=material, skill_id='sample',
                   base={'run_id': 'old'})
        repeat = dict(run_id='repeat', version_id='v2', purpose='repeat', sequence=2, material=material,
                      base={'run_id': 'new'})
        attempts = {attempt['run_id']: attempt for attempt in (old, new, repeat)}
        previews = {run_id: dict(status='success') for run_id in attempts}
        views = {run_id: dict(units=[]) for run_id in attempts}
        adapter = SimpleNamespace(KEY='document-file', assess_run=lambda preview: True)
        ws = dict(attempts=attempts, current=new, root_id='sample')

        def feedback(scope, run_id, route):
            key = compare.expectation_key(scope, run_id, 'mark')
            return key, dict(marks=[dict(mark_id='mark', unit_id='row', text='合成反馈')],
                review_choices={'mark': dict(item_key=scope, route=route, expectation_key=key)})

        def project_run(conn, adapter, attempt, *args, **kwargs):
            return {field: dict(scope=field, unit_id='row', label=field, delivered=True, evidence_ok=True,
                        value=f'{field}-{attempt["run_id"]}', basis=[facts.source_fact(dict(quote=f'{field}出处'))])
                    for field in ('甲项', '乙项', '丙项')}

        old_key, old_feedback = feedback('甲项', 'old', 'saved')
        _, new_feedback = feedback('乙项', 'new', 'execution')
        expected = {old_key: dict(scope='甲项', label='甲项', run_id='old', mark_id='mark', target=False)}
        with patch.object(facts, 'run_facts', side_effect=project_run), patch.object(
                loop, 'workspace_expectations', return_value=expected):
            state = loop.project(None, ws, adapter, previews, views, {'old': old_feedback, 'new': new_feedback},
                                 user_id='author', review_ready=True)
            waiting = loop.project(None, dict(ws, attempts={'old': old}, current=old), adapter,
                                   {'old': previews['old']}, views, {'old': old_feedback},
                                   user_id='author', review_ready=False)
        self.assertTrue(state['has_feedback'])
        self.assertTrue(waiting['has_feedback'])
        self.assertEqual(waiting['recheck_rows'][0]['runs'], [])
        self.assertIn('同一份材料再试', waiting['recheck_rows'][0]['reason'])
        self.assertEqual([row['label'] for row in state['recheck_rows']], ['甲项', '乙项', '丙项'])
        self.assertEqual([row['label'] for row in state['recheck_rows'] if row['target']], ['甲项', '乙项'])
        current = state['recheck_rows'][1]
        self.assertEqual(current['before']['value'], '乙项-new')
        self.assertEqual(current['before_version_number'], 2)
        self.assertEqual([item['value'] for item in current['runs']], ['乙项-repeat'])
        self.assertEqual(current['before']['basis'][0]['quote'], '乙项出处')
        self.assertEqual(current['verdict'], 'changed')
        self.assertFalse(next(row for row in state['rows'] if row['key'] == '乙项')['target'])

    def test_feedback_on_second_repeat_uses_its_result_and_waits_for_a_later_same_material_trial(self):
        sample = dict(material_id='sample')
        old = dict(run_id='old', version_id='v1', purpose='initial', sequence=0, material=sample, skill_id='skill')
        revision = dict(old, run_id='revision', version_id='v2', purpose='revision', sequence=1, base={'run_id': 'old'})
        first = dict(revision, run_id='first', purpose='repeat', sequence=2, base={'run_id': 'revision'})
        second = dict(first, run_id='second', sequence=3)
        different = dict(first, run_id='different', sequence=4, purpose='secondary', material={'material_id': 'other'})
        later = dict(first, run_id='later', sequence=5)
        attempts = {attempt['run_id']: attempt for attempt in (old, revision, first, second, different, later)}
        previews = {run_id: dict(status='success' if run_id != 'later' else 'running') for run_id in attempts}
        views = {run_id: dict(units=[]) for run_id in attempts}
        adapter = SimpleNamespace(KEY='document-file', assess_run=lambda preview: True)
        ws = dict(attempts=attempts, current=revision, root_id='root', review_target={'run_id': 'first', 'version_id': 'v2'})
        key = compare.expectation_key('field', 'second', 'mark')
        feedback = {'second': dict(marks=[dict(mark_id='mark', unit_id='row', text='核对字段')],
            review_choices={'mark': dict(item_key='field', route='execution', expectation_key=key)})}
        expected = {key: dict(scope='field', run_id='second', mark_id='mark', label='字段', target=True,
                             contains=['later'])}

        def project_run(conn, adapter, attempt, *args, **kwargs):
            run_id = attempt['run_id']
            return {'field': dict(scope='field', unit_id='row', label='字段', delivered=True, evidence_ok=True,
                                  value=run_id, basis=[facts.source_fact(dict(quote=run_id))])}

        with patch.object(facts, 'run_facts', side_effect=project_run), patch.object(
                loop, 'workspace_expectations', side_effect=lambda *args, run_id, **kw:
                expected if run_id == 'second' else {}):
            waiting = loop.project(None, ws, adapter, previews, views, feedback, user_id='author', review_ready=True)
            previews['later']['status'] = 'success'
            rechecked = loop.project(None, ws, adapter, previews, views, feedback, user_id='author', review_ready=True)
        row, = [row for row in waiting['recheck_rows'] if row['target']]
        self.assertEqual(row['before']['value'], 'second')
        self.assertEqual(row['before']['basis'][0]['quote'], 'second')
        self.assertEqual(row['runs'], [])
        self.assertIn('同一份材料再试', row['reason'])
        row, = [row for row in rechecked['recheck_rows'] if row['target']]
        self.assertEqual([item['value'] for item in row['runs']], ['later'])
        self.assertEqual(row['reason'], '请用同一份材料再试一次。')
        self.assertEqual([item['value'] for item in rechecked['rows'][0]['runs']], ['revision', 'first'])

    def test_feedback_paragraph_is_excluded_from_other_section_results(self):
        material = dict(material_id='sample')
        old = dict(run_id='old', version_id='v1', purpose='initial', sequence=0, material=material, skill_id='skill')
        new = dict(old, run_id='new', version_id='v2', purpose='revision', sequence=1, base={'run_id': 'old'})
        ws = dict(attempts={'old': old, 'new': new}, current=new, root_id='root')
        previews = {run_id: dict(status='success') for run_id in ws['attempts']}
        views = {run_id: dict(units=[]) for run_id in previews}
        key = compare.expectation_key('part:material', 'old', 'mark')
        feedback = {'old': dict(marks=[dict(mark_id='mark', unit_id='material:0', text='反馈')],
            review_choices={'mark': dict(item_key='material:0', route='saved', expectation_key=key)})}
        expected = {key: dict(scope='part:material', run_id='old', mark_id='mark', label='首段', target=False,
                             paragraph=dict(unit_id='material:0', unique=True, body_hash=compare.digest('正文甲')))}
        cases = [((), (), '正文甲'), ((), (), '正文甲已改'),
                 (('正文乙', '正文丙'), ('正文丁', '正文丙'), '正文甲')]
        for other_before, other_after, revised_text in cases:
            with self.subTest(other_before=other_before, revised_text=revised_text):
                projected = {'old': writing_result('正文甲', *other_before),
                             'new': writing_result(*other_after, revised_text)}
                with patch.object(facts, 'run_facts', side_effect=lambda conn, adapter, attempt, *a, **kw:
                        projected[attempt['run_id']]), patch.object(loop, 'workspace_expectations', return_value=expected):
                    result = loop.project(None, ws, writing, previews, views, feedback, user_id='author', review_ready=True)
                target, = [row for row in result['recheck_rows'] if row['target']]
                self.assertEqual(target['before']['value'], '正文甲')
                self.assertEqual(target['runs'][0]['value'], revised_text)
                if revised_text != '正文甲':
                    self.assertEqual(target['verdict'], 'insufficient')
                other = [row for row in result['recheck_rows'] if not row['target']]
                if other_before:
                    row, = other
                    self.assertEqual(row['before']['value'], '\n'.join(other_before))
                    self.assertEqual(row['runs'][0]['value'], '\n'.join(other_after))
                    self.assertEqual(row['verdict'], 'changed')
                else:
                    self.assertEqual(other, [])

    def test_review_limits_follow_actual_version_references_and_adapter(self):
        material = dict(material_id='sample')
        old = dict(run_id='old', version_id='v1', purpose='initial', sequence=0, material=material,
                   reference_readiness={'file': 'old'})
        primary = dict(run_id='new', version_id='v2', purpose='revision', sequence=1, material=material,
                       base={'run_id': 'old'})
        previews = {run_id: dict(status='success') for run_id in ('old', 'new', 'swap', 'swap-again')}
        views = {run_id: dict(units=[]) for run_id in previews}
        for key in ('table-checking', 'document-file', 'record-checking', 'record-writing', 'fixed-workflow'):
            for references in ({'file': 'old'}, {'file': 'new'}, {'file': 'old', 'added': 'ready'}, {}):
                with self.subTest(adapter=key, references=references):
                    new = dict(primary, reference_readiness=references)
                    ws = dict(attempts={'old': old, 'new': new}, current=new,
                              review_target=dict(run_id='new', version_id='v2'))
                    adapter = SimpleNamespace(KEY=key, assess_run=lambda preview: True)
                    unused_delta = {'new': dict(reference_delta={'add_file_ids': ['draft']})}
                    with patch.object(facts, 'run_facts', return_value={}):
                        state = loop.project(None, ws, adapter, previews, views, unused_delta,
                                             user_id='author', review_ready=True)
                    expected = [loop.TABLE_LIMIT] if key == 'table-checking' else []
                    if references != old['reference_readiness']:
                        expected.append(loop.REFERENCE_LIMIT)
                    self.assertEqual(state['limits'], expected)
                    swap = dict(new, run_id='swap', purpose='material', sequence=2, base={'run_id': 'new'},
                                material={'material_id': 'replacement'})
                    swap_again = dict(swap, run_id='swap-again', sequence=3, base={'run_id': 'swap'},
                                      material={'material_id': 'third'})
                    with patch.object(facts, 'run_facts', return_value={}):
                        attempts = {**ws['attempts'], 'swap': swap, 'swap-again': swap_again}
                        after_swap = loop.project(None, dict(ws, current=swap_again, attempts=attempts), adapter,
                            previews, views, unused_delta, user_id='author', review_ready=True)
                    self.assertEqual(after_swap['limits'], expected)
                    with patch.object(identity, 'version_root', return_value=dict(workspace=ws, state='draft')), \
                         patch.object(identity, '_review_state', return_value=(ws['review_target'], state)), \
                         patch.object(identity, 'fetch_one', return_value=None):
                        readiness = identity.review_readiness(None, {'skill_version_id': 'v2'})
                    self.assertEqual(readiness['limits'], expected)

    def test_two_marks_in_one_section_remain_distinct_and_other_paragraph_cannot_fix_selected(self):
        original = writing_result('甲项：缺失。', '乙项：待补。')
        revised = writing_result('甲项：缺失。', '乙项：已补。')
        # The second mark has no verified old sentence to preserve.
        original['part:material']['paragraphs'][1]['delivery'] = facts.delivery_fact('unavailable')
        feedback = dict(marks=[dict(mark_id=mark, unit_id=f'material:{index}', text='补内容')
                               for index, mark in enumerate(('one', 'two'))], changes=[])
        captured = {}
        with patch.object(facts, 'run_facts', return_value=original), patch.object(
                loop, 'workspace_expectations', side_effect=lambda *args, update, **kw: captured.update(update)):
            for index, (mark, match) in enumerate((('one', '甲项'), ('two', '乙项'))):
                loop.save_choice(None, {'root_id': 'B1'}, writing,
                    {'run_id': 'old', 'skill_id': 'B1', 'material': {'material_id': 'B1'}},
                    {}, [{'unit_id': f'material:{i}'} for i in range(2)], feedback, dict(
                        mark_id=mark, route='requirements', item_key=f'material:{index}',
                        expectation=dict(match=[match], contains=['已补'], allowed_sources=['已送达的原文'])),
                    (), user_id='author')
        one, two = (feedback['review_choices'][mark]['expectation_key'] for mark in ('one', 'two'))
        self.assertNotEqual(one, two)
        self.assertEqual(set(captured), {one, two})
        self.assertEqual([item['value'] for item in facts.mark_facts(original, 'material:0')], ['甲项：缺失。'])
        before = compare.with_expectations(original, captured, run_id='old')
        after = compare.with_expectations(revised, captured, run_id='new')
        self.assertEqual(compare.compare_item(before[one], [after[one], after[one]], expected=captured[one])['verdict'],
                         'unfixed')
        self.assertEqual(compare.compare_item(before[two], [after[two], after[two]], expected=captured[two])['verdict'],
                         'fixed')
        ambiguous = compare.with_expectations(writing_result('甲项：已补。', '甲项：待补。'), captured, run_id='new')
        outcome = compare.compare_item(before[one], [after[one], ambiguous[one]], expected=captured[one])
        self.assertEqual(outcome['verdict'], 'insufficient')
        self.assertTrue(outcome['manual'])

    def test_citation_downgrade_requires_all_new_citations_to_be_verified_headings(self):
        def item(ref, quote, fragment):
            source = facts.source_fact(dict(quote=quote), ref)
            delivery = facts.document_delivery({'steps': [dict(step='document_delivery_snapshot', windows=[
                dict(source_ref=ref, source=fragment, actually_sent=True,
                     start=0, text=quote, sent_ranges=[[0, len(quote)]])])]})
            return dict(label='合成项', value='同一句。', evidence_ok=True, delivered=True,
                        basis=[source], delivery=delivery)

        before = item('old', '正文原句', {'block_kind': 'paragraph'})
        heading = item('new', '页别', {'block_kind': 'title'})
        unknown = item('new', '页别', {})
        mixed = dict(heading, basis=heading['basis'] + before['basis'],
                     delivery=facts.delivery_fact('document', heading['delivery']['entries'] + before['delivery']['entries']))
        duplicate = dict(heading, basis=[*heading['basis'], dict(heading['basis'][0], ref='unsent')])

        regression = compare.compare_item(before, [heading, heading])
        self.assertEqual(regression['verdict'], 'regression')
        self.assertTrue(regression['manual'])
        self.assertEqual(regression['reason'], '出处从正文退到只挂标题。')
        for run in (unknown, mixed, duplicate, dict(heading, delivery=facts.delivery_fact('unavailable'))):
            with self.subTest(run=run):
                self.assertEqual(compare.compare_item(before, [heading, run])['verdict'], 'changed')

    def test_plain_text_slice_containing_only_a_title_does_not_prove_body(self):
        def item(fragment):
            quote = '合成页标题'
            return dict(label='合成项', value='同一句。', evidence_ok=True, delivered=True,
                        basis=[facts.source_fact(dict(quote=quote), 'A')],
                        delivery=facts.document_delivery({'steps': [dict(step='document_delivery_snapshot', windows=[
                            dict(source_ref='A', source=fragment, actually_sent=True,
                                 start=0, text=quote, sent_ranges=[[0, len(quote)]])])]}))

        heading = item({'block_kind': 'title'})
        for fragment in ({'block_kind': 'text_segment'}, {'block_kind': 'text'}, {}):
            with self.subTest(fragment=fragment):
                self.assertEqual(compare.compare_item(item(fragment), [heading, heading])['verdict'], 'changed')

    def test_content_expectation_does_not_clear_unverified_citation_change(self):
        heading = document_item('title', value='已补。')
        expected = {'item': dict(contains=['已补'], coverage_reviewed=True, target=True)}
        for old_value in ('未补。', '已补。'):
            with self.subTest(old_value=old_value):
                before = {'item': document_item('text_segment', value=old_value)}
                result = compare.compare(before, [{'item': heading}] * 2, expected, complete=True)
                row, = result['rows']
                self.assertEqual(row['verdict'], 'changed')
                pending, = loop.pending_changes(result['rows'])
                self.assertEqual(pending['key'], 'item')

    def test_selected_paragraph_keeps_its_alignment_when_citation_ids_change(self):
        def result(ref, quote, kind):
            text = f'段落正文。【出处：{ref}】'
            projected = facts.items('record-writing', {'result_view': {'sections': [
                {'key': 'material', 'title': '范围'}], 'refs': {ref: {'quote': quote}}}}, [
                dict(unit_id='material:0', text=text, source_ids=[ref],
                     reader_parts=[dict(text=text, source_ids=[ref])])])
            selected, = projected['part:material']['paragraphs']
            selected['delivery'] = facts.delivery_fact('writing', [
                dict(receipt(ref, quote), _fragment_role=kind)])
            return projected, selected

        old, selected = result('R1', '正文出处', 'body')
        new, _ = result('R2', '页别', 'heading')
        expected = dict(mark=dict(scope='part:material', run_id='old', target=True,
            paragraph=dict(unit_id='material:0', body_hash=compare.digest(compare.writing_body(selected)), unique=True)))
        left, right = compare.with_expectations(old, expected, run_id='old'), compare.with_expectations(new, expected)
        self.assertEqual(compare.compare_item(left['mark'], [right['mark'], right['mark']],
                                              expected=expected['mark'])['verdict'], 'regression')

    def test_shrunken_writing_cannot_be_fixed_or_kept_and_unchanged_stays_out_of_list(self):
        scope = 'part:material'
        old_text = '核对材料逐项来源并记录上下文，保留各段的范围说明以及条件句。' * 3
        original = writing_result(old_text)[scope]['paragraphs'][0]
        revised = writing_result('已补。')[scope]['paragraphs'][0]
        expected = dict(contains=['已补'], allowed_sources=['已送达的原文'], target=True)
        comparison = compare.compare({'short': original, 'same': original},
                                     [{'short': revised, 'same': original}] * 2,
                                     {'short': expected}, complete=True)
        short, same = comparison['rows']
        self.assertEqual(short['verdict'], 'changed')
        self.assertEqual(short['lost_sentences'], [old_text])
        self.assertEqual(same['verdict'], 'kept')
        pending = loop.pending_changes(comparison['rows'])
        self.assertEqual([row['key'] for row in pending], ['short'])
        self.assertEqual(pending[0]['before']['value'], old_text)
        self.assertEqual(pending[0]['runs'][1]['value'], '已补。')

        # The size check also applies when the old prose has no verified citations.
        missing_receipt = dict(original, delivery=facts.delivery_fact('unavailable'))
        result = compare.compare_item(missing_receipt, [revised, revised], expected=expected)
        self.assertEqual(result['verdict'], 'changed')
        self.assertIn('正文都明显缩短', result['reason'])
        self.assertEqual(result['lost_sentences'], [])

        projected = dict(version_id='v2', manual_items=[], changed_items=pending, can_review=True,
                         incomplete_trial_sequences=[], next_step='可以交审。')
        target = dict(version_id='v2', run_id='new', changed_items_digest=compare.digest(pending))
        self.assertEqual(loop.effective_target(target, projected, ['new']), target)
        projected['changed_items'] = []
        self.assertEqual(loop.effective_target(target, projected, ['new'])['status'], 'needs_update')

    def test_citation_requires_actual_unambiguous_delivery_and_retains_author_location(self):
        location = dict(page=2, version_id='v2', section='正文')
        quote = '两处都可能出现的原文'
        basis = [facts.source_fact(dict(quote=quote, **location), 'chosen')]
        before = dict(delivered=True, value='旧值')
        updated = dict(delivered=True, value='新值', evidence_ok=True, basis=basis)
        expected = dict(contains=['新值'], allowed_sources=[quote], target=True)
        identical = receipt('other', quote, page=1, version_id='v1', section='附录')
        chosen = receipt('chosen', quote, **location)
        cases = [
            ('unavailable', facts.delivery_fact('unavailable', [chosen]), {}, 'insufficient'),
            ('empty', facts.delivery_fact('writing'), {}, 'insufficient'),
            ('unrelated', facts.delivery_fact('writing', [identical]), {}, 'insufficient'),
            ('same words', facts.delivery_fact('writing', [chosen, identical]), {}, 'insufficient'),
            ('same window', facts.delivery_fact('writing', [receipt('chosen', quote * 2, **location)]), {}, 'insufficient'),
            ('wrong version', facts.delivery_fact('writing', [chosen]), {'version_id': 'v1'}, 'insufficient'),
            ('version not in receipt', facts.delivery_fact('writing', [receipt('chosen', quote, page=2)]),
             {'version_id': 'v2'}, 'insufficient'),
            ('section not in receipt', facts.delivery_fact('writing', [receipt('chosen', quote, page=2)]),
             {'section': '正文'}, 'insufficient'),
            ('located', facts.delivery_fact('writing', [chosen, identical]), location, 'fixed'),
        ]
        for case, delivery, source_location, verdict in cases:
            with self.subTest(case=case):
                after = dict(updated, delivery=delivery)
                self.assertEqual(compare.compare_item(before, [after, after],
                    expected=dict(expected, source_location=source_location))['verdict'], verdict)

    def test_unit_key_citation_must_use_its_delivered_coordinates(self):
        quote = '合成原文'
        before = dict(delivered=True, value='旧值')
        for start, end, verdict in ((30, 34, 'insufficient'), (0, 4, 'fixed')):
            with self.subTest(start=start, end=end):
                item = dict(delivered=True, value='新值', evidence_ok=True,
                            basis=[facts.source_fact(dict(quote=quote, unit_key='A', start=start, end=end))],
                            delivery=facts.delivery_fact('document', [receipt('A', quote)]))
                self.assertEqual(compare.compare_item(before, [item, item], expected=dict(
                    contains=['新值'], allowed_sources=[quote], target=True))['verdict'], verdict)

    def test_other_completed_repeat_changes_are_in_the_submitted_checklist(self):
        material = dict(material_id='synthetic')
        old = dict(run_id='old', version_id='v1', purpose='initial', sequence=0, material=material)
        primary = dict(run_id='primary', version_id='v2', purpose='revision', sequence=1,
                       material=material, base={'run_id': 'old'})
        early, later = [dict(run_id=run_id, version_id='v2', purpose='repeat', sequence=sequence,
                             material=material, base={'run_id': 'primary'})
                        for sequence, run_id in enumerate(('early', 'later'), 2)]
        attempts = {attempt['run_id']: attempt for attempt in (old, primary, early, later)}
        previews = {run_id: {'status': 'success'} for run_id in attempts}
        views = {run_id: {'units': []} for run_id in attempts}
        adapter = SimpleNamespace(KEY='fixed-workflow', assess_run=lambda preview: True)
        ws = dict(attempts=attempts, current=primary)

        original = dict(label='收费频次', value='按一次收费', delivered=True, evidence_ok=True,
                        basis=[facts.source_fact(dict(quote='每项计费一次。', page=1))])
        for value, source in [('按两次收费', original['basis']),
                              ('按一次收费', [facts.source_fact(dict(quote='按项目次数计费。', page=3))]),
                              ('按两次收费', [facts.source_fact(dict(quote='每项计费两次。', page=3))])]:
            with self.subTest(value=value, source=source):
                changed = dict(original, value=value, basis=source)

                def project_run(conn, adapter, attempt, *args, **kwargs):
                    return {'fee': changed if attempt['run_id'] == 'later' else original}

                with patch.object(facts, 'run_facts', side_effect=project_run):
                    projecting = dict(user_id='author', review_ready=True)
                    submitting = loop.project(None, ws, adapter, previews, views, {},
                                              review_run_id='early', **projecting)
                    pending, = submitting['changed_items']
                    target = dict(run_id='early', version_id='v2',
                                  changed_items_digest=compare.digest(submitting['changed_items']))
                    submitted = loop.project(None, dict(ws, review_target=target), adapter, previews, views, {},
                                             **projecting)
                    with patch.object(identity, 'version_root', return_value={
                            'state': 'draft', 'workspace': dict(ws, review_target=target)}), patch.object(
                            identity, '_review_state', return_value=(loop.effective_target(target, submitted, ['early']), submitted)
                            ), patch.object(identity, 'fetch_one', return_value=None):
                        readiness = identity.review_readiness(None, {'skill_version_id': 'v2'})
                    incomplete = dict(previews, later=dict(status='success', result_completion={'state': 'incomplete'}))
                    self.assertEqual(loop.project(None, ws, adapter, incomplete, views, {},
                                                  review_run_id='early', **projecting)['changed_items'], [])
                self.assertTrue(submitted['can_review'])
                self.assertEqual(submitted['run_count'], 2)
                self.assertEqual(submitted['manual_items'], [])
                self.assertEqual(submitted['rows'][0]['verdict'], 'changed')
                self.assertEqual(submitting['changed_items'], submitted['changed_items'])
                self.assertEqual(pending['verdict'], 'changed')
                self.assertEqual([run['value'] for run in pending['runs']], ['按一次收费', '按一次收费', value])
                self.assertEqual(pending['runs'][2]['basis'], source)
                self.assertEqual(loop.effective_target(target, submitted, ['early']), target)
                self.assertTrue(readiness['ready'])
                self.assertEqual(readiness['run_id'], 'early')
                self.assertEqual(readiness['changed_items'], [pending])

    def test_selected_repeat_keeps_citation_regression_when_later_repeat_restores_body(self):
        material = dict(material_id='synthetic')
        old = dict(run_id='old', version_id='v1', purpose='initial', sequence=0, material=material)
        primary = dict(run_id='primary', version_id='v2', purpose='revision', sequence=1,
                       material=material, base={'run_id': 'old'})
        early, later = [dict(run_id=run_id, version_id='v2', purpose='repeat', sequence=sequence,
                             material=material, base={'run_id': 'primary'})
                        for sequence, run_id in enumerate(('early', 'later'), 2)]
        attempts = {attempt['run_id']: attempt for attempt in (old, primary, early, later)}
        previews = {run_id: {'status': 'success'} for run_id in attempts}
        views = {run_id: {'units': []} for run_id in attempts}
        adapter = SimpleNamespace(KEY='document-file', assess_run=lambda preview: True)
        body = document_item('paragraph', quote='合成正文依据')
        heading = document_item('title')
        items = {'old': body, 'primary': heading, 'early': heading, 'later': body}

        def project(ws, previews, **kwargs):
            with patch.object(facts, 'run_facts', side_effect=lambda conn, adapter, attempt, *args, **kw:
                              {'item': items[attempt['run_id']]}):
                return loop.project(None, ws, adapter, previews, views, {}, user_id='author',
                                    review_ready=True, **kwargs)

        ws = dict(attempts=attempts, current=primary)
        original = project(ws, {run_id: preview for run_id, preview in previews.items() if run_id != 'later'},
                           review_run_id='early')
        target = dict(run_id='early', version_id='v2', manual_items=original['manual_items'])
        resubmitting = project(ws, previews, review_run_id='early')
        pending, = resubmitting['changed_items']
        self.assertEqual(pending['verdict'], 'changed')
        self.assertEqual(pending['runs'][2]['basis'][0]['quote'], '合成正文依据')
        self.assertEqual(original['changed_items'], [])
        target['changed_items_digest'] = compare.digest(resubmitting['changed_items'])
        submitted = project(dict(ws, review_target=target), previews)
        self.assertEqual(submitted['changed_items'], resubmitting['changed_items'])
        for stage, result in (('original', original), ('resubmitting', resubmitting), ('submitted', submitted)):
            row, = result['rows']
            self.assertEqual(row['verdict'], 'regression', stage)
            pending, = result['manual_items']
            self.assertEqual(pending['key'], row['key'])
            self.assertTrue(row['citation_downgrade'])
            self.assertEqual(result['run_count'], 2)
            self.assertEqual([run['basis'][0]['quote'] for run in row['runs']], ['合成页标题'] * 2)
        self.assertEqual(loop.effective_target(target, submitted, ['early', 'later']), target)

    def test_entire_revision_respects_adapter_coverage_and_explicit_incomplete(self):
        variants = [
            ({'state': 'complete', 'coverage_known': False}, 1),
            ({'state': 'complete', 'coverage_known': True}, 2),
            ({'state': 'incomplete', 'coverage_known': True}, 1),
        ]
        attempt = dict(run_id='first', version_id='v1', purpose='initial', sequence=1, material={})
        ws = dict(attempts={'first': attempt}, current=attempt)
        for completion, expected_pairs in variants:
            with self.subTest(completion=completion, expected_pairs=expected_pairs):
                preview = dict(status='success', result_completion=completion, output_object=dict(
                    items=[dict(object_id='obj', check_id='check')], completion=dict(expected_pairs=expected_pairs)))
                self.assertFalse(loop.complete(checking, preview))
                state = loop.project(None, ws, checking, {'first': preview}, {}, {}, user_id='author', review_ready=True)
                self.assertFalse(state['complete'])
                self.assertFalse(state['can_review'])
        permissive = SimpleNamespace(assess_run=lambda preview: True)
        self.assertFalse(loop.complete(permissive, {'result_completion': {'state': 'incomplete'}}))

    def test_unique_editable_paragraph_or_step_is_only_related_to_result(self):
        text = '检查每一项的具体结果。'
        for adapter_key, scope, unit_id, expected in [
            ('record-writing', 'section', 'material:0', 'related'),
            ('fixed-workflow', 'step', 'part:step_1:deliverable', 'related'),
            ('document-file', 'full', 'row:1', 'related'),
            ('record-checking', 'check', 'obj:check', 'exact'),
            ('table-checking', 'grouping', 'obj:check', 'related'),
        ]:
            with self.subTest(adapter_key=adapter_key):
                adapter = SimpleNamespace(KEY=adapter_key,
                    self_edit_scopes=lambda *args: {scope: edit_scope(scope, [(0, len(text))])},
                    self_edit_instructions=lambda *args: {scope: ('标题', text)})
                self.assertEqual(facts.requirements(None, adapter, 'v1', {}, text, unit_id)[0]['status'], expected)

    def test_workflow_retry_scope_uses_only_execution_marks(self):
        marks = [dict(mark_id='selected', unit_id='part:step_1:deliverable'),
                 dict(mark_id='saved', unit_id=None), dict(mark_id='material', unit_id='part:step_2:deliverable')]
        feedback = dict(marks=marks, changes=[], review_choices={
            'selected': {'route': 'execution'}, 'saved': {'route': 'saved'}, 'material': {'route': 'materials'}})
        form = SimpleNamespace(authoring_entry=SimpleNamespace(original_text='B1 执行检查'),
                               model_copy=lambda **kw: form)
        with patch.object(workflow, 'fetch_one'), patch.object(workflow.bindings, 'declaration', return_value={
                'kind': workflow.materials.CHAIN, 'requirements': {}}), patch.object(
                workflow, '_source', return_value={}):
            _, _, source = workflow.prepare_revision(None, {}, {'version_id': 'v1'}, form,
                'B1 执行检查', [], feedback, user_id='author', is_admin=False)
            self.assertTrue(workflow.retry_marked_feedback(feedback))
            self.assertEqual(source, {'retry_marked_units': ['part:step_1:deliverable']})
            feedback['review_choices']['selected']['route'] = 'saved'
            self.assertFalse(workflow.retry_marked_feedback(feedback))
            self.assertEqual(workflow.prepare_revision(None, {}, {'version_id': 'v1'}, form,
                'B1 执行检查', [], feedback, user_id='author', is_admin=False), (None, None, None))
