"""Explicit C2 class authority is distinct from optional background annotation."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.services import authoring_runtime_bridge as bridge, authoring_target_scope as scope
from app.services import authoring_material_preparation as materials
from tests.unit.test_authoring_material_preparation import fixture


class AuthoringTargetClassification(unittest.TestCase):
    def fixture(self, *, note=False):
        cp,caps,c,refs,raw,_,_ = fixture()
        answer = next(r for r in cp['core_rules'] if r['key']=='C2')['effective_answer']
        quote = '检查所有PPI医嘱'
        answer['range'] = quote
        if note:
            answer.update(range='每一条', unit='每一条', note=quote)
        proposal = scope.proposal(cp,caps,dict(status='suggested',source_id='orders',field_values={},
            author_quote=quote,unsupported_conditions=[],nonmatching_policy='retain_unrecognized',
            nonmatching_author_quote=None,target_class=dict(class_name='PPI',author_quote=quote)))
        c['target'].update(mode='author_scope',scope_proposal_hash=proposal['proposal_hash'],sample_version_ids=[str(uuid4())])
        c['background_source_ids'] = []
        item = raw['items'][0]
        item.update(purpose='target',class_name='PPI',definition_quote=dict(key='C2.note' if note else 'C2.range',quote=quote))
        return cp,caps,c,refs,raw,proposal

    def without_guidelines(self):
        cp,caps,c,_,raw,proposal = self.fixture(note=True)
        cp['reference_bindings'] = []
        standard = next(r for r in cp['core_rules'] if r['key']=='C3')['effective_answer']['standards'][0]
        standard.update(mode='manual', file_ids=[])
        c.pop('reference_scope')
        proposal = scope.proposal(cp,caps,dict(status='suggested',source_id='orders',field_values={},
            author_quote=proposal['author_quote'],unsupported_conditions=[],nonmatching_policy='retain_unrecognized',
            nonmatching_author_quote=None,target_class=proposal['target_class']))
        c['target']['scope_proposal_hash'] = proposal['proposal_hash']
        raw['items'][0].update(definition_basis='drug_label', guideline_ids=[], aspect_ids=['aspect:0','aspect:1'])
        return cp,caps,c,raw,proposal

    def test_no_guideline_target_suggestion_extends_manual_cache_without_model_and_needs_adoption(self):
        cp,caps,c,raw,proposal = self.without_guidelines()
        catalogue = materials.catalog(cp,caps,c,target_proposal=proposal)
        prior = dict(raw['items'][0],class_name='合成甲类',definition_basis='author_definition',
            definition_quote=dict(key='C3.aspect:0.method',quote=bridge.core_answers(cp)['C3']['standards'][0]['method']),
            aspect_ids=['aspect:0'])
        prior.pop('purpose')
        request = dict(expected_revision=3, expected_bridge_revision=0, request_id=str(uuid4()),
            confirmation=c, manual_item=prior)
        state = dict(revision=0,receipts={},target_suggestion=proposal)
        row = dict(revision=3,generation_json=dict(runtime_bridge=state))

        def persist(_conn, _row, new_state, **_kwargs):
            row['generation_json']['runtime_bridge'] = new_state

        with patch.object(bridge,'_owned_context',return_value=(row,cp,caps)), \
             patch.object(bridge,'_persist_material_state',side_effect=persist), \
             patch.object(materials,'make_suggestions',side_effect=AssertionError('no model')):
            shown = bridge.get_bridge(None,form_draft_id='draft',user_id='author')
            self.assertIs(shown['material_has_reference_bindings'], False)
            initial = bridge.suggest_bridge_materials(None,form_draft_id='draft',payload=request,user_id='author')
            prior_item = initial['material_proposal']['items'][0]
            request = dict(expected_revision=3,expected_bridge_revision=1, request_id=str(uuid4()),confirmation=c)
            suggested = bridge.suggest_bridge_materials(None,form_draft_id='draft',payload=request,user_id='author')
            repeated = bridge.suggest_bridge_materials(None,form_draft_id='draft',payload=request,user_id='author')
        self.assertEqual(suggested['material_proposal'], repeated['material_proposal'])
        stored = row['generation_json']['runtime_bridge']['material_suggestion']
        self.assertEqual(stored['model_calls'], 0)
        self.assertEqual(suggested['material_proposal']['items'][0], prior_item)
        item = suggested['material_proposal']['items'][1]
        self.assertEqual(item['definition_basis'], 'drug_label')
        self.assertEqual(item['guidelines'], [])
        self.assertEqual(item['aspect_ids'], ['aspect:0','aspect:1'])
        self.assertEqual(item['author_spans'][0]['key'], 'C2.note')
        self.assertEqual(item['definition'], proposal['target_class']['author_quote'])
        self.assertNotIn('confirmation', row['generation_json']['runtime_bridge'])
        with self.assertRaisesRegex(ValueError, 'bridge_material_confirmation_required'):
            bridge.compile_bridge(cp,c,caps,name='未确认',target_suggestion=proposal)
        c['material_selection'] = dict(proposal_hash=stored['hash'],selected_ids=[item['id']])
        items = materials.resolve(stored,catalogue,c['material_selection'])
        spec = bridge.compile_bridge(cp,c,caps,name='合成药品类别',target_suggestion=proposal,
            material_items=items)['candidate']['skill_spec']
        declared = spec['material_plan']['fact_preparation']['classifications'][0]
        self.assertEqual(declared['definition_basis'], 'drug_label')
        self.assertEqual(declared['guideline_locators'], [])
        self.assertEqual(spec['tool_runtime_tools'], ['read_drug_label'])

        from app.services import authoring_target_scope_receipts as receipts
        from app.services import packet_classification_preparation as classes, packet_target_selection as ledger
        from app.services.authoring_target_scope import UNKNOWN_SCOPE_NOTICE, public
        from app.services.packet_fact_preparation import Classification
        from tests.support import packet_v2 as samples
        contract = spec['output_schema']['result_contract']
        self.assertEqual(ledger.frozen_schema(spec['material_plan']), ledger.SCHEMA)
        self.assertIn(UNKNOWN_SCOPE_NOTICE, spec['system_prompt'])
        self.assertIn(UNKNOWN_SCOPE_NOTICE, public(proposal)['description'])
        row = samples.row(1,name='合成对象')
        row['data_type'] = contract['source_rows']['selections'][0]['data_types'][0]
        enumeration = dict(identity=dict(kind='source_only',version_id='synthetic-version'),
            objects={'o1':dict(name='合成对象',source_role='source_row',source_status='included',
                members=[row],raw_fields=deepcopy(row['raw_fields']),sources=deepcopy(row['sources']),issues=[])})
        snapshot = receipts.scope_snapshot(enumeration,contract['source_rows'],contract['checks'],declared)
        result = classes.finalize(classes.plan(samples.frozen(),[],[declared],run_id='synthetic-preview'),[])
        receipt = ledger.build_receipt(snapshot,declared,result)
        snapshot['packet_v2']['fact_preparation']['classifications'] = [Classification.model_validate(declared).model_dump()]
        self.assertEqual(ledger.validate_receipt(snapshot,receipt),receipt)
        self.assertEqual(receipt['counts'],dict(candidate=1,included=0,excluded=0,unknown=1))

    def test_no_guideline_manual_target_cannot_change_source_quote_aspects_or_method(self):
        cp,caps,c,raw,proposal = self.without_guidelines()
        catalogue = materials.catalog(cp,caps,c,target_proposal=proposal)
        self.assertEqual(len(materials.validate_output(catalogue,raw,manual=True)['items']),1)
        for changed_field,value in (
            ('source_ids',['forged']), ('aspect_ids',['aspect:0']),
            ('definition_quote',dict(key='C3.aspect:0.method',quote=proposal['author_quote'])),
            ('guideline_ids',['forged']), ('definition_basis','author_definition'),
        ):
            with self.subTest(changed_field=changed_field):
                issues = []
                changed = dict(raw['items'][0],**{changed_field:value})
                self.assertFalse(materials.validate_output(catalogue,dict(items=[changed],gaps=[]),
                    manual=True,issues=issues)['items'])
                self.assertTrue(issues)
        catalogue = materials.catalog(cp,caps,dict(c,target=dict(c['target'],mode='all')),target_proposal=proposal)
        self.assertFalse(materials.validate_output(catalogue,raw,manual=True)['items'])

    def test_c2_explicit_target_class_and_nonbackground_source_can_be_confirmed(self):
        for note in (False, True):
            with self.subTest(note=note):
                self.assert_target_class_compiles(note=note)

    def assert_target_class_compiles(self, *, note):
        cp,caps,c,refs,raw,proposal = self.fixture(note=note)
        catalogue = materials.catalog(cp,caps,c,refs,target_proposal=proposal)
        validated = materials.validate_output(catalogue,raw)
        self.assertEqual(validated['gaps'], [])
        self.assertEqual(validated['items'][0]['purpose'], 'target')
        self.assertEqual(validated['items'][0]['source_ids'], ['orders'])
        saved = dict(schema_version=materials.ALGORITHM,catalog_hash=catalogue['catalog_hash'],**validated,model_calls=0)
        saved['hash'] = materials.digest(saved)
        c['material_selection'] = dict(proposal_hash=saved['hash'],selected_ids=[i['id'] for i in saved['items']])
        compiled = bridge.compile_bridge(cp,c,caps,name='合成类别对象',target_suggestion=proposal,
            material_items=validated['items'],reference_scopes={'aspect:0':{'f':refs['entries'][0]['scope']},'aspect:1':{}})
        spec = compiled['candidate']['skill_spec']
        declared = spec['material_plan']['fact_preparation']['classifications'][0]
        self.assertEqual(declared['purpose'], 'target')
        self.assertEqual(declared['check_ids'],[check['check_id'] for check in spec['output_schema']['result_contract']['checks']])
        self.assertEqual(declared['target_binding']['author_quote'], '检查所有PPI医嘱')
        self.assertEqual(declared['target_binding']['source_rows_hash'], materials.digest(
            spec['output_schema']['result_contract']['source_rows']))
        self.assertFalse(spec['material_plan']['fact_preparation']['source_sets'])

    def test_background_item_cannot_satisfy_target_authority(self):
        cp,caps,c,refs,raw,proposal = self.fixture()
        raw['items'][0].pop('purpose')
        catalogue = materials.catalog(cp,caps,c,refs,target_proposal=proposal)
        validated = materials.validate_output(catalogue,raw)
        with self.assertRaises(ValueError):
            bridge.compile_bridge(cp,c,caps,name='合成',target_suggestion=proposal,material_items=validated['items'],
                reference_scopes={'aspect:0':{'f':refs['entries'][0]['scope']},'aspect:1':{}})

    def test_saved_suggestion_cannot_supply_material_target_before_author_adoption(self):
        cp,caps,c,refs,raw,proposal = self.fixture()
        for target in (dict(c['target'], mode=None), dict(c['target'], scope_proposal_hash='0'*64)):
            with self.subTest(target=target):
                catalogue = materials.catalog(cp,caps,dict(c,target=target),refs,target_proposal=proposal)
                self.assertNotIn('target_scope', catalogue)
                self.assertEqual(materials.validate_output(catalogue,raw)['items'], [])


    def canonical_fixture(self, *, omit_lookup_defaults=False):
        cp,caps,c,refs,raw,proposal = self.fixture()
        if omit_lookup_defaults:
            caps['material_preparation']['sources']['orders']['source_lookup'].pop('context_fields',None)
            c['capabilities_hash']=bridge.capabilities_hash(caps)
            proposal=scope.proposal(cp,caps,dict(status='suggested',source_id='orders',field_values={},
                author_quote=proposal['author_quote'],unsupported_conditions=[],nonmatching_policy='retain_unrecognized',
                nonmatching_author_quote=None,target_class=deepcopy(proposal['target_class'])))
            c['target']['scope_proposal_hash']=proposal['proposal_hash']
        catalogue=materials.catalog(cp,caps,c,refs,target_proposal=proposal)
        validated=materials.validate_output(catalogue,raw)
        saved=dict(schema_version=materials.ALGORITHM,catalog_hash=catalogue['catalog_hash'],**validated,model_calls=0)
        saved['hash']=materials.digest(saved);items=validated['items']
        c['material_selection']=dict(proposal_hash=saved['hash'],selected_ids=[i['id'] for i in items])
        return bridge.compile_bridge(cp,c,caps,name='合成类别往返',target_suggestion=proposal,material_items=items,
            reference_scopes={'aspect:0':{'f':refs['entries'][0]['scope']},'aspect:1':{}})['candidate']

    def test_target_class_passes_form_canonicalization_and_real_packet_validator(self):
        from app.services.general_authoring_session_service import validate_skill_candidate
        from app.services.general_authoring_service import _draft_skill_config
        from app.services.per_check_packet_contract import validate_packet_declaration
        candidate=self.canonical_fixture()
        original=deepcopy(candidate['skill_spec']['output_schema']['result_contract']['source_rows'])
        self.assertEqual(validate_skill_candidate(candidate,inherited_bundle=True,canonicalize=True),[])
        spec=candidate['skill_spec']
        validate_packet_declaration(dict(runtime_mode=spec['runtime_mode'],execution_protocol=spec['execution_protocol'],
            input_schema=spec['input_schema'],output_schema=spec['output_schema'],logic_notes=spec['system_prompt'],
            bundle_files=spec['bundle_files'],tool_runtime_tools=spec['tool_runtime_tools'],
            skill_config=_draft_skill_config(candidate),authoring_meta=dict(evidence_required=True)))
        self.assertEqual(spec['output_schema']['result_contract']['source_rows'],original)
        declared=spec['material_plan']['fact_preparation']['classifications'][0]
        self.assertEqual(declared['target_binding']['source_rows_hash'],materials.digest(original))

    def test_preview_target_receipt_survives_runtime_canonicalization_with_omitted_lookup_defaults(self):
        from app.services import authoring_target_scope_receipts as receipts,packet_target_selection as ledger
        from app.services import packet_classification_preparation as classes
        from app.services.packet_fact_preparation import Classification,SourceRows
        from tests.support import packet_v2 as samples
        candidate=self.canonical_fixture(omit_lookup_defaults=True)
        spec=candidate['skill_spec'];contract=spec['output_schema']['result_contract']
        declared=spec['material_plan']['fact_preparation']['classifications'][0]
        row=samples.row(1,name='合成对象');row['data_type']=contract['source_rows']['selections'][0]['data_types'][0]
        enumeration=dict(identity=dict(kind='source_only',version_id='synthetic-version'),
            objects={'o1':dict(name='合成对象',source_role='source_row',source_status='included',
                members=[row],raw_fields=deepcopy(row['raw_fields']),sources=deepcopy(row['sources']),issues=[])})
        snapshot=receipts.scope_snapshot(enumeration,contract['source_rows'],contract['checks'],declared)
        result=classes.finalize(classes.plan(samples.frozen(),[],[declared],run_id='synthetic-preview'),[])
        receipt=ledger.build_receipt(snapshot,declared,result)
        runtime_snapshot=deepcopy(snapshot)
        runtime_snapshot['target_source_rows']=SourceRows.model_validate(contract['source_rows']).model_dump()
        runtime_snapshot['packet_v2']['fact_preparation']['classifications']=[Classification.model_validate(declared).model_dump()]
        self.assertEqual(ledger.validate_receipt(runtime_snapshot,receipt),receipt)
        self.assertEqual(declared['source_lookup']['context_fields'],[])
        self.assertEqual(receipt['counts'],dict(candidate=1,included=0,excluded=0,unknown=1))


class TargetScopeOwnerLifecycle(unittest.TestCase):
    fixture=AuthoringTargetClassification.fixture
    without_guidelines=AuthoringTargetClassification.without_guidelines
    """Production owners; synthetic authorized I/O and a deterministic model seam."""
    def test_preview_save_generation_runtime_and_stopped_read_share_semantics(self):
        for has_guidelines in (True, False):
            with self.subTest(has_guidelines=has_guidelines):
                self.assert_target_scope_lifecycle(has_guidelines=has_guidelines)

    def test_preview_repairs_only_missing_cells_without_a_fresh_budget(self):
        self.assert_target_scope_lifecycle(has_guidelines=True, omit_first=True)

    def test_preview_and_immutable_scope_show_lower_evidence_for_name_inference(self):
        self.assert_target_scope_lifecycle(has_guidelines=True, infer_member=True)

    def test_preview_and_runtime_use_package_before_inference_and_keep_source_errors(self):
        from contextlib import ExitStack
        from types import SimpleNamespace
        from unittest.mock import Mock
        from tests.support.packet_classification import declarations, source_rows
        from app.services import authoring_target_classification_sources as preview
        from app.services import packet_classification_sources as runtime, packet_target_selection as ledger
        from app.services.material_blocks import label_catalog as cards
        from app.services.material_blocks.label_sections import LabelReader
        from app.services.tool_runtime import reference_data_tools as tools

        declaration = declarations('合成类别')[0]
        declaration.update(purpose='target',identity_fields=['drug_name','route'])
        declaration['source_lookup'].update(field_bindings={'name':'drug_name','route':'route'},sections=['成份'])
        row = source_rows()[0]
        row['raw_fields'].update(drug_name='合成甲片',route='口服')
        text = '合成匹配原文'
        package = SimpleNamespace(version='x',sqlite_sha256='a',_cache_key=[None,'{}'],
            find=lambda *a, **kw:dict(reason_codes=[],results=[dict(locator={'label_id':'1'},section='成份',text=text)]))
        registry = Mock()
        registry.delivery_windows = {'p':dict(text=text,source=dict(document_id='label:x:1',chunk_id='1#成份'),
            start=0,end=len(text))}
        hit = dict(section_name='成份',content=text,source_ref='p',provider='package')
        host = SimpleNamespace(item_input=SimpleNamespace(conn=None,registry=registry,context={'user_id':'u'}),run_id='r')
        for code in ('no_exact_product_label','label_source_changed'):
            with self.subTest(code=code), ExitStack() as stack:
                choice = dict(candidates=[],selection_reason=None,reason_codes=[code])
                expect_source = code=='no_exact_product_label'
                for key,value in [('inventory',[]),('incomplete_identities',[]),('setting',{}),('catalog_choice',choice)]:
                    stack.enter_context(patch.object(cards,key,return_value=value.copy()))
                load = stack.enter_context(patch.object(tools,'label_package',
                    return_value=(package,[]) if expect_source else (None,['label_package_unavailable'])))
                stack.enter_context(patch.object(tools,'package_sections',return_value=([hit],[])))
                stack.enter_context(patch.object(LabelReader,'read_product',
                    return_value=dict(selection=choice,reason_codes=[code],results=[])))
                authoring, = preview.read(None,'u',[row],declaration)
                run = runtime.read(host,dict(authoring,sources=[],gap_codes=[]),{'materials':[]},lambda:None)
                self.assertEqual([ledger.stable_window_key(w) for w in authoring['sources']],
                    [ledger.stable_window_key(w) for w in run['sources']])
                self.assertEqual(bool(run['sources']),expect_source)
                if not expect_source:
                    self.assertIn(code,authoring['gap_codes'])
                    self.assertIn(code,run['gap_codes'])
                    load.assert_not_called()

    def test_preview_and_runtime_share_selected_product_ocr_policy(self):
        from contextlib import ExitStack, nullcontext
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from types import SimpleNamespace
        from tests.support.packet_classification import declarations, source_rows
        from tests.unit.test_reference_data_tools import label_package, registry
        from app.services import authoring_target_classification_sources as preview, label_library
        from app.services import packet_classification_sources as runtime, packet_target_selection as ledger
        from app.services.material_blocks import label_catalog as cards, confirmed_label_windows as originals
        from app.services.material_blocks.label_sections import LabelReader
        from app.services.tool_runtime import reference_data_tools as tools

        declaration = declarations('合成类别')[0]
        declaration.update(purpose='target', identity_fields=['drug_name'])
        declaration['source_lookup'].update(field_bindings={'name': 'drug_name'}, sections=['用法用量'])
        row = source_rows()[0]
        row['raw_fields']['drug_name'] = '合成药片'
        text = '本院可核原文'
        physical = dict(document_id='d', chunk_id='d:1', page_no=1, start=0, end=len(text), section_name='用法用量')
        with TemporaryDirectory() as root:
            package = label_library.load(label_package(Path(root)))
            self.addCleanup(package.close)
            for case, approval, protected, damaged in (
                    ('完整本院', 'H00000001', True, False),
                    ('普通缺章', 'H00000001', False, False),
                    ('受损同号', '国药准字H00000001', True, True),
                    ('受损异号', 'H00000002', True, True)):
                with self.subTest(case=case), ExitStack() as stack:
                    choice = dict(selection_reason='unique_exact_product', reason_codes=[], candidates=[
                        dict(doc_id='d', product=dict(generic_name='合成药片', approval_number=approval))])
                    docs = [dict(doc_id='d')]
                    reasons = (['source_section_ocr_pages_excluded'] if damaged else
                               [] if protected else ['section_heading_missing'])
                    meta = dict(excluded_page_numbers=[2]) if damaged else {}
                    limits = dict(ocr_excluded_sections={'用法用量': [2]}) if damaged else {}
                    windows = [dict(text=text, physical=physical, section_complete=not damaged, **meta)] if protected else []
                    for owner, key, value in [(cards, 'inventory', docs), (cards, 'incomplete_identities', []),
                        (cards, 'setting', {}), (cards, 'catalog_choice', choice.copy()), (tools, 'label_package', (package, []))]:
                        stack.enter_context(patch.object(owner, key, return_value=value))
                    stack.enter_context(patch('app.services.material_blocks.transaction.bounded_lock_wait',
                                              return_value=nullcontext()))
                    def read_card(*args, ocr_limits, **kwargs):
                        ocr_limits.update(limits)
                        return windows, reasons
                    stack.enter_context(patch.object(originals, 'read', side_effect=read_card))
                    stack.enter_context(patch('app.services.packet_classification_reader.read_windows',
                        return_value=([], dict(sections=[dict(state='missing', section_name='用法用量')]))))
                    stack.enter_context(patch('app.services.packet_classification_reader.read',
                        return_value=([], dict(sections=[dict(state='missing', section_name='用法用量')]))))
                    refs = registry()
                    host = SimpleNamespace(run_id='run', item_input=SimpleNamespace(conn=None, registry=refs,
                        context={'user_id': 'u'}))
                    hit = tools._mint(refs, document_id='d', document_name='本院', chunk_id='d:1', text=text,
                                     channel='confirmed_label')
                    local = [dict(section_name='用法用量', source_ref=hit, content=text, section_complete=not damaged,
                                  physical_source=physical, **meta)] if protected else []
                    def read_product(reader, *args, **kwargs):
                        reader.documents = docs
                        return dict(results=local, selection=choice, matched_doc_ids=['d'], reason_codes=reasons, **limits)
                    stack.enter_context(patch.object(LabelReader, 'read_product', autospec=True, side_effect=read_product))
                    authoring, = preview.read(None, 'u', [row], declaration)
                    run = runtime.read(host, dict(authoring, sources=[], gap_codes=[]), {'materials': []}, lambda: None)
                    expected = ['hospital'] * protected + (['package'] if case == '受损同号' else [])
                    for result in (authoring, run):
                        self.assertEqual([w['provenance']['provider'] for w in result['sources']], expected)
                        self.assertEqual(bool(result.get('ocr_notices')), damaged)
                        if damaged:
                            self.assertFalse(result['sources'][0]['complete'])
                            self.assertIn('第 2 页', result['ocr_notices'][0])
                    self.assertEqual([ledger.stable_window_key(w) for w in authoring['sources']],
                                     [ledger.stable_window_key(w) for w in run['sources']])

    def assert_target_scope_lifecycle(self, *, has_guidelines, omit_first=False, infer_member=False):
        from contextlib import ExitStack
        import json
        from types import SimpleNamespace
        from unittest.mock import patch, MagicMock
        from app.services import authoring_target_scope_receipts as receipts
        from app.services import packet_target_selection as ledger, packet_target_runtime as runtime
        from app.services import packet_classification_sources as sources
        from app.services import packet_v2_contract as contract_owner
        from app.services import authoring_form_compile_service as compile_owner
        from app.services.material_blocks import label_catalog as cards
        from app.services.knowledge_source_projection_service import HostReceiptRegistry,SCOPE_SKILL_KB
        from app.services.check_items_contract import freeze,digest
        from app.services.general_authoring_service import _draft_skill_config
        from tests.support import packet_v2 as sample
        if has_guidelines:
            cp,caps,c,refs,raw,proposal=self.fixture()
        else:
            cp,caps,c,raw,proposal=self.without_guidelines()
            refs=None
        source=bridge.source_map(caps)[c['target']['source_id']]
        name=source['name_field'];typ=source['data_types'][0]
        caps['material_preparation']['sources'][source['id']].update(identity_fields=[name],
            source_lookup=dict(tool_name='read_drug_label',field_bindings=dict(name=name),sections=['合成类别原文']))
        c['capabilities_hash']=bridge.capabilities_hash(caps)
        proposal_input={k:deepcopy(v) for k,v in proposal.items() if k in (
            'status','source_id','field_values','author_quote','unsupported_conditions','nonmatching_policy','nonmatching_author_quote','target_class')}
        proposal_input.update(nonmatching_policy='retain_unrecognized',nonmatching_author_quote=None)
        proposal=scope.proposal(cp,caps,proposal_input)
        c['target']['scope_proposal_hash']=proposal['proposal_hash']
        catalogue=materials.catalog(cp,caps,c,refs,target_proposal=proposal)
        added=deepcopy(c);added['target']['sample_version_ids'].append(str(uuid4()))
        self.assertEqual(catalogue['catalog_hash'],materials.catalog(cp,caps,added,refs,target_proposal=proposal)['catalog_hash'])
        if has_guidelines:
            saved=dict(schema_version=materials.ALGORITHM,catalog_hash=catalogue['catalog_hash'],
                **materials.validate_output(catalogue,raw),model_calls=0)
            saved['hash']=digest(saved)
        else:
            saved=materials.suggest_drug_label_target(catalogue,None)
        c['material_selection']=dict(proposal_hash=saved['hash'],selected_ids=[i['id'] for i in saved['items']])
        vid=c['target']['sample_version_ids'][0]
        names = ('合成奧名', '合成2', '合成3')
        rows = [sample.row(n, name=product) for n, product in enumerate(names, 1)]
        for r in rows:
            r.update(data_type=typ);r['raw_fields'][name]=r['raw_fields']['name']
            r['raw_fields'].update(dosage_form='片',specification='1mg',manufacturer='合成厂家')
        identity=dict(kind='source_only',version_id=vid,parse_run_id='parse',snapshot_sha256='snapshot',manifest_sha256='manifest')
        enumeration=dict(identity=identity,sample=dict(encounter_id='encounter',version_id=vid,label='合成样例'),
            complete=True,all_rows=rows,counts={},
            objects={r['row_id']:dict(entry_id=r['row_id'],name=r['raw_fields'][name],source_role='source_row',
                source_status='included',members=[deepcopy(r)],raw_fields=deepcopy(r['raw_fields']),sources=deepcopy(r['sources']),issues=[]) for r in rows},
            decisions=[dict(row_id=r['row_id'],object_id=r['row_id'],data_type=typ,status='included',reason='exact_selection') for r in rows])
        row=dict(form_draft_id='form',owner_user_id='u',revision=7,form_json=dict(name='合成'),generation_json=dict(
            runtime_bridge=dict(revision=0,receipts={},target_suggestion=proposal,material_suggestion=saved,
                confirmation=deepcopy(c),checkpoint_hash=bridge.effective_checkpoint_hash(cp))))
        c['background_source_ids']=['results']
        reference_scopes={'aspect:0':{'f':refs['entries'][0]['scope']},'aspect:1':{}} if has_guidelines else None
        docs=[dict(doc_id='label'+str(n),card=dict(product=dict(generic_name=product,
            dosage_form='片',specifications=['1mg'],manufacturer='合成厂家')),reason=None,
            card_hash='card'+str(n),card_revision='revision',source_version='source',source_snapshot={})
            for n, product in enumerate(('合成奥名', names[1]), 1)]
        io_state=dict(changed=False,denied=False)
        def originals(conn,doc,sections,scope_now,**kw):
            if io_state['denied']:raise ValueError('label_access_denied')
            text=('本对象属于PPI。' if doc['doc_id']=='label1' else '本对象不属于PPI。')+('已变化' if io_state['changed'] else '')
            physical=dict(document_id=doc['doc_id'],chunk_id=doc['doc_id']+'-chunk',section_name='合成类别原文',
                page_no=None,start=0,end=len(text),card_hash=doc['card_hash'],card_revision='revision',source_version='source',
                source_snapshot={},parse_run_id='parse-label',projection_id='projection-label',exact_evidence_scope=None)
            return [dict(text=text,chunk_text=text,physical=physical,document_name='合成资料',
                         evidence_text_hash='evidence',section_complete=True)],[]
        calls=[]
        budgets=[]
        def model(conn,output_model,context,**kw):
            from app.services.material_blocks.run_budget import ACTIVE
            budgets.append(ACTIVE.get())
            request=context['request'];items=[]
            calls.append(request['expected_cells'])
            for iid,cid in request['expected_cells']:
                item=next(i for i in request['identities'] if i['identity_id']==iid)
                window=next((w for w in request['sources'] if w['source_id'] in item['allowed_source_ids']),None)
                if window is None:
                    self.assertIn([iid,cid],request['name_inference_cells'])
                    items.append(dict(identity_id=iid,class_id=cid,
                        state='member' if infer_member else 'unknown',reason='合成判断',basis=[]))
                    continue
                state='non_member' if '不属于' in window['text'] else 'member'
                if omit_first and len(calls)==1 and state=='non_member':
                    continue
                items.append(dict(identity_id=iid,class_id=cid,state=state,reason='合成出处',
                    basis=[dict(source_id=window['source_id'],quote=window['text'])]))
            return output_model.model_validate(dict(items=items)),None
        def persist_state(conn,sql,params):
            if sql.startswith('SELECT form_draft_id,owner_user_id,generation_json'):
                return deepcopy(row)
            if sql.startswith('UPDATE authoring_form_drafts'):
                if len(params)>3 and params[-1].obj!=row['generation_json']:return None
                row['generation_json']=deepcopy(params[0].obj);return dict(form_draft_id='form')
            raise AssertionError('unexpected SQL seam')
        def generation_persist(conn,**kw):
            g=deepcopy(kw['generation']);values=row['generation_json'].setdefault('generations',[])
            values[:]=[v for v in values if v['generation_key']!=g['generation_key']]+[g]
        with ExitStack() as stack:
            stack.enter_context(patch.object(bridge,'_owned_context',side_effect=lambda *a,**kw:(deepcopy(row),cp,caps)))
            stack.enter_context(patch.object(bridge,'read_sample',side_effect=lambda *a,**kw:deepcopy(enumeration)))
            stack.enter_context(patch.object(bridge,'_resolve_reference_scope',return_value=reference_scopes))
            stack.enter_context(patch.object(bridge,'_validate_references',return_value=[]))
            stack.enter_context(patch('app.services.authoring_reference_scope.propose',return_value=refs))
            stack.enter_context(patch('app.core.database.fetch_one',side_effect=persist_state))
            stack.enter_context(patch.object(cards,'inventory',return_value=docs))
            stack.enter_context(patch.object(cards,'incomplete_identities',return_value=[]))
            stack.enter_context(patch.object(cards,'setting',return_value={}))
            stack.enter_context(patch('app.services.material_blocks.confirmed_label_windows.read',side_effect=originals))
            stack.enter_context(patch('app.services.tool_runtime.reference_data_tools.label_package',return_value=(None,['label_package_unavailable'])))
            stack.enter_context(patch.object(contract_owner,'freeze_route',return_value=dict(capacity_contract=sample.frozen()['capacity_contract'])))
            call=stack.enter_context(patch('app.services.authoring_assist_service._call',side_effect=model))
            viewed=bridge.preview(None,form_draft_id='form',payload=dict(expected_revision=7,confirmation=c),user_id='u')
            self.assertEqual([viewed[k] for k in ('candidate_count','included_count','excluded_count','unknown_count','object_count')],
                [3,2,1,0,2] if infer_member else [3,1,1,1,1])
            if infer_member:
                sample_view = next(s for s in viewed['selection_samples'] if s['object_id'] == 'o3')
                self.assertIn('依据：药名推断（无说明书原文）', sample_view['reason'])
            if omit_first:
                self.assertEqual(calls[-1], [calls[0][1]])
                self.assertIsNotNone(budgets[0])
                self.assertTrue(all(b is budgets[0] for b in budgets))
            self.assertEqual(viewed['bridge_revision'],1)
            ref=viewed['scope_receipt_ref']
            repeated=bridge.preview(None,form_draft_id='form',payload=dict(expected_revision=7,confirmation=c),user_id='u')
            self.assertEqual(repeated['scope_receipt_ref'],ref)
            self.assertEqual(len(calls),3 if omit_first else 2)
            c['target']['scope_receipt_refs']={vid:{k:ref[k] for k in ('scope_key','hash','receipt_hash')}}
            saved_bridge=bridge.save_bridge(None,form_draft_id='form',payload=dict(expected_revision=7,
                expected_bridge_revision=repeated['bridge_revision'],
                request_id=str(uuid4()),confirmation=c),user_id='u')
            self.assertEqual(saved_bridge['samples'],[enumeration['sample']])
            state=bridge._state(row);semantic=deepcopy(state['target_scope_receipts'][ref['scope_key']]['receipt'])
            # Prepare invokes the real compiler and immutable generation owner;
            # only catalogue/asset persistence I/O is replaced.
            stack.enter_context(patch('app.services.general_authoring_session_service._brief_catalog',return_value=dict(catalog_revision='catalog')))
            stack.enter_context(patch.object(compile_owner,'freeze_form_assets',return_value=({'synthetic':True},dict(prepared_asset_digest='assets'),[])))
            stack.enter_context(patch.object(compile_owner,'_persist',side_effect=generation_persist))
            stack.enter_context(patch.object(compile_owner,'project_generation',side_effect=lambda g:dict(prepared_hash=g['prepared_hash'],checks_review_hash=g['checks_review_hash'])))
            prepared=bridge.prepare_bridge(None,form_draft_id='form',expected_revision=7,user_id='u')
            g=deepcopy(row['generation_json']['generations'][-1])
            saved_scope = g['target_scope_receipts'][ref['scope_key']]
            self.assertEqual(saved_scope['receipt'],semantic)
            self.assertEqual(saved_scope[sources.TARGET_LABEL_MATCHING_KEY],sources.TARGET_LABEL_MATCHING_POLICY)
            self.assertTrue(all(i.get('label_variant_lookup') for i in semantic['classification_result']['identities']))
            stack.enter_context(patch.object(compile_owner,'_result',return_value=None))
            stack.enter_context(patch('app.services.authoring_bundle_asset_service.verify_upload_sources'))
            stack.enter_context(patch('app.services.authoring_bundle_asset_service.restore_bundle',return_value={}))
            stack.enter_context(patch('app.services.authoring_bundle_asset_service._load_baseline'))
            stack.enter_context(patch.object(bridge,'trial_result',side_effect=lambda result,**kw:result))
            def apply_generation(conn,**kw):
                generated=kw['g'];generated['apply_result']=dict(skill_id='skill',version_id='skill-version')
                generation_persist(conn,generation=generated)
                return generated['apply_result']
            stack.enter_context(patch.object(compile_owner,'_apply_generation',side_effect=apply_generation))
            applied=bridge.generate_bridge(None,form_draft_id='form',expected_revision=7,
                prepared_hash=prepared['prepared_hash'],checks_review_hash=prepared['checks_review_hash'],user_id='u',store=MagicMock())
            self.assertEqual(applied,dict(skill_id='skill',version_id='skill-version'))
            g=deepcopy(row['generation_json']['generations'][-1])
            self.assertEqual(len(calls),3 if omit_first else 2)
            # Source/ACL drift is checked without another semantic classification.
            io_state['changed']=True
            with self.assertRaises(ValueError):bridge.validate_samples(None,c,caps,user_id='u',is_admin=False,checkpoint=cp,target_suggestion=proposal,state=state)
            io_state['changed']=False;io_state['denied']=True
            with self.assertRaises(ValueError):bridge.validate_samples(None,c,caps,user_id='u',is_admin=False,checkpoint=cp,target_suggestion=proposal,state=state)
            io_state['denied']=False
            # A terminal scope is the same semantic map; new pending scopes retain all.
            spec=g['candidate']['skill_spec'];contract=spec['output_schema']['result_contract']
            snap=freeze(contract,enumeration['objects'],complete=True,generation=identity,
                context=dict(general_run_id='run',encounter_id='encounter',version_id=vid),version_id='skill-version')
            declaration=spec['material_plan']['fact_preparation']['classifications'][0]
            snap.update(target_source_rows=contract['source_rows'],packet_v2=dict(fact_preparation=dict(classifications=[declaration])))
            snap['snapshot_hash']=digest({k:v for k,v in snap.items() if k!='snapshot_hash'})
            bound=dict(state='frozen',candidate_snapshot_hash=snap['snapshot_hash'],receipt=semantic);bound['hash']=digest(bound)
            stopped=runtime.terminal_preparation(snap,sample.frozen(),bound,run_id='run',reason='cancelled')
            selected = ('o1', 'o3') if infer_member else ('o1',)
            self.assertEqual(ledger.active_pairs(snap,stopped['target_selection']),[(o,cid) for o in selected for cid in snap['check_ids']])
            self.assertEqual(stopped['target_selection'],semantic)
            version=dict(skill_id='skill',skill_version_id='skill-version',authoring_meta=dict(form_source=g['bridge_source']))
            self.assertEqual(receipts.load_generation_receipt(None,version,dict(version_id=vid),snap),semantic)
            row['generation_json']['runtime_bridge']['target_scope_receipts'].clear()
            self.assertEqual(receipts.load_generation_receipt(None,version,dict(version_id=vid),snap),semantic)
            immutable=row['generation_json']['generations'][-1]
            for field in ('actor','source_version_id','receipt_hash'):
                previous=deepcopy(immutable['target_scope_receipts'][ref['scope_key']])
                immutable['target_scope_receipts'][ref['scope_key']][field]='tampered'
                with self.assertRaises(ValueError):receipts.load_generation_receipt(None,version,dict(version_id=vid),snap)
                immutable['target_scope_receipts'][ref['scope_key']]=previous
            from app.services.knowledge_source_projection_service import HostReceiptRegistry,SCOPE_SKILL_KB
            registry=HostReceiptRegistry(request_id='run',run_id='run',scope=SCOPE_SKILL_KB);registry.windowed_delivery=True
            host=SimpleNamespace(run_id='run',item_input=SimpleNamespace(conn=MagicMock(),context=dict(user_id='u',version_id=vid),
                registry=registry,source_enumeration=enumeration))
            options=dict(_packet_v2_target_scope=bound,_packet_run_input_hash=ledger.digest({}))
            stack.enter_context(patch('app.core.database.fetch_one',return_value=dict(inputs_json='{}',options_json=options)))
            stack.enter_context(patch.object(cards,'load_tool_scope',return_value=dict(documents=docs,preferences={},hospital_id=None,
                incomplete_identities=[],transition={},preferences_revision='revision',catalog_complete=True)))
            stack.enter_context(patch('app.services.check_items_contract.authorize_source',return_value=None))
            frozen=dict(sample.frozen(),fact_preparation=spec['material_plan']['fact_preparation'])
            active=runtime.prepare(host.item_input.conn,host,version,frozen,snap,dict(materials=[],coverage={},host_pairs={},pair_input_gaps=[]),
                None,lambda *a,**kw:self.fail('unknown receipt must never reclassify'),{},lambda:None)
            self.assertEqual(active['target_selection'],semantic)
            self.assertEqual(active['target_delivery']['receipt_hash'],semantic['receipt_hash'])
            self.assertTrue(all(w['source']['origin_run_id']=='run' for w in active['target_delivery']['windows'].values()))
            self.assertEqual(len(calls),3 if omit_first else 2)


class FoldedTargetScopeReceipt(unittest.TestCase):
    def setUp(self):
        from contextlib import ExitStack
        from app.services import authoring_target_scope_receipts as receipts
        from app.services import packet_v2_contract
        from app.services.material_blocks import label_catalog as cards
        from tests.support import packet_v2 as sample
        from tests.unit.test_packet_target_selection import declared

        member = sample.row(1, name='合成奧名')
        member['data_type'] = 'MEDICATION'
        member['raw_fields'].update(dosage_form='片', specification='1mg', manufacturer='合成厂家')
        self.declaration = declared()
        self.declaration.update(class_name='合成类别', definition='合成类别')
        self.declaration['target_binding']['author_quote'] = '合成类别'
        version = sample.version(1)
        self.contract = version['output_schema']['result_contract']
        self.contract['source_rows']['selections'][0]['data_types'] = ['MEDICATION']
        snapshot = sample.snapshot([member], version)
        self.enumeration = dict(identity=dict(kind='source_only', version_id='record'),
            objects={obj['object_id']: obj for obj in snapshot['objects']})

        text = '本品属于合成类别。'
        physical = dict(document_id='label', chunk_id='section', section_name='成份', start=0, end=len(text))
        window = dict(text=text, physical=physical, section_complete=True)
        product = dict(generic_name='合成奥名', dosage_form='片', specifications=['1mg'], manufacturer='合成厂家')
        document = dict(doc_id='label', card=dict(product=product), reason=None, card_hash='card',
            card_revision='revision', source_version='source', source_snapshot={})
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(receipts, 'compiled_scope', return_value=(self.declaration, self.contract)))
        stack.enter_context(patch.object(packet_v2_contract, 'freeze_route',
            return_value=dict(capacity_contract=sample.frozen()['capacity_contract'])))
        stack.enter_context(patch.object(cards, 'inventory', return_value=[document]))
        stack.enter_context(patch.object(cards, 'setting', return_value={}))
        stack.enter_context(patch.object(cards, 'incomplete_identities', return_value=[]))
        stack.enter_context(patch('app.services.material_blocks.confirmed_label_windows.read', return_value=([window], [])))
        stack.enter_context(patch('app.services.tool_runtime.reference_data_tools.label_package',
            return_value=(None, ['label_package_unavailable'])))
        self.classifier = stack.enter_context(patch('app.services.authoring_assist_service._call',
            return_value=(None, 'offline')))
        self.value = receipts.prepare(None, dict(form_draft_id='draft'), None,
            dict(packet_runtime=version['skill_config']['packet_runtime']), None, None, None, None,
            self.enumeration, user_id='u')

    def test_prepare_then_validate_a_folded_glyph_receipt(self):
        from app.services import authoring_target_scope_receipts as receipts
        from app.services.packet_classification_sources import TARGET_LABEL_MATCHING_KEY, TARGET_LABEL_MATCHING_POLICY

        self.assertEqual(receipts.validate(None, self.value, self.enumeration, self.declaration, self.contract,
            user_id='u'), self.value)
        receipt = self.value['receipt']
        classification = receipt['classification_result']
        self.assertEqual(classification[TARGET_LABEL_MATCHING_KEY], TARGET_LABEL_MATCHING_POLICY)
        identity, = classification['identities']
        self.assertEqual(identity['identity']['generic_name'], '合成奥名')
        self.assertEqual(identity['rows'][0]['raw_fields']['name'], '合成奧名')
        self.assertEqual(receipt['decisions'][0]['state'], 'included')
        self.assertEqual(len(receipt['source_keys']), 1)
        self.classifier.assert_not_called()

    def test_runtime_rechecks_a_folded_glyph_receipt(self):
        from app.services import authoring_target_scope_receipts as receipts, packet_target_runtime as runtime

        snapshot = receipts.scope_snapshot(self.enumeration, self.contract['source_rows'], self.contract['checks'],
            self.declaration)
        snapshot['objects'] = list(snapshot['objects'].values())
        runtime.verify_semantic_sources(None, 'u', snapshot, self.value['receipt'])
        self.classifier.assert_not_called()


if __name__ == '__main__':unittest.main()
