"""L5 code-owned templates, declaration boundaries and Q1; no real models."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import MagicMock, patch
from app.core.config import get_settings
from app.services.material_blocks import templates, registry
from app.services.material_blocks.templates import INPUT, TEMPLATES, normalize_material_config
from app.services.material_blocks.run_budget import LIMITS, RunBudget, estimate_tokens
from app.services.material_blocks.runtime import first_messages, select_materials, run_record_agent
from app.services import runtime_capability_catalog_service as catalog
from app.services import patient_record_result_contract as gate
from app.services.tool_runtime.registry import RuntimeToolSet, ToolDispatchResult
from app.services.tool_runtime.patient_record_tool_catalog import CATALOG, deep_agent_schema
from tests.unit import test_patient_record_result_contract as fixture


def before_acceptance():
    """Real policy with every approval stale, as after any code change; the live
    acceptance file is current right after a re-proof write-back."""
    policy,index=catalog._load_catalog_metadata()
    stale=[r.model_copy(update={'status':'stale'}) if r.status=='passed' else r for r in index.records]
    return patch.object(catalog,'_load_catalog_metadata',return_value=(policy,index.model_copy(update={'records':stale})))


def config(variant=0):
    t = TEMPLATES[variant]
    return {'template':t.reference(), 'material_plan':t.default_plan()}


class Templates(unittest.TestCase):
    def test_focus_accepts_multiline_and_unchanged_legacy_schemas(self):
        self.assertEqual(INPUT['fields'][1]['type'], 'textarea')
        for kind in ('text', 'string', 'textarea'):
            with self.subTest(kind=kind):
                schema = deepcopy(INPUT)
                schema['fields'][1].update(type=kind, label='医保疑点')
                before = deepcopy(schema)
                normalize_material_config(config(), schema)
                self.assertEqual(schema, before)
                schema['fields'][1]['required'] = True
                with self.assertRaisesRegex(ValueError, 'input_skeleton'):
                    normalize_material_config(config(), schema)

    def test_positive_default_skeleton_and_lower_limits(self):
        value = normalize_material_config({'template':{'id':'check_one_record','version':1}}, INPUT)
        self.assertEqual(value, config())
        self.assertEqual([d['block'] for d in value['material_plan']['blocks']], [
            'record.medications','record.basics','record.diagnoses','record.procedures','record.key_labs','compute.medication_math','knowledge.topic_search'])
        self.assertEqual(value['material_plan']['limits'], LIMITS)
        value['material_plan']['limits']['max_prompt_tokens'] = 12000
        self.assertEqual(normalize_material_config(value, INPUT)['material_plan']['limits']['max_prompt_tokens'],12000)
        self.assertEqual(normalize_material_config(config(1), INPUT)['material_plan']['ledger_mode'],'not_applicable')

    def test_over_limit_mode_id_swap_unknown_and_input_are_rejected(self):
        for mutation in ('budget','ledger','id','version','variant','unknown'):
            value = config()
            if mutation == 'budget': value['material_plan']['limits']['max_prompt_tokens'] = 2000001
            elif mutation == 'ledger': value['material_plan']['ledger_mode'] = 'not_applicable'
            elif mutation == 'id': value['template']['id'] = 'unlimited'
            elif mutation == 'version': value['template']['version'] = 2
            elif mutation == 'variant': value['template'] = TEMPLATES[1].reference()
            else: value['material_plan']['blocks'][0]['block'] = 'invented'
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                normalize_material_config(value, INPUT)
        # Removing/swapping a template cannot enlarge even a free declaration.
        value=config(); value.pop('template');value['material_plan']['limits']['max_prompt_tokens']=2000001
        with self.assertRaises(ValueError): normalize_material_config(value,INPUT)
        wrong=deepcopy(INPUT);wrong['fields'][0]['key']='record'
        with self.assertRaisesRegex(ValueError,'encounter_skeleton'):normalize_material_config(config(),wrong)

    def test_independent_order_saves_but_required_basics_have_keep_priority(self):
        value=config(1);value['material_plan']['blocks'].reverse()
        saved=normalize_material_config(value,INPUT)
        self.assertEqual(saved['material_plan']['blocks'],value['material_plan']['blocks'])
        materials=[dict(block_id=d['block'],items=[{'text':'x'*2500}], originals=[],source_refs=[],gaps=[],
            coverage={'expected_count':1,'delivered_count':1,'pending_count':0},delivery={}) for d in saved['material_plan']['blocks']]
        budget=RunBudget({'max_prompt_tokens':estimate_tokens({'messages':first_messages('','',materials[:1]),'tools':[]})+1000})
        selected=select_materials(materials,'','',[],budget)
        self.assertFalse(selected[0]['items'])
        self.assertEqual(len(selected[1]['items']),1)
        self.assertEqual(selected[0]['block_id'],'record.diagnoses')

    def test_catalog_generated_visibility_and_single_trial_switch(self):
        settings=replace(get_settings(),feature_general_engine=True,deep_agent_tool_runtime_enabled=True)
        with patch.object(catalog,'get_settings',return_value=settings),before_acceptance():
            member=catalog.build_runtime_capability_catalog(role='member')
            admin=catalog.build_runtime_capability_catalog(role='admin')
            self.assertFalse(member['templates'])
            self.assertFalse(member['material_blocks'])  # Plan 3.1/7.2 hides trial blocks.
            self.assertEqual(len(admin['templates']),2)
            for t in admin['templates']:
                self.assertTrue(t['available']);self.assertEqual(t['status'],'trial')
                for key in ('description','when_to_use','when_not_to_use','example','order_guidance'):
                    self.assertTrue(t[key])
                self.assertEqual(t['order_guidance'],templates.ORDER_GUIDANCE)
                self.assertEqual(t['judgement_instructions'],list(templates.SKILL_LOOP_INSTRUCTIONS))
                self.assertIn('同一工具循环', '\n'.join(t['judgement_instructions']))
            added_block=replace(registry.DEFINITIONS[1],id='record.fixture')
            added_template=replace(TEMPLATES[1],variant='fixture')
            with patch.object(registry,'DEFINITIONS',(*registry.DEFINITIONS,added_block)),patch.object(templates,'TEMPLATES',(*TEMPLATES,added_template)):
                # Plan 3.2 and 7.1: unregistered sources fail closed.
                with self.assertRaisesRegex(ValueError,'uncovered catalog source keys'):
                    catalog.build_runtime_capability_catalog(role='admin')
            # Plan 7.2: a legacy switch is not exact-binding real-data proof.
            with patch.object(templates,'CHECK_ONE_RECORD_STATUS','accepted'):
                unproven=catalog.build_runtime_capability_catalog(role='member')
                self.assertFalse(unproven['templates'])
                self.assertFalse(unproven['material_blocks'])
                self.assertIn('material_template_unavailable',catalog.validate_catalog_selection({'skill_spec':config()},unproven))
        with self.assertRaisesRegex(ValueError,'trial_admin_required'):
            templates.assert_template_selection(config(),privileged=False)
        with self.assertRaisesRegex(ValueError,'trial_admin_required'):
            templates.assert_template_selection({'material_plan':config()['material_plan']},privileged=False)


class Q1(unittest.TestCase):
    def setUp(self):
        self.context,self.source,self.kb,self.draft=fixture.fixture()
        self.source['excerpt']='疑似诊断；计划手术；手术时间未记录。'
        self.source['end']=self.source['start']+len(self.source['excerpt'])
        self.source['content_hash']=gate.evidence.digest(self.source['excerpt'])
        self.calls=[]
        for p in (patch.object(gate.contexts,'start_run_context',return_value=(self.context,{},{})),
                  patch.object(gate.contexts,'receipt_context',return_value=(self.context,{},{})),
                  patch.object(gate.evidence,'lookup',side_effect=lambda *a:self.source if a[-1]=='record' else None)):
            p.start();self.addCleanup(p.stop)
        self.cfg=config(1)
        self.cfg['material_plan']['blocks']=[
            templates.declaration('diagnoses','record.diagnoses'),
            templates.declaration('procedures','record.procedures'),
            templates.declaration('pages','record.original_pages',pages=[1]),
        ]

    def dispatch(self,name,args):
        self.calls.append((name,args))
        if name=='patient_record_list_records':
            category=args['category']
            return {'ok':True,'items':[{'fact_id':category,'fields':{'name':'疑似诊断' if category=='diagnosis' else '计划手术'},
                'sources':[{'page_no':1,'unit_id':'unit'}]}]}
        if name=='patient_record_read_original':
            return {'ok':True,'items':[dict(text=self.source['excerpt'],source=self.source,quality='needs_review')]}
        self.fail('unexpected fetch: '+name)

    def run_q1(self,foreign=False,no_difference=False):
        names=['patient_record_list_records','patient_record_read_original']
        tools=RuntimeToolSet(schemas=[deep_agent_schema(CATALOG[n]) for n in names],executors={
            n:(lambda args,n=n:ToolDispatchResult(self.dispatch(n,args))) for n in names})
        draft={'encounter_ref':{k:self.context[k] for k in ('encounter_id','version_id')},
            'facts':[{'fact_id':'d','dimension':'diagnosis','record_refs':[{'source_ref':'record'}]},
                     {'fact_id':'p','dimension':'procedure','record_refs':[{'source_ref':'foreign' if foreign else 'record'}]}],
            'issues':[] if no_difference else [{'problem':'请核对 {fact:p}','trigger':'{fact:d}',
                'reasoning':'计划与实施需核对 {fact:p}','recommendation':'请药师审核',
                'fact_ids':['d','p'],'basis_refs':[]}], 'ledger':[], 'gaps':[]}
        return run_record_agent(conn=None,run_id='run',context=self.context,version_meta={
            'skill_config_json':self.cfg,'input_schema_json':INPUT,'runtime_mode':'deep_agent','execution_protocol':'tool_runtime_v1'},
            prompt=gate.report_prompt(self.context),user_input='核对文书',tool_set=tools,registry=self.kb,
            call_model=lambda *a,**kw:{'content':json.dumps(draft)},llm_kwargs={},source_context={})[0]

    def test_q1_same_prefetch_s3_na_preserves_plan_and_suspected(self):
        result=self.run_q1()
        self.assertEqual(result['status'],'success')
        report=result['output_object']
        self.assertEqual(report['ledger'],[]);self.assertEqual(report['ledger_status'],'not_applicable')
        self.assertNotIn('未取用药清单',str(report['gaps']))
        self.assertIn('计划手术',report['facts'][1]['assertion'])
        self.assertIn('疑似诊断',report['facts'][0]['assertion'])
        self.assertNotIn('patient_record_medication_list',[n for n,_ in self.calls])
        self.assertIn('N/A',result['output'])

    def test_q1_foreign_fact_and_dependent_issue_removed_and_no_difference_does_not_invent_issue(self):
        salvaged=self.run_q1(foreign=True)
        self.assertEqual(salvaged['status'],'success')
        self.assertEqual([f['fact_id'] for f in salvaged['output_object']['facts']],['d'])
        self.assertEqual(salvaged['output_object']['issues'],[])
        self.assertEqual(salvaged['output_object']['removed_issue_count'],1)
        self.assertEqual(salvaged['output_object']['analysis_completion'],'not_completed')
        self.assertIn('已删除 1 条无法核实引用的问题；原因：',salvaged['output'])
        self.assertIn('病历原文引用不在交给模型的材料里',salvaged['output'])
        self.assertNotIn('PATIENT_RECORD_SOURCE_INVALID',salvaged['output'])
        self.assertNotIn('issue_fact_not_verified',salvaged['output'])
        result=self.run_q1(no_difference=True)
        self.assertEqual(result['status'],'success');self.assertEqual(result['output_object']['issues'],[])
