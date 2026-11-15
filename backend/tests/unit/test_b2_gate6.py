"""Synthetic regression for redundant scope fields and exact repair coverage."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest

from tests.unit import test_packet_narrative as output_fixture
from app.services import packet_layered_evidence as layered, packet_v2_input as inputs, packet_v2_codec as codec
from app.services.packet_v2_contract import ANSWER_SCOPE_POLICY
from app.services.check_items_contract import digest


class UniqueLabelScopeTests(unittest.TestCase):
    setUp = output_fixture.OutputContractTests.setUp
    submit = output_fixture.OutputContractTests.submit
    raw = output_fixture.OutputContractTests.raw
    modern = output_fixture.OutputContractTests.modern

    def use_policy(self, *, ambiguous=False):
        f = self.modern()
        f['answer_scope_policy'] = ANSWER_SCOPE_POLICY
        if ambiguous:
            f['answer_contract']['allowed_combinations']['c1']['excluded'].append('issue')
        self.s['packet_v2'] = deepcopy(f)
        self.s['snapshot_hash'] = digest({k:v for k,v in self.s.items() if k != 'snapshot_hash'})
        self.acc.item_snapshot = deepcopy(self.s)
        self.req = inputs.request(f, self.s, self.p, [['o1','c1']])
        self.acc.item_input.packet_request = self.req
        self.acc.item_input.packet_requests = {self.req['request_id']:self.req}
        layered.mark_sent(self.acc, self.req, self.req['messages'])
        return f

    def test_unique_label_and_alias_resolve_without_changing_raw_answer(self):
        self.use_policy()
        for label, scope in [('issue','applicable'), ('正常','applicable'), ('not_applicable','excluded'),('manual_required','applicable')]:
            with self.subTest(label=label):
                self.acc.item_rows = {}; self.acc.item_findings = {}
                raw = self.raw(label=label)
                item = self.submit(raw)
                self.assertEqual(item['adoption_status'], 'adopted')
                self.assertEqual(item['resolved_scope_code'], scope)
                self.assertEqual(item['raw_answer'], raw)
                self.assertNotIn('scope_code', item['raw_answer'])
                if label=='manual_required':
                    self.assertEqual(item['clinical_result'],'manual_required')

    def test_old_snapshot_stays_strict_and_its_wire_stays_unchanged(self):
        f = self.modern()
        f.pop('answer_scope_policy', None)
        old = inputs.request(f, self.s, self.p, [['o1','c1']])
        self.assertEqual(old['messages'][0]['content'], inputs.SYSTEM_V2_LEGACY)
        self.assertNotIn('response_requirements', json.loads(old['messages'][1]['content']))
        item = self.submit(self.raw())
        self.assertIn('invalid_label_scope_combination', item['hard_failures'])

    def test_ambiguous_label_missing_scope_and_explicit_conflict_are_not_guessed(self):
        self.use_policy(ambiguous=True)
        for raw in (self.raw(), self.raw(scope_code='invented'), self.raw(label='no_concern',scope_code='excluded'),
                    self.raw(scope='applicable'), self.raw(label='invented')):
            with self.subTest(raw=raw):
                self.acc.item_rows = {}; self.acc.item_findings = {}
                item = self.submit(raw)
                self.assertEqual(item['adoption_status'], 'rejected')
                self.assertIn('invalid_label_scope_combination', item['hard_failures'])

    def test_unique_scope_does_not_repair_or_adopt_forged_evidence(self):
        self.use_policy()
        raw = self.raw(basis=[dict(ref='E9999',role='object_original',quote='')])
        item = self.submit(raw)
        self.assertEqual(item['hard_failures'], ['source_ref_unknown_or_unsent'])
        parsed = codec.parse(dict(content=json.dumps(dict(items=[raw]))), [['o1','c1']])
        self.assertEqual(layered.repair_targets(self.acc, parsed, self.req), [])

    def test_new_wire_freezes_scope_owner_and_exact_followup_target_count(self):
        f = self.use_policy()
        body = json.loads(self.req['messages'][1]['content'])
        self.assertEqual(body['targets'][0]['checks'][0]['scope_owner'], 'label')
        self.assertEqual(body['response_requirements'], dict(item_count=1,target_pairs=[['o1','c1']]))
        missing = codec.parse(dict(content='{"items":[]}'), [['o1','c1']])
        repairs = layered.repair_targets(self.acc, missing, self.req)
        self.assertEqual(repairs[0]['scope_owner'], 'label')
        follow = inputs.request(f,self.s,self.p,[['o1','c1']],round_index=1,repairs=repairs)
        self.assertEqual(json.loads(follow['messages'][1]['content'])['repair_requests'], repairs)
        self.assertIn('不能只回答其中一个对象', follow['messages'][0]['content'])
