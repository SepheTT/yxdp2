"""Real recorded excerpts; no model, database, or test service required."""
from tests.support.patient_record_real_fixture import resolve_real_fixture, LazyRealJSON
import copy
import json
from pathlib import Path
import unittest
from app.services.patient_record_qa_service import QAService
from app.services.patient_record_qa_evidence import digest

FIXTURE = LazyRealJSON('patient_record_qa/fix1.json')


def engine(case):
    obj = QAService(case['context'], None, None, None, None)
    obj.sources = {s['source_ref']:s for s in copy.deepcopy(case['sources'])}
    return obj


class RecordedGate(unittest.TestCase):
    def test_q03_twelve_exact_substrings_resolve_inside_read_receipts(self):
        case=FIXTURE[0]; obj=engine(case)
        for fact in case['facts']:
            with self.subTest(text=fact['text']):
                sources=obj.gate(fact)
                self.assertTrue(sources)
                for source in sources:
                    receipt=obj.sources[source['source_ref']]
                    self.assertEqual(source['excerpt'],receipt['excerpt'][source['start']-receipt['start']:source['end']-receipt['start']])

    def test_q06_operation_recovers_but_absence_claim_stays_rejected(self):
        obj=engine(FIXTURE[1])
        self.assertTrue(obj.gate(FIXTURE[1]['facts'][0]))
        self.assertIsNone(obj.gate(FIXTURE[1]['facts'][1]))

    def test_wrong_range_forged_stale_unreturned_and_tampered_rejected(self):
        case=FIXTURE[0]
        for change in ('range','ref','run','returned','eligible','hash','version'):
            obj=engine(case);fact=copy.deepcopy(case['facts'][1]);c=fact['citations'][0];s=obj.sources[c['source_ref']]
            if change=='range':c.update(start=1,end=5)
            if change=='ref':c['source_ref']='classification-only'
            if change=='run':s['qa_run_id']='old'
            if change=='returned':s['returned']=False
            if change=='eligible':s['citation_eligible']=False
            if change=='hash':s['excerpt']+='tamper'
            if change=='version':s['version_id']='other'
            with self.subTest(change=change):self.assertIsNone(obj.gate(fact))

    def test_ambiguous_repeated_line_requires_exact_offsets(self):
        obj=engine(FIXTURE[0]);fact=copy.deepcopy(FIXTURE[0]['facts'][7]);c=fact['citations'][0]
        c['excerpt']=c['excerpt'].splitlines()[0]
        self.assertIsNone(obj.gate(fact))
        c.update(start=551,end=551+len(c['excerpt']))
        self.assertTrue(obj.gate(fact))

    def test_inner_excerpt_cannot_drop_negation_suspicion_or_plan(self):
        for text in ('未使用头孢。','考虑肺炎。','拟行手术。'):
            obj=engine(FIXTURE[0]);s=next(iter(obj.sources.values()))
            s.update(excerpt=text,start=0,end=len(text),content_hash=digest(text))
            fact={'text':text[2:],'citations':[{'source_ref':s['source_ref'],'excerpt':text[2:]}]}
            self.assertIsNone(obj.gate(fact))


class InputReduction(unittest.TestCase):
    def test_step_caps_preserve_call_output_limits_with_dynamic_input_debits(self):
        from app.services.patient_record_qa_service import LIMITS, GLOBAL_BUDGET
        self.assertEqual(GLOBAL_BUDGET,(17,192000,66000,300))
        self.assertEqual(sum(n for n,_,_ in LIMITS.values()),16)
        self.assertEqual(LIMITS['verify'],(4,24000,4000))
        self.assertEqual(sum(n*o for n,_,o in LIMITS.values()),60000)
        self.assertEqual(max(i for _,i,_ in LIMITS.values()),24000)
        self.assertEqual(max(o for _,_,o in LIMITS.values()),6000)

    def test_broad_drug_question_retains_category_and_expanded_aliases(self):
        from app.services.patient_record_qa_service import prefilter_records
        records=[{'occurrence_id':str(i),'dimension':d,'fields':{'name':n}} for i,(d,n) in enumerate([
            ('medication_order','阿莫西林'),('billing','注射用头孢曲松钠'),('diagnosis','肺炎'),('basic_info','床号')])]
        kept,_=prefilter_records(records,'用了哪些抗菌药',['抗菌药','头孢曲松'],['medication_order','billing','diagnosis','basic_info'])
        self.assertEqual({f['occurrence_id'] for f in kept},{'0','1'})

    def test_unknown_semantics_falls_back_without_silent_exclusion(self):
        from app.services.patient_record_qa_service import prefilter_records
        rows=[{'occurrence_id':'x','dimension':'diagnosis','fields':{'name':'陌生术语'}}]
        kept,_=prefilter_records(rows,'情况如何',['情况'],['diagnosis'])
        self.assertEqual(kept,rows)

    def test_more_than_24_terms_are_batched_not_discarded(self):
        obj=engine(FIXTURE[0]);words=['词'+str(i) for i in range(27)]
        self.assertEqual(obj.merge_terms(words,'system',48),words)

    def test_window_contains_full_hit_line_and_neighbors(self):
        from app.services.patient_record_qa_evidence import match_window
        text='前言\n'*100+'计划使用头孢曲松，尚未执行。\n观察反应\n'+'后文\n'*100
        start=text.index('头孢曲松');a,b=match_window(text,start,start+4)
        self.assertIn('计划使用头孢曲松，尚未执行。',text[a:b])
        self.assertIn('观察反应',text[a:b]);self.assertLess(b-a,len(text))

    def test_composition_shares_original_without_merging_duplicate_rows(self):
        from app.services.patient_record_qa_service import compose_input
        original={'source_ref':'s','start':0,'end':3,'text':'医嘱甲'}
        candidates=[{'id':str(i),'fields':{'name':'医嘱甲'},'originals':[original]} for i in range(2)]
        body,omitted=compose_input('分别列出',candidates,[],0,'v')
        self.assertFalse(omitted);self.assertEqual(len(body['originals']),1)
        self.assertEqual([c['id'] for c in body['classified']],['0','1'])

    def test_fragments_cover_overlap_and_keep_every_distinct_physical_row(self):
        obj=engine(FIXTURE[0]);source=next(iter(obj.sources.values()))
        text='医嘱甲\n医嘱甲\n医嘱乙\n'
        a={**source,'start':0,'end':len(text),'excerpt':text}
        b={**a,'source_ref':'second'}
        pieces=obj.fragments([{'source':a,'text':text},{'source':b,'text':text}])
        self.assertEqual(''.join(p['text'] for p in pieces),text)


class RecordedBudgets(unittest.IsolatedAsyncioTestCase):
    async def test_all_645_records_prefilter_and_fit_select_slots(self):
        from app.services.patient_record_qa_service import prefilter_records
        fixture=json.loads(resolve_real_fixture('patient_record_qa/fix1-classification.json').read_text())
        self.assertEqual(len(fixture['records']),645)
        for run,count,batch_count in zip(fixture['runs'],(115,69),(2,1)):
            exp=run['expanded'];records,deferred=prefilter_records(fixture['records'],run['question'],exp['terms'],exp['categories'])
            obj=engine(FIXTURE[0]);base={'question':run['question'],'terms':exp['terms']}
            compact=[{'id':f['occurrence_id'],'dimension':f['dimension'],'fields':f['fields']} for f in records]
            batches=[b async for b in obj.batches('select','records',compact,base)]
            self.assertEqual(len(records),count);self.assertEqual(len(batches),batch_count)
            self.assertEqual(len(records)+len(deferred),645)
            self.assertEqual(sum(map(len,batches)),count)

    async def test_specific_hit_processed_before_generic_and_no_term_dropped(self):
        obj=engine(FIXTURE[0]);obj.question='手术当天血氧读数';words=['记录','%','SpO2']
        obj.merge_terms(words,'system',48);calls=[]
        async def pages(*a,**kw):
            return [{'keywords':['%'],'source':{'source_ref':'generic','unit_id':'a'}},
                    {'keywords':['SpO2'],'source':{'source_ref':'specific','unit_id':'b'}}], 'complete', []
        async def read(ref,**kw):calls.append(ref);return []
        obj.pages=pages;obj.read=read
        obj.context={**obj.context,'directory':{'items':[]}}  # This test isolates hit ordering.
        await obj.search_extract(words,'extract')
        self.assertEqual(calls,['specific','generic'])
        self.assertEqual({t['term'] for t in obj.terms},set(words))


class WindowTool(unittest.TestCase):
    def test_long_match_continuation_stops_at_context_end(self):
        from unittest.mock import patch
        from app.services import patient_record_tools as tools, patient_record_qa_evidence as evidence
        from app.services.patient_record_qa_contract import ToolInput
        text='前言\n'+'拟行手术，'+'术前评估'*3000+'。\n观察反应。\n'+'无关后文\n'*100
        source={'source_ref':'hit','page_no':1,'unit_id':'u','representation':'full_text','match_start':5,'match_end':7}
        saved={'hit':source};unit={'unit_id':'u','page_no':1,'full_text':text}
        def register(conn,ctx,call_id,**fields):
            ref=str(len(saved));saved[ref]={**fields,'source_ref':ref,'excerpt':fields['text'][fields['start']:fields['end']]};return saved[ref]
        with patch.object(tools.access,'page_content',return_value={'page':{'status':'success','quality_grade':'high'},'units':[unit]}),patch.object(evidence,'lookup',side_effect=lambda conn,ctx,ref:saved[ref]),patch.object(evidence,'register',side_effect=register):
            args=ToolInput(tool='patient_record_read_original',binding_revision=1,source_ref='hit',match_context=True)
            pieces=[]
            while True:
                result=tools._patient_record_read_original(None,{}, {},{},args,'call')
                pieces.extend(i['text'] for i in result['items'])
                if not result['continuation']:break
                args=ToolInput(tool='patient_record_read_original',binding_revision=1,continuation=result['continuation'])
        a,b=evidence.match_window(text,5,7)
        self.assertEqual(''.join(pieces),text[a:b]);self.assertGreater(len(pieces),1)
        self.assertNotIn('无关后文',''.join(pieces))

    def test_window_table_header_is_authenticated_and_carried_to_each_piece(self):
        from unittest.mock import patch
        from app.services import patient_record_tools as tools, patient_record_qa_evidence as evidence
        from app.services.patient_record_qa_contract import ToolInput
        rows='<tr><th>时间</th><th>血氧</th></tr>'+''.join(f'<tr><td>10:{i:02}</td><td>99%</td></tr>' for i in range(50))
        text='时间 血氧\n'+'\n'.join(f'10:{i:02} 99%' for i in range(50))
        a=text.index('10:25');source={'source_ref':'hit','page_no':1,'unit_id':'u','representation':'table_text','match_start':a,'match_end':a+5}
        unit={'unit_id':'u','page_no':1,'unit_type':'table','table_ref':{'raw_structure':{'html':'<table>'+rows+'</table>'}}}
        ctx=FIXTURE[0]['context'];saved={}
        def register(conn,context,call_id,**fields):
            excerpt=fields['text'][fields['start']:fields['end']]
            ref=str(len(saved));s={**fields,**ctx,'source_ref':ref,'excerpt':excerpt,'content_hash':digest(excerpt),'returned':True,'returned_to':ctx['user_id']}
            saved[ref]=s;return s
        with patch.object(tools.access,'page_content',return_value={'page':{'status':'success','quality_grade':'high'},'units':[unit]}),patch.object(evidence,'lookup',return_value=source),patch.object(evidence,'register',side_effect=register):
            result=tools._patient_record_read_original(None,ctx,{},{},ToolInput(tool='patient_record_read_original',binding_revision=1,source_ref='hit',match_context=True),'call')
        item=result['items'][0]
        self.assertEqual(item['header_source']['excerpt'],'时间 血氧')
        obj=engine(FIXTURE[0]);pieces=obj.fragments([item])
        content=[p for p in pieces if '10:25' in p['text']]
        self.assertTrue(content);self.assertEqual(content[0]['header']['excerpt'],'时间 血氧')
