"""Finite author scope, real source enumerator, mocked persistence; no model/DB."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from pydantic import ValidationError
from app.schemas.authoring_form import BridgeConfirmation
from app.services import authoring_runtime_bridge as bridge, authoring_target_scope as scope
from app.services import patient_record_snapshots as snapshots
from app.services.authoring_form_service import AuthoringFormError
from tests.unit.test_authoring_runtime_bridge import checkpoint, confirmation, FIX


def model_output(proposal):
    # Simulated new advice explicitly states its policy; saved proposals stay unchanged.
    output = {k: proposal[k] for k in scope.TargetScopeOutput.model_fields if k in proposal}
    output.setdefault('nonmatching_policy', 'retain_unrecognized')
    output.setdefault('nonmatching_author_quote', None)
    return output


def inputs(domain='treatment'):
    cp = checkpoint('medication')
    answer = next(r for r in cp['core_rules'] if r['key'] == 'C2')['effective_answer']
    answer['range'] = '逐条检查护理医嘱。' if domain == 'treatment' else '逐条检查合成目标类别。'
    caps = FIX['capabilities']()
    if domain == 'treatment':
        caps.update({k: v for k, v in snapshots.authoring_bridge_sources(None, user_id='u', is_admin=False).items()})
        sid, field, selected = 'TREATMENT', 'treatment_type', '护理类'
    else:
        sid, field, selected = 'orders', domain + '_category', 'selected'
        caps['sources'][0]['target_fields'] = {field: dict(label='合成类别', known_values=['selected', 'other'])}
    output = dict(status='suggested', source_id=sid, field_values={field: [selected]},
        author_quote=answer['range'], unsupported_conditions=[],
        nonmatching_policy='retain_unrecognized', nonmatching_author_quote=None)
    proposal = scope.proposal(cp, caps, output)
    c = bridge.propose(cp, caps, source_id=sid)['confirmation']
    c.update(label_categories=dict(ok='no_concern', issue='issue', manual='manual_required'),
        object_unit='source_row', columns=[], background_source_ids=[])
    c['target'].update(mode='author_scope', scope_proposal_hash=proposal['proposal_hash'],
        sample_version_ids=[str(uuid4())])
    return cp, caps, c, proposal


def material():
    fields = [('long-a', '护理类', 'LONGTERM_ORDER', '2026-01-01'),
              ('temp-a', '护理类', 'TEMPORARY_ORDER', '2026-01-01'),
              ('long-b', '护理类', 'LONGTERM_ORDER', '2026-01-02'),
              ('monitor', '监护类', 'LONGTERM_ORDER', '2026-01-01'),
              ('check', '检查类', 'TEMPORARY_ORDER', '2026-01-01'),
              ('evaluation', '评估类', 'LONGTERM_ORDER', '2026-01-01'),
              ('missing', None, 'TEMPORARY_ORDER', '2026-01-01'),
              ('empty', '', 'LONGTERM_ORDER', '2026-01-01'),
              ('new', '新类别', 'LONGTERM_ORDER', '2026-01-01'),
              ('expanded', '护理类', 'LONGTERM_ORDER', '2026-01-01')]
    details, units = [], []
    for i, (did, category, origin, date) in enumerate(fields):
        raw = dict(treatment_name='同名原始医嘱')
        if category is not None:
            raw['treatment_type'] = category
        details.append(dict(id=did, data_type='V_TREATMENT' if did == 'expanded' else 'TREATMENT',
            data_source=origin, visit_date=date, source_order=i, data_json=raw, decode_status='decoded_object'))
        units.append(dict(unit_id='unit-' + did, full_text='合成原文：' + did,
            source=dict(locator=dict(detail_id=did, manifest_sha256='manifest'))))
    return (dict(manifest=dict(version_id='version', parse_run_id='parse', snapshot_sha256='snapshot'),
        units=units, payload=SimpleNamespace(data=details)),
        dict(items=[dict(document_id='structure:one', unit_ids=[u['unit_id'] for u in units])]))


class TargetScope(unittest.TestCase):
    def setUp(self):
        self.cp, self.caps, self.c, self.proposal = inputs()
        self.source = bridge.source_map(self.caps)['TREATMENT']
        self.material, self.directory = material()

    def enumerate(self, selection=None):
        selection = selection or scope.declaration(self.cp, self.caps, self.c['target'], self.proposal)['selection']
        result = snapshots.enumerate_source_rows(self.material, self.directory, dict(selections=[selection]))
        result['sample'] = dict(version_id=self.c['target']['sample_version_ids'][0], encounter_id='synthetic', label='合成样例')
        return result

    def adopt_exclusion(self):
        answer = next(r for r in self.cp['core_rules'] if r['key'] == 'C2')['effective_answer']
        quote = '其他已写明类别不检查。'
        answer['range'] += quote
        self.proposal = scope.proposal(self.cp, self.caps, dict(model_output(self.proposal),
            author_quote=answer['range'], nonmatching_policy='exclude_nonmatching', nonmatching_author_quote=quote))
        self.c['target']['scope_proposal_hash'] = self.proposal['proposal_hash']

    def test_base_source_background_metadata_and_finite_vocabulary(self):
        sources = bridge.source_map(self.caps)
        self.assertFalse(sources['treatment_name']['target_supported'])
        self.assertEqual(self.source['data_types'], ['TREATMENT'])
        self.assertEqual(len(self.source['target_fields']['treatment_type']['known_values']), 8)
        self.assertNotIn('V_TREATMENT', [s['id'] for s in self.caps['sources']])

    def test_same_name_dates_long_temporary_and_missing_execution_stay_distinct(self):
        result = self.enumerate()
        summary = bridge.selection_receipt(result, self.source, scope.declaration(self.cp, self.caps, self.c['target'], self.proposal))
        self.assertEqual([summary[k] for k in ('candidate_count','included_count','excluded_count','unknown_count')], [9,3,3,3])
        self.assertEqual(len(result['objects']), 6)
        self.assertEqual({o['members'][0]['detail_id'] for o in result['objects'].values()},
            {'long-a','long-b','temp-a','missing','empty','new'})
        self.assertEqual({o['source_status'] for o in result['objects'].values()}, {'included','unknown'})
        self.assertTrue(all(o['sources'] and not o['sources'][0]['citation_eligible'] for o in result['objects'].values()))

    def test_preview_compile_and_actual_reader_share_identical_selection_and_locator(self):
        compiled = bridge.compile_bridge(self.cp, self.c, self.caps, name='合成', target_suggestion=self.proposal)
        spec = compiled['candidate']['skill_spec']
        selection = spec['output_schema']['result_contract']['source_rows']['selections'][0]
        declared = scope.declaration(self.cp, self.caps, self.c['target'], self.proposal)
        self.assertEqual(selection, declared['selection'])
        loc = selection['source_locator']
        self.assertTrue(spec['system_prompt'].startswith(declared['prefix']))
        import hashlib
        self.assertEqual(hashlib.sha256(spec['system_prompt'][loc['start']:loc['end']].encode()).hexdigest(), loc['text_hash'])
        self.assertEqual(selection['field_value_sets']['treatment_type']['source_locator'], loc)
        from app.services.per_check_packet_contract import validate_packet_declaration
        from app.services.general_authoring_service import _draft_skill_config
        validate_packet_declaration(dict(runtime_mode=spec['runtime_mode'], execution_protocol=spec['execution_protocol'],
            input_schema=spec['input_schema'], output_schema=spec['output_schema'], logic_notes=spec['system_prompt'],
            bundle_files=spec['bundle_files'], skill_config=_draft_skill_config(compiled['candidate']), evidence_required=True))
        with ExitStack() as stack:
            stack.enter_context(patch('app.services.patient_record_run_context.load_user'))
            stack.enter_context(patch('app.services.patient_record_access.version', return_value=dict(encounter_id='synthetic')))
            stack.enter_context(patch('app.services.patient_record_run_context.authorized_version', return_value=(dict(source_kind='mda_medcase',encounter_id='synthetic'), None)))
            stack.enter_context(patch('app.services.patient_record_runtime_source.snapshot_material', return_value=(self.material,self.directory)))
            stack.enter_context(patch.object(snapshots,'validate_bridge_source_scope'))
            stack.enter_context(patch('app.services.patient_record_report_presentation.record_identity', return_value=dict(label='合成样例')))
            enum = stack.enter_context(patch.object(snapshots,'enumerate_source_rows', wraps=snapshots.enumerate_source_rows))
            bridge.read_sample(None, version_id=self.c['target']['sample_version_ids'][0], source=self.source,
                user_id='u', is_admin=False, selection=selection)
            self.assertEqual(enum.call_args.args[2], dict(selections=[selection]))

    def test_model_can_only_supply_source_field_positive_values_and_verbatim_quote(self):
        output = model_output(self.proposal)
        for change in [dict(source_id='V_TREATMENT'), dict(field_values={'fake':['护理类']}),
                       dict(field_values={'treatment_type':['伪造值']}), dict(author_quote='改写后的原话'),
                       dict(known_values=['护理类']), dict(aliases={}), dict(confirmed=True),
                       dict(source_locator={}), dict(proposal_hash='0'*64), dict(packet_runtime={})]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                scope.proposal(self.cp, self.caps, dict(output, **change))
        for extra in ('field_value_sets','known_values','aliases','confirmed','source_locator'):
            bad=deepcopy(self.c);bad['target'][extra]={}
            with self.subTest(extra=extra), self.assertRaises(ValidationError):
                BridgeConfirmation.model_validate(bad)
        bad=deepcopy(self.c);bad['target']['scope_proposal_hash']='0'*64
        with self.assertRaises(AuthoringFormError):
            bridge.validate_confirmation(self.cp,bad,self.caps,target_suggestion=self.proposal)

    def test_author_vocabulary_capability_and_tampered_proposal_invalidate(self):
        cp, caps = deepcopy(self.cp), deepcopy(self.caps)
        next(r for r in cp['core_rules'] if r['key']=='C2')['effective_answer']['range'] += '修改'
        self.assertIsNone(scope.current(self.proposal,cp,self.caps))
        bridge.source_map(caps)['TREATMENT']['target_fields']['treatment_type']['known_values'].append('新类别')
        self.assertIsNone(scope.current(self.proposal,self.cp,caps))
        self.assertIsNone(scope.current(dict(self.proposal,description='篡改'),self.cp,self.caps))
        with self.assertRaises(AuthoringFormError):
            bridge.compile_bridge(cp,self.c,self.caps,name='x',target_suggestion=self.proposal)

    def test_unsupported_cannot_silently_compile_as_all(self):
        out=dict(status='unsupported',source_id=None,field_values={},author_quote=self.proposal['author_quote'],
            unsupported_conditions=['不同方面要求不同对象范围','数值、时间或对象关系无法选择'],
            nonmatching_policy='retain_unrecognized',nonmatching_author_quote=None)
        p=scope.proposal(self.cp,self.caps,out)
        self.assertEqual(scope.public(p)['status'],'unsupported')
        with self.assertRaises(AuthoringFormError):
            bridge.compile_bridge(self.cp,self.c,self.caps,name='x',target_suggestion=p)

    def test_original_medication_note_can_bind_category_and_bare_unit_cannot(self):
        cp = checkpoint('medication')
        answer = next(r for r in cp['core_rules'] if r['key'] == 'C2')['effective_answer']
        answer.update(range='每一条', unit='每一条', note='住院病历里的抗菌药物医嘱')
        caps = snapshots.authoring_bridge_sources(None, user_id='u', is_admin=False)
        out = dict(status='suggested', source_id='MEDICATION', field_values={},
            author_quote=answer['note'], unsupported_conditions=[], nonmatching_policy='retain_unrecognized',
            nonmatching_author_quote=None, target_class=dict(class_name='抗菌药物', author_quote=answer['note']))
        value = scope.proposal(cp, caps, out)
        self.assertIn('按已确认资料核实“抗菌药物”类别', value['description'])
        self.assertEqual(scope.current(value, cp, caps), value)
        with self.assertRaisesRegex(ValueError, 'target_scope_quote_invalid'):
            scope.proposal(cp, caps, dict(out, author_quote=answer['unit'], target_class=None))

    def test_three_domains_use_the_same_declaration_and_unknown_contract(self):
        from app.services.packet_fact_preparation import selected_fields
        for domain in ('medication','charge','laboratory'):
            cp,caps,c,p=inputs(domain)
            answer = next(r for r in cp['core_rules'] if r['key']=='C2')['effective_answer']
            # Legacy placement of the restriction follows the same path for a
            # finite field as for a supplied material category.
            answer.update(note=answer['range'], range='每一条', unit='每一条')
            p=scope.proposal(cp,caps,model_output(p))
            c['target']['scope_proposal_hash']=p['proposal_hash']
            declared=scope.declaration(cp,caps,c['target'],p)
            values=declared['selection']['field_value_sets']
            self.assertEqual(list(values),[domain+'_category'])
            for raw,expected in [({},'unknown'),({domain+'_category':''},'unknown'),
                    ({domain+'_category':'new'},'unknown'),({domain+'_category':'other'},'excluded'),
                    ({domain+'_category':'selected'},'included')]:
                self.assertEqual(selected_fields(raw,declared['selection'])[0],expected)

    def test_explicit_exclusion_only_removes_verified_nonmatching_values(self):
        self.adopt_exclusion()
        for i, category in enumerate(('其他', '操作类', '转运类', '中医类', None)):
            detail=deepcopy(self.material['payload'].data[0])
            detail.update(id='added-'+str(i),source_order=100+i)
            detail['data_json']['treatment_type']=category
            self.material['payload'].data.append(detail)
            unit=deepcopy(self.material['units'][0]);unit.update(unit_id='added-unit-'+str(i))
            unit['source']['locator']['detail_id']=detail['id']
            self.material['units'].append(unit)
            self.directory['items'][0]['unit_ids'].append(unit['unit_id'])
        # An undecodable row cannot establish exclusion. A decoded original
        # field remains verifiable even when no readable unit was rendered.
        self.material['payload'].data[3]['decode_status']='invalid_json'
        self.material['units']=[u for u in self.material['units'] if u['source']['locator']['detail_id']!='check']
        result=self.enumerate()
        states={d['detail_id']:d['status'] for d in result['decisions']}
        for did in ('long-a','long-b','temp-a'):
            self.assertEqual(states[did],'included')
        for did in ('new','evaluation','added-0','added-1','added-2','added-3','check'):
            self.assertEqual(states[did],'excluded')
        for did in ('missing','empty','added-4','monitor'):
            self.assertEqual(states[did],'unknown')
        original=next(d for d in self.material['payload'].data if d['id']=='check')
        row=next(r for r in result['all_rows'] if r['detail_id']=='check')
        self.assertEqual(original['decode_status'],'decoded_object')
        self.assertEqual(row['raw_fields']['treatment_type'],'检查类')
        self.assertEqual(row['sources'],[])
        self.assertFalse(row['verified'])
        declared=scope.declaration(self.cp,self.caps,self.c['target'],self.proposal)
        self.assertIsNone(declared['selection']['field_value_sets']['treatment_type']['known_values'])
        receipt=bridge.selection_receipt(result,self.source,declared)
        self.assertEqual(receipt['candidate_count'],sum(receipt[k+'_count'] for k in ('included','excluded','unknown')))
        self.assertIn('其他已写明类别不检查；未写明或原文不能核实的保留核对',self.proposal['description'])
        self.assertIn(self.proposal['nonmatching_author_quote'],declared['prefix'])

    def test_explicit_exclusion_requires_one_field_and_verbatim_boundary(self):
        self.adopt_exclusion()
        output=model_output(self.proposal)
        for change in [dict(nonmatching_policy='retain_unrecognized'), dict(nonmatching_author_quote=None),
                       dict(nonmatching_author_quote='   '),dict(nonmatching_author_quote='模型改写的边界'),
                       dict(field_values={}),dict(field_values={'treatment_type':['护理类'],'other_field':['x']}),
                       dict(status='unsupported',source_id=None,field_values={},unsupported_conditions=['不能编译']),
                       dict(author_quote='逐条检查护理医嘱。')]:
            with self.subTest(change=change),self.assertRaises(ValueError):
                scope.proposal(self.cp,self.caps,dict(output,**change))

    def test_exclusion_preview_compile_and_reader_share_declaration(self):
        self.adopt_exclusion()
        self.test_preview_compile_and_actual_reader_share_identical_selection_and_locator()

    def test_policy_or_quote_drift_changes_hash_and_requires_readoption(self):
        self.adopt_exclusion()
        first=deepcopy(self.proposal)
        retained=scope.proposal(self.cp,self.caps,dict(model_output(first),
            nonmatching_policy='retain_unrecognized',nonmatching_author_quote=None))
        alternate=scope.proposal(self.cp,self.caps,dict(model_output(first),
            nonmatching_author_quote='其他已写明类别不检查'))
        for changed in (retained,alternate):
            self.assertNotEqual(first['proposal_hash'],changed['proposal_hash'])
            with self.assertRaises(AuthoringFormError):
                scope.declaration(self.cp,self.caps,self.c['target'],changed)
        self.assertIsNone(scope.current(dict(first,nonmatching_policy='retain_unrecognized'),self.cp,self.caps))

    def test_three_domains_share_explicit_nonmatching_and_unknown_contract(self):
        from app.services.packet_fact_preparation import selected_fields
        for domain in ('medication','charge','laboratory'):
            cp,caps,c,p=inputs(domain)
            answer=next(r for r in cp['core_rules'] if r['key']=='C2')['effective_answer']
            quote='其他已写明类别不检查。';answer['range']+=quote
            p=scope.proposal(cp,caps,dict(model_output(p),author_quote=answer['range'],
                nonmatching_policy='exclude_nonmatching',nonmatching_author_quote=quote))
            c['target']['scope_proposal_hash']=p['proposal_hash']
            selection=scope.declaration(cp,caps,c['target'],p)['selection']
            for value,expected in [(None,'unknown'),('','unknown'),([], 'unknown'),({},'unknown'),
                    ('new','excluded'),('other','excluded'),('selected','included')]:
                with self.subTest(domain=domain,value=value):
                    self.assertEqual(selected_fields({domain+'_category':value},selection)[0],expected)

    def test_default_proposal_read_compile_and_hashes_preserve_prechange_identity(self):
        self.assertNotIn('nonmatching_policy',self.proposal)
        self.assertNotIn('nonmatching_author_quote',self.proposal)
        self.assertEqual(scope.current(self.proposal,self.cp,self.caps),self.proposal)
        self.assertEqual(scope.proposal(self.cp,self.caps,dict(model_output(self.proposal),
            nonmatching_policy='retain_unrecognized',nonmatching_author_quote=None)),self.proposal)
        # Freeze the approved source descriptor used when the four pre-policy
        # hashes below were captured, before the later source-label wording edit.
        historical_caps=deepcopy(self.caps)
        # The capability revisions also changed the descriptor version copied
        # into every source and the narrative scope. Restore its historical identity.
        historical_version='his-inspected-20261116-objext-step1'
        historical_caps['version']=historical_version
        historical_caps['narrative_scope']['version']=historical_version
        # This fixture predates raw and PDF advertisement. Keep every field of
        # the six historical sources so unrelated identity drift still fails.
        historical_caps['sources']=[s for s in historical_caps['sources']
            if s['id'] not in {'raw_explicit_entries','pdf_order_rows','raw_surgery_entries','pdf_diagnosis_entries'}]
        self.assertEqual({s['id'] for s in historical_caps['sources']},
            {'drug_name','MEDICATION','treatment_name','TREATMENT','item_name','CASE_INFO'})
        self.assertEqual(len(historical_caps['sources']),6)
        historical_labels=dict(MEDICATION='用药医嘱（不含按天展开）',TREATMENT='基础医嘱（不含按天展开）')
        for source in historical_caps['sources']:
            source['description_version']=historical_version
            if source['id'] in historical_labels:
                source['label']=historical_labels[source['id']]
        historical_caps['description_sha256']='3bbdf0e32b19d4ed7db4523773dd6b76fe645f78f3bb54c5acb59b5bce4abf2a'
        historical_proposal=scope.proposal(self.cp,historical_caps,model_output(self.proposal))
        historical_confirmation=deepcopy(self.c)
        historical_confirmation['capabilities_hash']=bridge.capabilities_hash(historical_caps)
        historical_confirmation['target']['scope_proposal_hash']=historical_proposal['proposal_hash']
        self.cp['checkpoint_id']='00000000-0000-0000-0000-000000000001'
        historical_confirmation['checkpoint_id']=self.cp['checkpoint_id']
        historical_confirmation['target']['sample_version_ids']=['00000000-0000-0000-0000-000000000002']
        declared=scope.declaration(self.cp,historical_caps,historical_confirmation['target'],historical_proposal)
        compiled=bridge.compile_bridge(self.cp,historical_confirmation,historical_caps,name='frozen-author-scope',target_suggestion=historical_proposal)
        # Captured before this policy extension, using the same fixed checkpoint and sample IDs.
        self.assertEqual(historical_proposal['proposal_hash'],'41f6e8c7a1a7c4bbdbaba25efb40a45340035f9cb3701d48b37bc84fe4b5ceaf')
        self.assertEqual(bridge.digest(declared),'7b3b6d04a42bcbd351393a898fe4cffb71d3242850c2a7ec391c499b9d04dfc3')
        self.assertEqual(bridge.digest(compiled['candidate']),'348747b4331612199851f7fc3632f51592c0a30182bf33dc73235c82d8efec0e')
        self.assertEqual(compiled['generation_key'],'66ce46b0d254c1e336f9a47c7ac1ef40a6bbfb3ecc3d736eb9ed0179b4da86b8')

    def test_new_advice_requires_both_policy_fields_and_legacy_readback_requires_both_absent(self):
        self.assertEqual(scope.current(self.proposal,self.cp,self.caps),self.proposal)
        fields=('nonmatching_policy','nonmatching_author_quote')
        for missing in (fields,fields[:1],fields[1:]):
            output=model_output(self.proposal)
            for key in missing:
                output.pop(key)
            with self.subTest(missing=missing),self.assertRaises(ValidationError):
                scope.TargetScopeOutput.model_validate(output)
            with self.subTest(missing=missing),self.assertRaises(ValueError):
                scope.proposal(self.cp,self.caps,output)
        for key,value in (('nonmatching_policy','retain_unrecognized'),('nonmatching_author_quote',None)):
            with self.subTest(partial_saved=key):
                self.assertIsNone(scope.current(dict(self.proposal,**{key:value}),self.cp,self.caps))

    def test_legacy_serialization_candidate_and_generation_hash_are_frozen(self):
        cp=checkpoint('medication');cp['checkpoint_id']='00000000-0000-0000-0000-000000000001'
        c=confirmation(cp);parsed=BridgeConfirmation.model_validate(c).model_dump(mode='json')
        self.assertEqual(c,parsed)
        result=bridge.compile_bridge(cp,parsed,FIX['capabilities'](),name='frozen-legacy')
        self.assertEqual(bridge.digest(result['candidate']),'e34ae5f100cd9d9fb3584ee351f23be60df919e4a2c69be00bd0150d89c04a9f')
        self.assertEqual(result['generation_key'],'a1826b8b1ba619ca36e765972ea7f5dc0ff456d3323af693f8f787755f0ed1f4')


class TargetScopeLifecycle(unittest.TestCase):
    enumerate = TargetScope.enumerate

    def setUp(self):
        TargetScope.setUp(self)
        self.row=dict(revision=7,form_json=dict(name='合成'),generation_json=dict(runtime_bridge=dict(
            revision=0,receipts={},target_suggestion=deepcopy(self.proposal))))
        self.stack=self.enterContext(ExitStack())
        self.stack.enter_context(patch.object(bridge,'_owned_context',side_effect=lambda *a,**k:(self.row,self.cp,self.caps)))
        self.reader=self.stack.enter_context(patch.object(bridge,'read_sample',side_effect=lambda *a,**k:self.enumerate(k.get('selection'))))
        self.persist=self.stack.enter_context(patch('app.core.database.fetch_one',side_effect=self.write))
        self.call=self.stack.enter_context(patch('app.services.authoring_assist_service._call',side_effect=AssertionError('implicit model call')))
        self.stack.enter_context(patch.object(bridge,'_validate_references',return_value=[]))

    def write(self, conn, sql, params):
        self.row['generation_json']=deepcopy(params[0].obj)
        return self.row

    def test_preview_save_get_receipt_conservation_and_same_request_no_model(self):
        compiled_before=bridge.compile_bridge(self.cp,self.c,self.caps,name='合成',target_suggestion=self.proposal)
        result=bridge.preview(None,form_draft_id='form',payload=dict(expected_revision=7,confirmation=self.c),user_id='u')
        self.assertEqual([result[k] for k in ('candidate_count','included_count','excluded_count','unknown_count','object_count')],[9,3,3,3,6])
        self.assertEqual({s['status'] for s in result['selection_samples']},{'included','excluded','unknown'})
        self.assertTrue(all(s['sources'] and s['reason'] for s in result['selection_samples']))
        payload=dict(expected_revision=7,expected_bridge_revision=0,request_id=str(uuid4()),confirmation=self.c)
        bridge.save_bridge(None,form_draft_id='form',payload=payload,user_id='u')
        bridge.save_bridge(None,form_draft_id='form',payload=payload,user_id='u')
        state=bridge._state(self.row)
        self.assertEqual(state['target_suggestion'],self.proposal)
        self.assertEqual(scope.current(state['target_suggestion'],self.cp,self.caps),self.proposal)
        self.assertEqual(bridge.compile_bridge(self.cp,state['confirmation'],self.caps,name='合成',
            target_suggestion=state['target_suggestion']),compiled_before)
        receipt=state['samples'][0]
        self.assertIn('manifest_sha256',receipt['identity'])
        self.assertIn('snapshot_sha256',receipt['identity'])
        self.assertEqual(receipt['selection']['candidate_count'],9)
        self.assertEqual(len(receipt['selection']['decisions_hash']),64)
        self.assertEqual(self.persist.call_count,1)
        self.assertTrue(bridge.get_bridge(None,form_draft_id='form',user_id='u')['confirmation_current'])
        self.call.assert_not_called()
        self.material['payload'].data[0]['data_json']['treatment_type']='监护类'
        stale=bridge.get_bridge(None,form_draft_id='form',user_id='u')
        self.assertFalse(stale['confirmation_current'])
        self.assertEqual(stale['stale_reason'],'bridge_sample_changed')
        with self.assertRaises(AuthoringFormError):
            bridge.save_bridge(None,form_draft_id='form',payload=payload,user_id='u')

    def test_explicit_suggestion_reuses_binding_and_requests_one_attempt_without_patient_data(self):
        self.row['generation_json']['runtime_bridge'].pop('target_suggestion')
        output=model_output(self.proposal)
        self.call.side_effect=None;self.call.return_value=(output,None)
        payload=dict(expected_revision=7,expected_bridge_revision=0,request_id=str(uuid4()))
        first=bridge.suggest_bridge_targets(None,form_draft_id='form',payload=payload,user_id='u')
        second=bridge.suggest_bridge_targets(None,form_draft_id='form',payload=payload,user_id='u')
        self.assertEqual(first['target_scope_proposal'],second['target_scope_proposal'])
        self.assertEqual(self.call.call_count,1)
        self.assertEqual(self.call.call_args.kwargs['format_attempts'],1)
        self.assertEqual(self.call.call_args.kwargs['max_attempts'],1)
        context=self.call.call_args.args[2]
        self.assertEqual(set(context),{'instruction','C2','context','allowed_sources','classification_sources','response_json_schema'})
        self.assertEqual(context['classification_sources'],['drug_name','MEDICATION'])
        self.assertEqual(context['allowed_sources'],scope.vocabulary(self.caps))
        self.assertEqual(set(context['context']),{'C1','C5','C6'})
        self.reader.assert_not_called()

    def test_new_save_request_cannot_replace_same_scope_changed_sample_receipt(self):
        payload=dict(expected_revision=7,expected_bridge_revision=0,request_id=str(uuid4()),confirmation=self.c)
        bridge.save_bridge(None,form_draft_id='form',payload=payload,user_id='u')
        frozen=deepcopy(bridge._state(self.row)['samples'])
        self.material['payload'].data[0]['data_json']['treatment_type']='监护类'
        self.assertFalse(bridge.get_bridge(None,form_draft_id='form',user_id='u')['confirmation_current'])
        payload.update(request_id=str(uuid4()),expected_bridge_revision=bridge._state(self.row)['revision'])
        with self.assertRaises(AuthoringFormError) as error:
            bridge.save_bridge(None,form_draft_id='form',payload=payload,user_id='u')
        self.assertEqual(error.exception.code,'bridge_sample_changed')
        self.assertEqual(bridge._state(self.row)['samples'],frozen)
        self.call.assert_not_called()

    def test_sample_replacement_and_addition_work_without_washing_seen_versions(self):
        payload=dict(expected_revision=7,expected_bridge_revision=0,request_id=str(uuid4()),confirmation=deepcopy(self.c))
        bridge.save_bridge(None,form_draft_id='form',payload=payload,user_id='u')
        first=self.c['target']['sample_version_ids'][0];second=str(uuid4())
        # Adding an unchanged sample preserves the original anchor.
        payload['confirmation']['target']['sample_version_ids']=[first,second]
        payload.update(expected_bridge_revision=bridge._state(self.row)['revision'],request_id=str(uuid4()))
        bridge.save_bridge(None,form_draft_id='form',payload=payload,user_id='u')
        self.material['payload'].data[0]['data_json']['treatment_type']='监护类'
        # A genuinely new version replaces the changed one; removed versions
        # are not read just to validate the current selection.
        third=str(uuid4());payload['confirmation']['target']['sample_version_ids']=[third]
        payload.update(expected_bridge_revision=bridge._state(self.row)['revision'],request_id=str(uuid4()))
        self.reader.reset_mock()
        bridge.save_bridge(None,form_draft_id='form',payload=payload,user_id='u')
        self.assertEqual({c.kwargs['version_id'] for c in self.reader.call_args_list},{third})
        self.assertEqual({r['version_id'] for r in bridge._state(self.row)['last_author_scope_samples']['samples']},{first,second,third})
        payload['confirmation']['target']['sample_version_ids']=[first]
        payload.update(expected_bridge_revision=bridge._state(self.row)['revision'],request_id=str(uuid4()))
        with self.assertRaises(AuthoringFormError) as error:
            bridge.save_bridge(None,form_draft_id='form',payload=payload,user_id='u')
        self.assertEqual(error.exception.code,'bridge_sample_changed')

    def test_incomplete_save_cannot_wash_last_scope_receipt(self):
        payload=dict(expected_revision=7,expected_bridge_revision=0,request_id=str(uuid4()),confirmation=deepcopy(self.c))
        bridge.save_bridge(None,form_draft_id='form',payload=payload,user_id='u')
        frozen=deepcopy(bridge._state(self.row)['last_author_scope_samples'])
        incomplete=deepcopy(payload);incomplete['confirmation']['target'].update(mode=None,sample_version_ids=[])
        incomplete['confirmation']['target'].pop('scope_proposal_hash')
        incomplete.update(expected_bridge_revision=bridge._state(self.row)['revision'],request_id=str(uuid4()))
        bridge.save_bridge(None,form_draft_id='form',payload=incomplete,user_id='u')
        self.assertEqual(bridge._state(self.row)['last_author_scope_samples'],frozen)
        self.material['payload'].data[0]['data_json']['treatment_type']='监护类'
        payload.update(expected_bridge_revision=bridge._state(self.row)['revision'],request_id=str(uuid4()))
        with self.assertRaises(AuthoringFormError):
            bridge.save_bridge(None,form_draft_id='form',payload=payload,user_id='u')

    def test_legacy_modes_cannot_bypass_new_save_or_new_generation(self):
        for mode in ('all','exact_names'):
            for suggestion in (self.proposal,None,scope.proposal(self.cp,self.caps,dict(status='unsupported',source_id=None,
                    field_values={},author_quote=self.proposal['author_quote'],unsupported_conditions=['不能编译'],
                    nonmatching_policy='retain_unrecognized',nonmatching_author_quote=None))):
                with self.subTest(mode=mode,proposal=suggestion):
                    c=deepcopy(self.c);c['target'].update(mode=mode,exact_names=['同名原始医嘱'] if mode=='exact_names' else [])
                    c['target'].pop('scope_proposal_hash')
                    state=dict(revision=0,receipts={},target_suggestion=suggestion)
                    self.row['generation_json']=dict(runtime_bridge=state)
                    with self.assertRaises(AuthoringFormError) as error:
                        bridge.save_bridge(None,form_draft_id='form',payload=dict(expected_revision=7,
                            expected_bridge_revision=0,request_id=str(uuid4()),confirmation=c),user_id='u')
                    self.assertEqual(error.exception.code,'bridge_target_scope_required')
                    samples=bridge.validate_samples(None,c,self.caps,user_id='u',is_admin=False)
                    state.update(confirmation=c,confirmation_hash=bridge.digest(bridge.effective_confirmation(c,self.cp)),
                        checkpoint_hash=bridge.effective_checkpoint_hash(self.cp),samples=samples)
                    with self.assertRaises(AuthoringFormError) as error:
                        bridge.prepare_bridge(None,form_draft_id='form',expected_revision=7,user_id='u')
                    self.assertEqual(error.exception.code,'bridge_target_scope_required')
                    compiled=bridge.compile_bridge(self.cp,c,self.caps,name='历史')
                    g=dict(bridge_version=bridge.VERSION,generation_key=compiled['generation_key'],started=False,
                        checkpoint_hash=compiled['checkpoint_hash'],confirmation_hash=state['confirmation_hash'],
                        confirmation=c,samples=samples,capabilities_hash=bridge.capabilities_hash(self.caps),
                        prepared_hash='legacy-prepared',checks_review_hash='legacy-review',candidate=compiled['candidate'])
                    self.row['generation_json']['generations']=[g]
                    with self.assertRaises(AuthoringFormError) as error:
                        bridge.generate_bridge(None,form_draft_id='form',expected_revision=7,
                            prepared_hash='legacy-prepared',checks_review_hash='legacy-review',user_id='u')
                    self.assertEqual(error.exception.code,'bridge_target_scope_required')
                    # Existing started receipts remain recoverable and idempotent.
                    g['started']=True
                    with patch('app.services.authoring_form_compile_service._result',return_value={'historical':True}), \
                            patch('app.services.authoring_form_compile_service.project_generation',return_value={}), \
                            patch.object(bridge,'trial_result',side_effect=lambda result,**kw:result):
                        bridge.prepare_bridge(None,form_draft_id='form',expected_revision=7,user_id='u')
                        self.assertEqual(bridge.generate_bridge(None,form_draft_id='form',expected_revision=7,
                            prepared_hash='legacy-prepared',checks_review_hash='legacy-review',user_id='u'),{'historical':True})
        self.call.assert_not_called()

    def test_http_target_action_is_allowed_and_server_metadata_is_not_writable(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user, get_db
        from app.api.v1.general_authoring import router
        from app.schemas.auth import CurrentUser
        from app.services import authoring_form_service as forms
        self.row['form_json']['authoring_questions']=dict(schema_version='authoring_questions/v3')
        app=FastAPI();app.include_router(router,prefix='/api/v1')
        app.dependency_overrides[get_db]=lambda:None
        app.dependency_overrides[get_current_user]=lambda:CurrentUser('u','member','synthetic','synthetic','standard')
        path='/api/v1/general-authoring/forms/'+str(uuid4())+'/bridge'
        request=dict(expected_revision=7,expected_bridge_revision=0,request_id=str(uuid4()))
        with patch.object(forms,'_owned',return_value=self.row),TestClient(app) as client:
            response=client.post(path+'/target-suggestions',json=request)
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()['data']['target_scope_proposal']['status'],'suggested')
            invalid=client.post(path+'/target-suggestions',json=dict(request,known_values=['forged']))
            self.assertEqual(invalid.status_code,422,invalid.text)
            preview=client.post(path+'/preview',json=dict(expected_revision=7,confirmation=self.c))
            self.assertEqual(preview.status_code,200,preview.text)
            self.assertEqual(preview.json()['data']['candidate_count'],9)
        self.call.assert_not_called()

    def test_prepare_generate_source_validation_use_frozen_proposal_receipts_no_model(self):
        payload=dict(expected_revision=7,expected_bridge_revision=0,request_id=str(uuid4()),confirmation=self.c)
        bridge.save_bridge(None,form_draft_id='form',payload=payload,user_id='u')
        state=bridge._state(self.row)
        compiled=bridge.compile_bridge(self.cp,self.c,self.caps,name='合成',target_suggestion=self.proposal)
        from app.services.authoring_form_assembler import form_candidate_hash
        source=dict(form_draft_id='form',confirmed=True,candidate_hash=form_candidate_hash(compiled['candidate']),runtime_bridge=dict(
            schema_version=bridge.VERSION,generation_key=compiled['generation_key']))
        g=dict(bridge_version=bridge.VERSION,generation_key=compiled['generation_key'],started=True,
            checkpoint_hash=compiled['checkpoint_hash'],confirmation_hash=state['confirmation_hash'],confirmation=self.c,
            target_suggestion=self.proposal,samples=state['samples'],capabilities_hash=bridge.capabilities_hash(self.caps),
            prepared_hash='prepared',checks_review_hash='reviewed',candidate=compiled['candidate'],bridge_source=source)
        self.row['generation_json']['generations']=[g]
        with patch('app.services.authoring_form_compile_service._result',return_value={'sentinel':True}), \
                patch('app.services.authoring_form_compile_service.project_generation',return_value={}), \
                patch.object(bridge,'trial_result',side_effect=lambda result,**kw:result):
            bridge.prepare_bridge(None,form_draft_id='form',expected_revision=7,user_id='u')
            self.assertEqual(bridge.generate_bridge(None,form_draft_id='form',expected_revision=7,
                prepared_hash='prepared',checks_review_hash='reviewed',user_id='u'),{'sentinel':True})
            bridge.validate_bridge_source(None,source,'u')
            self.material['payload'].data[0]['data_json']['treatment_type']='监护类'
            for action in [lambda:bridge.prepare_bridge(None,form_draft_id='form',expected_revision=7,user_id='u'),
                    lambda:bridge.generate_bridge(None,form_draft_id='form',expected_revision=7,
                        prepared_hash='prepared',checks_review_hash='reviewed',user_id='u'),
                    lambda:bridge.validate_bridge_source(None,source,'u')]:
                with self.assertRaises(AuthoringFormError):action()
        self.call.assert_not_called()


class TargetScopeClientTests(unittest.TestCase):
    def setUp(self):
        from tests.unit.test_authoring_review_format_retry_r2 import ReviewHTTPAttemptTests
        ReviewHTTPAttemptTests.setUp(self)

    def test_real_creation_client_accepts_target_schema_with_one_offline_http_request(self):
        from tests.unit.test_authoring_review_format_retry_r2 import ReviewHTTPAttemptTests
        import json
        cp,caps,c,p=inputs()
        output=model_output(p)
        client,requests,audit=ReviewHTTPAttemptTests.client(self,output)
        result=scope.make_suggestion(object(),cp,caps,user_id='u',llm_client=client)
        self.assertEqual(result,p)
        self.assertEqual(len(requests),1)
        payload=json.loads(requests[0].content)
        tool=payload['tools'][-1]['function']
        self.assertEqual(tool['name'],'submit_target_scope_v1')
        self.assertEqual(set(tool['parameters']['properties']),set(scope.TargetScopeOutput.model_fields))
        self.assertNotIn('display_name',tool['parameters']['properties'])
        context=json.loads(payload['messages'][1]['content'])['context']
        self.assertEqual(context['C2'],bridge.core_answers(cp)['C2'])
        for schema in (tool['parameters'],context['response_json_schema']):
            self.assertTrue({'nonmatching_policy','nonmatching_author_quote'} <= set(schema['required']))
        self.assertEqual(audit.call_count,1)

    def test_outbound_instruction_states_exact_root_and_contiguous_single_field_quote(self):
        from tests.unit.test_authoring_review_format_retry_r2 import ReviewHTTPAttemptTests
        import json
        cp,caps,c,p=inputs()
        client,requests,audit=ReviewHTTPAttemptTests.client(self,model_output(p))
        scope.make_suggestion(object(),cp,caps,user_id='u',llm_client=client)
        context=json.loads(json.loads(requests[0].content)['messages'][1]['content'])['context']
        instruction=context['instruction']
        self.assertIn('根对象',instruction)
        self.assertIn('额外字段',instruction)
        for field in scope.TargetScopeOutput.model_fields:
            self.assertIn(field,instruction)
        self.assertIn('C2.range、C2.unit、C2.note单个字段中的一段连续原文',instruction)
        self.assertIn('不得拼接',instruction)
        self.assertIn('JSON null',instruction)
        self.assertEqual(context['C2'],bridge.core_answers(cp)['C2'])

    def test_extra_fields_do_not_change_authority_and_invalid_bindings_still_fail_without_retry(self):
        from tests.unit.test_authoring_review_format_retry_r2 import ReviewHTTPAttemptTests
        for domain in ('medication','charge','laboratory'):
            cp,caps,c,p=inputs(domain)
            answer=next(row for row in cp['core_rules'] if row['key']=='C2')['effective_answer']
            answer['unit']='合成逐条记录单位。'
            output=model_output(p)
            with self.subTest(domain=domain,code='extra_ignored'):
                client,requests,audit=ReviewHTTPAttemptTests.client(self,dict(output,reason='模型额外说明'))
                with self.assertLogs('app.llm.client','WARNING') as captured:
                    actual=scope.make_suggestion(object(),cp,caps,user_id='u',llm_client=client)
                self.assertEqual(actual,scope.proposal(cp,caps,output))
                self.assertEqual(len(requests),1)
                self.assertEqual(audit.call_count,1)
                self.assertIn('extra_fields_discarded',' '.join(captured.output))
                self.assertNotIn('模型额外说明',' '.join(captured.output))
            cases=[(dict(output,source_id='foreign',reason='模型额外说明'),'target_scope_source_invalid'),
                   (dict(output,author_quote=answer['unit']+answer['range']),'target_scope_quote_invalid'),
                   (dict(output,nonmatching_author_quote=answer['range']),'target_scope_nonmatching_policy_invalid'),
                   (dict(output,status='unsupported',source_id=None,field_values={},unsupported_conditions=['合成缺口'],
                         author_quote=answer['unit']+answer['range']),'target_scope_quote_invalid')]
            for reply,code in cases:
                client,requests,audit=ReviewHTTPAttemptTests.client(self,reply)
                with self.subTest(domain=domain,code=code), \
                        patch('app.services.authoring_assist_service.logger.warning'), \
                        patch('app.llm.client.logging.getLogger'), \
                        self.assertRaisesRegex(ValueError,code):
                    scope.make_suggestion(object(),cp,caps,user_id='u',llm_client=client)
                self.assertEqual(len(requests),1)
                self.assertEqual(audit.call_count,1)

    def test_real_client_missing_policy_or_quote_fails_without_another_request(self):
        from tests.unit.test_authoring_review_format_retry_r2 import ReviewHTTPAttemptTests
        for missing in (('nonmatching_policy',),('nonmatching_author_quote',),
                        ('nonmatching_policy','nonmatching_author_quote')):
            cp,caps,c,p=inputs();output=model_output(p)
            for key in missing:
                output.pop(key)
            client,requests,audit=ReviewHTTPAttemptTests.client(self,output)
            with self.subTest(missing=missing),patch('app.services.authoring_assist_service.logger.warning'),self.assertRaisesRegex(ValueError,'target_scope_suggestion_failed'):
                scope.make_suggestion(object(),cp,caps,user_id='u',llm_client=client)
            self.assertEqual(len(requests),1)
            self.assertEqual(audit.call_count,1)

    def test_real_client_three_domains_preserve_explicit_exclusion_and_verbatim_quote(self):
        from tests.unit.test_authoring_review_format_retry_r2 import ReviewHTTPAttemptTests
        for domain in ('medication','charge','laboratory'):
            cp,caps,c,p=inputs(domain)
            answer=next(row for row in cp['core_rules'] if row['key']=='C2')['effective_answer']
            quote='其他已写明类别一律不检查。';answer['range']+=quote
            output=dict(model_output(p),author_quote=answer['range'],
                nonmatching_policy='exclude_nonmatching',nonmatching_author_quote=quote)
            client,requests,audit=ReviewHTTPAttemptTests.client(self,output)
            actual=scope.make_suggestion(object(),cp,caps,user_id='u',llm_client=client)
            with self.subTest(domain=domain):
                self.assertEqual(actual['nonmatching_policy'],'exclude_nonmatching')
                self.assertEqual(actual['nonmatching_author_quote'],quote)
                c['target']['scope_proposal_hash']=actual['proposal_hash']
                selection=scope.declaration(cp,caps,c['target'],actual)['selection']
                self.assertIsNone(selection['field_value_sets'][domain+'_category']['known_values'])
                self.assertEqual(len(requests),1)
                self.assertEqual(audit.call_count,1)
