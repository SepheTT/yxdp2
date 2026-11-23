"""Regressions for the gate's exact label menu and delivered evidence roles."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from tests.support.packet_v2 import answer, frozen
from tests.unit import test_packet_v2 as fixtures
from app.services import packet_v2_input as inputs, packet_layered_evidence as layered
from app.services.packet_v2_contract import AnswerContract
from app.services.check_items_contract import build_check_items_report, validate_saved, authorize_saved_sources


class GateContractTests(unittest.TestCase):
    setUp = fixtures.EvidenceTests.setUp
    submit = fixtures.EvidenceTests.submit

    def reset_answers(self):
        self.acc.item_rows = {}
        self.acc.item_findings = {}

    def test_saved_manifest_is_verified_once_per_packet_read_and_not_reused_on_next_read(self):
        self.add_materials()
        manifest = self.req['manifest']
        with patch.object(layered, 'validate_manifest', wraps=layered.validate_manifest) as validate:
            with layered.manifest_read_scope():
                first = layered.evidence(self.acc, [], 'o1', 'c1', self.req)
                self.assertEqual(layered.evidence(self.acc, [], 'o1', 'c2', self.req), first)
                verified = layered._manifest_for_evidence(manifest)
                refs = set(verified['host_map'])
                manifest['host_map'].clear()
                self.assertEqual(set(layered._manifest_for_evidence(manifest)['host_map']), refs)
            self.assertEqual(validate.call_count, 1)
        with layered.manifest_read_scope(), self.assertRaisesRegex(ValueError, 'packet_sent_manifest_hash_invalid'):
            layered.evidence(self.acc, [], 'o1', 'c1', self.req)

    def add_materials(self):
        reference = dict(kind='reference', text='合成规范原文', object_ids=[], check_ids=['c1'],
            source=dict(deepcopy(self.p['materials'][0]['source']), source_ref='reference-window',
                start=0, end=len('合成规范原文')))
        self.p['materials'].extend([reference,
            dict(kind='narrative', text='合成背景', object_ids=[], check_ids=['c1']),
            dict(kind='rule', text='合成指令', object_ids=[], check_ids=['c1']),
            dict(kind='calculation', text='合成计算回执', object_ids=['o1'], check_ids=['c1'])])
        source = reference['source']
        self.acc.registry.prepare_window(source['source_ref'], start=0, end=source['end'],
            text=reference['text'], source=source)
        self.acc.registry.return_window(source['source_ref'])
        self.req = inputs.request(frozen(), self.s, self.p, [['o1', 'c1'], ['o1', 'c2']])
        self.acc.item_input.packet_request = self.req
        self.acc.item_input.packet_requests[self.req['request_id']] = self.req
        layered.mark_sent(self.acc, self.req, self.req['messages'])

    def test_every_label_copied_from_the_frozen_menu_and_aliases_is_accepted(self):
        body = json.loads(self.req['messages'][1]['content'])
        scopes = body['targets'][0]['checks'][0]['allowed_combinations']
        aliases = body['label_aliases']
        for scope, labels in scopes.items():
            for label in labels + [a for a, code in aliases.items() if code in labels]:
                with self.subTest(scope=scope, label=label):
                    self.reset_answers()
                    item = self.submit(answer(label=label, scope=scope))
                    self.assertEqual(item['adoption_status'], 'adopted')
                    self.assertEqual(item['normalized_label'], aliases.get(label, label))
                    self.assertEqual(item['raw_answer']['label'], label)

    def test_labels_are_exact_and_scope_is_never_inferred_from_shape_or_reason(self):
        for value in ('Issue', ' issue', 'issue ', 'issue-like', '有问题。', 'out_of_scope', 'not_checked', '', None, ['issue']):
            with self.subTest(label=value):
                self.reset_answers()
                item = self.submit(answer(label=value, reason='有问题 issue'))
                self.assertIn('invalid_label', item['hard_failures'])
                self.assertEqual(item['adoption_status'], 'rejected')
        self.reset_answers()
        item = self.submit(answer(label='issue', scope='verified_single_member'))
        self.assertEqual(item['hard_failures'], ['invalid_label_scope_combination'])
        self.assertEqual(item['normalized_label'], 'issue')
        self.assertIn('scope只从该检查项allowed_combinations的键中选择', self.req['messages'][0]['content'])

    def test_alias_cannot_redefine_a_canonical_label(self):
        cfg = deepcopy(frozen()['answer_contract'])
        cfg['label_aliases']['issue'] = 'no_concern'
        with self.assertRaisesRegex(ValueError, 'packet_label_alias_conflict'):
            AnswerContract.model_validate(cfg)

    def test_each_delivered_material_displays_its_legal_roles(self):
        self.add_materials()
        body = json.loads(self.req['messages'][1]['content'])
        expected = dict(target_row=['object_original', 'background'], background_row=['background'],
            narrative=['background'], reference=['reference_original'],
            local_rule=['local_rule_original'], rule=['local_rule_original'], calculation=['calculation'])
        for m in body['target_materials'] + body['background_do_not_answer'] + body['materials']:
            self.assertEqual(m.get('basis_roles'), expected[m['kind']])
        self.assertEqual(inputs.validate_manifest(self.req['manifest']), self.req['messages'])

    def test_standard_text_roles_normalize_in_both_directions_without_state_leak(self):
        self.add_materials()
        raw = answer(label='issue', basis=[dict(ref='E0003-E0004', role='reference_original', quote='')])
        item = self.submit(raw)
        self.assertEqual(item['adoption_status'], 'adopted')
        self.assertEqual([b['role'] for b in item['basis']], ['local_rule_original', 'reference_original'])
        self.assertEqual(item['raw_answer'], raw)
        warnings = [w for w in item['evidence_warnings'] if w['code'] == 'standard_evidence_role_normalized']
        self.assertEqual(warnings, [dict(code='standard_evidence_role_normalized', ref='E0003',
            from_role='reference_original', to_role='local_rule_original')])
        self.reset_answers()
        item = self.submit(answer(basis=[dict(ref='E0004', role='local_rule_original', quote='合成规范原文')]))
        self.assertEqual(item['adoption_status'], 'adopted')
        self.assertEqual(item['basis'][0]['role'], 'reference_original')
        self.assertEqual(item['basis_mode'], 'mixed')
        self.assertTrue(item['reference_refs'])

    def test_local_rule_is_a_standard_basis_without_claiming_a_kb_reference(self):
        item = self.submit(answer(basis=[dict(ref='E0003', role='reference_original', quote='')]))
        self.assertEqual(item['adoption_status'], 'adopted')
        self.assertEqual(item['basis'][0]['role'], 'local_rule_original')
        self.assertEqual(item['rule_refs'], ['rule_one'])
        self.assertEqual(item['reference_refs'], [])
        self.assertEqual(item['basis_status']['local_rule_original'], 'verified')
        self.assertNotIn('reference_original_basis_missing', [w['code'] for w in item['evidence_warnings']])

    def test_object_and_standard_identity_misuse_is_still_hard_including_known_rule_names(self):
        self.add_materials()
        claims = [('E0003', 'object_original'), ('E0003', 'background'), ('E0004', 'object_original'),
            ('E0004', 'background'), ('E0001', 'reference_original'), ('E0001', 'local_rule_original'),
            ('E0005', 'object_original'),
            ('E0002', 'object_original'), ('rule_one', 'object_original'), ('rule_one', 'background'),
            ('E0007', 'reference_original'), ('E0007', 'local_rule_original'), ('E0007', 'object_original')]
        for ref, role in claims:
            with self.subTest(ref=ref, role=role):
                self.reset_answers()
                item = self.submit(answer(basis=[dict(ref=ref, role=role, quote='')]))
                self.assertEqual(item['adoption_status'], 'rejected')
                self.assertTrue(item['hard_failures'])

    def test_normalization_cannot_bypass_sent_binding_range_or_authority(self):
        self.add_materials()
        for cid, claim in [('c1', dict(ref='E9999', role='reference_original', quote='')),
            ('c1', dict(ref='E0003', role='reference_original', quote='', start=0, end=1))]:
            self.reset_answers()
            item = self.submit(answer(cid=cid, basis=[claim]))
            self.assertEqual(item['adoption_status'], 'rejected')
            self.assertFalse(any(w['code'] == 'standard_evidence_role_normalized' for w in item['evidence_warnings']))
        self.reset_answers()
        with patch('app.services.check_items_contract.authorize_source', return_value='source_acl_denied'):
            item = self.submit(answer(basis=[dict(ref='E0004', role='local_rule_original', quote='')]))
        self.assertIn('source_acl_denied', item['hard_failures'])
        self.reset_answers()
        self.acc.item_input.packet_sent_requests.remove(self.req['request_id'])
        with self.assertRaisesRegex(ValueError, 'packet_request_not_sent'):
            self.submit(answer(basis=[dict(ref='E0003', role='reference_original', quote='')]))

    def test_saved_requalification_json_readback_and_report_rebuild_are_identical(self):
        self.add_materials()
        item = self.submit(answer(label='issue', basis=[dict(ref='E0001', role='object_original', quote='合成原行1'),
            dict(ref='E0003', role='reference_original', quote=''), dict(ref='E0004', role='local_rule_original', quote='合成规范原文')]))
        self.assertEqual(item['adoption_status'], 'adopted')
        before = deepcopy(item)
        authorize_saved_sources(self.acc)
        self.assertEqual(self.acc.item_rows['o1', 'c1'], before)
        report, _ = build_check_items_report(self.s, self.acc.item_rows, self.acc.item_findings)
        self.assertEqual(validate_saved(report), report)
        decoded = json.loads(json.dumps(report, ensure_ascii=False))
        self.assertEqual(validate_saved(decoded), report)
        rebuilt, _ = layered.report(decoded['coverage_snapshot'], self.acc.item_rows, self.acc.item_findings)
        self.assertEqual(rebuilt, report)
        tampered = deepcopy(decoded)
        tampered['items'][0]['normalized_label'] = 'no_concern'
        with self.assertRaisesRegex(ValueError, 'packet_saved_label_invalid'):
            validate_saved(tampered)
