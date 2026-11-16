"""Isolated PG preparation ledger and real packet wire, synthetic sources only."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tests.unit import test_packet_v2_pg as fixture
from tests.support import packet_classification as samples
from tests.support import packet_v2 as packet_samples
from app.services import packet_classification_preparation as classes
from app.services import packet_classification_sources as sources
from app.services import packet_narrative_runtime as runtime
from app.services import workflow_v2_iteration_store as store
from app.services import per_check_packet_service as packets
from app.services import packet_v2_input as inputs
from app.services.packet_v2_contract import validate as validate_v2
from app.services.check_items_contract import digest
from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET, ToolLoopBudget


def declarations():
    values = samples.declarations('甲类', '乙类')
    for value in values:
        value['guideline_locators'] = [dict(doc_id='synthetic-guide')]
        value['source_lookup']['field_bindings'] = dict(name='name', route='route')
    return values


class ClassificationWireTests(unittest.TestCase):
    def classification_window(self):
        from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
        registry=HostReceiptRegistry(request_id='synthetic-window',run_id='synthetic-window',scope=SCOPE_SKILL_KB)
        registry.windowed_delivery=True
        text='完整合成资料窗口。'
        receipt=registry.mint(document_id='synthetic-source',document_name='合成来源',chunk_id='synthetic-chunk',page_no=1,
            usage='citation',runtime_owner='tool_runtime',origin_run_id=registry.run_id,channel='confirmed_label',
            excerpt=text,delivery_window=(3,3+len(text)),evidence_text_hash='synthetic-evidence-hash')
        original=deepcopy(registry.delivery_windows[receipt.source_ref])
        source=dict(deepcopy(original['source']),start=original['start'],end=original['end'])
        window=sources._window(text,source)
        return registry,original,dict(sources=[window])

    def test_source_window_restore_reuses_exact_minted_window_and_empty_registry(self):
        from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
        registry,original,identity=self.classification_window()
        sources.restore_windows(registry,[identity])
        self.assertEqual(registry.delivery_windows[original['source_ref']]['source'],original['source'])
        self.assertTrue(registry.delivery_windows[original['source_ref']]['returned'])
        fresh=HostReceiptRegistry(request_id='synthetic-window',run_id=registry.run_id,scope=SCOPE_SKILL_KB)
        sources.restore_windows(fresh,[identity]);sources.restore_windows(fresh,[identity])
        window=fresh.delivery_windows[original['source_ref']]
        self.assertEqual(window['source'],original['source'])
        self.assertEqual((window['start'],window['end'],window['text']),
            (original['start'],original['end'],original['text']))
        self.assertFalse(window['actually_sent'])

    def test_source_window_restore_still_rejects_real_metadata_text_and_boundaries(self):
        for field in ('channel','text','boundary'):
            registry,original,identity=self.classification_window()
            changed=identity['sources'][0]
            if field=='channel':changed['source']['channel']='other-channel'
            elif field=='text':changed['text']='另'+changed['text'][1:]
            else:
                changed['source']['start']+=1;changed['source']['end']+=1
            with self.subTest(field=field),self.assertRaises(ValueError):
                sources.restore_windows(registry,[identity])
            self.assertEqual(registry.delivery_windows[original['source_ref']],original)

    def test_old_snapshot_keeps_bytes_and_zero_classification_source_or_model_work(self):
        frozen=packet_samples.frozen(modern=True,projected=True,host_segment=True,reason_first=True)
        self.assertEqual(digest(frozen),'844d4be428fee6e0f58cbba0a79a9ae3c98a102be6d30a5bff19b4c61bd783b1')
        self.assertNotIn('classification_request_contract',frozen)
        self.assertNotIn('classification_policy',frozen)
        self.assertNotIn('classifications',frozen['fact_preparation'])
        before=json.dumps(frozen,ensure_ascii=False)
        preparation=dict(materials=[],coverage={})
        with patch.object(sources,'read',side_effect=AssertionError('old source read')), \
                patch.object(classes,'plan',side_effect=AssertionError('old classification plan')):
            model=lambda *a,**k: self.fail('old classification call')
            for owner in (runtime.prepare_classifications,packets._prepare_v2_classifications):
                args=(None,SimpleNamespace(),frozen,{},preparation)
                if owner is runtime.prepare_classifications:
                    args=(*args,{'unread-background'})
                self.assertIs(owner(*args,SimpleNamespace(),model,{},lambda:None),preparation)
        self.assertEqual(json.dumps(frozen,ensure_ascii=False),before)

    def test_local_reader_breaks_every_discontinuity_without_reordering_or_filling(self):
        from app.services.packet_classification_reader import locate
        from app.services.document_retrieval_projection_service import chunk_text_hash
        for gap in (' ', '实质缺失正文'):
            text = '【成份】完整甲。\n【性状】完整乙。' + gap + '【药理毒理】末章未封口。'
            boundary = text.index(gap) if gap != ' ' else text.index(' ')
            def hit(cid, start, end):
                value = text[start:end]
                return dict(chunk_id=cid, text=value, source_unit_id='unit',page_no=1,
                    evidence_text_hash=chunk_text_hash(value),source_ref=dict(unit_kind='block',block_id='block',
                        char_start=start,char_end=end))
            chunks = [hit('first',0,boundary), hit('after',boundary+len(gap),len(text))]
            live=dict(doc_id='d',active_parse_run_id='p',active_retrieval_projection_id='r')
            ir=dict(blocks=[dict(block_id='block',text=text)])
            sections, edges = locate(chunks,live,['成份','药理毒理'],document_ir=ir)
            self.assertEqual(len(edges),1)
            self.assertEqual([s['state'] for s in sections], ['ready','partial'])
            self.assertEqual(sections[0]['fragments'][0]['chunk_id'],'first')
            reverse, edges = locate(list(reversed(chunks)),live,['成份'],document_ir=ir)
            self.assertEqual(len(edges),1)
            self.assertEqual(edges[0]['before_chunk_id'],'first')
        bad = deepcopy(chunks[0]); bad.update(chunk_id='conflict',text='冲突',evidence_text_hash=chunk_text_hash('冲突'))
        bad['source_ref'].update(char_start=1,char_end=3)
        self.assertEqual(len(locate([chunks[0],bad],live,['成份'],document_ir=ir)[1]),1)

    def test_local_reader_delivers_tail_and_rejects_cut_cross_reference_as_boundary(self):
        from app.services.packet_classification_reader import locate
        from app.services.document_retrieval_projection_service import chunk_text_hash
        text='【成份】前段；后段明确不属于甲类。\n【性状】封口。详见【药理毒理】仅交叉引用。'
        cut=text.index('后段')
        def hit(cid,start,end):
            value=text[start:end]
            return dict(chunk_id=cid,text=value,source_unit_id='unit',page_no=1,evidence_text_hash=chunk_text_hash(value),
                source_ref=dict(unit_kind='block',block_id='block',char_start=start,char_end=end))
        live=dict(doc_id='d',active_parse_run_id='p',active_retrieval_projection_id='r')
        ir=dict(blocks=[dict(block_id='block',text=text)])
        chunks=[hit('head',0,cut),hit('tail',cut,len(text))]
        sections,_=locate(chunks,live,['成份'],document_ir=ir)
        self.assertEqual(sections[0]['state'],'ready')
        self.assertEqual([a['chunk_id'] for a in sections[0]['fragments']],['head','tail'])
        partial,_=locate(chunks[:1],live,['成份'],document_ir=ir)
        self.assertEqual(partial[0]['state'],'partial')
        at=text.index('【药理毒理】')
        section,_=locate([hit('cut',at,len(text))],live,['药理毒理'],document_ir=ir)
        self.assertEqual(section[0]['state'],'missing')

    def test_source_adapter_package_only_for_proven_missing_never_read_failure(self):
        identity=samples.identity(); identity.update(source_lookup=declarations()[0]['source_lookup'],sources=[],class_ids=['class-1'])
        host=SimpleNamespace(run_id='run',item_input=SimpleNamespace(conn=object(),context={'user_id':'actor'},registry=object()))
        package=SimpleNamespace(version='v',sqlite_sha256='sha',_cache_key=('k','{}'))
        with patch('app.services.material_blocks.label_sections.LabelReader') as reader, \
                patch('app.services.tool_runtime.reference_data_tools.label_package',return_value=(package,[])) as fallback, \
                patch('app.services.tool_runtime.reference_data_tools.package_sections',return_value=([],['label_package_no_match'])):
            reader.return_value.read_product.return_value=dict(results=[],reason_codes=['no_drug_label'],selection={})
            value=sources.read(host,identity,dict(materials=[]),lambda:None)
            fallback.assert_called_once(); self.assertTrue(value['gap_codes'])
        for reason in ('label_order_unreliable','label_projection_incomplete','label_fragment_uncitable'):
            with patch('app.services.material_blocks.label_sections.LabelReader') as reader, \
                    patch('app.services.tool_runtime.reference_data_tools.label_package',side_effect=AssertionError('read failure bypass')):
                reader.return_value.read_product.return_value=dict(results=[],reason_codes=[reason],selection={})
                value=sources.read(host,identity,dict(materials=[]),lambda:None)
                self.assertIn(reason,value['gap_codes'])

    def test_schema_requires_explicit_capability_and_binds_all_author_content(self):
        from app.services.packet_fact_preparation import Classification, FactPreparation
        version = packet_samples.version()
        declared = declarations()
        for value in declared:
            Classification.model_validate(value)
        prep = version['skill_config']['material_plan']['fact_preparation']
        prep['classifications'] = declared
        for check in version['output_schema']['result_contract']['checks']:
            check['references'] = [dict(doc_id='synthetic-guide')]
        with self.assertRaisesRegex(ValueError, 'source_tool_dependency'):
            validate_v2(version, version['output_schema']['result_contract'])
        version['tool_runtime_tools'] = dict(schema_version='tool_runtime_tools_v1', enabled_tools=['read_drug_label'])
        frozen = validate_v2(version, version['output_schema']['result_contract'])
        self.assertEqual(frozen['fact_preparation']['classifications'], declared)
        bad = deepcopy(declared[0]); bad['source_lookup']['field_bindings'] = {'guessed_argument': 'name'}
        with self.assertRaises(ValueError):
            Classification.model_validate(bad)
        old = deepcopy(prep); old.pop('classifications')
        self.assertNotIn('classifications', FactPreparation.model_validate(old).model_dump())

    def test_new_classification_request_contract_is_frozen_bound_and_unknown_or_tampered_rejected(self):
        from app.services.packet_v2_contract import bound_content,classification_snapshot
        from app.services.per_check_packet_contract import freeze_packet_version,validate_packet_snapshot
        version=packet_samples.version()
        version['skill_config']['material_plan']['fact_preparation']['classifications']=declarations()
        version['tool_runtime_tools']=dict(schema_version='tool_runtime_tools_v1',enabled_tools=['read_drug_label'])
        for check in version['output_schema']['result_contract']['checks']:
            check['references']=[dict(doc_id='synthetic-guide')]
        baseline=packet_samples.frozen()
        frozen=freeze_packet_version(version,run_id='synthetic-run',content_hash='synthetic-content',
            references=[dict(doc_id='synthetic-guide')],
            route_identity=dict(**packet_samples.ROUTE,capacity_contract=baseline['capacity_contract']))
        self.assertEqual(frozen['classification_request_contract'],'class-name-with-author-context/v1')
        self.assertEqual(bound_content(frozen)['classification_request_contract'],frozen['classification_request_contract'])
        self.assertEqual(classification_snapshot(frozen)['classification_request_contract'],frozen['classification_request_contract'])
        changed=deepcopy(frozen);changed['classification_request_contract']='unrecognized/v9'
        self.assertNotEqual(digest(bound_content(changed)),digest(bound_content(frozen)))
        with self.assertRaisesRegex(ValueError,'packet_snapshot_identity_invalid'):
            validate_packet_snapshot(changed,run_id=frozen['run_id'],version_id=frozen['skill_version_id'])
        with self.assertRaisesRegex(ValueError,'classification_request_contract_invalid'):
            classification_snapshot(changed)
        old=deepcopy(frozen);old.pop('classification_request_contract')
        self.assertNotIn('classification_request_contract',bound_content(old))
        self.assertNotIn('classification_request_contract',classification_snapshot(old))

    def wire(self):
        frozen = packet_samples.frozen(modern=True, projected=True, host_segment=True, reason_first=True)
        declared = declarations()
        frozen['fact_preparation']['classifications'] = declared
        frozen['classification_policy'] = classes.POLICY
        identity = samples.identity(text='合成属性原文足以说明这两个类别的关系。')
        row = packet_samples.row(2)
        row['row_id'] = identity['rows'][0]['row_id']
        target = packet_samples.row(1)
        snapshot = packet_samples.snapshot([target, row])
        prep = packet_samples.preparation([target, row])
        planned = classes.plan(frozen, [identity], declared, run_id=frozen['run_id'])
        result = samples.solve(classes, planned)
        prep['classification_result'] = result
        prep['materials'].extend(sources.materials(dict(result, identities=[dict(identity, class_ids=[d['id'] for d in declared])])))
        request = inputs.request(frozen, snapshot, prep, [[target['row_id'], 'c1']])
        return frozen, snapshot, prep, request

    def test_unique_label_wire_keeps_class_instructions_order_sources_and_manifest(self):
        frozen, snapshot, prep, request = self.wire()
        self.assertIn(classes.FINAL_INSTRUCTIONS, request['messages'][0]['content'])
        body = json.loads(request['messages'][1]['content'])
        keys = list(body)
        self.assertLess(keys.index('background_do_not_answer'), keys.index('declared_class_members'))
        self.assertLess(keys.index('declared_class_members'), keys.index('response_requirements'))
        self.assertEqual(inputs.validate_manifest(request['manifest']), request['messages'])
        self.assertEqual(body['background_do_not_answer'][0]['classification_annotations'][0]['method'], 'a')
        material = next(m for m in request['manifest']['host_map'].values() if m.get('classification_source_id'))
        self.assertEqual(material['wire_kind'], 'reference')
        changed = deepcopy(request['manifest'])
        changed['classification_binding']['result']['cells'][0]['state'] = 'unknown'
        changed['manifest_hash'] = digest({k:v for k,v in changed.items() if k != 'manifest_hash'})
        with self.assertRaises(ValueError):
            inputs.validate_manifest(changed)

    def test_source_adapter_does_not_bypass_identity_or_permission_gaps_with_package(self):
        identity = samples.identity()
        identity.update(source_lookup=declarations()[0]['source_lookup'], sources=[], class_ids=['class-1'])
        host = SimpleNamespace(run_id='synthetic-run', item_input=SimpleNamespace(conn=object(), context={'user_id':'synthetic'}, registry=object()))
        for code in ('needs_product_confirmation', 'label_access_denied', 'label_source_changed'):
            with self.subTest(code=code), patch('app.services.material_blocks.label_sections.LabelReader') as reader, \
                    patch('app.services.tool_runtime.reference_data_tools.label_package', side_effect=AssertionError('gap bypass')):
                reader.return_value.read_product.return_value = dict(results=[], reason_codes=[code])
                value = sources.read(host, identity, dict(materials=[]), lambda: None)
                self.assertEqual(value['gap_codes'], [code])
                self.assertEqual(value['sources'], [])


class ClassificationPageWireTests(unittest.TestCase):
    def wire(self, *, projected=True):
        from app.services.packet_v2_contract import bound_content
        frozen=packet_samples.frozen(modern=True,projected=projected,host_segment=True,reason_first=True)
        declared=declarations()
        frozen['fact_preparation']['classifications']=declared
        frozen['classification_policy']=classes.POLICY
        frozen['classification_projection']=dict(schema_version=classes.PAGE_PROJECTION,
            date_bindings={'SYNTHETIC':dict(point='date')},asset_hash='synthetic')
        identities=[samples.identity(i,text=None if i==4 else '合成资料原文，需要逐格判别。',facets={'code':str(i)}) for i in range(1,5)]
        for i,item in enumerate(identities):
            item['class_ids']=[d['id'] for d in declared]
            item['rows'][0]['raw_fields'].update(data_type='SYNTHETIC',date='2026-01-01')
            item['rows'][0]['context_fields']=['name','date','route']
            if item['sources']:
                item['sources'].append(samples.source_window('unused-'+str(i),'未被任何分类格引用的合成原文。'))
        target=packet_samples.row(1)
        background=[packet_samples.row(n+2) for n in range(len(identities))]
        for row,item in zip(background,identities):
            row.update(row_id=item['rows'][0]['row_id'],raw_fields=deepcopy(item['rows'][0]['raw_fields']))
        rows=[target,*background]
        prep=packet_samples.preparation(rows)
        for row,material in zip(rows,prep['materials']):
            row['sources'][0]['char_end']=material['source']['end']
        snapshot=packet_samples.snapshot(rows)
        snapshot['packet_v2']=bound_content(frozen)
        snapshot['snapshot_hash']=digest({k:v for k,v in snapshot.items() if k!='snapshot_hash'})
        planned=classes.plan(frozen,identities,declared,run_id=frozen['run_id'])
        by_id={i['identity_id']:i for i in planned['identities']}
        positive=identities[0]['identity_id']
        outputs=[classes.process(segment,samples.response([samples.answer(by_id[iid],cid,
            state='member' if iid==positive else 'non_member') for iid,cid in segment['expected_cells']]))
            for segment in planned['segments']]
        prep['classification_result']=classes.finalize(planned,outputs)
        prep['materials'].extend(sources.materials(prep['classification_result']))
        return frozen,snapshot,prep,[[target['row_id'],'c1']]

    def test_used_cell_basis_includes_all_negative_and_unknown_keeps_original_scope(self):
        frozen,snapshot,prep,pairs=self.wire()
        original=deepcopy(prep['classification_result'])
        request=inputs.request(frozen,snapshot,prep,pairs)
        mapping=request['manifest']['host_map']
        kept={m['classification_source_id'] for m in mapping.values() if m.get('classification_source_id')}
        self.assertEqual(kept,{b['source_id'] for c in original['cells'] for b in c['basis']})
        self.assertEqual(len(kept),3)  # positive plus two all-negative identities
        self.assertFalse(any(sid.startswith('unused-') for sid in kept))
        body=json.loads(request['messages'][1]['content'])
        annotations=[r for r in body['background_do_not_answer'] if r.get('classification_annotations')]
        self.assertEqual(len(annotations),1)
        for value in body['declared_class_members']:
            self.assertEqual(value['non_member_identity_count'],2)
            self.assertEqual(value['unresolved_identity_count'],1)
            self.assertEqual(len(value['source_scope']['background_row_refs']),4)
            self.assertEqual(list(value)[:4],['class_id','class_name','definition','groups'])
            self.assertEqual(len(value['groups'][0]['日期区间重叠（含同日）']),1)
            self.assertEqual(value['groups'][0]['original_date_fields'],dict(date='2026-01-01'))
            self.assertEqual(value['groups'][0]['日期区间重叠（含同日）'][0]['original_fields']['date'],'2026-01-01')
            self.assertNotIn('members',value)
            self.assertNotIn('by_target',value)
            self.assertNotIn('date_comparison_notice',value)
        self.assertEqual(inputs.validate_manifest(request['manifest']),request['messages'])
        self.assertEqual(prep['classification_result'],original)
        self.assertEqual(len(sources.materials(original)),6)  # sealed preparation unchanged

    def test_class_tagged_shared_material_and_ordinary_sources_are_never_trimmed(self):
        frozen,snapshot,prep,pairs=self.wire()
        unused=[m for m in prep['materials'] if m.get('classification_source_id','').startswith('unused-')]
        ordinary=deepcopy(unused[0]);ordinary.pop('classification_source_id');ordinary.pop('classification_row_ids')
        ordinary['check_ids']=[]
        prep['materials'].append(ordinary)
        unused[1]['annotations']=[dict(check_ids=['c1'],note='其他材料所有者依赖')]
        unused[1]['object_ids']=[pairs[0][0]]
        request=inputs.request(frozen,snapshot,prep,pairs)
        delivered=list(request['manifest']['host_map'].values())
        self.assertTrue(any(m.get('annotations')==unused[1]['annotations'] for m in delivered))
        self.assertTrue(any(m['text']==ordinary['text'] and not m.get('classification_source_id') for m in delivered))
        self.assertIn(unused[0]['classification_source_id'],{m.get('classification_source_id') for m in delivered})
        self.assertTrue(any(m['kind']=='local_rule' for m in delivered))
        inputs.validate_manifest(request['manifest'])

    def test_repair_and_check_page_reproject_same_sources_before_ref_count(self):
        frozen,snapshot,prep,pairs=self.wire()
        primary=inputs.request(frozen,snapshot,prep,pairs)
        repaired=inputs.request(frozen,snapshot,prep,pairs,round_index=1,repairs=[dict(object_id=pairs[0][0],check_id='c1')])
        self.assertEqual(primary['manifest']['host_map'],repaired['manifest']['host_map'])
        self.assertEqual(json.loads(primary['messages'][1]['content'])['declared_class_members'],
            json.loads(repaired['messages'][1]['content'])['declared_class_members'])
        inputs.validate_manifest(repaired['manifest'])
        # A declaration for a different page cannot keep unused references.
        result=prep['classification_result']
        only=sources.materials(result,{result['identities'][0]['rows'][0]['row_id']},check_ids=['absent'],used_only=True)
        self.assertEqual(only,[])
        # A later repair page has a different target; current targets must leave
        # the background matrix and every remaining negative basis stays.
        new_pairs=[[result['identities'][0]['rows'][0]['row_id'],'c1']]
        later=inputs.request(frozen,snapshot,prep,new_pairs,round_index=2,repairs=[dict(object_id=new_pairs[0][0],check_id='c1')])
        inputs.validate_manifest(later['manifest'])
        table=json.loads(later['messages'][1]['content'])['declared_class_members'][0]
        self.assertEqual([table['groups'][0][name] for name in
            ('日期区间重叠（含同日）','不重叠','日期不可比较')],[[],[],[]])
        self.assertEqual((table['non_member_identity_count'],table['unresolved_identity_count']),(2,1))
        self.assertEqual(len([m for m in later['manifest']['host_map'].values() if m.get('classification_source_id')]),2)

    def test_target_snapshot_source_and_policy_tampering_fail_in_same_projection_owner(self):
        frozen,snapshot,prep,pairs=self.wire()
        request=inputs.request(frozen,snapshot,prep,pairs)
        binding=request['manifest']['classification_binding'];mapping=request['manifest']['host_map']
        mutations=[lambda b:b['target_rows'][0]['raw_fields'].update(date='2026-02-01'),
            lambda b:b['projection']['date_bindings']['SYNTHETIC'].update(point='name'),
            lambda b:b['target_rows'][0].update(refs=['E9999']),
            lambda b:b['target_snapshot']['objects'][0]['members'][0]['raw_fields'].update(date='2026-02-01')]
        for mutate in mutations:
            changed=deepcopy(binding);mutate(changed)
            with self.assertRaises(ValueError):
                inputs._classification_project(changed,mapping,pairs)
        changed=deepcopy(mapping)
        ref=binding['target_rows'][0]['refs'][0]
        changed[ref]['source']['end']+=1
        with self.assertRaisesRegex(ValueError,'classification_target_source_not_delivered'):
            inputs._classification_project(binding,changed,pairs)
        frozen['classification_projection']['schema_version']='unknown'
        with self.assertRaisesRegex(ValueError,'classification_projection_invalid'):
            inputs.request(frozen,snapshot,prep,pairs)

    def test_merged_physical_target_window_still_binds_every_original_row(self):
        frozen,snapshot,prep,pairs=self.wire()
        target=deepcopy(snapshot['objects'][0]['members'][0]);target['row_id']='second-original'
        target['raw_fields']['date']='2026-01-02'
        snapshot['objects'][0]['members'].append(target)
        snapshot['snapshot_hash']=digest({k:v for k,v in snapshot.items() if k!='snapshot_hash'})
        prep['materials'][0]['object_ids'].append(target['row_id'])
        request=inputs.request(frozen,snapshot,prep,pairs)
        for table in json.loads(request['messages'][1]['content'])['declared_class_members']:
            self.assertEqual([len(t['日期区间重叠（含同日）']) for t in table['groups']],[1,0])
            self.assertEqual([len(t['不重叠']) for t in table['groups']],[0,1])
            self.assertEqual(table['groups'][0]['target_ref'],table['groups'][1]['target_ref'])
            self.assertEqual([t['original_date_fields'] for t in table['groups']],
                [dict(date='2026-01-01'),dict(date='2026-01-02')])
        inputs.validate_manifest(request['manifest'])

    def test_multiple_target_sources_keep_full_ref_order_and_frozen_row_binding(self):
        frozen,snapshot,prep,pairs=self.wire()
        second=deepcopy(prep['materials'][0])
        second['source']['source_ref']='second-delivered-target-span'
        prep['materials'].append(second)
        request=inputs.request(frozen,snapshot,prep,pairs)
        binding=request['manifest']['classification_binding']
        refs=binding['target_rows'][0]['refs']
        self.assertEqual(len(refs),2)
        for table in json.loads(request['messages'][1]['content'])['declared_class_members']:
            group=table['groups'][0]
            self.assertEqual(group['target_ref'],refs[0])
            self.assertEqual(group['target_refs'],refs)
            self.assertEqual(group['original_date_fields'],dict(date='2026-01-01'))
        self.assertEqual(inputs.validate_manifest(request['manifest']),request['messages'])
        changed=deepcopy(binding)
        changed['target_rows'][0]['refs']=refs[:1]
        with self.assertRaisesRegex(ValueError,'classification_target_rows_changed'):
            inputs._classification_project(changed,request['manifest']['host_map'],pairs)

    def test_encoded_and_projected_forms_share_date_table_revalidation(self):
        from tests.unit.test_packet_v2_projection import refresh_manifest
        from app.services.packet_v2_capacity import validate_count
        for projected in (False,True):
            frozen,snapshot,prep,pairs=self.wire(projected=projected)
            for material in prep['materials']:
                if material['kind']=='source_row' and material['object_ids'][0]!=pairs[0][0]:
                    material['text']='name: '+'合成共同背景字段'*400+'\ndate: 2026-01-01'
                    material['source']['end']=len(material['text'])
                    # Background comparison uses sealed row dates, not parsed text.
            with patch.object(inputs,'plain_fits',return_value=False):
                request=inputs.request(frozen,snapshot,prep,pairs)
            self.assertIsInstance(json.loads(request['messages'][1]['content'])['background_do_not_answer'],dict)
            self.assertEqual(inputs.validate_manifest(request['manifest']),request['messages'])
            self.assertEqual(validate_count(frozen,request['messages'],request['capacity_receipt']),request['capacity_receipt'])
            mutations=[lambda g:g['日期区间重叠（含同日）'].pop(),
                lambda g:g['日期区间重叠（含同日）'][0].update(ref='E9999'),
                lambda g:g['original_date_fields'].update(date='2026-01-02')]
            for mutate in mutations:
                body=json.loads(request['messages'][1]['content'])
                mutate(body['declared_class_members'][0]['groups'][0])
                changed=deepcopy(request['manifest'])
                refresh_manifest(changed,body)
                with self.assertRaisesRegex(ValueError,'classification_member_table_changed'):
                    inputs.validate_manifest(changed)

    def test_missing_policy_keeps_exact_legacy_request_despite_live_asset_change(self):
        frozen,snapshot,prep,_=ClassificationWireTests().wire()
        pairs=[[snapshot['objects'][0]['object_id'],'c1']]
        before=inputs.request(frozen,snapshot,prep,pairs)
        with patch('app.services.patient_record_snapshots.classification_date_bindings',side_effect=AssertionError('replay live asset')):
            after=inputs.request(frozen,snapshot,prep,pairs)
            self.assertEqual(inputs.validate_manifest(after['manifest']),after['messages'])
        self.assertEqual(before,after)
        self.assertNotIn('projection',after['manifest']['classification_binding'])
        self.assertNotIn('classification_projection',frozen)

    def test_new_freeze_binds_explicit_asset_roles_and_hash_old_freeze_stays_absent(self):
        from app.services.packet_v2_contract import bound_content
        version=packet_samples.version()
        version['skill_config']['material_plan']['fact_preparation']['classifications']=declarations()
        version['tool_runtime_tools']=dict(schema_version='tool_runtime_tools_v1',enabled_tools=['read_drug_label'])
        for check in version['output_schema']['result_contract']['checks']:
            check['references']=[dict(doc_id='synthetic-guide')]
        from app.services.per_check_packet_contract import freeze_packet_version
        baseline=packet_samples.frozen()
        frozen=freeze_packet_version(version,run_id='synthetic-run',content_hash='synthetic-content',
            references=[dict(doc_id='synthetic-guide')],
            route_identity=dict(**packet_samples.ROUTE,capacity_contract=baseline['capacity_contract']))
        policy=frozen['classification_projection']
        self.assertEqual(policy['schema_version'],classes.PAGE_PROJECTION)
        self.assertEqual(set(policy['date_bindings']['V_MEDICATION'].values()),{'execution_date','order_start_date','order_end_date'})
        self.assertEqual(bound_content(frozen)['classification_projection'],policy)
        self.assertNotIn('classification_projection',packet_samples.frozen())


class ClassificationRuntimePG(unittest.TestCase):
    setUpClass = classmethod(fixture.PacketV2PG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.PacketV2PG.tearDownClass.__func__)
    connection = fixture.PacketV2PG.connection
    client = fixture.PacketV2PG.client
    upload = fixture.PacketV2PG.upload
    encounter = fixture.PacketV2PG.encounter
    readable = fixture.PacketV2PG.readable
    install_original = fixture.PacketV2PG.install_original
    preview = fixture.PacketV2PG.preview
    create_version = fixture.PacketV2PG.create_version
    seed = fixture.PacketV2PG.seed
    read = fixture.PacketV2PG.read
    freeze = fixture.PacketV2PG.freeze
    confirm = fixture.PacketV2PG.confirm
    set_rows = fixture.PacketV2PG.set_rows
    setUp = fixture.PacketV2PG.setUp
    model = fixture.PacketV2PG.model

    def mint_classification_source(self, host, identity):
        """Synthetic content, genuine signed receipt and unchanged registry gate."""
        registry=host.item_input.registry
        text='完整合成分类依据，不是身份名称。'
        receipt=registry.mint(document_id='source-'+identity['identity_id'],document_name='合成类别依据',
            chunk_id='chunk-'+identity['identity_id'],page_no=1,usage='citation',runtime_owner='tool_runtime',
            origin_run_id=host.run_id,channel='read_skill_rules',excerpt=text,delivery_window=(0,len(text)))
        window=registry.delivery_windows[receipt.source_ref]
        value=deepcopy(identity)
        value['sources']=[sources._window(text,dict(deepcopy(window['source']),start=0,end=len(text)))]
        return value

    def parent(self):
        with patch.object(packets, 'dispatch_items', return_value=None):
            response = self.preview(self.version_id)
        self.assertEqual(response.status_code, 200, response.text)
        return response.headers['X-Run-Id']

    def stage(self, rid, *, text=None):
        frozen, identities, declared, _ = samples.fixture(count=2, names=('甲类', '乙类'),
            **({'text':text} if text is not None else {}))
        frozen.update(run_id=rid, skill_version_id=self.version_id, classification_policy=classes.POLICY)
        frozen['fact_preparation']['classifications'] = declared
        planned = classes.plan(frozen, identities, declared, run_id=rid)
        host = SimpleNamespace(run_id=rid, item_input=SimpleNamespace(context=dict(user_id=self.owner, encounter_id=self.eid, version_id=self.vid)))
        return frozen, identities, declared, planned, host

    def call(self, frozen, planned, host, *, model=None):
        def classify(messages, tools, **kwargs):
            self.assertEqual(tools, [])
            self.assertEqual(kwargs['source_context']['stage'], classes.KIND)
            self.assertEqual(kwargs['packet_v2_snapshot']['stage'], classes.KIND)
            budget = ACTIVE_TOOL_LOOP_BUDGET.get()
            budget.reserve_attempt(budget.payload(messages, tools, kwargs))
            budget.input_sent(messages)
            body = json.loads(messages[1]['content'])
            windows = {w['source_id']: w for w in body['sources']}
            identities = {i['identity_id']: i for i in body['identities']}
            items = []
            for iid, cid in body['expected_cells']:
                sid = identities[iid]['allowed_source_ids'][0]
                items.append(dict(identity_id=iid, class_id=cid, state='member', reason='合成来源分类',
                    basis=[dict(source_id=sid, quote=windows[sid]['text'])]))
            return samples.response(items)
        with self.connection() as conn:
            return runtime.prepare(conn, host, frozen, {}, {}, ToolLoopBudget(SimpleNamespace()), model or classify,
                {}, lambda: None, kind=classes.KIND, planned=planned)

    def coordinator(self, *, malformed=False, semantic=False, conflict=False):
        rid=self.parent(); frozen,_,_,_,host=self.stage(rid)
        declared=declarations(); frozen['fact_preparation']['classifications']=declared
        rows=[packet_samples.row(1),packet_samples.row(2)]
        if conflict:
            frozen['fact_preparation'].pop('scope_annotation',None)
            base=deepcopy(frozen['fact_preparation']['source_sets'][0])
            base.pop('exact_names_ref',None);base['field_value_sets']={}
            frozen['fact_preparation']['source_sets']=[dict(base,id='one',data_types=['ONE']),dict(base,id='two',data_types=['TWO'])]
            rows[0]['data_type']='ONE'; rows[1]['data_type']='TWO'
            declared[0]['source_set_refs']=['one'];declared[1]['source_set_refs']=['two']
            declared[1]['source_lookup']['sections']=['另一真实章节']
        calls=[]; reads=[]
        def read(host,identity,preparation,check):
            reads.append(identity['identity_id'])
            return self.mint_classification_source(host,identity)
        def classify(messages,tools,**kwargs):
            self.assertEqual(tools,[]); budget=ACTIVE_TOOL_LOOP_BUDGET.get()
            budget.reserve_attempt(budget.payload(messages,tools,kwargs));budget.input_sent(messages)
            body=json.loads(messages[1]['content']);calls.append(body['expected_cells'])
            items=[]
            if not malformed or len(calls)>1:
                for iid,cid in body['expected_cells']:
                    source=next(v for v in body['identities'] if v['identity_id']==iid)['allowed_source_ids'][0]
                    items.append(dict(identity_id=iid,class_id=cid,state='unknown' if semantic else 'member',reason='合成依据',
                        basis=[] if semantic else [dict(source_id=source,quote=body['sources'][0]['text'])]))
            return samples.response(items)
        with self.connection() as conn, patch.object(sources,'read',side_effect=read):
            from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
            host.item_input.conn=conn
            host.item_input.registry=HostReceiptRegistry(request_id=rid,run_id=rid,scope=SCOPE_SKILL_KB)
            host.item_input.registry.windowed_delivery=True
            host.item_input.source_enumeration=dict(all_rows=rows,complete=True)
            prep=dict(materials=[],coverage={})
            first=runtime.prepare_classifications(conn,host,frozen,{},prep,{rows[0]['row_id']},ToolLoopBudget(SimpleNamespace()),classify,{},lambda:None)
            if conflict:
                with self.assertRaisesRegex(ValueError,'source_lookup_conflict'):
                    runtime.prepare_classifications(conn,host,frozen,{},first,{r['row_id'] for r in rows},ToolLoopBudget(SimpleNamespace()),classify,{},lambda:None)
                self.assertEqual(len(reads),1)
                return
            second=runtime.prepare_classifications(conn,host,frozen,{},first,{r['row_id'] for r in rows},ToolLoopBudget(SimpleNamespace()),classify,{},lambda:None)
            self.assertEqual(len(reads),1)
            self.assertEqual(len(second['classification_result']['identities']),1)
            self.assertEqual(len(second['classification_result']['identities'][0]['rows']),2)
            self.assertEqual(len(calls),2 if malformed else 1)
            # Signed repair supplements are sufficient for terminal rebuilding;
            # this pure path must not reopen a source or call classification.
            with patch.object(sources,'read',side_effect=AssertionError('terminal read')):
                restored=packets._classification_from_receipt(first,packets._classification_receipt(second),frozen,host)
            self.assertEqual(restored['classification_result'],second['classification_result'])
            return first,second

    def test_coordinator_monotonic_same_identity_rows_and_one_format_repair(self):
        self.coordinator(malformed=True)

    def test_coordinator_semantic_unknown_is_not_repaired_on_new_page(self):
        self.coordinator(semantic=True)

    def test_coordinator_new_class_cannot_reuse_different_requested_sections(self):
        self.coordinator(conflict=True)

    def continue_repair_boundary(self, boundary='original_sealed'):
        from app.services import general_task_service as tasks
        from app.core.database import loads_json
        declared=declarations()
        self.content['skill_config']['material_plan']['fact_preparation']['classifications']=declared
        self.content['tool_runtime_tools']=dict(schema_version='tool_runtime_tools_v1',enabled_tools=['read_drug_label'])
        for check in self.content['output_schema']['result_contract']['checks']:
            check['references']=[dict(doc_id='synthetic-guide')]
        self.create_version()
        calls=[]; original_prepare=runtime.prepare; root={}
        def read(host,identity,preparation,check):
            return self.mint_classification_source(host,identity)
        def model(messages,tools,**kwargs):
            self.assertEqual(kwargs['source_context']['stage'],classes.KIND)
            budget=ACTIVE_TOOL_LOOP_BUDGET.get()
            budget.reserve_attempt(budget.payload(messages,tools,kwargs));budget.input_sent(messages)
            body=json.loads(messages[1]['content']);calls.append(deepcopy(body['expected_cells']))
            identities={v['identity_id']:v for v in body['identities']}
            windows={v['source_id']:v for v in body['sources']}
            semantic=boundary=='semantic_root' or boundary=='semantic_correction' and len(calls)>1
            pairs=body['expected_cells'] if semantic or len(calls)>1 else body['expected_cells'][:1]
            if boundary=='bad_correction' and len(calls)>1:
                pairs=[]
            return samples.response([dict(identity_id=i,class_id=c,state='unknown' if semantic else 'member',reason='原文依据',
                basis=[] if semantic else [dict(source_id=identities[i]['allowed_source_ids'][0],
                    quote=windows[identities[i]['allowed_source_ids'][0]]['text'])]) for i,c in pairs])
        def interrupt(*args,**kwargs):
            planned=kwargs.get('planned',{})
            if kwargs.get('kind')==classes.KIND and planned.get('repair_of') and boundary=='raw_response':
                with patch.object(classes,'process',side_effect=RuntimeError('synthetic_after_raw_response_commit')):
                    return original_prepare(*args,**kwargs)
            value=original_prepare(*args,**kwargs)
            if kwargs.get('kind')==classes.KIND and not planned.get('repair_of') and not root:
                root.update(plan=deepcopy(planned),result=deepcopy(value['classification_result']),
                    reference=deepcopy(value['classification_ref']),frozen=deepcopy(args[2]),
                    context=deepcopy(args[1].item_input.context))
                if boundary in ('plan_pending','sent_unknown'):
                    repair=classes.plan(args[2],planned['identities'],declared,run_id=args[1].run_id,
                        pending_cells=root['result']['repairable_cells'],repair_of=root['result']['result_hash'])
                    self.seed_correction(args[0],args[1],args[2],repair,sent_unknown=boundary=='sent_unknown')
                if boundary in ('original_sealed','plan_pending','sent_unknown','semantic_root'):
                    raise RuntimeError('synthetic_after_original_classification_seal')
            if planned.get('repair_of') and boundary in ('correction_sealed','bad_correction','semantic_correction'):
                raise RuntimeError('synthetic_after_correction_seal')
            return value
        with patch('app.services.per_check_packet_retrieval.prepare_v2_references',return_value=([],[])), \
                patch('app.services.per_check_packet_retrieval.freeze_references',return_value=[dict(doc_id='synthetic-guide')]), \
                patch.object(sources,'read',side_effect=read), \
                patch.object(packets,'dispatch_items',return_value=None),patch.object(tasks,'_call_llm_with_tools',side_effect=model):
            with patch.object(runtime,'prepare',side_effect=interrupt):
                response=self.preview(self.version_id)
            self.assertEqual(response.status_code,200,response.text)
            rid=response.headers['X-Run-Id']
            with self.connection() as conn:
                parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
                self.assertNotIn('_packet_v2_preparation',loads_json(parent['options_json'],{}))
                saved=conn.execute('SELECT preparation_key,plan_json,result_json FROM record_narrative_preparations WHERE owner_run_id=%s',(rid,)).fetchall()
            self.assertEqual(len(saved),1 if boundary in ('original_sealed','semantic_root') else 2)
            self.assertTrue(any(row['result_json'] for row in saved))
            self.assertEqual(bool(root['result']['repairable_cells']),boundary!='semantic_root')
            success=next((c for c in root['result']['cells'] if c['state']=='member'),root['result']['cells'][0])
            before_continue=len(calls)
            with self.connection() as conn,patch.object(tasks._EXECUTOR,'submit',side_effect=lambda fn,*a:fn(*a)):
                packets.continue_parent(conn,rid,user_id=self.owner)
            expected_calls=1 if boundary in ('sent_unknown','semantic_root') else 2
            self.assertEqual(len(calls),expected_calls)
            if boundary in ('original_sealed','plan_pending'):
                self.assertEqual(len(calls)-before_continue,1)
            else:
                self.assertEqual(len(calls),before_continue)
            if expected_calls==2:self.assertEqual(calls[1],root['result']['repairable_cells'])
            with self.connection() as conn:
                saved=conn.execute('SELECT preparation_key,plan_json,result_json FROM record_narrative_preparations WHERE owner_run_id=%s',(rid,)).fetchall()
                parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
            repairs=[loads_json(row['plan_json'],{}) for row in saved if loads_json(row['plan_json'],{}).get('repair_of')]
            self.assertEqual(len(repairs),0 if boundary=='semantic_root' else 1)
            if repairs:
                self.assertEqual(repairs[0]['repair_of'],root['result']['result_hash'])
                self.assertEqual(repairs[0]['identities'],root['plan']['identities'])
                self.assertEqual(repairs[0]['expected_cells'],root['result']['repairable_cells'])
                expected_key=self.classification_key(root['frozen'],repairs[0],root['context'])
                self.assertEqual(next(r['preparation_key'] for r in saved if loads_json(r['plan_json'],{})==repairs[0]),expected_key)
            result=loads_json(parent['output_object_json'],{})['classification_result']
            self.assertEqual(next(c for c in result['cells'] if classes.pair(c)==classes.pair(success)),success)
            if boundary in ('sent_unknown','bad_correction','semantic_correction','semantic_root'):
                self.assertIn('unknown',{c['state'] for c in result['cells']})
            else:
                self.assertEqual({c['state'] for c in result['cells']},{'member'})
            with self.connection() as conn,patch.object(tasks._EXECUTOR,'submit',side_effect=lambda fn,*a:fn(*a)):
                packets.continue_parent(conn,rid,user_id=self.owner)
            self.assertEqual(len(calls),expected_calls)

    def classification_key(self, frozen, planned, context):
        domain={k:context.get(k) for k in ('user_id','tenant_id','organization_id')}
        record={k:context.get(k) for k in ('encounter_id','version_id','parse_run_id','structure_id','file_sha256','source_manifest')}
        return classes.preparation_key(frozen,planned,isolation_domain=domain,record_ref=record)

    def seed_correction(self, conn, host, frozen, planned, *, sent_unknown=False):
        """Persist native plan/dispatch boundaries without replacing its owners."""
        from app.core.database import dumps_json, utc_now_iso
        key=self.classification_key(frozen,planned,host.item_input.context)
        now=utc_now_iso()
        conn.execute('''INSERT INTO record_narrative_preparations(preparation_key,owner_run_id,plan_json,created_at,updated_at)
            VALUES(%s,%s,%s,%s,%s)''',(key,host.run_id,dumps_json(planned),now,now))
        if sent_unknown:
            for index,segment in enumerate(planned['segments']):
                store.insert_table(conn,host.run_id,index,dict(item_key=segment['segment_id'],preparation_key=key,
                    plan_hash=planned['plan_hash'],segment=segment),profile=store.NARRATIVE_PROFILE,iteration_node_id='prepare:'+key)
            conn.commit()
            for item in store.narrative_items(conn,key):
                item=store.update_table(conn,item,status='running',retry=True)
                store.begin_narrative_call(conn,item)
                store.narrative_transport_event(conn,item,dict(event='delivery_observed'))
        conn.commit()
        return key

    def test_continue_recovers_correction_after_original_result_seal(self):
        self.continue_repair_boundary()

    def test_continue_recovers_pending_correction_plan_with_one_send(self):
        self.continue_repair_boundary('plan_pending')

    def test_continue_never_resends_unknown_correction_send(self):
        self.continue_repair_boundary('sent_unknown')

    def test_continue_replays_committed_raw_correction_with_zero_new_calls(self):
        self.continue_repair_boundary('raw_response')

    def test_continue_reuses_sealed_correction_with_zero_new_calls(self):
        self.continue_repair_boundary('correction_sealed')

    def test_continue_never_recursively_repairs_bad_correction(self):
        self.continue_repair_boundary('bad_correction')

    def test_continue_never_recursively_repairs_semantic_unknown_correction(self):
        self.continue_repair_boundary('semantic_correction')

    def test_continue_does_not_repair_semantic_unknown_root(self):
        self.continue_repair_boundary('semantic_root')

    def resumed_coordinator(self, *, source_changed=False):
        """Real run-local PG locks and registries; no window/authority mocks."""
        from app.core.database import loads_json
        from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
        rid=self.parent();frozen,_,_,_,base_host=self.stage(rid)
        declared=declarations();frozen['fact_preparation']['classifications']=declared
        rows=[packet_samples.row(1),packet_samples.row(2),packet_samples.row(3,name='乙')]
        calls=[];reads=[];root={};guard=threading.Lock();original_prepare=runtime.prepare
        def host_for(conn):
            registry=HostReceiptRegistry(request_id=rid,run_id=rid,scope=SCOPE_SKILL_KB)
            registry.windowed_delivery=True
            return SimpleNamespace(run_id=rid,item_input=SimpleNamespace(conn=conn,registry=registry,
                context=deepcopy(base_host.item_input.context),source_enumeration=dict(all_rows=rows,complete=True)))
        def read(host,identity,preparation,check):
            with guard:reads.append(identity['identity_id'])
            return self.mint_classification_source(host,identity)
        def classify(messages,tools,**kwargs):
            budget=ACTIVE_TOOL_LOOP_BUDGET.get()
            budget.reserve_attempt(budget.payload(messages,tools,kwargs));budget.input_sent(messages)
            body=json.loads(messages[1]['content'])
            with guard:
                calls.append(deepcopy(body['expected_cells']));first=len(calls)==1
            identities={i['identity_id']:i for i in body['identities']}
            windows={w['source_id']:w for w in body['sources']}
            expected=body['expected_cells'][:1] if first else body['expected_cells']
            return samples.response([dict(identity_id=i,class_id=c,state='member',reason='合成原文依据',
                basis=[dict(source_id=identities[i]['allowed_source_ids'][0],
                    quote=windows[identities[i]['allowed_source_ids'][0]]['text'])]) for i,c in expected])
        def interrupt(*args,**kwargs):
            value=original_prepare(*args,**kwargs)
            if not root:
                root.update(plan=deepcopy(kwargs['planned']),result=deepcopy(value['classification_result']))
                raise RuntimeError('synthetic_after_root_seal')
            return value
        prep=dict(materials=[],coverage={})
        with patch.object(sources,'read',side_effect=read):
            with self.connection() as conn,patch.object(runtime,'prepare',side_effect=interrupt):
                with self.assertRaisesRegex(RuntimeError,'synthetic_after_root_seal'):
                    runtime.prepare_classifications(conn,host_for(conn),frozen,{},prep,{rows[0]['row_id']},
                        ToolLoopBudget(SimpleNamespace()),classify,{},lambda:None)
            self.assertEqual(len(calls),1)
            if source_changed:
                with self.connection() as conn:
                    host=host_for(conn)
                    # Current authorization rejects this real signed window.
                    # Both restore_windows and authorize_source execute normally.
                    host.item_input.context['skill_rule_basis']='author_check_quote/v2'
                    with self.assertRaisesRegex(ValueError,'classification_source_changed:skill_rule_reference_not_allowed'):
                        runtime.prepare_classifications(conn,host,frozen,{},prep,{rows[0]['row_id']},
                            ToolLoopBudget(SimpleNamespace()),classify,{},lambda:None)
                self.assertEqual(len(calls),1)
            else:
                def resume(_):
                    with self.connection() as conn:
                        return runtime.prepare_classifications(conn,host_for(conn),frozen,{},prep,{r['row_id'] for r in rows},
                            ToolLoopBudget(SimpleNamespace()),classify,{},lambda:None)
                with ThreadPoolExecutor(max_workers=2) as pool:
                    values=list(pool.map(resume,range(2)))
                self.assertEqual(len(calls),3)
                self.assertEqual(calls[1],root['result']['repairable_cells'])
                old_identity=root['plan']['identities'][0]['identity_id']
                self.assertTrue(all(i!=old_identity for i,c in calls[2]))
                self.assertEqual(len(reads),2)
                original_success=next(c for c in root['result']['cells'] if c['state']=='member')
                for value in values:
                    result=value['classification_result']
                    self.assertEqual(len(result['cells']),4)
                    self.assertEqual({c['state'] for c in result['cells']},{'member'})
                    self.assertEqual(next(c for c in result['cells'] if classes.pair(c)==classes.pair(original_success)),original_success)
                    self.assertEqual(len(next(i for i in result['identities'] if i['identity_id']==old_identity)['rows']),2)
            with self.connection() as conn:
                saved=conn.execute('SELECT preparation_key,plan_json FROM record_narrative_preparations WHERE owner_run_id=%s',(rid,)).fetchall()
            repair_plans=[loads_json(r['plan_json'],{}) for r in saved if loads_json(r['plan_json'],{}).get('repair_of')]
            self.assertEqual(len(repair_plans),0 if source_changed else 1)
            if repair_plans:
                self.assertEqual(repair_plans[0]['identities'],root['plan']['identities'])
                self.assertEqual(repair_plans[0]['repair_of'],root['result']['result_hash'])
                self.assertEqual(repair_plans[0]['expected_cells'],root['result']['repairable_cells'])
                expected_key=self.classification_key(frozen,repair_plans[0],base_host.item_input.context)
                self.assertEqual(next(r['preparation_key'] for r in saved if loads_json(r['plan_json'],{})==repair_plans[0]),expected_key)

    def test_concurrent_resume_with_new_background_preserves_original_correction_key(self):
        self.resumed_coordinator()

    def test_resume_revalidates_original_source_authority_before_any_correction(self):
        self.resumed_coordinator(source_changed=True)

    def test_real_preview_repair_new_background_and_terminal_replay_no_new_reads(self):
        from app.services import general_task_service as tasks
        self.set_rows(2)
        declared=declarations()
        self.content['skill_config']['material_plan']['fact_preparation']['classifications']=declared
        self.content['tool_runtime_tools']=dict(schema_version='tool_runtime_tools_v1',enabled_tools=['read_drug_label'])
        for check in self.content['output_schema']['result_contract']['checks']:
            check['references']=[dict(doc_id='synthetic-guide')]
        self.create_version()
        requests=[]
        def model(messages,tools,**kwargs):
            self.assertNotEqual(kwargs['source_context'].get('stage'),classes.KIND,'unknown source called model')
            requests.append(deepcopy(messages))
            response=self.model(messages,tools,**kwargs)
            if len(requests)==1:
                body=json.loads(response['content'])
                quote='"quote": '+json.dumps(body['items'][0]['basis'][0]['quote'],ensure_ascii=False)
                response['content']=response['content'].replace(quote,quote+', "quote": "冲突合成片段"',1)
            return response
        with patch('app.services.per_check_packet_retrieval.prepare_v2_references',return_value=([],[])), \
                patch('app.services.per_check_packet_retrieval.freeze_references',return_value=[dict(doc_id='synthetic-guide')]), \
                patch('app.services.tool_runtime.reference_data_tools.label_package',return_value=(None,['label_package_unavailable'])), \
                patch.object(tasks,'_call_llm_with_tools',side_effect=model):
            response=self.preview(self.version_id)
        self.assertEqual(response.status_code,200,response.text)
        rid=response.headers['X-Run-Id']
        with self.connection() as conn:
            parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
            report=json.loads(parent['output_object_json'] or '{}')
            self.assertIn('items',report,parent['error_text'])
        self.assertEqual(len(requests),2)
        primary=json.loads(requests[0][1]['content']); repair=json.loads(requests[1][1]['content'])
        self.assertNotIn('declared_class_members',primary)
        self.assertTrue(repair['declared_class_members'])
        self.assertEqual(repair['declared_class_members'][0]['unresolved_identity_count'],1)
        self.assertEqual(repair['declared_class_members'][0]['notice'],'尚未识别')
        self.assertIn(classes.FINAL_INSTRUCTIONS,requests[1][0]['content'])
        self.assertEqual(len(report['classification_result']['identities']),1)
        from app.services.check_items_contract import validate_saved
        validate_saved(report)
        with self.connection() as conn, patch.object(tasks._EXECUTOR,'submit',side_effect=lambda fn,*a:fn(*a)), \
                patch.object(sources,'read',side_effect=AssertionError('terminal source read')), \
                patch.object(tasks,'_call_llm_with_tools',side_effect=AssertionError('terminal model')):
            packets.continue_parent(conn,rid,user_id=self.owner)
        with self.connection() as conn:
            after=conn.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
        self.assertEqual(json.loads(after['output_object_json'])['classification_result'],report['classification_result'])
        # Simulate loss of only the parent aggregation after sealed repair
        # checkpoints persisted. The terminal owner must read them, not resume.
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='failed',output=NULL,output_object_json=NULL WHERE run_id=%s",(rid,))
        with patch.object(sources,'read',side_effect=AssertionError('terminal source read')), \
                patch.object(runtime,'prepare_classifications',side_effect=AssertionError('terminal preparation')), \
                patch.object(tasks,'_call_llm_with_tools',side_effect=AssertionError('terminal model')):
            with self.connection() as conn:
                conn.execute('SET TRANSACTION READ ONLY')
                failed=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
                projected=packets.project_terminal_v2_result(conn,failed)
                recovered=json.loads(projected['output_object_json'] or '{}')
                self.assertEqual(recovered['classification_result'],report['classification_result'])
                self.assertEqual(recovered['classification_delivery'],report['classification_delivery'])
            from app.services import packet_result_recovery_service as recovery
            self.addCleanup(recovery._scheduled.discard,rid)
            with patch.object(packets,'project_terminal_v2_result',wraps=packets.project_terminal_v2_result) as owner, \
                    patch.object(tasks._EXECUTOR,'submit') as queued:
                detail=self.http.get('/api/v1/skill-editor/previews/'+rid)
            self.assertEqual(detail.status_code,200,detail.text)
            self.assertEqual(owner.call_count,0)
            self.assertEqual(queued.call_count,1)
        with self.connection() as conn:
            still=conn.execute('SELECT status,output,output_object_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
        self.assertEqual(still,dict(status='failed',output=None,output_object_json=None))
        # Execute the existing worker's real projector and full-report CAS in
        # this same isolated schema; only its connection factory is redirected.
        import time
        marker=dict(state='running',attempt_id='synthetic-recovery',attempts=1)
        with self.connection() as conn:
            conn.execute('UPDATE general_runs SET options_json=(options_json::jsonb || jsonb_build_object(%s::text,%s::jsonb))::text WHERE run_id=%s',
                (recovery.KEY,json.dumps(marker),rid))
        with patch.object(recovery,'_connection',side_effect=lambda **kw:self.connection()), \
                patch.object(sources,'read',side_effect=AssertionError('worker source read')), \
                patch.object(runtime,'prepare_classifications',side_effect=AssertionError('worker classification')), \
                patch.object(tasks,'_call_llm_with_tools',side_effect=AssertionError('worker model')):
            recovery._persist_child(rid,marker['attempt_id'],time.monotonic()+30)
            detail=self.http.get('/api/v1/skill-editor/previews/'+rid)
        self.assertEqual(detail.status_code,200,detail.text)
        self.assertEqual(detail.json()['output_object']['classification_result'],report['classification_result'])
        with self.connection() as conn:
            saved=conn.execute('SELECT options_json,output_object_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
        self.assertEqual(json.loads(saved['options_json'])[recovery.KEY]['state'],'saved')
        self.assertEqual(json.loads(saved['output_object_json'])['classification_result'],report['classification_result'])

    def test_run_key_isolation_same_run_reuse_and_signed_response_recovery(self):
        rid = self.parent()
        frozen, identities, declared, planned, host = self.stage(rid)
        first = self.call(frozen, planned, host)
        key = first['classification_ref']['preparation_key']
        again = self.call(frozen, planned, host)
        self.assertEqual(again['classification_ref']['new_calls'], 0)
        self.assertEqual(first['classification_result'], again['classification_result'])
        with self.connection() as conn:
            items = store.narrative_items(conn, key)
            conn.execute('UPDATE record_narrative_preparations SET result_json=NULL WHERE preparation_key=%s', (key,))
            conn.execute('UPDATE workflow_v2_iteration_items SET result_json=NULL WHERE iteration_node_id=%s', ('prepare:' + key,))
        recovered = self.call(frozen, planned, host)
        self.assertEqual(recovered['classification_ref']['new_calls'], 0)
        self.assertEqual(first['classification_result'], recovered['classification_result'])
        other = self.stage(self.parent())
        second = self.call(other[0], other[3], other[4])
        self.assertNotEqual(key, second['classification_ref']['preparation_key'])
        self.assertGreater(second['classification_ref']['new_calls'], 0)

    def test_all_failed_matrix_repair_has_distinct_plan_and_one_real_new_stub_call(self):
        frozen, identities, declared, planned, host = self.stage(self.parent())
        def bad(messages, tools, **kwargs):
            ACTIVE_TOOL_LOOP_BUDGET.get().input_sent(messages)
            return samples.response([])
        first = self.call(frozen, planned, host, model=bad)
        result = first['classification_result']
        self.assertEqual(len(result['repairable_cells']), 4)
        repaired_plan = classes.plan(frozen, identities, declared, run_id=host.run_id,
            pending_cells=result['repairable_cells'], repair_of=result['result_hash'])
        self.assertNotEqual(planned['plan_hash'], repaired_plan['plan_hash'])
        repaired = self.call(frozen, repaired_plan, host)
        self.assertEqual(repaired['classification_ref']['new_calls'], 1)
        self.assertEqual({c['state'] for c in classes.merge_results([result, repaired['classification_result']])['cells']}, {'member'})
        self.assertEqual(self.call(frozen, repaired_plan, host)['classification_ref']['new_calls'], 0)

    def test_same_run_concurrent_same_plan_has_one_provider_stub_attempt(self):
        frozen, identities, declared, planned, host = self.stage(self.parent())
        with ThreadPoolExecutor(max_workers=2) as pool:
            values = list(pool.map(lambda _: self.call(frozen, planned, host), range(2)))
        self.assertEqual(sum(v['classification_ref']['new_calls'] for v in values), 1)
        self.assertEqual(values[0]['classification_result'], values[1]['classification_result'])

    def test_b_and_semantic_unknown_do_not_create_classification_correction(self):
        frozen, identities, declared, planned, host = self.stage(self.parent(), text='本对象属于甲类。')
        declared=declared[:1]
        frozen['fact_preparation']['classifications']=declared
        planned=classes.plan(frozen,identities,declared,run_id=host.run_id)
        self.assertEqual(planned['segments'], [])
        value = self.call(frozen, planned, host, model=lambda *a, **k: self.fail('b model call'))
        self.assertEqual(value['classification_ref']['new_calls'], 0)
        self.assertEqual(value['classification_result']['repairable_cells'], [])
        frozen, identities, declared, planned, host = self.stage(self.parent())
        def unknown(messages, tools, **kwargs):
            ACTIVE_TOOL_LOOP_BUDGET.get().input_sent(messages)
            body = json.loads(messages[1]['content'])
            return samples.response([dict(identity_id=i, class_id=c, state='unknown', reason='原文不足', basis=[])
                for i,c in body['expected_cells']])
        value = self.call(frozen, planned, host, model=unknown)
        self.assertEqual(value['classification_result']['repairable_cells'], [])
        self.assertEqual(self.call(frozen, planned, host)['classification_ref']['new_calls'], 0)

    def test_tool_dependency_normal_freeze_and_reader_unknown_without_available_source(self):
        from app.services.material_blocks import label_catalog
        from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
        from app.services.patient_record_run_context import start_run_context
        tools = self.content.get('tool_runtime_tools') or {}
        enabled = tools.get('enabled_tools', []) if isinstance(tools, dict) else tools
        self.content['tool_runtime_tools'] = dict(schema_version='tool_runtime_tools_v1', enabled_tools=[*enabled, 'read_drug_label'])
        self.create_version()
        rid = self.parent()
        with self.connection() as conn:
            scope = label_catalog.load_tool_scope(conn, rid, self.owner)
            self.assertEqual(scope['run_id'], rid)
            self.assertEqual(scope['actor'], self.owner)
            context, _, _ = start_run_context(conn, rid)
            registry = HostReceiptRegistry(request_id=rid, run_id=rid, scope=SCOPE_SKILL_KB)
            registry.windowed_delivery = True
            host = SimpleNamespace(run_id=rid, item_input=SimpleNamespace(conn=conn, context=context, registry=registry))
            identity = samples.identity()
            identity.update(source_lookup=declarations()[0]['source_lookup'], class_ids=['class-1'], sources=[])
            with patch('app.services.tool_runtime.reference_data_tools.label_package', return_value=(None, ['label_package_unavailable'])):
                value = sources.read(host, identity, dict(materials=[]), lambda: None)
            self.assertEqual(value['sources'], [])
            self.assertTrue(value['gap_codes'])
