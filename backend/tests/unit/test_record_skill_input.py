"""S3 offline: real assembly/gates, fake read/model transports only."""
from tests.support import test_env  # noqa: F401
import copy
import json
import tempfile
import unittest
from dataclasses import replace
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from app.services import patient_record_result_contract as gate
from app.services.material_blocks.skill_input import RecordSkillInput, CONTRACT, enabled
from app.services.material_blocks.templates import normalize_material_config
from app.services.tool_loop_budget import ToolLoopBudget
from app.services.tool_runtime.registry import RuntimeToolSet, ToolDispatchResult
from app.services.patient_record_qa_evidence import digest
from tests.unit.test_patient_record_material_blocks import INPUT, plan, declaration
from tests.unit.test_patient_record_result_contract import fixture


class RecordSkillInputTests(unittest.TestCase):
    def test_zero_denominator_text_never_claims_all_originals_read(self):
        reader = self.make(plan([]))
        report = reader.finish(self.empty_report())['output_object']
        report['material_coverage'].update(expected_count=0, delivered_count=0, pending_count=0, question_scoped=True)
        self.assertNotIn('已全部读取', gate.render_report(report))
        self.assertIn('未读取病历原文', gate.render_report(report))
        report['material_coverage'].pop('original_read_count')
        report['gaps'] = []
        self.assertIn('未保存病历原文读取数量', gate.render_report(report))
        self.assertNotIn('未读取病历原文', gate.render_report(report))

    def test_zero_original_delivery_is_explicitly_unfinished(self):
        reader = self.make(plan([declaration('record.basics')]))
        reader.input_sent([reader.message()])
        result = reader.finish(self.empty_report())
        report = result['output_object']
        self.assertEqual(report['analysis_completion'], 'not_completed')
        self.assertIn('未读取病历原文', result['output'])
        self.assertTrue(report['material_coverage']['interrupted'])

    def setUp(self):
        self.context, self.source, self.registry, _ = fixture()
        self.source.update(unit_id='unit', unit_length=self.source['end'])
        self.sources = {'record':self.source}
        self.rows = {'procedure':[], 'diagnosis':[], 'basic_info':[], 'lab_result':[]}
        self.calls = []
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(gate.contexts, 'start_run_context', return_value=(self.context, {}, {})))
        self.stack.enter_context(patch.object(gate.contexts, 'receipt_context', return_value=(self.context, {}, {})))
        self.stack.enter_context(patch.object(gate.evidence, 'lookup', side_effect=lambda conn, ctx, ref:self.sources.get(ref)))

    def add_rows(self, category, count):
        for n in range(count):
            text = f'手术记录{n}：2026-10-01；原文信息。'
            ref = f'record-{category}-{n}'
            source = dict(self.source, source_ref=ref, page_no=n+1, unit_id=f'unit{n}',
                excerpt=text, start=0, end=len(text), unit_length=len(text), content_hash=digest(text))
            self.sources[ref] = source
            self.rows[category].append(dict(fact_id=f'object{n}', quality='needs_review',
                fields=dict(name=f'手术记录{n}', date='2026-10-01'),
                sources=[dict(page_no=n+1, unit_id=f'unit{n}', start=0, end=len(text))]))

    def dispatch(self, name, args):
        self.calls.append((name, copy.deepcopy(args)))
        payload = dict(ok=True, **{k:self.context[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')})
        if name == 'patient_record_list_records':
            payload.update(items=self.rows[args['category']], has_more=False)
        elif name == 'patient_record_medication_list':
            payload.update(items=getattr(self, 'medications', []), has_more=False)
        elif name == 'patient_record_read_original':
            candidates = [s for s in self.sources.values() if ('page_no' not in args or s['page_no'] == args['page_no'])
                          and (not args.get('unit_id') or s['unit_id'] == args['unit_id'])]
            payload.update(items=[dict(text=s['excerpt'], source=copy.deepcopy(s)) for s in candidates], has_more=False)
        elif name == 'search_skill_kb':
            payload.update(results=[])
        return ToolDispatchResult(payload)

    def make(self, material_plan=None, limits=None, *, findings_enabled=False, capacity=None):
        names = ('patient_record_medication_list','patient_record_list_records','patient_record_read_original','search_skill_kb')
        tool_set = RuntimeToolSet(schemas=[dict(type='function', function=dict(name=n,
            parameters=dict(type='object', properties={}))) for n in names],
            executors={n:(lambda args, n=n:self.dispatch(n, args)) for n in names})
        version = dict(input_schema=INPUT, material_inputs={}, skill_config_json={
            'record_reading_contract':CONTRACT, 'material_plan':material_plan or plan([declaration('record.diagnoses')])})
        budget = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=48000, **(limits or {})))
        if capacity is not None:
            from app.services.runtime_limits import apply_budget, derive_budget
            apply_budget(budget, derive_budget(dict(S=capacity, O=16384, capacity_source='fixture'), route='record', checks=[]))
        return RecordSkillInput(conn=None, run_id='run', context=self.context, version=version,
            tool_set=tool_set, registry=self.registry, loop_budget=budget, prompt='system', user_input='check',
            findings_enabled=findings_enabled)

    def empty_report(self):
        return dict(encounter_ref={k:self.context[k] for k in ('encounter_id','version_id')}, facts=[], issues=[], notes=[], ledger=[], gaps=[])

    def test_completion_annotation_failure_still_finishes_real_record_input(self):
        reader = self.make()
        reader.input_sent([reader.message()])
        with patch('app.services.check_result_completion.completion_blockers', side_effect=RuntimeError('PRIVATE_MATERIAL')):
            result = reader.finish(self.empty_report())
        self.assertIsInstance(result['output'], str)
        self.assertEqual(result['output_object']['encounter_ref'],
            {k:self.context[k] for k in ('encounter_id','version_id')})
        diagnostic = next(step['runtime_limits_error'] for step in reader.steps if step.get('runtime_limits_error'))
        self.assertEqual(diagnostic['exception_type'], 'RuntimeError')
        self.assertNotIn('PRIVATE_MATERIAL', json.dumps(result, ensure_ascii=False))

    def sent_tool(self, reader, name, args):
        payload = reader.dispatch(name, args).payload
        reader.returned(name, payload)
        message = dict(role='tool', content=json.dumps(payload, ensure_ascii=False))
        return payload, message

    def test_medication_navigation_only_registers_expected_for_declared_ledger(self):
        self.medications = [dict(entry_id='synthetic-drug', name='合成药', classification='drug',
            source_role='order', sources=[dict(page_no=1,unit_id='unit')])]
        for tool,args in [('patient_record_medication_list',{}),
                          ('patient_record_list_records',dict(category='medication_order'))]:
            for medication_plan in (False,True):
                with self.subTest(tool=tool,medication_plan=medication_plan):
                    reader = self.make(plan([declaration('record.medications' if medication_plan else 'record.diagnoses')]))
                    reader.delivery.expected.clear()
                    payload = dict(ok=True,items=self.medications,has_more=False)
                    reader.returned(tool,payload,args)
                    self.assertEqual(bool(reader.delivery.expected), medication_plan and tool == 'patient_record_medication_list')
                    if tool == 'patient_record_medication_list':
                        self.assertTrue(any(o.get('entry_id') == 'synthetic-drug'
                            for o in reader.preparation.enumerated_objects.values()), 'navigation remains available')
                    if not medication_plan:
                        report = reader.finish(self.empty_report())['output_object']
                        self.assertEqual(report['ledger'], [])
                        self.assertEqual(report['analysis_completion'], 'not_completed')
                        self.assertTrue(report['material_coverage']['interrupted'])
                        self.assertEqual(report['material_coverage']['expected_count'],
                            1 if tool == 'patient_record_medication_list' else 0)
                        self.assertEqual(report['material_coverage']['required_expected_count'], 0)
                        self.assertEqual(len(report['material_coverage']['navigation_objects']),
                            1 if tool == 'patient_record_medication_list' else 0)
                        self.assertNotIn('病历原文未交付，需补查', json.dumps(report,ensure_ascii=False))

    def test_new_versions_automatically_use_loop_old_versions_keep_exact_path(self):
        old = {'material_plan':plan()}
        self.assertFalse(enabled(dict(skill_config_json=normalize_material_config(old, INPUT))))
        saved = normalize_material_config(old, INPUT, new_version=True)
        self.assertTrue(enabled(dict(skill_config_json=saved)))
        saved['record_reading_contract'] = 'legacy'
        self.assertEqual(normalize_material_config(saved, INPUT, new_version=True)['record_reading_contract'], CONTRACT)
        self.assertNotIn('record_reading_contract', old)

    def test_attempt_cap_provenance_identifies_default_and_binding_declaration(self):
        default=self.make()
        self.assertEqual(default.loop_budget.limit_provenance['max_attempts']['source'],'platform_default')
        custom=plan([declaration('record.diagnoses')])
        custom.setdefault('limits',{}).update(max_outer_model_attempts=4,max_model_attempts_total=7)
        reader=self.make(custom)
        self.assertEqual(reader.loop_budget.max_attempts,7)
        provenance=reader.loop_budget.limit_provenance['max_attempts']
        self.assertEqual(provenance['source'],'skill_declared')
        self.assertTrue(any(c['key']=='max_model_attempts_total' and c['value']==7 and
            c['source']=='skill_declared' for c in provenance['constraints']))

    def test_frozen_new_reader_enables_identity_lookup_without_old_automatic_block(self):
        from app.services.material_blocks.label_catalog import declaration as frozen_declaration
        from app.services.general_task_service import build_skill_version_snapshot
        version = dict(input_schema=INPUT, skill_config_json={'record_reading_contract':CONTRACT})
        snapshot = build_skill_version_snapshot(version)
        self.assertTrue(frozen_declaration(dict(skill_version_snapshot_json=snapshot))['medication_kb_lookup'])
        snapshot['_material_plan_snapshot'].pop('record_reading_contract')
        self.assertEqual(frozen_declaration(dict(skill_version_snapshot_json=snapshot)), {})

    def test_prefetch_is_not_delivered_until_actual_model_input(self):
        self.add_rows('diagnosis', 1)
        reader = self.make()
        self.assertFalse(reader.delivery.ranges)
        draft = self.empty_report()
        item = reader.materials[0]['items'][0]
        draft['facts'] = [{k:item[k] for k in ('fact_id','dimension','record_refs')}]
        unread = reader.finish(draft)
        self.assertEqual(unread['status'], 'success')
        self.assertFalse(unread['output_object']['facts'])
        self.assertTrue(unread['audit']['rejections'])
        reader.input_sent([reader.message()])
        checked = reader.finish(draft)
        self.assertEqual(checked['status'], 'success', checked['audit'])
        self.assertEqual(checked['output_object']['material_coverage']['pending_count'], 0)
        reader.input_sent([reader.message()])
        self.assertEqual(sum(s['step'] == 'material_model_delivery' for s in reader.steps), 1)

    def test_surgery_4_of_22_supplements_leave_22_delivery_and_check_states(self):
        self.add_rows('procedure', 22)
        reader = self.make(plan([declaration('record.procedures', max_chars=6000)]))
        material = reader.materials[0]
        # Freeze a realistic 4/22 first packet; discarded items retain coordinates.
        material['items'] = material['items'][:4]
        kept = {r['source_ref'] for i in material['items'] for r in i['record_refs']}
        material['originals'] = [o for o in material['originals'] if o['source']['source_ref'] in kept]
        material['coverage'].update(delivered_count=4, pending_count=18)
        reader.input_sent([reader.message()])
        self.assertEqual(sum(reader._object_delivered(o) for o in reader.preparation.enumerated_objects.values()), 4)
        draft = self.empty_report()
        last = 'record-procedure-21'
        draft['facts'] = [dict(fact_id='last', dimension='procedure', record_refs=[dict(source_ref=last)])]
        for n in range(4, 22):
            _, message = self.sent_tool(reader, 'patient_record_read_original', dict(page_no=n+1, unit_id=f'unit{n}'))
            self.assertFalse(reader.delivery.allows(f'record-procedure-{n}', 0, self.sources[f'record-procedure-{n}']['end']))
            reader.input_sent([message])
        result = reader.finish(draft)
        self.assertEqual(result['status'], 'success', result['audit'])
        coverage = result['output_object']['material_coverage']
        self.assertEqual((coverage['expected_count'], coverage['delivered_count'], coverage['pending_count']), (22,22,0))
        self.assertEqual(len(coverage['objects']), 22)
        self.assertTrue(all(o['check_status'] == 'not_checked' for o in coverage['objects']))
        self.assertTrue(any(s['step'] == 'material_supplement_delivery' for s in reader.steps))

    def test_cross_encounter_version_patient_and_parse_rejected(self):
        reader = self.make()
        for field in ('encounter_id','version_id','parse_run_id','general_run_id'):
            with self.subTest(field=field):
                original = self.dispatch('patient_record_read_original', {'page_no':1}).payload
                original[field] = 'foreign'
                reader.tool_set.executors['patient_record_read_original'] = lambda _:ToolDispatchResult(original)
                with self.assertRaises(HTTPException): reader.dispatch('patient_record_read_original', {'page_no':1})
        reader.tool_set.executors['patient_record_read_original'] = lambda _:(_ for _ in ()).throw(HTTPException(404,'PATIENT_RECORD_SCOPE_INVALID'))
        with self.assertRaises(HTTPException): reader.dispatch('patient_record_read_original', {'source_ref':'other-patient'})

    def test_an_unresolvable_source_argument_goes_back_to_the_model_after_authority_is_rechecked(self):
        reader = self.make()
        reader.tool_set.executors['patient_record_read_original'] = lambda _:(_ for _ in ()).throw(
            HTTPException(404, 'PATIENT_RECORD_SOURCE_INVALID'))
        with patch('app.services.patient_record_run_context.revalidate') as revalidate:
            refused = reader.dispatch('patient_record_read_original', {'source_ref':'mistyped'}).payload
        revalidate.assert_called_once_with(None, self.context)
        self.assertEqual((refused['ok'], refused['error_code'], refused['retryable']), (False, 'record_tool_arguments_invalid', True))
        self.assertFalse(reader.delivery.ranges)
        with patch('app.services.patient_record_run_context.revalidate', side_effect=HTTPException(404, 'PATIENT_RECORD_SCOPE_INVALID')), \
                self.assertRaises(HTTPException):  # authority lost: still fatal
            reader.dispatch('patient_record_read_original', {'source_ref':'mistyped'})

    def test_argument_errors_tell_the_model_the_actual_reason(self):
        from pydantic import BaseModel
        from app.services.patient_record_output_budget import paginate
        from app.services.tool_runtime.patient_record_tool_catalog import redact_result
        class Args(BaseModel):
            cursor: int
        reader = self.make()
        cases = [
            # A cursor from a search with other keywords or page_size is not a page start here.
            (lambda: paginate('patient_record_search', [{'n': i} for i in range(5)], {}, cursor=3, page_size=2),
             'PATIENT_RECORD_CURSOR_INVALID_KEEP_FILTERS_AND_PAGE_SIZE', 'next_cursor'),
            (lambda: Args(cursor='第二页'), 'cursor:int_parsing', 'next_cursor'),
            (lambda: (_ for _ in ()).throw(ValueError('第 3 页不存在：患者某某')), 'ValueError', '页码和单元ID'),
        ]
        for fail, reason, hint in cases:
            with self.subTest(reason=reason):
                reader.tool_set.executors['patient_record_read_original'] = lambda _, fail=fail: fail()
                with patch('app.services.patient_record_run_context.revalidate'):
                    refused = reader.dispatch('patient_record_read_original', {'page_no':1, 'cursor':3}).payload
                self.assertEqual((refused['error_code'], refused['reason']), ('record_tool_arguments_invalid', reason))
                self.assertIn(hint, refused['notice'])
                self.assertEqual(redact_result(refused)['reason'], reason)

    def test_final_brace_closed_only_when_model_ended_its_reply(self):
        self.add_rows('diagnosis', 1)
        draft = self.empty_report()
        draft['facts'] = [dict(fact_id='f', dimension='diagnosis', record_refs=[dict(source_ref='record-diagnosis-0')])]
        raw = json.dumps(draft, ensure_ascii=False)[:-1]
        for finish_reason, status in (('stop', 'success'), ('length', 'failed'), (None, 'failed')):
            with self.subTest(finish_reason=finish_reason):
                reader = self.make()
                reader.input_sent([reader.message()])
                reader.observe_output(dict(content=raw, finish_reason=finish_reason))
                result = reader.finish(raw)
                closed = 'report_json_closing_brace_added' in json.dumps(result['audit'])
                self.assertEqual(closed, status == 'success')
                self.assertEqual(result['output_object']['analysis_completion'],
                                 'completed' if status == 'success' else 'not_completed')

    def test_missing_weight_labs_and_partial_materials_remain_gaps(self):
        self.add_rows('procedure', 22)
        reader = self.make(plan([declaration('record.basics'), declaration('record.key_labs', {'terms':['肌酐']}),
                                 declaration('record.procedures', max_chars=2000)]))
        reader.input_sent([reader.message()])
        draft = self.empty_report()
        draft['facts'] = [copy.deepcopy(next(iter(reader.delivery.facts.values())))]
        result = reader.finish(draft)
        report = result['output_object']
        self.assertGreater(report['material_coverage']['pending_count'], 0)
        self.assertIn('体重', json.dumps(report['material_coverage'], ensure_ascii=False))
        self.assertFalse(any(g['code'] == 'coverage_incomplete' for g in report['gaps']))
        self.assertEqual(report['analysis_completion'], 'completed')
        from app.services.check_result_completion import for_saved_run
        self.assertEqual(for_saved_run(result)['state'], 'coverage_unknown')
        self.assertFalse(reader.calculate(dict(operation='divide', output_unit='mg/kg', inputs=[
            dict(source_ref='not-read-weight', subrange=dict(start=0,end=1), value=60, unit='kg')]))['status'] == 'computed')

    def test_unread_or_finalizer_reduced_source_cannot_be_cited(self):
        reader = self.make()
        payload, message = self.sent_tool(reader, 'patient_record_read_original', {'page_no':1})
        modified = copy.deepcopy(payload)
        modified['items'][0]['text'] = '[未引用长段落已省略]'
        reader.input_sent([dict(role='tool', content=json.dumps(modified))])
        self.assertFalse(reader.delivery.ranges)
        reader.input_sent([message])
        self.assertTrue(reader.delivery.allows('record', 0, self.source['end']))

    def test_slim_fragment_actual_send_covers_both_physical_lines_and_record_finding(self):
        from app.services import patient_record_tools as old
        from app.services.tool_runtime.patient_record_tool_catalog import execute_general_tool
        from app.services.material_blocks.assembly import sent_original
        units = [dict(unit_id=f'1:blocks:{i}', unit_type='paragraph', full_text=text,
            coordinates=dict(bbox=[42, i*17, 552, i*17+12]),
            source=dict(method='text_layer',collection='blocks')) for i,text in enumerate(
                ['建议予新活素0.5mg 持','续静脉泵注。'])]
        page = dict(page=dict(status='success',quality_grade='native'),units=units)
        def write(conn, sql, params):
            if 'INSERT' in sql:
                self.sources[params[0]] = json.loads(params[2])
            else:
                qa_id,refs,call_id,user_id=params
                for ref in [refs] if isinstance(refs,str) else refs:
                    row=self.sources.get(ref)
                    if row and row['qa_run_id']==qa_id and row['tool_call_id']==call_id and row['returned_to']==user_id:
                        row['returned']=True
        with patch.object(gate.contexts,'new_qa_context',return_value=(self.context,{},dict(parse_run_id='p'))), \
                patch.object(gate.contexts,'revalidate'), patch.object(gate.evidence,'execute',side_effect=write), \
                patch.object(old.access,'page_content',return_value=page):
            payload = execute_general_tool(None,'run','patient_record_read_original',dict(page_no=1))
        reader = self.make(findings_enabled=True)
        reader.tool_set.executors['patient_record_read_original'] = lambda _:ToolDispatchResult(payload)
        _, message = self.sent_tool(reader,'patient_record_read_original',dict(page_no=1))
        locations = [dict(page_no=1,unit_id=u['unit_id'],start=0,end=len(u['full_text'])) for u in units]
        self.assertTrue(all(not reader._location_delivered(loc) for loc in locations))
        reader.input_sent([message])
        self.assertTrue(all(reader._location_delivered(loc) for loc in locations))
        item = payload['items'][0]; ref = item['source']['source_ref']
        self.assertIn('新活素0.5mg 持续静脉泵注', item['text'])
        finding = reader.dispatch('record_finding',dict(label='线索',status='supported',
            source_ref=ref,quote='新活素0.5mg 持续静脉泵注')).payload
        self.assertTrue(finding['ok'],finding)
        originals, _ = reader.preparation.original(dict(page_no=1))
        projected = sent_original(originals[0])
        self.assertEqual(projected['source']['physical_spans'],item['source']['physical_spans'])

    def test_fragment_coverage_maps_adjacent_and_legacy_spans_at_delivery_boundary(self):
        reader = self.make()
        for gap in (0, 1):
            with self.subTest(gap=gap):
                source = dict(self.source, start=0, end=5, physical_spans=[
                    dict(unit_id='left', start=2, end=7, chunk_start=0, chunk_end=5),
                    dict(unit_id='right', start=0, end=4, chunk_start=5+gap, chunk_end=9+gap)])
                left = dict(page_no=source['page_no'], unit_id='left', start=2, end=7)
                right = dict(page_no=source['page_no'], unit_id='right', start=0, end=4)
                with patch.object(reader, 'delivered_sources', return_value=[source]):
                    self.assertTrue(reader._location_delivered(left))
                    self.assertFalse(reader._location_delivered(right))
                    source.update(start=5+gap, end=7+gap)
                    self.assertFalse(reader._location_delivered(left))
                    self.assertTrue(reader._location_delivered({**right, 'end':2}))
                    self.assertFalse(reader._location_delivered(right))
                    source.update(start=0, end=9+gap)
                    self.assertTrue(reader._location_delivered(left))
                    self.assertTrue(reader._location_delivered(right))

    def test_identity_reference_requests_cannot_select_unknown_object_or_own_scope(self):
        reader = self.make()
        with self.assertRaises(HTTPException): reader.reference(dict(entry_id='foreign', sections=['用法用量']))
        with self.assertRaises(Exception):
            reader.tool_set.dispatch('read_record_reference', dict(entry_id='foreign', sections=['用法用量'], encounter_id='other'))

    def test_generic_ledger_does_not_invoke_business_scope_decision(self):
        report = self.empty_report()
        report['ledger'] = [dict(entry_id='drug', verdict='not_applicable', category_code='outside_requirement', reason='按skill要求不属于检查范围')]
        payload = dict(ok=True, **{k:self.context[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')},
            items=[dict(entry_id='drug', name='药品', classification='drug', source_role='order')])
        delivery = SimpleNamespace(skill_defined_scope=True, ledger_mode='medication_entries')
        with patch('app.services.material_blocks.scope.decision', side_effect=AssertionError('host business decision')):
            result = gate.validate_report(None, 'run', report, self.registry, medication_deliveries=[payload], model_delivery=delivery)
        self.assertEqual(result['status'], 'success', result['audit'])
        self.assertEqual(result['output_object']['ledger'][0]['verdict'], 'not_applicable')

    def test_identity_mismatch_returns_gap_and_never_reads_another_product(self):
        from tests.unit.test_label_catalog import document, reader_fixture
        # A tablet label cannot be selected for the frozen injectable product.
        row = dict(name='某药注射液', entry_id='drug', manufacturer='甲厂', specification='5mg')
        reader = self.make()
        reader.delivery.expected['drug'] = row
        reader.conn = SimpleNamespace()
        with reader_fixture([document(name='某药口服溶液')], row) as label_reader, \
             patch('app.services.material_blocks.label_sections.LabelReader', return_value=label_reader):
            result = reader.reference(dict(entry_id='drug', sections=['用法用量']))
        self.assertEqual(result['results'], [])
        self.assertIn('no_exact_product_label', result['reason_codes'])
        self.assertFalse(reader.delivery.kb_content)

    def test_positive_ledger_uses_shared_floor_and_actual_source_delivery(self):
        from app.services.common_result_exit_service import submit_result
        from app.services.material_blocks.assembly import DeliverySet
        _, _, registry, raw = fixture()
        raw.update(issues=[], ledger=[dict(entry_id='drug', verdict='no_concern',
            reason='用药依据已核对', fact_ids=['f1'], basis_refs=raw['issues'][0]['basis_refs'])])
        delivery = DeliverySet(self.context)
        delivery.skill_defined_scope = True
        delivery.ranges['record'] = [(0, self.source['end'])]
        payload = dict(ok=True, **{k:self.context[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')},
            items=[dict(entry_id='drug', name='药品', classification='drug', source_role='order')])
        version = dict(skill_config=dict(evidence_requirements=[dict(item='用药依据', require='source_text')]))
        ref = raw['ledger'][0]['basis_refs'][0]['source_ref']
        for delivered in (False, True):
            with self.subTest(delivered=delivered):
                delivery.kb_content = {ref:'应核对用药'} if delivered else {}
                checked = gate.validate_report(None, 'run', raw, registry,
                    medication_deliveries=[payload], model_delivery=delivery)
                self.assertEqual(checked['status'], 'success', checked['audit'])
                result = submit_result(checked, version=version, run_id='run')
                row = result['output_object']['ledger'][0]
                self.assertEqual(row['verdict'], 'no_concern' if delivered else 'not_checked')
                self.assertEqual(result['trace']['evidence_floor']['needs_manual'], not delivered)
                if not delivered:
                    self.assertEqual(row['evidence_rejections'], ['basis_not_delivered_to_model'])

    def test_positive_ledger_without_verified_patient_fact_cannot_finish(self):
        from app.services.common_result_exit_service import submit_result
        raw = self.empty_report()
        raw['ledger'] = [dict(entry_id='drug', verdict='no_concern', reason='模型认为无问题')]
        payload = dict(ok=True, **{k:self.context[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')},
            items=[dict(entry_id='drug', name='药品', classification='drug', source_role='order')])
        delivery = SimpleNamespace(skill_defined_scope=True, ledger_mode='medication_entries')
        checked = gate.validate_report(None, 'run', raw, self.registry,
            medication_deliveries=[payload], model_delivery=delivery)
        result = submit_result(checked, run_id='run')
        self.assertEqual(result['output_object']['ledger'][0]['verdict'], 'not_checked')
        self.assertEqual(result['output_object']['analysis_completion'], 'not_completed')
        self.assertEqual(result['verification_status'], 'needs_manual')

    def test_calculation_carries_exact_sources_units_and_missing_status(self):
        text = '剂量250mg；体重10kg；开始2026-10-01 10:00，停止2026-10-02 10:00。'
        self.source.update(excerpt=text, end=len(text), unit_length=len(text), content_hash=digest(text))
        reader = self.make()
        _, message = self.sent_tool(reader, 'patient_record_read_original', {'page_no':1})
        reader.input_sent([message])
        operand = dict(source_ref='record', subrange=dict(start=0,end=len(text)))
        result = reader.calculate(dict(operation='divide', output_unit='mg/kg', inputs=[
            dict(operand, value=250, unit='mg'), dict(operand, value=10, unit='kg')]))
        self.assertEqual(result['result'], 25)
        self.assertEqual(result['unit'], 'mg/kg')
        self.assertTrue(result['record_refs'])
        self.assertIn('250 / 10', result['formula'])
        self.assertNotIn('是否合理', str(result))
        self.assertEqual(reader.calculate(dict(operation='hours_between', output_unit='h', inputs=[
            dict(operand, value='2026-10-01 10:00', unit='datetime'),
            dict(operand, value='2026-10-02 10:00', unit='datetime')]))['result'], 24)
        missing = reader.calculate(dict(operation='convert_mass', output_unit='mg', inputs=[dict(operand, value=999, unit='g')]))
        self.assertEqual(missing['status'], 'missing')
        self.assertTrue(missing['missing'])
        self.assertNotIn('result', missing)

    def test_input_and_time_caps_reserve_tool_free_finalization(self):
        from app.services.material_blocks.run_budget import estimate_tokens
        budget = self.make().loop_budget
        messages = [dict(role='user', content='资料')]
        # Less room left than the tool-free closing request itself needs.
        budget.total_input = budget.max_total_input - estimate_tokens(budget.payload(messages, [], {}))
        self.assertEqual(budget.stop_reason(messages, [], {}), 'cumulative_input_cap')
        budget.total_input = 0
        budget.clock = lambda:budget.started + budget.max_seconds - budget.reserve_seconds + 1
        self.assertEqual(budget.stop_reason(messages, [], {}), 'time_cap')
        self.assertEqual(budget.finalize(messages, call_model=lambda m,t,**kw:dict(content='报告'), kwargs={}, reason='time_cap')['output'], '报告')

    def test_prefetch_budget_never_drops_enumerated_medication_states(self):
        self.medications = [dict(entry_id=f'drug{n}', name=f'药品{n}', classification='drug', source_role='order',
            sources=[dict(page_no=1,unit_id='unit')]) for n in range(60)]
        reader = self.make(plan(limits={'max_prefetch_responses':1}))
        self.assertEqual(len(reader.delivery.expected), 60)
        self.assertEqual(len(reader.preparation.enumerated_objects), 60)
        reader.input_sent([reader.message()])
        result = reader.finish(self.empty_report(), bounded=True)
        self.assertEqual(len(result['output_object']['ledger']), 60)
        self.assertTrue(all(r['verdict'] == 'not_checked' for r in result['output_object']['ledger']))
        self.assertEqual(result['output_object']['material_coverage']['pending_count'], 60)

    def test_missing_unit_locator_cannot_borrow_another_objects_delivery(self):
        reader = self.make()
        _, message = self.sent_tool(reader, 'patient_record_read_original', {'page_no':1})
        reader.input_sent([message])
        self.assertFalse(reader._object_delivered(dict(record_refs=[], locations=[{}])))
        self.assertFalse(reader._object_delivered(dict(record_refs=[], locations=[dict(page_no=1)])))
        self.assertFalse(reader._object_delivered(dict(record_refs=[], locations=[
            dict(page_no=1,unit_id='unit',start=None,end=None), dict(page_no=2,unit_id='unread')])) )

    def test_supplementary_enumeration_keeps_every_object_before_delivery(self):
        self.add_rows('procedure', 3)
        reader = self.make()
        args = dict(category='procedure', detail=True)
        payload = reader.dispatch('patient_record_list_records', args).payload
        reader.returned('patient_record_list_records', payload, args)
        objects = [o for o in reader.preparation.enumerated_objects.values() if o['block_id'] == 'record.procedures']
        self.assertEqual(len(objects), 3)
        self.assertFalse(reader.delivery.ranges)
        result = reader.finish(self.empty_report())
        self.assertEqual(result['output_object']['material_coverage']['pending_count'], 3)
        self.assertEqual(len(result['output_object']['material_coverage']['objects']), 3)
        for n in range(3):
            _, message = self.sent_tool(reader, 'patient_record_read_original', dict(page_no=n+1, unit_id=f'unit{n}'))
            reader.input_sent([message])
        self.assertEqual(reader.finish(self.empty_report())['output_object']['material_coverage']['pending_count'], 0)

    def test_supplementary_catalogue_without_detail_does_not_expand_required_delivery(self):
        self.add_rows('procedure', 3)
        reader = self.make()
        args = dict(category='procedure', detail=False)
        payload = reader.dispatch('patient_record_list_records', args).payload
        reader.returned('patient_record_list_records', payload, args)
        coverage = reader.finish(self.empty_report())['output_object']['material_coverage']
        self.assertEqual((coverage['expected_count'], coverage['delivered_count'], coverage['pending_count']), (3, 0, 3))
        self.assertEqual(coverage['required_pending_count'], 0)
        self.assertEqual(len(coverage['navigation_objects']), 3)
        self.assertEqual(len(coverage['objects']), 3)
        self.assertTrue(all(obj['required_delivery'] is False for obj in coverage['objects']))

    def test_original_pages_are_navigation_without_reading_unrequested_objects(self):
        self.add_rows('procedure', 5)
        for source in self.sources.values(): source['page_no'] = 1
        reader = self.make(plan([declaration('record.original_pages', {'pages':[1]}, max_chars=2000)]))
        self.assertEqual(len(reader.preparation.enumerated_objects), 0)
        self.assertEqual(len(reader.preparation.navigation_pages), 1)
        reader.input_sent([reader.message()])
        report = reader.finish(self.empty_report())['output_object']
        self.assertEqual(report['material_coverage']['expected_count'], 0)
        self.assertFalse(any(name == 'patient_record_read_original' for name, _ in self.calls))

    def test_bound_tool_events_and_saved_trace_only_keep_whitelisted_values(self):
        from app.services import deep_agent_tool_runtime_service as runtime, general_task_service as tasks
        from app.services.tool_runtime.run_tool_context import RunToolContext
        from app.services.tool_runtime.patient_record_tool_catalog import tool_catalog
        from tests.unit.test_deep_agent_runtime import _FakeToolRuntimeSession
        name = 'patient_record_search'
        builder = tool_catalog({name}, bound_observability=True)[name]
        tool_set = RuntimeToolSet(schemas=[builder.schema],
            executors={name: lambda a: self.dispatch(name, a),
                       'patient_record_list_records': lambda a: self.dispatch('patient_record_list_records', a),
                       'patient_record_read_original': lambda a: self.dispatch('patient_record_read_original', a)},
            redact_args_table={name: builder.redact_args}, display_table={name: builder.display_projection})
        args = dict(keywords=['合成查询'], source_ref='PRIVATE_SOURCE_VALUE',
                    continuation='PRIVATE_CONTINUATION_VALUE', question='PRIVATE_QUESTION_VALUE')
        rounds, events = [], []
        def call(messages, tools, **kw):
            rounds.append(1)
            if len(rounds) <= 2:
                # Provider IDs may repeat; host IDs must still identify each invocation.
                return dict(content='', tool_calls=[dict(id='repeated-provider-id', type='function',
                    function=dict(name=name, arguments=json.dumps(args)))])
            return dict(content=json.dumps(self.empty_report()))
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp); input_dir = root/'input'; input_dir.mkdir()
            cfg = SimpleNamespace(sandbox_image='test', sandbox_timeout_seconds=120,
                storage_root=str(root), sandbox_staged_dir=root, execution_budget_shadow_enabled=False)
            stack.enter_context(patch.object(runtime, 'get_settings', return_value=cfg))
            stack.enter_context(patch.object(runtime, 'stage_input_files', return_value=input_dir))
            stack.enter_context(patch.object(runtime, 'cleanup_staged_dir'))
            stack.enter_context(patch.object(runtime, '_persist_artifacts', side_effect=lambda _,__,a:a))
            stack.enter_context(patch.object(runtime, '_build_tool_runtime_tool_set', return_value=tool_set))
            stack.enter_context(patch('app.services.sandbox_backend_adapter.create_sandbox_session', return_value=_FakeToolRuntimeSession()))
            stack.enter_context(patch.object(tasks, '_call_llm_with_tools', side_effect=call))
            ctx = replace(RunToolContext.from_run(run_id='run', user_id='owner', is_admin=True), encounter_context=self.context)
            result = runtime.run_tool_runtime_agent(run_id='run', system_prompt='检查病历', user_input='check',
                bound_files=[], agent_policy={'max_steps':5}, run_tool_context=ctx, progress_callback=events.append,
                version_meta=dict(skill_version_id='new', runtime_mode='deep_agent', runtime_adapter='deep_agent',
                    execution_protocol='tool_runtime_v1', input_schema=INPUT,
                    skill_config_json={'record_reading_contract':CONTRACT, 'material_plan':plan([declaration('record.diagnoses')])}))
        starts = [e['payload'] for e in events if e['event_type'] == 'tool_call_started']
        ends = [e['payload'] for e in events if e['event_type'] in ('tool_call_finished', 'tool_call_failed')]
        self.assertEqual(len(starts), 2)
        self.assertEqual({e['tool_call_id'] for e in starts}, {e['tool_call_id'] for e in ends})
        self.assertEqual(len({e['tool_call_id'] for e in starts}), 2)
        self.assertEqual(starts[0]['args']['keywords'], ['合成查询'])
        saved = json.dumps(dict(events=events, trace=result['trace']), ensure_ascii=False)
        for value in ('PRIVATE_SOURCE_VALUE', 'PRIVATE_CONTINUATION_VALUE', 'PRIVATE_QUESTION_VALUE'):
            self.assertNotIn(value, saved)
        steps = [step for step in result['trace']['steps'] if step.get('tool') == name]
        self.assertEqual(steps[0]['args']['keywords'], ['合成查询'])

    def test_same_loop_budget_reserves_a_final_call_for_attempt_input_and_time_limits(self):
        reader = self.make()
        budget = reader.loop_budget
        message = [dict(role='user', content='资料')]
        for _ in range(budget.max_attempts-1): budget.reserve_attempt(budget.payload(message, [], {}))
        self.assertEqual(budget.stop_reason(message, [], {}), 'model_attempt_cap')
        calls = []
        final = budget.finalize(message, call_model=lambda m,t,**kw:(calls.append(t) or dict(content=json.dumps(self.empty_report()))),
                                kwargs={}, reason='model_attempt_cap')
        self.assertEqual(calls, [[]])
        self.assertNotEqual(final.get('status'), 'failed')
        self.assertEqual(budget.attempts, budget.max_attempts)
        self.assertEqual(reader.finish(final['output'], bounded=True)['output_object']['analysis_completion'], 'not_completed')

    def test_encounter_runs_in_existing_loop_never_calls_old_report_agent(self):
        from app.services import deep_agent_tool_runtime_service as runtime, general_task_service as tasks
        from app.services.tool_runtime.run_tool_context import RunToolContext
        from tests.unit.test_deep_agent_runtime import _FakeToolRuntimeSession
        self.add_rows('diagnosis', 1)
        names = ('patient_record_list_records','patient_record_read_original')
        tool_set = RuntimeToolSet(schemas=[dict(type='function', function=dict(name=n, parameters=dict(type='object', properties={}))) for n in names],
            executors={n:(lambda a,n=n:self.dispatch(n,a)) for n in names})
        seen = []
        def call(messages, tools, **kw):
            seen.append((copy.deepcopy(messages), copy.deepcopy(tools)))
            raw = self.empty_report()
            raw['facts'] = [dict(fact_id='f', dimension='diagnosis', record_refs=[dict(source_ref='record-diagnosis-0')])]
            return dict(content=json.dumps(raw))
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp); input_dir = root/'input'; input_dir.mkdir()
            cfg = SimpleNamespace(sandbox_image='test', sandbox_timeout_seconds=120,
                storage_root=str(root), sandbox_staged_dir=root, execution_budget_shadow_enabled=False)
            stack.enter_context(patch.object(runtime, 'get_settings', return_value=cfg))
            stack.enter_context(patch.object(runtime, 'stage_input_files', return_value=input_dir))
            stack.enter_context(patch.object(runtime, 'cleanup_staged_dir'))
            stack.enter_context(patch.object(runtime, '_persist_artifacts', side_effect=lambda _,__,a:a))
            stack.enter_context(patch.object(runtime, '_build_tool_runtime_tool_set', return_value=tool_set))
            stack.enter_context(patch('app.services.sandbox_backend_adapter.create_sandbox_session', return_value=_FakeToolRuntimeSession()))
            stack.enter_context(patch('app.services.material_blocks.runtime.run_record_agent', side_effect=AssertionError('old report agent')))
            stack.enter_context(patch.object(tasks, '_call_llm_with_tools', side_effect=call))
            ctx = replace(RunToolContext.from_run(run_id='run', user_id='owner', is_admin=True), encounter_context=self.context)
            result = runtime.run_tool_runtime_agent(run_id='run', system_prompt='检查病历', user_input='check',
                bound_files=[], agent_policy={'max_steps':5}, run_tool_context=ctx,
                version_meta=dict(skill_version_id='new', runtime_mode='deep_agent', runtime_adapter='deep_agent',
                    execution_protocol='tool_runtime_v1', input_schema=INPUT,
                    skill_config_json={'record_reading_contract':CONTRACT, 'material_plan':plan([declaration('record.diagnoses')])}))
        self.assertEqual(result['status'], 'success', result)
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0][1])
        self.assertTrue(result['patient_record_report_active'])
        self.assertIn('result_submission', result['trace'])
        self.assertEqual(result['output_object']['material_coverage']['pending_count'], 0)

    # First-packet unread objects: the packet names their exact read arguments.
    def pending_reader(self, count, max_chars=3000, shared=1):
        self.add_rows('diagnosis', count)
        for n, row in enumerate(self.rows['diagnosis']):
            # `shared` objects per unit: one read delivers all of them.
            location = dict(page_no=n//shared+1, unit_id=f'unit{n//shared}')
            row['sources'][0].update(location)
            self.sources[f'record-diagnosis-{n}'].update(location)
        return self.make(plan([declaration('record.diagnoses', max_chars=max_chars)]))

    def test_pending_reads_list_exact_read_arguments_of_unread_objects(self):
        from app.services.material_blocks.skill_input import PENDING_READS_INSTRUCTION
        reader = self.pending_reader(12)
        coverage = reader.materials[0]['coverage']
        self.assertGreater(coverage['pending_count'], 0)
        unread = [o for o in reader.preparation.enumerated_objects.values()
                  if not reader._object_delivered(o, self._probe(reader))]
        expected = [{k:o['locations'][0][k] for k in ('page_no','unit_id')} for o in unread]
        self.assertEqual(coverage['pending_reads'], expected)
        self.assertNotIn('pending_reads_more', coverage)
        delivered = {i['fact_id'] for i in reader.materials[0]['items']}
        self.assertFalse({f"unit{o['object_id'].split('object')[-1]}" for o in reader.preparation.enumerated_objects.values()
                          if o['object_id'] in delivered} & {r['unit_id'] for r in coverage['pending_reads']})
        message = json.loads(reader.message()['content'])
        self.assertTrue(message['instruction'].endswith(PENDING_READS_INSTRUCTION))
        self.assertEqual(message['prepared_materials'][0]['coverage']['pending_reads'], expected)

    def _probe(self, reader):
        from app.services.material_blocks.assembly import DeliverySet
        probe = DeliverySet(reader.context); probe.skill_defined_scope = True
        for material in reader.materials: probe.receive('material', material)
        return probe

    def test_pending_reads_deduplicate_shared_locations_and_cap_at_limit(self):
        from app.services.material_blocks.skill_input import PENDING_READS_LIMIT
        reader = self.pending_reader(90, shared=2)
        coverage = reader.materials[0]['coverage']
        reads = coverage['pending_reads']
        self.assertEqual(len(reads), PENDING_READS_LIMIT)
        self.assertEqual(len({json.dumps(r, sort_keys=True) for r in reads}), len(reads))
        probe = self._probe(reader)
        units = {o['locations'][0]['unit_id'] for o in reader.preparation.enumerated_objects.values()
                 if not reader._object_delivered(o, probe)}
        self.assertGreater(coverage['pending_count'], len(units))  # two objects per unit
        self.assertEqual(coverage['pending_reads_more'], len(units) - PENDING_READS_LIMIT)

    def test_reading_listed_arguments_delivers_pending_objects(self):
        reader = self.pending_reader(16, shared=2)
        reads = reader.materials[0]['coverage']['pending_reads']
        self.assertNotIn('pending_reads_more', reader.materials[0]['coverage'])
        reader.input_sent([reader.message()])
        self.assertGreater(reader.finish(self.empty_report())['output_object']['material_coverage']['pending_count'], 0)
        for args in reads:
            _, message = self.sent_tool(reader, 'patient_record_read_original', dict(args))
            reader.input_sent([message])
        result = reader.finish(self.empty_report())['output_object']['material_coverage']
        self.assertEqual((result['expected_count'], result['pending_count']), (16, 0))
        # Read arguments are navigation; the report keeps only counts.
        for block in result['blocks']:
            for key in ('coverage', 'prefetch_coverage'):
                self.assertNotIn('pending_reads', block[key])

    def test_no_pending_objects_keep_original_packet_and_instruction(self):
        from app.services.material_blocks.skill_input import FAST_INSTRUCTION
        reader = self.pending_reader(2)
        coverage = reader.materials[0]['coverage']
        self.assertEqual(set(coverage), {'expected_count', 'delivered_count', 'pending_count'})
        self.assertEqual(coverage['pending_count'], 0)
        self.assertEqual(json.loads(reader.message()['content'])['instruction'], FAST_INSTRUCTION)

    # field_not_found is "not recorded" only once its search scope is delivered.
    def add_basics(self, fields=(('年龄','60岁'),('性别','男'),('过敏史','否认'))):
        for n, (name, value) in enumerate(fields):
            text, ref = f'{name}：{value}', f'record-basic-{n}'
            self.sources[ref] = dict(self.source, source_ref=ref, page_no=1, unit_id=f'b{n}', excerpt=text,
                start=0, end=len(text), unit_length=len(text), content_hash=digest(text))
            self.rows['basic_info'].append(dict(fact_id=f'basic{n}', quality='ok', fields=dict(name=name, value=value),
                sources=[dict(page_no=1, unit_id=f'b{n}', start=0, end=len(text))]))

    def issue_report(self, reader):
        draft = self.empty_report()
        fid = reader.materials[0]['items'][0]['fact_id']
        draft['facts'] = [dict(fact_id=fid)]
        draft['issues'] = [dict(problem='请核对 {fact:%s}' % fid, trigger='{fact:%s}' % fid, reasoning='见原文',
            recommendation='请药师审核', fact_ids=[fid], basis_refs=[])]
        return draft

    def absent_weight_gaps(self, report):
        return [g for g in report['gaps'] if g['code'] == 'record_evidence_missing' and '病历未记录体重' in g.get('detail', '')]

    def test_absent_field_with_delivered_scope_completes_and_keeps_manual_gap(self):
        self.add_basics()
        reader = self.make(plan([declaration('record.basics')]))
        self.assertIn(dict(code='field_not_found', field='体重'), reader.materials[0]['gaps'])
        reader.input_sent([reader.message()])
        result = reader.finish(self.issue_report(reader))
        report = result['output_object']
        self.assertEqual((result['status'], report['analysis_completion']), ('success', 'completed'), result['audit'])
        gap, = self.absent_weight_gaps(report)
        self.assertIn('依赖该字段的判断需人工', gap['detail'])
        self.assertIn('信息缺口：' + gap['detail'], result['output'])
        self.assertIn(dict(code='field_not_found', field='体重'), report['material_coverage']['blocks'][0]['gaps'])
        # A weight-based calculation cannot be produced from a weight the record lacks.
        source = self.sources['record-basic-0']
        calc = reader.calculate(dict(operation='multiply', output_unit='mg', inputs=[dict(source_ref=source['source_ref'],
            subrange=dict(start=0, end=source['end']), value='60', unit='kg')]))
        self.assertEqual(calc['status'], 'missing')

    def test_question_absent_field_with_undelivered_scope_keeps_material_audit(self):
        self.add_basics()
        reader = self.make(plan([declaration('record.basics')]))
        material = reader.materials[0]
        material['items'] = material['items'][:2]
        kept = {r['source_ref'] for i in material['items'] for r in i['record_refs']}
        material['originals'] = [o for o in material['originals'] if o['source']['source_ref'] in kept]
        reader.input_sent([reader.message()])
        report = reader.finish(self.issue_report(reader))['output_object']
        self.assertEqual(report['analysis_completion'], 'completed')
        self.assertGreater(report['material_coverage']['pending_count'], 0)
        self.assertFalse(self.absent_weight_gaps(report))

    def test_question_absent_field_without_objects_keeps_material_audit(self):
        self.add_rows('diagnosis', 1)
        reader = self.make(plan([declaration('record.diagnoses'), declaration('record.basics')]))
        self.assertTrue(any(g['code'] == 'field_not_found' for g in reader.materials[1]['gaps']))
        reader.input_sent([reader.message()])
        report = reader.finish(self.issue_report(reader))['output_object']
        self.assertEqual(report['analysis_completion'], 'completed')
        self.assertFalse(self.absent_weight_gaps(report))

    def test_settled_absence_leaves_other_incomplete_conditions(self):
        self.add_basics()
        self.add_rows('diagnosis', 2)
        reader = self.make(plan([declaration('record.basics'), declaration('record.diagnoses')]))
        diagnoses = reader.materials[1]
        diagnoses['items'] = diagnoses['items'][:1]
        kept = {r['source_ref'] for i in diagnoses['items'] for r in i['record_refs']}
        diagnoses['originals'] = [o for o in diagnoses['originals'] if o['source']['source_ref'] in kept]
        reader.input_sent([reader.message()])
        undelivered = reader.finish(self.issue_report(reader))['output_object']
        self.assertEqual(undelivered['analysis_completion'], 'completed')
        self.assertTrue(self.absent_weight_gaps(undelivered))  # the gap itself is still named
        delivered = self.make(plan([declaration('record.basics')]))
        delivered.input_sent([delivered.message()])
        for stop in ('time_cap', 'cumulative_input_cap'):
            report = delivered.finish(self.issue_report(delivered), bounded=True, stop_reason=stop)['output_object']
            self.assertEqual(report['analysis_completion'], 'not_completed')
        delivered.preparation.enumeration_complete['record.basics'] = False
        self.assertEqual(delivered.finish(self.issue_report(delivered))['output_object']['analysis_completion'], 'completed')

    def test_model_admitted_coverage_gap_downgrades_even_when_material_is_delivered(self):
        self.add_basics()
        reader = self.make(plan([declaration('record.basics')]))
        reader.input_sent([reader.message()])
        draft = self.issue_report(reader)
        draft['gaps'] = [dict(code='coverage_incomplete', fact_ids=[], detail='合成任务的后两项尚未检查')]
        result = reader.finish(draft)
        report = result['output_object']
        self.assertEqual(report['material_coverage']['pending_count'], 0)
        self.assertEqual(report['analysis_completion'], 'partial')
        from app.services.check_result_completion import derive
        completion = derive(report, status=result['status'])
        # The sealed report still says partial; the page lists it for a person instead of calling the run unfinished.
        self.assertNotEqual(completion['state'], 'incomplete')
        self.assertTrue(any(item['label'] == '还缺' and '后两项' in item['reason'] for item in completion['manual']))



class RecordSkillInputPG(unittest.TestCase):
    from tests.unit.test_skill_run_patient_record_result import PatientReportSavingPG as _base
    setUpClass = classmethod(_base.setUpClass.__func__)
    tearDownClass = classmethod(_base.tearDownClass.__func__)
    connection = _base.connection
    client = _base.client
    upload = _base.upload
    encounter = _base.encounter
    readable = _base.readable
    setUp = _base.setUp
    raw = _base.raw
    launch = _base.launch

    def install_original(self, conn):
        parse_id = conn.execute('SELECT parse_run_id FROM encounter_versions WHERE version_id=%s', (self.vid,)).fetchone()['parse_run_id']
        conn.execute("UPDATE document_parse_pages SET quality_grade='needs_review' WHERE parse_run_id=%s AND page_no=1", (parse_id,))
        conn.execute('''INSERT INTO document_content_units(parse_run_id,unit_id,page_no,order_index,unit_type,full_text,
            table_ref_json,coordinates_json,quality_json,usage_restrictions_json,source_json,content_json)
            VALUES(%s,'1:blocks:0',1,0,'paragraph','合成病历原文：用药信息待核对。','{}','{}','{}','[]',
                '{"collection":"blocks","method":"text_layer","index":0}','{}')''', (parse_id,))

    def test_real_pg_receipt_delivery_and_common_exit_persist_without_report_agent(self):
        from app.services import deep_agent_tool_runtime_service as runtime, general_task_service as tasks, skill_run_service as streams
        from app.services.patient_record_run_context import start_run_context
        from app.services.tool_runtime.run_tool_context import RunToolContext
        self.version['skill_config_json'] = json.dumps({'record_reading_contract':CONTRACT,
            'material_plan':plan([declaration('record.original_pages', {'pages':[1]})])})
        with self.connection() as conn:
            self.install_original(conn)
            run_id = self.launch(conn, False)
            conn.execute("UPDATE general_runs SET status='running',started_at=NOW() WHERE run_id=%s", (run_id,))
            context, _, _ = start_run_context(conn, run_id)
            seen = []
            def call(messages, tools, **kw):
                seen.append(copy.deepcopy(messages))
                if len(seen) == 1:
                    return dict(content='', tool_calls=[dict(id='read_original', type='function',
                        function=dict(name='patient_record_read_original', arguments=json.dumps({'page_no':1})))])
                source = json.loads(messages[-1]['content'])['items'][0]['source']
                return dict(content=json.dumps(dict(encounter_ref={k:context[k] for k in ('encounter_id','version_id')},
                    facts=[dict(fact_id='pg_fact', dimension='other', record_refs=[dict(source_ref=source['source_ref'])])],
                    issues=[], notes=[], ledger=[], gaps=[])))
            with patch.object(tasks, '_call_llm_with_tools', side_effect=call), \
                 patch('app.services.material_blocks.runtime.run_record_agent', side_effect=AssertionError('old report agent')):
                result = runtime.run_tool_runtime_agent(run_id=run_id, system_prompt='核对原文', user_input='分析',
                    bound_files=[], agent_policy={'max_steps':3}, version_meta=self.version, host_conn=conn,
                    run_tool_context=RunToolContext.from_run(run_id=run_id, user_id=self.owner, encounter_context=context))
            self.assertEqual(result['status'], 'success', result)
            self.assertEqual(len(seen), 2)
            self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')
            self.assertTrue(any(s.get('step') == 'material_model_delivery' for s in result['trace']['steps']))
            self.assertEqual(result['output_object']['material_coverage']['pending_count'], 0)
            conn.commit()
        with patch.object(streams, 'get_conn', self.connection):
            streams._update_run_success(run_id, result, runtime_mode='deep_agent')
        with self.connection() as conn:
            row = conn.execute('SELECT output_object_json,agent_trace_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            saved = json.loads(row['output_object_json'])
            self.assertEqual(saved['material_coverage'], result['output_object']['material_coverage'])
            self.assertIn('result_submission', json.dumps(json.loads(row['agent_trace_json'])))

    def test_real_pg_cross_run_source_cannot_be_delivered_in_new_reader(self):
        from app.services.patient_record_run_context import start_run_context
        from app.services.tool_runtime.patient_record_tool_catalog import execute_general_tool, deep_agent_schema, CATALOG
        with self.connection() as conn:
            self.install_original(conn)
            first = self.launch(conn, False)
            context, _, _ = start_run_context(conn, first)
            source = execute_general_tool(conn, first, 'patient_record_read_original', {'page_no':1})['items'][0]['source']['source_ref']
            original = execute_general_tool(conn, first, 'patient_record_read_original', {'source_ref':source})['items'][0]
            # A whole unit needs no unit_length; it is stated only for partial ranges.
            self.assertEqual((original['source']['start'], original['source']['end']), (0, len(original['text'])))
            self.assertNotIn('unit_length', original['source'])
            other = self.launch(conn, False)
            other_context, _, _ = start_run_context(conn, other)
            names = ('patient_record_read_original','patient_record_list_records')
            tool_set = RuntimeToolSet(schemas=[deep_agent_schema(CATALOG[n]) for n in names],
                executors={n:(lambda args,n=n:ToolDispatchResult(dict(ok=True, **execute_general_tool(conn, other, n, args)))) for n in names})
            reader = RecordSkillInput(conn=conn, run_id=other, context=other_context,
                version=dict(input_schema=INPUT, skill_config_json={'record_reading_contract':CONTRACT,
                    'material_plan':plan([declaration('record.original_pages', {'pages':[1]})])}),
                tool_set=tool_set, registry=None, loop_budget=ToolLoopBudget(SimpleNamespace()), prompt='检查', user_input='分析')
            # Another run's reference is a model argument error, as in the bound reader:
            # returned for correction, and its original is never delivered.
            refused = reader.dispatch('patient_record_read_original', {'source_ref':source}).payload
            self.assertEqual((refused['ok'], refused['error_code']), (False, 'record_tool_arguments_invalid'))
            self.assertFalse(reader.delivery.ranges)


class RecordAbsenceCompletionTests(unittest.TestCase):
    """Exact final absence statements joined to existing actual-delivery owners."""
    setUp = RecordSkillInputTests.setUp
    dispatch = RecordSkillInputTests.dispatch
    make = RecordSkillInputTests.make
    add_rows = RecordSkillInputTests.add_rows
    add_basics = RecordSkillInputTests.add_basics
    empty_report = RecordSkillInputTests.empty_report
    OBJECTS = ('用药对象甲', '收费对象甲', '检验对象甲')

    def search_receipt(self, reader, word, scope=None, *, sent=True, changes=None, rewrite=False):
        payload = dict(ok=True, **{k:self.context[k] for k in
            ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')},
            status='complete', has_more=False, total=0, items=[],
            search_scope=scope or dict(kind='whole_record', document_types=[], record_document_ids=[]))
        payload.update(changes or {})
        reader.returned('patient_record_search', payload, dict(keywords=[word]))
        if sent:
            actual = copy.deepcopy(payload)
            if rewrite: actual['total'] = 1
            reader.input_sent([dict(role='tool', content=json.dumps(actual, ensure_ascii=False))])
        return payload

    def absence_result(self, reader, text=None, *, ids=None, **kwargs):
        draft = self.empty_report()
        if text is not None:
            draft['notes'] = [dict(text=text, fact_ids=ids or [])]
        return reader.finish(draft, **kwargs)

    def assert_delivery(self, result, accepted):
        from app.services.check_result_completion import derive
        report = result['output_object']
        self.assertEqual(report['material_coverage']['interrupted'], not accepted, result['audit'])
        self.assertEqual(report['analysis_completion'], 'completed' if accepted else 'not_completed')
        self.assertEqual(derive(report, status=result['status'])['state'], 'complete' if accepted else 'incomplete')
        self.assertEqual(any('尚未形成有已交付病历原文' in g.get('detail', '')
            for g in report['gaps']), not accepted)

    def field_reader(self, word, *, names=True, duplicate=False, sent=True, no_plan=False):
        self.add_basics(fields=(('已提供字段', '合成值'),))
        params = dict(names=[word, '已提供字段']) if names else {}
        declarations = [declaration('record.basics', params)]
        if duplicate:
            declarations.append(declaration('record.basics', dict(names=['另一字段']), key='other'))
        reader = self.make(plan(declarations))
        if no_plan:
            # Exercise actual constructor default-plan injection, not a hand-set flag.
            tool_set = RuntimeToolSet(schemas=[dict(type='function', function=dict(name=n,
                parameters=dict(type='object', properties={}))) for n in
                ('patient_record_medication_list','patient_record_list_records','patient_record_read_original','search_skill_kb')],
                executors={n:(lambda args,n=n:self.dispatch(n,args)) for n in
                ('patient_record_medication_list','patient_record_list_records','patient_record_read_original','search_skill_kb')})
            reader = RecordSkillInput(conn=None, run_id='run', context=self.context,
                version=dict(input_schema=INPUT, skill_config_json=dict(record_reading_contract=CONTRACT)),
                tool_set=tool_set, registry=self.registry, loop_budget=ToolLoopBudget(SimpleNamespace()),
                prompt='system', user_input='check')
        if sent: reader.input_sent([reader.message()])
        return reader

    @staticmethod
    def field_statement(word):
        from app.services.material_blocks.registry import BLOCKS
        return f'在已声明的“{BLOCKS["record.basics"].label}”材料范围内，未记载“{word}”。'

    def test_exact_complete_sent_search_same_scope_is_a_valid_empty_result(self):
        scopes = [
            (dict(kind='whole_record', document_types=[], record_document_ids=[]), '整份病历'),
            (dict(kind='documents', document_types=['文书类型甲'], record_document_ids=[]), '文书类型“文书类型甲”'),
            (dict(kind='documents', document_types=[], record_document_ids=['doc-1']), '文书“doc-1”'),
            (dict(kind='documents', document_types=['文书类型甲'], record_document_ids=['doc-1']), '文书类型“文书类型甲”且文书“doc-1”')]
        for word in self.OBJECTS:
            for scope, label in scopes:
                with self.subTest(word=word, scope=scope):
                    reader = self.make()
                    self.search_receipt(reader, word, scope)
                    result = self.absence_result(reader, f'在{label}范围内，未检索到“{word}”的记录。')
                    self.assertFalse(result['output_object']['facts'])
                    self.assertFalse(result['output_object']['issues'])
                    report = result['output_object']
                    self.assertEqual(report['analysis_completion'], 'completed')
                    self.assertEqual(report['material_coverage']['original_read_count'], 0)
                    self.assertFalse(any('尚未形成有已交付病历原文' in g.get('detail', '') for g in report['gaps']))
                    self.assert_delivery(result, True)

    def test_only_complete_final_statement_can_use_a_search_receipt(self):
        for word in self.OBJECTS:
            statements = [None, '', '已完成检查。', '未发现问题。', f'检索{word}，仅命中普通记录。',
                f'未见{word}明显异常。', f'患者未使用{word}。', f'整份病历不存在{word}。',
                f'在整份病历范围内，未检索到“{word}”的记录。但未完成检查。',
                f'在整份病历范围内，未检索到“{word[:-1]}”的记录。',
                f'在整份病历范围内，未检索到“{word}及另一对象”的记录。']
            for statement in statements:
                with self.subTest(word=word, statement=statement):
                    reader = self.make(); self.search_receipt(reader, word)
                    self.assert_delivery(self.absence_result(reader, statement), False)

    def test_sent_receipt_is_required_and_failed_or_incomplete_search_cannot_qualify(self):
        changes = [dict(ok=False), dict(status='partial'), dict(has_more=True),
            dict(unsearched_pages=[1]), dict(total=1), dict(items=[dict(snippet='导航命中')]),
            dict(general_run_id='other'), dict(encounter_id='other'), dict(version_id='other'), dict(parse_run_id='other')]
        for word in self.OBJECTS:
            text = f'在整份病历范围内，未检索到“{word}”的记录。'
            for changed in changes:
                with self.subTest(word=word, changes=changed):
                    reader = self.make(); self.search_receipt(reader, word, changes=changed)
                    self.assert_delivery(self.absence_result(reader, text), False)
            for sent, rewrite in ((False, False), (True, True)):
                with self.subTest(word=word, sent=sent, rewrite=rewrite):
                    reader = self.make(); self.search_receipt(reader, word, sent=sent, rewrite=rewrite)
                    self.assert_delivery(self.absence_result(reader, text), False)

    def test_search_scope_cannot_expand_or_join_multiple_receipts(self):
        for word in self.OBJECTS:
            combined = dict(kind='documents', document_types=['文书类型甲'], record_document_ids=['doc-1'])
            for statement in (f'在整份病历范围内，未检索到“{word}”的记录。',
                    f'在文书类型“文书类型甲”范围内，未检索到“{word}”的记录。',
                    f'在文书“doc-2”范围内，未检索到“{word}”的记录。'):
                with self.subTest(word=word, statement=statement):
                    reader = self.make(); self.search_receipt(reader, word, combined)
                    self.assert_delivery(self.absence_result(reader, statement), False)
            reader = self.make()
            for doc in ('doc-1','doc-2'):
                self.search_receipt(reader, word, dict(kind='documents', document_types=[], record_document_ids=[doc]))
            self.assert_delivery(self.absence_result(reader,
                f'在文书“doc-1”、“doc-2”范围内，未检索到“{word}”的记录。'), False)

    def test_unresolved_or_rejected_note_cannot_independently_use_absence(self):
        for word in self.OBJECTS:
            reader = self.make(); self.search_receipt(reader, word)
            for text in (f'检索{word}，未见记录。', f'在整份病历范围内，未检索到“{word}”的记录。'):
                with self.subTest(word=word, text=text):
                    self.assert_delivery(self.absence_result(reader, text, ids=['missing_fact']), False)
            draft = self.empty_report()
            draft['notes'] = [dict(text=f'在整份病历范围内，未检索到“{word}”的记录。', extra='invalid')]
            checked = reader.finish(draft)
            self.assertTrue(checked['audit']['note_rejections'])
            self.assert_delivery(checked, False)

    def test_explicit_declared_field_settled_and_sent_with_final_note_qualifies(self):
        for word in self.OBJECTS:
            with self.subTest(word=word):
                reader = self.field_reader(word)
                material = reader.materials[0]
                self.assertIn(dict(code='field_not_found', field=word), material['gaps'])
                self.assertTrue(reader.delivery.ranges, 'declared scope originals really reached input_sent')
                self.assertFalse(reader.delivery.search_mentions.receipts)
                result = self.absence_result(reader, self.field_statement(word))
                coverage = result['output_object']['material_coverage']['objects']
                self.assertTrue(coverage)
                self.assertTrue(all(o['delivery_status'] == 'delivered' for o in coverage))
                self.assertTrue(reader._absence_settled(material, coverage))
                self.assertFalse(result['output_object']['facts'])
                self.assertFalse(result['output_object']['issues'])
                self.assert_delivery(result, True)

    def test_settled_host_gap_or_saved_finding_without_final_statement_is_not_submission(self):
        for word in self.OBJECTS:
            reader = self.field_reader(word)
            for note in (None, '已完成检查。'):
                with self.subTest(word=word, note=note):
                    self.assert_delivery(self.absence_result(reader, note), False)
            reader = self.make(findings_enabled=True)
            self.search_receipt(reader, word)
            reader.searched = [word]
            self.assertTrue(reader.record_finding(dict(label=word,status='not_found'))['ok'])
            self.assert_delivery(self.absence_result(reader), False)

    def test_default_fields_or_ambiguous_material_declarations_do_not_qualify(self):
        for options, word in ((dict(names=False), '体重'), (dict(no_plan=True), '体重'),
                (dict(duplicate=True), '字段甲')):
            with self.subTest(options=options):
                reader = self.field_reader(word, **options)
                result = self.absence_result(reader, self.field_statement(word))
                if options.get('no_plan'):
                    # The actual default currently declares a medication ledger;
                    # its independent coverage contract remains unchanged.
                    from app.services.check_result_completion import derive
                    self.assertFalse(reader._submitted_absence(result['output_object'], []))
                    self.assertNotEqual(derive(result['output_object'],status='success')['state'], 'complete')
                else:
                    self.assert_delivery(result, False)

    def test_field_owner_requires_actual_delivery_enumeration_and_matching_material(self):
        for mutation in ('unsent', 'partial_delivery', 'enumeration', 'projection', 'material_id', 'field', 'unresolved'):
            with self.subTest(mutation=mutation):
                reader = self.field_reader('字段甲', sent=mutation != 'unsent')
                if mutation == 'partial_delivery': reader.delivery.ranges.clear()
                elif mutation == 'enumeration': reader.preparation.enumeration_complete['record.basics'] = False
                elif mutation == 'projection': reader.materials[0]['gaps'].append(dict(code='projection_partial'))
                elif mutation == 'material_id': reader.materials[0]['delivery']['material_id'] = 'not-the-declared-material'
                elif mutation == 'field':
                    reader.materials[0]['gaps'] = [g for g in reader.materials[0]['gaps'] if g.get('field') != '字段甲']
                self.assert_delivery(self.absence_result(reader, self.field_statement('字段甲'),
                    ids=['missing_fact'] if mutation == 'unresolved' else None), False)

    def test_unusable_absence_note_does_not_discard_a_valid_first_packet_fact(self):
        self.add_rows('diagnosis', 1)
        reader = self.make(); reader.input_sent([reader.message()])
        draft = self.empty_report()
        draft['facts'] = [dict(fact_id='valid',dimension='other',record_refs=[dict(source_ref='record-diagnosis-0')])]
        draft['notes'] = [dict(text='未发现问题。', fact_ids=['missing_fact'])]
        result = reader.finish(draft)
        self.assertEqual(len(result['output_object']['facts']),1)
        self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'],'verified')
        self.assertFalse(result.get('repair_required'))
        self.assert_delivery(result,True)

    def test_valid_absence_never_clears_an_independent_budget_interruption_or_model_gap(self):
        for word in self.OBJECTS:
            reader = self.make(); self.search_receipt(reader,word)
            text = f'在整份病历范围内，未检索到“{word}”的记录。'
            result = self.absence_result(reader,text,bounded=True,stop_reason='cumulative_input_cap')
            self.assertTrue(result['output_object']['material_coverage']['interrupted'])
            self.assertNotIn('尚未形成有已交付病历原文', result['output'])
            draft = self.empty_report(); draft['notes']=[dict(text=text)]
            draft['gaps']=[dict(code='coverage_incomplete',detail='其他声明范围尚未核查')]
            result = reader.finish(draft)
            from app.services.check_result_completion import derive, record_no_usable_result
            completion = derive(result['output_object'],status='success')
            self.assertTrue(any('其他声明范围尚未核查' in item['reason'] for item in completion['manual']))
            self.assertFalse(record_no_usable_result(result['output_object']))

    def test_kb_only_really_sent_content_cannot_be_record_task_evidence(self):
        for word in self.OBJECTS:
            for statement in (f'在整份病历范围内，未检索到“{word}”的记录。', '已完成检查，未发现问题。'):
                with self.subTest(word=word, statement=statement):
                    reader = self.make()
                    content = word + '：合成知识资料，不能证明病历记载。'
                    receipt = self.registry.mint(document_id='synthetic-kb', document_name='合成知识',
                        chunk_id='synthetic-chunk', page_no=1, parse_run_id='synthetic-kp',
                        projection_id='synthetic-projection', excerpt=content,
                        runtime_owner='tool_runtime', usage='citation', origin_run_id='run',
                        channel='search_skill_kb')
                    payload = dict(ok=True, results=[dict(source_ref=receipt.source_ref, content=content)])
                    reader.returned('search_skill_kb', payload, dict(query=word))
                    self.assertFalse(reader.delivery.kb_content)
                    reader.input_sent([dict(role='tool', content=json.dumps(payload, ensure_ascii=False))])
                    self.assertEqual(reader.delivery.kb_content[receipt.source_ref], content)
                    self.assertTrue(any(s.get('step') == 'material_supplement_delivery'
                        and s.get('tool') == 'search_skill_kb' for s in reader.steps))
                    self.assertFalse(reader.delivery.ranges)
                    self.assertFalse(reader.delivery.facts)
                    self.assertFalse(reader.delivery.search_mentions.receipts)
                    result = self.absence_result(reader, statement)
                    self.assertFalse(result['output_object']['facts'])
                    self.assertFalse(result['output_object']['issues'])
                    self.assert_delivery(result, False)

    def test_navigation_only_really_sent_directory_cannot_be_record_task_evidence(self):
        for word in self.OBJECTS:
            for statement in (f'在整份病历范围内，未检索到“{word}”的记录。', '已完成检查，未发现问题。'):
                with self.subTest(word=word, statement=statement):
                    reader = self.make()
                    payload = dict(ok=True, **{k:self.context[k] for k in
                        ('general_run_id','encounter_id','version_id','parse_run_id')},
                        directory=dict(items=[dict(document_id='synthetic-doc', title=word+'目录')]),
                        citation_eligible=False, status='complete')
                    reader.returned('patient_record_overview', payload)
                    self.assertFalse(reader.sent_hashes)
                    reader.input_sent([dict(role='tool', content=json.dumps(payload, ensure_ascii=False))])
                    self.assertTrue(reader.sent_hashes)
                    delivery = [s for s in reader.steps if s.get('step') == 'material_supplement_delivery'
                        and s.get('tool') == 'patient_record_overview']
                    self.assertEqual(len(delivery), 1)
                    self.assertEqual(delivery[0]['record_ranges'], [])
                    self.assertFalse(reader.delivery.ranges)
                    self.assertFalse(reader.delivery.facts)
                    self.assertFalse(reader.delivery.search_mentions.receipts)
                    result = self.absence_result(reader, statement)
                    self.assertFalse(result['output_object']['facts'])
                    self.assertFalse(result['output_object']['issues'])
                    self.assert_delivery(result, False)

    def test_field_material_version_must_match_its_frozen_declaration(self):
        for word in self.OBJECTS:
            with self.subTest(word=word):
                reader = self.field_reader(word)
                self.assertTrue(reader.delivery.ranges)
                material = reader.materials[0]
                self.assertIn(dict(code='field_not_found', field=word), material['gaps'])
                material['block_version'] += 1
                self.assert_delivery(self.absence_result(reader, self.field_statement(word)), False)

    def test_one_sent_search_receipt_with_multiple_scope_values_stays_unsupported(self):
        scopes = [
            (dict(kind='documents', document_types=['类型甲','类型乙'], record_document_ids=[]),
                '文书类型“类型甲”、“类型乙”'),
            (dict(kind='documents', document_types=[], record_document_ids=['doc-1','doc-2']),
                '文书“doc-1”、“doc-2”'),
            (dict(kind='documents', document_types=['类型甲','类型乙'], record_document_ids=['doc-1','doc-2']),
                '文书类型“类型甲”、“类型乙”且文书“doc-1”、“doc-2”')]
        for word in self.OBJECTS:
            for scope, label in scopes:
                with self.subTest(word=word, scope=scope):
                    reader = self.make(); self.search_receipt(reader, word, scope)
                    self.assertEqual(len(reader.delivery.search_mentions.receipts), 1)
                    self.assertEqual(reader.delivery.search_mentions.receipts[0]['search_scope'], scope)
                    self.assert_delivery(self.absence_result(reader,
                        f'在{label}范围内，未检索到“{word}”的记录。'), False)
