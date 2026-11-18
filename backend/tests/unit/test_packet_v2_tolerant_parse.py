"""Tolerant output parsing, repair isolation and historical replay; synthetic only."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from tests.support.packet_v2 import frozen
from tests.unit import test_packet_v2 as fixture
from app.services import packet_v2_codec as codec, packet_layered_evidence as evidence, packet_v2_input as inputs
from app.services.packet_v2_contract import OUTPUT_PARSE_POLICY, bound_content
from app.services.check_items_contract import digest, validate_saved


class TolerantParseTests(unittest.TestCase):
    setUp = fixture.EvidenceTests.setUp

    def install(self):
        self.f = frozen(modern=True)
        self.s['packet_v2'] = bound_content(self.f)
        self.s['snapshot_hash'] = digest({k:v for k,v in self.s.items() if k != 'snapshot_hash'})
        self.acc.item_snapshot = self.s
        self.req = inputs.request(self.f, self.s, self.p, [['o1','c1'], ['o1','c2']])
        self.acc.item_input.packet_request = self.req
        self.acc.item_input.packet_requests[self.req['request_id']] = self.req
        evidence.mark_sent(self.acc, self.req, self.req['messages'])

    def raw(self, cid='c1', **changes):
        value = dict(object_id='o1', check_id=cid, label='no_concern', scope_code='applicable',
            reason='合成判断', recommendation='', basis=[dict(ref='E0001',role='object_original',quote='合成原行1')])
        value.update(changes)
        return value

    def parse(self, *rows):
        content = '{"items":[' + ','.join(r if isinstance(r,str) else json.dumps(r,ensure_ascii=False) for r in rows) + ']}'
        return codec.parse(dict(content=content,finish_reason='stop'), self.req['manifest']['target_pairs'], policy=OUTPUT_PARSE_POLICY)

    def append(self, parsed):
        self.assertIsNone(parsed['error'])
        for row in parsed['rows']:
            self.assertTrue(self.acc._append_items(codec.submission(row,start_row=len(self.acc.item_rows)))['ok'])

    def test_new_checkpoint_accepts_one_unambiguous_items_container(self):
        raw = self.raw()
        targets = [['o1', 'c1']]
        for value in ([raw], dict(items=[raw], note='附注'), dict(result=dict(items=[raw]))):
            with self.subTest(envelope=type(value).__name__):
                response = dict(content=json.dumps(value), finish_reason='stop', packet_answer_shape_policy='v1')
                parsed = codec.parse(response, targets, policy=OUTPUT_PARSE_POLICY)
                self.assertIsNone(parsed['error'])
                self.assertEqual(parsed['rows'], [raw])
        for value in (dict(items=[raw], result=dict(items=[])), dict(items={}, result=dict(items=[raw])),
                dict(result=dict(items=[raw]), other=dict(items=[])), dict(result=[raw]),
                dict(items=[raw], extra=[self.raw('c2')])):
            response = dict(content=json.dumps(value), finish_reason='stop', packet_answer_shape_policy='v1')
            self.assertEqual(codec.parse(response, targets, policy=OUTPUT_PARSE_POLICY)['error'],
                'packet_answer_shape_invalid')

    def test_equal_duplicate_quote_is_adopted_warned_and_survives_json_requalification(self):
        self.install()
        wire = json.dumps(self.raw(),ensure_ascii=False).replace('"quote": "合成原行1"','"quote": "合成原行1", "quote": "合成原行1"')
        self.append(self.parse(wire,self.raw('c2')))
        item = self.acc.item_rows['o1','c1']
        self.assertEqual(item['adoption_status'],'adopted')
        warning = next(w for w in item['evidence_warnings'] if w['code']=='packet_duplicate_json_key_ignored')
        self.assertEqual(warning['path'],['basis',0,'quote'])
        # Persisted JSON loses Python attributes; explicit host diagnostics must survive.
        self.acc.item_rows = {k:json.loads(json.dumps(v)) for k,v in self.acc.item_rows.items()}
        before = deepcopy(self.acc.item_rows)
        evidence.revalidate(self.acc)
        self.assertEqual(self.acc.item_rows,before)
        report,_ = evidence.report(self.s,self.acc.item_rows,self.acc.item_findings)
        self.assertEqual(validate_saved(json.loads(json.dumps(report))),report)
        self.assertEqual(evidence.repair_targets(self.acc,self.parse(wire,self.raw('c2')),self.req),[])

    def test_conflicting_quote_only_blocks_one_item_and_repairs_without_overwriting_sibling(self):
        self.install()
        wire = json.dumps(self.raw(),ensure_ascii=False).replace('"quote": "合成原行1"','"quote": "合成原行1", "quote": "另一片段"')
        parsed = self.parse(wire,self.raw('c2'))
        self.append(parsed)
        blocked = self.acc.item_rows['o1','c1']
        self.assertEqual(blocked['adoption_status'],'not_adopted')
        self.assertEqual(blocked['format_errors'],['packet_duplicate_json_key_conflict'])
        self.assertEqual(blocked['hard_failures'],[])
        sibling = deepcopy(self.acc.item_rows['o1','c2'])
        self.assertEqual(sibling['adoption_status'],'adopted')
        evidence.revalidate(self.acc)
        self.assertEqual(self.acc.item_rows['o1','c1'],blocked)
        repairs = evidence.repair_targets(self.acc,parsed,self.req)
        self.assertEqual([(r['object_id'],r['check_id'],r['kind']) for r in repairs],[('o1','c1','format_menu')])
        follow = inputs.request(self.f,self.s,self.p,[['o1','c1']],round_index=1,repairs=repairs)
        self.acc.item_input.packet_request = follow
        self.acc.item_input.packet_requests[follow['request_id']] = follow
        evidence.mark_sent(self.acc,follow,follow['messages'])
        self.acc._append_items(codec.submission(self.raw(),start_row=len(self.acc.item_rows)))
        repaired = self.acc.item_rows['o1','c1']
        self.assertEqual(repaired['adoption_status'],'adopted')
        self.assertEqual(repaired['prior_answers'][0]['parse_diagnostics'],blocked['parse_diagnostics'])
        self.assertEqual(self.acc.item_rows['o1','c2'],sibling)

    def test_duplicate_identity_keys_do_not_choose_an_owner_or_discard_siblings(self):
        self.install()
        wire = json.dumps(self.raw()).replace('"object_id": "o1"','"object_id": "o1", "object_id": "o2"')
        parsed = self.parse(wire,self.raw('c2'))
        self.append(parsed)
        self.assertEqual(parsed['missing'],[['o1','c1']])
        self.assertEqual(list(self.acc.item_rows),[('o1','c2')])
        repairs = evidence.repair_targets(self.acc,parsed,self.req)
        self.assertEqual([(r['object_id'],r['check_id']) for r in repairs],[('o1','c1')])

    def test_page_duplicate_values_are_type_aware_and_ambiguous_containers_still_fail(self):
        self.install()
        parsed = codec.parse(dict(content='{"items":[],"items":[]}'),[],policy=OUTPUT_PARSE_POLICY)
        self.assertIsNone(parsed['error'])
        for wire in ('{"items":[],"items":[{}]}','{"items":[', '{"items":NaN}'):
            self.assertTrue(codec.parse(dict(content=wire),[],policy=OUTPUT_PARSE_POLICY)['error'])
        for first,last,same in [('true','1',False),('1','1.0',False),('null','null',True),
                                ('{"a":[1,true]}','{"a":[1,true]}',True)]:
            wire = json.dumps(self.raw()).replace('"reason": "\\u5408\\u6210\\u5224\\u65ad"',
                '"reason":'+first+',"reason":'+last)
            result = self.parse(wire)
            diagnostics = getattr(result['rows'][0],'parse_diagnostics')
            self.assertEqual(any(d['code']=='packet_duplicate_json_key_conflict' for d in diagnostics),not same)
        with self.assertRaisesRegex(ValueError,'packet_duplicate_json_key'):
            json.loads('{"a":1,"a":1}',object_pairs_hook=codec.unique_keys)

    def test_equal_identity_and_container_duplicates_warn_without_becoming_duplicate_answers(self):
        self.install()
        wire = json.dumps(self.raw(),ensure_ascii=False).replace('"object_id": "o1"',
            '"object_id": "o1", "object_id": "o1"')
        content = '{"items":['+wire+'],"items":['+wire+']}'
        parsed = codec.parse(dict(content=content),self.req['manifest']['target_pairs'],policy=OUTPUT_PARSE_POLICY)
        self.append(parsed)
        item = self.acc.item_rows['o1','c1']
        self.assertEqual(item['adoption_status'],'adopted')
        self.assertEqual([w['path'] for w in item['evidence_warnings'] if w['code']=='packet_duplicate_json_key_ignored'],
            [['items'],['object_id']])

    def test_conflicting_quote_cannot_make_an_unsent_reference_eligible_for_repair(self):
        self.install()
        raw = self.raw();raw['basis'][0]['ref'] = 'E9999'
        wire = json.dumps(raw,ensure_ascii=False).replace('"quote": "合成原行1"',
            '"quote": "合成原行1", "quote": "另一片段"')
        parsed = self.parse(wire,self.raw('c2'))
        self.append(parsed)
        item = self.acc.item_rows['o1','c1']
        self.assertIn('source_ref_unknown_or_unsent',item['hard_failures'])
        self.assertIn('packet_duplicate_json_key_conflict',item['format_errors'])
        self.assertEqual(evidence.repair_targets(self.acc,parsed,self.req),[])

    def test_extra_basis_keys_are_ignored_but_raw_answer_and_warnings_are_retained(self):
        self.install()
        raw = self.raw()
        raw['basis'][0].update(comment='合成备注',source={'ignored':True})
        self.append(self.parse(raw,self.raw('c2')))
        item = self.acc.item_rows['o1','c1']
        self.assertEqual(item['adoption_status'],'adopted')
        self.assertEqual(item['raw_answer'],raw)
        self.assertIn(dict(code='basis_extra_fields_ignored',basis_index=0,fields=['comment','source']),item['evidence_warnings'])
        self.assertEqual(item['rejected_citations'],[])

    def test_ignored_keys_never_bypass_unsent_range_object_acl_or_delivery_gates(self):
        self.install()
        cases = [(dict(ref='E9999'),'source_ref_unknown_or_unsent'),
                 (dict(start=0,end=9999),'explicit_range_not_sent'),
                 (dict(ref='E0002'),'object_or_evidence_role_mismatch')]
        for changes,code in cases:
            with self.subTest(code=code):
                raw = self.raw()
                raw['basis'][0].update(extra='ignored',**changes)
                item = evidence.qualify(self.acc,codec.submission(raw,start_row=0)['rows'][0],self.req)[0]
                self.assertEqual(item['adoption_status'],'rejected')
                self.assertIn(code,item['hard_failures'])
                self.assertEqual(evidence.repair_targets(self.acc,self.parse(raw),self.req)[0]['check_id'],'c2')
        with patch('app.services.check_items_contract.authorize_source',return_value='source_acl_denied'):
            raw = self.raw();raw['basis'][0]['extra'] = True
            item = evidence.qualify(self.acc,codec.submission(raw,start_row=0)['rows'][0],self.req)[0]
            self.assertIn('source_acl_denied',item['hard_failures'])
        self.acc.item_input.packet_sent_requests.clear()
        with self.assertRaisesRegex(ValueError,'packet_request_not_sent'):
            evidence.qualify(self.acc,codec.submission(self.raw(),start_row=0)['rows'][0],self.req)

    def test_historical_policy_and_saved_report_bytes_stay_unchanged(self):
        # The legacy frozen snapshot has no output_parse_policy, even under new code.
        self.assertNotIn('output_parse_policy',self.s['packet_v2'])
        raw = dict(self.raw(),scope='applicable');raw.pop('scope_code')
        raw['basis'][0]['extra'] = True
        envelope = codec.submission(raw,start_row=0)['rows'][0]
        item,record = evidence.qualify(self.acc,envelope,self.req)
        self.assertEqual(item['hard_failures'],['invalid_basis_claim'])
        self.acc.item_rows['o1','c1'] = item;self.acc.item_findings['o1','c1'] = record
        before = json.dumps(evidence.report(self.s,self.acc.item_rows,self.acc.item_findings)[0],sort_keys=True)
        evidence.revalidate(self.acc)
        after = json.dumps(evidence.report(self.s,self.acc.item_rows,self.acc.item_findings)[0],sort_keys=True)
        self.assertEqual(before,after)
        wire = '{"items":[],"items":[]}'
        self.assertEqual(codec.parse(dict(content=wire),[])['error'],'packet_invalid_json')
        self.assertEqual(frozen(modern=True)['output_parse_policy'],OUTPUT_PARSE_POLICY)

    def test_truncation_discards_even_complete_or_ambiguous_rows_and_marks_all_targets_missing(self):
        self.install()
        targets=self.req['manifest']['target_pairs']
        conflicting=json.dumps(self.raw()).replace('"object_id": "o1"',
            '"object_id": "o1", "object_id": "other"')
        contents=[json.dumps(dict(items=[self.raw(),self.raw('c2')])),
            '{"items":['+json.dumps(self.raw())+','+conflicting+',',
            json.dumps(dict(items=[self.raw(object_id='other'),self.raw(basis=[dict(ref='E9999',quote='伪造')])]))]
        for policy in (None,OUTPUT_PARSE_POLICY):
            for finish in ('length','max_tokens'):
                for content in contents:
                    with self.subTest(policy=policy,finish=finish,content_length=len(content)):
                        parsed=codec.parse(dict(content=content,finish_reason=finish),targets,policy=policy)
                        self.assertEqual(parsed,dict(error='output_truncated',rows=[],missing=targets,extras=[]))
                        self.assertEqual([(r['object_id'],r['check_id']) for r in evidence.repair_targets(self.acc,parsed,self.req)],
                            [tuple(p) for p in targets])
                        self.assertEqual(self.acc.item_rows,{})


if __name__ == '__main__':
    unittest.main()
