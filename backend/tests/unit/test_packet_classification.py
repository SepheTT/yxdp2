"""Source-bound matrices and current-page projections; no model/network calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest

from tests.support.packet_classification import (DOMAIN_FACETS, answer, cell_map, declarations,
    expected_pairs, fixture, identity, page_mapping, response, solve, source_window)
from app.services import packet_classification_preparation as classification
from app.services.check_items_contract import digest
from app.services.packet_v2_capacity import count_request
from app.services.packet_v2_contract import extraction_snapshot


class ClassificationContractTests(unittest.TestCase):
    def test_name_inference_is_object_neutral_bound_to_raw_identity_and_has_no_quote(self):
        for domain in DOMAIN_FACETS:
            with self.subTest(domain=domain):
                frozen, _, declared, run = fixture(domain=domain)
                frozen['classification_request_contract'] = 'class-name-with-author-context/v2'
                item = identity(domain=domain, text=None, gap_codes=['source_retrieval_no_hit'])
                name_field = {'medication':'drug_name','charge':'item_name','laboratory':'test_name'}[domain]
                declared[0]['identity_fields'] = [name_field]
                declared[0]['source_lookup']['field_bindings'] = {'name':name_field,'spec':'specification'}
                if domain != 'medication':
                    declared[0]['source_lookup']['tool_name'] = 'synthetic_reference'
                item['rows'][0].update(verified=True)
                item['rows'][0]['raw_fields'].update({name_field:'合成原始名称', 'specification':'合成规格', 'dose':'禁止进入请求'})
                plan = classification.plan(frozen, [item], declared, run_id=run)
                segment, = plan['segments']
                body = json.loads(segment['request']['messages'][1]['content'])
                self.assertEqual(body['identities'][0]['identity'], {'name':'合成原始名称','specification':'合成规格'})
                self.assertEqual(body['sources'], [])
                reply = dict(identity_id=item['identity_id'],class_id='class-1',state='member',reason='合成判断',basis=[])
                result = classification.finalize(plan,[classification.process(segment,response([reply]))])
                value, = result['cells']
                self.assertEqual((value['state'],value['method'],value['basis']),('member','name_inference',[]))
                self.assertIn('source_retrieval_no_hit', value['gap_codes'])
                label = (classification.NAME_INFERENCE_BASIS if domain == 'medication'
                    else classification.OBJECT_NAME_INFERENCE_BASIS)
                mapping = page_mapping([item])
                self.assertEqual(classification.project(result,mapping)['members'][0]['members'][0]['basis_label'],label)
                reply['state'] = 'non_member'
                negative = classification.finalize(plan,[classification.process(segment,response([reply]))])
                annotation, = next(iter(classification.project(negative,mapping)['annotations_by_ref'].values()))
                self.assertEqual((annotation['state'],annotation['basis_label']),('non_member',label))
                reply['basis'] = [dict(source_id='fabricated',quote='合成的假引文')]
                rejected = classification.process(segment,response([reply]))
                self.assertEqual(rejected['cells'][0]['state'],'unknown')
                self.assertEqual(rejected['cells'][0]['gap_codes'],['classification_source_not_allowed'])
                item['gap_codes'] = ['label_access_denied']
                self.assertEqual(classification.plan(frozen,[item],declared,run_id=run)['segments'],[])

    def plan(self, identities=None, *, names=('甲类',), run_id='synthetic-run', pending_cells=None):
        f, defaults, decls, _ = fixture(names=names)
        return classification.plan(f, identities or defaults, decls,run_id=run_id,pending_cells=pending_cells)

    def test_class_name_request_keeps_shared_author_qualifiers_for_three_object_families(self):
        context='甲类含复方成分时仍纳入，但明确否定项除外；乙类只在条件乙满足时纳入。'
        for domain in DOMAIN_FACETS:
            with self.subTest(domain=domain):
                f,items,decls,run=fixture(domain=domain,names=('甲类','乙类'))
                f['classification_request_contract']='class-name-with-author-context/v1'
                for declared in decls:declared['definition']=context
                before=deepcopy(decls)
                p=classification.plan(f,items,decls,run_id=run)
                request=p['segments'][0]['request'];body=json.loads(request['messages'][1]['content'])
                self.assertEqual(body['classes'],[dict(id=d['id'],class_name=d['class_name'],
                    definition=d['class_name'],author_context=context) for d in decls])
                self.assertEqual(p['declarations'],before);self.assertEqual(decls,before)
                system=request['messages'][0]['content']
                for wording in ('类名为主要定义','author_context','否定','条件','例外','不能忽略'):
                    self.assertIn(wording,system)
                self.assertEqual(request['capacity_receipt'],count_request(extraction_snapshot(f),request['messages']))
                self.assertEqual(body['identities'][0]['allowed_source_ids'],[items[0]['sources'][0]['source_id']])
                single=classification.plan(f,items,decls[:1],run_id=run)
                self.assertEqual(json.loads(single['segments'][0]['request']['messages'][1]['content'])['classes'][0]['author_context'],context)
                # A single explicit definition has exactly the same preservation rule.
                decls[0]['definition']='甲类仅在条件甲满足时纳入；明确否定或例外项不计入。'
                one=classification.plan(f,items,decls[:1],run_id=run)
                self.assertEqual(json.loads(one['segments'][0]['request']['messages'][1]['content'])['classes'][0]['author_context'],decls[0]['definition'])

    def test_class_name_request_does_not_broaden_b_or_source_and_unknown_contracts(self):
        f,items,decls,run=fixture(names=('甲类','乙类'))
        f['classification_request_contract']='class-name-with-author-context/v1'
        for d in decls:d['definition']='甲类仅限方式甲；乙类仅限方式乙，明确例外不计入。'
        items[0]['sources'][0]=source_window('allowed','本对象属于甲类。')
        p=classification.plan(f,items,decls,run_id=run)
        self.assertEqual(p['deterministic_cells'],[])
        segment=p['segments'][0]
        wrong=answer(items[0]);wrong['basis'][0]['source_id']='neighbor-not-allowed'
        out=classification.process(segment,response([wrong,answer(items[0],'class-2',state='unknown')]))
        self.assertEqual([c['state'] for c in out['cells']],['unknown','unknown'])
        self.assertIn('classification_source_not_allowed',out['cells'][0]['gap_codes'])
        self.assertEqual(out['cells'][1]['gap_codes'],['classification_semantic_unknown'])
        bare=classification.plan(f,items,declarations('甲类'),run_id=run)
        self.assertEqual(bare['segments'],[]);self.assertEqual(bare['deterministic_cells'][0]['method'],'b')
        items[0]['sources']=[]
        no_source=classification.finalize(classification.plan(f,items,decls,run_id=run),[])
        self.assertEqual({c['state'] for c in no_source['cells']},{'unknown'})
        f['classification_request_contract']='unrecognized/v9'
        with self.assertRaisesRegex(ValueError,'classification_request_contract_invalid'):
            classification.plan(f,items,decls,run_id=run)
        with self.assertRaisesRegex(ValueError,'classification_request_contract_invalid'):
            classification.segment_request(f,decls,segment)

    def test_legacy_request_and_entire_recomputed_plan_keep_frozen_bytes(self):
        golden={'medication':'f6302bb0734ead56fa59fce1d6e77de0962115827dbd5d715597210478a9de69',
            'charge':'b4ef00c77a2fe59fcd48b63f2562593169744dbcc4979a05909fe7bbb887fd28',
            'laboratory':'403e895ae3f82de7fede54736b033c096f4bb2c74ecb83d836c540c53ba9a51d'}
        for domain,expected_digest in golden.items():
            with self.subTest(domain=domain):
                f,items,decls,run=fixture(domain=domain,count=2,names=('甲类','乙类'))
                for d in decls:d['definition']='甲类只含属性甲，否定项不纳入；乙类以属性乙为准，条件不足无法确定。'
                self.assertNotIn('classification_request_contract',f)
                p=classification.plan(f,items,decls,run_id=run)
                self.assertEqual(digest(p),expected_digest)
                replay=classification.plan(f,p['identities'],decls,run_id=run,pending_cells=p['expected_cells'],repair_of=p.get('repair_of'))
                self.assertEqual(replay,p)
                request=p['segments'][0]['request']
                self.assertEqual(request['messages'][0]['content'],classification.SYSTEM)
                self.assertEqual(json.loads(request['messages'][1]['content'])['classes'],
                    [{k:d[k] for k in ('id','class_name','definition')} for d in decls])

    def test_three_synthetic_schemas_use_same_matrix_and_source_envelope(self):
        for domain in DOMAIN_FACETS:
            with self.subTest(domain=domain):
                items = [identity(1,domain=domain,text='本对象属于甲类。'),
                    identity(2,domain=domain,text='本对象不属于甲类。',facets={'code':'other'}),
                    identity(3,domain=domain,text=None,facets={'code':'unknown'},gap_codes=['source_not_found'])]
                p = self.plan(items)
                self.assertEqual(p['preparation_kind'],'classification_prepare/v1')
                self.assertEqual(p['segments'],[])
                result = classification.finalize(p,[])
                cells = cell_map(result)
                self.assertEqual([cells[i['identity_id'],'class-1']['state'] for i in items],
                    ['member','non_member','unknown'])
                self.assertEqual([cells[i['identity_id'],'class-1']['method'] for i in items],['b','b','unknown'])
                self.assertTrue(result['complete'])
                classification.validate_result(result,run_id='synthetic-run',declarations=declarations())

    def test_explicit_positive_and_negative_atomic_predicates_need_no_segments(self):
        for sentence,state in [('本对象属于甲类。','member'),('本品为甲类。','member'),
                ('本项目是甲类。','member'),('本对象不属于甲类。','non_member'),
                ('本品不是甲类。','non_member'),('本项目并非甲类。','non_member')]:
            with self.subTest(sentence=sentence):
                item=identity(text=sentence)
                result=classification.finalize(self.plan([item]),[])
                cell=cell_map(result)[item['identity_id'],'class-1']
                self.assertEqual((cell['state'],cell['method']),(state,'b'))
                self.assertIn(cell['basis'][0]['quote'],sentence)
                self.assertEqual(result['segments'],[])

    def test_cooccurrence_condition_negation_scope_and_class_prefix_are_not_b(self):
        for text in ['用于甲类患者。','与甲类合用。','本篇目录有甲类，另述属性。',
                '若本对象属于甲类，则另行处理。','本对象属于甲类时另行处理。',
                '本对象不属于甲类时另行处理。','不能据此认定本对象属于甲类。',
                '本对象属于甲类扩展。','本对象属于非甲类。']:
            with self.subTest(text=text):
                p=self.plan([identity(text=text)])
                self.assertEqual(p['deterministic_cells'],[])
                self.assertEqual(len(p['segments']),1)

    def test_atomic_sentence_with_additional_context_requires_source_classification(self):
        for separator in ['。','；','\n']:
            with self.subTest(separator=separator):
                p=self.plan([identity(text=f'合成说明{separator}本对象属于甲类。')])
                self.assertEqual(p['deterministic_cells'],[])
                self.assertEqual(len(p['segments']),1)

    def test_b_cannot_ignore_definition_or_same_window_or_next_window_qualifier(self):
        f,_,declared,run=fixture()
        cases=[]
        limited=deepcopy(declared);limited[0]['definition']='仅方式甲的甲类对象计入；方式乙不计入。'
        cases.append((identity(text='本对象属于甲类。仅限方式乙。',facets={'route':'方式乙'}),limited))
        cases.append((identity(text='本对象属于甲类，以上表述不成立。'),declared))
        other=identity(text='本对象属于甲类。')
        other['sources'].append(source_window('limitation','以上表述仅限方式乙；方式甲不计入。'))
        cases.append((other,declared))
        for item,definitions in cases:
            with self.subTest(definitions=definitions,text=item['sources'][0]['text']):
                p=classification.plan(f,[item],definitions,run_id=run)
                self.assertEqual(p['deterministic_cells'],[])
                self.assertEqual(len(p['segments']),1)
                self.assertEqual(p['segments'][0]['request']['source_map'][item['sources'][0]['source_id']]['text'],item['sources'][0]['text'])
        only_row=identity(text='本对象属于甲类，以上表述不成立。',material_kind='source_row')
        result=classification.finalize(self.plan([only_row]),[])
        self.assertEqual(result['cells'][0]['state'],'unknown')

    def test_conflicting_atomic_sources_are_unknown_without_model_guess(self):
        item=identity(text='本对象属于甲类。')
        item['sources'].append(source_window('opposite','本对象不属于甲类。'))
        p=self.plan([item])
        result=classification.finalize(p,[])
        cell=cell_map(result)[item['identity_id'],'class-1']
        self.assertEqual(p['segments'],[])
        self.assertEqual(cell['state'],'unknown')
        self.assertTrue(any('conflict' in code for code in cell['gap_codes']))

    def test_multiple_classes_can_both_be_members(self):
        item=identity(text='本对象属于甲类。本对象属于乙类。')
        result=solve(classification,self.plan([item],names=('甲类','乙类')))
        self.assertEqual({c['class_id']:c['state'] for c in result['cells']},
            {'class-1':'member','class-2':'member'})

    def test_missing_reference_does_not_classify_from_name_or_erase_precise_gap(self):
        for gap in ['source_not_found','source_acl_denied','identity_ambiguous','source_read_failed']:
            with self.subTest(gap=gap):
                item=identity(text=None,gap_codes=[gap])
                p=self.plan([item]);cell=classification.finalize(p,[])['cells'][0]
                self.assertEqual(p['segments'],[])
                self.assertEqual(cell['state'],'unknown')
                self.assertIn(gap,cell['gap_codes'])

    def test_source_row_only_supports_explicit_atomic_statement(self):
        plain=identity(text='合成名称与规格，未写类别。',material_kind='source_row')
        p=self.plan([plain])
        self.assertEqual(p['segments'],[])
        self.assertEqual(classification.finalize(p,[])['cells'][0]['state'],'unknown')
        atomic=identity(text='本对象属于甲类。',material_kind='source_row')
        p=self.plan([atomic])
        self.assertEqual(p['segments'],[])
        self.assertEqual(classification.finalize(p,[])['cells'][0]['state'],'member')

    def test_incomplete_window_cannot_prove_non_membership(self):
        item=identity(text='本对象不属于甲类。',complete=False)
        p=self.plan([item])
        self.assertEqual(p['segments'],[])
        self.assertEqual(classification.finalize(p,[])['cells'][0]['state'],'unknown')

    def test_full_identity_facets_and_same_name_routes_methods_remain_separate(self):
        for domain,field,changed in [('medication','route','合成其他途径'),
                ('charge','unit','合成其他计费单位'),('laboratory','method','合成方法乙')]:
            with self.subTest(domain=domain):
                a=identity(1,domain=domain)
                b=identity(2,domain=domain,facets={field:changed})
                p=self.plan([a,b]);result=solve(classification,p)
                self.assertEqual(len(result['identities']),2)
                self.assertNotEqual(a['identity_id'],b['identity_id'])
                for item in result['identities']:
                    original=next(i for i in [a,b] if i['identity_id']==item['identity_id'])
                    self.assertEqual(item['identity'],original['identity'])
                self.assertEqual(set(cell_map(result)),{(i['identity_id'],'class-1') for i in [a,b]})

    def test_batches_have_at_most_eight_identities_and_cover_all_cells_once(self):
        f,items,decls,run=fixture(count=17,names=('甲类','乙类'))
        p=classification.plan(f,items,decls,run_id=run)
        self.assertGreaterEqual(len(p['segments']),3)
        pairs=expected_pairs(p)
        self.assertEqual(len(pairs),34)
        self.assertEqual(len(set(pairs)),34)
        for segment in p['segments']:
            self.assertLessEqual(len({i for i,c in segment['expected_cells']}),8)
            self.assertTrue(segment['request']['capacity_receipt'])

    def test_real_token_budget_splits_before_eight_and_never_truncates_source(self):
        f,items,decls,run=fixture(count=3)
        budget=extraction_snapshot(f)['capacity_contract']['input_budget']
        # Byte-upper counting is the real synthetic fixture policy.  Each
        # complete ASCII window fits; two windows exceed the same budget.
        text='SYNTHETIC_WINDOW_BEGIN '+('x'*int(budget*.58))+' SYNTHETIC_WINDOW_END'
        for item in items:
            item['sources']=[source_window(item['sources'][0]['source_id'],text)]
        p=classification.plan(f,items,decls,run_id=run)
        self.assertEqual(len(p['segments']),3)
        for segment in p['segments']:
            request=segment['request']
            self.assertEqual(len({i for i,c in segment['expected_cells']}),1)
            self.assertIn(text,json.dumps(request['messages'],ensure_ascii=False))
            actual=count_request(extraction_snapshot(f),request['messages'])
            self.assertEqual(request['capacity_receipt'],actual)
            self.assertLessEqual(actual['input_upper_tokens'],budget)

    def test_oversized_single_identity_is_unknown_without_text_truncation(self):
        f,items,decls,run=fixture()
        budget=extraction_snapshot(f)['capacity_contract']['input_budget']
        items[0]['sources']=[source_window('large','x'*(budget+1000))]
        p=classification.plan(f,items,decls,run_id=run)
        self.assertEqual(p['segments'],[])
        self.assertEqual(p['identities'][0]['sources'][0]['text'],items[0]['sources'][0]['text'])
        cell=classification.finalize(p,[])['cells'][0]
        self.assertEqual(cell['state'],'unknown')
        self.assertTrue(any('capacity' in code for code in cell['gap_codes']))

    def test_plan_hash_binds_run_facets_source_and_context(self):
        f,items,decls,run=fixture()
        original=classification.plan(f,items,decls,run_id=run)
        for change in ['run','facet','text','context']:
            changed=deepcopy(items)
            if change=='facet':changed[0]['identity']['route']='另一途径'
            elif change=='text':changed[0]['sources']=[source_window('new','另一个完整原文窗口。')]
            elif change=='context':changed[0]['rows'][0]['raw_fields']['original_end']='另一原始值'
            candidate=classification.plan(f,changed,decls,run_id=run+'-other' if change=='run' else run)
            with self.subTest(change=change):self.assertNotEqual(candidate['plan_hash'],original['plan_hash'])

    def test_response_reordering_is_merged_by_stable_pair_not_position(self):
        f,items,decls,run=fixture(count=2,names=('甲类','乙类'))
        p=classification.plan(f,items,decls,run_id=run);segment=p['segments'][0]
        raw=[answer(items[0],'class-1'),answer(items[0],'class-2',state='non_member'),
            answer(items[1],'class-1',state='unknown'),answer(items[1],'class-2')]
        result=classification.process(segment,response(list(reversed(raw))))
        self.assertEqual(result['repairable_cells'],[])
        expected={(r['identity_id'],r['class_id']):r['state'] for r in raw}
        self.assertEqual({pair:c['state'] for pair,c in cell_map(result).items()},expected)

    def test_missing_duplicate_and_extra_cells_do_not_shift_valid_neighbor(self):
        f,items,decls,run=fixture(count=2,names=('甲类','乙类'))
        p=classification.plan(f,items,decls,run_id=run);segment=p['segments'][0]
        good=answer(items[0],'class-1')
        duplicate=answer(items[1],'class-1')
        extra=answer(items[0],'not-a-declared-class')
        foreign=deepcopy(good);foreign['identity_id']='not-a-sent-identity'
        out=classification.process(segment,response([duplicate,good,extra,deepcopy(duplicate),foreign]))
        cells=cell_map(out)
        self.assertEqual(cells[items[0]['identity_id'],'class-1']['state'],'member')
        broken={(items[0]['identity_id'],'class-2'),(items[1]['identity_id'],'class-1'),(items[1]['identity_id'],'class-2')}
        self.assertEqual({tuple(p) for p in out['repairable_cells']},broken)
        self.assertTrue(all(cells[p]['state']=='unknown' for p in broken))
        self.assertGreaterEqual(len(out['rejected']),2)

    def test_other_identity_unsent_or_fabricated_quote_fails_only_its_cell(self):
        for error in ['other_identity','unsent','fabricated','name_only','stitched']:
            with self.subTest(error=error):
                f,items,decls,run=fixture(count=2)
                p=classification.plan(f,items,decls,run_id=run);segment=p['segments'][0]
                bad=answer(items[0]);good=answer(items[1])
                if error=='other_identity':bad['basis'][0]=deepcopy(good['basis'][0])
                elif error=='unsent':bad['basis'][0]['source_id']='not-sent-window'
                elif error=='fabricated':bad['basis'][0]['quote']='这句话并未出现在合成原文。'
                elif error=='name_only':bad['basis'][0]['quote']=items[0]['identity']['name']
                else:bad['basis'][0]['quote']='合成属性描述编码为测试值'
                out=classification.process(segment,response([bad,good]));cells=cell_map(out)
                self.assertEqual(cells[items[0]['identity_id'],'class-1']['state'],'unknown')
                self.assertEqual(cells[items[1]['identity_id'],'class-1']['state'],'member')
                self.assertEqual({tuple(p) for p in out['repairable_cells']},{(items[0]['identity_id'],'class-1')})

    def test_host_explicitly_bound_shared_window_is_valid_for_both_identities(self):
        f,items,decls,run=fixture(count=2)
        shared=source_window('shared','合成共享原文：两个身份允许使用的范围描述。')
        for item in items:item['sources']=[deepcopy(shared)]
        p=classification.plan(f,items,decls,run_id=run)
        result=solve(classification,p)
        self.assertEqual({c['state'] for c in result['cells']},{'member'})

    def test_name_only_quote_does_not_become_classification_basis_when_present_in_source(self):
        item=identity(text='合成同名对象。其他合成属性须结合完整原文判断。')
        p=self.plan([item]);segment=p['segments'][0]
        raw=answer(item,quote=item['identity']['name'])
        out=classification.process(segment,response([raw]))
        self.assertEqual(out['cells'][0]['state'],'unknown')
        self.assertEqual({tuple(pair) for pair in out['repairable_cells']},{(item['identity_id'],'class-1')})

    def test_invalid_state_type_downgrades_its_cell_without_crashing_valid_neighbor(self):
        for bad_state in [[],{},['member'],{'state':'member'},None,True,42]:
            with self.subTest(state=bad_state):
                f,items,decls,run=fixture(count=2)
                p=classification.plan(f,items,decls,run_id=run);segment=p['segments'][0]
                bad=answer(items[0]);bad['state']=bad_state
                out=classification.process(segment,response([bad,answer(items[1])]))
                cells=cell_map(out)
                self.assertEqual(cells[items[0]['identity_id'],'class-1']['state'],'unknown')
                self.assertEqual(cells[items[1]['identity_id'],'class-1']['state'],'member')
                self.assertEqual({tuple(pair) for pair in out['repairable_cells']},{(items[0]['identity_id'],'class-1')})

    def test_semantic_unknown_is_complete_and_not_repairable(self):
        p=self.plan();segment=p['segments'][0]
        item=p['identities'][0]
        processed=classification.process(segment,response([answer(item,state='unknown')]))
        self.assertEqual(processed['repairable_cells'],[])
        result=classification.finalize(p,[processed])
        self.assertTrue(result['complete'])
        self.assertEqual(result['cells'][0]['state'],'unknown')

    def test_pending_cells_only_reasks_invalid_cells_and_preserves_other_classes(self):
        f,items,decls,run=fixture(count=2,names=('甲类','乙类'))
        p=classification.plan(f,items,decls,run_id=run);segment=p['segments'][0]
        valid=[answer(items[0],'class-1'),answer(items[1],'class-1'),answer(items[1],'class-2',state='unknown')]
        processed=classification.process(segment,response(valid))
        self.assertEqual({tuple(x) for x in processed['repairable_cells']},{(items[0]['identity_id'],'class-2')})
        repair=classification.plan(f,items,decls,run_id=run,pending_cells=processed['repairable_cells'])
        self.assertEqual(expected_pairs(repair),[(items[0]['identity_id'],'class-2')])

    def test_incomplete_or_malformed_response_preserves_unknown_matrix(self):
        p=self.plan();segment=p['segments'][0]
        good=response([answer(p['identities'][0])])
        variants=[dict(good,finish_reason='length'),dict(good,finish_reason='error'),
            dict(good,tool_calls=[{'id':'unexpected'}]),dict(good,content='{"items":['),
            dict(good,content='[]'),dict(good,content='{"items":[{"state":42}]}')]
        for raw in variants:
            with self.subTest(raw=raw):
                out=classification.process(segment,raw)
                self.assertEqual(len(out['cells']),1)
                self.assertEqual(out['cells'][0]['state'],'unknown')

    def test_sent_unknown_failure_is_not_silently_retried(self):
        p=self.plan();out=classification.failed(p['segments'][0],'unknown_sent_outcome')
        self.assertEqual(out['cells'][0]['state'],'unknown')
        self.assertEqual(out['repairable_cells'],[])

    def test_result_validation_binds_hash_run_and_declarations(self):
        p=self.plan();result=solve(classification,p)
        classification.validate_result(result,run_id=p['run_id'],declarations=p['declarations'])
        for change in ['cell','run','declaration','identity']:
            altered=deepcopy(result)
            if change=='cell':altered['cells'][0]['state']='non_member'
            elif change=='run':altered['run_id']='other-run'
            elif change=='declaration':altered['declarations'][0]['definition']='另一口径'
            else:altered['identities'][0]['identity']['route']='另一途径'
            with self.subTest(change=change),self.assertRaises(ValueError):
                classification.validate_result(altered,run_id=p['run_id'],declarations=p['declarations'])

    def test_same_run_merge_deduplicates_and_rejects_other_run_or_changed_window(self):
        p=self.plan();a=solve(classification,p)
        merged=classification.merge_results([a,deepcopy(a)])
        self.assertEqual(len(merged['cells']),1)
        classification.validate_result(merged,run_id=p['run_id'])
        b=solve(classification,self.plan(run_id='another-run'))
        with self.assertRaises(ValueError):classification.merge_results([a,b])
        f,items,decls,run=fixture()
        items[0]['sources']=[source_window(items[0]['sources'][0]['source_id'],'同 source_id 的不同原文。')]
        changed=solve(classification,classification.plan(f,items,decls,run_id=run))
        with self.assertRaises(ValueError):classification.merge_results([a,changed])

    def test_same_run_valid_opposite_cells_conflict_to_unknown_only_there(self):
        f,items,decls,run=fixture(count=2)
        p=classification.plan(f,items,decls,run_id=run);s=p['segments'][0]
        a=classification.finalize(p,[classification.process(s,response([answer(items[0]),answer(items[1])]))])
        b=classification.finalize(p,[classification.process(s,response([
            answer(items[0],state='non_member'),answer(items[1])]))])
        merged=classification.merge_results([a,b]);cells=cell_map(merged)
        conflict=cells[items[0]['identity_id'],'class-1']
        self.assertEqual(conflict['state'],'unknown')
        self.assertIn('conflicting_classification',conflict['gap_codes'])
        self.assertEqual(cells[items[1]['identity_id'],'class-1']['state'],'member')

    def test_same_run_repair_replaces_only_failed_cell_and_retains_success(self):
        f,items,decls,run=fixture(count=2)
        p=classification.plan(f,items,decls,run_id=run);segment=p['segments'][0]
        first_processed=classification.process(segment,response([answer(items[0])]))
        first=classification.finalize(p,[first_processed])
        repair_plan=classification.plan(f,items,decls,run_id=run,pending_cells=first_processed['repairable_cells'])
        repaired=solve(classification,repair_plan,state='non_member')
        merged=classification.merge_results([first,repaired]);cells=cell_map(merged)
        self.assertEqual(cells[items[0]['identity_id'],'class-1'],cell_map(first)[items[0]['identity_id'],'class-1'])
        self.assertEqual(cells[items[1]['identity_id'],'class-1']['state'],'non_member')
        self.assertEqual(merged['repairable_cells'],[])

    def test_conflict_is_not_repaired_by_stale_format_failure_mask(self):
        p=self.plan()
        initial=classification.finalize(p,[classification.process(p['segments'][0],response([]))])
        positive=solve(classification,p)
        negative=solve(classification,p,state='non_member')
        for include_initial_failure in [False,True]:
            sequence=([initial] if include_initial_failure else [])+[positive,negative,deepcopy(positive)]
            with self.subTest(include_initial_failure=include_initial_failure):
                merged=classification.merge_results(sequence)
                self.assertEqual(merged['cells'][0]['state'],'unknown')
                self.assertIn('conflicting_classification',merged['cells'][0]['gap_codes'])

    def test_rehashed_duplicate_or_cross_identity_basis_still_fails_validation(self):
        f,items,decls,run=fixture(count=2)
        original=solve(classification,classification.plan(f,items,decls,run_id=run))
        for kind in ['duplicate','cross_identity','fake_quote']:
            altered=deepcopy(original)
            if kind=='duplicate':altered['cells'].append(deepcopy(altered['cells'][0]))
            elif kind=='cross_identity':
                altered['cells'][0]['basis'][0]['source_id']=next(
                    i['sources'][0]['source_id'] for i in items if i['identity_id']!=altered['cells'][0]['identity_id'])
            else:altered['cells'][0]['basis'][0]['quote']='伪造但重算哈希的句子。'
            altered['result_hash']=digest({k:v for k,v in altered.items() if k!='result_hash'})
            with self.subTest(kind=kind),self.assertRaises(ValueError):classification.validate_result(altered)

    def test_target_rows_and_other_pages_are_excluded_from_projection(self):
        f,items,decls,run=fixture(count=3)
        result=solve(classification,classification.plan(f,items,decls,run_id=run))
        target=items[1]['rows'][0]['row_id']
        mapping=page_mapping(items[:2],targets=[target],start_ref=40)
        before=deepcopy(mapping);out=classification.project(result,mapping)
        self.assertEqual(mapping,before)
        self.assertEqual(set(out['annotations_by_ref']),{'E0040'})
        members=out['members'][0]
        self.assertEqual([m['row_id'] for m in members['members']],[items[0]['rows'][0]['row_id']])
        self.assertEqual(members['scope'],'本页实送背景行')
        refs={ref for annotation in out['annotations_by_ref']['E0040'] for ref in annotation['source_refs']}
        self.assertTrue(refs)
        self.assertTrue(refs.issubset(mapping))
        self.assertNotIn('E0001',refs)

    def test_all_non_members_have_no_annotation_but_count_by_identity(self):
        items=[identity(text='本对象不属于甲类。',row_count=2)]
        result=classification.finalize(self.plan(items),[])
        out=classification.project(result,page_mapping(items))
        self.assertEqual(out['annotations_by_ref'],{})
        self.assertEqual(out['members'][0]['members'],[])
        self.assertEqual(out['members'][0]['non_member_identity_count'],1)

    def test_all_non_members_still_require_their_basis_delivered_on_final_page(self):
        items=[identity(text='本对象不属于甲类。')]
        result=classification.finalize(self.plan(items),[])
        mapping=page_mapping(items,include_sources=False)
        with self.assertRaisesRegex(ValueError,'source_not_delivered'):
            classification.project(result,mapping)

    def test_zero_members_with_unknown_says_not_yet_identified_and_counts_identity_once(self):
        items=[identity(text=None,row_count=2,gap_codes=['source_not_found'])]
        result=classification.finalize(self.plan(items),[])
        out=classification.project(result,page_mapping(items));members=out['members'][0]
        self.assertEqual(members['members'],[])
        self.assertEqual(members['unresolved_identity_count'],1)
        self.assertEqual(set(members['unresolved_refs']),{'E0001','E0002'})
        self.assertEqual(members['notice'],'尚未识别')
        self.assertEqual(set(out['annotations_by_ref']),{'E0001','E0002'})

    def test_context_is_copied_per_row_with_missing_null_and_no_invented_window(self):
        for domain in DOMAIN_FACETS:
            with self.subTest(domain=domain):
                items=[identity(domain=domain,text='本对象属于甲类。',row_count=2)]
                result=classification.finalize(self.plan(items),[])
                out=classification.project(result,page_mapping(items));rows=items[0]['rows']
                actual=out['members'][0]['members']
                self.assertEqual(len(actual),2)
                for member,row in zip(actual,rows):
                    self.assertEqual(member['row_id'],row['row_id'])
                    self.assertEqual(member['original_fields'],{k:row['raw_fields'].get(k) for k in row['context_fields']})
                    self.assertIsNone(member['original_fields']['explicitly_missing'])
                self.assertNotIn('time_window',json.dumps(out,ensure_ascii=False))

    def test_classifier_only_reference_cannot_be_cited_by_final_page(self):
        p=self.plan();result=solve(classification,p)
        mapping=page_mapping(p['identities'],include_sources=False)
        with self.assertRaises(ValueError):classification.project(result,mapping)

    def test_document_id_old_ref_changed_text_or_annotation_cannot_impersonate_source_window(self):
        p=self.plan();result=solve(classification,p)
        for kind in ['doc_only','old_ref','changed_text','annotation','document_id','document_version_id',
                'unit_id','start','end','source_ref']:
            mapping=page_mapping(p['identities'])
            ref=next(k for k,v in mapping.items() if v.get('classification_source_id'))
            material=mapping[ref]
            if kind=='doc_only':material.pop('classification_source_id')
            elif kind=='old_ref':material['classification_source_id']='previous-page-source'
            elif kind=='changed_text':material['text']='其他文本'
            elif kind=='annotation':material.update(kind='classification_annotation',wire_kind='classification_annotation')
            else:material['source'][kind]=1 if kind in ('start','end') else 'other-physical-source'
            with self.subTest(kind=kind),self.assertRaises(ValueError):classification.project(result,mapping)


if __name__ == '__main__':
    unittest.main()


class ClassificationPageProjectionTests(unittest.TestCase):
    plan = ClassificationContractTests.plan
    def projection(self, domain='medication'):
        from tests.support.packet_classification import DOMAINS
        member, anchor, _, _, member_date, anchor_date = DOMAINS[domain]
        return dict(schema_version=classification.PAGE_PROJECTION,
            date_bindings={member:dict(point=member_date), anchor:dict(point=anchor_date),
                'RANGE':dict(point='point', start='start', end='end')}, asset_hash='synthetic')

    def test_strict_original_date_roles_and_no_filling(self):
        policy=self.projection()
        examples=[({}, 'date_endpoint_missing'), ({'start':'2026-01-01'}, 'date_endpoint_missing'),
            ({'end':'2026-01-02'}, 'date_endpoint_missing'),
            ({'point':'2026-01-01','end':'2026-01-02'}, 'mixed_date_roles'),
            ({'point':'2026-01-01','start':'2026-01-01'}, 'mixed_date_roles'),
            ({'point':'2026-01-01T00:00:00'}, 'date_timestamp_not_allowed'),
            ({'point':'2026-01-01 00:00:00'}, 'date_timestamp_not_allowed'),
            ({'point':'2026-01'}, 'date_incomplete'),
            ({'point':'2026'}, 'date_incomplete'),
            ({'point':' 2026-01-01'}, 'date_format_invalid'),
            ({'point':'2026-01-01 '}, 'date_format_invalid'),
            ({'point':'2026-1-01'}, 'date_format_invalid'),
            ({'point':20260101}, 'date_type_invalid'),
            ({'point':True}, 'date_type_invalid'),
            ({'point':'2026-02-29'}, 'date_calendar_invalid'),
            ({'point':'0000-01-01'}, 'date_calendar_invalid'),
            ({'start':'2026-02-02','end':'2026-02-01'}, 'date_interval_reversed')]
        for raw, reason in examples:
            with self.subTest(raw=raw):
                row=dict(data_type='RANGE',raw_fields=dict(raw,visit_date='2026-01-01'))
                value=classification.original_dates(row,policy)
                self.assertEqual((value['status'],value['reason']),('not_comparable',reason))
                self.assertEqual({r:v['raw_value'] for r,v in value['fields'].items()},
                    {r:raw.get(r) for r in ('point','start','end')})
        for raw in (dict(point='2024-02-29'),dict(start='2026-01-01',end='2026-01-01')):
            self.assertEqual(classification.original_dates(dict(data_type='RANGE',raw_fields=raw),policy)['status'],'comparable')
        self.assertEqual(classification.original_dates(dict(data_type='unbound',raw_fields=dict(point='2026-01-01')),policy)['reason'],'date_roles_unbound')

    def test_three_domains_partition_every_member_for_each_original_target(self):
        from tests.support.packet_classification import DOMAINS
        for domain in DOMAIN_FACETS:
            with self.subTest(domain=domain):
                dtype,_,name,_,field,_=DOMAINS[domain]
                items=[identity(n,domain=domain,text='本对象属于甲类。',facets={'code':str(n)}) for n in range(1,4)]
                items += [identity(4,domain=domain,text='本对象不属于甲类。',facets={'code':'negative'}),
                    identity(5,domain=domain,text=None,facets={'code':'unknown'})]
                for item in items:
                    row=item['rows'][0]
                    row['data_type']=dtype
                    row['context_fields']=[name,*row['context_fields']]
                items[2]['rows'][0]['raw_fields'][field]='2026-01-03T12:00:00'
                result=classification.finalize(self.plan(items),[])
                mapping=page_mapping(result['identities'])
                targets=[dict(object_id='target',row_id='t1',data_type=dtype,refs=['T1'],raw_fields={field:'2026-01-01'}),
                    dict(object_id='target',row_id='t2',data_type=dtype,refs=['T2'],raw_fields={field:'2026-01-02'})]
                old=classification.project(result,mapping)
                new=classification.project(result,mapping,projection=self.projection(domain),target_rows=targets)
                value=new['members'][0]
                self.assertEqual(list(value)[:4],['class_id','class_name','definition','groups'])
                self.assertEqual({k:v for k,v in value.items() if k!='groups'},
                    {k:v for k,v in old['members'][0].items() if k!='members'})
                self.assertNotIn('members',value)
                self.assertNotIn('by_target',value)
                self.assertNotIn('date_comparison_notice',value)
                self.assertEqual((value['non_member_identity_count'],value['unresolved_identity_count']),(1,1))
                self.assertEqual(value['source_scope'],old['members'][0]['source_scope'])
                unknown_ref=next(ref for ref,m in mapping.items() if items[-1]['rows'][0]['row_id'] in m.get('object_ids',[]))
                self.assertIn(unknown_ref,old['annotations_by_ref'])
                self.assertNotIn(unknown_ref,new['annotations_by_ref'])
                self.assertIn(unknown_ref,value['unresolved_refs'])
                originals={(m['row_id'],m['ref']):m for m in old['members'][0]['members']}
                names=['日期区间重叠（含同日）','不重叠','日期不可比较']
                for target,raw,overlap_row in zip(value['groups'],targets,
                        [items[0]['rows'][0]['row_id'],items[1]['rows'][0]['row_id']]):
                    self.assertEqual(list(target),['target_ref','original_date_fields',*names])
                    self.assertEqual(target['target_ref'],raw['refs'][0])
                    self.assertEqual(target['original_date_fields'],raw['raw_fields'])
                    self.assertEqual([m['row_id'] for m in target[names[0]]],[overlap_row])
                    self.assertEqual([len(target[k]) for k in names],[1,1,1])
                    members=[m for k in names for m in target[k]]
                    self.assertEqual(len(members),len(originals))
                    self.assertEqual({(m['row_id'],m['ref']) for m in members},set(originals))
                    for member in members:
                        self.assertEqual(set(member),{'identity_id','row_id','ref','original_fields'})
                        self.assertEqual(member,originals[member['row_id'],member['ref']])
                        self.assertIn(field,member['original_fields'])
                        self.assertIn(name,member['original_fields'])

    def test_closed_interval_endpoint_equality_and_missing_target_separate_from_class_unknown(self):
        item=identity(text='本对象属于甲类。',row_count=2)
        for row,day in zip(item['rows'],['2026-01-01','2026-01-05']):
            row.update(data_type='RANGE',raw_fields=dict(start=day,end=day),context_fields=['start','end'])
        result=classification.finalize(self.plan([item]),[])
        targets=[dict(object_id='t',row_id='t1',data_type='RANGE',refs=['T1'],raw_fields=dict(start='2026-01-01',end='2026-01-02')),
            dict(object_id='t',row_id='t2',data_type='RANGE',refs=['T2'],raw_fields=dict(start='2026-01-03',end='2026-01-05')),
            dict(object_id='u',row_id='u1',data_type='RANGE',refs=['T3'],raw_fields=dict(start='2026-01-01'))]
        value=classification.project(result,page_mapping(result['identities']),projection=self.projection(),target_rows=targets)['members'][0]
        self.assertEqual([len(v['日期区间重叠（含同日）']) for v in value['groups']],[1,1,0])
        self.assertEqual(len(value['groups'][2]['日期不可比较']),2)
        self.assertEqual(value['unresolved_identity_count'],0)
        self.assertEqual([m['original_fields'] for m in value['groups'][2]['日期不可比较']],
            [r['raw_fields'] for r in item['rows']])  # never an earliest/latest union

    def test_target_dates_are_flat_present_original_fields_and_refs_never_choose_dates(self):
        item=identity(text='本对象属于甲类。')
        item['rows'][0].update(data_type='RANGE',raw_fields=dict(point='2026-01-01'),context_fields=['point'])
        result=classification.finalize(self.plan([item]),[])
        raw_values=[dict(point=None,start='2026-01-02',end='2026-01-03',unbound='ignored'),
            dict(point=20260101),dict(point='2026-01'),dict(start='2026-01-01'),{}]
        targets=[dict(object_id='t',row_id=str(i),data_type='RANGE',refs=['T2','T1'],raw_fields=raw)
            for i,raw in enumerate(raw_values)]
        table=classification.project(result,page_mapping(result['identities']),
            projection=self.projection(),target_rows=targets)['members'][0]
        for group,raw in zip(table['groups'],raw_values):
            self.assertEqual(list(group)[:3],['target_ref','target_refs','original_date_fields'])
            self.assertEqual(group['target_ref'],'T2')
            self.assertEqual(group['target_refs'],['T2','T1'])
            self.assertEqual(group['original_date_fields'],{k:raw[k] for k in ('start','end','point') if k in raw})
            self.assertEqual(list(group['original_date_fields']),[k for k in ('start','end','point') if k in raw])
        reversed_targets=deepcopy(targets)
        for target in reversed_targets:
            target['refs'].reverse()
        reversed_table=classification.project(result,page_mapping(result['identities']),
            projection=self.projection(),target_rows=reversed_targets)['members'][0]
        for before,after in zip(table['groups'],reversed_table['groups']):
            self.assertEqual({k:v for k,v in before.items() if k not in ('target_ref','target_refs')},
                {k:v for k,v in after.items() if k not in ('target_ref','target_refs')})

    def test_mixed_unknown_annotation_and_zero_members_notice_survive(self):
        item=identity(text='本对象属于甲类。')
        result=solve(classification,self.plan([item],names=('甲类','乙类')),state='unknown')
        targets=[dict(object_id='t',row_id='t1',data_type='RANGE',refs=['T1'],raw_fields=dict(point='2026-01-01'))]
        value=classification.project(result,page_mapping(result['identities']),projection=self.projection(),target_rows=targets)
        self.assertEqual(len(next(iter(value['annotations_by_ref'].values()))),2)
        uncertain=value['members'][1]
        self.assertEqual((uncertain['notice'],uncertain['unresolved_identity_count']),('尚未识别',1))
        self.assertTrue(uncertain['source_scope']['background_row_refs'])
        self.assertEqual([uncertain['groups'][0][name] for name in
            ('日期区间重叠（含同日）','不重叠','日期不可比较')],[[],[],[]])
        with self.assertRaisesRegex(ValueError,'classification_projection_invalid'):
            classification.project(result,page_mapping(result['identities']),projection=dict(schema_version='future',date_bindings={}))

    def test_unknown_cell_with_real_basis_keeps_source_even_without_row_annotation(self):
        from app.services.packet_classification_sources import materials
        item=identity(text='合成原文：存在明确限制，不能确定所声明类别。')
        item['class_ids']=['class-1']
        planned=self.plan([item])
        value=answer(item,state='unknown')
        value['basis']=[dict(source_id=item['sources'][0]['source_id'],quote=item['sources'][0]['text'])]
        result=classification.finalize(planned,[classification.process(segment,response([value])) for segment in planned['segments']])
        self.assertEqual({m['classification_source_id'] for m in materials(result,used_only=True)},
            {item['sources'][0]['source_id']})
        projected=classification.project(result,page_mapping(result['identities']),projection=self.projection())
        self.assertEqual(projected['annotations_by_ref'],{})
        self.assertEqual(projected['members'][0]['unresolved_identity_count'],1)
        mapping=page_mapping(result['identities'])
        mapping={ref:m for ref,m in mapping.items() if not m.get('classification_source_id')}
        with self.assertRaisesRegex(ValueError,'classification_source_not_delivered'):
            classification.project(result,mapping,projection=self.projection())
