"""Scope projection and delivered-evidence policy, using the source-row binder."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.support.packet_v2 import version, frozen, row, preparation
from tests.unit import test_packet_v2 as fixtures
from app.services import packet_v2_input as inputs, packet_v2_codec as codec, packet_layered_evidence as layered
from app.services.check_items_contract import (validate_snapshot, validate_saved, authorize_saved_sources,
    qualify_no_concern_reference_checks)
from app.services.structured_table_result_service import TableRowAccumulator


class BoundScopeTests(unittest.TestCase):
    setUp = fixtures.EvidenceTests.setUp
    submit = fixtures.EvidenceTests.submit

    def bind(self, *, old=False, ambiguous=False):
        f = frozen(modern=True)
        if old:
            f.pop('answer_scope_policy', None)
        if ambiguous:
            f['answer_contract']['allowed_combinations']['c1']['excluded'].append('issue')
        self.acc.item_input.source_rows = True
        self.acc.item_input.context.update(general_run_id='synthetic-run', encounter_id='synthetic-encounter',
            version_id='synthetic-record', structure_id='synthetic-structure', parse_run_id='synthetic-parse')
        self.acc.item_input.version = {'_packet_snapshot': f}
        self.acc.item_input.source_enumeration = dict(identity={'kind':'source_only'}, complete=True,
            objects={}, all_rows=[row(1),row(2)], decisions=[], counts={})
        self.acc.item_input.delivery.expected = {o['object_id']:dict(o) for o in self.s['objects']}
        self.acc.item_input.delivery.expected_complete = True
        self.acc.bind_items(self.acc.item_input, f['skill_version_id'])
        self.acc.item_revalidate = lambda: None
        self.s = self.acc.item_snapshot
        validate_snapshot(self.s)
        self.req = inputs.request(f,self.s,self.p,[['o1','c1'],['o1','c2']])
        self.acc.item_input.packet_request = self.req
        self.acc.item_input.packet_requests = {self.req['request_id']:self.req}
        layered.mark_sent(self.acc,self.req,self.req['messages'])
        return f

    def raw(self, **extra):
        return dict(object_id='o1',check_id='c1',label='no_concern',reason='合成说明',recommendation='',basis=[],**extra)

    def test_real_source_row_binding_keeps_scope_for_request_adoption_and_repair(self):
        f = self.bind()
        self.assertEqual(self.s['packet_v2'].get('answer_scope_policy'),f['answer_scope_policy'])
        raw = self.raw()
        self.assertEqual(self.submit(raw)['adoption_status'],'adopted')
        parsed = codec.parse({'content':'{"items":[]}'},self.req['manifest']['target_pairs'])
        repairs = layered.repair_targets(self.acc,parsed,self.req)
        follow = inputs.request(f,self.s,self.p,self.req['manifest']['target_pairs'],round_index=1,repairs=repairs)
        for req in (self.req,follow):
            body = json.loads(req['messages'][1]['content'])
            self.assertTrue(all(c['scope_owner']=='label' for t in body['targets'] for c in t['checks']))
        self.assertTrue(all(r['scope_owner']=='label' for r in repairs))
        self.assertEqual(self.acc.item_rows['o1','c1']['raw_answer'],raw)
        before=deepcopy(self.acc.item_rows['o1','c1'])
        authorize_saved_sources(self.acc)
        self.assertEqual(self.acc.item_rows['o1','c1'],before)
        qualify_no_concern_reference_checks(self.s,self.acc.item_rows,self.acc.item_findings,
            reference_tools_called=set(),reference_tools_unverified={'synthetic-tool'},reference_tools_hit=set())
        self.assertEqual(self.acc.item_rows['o1','c1'],before)
        saved,_=layered.report(self.s,self.acc.item_rows,self.acc.item_findings)
        self.assertEqual(validate_saved(json.loads(json.dumps(saved))),saved)
        f['answer_scope_policy'] = 'changed-after-binding'
        self.assertEqual(self.s['packet_v2']['answer_scope_policy'],'unique-label/v1')

    def test_old_bound_snapshot_is_not_upgraded(self):
        self.bind(old=True)
        self.assertNotIn('answer_scope_policy',self.s['packet_v2'])
        self.assertIn('invalid_label_scope_combination',self.submit(self.raw())['hard_failures'])
        parsed = codec.parse({'content':'{"items":[]}'},self.req['manifest']['target_pairs'])
        self.assertTrue(all(r['scope_owner']=='model' for r in layered.repair_targets(self.acc,parsed,self.req)))

    def test_illegal_or_ambiguous_scope_stays_hard(self):
        self.bind(ambiguous=True)
        for extras in ({'label':'invented'},{'label':'issue'},{'scope_code':'excluded'}, {'scope_code':'invented'}):
            self.acc.item_rows={};self.acc.item_findings={}
            raw=self.raw();raw.update(extras)
            item=self.submit(raw)
            self.assertEqual(item['adoption_status'],'rejected')
            self.assertIn('invalid_label_scope_combination',item['hard_failures'])


class DeliveredEvidenceTests(unittest.TestCase):
    setUp = fixtures.EvidenceTests.setUp
    submit = fixtures.EvidenceTests.submit

    def prepare(self):
        self.p['materials'] += [
            dict(kind='reference',text='合成标准',object_ids=[],check_ids=['c2']),
            dict(kind='narrative',text='合成叙述',object_ids=[],check_ids=['c1'])]
        self.p['materials'][2]['check_ids']=['c2']
        self.req=inputs.request(frozen(),self.s,self.p,[['o1','c1'],['o1','c2']])
        self.acc.item_input.packet_request=self.req
        self.acc.item_input.packet_requests={self.req['request_id']:self.req}
        layered.mark_sent(self.acc,self.req,self.req['messages'])

    def lifecycle(self, raw, *, status, warning=None, role=None):
        item=self.submit(raw)
        self.assertEqual(item['adoption_status'],status)
        if warning:
            self.assertIn(warning,[w['code'] for w in item['evidence_warnings']])
        if role:
            self.assertEqual(item['basis'][0]['role'],role)
        parsed=codec.parse({'content':json.dumps({'items':[raw]})},self.req['manifest']['target_pairs'])
        self.assertNotIn(('o1','c1'),[(r['object_id'],r['check_id'])
            for r in layered.repair_targets(self.acc,parsed,self.req)])
        before=deepcopy(item)
        authorize_saved_sources(self.acc)
        self.assertEqual(self.acc.item_rows['o1','c1'],before)
        qualify_no_concern_reference_checks(self.s,self.acc.item_rows,self.acc.item_findings,
            reference_tools_called=set(),reference_tools_unverified={'synthetic-tool'},reference_tools_hit=set())
        self.assertEqual(self.acc.item_rows['o1','c1'],before)
        saved,_=layered.report(self.s,self.acc.item_rows,self.acc.item_findings)
        self.assertEqual(validate_saved(saved),saved)
        decoded=json.loads(json.dumps(saved,ensure_ascii=False))
        self.assertEqual(validate_saved(decoded),saved)
        rebuilt,_=layered.report(decoded['coverage_snapshot'],self.acc.item_rows,self.acc.item_findings)
        self.assertEqual(rebuilt,saved)
        return item

    def test_sent_standards_bound_to_other_check_are_warnings_for_all_labels(self):
        self.prepare()
        from tests.support.packet_v2 import answer
        for ref in ('E0003','E0004'):
            for label in ('issue','no_concern','manual_required'):
                with self.subTest(ref=ref,label=label):
                    self.acc.item_rows={};self.acc.item_findings={}
                    self.lifecycle(answer(label=label,basis=[dict(ref=ref,role='reference_original',quote='')]),
                        status='adopted',warning='evidence_bound_to_other_check')

    def test_sent_narrative_and_background_nonobject_roles_normalize(self):
        self.prepare()
        from tests.support.packet_v2 import answer
        for ref in ('E0002','E0005'):
            for role in ('reference_original','local_rule_original','calculation'):
                with self.subTest(ref=ref,role=role):
                    self.acc.item_rows={};self.acc.item_findings={}
                    self.lifecycle(answer(basis=[dict(ref=ref,role=role,quote='')]),status='adopted',
                        warning='background_evidence_role_normalized',role='background')

    def test_unknown_unsent_cross_object_and_forged_identity_stay_hard_through_readback(self):
        self.prepare()
        from tests.support.packet_v2 import answer
        claims=[dict(ref='E9999',role='reference_original',quote=''),
            dict(ref='E0002',role='object_original',quote=''),
            dict(ref='E0005',role='object_original',quote=''),
            dict(ref='E0003',role='object_original',quote=''),
            dict(ref='E0005',role='local_rule_original',quote='',document_name='伪造身份'),
            dict(ref='E0002',role='local_rule_original',quote='',start=0,end=10000)]
        for claim in claims:
            with self.subTest(claim=claim):
                self.acc.item_rows={};self.acc.item_findings={}
                item=self.lifecycle(answer(basis=[claim]),status='rejected')
                self.assertTrue(item['hard_failures'])
        self.acc.item_input.packet_sent_requests.clear()
        with self.assertRaisesRegex(ValueError,'packet_request_not_sent'):
            layered.evidence(self.acc,[dict(ref='E0003',role='reference_original',quote='')],'o1','c1',self.req)

    def test_normalization_does_not_bypass_source_authority(self):
        self.prepare()
        from tests.support.packet_v2 import answer
        with patch('app.services.check_items_contract.authorize_source',return_value='source_identity_mismatch'):
            self.lifecycle(answer(basis=[dict(ref='E0002',role='local_rule_original',quote='')]),status='rejected')


if __name__=='__main__':
    unittest.main()
