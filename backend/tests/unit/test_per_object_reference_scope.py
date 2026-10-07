"""Reference authorization must follow its host delivery path; failures stay local."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import check_items_contract as contract
from app.services.check_items_contract import authorize_source as real_authorize_source
from app.services import record_per_object_fanout as fanout
from app.services.material_blocks import label_catalog
from app.services.document_version_scope_service import CanonicalDocumentScope
from app.services.document_retrieval_gateway import DocumentRetrievalGatewayError
from app.services.common_result_exit_service import verify_submission
from tests.unit import test_check_items_contract as fixture


class ReferenceScopeTests(unittest.TestCase):
    make = fixture.CheckItemsTests.make
    window = fixture.CheckItemsTests.window
    claim = fixture.CheckItemsTests.claim
    row = fixture.CheckItemsTests.row
    append = fixture.CheckItemsTests.append
    finish = fixture.CheckItemsTests.finish

    def setUp(self):
        fixture.CheckItemsTests.setUp(self)
        self.authorize.side_effect = real_authorize_source
        # A real host receipt, owned by this child; no model-supplied scope.
        self.registry.delivery_windows.pop(self.guide_ref)
        self.exact = CanonicalDocumentScope('guide', 'parse', 'projection')
        receipt = self.registry.mint(document_id='guide', document_name='合成指南',
            usage='citation', runtime_owner='tool_runtime', chunk_id='guide-chunk', page_no=1,
            exact_evidence_scope=self.exact, excerpt='合成规范原文', delivery_window=(0, 6),
            origin_run_id='run', channel='search_skill_kb')
        self.guide_ref = receipt.source_ref
        self.registry.return_window(self.guide_ref)
        self.registry.send_window(self.guide_ref, 0, '合成规范原文')
        self.scope = SimpleNamespace(canonical_scopes=[self.exact], approved_derived_scopes=[], seed_scopes=[])
        self.resolve = self.enterContext(patch('app.services.document_retrieval_gateway.resolve_retrieval_scope',
            side_effect=self.resolve_scope))
        self.unknown.return_value = (None, None)

    def resolve_scope(self, conn, auth, requested):
        self.assertEqual((auth.kind, auth.actor_user_id, auth.persisted_run_id), ('skill_run', 'actor', 'run'))
        self.assertEqual(requested.requested_doc_ids, ('guide',))
        # The failure: the unrelated confirmed-label catalogue contains no guide.
        if label_catalog._PURPOSE.get() is not None:
            return SimpleNamespace(canonical_scopes=[], approved_derived_scopes=[], seed_scopes=[])
        return self.scope

    def test_child_bound_guide_uses_search_authorization_and_exact_projection(self):
        self.append([self.row()])
        report = self.finish()['output_object']
        self.assertEqual(report['items'][0]['conclusion_code'], 'issue')
        self.assertEqual(report['items'][0]['basis_status']['reference_original'], 'verified')

    def test_reference_revoked_or_projection_changed_only_downgrades_affected_pair(self):
        for scopes in ([], [CanonicalDocumentScope('guide', 'parse', 'replacement')]):
            self.acc = self.make()
            self.scope.canonical_scopes = scopes
            self.append([self.row(), self.row('o1', code='not_applicable', basis=[self.claim(self.object_ref)])])
            report = self.finish()['output_object']
            self.assertEqual(report['items'][0]['conclusion_code'], 'manual_required')
            self.assertEqual(report['items'][0]['rejected_citations'][0]['code'],
                'check_items_reference_access_or_content_changed')
            self.assertIn('citation_rejected', report['items'][0]['gap_reasons'])
            self.assertEqual(report['items'][2]['conclusion_code'], 'not_applicable')

    def test_revocation_after_append_rechecks_only_affected_saved_pair(self):
        self.append([self.row(), self.row('o1', code='not_applicable', basis=[self.claim(self.object_ref)])])
        self.scope.canonical_scopes = []
        report = self.finish()['output_object']
        self.assertEqual(report['items'][0]['conclusion_code'], 'manual_required')
        self.assertEqual(report['items'][2]['conclusion_code'], 'not_applicable')

    def test_projection_unavailable_is_local_but_run_version_identity_failure_is_fatal(self):
        for error in ('document_scope_unknown', 'projection_scope_missing', 'unclassified_evidence_tier'):
            self.acc = self.make()
            self.resolve.side_effect = DocumentRetrievalGatewayError(error)
            self.append([self.row()])
            self.assertEqual(self.finish()['output_object']['items'][0]['conclusion_code'], 'manual_required')
        for error in ('skill_version_identity_mismatch', 'persisted_run_actor_mismatch', 'run_scope_malformed'):
            self.acc = self.make()
            self.resolve.side_effect = DocumentRetrievalGatewayError(error)
            with self.assertRaises(contract.ItemIdentityError):
                self.append([self.row()])

    def test_unsent_reference_is_local_and_foreign_receipt_is_fatal(self):
        self.registry.delivery_windows[self.guide_ref]['sent_ranges'] = []
        self.append([self.row()])
        self.assertEqual(self.finish()['output_object']['items'][0]['conclusion_code'], 'manual_required')
        self.registry.delivery_windows[self.guide_ref]['source']['origin_run_id'] = 'foreign'
        self.acc = self.make()
        with self.assertRaises(contract.ItemIdentityError):
            self.append([self.row()])

    def test_confirmed_label_receipt_uses_only_label_authorization(self):
        self.registry.delivery_windows[self.guide_ref]['source']['channel'] = 'confirmed_label'
        def resolve(conn, auth, requested):
            self.assertEqual(label_catalog._PURPOSE.get(), ('run', 'actor'))
            return self.scope
        self.resolve.side_effect = resolve
        self.append([self.row()])
        self.assertEqual(self.finish()['output_object']['items'][0]['conclusion_code'], 'issue')
        self.scope.canonical_scopes = []
        self.assertEqual(self.finish()['output_object']['items'][0]['conclusion_code'], 'manual_required')

    def test_parent_adoption_revocation_projects_manual_without_changing_child_seal(self):
        self.append([self.row(), self.row('o1', code='not_applicable', basis=[self.claim(self.object_ref)])])
        result = self.finish()
        original = deepcopy(result)
        self.scope.canonical_scopes = []
        with patch('app.services.patient_record_run_context.start_run_context', return_value=(self.context, {}, {})):
            projected = fanout.reauthorize_child(None, {'run_id':'run'}, result)
        self.assertEqual(result, original)
        self.assertTrue(verify_submission(result, run_id='run', version_id='sv'))
        contract.validate_saved(projected)
        self.assertEqual(projected['items'][0]['conclusion_code'], 'manual_required')
        self.assertEqual(projected['items'][2]['conclusion_code'], 'not_applicable')
        self.assertEqual(projected['completion']['resolved_pairs'], 1)

    def test_supplement_reference_qualification_local_but_patient_material_identity_fatal(self):
        from fastapi import HTTPException
        source=dict(source_kind='supplement', source_role='reference')
        def authorize():
            return real_authorize_source(source,'sup_ref',registry=self.registry,run_id='run',
                context=self.context,conn=None,delivery=self.delivery)
        for error in ('supplement_ref_not_delivered','supplement_range_not_delivered','supplement_receipt_hash_changed'):
            with patch('app.services.material_blocks.supplements.resolve_ref',return_value=(None,error)):
                self.assertEqual(authorize(),error)
        for error in (ValueError('SUPPLEMENT_FILE_HASH_CHANGED'), HTTPException(403,'SUPPLEMENT_FILE_ACCESS_DENIED')):
            with patch('app.services.material_blocks.supplements.resolve_ref',side_effect=error):
                self.assertIsNotNone(authorize())
                source['source_role']='object'
                with self.assertRaises(contract.ItemIdentityError): authorize()
                source['source_role']='reference'
        for error in ('supplement_cross_run','supplement_role_mismatch','supplement_not_frozen'):
            with patch('app.services.material_blocks.supplements.resolve_ref',return_value=(None,error)), \
                 self.assertRaises(contract.ItemIdentityError): authorize()

    def test_label_reader_mints_durable_host_authorization_channel(self):
        from tests.unit.test_label_catalog import reader_fixture, document
        row=dict(name='某药口服溶液',manufacturer='甲厂',specification='5mg')
        with reader_fixture([document(text='【用法用量】每日核对。')],row) as reader:
            reader.registry.windowed_delivery=True
            result=reader(row)
            self.assertTrue(result['results'])
            for hit in result['results']:
                self.assertEqual(reader.registry.delivery_windows[hit['source_ref']]['source']['channel'],'confirmed_label')
