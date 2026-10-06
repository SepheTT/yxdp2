"""250 synthetic orders through real assembly, budgets and receipt gate; fake model."""
from tests.support import test_env  # noqa: F401
from contextlib import nullcontext
import copy
from datetime import datetime, timedelta
import json
import unittest
from unittest.mock import patch, Mock
import httpx
from fastapi import HTTPException
from app.services import patient_record_result_contract as gate, patient_record_medication_tool as med
from app.services.material_blocks.assembly import MATERIAL_CACHE, MATERIAL_FETCH
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.patient_record_output_budget import paginate
from app.services.tool_runtime.registry import ToolDispatchResult
from tests.unit import test_patient_record_material_blocks as fixtures


class LargeRecordTests(unittest.TestCase):
    def setUp(self):
        self.runtime = fixtures.RuntimeTests()
        self.runtime.setUp()
        self.addCleanup(self.runtime.doCleanups)
        self.runtime.meta['skill_config_json']['material_plan']['medication_kb_lookup'] = True
        self.sources = {}
        self.rows = []
        for n in range(250):
            # Sixteen drugs; different order rows remain individually accountable.
            text = f'合成药物{n%16:02d} 第{n}条医嘱 1mg 每日一次。'
            source = {**self.runtime.source, 'source_ref': f'synthetic-{n}', 'excerpt': text,
                      'page_no': n+1, 'end': len(text), 'content_hash': gate.evidence.digest(text)}
            self.sources[source['source_ref']] = source
            self.rows.append(dict(entry_id=f'entry-{n}', name=f'合成药物{n%16:02d}', dose='1', unit='mg',
                source_role='order', classification='drug', route='口服', frequency='每日一次',
                sources=[dict(page_no=n+1, unit_id=f'unit-{n}')]))
        self.include_basis = False
        self.include_shared = False
        self.issue_shared = False
        self.tools = self.runtime.tools
        def dispatch(name, args):
            if name == 'patient_record_medication_list':
                return paginate(name, self.rows, dict(ok=True, status='complete', total=len(self.rows)), args.get('cursor', 0), 50)
            if name == 'patient_record_read_original':
                source = self.sources[f"synthetic-{args['page_no']-1}"]
                return dict(ok=True, items=[dict(text=source['excerpt'], source=source)])
            if name == 'search_skill_kb' and self.include_basis:
                basis = self.runtime.registry.mint(document_id='synthetic-kb', document_name='合成依据',
                    chunk_id=args['query'].split()[0], page_no=3, excerpt='应核对用药。',
                    runtime_owner='tool_runtime', usage='citation', origin_run_id='run', channel='search_skill_kb')
                return dict(ok=True, results=[dict(source_ref=basis.source_ref, content=basis.excerpt)])
            if name == 'patient_record_list_records':
                category = args['category']
                fields = dict(name='体重', value='60kg') if category=='basic_info' else dict(name='合成诊断')
                return dict(ok=True, items=[dict(fact_id='shared_'+category, fields=fields,
                    sources=[dict(page_no=9001, unit_id='shared')])])
            return dict(ok=True, results=[])
        for name in self.tools.executors:
            self.tools.executors[name] = lambda args, name=name: ToolDispatchResult(dispatch(name, args))
        self.addCleanup(patch.stopall)
        patch.object(gate.evidence, 'lookup', side_effect=lambda *a: self.sources.get(a[-1])).start()
        self.calls = []
        self.failed = set()
        self.foreign = False

    def model(self, messages, tools, **kwargs):
        materials = next(json.loads(m['content'])['prepared_materials'] for m in messages
                         if m['role']=='user' and m['content'].startswith('{') and 'prepared_materials' in json.loads(m['content']))
        entries = next(m['items'] for m in materials if m['block_id']=='record.medications')
        ids = [r['entry_id'] for r in entries]
        self.calls.append(ids)
        self.assertLessEqual(estimate_tokens(dict(messages=messages, tools=tools)), 48000)
        if set(ids) & self.failed:
            raise httpx.ReadError('synthetic batch transport failure')
        facts = [dict(fact_id=r['fact_id']) for r in entries if r.get('record_refs')]
        if self.include_shared:
            facts += [dict(fact_id=i['fact_id']) for m in materials if m['block_id']!='record.medications'
                      for i in m['items'] if i.get('record_refs')]
        fid = facts[-1]['fact_id'] if self.issue_shared else facts[0]['fact_id']
        issue = dict(problem='请核对 {fact:'+fid+'}', trigger='{fact:'+fid+'}', reasoning='请核对',
                     recommendation='请药师审核', fact_ids=[fid], basis_refs=[])
        if self.include_basis:
            guidelines = next(json.loads(m['content'])['looked_up_guidelines'] for m in messages
                if m['role']=='user' and m['content'].startswith('{') and 'looked_up_guidelines' in json.loads(m['content']))
            ref = next(h['source_ref'] for p in guidelines for h in p['payload']['results'])
            issue['basis_refs'] = [dict(source_ref=ref)]
            issue['reasoning'] = '{basis:'+ref+'}'
        if self.foreign and len(self.calls) > 1:
            issue['fact_ids'] = ['m_'+self.calls[0][0]]
            issue['problem'] = issue['trigger'] = '{fact:'+issue['fact_ids'][0]+'}'
        ledger = [dict(entry_id=r['entry_id'], verdict='no_concern', reason='本条已检查',
            dimensions={key:dict(verdict='checked', reason='合成检查已完成') for key in gate.MEDICATION_CHECKS}) for r in entries]
        ledger[0]['dimensions']['dose'] = dict(verdict='issue:I1', reason='见问题')
        if not self.runtime.meta['skill_config_json']['material_plan'].get('medication_kb_lookup'):
            bindings = {i['fact_id']:i for m in materials for i in m['items'] if i.get('record_refs')}
            facts = [{k:bindings[f['fact_id']][k] for k in ('fact_id','dimension','record_refs')} for f in facts]
        return dict(content=json.dumps(dict(encounter_ref={'encounter_id':'e','version_id':'v'},
            facts=facts, issues=[issue], ledger=ledger, gaps=[]), ensure_ascii=False))

    def run_agent(self, **kwargs):
        return self.runtime.run_agent(self.model, **kwargs)

    def test_250_orders_full_delivery_merged_numbering_and_exact_receipts(self):
        result, steps = self.run_agent()
        report = result['output_object']
        self.assertEqual(result['status'], 'success')
        self.assertGreater(len(self.calls), 5)  # The former five attempts cannot cap batch count.
        self.assertEqual(len(report['ledger']), 250)
        self.assertEqual({r['entry_id'] for r in report['ledger']}, {r['entry_id'] for r in self.rows})
        self.assertTrue(all(r['verdict'] != 'not_checked' for r in report['ledger']))
        self.assertEqual(report['material_coverage']['delivered_count'], 250)
        self.assertTrue(report['material_coverage']['expected_complete'])
        self.assertEqual([i['issue_id'] for i in report['issues']], [f'I{n+1}' for n in range(len(report['issues']))])
        factmap = {f['fact_id']:f for f in report['facts']}
        for issue in report['issues']:
            for fid in issue['fact_ids']:
                ref = factmap[fid]['record_refs'][0]
                self.assertEqual(ref['source_ref'], 'synthetic-'+fid.split('-')[-1])
        for n, ids in enumerate(self.calls):
            row = next(r for r in report['ledger'] if r['entry_id']==ids[0])
            self.assertEqual(row['dimensions']['dose']['verdict'], f'issue:I{n+1}')
        self.assertEqual(steps[-1]['attempts'], len(self.calls))
        deliveries = [s for s in steps if s['step']=='material_model_delivery']
        self.assertEqual(sum(len(s['medication_entry_ids']) for s in deliveries), 250)

    def test_one_failed_batch_preserves_other_batches_and_names_every_unchecked_order(self):
        self.failed = {'entry-0'}
        result, _ = self.run_agent()
        ledger = result['output_object']['ledger']
        failed_ids = set(self.calls[0])
        self.assertEqual(len(ledger), 250)
        for row in ledger:
            if row['entry_id'] in failed_ids:
                self.assertEqual(row['verdict'], 'not_checked')
                self.assertIn('model_transport_failed', row['reason'])
            else:
                self.assertNotEqual(row['verdict'], 'not_checked')
        self.assertEqual(result['output_object']['analysis_completion'], 'partial')

    def test_other_batch_fact_cannot_be_used_as_model_evidence(self):
        self.foreign = True
        result, _ = self.run_agent()
        self.assertEqual(len(result['output_object']['issues']), 1)
        self.assertTrue(any(a.get('removed_issue_count') for a in result['audit']['batch_audits'][1:]))

    def test_small_record_uses_single_existing_report(self):
        self.rows = self.rows[:1]
        result, steps = self.run_agent()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(result['output_object']['analysis_completion'], 'completed')
        self.assertNotIn('medication_batches', result['output_object'])
        self.assertFalse(any(s['step']=='material_batch_plan' for s in steps))

    def test_cancelled_run_keeps_all_250_rows_and_stops_transport(self):
        result, _ = self.run_agent(cancelled=lambda: bool(self.calls))
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(result['output_object']['ledger']), 250)
        self.assertTrue(all(r['reason'] for r in result['output_object']['ledger'] if r['verdict']=='not_checked'))

    def test_same_drug_larger_than_target_still_covers_every_order(self):
        for row in self.rows: row['name'] = '合成药物'
        result, _ = self.run_agent()
        self.assertEqual(len(result['output_object']['ledger']), 250)
        self.assertTrue(all(r['verdict'] != 'not_checked' for r in result['output_object']['ledger']))

    def test_shared_background_deduplicates_and_kb_receipts_survive_merge(self):
        self.include_basis = self.include_shared = True
        text = '体重 60kg；合成诊断。'
        self.sources['synthetic-9000'] = {**self.runtime.source, 'source_ref':'synthetic-9000',
            'excerpt':text, 'end':len(text), 'content_hash':gate.evidence.digest(text), 'page_no':9001}
        self.tools.executors['patient_record_list_records'] = lambda args: ToolDispatchResult(dict(ok=True,
            items=[dict(fact_id=args['category'], fields=dict(name='体重', value='60kg') if args['category']=='basic_info'
                       else dict(name='合成诊断'), sources=[dict(page_no=9001, unit_id='shared')])]))
        self.runtime.meta['skill_config_json']['material_plan']['blocks'] += [
            fixtures.declaration('record.basics', dict(names=['体重'])), fixtures.declaration('record.diagnoses')]
        result, steps = self.run_agent()
        shared = [f for f in result['output_object']['facts'] if f['dimension']!='medication']
        self.assertEqual(len(shared), 2)
        self.assertTrue(all(i['basis_status']=='source_verified' for i in result['output_object']['issues']))
        receipts = {ref for s in steps if s['step']=='material_model_delivery' for ref in s['basis_refs']}
        for issue in result['output_object']['issues']:
            self.assertEqual(len(issue['basis_refs']), 1)
            ref = issue['basis_refs'][0]
            self.assertIn(ref['source_ref'], receipts)
            self.assertEqual(ref['page_no'], 3)
            self.assertEqual(ref['excerpt'], '应核对用药。')
        self.assertEqual(result['output_object']['label_coverage_summary']['drug_total'], 250)

    def test_frozen_identity_failure_cannot_become_successful_missing_material(self):
        def context(*args, **kwargs):
            if len(self.calls) >= 2:
                raise HTTPException(409, 'PATIENT_RECORD_CONTEXT_STALE')
            return self.runtime.context, {}, {}
        with patch.object(gate.contexts, 'start_run_context', side_effect=context):
            result, _ = self.run_agent()
        self.assertEqual(result['status'], 'failed')
        self.assertTrue(any(r['reason']=='PATIENT_RECORD_CONTEXT_STALE' for r in result['audit']['rejections']))

    def test_fact_rename_cannot_collide_with_an_existing_batch_fact_id(self):
        from app.services.material_blocks.medication_batches import merge
        from app.services.material_blocks.assembly import DeliverySet
        from app.services.material_blocks.run_budget import RunBudget
        self.rows = self.rows[:1]
        original, _ = self.run_agent()
        first, reserved, conflict = [copy.deepcopy(original) for _ in range(3)]
        fid = original['output_object']['facts'][0]['fact_id']
        reserved_id = 'b3_'+fid
        reserved['output_object']['facts'][0]['fact_id'] = reserved_id
        for result, ident in ((reserved, reserved_id), (conflict, fid)):
            issue = result['output_object']['issues'][0]
            issue['fact_ids'] = [ident]
            for field in gate.ISSUE_FIELDS:
                issue[field] = issue[field].replace('{fact:'+fid+'}', '{fact:'+ident+'}')
        reserved['output_object']['facts'][0]['record_refs'][0]['source_ref'] = 'reserved-receipt'
        conflict['output_object']['facts'][0]['record_refs'][0]['source_ref'] = 'conflict-receipt'
        merged = merge([first, reserved, conflict], DeliverySet(self.runtime.context), [], RunBudget())['output_object']
        facts = {f['fact_id']:f for f in merged['facts']}
        self.assertEqual(len(facts), 3)
        final_issue = merged['issues'][2]
        self.assertEqual(facts[final_issue['fact_ids'][0]]['record_refs'][0]['source_ref'], 'conflict-receipt')

    def test_same_drug_span_is_computed_for_whole_encounter_before_split(self):
        self.rows = self.rows[:100]
        for n, row in enumerate(self.rows):
            row.update(name='合成药物', start_time='2026-01-01 00:00',
                stop_time=(datetime(2026,1,1)+timedelta(days=n+1)).strftime('%Y-%m-%d %H:%M'))
        self.runtime.meta['skill_config_json']['material_plan']['blocks'].append(fixtures.declaration('compute.medication_math'))
        seen = []
        def model(messages, tools, **kwargs):
            materials = next(json.loads(m['content'])['prepared_materials'] for m in messages
                if m['role']=='user' and m['content'].startswith('{') and 'prepared_materials' in json.loads(m['content']))
            seen.extend(i['computed']['same_drug_span'] for m in materials if m['block_id']=='record.medications' for i in m['items'])
            return self.model(messages, tools, **kwargs)
        result, _ = self.runtime.run_agent(model)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(len(seen), 100)
        self.assertTrue(all('2400.0 小时' in value for value in seen))

    def test_existing_l7_plan_without_per_drug_lookup_also_batches(self):
        self.runtime.meta['skill_config_json']['material_plan']['medication_kb_lookup'] = False
        result, steps = self.run_agent()
        self.assertEqual(result['status'], 'success')
        self.assertEqual(len(result['output_object']['ledger']), 250)
        self.assertTrue(all(r['verdict']!='not_checked' for r in result['output_object']['ledger']))
        self.assertTrue(any(s['step']=='material_batch_plan' for s in steps))

    def test_batch_source_bound_math_is_prepared_once_and_merged_without_local_spans(self):
        self.check_batch_source_bound_math(48000)

    def test_adaptive_batch_split_keeps_global_span_and_limits_numeric_authority_to_visible_inputs(self):
        self.check_batch_source_bound_math(10000)

    def check_batch_source_bound_math(self, max_prompt_tokens):
        from app.services.material_blocks import consistency
        from app.services.material_blocks.assembly import DeliverySet
        self.rows = self.rows[:100]
        for n, row in enumerate(self.rows):
            row.update(name='头孢曲松', frequency='bid', start_time='2026-01-01 00:00',
                stop_time=(datetime(2026,1,1)+timedelta(days=n+1)).strftime('%Y-%m-%d %H:%M'))
            source = self.sources[f'synthetic-{n}']
            text = f"头孢噻肟 1 mg bid {row['start_time']} {row['stop_time']}"
            source.update(excerpt=text, end=len(text), content_hash=gate.evidence.digest(text))
        text = '体重 60kg。'
        self.sources['synthetic-9000'] = {**self.runtime.source, 'source_ref':'synthetic-9000',
            'excerpt':text, 'end':len(text), 'content_hash':gate.evidence.digest(text), 'page_no':9001}
        self.tools.executors['patient_record_list_records'] = lambda args: ToolDispatchResult(dict(ok=True,
            items=[dict(fact_id='weight', fields=dict(name='体重', value='60kg'), sources=[dict(page_no=9001, unit_id='shared')])]))
        plan = self.runtime.meta['skill_config_json']['material_plan']
        plan['limits'] = dict(max_prompt_tokens=max_prompt_tokens)
        plan['blocks'] += [fixtures.declaration('record.basics', dict(names=['体重'])),
                          fixtures.declaration('compute.medication_math')]
        self.runtime.meta['record_check_requirements'] = '【用户已确认的专业要求】抗菌药物；单次超过 0.01 mg/kg【用户要求结束】'
        seen = []
        def model(messages, tools, **kwargs):
            materials = next(json.loads(m['content'])['prepared_materials'] for m in messages
                if m['role']=='user' and m['content'].startswith('{') and 'prepared_materials' in json.loads(m['content']))
            medications = next(m for m in materials if m['block_id']=='record.medications')
            local_ids = {i['fact_id'] for i in medications['items']}
            for item in medications['items']:
                self.assertIn('2400.0 小时', item['computed']['same_drug_span'])
                self.assertEqual(set(item['computed']), {'same_drug_span'})
                self.assertNotIn('status', item['scope_screen'])
                self.assertIn('属于本次检查范围，须完成正常检查', item['scope_screen']['instruction'])
            facts = medications['computed_facts']
            dose = [f for f in facts if f['kind']=='single_dose_per_kg']
            self.assertEqual(len(dose), len(local_ids))
            self.assertTrue(all(f['status']=='computed' and f['requirement_comparison']['exceeded'] for f in dose))
            durations = [f for f in facts if f['kind']=='order_duration']
            self.assertEqual({f['fact_ids'][0] for f in durations}, local_ids)
            self.assertTrue(all(f['status']=='computed' for f in durations))
            spans = [f for f in facts if f['kind']=='same_drug_span']
            self.assertEqual(len(spans), 1)
            self.assertEqual((spans[0]['status'], spans[0]['scope'], spans[0]['entry_count']),
                             ('missing', 'whole_encounter', 100))
            self.assertNotIn('value', spans[0])
            delivery = DeliverySet(self.runtime.context)
            delivery.activate(materials)
            # Existing fitting may shed weight before splitting medicine rows.
            # Prepared arithmetic must never authorize a number without that input.
            weight_visible = any(m['block_id']=='record.basics' and m['items'] for m in materials)
            self.assertEqual(any('mg/kg' in t for t in delivery.computed_texts), weight_visible)
            if max_prompt_tokens == 48000:
                self.assertTrue(weight_visible)
            self.assertFalse(any(t.startswith('同名药首次开始至最后停止') for t in delivery.computed_texts))
            self.assertEqual(len(facts), len({json.dumps(f, sort_keys=True) for f in facts}))
            seen.extend(durations)
            return self.model(messages, tools, **kwargs)
        with patch.object(consistency, 'prepare_consistency', wraps=consistency.prepare_consistency) as prepare:
            result, steps = self.runtime.run_agent(model)
        self.assertEqual(result['status'], 'success')
        splits = [s for s in steps if s['step']=='material_batch_split']
        if max_prompt_tokens == 10000:
            self.assertTrue(splits)
        self.assertEqual(prepare.call_count, 1+len(self.calls)+len(splits))  # Each preparation, never _prepared twice.
        self.assertEqual(len(seen), 100)
        merged = result['output_object']['deterministic_checks']
        self.assertEqual([f for f in merged if f['kind']=='order_duration'], seen)
        self.assertEqual(len(merged), len({json.dumps(f, sort_keys=True) for f in merged}))
        self.assertEqual(len(result['output_object']['scope_screening']), 100)

    def test_batch_whole_drug_groups_have_citable_spans_without_per_drug_lookup(self):
        from app.services.material_blocks.assembly import DeliverySet
        self.rows = self.rows[:100]
        for n, row in enumerate(self.rows):
            row.update(name=f'头孢合成{n//10}', start_time='2026-01-01 00:00',
                stop_time=(datetime(2026,1,1)+timedelta(days=n%10+1)).strftime('%Y-%m-%d %H:%M'))
            source = self.sources[f'synthetic-{n}']
            text = f"{row['name']} 1 mg {row['start_time']} {row['stop_time']}"
            source.update(excerpt=text, end=len(text), content_hash=gate.evidence.digest(text))
        plan = self.runtime.meta['skill_config_json']['material_plan']
        plan['medication_kb_lookup'] = False
        plan['blocks'].append(fixtures.declaration('compute.medication_math'))
        self.runtime.meta['record_check_requirements'] = '抗菌药物'
        def model(messages, tools, **kwargs):
            materials = next(json.loads(m['content'])['prepared_materials'] for m in messages
                if m['role']=='user' and m['content'].startswith('{') and 'prepared_materials' in json.loads(m['content']))
            medications = next(m for m in materials if m['block_id']=='record.medications')
            local_ids = {i['fact_id'] for i in medications['items']}
            spans = [f for f in medications['computed_facts'] if f['kind']=='same_drug_span']
            self.assertTrue(spans)
            self.assertTrue(all(f['status']=='computed' and f['value']==240 and f['entry_count']==10
                and len(f['fact_ids'])==10 and set(f['fact_ids']) <= local_ids for f in spans))
            delivery = DeliverySet(self.runtime.context)
            delivery.activate(materials)
            self.assertTrue(any('240.0 小时' in t for t in delivery.computed_texts))
            return self.model(messages, tools, **kwargs)
        result, _ = self.runtime.run_agent(model)
        self.assertEqual(result['status'], 'success')
        spans = [f for f in result['output_object']['deterministic_checks'] if f['kind']=='same_drug_span']
        self.assertEqual(len(spans), 10)
        self.assertTrue(all(f['value']==240 for f in spans))

    def test_batch_scope_screening_without_math_uses_confirmed_requirement(self):
        self.rows = self.rows[:100]
        names = ('注射用奥美拉唑钠', '头孢曲松', '新药注射液')
        instructions = ('不属于本次检查范围', '属于本次检查范围，须完成正常检查', '请你自己判断类别')
        for n, row in enumerate(self.rows):
            row['name'] = names[n%3]
        self.runtime.meta['record_check_requirements'] = '旧草稿：不检查抗菌药物；【用户已确认的专业要求】抗菌药物【用户要求结束】'
        seen = []
        def model(messages, tools, **kwargs):
            materials = next(json.loads(m['content'])['prepared_materials'] for m in messages
                if m['role']=='user' and m['content'].startswith('{') and 'prepared_materials' in json.loads(m['content']))
            for item in next(m['items'] for m in materials if m['block_id']=='record.medications'):
                self.assertNotIn('status', item['scope_screen'])
                self.assertIn(instructions[names.index(item['name'])], item['scope_screen']['instruction'])
                seen.append(item['entry_id'])
            return self.model(messages, tools, **kwargs)
        result, _ = self.runtime.run_agent(model)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(len(seen), 100)
        self.assertEqual(len(result['output_object']['scope_screening']), 100)
        self.assertEqual(result['output_object']['deterministic_checks'], [])

    def test_repeated_shared_issue_is_deduplicated_and_all_verdicts_remap(self):
        self.rows = self.rows[:100]
        self.include_shared = self.issue_shared = True
        text = '体重 60kg。'
        self.sources['synthetic-9000'] = {**self.runtime.source, 'source_ref':'synthetic-9000',
            'excerpt':text, 'end':len(text), 'content_hash':gate.evidence.digest(text), 'page_no':9001}
        self.tools.executors['patient_record_list_records'] = lambda args: ToolDispatchResult(dict(ok=True,
            items=[dict(fact_id='weight', fields=dict(name='体重', value='60kg'), sources=[dict(page_no=9001, unit_id='shared')])]))
        self.runtime.meta['skill_config_json']['material_plan']['blocks'] += [fixtures.declaration('record.basics', dict(names=['体重']))]
        result, _ = self.run_agent()
        self.assertEqual(len(result['output_object']['issues']), 1)
        issue_rows = [r for r in result['output_object']['ledger'] if r['dimensions']['dose']['verdict'].startswith('issue:')]
        self.assertEqual(len(issue_rows), len(self.calls))
        self.assertTrue(all(r['dimensions']['dose']['verdict']=='issue:I1' for r in issue_rows))

    def test_batch_draft_rounds_are_unique_in_existing_storage(self):
        self.rows = self.rows[:100]
        from app.services.material_blocks.runtime import run_record_agent
        from app.services.material_blocks import supplements, drafts
        with patch('app.services.material_blocks.label_catalog.freeze'), patch.object(supplements, 'prepare', return_value=[]), patch.object(supplements, 'frozen_inputs', return_value=[]), \
             patch('app.services.material_blocks.transaction.bounded_lock_wait', return_value=nullcontext()), \
             patch.object(drafts, 'persist', return_value=True) as persist:
            result, _ = run_record_agent(conn=Mock(), run_id='run', context=self.runtime.context, version_meta=self.runtime.meta,
                prompt=gate.report_prompt(self.runtime.context), user_input='合成检查', tool_set=self.tools,
                registry=None, call_model=self.model, llm_kwargs={}, source_context={})
        self.assertEqual(result['status'], 'success')
        saved = [call.args[1] for call in persist.call_args_list if len(call.args)==3]
        self.assertGreater(len(saved), 1)
        self.assertEqual(saved, list(range(1, len(saved)+1)))

    def test_input_limit_adaptively_subdivides_without_losing_originals(self):
        self.runtime.meta['skill_config_json']['material_plan']['limits'] = dict(max_prompt_tokens=6000)
        result, steps = self.run_agent()
        self.assertTrue(any(s['step']=='material_batch_split' for s in steps))
        self.assertEqual(result['output_object']['material_coverage']['delivered_count'], 250)
        self.assertTrue(all(r['verdict']!='not_checked' for r in result['output_object']['ledger']))

    def test_indivisible_input_failure_is_an_explicit_single_row_gap(self):
        self.rows = self.rows[:1]
        self.runtime.meta['skill_config_json']['material_plan']['limits'] = dict(max_prompt_tokens=2000)
        with patch.object(gate, 'report_prompt', return_value='合成指令'*3000):
            result, _ = self.run_agent()
        self.assertEqual(self.calls, [])
        self.assertEqual(result['status'], 'success')
        self.assertEqual(len(result['output_object']['ledger']), 1)
        self.assertTrue(any(g.get('budget_reason')=='input_cap' for g in result['output_object']['gaps']))


class FrozenProjectionCacheTests(unittest.TestCase):
    def test_page_cursors_share_projection_but_other_scopes_and_calls_do_not(self):
        context = dict(general_run_id='run', user_id='user', version_id='v', generation_id='g')
        cache_token = MATERIAL_CACHE.set({})
        fetch_token = MATERIAL_FETCH.set(True)
        try:
            with patch.object(med, 'load_list', side_effect=lambda c: {'scope':copy.deepcopy(c)}) as loader:
                first = med.material_list(context)
                self.assertIs(first, med.material_list(dict(context)))
                self.assertEqual(loader.call_count, 1)
                med.material_list({**context, 'version_id':'other'})
                self.assertEqual(loader.call_count, 2)
                MATERIAL_FETCH.set(False)
                med.material_list(context)
                self.assertEqual(loader.call_count, 3)
        finally:
            MATERIAL_FETCH.reset(fetch_token)
            MATERIAL_CACHE.reset(cache_token)
