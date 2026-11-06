"""Search objects are not affirmative patient facts; receipts never license those facts."""
from tests.support import test_env  # noqa: F401
import json
import unittest

from app.services.check_items_contract import literal_gaps
from app.services.evidence_floor_service import qualify_item
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.material_blocks.assembly import DeliverySet
from app.services.tool_runtime.document_delivery import DocumentDelivery


CONTEXT = dict(general_run_id='run', encounter_id='enc', version_id='v', parse_run_id='p')
WORDS = ['抗血小板', '抗凝', 'NSAIDs', '阿司匹林', '氯吡格雷', '华法林', '激素']


def search_payload(**changes):
    return dict(dict(ok=True, status='complete', **CONTEXT, items=[], total=0,
        has_more=False, search_scope=dict(kind='whole_record', document_types=[], record_document_ids=[])),
        **changes)


def draft(reason):
    return dict(object_id='o', check_id='c', conclusion_code='issue', conclusion='需核查适应证',
        reason='【问题提示】' + reason, recommendation='请核查')


BASIS = [dict(role='object_original', quote='择期手术，生命体征平稳。'),
         dict(role='reference_original', quote='须按适应证选择治疗。')]
CHECK = dict(assessed_basis_roles=['object_original', 'reference_original'], scope_basis_roles=['object_original'])


class ExclusionMentionsTests(unittest.TestCase):
    def delivery(self):
        return DocumentDelivery(HostReceiptRegistry(request_id='run', run_id='run', scope='skill_kb'), None, [])

    def observe(self, delivery, payload=None, words=WORDS, send=True):
        payload = payload if payload is not None else search_payload()
        delivery.returned('patient_record_search', payload, dict(keywords=words))
        if send:
            delivery.input_sent([dict(role='tool', content=json.dumps(payload, ensure_ascii=False))])
        return delivery

    def qualify(self, text, delivery):
        row = draft(text)
        gaps = literal_gaps(row, BASIS, searches=delivery.search_mentions.receipts)
        return qualify_item(row, CHECK, BASIS, literal_gaps=gaps)[0]

    def test_saved_search_list_reproduction(self):
        text = ('检索抗血小板、抗凝、NSAIDs、阿司匹林、氯吡格雷、华法林、激素等关键词'
                '仅命中鼻喷激素，未见长期 NSAIDs、抗血小板/抗凝药或大剂量糖皮质激素。')
        row = self.qualify(text, self.observe(self.delivery(), search_payload(total=3)))
        self.assertEqual(row['conclusion_code'], 'issue')
        self.assertEqual(row['unverified_mentions'], [])

    def test_zero_hit_exclusions_and_purpose_lookup(self):
        delivery = self.observe(self.delivery())
        for text in ('病历中未见阿司匹林。', '未使用阿司匹林、氯吡格雷。',
                     '均未检索到阿司匹林/华法林的用药目的或继续治疗原因记载。',
                     '检索过阿司匹林，病历中未见。', '查过阿司匹林，病历中没有。',
                     '病历中没有阿司匹林。'):
            with self.subTest(text=text):
                self.assertEqual(self.qualify(text, delivery)['conclusion_code'], 'issue')

    def test_affirmations_cannot_hide_behind_negation_or_search(self):
        delivery = self.observe(self.delivery())
        for text in ('患者使用阿司匹林，未见出血。', '未见出血，患者服用阿司匹林。',
                     '未见阿司匹林停用。', '未见阿司匹林疗效不佳。',
                     '查过阿司匹林，没有停用。', '没有停用阿司匹林。',
                     '并非未使用阿司匹林。', '不能排除使用阿司匹林。',
                     '并非没有阿司匹林。', '没有未使用阿司匹林。',
                     '未发现没有阿司匹林。', '未检索到未使用阿司匹林。', '是否未见阿司匹林。',
                     '患者曾用但当前未见阿司匹林。', '患者曾用但当前病历中未见阿司匹林。',
                     '检索阿司匹林后确认患者使用阿司匹林。',
                     '检索阿司匹林仅命中鼻喷激素；患者实际服用阿司匹林。'):
            with self.subTest(text=text):
                row = self.qualify(text, delivery)
                self.assertEqual(row['conclusion_code'], 'manual_required')
                self.assertIn('literal_claim_unverified', row['gap_reasons'])

    def test_no_receipt_unknown_name_alias_and_numeric_claims_stay_manual(self):
        for text, words in [('未见阿司匹林。', []), ('未见氯吡格雷。', ['阿司匹林']),
                            ('未见 aspirin。', ['阿司匹林']),
                            ('未见阿司匹林。术后2天。', WORDS)]:
            with self.subTest(text=text, words=words):
                self.assertEqual(self.qualify(text, self.observe(self.delivery(), words=words))[
                    'conclusion_code'], 'manual_required')

    def test_failed_partial_foreign_unsent_and_modified_receipts_grant_nothing(self):
        for payload in (search_payload(ok=False), search_payload(status='partial'),
                        search_payload(general_run_id='other'), search_payload(has_more=True),
                        search_payload(unsearched_pages=[2])):
            with self.subTest(payload=payload):
                self.assertEqual(self.qualify('未见阿司匹林。', self.observe(self.delivery(), payload))[
                    'conclusion_code'], 'manual_required')
        delivery = self.observe(self.delivery(), send=False)
        self.assertEqual(self.qualify('未见阿司匹林。', delivery)['conclusion_code'], 'manual_required')
        delivery.input_sent([dict(role='tool', content=json.dumps(search_payload(total=1)))])
        self.assertEqual(self.qualify('未见阿司匹林。', delivery)['conclusion_code'], 'manual_required')

    def test_hit_receipt_does_not_prove_absence(self):
        delivery = self.observe(self.delivery(), search_payload(total=1))
        self.assertEqual(self.qualify('未见阿司匹林。', delivery)['conclusion_code'], 'manual_required')

    def test_scoped_search_does_not_license_record_wide_absence(self):
        payload = search_payload(search_scope=dict(kind='documents', document_types=['病程'], record_document_ids=[]))
        delivery = self.observe(self.delivery(), payload)
        self.assertEqual(self.qualify('病历中未见阿司匹林。', delivery)['conclusion_code'], 'manual_required')

    def test_search_provenance_keeps_scope_and_never_becomes_patient_fact(self):
        from app.services.patient_record_result_contract import _check_prose, _drug_matcher
        payload = search_payload(search_scope=dict(kind='documents', document_types=['病程'], record_document_ids=[]))
        delivery = self.observe(self.delivery(), payload)
        issue = dict(problem='', trigger='', reasoning='病程中未检索到阿司匹林的用药目的记载。', recommendation='')
        matcher, names = _drug_matcher([])
        mentions, gaps = _check_prose(issue, [], [], matcher, names, searches=delivery.search_mentions.receipts)
        self.assertEqual(gaps, [])
        self.assertEqual(mentions[0]['matched_against'], 'search')
        receipt = mentions[0]['search_evidence']
        self.assertEqual(receipt['search_scope'], payload['search_scope'])
        self.assertEqual(receipt['general_run_id'], 'run')
        self.assertEqual(len(receipt['payload_hash']), 64)
        self.assertTrue(any(s.get('step') == 'search_mention_delivery' and s['payload_hash'] == receipt['payload_hash']
                            for s in delivery.steps))

    def test_legacy_actual_send_observer_also_requires_a_returned_search(self):
        from tests.unit.test_record_skill_input import RecordSkillInputTests
        fixture = RecordSkillInputTests('test_completion_annotation_failure_still_finishes_real_record_input')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        reader = fixture.make()
        payload = search_payload(**fixture.context)
        reader.returned('patient_record_search', payload, dict(keywords=['阿司匹林']))
        self.assertFalse(reader.delivery.search_mentions.receipts)
        reader.input_sent([dict(role='tool', content=json.dumps(payload))])
        self.assertEqual(self.qualify('未见阿司匹林。', reader.delivery)['conclusion_code'], 'issue')

    def test_unobserved_legacy_payload_has_no_authority(self):
        self.assertEqual(DeliverySet(CONTEXT).search_mentions.receipts, [])
        delivery = DeliverySet({})
        delivery.search_mentions.returned('patient_record_search', search_payload(), dict(keywords=WORDS))
        delivery.search_mentions.sent(search_payload())
        self.assertEqual(delivery.search_mentions.receipts, [])
