"""Offline author-confirmed material contracts; synthetic adapters grant no production provider."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from app.services import authoring_material_preparation as owner, authoring_runtime_bridge as bridge
from app.schemas.authoring_form import BridgeConfirmation, SuggestBridgeMaterialsRequest
from app.services.authoring_form_service import AuthoringFormError
from tests.unit.test_authoring_runtime_bridge import checkpoint, confirmation, FIX
from tests.unit.test_authoring_reference_scope import proposal_fixture


def fixture(domain='medication'):
    cp=checkpoint('laboratory' if domain=='laboratory' else 'medication')
    caps=FIX['capabilities']()
    sid='orders' if domain=='medication' else 'results' if domain=='laboratory' else 'charges'
    if domain=='charge':
        caps['sources'].append(dict(id=sid,label='合成收费记录',data_types=['SYNTHETIC_CHARGE'],name_field='charge_name',object_unit='source_row',unit_label='原始收费条目'))
    source=next(s for s in caps['sources'] if s['id']==sid); name=source['name_field']
    capabilities=dict(identity_fields=[name,'route'], source_lookup=dict(tool_name='read_drug_label',
        field_bindings=dict(name=name,route='route'), sections=['合成类别原文'],context_fields=[]))
    caps['material_preparation']=dict(schema_version='synthetic/v1',sources={sid:capabilities})
    text='合成甲类以资料原文明确类别为准。'
    standard=next(r for r in cp['core_rules'] if r['key']=='C3')['effective_answer']['standards'][0]
    standard.update(method=text,file_ids=['f'],mode='reference')
    cp['reference_bindings']=[dict(file_id='f',document_id='d',name='合成资料')]
    c=confirmation(cp,'laboratory' if domain=='laboratory' else 'medication')
    c.update(capabilities_hash=bridge.capabilities_hash(caps),background_source_ids=[sid],target=dict(source_id=sid,mode='all',exact_names=[],sample_version_ids=[]))
    refs=proposal_fixture();eid=refs['entries'][0]['id']
    c['reference_scope']=dict(proposal_hash=refs['proposal_hash'],selected_ids=[eid],by_aspect={'aspect:0':[eid],'aspect:1':[]})
    quote=dict(key='C3.aspect:0.method',quote=text)
    raw=dict(items=[dict(kind='classification',definition_quote=quote,aspect_ids=['aspect:0'],
        source_ids=[sid],class_name='合成甲类',guideline_ids=[eid])],gaps=[])
    catalog=owner.catalog(cp,caps,c,refs)
    validated=owner.validate_output(catalog,raw)
    saved=dict(schema_version=owner.ALGORITHM,catalog_hash=catalog['catalog_hash'],**validated,model_calls=1)
    saved['hash']=owner.digest(saved)
    return cp,caps,c,refs,raw,catalog,saved


class MaterialContractTests(unittest.TestCase):
    def test_no_guideline_author_definition_compiles_only_as_exact_aspect_rule(self):
        for domain in ('charge','laboratory'):
            with self.subTest(domain=domain):
                cp,caps,c,_,raw,_,_=fixture(domain)
                c.pop('reference_scope')
                c['background_source_ids']=[]
                cp['reference_bindings']=[]
                standard=next(r for r in cp['core_rules'] if r['key']=='C3')['effective_answer']['standards'][0]
                text='合成甲类指原始记录中明示甲类别的条目，测试项目除外。'
                standard.update(mode='manual',file_ids=[],method=text)
                caps['material_preparation']['sources']={}
                c['capabilities_hash']=bridge.capabilities_hash(caps)
                raw['items'][0].update(definition_basis='author_definition',guideline_ids=[],
                    definition_quote=dict(key='C3.aspect:0.method',quote=text))
                catalogue=owner.catalog(cp,caps,c)
                validated=owner.validate_output(catalogue,raw,manual=True)
                item=validated['items'][0]
                c['material_selection']=dict(proposal_hash='0'*64,selected_ids=[item['id']])
                spec=bridge.compile_bridge(cp,c,caps,name='仅作者定义',material_items=[item])['candidate']['skill_spec']
                checks=spec['output_schema']['result_contract']['checks']
                rule=next(r for r in spec['local_rules'] if r['text']==text
                    and r['rule_id'] in checks[0]['local_rule_ids'] and r['label'].startswith('已确认的类别定义，仅用于'))
                self.assertIn(item['source_labels'][0],rule['label'])
                self.assertEqual(rule['check_ids'],[checks[0]['check_id']])
                self.assertIn(rule['rule_id'],spec['judgement_policy']['checks'][checks[0]['check_id']]['rule_refs'])
                self.assertNotIn(rule['rule_id'],checks[1]['local_rule_ids'])
                self.assertEqual(spec['tool_runtime_tools'],[])
                self.assertNotIn('classifications',spec['material_plan']['fact_preparation'])
                self.assertEqual(spec['material_plan']['fact_preparation']['source_sets'],[])
                self.assertEqual(checks[0]['references'],[])
                self.assertNotIn('exact_names',spec['output_schema']['result_contract']['source_rows']['selections'][0])
                loc=rule['source_locator']
                self.assertEqual(spec['system_prompt'][loc['start']:loc['end']],text)
                for field,value in [('aspect_ids',['aspect:1']),('source_ids',['forged']),
                    ('definition_quote',dict(key='C3.aspect:0.method',quote='合成甲类指伪造记录'))]:
                    issues=[]
                    changed=dict(raw['items'][0],**{field:value})
                    result=owner.validate_output(catalogue,dict(items=[changed],gaps=[]),manual=True,issues=issues)
                    self.assertEqual(result['items'],[])
                    self.assertTrue(issues)

    def test_present_bindings_disallow_other_definition_basis_even_without_entries(self):
        cp,caps,c,refs,raw,_,_=fixture()
        c.pop('reference_scope')
        catalogue=owner.catalog(cp,caps,c,refs)
        self.assertEqual(catalogue['guidelines'],[])
        for basis in ('author_definition','drug_label'):
            changed=dict(raw['items'][0],definition_basis=basis,guideline_ids=[])
            self.assertEqual(owner.validate_output(catalogue,dict(items=[changed],gaps=[]),manual=True)['items'],[])

    def test_no_guideline_background_lookup_requires_a_confirmed_background_source(self):
        cp,caps,c,_,raw,_,_=fixture()
        cp['reference_bindings']=[]
        c.pop('reference_scope')
        raw['items'][0].update(definition_basis='drug_label',guideline_ids=[])
        catalogue=owner.catalog(cp,caps,c)
        item=owner.validate_output(catalogue,raw,manual=True)['items'][0]
        self.assertNotIn('purpose',item)
        self.assertEqual(item['binding']['source_lookup']['tool_name'],'read_drug_label')
        self.assertEqual(item['binding']['guideline_locators'],[])
        only_target=owner.catalog(cp,caps,dict(c,background_source_ids=[]))
        self.assertEqual(owner.validate_output(only_target,raw,manual=True)['items'],[])
        caps['material_preparation']['sources']['orders']['source_lookup']['tool_name']='unsupported'
        unsupported=owner.catalog(cp,caps,c)
        self.assertEqual(owner.validate_output(unsupported,raw,manual=True)['items'],[])

    def test_material_dto_keeps_legacy_manual_and_model_dump_and_runtime_enforces_basis(self):
        from app.schemas.authoring_assist import MaterialSuggestionOutput
        from app.services.packet_fact_preparation import Classification
        from app.services.general_authoring_service import _draft_skill_config
        from app.services.per_check_packet_contract import validate_packet_declaration
        cp,caps,c,refs,raw,_,saved=fixture()
        dto=SuggestBridgeMaterialsRequest.model_validate(dict(expected_revision=3,expected_bridge_revision=0,
            request_id=str(uuid4()),confirmation=c,manual_item=raw['items'][0])).model_dump(mode='json')
        self.assertEqual(dto['manual_item'],MaterialSuggestionOutput.model_validate(raw).model_dump(mode='json')['items'][0])
        with self.assertRaises(ValueError):
            MaterialSuggestionOutput.model_validate(dict(items=[dict(raw['items'][0],definition_basis='drug_label')],gaps=[]))
        c['material_selection']=dict(proposal_hash=saved['hash'],selected_ids=[saved['items'][0]['id']])
        candidate=bridge.compile_bridge(cp,c,caps,name='合成',
            reference_scopes={'aspect:0':{'f':refs['entries'][0]['scope']},'aspect:1':{}},
            material_items=saved['items'])['candidate']
        spec=candidate['skill_spec']
        entry=spec['material_plan']['fact_preparation']['classifications'][0]
        self.assertNotIn('definition_basis',Classification.model_validate(entry).model_dump())
        with self.assertRaises(ValueError):
            Classification.model_validate(dict(entry,guideline_locators=[]))
        with self.assertRaises(ValueError):
            Classification.model_validate(dict(entry,definition_basis='drug_label'))
        entry.update(definition_basis='drug_label',guideline_locators=[])
        self.assertEqual(Classification.model_validate(entry).model_dump()['definition_basis'],'drug_label')
        with self.assertRaisesRegex(ValueError,'classification_definition_basis_invalid'):
            validate_packet_declaration(dict(runtime_mode=spec['runtime_mode'],execution_protocol=spec['execution_protocol'],
                input_schema=spec['input_schema'],output_schema=spec['output_schema'],logic_notes=spec['system_prompt'],
                bundle_files=spec['bundle_files'],tool_runtime_tools=spec['tool_runtime_tools'],
                skill_config=_draft_skill_config(candidate),evidence_required=True))

    def test_author_scope_and_material_classification_compile_and_freeze_together(self):
        from app.services import authoring_target_scope as scope
        from app.services.general_authoring_service import _draft_skill_config
        from app.services.packet_v2_contract import bound_content
        from app.services.per_check_packet_contract import freeze_packet_version
        from tests.support import packet_v2 as samples
        for domain in ('medication', 'charge', 'laboratory'):
            with self.subTest(domain=domain):
                cp,caps,c,refs,raw,_,_=fixture(domain)
                source=next(s for s in caps['sources'] if s['id']==c['target']['source_id'])
                source['target_fields']={'source_kind':dict(label='来源类别',known_values=['甲','乙'])}
                c['capabilities_hash']=bridge.capabilities_hash(caps)
                answer=next(r for r in cp['core_rules'] if r['key']=='C2')['effective_answer']
                answer['range']='逐条检查来源类别甲。'
                proposal=scope.proposal(cp,caps,dict(status='suggested',source_id=source['id'],
                    field_values={'source_kind':['甲']},author_quote=answer['range'],unsupported_conditions=[],
                    nonmatching_policy='retain_unrecognized',nonmatching_author_quote=None))
                c['target'].update(mode='author_scope',scope_proposal_hash=proposal['proposal_hash'],
                    sample_version_ids=[str(uuid4())])
                catalog=owner.catalog(cp,caps,c,refs)
                saved=dict(schema_version=owner.ALGORITHM,catalog_hash=catalog['catalog_hash'],
                    **owner.validate_output(catalog,raw),model_calls=1)
                saved['hash']=owner.digest(saved)
                c['material_selection']=dict(proposal_hash=saved['hash'],selected_ids=[i['id'] for i in saved['items']])
                items=owner.resolve(saved,catalog,c['material_selection'])
                compiled=bridge.compile_bridge(cp,c,caps,name='共同范围与类别声明',material_items=items,
                    target_suggestion=proposal,reference_scopes={'aspect:0':{'f':refs['entries'][0]['scope']},'aspect:1':{}})
                spec=compiled['candidate']['skill_spec']
                selection=spec['output_schema']['result_contract']['source_rows']['selections'][0]
                classifications=spec['material_plan']['fact_preparation']['classifications']
                self.assertEqual(selection,scope.declaration(cp,caps,c['target'],proposal)['selection'])
                self.assertEqual(classifications[0]['class_name'],raw['items'][0]['class_name'])
                # Both declarations must still point at their own exact text after
                # the author-scope prefix is prepended to the shared rules file.
                for loc in [selection['source_locator'],selection['field_value_sets']['source_kind']['source_locator'],
                        classifications[0]['source_locator'],*[r['source_locator'] for r in spec['local_rules']]]:
                    text=spec['system_prompt'][loc['start']:loc['end']]
                    self.assertEqual(owner.text_hash(text),loc['text_hash'])
                v=dict(skill_id='synthetic-skill',skill_version_id='synthetic-version',
                    runtime_mode=spec['runtime_mode'],execution_protocol=spec['execution_protocol'],
                    input_schema=spec['input_schema'],output_schema=spec['output_schema'],logic_notes=spec['system_prompt'],
                    bundle_files=spec['bundle_files'],tool_runtime_tools=spec['tool_runtime_tools'],
                    skill_config=_draft_skill_config(compiled['candidate']),evidence_required=True)
                projection=dict(schema_version='source-fields/v1',description_sha256='a'*64,
                    bindings={source['data_types'][0]:{'data_source':dict(container='envelope',field='data_source')}})
                baseline=samples.frozen()
                with patch('app.services.patient_record_snapshots.source_field_projection',return_value=projection):
                    frozen=freeze_packet_version(v,run_id='synthetic-run',content_hash='synthetic-content',
                        references=[dict(doc_id='d')],route_identity=dict(baseline['route_identity'],
                            capacity_contract=baseline['capacity_contract']))
                self.assertEqual(frozen['classification_request_contract'],'class-name-with-author-context/v2')
                self.assertEqual(frozen['source_field_projection'],projection)
                bound=bound_content(frozen)
                self.assertEqual(bound['classification_request_contract'],frozen['classification_request_contract'])
                self.assertEqual(bound['source_field_projection'],projection)

    def test_different_classes_share_one_exact_author_quote_through_resolve_and_compile(self):
        text='合成甲类含复方成分时仍计入，明确例外除外；合成乙类仅在条件乙满足时计入。'
        for domain in ('medication','charge','laboratory'):
            with self.subTest(domain=domain):
                cp,caps,c,refs,raw,_,_=fixture(domain)
                cp['core_rules'][2]['effective_answer']['standards'][0]['method']=text
                raw['items'][0]['definition_quote']['quote']=text
                second=deepcopy(raw['items'][0]);second['class_name']='合成乙类'
                raw['items'].append(second)
                catalog=owner.catalog(cp,caps,c,refs)
                validated=owner.validate_output(catalog,raw)
                self.assertEqual(validated['gaps'],[]);self.assertEqual(len(validated['items']),2)
                saved=dict(schema_version=owner.ALGORITHM,catalog_hash=catalog['catalog_hash'],**validated,model_calls=1)
                saved['hash']=owner.digest(saved)
                choice=dict(proposal_hash=saved['hash'],selected_ids=[i['id'] for i in saved['items']])
                c['material_selection']=choice
                items=owner.resolve(saved,catalog,choice)
                self.assertEqual(owner.public(saved,catalog)['status'],'suggested')
                compiled=bridge.compile_bridge(cp,c,caps,name='共享作者原句',
                    reference_scopes={'aspect:0':{'f':refs['entries'][0]['scope']},'aspect:1':{}},material_items=items)
                spec=compiled['candidate']['skill_spec']
                classes=spec['material_plan']['fact_preparation']['classifications']
                self.assertEqual([d['class_name'] for d in classes],['合成甲类','合成乙类'])
                self.assertEqual([d['definition'] for d in classes],[text,text])
                self.assertEqual(classes[0]['source_locator']['text_hash'],classes[1]['source_locator']['text_hash'])
                for d in classes:
                    loc=d['source_locator']
                    original=spec['system_prompt'] if loc['path']=='logic_notes' else next(
                        f['content'] for f in spec['bundle_files'] if f['path']==loc['path'])
                    self.assertEqual(original[loc['start']:loc['end']],text)
                    self.assertEqual(d['source_set_refs'],classes[0]['source_set_refs'])
                    self.assertTrue(d['guideline_locators'])

    def test_three_object_families_share_compiler_and_actual_runtime_contract(self):
        from app.services.per_check_packet_contract import validate_packet_declaration
        from app.services.general_authoring_service import _draft_skill_config
        for domain in ('medication','charge','laboratory'):
            with self.subTest(domain=domain):
                cp,caps,c,refs,raw,catalog,saved=fixture(domain)
                c['material_selection']=dict(proposal_hash=saved['hash'],selected_ids=[i['id'] for i in saved['items']])
                items=owner.resolve(saved,catalog,c['material_selection'])
                result=bridge.compile_bridge(cp,c,caps,name='合成',reference_scopes={'aspect:0':{'f':refs['entries'][0]['scope']},'aspect:1':{}},material_items=items)
                spec=result['candidate']['skill_spec']; prep=spec['material_plan']['fact_preparation']
                self.assertEqual(len(prep['classifications']),1)
                self.assertEqual(spec['tool_runtime_tools'],['read_drug_label'])
                self.assertEqual(prep['classifications'][0]['check_ids'],[bridge.stable_id('check','aspect:0')])
                validate_packet_declaration(dict(runtime_mode=spec['runtime_mode'],execution_protocol=spec['execution_protocol'],
                    input_schema=spec['input_schema'],output_schema=spec['output_schema'],logic_notes=spec['system_prompt'],
                    bundle_files=spec['bundle_files'],tool_runtime_tools=dict(schema_version='tool_runtime_tools_v1',enabled_tools=spec['tool_runtime_tools']),skill_config=_draft_skill_config(result['candidate']),evidence_required=True))
                from app.schemas.general_authoring import SkillDraftSpec
                from app.services.general_authoring_service import _normalized_draft_tools
                parsed=SkillDraftSpec.model_validate(spec,context={'inherited_bundle':True}).model_dump()
                normalized=_normalized_draft_tools(parsed)
                self.assertIn('read_drug_label',normalized['enabled_tools'])
                version=dict(runtime_mode=spec['runtime_mode'],execution_protocol=spec['execution_protocol'],
                    input_schema=spec['input_schema'],output_schema=spec['output_schema'],logic_notes=spec['system_prompt'],
                    bundle_files=spec['bundle_files'],tool_runtime_tools=spec['tool_runtime_tools'],skill_config=_draft_skill_config(result['candidate']),evidence_required=True)
                validate_packet_declaration(version)
                import json
                validate_packet_declaration(dict(version,tool_runtime_tools_json=json.dumps(normalized)))
                for invalid in ([],['unsupported_tool'],['run_skill']):
                    with self.assertRaises(ValueError):validate_packet_declaration(dict(version,tool_runtime_tools=invalid))
                for declaration in prep['classifications']:
                    loc=declaration['source_locator'];text=spec['system_prompt'][loc['start']:loc['end']]
                    self.assertEqual(owner.text_hash(text),loc['text_hash']);self.assertEqual(text,raw['items'][0]['definition_quote']['quote'])
                self.assertEqual(len(prep['source_sets']),1)
                self.assertEqual({s['data_types'][0] for s in prep['source_sets']},{caps['sources'][-1]['data_types'][0]} if domain=='charge' else {next(s for s in caps['sources'] if s['id']==c['target']['source_id'])['data_types'][0]})

    def test_unsupported_and_incomplete_items_are_gaps_not_defaults(self):
        cp,caps,c,refs,raw,catalog,saved=fixture()
        for field,value in [('aspect_ids',['aspect:1']),('source_ids',['unsupported']),('guideline_ids',[])]:
            changed=deepcopy(raw);changed['items'][0][field]=value
            if field=='guideline_ids':
                with self.assertRaises(ValueError):owner.validate_output(catalog,changed)
                continue
            result=owner.validate_output(catalog,changed)
            self.assertEqual(result['items'],[]);self.assertTrue(result['gaps'])
        changed=deepcopy(raw);changed['items'][0]['definition_quote']['quote']='编造原句'
        with self.assertRaisesRegex(ValueError,'author_quote_invalid'):owner.validate_output(catalog,changed)

    def test_guidelines_must_be_selected_and_bound_to_each_declared_aspect(self):
        cp,caps,c,refs,raw,catalog,saved=fixture()
        for mode in ('unselected','wrong_aspect','missing_capability'):
            changed=deepcopy(catalog)
            if mode=='unselected':changed['guidelines']=[]
            if mode=='wrong_aspect':changed['guidelines'][0]['aspect_ids']=['aspect:1']
            if mode=='missing_capability':changed['technical_capabilities']['sources']['orders'].pop('source_lookup')
            with self.subTest(mode=mode):
                result=owner.validate_output(changed,raw)
                self.assertEqual(result['items'],[])
                self.assertEqual(len(result['gaps']),1)

    def test_explicit_decline_omits_classifications_and_tools(self):
        cp,caps,c,refs,raw,catalog,saved=fixture()
        c['material_selection']=dict(proposal_hash=saved['hash'],selected_ids=[])
        result=bridge.compile_bridge(cp,c,caps,name='declined',
            reference_scopes={'aspect:0':{'f':refs['entries'][0]['scope']},'aspect:1':{}},material_items=[])
        spec=result['candidate']['skill_spec']
        self.assertNotIn('classifications',spec['material_plan']['fact_preparation'])
        self.assertEqual(spec['tool_runtime_tools'],[])

    def test_duplicate_spans_and_invented_classes_fail_without_quotes(self):
        cp,caps,c,refs,raw,catalog,saved=fixture()
        changed=deepcopy(raw);changed['items'][0]['class_name']='没有写出的类别'
        self.assertEqual(owner.validate_output(catalog,changed)['items'],[])
        duplicate=deepcopy(catalog);duplicate['author_segments'][0]['text']*=2
        with self.assertRaisesRegex(ValueError,'quote_invalid'):owner.validate_output(duplicate,raw)
        changed=deepcopy(raw);changed['items'].append(deepcopy(changed['items'][0]))
        with self.assertRaisesRegex(ValueError,'suggestion_duplicate'):owner.validate_output(catalog,changed)

    def test_stale_pins_and_exact_confirmation_no_model(self):
        cp,caps,c,refs,raw,catalog,saved=fixture()
        choice=dict(proposal_hash=saved['hash'],selected_ids=[saved['items'][0]['id']])
        self.assertEqual(len(owner.resolve(saved,catalog,choice)),1)
        for change in ('author','source','references','background','target','instruction'):
            cp2,caps2,c2,refs2=map(deepcopy,(cp,caps,c,refs))
            if change=='author':cp2['core_rules'][2]['effective_answer']['standards'][0]['method']+='新条件'
            if change=='source':caps2['material_preparation']['sources']['orders']['identity_fields'].append('form')
            if change=='references':refs2['entries'][0]['text']+='新原文'
            if change=='background':c2['background_source_ids']=[]
            if change=='target':c2['target']['exact_names']=['作者新目标']
            if change=='instruction':
                with patch.object(owner,'INSTRUCTION',owner.INSTRUCTION+'合成修订说明。'):
                    current=owner.catalog(cp2,caps2,c2,refs2)
            else:current=owner.catalog(cp2,caps2,c2,refs2)
            self.assertEqual(owner.public(saved,current)['status'],'outdated')
            with self.assertRaisesRegex(ValueError,'changed'):owner.resolve(saved,current,choice)
        with self.assertRaisesRegex(ValueError,'selection_invalid'):owner.resolve(saved,catalog,dict(choice,selected_ids=['made_up']))
        corrupted=deepcopy(saved);corrupted['items'][0]['definition']='篡改'
        with self.assertRaisesRegex(ValueError,'suggestion_invalid'):owner.public(corrupted,catalog)

    def test_old_confirmation_bytes_no_new_declarations_tools_or_calls(self):
        cp=checkpoint('medication');caps=FIX['capabilities']();c=confirmation(cp)
        legacy=BridgeConfirmation.model_validate(c).model_dump(mode='json')
        self.assertNotIn('material_selection',legacy)
        with patch.object(owner,'make_suggestions',side_effect=AssertionError('implicit model')):
            first=bridge.compile_bridge(cp,c,caps,name='old')
            self.assertEqual(first,bridge.compile_bridge(cp,legacy,caps,name='old'))
        prep=first['candidate']['skill_spec']['material_plan']['fact_preparation']
        self.assertNotIn('classifications',prep);self.assertNotIn('relations',prep)
        self.assertEqual(first['candidate']['skill_spec']['tool_runtime_tools'],[])

    def test_confirmation_cannot_supply_inline_declarations_or_unsealed_items(self):
        cp,caps,c,refs,raw,catalog,saved=fixture()
        c['material_selection']=dict(proposal_hash=saved['hash'],selected_ids=[saved['items'][0]['id']])
        with self.assertRaises(AuthoringFormError):bridge.compile_bridge(cp,c,caps,name='x',reference_scopes={})
        with self.assertRaises(ValueError):BridgeConfirmation.model_validate(dict(c,classifications=[]))
        with self.assertRaises(ValueError):BridgeConfirmation.model_validate(dict(c,material_selection=dict(c['material_selection'],selected_ids=['x','x'])))

    def test_shortened_gap_quote_rejected_and_prompt_separates_roles(self):
        original=dict(key='C3.aspect:0.method',text='合成甲类仅由资料明确列出的甲成分定义；合成乙类仅由乙成分定义。',aspect_ids=['aspect:0'])
        catalogue=dict(author_segments=[original],technical_capabilities=dict(sources={}),aspects=[],guidelines=[],
            source_descriptions=[],selection_context=dict(background_source_ids=[]))
        failed=dict(message='需补充口径',author_quote=dict(key=original['key'],quote='合成甲类...'))
        with self.assertRaisesRegex(ValueError,'material_author_quote_invalid'):
            owner.validate_output(catalogue,dict(items=[],gaps=[failed]))
        for required in ('aspects 是已有检查方面目录','method 与 note 都须完整阅读',
                         '多个类别可以使用同一 aspect_id','连续逐字复制','不自行添加“...”或“…”'):
            self.assertIn(required,owner.INSTRUCTION)

    def test_inspected_source_bindings_are_classification_only_and_do_not_mutate_source_groups(self):
        from app.services.patient_record_snapshots import authoring_bridge_sources,authoring_material_capabilities
        caps=authoring_bridge_sources(None,user_id=None,is_admin=False)
        before=deepcopy(caps);technical=authoring_material_capabilities(caps)
        self.assertEqual(caps,before)
        grouped=next(s for s in caps['sources'] if s['id']=='drug_name')
        self.assertIn('V_MEDICATION',grouped['data_types'])
        for sid in ('MEDICATION','drug_name'):
            binding=technical['sources'][sid]
            self.assertEqual(binding['identity_fields'],['drug_name','route'])
            self.assertEqual(binding['source_lookup']['tool_name'],'read_drug_label')
            self.assertEqual(set(binding),{'identity_fields','source_lookup'})

    def test_dto_rejects_other_kinds_and_host_owned_declaration_fields(self):
        from app.schemas.authoring_assist import MaterialSuggestionOutput
        *_,raw,catalog,saved=fixture()
        for patch_value in (dict(kind='relation'),dict(source_locator={}),dict(source_lookup={}),dict(definition='模型补写')):
            changed=deepcopy(raw);changed['items'][0].update(patch_value)
            with self.assertRaises(ValueError):MaterialSuggestionOutput.model_validate(changed)

    def test_advanced_real_confirmation_scope_is_extracted(self):
        cp,*_=fixture()
        cp['advanced_rules']=[dict(kind='direct',confirmation=dict(adopted_text='只适用这一方面的合成类别',binding_snapshot=[dict(id='aspect:1',kind='aspect')]))]
        segment=next(s for s in owner.author_segments(cp) if s['key']=='advanced:0')
        self.assertEqual(segment['aspect_ids'],['aspect:1']);self.assertEqual(segment['text'],'只适用这一方面的合成类别')


class MaterialActionTests(unittest.TestCase):
    def setUp(self):
        self.cp,self.caps,self.c,self.refs,self.raw,self.catalog,self.saved=fixture()
        self.user='actor';self.form=str(uuid4())
        self.payload=dict(expected_revision=3,expected_bridge_revision=0,request_id=str(uuid4()),confirmation=self.c)
        self.row=dict(revision=3,generation_json={},form_json={},form_draft_id=self.form)

    def invoke(self, mutate=None):
        if mutate:mutate()
        with patch.object(bridge,'_owned_context',return_value=(self.row,self.cp,self.caps)), \
             patch.object(bridge,'_resolve_reference_scope'), \
             patch.object(bridge,'_material_catalog',return_value=self.catalog), \
             patch.object(bridge,'get_bridge',return_value={}), \
             patch.object(owner,'make_suggestions',return_value=self.saved) as model, \
             patch('app.core.database.fetch_one',return_value=dict(form_draft_id=self.form)) as persist:
            result=bridge.suggest_bridge_materials(None,form_draft_id=self.form,payload=self.payload,user_id=self.user)
            return result,model,persist

    def test_explicit_action_one_call_and_cas_receipt_not_consent(self):
        result,model,persist=self.invoke()
        model.assert_called_once();self.assertEqual(result['material_proposal']['status'],'suggested')
        sql,args=persist.call_args.args[1:]
        self.assertIn('revision=%s',sql);self.assertIn('IS NOT DISTINCT FROM',sql)
        stored=args[0].obj['runtime_bridge']
        self.assertNotIn('confirmation',stored)
        self.assertEqual(stored['material_requests'][self.payload['request_id']]['result_hash'],self.saved['hash'])
        self.assertEqual(stored['material_suggestion_context']['proposal_hash'],self.saved['hash'])

    def test_previously_confirmed_suggestion_survives_unrelated_saves_and_get(self):
        from app.services import authoring_target_scope as scope
        proposal=scope.proposal(self.cp,self.caps,dict(status='suggested',source_id=self.c['target']['source_id'],
            field_values={},author_quote=bridge.core_answers(self.cp)['C2']['range'],unsupported_conditions=[],
            nonmatching_policy='retain_unrecognized',nonmatching_author_quote=None))
        self.c['target'].update(mode='author_scope',scope_proposal_hash=proposal['proposal_hash'])
        current=owner.catalog(self.cp,self.caps,self.c,self.refs,target_proposal=proposal)
        saved=dict(schema_version=owner.ALGORITHM,catalog_hash=current['catalog_hash'],
            **owner.validate_output(current,self.raw),model_calls=1)
        saved['hash']=owner.digest(saved)
        selection=dict(proposal_hash=saved['hash'],selected_ids=[saved['items'][0]['id']])
        self.c['material_selection']=selection
        self.row['generation_json']=dict(runtime_bridge=dict(revision=0,receipts={},confirmation=self.c,
            checkpoint_hash=bridge.effective_checkpoint_hash(self.cp),target_suggestion=proposal,material_suggestion=saved))

        def write(conn,sql,args):
            self.row['generation_json']=args[0].obj
            return self.row

        changes=deepcopy(self.c)
        changes['target']['sample_version_ids']=[str(uuid4())]
        changes['background_source_ids'].append('results')
        self.payload['confirmation']=changes
        with patch.object(bridge,'_owned_context',return_value=(self.row,self.cp,self.caps)), \
             patch('app.services.authoring_reference_scope.propose',return_value=self.refs), \
             patch.object(bridge,'validate_samples',return_value=[]), \
             patch.object(bridge,'read_sample',return_value=dict(sample={},all_rows=[])), \
             patch.object(bridge,'sample_metadata',return_value={}), \
             patch.object(owner,'make_suggestions',side_effect=AssertionError('save, get and retry use the sealed result')), \
             patch('app.core.database.fetch_one',side_effect=write):
            saved_response=bridge.save_bridge(None,form_draft_id=self.form,payload=self.payload,user_id=self.user)
            self.assertTrue(saved_response['confirmation_current'])
            self.assertEqual(saved_response['confirmation']['material_selection'],selection)
            self.assertEqual(saved_response['material_proposal']['proposal_hash'],saved['hash'])
            self.assertEqual(saved_response['material_proposal']['status'],'suggested')
            retry=bridge.save_bridge(None,form_draft_id=self.form,payload=self.payload,user_id=self.user)
            self.assertEqual(retry['bridge_revision'],saved_response['bridge_revision'])
            stored=bridge._state(self.row)
            self.assertEqual(stored['material_suggestion'],saved)
            self.assertEqual(stored['material_suggestion_context']['proposal_hash'],saved['hash'])
            self.assertEqual(stored['receipts'][self.payload['request_id']]['payload_hash'],bridge.digest(self.payload))
            material_retry=dict(self.payload,expected_bridge_revision=stored['revision'],request_id=str(uuid4()))
            result=bridge.suggest_bridge_materials(None,form_draft_id=self.form,payload=material_retry,user_id=self.user)
            self.assertEqual(result['material_proposal']['proposal_hash'],saved['hash'])
            self.assertEqual(bridge._state(self.row)['material_requests'][material_retry['request_id']]['result_hash'],saved['hash'])

    def test_target_classification_survives_irrelevant_background_edits_in_all_object_families(self):
        from app.services import authoring_target_scope as scope, authoring_target_scope_receipts as receipts
        for domain in ('medication','charge','laboratory'):
            with self.subTest(domain=domain):
                cp,caps,c,refs,raw,_,_=fixture(domain)
                text='逐条检查合成甲类。'
                cp['core_rules'][1]['effective_answer']['range']=text
                source_id=c['target']['source_id']
                proposal=scope.proposal(cp,caps,dict(status='suggested',source_id=source_id,field_values={},
                    author_quote=text,unsupported_conditions=[],nonmatching_policy='retain_unrecognized',
                    nonmatching_author_quote=None,target_class=dict(class_name='合成甲类',author_quote=text)))
                sample=str(uuid4())
                c['target'].update(mode='author_scope',scope_proposal_hash=proposal['proposal_hash'],sample_version_ids=[sample],
                    scope_receipt_refs={sample:dict(scope_key='1'*64,hash='2'*64,receipt_hash='3'*64)})
                raw['items'][0].update(purpose='target',definition_quote=dict(key='C2.range',quote=text))
                original=owner.catalog(cp,caps,c,refs,target_proposal=proposal)
                saved=dict(schema_version=owner.ALGORITHM,catalog_hash=original['catalog_hash'],
                    **owner.validate_output(original,raw),model_calls=1)
                saved['hash']=owner.digest(saved)
                c['material_selection']=dict(proposal_hash=saved['hash'],selected_ids=[saved['items'][0]['id']])
                state=dict(confirmation=c,target_suggestion=proposal,material_suggestion=saved)
                edited=dict(c,background_source_ids=[sid for sid in ('orders','results') if sid!=source_id])
                def resolve(choices):
                    return bridge._resolve_materials(None,cp,caps,choices,state,user_id=self.user,reference_proposal=refs)

                items=resolve(edited)
                self.assertEqual(items,saved['items'])
                references={'aspect:0':{'f':refs['entries'][0]['scope']},'aspect:1':{}}
                before=receipts.compiled_scope(cp,caps,c,proposal,saved['items'],references)[0]
                after=receipts.compiled_scope(cp,caps,edited,proposal,items,references)[0]
                self.assertEqual(before['source_locator']['text_hash'],after['source_locator']['text_hash'])
                self.assertEqual({k:v for k,v in before.items() if k!='source_locator'},
                    {k:v for k,v in after.items() if k!='source_locator'})
                self.assertEqual(edited['target']['scope_receipt_refs'],c['target']['scope_receipt_refs'])

                changed=deepcopy(edited)
                changed['reference_scope']['selected_ids']=[]
                changed['reference_scope']['by_aspect']['aspect:0']=[]
                with self.assertRaises(AuthoringFormError) as err:resolve(changed)
                self.assertEqual(err.exception.code,'bridge_material_suggestion_changed')
                changed=deepcopy(edited)
                changed['target']['scope_proposal_hash']='f'*64
                with self.assertRaises(AuthoringFormError) as err:resolve(changed)
                self.assertEqual(err.exception.code,'bridge_material_suggestion_changed')

    def test_compatibility_does_not_adopt_a_missing_or_forged_background_binding(self):
        self.c['material_selection']=dict(proposal_hash=self.saved['hash'],selected_ids=[self.saved['items'][0]['id']])
        changed=dict(self.c,background_source_ids=[])
        state=dict(confirmation=self.c,material_suggestion=self.saved)
        with self.assertRaises(AuthoringFormError) as err:
            bridge._resolve_materials(None,self.cp,self.caps,changed,state,user_id=self.user,reference_proposal=self.refs)
        self.assertEqual(err.exception.code,'bridge_material_suggestion_changed')
        changed=dict(self.c,background_source_ids=['orders','results'])
        forged=deepcopy(self.saved)
        forged['items'][0]['binding']['identity_fields']=['forged']
        forged['hash']=owner.digest({k:v for k,v in forged.items() if k!='hash'})
        changed['material_selection']=dict(self.c['material_selection'],proposal_hash=forged['hash'])
        with self.assertRaises(AuthoringFormError):
            bridge._resolve_materials(None,self.cp,self.caps,changed,dict(state,material_suggestion=forged),
                user_id=self.user,reference_proposal=self.refs)

    def test_new_proposal_uses_its_own_origin_and_still_pins_author_text_and_capabilities(self):
        changed=dict(self.c,background_source_ids=['orders','results'],
            material_selection=dict(proposal_hash=self.saved['hash'],selected_ids=[self.saved['items'][0]['id']]))
        state=dict(material_suggestion=self.saved)
        with self.assertRaises(AuthoringFormError):
            bridge._resolve_materials(None,self.cp,self.caps,changed,state,user_id=self.user,reference_proposal=self.refs)
        state['material_suggestion_context']=owner.catalog_origin(self.saved,self.c)
        self.assertEqual(bridge._resolve_materials(None,self.cp,self.caps,changed,state,
            user_id=self.user,reference_proposal=self.refs),self.saved['items'])
        checkpoint_changed=deepcopy(self.cp)
        checkpoint_changed['core_rules'][2]['effective_answer']['standards'][0]['note']='作者新增条件。'
        capabilities_changed=deepcopy(self.caps)
        capabilities_changed['material_preparation']['sources']['orders']['source_lookup']['sections']=['另一段原文']
        for cp,caps in ((checkpoint_changed,self.caps),(self.cp,capabilities_changed)):
            with self.assertRaises(AuthoringFormError) as err:
                bridge._resolve_materials(None,cp,caps,changed,state,user_id=self.user,reference_proposal=self.refs)
            self.assertEqual(err.exception.code,'bridge_material_suggestion_changed')

    def test_request_reuse_conflict_and_revision_no_duplicate_calls(self):
        self.row['generation_json']=dict(runtime_bridge=dict(revision=1,receipts={},material_suggestion=self.saved,
            material_requests={self.payload['request_id']:dict(payload_hash=bridge.digest(self.payload),result_hash=self.saved['hash'])}))
        _,model,persist=self.invoke();model.assert_not_called();persist.assert_not_called()
        self.payload['expected_bridge_revision']=1
        with self.assertRaises(AuthoringFormError) as err:self.invoke()
        self.assertEqual(err.exception.code,'bridge_request_conflict')
        self.row['generation_json']=dict(runtime_bridge=dict(revision=1,receipts={}))
        self.payload['expected_bridge_revision']=0
        with self.assertRaises(AuthoringFormError) as err:self.invoke()
        self.assertEqual(err.exception.code,'bridge_revision_conflict')

    def test_material_suggestion_reuses_the_current_author_scope_confirmation(self):
        from app.services import authoring_target_scope as scope
        proposal=scope.proposal(self.cp,self.caps,dict(status='suggested',source_id=self.c['target']['source_id'],
            field_values={},author_quote=bridge.core_answers(self.cp)['C2']['range'],unsupported_conditions=[],
            nonmatching_policy='retain_unrecognized',nonmatching_author_quote=None))
        self.c['target'].update(mode='author_scope',scope_proposal_hash=proposal['proposal_hash'],
            sample_version_ids=[str(uuid4())])
        self.row['generation_json']=dict(runtime_bridge=dict(revision=0,receipts={},target_suggestion=proposal))
        self.catalog=owner.catalog(self.cp,self.caps,self.c,self.refs)
        self.saved=dict(schema_version=owner.ALGORITHM,catalog_hash=self.catalog['catalog_hash'],
            **owner.validate_output(self.catalog,self.raw),model_calls=1)
        self.saved['hash']=owner.digest(self.saved)
        result,model,persist=self.invoke()
        self.assertEqual(result['material_proposal']['status'],'suggested')
        model.assert_called_once()
        self.assertEqual(model.call_args.args[1]['selection_context']['target'],self.c['target'])
        self.assertNotIn('confirmation',persist.call_args.args[2][0].obj['runtime_bridge'])

    def test_capacity_and_exact_general_authoring_route_with_fake_transport(self):
        resolved=SimpleNamespace(model_name='creation-task-model',model_id='creation-model-id',provider_id='creation-provider',config_version=1,model_capacity=dict(effective_input_tokens=64000))
        client=MagicMock()
        def call(**kwargs):
            kwargs['request_admission'](dict(max_tokens=8000,messages=[]))
            return self.raw,dict(prompt_hash='h')
        client.call_structured_exact.side_effect=call
        runtime=dict(self.caps['packet_runtime'],model='different-packet-model',tokenizer={'path':'must-not-read','sha256':'wrong'})
        with patch('app.services.general_authoring_session_service._assert_route_stable',return_value=resolved) as route, \
             patch('app.services.llm_registry_service.resolve_provider_for_model_name',side_effect=AssertionError('no named packet model resolver')) as named, \
             patch('app.services.packet_tokenizer_assets.resolve_tokenizer_asset',side_effect=AssertionError('no packet tokenizer')) as tokenizer, \
             patch('app.services.authoring_reference_scope.token_upper_counter',return_value=lambda value:1000) as counter:
            result=owner.make_suggestions(None,self.catalog,runtime,user_id=self.user,llm_client=client)
        route.assert_called_once_with(None,{})
        named.assert_not_called();tokenizer.assert_not_called();counter.assert_called_once_with(None)
        self.assertEqual(result['route']['model_id'],'creation-model-id')
        self.assertEqual(result['route']['provider_id'],'creation-provider')
        self.assertEqual(result['model_calls'],1);self.assertEqual(result['request']['input_upper_tokens'],1000)
        call=client.call_structured_exact.call_args.kwargs
        self.assertEqual(call['task_name'],'general_capability_authoring_v1');self.assertIs(call['resolved'],resolved)
        client.reset_mock()
        with patch('app.services.general_authoring_session_service._assert_route_stable',return_value=resolved), \
             patch('app.services.authoring_reference_scope.token_upper_counter',return_value=lambda value:100000), \
             self.assertRaisesRegex(ValueError,'capacity_blocked'):
            owner.make_suggestions(None,self.catalog,self.caps['packet_runtime'],user_id=self.user,llm_client=client)
        client.call_structured_exact.assert_not_called()

    def test_missing_or_disabled_creation_route_stops_without_named_fallback_or_http(self):
        from app.services.general_authoring_session_service import AuthoringError
        from app.services.llm_registry_service import ProviderNotConfigured
        for error in (ProviderNotConfigured('missing task'),AuthoringError('route_unavailable')):
            client=MagicMock()
            with patch('app.services.general_authoring_session_service._assert_route_stable',side_effect=error), \
                 patch('app.services.llm_registry_service.resolve_provider_for_model_name',side_effect=AssertionError('no fallback')) as named, \
                 self.assertRaises(type(error)):
                owner.make_suggestions(None,self.catalog,self.caps['packet_runtime'],user_id=self.user,llm_client=client)
            named.assert_not_called();client.call_structured_exact.assert_not_called()

    def test_actual_creation_task_capacity_blocks_before_transport(self):
        resolved=SimpleNamespace(model_name='small-creation-task',model_id='small',provider_id='task-provider',config_version=1,
            model_capacity=dict(effective_input_tokens=512))
        client=MagicMock()
        with patch('app.services.general_authoring_session_service._assert_route_stable',return_value=resolved), \
             patch('app.services.llm_registry_service.resolve_provider_for_model_name',side_effect=AssertionError('no packet fallback')) as named, \
             self.assertRaisesRegex(ValueError,'capacity_blocked'):
            owner.make_suggestions(None,self.catalog,self.caps['packet_runtime'],user_id=self.user,llm_client=client)
        named.assert_not_called();client.call_structured_exact.assert_not_called()

    def test_valid_result_reuse_records_new_request_and_cas_failure_is_not_success(self):
        self.row['generation_json']=dict(runtime_bridge=dict(revision=1,receipts={},material_suggestion=self.saved))
        _,model,persist=self.invoke()
        model.assert_not_called();persist.assert_called_once()
        self.assertIn(self.payload['request_id'],persist.call_args.args[2][0].obj['runtime_bridge']['material_requests'])
        with patch('app.core.database.fetch_one',return_value=None), self.assertRaises(AuthoringFormError) as err:
            bridge._persist_material_state(None,self.row,dict(revision=1),form_draft_id=self.form,user_id=self.user)
        self.assertEqual(err.exception.code,'bridge_revision_conflict')

    def test_get_and_history_only_project_sealed_content_without_model(self):
        with patch.object(bridge,'_owned_context',return_value=(self.row,self.cp,self.caps)), \
             patch('app.services.authoring_reference_scope.propose',return_value=self.refs), \
             patch.object(owner,'make_suggestions',side_effect=AssertionError('GET must not call model')):
            view=bridge.get_bridge(None,form_draft_id=self.form,user_id=self.user)
        self.assertEqual(view['material_proposal']['status'],'not_suggested')
        selected=dict(self.c,material_selection=dict(proposal_hash=self.saved['hash'],selected_ids=[self.saved['items'][0]['id']]))
        old=dict(bridge_version=bridge.VERSION,generation_key='old',checkpoint_hash='old',confirmation_hash='old',confirmation=self.c)
        new=dict(old,generation_key='new',confirmation=selected,material_suggestion=self.saved)
        view=bridge.project_bridge(dict(generation_json=dict(generations=[old,new])))
        self.assertNotIn('material_items',view['generations'][0]['summary'])
        item=view['generations'][1]['summary']['material_items'][0]
        self.assertEqual(item['aspect_labels'],self.saved['items'][0]['aspect_labels'])
        self.assertNotIn('binding',item)

    def test_request_schema_and_new_route_guard_are_registered(self):
        SuggestBridgeMaterialsRequest.model_validate(self.payload)
        from app.api.v1.general_authoring import router
        self.assertTrue(any(r.path.endswith('/bridge/material-suggestions') and 'POST' in r.methods for r in router.routes))

class MaterialExactClientTests(unittest.TestCase):
    def test_actual_exact_client_uses_own_schema_prompt_tool_and_original_admission_audit(self):
        from dataclasses import replace
        from app.llm.client import LLMClient
        from app.schemas.authoring_assist import MaterialSuggestionOutput
        from tests.unit.test_llm_client_determinism import _settings
        from tests.unit.test_llm_client_visual_exact import _resolved, _Output
        from app.services.llm_registry_service import ProviderNotConfigured
        task='general_capability_authoring_v1'
        resolved=replace(_resolved(capability='chat',task_name=task),model_name='qwen3.6-35b-a3b')
        client=LLMClient.__new__(LLMClient);client.settings=_settings()
        client._remote_response=MagicMock(return_value=(dict(items=[],gaps=[]),[],[]))
        admission=lambda _:None
        parsed,_=client.call_structured_exact(task_name=task,resolved=resolved,context=dict(action='materials'),
            output_model=MaterialSuggestionOutput,request_admission=admission,source_context=dict(source_kind='sandbox',source_id='synthetic'))
        sent=client._remote_response.call_args.kwargs
        self.assertEqual(parsed,dict(items=[],gaps=[]));self.assertEqual(sent['structured_tool_name_override'],'submit_material_preparation_v1')
        self.assertIs(sent['resolved'],resolved);self.assertIs(sent['request_admission'],admission)
        self.assertTrue(sent['force_audit']);self.assertEqual(sent['allowed_tools'],[])
        self.assertEqual(sent['task_prompt'],owner.INSTRUCTION);self.assertIn('通用技能',sent['system_prompt'])
        self.assertNotIn('$ref',str(sent['response_json_schema']));self.assertNotIn('$defs',sent['response_json_schema'])
        self.assertEqual(set(sent['response_json_schema']['properties']),{'items','gaps'})
        client._remote_response.reset_mock()
        with self.assertRaises(ProviderNotConfigured):
            client.call_structured_exact(task_name=task,resolved=resolved,context={},output_model=_Output)
        client._remote_response.assert_not_called()


class MaterialRequestContractTests(unittest.TestCase):
    """The actual material -> exact-client transport must explain its input keys."""
    def request(self, *, same_name_source=False):
        import json
        from dataclasses import replace
        from app.llm.client import LLMClient
        from tests.unit.test_llm_client_determinism import _settings
        from tests.unit.test_llm_client_visual_exact import _resolved
        cp,caps,c,refs,raw,catalog,saved=fixture()
        if same_name_source:
            binding=caps['material_preparation']['sources'].pop('orders')
            source_id=binding['identity_fields'][0]
            caps['material_preparation']['sources'][source_id]=binding
            next(s for s in caps['sources'] if s['id']=='orders')['id']=source_id
            c['background_source_ids']=[source_id];c['target']['source_id']=source_id
            c['capabilities_hash']=bridge.capabilities_hash(caps)
            raw['items'][0]['source_ids']=[source_id]
            catalog=owner.catalog(cp,caps,c,refs)
        before=deepcopy(catalog)
        task='general_capability_authoring_v1'
        resolved=replace(_resolved(capability='chat',task_name=task),model_name='qwen3.6-35b-a3b')
        client=LLMClient.__new__(LLMClient);client.settings=_settings();client._http=MagicMock()
        response=client._http.post.return_value;response.status_code=200
        response.json.return_value=dict(choices=[dict(message=dict(content='',tool_calls=[dict(type='function',
            function=dict(name='submit_material_preparation_v1',arguments=json.dumps(raw,ensure_ascii=False)))]))],usage={})
        with patch('app.services.general_authoring_session_service._assert_route_stable',return_value=resolved), \
             patch('app.services.authoring_reference_scope.token_upper_counter',return_value=lambda _:1000), \
             patch('app.llm.client.get_effective_qwen36_thinking_mode',return_value=('disabled','test')), \
             patch.object(client,'_record_attempt_audit') as audit:
            result=owner.make_suggestions(None,catalog,caps['packet_runtime'],user_id='actor',llm_client=client)
        client._http.post.assert_called_once();audit.assert_called_once()
        self.assertIsNone(audit.call_args.kwargs['error'])
        self.assertEqual(catalog,before)
        self.assertEqual(len(result['items']),1)
        payload=client._http.post.call_args.kwargs['json']
        return payload,json.loads(payload['messages'][1]['content'])['context'],catalog

    def test_actual_request_includes_original_selected_source_id_label_directory(self):
        payload,context,catalog=self.request()
        self.assertEqual(context['source_descriptions'],catalog['source_descriptions'])
        self.assertEqual(context['source_descriptions'],[dict(id='orders',label='用药记录')])
        self.assertEqual(context['author_segments'],[{k:v[k] for k in ('key','text','aspect_ids')} for v in catalog['author_segments']])
        self.assertNotIn('technical_capabilities',context)

    def test_actual_request_explains_quote_objects_and_source_map_keys(self):
        payload,context,catalog=self.request()
        prompt=payload['messages'][0]['content']
        for required in ('definition_quote 和 author_quote 都必须是对象','key','quote','author_segments',
                'source_descriptions 的现有 id','guidelines','不推导或拼造目录之外的 ID'):
            self.assertIn(required,prompt)

    def test_source_key_identical_to_identity_field_is_valid_without_id_inference(self):
        payload,context,catalog=self.request(same_name_source=True)
        source_id=context['source_descriptions'][0]['id']
        self.assertIn(source_id,catalog['technical_capabilities']['sources'][source_id]['identity_fields'])
        self.assertIn('即使键与字段同名',payload['messages'][0]['content'])
        item=payload['tools'][0]['function']['parameters']['properties']['items']['items']['properties']
        self.assertIn('目录之外',item['source_ids']['description'])

    def test_actual_expanded_tool_schema_describes_quote_objects_and_source_ids(self):
        payload,context,catalog=self.request()
        schema=payload['tools'][0]['function']['parameters']
        item=schema['properties']['items']['items']['properties']
        quote=item['definition_quote']
        self.assertEqual(quote['type'],'object')
        self.assertIn('对象',quote['description'])
        self.assertIn('author_segments',quote['properties']['key']['description'])
        self.assertIn('连续逐字',quote['properties']['quote']['description'])
        self.assertIn('source_descriptions',item['source_ids']['description'])
        self.assertIn('现有 id',item['source_ids']['description'])
        self.assertIn('guidelines',item['guideline_ids']['description'])
        gap=schema['properties']['gaps']['items']['properties']
        self.assertIn('对象',gap['author_quote']['description'])
        self.assertNotIn('$ref',str(schema))

    def test_four_string_definition_quotes_remain_schema_errors(self):
        from app.schemas.authoring_assist import MaterialSuggestionOutput
        from pydantic import ValidationError
        cp,caps,c,refs,raw,catalog,saved=fixture()
        item=deepcopy(raw['items'][0]);item['definition_quote']=item['definition_quote']['quote']
        invalid=dict(items=[deepcopy(item) for _ in range(4)],gaps=[])
        with self.assertRaises(ValidationError) as raised:MaterialSuggestionOutput.model_validate(invalid)
        errors=raised.exception.errors(include_url=False)
        self.assertEqual([(e['loc'],e['type']) for e in errors],
            [(('items',i,'definition_quote'),'model_type') for i in range(4)])
        self.assertTrue(all(isinstance(e['input'],str) for e in errors))

    def test_empty_unknown_and_unreadable_sources_remain_gaps(self):
        cp,caps,c,refs,raw,catalog,saved=fixture()
        for source_ids,no_lookup in (([],False),(['unknown'],False),(['orders'],True)):
            changed=deepcopy(raw);changed['items'][0]['source_ids']=source_ids
            current=deepcopy(catalog)
            if no_lookup:current['technical_capabilities']['sources']['orders'].pop('source_lookup')
            with self.subTest(source_ids=source_ids,no_lookup=no_lookup):
                if not source_ids:
                    with self.assertRaises(ValueError):owner.validate_output(current,changed)
                    continue
                result=owner.validate_output(current,changed)
                self.assertEqual(result['items'],[]);self.assertEqual(len(result['gaps']),1)

    def test_unknown_quote_key_and_rewritten_quote_remain_rejected(self):
        cp,caps,c,refs,raw,catalog,saved=fixture()
        for field,value in (('key','invented:key'),('quote','模型改写了作者原文')):
            changed=deepcopy(raw);changed['items'][0]['definition_quote'][field]=value
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,'material_author_quote_invalid'):
                owner.validate_output(catalog,changed)


if __name__=='__main__':unittest.main()
