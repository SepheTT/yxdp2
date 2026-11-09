"""R1 frozen declaration consumers and negative semantics, zero model calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest
from app.services.per_check_packet_contract import CONTENT_FIELDS
from app.services.packet_v2_contract import bound_content
from app.services import packet_narrative_preparation as n
from tests.support.packet_v2 import version, frozen
from tests.unit.test_packet_narrative import source, column, proposal, response


class R1Contracts(unittest.TestCase):
    def test_authoring_projection_passes_all_runtime_declarations_without_owning_host_policy(self):
        from app.services.general_authoring_service import _draft_skill_config
        v=version()
        cfg=v['skill_config']
        self.assertTrue({'packet_runtime','answer_contract','judgement_policy'} <= set(CONTENT_FIELDS))
        self.assertFalse({'output_contract','answer_scope_policy'} & set(CONTENT_FIELDS))
        spec={k:deepcopy(cfg[k]) for k in (*CONTENT_FIELDS,'material_plan') if k in cfg}
        spec['output_schema']=v['output_schema'];spec['input_schema']=v['input_schema']
        spec.update(runtime_mode='deep_agent',execution_protocol='tool_runtime_v1')
        saved=_draft_skill_config(dict(skill_spec=spec))
        for key in ('packet_execution','packet_runtime','answer_contract','judgement_policy'):
            self.assertEqual(saved[key],cfg[key],key)
        self.assertEqual(saved['material_plan']['fact_preparation'],cfg['material_plan']['fact_preparation'])

    def test_single_bound_projection_preserves_all_opt_ins_without_backfilling_old_runs(self):
        f=frozen(modern=True);b=bound_content(f)
        for key in ('packet_spec','answer_contract','answer_scope_policy','judgement_policy','fact_preparation','output_contract'):
            self.assertEqual(b[key],f[key],key)
        b['fact_preparation']['columns'].append({'changed':'only copy'})
        self.assertEqual(f['fact_preparation']['columns'],[])
        f.pop('output_contract');f.pop('answer_scope_policy')
        old=bound_content(f)
        self.assertNotIn('output_contract',old);self.assertNotIn('answer_scope_policy',old)

    def test_required_bound_declarations_fail_closed_instead_of_disappearing(self):
        for key in ('packet_spec','answer_contract','judgement_policy','fact_preparation'):
            value=frozen(modern=True);value.pop(key)
            with self.subTest(key=key),self.assertRaises(KeyError):bound_content(value)

    def test_explicit_absent_requires_original_quote_and_rejection_never_becomes_negative(self):
        plan=n.plan(frozen(modern=True),[source('原文明确未发现甲。另记乙。')],[column()]);seg=plan['segments'][0]
        final=n.finalize(plan,[n.process(seg,response(seg,[proposal('原文明确未发现甲。',state='explicit_absent')]))])
        self.assertEqual(final['columns'][0]['observation_state'],'explicit_absent')
        self.assertEqual(final['facts'][0]['text'],'原文明确未发现甲。')
        absent=n.finalize(plan,[n.process(seg,response(seg,[proposal('丙不存在',state='explicit_absent')]))])
        self.assertEqual(absent['facts'],[])
        self.assertEqual(absent['columns'][0]['observation_state'],'undetermined')
        self.assertEqual(absent['columns'][0]['quality_warnings'][0]['discarded_count'],1)
        unmentioned=n.finalize(plan,[n.process(seg,response(seg,[]))])
        self.assertEqual(unmentioned['columns'][0]['observation_state'],'unmentioned')
        self.assertEqual(unmentioned['facts'],[])

    def test_exact_unit_ambiguity_and_any_number_of_valid_facts_remain_unchanged(self):
        plan=n.plan(frozen(modern=True),[source('同句。同句。唯一甲。唯一乙。唯一丙。')],[column()]);seg=plan['segments'][0]
        result=n.process(seg,response(seg,[proposal('同句。'),*[proposal('唯一'+c+'。') for c in '甲乙丙']]))
        self.assertEqual(result['rejected'][0]['code'],'ambiguous')
        self.assertEqual(len(result['facts']),3)
        self.assertEqual(n.recover('唯一丁。',seg['units'][0])[1],'not_found')
