"""Mechanical v24 revision controls; source I/O is the existing fixture boundary.
The reviewer decisions are test inputs, never claims of semantic model success.
"""
import json
import unittest
from backend.tests.unit import test_host_owned_notice as host_notice
from backend.tests.unit.test_chat_review_recovery import bind_dispatch
from app.services.document_source_limited_explanation_service import validate_limited_explanation_publication

class RevisionFailureDisplayTests(unittest.TestCase):
    def test_v24_changed_candidate_requires_new_review_and_publication(self):
        f, original, raw = host_notice.HostNoticeTests().fixture()
        rejected = f.step({'action':'review','review_json':json.dumps(host_notice.HostNoticeTests().response(verdict='unsupported',support='partial'))})
        self.assertEqual('review_rejected', rejected['phase'])
        args={'action':'revise','base_candidate_hash':original['candidate']['candidate_hash'],'explanation_segments':raw}
        invalid=f.step(args)
        self.assertEqual('unchanged_candidate',invalid['protocol_error']['details']['reason'])
        self.assertNotIn('reviewer_context',invalid)
        revised=f.step({**args,'explanation_segments':[{'text':'原资料描述设备检查要求；没有给出拆机方法，本次不能据此提供拆机步骤。','evidence_refs':['unit:first']}]})
        self.assertIn('reviewer_context',revised)
        self.assertNotIn('publication_result',revised)
        self.assertNotEqual(original['candidate']['candidate_hash'],revised['candidate']['candidate_hash'])
        bind_dispatch(f,revised['reviewer_context'])
        approved=f.step({'action':'review','review_json':json.dumps(host_notice.HostNoticeTests().response())})
        pub=approved['publication_result']['publication']
        self.assertEqual('published',pub['status'])
        self.assertEqual(revised['candidate']['candidate_hash'],pub['review']['candidate_hash'])
        validate_limited_explanation_publication(pub,context=f.contract['document_context'])

    def test_v24_repeated_full_replacement_stops_without_new_review(self):
        f, original, raw=host_notice.HostNoticeTests().fixture()
        f.step({'action':'review','review_json':json.dumps(host_notice.HostNoticeTests().response(verdict='unsupported',support='partial'))})
        args={'action':'revise','base_candidate_hash':original['candidate']['candidate_hash'],'explanation_segments':raw}
        first=f.step(args);second=f.step(args)
        self.assertNotIn('reviewer_context',first)
        self.assertNotIn('reviewer_context',second)
        self.assertEqual('agent_controlled_revision_no_progress',second['publication_result']['retrieval_meta']['failure_kind'])
        self.assertEqual('selection_invalid',second['publication_result']['publication']['status'])
