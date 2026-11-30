"""One authoring call, source-bound suggestions; never confirmations or writes."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import MagicMock, patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user, get_db
from app.api.v1.general_authoring import router
from app.schemas.auth import CurrentUser
from app.schemas.authoring_questions import QuestionnaireState

from app.services import authoring_light as light
from app.services import authoring_questions as questions
from app.services import general_authoring_session_service as sessions
from app.services.authoring_form_service import AuthoringFormError

RAW = '检查住院病历里所有抗菌药物医嘱，核对每一条的用药疗程是否超过7天，超过的列出来并写明原因和病历出处。'
PARALLEL_RAW = '检查住院病历中所有糖皮质激素医嘱，核对每一条是否写明了用药目的，以及疗程超过14天时病程里有没有说明理由，有问题的列出来并写明病历出处。'


def output():
    return dict(name='检查住院病历里所有抗菌药物医嘱', suggestions=[
        dict(answer=dict(key='C1', aspects=[dict(id='a1', label='用药疗程')]), quote='用药疗程'),
        dict(answer=dict(key='C2', range='住院病历里所有抗菌药物医嘱', unit='每一条'), quote='核对每一条'),
        dict(answer=dict(key='C3', standards=[dict(aspect_id='a1', mode='own', method='用药疗程是否超过7天')]), quote='用药疗程是否超过7天', evidence={'standards.0.mode':'用药疗程是否超过7天'}),
        dict(answer=dict(key='C7', mode='yes'), quote='用药疗程是否超过7天', evidence={'mode':'用药疗程是否超过7天'}),
    ])


class LightDraftTests(unittest.TestCase):
    def draft(self, reply=None, raw=RAW, *, replies=None, **options):
        client = MagicMock()
        responses = iter(replies) if replies is not None else None

        def respond(**kwargs):
            response = next(responses) if responses is not None else reply
            if isinstance(response, Exception):
                raise response
            return kwargs['output_model'].model_validate(deepcopy(output() if response is None else response)).model_dump(), {}

        client.call_structured_exact.side_effect = respond
        with patch.object(sessions, '_assert_route_stable', return_value='exact-authoring-route'):
            result = light.draft_from_text(None, text=raw, user_id='synthetic-author', llm_client=client, **options)
        return result, client

    def test_parallel_label_cannot_drop_negation_or_modality(self):
        for original, unsafe in (
            ('甲、乙不允许合并', '甲允许合并'),
            ('甲、乙只能分别列出', '甲分别列出'),
            ('甲、乙均不得提前结束', '甲提前结束'),
            ('甲、乙无需填写', '甲填写'),
            ('甲、乙须单独登记', '甲单独登记'),
        ):
            with self.subTest(original=original):
                raw = '检查' + original
                reply = dict(suggestions=[dict(answer=dict(key='C1', aspects=[dict(id='a1', label=unsafe)]),
                    quote=raw, evidence={'aspects.0.label': original})])
                result, _ = self.draft(reply, raw=raw)
                self.assertEqual([a['label'] for a in result['answers'][0]['aspects']], [raw])

    def test_original_judgment_unit_is_only_shown_as_a_quote(self):
        for words in ('判断单位：每次手术。', '不要逐一检查每次手术。'):
            with self.subTest(words=words):
                reply = dict(suggestions=[dict(answer=dict(key='C2', unit='每次手术'), quote=words)])
                result, _ = self.draft(reply, raw=words, suggest_standard_sources=True)
                self.assertEqual(result['answers'][1]['unit'], '')
                self.assertEqual(result['sources']['C2'], words)

    def test_new_record_standard_sources_are_suggested_per_aspect_without_binding(self):
        fragments = ['每一条有没有写明用药目的', '剂量是否在说明书范围内', '疗程超过14天时病程里有没有说明理由']
        raw = '检查住院病历中的糖皮质激素医嘱，核对' + '，'.join(fragments) + '，有问题的列出来。'
        reply = dict(suggestions=[dict(answer=dict(key='C1', aspects=[
            dict(id=f'a{i}', label=v) for i, v in enumerate(fragments)]), quote=raw)])
        result, _ = self.draft(reply, raw=raw, suggest_standard_sources=True)
        standards = {s['aspect_id']: s for s in result['answers'][2]['standards']}
        self.assertNotIn('suggested-aspect-1', standards)
        self.assertEqual(standards['suggested-aspect-2']['mode'], 'reference')
        self.assertEqual(standards['suggested-aspect-2']['file_ids'], [])
        self.assertEqual(standards['suggested-aspect-3']['mode'], 'input')
        self.assertEqual(standards['suggested-aspect-3']['method'], fragments[2])
        self.assertEqual(len(result['missing']['C3']), 2)
        self.assertIn(fragments[2], result['sources']['C3'])
        legacy, _ = self.draft(reply, raw=raw)
        self.assertEqual(legacy['answers'][2]['standards'], [])

    def test_record_prefill_keeps_object_intro_out_of_the_verbatim_aspect(self):
        cases = (
            ('住院病历里的抗菌药物医嘱', '每一条', '是否写明了用药目的', '使用超过7天时病程里有没有说明理由'),
            ('门诊收费明细', '每一项', '是否同时写明项目以及金额', '重复收费时有没有说明理由'),
            ('检验报告里的复查记录', '每一份', '是否有复查备注', '超过时限时有没有说明理由'),
        )
        for scope_text, unit, question, subsequent in cases:
            with self.subTest(scope=scope_text):
                first = f'检查{scope_text}，核对{unit}{question}'
                raw = f'{first}，{subsequent}，有问题的列出来。'
                reply = dict(suggestions=[
                    dict(answer=dict(key='C1', aspects=[dict(id='a1', label=first), dict(id='a2', label=subsequent)]), quote=raw),
                    dict(answer=dict(key='C2', range=unit, unit=unit, note=scope_text), quote=first),
                ])
                result, _ = self.draft(reply, raw=raw, suggest_standard_sources=True)
                answers = {answer['key']: answer for answer in result['answers']}
                self.assertEqual([aspect['label'] for aspect in answers['C1']['aspects']], [question, subsequent])
                self.assertEqual(result['sources']['C1'], raw)
                if '病历' in scope_text:
                    self.assertEqual([(s['mode'], s['method']) for s in answers['C3']['standards']],
                        [('input', question), ('input', subsequent)])
                    self.assertEqual(result['sources']['C3'], first + '\n' + subsequent)
                    saved = QuestionnaireState(schema_version='authoring_questions/v3', original_requirement=raw,
                        record_core_defaults=True).model_dump()
                    self.assertEqual(answers['C2']['unit'], '')
                    answers['C2'] = {**answers['C2'], 'unit': unit}  # The author fills this before confirming.
                    for key in ('C1', 'C2', 'C3'):
                        light.save_core(saved, answers[key])
                    projected = questions.projection('942db424-4f7f-41aa-8da7-ad3a45c040c3', saved, source_contexts={'_light_files': {}})
                    standard = next(row for row in projected['core_questions'] if row['key'] == 'C3')
                    self.assertEqual(standard['suggested_basis_source'], result['sources']['C3'])

    def test_shared_scope_does_not_supply_a_standard_for_a_threshold_or_override_a_leaflet(self):
        scope_text = '住院病历里的用药医嘱'
        for question, expected in (('是否超过7天', []), ('是否超过说明书上限', [('reference', '是否超过说明书上限')])):
            raw = f'检查{scope_text}，核对每一条{question}'
            reply = dict(suggestions=[
                dict(answer=dict(key='C1', aspects=[dict(id='a1', label=question)]), quote=raw),
                dict(answer=dict(key='C2', range=scope_text, unit='每一条'), quote=raw),
            ])
            with self.subTest(question=question):
                result, _ = self.draft(reply, raw=raw, suggest_standard_sources=True)
                self.assertEqual([(s['mode'], s['method']) for s in result['answers'][2]['standards']], expected)

    def test_exact_example_prefills_supported_parts_and_keeps_gaps_blank(self):
        result, client = self.draft()
        answers = {a['key']: a for a in result['answers']}
        self.assertEqual(answers['C1']['aspects'][0]['label'], '用药疗程')
        self.assertEqual(answers['C3']['standards'][0]['method'], '用药疗程是否超过7天')
        self.assertEqual(answers['C5'], light.DEFAULTS['C5'])
        self.assertEqual(answers['C9']['common']['mode'], '')
        self.assertTrue(result['missing']['C7'])
        self.assertEqual([item['field'] for item in result['missing']['C2']], ['unit'])
        self.assertEqual(set(answers), set(light.ORDER))
        self.assertNotIn('confirmations', result)
        client.call_structured_exact.assert_called_once()
        call = client.call_structured_exact.call_args.kwargs
        self.assertEqual(call['task_name'], sessions.GENERAL_AUTHORING_TASK)
        self.assertEqual(call['resolved'], 'exact-authoring-route')
        self.assertEqual(call['max_attempts'], 1)

    def test_invented_standard_is_removed_and_unmentioned_policy_stays_empty(self):
        reply = output()
        reply['suggestions'][2]['answer']['standards'][0]['method'] = '按医院规定不得超过14天'
        reply['suggestions'].append(dict(answer=dict(key='C5', mode='all'), quote='作者没有说过这句话'))
        result, _ = self.draft(reply)
        answers = {a['key']: a for a in result['answers']}
        self.assertEqual(answers['C3']['standards'][0]['method'], '')
        self.assertTrue(result['missing']['C3'])
        self.assertEqual(answers['C5']['mode'], '')

    def test_parallel_aspect_summaries_keep_their_own_source_and_basis_links(self):
        # The observed historical raw response is unavailable. Reproduce the
        # proven sanitizer loss with non-verbatim model summaries, not ideal labels.
        fragments = ['是否写明了用药目的', '疗程超过14天时病程里有没有说明理由']
        reply = dict(name='糖皮质激素医嘱检查', suggestions=[
            dict(answer=dict(key='C1', aspects=[
                dict(id='purpose', label='用药目的是否写明'),
                dict(id='duration', label='长疗程理由说明')]), quote=PARALLEL_RAW,
                evidence={f'aspects.{i}.label': v for i, v in enumerate(fragments)}),
            dict(answer=dict(key='C3', standards=[
                dict(aspect_id='purpose', method=fragments[0]),
                dict(aspect_id='duration', method=fragments[1])]), quote=PARALLEL_RAW),
        ])
        result, _ = self.draft(reply, raw=PARALLEL_RAW)
        answers = {a['key']: a for a in result['answers']}
        self.assertEqual([a['label'] for a in answers['C1']['aspects']], fragments)
        self.assertEqual([s['aspect_id'] for s in answers['C3']['standards']],
                         [a['id'] for a in answers['C1']['aspects']])
        self.assertFalse(result['missing']['C1'])
        for key in ('C5', 'C6', 'C8', 'C9'):
            self.assertEqual(answers[key], light.DEFAULTS[key])

    def test_aspect_recovery_requires_its_own_quote_inside_the_accepted_source(self):
        for evidence in ({}, {'aspects.0.label': ''},
                         {'aspects.0.label': '不存在的方面'},
                         {'aspects.0.label': '疗程超过14天时病程里有没有说明理由'}):
            with self.subTest(evidence=evidence):
                reply = dict(suggestions=[dict(answer=dict(key='C1', aspects=[
                    dict(id='a1', label='模型概括的名称')]),
                    quote='是否写明了用药目的', evidence=evidence)])
                result, _ = self.draft(reply, raw=PARALLEL_RAW)
                self.assertEqual(result['answers'][0]['aspects'], [])
                self.assertTrue(result['missing']['C1'])

    def test_malformed_other_question_does_not_discard_valid_parallel_aspects(self):
        # Shape captured in the real authoring response: C1 is complete, while
        # C2 echoes key outside answer and omits quote. Never guess those fields.
        fragments = ['是否写明了用药目的', '疗程超过14天时病程里有没有说明理由']
        reply = dict(suggestions=[
            dict(answer=dict(key='C1', aspects=[dict(id=f'a{i}', label=v) for i, v in enumerate(fragments)]),
                 quote=PARALLEL_RAW, evidence={f'aspects.{i}.label': v for i, v in enumerate(fragments)}),
            dict(key='C2', answer=dict(range='住院病历', unit='每一条')),
        ])
        result, client = self.draft(reply, raw=PARALLEL_RAW)
        self.assertFalse(result['fallback'])
        self.assertEqual([a['label'] for a in result['answers'][0]['aspects']], fragments)
        self.assertEqual(next(a for a in result['answers'] if a['key']=='C2'), light.DEFAULTS['C2'])
        self.assertNotIn('C2', result['sources'])
        client.call_structured_exact.assert_called_once()

    def test_all_malformed_suggestions_still_offer_manual_recovery(self):
        reply = dict(suggestions=[dict(key='C2', answer=dict(range='住院病历'))])
        result, client = self.draft(reply, raw=PARALLEL_RAW)
        self.assertTrue(result['fallback'])
        self.assertEqual(result['answers'], [light.DEFAULTS[k] for k in light.ORDER])
        self.assertEqual(client.call_structured_exact.call_count, 2)

    def test_retry_repairs_format_failures_on_the_same_route_with_compact_feedback(self):
        private_value = '无效建议列表中的私有文字'
        for invalid, expected_error in (
            (dict(suggestions=private_value), 'ValidationError'),
            (json.JSONDecodeError('Expecting value', private_value, 0), 'JSONDecodeError'),
        ):
            with self.subTest(expected_error=expected_error):
                result, client = self.draft(replies=[invalid, output()])
                self.assertFalse(result['fallback'])
                self.assertEqual(result['sources']['C1'], '用药疗程')
                self.assertEqual(result['answers'][0]['aspects'][0]['label'], '用药疗程')
                first, second = (call.kwargs for call in client.call_structured_exact.call_args_list)
                self.assertEqual(first['resolved'], second['resolved'])
                self.assertEqual(first['source_context'], second['source_context'])
                self.assertEqual(first['max_attempts'], 1)
                self.assertEqual(second['max_attempts'], 1)
                self.assertNotIn('previous_format_error', first['context'])
                self.assertEqual(second['context']['user_text'], RAW)
                feedback = second['context']['previous_format_error']
                detail = json.loads(feedback)
                self.assertEqual(detail['error'], expected_error)
                self.assertNotIn(private_value, feedback)
                if expected_error == 'ValidationError':
                    self.assertEqual(detail['errors'][0]['loc'], ['suggestions'])

    def test_two_format_failures_keep_the_original_without_suggestions(self):
        bad = dict(suggestions='无法解析的建议列表')
        result, client = self.draft(replies=[bad, bad])
        self.assertEqual(client.call_structured_exact.call_count, 2)
        self.assertTrue(result['fallback'])
        self.assertEqual(result['original_text'], RAW)
        self.assertEqual(result['answers'], [light.DEFAULTS[k] for k in light.ORDER])
        self.assertEqual(result['sources'], {})

    def test_partial_format_recovery_does_not_bypass_top_level_limits(self):
        for changes in (dict(suggestions=[output()['suggestions'][0]] * 11),
                        dict(name='名' * 41), dict(unexpected='not allowed')):
            with self.subTest(changes=list(changes)):
                reply = {**output(), **changes}
                result, _ = self.draft(reply)
                self.assertTrue(result['fallback'])
                self.assertEqual(result['answers'], [light.DEFAULTS[k] for k in light.ORDER])

    def test_aspect_source_recovery_keeps_negation_and_conditions_verbatim(self):
        fragment = '仅当不是复查时，不得重复登记'
        raw = f'核对检验记录：{fragment}，列出问题。'
        reply = dict(suggestions=[dict(answer=dict(key='C1', aspects=[
            dict(id='a1', label='重复登记核对')]), quote=raw,
            evidence={'aspects.0.label': fragment})])
        result, _ = self.draft(reply, raw=raw)
        self.assertEqual(result['answers'][0]['aspects'][0]['label'], fragment)

    def test_aspect_recovery_does_not_split_a_conjunction_or_add_an_aspect(self):
        fragment = '是否同时写明项目以及金额'
        raw = '核对收费记录' + fragment
        reply = dict(suggestions=[dict(answer=dict(key='C1', aspects=[
            dict(id='a1', label='项目与金额记载')]), quote=raw,
            evidence={'aspects.0.label': fragment})])
        result, _ = self.draft(reply, raw=raw)
        self.assertEqual([a['label'] for a in result['answers'][0]['aspects']], [fragment])

    def test_parallel_aspect_recovery_is_shared_by_charges_and_lab_records(self):
        for scope, fragments in (
            ('收费记录', ['是否重复收费', '金额超过100元时是否写明原因']),
            ('检验记录', ['是否写明采样时间', '当天重复检查时有没有说明理由']),
        ):
            with self.subTest(scope=scope):
                raw = f'核对{scope}{fragments[0]}，以及{fragments[1]}。'
                reply = dict(suggestions=[dict(answer=dict(key='C1', aspects=[
                    dict(id='a1', label='第一方面的概括'), dict(id='a2', label='第二方面的概括')]),
                    quote=raw, evidence={f'aspects.{i}.label': v for i, v in enumerate(fragments)})])
                result, _ = self.draft(reply, raw=raw)
                self.assertEqual([a['label'] for a in result['answers'][0]['aspects']], fragments)

    def test_listed_items_sharing_one_predicate_each_become_an_aspect(self):
        # Walkthrough 11-30 (B4): "途径、剂量、频次是否在说明书范围内" kept only the
        # last item, the one label that happens to be a verbatim substring.
        for scope, items, tail in (
            ('每一种药', ['给药途径', '单次剂量', '给药频次'], '是否在说明书范围内'),
            ('每一条收费', ['收费项目', '数量', '单价'], '是否与收费目录一致'),
            ('每一项检验', ['检验项目', '结果', '参考范围'], '是否写明'),
            ('每一项检验', ['采样时间', '报告时间和复核人'], '是否写明'),
        ):
            with self.subTest(scope=scope):
                listed = '、'.join(items)
                raw = f'检查住院病历里{scope}：逐条看{listed}{tail}。只列出有问题的。'
                quote = f'逐条看{listed}{tail}'
                expected = [item + tail for item in items]
                reply = dict(suggestions=[dict(answer=dict(key='C1', aspects=[
                    dict(id=f'a{i}', label=v) for i, v in enumerate(expected)]), quote=quote,
                    evidence={f'aspects.{i}.label': v for i, v in enumerate(expected)})])
                result, _ = self.draft(reply, raw=raw)
                self.assertEqual([a['label'] for a in result['answers'][0]['aspects']], expected)

    def test_shared_predicate_witness_never_splits_a_joint_phrase_or_invents_items(self):
        quote = '逐条看给药途径、单次剂量、给药频次是否在说明书范围内'
        for label in ('疗程是否在说明书范围内', '给药途径是否超过说明书', '是否同时写明项目'):
            self.assertFalse(light.distributed_label(label, quote), label)
        self.assertFalse(light.distributed_label('项目是否写明', '核对收费记录项目以及金额是否写明'))
        self.assertFalse(light.distributed_label('给药频次是否在说明书范围内', quote))  # verbatim: ordinary path

    def test_no_basis_or_material_binding_is_guessed(self):
        reply = dict(name='不存在的名称', suggestions=[dict(answer=dict(key='C1', aspects=[dict(id='a1', label='检查用药')]), quote='检查用药')])
        result, _ = self.draft(reply, raw='检查用药')
        self.assertEqual(next(a for a in result['answers'] if a['key']=='C3'), light.DEFAULTS['C3'])
        self.assertIn('standards', [x['field'] for x in result['missing']['C3']])
        self.assertIn(result['name'], '检查用药')
        reply = output()
        reply['suggestions'][2]['answer']['standards'][0].update(mode='reference', file_ids=['invented-file'])
        result, _ = self.draft(reply)
        standard = next(a for a in result['answers'] if a['key']=='C3')['standards'][0]
        self.assertEqual(standard['file_ids'], [])
        self.assertEqual(standard['mode'], '')

    def test_model_failure_keeps_original_once_without_fallback_business_answers(self):
        for error in (RuntimeError('synthetic provider failure'), TypeError('synthetic request failure')):
            with self.subTest(error=type(error).__name__):
                result, client = self.draft(error)
                self.assertTrue(result['fallback'])
                self.assertEqual(result['original_text'], RAW)
                self.assertEqual(result['answers'], [light.DEFAULTS[k] for k in light.ORDER])
                client.call_structured_exact.assert_called_once()

    def test_fallback_name_uses_first_clause_and_keeps_decimal_points(self):
        first = '核对数值是否超过0.5'
        for delimiter in ('，', '。', '；', '？', '！', '：', '\n', ',', '.', ';', '?', '!', ':'):
            with self.subTest(delimiter=delimiter):
                raw = f'  {first}{delimiter}再列出对应记录和出处。  '
                result, _ = self.draft(RuntimeError('synthetic provider failure'), raw=raw)
                self.assertEqual(result['name'], first)

    def test_fallback_name_keeps_same_limit_for_a_long_unpunctuated_text(self):
        raw = '核对没有任何断点的记录' * 6
        result, _ = self.draft(RuntimeError('synthetic provider failure'), raw=raw)
        self.assertEqual(result['name'], raw[:40])

    def test_each_choice_needs_its_own_evidence_not_just_a_question_quote(self):
        reply = output()
        reply['suggestions'].extend([
            dict(answer=dict(key='C5', mode='all'), quote=RAW),
            dict(answer=dict(key='C6', mode='exclude', separate=True), quote=RAW),
            dict(answer=dict(key='C8', mode='independent'), quote=RAW),
            dict(answer=dict(key='C9', common=dict(mode='continue', condition='每一条')), quote=RAW),
        ])
        result, _ = self.draft(reply)
        answers = {a['key']: a for a in result['answers']}
        for key in ('C5', 'C6', 'C8'):
            self.assertEqual(answers[key]['mode'], '')
        self.assertFalse(answers['C6']['separate'])
        self.assertEqual(answers['C9']['common']['mode'], '')
        self.assertEqual(answers['C3']['standards'][0]['aspect_id'], answers['C1']['aspects'][0]['id'])

    def test_provider_may_echo_a_consistent_key_but_cannot_change_it(self):
        reply = output()
        for item in reply['suggestions']:
            item['key'] = item['answer']['key']
        result, _ = self.draft(reply)
        self.assertFalse(result['fallback'])
        reply['suggestions'][0]['key'] = 'C2'
        result, _ = self.draft(reply)
        self.assertFalse(result['fallback'])
        self.assertEqual(result['answers'][0], light.DEFAULTS['C1'])
        self.assertNotIn('C1', result['sources'])
        self.assertIn('C2', result['sources'])

    def test_same_source_filter_handles_medication_charges_and_lab_records(self):
        # Synthetic author-supplied criteria, never platform recommendations.
        for scope, aspect, criterion in (
            ('用药医嘱', '疗程', '疗程是否超过7天'),
            ('收费记录', '金额', '金额是否超过100元'),
            ('检验记录', '当天次数', '当天次数是否超过2次'),
        ):
            with self.subTest(scope=scope):
                raw = f'逐条核对{scope}的{criterion}，只列超过的记录和原文。'
                reply = dict(name=scope, suggestions=[
                    dict(answer=dict(key='C1', aspects=[dict(id='a1', label=aspect)]), quote=raw),
                    dict(answer=dict(key='C2', range=scope, unit='逐条'), quote=raw),
                    dict(answer=dict(key='C3', standards=[dict(aspect_id='a1', mode='own', method=criterion)]),
                         quote=raw, evidence={'standards.0.mode': raw}),
                ])
                result, _ = self.draft(reply, raw=raw)
                answers = {a['key']: a for a in result['answers']}
                self.assertEqual(answers['C3']['standards'][0]['method'], criterion)
                self.assertEqual(answers['C3']['standards'][0]['aspect_id'], answers['C1']['aspects'][0]['id'])
                self.assertEqual(answers['C5']['mode'], '')
                self.assertEqual(answers['C9']['common']['mode'], '')

    def test_stateless_member_endpoint_uses_the_suggestion_service(self):
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: None
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id='author', role='member', display_name='合成作者', auth_method='debug')
        with patch.object(light, 'draft_from_text', return_value={'original_text': RAW}) as draft:
            response = TestClient(app).post('/general-authoring/forms/light-draft-from-text', json={'text': RAW})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['data']['original_text'], RAW)
        draft.assert_called_once_with(None, user_id='author', text=RAW, suggest_standard_sources=False)

    def test_real_client_recognizes_only_the_dedicated_light_output(self):
        from app.llm.client import LLMClient
        from app.services.llm_registry_service import ResolvedProvider
        resolved = ResolvedProvider(provider_id='p', provider_name='synthetic', api_base='http://unused', api_key='synthetic',
            api_base_fingerprint='fp', model_id='m', model_alias='m', model_name='synthetic', capability='chat',
            task_name=sessions.GENERAL_AUTHORING_TASK, config_version=1)
        client = LLMClient()
        with patch.object(client, '_remote_response', return_value=(output(), [], {})) as remote:
            client.call_structured_exact(task_name=sessions.GENERAL_AUTHORING_TASK, context={'instruction':light._DRAFT_INSTRUCTION},
                output_model=light._LightDraft, resolved=resolved, max_attempts=1)
        self.assertEqual(remote.call_args.kwargs['structured_tool_name_override'], 'submit_light_questions_v1')
        self.assertIn('十项', remote.call_args.kwargs['task_prompt'])
        self.assertEqual(remote.call_args.kwargs['max_attempts'], 1)
        # The real client validates the complete provider output before the
        # service sees it. A malformed sibling must not erase the valid C1.
        partial = output()
        partial['suggestions'].append(dict(key='C2', answer=dict(range='住院病历')))
        partial['suggestions'] = json.dumps(partial['suggestions'], ensure_ascii=False)
        with patch.object(client, '_remote_response', return_value=(partial, [], {})):
            parsed, _ = client.call_structured_exact(task_name=sessions.GENERAL_AUTHORING_TASK,
                context={'instruction': light._DRAFT_INSTRUCTION}, output_model=light._LightDraft,
                resolved=resolved, max_attempts=1)
        self.assertEqual(len(parsed['suggestions']), len(output()['suggestions']))
        self.assertEqual(parsed['suggestions'][0]['answer']['key'], 'C1')

    def test_empty_or_invalid_text_never_calls_model(self):
        for text in ['', '  ', '\x00', '\ud800']:
            with self.subTest(text=repr(text)), self.assertRaises(AuthoringFormError), patch.object(sessions, '_assert_route_stable') as route:
                light.draft_from_text(None, text=text, user_id='synthetic-author')
            route.assert_not_called()


if __name__ == '__main__':
    unittest.main()
