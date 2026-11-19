"""Reason-first prompts preserve named-field parsing and frozen historical bytes."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from tests.support.packet_v2 import frozen, row, snapshot, preparation
from tests.unit import test_packet_v2_terminal_readback as readback
from app.services import packet_v2_input as inputs, packet_v2_codec as codec
from app.services.check_items_contract import digest, validate_saved
from app.services.packet_v2_capacity import validate_count
from app.services.packet_v2_contract import bound_content
from app.services.per_check_packet_contract import validate_packet_snapshot


def example(system):
    start = system.index('{"items":')
    value, end = json.JSONDecoder().raw_decode(system[start:])
    return value, system[:start], system[start+end:]


class ReasonFirstTests(unittest.TestCase):
    def test_only_new_frozen_runs_opt_in_and_bind_the_switch(self):
        old, new = frozen(), frozen(reason_first=True)
        self.assertNotIn('reason_before_label', old)
        self.assertNotIn('reason_before_label', bound_content(old))
        self.assertIs(bound_content(new)['reason_before_label'], True)
        for value in (old, new):
            validate_packet_snapshot(value, run_id=value['run_id'], version_id=value['skill_version_id'])
        changed = deepcopy(new)
        changed['reason_before_label'] = False
        with self.assertRaisesRegex(ValueError, 'packet_snapshot_identity_invalid'):
            validate_packet_snapshot(changed, run_id=new['run_id'], version_id=new['skill_version_id'])

    def test_examples_change_only_field_order_and_preserve_scope_contract(self):
        for old, new, scope in ((inputs.SYSTEM_LEGACY, inputs.SYSTEM, 'scope'),
                (inputs.SYSTEM_V2_LEGACY, inputs.SYSTEM_V2, 'scenario'),
                (inputs.SYSTEM_UNIQUE_LABEL_LEGACY, inputs.SYSTEM_UNIQUE_LABEL, 'scenario')):
            with self.subTest(scope=scope, unique='response_requirements' in new):
                old_value, old_prefix, old_suffix = example(old)
                new_value, new_prefix, new_suffix = example(new)
                self.assertEqual((old_prefix, old_suffix), (new_prefix, new_suffix))
                self.assertEqual(old_value, new_value)
                self.assertEqual(list(new_value['items'][0]),
                    ['object_id', 'check_id', 'basis', scope, 'reason', 'label', 'recommendation'])
                self.assertEqual(len(old.encode()), len(new.encode()))

    def test_initial_and_repair_use_frozen_order_with_exact_capacity_and_manifest(self):
        rows = [row(1), row(2)]
        s, p = snapshot(rows), preparation(rows)
        for modern, projected, unique in ((False, False, False), (True, False, False),
                (True, False, True), (True, True, True)):
            f = frozen(modern=modern, projected=projected)
            if not unique:
                f.pop('answer_scope_policy')
            for repair in (False, True):
                with self.subTest(modern=modern, projected=projected, unique=unique, repair=repair):
                    kwargs = dict(round_index=1, repairs=[dict(object_id='o1', check_id='c1', kind='coverage')]) if repair else {}
                    before = inputs.request(f, s, p, [['o1', 'c1']], **kwargs)
                    after = inputs.request(dict(f, reason_before_label=True), s, p, [['o1', 'c1']], **kwargs)
                    self.assertEqual(before['messages'][1], after['messages'][1])
                    old, old_prefix, old_suffix = example(before['messages'][0]['content'])
                    new, new_prefix, new_suffix = example(after['messages'][0]['content'])
                    self.assertEqual((old, old_prefix, old_suffix), (new, new_prefix, new_suffix))
                    self.assertEqual(list(new['items'][0]), ['object_id', 'check_id', 'basis',
                        'scenario' if modern else 'scope', 'reason', 'label', 'recommendation'])
                    self.assertNotEqual(before['request_id'], after['request_id'])
                    self.assertEqual(before['capacity_receipt']['input_upper_tokens'], after['capacity_receipt']['input_upper_tokens'])
                    for value in (before, after):
                        self.assertEqual(inputs.validate_manifest(value['manifest']), value['messages'])
                        validate_count(f, value['messages'], value['capacity_receipt'])

    def test_new_snapshot_binds_the_archived_analysis_prompt_in_both_rounds(self):
        rows = [row(1), row(2)]
        s, p = snapshot(rows), preparation(rows)
        old = frozen(modern=True, projected=True, reason_first=True)
        new = frozen(modern=True, projected=True, reason_first=True, archived_analysis=True)
        self.assertNotIn('answer_reason_policy', bound_content(old))
        self.assertEqual(bound_content(new)['answer_reason_policy'], 'private-analysis/v1')
        validate_packet_snapshot(new, run_id=new['run_id'], version_id=new['skill_version_id'])
        invalid = dict(new)
        invalid.pop('answer_reason_policy')
        with self.assertRaisesRegex(ValueError, 'packet_snapshot_identity_invalid'):
            validate_packet_snapshot(invalid, run_id=new['run_id'], version_id=new['skill_version_id'])
        for kwargs in ({}, dict(round_index=1, repairs=[dict(object_id='o1',check_id='c1',kind='missing')]),
                       dict(round_index=1, answer_shape_error='packet_invalid_json')):
            with self.subTest(kwargs=kwargs):
                before = inputs.request(old, s, p, [['o1','c1']], **kwargs)
                after = inputs.request(new, s, p, [['o1','c1']], **kwargs)
                self.assertEqual(before['messages'][1], after['messages'][1])
                a, prefix, suffix = example(before['messages'][0]['content'])
                b, new_prefix, new_suffix = example(after['messages'][0]['content'])
                self.assertEqual((prefix, suffix), (new_prefix, new_suffix))
                self.assertEqual(list(b['items'][0]), ['object_id','check_id','basis','scenario',
                    'analysis','label','reason','recommendation'])
                self.assertIn('仅供内部留档', b['items'][0].pop('analysis'))
                self.assertIn('本页原文及本项规则', b['items'][0]['reason'])
                b['items'][0]['reason'] = '说明'
                self.assertEqual(a, b)
                self.assertNotEqual(before['request_id'], after['request_id'])
                self.assertEqual(inputs.validate_manifest(after['manifest']), after['messages'])
                validate_count(new, after['messages'], after['capacity_receipt'])

    def test_historical_initial_repair_and_page_plan_hashes_are_unchanged(self):
        # Captured from clean origin/main c591d991 before changing any template.
        expected = {
            'legacy': ('f9d29574f193fe2225c4a29574ba9dc092fe5e616e554b5a317169c494a3c9bf',
                '7bcdc12ab3652fa0616c6b023daa3bc98882303259f3f528ee1231b319b14343',
                '0253e28ad88a0e30674fd0aa50b9bafae4a7de28d272e6cbcd26bc8343ba4d17'),
            'modern': ('f8c5604450b39bd77509544e3e67ef19b122df3d7c44f34cbe96421c661a23ae',
                'fda2fa6547f0b72dd74d0336567efa1fc64054db4560ef461946af96f274ed55',
                '2acd5bfcae97e407d34acb7af3bec854aad1352587722b74746b6f2bac7dfdd0'),
            'projected': ('a15ab12162930fd08ba7bd2f0960fd8de124b511c2d779e4a52c94bcd26c7956',
                'ae5bd82a2df04f4f5b45255ecbe5248987230a87a174a96e6e5ae69342ee7a75',
                '59f6d6badbc65b4f0b38218d501d4882f63d2c7a90b54b032e1e6308a74f464a')}
        rows = [row(i) for i in range(1, 6)]
        s, p = snapshot(rows), preparation(rows)
        for name, hashes in expected.items():
            with self.subTest(name=name):
                f = frozen(modern=name != 'legacy', projected=name == 'projected')
                initial = inputs.request(f, s, p, [['o1', 'c1'], ['o1', 'c2']])
                follow = inputs.request(f, s, p, [['o1', 'c2']], round_index=1, page_key='synthetic-page',
                    repairs=[dict(object_id='o1', check_id='c2', kind='missing')])
                plan = inputs.pages(f, s, p, input_cap=180000)
                self.assertEqual((digest(initial), digest(follow), digest(plan)), hashes)

    def test_historical_reason_first_initial_repair_and_page_plan_hashes_are_unchanged(self):
        # Captured before either reader-reason experiment, from 49d429949.
        expected = {
            'legacy': ('55afcc3269557a0e2e7d3c3d74bd009df00e455717ab076c47eb23211303be48',
                '397b1e94516fd3a0378459ffaa4b8d578a668729439d44a5edc066f4954d6a2c',
                '491b9846bb9151715e420ef5fda698e4a02252d1f462e28c4a3d595afcd4d4d8'),
            'modern': ('7113bcd6974297c1055af0d0b42a4466fe23fdc4be0f7fde421550d5e07b6c07',
                '696cb4feac0582816f6e3d85b06609970f2ecab10bbb075c9c4f046f4374b9a1',
                'c0934e97e8f8fba599d9adca911696a7867f5be437f0a2ce140c18fe45c6f071'),
            'projected': ('67a4cf458959533affbc9b09c84ffbe6709b33ef6664b90aeac8273592c6ff79',
                'e1bebd0616db593107d0bc0b021272af66d23a6ce8a68603f66c77ca0893f4bd',
                '7b2061b381a8eb195fc92ea59ffeade0ae1de91bb4a136075940978018101f02')}
        rows = [row(i) for i in range(1, 6)]
        s, p = snapshot(rows), preparation(rows)
        for name, hashes in expected.items():
            with self.subTest(name=name):
                f = frozen(modern=name!='legacy', projected=name=='projected', reason_first=True)
                initial = inputs.request(f, s, p, [['o1','c1'],['o1','c2']])
                follow = inputs.request(f, s, p, [['o1','c2']], round_index=1, page_key='synthetic-page',
                    repairs=[dict(object_id='o1',check_id='c2',kind='missing')])
                plan = inputs.pages(f, s, p, input_cap=180000)
                self.assertEqual((digest(initial), digest(follow), digest(plan)), hashes)

    def test_both_field_orders_parse_and_validate_for_all_three_object_types(self):
        old_answer = readback.answer

        def ordered_answer(*args, **kwargs):
            raw = old_answer(*args, **kwargs)
            return dict(object_id=raw['object_id'], check_id=raw['check_id'], basis=raw['basis'],
                scenario='', reason=raw['reason'], label=raw['label'], recommendation=raw['recommendation'])

        for domain, label in (('MEDICATION', '合成用药'), ('CHARGE', '合成收费'), ('LABORATORY', '合成检验')):
            with self.subTest(domain=domain):
                case = readback.TerminalReadbackTests()
                case.domain_type, case.domain_label = domain, label
                try:
                    with patch.object(readback, 'frozen', side_effect=lambda v: frozen(v,
                            modern=True, projected=True, reason_first=True)), patch.object(readback, 'answer', side_effect=ordered_answer):
                        case.setUp()
                    for item in case.ledger:
                        resource = json.loads(item['frozen_input_json'])
                        response = json.loads(item['attempts_json'])[0]['packet_responses'][0]['response']
                        parsed = codec.parse(response, resource['target_pairs'], policy=case.f['output_parse_policy'])
                        reversed_items = [dict(reversed(list(raw.items()))) for raw in json.loads(response['content'])['items']]
                        reversed_result = codec.parse(dict(response, content=json.dumps(dict(items=reversed_items))),
                            resource['target_pairs'], policy=case.f['output_parse_policy'])
                        self.assertEqual(parsed, reversed_result)
                        self.assertIsNone(parsed['error'])
                        self.assertTrue(parsed['rows'])
                    report = json.loads(case.project()['output_object_json'])
                    validate_saved(report)
                    self.assertEqual((report['completion']['model_pairs'], report['completion']['uncompleted_pairs']), (10, 5))
                    self.assertTrue(all(i['object_name'] == label for i in report['items']))
                    model_items = [i for i in report['items'] if i['origin'] == 'model']
                    self.assertEqual(len(model_items), 10)
                    self.assertTrue(all(i['adoption_status'] == 'adopted' for i in model_items))
                    self.assertEqual(sum(i['origin'] == 'host_missing' for i in report['items']), 5)
                finally:
                    case.doCleanups()


if __name__ == '__main__':
    unittest.main()
