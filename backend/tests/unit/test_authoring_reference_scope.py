"""Confirmed KB ranges: immutable originals, actual reader and zero search."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from dataclasses import asdict
import hashlib
import httpx
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from app.services import authoring_reference_scope as owner, authoring_runtime_bridge as bridge
from app.services import skill_reference_scope_service as reference_basis
from app.services import per_check_packet_retrieval as retrieval, packet_v2_input as inputs
from app.services.per_check_packet_contract import ReferenceSelector
from app.services.document_version_scope_service import CanonicalDocumentScope
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from app.services.tool_runtime import read_skill_kb_section_tool as reader

EXACT = CanonicalDocumentScope('d', 'parse', 'projection')
IDENTITY = dict(exact=asdict(EXACT), file_id='f', file_hash='a'*64,
    document_ir_hash='b'*64, projection_identity_hash='c'*64, projection_hash='d'*64,
    structure_annotation_id=None, annotation_identity_hash=None, annotation_hash=None)


def originals():
    texts = ['1.1 安装要求 安装前核对连接。', '1.2 维护周期 每月进行检查。',
             '维护表：检查周期与任务', '表头：周期；任务', '每月；维护', '注：保留记录',
             '图题：连接示意', '图示全部说明', '无关公告']
    units, hits = [], []
    for i, text in enumerate(texts):
        ref = dict(table_id='table') if 2 <= i <= 5 else dict(figure_id='figure') if 6 <= i <= 7 else {}
        units.append(dict(kb_chunk_id=f'c{i}', source_unit_id=f'u{i}', page_no=1+i//3,
            chars=len(text), source_ref_json=ref, section_path_json=['设备手册'], ir_order=i,
            semantic_parent_id=None))
        hits.append(dict(chunk_id=f'c{i}', page_no=1+i//3, text=text, doc_id='d',
            doc_title='设备手册', parse_run_id='parse', projection_id='projection',
            section_path_json=['设备手册']))
    return units, hits


def proposal_fixture(file_id='f', doc_id='d'):
    units, hits = originals()
    identity = deepcopy(IDENTITY)
    identity['file_id'] = file_id
    identity['exact']['doc_id'] = doc_id
    entries = [dict(e, file_id=file_id, document_id=doc_id, document_name='设备手册')
        for e in owner.candidates(identity, units, hits)]
    return dict(proposal_hash=owner.digest([e['id'] for e in entries]),catalog_hash=owner.digest([e['id'] for e in entries]),algorithm=owner.ALGORITHM,
        entries=entries, selected_ids=[entries[0]['id']],status='suggested',
        aspects=[dict(aspect_id='aspect:0',suggested=[dict(id=entries[0]['id'],reason='合成关联',dependency='none')],possible=[]),
            dict(aspect_id='aspect:1',suggested=[],possible=[])])


class SemanticSuggestionTests(unittest.TestCase):
    def setUp(self):
        self.proposal=proposal_fixture()
        self.answers=dict(C1=dict(aspects=[dict(id='aspect:0',label='安装'),dict(id='aspect:1',label='维护')]),
            C3=dict(standards=[dict(aspect_id=f'aspect:{i}',file_ids=['f'],method=f'作者原话{i}',note='资料原用途') for i in range(2)]))
        self.resolved=SimpleNamespace(model_name='synthetic-approved',model_id='model',provider_id='provider',
            config_version=1,model_capacity=dict(effective_input_tokens=64000))
        self.runtime=dict(model='synthetic-approved',temperature=0,top_p=1)

    def output(self,page):
        ids=[r['id'] for r in page['candidates']]
        item=lambda i:dict(id=ids[i],reason='核对作者要求',dependency='definition')
        return dict(reviewed_ids=ids,aspects=[dict(aspect_id='aspect:0',suggested=[item(0)],possible=[item(1)]),
            dict(aspect_id='aspect:1',suggested=[],possible=[])])

    def run_suggestion(self,mutate=lambda o:o,upper=lambda _:10000):
        self.client=MagicMock()
        def call(**kwargs):
            kwargs['request_admission'](dict(model='synthetic-approved',max_tokens=8000,messages=[dict(role='user',content=json.dumps(kwargs['context']))]))
            return mutate(self.output(kwargs['context'])),dict(prompt_hash='prompt')
        self.client.call_structured_exact.side_effect=call
        with patch.object(bridge,'core_answers',return_value=self.answers), \
             patch('app.services.llm_registry_service.resolve_provider_for_model_name',return_value=self.resolved), \
             patch.object(owner,'token_upper_counter',return_value=upper):
            return owner.make_suggestions(None,{},self.proposal,self.runtime,user_id='actor',llm_client=self.client)

    def run_sequence(self,outputs,*,upper=lambda _:10000):
        self.client=MagicMock();self.attempt_contexts=[];self.attempt_kwargs=[]
        remaining=iter(outputs)
        def call(**kwargs):
            kwargs['request_admission'](dict(model='synthetic-approved',max_tokens=8000,
                messages=[dict(role='user',content=json.dumps(kwargs['context']))]))
            self.attempt_contexts.append(deepcopy(kwargs['context']))
            self.attempt_kwargs.append(kwargs)
            return next(remaining)(kwargs['context']),dict(prompt_hash='prompt')
        self.client.call_structured_exact.side_effect=call
        with patch.object(bridge,'core_answers',return_value=self.answers), \
             patch('app.services.llm_registry_service.resolve_provider_for_model_name',return_value=self.resolved), \
             patch.object(owner,'token_upper_counter',return_value=upper):
            return owner.make_suggestions(None,{},self.proposal,self.runtime,user_id='actor',llm_client=self.client)

    def blank_output(self,page):
        return dict(reviewed_ids=[r['id'] for r in page['candidates']],aspects=[
            dict(aspect_id=a['id'],suggested=[],possible=[]) for a in self.answers['C1']['aspects']])

    def incomplete_output(self,page,missing_count=1):
        output=self.blank_output(page)
        output['reviewed_ids']=output['reviewed_ids'][:-missing_count]
        if output['reviewed_ids']:
            output['aspects'][0]['suggested']=[dict(id=output['reviewed_ids'][0],reason='首批合格建议',dependency='none')]
        return output

    def large_catalog(self, bindings, *, per_file):
        self.answers['C1']['aspects'] = [dict(id=f'aspect:{i}', label=label)
            for i, (label, _) in enumerate(bindings)]
        self.answers['C3']['standards'] = [dict(aspect_id=f'aspect:{i}', file_ids=[file_id], method=label, note='')
            for i, (label, file_id) in enumerate(bindings)]
        self.proposal['aspect_files'] = {r['aspect_id']:r['file_ids'] for r in self.answers['C3']['standards']}
        self.proposal['entries'] = [dict(id=owner.digest([file_id, i]), file_id=file_id, document_name='参考资料',
            title='目录内容', pages=[i + 1], text=f'目录内容\n整段原文 {i}')
            for file_id in dict.fromkeys(file_id for _, file_id in bindings) for i in range(per_file)]

    def batch_output(self, page):
        return dict(reviewed_ids=[r['id'] for r in page['candidates']], aspects=[
            dict(aspect_id=r['aspect_id'], suggested=[], possible=[]) for r in page['requirements']])

    def test_large_catalog_reviews_one_bounded_batch_per_bound_aspect(self):
        bindings = [('首次用药', 'f0'), ('用药时机', 'f1'), ('联合使用', 'f2'), ('疗程时间', 'f3')]
        self.large_catalog(bindings, per_file=400)
        entries = self.proposal['entries']
        for i, (label, _) in enumerate(bindings):
            entries[400 * (i + 1) - 1].update(title=label, text=f'{label}\n这里保留整段。')
        catalog_before = deepcopy(self.proposal)
        def suggest(page):
            output = self.batch_output(page)
            output['aspects'][0]['suggested'] = [dict(id=output['reviewed_ids'][0], reason='支持该方面', dependency='none')]
            return output
        result = self.run_sequence([suggest] * 4)
        self.assertEqual(self.proposal, catalog_before)
        self.assertEqual(result['model_calls'], 4)
        self.assertEqual(result['unreviewed_ids'], [])
        self.assertEqual([p['aspect_id'] for p in result['pages']], [f'aspect:{i}' for i in range(4)])
        for i, (page, (label, file_id)) in enumerate(zip(self.attempt_contexts, bindings)):
            self.assertEqual(len(page['requirements']), 1)
            self.assertEqual(page['requirements'][0]['label'], label)
            self.assertLessEqual(len(page['candidates']), 32)
            self.assertEqual({r['file_id'] for r in page['candidates']}, {file_id})
            self.assertEqual([r['id'] for r in page['directory']], [r['id'] for r in page['candidates']])
            target = entries[400 * (i + 1) - 1]
            self.assertEqual(page['candidates'][0]['text'], target['text'])
            self.assertEqual(result['aspects'][i]['suggested'][0]['id'], target['id'])
            self.assertEqual(len(result['aspects'][i]['unreviewed_ids']), 400 - len(page['candidates']))

    def test_large_catalog_retry_and_default_choices_are_aspect_specific(self):
        self.large_catalog([('首次用药', 'f'), ('疗程时间', 'f')], per_file=65)
        target = self.proposal['entries'][0]
        target.update(title='首次用药与疗程时间', text='首次用药与疗程时间的整段原文')
        def missing(page):
            output = self.batch_output(page)
            rid = output['reviewed_ids'].pop(0)
            output['aspects'][0]['suggested'] = [dict(id=rid, reason='缺少审阅凭证', dependency='none')]
            return output
        def retry_fails(page):
            raise httpx.ReadError('synthetic failure')
        def reviewed(page):
            output = self.batch_output(page)
            output['aspects'][0]['suggested'] = [dict(id=output['reviewed_ids'][0], reason='疗程依据', dependency='none')]
            return output
        result = self.run_sequence([missing, retry_fails, reviewed])
        initial, retry, _ = self.attempt_contexts
        self.assertEqual(retry['candidates'], initial['candidates'][:1])
        self.assertEqual(retry['directory'], initial['directory'][:1])
        self.assertIn(target['id'], result['aspects'][0]['unreviewed_ids'])
        self.assertNotIn(target['id'], result['aspects'][1]['unreviewed_ids'])
        merged = owner.with_suggestion(self.proposal, result)
        self.assertEqual(result['aspects'][0]['suggested'], [])
        self.assertEqual(owner.default_choices(merged), dict(proposal_hash=merged['proposal_hash'],
            selected_ids=[target['id']], by_aspect={'aspect:0':[], 'aspect:1':[target['id']]}))

    def test_large_catalog_capacity_deferrals_and_page_limit_preserve_unreviewed(self):
        self.large_catalog([('首次用药','f'), ('疗程时间','other')], per_file=65)
        entries = self.proposal['entries']
        entries[0].update(title='首次用药', text='首次用药 '+ '容量实验文本' * 20000)
        entries[1].update(title='首次用药', text='首次用药的文字完整条款')
        entries[2].update(title='９', text='９', is_page_number=True)
        def upper(payload):
            return len(payload['messages'][0]['content'])
        with patch.object(owner, 'MAX_PAGES', 1):
            result = self.run_sequence([self.batch_output], upper=upper)
        self.assertEqual(result['model_calls'], 1)
        page = self.attempt_contexts[0]
        self.assertNotIn(entries[0]['text'], [r['text'] for r in page['candidates']])
        self.assertIn(entries[1]['text'], [r['text'] for r in page['candidates']])
        self.assertNotIn(entries[2]['text'], [r['text'] for r in page['candidates']])
        self.assertTrue({entries[0]['id'], entries[2]['id']} <= set(result['aspects'][0]['unreviewed_ids']))
        self.assertEqual(result['aspects'][1]['unreviewed_ids'], [e['id'] for e in entries[65:]])

    def test_large_catalog_rejects_a_different_aspect(self):
        self.large_catalog([('疗程时间','f')], per_file=65)
        def wrong_aspect(page):
            output = self.batch_output(page)
            output['aspects'][0]['aspect_id'] = 'aspect:foreign'
            return output
        with self.assertRaisesRegex(ValueError, 'reference_scope_aspect_coverage_invalid'):
            self.run_sequence([wrong_aspect])

    def test_large_catalog_prioritizes_one_literal_match_per_bound_file(self):
        self.large_catalog([('疗程时间','f'), ('疗程时间','other')], per_file=40)
        self.answers['C1']['aspects'].pop()
        self.answers['C3']['standards'].pop()
        self.answers['C3']['standards'][0]['file_ids'] = ['f', 'other']
        self.proposal['aspect_files'] = {'aspect:0':['f', 'other']}
        for entry in self.proposal['entries']:
            entry.update(title='疗程时间', text='疗程时间原文')
        def suggest(page):
            output = self.batch_output(page)
            output['aspects'][0]['suggested'] = [dict(id=rid, reason='支持该方面', dependency='none')
                for rid in output['reviewed_ids'][:2]]
            return output
        result = self.run_sequence([suggest])
        self.assertEqual([r['file_id'] for r in self.attempt_contexts[0]['candidates']], ['f', 'other', *(['f'] * 30)])
        merged = owner.with_suggestion(self.proposal, result)
        expected = [self.proposal['entries'][i]['id'] for i in (0, 40)]
        self.assertEqual(owner.default_choices(merged)['by_aspect']['aspect:0'], expected)

    def test_large_catalog_manual_priorities_are_literal_and_preserve_catalog_hash(self):
        from app.services import document_retrieval_gateway as gateway

        self.large_catalog([('首次用药','f'), ('疗程时间','f')], per_file=65)
        entries = self.proposal['entries']
        entries[60].update(title='首次用药', text='完整原文')
        entries[64].update(text='检查首次用药的记录')
        checkpoint = dict(reference_bindings=[dict(document_id='d', file_id='f', name='设备手册', parse_run_id='parse')])
        with patch.object(bridge,'core_answers',return_value=self.answers), \
             patch.object(gateway,'resolve_retrieval_scope',return_value=SimpleNamespace(canonical_scopes=[EXACT])), \
             patch.object(reader,'ordered_children',return_value=[]), \
             patch.object(owner,'document_identity',return_value=IDENTITY), \
             patch.object(owner,'candidates',return_value=entries):
            proposal = owner.propose(None,checkpoint,user_id='actor')
            with patch.object(owner,'FULL_REVIEW_ASSOCIATIONS',1000):
                no_priorities = owner.propose(None,checkpoint,user_id='actor')
        self.assertEqual(proposal['catalog_hash'], no_priorities['catalog_hash'])
        self.assertEqual(proposal['entries'], no_priorities['entries'])
        self.assertEqual(owner.public(proposal)['manual_priority_ids'], {'aspect:0':[entries[60]['id'], entries[64]['id']]})
        self.assertEqual(proposal['selected_ids'], [])

    def test_page_number_flag_requires_whole_numeric_text_and_noncontainer(self):
        units, hits = originals()
        for text, source_ref, is_noise in (
            ('第 ９ 页', {}, True), ('— ９ —', {}, True), ('９\n这是有实义的一整段', {}, None),
            ('９', {'table_id':'data-table'}, False), ('９', {'figure_id':'data-figure'}, False),
        ):
            with self.subTest(text=text, source_ref=source_ref):
                entry, = owner.candidates(IDENTITY, [dict(units[0], source_ref_json=source_ref)], [dict(hits[0],text=text)])
                self.assertIs(entry.get('is_page_number'),is_noise)
                self.assertEqual(entry['text'],text)

    def test_pagination_covers_every_whole_candidate_once_and_refuses_oversize(self):
        upper=lambda value:100+1000*len(value['candidates'])
        pages,ids=owner.plan_suggestions(self.proposal,[],request_upper=upper,input_cap=3124)
        self.assertGreater(len(pages),1)
        self.assertEqual([r['id'] for p in pages for r in p['candidates']],list(ids))
        self.assertTrue(all(upper(p)<=3124 for p in pages))
        self.assertEqual([r['text'] for p in pages for r in p['candidates']],[e['text'] for e in self.proposal['entries']])
        with self.assertRaisesRegex(ValueError,'unit_capacity'):
            owner.plan_suggestions(self.proposal,[],request_upper=upper,input_cap=1000)
        with patch.object(owner,'MAX_PAGES',1),self.assertRaisesRegex(ValueError,'page_limit'):
            owner.plan_suggestions(self.proposal,[],request_upper=upper,input_cap=3124)

    def test_semantic_result_uses_author_words_exact_route_and_excludes_uncertain_defaults(self):
        result=self.run_suggestion()
        call=self.client.call_structured_exact.call_args.kwargs
        self.assertIs(call['resolved'],self.resolved)
        self.assertEqual(call['context']['requirements'][0]['method'],'作者原话0')
        self.assertEqual(call['context']['requirements'][0]['note'],'资料原用途')
        self.assertEqual(result['model_calls'],1)
        self.assertEqual(result['pages'][0]['output_reserve_tokens'],8000)
        self.assertEqual(result['aspects'][0]['possible'][0]['id'],self.proposal['entries'][1]['id'])
        merged=owner.with_suggestion(self.proposal,result)
        self.assertEqual(owner.default_choices(merged)['selected_ids'],[self.proposal['entries'][0]['id']])

    def test_strict_aspect_coverage_is_rejected(self):
        def wrong_aspect(o):o['aspects'][1]['aspect_id']='foreign';return o
        def missing_aspect(o):o['aspects'].pop();return o
        def duplicate_aspect(o):o['aspects'][1]['aspect_id']='aspect:0';return o
        for mutate in (wrong_aspect,missing_aspect,duplicate_aspect):
            with self.subTest(mutate=mutate.__name__),self.assertRaisesRegex(ValueError,'reference_scope_'):
                self.run_suggestion(mutate)

    def test_wrong_file_after_a_good_initial_row_does_not_discard_the_initial_page(self):
        self.proposal['entries'][1]['file_id']='unbound'
        def repeat_wrong_file(page):
            result=self.blank_output(page)
            result['aspects'][0]['possible']=[dict(id=result['reviewed_ids'][0],
                reason='未经绑定的资料',dependency='none')]
            return result
        result=self.run_sequence([self.output,repeat_wrong_file])
        self.assertEqual(result['unreviewed_ids'],[self.proposal['entries'][1]['id']])
        self.assertEqual(result['aspects'][0]['possible'],[])
        self.assertEqual([row['id'] for row in result['aspects'][0]['suggested']],
            [self.proposal['entries'][0]['id']])
        self.assertEqual(result['pages'][0]['missing_retry_status'],'failed')
        self.assertNotIn('未经绑定的资料',json.dumps(result,ensure_ascii=False))

    def test_suggestion_id_noise_and_cross_list_conflict_keep_original_possible(self):
        item=lambda rid,reason:dict(id=rid,reason=reason,dependency='none')
        def noisy(page):
            output=self.blank_output(page)
            first,second=output['reviewed_ids'][:2]
            missing=output['reviewed_ids'].pop()
            output['reviewed_ids'].extend([first,'R99999'])
            output['aspects'][0]['suggested']=[item(first,'首个建议'),item(first,'重复建议'),
                item(second,'保留的合法建议'),item('R99999','外来编号'),item(missing,'未审阅的旧建议')]
            output['aspects'][0]['possible']=[item(first,'原可能条目'),item(first,'重复可能条目')]
            return output
        def complete(page):
            output=self.blank_output(page)
            output['aspects'][0]['suggested']=[item(output['reviewed_ids'][0],'补问实际建议')]
            return output
        result=self.run_sequence([noisy,complete])
        aspect=result['aspects'][0]
        self.assertEqual(aspect['possible'],[item(self.proposal['entries'][0]['id'],'原可能条目')])
        self.assertEqual(aspect['suggested'],[item(self.proposal['entries'][1]['id'],'保留的合法建议'),
            item(self.proposal['entries'][-1]['id'],'补问实际建议')])
        receipt=result['pages'][0]
        self.assertEqual(receipt['suggestion_foreign_count'],1)
        self.assertEqual(receipt['suggestion_duplicate_count'],2)
        self.assertEqual(receipt['suggestion_conflict_count'],1)
        self.assertEqual(receipt['suggestion_unreviewed_count'],1)

    def test_known_wrong_file_stays_rejected_even_if_not_declared_reviewed(self):
        self.proposal['entries'][0]['file_id']='unbound'
        def incomplete(page):
            output=self.blank_output(page)
            row=output['reviewed_ids'].pop(0)
            output['aspects'][0]['suggested']=[dict(id=row,reason='原文不属于绑定资料',dependency='none')]
            return output
        with self.assertRaisesRegex(ValueError,'member_invalid'):
            self.run_sequence([incomplete])

    def test_reviewed_ids_drop_foreign_and_duplicate_noise_with_safe_diagnostics(self):
        def noisy(page):
            output=self.blank_output(page)
            output['reviewed_ids'].extend(['R00001','R99999','unexpected private text'])
            return output
        result=self.run_sequence([noisy])
        receipt=result['pages'][0]
        expected=[r['id'] for r in self.attempt_contexts[0]['candidates']]
        self.assertEqual(receipt['expected_ids'],expected)
        self.assertEqual(receipt['reviewed_ids'],expected)
        self.assertEqual(receipt['missing_ids'],[])
        self.assertEqual(receipt['duplicate_ids'],['R00001'])
        self.assertEqual(receipt['foreign_count'],2)
        self.assertNotIn('unexpected private text',json.dumps(result))
        self.assertEqual(result['unreviewed_ids'],[])
        self.assertEqual(result['model_calls'],1)

    def test_missing_reviewed_ids_retry_only_the_original_subset_once(self):
        def incomplete(page):
            output=self.blank_output(page)
            missing=output['reviewed_ids'].pop()
            output['aspects'][0]['suggested']=[dict(id=missing,reason='未声明审阅的旧建议',dependency='none')]
            return output
        def complete(page):
            output=self.blank_output(page)
            output['aspects'][0]['suggested']=[dict(id=output['reviewed_ids'][0],reason='补问后已审阅的建议',dependency='none')]
            directory_only=page['directory'][0]['id']
            output['reviewed_ids'].append(directory_only)
            output['aspects'][0]['suggested'].append(dict(id=directory_only,reason='只在目录中的外来建议',dependency='none'))
            return output
        result=self.run_sequence([incomplete,complete])
        initial,retry=self.attempt_contexts
        self.assertEqual(retry['candidates'],[initial['candidates'][-1]])
        self.assertEqual(retry['directory'],initial['directory'])
        self.assertEqual(retry['requirements'],initial['requirements'])
        self.assertEqual([p['phase'] for p in result['pages']],['initial','missing_retry'])
        self.assertEqual([p['page_index'] for p in result['pages']],[0,0])
        self.assertEqual(result['pages'][1]['foreign_count'],1)
        self.assertEqual(result['pages'][1]['suggestion_foreign_count'],1)
        self.assertEqual(result['model_calls'],2)
        self.assertEqual(result['unreviewed_ids'],[])
        self.assertTrue(all(k['max_attempts']==1 for k in self.attempt_kwargs))
        self.assertEqual(result['aspects'][0]['suggested'],[dict(id=self.proposal['entries'][-1]['id'],
            reason='补问后已审阅的建议',dependency='none')])

    def test_persistent_missing_ids_remain_unreviewed_without_default_selection(self):
        missing=self.proposal['entries'][0]['id']
        self.proposal['aspect_files']={'aspect:0':['f'],'aspect:1':['another-file']}
        def incomplete(page):
            output=self.blank_output(page)
            row=page['candidates'][0]['id']
            output['reviewed_ids'].remove(row)
            output['aspects'][0]['suggested']=[dict(id=row,reason='未审阅不能成为默认建议',dependency='none')]
            return output
        result=self.run_sequence([incomplete,incomplete])
        self.assertEqual(result['model_calls'],2)
        self.assertEqual(result['unreviewed_ids'],[missing])
        self.assertEqual(result['aspects'][0]['suggested'],[])
        self.assertEqual(result['aspects'][0]['possible'],[])
        merged=owner.with_suggestion(self.proposal,result)
        self.assertEqual(merged['unreviewed_ids'],[missing])
        self.assertEqual(merged['aspects'][0]['unreviewed_ids'],[missing])
        self.assertEqual(merged['aspects'][1]['unreviewed_ids'],[])
        self.assertEqual(owner.public(merged)['aspects'][0]['unreviewed_ids'],[missing])
        self.assertEqual(owner.default_choices(merged)['selected_ids'],[])
        self.assertEqual(owner.default_choices(merged)['by_aspect'],{'aspect:0':[],'aspect:1':[]})
        defensive=deepcopy(merged);defensive['selected_ids']=[missing]
        defensive['aspects'][0]['suggested']=[dict(id=missing,reason='不能自动选未审阅',dependency='none')]
        self.assertEqual(owner.default_choices(defensive)['selected_ids'],[])
        self.assertEqual(owner.default_choices(defensive)['by_aspect']['aspect:0'],[])
        contradictory=deepcopy(result)
        for key in ('suggested','possible'):
            contradictory['aspects'][0][key]=[dict(id=missing,reason='未审阅不应混入推荐',dependency='none')]
        contradictory['hash']=owner.digest({k:v for k,v in contradictory.items() if k!='hash'})
        defensive_merged=owner.with_suggestion(self.proposal,contradictory)
        self.assertEqual(defensive_merged['selected_ids'],[])
        self.assertEqual(defensive_merged['aspects'][0]['suggested'],[])
        self.assertEqual(defensive_merged['aspects'][0]['possible'],[])
        edited=owner.default_choices(merged)
        edited['selected_ids']=[missing];edited['by_aspect']['aspect:0']=[missing]
        self.assertIn('f',owner.resolve_choices(merged,edited,required_files=['f'],aspect_id='aspect:0'))

    def test_missing_retry_must_pass_exact_preflight_and_final_admission(self):
        def incomplete(page):
            output=self.blank_output(page);output['reviewed_ids'].pop();return output
        def oversized_retry(payload):
            if len(self.attempt_contexts)==1:return 57000
            return 10000
        result=self.run_sequence([incomplete,self.blank_output],upper=oversized_retry)
        self.assertEqual(len(self.attempt_contexts),1)
        self.assertEqual(result['model_calls'],1)
        self.assertEqual(result['unreviewed_ids'],[self.proposal['entries'][-1]['id']])
        self.assertEqual(result['pages'][0]['missing_retry_status'],'capacity_blocked')
        self.assertEqual(result['pages'][0]['missing_retry_stage'],'preflight')
        # Simulate a changed final envelope after a successful retry sizing probe.
        retry_probes=0
        def growing_retry(payload):
            nonlocal retry_probes
            if len(self.attempt_contexts)==1:
                retry_probes+=1
                return 10000 if retry_probes==1 else 57000
            return 10000
        result=self.run_sequence([incomplete,self.blank_output],upper=growing_retry)
        self.assertEqual(retry_probes,2)
        self.assertEqual(len(self.attempt_contexts),1)
        self.assertEqual(result['model_calls'],1)
        self.assertEqual(result['unreviewed_ids'],[self.proposal['entries'][-1]['id']])
        self.assertEqual(result['pages'][0]['missing_retry_status'],'capacity_blocked')
        self.assertEqual(result['pages'][0]['missing_retry_stage'],'final_admission')

    def test_initial_page_keeps_noncapacity_failures_strict(self):
        from pydantic import ValidationError
        def invalid_schema(page):
            output=self.blank_output(page)
            output['aspects'][0]['suggested']=[dict(reason='理由不能代替缺失编号',dependency='none')]
            return output
        def invalid_aspect(page):
            output=self.blank_output(page);output['aspects'][1]['aspect_id']='foreign';return output
        with self.assertRaises(ValidationError):
            self.run_sequence([invalid_schema])
        with self.assertRaisesRegex(ValueError,'aspect_coverage'):
            self.run_sequence([invalid_aspect])
        def failed_measurement(payload):
            raise ValueError('reference_scope_request_measurement_missing')
        with self.assertRaisesRegex(ValueError,'request_measurement_missing'):
            self.run_sequence([self.blank_output],upper=failed_measurement)

    def test_any_failed_missing_retry_preserves_initial_and_all_original_missing(self):
        def invalid_schema(page):
            output=self.blank_output(page)
            output['aspects'][0]['suggested']=[dict(reason='缺编号仍为结构错误',dependency='none')]
            return output
        def invalid_aspect(page):
            output=self.blank_output(page);output['aspects'][1]['aspect_id']='foreign';return output
        def failed_transport(page):
            raise httpx.ReadError('SENSITIVE_RETRY_RESPONSE')
        def failed_measurement(payload):
            if len(self.attempt_contexts)==1:raise ValueError('SENSITIVE_RETRY_MEASUREMENT')
            return 10000
        for callback,upper,calls in ((invalid_schema,lambda _:10000,2),
                (invalid_aspect,lambda _:10000,2),(failed_transport,lambda _:10000,2),
                (self.blank_output,failed_measurement,1)):
            with self.subTest(callback=callback.__name__):
                result=self.run_sequence([self.incomplete_output,callback],upper=upper)
                self.assertEqual(result['model_calls'],calls)
                self.assertEqual(result['unreviewed_ids'],[self.proposal['entries'][-1]['id']])
                self.assertEqual(result['aspects'][0]['suggested'],[dict(id=self.proposal['entries'][0]['id'],
                    reason='首批合格建议',dependency='none')])
                self.assertEqual(result['pages'][0]['missing_retry_status'],'failed')
                self.assertNotIn('SENSITIVE_RETRY',json.dumps(result))
                if calls==2:
                    self.assertEqual(result['pages'][1]['status'],'failed')
                    self.assertTrue(result['pages'][1]['request_admitted'])
                    self.assertEqual(result['pages'][1]['reviewed_ids'],[])
        class ControlExit(BaseException):pass
        def cancelled(page):raise ControlExit()
        with self.assertRaises(ControlExit):self.run_sequence([self.incomplete_output,cancelled])

    def test_retry_drops_only_wrong_file_item_and_retains_valid_sibling(self):
        self.proposal['entries'][-1]['file_id']='unbound'
        def invalid_later_aspect(page):
            output=self.blank_output(page)
            for index,row in enumerate(page['candidates']):
                output['aspects'][index]['suggested']=[dict(id=row['id'],reason=['合法补问','不得泄漏的补问结果'][index],dependency='none')]
            return output
        result=self.run_sequence([lambda p:self.incomplete_output(p,2),invalid_later_aspect])
        self.assertEqual(result['unreviewed_ids'],[self.proposal['entries'][-1]['id']])
        self.assertEqual(result['aspects'][0]['suggested'],[
            dict(id=self.proposal['entries'][0]['id'],reason='首批合格建议',dependency='none'),
            dict(id=self.proposal['entries'][-2]['id'],reason='合法补问',dependency='none')])
        self.assertEqual(result['aspects'][1]['suggested'],[])
        self.assertNotIn('不得泄漏',json.dumps(result,ensure_ascii=False))
        self.assertEqual(result['model_calls'],2)
        self.assertEqual(result['pages'][1]['missing_count'],1)

    def test_sent_failed_retry_counts_admitted_attempts_with_real_exact_client(self):
        from dataclasses import replace
        from app.llm.client import LLMClient
        from tests.unit.test_llm_client_determinism import _settings
        from tests.unit.test_llm_client_visual_exact import _resolved
        task='general_capability_authoring_v1'
        resolved=replace(_resolved(capability='chat',task_name=task),model_name='qwen3.6-35b-a3b')
        for failure in ('schema','transport'):
            with self.subTest(failure=failure):
                client=LLMClient.__new__(LLMClient);client.settings=_settings();client._http=MagicMock()
                sent=[]
                def post(*args,**kwargs):
                    sent.append(deepcopy(kwargs['json']))
                    page=json.loads(kwargs['json']['messages'][1]['content'])['context']
                    if len(sent)==1:output=self.incomplete_output(page)
                    elif failure=='transport':raise httpx.ReadError('SENSITIVE_RETRY_TRANSPORT')
                    else:
                        output=self.blank_output(page)
                        output['aspects'][0]['suggested']='整体推荐列表格式错误'
                    response=MagicMock(status_code=200)
                    response.json.return_value=dict(choices=[dict(message=dict(content='',tool_calls=[dict(type='function',
                        function=dict(name='submit_reference_scope_v1',arguments=json.dumps(output)))]))],usage={})
                    return response
                client._http.post.side_effect=post
                with patch.object(bridge,'core_answers',return_value=self.answers), \
                     patch('app.services.llm_registry_service.resolve_provider_for_model_name',return_value=resolved), \
                     patch.object(owner,'token_upper_counter',return_value=lambda _:1000), \
                     patch.object(client,'_record_attempt_audit'), \
                     patch('app.llm.client.get_effective_qwen36_thinking_mode',return_value=('disabled','test')):
                    result=owner.make_suggestions(None,{},self.proposal,self.runtime,user_id='actor',llm_client=client)
                self.assertEqual(len(sent),2)
                self.assertEqual(result['model_calls'],2)
                self.assertEqual(result['pages'][1]['status'],'failed')
                self.assertTrue(result['pages'][1]['request_admitted'])
                self.assertEqual(result['unreviewed_ids'],[self.proposal['entries'][-1]['id']])

    def test_failed_missing_retry_does_not_block_later_original_pages(self):
        def upper(payload):
            page=json.loads(payload['messages'][0]['content'])
            return 10000+20000*len(page['candidates'])
        def failed_transport(page):raise httpx.ReadError('synthetic retry failure')
        original_pages=(len(self.proposal['entries'])+1)//2
        result=self.run_sequence([self.incomplete_output,failed_transport,
            *[self.blank_output for _ in range(original_pages-1)]],upper=upper)
        self.assertEqual(result['model_calls'],original_pages+1)
        self.assertEqual(result['unreviewed_ids'],[self.proposal['entries'][1]['id']])
        self.assertEqual([r['id'] for p,k in zip(self.attempt_contexts,self.attempt_kwargs)
            if 'initial' in k['source_context']['source_id'] for r in p['candidates']],
            [f'R{i+1:05d}' for i in range(len(self.proposal['entries']))])
        self.assertEqual(result['pages'][1]['status'],'failed')
        self.assertTrue(all(p['status']=='completed' for p in result['pages'][2:]))

    def test_missing_review_recovery_is_independent_of_authoring_subject(self):
        def incomplete(page):
            output=self.blank_output(page);output['reviewed_ids'].pop();return output
        for subject in ('用药','医保收费','检查检验'):
            with self.subTest(subject=subject):
                self.answers['C1']['aspects'][0]['label']=subject
                self.answers['C3']['standards'][0]['method']=f'作者对{subject}写下的核对要求'
                result=self.run_sequence([incomplete,self.blank_output])
                self.assertEqual(result['unreviewed_ids'],[])
                self.assertEqual(result['model_calls'],2)
                self.assertTrue(all(p['requirements'][0]['method']==self.answers['C3']['standards'][0]['method']
                    for p in self.attempt_contexts))

    def test_final_payload_capacity_blocks_before_model_submission(self):
        # Even a stale/incorrect plan must not bypass the final guard.
        pages,ids=owner.plan_suggestions(self.proposal,[],request_upper=lambda _:1000,input_cap=56000)
        with patch.object(owner,'plan_suggestions',return_value=(pages,ids)), \
             self.assertRaisesRegex(ValueError,'request_capacity'):
            self.run_suggestion(upper=lambda p:57000 if 'messages' in p else 10000)

    def test_pagination_measures_final_wrapper_before_submitting_every_page(self):
        from dataclasses import replace
        from app.llm.client import LLMClient
        from tests.unit.test_llm_client_determinism import _settings
        from tests.unit.test_llm_client_visual_exact import _resolved

        task='general_capability_authoring_v1'
        resolved=replace(_resolved(capability='chat',task_name=task),model_name='qwen3.6-35b-a3b')
        client=LLMClient.__new__(LLMClient);client.settings=_settings();client._http=MagicMock()
        sent=[]
        def rows(payload):
            return json.loads(payload['messages'][1]['content'])['context']['candidates']
        def upper(payload):
            # The simplified planning object fits all candidates, whereas the
            # actual messages/tool wrapper fits only one whole candidate.
            return 30000+20000*len(rows(payload)) if 'messages' in payload else 1000
        def post(*args,**kwargs):
            payload=kwargs['json'];sent.append(deepcopy(payload))
            output=dict(reviewed_ids=[r['id'] for r in rows(payload)],aspects=[
                dict(aspect_id=a['id'],suggested=[],possible=[]) for a in self.answers['C1']['aspects']])
            response=MagicMock(status_code=200)
            response.json.return_value=dict(choices=[dict(message=dict(content='',tool_calls=[dict(type='function',
                function=dict(name='submit_reference_scope_v1',arguments=json.dumps(output)))]))],usage={})
            return response
        client._http.post.side_effect=post
        with patch.object(bridge,'core_answers',return_value=self.answers), \
             patch('app.services.llm_registry_service.resolve_provider_for_model_name',return_value=resolved), \
             patch.object(owner,'token_upper_counter',return_value=upper), \
             patch.object(client,'_record_attempt_audit') as audit, \
             patch('app.llm.client.get_effective_qwen36_thinking_mode',return_value=('disabled','test')):
            result=owner.make_suggestions(None,{},self.proposal,self.runtime,user_id='actor',llm_client=client)
        self.assertEqual(len(sent),len(self.proposal['entries']))
        self.assertEqual(result['model_calls'],len(sent))
        self.assertEqual(audit.call_count,len(sent))
        self.assertEqual([r['id'] for p in sent for r in rows(p)],
            [f'R{i+1:05d}' for i in range(len(self.proposal['entries']))])
        self.assertTrue(all(upper(p)<=56000 and upper(p)+p['max_tokens']<=owner.WINDOW for p in sent))
        expected_directory=[f'R{i+1:05d}' for i in range(len(self.proposal['entries']))]
        self.assertTrue(all([r['id'] for r in json.loads(p['messages'][1]['content'])['context']['directory']]
            ==expected_directory for p in sent))
        self.assertEqual([r['text'] for p in sent for r in rows(p)],
            [e['text'] for e in self.proposal['entries']])

    def test_pagination_fails_closed_if_client_does_not_reach_admission(self):
        client=MagicMock()
        with patch.object(bridge,'core_answers',return_value=self.answers), \
             patch('app.services.llm_registry_service.resolve_provider_for_model_name',return_value=self.resolved), \
             patch.object(owner,'token_upper_counter',return_value=lambda _:1000), \
             self.assertRaisesRegex(ValueError,'request_measurement_missing'):
            owner.make_suggestions(None,{},self.proposal,self.runtime,user_id='actor',llm_client=client)
        self.assertEqual(client.call_structured_exact.call_count,1)

    def test_single_whole_candidate_must_fit_final_payload(self):
        with self.assertRaisesRegex(ValueError,'unit_capacity'):
            self.run_suggestion(upper=lambda p:57000 if 'messages' in p else 10000)
        # The very first sizing probe rejects it; no model-result call follows.
        self.assertEqual(self.client.call_structured_exact.call_count,1)

    def test_reference_prompt_names_the_strict_suggestion_item_fields(self):
        import re
        from app.llm.prompt_loader import load_prompt
        from app.schemas.authoring_assist import ReferenceSuggestionItem
        prompt=load_prompt('tasks','authoring_reference_scope_v1')
        schema=ReferenceSuggestionItem.model_json_schema()
        for field in schema['required']:
            self.assertRegex(prompt,rf'(?<!\w){re.escape(field)}(?!\w)')
        self.assertRegex(prompt,r'reason[^。\n]*非空')
        limits=schema['properties']['reason']
        self.assertIn(f"{limits['minLength']}–{limits['maxLength']}",prompt)

    def test_missing_id_and_invalid_dependency_still_fail_strict_schema(self):
        from pydantic import ValidationError
        from app.schemas.authoring_assist import ReferenceSuggestionOutput
        item=lambda number:dict(id=f'R{number:05d}',reason='合成原文相关理由。',dependency='none')
        valid=dict(reviewed_ids=['R00001','R00002'],aspects=[
            dict(aspect_id=f'aspect:{i}',suggested=[],possible=[]) for i in range(6)])
        valid['aspects'][4]['possible']=[item(1),item(2)]
        self.assertEqual(ReferenceSuggestionOutput.model_validate(valid).model_dump(),valid)
        invalid=deepcopy(valid)
        del invalid['aspects'][4]['possible'][1]['id']
        invalid['aspects'][4]['possible'][1]['dependency']='synthetic_invalid_dependency'
        # This name is deliberately synthetic; the real extra key is unknown.
        invalid['aspects'][4]['possible'][1]['synthetic_unrecognized_key']='synthetic'
        with self.assertRaises(ValidationError) as caught:
            ReferenceSuggestionOutput.model_validate(invalid)
        errors={(tuple(e['loc']),e['type']) for e in caught.exception.errors()}
        self.assertEqual(errors,{
            (('aspects',4,'possible',1,'id'),'missing'),
            (('aspects',4,'possible',1,'dependency'),'literal_error')})

    def test_exact_wrapper_admits_final_payload_and_keeps_generic_prompt(self):
        from dataclasses import replace
        from app.llm.client import LLMClient
        from app.schemas.authoring_assist import ReferenceSuggestionOutput
        from tests.unit.test_llm_client_determinism import _settings
        from tests.unit.test_llm_client_visual_exact import _resolved
        task='general_capability_authoring_v1'
        resolved=replace(_resolved(capability='chat',task_name=task),model_name='qwen3.6-35b-a3b')
        client=LLMClient.__new__(LLMClient);client.settings=_settings();client._http=MagicMock()
        output=dict(reviewed_ids=['R00001'],aspects=[dict(aspect_id='a',suggested=[],possible=[])])
        response=client._http.post.return_value;response.status_code=200
        response.json.return_value=dict(choices=[dict(message=dict(content='',tool_calls=[dict(type='function',
            function=dict(name='submit_reference_scope_v1',arguments=json.dumps(output)))]))],usage={})
        admitted=[]
        with patch.object(client,'_record_attempt_audit'),patch('app.llm.client.get_effective_qwen36_thinking_mode',return_value=('enabled','test')):
            parsed,_=client.call_structured_exact(task_name=task,resolved=resolved,context={},output_model=ReferenceSuggestionOutput,
                request_admission=lambda payload:admitted.append(deepcopy(payload)))
            self.assertEqual(parsed,output)
            sent=client._http.post.call_args.kwargs['json']
            self.assertEqual(admitted,[sent]);self.assertEqual(sent['max_tokens'],8000)
            self.assertEqual(sent['tool_choice']['function']['name'],'submit_reference_scope_v1')
            self.assertIn('通用技能',sent['messages'][0]['content'])
            client._http.post.reset_mock()
            with self.assertRaisesRegex(ValueError,'capacity-block'):
                client.call_structured_exact(task_name=task,resolved=resolved,context={},output_model=ReferenceSuggestionOutput,
                    request_admission=lambda _:(_ for _ in ()).throw(ValueError('capacity-block')))
            client._http.post.assert_not_called()


class ReferenceScopeTests(unittest.TestCase):
    def setUp(self):
        self.units, self.hits = originals()
        self.entries = owner.candidates(IDENTITY, self.units, self.hits)

    def scope(self, chunk_ids):
        selected = owner.structural_members(self.units, chunk_ids)
        by_id = {h['chunk_id']:h for h in self.hits}
        return owner.freeze(IDENTITY, [dict(chunk_id=u['kb_chunk_id'],unit_id=u['source_unit_id'],
            start=0,end=u['chars'],text_hash=owner.text_hash(by_id[u['kb_chunk_id']]['text']),
            page_no=u['page_no'],order=self.units.index(u)) for u in selected], '维护内容')

    def install_reader(self, scope):
        resolved = SimpleNamespace(canonical_scopes=(EXACT,))
        self.enterContext(patch('app.services.document_section_organize.bound_item', return_value=None))
        self.enterContext(patch.object(reader, '_resolve_bound_doc_ids', return_value=['d']))
        self.enterContext(patch.object(reader, 'resolve_retrieval_scope', return_value=resolved))
        self.enterContext(patch.object(retrieval, 'resolve_retrieval_scope', return_value=resolved))
        self.enterContext(patch.object(reader, 'ordered_children', return_value=self.units))
        self.enterContext(patch.object(owner, 'document_identity', side_effect=lambda *_:deepcopy(IDENTITY)))
        self.enterContext(patch.object(reader, 'fetch_one', return_value=dict(doc_title='设备手册')))
        self.open = self.enterContext(patch.object(reader, 'open_canonical_children',
            side_effect=lambda *a,chunk_ids,**k:[deepcopy(h) for cid in chunk_ids for h in self.hits if h['chunk_id']==cid]))
        self.enterContext(patch('app.services.patient_record_run_context.load_user',
            return_value=SimpleNamespace(role='admin',user_id='actor')))
        self.search = self.enterContext(patch('app.services.tool_runtime.search_skill_kb_tool.build_search_skill_kb_payload_executor',
            side_effect=AssertionError('confirmed ranges must never search or embed')))
        self.registry = HostReceiptRegistry(request_id='r',run_id='r',scope=SCOPE_SKILL_KB,registry_token='scope-test')
        self.registry.windowed_delivery = True
        self.host = SimpleNamespace(run_id='r',item_input=SimpleNamespace(registry=self.registry,
            context=dict(user_id='actor'),version=dict(skill_id='s')))
        self.frozen = dict(skill_id='s',field_catalog={},references=[dict(doc_id='d',document_name='设备手册',exact=asdict(EXACT))])
        self.check = dict(check_id='check',label='维护',references=[dict(doc_id='d',confirmed_scope=scope)])
        ctx = SimpleNamespace(run_id='r',user_id='actor',is_admin=True,kb_scope=dict(doc_ids=['d']))
        dispatch = SimpleNamespace(version_meta=dict(skill_id='s'),evidence_ledger=None,kb_search_audit=[],kb_read_progress={})
        self.minted = []
        tool = reader.build_read_skill_kb_section_tool(None,bound_document_id='d',confirmed_reference_scope=scope,
            receipt_minter=lambda hit:self.minted.append(deepcopy(hit)) or f'source-{len(self.minted)}')
        return tool.build_executor(ctx,dispatch)

    def install_saved_trial(self, scope):
        """Keep reader, candidate/trial and membership owners real; fake storage rows."""
        from app.services.tool_runtime.search_skill_kb_tool import _resolve_bound_doc_ids
        self.install_reader(scope)
        directory = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(directory) / 'reference.md'
        path.write_text('合成保存引用原文', encoding='utf-8')
        self.document = dict(doc_id='d',source_file_id='f',file_id='f',doc_title='设备手册',
            original_name='reference.md',file_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            lifecycle_status='active',source_channel='content_release',doc_type='guideline',
            is_searchable=True,index_status='success',active_parse_run_id='parse',
            active_retrieval_projection_id='projection')
        member = dict(doc_id='d',file_id='f',binding_role='reference',binding_scope='specific_skill',
            enabled=True,priority=0,identity=reference_basis._identity(self.document))
        basis = dict(schema_version=reference_basis.SCHEMA,members=[member],
            hash=reference_basis.scope_hash([member]),baseline=dict(members=[]),
            source=dict(kind='content_release',deployment_id='synthetic-deployment'))
        self.version = dict(skill_id='s',skill_version_id='v',runtime_mode='deep_agent',
            execution_protocol='tool_runtime_v1',authoring_meta_json=json.dumps(dict(reference_basis=basis)))
        descriptor = dict(schema_version=reference_basis.SCHEMA,run_id='r',skill_id='s',
            version_id='v',user_id='actor',basis_hash=basis['hash'],source=basis['source'])
        self.run = dict(run_id='r',skill_id='s',skill_version_id='v',user_id='actor',
            run_purpose='studio_eval',options_json=dict(kb_scope=dict(doc_ids=['d']),
                **{reference_basis.RUN_KEY:descriptor}))
        self.host.item_input.version = deepcopy(self.version)
        self.live_bindings = []

        def fetch_one(conn, sql, args):
            if 'FROM general_runs' in sql:
                return deepcopy(self.run) if args == ('r',) else None
            if 'FROM skill_versions' in sql:
                return deepcopy(self.version) if args == ('v',) else None
            if 'FROM kb_documents' in sql:
                return deepcopy(self.document)
            self.fail('unexpected reference-basis query: ' + sql)

        def library_rows(conn, sql, args):
            if 'FROM skill_kb_bindings' in sql:
                return [dict(doc_id=d) for d in self.live_bindings]
            if 'COALESCE(f.lifecycle_status' in sql:
                return []
            return [dict(doc_id='d')]

        def resolved(conn, auth, requested):
            return SimpleNamespace(canonical_scopes=tuple(EXACT for d in requested.requested_doc_ids if d == 'd'))

        self.persisted = self.enterContext(patch.object(reference_basis,'fetch_one',side_effect=fetch_one))
        self.enterContext(patch.object(reference_basis,'fetch_all',return_value=[dict(doc_id='d')]))
        self.enterContext(patch('app.services.general_authoring_service.fetch_one',side_effect=lambda *a:deepcopy(self.document)))
        self.enterContext(patch('app.services.document_identity_extractor.fetch_one',side_effect=lambda *a:deepcopy(self.document)))
        self.enterContext(patch('app.services.reference_readiness_service.fetch_one',return_value=dict(present=1)))
        self.enterContext(patch('app.services.library_access_service.fetch_all',side_effect=library_rows))
        self.enterContext(patch('app.core.storage.require_local_path',return_value=path))
        # Restore the actual live-binding resolver hidden by the older fixture.
        self.enterContext(patch.object(reader,'_resolve_bound_doc_ids',side_effect=_resolve_bound_doc_ids))
        self.enterContext(patch.object(reader,'resolve_retrieval_scope',side_effect=resolved))
        self.enterContext(patch.object(retrieval,'resolve_retrieval_scope',side_effect=resolved))

    def test_saved_candidate_v2_reads_confirmed_originals_with_empty_live_bindings(self):
        for label in ('核对用药要求','核对收费条件','核对检验条件'):
            with self.subTest(label=label):
                scope=self.scope(['c4','c7']);self.install_saved_trial(scope)
                self.check['label']=label
                materials,gaps=retrieval.prepare_v2_references(None,self.host,self.frozen,self.check,lambda:None)
                self.assertEqual(gaps,[])
                self.assertEqual([m['text'] for m in materials],[h['text'] for h in self.hits[2:8]])
                self.assertTrue(any('FROM general_runs' in c.args[1] for c in self.persisted.call_args_list))
                self.assertEqual(self.live_bindings,[])
                for material in materials:
                    source=material['source'];window=self.registry.delivery_windows[source['source_ref']]
                    self.assertEqual(window['text'],material['text'])
                    self.assertEqual((source['start'],source['end']),(window['start'],window['end']))
                    self.assertEqual(source['document_id'],'d')
                    self.assertEqual((source['parse_run_id'],source['projection_id']),('parse','projection'))
                self.search.assert_not_called()

    def test_saved_candidate_v2_rejects_trial_or_content_drift_without_receipts(self):
        def missing():self.run['options_json'].pop(reference_basis.RUN_KEY)
        def descriptor():self.run['options_json'][reference_basis.RUN_KEY]['basis_hash']='tampered'
        def actor():
            self.run['user_id']='other'
            self.run['options_json'][reference_basis.RUN_KEY]['user_id']='other'
        def run_identity():self.run['options_json'][reference_basis.RUN_KEY]['run_id']='other'
        def run_missing():self.host.run_id='other'
        def scope():self.run['options_json']['kb_scope']['doc_ids']=[]
        def original():self.hits[3]['text']+='changed'
        for mutate in (missing,descriptor,actor,run_identity,run_missing,scope,original):
            with self.subTest(mutate=mutate.__name__):
                self.units,self.hits=originals();self.install_saved_trial(self.scope(['c4']))
                mutate()
                materials,gaps=retrieval.prepare_v2_references(None,self.host,self.frozen,self.check,lambda:None)
                self.assertEqual(materials,[])
                self.assertEqual(gaps,['packet_reference_scope_reconfirmation_required'])
                self.assertEqual(self.registry.delivery_windows,{})
                self.search.assert_not_called()

    def test_published_and_production_v2_keep_existing_live_binding_resolution(self):
        for historical_candidate in (False,True):
            with self.subTest(historical_candidate=historical_candidate):
                self.install_saved_trial(self.scope(['c4']))
                self.run.update(run_purpose='production_review',options_json=dict(kb_scope=dict(doc_ids=['d'])))
                if not historical_candidate:
                    self.version['authoring_meta_json']='{}'
                    self.host.item_input.version=deepcopy(self.version)
                self.live_bindings=['d']
                materials,gaps=retrieval.prepare_v2_references(None,self.host,self.frozen,self.check,lambda:None)
                self.assertEqual(gaps,[])
                self.assertEqual([m['text'] for m in materials],[h['text'] for h in self.hits[2:6]])
                self.assertEqual(any('FROM general_runs' in c.args[1] for c in self.persisted.call_args_list),
                    historical_candidate)
                self.search.assert_not_called()

    def test_saved_candidate_v1_uses_explicit_version_without_table_host_version(self):
        from tests.unit.test_per_check_packet_input import PacketInputs
        from app.services import per_check_packet_service as packets
        from app.services.tool_loop_budget import ToolLoopBudget
        scope=self.scope(['c4'])
        self.units,self.hits=self.units[2:6],self.hits[2:6]
        self.install_saved_trial(scope)
        host,_,adapter=PacketInputs().table()
        self.assertFalse(hasattr(host.item_input,'version'))
        self.frozen.update(run_id='r',skill_version_id='v',packet_spec_hash='spec',snapshot_hash='version')
        check=dict(host.item_contract['checks'][0],input_scope=dict(complete_object=True),
            references=[dict(doc_id='d',section_path=['设备手册'])])
        data=adapter.read(host.item_snapshot['objects'][0],check,lambda:None)
        resource=packets.packet_resource(self.frozen,host.item_snapshot,host.item_snapshot['objects'][0],check,data)
        result=retrieval.prepare_references(None,host,self.frozen,resource,ToolLoopBudget(SimpleNamespace()),
            {},lambda:None,version_meta=self.version)
        self.assertEqual(result['input']['gaps'],[])
        self.assertEqual([r['text'] for r in result['input']['originals'] if r.get('role')=='reference_original'],
            [h['text'] for h in self.hits])
        self.search.assert_not_called()

    def test_semantic_defaults_keep_possible_unselected_and_bind_each_aspect(self):
        proposal=proposal_fixture();result=dict(catalog_hash=proposal['catalog_hash'],aspects=deepcopy(proposal['aspects']))
        result['aspects'][0]['possible']=[dict(id=proposal['entries'][1]['id'],reason='可能有关',dependency='exception')]
        result['hash']=owner.digest(result)
        saved=deepcopy(result)
        merged=owner.with_suggestion(proposal,result);choices=owner.default_choices(merged)
        self.assertEqual(result,saved)
        self.assertEqual(merged['proposal_hash'],saved['hash'])
        self.assertEqual(merged['unreviewed_ids'],[])
        self.assertEqual(choices['selected_ids'],[proposal['entries'][0]['id']])
        self.assertEqual(choices['by_aspect']['aspect:1'],[])
        self.assertNotIn(proposal['entries'][1]['id'],choices['selected_ids'])
        self.assertEqual(owner.with_suggestion(dict(proposal,catalog_hash='changed'),result)['status'],'outdated')

    def test_full_containers_and_split_windows_are_never_partial_choices(self):
        table = next(e for e in self.entries if '表头' in e['text'])
        self.assertEqual([r['chunk_id'] for r in table['scope']['ranges']],['c2','c3','c4','c5'])
        figure = next(e for e in self.entries if '图题' in e['text'])
        self.assertEqual([r['chunk_id'] for r in figure['scope']['ranges']],['c6','c7'])
        self.assertEqual([u['kb_chunk_id'] for u in owner.structural_members(self.units,['c4'])],['c2','c3','c4','c5'])
        bad = deepcopy(table['scope']);bad['ranges'].pop(1);bad=owner.freeze(bad['identity'],bad['ranges'],bad['title'])
        with self.assertRaisesRegex(ValueError,'reconfirmation'):
            owner.validate_structure(self.units,bad)
        self.units[1]['source_unit_id']=self.units[0]['source_unit_id']
        self.assertEqual([u['kb_chunk_id'] for u in owner.structural_members(self.units,['c1'])],['c0','c1'])

    def test_saved_version_clause_count_deduplicates_shared_aspect_originals(self):
        proposal=proposal_fixture();first,second=proposal['entries'][:2]
        scope1=owner.resolve_choices(proposal,dict(proposal_hash=proposal['proposal_hash'],selected_ids=[first['id']]),required_files=['f'])['f']
        scope2=owner.resolve_choices(proposal,dict(proposal_hash=proposal['proposal_hash'],selected_ids=[first['id'],second['id']]),required_files=['f'])['f']
        generation=dict(bridge_version=bridge.VERSION,confirmation=dict(reference_scope={}),candidate=dict(skill_spec=dict(output_schema=dict(result_contract=dict(
            checks=[dict(references=[dict(confirmed_scope=scope1)]),dict(references=[dict(confirmed_scope=scope2)])])))))
        view=bridge.project_bridge(dict(generation_json=dict(generations=[generation])))
        self.assertEqual(len(view['generations'][0]['summary']['reference_clauses']),2)

    def test_reader_reconstructs_exact_ranges_through_continuations_without_neighbors(self):
        scope=self.scope(['c4','c7']);execute=self.install_reader(scope)
        args=dict(document_name='设备手册',max_chars=5);returned=[]
        while True:
            result=execute(args).payload;self.assertTrue(result['ok'],result)
            returned.extend((h['source_chunk_id'],h['content']) for h in result['results'])
            if not result['continuation']:break
            args=dict(continuation=result['continuation'],max_chars=5)
        actual={cid:''.join(text for c,text in returned if c==cid) for cid in {c for c,_ in returned}}
        expected={h['chunk_id']:h['text'] for h in self.hits if h['chunk_id'] in {r['chunk_id'] for r in scope['ranges']}}
        self.assertEqual(actual,expected)
        self.assertEqual(result['reading_progress']['scope'],'confirmed_reference_scope')
        self.assertNotIn('c1',actual);self.search.assert_not_called()
        self.assertGreater(len(returned),len(expected))

    def test_drift_hash_order_and_permission_cannot_mint_a_receipt_or_search_fallback(self):
        scope=self.scope(['c4']);execute=self.install_reader(scope)
        self.hits[3]['text']+='被修改'
        result=execute(dict(document_name='设备手册')).payload
        self.assertFalse(result['ok']);self.assertEqual(result['error'],'reference_scope_reconfirmation_required')
        self.assertEqual(self.minted,[])
        self.hits[3]['text']=self.hits[3]['text'][:-3]
        with patch.object(owner,'document_identity',return_value={**IDENTITY,'file_hash':'changed'}):
            self.assertFalse(execute({}).payload['ok'])
        with patch.object(reader,'resolve_retrieval_scope',return_value=SimpleNamespace(canonical_scopes=())):
            self.assertFalse(execute({}).payload['ok'])
        reversed_units=list(reversed(self.units))
        with patch.object(reader,'ordered_children',return_value=reversed_units):
            self.assertFalse(execute({}).payload['ok'])
        self.assertEqual(self.minted,[]);self.search.assert_not_called()

    def test_v2_reads_complete_scope_and_deduplicates_check_binding(self):
        scope=self.scope(['c4','c7']);self.install_reader(scope)
        materials,gaps=retrieval.prepare_v2_references(None,self.host,self.frozen,self.check,lambda:None)
        self.assertEqual(gaps,[]);self.assertEqual(len(materials),6)
        another=deepcopy(self.check);another['check_id']='other'
        repeated,gaps=retrieval.prepare_v2_references(None,self.host,self.frozen,another,lambda:None)
        unique=inputs.deduplicate_materials(materials+repeated)
        self.assertEqual(len(unique),6)
        self.assertTrue(all(m['check_ids']==['check','other'] for m in unique))
        self.assertTrue(all(m['source']['source_ref'] in self.registry.delivery_windows for m in unique))
        self.search.assert_not_called()

    def test_v2_version_change_and_mid_read_hash_drift_discard_all_materials(self):
        scope=self.scope(['c4']);self.install_reader(scope)
        changed=deepcopy(self.frozen);changed['references'][0]['exact']['active_projection_id']='new'
        materials,gaps=retrieval.prepare_v2_references(None,self.host,changed,self.check,lambda:None)
        self.assertEqual(materials,[]);self.assertIn('packet_reference_scope_reconfirmation_required',gaps)
        self.hits[3]['text']+='changed'
        materials,gaps=retrieval.prepare_v2_references(None,self.host,self.frozen,self.check,lambda:None)
        self.assertEqual(materials,[]);self.assertIn('packet_reference_scope_reconfirmation_required',gaps)
        self.search.assert_not_called()

    def test_v2_projection_or_permission_drift_after_read_keeps_reconfirmation_reason(self):
        scope=self.scope(['c4']);self.install_reader(scope)
        with patch.object(retrieval,'reference_scope',side_effect=[None,None,ValueError('packet_reference_version_changed')]):
            materials,gaps=retrieval.prepare_v2_references(None,self.host,self.frozen,self.check,lambda:None)
        self.assertEqual(materials,[])
        self.assertEqual(gaps,['packet_reference_scope_reconfirmation_required'])

    def test_reconfirmation_gap_blocks_judgement_with_visible_reason_and_full_denominator(self):
        from tests.support.packet_v2 import frozen,snapshot,row,preparation
        rows=[row(1)];f=frozen();s=snapshot(rows);original=preparation(rows)
        f['fact_preparation'].pop('scope_annotation')
        f['checks'][0]['references']=[dict(doc_id='d',confirmed_scope=self.scope(['c4']))]
        record=SimpleNamespace(conn=None,source_enumeration=dict(all_rows=rows,complete=True))
        with patch.object(inputs,'read_source_rows',return_value=([m for m in original['materials'] if m['kind']=='source_row'],[])), \
             patch.object(retrieval,'prepare_v2_references',return_value=([],['packet_reference_scope_reconfirmation_required'])):
            prepared=inputs.prepare(SimpleNamespace(item_input=record),f,s,lambda:None)
        plan=inputs.pages(f,s,prepared,input_cap=f['capacity_contract']['input_budget'])
        self.assertEqual(len(plan['blocked_pairs']),1)
        self.assertEqual(plan['blocked_pairs'][0]['code'],'packet_reference_scope_reconfirmation_required')
        submitted=sum(len(p['target_pairs']) for p in plan['pages'])
        self.assertEqual(submitted+len(plan['blocked_pairs']),len(s['object_ids'])*len(s['check_ids']))

    def test_compilation_is_version_local_legacy_identity_unchanged_and_selection_changes_key(self):
        from tests.unit.test_authoring_runtime_bridge import checkpoint,confirmation,FIX
        from app.schemas.authoring_form import BridgeConfirmation
        cp=checkpoint('medication');c=confirmation(cp);caps=FIX['capabilities']()
        cp['reference_bindings']=[dict(file_id='f',document_id='d',name='设备手册')]
        cp['core_rules'][2]['effective_answer']['standards'][0].update(mode='reference',file_ids=['f'])
        legacy=bridge.compile_bridge(cp,c,caps,name='x')
        parsed=BridgeConfirmation.model_validate(c).model_dump(mode='json')
        self.assertNotIn('reference_scope',parsed)
        self.assertEqual(legacy,bridge.compile_bridge(cp,parsed,caps,name='x'))
        proposal=proposal_fixture();c['reference_scope']={k:proposal[k] for k in ('proposal_hash','selected_ids')}
        scopes=owner.resolve_choices(proposal,c['reference_scope'],required_files=['f'])
        new=bridge.compile_bridge(cp,c,caps,name='x',reference_scopes=scopes)
        selectors=new['candidate']['skill_spec']['output_schema']['result_contract']['checks'][0]['references']
        self.assertEqual(ReferenceSelector.model_validate(selectors[0]).model_dump(),selectors[0])
        self.assertNotIn('confirmed_scope',legacy['candidate']['skill_spec']['output_schema']['result_contract']['checks'][0]['references'][0])
        c['reference_scope']['selected_ids'].append(proposal['entries'][1]['id'])
        other=bridge.compile_bridge(cp,c,caps,name='x',reference_scopes=owner.resolve_choices(proposal,c['reference_scope'],required_files=['f']))
        self.assertNotEqual(new['generation_key'],other['generation_key'])
        self.assertNotEqual(new['generation_key'],legacy['generation_key'])
        self.assertEqual(selectors[0]['confirmed_scope'],json.loads(json.dumps(selectors[0]))['confirmed_scope'])
        with self.assertRaisesRegex(ValueError,'reconfirmation'):
            owner.resolve_choices({**proposal,'proposal_hash':'e'*64},c['reference_scope'],required_files=['f'])
        with self.assertRaisesRegex(ValueError,'selection_required'):
            owner.resolve_choices(proposal,dict(proposal_hash=proposal['proposal_hash'],selected_ids=[]),required_files=['f'])

    def test_manual_catalog_choices_compile_and_read_back_without_suggestions(self):
        from tests.unit.test_authoring_runtime_bridge import checkpoint,confirmation,FIX
        from app.schemas.authoring_form import BridgeConfirmation
        from app.services.authoring_form_service import AuthoringFormError
        cp=checkpoint('medication');c=confirmation(cp);caps=FIX['capabilities']()
        cp['reference_bindings']=[dict(file_id='f',document_id='d',name='设备手册')]
        for standard in cp['core_rules'][2]['effective_answer']['standards']:
            standard.update(mode='reference',file_ids=['f'])
        proposal=proposal_fixture();proposal.update(status='not_suggested',selected_ids=[])
        proposal.pop('aspects')
        ids=[e['id'] for e in proposal['entries'][:2]]
        c['reference_scope']=dict(proposal_hash=proposal['proposal_hash'],selected_ids=ids,
            by_aspect={'aspect:0':[ids[0]],'aspect:1':[ids[1]]})
        parsed=BridgeConfirmation.model_validate(c).model_dump(mode='json')
        scopes=bridge._resolve_reference_scope(None,cp,parsed,user_id='actor',proposal=proposal,complete=True)
        compiled=bridge.compile_bridge(cp,parsed,caps,name='手动核对范围',reference_scopes=scopes)
        checks=compiled['candidate']['skill_spec']['output_schema']['result_contract']['checks']
        readback=json.loads(json.dumps(checks))
        self.assertEqual(len(checks),2)
        for index,check in enumerate(readback):
            selector=ReferenceSelector.model_validate(check['references'][0]).model_dump()
            self.assertEqual(selector['confirmed_scope'],scopes[f'aspect:{index}']['f'])
            self.assertEqual(selector['confirmed_scope']['ranges'],proposal['entries'][index]['scope']['ranges'])
        negative=[]
        wrong_hash=deepcopy(parsed);wrong_hash['reference_scope']['proposal_hash']='e'*64
        negative.append((wrong_hash,proposal,'bridge_reference_scope_changed'))
        wrong_file=deepcopy(proposal);wrong_file['entries'][1]['file_id']='other-file'
        negative.append((parsed,wrong_file,'bridge_reference_scope_changed'))
        empty_aspect=deepcopy(parsed);empty_aspect['reference_scope']['by_aspect']['aspect:1']=[]
        empty_aspect['reference_scope']['selected_ids']=[ids[0]]
        negative.append((empty_aspect,proposal,'bridge_reference_scope_required'))
        for value,catalog,code in negative:
            with self.subTest(code=code),self.assertRaises(AuthoringFormError) as caught:
                bridge._resolve_reference_scope(None,cp,value,user_id='actor',proposal=catalog,complete=True)
            self.assertEqual(caught.exception.code,code)

    def test_manifest_and_repair_preserve_only_confirmed_material_bytes(self):
        from tests.support.packet_v2 import frozen,snapshot,row,preparation
        scope=self.scope(['c4']);self.install_reader(scope)
        materials,gaps=retrieval.prepare_v2_references(None,self.host,self.frozen,self.check,lambda:None)
        for material in materials:material['check_ids']=['c1','c2','c3']
        rows=[row(1)];f=frozen();s=snapshot(rows);p=preparation(rows)
        p['materials'].extend(materials)
        first=inputs.request(f,s,p,[[rows[0]['row_id'],'c1']])
        from app.services.packet_layered_evidence import repair_targets
        accumulator=SimpleNamespace(item_snapshot=dict(packet_v2=f),item_input=SimpleNamespace(scope_annotations=p['scope']))
        repairs=repair_targets(accumulator,dict(rows=[],candidates=[],missing=[[rows[0]['row_id'],'c1']]),first)
        follow=inputs.request(f,s,p,[[rows[0]['row_id'],'c1']],round_index=1,repairs=repairs)
        self.assertEqual(inputs.validate_manifest(first['manifest']),first['messages'])
        self.assertEqual(inputs.validate_manifest(follow['manifest']),follow['messages'])
        for request in (first,follow):
            body=json.loads(request['messages'][1]['content'])
            refs=[m['text'] for m in body['materials'] if m['kind']=='reference']
            self.assertEqual(refs,[h['text'] for h in self.hits[2:6]])
