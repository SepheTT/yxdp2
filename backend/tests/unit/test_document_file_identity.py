from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

from app.services import document_file_identity_service as identity
from app.services import document_identity_service as cards
from app.services.document_identity_extractor import snapshot
from app.services.material_blocks import label_catalog


def row():
    value = dict(doc_id='d', source_file_id='f', file_sha256='bytes', active_parse_run_id='p',
        active_retrieval_projection_id='projection', active_projection_hash='hash',
        identity_card_state='confirmed', identity_card_revision=3, doc_type='drug_label', source_version_state='current')
    value['identity_card_json'] = dict(source_snapshot=snapshot(value), product={})
    return value


class FileIdentityTests(unittest.TestCase):
    def test_same_file_reparse_preserves_confirmation_without_rewriting_card(self):
        live = row(); original = deepcopy(live['identity_card_json'])
        live.update(active_parse_run_id='new', active_retrieval_projection_id='new', active_projection_hash='new')
        self.assertEqual(identity.confirmation_state(None, live), 'confirmed')
        self.assertIsNone(label_catalog.qualifies(live))
        self.assertEqual(live['identity_card_json'], original)
        self.assertFalse(identity.projection_matches(original['source_snapshot'], live))

    def test_changed_file_bytes_or_file_id_never_inherits_confirmation(self):
        for change in (dict(file_sha256='changed'), dict(source_file_id='another'), dict(file_sha256=None), dict(source_file_id=None)):
            with self.subTest(change=change):
                live = dict(row(), **change)
                self.assertEqual(identity.confirmation_state(None, live), 'needs_review')
                self.assertEqual(label_catalog.qualifies(live), 'label_source_changed')

    def test_legacy_snapshot_requires_history_for_exact_current_file(self):
        live = row(); saved = live['identity_card_json']['source_snapshot']; saved.pop('source_file_id')
        live.update(active_parse_run_id='new', active_retrieval_projection_id='new', active_projection_hash='new')
        for result, expected in ((None, 'needs_review'), ({'ok': 1}, 'confirmed')):
            with patch.object(identity, 'fetch_one', return_value=result) as read:
                self.assertEqual(identity.confirmation_state(None, live), expected)
                self.assertEqual(read.call_args.args[2], ('d','f','bytes','p','projection','hash'))
        live['file_sha256'] = 'changed'
        with patch.object(identity, 'fetch_one') as read:
            self.assertEqual(identity.confirmation_state(None, live), 'needs_review')
            read.assert_not_called()

    def test_only_automatic_review_is_eligible_and_manual_or_pending_stays_blocked(self):
        for state, automatic, expected in [('needs_review',True,'confirmed'),('needs_review',False,'needs_review'),('pending',True,'pending')]:
            live = dict(row(), identity_card_state=state, _identity_automatic_review=automatic)
            self.assertEqual(identity.confirmation_state(None, live), expected)

    def test_activation_of_same_file_does_not_extract_or_write(self):
        conn = Mock()
        with patch.object(cards,'load_document',return_value=row()), patch.object(cards,'mutate') as mutate:
            cards.refresh_after_activation(conn,'d')
            mutate.assert_not_called()
            conn.execute.assert_not_called()

    def test_file_pin_allows_rebuild_but_rejects_new_file(self):
        live=row(); frozen=dict(source_snapshot=snapshot(live))
        live['active_retrieval_projection_id']='new'
        self.assertTrue(label_catalog.same_file_pin(None,frozen,live))
        live['source_file_id']='other'
        self.assertFalse(label_catalog.same_file_pin(None,frozen,live))

    def test_revision_drift_requires_complete_automatic_or_preference_event_tail(self):
        for result,allowed in [(dict(count=2,safe=True),True),(dict(count=1,safe=True),False),
                               (dict(count=2,safe=False),False),(None,False)]:
            with self.subTest(result=result),patch.object(identity,'fetch_one',return_value=result):
                self.assertEqual(identity.confirmation_revision_matches(None,'d',3,5),allowed)

    def test_live_section_relocation_uses_only_new_projection_and_reports_missing(self):
        from app.services import document_identity_extractor as extractor
        from app.services.document_retrieval_projection_service import chunk_text_hash
        live=row(); live.update(active_parse_run_id='new-p',active_retrieval_projection_id='new-r')
        text='【用法用量】核对原文。'
        hit=dict(chunk_id='new-c',source_unit_id='u',page_no=1,text=text,
            source_ref=dict(char_start=0,char_end=len(text)),evidence_text_hash=chunk_text_hash(text))
        with patch.object(extractor,'fetch_all',return_value=[hit]) as read:
            result=extractor.live_sections(None,live)
        self.assertEqual(read.call_args.args[2],(['d'],['new-p'],['new-r']))
        self.assertEqual(result[0]['fragments'][0]['projection_id'],'new-r')
        self.assertEqual(result[0]['fragments'][0]['chunk_id'],'new-c')
        self.assertTrue(any(s['section_name']=='儿童用药' and s['state']=='missing' for s in result))


class PrepareReadinessTests(unittest.TestCase):
    def test_selected_unavailable_reference_warns_before_generation(self):
        from app.services import general_authoring_service as authoring
        resource=dict(file_id='f', original_name='资料.pdf',source_channel='library_upload',lifecycle_status='active',
                      doc_id='d',doc_type='drug_label',is_searchable=True,index_status='success')
        for changes in [dict(file_sha256='changed'), dict(identity_card_json=None,identity_card_state='pending'),
                        dict(source_version_state='superseded')]:
            with self.subTest(changes=changes), patch.object(authoring,'fetch_one',return_value=resource), \
                 patch('app.services.document_identity_extractor.load_document',return_value=dict(row(),**changes)), \
                 patch('app.services.reference_readiness_service.unavailable', return_value=dict(doc_id='d',display_name='资料.pdf',reason='资料不可用')):
                result = authoring._resolve_resources(None,resources=[dict(file_id='f',role='reference')],user_id='u',is_admin=False)
                self.assertFalse(result[0]['readable'])
                self.assertIn('资料不可用', result[0]['warnings'][0])

    def test_same_file_rebuilt_reference_can_prepare(self):
        from app.services import general_authoring_service as authoring
        resource=dict(file_id='f',original_name='资料.pdf',source_channel='library_upload',lifecycle_status='active',
                      doc_id='d',doc_type='drug_label',is_searchable=True,index_status='success')
        live=row(); live.update(active_parse_run_id='new-p',active_retrieval_projection_id='new-r')
        with patch.object(authoring,'fetch_one',return_value=resource), \
             patch('app.services.document_identity_extractor.load_document',return_value=live), \
             patch('app.services.reference_readiness_service.unavailable',return_value=None), \
             patch('app.services.document_identity_extractor.live_sections',return_value=[dict(state='ready')]):
            self.assertTrue(authoring._resolve_resources(None,resources=[dict(file_id='f',role='reference')],user_id='u',is_admin=False)[0]['readable'])

    def test_confirmed_label_with_no_readable_slice_warns_without_rejecting(self):
        from app.services import general_authoring_service as authoring
        resource=dict(file_id='f',original_name='资料.pdf',source_channel='library_upload',lifecycle_status='active',
                      doc_id='d',doc_type='drug_label',is_searchable=True,index_status='success')
        with patch.object(authoring,'fetch_one',return_value=resource), \
             patch('app.services.document_identity_extractor.load_document',return_value=row()), \
             patch('app.services.reference_readiness_service.unavailable',return_value=dict(doc_id='d',display_name='资料.pdf',reason='没有可读取的激活原文切片')), \
             patch('app.services.document_identity_extractor.live_sections',return_value=[dict(state='unlocatable')]):
            result = authoring._resolve_resources(None,resources=[dict(file_id='f',role='reference')],user_id='u',is_admin=False)
            self.assertFalse(result[0]['readable'])
            self.assertIn('激活原文切片', result[0]['warnings'][0])
