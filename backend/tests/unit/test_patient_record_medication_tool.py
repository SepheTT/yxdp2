"""Shared medication tool: slim projection and delivered-original evidence."""
import copy
import unittest
from unittest.mock import patch
from app.services import patient_record_medication_tool as tool
from app.services.tool_runtime import patient_record_tool_catalog as catalog
from app.services import patient_record_tools as reads, patient_record_qa_evidence as evidence
from tests.unit import test_patient_record_tool_catalog as base
from tests.unit.test_patient_record_medication_service import snapshot, unit, CATALOG
from app.services.patient_record_medication_service import compute_medication_list


def fixture():
    result = compute_medication_list(snapshot([unit(0, '出院医嘱：继续口服甲药1 mg、乙药2 mg。')], '出院记录'), CATALOG)
    repeated = copy.deepcopy(result['items'][0]); repeated['item_id'] = 'repeat'
    repeated['group_id'] = 'other-group'
    result['items'].append(repeated); result['partitions']['discharge_medication'].append('repeat')
    for role in ('administration_record', 'narrative_mention', 'billing'):
        item = copy.deepcopy(result['items'][0]); item.update(item_id=role, source_role=role)
        result['items'].append(item); result['partitions'][role] = [role]
    return result


class MedicationProjectionTests(unittest.TestCase):
    def test_default_deduplicates_fields_but_preserves_occurrences_and_groups(self):
        result = tool.slim_list(fixture(), tool.MedicationInput())
        self.assertEqual(result['total'], 2)
        self.assertEqual(len(result['items'][0]['occurrences']), 2)
        self.assertEqual(result['items'][0]['occurrences'][1]['group_id'], 'other-group')
        self.assertEqual(result['items'][0]['dose'], '1')
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['undetermined']['count'], len(fixture()['unresolved_items']))
        for role in ('administration_record', 'narrative_mention', 'billing'):
            self.assertEqual(result['partitions'][role]['drug_count'], 1)
            self.assertNotIn('items', result['partitions'][role])
            self.assertTrue(result['partitions'][role]['reference_only'])
            self.assertEqual(result['partitions'][role]['reference_note'], '仅供参考，可能不全')
        self.assertFalse(any(x['source_role'] == 'billing' for x in result['items']))
        self.assertNotIn('row_decisions', result)

    def test_additive_product_fields_preserve_old_ids_when_absent_and_separate_products(self):
        from unittest.mock import patch
        raw = fixture()
        with patch.object(tool, 'ENTRY_FIELDS', tuple(k for k in tool.ENTRY_FIELDS if k not in tool.PRODUCT_ENTRY_FIELDS)):
            old = tool.slim_list(raw, tool.MedicationInput())
        current = tool.slim_list(raw, tool.MedicationInput())
        self.assertEqual([r['entry_id'] for r in current['items']], [r['entry_id'] for r in old['items']])
        raw['items'][0]['manufacturer'] = '甲厂'
        changed = tool.slim_list(raw, tool.MedicationInput())
        self.assertGreater(changed['total'], current['total'])

    def test_paging_and_explicit_reference_partitions(self):
        first = tool.slim_list(fixture(), tool.MedicationInput(page_size=1))
        last = tool.slim_list(fixture(), tool.MedicationInput(page_size=1, cursor=first['next_cursor']))
        self.assertEqual(first['next_cursor'], 1); self.assertIsNone(last['next_cursor'])
        self.assertNotEqual(first['items'][0]['entry_id'], last['items'][0]['entry_id'])
        for role in ('administration_record', 'narrative_mention', 'billing'):
            result = tool.slim_list(fixture(), tool.MedicationInput(partition=role))
            self.assertEqual(len(result['items']), 1)
            self.assertTrue(result['items'][0]['reference_only'])
            self.assertFalse(result['items'][0]['citation_eligible'])
        self.assertEqual(tool.slim_list(fixture(), tool.MedicationInput(cursor=99))['items'], [])

    def test_invalid_arguments_and_scope_rejected(self):
        for params in ({'partition':'foreign'}, {'scope':'all'}, {'version_id':'v'}, {'cursor':-1}, {'page_size':101}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                catalog.execute_general_tool(None, 'r', 'patient_record_medication_list', params)

    def test_field_difference_never_deduplicates(self):
        raw = fixture(); raw['items'][2]['dose'] = '999'
        self.assertEqual(tool.slim_list(raw, tool.MedicationInput())['total'], 3)


class MedicationReceiptTests(unittest.TestCase):
    setUp = base.CatalogTests.setUp
    write = base.CatalogTests.write
    fetch = base.CatalogTests.fetch

    def test_medication_navigation_cannot_be_cited_until_original_is_delivered(self):
        with patch.object(tool, 'load_list', return_value=fixture()):
            result = catalog.execute_general_tool(None, 'run', 'patient_record_medication_list', {})
        self.assertFalse(self.receipts)
        source = {'citation_eligible': False, 'unit_id': fixture()['items'][0]['sources'][0]['unit_id'],
                  'read_original': {'page_no': result['items'][0]['occurrences']['pages'][0]}}
        self.assertFalse(evidence.valid_subset(source, {}, qa_run_id='qa', user_id='owner', general_run_id='run'))
        self.assertFalse(evidence.validate_citation(None, self.ctx, {'source_ref':result['items'][0]['entry_id']}))
        page = {'page':{'status':'success','quality_grade':'较可靠'},
                'units':[{'unit_id':source['unit_id'],'full_text':'出院医嘱：继续口服甲药1 mg、乙药2 mg。','page_no':1}]}
        with patch.object(reads.access, 'page_content', return_value=page):
            original = catalog.execute_general_tool(None, 'run', 'patient_record_read_original', source['read_original'])
        receipt = original['items'][0]['source']
        self.assertTrue(evidence.validate_citation(None, self.ctx, receipt))
        self.assertFalse(evidence.validate_citation(None, self.ctx, {**receipt, 'excerpt':'甲药999 mg'}))
        self.assertFalse(source['citation_eligible'])


class MedicationServicePG(unittest.TestCase):
    from tests.unit import test_skill_run_encounter_contract as _s2
    setUpClass = classmethod(_s2.EncounterInputPGContracts.setUpClass.__func__)
    tearDownClass = classmethod(_s2.EncounterInputPGContracts.tearDownClass.__func__)
    connection = _s2.EncounterInputPGContracts.connection
    client = _s2.EncounterInputPGContracts.client
    upload = _s2.EncounterInputPGContracts.upload
    encounter = _s2.EncounterInputPGContracts.encounter
    readable = _s2.EncounterInputPGContracts.readable
    setUp = _s2.EncounterInputPGContracts.setUp
    raw = _s2.EncounterInputPGContracts.raw
    launch = _s2.EncounterInputPGContracts.launch

    def test_actual_read_only_service_uses_host_frozen_generation(self):
        import json
        import uuid
        from app.services import patient_record_run_context as contexts
        structure_id, generation_id, current_id = (str(uuid.uuid4()) for _ in range(3))
        with self.connection() as conn:
            run_id = self.launch(conn, False)
            context, _, _ = contexts.start_run_context(conn, run_id)
            conn.execute('''INSERT INTO patient_record_structures(structure_id,version_id,parse_run_id,input_hash,
                status,created_at,updated_at) VALUES(%s,%s,%s,'fixed','complete','fixture','fixture')''',
                (structure_id, self.vid, context['parse_run_id']))
            for gid, status, text in ((generation_id, 'superseded', '出院医嘱：继续口服阿司匹林1 mg。'),
                                      (current_id, 'published', '出院医嘱：继续口服阿司匹林999 mg。')):
                conn.execute('''INSERT INTO encounter_fact_generations(generation_id,version_id,parse_run_id,
                    structure_id,input_hash,ruleset,model_name,status,snapshot_json,created_at,updated_at)
                    VALUES(%s,%s,%s,%s,%s,'fixture','fixture',%s,%s,'fixture','fixture')''',
                    (gid, self.vid, context['parse_run_id'], structure_id, gid, status,
                     json.dumps(snapshot([unit(0, text)], '出院记录'), ensure_ascii=False)))
            conn.execute('UPDATE encounter_versions SET current_fact_generation_id=%s WHERE version_id=%s',
                (current_id, self.vid))
            context.update(structure_id=structure_id, generation_id=generation_id)
            conn.execute('UPDATE encounter_run_bindings SET context_json=%s WHERE run_id=%s',
                (json.dumps(context), run_id))
        with patch.object(tool, 'get_conn', self.connection), self.connection() as conn:
            result = catalog.execute_general_tool(conn, run_id, 'patient_record_medication_list', {'page_size':1})
            self.assertEqual(result['items'][0]['dose'], '1')
            self.assertEqual(result['coverage']['expected_page_count'], 1)
            self.assertFalse(result['items'][0]['citation_eligible'])
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM patient_record_returned_sources s '
                'JOIN patient_record_qa_runs q ON q.qa_run_id=s.qa_run_id WHERE q.general_run_id=%s',
                (run_id,)).fetchone()['n'], 0)
            self.assertEqual(conn.execute('SHOW transaction_read_only').fetchone()['transaction_read_only'], 'off')


class VocabularyS3Compact(unittest.TestCase):
    def test_pagination_and_material_compact_preserve_raw_and_status(self):
        from tests.support.vocabulary_s3 import context
        from app.services.material_blocks.assembly import compact_medication
        s=snapshot([unit(0,'出院医嘱：口服甲药20 mg 每日两次。口服乙药10 mg q12h。')],'出院记录')
        s['terminology_context']=context();result=compute_medication_list(s,CATALOG)
        first=tool.slim_list(result,tool.MedicationInput(page_size=1))
        last=tool.slim_list(result,tool.MedicationInput(cursor=first['next_cursor'],page_size=1))
        self.assertEqual(first['list_id'],last['list_id'])
        for packet in (first,last):
            item=packet['items'][0];compacted=compact_medication(item)
            self.assertEqual(compacted['frequency_raw'],item['frequency_raw'])
            self.assertEqual(compacted['terminology']['frequency']['status'],'matched')
            self.assertEqual(compacted['terminology_ref'],result['terminology_ref'])
        bounded=tool.bounded_list(result,tool.MedicationInput())
        self.assertTrue(all(x['frequency_raw'] and x['terminology']['frequency']['status']=='matched' for x in bounded['items']))
