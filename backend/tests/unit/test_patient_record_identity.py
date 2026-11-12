"""M1.3 source fidelity and explicit identity confirmation contracts."""
from tests.support import test_env  # noqa: F401
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from tests.unit import test_patient_record_api as api_tests

FIXTURES = Path(__file__).parents[1] / 'fixtures/patient_identity'
ROOT = '/api/v1/patient-records'


class ExtractionTests(unittest.TestCase):
    def test_actual_sample_homepages(self):
        from app.services.patient_record_identity import extract_rules
        from tests.support.patient_record_real_fixture import resolve_real_fixture
        fixtures = resolve_real_fixture('patient_identity', required='sample1.json')
        for n, number, count in [(1, '1217263', '2'), (2, '590905', '7'), (3, '124010052', None)]:
            page = json.loads((fixtures / f'sample{n}.json').read_text())
            values = extract_rules(page)
            pairs = {(v['field'], v['value']) for v in values}
            self.assertIn(('medical_record_no', number), pairs)
            if count:
                self.assertIn(('admission_count', count), pairs)
            else:
                self.assertFalse(any(v['field'] == 'admission_count' for v in values))
            for v in values:
                self.assertIn(v['value'], page['text'])
                self.assertIn(v['snippet'], page['text'])
                self.assertEqual(v['page_no'], 1)
            if n == 2:
                self.assertIn(('outpatient_no', '2202120177'), pairs)

    def test_conflicts_and_literal_grounding(self):
        from app.services.patient_record_identity import extract_rules, ground_candidates
        page = {'page_no': 4, 'text': '病案号：1234\n病案号：5678'}
        self.assertEqual({v['value'] for v in extract_rules(page)}, {'1234', '5678'})
        values = ground_candidates(page, [
            {'field': 'medical_record_no', 'value': '9999', 'snippet': '病案号：9999'},
            {'field': 'medical_record_no', 'value': '1234', 'snippet': '病案号：1234'},
            {'field': 'medical_record_no', 'value': '1234', 'snippet': '病案号：5678'},
        ], method='model')
        self.assertEqual(len(values), 1)
        self.assertEqual(values[0]['page_no'], 4)

    def test_coordinates_require_the_quote_not_just_a_repeated_digit(self):
        from app.services.patient_record_identity import extract_rules
        page = {'page_no': 1, 'text': '第2次住院\n出生2025年', 'blocks': [
            {'text': '第2次住院', 'bbox': [0, 0, 10, 10]},
            {'text': '出生2025年', 'bbox': [100, 100, 200, 200]},
        ]}
        candidate = extract_rules(page)[0]
        self.assertEqual(candidate['locations'], [page['blocks'][0]])

    def test_all_model_fallbacks_rejected(self):
        from app.services.patient_record_identity import validate_model_meta
        for meta in ({'llm_mode': 'mock'}, {'llm_mode': 'mock_no_key'},
                     {'llm_mode': 'remote_fallback'}, {'llm_mode': 'remote', 'validation_error': 'bad'},
                     {'llm_mode': 'remote', 'tool_calls': [{'name': 'schema_fallback'}]}, {}):
            with self.subTest(meta=meta), self.assertRaises(ValueError):
                validate_model_meta(meta)
        validate_model_meta({'llm_mode': 'remote_exact'})


class IdentityApiTests(api_tests.PatientRecordApiTests):
    # Reuse the isolated schema/client helpers, not the parent's test cases.
    def client(self, *args, **kwargs):
        client = super().client(*args, **kwargs)
        client._transport.raise_server_exceptions = True
        return client

    def body(self, **changes):
        return dict(revision=1, action='new', values=[
            {'field': 'hospital', 'value': '测试医院'},
            {'field': 'medical_record_no', 'value': '00123'},
            {'field': 'admission_count', 'value': '2'},
        ], modification_basis='对照原件手工填写', **changes)

    def confirm(self, version, body=None, client=None):
        return (client or self.client()).post(ROOT + f'/versions/{version}/identity-confirmation',
                                             json=body or self.body())

    def test_new_append_and_audit(self):
        a = self.upload().json()['data']['version_id']
        response = self.confirm(a)
        self.assertEqual(response.status_code, 200, response.text)
        first = response.json()['data']
        eid = first['encounter_id']
        self.assertEqual(first['upload_sequence'], 1)
        b = self.upload().json()['data']['version_id']
        match = self.client().post(ROOT + f'/versions/{b}/identity-matches', json=self.body())
        self.assertEqual(match.status_code, 200, match.text)
        self.assertEqual(match.json()['data']['items'][0]['encounter_id'], eid)
        body = self.body()
        body.update(action='append', encounter_id=eid, encounter_revision=2)
        response = self.confirm(b, body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['data']['upload_sequence'], 2)
        self.assertTrue(response.json()['data']['identifier_summary'])
        with self.connection() as conn:
            audit = conn.execute('SELECT * FROM encounter_identity_confirmations WHERE version_id=%s', (b,)).fetchone()
            self.assertEqual(audit['confirmed_by'], self.owner)
            self.assertTrue(audit['config_version'])
            row = conn.execute('SELECT * FROM encounters WHERE encounter_id=%s', (eid,)).fetchone()
            self.assertEqual(row['latest_active_version_id'], b)
        self.assertEqual(self.confirm(b, body).status_code, 409)

    def test_forbidden_targets_revisions_and_permissions(self):
        a = self.upload().json()['data']['version_id']
        response = self.confirm(a)
        self.assertEqual(response.status_code, 200, response.text)
        eid = response.json()['data']['encounter_id']
        b = self.upload().json()['data']['version_id']
        body = self.body()
        body.update(action='append', encounter_id=eid, encounter_revision=1)
        self.assertEqual(self.confirm(b, body).status_code, 409)
        for role, profile, actor, code in [('viewer', 'standard', self.owner, 403),
                                          ('member', 'chat_first', self.owner, 403),
                                          ('member', 'standard', self.other, 404)]:
            self.assertEqual(self.confirm(b, client=self.client(actor, role, profile)).status_code, code)
        other_version = self.upload(self.client(self.other)).json()['data']['version_id']
        body['encounter_revision'] = 2
        self.assertEqual(self.confirm(other_version, body, self.client('admin', 'admin')).status_code, 409)
        self.client().post(ROOT + f'/encounters/{eid}/void', json={'revision': 2})
        body['encounter_revision'] = 3
        self.assertEqual(self.confirm(b, body).status_code, 409)
        manual = self.body(); manual['revision'] = 8
        self.assertEqual(self.confirm(b, manual).status_code, 409)
        response = self.confirm(b, client=self.client('admin', 'admin'))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['data']['uploaded_by'], self.owner)

    def test_upload_is_only_durable_scheduling_and_polling(self):
        with patch('app.services.patient_record_identity.process_identity', side_effect=AssertionError('inline parsing')):
            response = self.upload()
        self.assertEqual(response.status_code, 200, response.text)
        version = response.json()['data']['version_id']
        url = ROOT + f'/versions/{version}/identity-candidates'
        result = self.client().get(url)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['data']['status'], 'not_started')
        self.assertEqual(self.client(self.other).get(url).status_code, 404)
        self.assertEqual(self.client(self.owner, profile='chat_first').get(url).status_code, 403)
        for status in ('running', 'found', 'not_found', 'failed'):
            with self.connection() as conn:
                conn.execute('UPDATE encounter_identity_tasks SET status=%s,error_code=%s WHERE version_id=%s',
                             (status, 'OCR_FAILED' if status == 'failed' else None, version))
            self.assertEqual(self.client().get(url).json()['data']['status'], status)


# Avoid rerunning unrelated inherited M1.2 tests.
for _name in dir(api_tests.PatientRecordApiTests):
    if _name.startswith('test_') and _name not in IdentityApiTests.__dict__:
        setattr(IdentityApiTests, _name, None)


class BoundedParsingTests(unittest.TestCase):
    def test_stop_after_two_or_extend_to_five(self):
        import fitz
        import tempfile
        from app.services import patient_record_identity as service
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'record.pdf'
            with fitz.open() as pdf:
                for _ in range(8):
                    pdf.new_page()
                pdf.save(str(path))
            def page(pdf, index, policy, version):
                return {'page_no': index + 1, 'text': '病案号：1234' if index == 0 else ''}
            with patch.object(service, '_read_page', side_effect=page) as read:
                result = service.collect_candidates(path, 'v', {})
                self.assertEqual(read.call_count, 2)
                self.assertEqual(result['status'], 'found')
            with patch.object(service, '_read_page', side_effect=lambda pdf, i, p, v: {'page_no': i + 1, 'text': ''}) as read:
                self.assertEqual(service.collect_candidates(path, 'v', {})['status'], 'not_found')
                self.assertEqual(read.call_count, 5)
            with patch.object(service, '_read_page', side_effect=ValueError('OCR_FAILED')) as read:
                self.assertEqual(service.collect_candidates(path, 'v', {})['status'], 'failed')
                self.assertEqual(read.call_count, 5)

    def test_watermark_uses_single_page_forced_ocr_and_physical_page_mapping(self):
        import fitz
        from app.services import patient_record_identity as service
        from app.parsing.types import ParseResult
        from unittest.mock import Mock
        pdf = fitz.open()
        for _ in range(4):
            pdf.new_page(width=300, height=400)
        image = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 30, 40), False)
        image.clear_with(120)
        pdf[3].insert_image(pdf[3].rect, pixmap=image)
        pdf[3].insert_text((10, 20), 'watermark ' * 30, fontsize=5)
        def parser(path, **kwargs):
            self.assertEqual(kwargs['parse_strategy'], 'force_vlm_ocr')
            with fitz.open(str(path)) as one:
                self.assertEqual(len(one), 1)
            return ParseResult('病案号：7777', [{'page_no': 1, 'text': '病案号：7777'}], 1, 1, 'success')
        policy = {'ocr': {'configured': True, 'mode': 'local_trusted', 'endpoint': 'http://ocr'}}
        with patch.object(service, 'get_settings', return_value=Mock(vlm_ocr_api_base='http://ocr')), patch(
            'app.parsing.pdf_router.parse_pdf_routed', side_effect=parser) as call:
            page = service._read_page(pdf, 3, policy, 'v')
            self.assertEqual(page['page_no'], 4)
            self.assertEqual(service.extract_rules(page)[0]['value'], '7777')
            self.assertEqual(call.call_count, 1)
            with self.assertRaisesRegex(ValueError, 'OCR_NOT_AUTHORIZED'):
                service._read_page(pdf, 3, {}, 'v')
            self.assertEqual(call.call_count, 1)
        pdf.close()

    def test_native_text_never_calls_ocr_and_keeps_coordinates(self):
        import fitz
        from app.services import patient_record_identity as service
        pdf = fitz.open(); page = pdf.new_page()
        page.insert_text((30, 30), '12345')
        with patch('app.parsing.pdf_router.parse_pdf_routed', side_effect=AssertionError('unexpected OCR')):
            result = service._read_page(pdf, 0, {}, 'v')
        candidates = service.ground_candidates(result, [{'field': 'manual_no', 'value': '12345', 'snippet': '12345'}], method='model')
        self.assertTrue(candidates[0]['locations'])
        self.assertEqual(candidates[0]['page_geometry']['rotation'], 0)
        pdf.close()

    def test_model_hallucination_and_fallback_cannot_publish(self):
        from app.services import patient_record_identity as service
        from app.services import patient_record_models as models
        from unittest.mock import Mock
        route = Mock(model_name='qwen3.8-27b', api_base='http://model')
        page = {'page_no': 1, 'text': '住院号：12345'}
        policy = {'model': {'configured': True, 'mode': 'local_trusted', 'endpoint': 'http://model'}}
        client = Mock()
        client.call_structured_exact.return_value = ({'candidates': [
            {'field': 'inpatient_no', 'value': '77777', 'snippet': '住院号：77777'},
            {'field': 'inpatient_no', 'value': '12345', 'snippet': '住院号：12345'}]}, {'llm_mode': 'remote_exact', 'model_name': 'qwen3.8-27b'})
        with patch.object(models, 'get_settings', return_value=Mock(llm_enabled=True, llm_mock_mode=False)), patch.object(
            models, 'get_conn'), patch.object(models, 'resolve_model', return_value=route), patch(
            'app.llm.client.get_llm_client', return_value=client):
            values, _ = service.model_candidates(page, 'v', policy)
            self.assertEqual([v['value'] for v in values], ['12345'])
            for mode in ('mock', 'mock_no_key', 'remote_fallback'):
                client.call_structured_exact.return_value = ({'candidates': []}, {'llm_mode': mode})
                with self.assertRaisesRegex(ValueError, 'MODEL_FALLBACK_REJECTED'):
                    service.model_candidates(page, 'v', policy)
            with self.assertRaisesRegex(ValueError, 'MODEL_NOT_AUTHORIZED'):
                service.model_candidates(page, 'v', {})


class IdentitySafetyTests(IdentityApiTests):
    def rewrite_confirmed_fields(self, version, **replacement):
        # Recreate historical multi-version rows that the append API now refuses to create.
        from app.services.patient_record_identity import normalize
        with self.connection() as conn:
            row = conn.execute('SELECT confirmed_values_json FROM encounter_identity_confirmations WHERE version_id=%s',
                               (version,)).fetchone()
            values = json.loads(row['confirmed_values_json'])
            for value in values:
                if value['field'] in replacement:
                    value['value'] = replacement[value['field']]
            conn.execute('UPDATE encounter_identity_confirmations SET confirmed_values_json=%s WHERE version_id=%s',
                         (json.dumps(values), version))
            for field, value in replacement.items():
                conn.execute('UPDATE encounter_identifiers SET raw_value=%s,normalized_value=%s '
                             'WHERE source_version_id=%s AND identifier_type=%s',
                             (value, normalize(field, value), version, field))

    def test_candidate_selection_edit_and_invalid_reference(self):
        from app.services.patient_record_identity import extract_rules
        version = self.upload().json()['data']['version_id']
        candidates = extract_rules({'page_no': 1, 'text': '住院号：99887'})
        with self.connection() as conn:
            conn.execute("UPDATE encounter_identity_tasks SET status='found',result_json=%s WHERE version_id=%s",
                         (json.dumps({'candidates': candidates}), version))
        body = dict(revision=1, action='new', values=[{'field': 'inpatient_no', 'value': '99887', 'candidate_id': 'fake'}])
        self.assertEqual(self.confirm(version, body).status_code, 422)
        body['values'][0]['candidate_id'] = candidates[0]['candidate_id']
        body['values'][0]['value'] = '123'
        self.assertEqual(self.confirm(version, body).status_code, 422)
        body['values'][0]['value'] = '99887'
        self.assertEqual(self.confirm(version, body).status_code, 200)
        with self.connection() as conn:
            stored = conn.execute('SELECT * FROM encounter_identifiers WHERE source_version_id=%s', (version,)).fetchone()
            self.assertEqual(stored['source'], 'candidate')
            self.assertEqual(json.loads(stored['source_ref_json'])['page_no'], 1)

    def test_matching_namespace_voided_versions_and_conflicts(self):
        version = self.upload().json()['data']['version_id']
        first = self.confirm(version).json()['data']
        eid = first['encounter_id']
        pending = self.upload().json()['data']['version_id']
        url = ROOT + f'/versions/{pending}/identity-matches'
        body = self.body()
        body['values'][0]['value'] = '另一个医院'
        self.assertEqual(self.client().post(url, json=body).json()['data']['items'], [])
        body = self.body(); body['values'][2]['value'] = '3'
        result = self.client().post(url, json=body).json()['data']['items']
        self.assertEqual(result[0]['conflicts'], ['admission_count'])
        # Keep encounter active with another version; a voided version's old number must not match.
        b = self.upload().json()['data']['version_id']
        append = self.body()
        append.update(action='append', encounter_id=eid, encounter_revision=2)
        self.assertEqual(self.confirm(b, append).status_code, 200)
        self.rewrite_confirmed_fields(b, medical_record_no='different')
        self.assertEqual(self.client().post(ROOT + f'/versions/{version}/void', json={'revision': 2}).status_code, 200)
        self.assertEqual(self.client().post(url, json=self.body()).json()['data']['items'], [])

    def test_missing_hospital_append_candidate_and_confirmation(self):
        existing = self.upload().json()['data']['version_id']
        no_hospital = self.body()
        no_hospital['values'] = [v for v in no_hospital['values'] if v['field'] != 'hospital']
        encounter = self.confirm(existing, no_hospital).json()['data']['encounter_id']
        pending = self.upload().json()['data']['version_id']
        url = ROOT + f'/versions/{pending}/identity-matches'
        number_only = self.client().post(url, json=no_hospital).json()['data']['items']
        self.assertEqual([item['encounter_id'] for item in number_only], [encounter])
        self.assertIn('hospital_unconfirmed', number_only[0]['warnings'])
        body = self.body()
        items = self.client().post(url, json=body).json()['data']['items']
        self.assertEqual([item['encounter_id'] for item in items], [encounter])
        self.assertIn('hospital_unconfirmed', items[0]['warnings'])
        body.update(action='append', encounter_id=encounter, encounter_revision=2)
        result = self.confirm(pending, body)
        self.assertEqual(result.status_code, 200, result.text)

    def test_admission_date_append_without_counts_and_owner_isolation(self):
        values = [dict(field='hospital', value='测试医院'),
                  dict(field='medical_record_no', value='124010052'),
                  dict(field='admission_date', value='2024年01月02日')]
        body = dict(revision=1, action='new', values=values, modification_basis='核对原件')
        existing = self.upload().json()['data']['version_id']
        eid = self.confirm(existing, body).json()['data']['encounter_id']
        foreign = self.upload(self.client(self.other)).json()['data']['version_id']
        foreign_eid = self.confirm(foreign, body, self.client(self.other)).json()['data']['encounter_id']
        pending = self.upload().json()['data']['version_id']
        url = ROOT + f'/versions/{pending}/identity-matches'
        items = self.client().post(url, json=body).json()['data']['items']
        self.assertEqual([item['encounter_id'] for item in items], [eid])
        self.assertNotIn(foreign_eid, [item['encounter_id'] for item in items])
        self.assertEqual(items[0]['matched_by'], 'medical_record_no+admission_date')
        self.assertEqual(items[0]['conflicts'], [])
        self.assertIn('admission_count_missing', items[0]['warnings'])
        self.assertEqual(self.confirm(pending, {**body, 'action': 'append',
            'encounter_id': eid, 'encounter_revision': 2}).status_code, 200)

    def test_admission_date_append_with_one_count_missing_and_conflicts(self):
        existing = self.upload().json()['data']['version_id']
        body = self.body()
        body['values'].append({'field': 'admission_date', 'value': '2024-01-02'})
        eid = self.confirm(existing, body).json()['data']['encounter_id']
        pending = self.upload().json()['data']['version_id']
        url = ROOT + f'/versions/{pending}/identity-matches'
        missing_count = {**body, 'values': [v for v in body['values'] if v['field'] != 'admission_count']}
        item = self.client().post(url, json=missing_count).json()['data']['items'][0]
        self.assertEqual(item['matched_by'], 'medical_record_no+admission_date')
        self.assertIn('admission_count_missing', item['warnings'])
        different_count = {**body, 'values': [dict(v, value='3') if v['field'] == 'admission_count' else v
                                               for v in body['values']]}
        item = self.client().post(url, json=different_count).json()['data']['items'][0]
        self.assertEqual(item['conflicts'], ['admission_count'])
        self.assertEqual(self.confirm(pending, {**different_count, 'action': 'append',
            'encounter_id': eid, 'encounter_revision': 2}).status_code, 409)
        different_date = {**missing_count, 'values': [dict(v, value='2024-01-03') if v['field'] == 'admission_date' else v
                                                 for v in missing_count['values']]}
        item = self.client().post(url, json=different_date).json()['data']['items'][0]
        self.assertEqual(item['conflicts'], ['admission_date'])
        self.assertEqual(self.confirm(pending, {**different_date, 'action': 'append',
            'encounter_id': eid, 'encounter_revision': 2}).status_code, 409)
        no_date = {**missing_count, 'values': [v for v in missing_count['values'] if v['field'] != 'admission_date']}
        item = self.client().post(url, json=no_date).json()['data']['items'][0]
        self.assertEqual(item['matched_by'], 'medical_record_no_only')
        self.assertEqual(self.confirm(pending, {**no_date, 'action': 'append',
            'encounter_id': eid, 'encounter_revision': 2}).status_code, 409)
        self.assertEqual(self.confirm(pending, {**missing_count, 'action': 'append',
            'encounter_id': eid, 'encounter_revision': 2}).status_code, 200)

    def test_append_revalidates_number_conflicts_and_owner(self):
        existing = self.upload().json()['data']['version_id']
        encounter = self.confirm(existing).json()['data']['encounter_id']
        foreign = self.upload(self.client(self.other)).json()['data']['version_id']
        foreign_encounter = self.confirm(foreign, client=self.client(self.other)).json()['data']['encounter_id']
        pending = self.upload().json()['data']['version_id']
        url = ROOT + f'/versions/{pending}/identity-matches'
        body = self.body()
        own_items = self.client().post(url, json=body).json()['data']['items']
        self.assertEqual([item['encounter_id'] for item in own_items], [encounter])
        self.assertNotIn(foreign_encounter, [item['encounter_id'] for item in own_items])
        body['values'][2]['value'] = '3'
        hints = self.client().post(url, json=body).json()['data']['items']
        self.assertEqual(hints[0]['conflicts'], ['admission_count'])
        body.update(action='append', encounter_id=encounter, encounter_revision=2)
        self.assertEqual(self.confirm(pending, body).status_code, 409)
        body['values'][2]['value'] = '2'
        body['values'][0]['value'] = '其他医院'
        self.assertEqual(self.client().post(url, json=body).json()['data']['items'], [])
        self.assertEqual(self.confirm(pending, body).status_code, 409)

    def test_matching_does_not_mix_versions_or_source_namespaces(self):
        a = self.upload().json()['data']['version_id']
        eid = self.confirm(a).json()['data']['encounter_id']
        b = self.upload().json()['data']['version_id']
        body = self.body()
        body.update(action='append', encounter_id=eid, encounter_revision=2)
        self.assertEqual(self.confirm(b, body).status_code, 200)
        self.rewrite_confirmed_fields(b, medical_record_no='00999', admission_count='3')
        pending = self.upload().json()['data']['version_id']
        query = self.body(); query['values'][2]['value'] = '3'
        url = ROOT + f'/versions/{pending}/identity-matches'
        result = self.client().post(url, json=query).json()['data']['items']
        self.assertEqual(result[0]['matched_by'], 'medical_record_no_only')
        c = self.upload().json()['data']['version_id']
        body['encounter_revision'] = 3
        self.assertEqual(self.confirm(c, body).status_code, 200)
        self.rewrite_confirmed_fields(c, hospital='其他医院', medical_record_no='88777', admission_count='3')
        query['values'][1]['value'] = '88777'
        self.assertEqual(self.client().post(url, json=query).json()['data']['items'], [])
        query['values'][0]['value'] = '其他医院'
        self.assertEqual(self.client().post(url, json=query).json()['data']['items'][0]['matched_by'], 'medical_record_no+admission_count')

    def test_config_priority_changes_audited_version(self):
        from app.services.patient_record_identity import identity_config
        with self.connection() as conn:
            first = identity_config(conn)
            config = {'version': 'local_v2', 'priority': ['inpatient_no', 'medical_record_no+admission_count', 'manual_no']}
            conn.execute("UPDATE system_settings SET setting_value_json=%s WHERE setting_key='patient_record_identity_config'", (json.dumps(config),))
            second = identity_config(conn)
            self.assertNotEqual(first['config_version'], second['config_version'])
            self.assertEqual(second['priority'][0], 'inpatient_no')
            conn.rollback()

    def test_worker_claim_is_idempotent_and_does_not_restore_voided(self):
        from app.services import patient_record_identity as service
        version = self.upload().json()['data']['version_id']
        self.client().post(ROOT + f'/versions/{version}/void', json={'revision': 1})
        def collect(*args):
            with self.connection() as conn:
                self.assertEqual(service.identity_state(conn, version)['status'], 'running')
            return {'status': 'not_found', 'pages': [], 'candidates': [], 'warnings': []}
        with patch.object(service, 'get_conn', side_effect=self.connection), patch.object(service, 'collect_candidates', side_effect=collect) as run:
            service.process_identity(version)
            service.process_identity(version)
            self.assertEqual(run.call_count, 1)
        with self.connection() as conn:
            self.assertEqual(service.identity_state(conn, version)['status'], 'not_found')
            row = conn.execute('SELECT status,revision FROM encounter_versions WHERE version_id=%s', (version,)).fetchone()
            self.assertEqual(row, {'status': 'voided', 'revision': 2})

    def test_dispatch_recovery_and_failed_worker_polling(self):
        import asyncio
        from unittest.mock import AsyncMock
        from app.services import patient_record_identity as service
        version = self.upload().json()['data']['version_id']
        redis = AsyncMock()
        with patch.object(service, 'get_conn', side_effect=self.connection):
            asyncio.run(service.dispatch_patient_record_identities({'redis': redis}))
            self.assertTrue(any(c.args[1] == version and c.kwargs['_queue_name'] == 'arq:queue' for c in redis.enqueue_job.call_args_list))
            with patch.object(service, 'collect_candidates', side_effect=RuntimeError('sensitive text')):
                service.process_identity(version)
        with self.connection() as conn:
            state = service.identity_state(conn, version)
            self.assertEqual(state['status'], 'failed')
            self.assertEqual(state['error_code'], 'IDENTITY_EXTRACTION_FAILED')
            conn.execute("UPDATE encounter_identity_tasks SET status='running',updated_at='2000-01-01' WHERE version_id=%s", (version,))
        with patch.object(service, 'get_conn', side_effect=self.connection):
            asyncio.run(service.dispatch_patient_record_identities({'redis': redis}))
        with self.connection() as conn:
            self.assertEqual(service.identity_state(conn, version)['error_code'], 'WORKER_INTERRUPTED')

    def test_parallel_confirmations_have_one_winner(self):
        from concurrent.futures import ThreadPoolExecutor
        version = self.upload().json()['data']['version_id']
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.confirm(version).status_code, range(2)))
        self.assertEqual(sorted(results), [200, 409])
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM encounter_identity_confirmations WHERE version_id=%s', (version,)).fetchone()['n'], 1)

    def test_failed_audit_rolls_back_attachment_and_identifiers(self):
        from app.api.v1 import patient_records
        version = self.upload().json()['data']['version_id']
        original = patient_records.execute
        def execute(conn, query, params=()):
            if 'INSERT INTO encounter_identity_confirmations' in query:
                raise RuntimeError('audit unavailable')
            return original(conn, query, params)
        with patch.object(patient_records, 'execute', side_effect=execute), self.assertRaises(RuntimeError):
            self.confirm(version)
        with self.connection() as conn:
            self.assertIsNone(conn.execute('SELECT encounter_id FROM encounter_versions WHERE version_id=%s', (version,)).fetchone()['encounter_id'])
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM encounter_identifiers WHERE source_version_id=%s', (version,)).fetchone()['n'], 0)


for _name in dir(IdentityApiTests):
    if _name.startswith('test_') and _name not in IdentitySafetyTests.__dict__:
        setattr(IdentitySafetyTests, _name, None)
