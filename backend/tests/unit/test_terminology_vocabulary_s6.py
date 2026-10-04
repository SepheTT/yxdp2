"""S6 old-engine semantics, rule gaps, source retention and pinned PG replay."""
from tests.support import test_env  # noqa: F401

import copy
import json
import unittest
import uuid
from unittest.mock import patch

from app.graph.nodes.extract_table_facts import extract_table_facts
from app.graph.nodes.generate_table_batch_report import generate_table_batch_report
from app.services import terminology_store as store
from app.services.terminology_vocabulary import VocabularySnapshot, _freeze, _plain, load_seed
from app.skills_runtime.prescription_review_engine import engine, facts
from app.skills_runtime.prescription_review_engine.json_parser import parse_prescription_json_payload
from tests.unit import test_patient_record_api as fixture


def sheet(frequency='qd', route='口服', dose=20, **drug_fields):
    drug = dict(drug_name='奥美拉唑肠溶胶囊', dose=dose, dose_unit='mg',
                frequency=frequency, route=route, days=14, **drug_fields)
    return parse_prescription_json_payload({'records': [dict(record_id='s6', patient={'id': 'synthetic'},
                                                            diagnosis=['胃食管反流'], drugs=[drug])]})


def evaluate(frequency='qd', route='口服', dose=20, **drug_fields):
    parsed = sheet(frequency, route, dose, **drug_fields)
    patients, metrics = facts.build_table_patient_facts(parsed)
    findings, summary = engine.run_ppi_rule_engine({'table_patient_facts': patients})
    return parsed, patients, metrics, findings, summary


def condition_hits(patients, op, **args):
    return engine._condition_match(dict(op=op, args=dict(drug_class='PPI', **args)),
                                   patient=patients[0], prescriptions=patients[0]['prescriptions'],
                                   clinical_dictionaries=facts.load_builtin_clinical_dictionaries())


class TerminologyS6Tests(unittest.TestCase):
    def test_ivgtt_and_definite_injection_adapter(self):
        self.assertEqual(facts.normalize_route('ivgtt'), 'iv_drip')
        self.assertEqual(facts.normalize_route('静注'), 'iv')
        self.assertIsNone(facts.normalize_route('iv'))
        _, patients, _, _, _ = evaluate(route='静注')
        self.assertEqual(patients[0]['prescriptions'][0]['terminology']['route']['concept_id'], 'iv_injection')

    def test_frequency_timing_is_not_collapsed(self):
        self.assertEqual(facts.normalize_frequency('q24h'), 'q24h')
        self.assertEqual(facts.normalize_frequency('q12h'), 'q12h')
        self.assertEqual(facts.normalize_frequency('每日两次'), 'bid')

    def test_unknown_composite_and_substrings_never_count_as_normalized(self):
        for frequency, route in [('未知频次', '未知途径'), ('bid prn', 'pivot'), ('qd+bid', 'po+ivgtt')]:
            with self.subTest(frequency=frequency, route=route):
                _, patients, metrics, _, _ = evaluate(frequency, route)
                self.assertEqual(metrics['frequency_normalization'], 0)
                self.assertEqual(metrics['route_normalization'], 0)
                self.assertIn('medications.frequency', patients[0]['insufficient_facts'])
                self.assertIn('medications.route', patients[0]['insufficient_facts'])

    def test_unknown_and_missing_do_not_emit_not_allowed_findings(self):
        for value in ['未知', '', 'iv']:
            with self.subTest(value=value):
                _, patients, _, _, summary = evaluate(value, value)
                self.assertFalse(condition_hits(patients, 'route_not_allowed', allowed=['oral']))
                self.assertFalse(condition_hits(patients, 'frequency_not_allowed', allowed=['qd']))
                self.assertTrue(summary['patients'][0]['not_judged'])
                self.assertEqual(summary['patients'][0]['summary_status'], 'insufficient_info')

    def test_broader_route_does_not_judge_route_dependent_dose(self):
        _, patients, metrics, _, _ = evaluate(route='静脉给药', dose=200)
        self.assertEqual(metrics['route_normalization'], 0)
        self.assertFalse(condition_hits(patients, 'dose_outside_range'))
        self.assertTrue(patients[0]['not_judged'])

    def test_definite_disallowed_route_still_hits(self):
        _, patients, _, _, _ = evaluate(route='肌内注射')
        self.assertTrue(condition_hits(patients, 'route_not_allowed', allowed=['oral']))

    def test_q24h_computes_but_is_not_clinically_admitted_as_qd(self):
        _, patients, metrics, _, _ = evaluate('q24h', dose=200)
        rx = patients[0]['prescriptions'][0]
        self.assertEqual(metrics['frequency_normalization'], 100)
        self.assertEqual(engine._patient_frequency_multiplier(rx), 1)
        self.assertTrue(condition_hits(patients, 'daily_dose_outside_range'))
        self.assertFalse(condition_hits(patients, 'frequency_not_allowed', allowed=['qd']))
        self.assertTrue(any(g['reason'] == 'clinical_code_unsupported' for g in patients[0]['not_judged']))

    def test_qod_is_not_an_actual_daily_dose(self):
        _, patients, _, _, _ = evaluate('qod')
        self.assertIsNone(engine._patient_frequency_multiplier(patients[0]['prescriptions'][0]))
        self.assertFalse(condition_hits(patients, 'daily_dose_outside_range'))
        self.assertTrue(any(g['reason'] == 'cross_day_average' for g in patients[0]['not_judged']))

    def test_prn_st_and_unregistered_interval_do_not_gain_daily_judgment(self):
        for value in ['prn', 'st', 'q48h']:
            with self.subTest(value=value):
                _, patients, _, _, _ = evaluate(value, dose=120)
                self.assertFalse(condition_hits(patients, 'daily_dose_outside_range'))
                self.assertTrue(patients[0]['not_judged'])

    def test_json_per_day_preserves_numeric_source_and_timing(self):
        parsed, patients, _, _, _ = evaluate(None, freq_per_day=2)
        rx = patients[0]['prescriptions'][0]
        term = rx['terminology']['frequency']
        self.assertEqual(term['raw_text'], '2/day')
        self.assertEqual(term['timing'], {'kind': 'count_per_day', 'count': '2'})
        self.assertEqual(engine._patient_frequency_multiplier(rx), 2)
        evidence = parsed['rows'][0]['cell_evidence']['medications.frequency']
        self.assertEqual(evidence['provenance']['input_value'], 2)
        self.assertEqual(evidence['quote_text'], '2')
        self.assertTrue(evidence['provenance']['json_path'].endswith('.freq_per_day'))
        self.assertEqual(term['source_span_ref'], evidence)

    def test_invalid_json_per_day_is_not_matched(self):
        for number in [0, -1, True, '乱码', '2/day prn']:
            with self.subTest(number=number):
                _, patients, metrics, _, _ = evaluate(None, freq_per_day=number)
                self.assertEqual(metrics['frequency_normalization'], 0)
                self.assertIsNone(engine._patient_frequency_multiplier(patients[0]['prescriptions'][0]))

    def test_json_frequency_paths_address_the_original_root_and_record_index(self):
        record = {'drugs': [{'drug_name': '奥美拉唑', 'freq_per_day': 2}]}
        for payload, path in [([None, record], '$[1].drugs[0].freq_per_day'),
                              ({'record': record}, '$.record.drugs[0].freq_per_day'),
                              ({'record': [None, record]}, '$.record[1].drugs[0].freq_per_day')]:
            with self.subTest(path=path):
                parsed = parse_prescription_json_payload(payload)
                self.assertEqual(parsed['rows'][0]['cell_evidence']['medications.frequency']['provenance']['json_path'], path)

    def test_parameter_count_has_arithmetic_without_invented_clinical_code(self):
        _, patients, _, _, _ = evaluate(None, dose=20, freq_per_day=5)
        rx = patients[0]['prescriptions'][0]
        self.assertEqual(rx['normalized']['frequency_normalized'], 'count_per_day')
        self.assertEqual(engine._patient_frequency_multiplier(rx), 5)
        self.assertFalse(condition_hits(patients, 'frequency_not_allowed', allowed=['qd']))

    def test_hospital_alias_does_not_change_asset_recommendation_multiplier(self):
        payload = _plain(load_seed().payload)
        payload['aliases'] = [a for a in payload['aliases'] if a['text'] != 'qd']
        payload['aliases'].append(dict(text='qd', dimension='frequency', concept_id='bid', status='matched', source_refs=['synthetic']))
        snapshot = VocabularySnapshot(_freeze(payload), 'synthetic')
        patients, _ = facts.build_table_patient_facts(sheet(), terminology_snapshot=snapshot)
        self.assertEqual(engine._patient_frequency_multiplier(patients[0]['prescriptions'][0]), 2)
        self.assertEqual(engine._frequency_multiplier('qd'), 1)

    def test_unknown_field_does_not_disable_independent_duplicate_rule(self):
        parsed = sheet('未知频次', '未知途径')
        parsed['rows'].append(copy.deepcopy(parsed['rows'][0]))
        parsed['rows'][1]['row_idx'] = 2
        patients, _ = facts.build_table_patient_facts(parsed)
        findings, _ = engine.run_ppi_rule_engine({'table_patient_facts': patients})
        self.assertTrue(any(f['rule_group'] == 'duplicate_medication' for f in findings))

    def test_report_and_human_view_retain_raw_and_not_judged(self):
        raw = '  未知频次\n' + '余文' * 30
        parsed, patients, _, _, summary = evaluate(raw, 'iv')
        state = generate_table_batch_report(dict(run_id='synthetic', expanded_table_sheet=parsed,
                                                table_patient_facts=patients, per_patient_summary=summary, findings=[]))
        report = state['table_batch_report']
        rx = report['patients'][0]['prescriptions'][0]
        self.assertEqual(rx['raw_columns']['medication_frequency'], raw)
        self.assertEqual(rx['terminology']['frequency']['raw_text'], raw)
        self.assertTrue(report['patients'][0]['not_judged'])
        all_rows, _, _ = __import__('app.graph.nodes.generate_table_batch_report', fromlist=['_business_rows'])._business_rows(report['patients'])
        self.assertEqual(all_rows[0]['screening_status'], '未判断（信息不足）')
        self.assertIn(raw, all_rows[0]['ppi_medications'])

    def test_historical_node_replay_keeps_explicit_legacy_semantics(self):
        state = extract_table_facts(dict(expanded_table_sheet=sheet('q24h', 'ivgtt')))
        rx = state['table_patient_facts'][0]['prescriptions'][0]
        self.assertEqual(rx['terminology_mode'], 'legacy')
        self.assertEqual(rx['normalized']['frequency_normalized'], 'qd')
        self.assertEqual(rx['normalized']['route_normalized'], 'iv')
        self.assertNotIn('terminology', rx)

    def test_external_json_projection_retains_not_judged_gaps(self):
        from app.external.record_findings_projection import project_prescription_review_to_record_findings
        parsed, patients, _, _, _ = evaluate('未知频次', 'iv')
        report = generate_table_batch_report(dict(expanded_table_sheet=parsed, table_patient_facts=patients, findings=[]))['table_batch_report']
        result = project_prescription_review_to_record_findings({'table_batch_report': report},
                                                               {'records': [{'record_id': 's6'}]}, {})
        record = result['records'][0]
        self.assertEqual(record['status'], 'completed')
        self.assertTrue(record['not_judged'])
        self.assertIn('medications.frequency', record['insufficient_facts'])

    def test_new_host_pins_once_and_retry_keeps_ref(self):
        from app.services.review_service import _pin_prescription_terminology, _bump_selected_skill_snapshot_attempt
        snapshot = load_seed()
        selected = {'snapshot': snapshot, 'identity': {'selection_reason': 'source_unknown'}}
        items = [dict(runtime_adapter=adapter, attempt_no=1) for adapter in ['clinical_table_batch', 'clinical_prescription_json']]
        with patch.object(store, 'select_for_version', return_value=selected) as choose:
            result = _pin_prescription_terminology(object(), items)
            choose.assert_called_once()
        self.assertEqual(result[0]['terminology_ref'], snapshot.ref)
        retried = _bump_selected_skill_snapshot_attempt(result)
        self.assertEqual(retried[0]['terminology_ref'], snapshot.ref)
        self.assertEqual(retried[0]['attempt_no'], 2)

    def test_non_engine_host_does_not_select_vocabulary(self):
        from app.services.review_service import _pin_prescription_terminology
        with patch.object(store, 'select_for_version') as choose:
            _pin_prescription_terminology(object(), [dict(runtime_adapter='clinical_case')])
            choose.assert_not_called()


class TerminologyS6HostPGTests(unittest.TestCase):
    setUpClass = classmethod(fixture.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.PatientRecordApiTests.tearDownClass.__func__)
    connection = fixture.PatientRecordApiTests.connection

    def test_persisted_run_replays_old_release_after_public_pointer_changes(self):
        from app.services.review_service import _pin_prescription_terminology, _build_workflow_state
        with self.connection() as conn:
            old = store.current_public(conn)
            payload = _plain(old.payload)
            payload['aliases'].append(dict(text='合成新频', dimension='frequency', concept_id='bid',
                                           status='matched', source_refs=['synthetic']))
            rid = uuid.uuid4().hex
            context = _pin_prescription_terminology(conn, [dict(runtime_adapter='clinical_table_batch')])
            case_id, run_id = uuid.uuid4().hex, uuid.uuid4().hex
            conn.execute("INSERT INTO review_cases(case_id,case_name,patient_id_masked,created_at) VALUES (%s,'synthetic','synthetic','synthetic')", (case_id,))
            conn.execute("INSERT INTO review_runs(run_id,case_id,review_types_json,status,runtime_options_json,selected_skills_json,created_at) VALUES (%s,%s,'[]','queued','{}',%s,'synthetic')", (run_id, case_id, json.dumps(context)))
            conn.execute("""INSERT INTO terminology_releases(release_id,scope_id,schema_version,matcher_version,effective_payload_json,content_hash,draft_hash,published_by,published_at)
                          VALUES (%s,'public','terminology/v1','whole-cell/v1',%s::jsonb,%s,%s,'synthetic','synthetic')""",
                         (rid, json.dumps(payload), store.content_hash(payload), rid))
            conn.execute("UPDATE terminology_scopes SET active_release_id=%s WHERE scope_id='public'", (rid,))
            try:
                frozen = _build_workflow_state(conn, run_id)
                frozen['expanded_table_sheet'] = sheet('合成新频')
                replayed = extract_table_facts(frozen, conn)
                self.assertEqual(replayed['terminology_ref'], old.ref)
                self.assertIsNone(replayed['table_patient_facts'][0]['prescriptions'][0]['normalized']['frequency_normalized'])
                fresh = _pin_prescription_terminology(conn, [dict(runtime_adapter='clinical_table_batch')])
                self.assertEqual(fresh[0]['terminology_ref']['release_id'], rid)
                fresh_state = extract_table_facts(dict(terminology_ref=fresh[0]['terminology_ref'], expanded_table_sheet=sheet('合成新频')), conn)
                self.assertEqual(fresh_state['table_patient_facts'][0]['prescriptions'][0]['normalized']['frequency_normalized'], 'bid')
            finally:
                conn.execute("UPDATE terminology_scopes SET active_release_id=%s WHERE scope_id='public'", (old.release_id,))

    def test_invalid_fixed_ref_fails_closed_without_latest_fallback(self):
        with self.connection() as conn:
            ref = store.current_public(conn).ref
            for invalid in [dict(ref, content_hash='wrong'), dict(ref, release_id='missing')]:
                state = extract_table_facts(dict(terminology_ref=invalid, expanded_table_sheet=sheet()), conn)
                self.assertTrue(state['flags']['blocked'])
                self.assertNotIn('table_patient_facts', state)
