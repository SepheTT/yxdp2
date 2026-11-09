"""Offline question/fact delivery, shared arithmetic and unchanged citation gates."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack
import copy
import json
import unittest
from unittest.mock import patch, MagicMock

from app.services import patient_record_sourceqa_facts as facts
from app.services import patient_record_sourceqa_index as index
from app.services import patient_record_sourceqa_reading as reading
from app.services import source_qa_service as qa
from app.services.document_source_reading_service import ReadingBudget
from app.services.source_qa_contract import parse_answer
from tests.unit.test_patient_record_sourceqa_trial import unit


def parent(text, his=False):
    span = dict(unit_id='u', start=0, end=len(text), chunk_start=0, chunk_end=len(text), representation='full_text')
    identity = dict(doc_id='d', physical_spans=[span])
    result = unit(text=text, evidence_text=text, system_annotations=[], physical_spans=[span], source_kind='pdf')
    result['source_identity'] = identity
    if his:
        result.update(physical_spans=[], locators=[dict(kind='snapshot_detail', unit_id='u', detail_id='detail',
            unit_start=0, unit_end=len(text), chunk_start=0, chunk_end=len(text))], page_no=None)
        identity.update(physical_spans=[], locators=result['locators'])
    return result


def fake_medication_projection(row):
    """Fixed-ID reader fixture; real grouping/selection is tested separately."""
    from app.services.patient_record_medication_tool import medication_navigation
    projection = MagicMock()
    selected = set()
    def select(ids):
        if not set(ids) <= {row['entry_id']}:
            raise ValueError('source_qa_lookup_entry_not_in_index')
        selected.update(ids)
    def page(args, *, navigation_only=False):
        items = [medication_navigation(row)] if navigation_only else ([row] if row['entry_id'] in selected else [])
        return dict(items=items, has_more=False, status='complete')
    projection.select.side_effect = select
    projection.page.side_effect = page
    return projection


class FactDelivery(unittest.TestCase):
    def prepare(self, question, category='medication_order', cap=24000, generation='g', his=False, text=None, fragment=False, separator='\n'):
        text = text or '合成药 开始：2026-10-01 12:00 停止：2026-10-03 06:00'
        p = parent(text, his)
        ctx = dict(user_id='user', session_id='s', qa_run_id='q', encounter_id='e', version_id='v',
                   parse_run_id='p', document_id='d', generation_id=generation, revision=1,
                   source_kind='mda_medcase' if his else 'pdf')
        source = dict(source_ref='receipt', page_no=p['page_no'], unit_id='u', representation='full_text',
                      start=0, end=len(text), citation_eligible=True)
        if fragment:
            boundary = text.index('停止')
            left, right = text[:boundary].removesuffix(separator), text[boundary:]
            spans = [dict(unit_id='u',representation='full_text',start=0,end=len(left),chunk_start=0,chunk_end=len(left)),
                dict(unit_id='u2',representation='full_text',start=0,end=len(right),chunk_start=boundary,chunk_end=len(text))]
            p.update(physical_spans=spans)
            p['source_identity']['physical_spans'] = spans
            source.update(unit_id='record-fragment:synthetic',representation='sourceqa_fragment',physical_spans=spans)
        location = dict(page_no=p['page_no'], unit_id='u', start=0, end=len(text),
                        **({'locator':dict(kind='snapshot_detail')} if his else {}))
        record = dict(fact_id='f', quality='needs_review', fields=dict(name='合成项目', result='高', abnormal_flag='H'), sources=[location])
        medication = dict(entry_id='entry', classification='drug', source_role='order', name='合成药',
                          start_time='2026-10-01 12:00', stop_time='2026-10-03 06:00', sources=[location])
        conn = MagicMock()
        dirty = {'locked': False}
        conn.commit.side_effect = lambda: dirty.update(locked=False)
        def checkpoint():
            self.assertFalse(dirty['locked'], 'receipt FK lock must be released before checkpoint')
        with ExitStack() as stack:
            stack.enter_context(patch.object(index, 'page_units', return_value=[p]))
            stack.enter_context(patch('app.services.patient_record_qa_evidence.mark_returned', side_effect=lambda *a: dirty.update(locked=True)))
            stack.enter_context(patch('app.services.patient_record_medication_tool.material_list', return_value={}))
            stack.enter_context(patch('app.services.patient_record_medication_tool.SourceQAMedications', return_value=fake_medication_projection(medication)))
            stack.enter_context(patch.dict('app.services.patient_record_slim_tools.EXECUTORS', {
                'patient_record_list_records': lambda *args: dict(items=[record],has_more=False),
                'patient_record_read_original': lambda *args: dict(items=[dict(text=text,source=source)],has_more=False)}))
            units, audit = facts.prepare(conn, dict(patient_record_context=ctx, question=question), {}, {},
                                        ReadingBudget(max_total_bytes=cap, max_actions=3), checkpoint)
        return units, audit

    def test_medications_and_duration_use_shared_display_and_sources(self):
        for his in (False, True):
            with self.subTest(his=his):
                units, audit = self.prepare('用了哪些药，各用了多久？', his=his)
                payload = facts.model_materials({'S1':units[0]})
                self.assertEqual(audit['facts'], 1)
                calculation = payload['platform_calculations'][0]
                self.assertEqual(calculation['display'], '42.0 小时（跨 2 个日期）')
                self.assertEqual(calculation['algorithm_version'], 'record_arithmetic/v1')
                self.assertEqual(calculation['citations'], ['S1'])
                self.assertIn('不证明实际执行', calculation['time_basis'])
                self.assertEqual(payload['facts'][0]['dimension'], 'record.medications')

    def test_slim_fragment_maps_to_canonical_physical_units_with_literal_checks(self):
        for separator in ('', '\n'):
            with self.subTest(separator=separator):
                text = separator.join(('合成药 开始：2026-10-01 12:00', '停止：2026-10-03 06:00'))
                units, audit = self.prepare('用了哪些药，各用了多久？',text=text,fragment=True,separator=separator)
                self.assertEqual(audit['facts'],1)
                self.assertEqual(separator.join(u['evidence_text'] for u in units),text)
                self.assertEqual([u['physical_spans'][0]['unit_id'] for u in units],['u','u2'])
                payload = facts.model_materials({f'S{i+1}':u for i,u in enumerate(units)})
                self.assertEqual(payload['platform_calculations'][0]['citations'],['S1','S2'])
                with patch.object(index,'bounded_unit',side_effect=lambda p,*args:{**p,'evidence_text':'unread'}):
                    with self.assertRaisesRegex(ValueError,'ORIGINAL_CHANGED'):
                        self.prepare('用了哪些药？',text=text,fragment=True,separator=separator)

    def test_same_mechanism_delivers_other_dimensions(self):
        for question, dimension in [('主要诊断是什么？','diagnoses'), ('过敏信息是什么？','basics'),
            ('手术是什么？','procedures'), ('有哪些检验异常？','key_labs'), ('CT检查结果？','exams'),
            ('生命体征如何？','vitals'), ('费用有哪些？','billing')]:
            with self.subTest(dimension=dimension):
                units,audit = self.prepare(question, category=dimension)
                payload = facts.model_materials({'S1':units[0]})
                self.assertEqual(audit['requested_dimensions'], [dimension])
                self.assertEqual(payload['facts'][0]['dimension'], 'record.'+dimension)
                self.assertEqual(payload['facts'][0]['citations'], ['S1'])

    def test_no_generation_and_budget_do_not_mint_evidence(self):
        units,audit = self.prepare('用了哪些药？', generation=None)
        self.assertEqual(units, [])
        self.assertIn('退回原文', audit['gaps'][0])
        units,audit = self.prepare('用了哪些药？', cap=1)
        self.assertEqual(units, [])
        self.assertEqual(audit['computed'], 0)
        self.assertTrue(any(g.get('code')=='fact_read_budget' for g in audit['gaps'] if isinstance(g,dict)))

    def test_unmapped_or_changed_original_is_rejected(self):
        with patch.object(index, 'bounded_unit', side_effect=lambda p,*args: {**p,'evidence_text':'unread'}):
            with self.assertRaisesRegex(ValueError,'ORIGINAL_CHANGED'):
                self.prepare('用了哪些药？')

    def test_missing_stop_remains_gap_not_arithmetic(self):
        units,audit = self.prepare('用了哪些药，用了多久？', text='合成药 开始：2026-10-01 12:00')
        calc = facts.model_materials({'S1':units[0]})['platform_calculations'][0]
        self.assertEqual(calc['status'], 'missing')
        self.assertNotIn('display',calc)
        self.assertIn('缺停止时间',calc['missing'][0])

    def test_unseen_source_never_activates_calculation_or_citation(self):
        units,_ = self.prepare('用了哪些药，用了多久？')
        packet = units[0]['_record_fact_packet']
        packet['calculations'][0]['source_chunks'].append('never_delivered')
        self.assertFalse(facts.model_materials({'S1':units[0]})['platform_calculations'])
        with self.assertRaisesRegex(ValueError,'unknown_citation'):
            parse_answer(json.dumps(dict(kind='answer',body='42小时[S2]',completeness='answered')),
                         {'S1':units[0]},transport_complete=True)

    def test_generator_receives_actual_materials(self):
        units,_=self.prepare('用了哪些药，用了多久？')
        frozen=dict(version='source-qa/v2',patient_record_context={},question='q',history=[])
        # Nonempty patient context enables the patient-only projection.
        frozen['patient_record_context']={'version_id':'v'}
        messages,_=qa.generation_messages(frozen,{'S1':units[0]},[],None,False)
        self.assertEqual(json.loads(messages[1]['content'])['record_materials']['platform_calculations'][0]['display'],
                         '42.0 小时（跨 2 个日期）')


class FrozenRanges(unittest.TestCase):
    def test_pdf_and_snapshot_subrange_cannot_expand_at_publication(self):
        for his in (False,True):
            p=parent('unread before\nvisible\nunread after',his)
            p.update(source_scope='patient_record',doc_id='d',run_id='p',projection_id='projection')
            narrow=index.bounded_unit(p,14,21)
            with patch.object(index,'projection',return_value='projection'), patch.object(index,'page_units',return_value=[p]):
                actual=index.hydrate(None,dict(document_id='d',parse_run_id='p'),{}, {},[narrow])[0]
                self.assertEqual(actual['evidence_text'],'visible')
                corrupt=copy.deepcopy(narrow);corrupt['parent_range']=[0,21]
                with self.assertRaisesRegex(ValueError,'CONTENT_MISMATCH'):
                    index.hydrate(None,dict(document_id='d',parse_run_id='p'),{}, {},[corrupt])

    def test_no_generation_uses_original_retrieval_with_explicit_gap(self):
        frozen=dict(patient_record_context={'generation_id':None,'user_id':'u','session_id':'s','document_id':'d'}, question='用了哪些药？',scope={},
                    context={'documents':[]},retrieval_policy='policy')
        conn=MagicMock();conn.__enter__.return_value=conn
        with patch.object(reading,'get_conn',return_value=conn), patch.object(reading,'live',return_value=({'source_kind':'pdf'},{},{})), \
             patch.object(index,'authorize_retrieval_transmission'), \
             patch('app.services.agent_controlled_excerpt_tool_service._controlled_retrieval_kwargs',return_value=({},None)), \
             patch('app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates',return_value=([],{'retrieval_status':'complete'})), \
             patch('app.services.source_qa_retrieval_policy.admit_objects',return_value=[]), \
             patch.object(reading,'read',return_value=([unit()],{'complete':True})):
            units,trace=reading.retrieve(frozen,'q',ReadingBudget(max_total_bytes=24000,max_actions=3),10**12,lambda:None)
        self.assertEqual(len(units),1)
        self.assertIn('无已发布事实代次',trace['reads'][0]['fact_gaps'][0])

    def test_missing_one_dimension_keeps_facts_and_falls_back_to_originals(self):
        frozen=dict(patient_record_context={'generation_id':'g','user_id':'u','session_id':'s','document_id':'d'},
                    question='主要诊断和手术是什么？',scope={},context={'documents':[]},retrieval_policy='policy')
        conn=MagicMock();conn.__enter__.return_value=conn
        fact_unit={**unit(), 'chunk_id':'fact_chunk'}
        audit=dict(requested_dimensions=['diagnoses','procedures'],delivered_dimensions={'diagnoses':1,'procedures':0},
                   gaps=[{'code':'dimension_facts_missing','dimension':'record.procedures'}])
        with patch.object(reading,'get_conn',return_value=conn), patch.object(reading,'live',return_value=({'source_kind':'pdf'},{},{})), \
             patch.object(index,'authorize_retrieval_transmission'), patch.object(facts,'prepare',return_value=([fact_unit],audit)), \
             patch('app.services.agent_controlled_excerpt_tool_service._controlled_retrieval_kwargs',return_value=({},None)), \
             patch('app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates',return_value=([],{'retrieval_status':'complete'})), \
             patch('app.services.source_qa_retrieval_policy.admit_objects',return_value=[]), \
             patch.object(reading,'read',return_value=([unit()],{'complete':True})) as original:
            units,trace=reading.retrieve(frozen,'q',ReadingBudget(max_total_bytes=24000,max_actions=3),10**12,lambda:None)
        self.assertEqual(len(units),2)
        self.assertEqual(original.call_args.kwargs['previously_read'],[fact_unit])
        self.assertEqual(trace['reads'][0]['kind'],'patient_record_facts')
        self.assertEqual(trace['record_facts_audit']['delivered_dimensions']['procedures'],0)


class ReviewerMaterials(unittest.IsolatedAsyncioTestCase):
    async def test_independent_review_sees_same_platform_calculation(self):
        import time
        from tests.unit.test_patient_record_sourceqa_enhanced_fix3 import runtime
        fixture = FactDelivery()
        units,_ = fixture.prepare('用了哪些药，各用了多久？')
        sources={'S1':units[0]}
        enhanced=runtime()
        async def capture(role,task,messages,deadline):
            payload=json.loads(messages[1]['content'])
            calc=payload['record_materials']['platform_calculations'][0]
            self.assertEqual(calc['display'],'42.0 小时（跨 2 个日期）')
            self.assertEqual(calc['citations'],['S1'])
            self.assertIn('原文',payload['record_materials']['notice'])
            return dict(support_assessment='complete',answer_support='direct',task_completeness='complete',
                applicability_boundary='within_source_scope',segment_reviews=[dict(segment_id='segment-1',
                verdict='supported',evidence_refs=['S1'])])
        with patch.object(enhanced,'call',side_effect=capture):
            self.assertTrue(await enhanced.assess(dict(body='医嘱跨度42.0 小时（跨 2 个日期）[S1]',source_ids=['S1']),
                sources,time.monotonic()+10,'semantic_review'))


class PrefilterBudgets(unittest.TestCase):
    def pipeline(self, budget, original):
        from app.services import patient_record_medication_tool as med
        from app.services.material_blocks.assembly import Preparation, DeliverySet
        from tests.unit.test_patient_record_medication_tool import sourceqa_fixture
        projection = med.SourceQAMedications(sourceqa_fixture(600))
        calls = []
        def dispatch(name, params):
            calls.append(name)
            if name == 'patient_record_read_original':
                return original()
            return projection.page(med.MedicationInput(**params), navigation_only=not params.get('detail'))
        p = Preparation(dispatch, budget, DeliverySet({}))
        rows = [r for r, _ in p.rows('patient_record_medication_list', {})]
        self.assertEqual(len(rows), 600)
        projection.select({rows[300]['entry_id']})
        p.medication_rows = list(p.rows('patient_record_medication_list', {'detail': True}))
        self.assertEqual(len(p.medication_rows), 1)
        return p, calls

    def original(self, text='原文'):
        return dict(items=[dict(text=text, source=dict(citation_eligible=True, source_ref='r', start=0, end=len(text)))],
                    has_more=True, continuation='next')

    def test_response_cap_at_128_includes_navigation_details_and_continuations(self):
        from app.services.material_blocks.run_budget import RunBudget, BudgetExceeded
        budget = RunBudget(clock=lambda: 0)
        p, calls = self.pipeline(budget, self.original)
        nav_and_detail = budget.responses
        self.assertGreater(nav_and_detail, 2)
        with self.assertRaisesRegex(BudgetExceeded, 'prefetch_response_cap'):
            p.original({'unit_id': 'u'}, max_packages=200)
        self.assertEqual(budget.responses, 128)
        self.assertEqual(len(calls), 128)
        self.assertEqual(calls.count('patient_record_read_original'), 128 - nav_and_detail)

    def test_45_second_boundary_never_starts_another_original(self):
        from app.services.material_blocks.run_budget import RunBudget, BudgetExceeded
        now = [0]
        budget = RunBudget(clock=lambda: now[0])
        def original():
            now[0] = 45
            return self.original()
        p, calls = self.pipeline(budget, original)
        before = budget.responses
        with self.assertRaisesRegex(BudgetExceeded, 'prefetch_time_cap'):
            p.original({'unit_id': 'u'}, max_packages=200)
        self.assertEqual(budget.responses, before + 1)
        self.assertEqual(calls.count('patient_record_read_original'), 1)

    def test_exact_million_chars_accepted_next_response_stops(self):
        from app.services.material_blocks.run_budget import RunBudget, BudgetExceeded
        from app.services.patient_record_output_budget import size
        budget = RunBudget(clock=lambda: 0)
        payloads = []
        p, calls = self.pipeline(budget, lambda: payloads.pop(0))
        # Fixed-width source end keeps the envelope length stable while padding.
        payload = self.original('')
        payload['items'][0]['source']['end'] = 1000000
        payload['items'][0]['text'] = '字' * (1000000 - budget.prepared_chars - size(payload))
        self.assertEqual(budget.prepared_chars + size(payload), 1000000)
        payloads.extend([payload, self.original()])
        before = budget.responses
        with self.assertRaisesRegex(BudgetExceeded, 'prefetch_storage_cap'):
            p.original({'unit_id': 'u'}, max_packages=200)
        self.assertEqual(budget.responses, before + 2)
        self.assertGreater(budget.prepared_chars, 1000000)
        self.assertEqual(len(calls), budget.responses)

    def test_preparations_do_not_share_projection_across_version_or_generation(self):
        from app.services import patient_record_medication_tool as med
        from tests.unit.test_patient_record_medication_tool import sourceqa_fixture
        raw = sourceqa_fixture(600)
        context = dict(user_id='u', qa_run_id='q', version_id='v', parse_run_id='p', encounter_id='e', generation_id='g')
        check = MagicMock()
        with patch.object(med, 'load_list', return_value=raw) as load, \
             patch.object(med, 'entry_groups', wraps=med.entry_groups) as grouped, \
             patch('app.services.patient_record_qa_evidence.mark_returned'):
            for version, generation in [('v', 'g'), ('v2', 'g'), ('v2', 'g2')]:
                frozen = dict(question='用了哪些抗菌药？', patient_record_context={**context, 'version_id':version, 'generation_id':generation})
                units, audit = facts.prepare(MagicMock(), frozen, {}, {}, ReadingBudget(), check)
                self.assertEqual(units, [])
                self.assertEqual(len(audit['medication_index']), 600)
                self.assertEqual(audit['medication_coverage']['enumerated_count'], 600)
                self.assertFalse(audit['medication_coverage']['index_complete'])  # partial fixture
            self.assertEqual(load.call_count, 3)
            self.assertEqual(grouped.call_count, 3)
            self.assertGreater(check.call_count, 30)
