"""Frozen input projection and host citation roles; synthetic originals only."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.support.packet_v2 import frozen, snapshot, preparation, row, version
from tests.unit import test_packet_v2 as evidence_fixture
from app.services import packet_v2_input as inputs, packet_layered_evidence as evidence
from app.services.packet_v2_codec import parse, submission, host_role
from app.services.packet_v2_contract import INPUT_PROJECTION, CITATION_ROLE_POLICY, bound_content, digest_text
from app.services.check_items_contract import digest, ItemIdentityError, validate_saved
from app.services.packet_v2_background import publics, dumps, serialize_spans


def fixture():
    v = version()
    rule = '合成完整规则：保留否定、时间、限定及更正；不要从背景推定本条事实。'
    start = len(v['logic_notes'])+1
    v['logic_notes'] += '\n'+rule
    v['skill_config']['local_rules'][0]['text'] = rule
    v['skill_config']['local_rules'][0]['source_locator'] = dict(path='logic_notes',start=start,
        end=start+len(rule),text_hash=digest_text(rule))
    v['skill_config']['shared_instructions'] = '共同要求\n'+rule+'\n逐项适用\n'+rule
    for check in v['output_schema']['result_contract']['checks']:
        check.update(instruction='核对本项：'+rule, local_instructions=rule, source_quote='保留否定')
    f = frozen(v, modern=True, projected=True)
    rows = [row(1), row(2)]
    s, p = snapshot(rows, v), preparation(rows)
    p['materials'][-1]['text'] = rule
    p['materials'].append(dict(kind='rule',text=f['shared_instructions'],object_ids=[],check_ids=s['check_ids']))
    for check in f['checks']:
        p['materials'].append(dict(kind='rule', text='\n'.join(check[k] for k in
            ('instruction','local_instructions','source_quote')), object_ids=[],check_ids=[check['check_id']]))
    s['packet_v2'] = bound_content(f)
    s['snapshot_hash'] = digest({k:v for k,v in s.items() if k != 'snapshot_hash'})
    return f, s, p, rule


def refresh_manifest(manifest, body):
    """Adversary may recompute JSON spans and hashes, but not host originals."""
    messages = json.loads(manifest['serialized_messages'])
    messages[1]['content'], spans = serialize_spans(body)
    manifest['serialized_messages'] = dumps(messages)
    manifest['messages_hash'] = digest(manifest['serialized_messages'])
    public_map = {p['ref']:(p, paths) for p,paths in publics(body)}
    for entry in manifest['entries']:
        public, paths = public_map[entry['ref']]
        if public['kind'] in ('rule','local_rule'):
            _, paths = inputs._author_original(public['ref'], public_map)
        entry['fragments'] = [dict(path=list(path),message_index=1,start=spans[path][0],end=spans[path][1],
            serialized_hash=digest(messages[1]['content'][slice(*spans[path])])) for path in paths]
    manifest['manifest_hash'] = digest({k:v for k,v in manifest.items() if k != 'manifest_hash'})


class ProjectionTests(unittest.TestCase):
    def test_author_bytes_are_sent_once_and_every_alias_resolves_to_the_original(self):
        f,s,p,rule = fixture()
        original = deepcopy(p)
        request = inputs.request(f,s,p,[['o1','c1'],['o1','c2']])
        body = json.loads(request['messages'][1]['content'])
        self.assertEqual(request['messages'][1]['content'].count(rule), 1)
        self.assertEqual(p, original)
        public_map = {m['ref']:(m, paths) for m,paths in publics(body)}
        for ref,material in request['manifest']['host_map'].items():
            if material['kind'] in ('rule','local_rule'):
                restored, paths = inputs._author_original(ref, public_map)
                self.assertEqual(restored, material['text'])
                self.assertTrue(paths)
        self.assertTrue(all(isinstance(c['instruction'],dict) for t in body['targets'] for c in t['checks']))
        self.assertNotIn('"role":', request['messages'][0]['content'])
        self.assertNotIn('basis_roles', request['messages'][1]['content'])
        self.assertEqual(inputs.validate_manifest(request['manifest']), request['messages'])

    def test_narrative_audit_stays_on_host_and_relations_bind_before_projection(self):
        f,s,p,_ = fixture()
        for index in range(2):
            p['materials'].append(dict(kind='narrative',text=f'合成叙述{index}',object_ids=[],
                column_ids=['a','b'],check_ids=['c1','c2'],annotations=[dict(segment_id='segment',proposal_index=index,
                    column_ids=['b','a'] if not index else ['a'],check_ids=['c2','c1'],
                    assertion_state='explicit_absent',event_time_text='昨日',event_time_verified=False,
                    relation=None if not index else dict(kind='corrects',target_indexes=[0]))]))
        p['coverage']['columns'] = [dict(column_id='a',quality_warnings=[dict(discarded=[dict(
            segment_id='segment',proposal_index=7,code='not_found')])])]
        before = deepcopy(p)
        req = inputs.request(f,s,p,[['o1','c1'],['o1','c2']])
        body = json.loads(req['messages'][1]['content'])
        self.assertNotIn('segment_id', req['messages'][1]['content'])
        self.assertNotIn('proposal_index', req['messages'][1]['content'])
        narrative = [m for m in body['materials'] if m['kind']=='narrative']
        plain, related = [m['annotations'][0] for m in narrative]
        self.assertNotIn('column_ids', plain)
        self.assertNotIn('check_ids', plain)
        self.assertEqual(plain['assertion_state'],'explicit_absent')
        self.assertEqual(plain['event_time_text'],'昨日')
        self.assertEqual(related['column_ids'],['a'])
        self.assertEqual(related['relation']['target_refs'],[narrative[0]['ref']])
        self.assertEqual(related['check_ids'],['c2','c1'])
        self.assertEqual(p,before)
        self.assertTrue(all('segment_id' in a for m in req['manifest']['host_map'].values()
            for a in m.get('annotations',[])))
        inputs.validate_manifest(req['manifest'])

    def test_manifest_rejects_changed_author_bytes_aliases_metadata_and_target_link(self):
        f,s,p,_ = fixture()
        request = inputs.request(f,s,p,[['o1','c1']])
        for kind in ('text','alias','metadata','instruction','annotation'):
            with self.subTest(kind=kind):
                m = deepcopy(request['manifest'])
                body = json.loads(json.loads(m['serialized_messages'])[1]['content'])
                authors = [a for a in body['materials'] if a['kind'] in ('rule','local_rule')]
                if kind == 'text':
                    next(a for a in authors if 'text' in a)['text'] += '伪造'
                elif kind == 'alias':
                    next(a for a in authors if 'text_parts' in a)['text_parts'] = ['伪造']
                elif kind == 'metadata':
                    authors[0]['check_ids'] = ['foreign']
                elif kind == 'instruction':
                    body['targets'][0]['checks'][0]['instruction'] = dict(ref=authors[0]['ref'])
                else:
                    authors[0]['annotations'] = [dict(assertion_state='present')]
                refresh_manifest(m,body)
                with self.assertRaises(ItemIdentityError):
                    inputs.validate_manifest(m)

    def test_no_cycles_foreign_kind_or_invalid_ranges_in_author_references(self):
        for part in (dict(ref='E0001'),dict(ref='E9999'),dict(ref='E0002'),
                     dict(ref='E0003',start=-1,end=1),dict(ref='E0003',start=False,end=1)):
            with self.subTest(part=part), self.assertRaises(ItemIdentityError):
                inputs._author_original('E0001',{
                    'E0001':(dict(kind='rule',text_parts=[part]),[('materials',0)]),
                    'E0002':(dict(kind='narrative',text='背景'),[('materials',1)]),
                    'E0003':(dict(kind='local_rule',text='合成原文'),[('materials',2)])})

    def test_freeze_bound_identity_and_followup_keep_both_contracts(self):
        f,s,p,_ = fixture()
        self.assertEqual(f['input_projection'], INPUT_PROJECTION)
        self.assertEqual(f['citation_role_policy'], CITATION_ROLE_POLICY)
        for key in ('input_projection','citation_role_policy'):
            old = deepcopy(f);old.pop(key)
            self.assertNotEqual(digest(bound_content(old)),digest(bound_content(f)))
        first = inputs.request(f,s,p,[['o1','c1']])
        acc = SimpleNamespace(item_snapshot=s,item_input=SimpleNamespace(scope_annotations={}))
        repairs = evidence.repair_targets(acc,dict(rows=[],candidates=[],missing=[['o1','c1']]),first)
        follow = inputs.request(f,s,p,[['o1','c1']],round_index=1,repairs=repairs)
        self.assertNotEqual(first['request_id'],follow['request_id'])
        a,b = [json.loads(r['messages'][1]['content']) for r in (first,follow)]
        b.pop('repair_requests')
        self.assertEqual(a,b)
        for req in (first,follow):
            inputs.validate_manifest(req['manifest'])
            for key in ('input_projection','citation_role_policy'):
                self.assertEqual(req['request_identity'][key],f[key])
        rebuilt = inputs.request(json.loads(dumps(f)),json.loads(dumps(s)),json.loads(dumps(p)),[['o1','c1']])
        self.assertEqual(first,rebuilt)

    def test_instruction_without_a_prepared_rule_still_has_one_authoritative_body(self):
        f,s,p,_ = fixture()
        p['materials'] = [m for m in p['materials'] if m['kind']=='source_row']
        request = inputs.request(f,s,p,[['o1','c1']])
        self.assertEqual(inputs.validate_manifest(request['manifest']),request['messages'])
        body = json.loads(request['messages'][1]['content'])
        link = body['targets'][0]['checks'][0]['instruction']
        mapping = {m['ref']:(m,paths) for m,paths in publics(body)}
        self.assertEqual(inputs._author_original(link['ref'],mapping)[0],f['checks'][0]['instruction'])

    def test_background_v3_and_original_rows_both_verify_under_new_contract(self):
        f,s,p,_ = fixture()
        for encoded in (False,True):
            with self.subTest(encoded=encoded),patch.object(inputs,'plain_fits',return_value=not encoded):
                request = inputs.request(f,s,p,[['o1','c1']])
                self.assertEqual(inputs.validate_manifest(request['manifest']),request['messages'])
                background = json.loads(request['messages'][1]['content'])['background_do_not_answer']
                if not isinstance(background,dict):
                    self.assertEqual(background[0]['object_ids'],['o2'])


class HostRoleTests(unittest.TestCase):
    setUp = evidence_fixture.EvidenceTests.setUp

    def install(self):
        f,self.s,self.p,_ = fixture()
        self.p['materials'].extend([
            dict(kind='narrative',text='合成叙述原文',object_ids=[],check_ids=['c1']),
            dict(kind='reference',text='合成资料原文',object_ids=[],check_ids=['c1'])])
        self.acc.item_snapshot = self.s
        self.req = inputs.request(f,self.s,self.p,[['o1','c1'],['o2','c1']])
        self.acc.item_input.packet_request = self.req
        self.acc.item_input.packet_requests[self.req['request_id']] = self.req
        evidence.mark_sent(self.acc,self.req,self.req['messages'])
        return f

    def qualify(self,basis,**extra):
        raw = dict(object_id='o1',check_id='c1',label='no_concern',reason='合成判断',recommendation='',basis=basis,**extra)
        return evidence.qualify(self.acc,submission(raw,start_row=0)['rows'][0],self.req)[0]

    def test_each_identity_owns_its_role_including_another_target(self):
        for kind,ids,expected in [('target_row',['o1'],'object_original'),('target_row',['o2'],'background'),
            ('background_row',['o1'],'background'),('narrative',[],'background'),
            ('reference',[],'reference_original'),('local_rule',[],'local_rule_original'),
            ('rule',[],'local_rule_original'),('calculation',['o1'],'calculation'),('calculation',['o2'],None)]:
            with self.subTest(kind=kind,ids=ids):
                self.assertEqual(host_role(dict(wire_kind=kind,object_ids=ids),'o1'),expected)

    def test_missing_and_wrong_roles_are_accepted_and_only_differences_are_recorded(self):
        self.install()
        for ref,m in self.req['manifest']['host_map'].items():
            for role in (None,'object_original','narrative','reference_original',{'invalid':'role'}):
                with self.subTest(ref=ref,role=role):
                    claim = dict(ref=ref,quote=m['text'])
                    if role is not None:
                        claim['role'] = role
                    item = self.qualify([claim])
                    self.assertEqual(item['adoption_status'],'adopted')
                    canonical = host_role(m,'o1')
                    self.assertEqual(item['basis'][0]['role'],canonical)
                    overrides = [w for w in item['evidence_warnings'] if w['code']=='evidence_role_overridden']
                    self.assertEqual(len(overrides),int(role is not None and role != canonical))
                    self.assertEqual(item['raw_answer']['basis'],[claim])

    def test_unsent_forged_range_cross_object_and_authority_faults_stay_hard(self):
        self.install()
        for claim,code in [(dict(ref='E9999',quote='合成'),'source_ref_unknown_or_unsent'),
            (dict(ref='E0001',quote='合成原行1',start=0,end=999),'explicit_range_not_sent')]:
            with self.subTest(code=code):
                item = self.qualify([claim])
                self.assertEqual(item['adoption_status'],'rejected')
                self.assertIn(code,item['hard_failures'])
        with patch('app.services.check_items_contract.authorize_source',return_value='source_acl_denied'):
            self.assertIn('source_acl_denied',self.qualify([dict(ref='E0001',quote='合成原行1')])['hard_failures'])
        foreign = dict(object_id='foreign',check_id='c1',label='no_concern',reason='合成判断',recommendation='',basis=[])
        parsed = parse(dict(content=dumps(dict(items=[foreign])),finish_reason='stop'),self.req['manifest']['target_pairs'])
        self.assertEqual(parsed['rows'],[])
        result = self.acc._append_items(submission(foreign,start_row=0))
        self.assertEqual(result['rejected_rows'],[dict(code='unknown_object_or_check')])

    def test_unmatched_literal_quote_stays_a_warning_under_tiered_policy(self):
        # User 11-08 tiered policy: fabrication-type faults are hard; an
        # unmatched literal on a sent, in-scope source is flagged only.
        self.install()
        item = self.qualify([dict(ref='E0001',quote='从未实送的原句')])
        self.assertEqual(item['adoption_status'],'adopted')
        self.assertIn('literal_quote_unverified',[w['code'] for w in item['evidence_warnings']])

    def test_foreign_calculation_is_not_reclassified_as_background(self):
        f = self.install()
        self.p['materials'].append(dict(kind='calculation',text='合成计算',object_ids=['o2'],check_ids=['c1']))
        self.req = inputs.request(f,self.s,self.p,[['o1','c1'],['o2','c1']])
        self.acc.item_input.packet_request = self.req
        self.acc.item_input.packet_requests[self.req['request_id']] = self.req
        evidence.mark_sent(self.acc,self.req,self.req['messages'])
        ref = next(r for r,m in self.req['manifest']['host_map'].items() if m['kind']=='calculation')
        item = self.qualify([dict(ref=ref,role='background',quote='合成计算')])
        self.assertEqual(item['adoption_status'],'rejected')
        self.assertIn('object_or_evidence_role_mismatch',item['hard_failures'])

    def test_missing_object_original_is_a_warning_and_role_fault_does_not_trigger_repair(self):
        self.install()
        raw = dict(object_id='o1',check_id='c1',label='no_concern',reason='合成判断',recommendation='',
            basis=[dict(ref='E0002',role='object_original',quote='合成原行2')])
        item = evidence.qualify(self.acc,submission(raw,start_row=0)['rows'][0],self.req)[0]
        self.assertEqual(item['adoption_status'],'adopted')
        self.assertIn('object_original_basis_missing',[w['code'] for w in item['evidence_warnings']])
        parsed = dict(rows=[raw],candidates=[raw],missing=[['o2','c1']])
        repairs = evidence.repair_targets(self.acc,parsed,self.req)
        self.assertEqual([(r['object_id'],r['check_id']) for r in repairs],[('o2','c1')])

    def test_requalification_and_saved_report_preserve_the_frozen_policy(self):
        self.install()
        item = self.qualify([dict(ref='E0002',role='narrative',quote='合成原行2')])
        key = ('o1','c1')
        self.acc.item_rows[key] = item
        self.acc.item_findings[key] = evidence.finding(item)
        before = deepcopy(item)
        evidence.revalidate(self.acc)
        self.assertEqual(before,self.acc.item_rows[key])
        report,_ = evidence.report(self.s,self.acc.item_rows,self.acc.item_findings)
        self.assertEqual(validate_saved(json.loads(dumps(report))),report)
        self.s['packet_v2'].pop('citation_role_policy')
        with self.assertRaisesRegex(ItemIdentityError,'packet_projection_contract_mismatch'):
            self.qualify([])


if __name__ == '__main__':
    unittest.main()
