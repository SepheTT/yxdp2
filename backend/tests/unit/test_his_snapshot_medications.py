import copy
import unittest
from tests.support.his_facts import detail,snapshot,CATALOG
from app.services import patient_record_his_mapping as h
from app.services.patient_record_medication_service import compute_medication_list
from app.services.patient_record_medication_contract import MedicationScope,validate_medication_list
from app.services.patient_record_medication_tool import slim_list,bounded_list,MedicationInput


class HisMedicationTests(unittest.TestCase):
    def test_daily_unique_ambiguous_orphan_unsupported_and_same_base_not_deduplicated(self):
        cases=[([detail('a'),detail('v',typ='V_MEDICATION')],'attached'),
            ([detail('a'),detail('b'),detail('v',typ='V_MEDICATION')],'ambiguous'),
            ([detail('v',typ='V_MEDICATION')],'orphan'),
            ([detail('a'),detail('v',typ='V_MEDICATION',dose=None)],'unsupported')]
        for rows,status in cases:
            result=compute_medication_list(snapshot(*rows),CATALOG)
            self.assertEqual(result['detail_decisions'][-1]['status'],status)
            self.assertEqual(result['coverage']['base_medication_count'],len(rows)-1)
            self.assertEqual(sum(len(result[b]) for b in ('items','unresolved_items','excluded_items')),len(rows)-1)
            self.assertEqual(result['coverage']['silent_dropping'],0)
        result=compute_medication_list(snapshot(detail('a'),detail('b')),CATALOG)
        self.assertEqual(result['total'],2);self.assertNotEqual(result['items'][0]['item_id'],result['items'][1]['item_id'])
        grouped=slim_list(result,MedicationInput(partition='order'))
        self.assertEqual(sum(len(i['occurrences']) for i in grouped['items']),2)

    def test_daily_signature_never_name_only_or_cross_group_and_treatment_no_new_object(self):
        rows=[detail('a'),detail('v',typ='V_MEDICATION',dose='2 mg'),detail('t',typ='TREATMENT'),detail('vt',typ='V_TREATMENT')]
        r=compute_medication_list(snapshot(*rows),CATALOG)
        self.assertEqual(r['detail_decisions'][1]['status'],'orphan')
        self.assertEqual(r['detail_decisions'][3]['status'],'attached')
        self.assertEqual(r['total'],2);self.assertEqual(len(r['excluded_items']),1)
        self.assertIsNone(r['excluded_items'][0]['administration_time'])

    def test_unknown_missing_conflict_empty_wrong_json_preserved_in_denominator(self):
        rows=[detail('unknown',drug_name='未知药'),detail('missing',dose=None),detail('conflict'),detail('empty'),detail('json')]
        rows[2]['data_content']=rows[2]['data_content'].replace('1 mg','9 mg');rows[3]['data_content']='';rows[4]['data_json']='bad'
        r=compute_medication_list(snapshot(*rows),CATALOG)
        self.assertEqual(r['total'],5);self.assertEqual(len(r['unresolved_items']),5)
        self.assertEqual(r['coverage']['expected_detail_count'],5)
        self.assertEqual(r['catalog_gap'],1);self.assertEqual(r['coverage']['silent_dropping'],0)
        self.assertTrue(r['unresolved_items'][3]['sources'][0]['raw_only'])

    def test_all_details_and_narrative_intervals_accounted_navigation_not_citation(self):
        rows=[detail('a'),detail('v',typ='V_MEDICATION'),detail('t',typ='TREATMENT'),detail('n',typ='COURSE_INFO',source='COURSE_RECORD')]
        r=compute_medication_list(snapshot(*rows),CATALOG)
        self.assertEqual(r['schema_version'],5);self.assertEqual(len(r['detail_decisions']),4)
        for i in r['items']+r['excluded_items']:
            for s in i['sources']:self.assertIsNone(s['page_no']);self.assertFalse(s['citation_eligible'])
        view=bounded_list(r,MedicationInput(partition='order',page_size=1),material_sources=True)
        self.assertEqual(view['items'][0]['occurrences']['pages'],[])
        self.assertTrue(view['items'][0]['sources'][0]['locator'])
        self.assertEqual(view['coverage']['expected_detail_count'],4)
        self.assertEqual(view['detail_gap_counts']['deferred'],1)
        self.assertNotIn('按页',view['citation_policy'])
        for mutation in ('omit','page','hash','citation','span'):
            changed=copy.deepcopy(r)
            if mutation=='omit':changed['detail_decisions'].pop()
            elif mutation=='span':changed['span_decisions']=[]
            elif mutation=='page':changed['items'][0]['sources'][0]['page_no']=1
            elif mutation=='hash':changed['items'][0]['sources'][0]['locator']['manifest_sha256']='c'*64
            else:changed['items'][0]['sources'][0]['citation_eligible']=True
            with self.assertRaises(ValueError):validate_medication_list(changed)

    def test_scope_pdf_positive_page_and_his_manifest_required(self):
        ids=dict(encounter_id='e',version_id='v',parse_run_id='p',structure_id='s',generation_id='g',file_sha256='a'*64)
        MedicationScope(**ids,expected_page_count=1)
        MedicationScope(**ids,expected_page_count=None,source_kind='mda_medcase',manifest_ref='b'*64,expected_detail_count=1)
        for args in (dict(expected_page_count=None),dict(expected_page_count=0),dict(expected_page_count=1,source_kind='mda_medcase')):
            with self.assertRaises(ValueError):MedicationScope(**ids,**args)
