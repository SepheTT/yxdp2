"""0.3.9 synthetic replay: no real model, patient snapshot or live DB mutation."""
from tests.support import test_env  # noqa: F401
import asyncio
import copy
import json
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
import jsonschema
from app.services import patient_record_result_contract as gate
from app.services.material_blocks import medication_lookup as lookup
from app.services.material_blocks.run_budget import RunBudget
from app.services.material_blocks.assembly import DeliverySet
from app.services.skill_stream_keepalive import with_keepalive
from tests.unit import test_patient_record_material_blocks as fixtures


class DimensionFollowupTests(unittest.TestCase):
    def setUp(self):
        self.runtime = fixtures.RuntimeTests(); self.runtime.setUp(); self.addCleanup(self.runtime.doCleanups)
        self.runtime.meta['skill_config_json']['material_plan']['medication_kb_lookup'] = True
        self.draft = copy.deepcopy(self.runtime.draft)
        self.draft['ledger'] = [dict(entry_id='m1', dimensions=dict(route=dict(verdict='checked',reason='已核对途径')))]

    def replay(self, draft=None):
        return self.runtime.run_agent(lambda *a, **kw:self.runtime.response(self.draft if draft is None else draft))

    def test_sparse_dimensions_summarise_and_fill_omissions(self):
        result, steps = self.replay()
        self.assertEqual(result['status'],'success',result.get('audit'))
        row = result['output_object']['ledger'][0]
        self.assertEqual(row['verdict'],'partial_checked')
        self.assertEqual(len(row['dimensions']),10)
        self.assertIn('模型未判断',row['dimensions']['dose']['reason'])
        self.assertEqual([s['phase'] for s in steps if s['step']=='material_json_format'],['report'])
        budget=next(s for s in steps if s['step']=='material_run_budget')
        self.assertEqual(budget['host_kb_queries'],1)
        self.assertEqual(budget['outer_attempts'],1)

    def test_omitted_drug_is_fully_unchecked(self):
        self.draft['ledger']=[]
        r,_=self.replay(); row=r['output_object']['ledger'][0]
        self.assertEqual(row['verdict'],'not_checked')
        self.assertTrue(all(d['reason']=='模型未判断' for d in row['dimensions'].values()))

    def test_diagnostic_path_rule_and_no_patient_values(self):
        rows=[dict(entry_id='m1', dimensions=dict(dose=dict(verdict='checked',unexpected='PRIVATE')))]
        errors=gate.ledger_shape_diagnostics(rows)
        self.assertIn(dict(path='ledger[0].dimensions.dose.reason',rule='required_field_missing'),errors)
        self.assertTrue(any(e['rule']=='additional_field_forbidden' for e in errors))
        self.assertNotIn('PRIVATE',json.dumps(errors)); self.assertNotIn('unexpected',json.dumps(errors))
        errors=gate.ledger_shape_diagnostics([dict(entry_id='m1',dimensions={'PRIVATE':{}})])
        self.assertEqual(errors,[dict(path='ledger[0].dimensions.<unknown_key[0]>',rule='unknown_dimension')])

    def test_shape_repair_receives_precise_error_and_passes(self):
        broken=copy.deepcopy(self.draft); broken['ledger'][0]['dimensions']['route'].pop('reason')
        calls=[]
        def model(messages,*a,**kw):
            calls.append(messages)
            return self.runtime.response(broken if len(calls)==1 else self.draft)
        r,steps=self.runtime.run_agent(model)
        self.assertEqual(r['status'],'success')
        diagnostic=dict(path='ledger[0].dimensions.route.reason',rule='required_field_missing')
        self.assertIn(diagnostic,[s for s in steps if s['step']=='material_draft_check'][0]['ledger_diagnostics'])
        self.assertEqual(len(calls),1)
        self.assertIn('模型未说明',r['output_object']['ledger'][0]['dimensions']['route']['reason'])

    def test_bad_enum_has_precise_repair_path(self):
        broken=copy.deepcopy(self.draft);broken['ledger'][0]['dimensions']['route']['verdict']='invalid'
        responses=iter([self.runtime.response(broken),self.runtime.response(self.draft)])
        r,steps=self.runtime.run_agent(lambda *a,**kw:next(responses))
        self.assertEqual(r['output_object']['ledger'][0]['dimensions']['route']['verdict'],'not_checked')
        self.assertEqual(next(s for s in steps if s['step']=='material_run_budget')['outer_attempts'],1)
        self.assertIn(dict(path='ledger[0].dimensions.route.verdict',rule='dimension_verdict_invalid'),
            [{k:r[k] for k in ('path','rule')} for r in [s for s in steps if s['step']=='material_draft_check'][0]['repairs']])

    def test_delivered_id_only_facts_rebind_through_same_gate(self):
        self.draft['facts']=[dict(fact_id='m_m1')]
        r,_=self.replay()
        self.assertEqual(r['status'],'success',r.get('audit'))
        self.assertEqual(r['output_object']['facts'][0]['record_evidence_status'],'verified')

    def test_omitted_fact_is_added_only_from_actual_delivery(self):
        d=DeliverySet({});d.facts['f1']=copy.deepcopy(self.runtime.draft['facts'][0])
        draft=copy.deepcopy(self.draft);draft['facts']=[];draft['issues']=[dict(fact_ids=['f1','foreign'])]
        bound=lookup.bind_delivered_facts(draft,d)
        self.assertEqual([f['fact_id'] for f in bound['facts']],['f1'])
        self.assertEqual(draft['facts'],[])
        summary=lookup.binding_summary(bound,d)
        self.assertEqual(len(summary['missing_delivered_fact_ids']),1)
        self.assertNotIn('foreign',str(summary))

    def test_explicit_bad_ref_is_never_overwritten(self):
        d=DeliverySet({});d.facts['f1']=copy.deepcopy(self.runtime.draft['facts'][0])
        draft=copy.deepcopy(self.draft);draft['facts'][0]['record_refs']=[dict(source_ref='foreign')]
        self.assertEqual(lookup.bind_delivered_facts(draft,d)['facts'],draft['facts'])
        draft['facts']=[dict(fact_id='unknown')]
        self.assertEqual(lookup.bind_delivered_facts(draft,d)['facts'],draft['facts'])

    def test_sparse_and_legacy_package_schema_and_hash(self):
        from app.services.portable_method_package_contract import compute_package_hash, build_checksums_manifest
        root=Path(__file__).resolve().parents[3]/'tasks/patient-record-platform/skills/inpatient-medication-review'
        files={p.relative_to(root).as_posix():p.read_bytes() for p in root.rglob('*') if p.is_file()}
        manifest=json.loads(files['skill.pkg.json']); self.assertEqual(manifest['version'],'0.3.10')
        self.assertEqual(manifest['package_hash'],compute_package_hash(files))
        self.assertEqual(json.loads(files['checksums.json']),build_checksums_manifest(files))
        schema=json.loads(files['references/output_contract.schema.json'])
        jsonschema.validate(self.draft,schema)
        jsonschema.validate(self.runtime.draft,schema)
        short=copy.deepcopy(self.draft);short['facts']=[dict(fact_id='m_m1')];jsonschema.validate(short,schema)
        jsonschema.validate(self.draft,gate.report_json_schema())
        self.assertEqual(manifest['agent_policy']['timeout_seconds'],900)

    def test_sparse_output_reduction_without_losing_conclusions(self):
        full=copy.deepcopy(self.draft)
        full['ledger'][0].update(verdict='partial_checked',reason='汇总')
        full['ledger'][0]['dimensions'].update({k:dict(verdict='not_checked',reason='模型未判断')
            for k in gate.MEDICATION_CHECKS if k!='route'})
        self.assertLess(len(json.dumps(self.draft,ensure_ascii=False)),len(json.dumps(full,ensure_ascii=False))*.6)
        a,_=self.replay(full);b,_=self.replay()
        self.assertEqual(a['output_object']['ledger'][0]['verdict'],b['output_object']['ledger'][0]['verdict'])


class MedicationLookupTests(unittest.TestCase):
    def test_real_tool_executor_allows_host_lookups_but_keeps_model_three_call_cap(self):
        from types import SimpleNamespace
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool
        from tests.unit.test_search_skill_kb_tool_builder import _gateway_bundle, _run_context
        with patch('app.services.document_retrieval_gateway.search',return_value=_gateway_bundle([])) as search, patch(
            'app.core.config.get_settings',return_value=SimpleNamespace(feature_linearrag=False,
                feature_linearrag_general_enabled=False,linearrag_general_mode='off',linearrag_general_skill_allowlist='')):
            builder=build_search_skill_kb_runtime_tool(object(),skill_id='s',user_id='u',is_admin=False,
                kb_scope=None,linearrag_trace=[],bound_doc_ids=['doc'])
            execute=builder.build_executor(_run_context(),None)
            token=lookup.HOST_MEDICATION_LOOKUP.set(True)
            try:
                self.assertTrue(all(execute(dict(query=f'drug{i}')).payload['ok'] for i in range(21)))
            finally: lookup.HOST_MEDICATION_LOOKUP.reset(token)
            results=[execute(dict(query='model')).payload for _ in range(4)]
            self.assertEqual(search.call_count,24)
            self.assertEqual(results[-1]['error_code'],'search_limit_reached')

    def packets(self,count=21,chars=150):
        return [dict(tool='search_skill_kb',entry_ids=[f'm{i}'],elapsed_seconds=0,
            payload=dict(ok=True,results=[dict(source_ref=f'kb{i}_{j}',content='合成资料。'*(chars//5),doc_title='说明书') for j in range(2)])) for i in range(count)]

    def test_every_drug_first_before_seconds_and_budget_fairness(self):
        packets=self.packets(chars=2000)
        budget=RunBudget(dict(max_prompt_tokens=6000))
        selected,omitted=lookup.fit(packets,dict(messages=[],tools=[]),budget)
        self.assertTrue(all(len(p['payload']['results'])>=1 for p in selected))
        self.assertTrue(omitted)
        for p in selected:
            hit=p['payload']['results'][0];self.assertTrue(hit['truncated']);self.assertTrue(hit['content'].endswith('（已截断）'))
        self.assertEqual(packets[0]['payload']['results'][0]['content'],'合成资料。'*400)

    def test_no_sentence_fits_is_public_not_fatal_or_cut_mid_dose(self):
        packets=self.packets(2)
        for p in packets: p['payload']['results']=[dict(source_ref='kb',content='x'*20000)]
        selected,omitted=lookup.fit(packets,dict(messages=[],tools=[]),RunBudget(dict(max_prompt_tokens=1500)))
        self.assertTrue(all(not p['payload']['results'] for p in selected))
        self.assertEqual([o['reason'] for o in omitted],['input_budget','input_budget'])

    def test_21_host_lookups_not_model_tool_rounds_and_priority(self):
        rows=[dict(entry_id=f'm{i}',name=f'药{i}',classification='drug') for i in range(21)]
        # A repeated order uses the same drug query and shared delivery.
        rows.append(dict(entry_id='m21',name='药0',classification='drug'))
        def dispatch(name,args):
            from types import SimpleNamespace
            drug=args['query'].split()[0]
            self.assertTrue(lookup.HOST_MEDICATION_LOOKUP.get())
            return SimpleNamespace(payload=dict(ok=True,results=[dict(source_ref='generic',doc_title='普通文档',content='通用'),
                dict(source_ref=drug,doc_title=drug+'说明书',content='相关')]))
        from types import SimpleNamespace
        budget=RunBudget();packets=lookup.lookup([dict(block_id='record.medications',items=rows)],SimpleNamespace(dispatch=dispatch),budget)
        self.assertEqual(len(packets),21);self.assertEqual(budget.host_kb_queries,21);self.assertEqual(budget.kb_queries,0)
        self.assertEqual(packets[0]['payload']['results'][0]['source_ref'],'generic')
        self.assertFalse(any(h['source_ref']=='药0' for h in packets[0]['payload']['results']))
        self.assertEqual(packets[0]['entry_ids'],['m0','m21'])
        self.assertFalse(lookup.HOST_MEDICATION_LOOKUP.get())

    def test_soft_block_cap_keeps_later_medication_originals(self):
        fixture=fixtures.AssemblyTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        from app.services.material_blocks.registry import BLOCKS
        material=BLOCKS['record.medications'].executor(fixture.preparation,BLOCKS['record.medications'],{},1000)
        self.assertGreater(len(json.dumps(material)),1000)
        self.assertTrue(all(i.get('record_refs') for i in material['items']))


class KeepaliveTests(unittest.IsolatedAsyncioTestCase):
    async def test_silent_execution_sends_keepalives_then_gated_result(self):
        async def source():
            await asyncio.sleep(.025)
            yield '0:"validated"\n'
            yield 'd:{"finishReason":"stop"}\n'
        data=[s async for s in with_keepalive(source(),interval=.005)]
        self.assertGreater(sum('keepalive' in s for s in data),2)
        self.assertEqual(data[-2:],[ '0:"validated"\n','d:{"finishReason":"stop"}\n'])

    async def test_disconnect_closes_pending_generator(self):
        closed=[]
        async def source():
            try:
                await asyncio.sleep(1)
                yield 'done'
            finally: closed.append(True)
        stream=with_keepalive(source(),interval=.001)
        await anext(stream);await anext(stream);await stream.aclose()
        self.assertEqual(closed,[True])
