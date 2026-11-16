"""S1/S4 live counts/range topology only; synthetic body, offline transports."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi import HTTPException
from app.services import patient_record_result_contract as gate
from app.services.common_result_exit_service import submit_result
from app.services.material_blocks.assembly import DeliverySet
from app.services.material_blocks.record_index import catalogue, INDEX_CHARS
from app.services.material_blocks.skill_input import RecordSkillInput, CONTRACT
from app.services.tool_runtime.registry import RuntimeToolSet, ToolDispatchResult
from app.services.tool_loop_budget import ToolLoopBudget
from types import SimpleNamespace
from tests.unit.test_patient_record_material_blocks import INPUT
from app.services.patient_record_output_budget import size
from app.services.patient_record_qa_evidence import digest
from tests.unit import test_record_skill_input as helpers
from tests.unit.test_patient_record_material_blocks import plan, declaration
from tests.unit.test_patient_record_result_contract import fixture

SHAPE = json.loads((Path(__file__).parents[1] / 'fixtures/s3_record_trial/index_partial_shape.json').read_text())


class S3RecordIndexPartialTests(unittest.TestCase):
    setUp = helpers.RecordSkillInputTests.setUp
    add_rows = helpers.RecordSkillInputTests.add_rows
    dispatch = helpers.RecordSkillInputTests.dispatch
    make = helpers.RecordSkillInputTests.make
    empty_report = helpers.RecordSkillInputTests.empty_report
    sent_tool = helpers.RecordSkillInputTests.sent_tool

    def test_s4_omitted_ranges_resolve_only_actual_windows(self):
        reader = self.make()
        raw = self.empty_report()
        for i, shape in enumerate(SHAPE['s4_refs']):
            text = ('合成原文0123456789' * 300)[:shape['receipt_end']]
            self.sources[f'r{i}'] = dict(self.source, source_ref=f'r{i}', excerpt=text,
                end=len(text), content_hash=digest(text))
            reader.delivery.ranges[f'r{i}'] = [tuple(r) for r in shape['delivered']]
        raw['facts'] = [dict(fact_id=f'f{i}', dimension='medication',
            record_refs=[dict(source_ref=f'r{n}') for n in indices])
            for i, indices in enumerate(SHAPE['s4_fact_ref_indices'])]
        result = reader.finish(raw)
        self.assertEqual(result['status'], 'success', result['audit'])
        self.assertFalse(result['audit']['rejections'])
        self.assertEqual(len(result['output_object']['facts']), 3)
        for fact in result['output_object']['facts']:
            for ref in fact['record_refs']:
                self.assertTrue(reader.delivery.allows(ref['source_ref'], ref['start'], ref['end']))
                src = self.sources[ref['source_ref']]
                self.assertEqual(ref['excerpt'], src['excerpt'][ref['start']:ref['end']])
        self.assertFalse(reader.delivery.allows('r1', 467, 577))  # unread gap

    def checked_fixture(self):
        reader = self.make()
        _, _, registry, raw = fixture()
        reader.registry = registry
        reader.delivery.ranges['record'] = [(0, self.source['end'])]
        reader.delivery.kb_content[raw['issues'][0]['basis_refs'][0]['source_ref']] = '应核对用药'
        raw.update(notes=[], ledger=[])
        return reader, raw

    def test_bad_fact_and_dependent_issue_are_local_with_good_issue_kept(self):
        for claim in (dict(source_ref='invented'), dict(source_ref='unread'),
                dict(source_ref='record', subrange=dict(start=0, end=999)), None):
            with self.subTest(claim=claim):
                reader, raw = self.checked_fixture()
                self.sources['unread'] = dict(self.source, source_ref='unread')
                raw['facts'].append(dict(fact_id='bad', dimension='medication',
                    record_refs=[] if claim is None else [claim]))
                issue = copy.deepcopy(raw['issues'][0]); issue.update(fact_ids=['bad'], problem='{fact:bad}')
                raw['issues'].append(issue)
                result = reader.finish(raw)
                self.assertEqual(result['status'], 'success', result['audit'])
                report = result['output_object']
                self.assertEqual([f['fact_id'] for f in report['facts']], ['f1'])
                self.assertEqual([i['issue_id'] for i in report['issues']], ['I1'])
                self.assertTrue(result['audit']['rejections'])
                self.assertTrue(all('需人工' in g['detail'] for g in report['gaps'] if 'detail' in g))
                self.assertEqual(submit_result(result, run_id='run')['verification_status'], 'needs_manual')

    def test_bad_basis_and_malformed_items_keep_independent_verified_content(self):
        reader, raw = self.checked_fixture()
        issue = copy.deepcopy(raw['issues'][0]); issue['basis_refs'] = [dict(source_ref='fake-kb')]
        raw['issues'] += [issue, {'bad': 'shape'}]
        raw['facts'].append({'bad': 'shape'})
        result = reader.finish(raw)
        self.assertEqual(result['status'], 'success', result['audit'])
        self.assertEqual(len(result['output_object']['facts']), 1)
        # The copy's text still cites the delivered basis, so it keeps that
        # claim; only the fake declaration is stripped and flagged as manual.
        kept, copied = result['output_object']['issues']
        self.assertEqual(copied['basis_refs'], kept['basis_refs'])
        self.assertEqual([r['claim']['source_ref'] for r in copied['basis_rejections']], ['fake-kb'])
        self.assertEqual(copied['record_evidence_status'], 'partial')
        self.assertTrue(result['audit']['degraded_items_to_manual'])

    def test_sourceless_fact_keeps_issue_with_verified_support_as_manual(self):
        for omit_refs in (False, True):
            with self.subTest(omit_refs=omit_refs):
                reader, raw = self.checked_fixture()
                fact = dict(fact_id='f10', dimension='course')
                if not omit_refs:
                    fact['record_refs'] = []
                raw['facts'].append(fact)
                raw['issues'][0]['fact_ids'].append('f10')
                for field in gate.ISSUE_FIELDS:
                    raw['issues'][0][field] += ' 未见继续用药原因 {fact:f10}'
                original = copy.deepcopy(raw)
                result = reader.finish(raw)
                report = result['output_object']
                self.assertEqual(result['status'], 'success', result['audit'])
                self.assertEqual([f['fact_id'] for f in report['facts']], ['f1'])
                self.assertEqual(len(report['issues']), 1)
                issue = report['issues'][0]
                self.assertEqual(issue['fact_ids'], ['f1'])
                self.assertEqual(issue['record_evidence_status'], 'partial')
                self.assertEqual(issue['evidence_floor_verdict'], '需人工')
                self.assertEqual(issue['basis_status'], 'source_verified')
                self.assertEqual(issue['prose_check'], 'matched')
                for field in gate.ISSUE_FIELDS:
                    self.assertNotIn('{fact:f10}', issue[field])
                    self.assertIn('未见继续用药原因', issue[field])
                    self.assertIn('【未核实，需人工】', issue[field])
                self.assertIn('issue_kept_without_sourceless_fact', result['audit']['warnings'])
                self.assertNotIn('issue_fact_not_verified', str(result['audit']['rejections']))
                self.assertFalse(any('removed_issue' in g for g in report['gaps']))
                self.assertEqual(submit_result(result, run_id='run')['verification_status'], 'needs_manual')
                self.assertIn('【需人工】', result['output'])
                self.assertEqual(raw, original)

    def test_sourceless_fact_does_not_exempt_remaining_prose_from_mention_check(self):
        reader, raw = self.checked_fixture()
        raw['facts'].append(dict(fact_id='f10', dimension='course', record_refs=[]))
        raw['issues'][0]['fact_ids'].append('f10')
        raw['issues'][0]['reasoning'] = '未见99999mg的原因 {fact:f10}'
        issue = reader.finish(raw)['output_object']['issues'][0]
        self.assertEqual(issue['fact_ids'], ['f1'])
        self.assertEqual(issue['prose_check'], 'unreferenced_mentions')
        mention = next(m for m in issue['unreferenced_mentions'] if '99999' in m['text'])
        self.assertEqual(issue[mention['field']][mention['start']:mention['end']], mention['text'])

    def test_four_verified_facts_survive_sourceless_f10(self):
        reader, raw = self.checked_fixture()
        for fid in ('f5', 'f7', 'f9'):
            raw['facts'].append(dict(copy.deepcopy(raw['facts'][0]), fact_id=fid))
        raw['facts'].append(dict(fact_id='f10', dimension='course', record_refs=[]))
        raw['issues'][0]['fact_ids'] = ['f1', 'f5', 'f7', 'f9', 'f10']
        raw['issues'][0]['reasoning'] += ' 未见记载 {fact:f10}'
        issue = reader.finish(raw)['output_object']['issues'][0]
        self.assertEqual(issue['fact_ids'], ['f1', 'f5', 'f7', 'f9'])
        self.assertEqual(issue['record_evidence_status'], 'partial')
        self.assertEqual(issue['evidence_floor_verdict'], '需人工')

    def test_delivered_fact_with_empty_model_refs_uses_existing_source_gate(self):
        reader, raw = self.checked_fixture()
        reader.delivery.facts_first = True
        reader.delivery.facts['f1'] = copy.deepcopy(raw['facts'][0])
        raw['facts'][0]['record_refs'] = []
        result = reader.finish(raw)
        self.assertEqual(result['output_object']['issues'][0]['record_evidence_status'], 'verified')
        self.assertNotIn('issue_kept_without_sourceless_fact', result['audit']['warnings'])

    def test_wrong_or_undeclared_fact_still_removes_mixed_issue(self):
        for claim in (dict(source_ref='invented'), dict(source_ref='unread'),
                dict(source_ref='record', excerpt='字面不符'),
                dict(source_ref='record', subrange=dict(start=0, end=999)), 'undeclared'):
            with self.subTest(claim=claim):
                reader, raw = self.checked_fixture()
                self.sources['unread'] = dict(self.source, source_ref='unread')
                if claim != 'undeclared':
                    raw['facts'].append(dict(fact_id='bad', dimension='course', record_refs=[claim]))
                raw['facts'].append(dict(fact_id='f10', dimension='course', record_refs=[]))
                raw['issues'][0]['fact_ids'] += ['bad', 'f10']
                original = copy.deepcopy(raw['issues'][0])
                result = reader.finish(raw)
                self.assertEqual(result['output_object']['issues'], [])
                removed = next(g['removed_issue'] for g in result['output_object']['gaps'] if 'removed_issue' in g)
                self.assertEqual(removed, original)
                self.assertIn('issue_fact_not_verified', str(result['audit']['rejections']))
                self.assertNotIn('issue_kept_without_sourceless_fact', result['audit']['warnings'])

    def test_all_sourceless_facts_still_remove_issue(self):
        reader, raw = self.checked_fixture()
        raw['facts'] = [dict(fact_id='f10', dimension='course', record_refs=[])]
        raw['issues'][0].update(fact_ids=['f10'], problem='未见记载 {fact:f10}', trigger='{fact:f10}')
        result = reader.finish(raw)
        self.assertEqual(result['output_object']['issues'], [])
        self.assertTrue(any('removed_issue' in g for g in result['output_object']['gaps']))
        self.assertIn('issue_fact_not_verified', str(result['audit']['rejections']))

    def test_stripped_fact_does_not_repair_other_invalid_placeholders(self):
        for text in ('{fact:unknown}', '{fact:f10', '{fact: f10}', '{basis:unknown}'):
            with self.subTest(text=text):
                reader, raw = self.checked_fixture()
                raw['facts'].append(dict(fact_id='f10', dimension='course', record_refs=[]))
                raw['issues'][0]['fact_ids'].append('f10')
                raw['issues'][0]['reasoning'] += ' {fact:f10} ' + text
                result = reader.finish(raw)
                self.assertEqual(result['output_object']['issues'], [])
                self.assertIn('issue_invalid_placeholder_or_text', str(result['audit']['rejections']))

    def test_delivered_fact_with_unread_sources_is_not_a_sourceless_fact(self):
        reader, raw = self.checked_fixture()
        reader.delivery.facts['delivered'] = dict(fact_id='delivered', dimension='course',
            record_refs=[dict(source_ref='unread')])
        raw['facts'].append(dict(fact_id='delivered', dimension='course', record_refs=[]))
        raw['issues'][0]['fact_ids'].append('delivered')
        result = reader.finish(raw)
        self.assertEqual(result['output_object']['issues'], [])
        self.assertIn('issue_fact_not_verified', str(result['audit']['rejections']))
        self.assertNotIn('issue_kept_without_sourceless_fact', result['audit']['warnings'])

    def test_removed_issue_does_not_renumber_surviving_issue_or_allow_ledger_completion(self):
        reader, raw = self.checked_fixture()
        bad = copy.deepcopy(raw['issues'][0]); bad['fact_ids'] = ['unknown']
        raw['issues'].insert(0, bad)
        raw['ledger'] = [dict(entry_id='drug', verdict='issue:I1', reason='相关问题', fact_ids=['f1'], basis_refs=[])]
        reader.delivery.expected['drug'] = dict(entry_id='drug', name='合成药')
        reader.delivery.ledger_mode = 'medication_entries'
        reader.delivery.medications = [dict(ok=True, **{k:self.context[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')},
            items=[dict(entry_id='drug',name='合成药',classification='drug',source_role='order')])]
        result = reader.finish(raw)
        self.assertEqual(result['status'], 'success', result['audit'])
        self.assertEqual(result['output_object']['issues'][0]['issue_id'], 'I2')
        self.assertEqual(result['output_object']['ledger'][0]['verdict'], 'not_checked')

    def test_identity_permission_cancel_and_hash_failures_are_fatal(self):
        for error in ('PATIENT_RECORD_SCOPE_INVALID', 'PATIENT_RECORD_RUN_CANCELLED', 'PATIENT_RECORD_ACCESS_DENIED'):
            reader, raw = self.checked_fixture()
            with patch.object(gate.contexts, 'receipt_context', side_effect=HTTPException(409,error)):
                self.assertEqual(reader.finish(raw)['status'], 'failed')
        for field, value in (('version_id','other'),('parse_run_id','other'),('encounter_id','other'),('upload_document_id','other')):
            reader, raw = self.checked_fixture()
            with patch.dict(self.source, {field:value}):
                self.assertEqual(reader.finish(raw)['status'], 'failed')
        reader, raw = self.checked_fixture()
        raw['encounter_ref']['version_id'] = 'foreign'
        self.assertEqual(reader.finish(raw)['status'], 'failed')
        reader, raw = self.checked_fixture()
        self.source['content_hash'] = 'corrupt'
        self.assertEqual(reader.finish(raw)['status'], 'failed')

    def test_original_excerpt_is_not_leaked_beside_narrowed_window(self):
        self.add_rows('diagnosis', 1)
        src = self.sources['record-diagnosis-0']
        text = '未交付的前文。'*100 + '手术记录0' + '后文。'*200
        src.update(excerpt=text,end=len(text),unit_length=len(text),content_hash=digest(text))
        self.rows['diagnosis'][0]['sources'][0].update(start=800,end=900)
        reader = self.make()
        original = reader.materials[0]['originals'][0]
        self.assertLess(len(original['text']), len(text))
        self.assertNotIn('excerpt', original['source'])
        self.assertFalse(reader.delivery.ranges)
        reader.input_sent([reader.message()])
        self.assertFalse(reader.delivery.allows(src['source_ref'], 0, len(text)))

    def test_continuation_ranges_and_compressed_history_keep_exact_delivery(self):
        reader = self.make()
        text = '合成补读原文。' * 300
        self.source.update(excerpt=text,end=len(text),content_hash=digest(text))
        messages = []
        for start,end in ((100,700),(700,1300)):
            payload=dict(ok=True,items=[dict(text=text[start:end],
                source=dict(self.source,start=start,end=end,excerpt=text[start:end]))],
                has_more=True,continuation='synthetic-next-window')
            reader.returned('patient_record_read_original',payload)
            message=dict(role='tool',content=json.dumps(payload,ensure_ascii=False))
            messages.append(message)
            self.assertFalse(reader.delivery.allows('record',start,end))
            reader.input_sent(messages)
            self.assertTrue(reader.delivery.allows('record',start,end))
        reader.compact_history(messages,[],{},force=True)
        reader.input_sent(messages)
        raw=self.empty_report()
        raw['facts']=[dict(fact_id='f',dimension='other',record_refs=[dict(source_ref='record')])]
        result=reader.finish(raw)
        self.assertEqual(result['status'],'success',result['audit'])
        refs=result['output_object']['facts'][0]['record_refs']
        self.assertEqual([(r['start'],r['end']) for r in refs],[(100,1300)])
        self.assertEqual(refs[0]['excerpt'],text[100:1300])
        self.assertFalse(reader.delivery.allows('record',0,len(text)))

    def test_unknown_receipt_is_local_but_existing_foreign_receipt_is_fatal(self):
        reader,raw=self.checked_fixture()
        reader.conn=object()
        self.stack.enter_context(patch('app.services.material_blocks.supplements.frozen_inputs',return_value=[]))
        # Exercise the real failure distinction without mutating a business DB.
        with patch('app.services.material_blocks.skill_input.material_connection_scope'), \
             patch.object(gate.contexts,'receipt_context',side_effect=HTTPException(404,'PATIENT_RECORD_SOURCE_INVALID')), \
             patch('app.core.database.fetch_one',return_value=None):
            self.assertEqual(reader.finish(raw)['status'],'success')
        with patch('app.services.material_blocks.skill_input.material_connection_scope'), \
             patch.object(gate.contexts,'receipt_context',side_effect=HTTPException(404,'PATIENT_RECORD_SOURCE_INVALID')), \
             patch('app.core.database.fetch_one',return_value={'source_ref':'record'}):
            self.assertEqual(reader.finish(raw)['status'],'failed')

    def test_real_s1_s4_catalogue_has_every_diagnosis_and_procedure_and_full_medications(self):
        for key in ('s1','s4'):
            with self.subTest(key=key):
                self.rows = {k:[] for k in self.rows}
                shape = SHAPE[key]
                self.add_rows('diagnosis',shape['diagnoses']); self.add_rows('procedure',shape['procedures'])
                self.medications = [dict(entry_id=f'm{n}',name=f'合成药{n}',classification='drug',source_role='order',
                    sources=[dict(page_no=1,unit_id='unit')]) for n in range(shape['medications'])]
                def dispatch(name, args):
                    if name == 'patient_record_overview':
                        return ToolDispatchResult(dict(ok=True, **{k:self.context[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')},
                            items=[dict(type='手术记录',start_page=1,end_page=shape['original_pages'])],has_more=False))
                    return self.dispatch(name,args)
                names = ('patient_record_overview','patient_record_medication_list','patient_record_list_records','patient_record_read_original','search_skill_kb')
                tools = RuntimeToolSet(schemas=[dict(type='function',function=dict(name=n,parameters=dict(type='object',properties={}))) for n in names],
                    executors={n:(lambda args,n=n:dispatch(n,args)) for n in names})
                material_plan = plan([declaration('record.medications'), declaration('record.diagnoses'),
                    declaration('record.procedures'), declaration('record.original_pages', {'document_types':['手术记录']})])
                # Real samples run under the frozen production capacity, where
                # their first request stays on the fast path (full catalogue).
                from app.services.runtime_limits import apply_budget, derive_budget
                loop_budget = ToolLoopBudget(SimpleNamespace())
                apply_budget(loop_budget, derive_budget(dict(S=100000,O=16384,capacity_source='fixture'),route='record',checks=[]))
                reader = RecordSkillInput(conn=None,run_id='run',context=self.context,
                    version=dict(input_schema=INPUT,skill_config_json={'record_reading_contract':CONTRACT,'material_plan':material_plan}),
                    tool_set=tools,registry=self.registry,loop_budget=loop_budget,prompt='system',user_input='check')
                self.assertEqual(reader.input_mode, 'fast')
                index = reader.record_index
                self.assertLessEqual(size(index), INDEX_CHARS)
                payload = json.loads(reader.message()['content'])
                pages = [payload['record_index']] + payload.get('record_index_continuations', [])
                all_rows = [row for page in pages for row in page['items']]
                self.assertTrue(all(size(page) <= INDEX_CHARS for page in pages))
                self.assertEqual(len(all_rows), index['total_count'])
                self.assertEqual(len({row['read_ref'] for row in all_rows}), index['total_count'])
                page_rows = [row for row in all_rows if row['block'] == 'record.original_pages']
                self.assertEqual(len(page_rows), shape['original_pages'])
                self.assertEqual({p for row in page_rows for p in row['pages']}, set(range(1, shape['original_pages'] + 1)))
                self.assertFalse(pages[-1]['has_more'])
                rows = index['items']
                for block,count in [('record.diagnoses',shape['diagnoses']),('record.procedures',shape['procedures'])]:
                    selected = [r for r in rows if r['block']==block]
                    self.assertEqual(len(selected),count)
                    self.assertTrue(all(r['name'] and r['date'] and r['pages'] and r['read_ref'] for r in selected))
                self.assertEqual(len(next(m for m in reader.materials if m['block_id']=='record.medications')['items']),shape['medications'])
                self.assertFalse(reader.delivery.ranges)
                self.assertEqual(len(reader.preparation.navigation_pages),shape['original_pages'])
                composition = next(s for s in reader.steps if s['step']=='record_initial_input_composition')
                self.assertEqual(composition['model_message_chars'],len(reader.message()['content']))
                ref = next(r for r in rows if r['block']=='record.procedures')['read_ref']
                payload = reader.dispatch('patient_record_read_original',dict(read_ref=ref)).payload
                self.assertTrue(payload['items'])
                self.assertFalse(reader.delivery.ranges)
                reader.returned('patient_record_read_original',payload)
                reader.input_sent([dict(role='tool',content=json.dumps(payload,ensure_ascii=False))])
                self.assertTrue(reader.delivery.ranges)

    def test_all_navigation_pages_are_budgeted_before_material_selection(self):
        from app.services.material_blocks import skill_input
        self.add_rows('diagnosis', 209)
        with patch.object(skill_input, 'select_materials', wraps=skill_input.select_materials) as select:
            reader = self.make(capacity=100000)
        budgeted = json.loads(select.call_args.kwargs['extra'][0]['content'])
        sent = json.loads(reader.message()['content'])
        self.assertEqual(budgeted, {k: sent[k] for k in reader.navigation()})
        self.assertGreater(len(budgeted['record_index_continuations']), 0)
        self.assertFalse(reader.delivery.ranges)

    def test_catalogue_cap_lossless_paging_and_navigation_never_evidence(self):
        objects = [dict(block_id='record.diagnoses',object_id=f'o{n}',name='合成诊断'*100,date='2026-10-01',
            locations=[dict(page_no=n+1,unit_id=f'u{n}')],record_refs=[]) for n in range(500)]
        cursor=0; rows=[]
        while True:
            page=catalogue(objects,cursor=cursor,page_size=200)
            self.assertLessEqual(size(page),INDEX_CHARS)
            self.assertFalse(page['citation_eligible'])
            rows += page['items']
            if not page['has_more']: break
            self.assertGreater(page['next_cursor'],cursor);cursor=page['next_cursor']
        self.assertEqual([r['read_ref'] for r in rows],[f'o{n}' for n in range(500)])
        delivery=DeliverySet(self.context);delivery.receive('navigation',dict(record_index=rows))
        self.assertFalse(delivery.ranges)
        reader=self.make()
        self.assertFalse(reader.dispatch('patient_record_read_original',dict(read_ref='invented')) .payload['ok'])

    def test_legacy_omitted_ranges_and_item_failure_stay_strict(self):
        _,_,registry,raw=fixture()
        delivery=DeliverySet(self.context);delivery.ranges['record']=[(0,3)]
        checked=gate.validate_report(None,'run',raw,registry,model_delivery=delivery)
        self.assertEqual(checked['status'],'failed')
        self.assertNotIn('degraded_items_to_manual',checked['audit'])
