from copy import deepcopy
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
from app.services import authoring_light as light, authoring_workspace_checking as checking
from app.services import authoring_workspace_actions as actions, authoring_workspace_service as workspace
from app.services.authoring_form_describe_service import draft_form_from_text
from app.services.authoring_form_service import AuthoringFormError
from app.services.skill_result_view_service import workspace_packet_view
from backend.tests.unit.test_authoring_runtime_bridge import FIX, confirmation


class CalculationClosureTests(unittest.TestCase):
    def setUp(self):
        from app.services import authoring_workspace_calculation as calc
        self.calc = calc
        self.quotes = dict(scope='合成品种', time='按确认日期计算', group='连续合并')
        self.checkpoint = dict(body_text='\n'.join(self.quotes.values()),
            declarations=dict(calculation_quotes=self.quotes))
        self.answers = FIX['answers']('medication')
        self.choices = dict(source_id='orders', sample_version_id=str(uuid4()),
            include=[dict(name='合成品种', group='示例', form='A')],
            unmatched='exclude', start='next_day', temporary='execution', immediate_frequency=['F'],
            include_end=True, use_discharge=False, gap_days=0, same_day='count_each')

    def test_temporary_execution_day_with_other_exception_or_blank_frequency(self):
        from app.services.fixed_calculation import execute
        from tests.unit.test_fixed_calculation import row

        with patch.object(checking.bridge, 'core_answers', return_value=self.answers):
            plan = self.calc.compile_choices(self.checkpoint, self.calc.Choices(**self.choices), 'drug_name')
        for frequency in ('G', 'F', ''):
            with self.subTest(frequency=frequency):
                def order(name, kind, freq):
                    raw = dict(name='合成品种', order_kind=kind, frequency=freq, start='2026-01-01',
                               end='2026-01-02', execution='2026-01-03')
                    return row(name, **{key: value for key, value in raw.items() if value})
                outputs, _, _ = execute(plan, dict(orders=dict(version='sample', scope='calculation-orders',
                    complete=True, rows=[order('temporary', 'TEMPORARY_ORDER', frequency),
                                         order('long', 'LONGTERM_ORDER', 'F')])))
                by_member = {part['row_id']: part for part in outputs['segments-days']}
                self.assertEqual(by_member['temporary']['dates'], ['2026-01-03'])
                self.assertEqual(by_member['long']['dates'], ['2026-01-01', '2026-01-02'])

    def test_frequency_entry_reports_duplicate_and_invalid_line_numbers(self):
        for text, lines in [('QD=1\n\nQD=2', ('1', '3')), ('QD=1\nBID 2', ('2',)), ('QD=-1', ('1',))]:
            with self.subTest(text=text):
                with self.assertRaises(AuthoringFormError) as caught:
                    checking._parse(self.calc.DailyDose, dict(aspect='aspect:0', unit='mg', frequencies=text))
                self.assertEqual(caught.exception.detail['code'], 'workspace_calculation_frequency_invalid')
                for line in lines:
                    self.assertIn(f'第 {line} 行', caught.exception.detail['message'])
        self.assertEqual(self.calc.DailyDose(aspect='aspect:0', unit='mg', frequencies='QD=1\nBID＝2').frequencies,
                         {'QD':'1', 'BID':'2'})

    def test_comparison_binding_parse_and_receipt_each_change_preview_hash(self):
        def material(encounter, source, receipt):
            return dict(binding=dict(material_id=encounter, source_revision=source),
                        identity={'parse_run_id': source},
                        fixed=dict(objects={}, source_rows=[], receipt=dict(source_identity={'parse_run_id': source},
                            receipt_hash=receipt, core_receipt={'steps': {'segments-rows': {'decisions': []}}})))

        main = material('main', 'parse-1', 'main-proof')
        comparison = {'material_id': 'other', 'material_revision': 'version-2'}
        ws = dict(root_id='draft', workspace_revision=2)
        context = SimpleNamespace(checkpoint={'reference_bindings': []}, caps={})
        variants = [('other', 'parse-2', 'proof-2'), ('different', 'parse-2', 'proof-2'),
                    ('other', 'parse-3', 'proof-2'), ('other', 'parse-2', 'proof-3')]
        hashes = []
        choices = self.calc.Choices(**self.choices)
        with patch.object(checking.bridge, 'core_answers', return_value=self.answers), \
                patch.object(checking.bridge, 'effective_checkpoint_hash', return_value='checkpoint'), \
                patch.object(self.calc, 'make_confirmation', return_value={}), \
                patch.object(checking, 'resolve_material', return_value=comparison):
            for variant in variants:
                with patch.object(self.calc, 'material_preview', side_effect=[main, material(*variant)]):
                    result, _, _ = checking._preview_calculation(None, {}, ws, {}, context, choices,
                        base=None, comparison_material=comparison, user_id='author', is_admin=False)
                    hashes.append(result['hash'])
        self.assertEqual(len(set(hashes)), len(variants))


class CheckingWorkspaceTests(unittest.TestCase):
    def test_identification_keeps_authors_explicit_scope_pending_confirmation(self):
        quote = '范围外记录也纳入判断'
        form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text=quote))
        output = dict(processing='encounter', multi_step=False, name='逐项检查', sections={},
            task_intent=dict(kind='checking', source_quotes=[quote]),
            check_suggestions=[dict(answer=dict(key='C6', mode='include'), quote=quote, evidence={'mode': quote})])
        with patch('app.services.general_authoring_session_service._assert_route_stable'), \
                patch('app.services.authoring_form_describe_service.LLMClient') as client:
            from app.schemas.authoring_form import WorkspaceDescribeOutput
            client.return_value.call_structured_exact.return_value = (WorkspaceDescribeOutput.model_validate(output).model_dump(), {})
            suggestion = draft_form_from_text(object(), text=quote, user_id='author', workspace=True)
        self.assertEqual(suggestion['check_draft']['answers'][5]['mode'], 'include')
        saved, state = checking.identify(form, suggestion)
        state.update(current=None, root_id=str(uuid4()))
        draft = state['adapter_draft']
        answers = FIX['answers']('laboratory')
        answers['C8'].update(mode='independent', rule='')
        answers.update({a['key']: a for a in draft['answers'] if a['key'] in ('C5', 'C6')})
        self.assertEqual(answers['C6']['mode'], 'include')
        self.assertEqual(draft['quotes']['C6'], quote)
        self.assertNotIn('C6', draft['confirmed'])
        row = dict(form_json=saved.model_dump())
        payload = dict(answers=list(answers.values()), confirmed=[k for k in light.ORDER if k != 'C6'],
                       quotes=draft['quotes'], independent=True, display_accepted=True)
        action = dict(base=None, request_id='save', user_id='author', is_admin=False)
        checking.perform_action(object(), row, state, 'save_requirements', payload, **action)
        self.assertNotIn('checkpoint', draft)
        payload['confirmed'].append('C6')
        checking.perform_action(object(), row, state, 'save_requirements', payload, **action)
        core = {r['key']: r for r in draft['checkpoint']['core_rules']}
        self.assertEqual((core['C6']['confirmed_by'], core['C6']['source_quote']), ('author', quote))
        self.assertEqual(core['C5']['confirmed_by'], 'system')

    def test_reference_only_daily_rows_do_not_require_preparation(self):
        quote = '每天展开的记录只作参考，不单独作答，也不能据此认定已给药。'
        original = '每条原始记录独立出结果。' + quote
        guessed = dict(kind='daily_timeline', quote=quote)
        form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text=original))
        output = dict(processing='encounter', multi_step=False, name='逐项检查',
                      sections={}, check_suggestions=[], preparations=[guessed],
                      task_intent=dict(kind='checking', source_quotes=['每条原始记录独立出结果。']))
        with patch('app.services.general_authoring_session_service._assert_route_stable'), \
                patch('app.services.authoring_form_describe_service.LLMClient') as client:
            client.return_value.call_structured_exact.return_value = (output, {})
            suggestion = draft_form_from_text(object(), text=original, user_id='author', workspace=True)
        saved, state = checking.identify(form, suggestion)
        self.assertEqual(state['adapter_draft']['preparations'], [])
        state['adapter_draft']['preparations'] = [guessed]  # Draft saved by the previous implementation.
        view = checking.project_workspace(object(), {'form_json': saved.model_dump()},
                                          state, user_id='author', is_admin=False)
        self.assertIsNone(view['unsupported'])
        self.assertEqual(len(view['groups']), 4)

    def test_walkthrough_description_drafts_all_aspects_and_leaves_sourced_proposals_pending(self):
        # Walkthrough 11-30 (B4/C1): one aspect kept of three, output wording filed
        # under "records used" and "time", 26 confirmations before the first save.
        original = ('检查一份住院病历里每一种药的用法是否符合药品说明书：逐个药看给药途径、单次剂量、给药频次'
                    '是否在说明书范围内。只列出有问题和需要人工确认的药，写清问题、依据的病历原文和说明书原文、建议；没问题的药只报个数。')
        listed = '逐个药看给药途径、单次剂量、给药频次是否在说明书范围内'
        labels = ['给药途径是否在说明书范围内', '单次剂量是否在说明书范围内', '给药频次是否在说明书范围内']
        output_words = '写清问题、依据的病历原文和说明书原文、建议'
        output = dict(processing='encounter', multi_step=False, name='检查住院病历药品用法', sections={},
            task_intent=dict(kind='checking', source_quotes=[listed]), check_suggestions=[
                dict(answer=dict(key='C1', aspects=[dict(id=f'a{i}', label=v) for i, v in enumerate(labels)]),
                     quote=listed, evidence={f'aspects.{i}.label': v for i, v in enumerate(labels)}),
                dict(answer=dict(key='C2', range='每一种药'), quote='检查一份住院病历里每一种药的用法'),
                dict(answer=dict(key='C4', facts=output_words), quote=output_words),
                dict(answer=dict(key='C7', mode='no', enough=output_words, evidence='依据的病历原文和说明书原文'),
                     quote=output_words, evidence={'mode': output_words}),
            ])
        form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text=original))
        with patch('app.services.general_authoring_session_service._assert_route_stable'), \
                patch('app.services.authoring_form_describe_service.LLMClient') as client:
            from app.schemas.authoring_form import WorkspaceDescribeOutput
            client.return_value.call_structured_exact.return_value = (
                WorkspaceDescribeOutput.model_validate(output).model_dump(), {})
            suggestion = draft_form_from_text(object(), text=original, user_id='author', workspace=True)
        saved, state = checking.identify(form, suggestion)
        ws = dict(current=None, root_id=str(uuid4()), **state)
        draft = ws['adapter_draft']
        answers = {a['key']: a for a in draft['answers']}
        self.assertEqual([a['label'] for a in answers['C1']['aspects']], labels)
        defaults = light.record_defaults(dict(core_answers=answers))
        explicit = {'C4', 'C7'}
        defaulted = {*checking.PLATFORM_DEFAULT_KEYS, 'C10'} - explicit
        for key in defaulted:
            self.assertEqual(answers[key], defaults[key], key)
        self.assertTrue(all(draft['quotes'][key] == output_words for key in explicit))
        self.assertEqual((draft['independent'], draft['display_accepted']), (True, True))
        self.assertEqual(set(draft['confirmed']), defaulted)
        self.assertEqual(set(draft['quotes']), {'C1', 'C2'} | explicit)

        view = checking.project_workspace(object(), {'form_json': saved.model_dump()}, ws, user_id='author', is_admin=False)
        shown = {q['answer']['key']: q for g in view['groups'] for q in g['questions']}
        payload = dict(answers=[q['answer'] for q in shown.values()], quotes=draft['quotes'],
                       confirmed=[k for k, q in shown.items() if q['confirmed']],
                       independent=view['independent'], display_accepted=view['display_accepted'])
        args = dict(base=None, request_id='save', user_id='author', is_admin=False)
        row = dict(form_json=saved.model_dump())
        checking.perform_action(object(), row, ws, 'save_requirements', payload, **args)
        pending = {k: v for k, v in ws['adapter_draft']['errors'].items() if v}
        self.assertEqual(set(pending), {'C1', 'C2', 'C3'} | explicit)

        # The author rejects the two misfiled suggestions and writes each standard.
        payload['answers'] = [defaults[a['key']] if a['key'] in explicit else dict(a) for a in payload['answers']]
        payload['quotes'] = {key: value for key, value in draft['quotes'].items() if key not in explicit}
        mine = {a['key']: a for a in payload['answers']}
        mine['C1']['aspects'] = [*mine['C1']['aspects'], dict(id='new-aspect', label='给药疗程是否在说明书范围内')]
        mine['C3']['standards'] = [dict(aspect_id=a['id'], mode='own', method='按该药说明书【用法用量】判断')
                                   for a in mine['C1']['aspects']]
        payload['confirmed'] = [*payload['confirmed'], 'C1', 'C2', 'C3', 'C4', 'C7']
        checking.perform_action(object(), row, ws, 'save_requirements', payload, **args)
        self.assertFalse(any(ws['adapter_draft']['errors'].values()), ws['adapter_draft']['errors'])
        checkpoint = ws['adapter_draft']['checkpoint']
        core = checking.bridge.core_answers(checkpoint)
        self.assertEqual(core['C9']['aspect_ids'], [a['id'] for a in core['C1']['aspects']])
        proposed = checking.bridge.propose(checkpoint, FIX['capabilities']())['confirmation']
        self.assertEqual(proposed['label_categories'], light.GENERAL_RESULT_CATEGORIES)
        self.assertEqual(proposed['columns'], [])  # standards read the label, not course notes

    def test_calculation_and_grouping_are_checked_only_by_the_checking_adapter(self):
        original = '  先算出逐日时间线。\r\n对每条用药（按品种×剂型×暴露时段聚合）给出判定。  '
        form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text=original))
        output = dict(processing='encounter', multi_step=False, name='逐项检查',
                      sections={}, check_suggestions=[],
                      task_intent=dict(kind='checking', source_quotes=['先算出逐日时间线。']))
        with patch('app.services.general_authoring_session_service._assert_route_stable'), \
                patch('app.services.authoring_form_describe_service.LLMClient') as client:
            client.return_value.call_structured_exact.return_value = (output, {})
            suggestion = draft_form_from_text(object(), text=original, user_id='author', workspace=True)
        self.assertNotIn('preparations', suggestion)
        saved, state = checking.identify(form, suggestion)
        self.assertEqual(saved.authoring_entry.original_text, original)
        self.assertEqual(checking.preparation_notice(state['adapter_draft']['preparations']), checking.PREPARATION_MESSAGE)
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_preparation_unsupported'):
            checking.prepare_initial(object(), state, saved, None, user_id='author', is_admin=False)
        writing = {**suggestion, 'task_intent': {'kind': 'writing'}}
        self.assertIsNone(checking.identify(form, writing))

    def test_explicit_grouping_conflicts_but_negated_preparation_can_compile(self):
        grouped = '先把同次就诊的检验结果按项目归并，每个项目只给一个结论。'
        read_only = '逐条核对已有检验记录，不要求先计算逐日时间线。'
        caps = FIX['capabilities']()
        for original in (grouped, read_only):
            with self.subTest(original=original):
                form = AuthoringFormInput(name='核对检验记录', processing='encounter',
                    authoring_entry=AuthoringEntry(original_text=original, route='encounter'))
                answers = deepcopy(FIX['answers']('laboratory'))
                if original == grouped:
                    answers['C8'].update(mode='combined', rule=grouped)
                payload = dict(answers=list(answers.values()), confirmed=list(light.ORDER),
                               independent=True, display_accepted=True)
                row = dict(form_json=form.model_dump())
                draft = {}
                checking._save_requirements(None, row, draft, payload, user_id='author', is_admin=False)
                if original == grouped:
                    self.assertNotIn('checkpoint', draft)
                    self.assertIn('冲突', draft['errors']['C8'][0]['message'])
                    view = checking.project_workspace(None, row, dict(adapter_draft=draft), user_id='author', is_admin=False)
                    self.assertFalse(next(q for group in view['groups'] for q in group['questions']
                                          if q['answer']['key'] == 'C8')['confirmed'])
                else:
                    checkpoint = draft['checkpoint']
                    choice = confirmation(checkpoint, 'laboratory')
                    spec = checking.bridge.compile_bridge(checkpoint, choice, caps, name=form.name)['candidate']['skill_spec']
                    self.assertEqual(spec['output_schema']['result_contract']['object_collection'], 'record_source_rows')
                    self.assertFalse(spec['material_plan']['fact_preparation']['calculations'])
                    self.assertFalse(draft['preparations'])
                    # A previously saved contradictory checkpoint must also fail at the compiler boundary.
                    next(rule for rule in checkpoint['core_rules'] if rule['key'] == 'C8')['effective_answer'].update(
                        mode='combined', rule=grouped)
                    with self.assertRaisesRegex(AuthoringFormError, 'workspace_requirements_unconfirmed'):
                        checking.bridge.compile_bridge(checkpoint, choice, caps, name=form.name)

    def test_unbound_selection_and_output_sample_remain_after_requirements_save(self):
        reference, example = str(uuid4()), str(uuid4())
        form = AuthoringFormInput(name='逐项核对', basis_file_ids=[reference],
            assets=[dict(file_id=example, role='output_sample')],
            authoring_entry=AuthoringEntry(original_text='逐条核对已有检验记录。'))
        saved = workspace.unbound_form(form)
        self.assertEqual((saved.basis_file_ids, saved.assets), (form.basis_file_ids, form.assets))
        suggestion = dict(processing='encounter', multi_step=False, name=form.name, task_intent=dict(kind='checking'))
        row = dict(form_json=saved.model_dump())
        with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=suggestion):
            ws = {'current': None}
            identified, _ = actions._identify(None, row, ws, user_id='author', is_admin=False)
        self.assertEqual((identified.basis_file_ids, identified.assets), (form.basis_file_ids, form.assets))
        row = dict(form_json=identified.model_dump())
        args = dict(base=None, request_id='save', user_id='author', is_admin=False)
        with patch.object(light, 'method_sources', return_value={}):
            pending, _ = checking.perform_action(None, row, ws, 'save_requirements', dict(answers=[], file_ids=[reference]), **args)
            self.assertEqual(pending.assets, form.assets)
            self.assertNotIn('结果示例', str(ws['adapter_draft']['errors']))
            confirmed, _ = checking.perform_action(None, row, ws, 'save_requirements',
                dict(answers=[], file_ids=[reference], discard_output_samples=True), **args)
        self.assertEqual(confirmed.assets, form.assets)
        self.assertEqual(confirmed.basis_file_ids, [reference])

    def test_confirmation_does_not_fill_unanswered_modes_or_result_terms(self):
        original = '逐条核对合成记录。'
        form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text=original))
        draft = {}
        answers = deepcopy(light.DEFAULTS)
        answers['C1']['aspects'] = [dict(id='aspect', label='合成记录')]
        answers['C2'].update(range='合成记录', unit='逐条')
        answers['C3']['standards'] = [dict(aspect_id='aspect', mode='own', method='核对原始记录')]
        payload = dict(answers=list(answers.values()), confirmed=['C1', 'C2', 'C3'], independent=True,
                       display_accepted=True)
        checking._save_requirements(object(), dict(form_json=form.model_dump()), draft, payload,
                                    user_id='author', is_admin=False)
        self.assertNotIn('checkpoint', draft)
        self.assertTrue(all(draft['errors'][key] for key in ('C4', 'C5', 'C6', 'C7', 'C8', 'C9', 'C10')))
        self.assertEqual([answer['mode'] for answer in draft['answers'] if answer['key'] in ('C5', 'C6', 'C7', 'C8')],
                         ['', '', '', ''])

    def test_confirmed_requirements_compile_including_previously_saved_checkpoint(self):
        for domain in ('medication', 'laboratory', 'billing'):
            with self.subTest(domain=domain):
                form = AuthoringFormInput(name=domain, processing='encounter',
                    authoring_entry=AuthoringEntry(original_text='逐条核对合成记录。', route='encounter'))
                draft = {}
                answers = FIX['answers'](domain)
                answers['C8'].update(mode='independent', rule='')
                payload = dict(answers=list(answers.values()), confirmed=list(light.ORDER),
                               independent=True, display_accepted=True)
                checking._save_requirements(object(), dict(form_json=form.model_dump()), draft, payload,
                                            user_id='author', is_admin=False)
                checkpoint = draft['checkpoint']
                caps = FIX['capabilities']()
                choice = confirmation(checkpoint, domain)
                compiled = checking.bridge.compile_bridge(checkpoint, choice, caps, name=domain)
                checks = compiled['candidate']['skill_spec']['judgement_policy']['checks']
                self.assertTrue(checks)
                for policy in checks.values():
                    self.assertEqual(policy['general_policy_topic_refs'], [*light.TOPICS, 'remaining_details'])

                saved = deepcopy(draft)
                partial = dict(version=light.GENERAL_VERSION, notice=light.GENERAL_NOTICE)
                saved['checkpoint']['general_policy_binding'] = partial
                with patch.object(checking.bridge, 'load_capabilities', return_value=caps):
                    old_view = checking.BridgeDraft(object(), {}, saved, user_id='author', is_admin=False)
                    new_view = checking.BridgeDraft(object(), {}, draft, user_id='author', is_admin=False)
                self.assertEqual(old_view.checkpoint, checkpoint)
                self.assertEqual(saved['checkpoint']['general_policy_binding'], partial)
                self.assertIs(new_view.checkpoint, checkpoint)

    def test_revision_edit_is_located_only_inside_one_independent_requirements_own_quote(self):
        old, new = '第三条未标记时注明原文缺少状态。', '原文没写状态时写未标记。'
        scope, rule = '检查每条合成诊断。', '明确写已确认的判为已确认。'
        original = scope + rule + old + '另附说明。'
        answers = deepcopy(light.DEFAULTS)
        answers['C1']['aspects'] = [dict(id='a', label='确认状态')]
        answers['C2'].update(range=scope, unit='逐条')
        answers['C3']['standards'] = [dict(aspect_id='a', mode='own', method=rule + old)]
        quotes = dict(C2=scope, C3=rule + old)
        length = checking.utf16_length

        def edit(text, at, after=new):
            start = length(text[:at])
            return start, start + length(old), after, 'mark'

        def locate(text, span, fields=answers, held=quotes, columns=()):
            revised = text[:span[0]] + span[2] + text[span[0] + len(old):] if span[1] > span[0] else text
            return checking._locate_edit(text, revised, span, fields, held, list(columns))

        located_answers, located_quotes = deepcopy(answers), deepcopy(quotes)
        at = original.index(old)
        self.assertEqual(locate(original, edit(original, at), located_answers, located_quotes),
                         dict(key='C3', before=old, after=new))
        self.assertEqual(located_answers['C3']['standards'][0]['method'], rule + new)
        self.assertEqual(located_quotes, dict(C2=scope, C3=rule + new))

        duplicated = deepcopy(answers)
        duplicated['C7']['enough'] = old
        scope_fields = deepcopy(answers)
        scope_fields['C2']['note'] = old
        scope_fields['C3']['standards'][0]['method'] = rule
        twice = original + old  # Review P1-4: the same sentence twice; the edit hits the copy outside the quote.
        crossing = (length(original[:3]), length(original[:at + 2]), new, 'mark')
        for label, args in (
                ('held by two requirements', dict(text=original, span=edit(original, at), fields=duplicated)),
                ('crosses another quote', dict(text=original, span=crossing)),
                ('insertion', dict(text=original, span=(length(original[:at]),) * 2 + (new, 'mark'))),
                ('requirement without a quote', dict(text=original, span=edit(original, at), held=dict(C2=scope))),
                ('requirement read by trial choices', dict(text=original, span=edit(original, at), fields=scope_fields,
                                                           held=dict(C2=scope + rule + old))),
                ('course-note column bound to the standard', dict(text=original, span=edit(original, at),
                                                                  columns=[dict(purpose='整理相关记载。', aspect_ids=['a'])])),
                ('same sentence outside the quote', dict(text=twice, span=edit(twice, len(original))))):
            with self.subTest(label):
                fields = deepcopy(args.pop('fields', answers))
                held = deepcopy(args.pop('held', quotes))
                before = deepcopy((fields, held))
                self.assertIsNone(locate(fields=fields, held=held, **args))
                self.assertEqual((fields, held), before)

    def test_trial_choices_are_not_carried_when_their_inputs_changed(self):
        answers = FIX['answers']('medication')
        old = dict(core_rules=[dict(key=k, effective_answer=v) for k, v in answers.items()])
        method = answers['C3']['standards'][0]['method']
        for label, change, columns, expected in (
                ('judgement sentence only', lambda a: a['C3']['standards'][0].update(method='新的判断标准。'), [], False),
                ('result word', lambda a: a['C10']['labels'][0].update(word='需要紧急处理'), [], True),
                ('background', lambda a: a['C4'].update(facts='只用护理记录。'), [], True),
                ('column bound to the changed standard, purpose quoting only part of it',
                 lambda a: a['C3']['standards'][0].update(method=method + '新增一句。'),
                 [dict(purpose='只摘一句。', aspect_ids=[answers['C3']['standards'][0]['aspect_id']])], True),
                ('column bound to another standard',
                 lambda a: a['C3']['standards'][0].update(method='新的判断标准。'),
                 [dict(purpose=method, aspect_ids=[answers['C3']['standards'][1]['aspect_id']])], False)):
            with self.subTest(label):
                revised = deepcopy(answers)
                change(revised)
                new = dict(core_rules=[dict(key=k, effective_answer=v) for k, v in revised.items()])
                self.assertIs(checking._material_inputs_changed(old, new, columns), expected)

    def test_review_proof_message_names_the_pdf_record_and_how_to_fix_it(self):
        from app.services.authoring_review_loop import _proof_missing
        material = dict(adapter_key=checking.KEY, material_id='encounter', material_revision='version')
        for kind, expected in (('pdf', '院内系统导入的病历'), ('mda_medcase', '完整重跑一次')):
            with self.subTest(kind), patch('app.core.database.fetch_one', return_value=dict(source_kind=kind)):
                message = _proof_missing(object(), checking, material)
                self.assertIn(expected, message)
                self.assertNotIn('记录不完整', message)

    def test_adapters_compare_stable_keys_without_reading_rejected_answer(self):
        items = [
            dict(object_id='one', object_name='记录甲', check_id='aspect', check_label='方面甲', conclusion='需核对',
                 conclusion_code='manual_required', adoption_status='rejected',
                 reason='UNSENT', raw_answer=dict(reason='UNSENT'), rejected_citations=[dict(code='citation_not_sent')],
                 basis=[]),
            dict(object_id='two', object_name='记录乙', check_id='aspect', check_label='方面甲', conclusion='已核对',
                 conclusion_code='no_concern', reason='只计数', basis=[dict(quote='核准原句')]),
        ]
        report = dict(schema_version='check_items/v1', items=items, completion=dict(expected_pairs=2))
        preview = dict(workspace_result=workspace_packet_view(dict(output_object=report)))
        units = checking.project_preview('one', preview)
        self.assertEqual(len(units), 2)
        self.assertNotIn('UNSENT', str(units))
        self.assertNotIn('只计数', str(units))
        self.assertEqual(len(units[1]['source_ids']), 1)
        self.assertEqual(checking.compare_results(units, checking.project_preview('two', preview)),
                         [dict(key='items', rows=[])])

    def test_calculation_revision_pairs_shared_members_on_shared_dates(self):
        def unit(key, members, dates, *, material='same'):
            return dict(unit_id=key, source_ids=[], reader_parts=dict(calculation={
                'material': material, 'members': members, 'dates': dates, 'check_id': 'check',
                'outputs': [{'step_id': 'segments'}],
            }))

        old = [unit('before', ['a', 'b'], ['2026-01-01', '2026-01-02']),
               unit('unknown', ['c'], None)]
        revised = [unit('left', ['a'], ['2026-01-01']), unit('right', ['b'], ['2026-01-02']),
                   unit('separate', ['a'], ['2026-01-07']), unit('localized', ['c'], ['2026-01-09'])]
        rows = checking.compare_results(old, revised)[0]['rows']
        self.assertIn(dict(before=['before'], after=['left', 'right'], changed=True, dates_unknown=False), rows)
        self.assertIn(dict(before=[], after=['separate'], changed=True, dates_unknown=False), rows)
        self.assertIn(dict(before=['unknown'], after=['localized'], changed=True, dates_unknown=True), rows)
        other = [unit('left', ['a'], ['2026-01-01'], material='different')]
        self.assertEqual(checking.compare_results(old, other)[0]['rows'][0]['relation'], 'different_material')

    def test_workspace_reader_keeps_adopted_labels_and_preparation_notices(self):
        fields = dict(normalized_label='issue', adoption_status='adopted', execution_status='completed',
                      basis_mode='model_general', policy_applied=True, policy_notice='通用标准',
                      preparation_warnings=[dict(notice='整理提醒')])
        background = dict(referenced_count=1, unread_count=0, not_used_count=0,
                          candidates=[dict(row_id='row', referenced=True, name='合成记录', source='合成来源',
                                           time=[], reason='相关', raw='technical')], raw='technical')
        preparation = dict(narrative=dict(counts=dict(rejected=1), raw='technical'),
                           background_delivery=background)
        report = dict(schema_version='check_items/v1', items=[dict(**fields, raw_answer={'reason': 'raw'})],
                      preparation_coverage=preparation)
        view = workspace_packet_view(dict(output_object=report))
        self.assertEqual(view['items'], [dict(**fields, basis=[])])
        self.assertEqual(view['preparation_coverage']['narrative'], dict(counts=dict(rejected=1)))
        self.assertEqual(view['preparation_coverage']['background_delivery']['referenced_count'], 1)
        self.assertNotIn('technical', str(view))

    def test_unbound_and_write_switch_fail_closed_before_processing_actions(self):
        self.assertTrue(actions._action_available({'adapter_key': None}, None, 'identify'))
        self.assertFalse(actions._action_available({'adapter_key': None}, None, 'save_requirements'))
        self.assertFalse(actions._action_available({'adapter_key': 'unknown'}, None, 'identify'))
        with patch.object(workspace, 'get_settings') as settings, patch.object(workspace, '_owned') as owned:
            settings.return_value.feature_authoring_workspace_writes = False
            with self.assertRaisesRegex(AuthoringFormError, 'workspace_writes_disabled'):
                actions.execute_action(object(), root_id='root', action='identify', request_id='request',
                    expected_workspace_revision=0, base=None, payload={}, user_id='author', is_admin=False)
            owned.assert_not_called()


class CheckingRevisionRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_restart_after_version_commit_resumes_the_same_checking_reservation(self):
        base = dict(run_id='base-run', version_id='v1')
        previous = dict(**base, purpose='initial', skill_id='skill', material={'source_revision': 'record'}, source_draft_id='prior')
        stored = dict(current=base, skill_id='skill', active_attempt_key='first', attempts={'first': previous},
                      workspace_revision=4, materials={}, shape=None)
        actor = SimpleNamespace(user_id='author', is_admin=False)
        source = dict(form_draft_id='private', assist_json={'workspace_source': {'root_id': 'root', 'request_key': 'revision-key'}})
        form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text='核对合成记录。'))
        version = dict(skill_version_id='v2', skill_id='skill')
        conn = MagicMock()
        args = dict(request_key='revision-key', expected_workspace_revision=4, purpose='revision',
                    base_run_id='base-run', base_version_id='v1')
        runner = AsyncMock(side_effect=[RuntimeError('dispatch interrupted'), 'stream'])

        def save(_, row, ws):
            stored.update(deepcopy(ws))

        def query(_, sql, __):
            return version if 'FROM skill_versions' in sql else None

        with patch.object(workspace, 'require_workspace_writes'), \
                patch.object(workspace, '_owned', side_effect=lambda *a, **k: ({}, deepcopy(stored), checking)), \
                patch.object(workspace, '_write', side_effect=save), \
                patch.object(workspace, 'fetch_one', side_effect=query), \
                patch.object(workspace, '_revision_source', return_value=(form, {}, [], None)) as revised, \
                patch.object(workspace.forms, 'create_form', return_value=source) as create, \
                patch.object(workspace.forms, '_owned', return_value=source), \
                patch.object(workspace.reference_scope, 'baseline', return_value={}), \
                patch.object(workspace.reference_scope, 'readiness_identity', return_value={}), \
                patch.object(workspace, '_exact_source', return_value=(form, {})), \
                patch.object(workspace, '_current_revision_feedback', return_value={}), \
                patch.object(workspace, '_preview', return_value=None), \
                patch.object(workspace, 'preview_call', return_value=('skill', 'v2', {})), \
                patch.object(checking, 'source_context_hash', return_value='source-context'), \
                patch.object(checking, 'resolve_material', return_value=previous['material']), \
                patch.object(checking, 'validate_trial_basis'), \
                patch.object(checking, 'prepare_version', return_value={'skill_id': 'skill', 'version_id': 'v2'}) as generate, \
                patch('app.api.v1.skill_test.start_saved_version_preview', runner):
            with self.assertRaisesRegex(RuntimeError, 'dispatch interrupted'):
                await workspace.start_attempt(conn, root_id='root', actor=actor, **args)
            reserved = deepcopy(stored['attempts']['revision-key'])
            self.assertEqual((reserved['source_draft_id'], reserved['version_id']), ('private', 'v2'))
            self.assertEqual(await workspace.start_attempt(conn, root_id='root', actor=actor, **args),
                             ('stream', reserved['run_id']))
            alternate = workspace.reserve_attempt(conn, root_id='root', user_id='author', is_admin=False,
                **{**args, 'request_key': 'new-key', 'expected_workspace_revision': 5})
            self.assertEqual(alternate, dict(reserved, request_key='revision-key'))
        create.assert_called_once()
        generate.assert_called_once()
        revised.assert_called_once()
        self.assertEqual(list(stored['attempts']), ['first', 'revision-key'])
        self.assertEqual([call.kwargs['reserved_run_id'] for call in runner.await_args_list], [reserved['run_id']] * 2)

    async def test_unchanged_confirmed_revision_keeps_run_without_creating_source(self):
        form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text='核对合成记录。'))
        base = dict(version_id='v1', run_id='base-run')
        shape = dict(checkpoint_hash='same-checkpoint', confirmation_hash='same-selection')
        prior = dict(**base, purpose='initial', skill_id='skill', material={}, shape=shape)
        draft = dict(base=base, feedback_digest=checking.digest({}), form=form.model_dump())
        ws = dict(current=base, skill_id='skill', shape=shape, attempts={'first': prior}, active_attempt_key='first',
                  adapter_draft=draft, workspace_revision=7, materials={})
        with patch.object(workspace, '_owned', return_value=({}, ws, checking)), \
                patch.object(workspace, 'fetch_one'), \
                patch.object(workspace, 'revision_inputs', return_value=(form, form.authoring_entry.original_text, [], [], [], {})), \
                patch.object(checking, '_freeze', return_value=(form, shape, {})), \
                patch.object(workspace.forms, 'create_form') as create:
            result = workspace.reserve_attempt(MagicMock(), root_id='root', user_id='author', is_admin=False,
                request_key='unchanged', expected_workspace_revision=7, purpose='revision', base_version_id='v1',
                base_run_id='base-run')
        self.assertEqual(result, dict(no_change=True, run_id='base-run'))
        create.assert_not_called()
