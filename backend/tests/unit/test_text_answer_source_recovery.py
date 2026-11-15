"""Text answers: actual continuous deliveries and bounded source recovery."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from contextlib import ExitStack
import json
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from app.services.evidence_floor_service import audit_evidence_floor
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.tool_runtime.general_skill_text import GeneralSkillTextDelivery, actually_sent_sources, source_correction
from app.services.tool_runtime.general_skill_payload import project_section_result
from app.services.tool_runtime.kb_citation_audit import audit_kb_citations
from app.services import deep_agent_tool_runtime_service as runtime, general_task_service as tasks
from app.services.tool_runtime.registry import RuntimeToolSet, ToolDispatchResult


FIXTURE = Path(__file__).parents[1] / 'fixtures/text_answer_continuous_label.json'
ANSWER = {'output_schema': {'result_contract': {'kind': 'text'},
    'author_shape': {'kind': 'sections', 'conclusion': None}}}


def delivered(sources, batches, *, projected=True, send=True):
    registry = HostReceiptRegistry(request_id='run', run_id='run')
    mapping, hits = {}, {}
    for s in sources:
        receipt = registry.mint(document_id=s['document_id'], document_name=s['document_name'],
            chunk_id=s['chunk_id'], page_no=s['page_no'], excerpt=s['excerpt'],
            parse_run_id=s.get('parse_run_id', 'parse'), projection_id=s.get('projection_id', 'projection'),
            usage='citation', runtime_owner='tool_runtime', origin_run_id='run')
        mapping[s['source_ref']] = receipt.source_ref
        hits[s['source_ref']] = dict(source_ref=receipt.source_ref, doc_title=s['document_name'],
            page_no=s['page_no'], content=s['excerpt'], source_chunk_id=s['chunk_id'])
    delivery = GeneralSkillTextDelivery(registry, None, [])
    messages = []
    for batch in batches:
        payload = dict(ok=True, results=[deepcopy(hits[ref]) for ref in batch['refs']])
        delivery.returned(batch['tool'], payload)
        model = project_section_result(payload) if projected and batch['tool'] == 'read_skill_kb_section' else payload
        messages.append(dict(role='tool', content=json.dumps(model, ensure_ascii=False)))
    if send:
        delivery.input_sent(messages)
    return registry, delivery, messages, mapping


class ContinuousTextSources(unittest.TestCase):
    def test_original_run_quote_is_accepted_without_supporting_later_paragraphs(self):
        fixture = json.loads(FIXTURE.read_text(encoding='utf-8'))
        registry, delivery, _, _ = delivered(fixture['sources'], fixture['reads'])
        audit = audit_evidence_floor(fixture['original_output'], sources=actually_sent_sources(registry),
            run_id='run', source_required=True, allow_source_markers=True,
            read_windows=delivery.read_windows)
        self.assertEqual(audit['findings'][0]['gap_reasons'], [])
        self.assertEqual(len(audit['findings'][0]['basis']), 2)
        self.assertTrue(all(f['gap_reasons'] for f in audit['findings'][1:]))
        visible = audit_kb_citations(fixture['original_output'], [], registry=registry,
            read_windows=delivery.read_windows)
        self.assertEqual(visible.warnings, [])
        self.assertIn('原文：“【孕妇及哺乳期妇女用药】本品可穿过', visible.new_text)

    def sources(self, *, second_doc='doc', second_page=2):
        return [dict(source_ref='a', document_id='doc', document_name='合成资料.pdf', chunk_id='one',
                    page_no=2, excerpt='【规定】'),
                dict(source_ref='b', document_id=second_doc, document_name='合成资料.pdf', chunk_id='two',
                    page_no=second_page, excerpt='本项目每日最多一次。')]

    def audit(self, registry, delivery, quote='【规定】本项目每日最多一次。'):
        return audit_evidence_floor('依据：《合成资料.pdf》第2页\n原文：“'+quote+'”',
            version=ANSWER, sources=actually_sent_sources(registry), run_id='run',
            source_required=True, allow_source_markers=True, read_windows=delivery.read_windows)

    def test_three_object_types_accept_only_same_read_exact_original(self):
        for category, heading, body in [('用药','【用药】','使用前应权衡利弊。'),
                ('医保收费','【收费】','同一项目每日最多一次。'),('检查检验','【标本】','采血前须空腹八小时。')]:
            with self.subTest(category=category):
                src=self.sources();src[0]['excerpt']=heading;src[1]['excerpt']=body
                registry, delivery, _, _=delivered(src,[dict(tool='read_skill_kb_section',refs=['a','b'])])
                self.assertFalse(self.audit(registry,delivery,heading+body)['needs_manual'])
                pending_registry, pending_delivery, _, _ = delivered(src,
                    [dict(tool='read_skill_kb_section',refs=['a','b'])], send=False)
                unproven = audit_evidence_floor(body, version=ANSWER,
                    sources=actually_sent_sources(pending_registry), run_id='run', source_required=True,
                    allow_source_markers=True, read_windows=pending_delivery.read_windows)
                correction = source_correction(unproven)
                self.assertIsNotNone(correction)
                self.assertEqual(correction['paragraphs'], [dict(paragraph=1, start=body[:20])])
                self.assertIn('未找到支持该结论的原文，需人工核实', correction['prompt'])
                self.assertNotIn('资料未提及', correction['prompt'])
                self.assertNotIn('未记载', correction['prompt'])

    def test_separate_reads_search_hits_foreign_document_and_page_are_not_joined(self):
        cases=[(self.sources(),[dict(tool='read_skill_kb_section',refs=['a']),dict(tool='read_skill_kb_section',refs=['b'])]),
               (self.sources(),[dict(tool='search_skill_kb',refs=['a','b'])]),
               (self.sources(second_doc='other'),[dict(tool='read_skill_kb_section',refs=['a','b'])]),
               (self.sources(second_page=3),[dict(tool='read_skill_kb_section',refs=['a','b'])])]
        for src,batches in cases:
            with self.subTest(src=src,batches=batches):
                registry,delivery,_,_=delivered(src,batches)
                self.assertTrue(self.audit(registry,delivery)['needs_manual'])

    def test_returned_not_sent_and_rewritten_quote_are_not_accepted(self):
        registry,delivery,_,_=delivered(self.sources(),[dict(tool='read_skill_kb_section',refs=['a','b'])],send=False)
        self.assertTrue(self.audit(registry,delivery)['needs_manual'])
        registry,delivery,_,_=delivered(self.sources(),[dict(tool='read_skill_kb_section',refs=['a','b'])])
        self.assertTrue(self.audit(registry,delivery,'【规定】本项目每日最多两次。')['needs_manual'])

    def test_unknown_middle_fragment_and_partial_transport_do_not_grant_adjacency(self):
        src=self.sources()
        src.insert(1,dict(source_ref='middle',document_id='doc',document_name='合成资料.pdf',
            chunk_id='middle',page_no=2,excerpt='这段不可跳过。'))
        registry,delivery,_,_=delivered(src,[dict(tool='read_skill_kb_section',refs=['a','middle','b'])])
        self.assertTrue(self.audit(registry,delivery)['needs_manual'])
        registry,delivery,messages,_=delivered(self.sources(),
            [dict(tool='read_skill_kb_section',refs=['a','b'])],send=False,projected=False)
        reduced=json.loads(messages[0]['content'])
        reduced['results'][1]['content']='本项目'
        delivery.input_sent([dict(role='tool',content=json.dumps(reduced,ensure_ascii=False))])
        self.assertEqual(delivery.read_windows,[])
        self.assertTrue(self.audit(registry,delivery)['needs_manual'])

    def test_different_projection_or_read_order_cannot_be_spliced(self):
        for key in ('parse_run_id','projection_id'):
            with self.subTest(key=key):
                src=self.sources();src[1][key]='other'
                registry,delivery,_,_=delivered(src,[dict(tool='read_skill_kb_section',refs=['a','b'])])
                self.assertTrue(self.audit(registry,delivery)['needs_manual'])
        registry,delivery,_,_=delivered(self.sources(),[dict(tool='read_skill_kb_section',refs=['b','a'])])
        self.assertTrue(self.audit(registry,delivery)['needs_manual'])

    def test_text_with_explicit_judgement_uses_the_same_continuous_windows(self):
        src=self.sources();src[1]['excerpt']='本项禁用。'
        registry,delivery,_,_=delivered(src,[dict(tool='read_skill_kb_section',refs=['a','b'])])
        audit=audit_evidence_floor('结论：禁用\n依据：《合成资料.pdf》第2页\n原文：“【规定】本项禁用。”',
            sources=actually_sent_sources(registry),run_id='run',source_required=True,allow_source_markers=True,
            read_windows=delivery.read_windows)
        self.assertFalse(audit['needs_manual'],audit)

    def test_literal_subrange_across_two_units_keeps_both_source_refs(self):
        registry,delivery,_,_=delivered(self.sources(),[dict(tool='read_skill_kb_section',refs=['a','b'])])
        audit=self.audit(registry,delivery,'规定】本项目每日')
        self.assertFalse(audit['needs_manual'],audit)
        self.assertEqual(len(audit['findings'][0]['basis']),2)


class TextSourceRecoveryLoop(unittest.TestCase):
    def test_bare_current_receipt_survives_the_real_floor_and_grounding_exit(self):
        def bare(observation):
            return {**self.corrected(observation),
                'content': self.corrected(observation)['content'].replace('[[source:', '[[')}
        result, seen, dispatched = self.run_agent([self.call(), bare])
        from app.services.chat_artifact_service import validate_knowledge_grounding
        self.assertEqual(len(seen), 2)
        self.assertEqual(len(dispatched), 1)
        self.assertNotIn('[[', result['output'])
        self.assertFalse(result['trace']['evidence_floor']['needs_manual'])
        self.assertIsNotNone(validate_knowledge_grounding(result['knowledge_grounding']))
        self.assertEqual(len(result['knowledge_grounding']['sources']), 1)

    def run_agent(self, responses, *, tool='read_skill_kb_section', declared=True, available=True):
        seen, dispatched = [], []
        with TemporaryDirectory() as tmp, ExitStack() as stack:
            root=Path(tmp)
            cfg=SimpleNamespace(sandbox_image='test',sandbox_timeout_seconds=120,
                storage_root=root,sandbox_staged_dir=root)
            stack.enter_context(patch.object(runtime,'get_settings',return_value=cfg))
            stack.enter_context(patch.object(runtime,'stage_input_files',return_value=root))
            stack.enter_context(patch.object(runtime,'cleanup_staged_dir'))
            stack.enter_context(patch('app.services.common_result_exit_service.submission_input',return_value='合成输入'))
            stack.enter_context(patch('app.services.sandbox_backend_adapter.resolve_effective_backend',return_value='none'))
            stack.enter_context(patch('app.services.sandbox_build_service.get_active_packages_for_prompt',return_value={'python':[],'npm':[]}))
            stack.enter_context(patch('app.services.general_agent_runtime_service._get_artifacts_dir',return_value=root/'artifacts'))
            def build(*,dispatch_ctx,**kwargs):
                reg=HostReceiptRegistry(request_id='run',run_id='run')
                dispatch_ctx.knowledge_receipt_registry=reg
                def read(args):
                    dispatched.append(args)
                    receipt=reg.mint(document_id='doc',document_name='合成资料.pdf',chunk_id='body',page_no=2,
                        excerpt='同一项目每日最多一次。',usage='citation',runtime_owner='tool_runtime',origin_run_id='run')
                    return ToolDispatchResult(dict(ok=True,results=[dict(doc_title='合成资料.pdf',page_no=2,
                        content=receipt.excerpt,source_ref=receipt.source_ref,source_chunk_id='body')]))
                schemas=[dict(type='function',function=dict(name=tool,parameters=dict(type='object',properties={})))] if available else []
                tools=RuntimeToolSet(schemas=schemas,executors={tool:read} if available else {})
                tools.dispatch_context=dispatch_ctx
                return tools
            stack.enter_context(patch.object(runtime,'_build_tool_runtime_tool_set',side_effect=build))
            def model(messages,tools,**kwargs):
                seen.append((deepcopy(messages),deepcopy(tools)))
                index=len(seen)-1
                self.assertLess(index,len(responses),'source recovery exceeded one reminder/correction')
                response=responses[index]
                return response(seen[-1]) if callable(response) else response
            stack.enter_context(patch.object(tasks,'_call_llm_with_tools',side_effect=model))
            version=deepcopy(ANSWER)
            version.update(skill_id='ordinary',tool_runtime_tools_json={'schema_version':'tool_runtime_tools_v1',
                'enabled_tools':[tool] if declared else []})
            result=runtime.run_tool_runtime_agent(run_id='run',system_prompt='依据资料回答',user_input='合成输入',
                bound_files=[],agent_policy={'max_steps':5},version_meta=version)
        return result,seen,dispatched

    def call(self, tool='read_skill_kb_section'):
        return dict(tool_calls=[dict(id='call',type='function',function=dict(name=tool,arguments='{}'))])

    def corrected(self, observation):
        messages,_=observation
        payloads=[json.loads(m['content']) for m in messages if m['role']=='tool']
        def refs(value):
            if isinstance(value,dict):
                if value.get('source_ref'):yield value['source_ref']
                for v in value.values():yield from refs(v)
            elif isinstance(value,list):
                for v in value:yield from refs(v)
        ref=next(refs(payloads[-1]))
        return dict(content=f'每天最多一次。[[source:{ref}]]')

    def test_missing_paragraph_gets_one_correction_then_verifies(self):
        result,seen,dispatched=self.run_agent([self.call(),dict(content='每天最多一次。'),self.corrected])
        self.assertEqual(len(seen),3)
        self.assertEqual(len(dispatched),1)
        steps=[s for s in result['trace']['steps'] if s.get('tool')=='text_answer_source_correction']
        self.assertEqual(len(steps),1)
        self.assertIn('第1段',seen[-1][0][-1]['content'])
        self.assertIn('未找到支持该结论的原文，需人工核实',seen[-1][0][-1]['content'])
        self.assertNotIn('资料未提及',seen[-1][0][-1]['content'])
        self.assertFalse(result['trace']['evidence_floor']['needs_manual'])

    def test_zero_tool_reminder_then_label_read_is_required_and_verifies(self):
        result,seen,dispatched=self.run_agent([dict(content='每天最多一次。'),self.call('read_drug_label'),self.corrected],
            tool='read_drug_label')
        self.assertEqual(len(seen),3)
        self.assertEqual(len(dispatched),1)
        self.assertEqual(sum(s.get('tool')=='text_answer_source_tool_reminder' for s in result['trace']['steps']),1)
        reminder = seen[1][0][-1]['content']
        self.assertIn('未找到支持该结论的原文，需人工核实',reminder)
        self.assertNotIn('资料未提及',reminder)
        self.assertFalse(result['trace']['evidence_floor']['needs_manual'])

    def test_unconfirmed_correction_keeps_existing_source_floor(self):
        result,seen,_=self.run_agent([self.call(),dict(content='每天最多一次。'),
            dict(content='未找到支持该结论的原文，需人工核实')])
        self.assertEqual(len(seen),3)
        self.assertEqual(sum(s.get('tool')=='text_answer_source_correction' for s in result['trace']['steps']),1)
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])

    def test_repeated_no_tool_answer_gets_only_one_of_each_then_manual(self):
        result,seen,_=self.run_agent([dict(content='每天最多一次。')]*3,tool='read_drug_label')
        self.assertEqual(len(seen),3)
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])
        self.assertEqual(sum(s.get('tool')=='text_answer_source_tool_reminder' for s in result['trace']['steps']),1)
        self.assertEqual(sum(s.get('tool')=='text_answer_source_correction' for s in result['trace']['steps']),1)

    def test_rejected_quote_gets_one_correction_and_ignoring_it_stays_manual(self):
        bad='依据：《合成资料.pdf》第2页\n原文：“本次未交付的虚构原文”'
        result,seen,_=self.run_agent([self.call(),dict(content=bad),dict(content=bad)])
        self.assertEqual(len(seen),3)
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])
        self.assertEqual(sum(s.get('tool')=='text_answer_source_correction' for s in result['trace']['steps']),1)

    def test_explicit_no_source_reply_finishes_and_unbound_text_has_no_reminder(self):
        for reply,declared in [('资料未提及，需人工核实',True),('请补充本次问题',False)]:
            with self.subTest(declared=declared):
                result,seen,_=self.run_agent([dict(content=reply)]*(2 if declared else 1),declared=declared,available=False)
                self.assertEqual(len(seen),2 if declared else 1)
                self.assertFalse(any(s.get('tool')=='text_answer_source_correction' for s in result['trace']['steps']))

    def test_unavailable_declared_tools_cannot_bypass_the_source_floor(self):
        result,seen,_=self.run_agent([dict(content='每天最多一次。')]*3,tool='read_drug_label',available=False)
        self.assertEqual(len(seen),3)
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])

    def test_json_shaped_text_answer_cannot_bypass_the_same_floor(self):
        result,seen,_=self.run_agent([dict(content='{"answer":"每天最多一次。"}')]*3,
            tool='read_drug_label',available=False)
        self.assertEqual(len(seen),3)
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])



class StructuralAnswerLines(unittest.TestCase):
    def audit(self, text, sources=()):
        return audit_evidence_floor(text, version=ANSWER, sources=sources, run_id='run',
            source_required=True, allow_source_markers=True)

    def test_three_domains_keep_pure_labels_without_requiring_a_source(self):
        for label, heading, body in [('用药', '**孕妇及哺乳期：**', '使用前应充分权衡利弊。'),
                ('医保收费', '**收费项目：**', '同一项目每日最多一次。'),
                ('检查检验', '**标本：**', '采血前须空腹八小时。')]:
            with self.subTest(label=label):
                sources=ContinuousTextSources().sources();sources[0]['excerpt']=body
                registry,_,_,_=delivered(sources[:1], [dict(tool='search_skill_kb',refs=['a'])])
                text='**回答：**\n\n### 一、用法\n\n'+heading+'\n'+body+'\n依据：《合成资料.pdf》第2页\n原文：“'+body+'”'
                result=self.audit(text,actually_sent_sources(registry))
                self.assertFalse(result['needs_manual'],result)
                self.assertEqual(len(result['findings']),1)
                self.assertEqual(result['output'],text)

    def test_labels_alone_are_structure_and_still_render(self):
        text='**回答：**\n\n### 一、用法\n\n**孕妇及哺乳期：**'
        result=self.audit(text)
        self.assertEqual(result['findings'],[])
        self.assertEqual(result['output'],text)

    def test_separators_are_not_conclusions_and_still_render(self):
        sources=ContinuousTextSources().sources()[:1];sources[0]['excerpt']='本项目每日最多一次。'
        registry,_,_,_=delivered(sources,[dict(tool='search_skill_kb',refs=['a'])])
        sources=actually_sent_sources(registry);ref=sources[0]['source_ref']
        for separator in ['---','***','___','－－－','＊＊＊','＿＿＿',' \t----\t ']:
            with self.subTest(separator=separator):
                text=f'第一项：本项目每日最多一次。[[source:{ref}]]\n\n{separator}\n\n第二项：本项目每日最多一次。[[source:{ref}]]'
                result=self.audit(text,sources)
                self.assertFalse(result['needs_manual'],result)
                self.assertEqual(len(result['findings']),2)
                self.assertEqual(result['output'],text)
                empty=self.audit(separator)
                self.assertEqual(empty['findings'],[])
                self.assertEqual(empty['output'],separator)
        for text in ['--- 请先核实。','***请先核实。***','___请先核实。___','－－－ 请先核实。']:
            with self.subTest(factual_line=text):
                self.assertTrue(self.audit(text)['needs_manual'])

    def test_factual_sentences_reminders_and_citations_are_not_structure(self):
        for text in ['根据《合成资料.pdf》说明书，孕妇慎用。', '请务必在医生指导下使用',
                '**请务必在医生指导下使用：**', '### 根据《合成资料.pdf》说明书，孕妇慎用',
                '### 孕妇慎用', '### 同一项目每日最多一次', '### 检查须空腹八小时',
                '**孕妇：慎用。**', '**检查：空腹八小时**', '**慎用**',
                '### 不合理', '### The charge is covered', '### 用法 [[source:invented]]']:
            with self.subTest(text=text):
                result=self.audit(text)
                self.assertTrue(result['needs_manual'],result)

    def test_label_never_lends_a_preceding_quote_to_a_later_claim(self):
        sources=ContinuousTextSources().sources();sources[0]['excerpt']='同一项目每日最多一次。'
        registry,_,_,_=delivered(sources[:1],[dict(tool='search_skill_kb',refs=['a'])])
        text='依据：《合成资料.pdf》第2页\n原文：“同一项目每日最多一次。”\n\n**收费项目：**\n\n本项可以重复收费。'
        result=self.audit(text,actually_sent_sources(registry))
        self.assertTrue(result['needs_manual'])
        self.assertIn('answer_source_missing',result['findings'][-1]['gap_reasons'])

    def test_source_leadins_in_three_domains_only_describe_the_source(self):
        cases = [
            ('用药', '根据《硫酸庆大霉素注射液》说明书（辰欣药业，2ml:80mg）第2页“孕妇及哺乳期妇女用药”项：',
             '使用前应充分权衡利弊。'),
            ('用药文件名', '根据《硫酸庆大霉素注射液-辰欣药业-2ml：80mg.pdf》说明书第2页内容：',
             '使用前应充分权衡利弊。'),
            ('医保收费', '依据《医疗服务收费目录》（2026版）第3章“收费项目”部分：',
             '同一项目每日最多一次。'),
            ('检查检验', '参考检验操作规程.pdf第2节标本采集一节:',
             '采血前须空腹八小时。'),
        ]
        for domain, leadin, body in cases:
            with self.subTest(domain=domain):
                source = ContinuousTextSources().sources()[:1]
                source[0]['excerpt'] = body
                registry, _, _, _ = delivered(source, [dict(tool='search_skill_kb', refs=['a'])])
                sources = actually_sent_sources(registry)
                text = leadin + '\n\n' + body + f"[[source:{sources[0]['source_ref']}]]"
                result = self.audit(text, sources)
                self.assertFalse(result['needs_manual'], result)
                self.assertEqual(len(result['findings']), 1)
                self.assertEqual(result['output'], text)

    def test_source_leadin_variants_still_render_without_becoming_claims(self):
        for leadin in ['见《资料》：', '摘自《资料》第三章内容：', '来自资料.docx（修订版）第十二页：',
                '按照《资料》说明书第2页原文：', '根据《资料》第2页第3节“范围”项：',
                '**根据《资料》第2页内容：**', '### 根据《资料》第2页内容：']:
            with self.subTest(leadin=leadin):
                result = self.audit(leadin)
                self.assertEqual(result['findings'], [], result)
                self.assertEqual(result['output'], leadin)

    def test_source_leadins_with_claims_or_ambiguous_syntax_still_need_sources(self):
        for text in ['根据《X》说明书，孕妇慎用：', '依据说明书应减量：',
                '根据指南第3页，剂量为40mg：', '根据《X》第3页剂量40mg：',
                '依据《X》孕妇可以使用项：', '参考《X》检查正常部分：',
                '根据《X》说明书（孕妇慎用）第2页：', '根据《X》第2页“本项为安全”部分：',
                '根据《X》第2页“孕妇能用”项：', '根据《X》“用量四十毫克”项：',
                '根据《X》“本品穿过胎盘。”项：',
                '根据《X》第2页需要核实：', '根据《X》第2页建议：',
                '根据《X》第2页内容', '根据《X》第2页：孕妇慎用',
                '根据上述原文：', '依据上方原文：', '根据《X》第2页 [[source:invented]]：']:
            with self.subTest(text=text):
                result = self.audit(text)
                self.assertTrue(result['needs_manual'], result)
                self.assertTrue(any('answer_source_missing' in f['gap_reasons']
                                    for f in result['findings']), result)

    def test_source_leadin_never_lends_evidence_to_the_next_paragraph(self):
        source = ContinuousTextSources().sources()[:1]
        source[0]['excerpt'] = '同一项目每日最多一次。'
        registry, _, _, _ = delivered(source, [dict(tool='search_skill_kb', refs=['a'])])
        sources = actually_sent_sources(registry)
        text = (f"同一项目每日最多一次。[[source:{sources[0]['source_ref']}]]\n\n"
                '根据《合成资料.pdf》第2页内容：\n依据上述原文，本项可以重复收费。')
        result = self.audit(text, sources)
        self.assertEqual(len(result['findings']), 2, result)
        self.assertEqual(result['findings'][0]['gap_reasons'], [])
        self.assertEqual(result['findings'][1]['gap_reasons'], ['answer_source_missing'])
        self.assertTrue(result['needs_manual'])

    def test_source_leadin_does_not_relax_quote_page_or_delivery_checks(self):
        for sent, page, quote in [(False, 2, '同一项目每日最多一次。'),
                (True, 3, '同一项目每日最多一次。'), (True, 2, '本项目没有任何次数限制。')]:
            with self.subTest(sent=sent, page=page, quote=quote):
                source = ContinuousTextSources().sources()[:1]
                source[0]['excerpt'] = '同一项目每日最多一次。'
                registry, _, _, _ = delivered(source, [dict(tool='search_skill_kb', refs=['a'])], send=sent)
                text = ('根据《合成资料.pdf》第2页内容：\n\n同一项目每日最多一次。\n'
                        f'依据：《合成资料.pdf》第{page}页\n原文：“{quote}”')
                result = self.audit(text, actually_sent_sources(registry))
                self.assertTrue(result['needs_manual'], result)

    def test_correction_explains_how_to_handle_unproven_opening_and_closing(self):
        from app.services.tool_runtime.general_skill_text import source_correction
        correction=source_correction(self.audit('请务必在医生指导下使用'))
        self.assertIn('没有出处的开头引导语、结尾提醒，请删掉或并入有出处的段落，不要单独成段。',correction['prompt'])

if __name__ == '__main__':
    unittest.main()
