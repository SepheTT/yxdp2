"""Zero-model compiler proof against the installed integration runtime."""
from tests.support import test_env  # noqa: F401
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from app.services import authoring_light as light, authoring_runtime_bridge as bridge
from app.services import authoring_bridge_generation_service as jobs
from app.services import authoring_form_service as forms
from backend.tests.unit.test_authoring_light import DRAFT, state, confirm, project
from app.services.authoring_form_assembler import render_confirmed_draft
from app.services.authoring_form_service import AuthoringFormError
from app.services.general_authoring_session_service import AuthoringError

ROOT=Path(__file__).resolve().parents[3]
from tests.support.authoring_bridge import answers, capabilities
FIX = dict(answers=answers, capabilities=capabilities)


def checkpoint(domain, *, record_defaults=False):
    s=state()
    s['record_core_defaults']=record_defaults
    authored=light.REQUIRED if record_defaults else light.ORDER
    answers=FIX['answers'](domain)
    for key in authored:
        light.save_core(s,answers[key])
    for key in authored:
        confirm(s,key)
    p=project(s)
    return dict(checkpoint_id=str(uuid4()),valid=True,authoring_profile=light.PROFILE,metadata_hash='metadata',
        body=p['sections'],body_text=render_confirmed_draft(domain,p['sections']),
        core_rules=[r['confirmation'] for r in p['core_questions']],advanced_rules=light.freeze_advanced(s,p),supplements=[],reference_bindings=[],
        general_policy_binding=p['general_policy_binding'],platform_policy_binding=p['platform_policy_binding'])


def aspect_columns(cp):
    """One explicit course-note column per aspect (the author adds them; propose offers them only for record-text standards)."""
    a=bridge.core_answers(cp);standards={s['aspect_id']:s for s in a['C3']['standards']}
    refs={r['file_id']:r for r in cp.get('reference_bindings',[])}
    columns=[]
    for aspect in a['C1']['aspects']:
        s=standards[aspect['id']]
        purpose=[s['method'],s['note'],a['C4']['facts'],a['C4']['limit']]+['所用资料：《'+refs[f]['name']+'》。'+s['method'] for f in s['file_ids']]
        columns.append(dict(id=bridge.stable_id('column',aspect['id']),title=aspect['label']+'相关记载',
            purpose='\n'.join(x for x in purpose if x.strip()),aspect_ids=[aspect['id']]))
    return columns


def confirmation(cp,domain='medication',columns=True):
    caps=FIX['capabilities']()
    c=bridge.propose(cp,caps)['confirmation']
    if columns and not c['columns']:c['columns']=aspect_columns(cp)
    c.update(target=dict(source_id='orders' if domain=='medication' else 'results',mode='all',exact_names=[],sample_version_ids=[]),
        background_source_ids=['orders','results'],background_mode='all',label_categories=dict(ok='no_concern',issue='issue',manual='manual_required'),object_unit='source_row')
    if not columns:c['columns']=[]
    return c


@contextmanager
def runtime_reference():
    """All bridge tests validate the installed integration runtime."""
    yield


class BridgeGenerationFailureTests(unittest.TestCase):
    def fail_generation(self, error, role='member'):
        conn = MagicMock()
        job = dict(job_id='job', status='queued', source_revision=2, checkpoint_hash='checkpoint', confirmation_hash='confirmation')
        row = dict(job=job, revision=2, checkpoint_hash='checkpoint', confirmation_hash='confirmation')
        with patch.object(jobs, 'fetch_one', return_value=dict(job=job, role=role, is_active=True)), \
             patch.object(jobs, '_load', return_value=row), patch.object(jobs, '_completed', return_value=None), \
             patch.object(jobs, '_phase', return_value=True) as phase, \
             patch.object(bridge, 'prepare_bridge', side_effect=error), self.assertLogs(jobs.logger) as logs:
            jobs._execute_owned(conn, 'draft', 'job', 'author')
            saved = phase.call_args.kwargs
            public = jobs._project(conn, {**row, 'job': {**job, **saved}}, 'draft', user_id='author', is_admin=role == 'admin')
        conn.rollback.assert_called_once()
        return saved, public, logs.output

    def test_d23_member_trial_capabilities_have_public_code_and_keep_underlying_reason(self):
        details = '; '.join([
            'packet_v2_capability_unavailable:input.record_source_rows',
            'packet_v2_capability_unavailable:guarantee.per_check_packet',
            'packet_v2_capability_unavailable:material.record.fact_preparation',
            'packet_v2_capability_unavailable:material.record.background_source_rows',
            'material_block_unavailable:record.original_pages',
        ])
        for role, reason, detail, expected in (
            ('member', 'candidate_invalid', details, 'capability_admin_trial_only'),
            ('admin', 'candidate_invalid', details, 'candidate_invalid'),
            ('member', 'candidate_invalid', details + '; invalid author declaration', 'candidate_invalid'),
            ('member', 'route_unavailable', 'private draft text', 'route_unavailable'),
        ):
            with self.subTest(role=role, reason=reason, expected=expected):
                saved, public, logs = self.fail_generation(AuthoringError(reason, detail), role)
                self.assertEqual(saved['reason_code'], reason)
                self.assertEqual(public, dict(status='failed', source_revision=2, error_code=expected))
                self.assertNotIn(detail, '\n'.join(logs))

    def test_d23_unknown_generation_failure_logs_type_and_stack_without_payload(self):
        private = 'synthetic draft or record text'
        saved, public, logs = self.fail_generation(RuntimeError(private))
        self.assertEqual(saved['error_code'], 'bridge_generation_failed')
        self.assertEqual(public['error_code'], 'bridge_generation_failed')
        text = '\n'.join(logs)
        self.assertIn('RuntimeError', text)
        self.assertIn('Traceback (most recent call last)', text)
        self.assertNotIn(private, text)


class BridgeCompilerTests(unittest.TestCase):
    def test_d23_pre_upgrade_record_checkpoint_opens_with_same_effective_hash(self):
        from tests.support.old_form_freeze import lift_old_form_freeze; lift_old_form_freeze(self)
        s = {**state(), 'record_core_defaults': True, 'light_material': 'record'}
        answers = FIX['answers']('laboratory')
        answers['C1']['aspects'][0]['label'] = '核对 U.S.。'
        answers['C1']['aspects'][1]['label'] = '核对日期。'
        for key in light.REQUIRED:
            light.save_core(s, answers[key])
        form = forms.parse_form(dict(mode='ability', name='核对合成记录', processing='encounter',
                                    authoring_questions=s)).model_dump()
        # Use the normalized state that would have been saved by the form API.
        s = form['authoring_questions']
        now = datetime(2026, 11, 23, tzinfo=timezone.utc)
        row = dict(form_draft_id=DRAFT, revision=3, schema_version='authoring_form_v1',
                   state='editing', form_json=form, generation_json={}, created_at=now, updated_at=now)
        frozen_readbacks = {
            'C1': '本次检查：核对 U.S.。、核对日期。。',
            'C9': ('共同办法用于：核对 U.S.。、核对日期。。\n'
                   '按已确认的标准核对已有记录；证据不足或有矛盾而无法判断时，说明缺口并列为需人工核对。\n'
                   '没有单独差异，全部沿用这份共同办法。'),
        }
        render = light.render

        def render_before_upgrade(state, key, files):
            if key == 'C1' or key == 'C9' and light.answer(state, key)['aspect_ids']:
                return frozen_readbacks[key]
            return render(state, key, files)

        def save_checkpoint(_conn, _sql, params):
            row.update(generation_json=params[0].obj, form_json=params[1].obj)
            return row

        with patch.object(forms, '_owned', return_value=row), \
             patch.object(bridge, 'load_capabilities', return_value=FIX['capabilities']()):
            # Simulate a checkpoint generated with the exact baseline C1/C9 text.
            with patch.object(light, 'render', side_effect=render_before_upgrade), \
                 patch.object(forms, 'fetch_one', side_effect=save_checkpoint):
                for key in light.REQUIRED:
                    projected, _, _ = forms._question_projection(None, row, user_id='synthetic-member', is_admin=False)
                    question = next(q for q in projected['core_questions'] if q['key'] == key)
                    payload = {name: question[name] for name in
                               ('answer_hash', 'readback_hash', 'source_hash', 'target_before_hash')}
                    payload.update(request_id=str(uuid4()), disposition='author')
                    forms._confirm_question_state(row, projected, s, question['question_id'], payload, user_id='synthetic-member')
                projected, _, _ = forms._question_projection(None, row, user_id='synthetic-member', is_admin=False)
                saved = forms.complete_question_form(None, form_draft_id=DRAFT, user_id='synthetic-member',
                    payload=dict(request_id=str(uuid4()), expected_revision=3, readback_hash=projected['readback_hash']))

            checkpoint = saved['authoring_checkpoint']
            self.assertTrue(checkpoint['valid'])
            old_hash = bridge.effective_checkpoint_hash(checkpoint)
            recovered = forms.question_project(None, row, user_id='synthetic-member')
            self.assertTrue(recovered['authoring_checkpoints'][0]['valid'])
            self.assertEqual(recovered['authoring_status'], 'complete')
            self.assertEqual(recovered['questionnaire']['body_hash'], checkpoint['body_hash'])
            self.assertEqual(bridge.effective_checkpoint_hash(recovered['authoring_checkpoint']), old_hash)
            opened = bridge.get_bridge(None, form_draft_id=DRAFT, user_id='synthetic-member')
            self.assertEqual(opened['checkpoint_id'], checkpoint['checkpoint_id'])

    def test_three_core_confirmations_compile_with_existing_packet_definition(self):
        from app.services.general_authoring_service import _draft_skill_config
        from app.services.per_check_packet_contract import validate_packet_declaration
        for domain, source in (('medication', 'orders'), ('laboratory', 'results')):
            with self.subTest(domain=domain):
                cp=checkpoint(domain,record_defaults=True)
                caps=FIX['capabilities']()
                c=bridge.propose(cp,caps,source_id=source)['confirmation']
                self.assertEqual(c['label_categories'],light.GENERAL_RESULT_CATEGORIES)
                c['target'].update(mode='all')
                c['object_unit']='source_row'
                candidate=bridge.compile_bridge(cp,c,caps,name=domain)['candidate']
                spec=candidate['skill_spec']
                contract=validate_packet_declaration(dict(runtime_mode=spec['runtime_mode'],
                    execution_protocol=spec['execution_protocol'],input_schema=spec['input_schema'],
                    output_schema=spec['output_schema'],logic_notes=spec['system_prompt'],bundle_files=spec['bundle_files'],
                    skill_config=_draft_skill_config(candidate),evidence_required=True))
                self.assertEqual(contract['object_collection'],'record_source_rows')
                self.assertEqual(spec['answer_contract']['label_aliases']['需人工核对'],'manual_required')
                self.assertIn('只在已确认的标准需要时判断先后或持续时间',spec['system_prompt'])
                self.assertIn('证据不足或有矛盾而无法判断时',spec['system_prompt'])

    def test_new_proposal_defaults_to_full_background_with_legacy_confirmation_identity(self):
        cp=checkpoint('medication');caps=FIX['capabilities']()
        proposed=bridge.propose(cp,caps,source_id='orders')['confirmation']
        self.assertNotIn('background_mode',proposed)
        self.assertEqual(proposed['background_source_ids'],['orders'])
        # The fixture's standards are the author's own rules: no course-note column is offered.
        self.assertEqual(proposed['columns'],[])
        c=confirmation(cp);c.pop('background_mode')
        proposed.update(target=c['target'],background_source_ids=c['background_source_ids'],
            label_categories=c['label_categories'],object_unit=c['object_unit'],columns=c['columns'])
        self.assertEqual(bridge.effective_confirmation(proposed,cp),bridge.effective_confirmation(c,cp))
        compiled=bridge.compile_bridge(cp,proposed,caps,name='x')
        self.assertNotIn('background_selection',compiled['candidate']['skill_spec'])
        self.assertEqual(compiled,bridge.compile_bridge(cp,c,caps,name='x'))

    def test_background_selection_uses_checkpoint_words_and_survives_draft_projection(self):
        from app.schemas.general_authoring import SkillDraftSpec
        from app.services.general_authoring_service import _draft_skill_config
        cp=checkpoint('medication');caps=FIX['capabilities']()
        caps['packet_runtime']['background_selection']=dict(thinking='disabled',max_tokens=8192,output_reserve_tokens=8192)
        c=confirmation(cp);c.update(background_mode='author_relevant',capabilities_hash=bridge.capabilities_hash(caps))
        first=bridge.compile_bridge(cp,c,caps,name='x')
        selection=first['candidate']['skill_spec']['background_selection']
        self.assertEqual(selection['author_requirement']['facts'],bridge.core_answers(cp)['C4']['facts'])
        self.assertEqual(selection['author_requirement']['limit'],bridge.core_answers(cp)['C4']['limit'])
        self.assertEqual(selection['mode'],'author_relevant')
        parsed=SkillDraftSpec.model_validate(first['candidate']['skill_spec'],context={'inherited_bundle':True}).model_dump()
        self.assertEqual(parsed['background_selection'],selection)
        self.assertEqual(_draft_skill_config(first['candidate'])['background_selection'],selection)
        self.assertNotEqual(first['generation_key'],bridge.compile_bridge(cp,dict(c,background_mode='all'),caps,name='x')['generation_key'])
        changed=deepcopy(cp)
        next(r for r in changed['core_rules'] if r['key']=='C4')['effective_answer']['limit']='修改后的合成限制'
        self.assertNotEqual(first['generation_key'],bridge.compile_bridge(changed,c,caps,name='x')['generation_key'])
        self.assertNotEqual(bridge.digest(bridge.effective_confirmation(c,cp)),bridge.digest(bridge.effective_confirmation(c,changed)))
        legacy={k:v for k,v in c.items() if k!='background_mode'}
        self.assertEqual(bridge.effective_confirmation(legacy,cp),bridge.effective_confirmation(legacy,changed))

    def test_background_selection_old_confirmation_and_approval_gap(self):
        from app.schemas.authoring_form import BridgeConfirmation
        cp=checkpoint('medication');caps=FIX['capabilities']();c=confirmation(cp)
        c.pop('background_mode')
        old=BridgeConfirmation.model_validate(c).model_dump(mode='json')
        self.assertNotIn('background_mode',old)
        self.assertEqual(bridge.effective_confirmation(c),bridge.effective_confirmation(old))
        self.assertNotIn('background_selection',bridge.compile_bridge(cp,old,caps,name='x')['candidate']['skill_spec'])
        with self.assertRaises(AuthoringFormError) as err:bridge.compile_bridge(cp,dict(c,background_mode='author_relevant'),caps,name='x')
        self.assertEqual(err.exception.code,'background_selection_approval_required')
        self.assertEqual(bridge.compile_bridge(cp,dict(c,background_mode='author_relevant',background_source_ids=[]),caps,name='x')['candidate']['skill_spec']['background_selection']['candidate_source_set_refs'],[])

    def test_two_domains_same_compiler_match_installed_contract_and_all_locators(self):
        with runtime_reference():
            from app.services.per_check_packet_contract import validate_packet_declaration
            from app.schemas.general_authoring import SkillDraftSpec
            for domain in ('medication','laboratory'):
                with self.subTest(domain=domain):
                    cp=checkpoint(domain)
                    compiled=bridge.compile_bridge(cp,confirmation(cp,domain),FIX['capabilities'](),name=domain)
                    spec=compiled['candidate']['skill_spec']
                    from app.services.general_authoring_service import _draft_skill_config
                    config=_draft_skill_config(compiled['candidate'])
                    contract=validate_packet_declaration(dict(runtime_mode=spec['runtime_mode'],execution_protocol=spec['execution_protocol'],
                        input_schema=spec['input_schema'],output_schema=spec['output_schema'],logic_notes=spec['system_prompt'],bundle_files=spec['bundle_files'],skill_config=config,evidence_required=True))
                    self.assertEqual(contract['object_collection'],'record_source_rows')
                    parsed=SkillDraftSpec.model_validate(spec,context={"inherited_bundle":True})
                    from app.services.packet_v2_contract import RuntimeConfig,AnswerContract,JudgementPolicy
                    self.assertEqual(parsed.model_dump()['packet_runtime'],RuntimeConfig.model_validate(spec['packet_runtime']).model_dump())
                    self.assertEqual(parsed.model_dump()['answer_contract'],AnswerContract.model_validate(spec['answer_contract']).model_dump())
                    self.assertEqual(parsed.model_dump()['judgement_policy'],JudgementPolicy.model_validate(spec['judgement_policy']).model_dump())
                    self.assertTrue(all(s['data_types'] and not s.get('exact_names_ref') and not s.get('field_value_sets') for s in config['material_plan']['fact_preparation']['source_sets']))
                    self.assertFalse(config['material_plan']['fact_preparation']['calculations'])
                    self.assertNotIn('scope_annotation',config['material_plan']['fact_preparation'])
                    self.assertNotIn('exact_names',contract['source_rows']['selections'][0])
                    self.assertTrue(all(c['reading_scope']=='document_types' for c in config['material_plan']['fact_preparation']['columns']))
                    self.assertTrue(all('remaining_details' in p['general_policy_topic_refs'] for p in config['judgement_policy']['checks'].values()))

    def test_exact_mode_empty_is_not_all_and_names_are_literal(self):
        cp=checkpoint('medication');c=confirmation(cp)
        c['target'].update(mode='exact_names',sample_version_ids=[str(uuid4())])
        with self.assertRaises(AuthoringFormError):bridge.compile_bridge(cp,c,FIX['capabilities'](),name='x')
        c['target']['exact_names']=['作者选定名称','同义但不同字面']
        result=bridge.compile_bridge(cp,c,FIX['capabilities'](),name='x')
        selection=result['candidate']['skill_spec']['output_schema']['result_contract']['source_rows']['selections'][0]
        self.assertEqual(selection['exact_names']['values'],c['target']['exact_names'])
        self.assertEqual(selection['exact_names']['aliases'],{})

    def test_all_columns_deleted_no_input_scope_can_regenerate_them(self):
        cp=checkpoint('laboratory');result=bridge.compile_bridge(cp,confirmation(cp,'laboratory',False),FIX['capabilities'](),name='x')
        spec=result['candidate']['skill_spec']
        self.assertEqual(spec['material_plan']['fact_preparation']['columns'],[])
        self.assertTrue(all(c['input_scope']==dict(complete_object=True) for c in spec['output_schema']['result_contract']['checks']))
        self.assertIn('本版不整理病程',spec['system_prompt'])

    def test_stable_aspect_ids_and_effective_content_key(self):
        cp=checkpoint('medication');c=confirmation(cp)
        first=bridge.compile_bridge(cp,c,FIX['capabilities'](),name='x')
        cp2=deepcopy(cp)
        cp2['core_rules'][0]['confirmed_at']='later'
        second=bridge.compile_bridge(cp2,c,FIX['capabilities'](),name='x')
        self.assertEqual(first['generation_key'],second['generation_key'])
        checks=first['candidate']['skill_spec']['output_schema']['result_contract']['checks']
        self.assertEqual([x['check_id'] for x in checks],[bridge.stable_id('check','aspect:'+str(i)) for i in range(2)])
        c2=deepcopy(c);c2['background_source_ids']=[]
        self.assertNotEqual(first['generation_key'],bridge.compile_bridge(cp,c2,FIX['capabilities'](),name='x')['generation_key'])

    def test_missing_classification_changed_source_and_unapproved_profile_fail_closed(self):
        cp=checkpoint('medication');c=confirmation(cp)
        for key,value in [('label_categories',{}),('capabilities_hash','0'*64),('object_unit',None)]:
            with self.subTest(key=key),self.assertRaises(AuthoringFormError):
                bridge.compile_bridge(cp,{**c,key:value},FIX['capabilities'](),name='x')
        caps=FIX['capabilities']();caps['packet_runtime']=None;c['capabilities_hash']=bridge.capabilities_hash(caps)
        with self.assertRaises(AuthoringFormError):bridge.compile_bridge(cp,c,caps,name='x')

    def test_same_category_multiple_words_and_c9_aspect_scope(self):
        cp=checkpoint('medication');c=confirmation(cp);c['label_categories']['issue']='manual_required'
        result=bridge.compile_bridge(cp,c,FIX['capabilities'](),name='x')['candidate']['skill_spec']
        self.assertEqual(set(result['answer_contract']['label_aliases'].values()),{'no_concern','manual_required'})
        self.assertTrue(all(set(v['applicable'])=={'no_concern','manual_required'} for v in result['answer_contract']['allowed_combinations'].values()))
        self.assertTrue(all('excluded' in v for v in result['answer_contract']['allowed_combinations'].values()))

    def test_forged_confirmation_cannot_supply_runtime_or_sources(self):
        from app.schemas.authoring_form import BridgeConfirmation
        from pydantic import ValidationError
        cp=checkpoint('medication');c=confirmation(cp)
        for extra in ('packet_runtime','source_rows','confirmed','source_locator'):
            with self.assertRaises(ValidationError):BridgeConfirmation.model_validate({**c,extra:{}})

    def test_runtime_absence_is_explicit_and_no_model_or_old_organizer(self):
        with patch('app.services.authoring_form_service._owned',return_value={'form_json':{'authoring_questions':{'schema_version':'authoring_questions/v3'}}}),patch('app.services.authoring_runtime_bridge.prepare_bridge',return_value={'sentinel':True}) as prepare:
            from app.services.authoring_form_compile_service import prepare_form
            self.assertEqual(prepare_form(None,form_draft_id='x',expected_revision=0,user_id='u'),{'sentinel':True})
            prepare.assert_called_once()

    def test_background_only_source_and_selected_source_suggestions(self):
        cp=checkpoint('medication');caps=FIX['capabilities']()
        caps['sources'].append(dict(id='summary',label='来源摘要',data_types=['SYNTHETIC_SUMMARY'],object_unit='source_row',unit_label='原始记录',target_supported=False))
        caps['default_background_source_ids']=['summary']
        p=bridge.propose(cp,caps,source_id='orders')
        self.assertEqual(p['confirmation']['background_source_ids'],['orders'])
        bound=bridge.propose(cp,caps,source_id='orders',required_source_ids=['summary'])
        self.assertEqual(bound['confirmation']['background_source_ids'],['orders','summary'])
        self.assertEqual(bound['records_requirement'],bridge.core_answers(cp)['C4'])
        self.assertEqual(caps['default_background_source_ids'],['summary'])
        with self.assertRaises(AuthoringFormError):bridge.propose(cp,caps,source_id='summary')

    def test_invalid_characters_and_reserved_aliases_fail_closed(self):
        from app.schemas.authoring_form import BridgeConfirmation
        from pydantic import ValidationError
        cp=checkpoint('medication');c=confirmation(cp)
        for text in ('a\x00b','a\ud800b'):
            bad=deepcopy(c);bad['columns'][0]['title']=text
            with self.assertRaises(ValidationError):BridgeConfirmation.model_validate(bad)
        terms=next(r for r in cp['core_rules'] if r['key']=='C10')['effective_answer']['labels']
        terms[0]['word']='issue'
        with self.assertRaises(AuthoringFormError):bridge.compile_bridge(cp,c,FIX['capabilities'](),name='x')

    def test_all_mode_retains_names_without_changing_executable_content(self):
        cp=checkpoint('medication');c=confirmation(cp)
        first=bridge.compile_bridge(cp,c,FIX['capabilities'](),name='x')
        c['target'].update(exact_names=['保留但不启用的名称'],sample_version_ids=[str(uuid4())])
        second=bridge.compile_bridge(cp,c,FIX['capabilities'](),name='x')
        self.assertEqual(first['generation_key'],second['generation_key'])
        self.assertEqual(first['candidate'],second['candidate'])
        self.assertNotIn('保留但不启用的名称',second['candidate']['skill_spec']['system_prompt'])
