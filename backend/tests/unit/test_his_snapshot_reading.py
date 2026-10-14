"""Deterministic MDA directory, exact Unicode coverage; synthetic rows only."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from unittest.mock import patch
from app.services import patient_record_snapshots as s
from app.services import patient_record_structure as structure
from app.services.patient_record_search import find_matches, find_snapshot_matches, completeness


def payload(count=200):
    codes=['COURSE_RECORD','LONGTERM_ORDER','ADMISSION_RECORD','CASE_COVER','TEMPORARY_ORDER','UNKNOWN','SUMMARY']
    raw={'info':{'id':'synthetic','instid':'synthetic','mc_code':None},'data':[
        {'id':str(i),'mcid':'synthetic','data_source':codes[i%len(codes)],'data_type':'TEXT',
         'data_content':('前😀\n目标'+ '长\n'*4500+'末目标') if i==100 else '' if i==3 else '目标😀\n',
         'visit_date':'2026-01-01','data_json':'bad' if i==4 else {}}
        for i in range(count)]}
    return s.normalize_payload(raw,'2026-01-01T00:00:00+00:00','2026-01-01T00:00:01+00:00')


V={'version_id':'v','parse_run_id':'p','file_sha256':'a'*64,'source_kind':'mda_medcase'}


class SnapshotReadingTests(unittest.TestCase):
    def test_all_200_details_exact_segments_unique_directory_and_unknown_empty(self):
        p=payload()
        with patch.object(structure,'call_model',side_effect=AssertionError('model forbidden')):
            units=s.build_units(p,V); manifest=s.build_manifest(p,V,units)
            directory=s.build_directory(p,V,units,'sid')
        self.assertEqual(manifest['detail_count'],200)
        self.assertEqual(manifest['empty_count'],1)
        self.assertEqual(len([d for n in directory['items'] for d in n['detail_ids']]),200)
        for d in p.data:
            us=[u for u in units if u['source']['locator']['detail_id']==d['id']]
            self.assertEqual(''.join(u['full_text'] for u in us),d['data_content'])
            self.assertEqual(sum(d['id'] in n['detail_ids'] for n in directory['items']),1)
            end=0
            for u in us:
                loc=u['source']['locator'];self.assertEqual(loc['detail_start'],end)
                end=loc['detail_end'];self.assertEqual(d['data_content'][loc['detail_start']:end],u['full_text'])
                self.assertIsNone(u['page_no']);self.assertIsNone(u['coordinates'])
        courses=[n for n in directory['items'] if n['source_code']=='COURSE_RECORD']
        self.assertEqual(len(courses),29);self.assertTrue(all(len(n['detail_ids'])==1 for n in courses))
        self.assertTrue(all(n['document_type']=='未识别' for n in directory['items'] if n['source_code'] in ('UNKNOWN','SUMMARY')))

    def test_new_source_types_do_not_relabel_frozen_legacy_directories(self):
        p=payload(14);units=s.build_units(p,V)
        legacy=s.build_directory(p,V,units,'sid')
        current=s.build_directory(p,{**V,'source_metadata_json':{'directory_types_version':'mda-source-types/v2'}},units,'sid')
        self.assertTrue(all(n['document_type']=='未识别' for n in legacy['items'] if n['source_code']=='SUMMARY'))
        self.assertTrue(all(n['document_type']=='病案摘要' for n in current['items'] if n['source_code']=='SUMMARY'))
        self.assertEqual([n['unit_ids'] for n in legacy['items']],[n['unit_ids'] for n in current['items']])

    def test_unmarked_frozen_v2_types_read_without_changing_version_or_boundaries(self):
        from app.services import patient_record_structure_storage as storage
        p=payload(14);units=s.build_units(p,V)
        frozen=dict(version_id='v',parse_run_id='p',input_hash='hash',units=units,payload=p)
        marked={**V,'source_metadata_json':{'directory_types_version':'mda-source-types/v2'}}
        directory=s.build_directory(p,marked,units,'sid')
        artifact={**{k:v for k,v in frozen.items() if k!='payload'},'directory':directory}
        row=dict(structure_id='sid',result_json=json.dumps(directory),state_json=json.dumps({'ruleset':s.DIRECTORY_RULESET}))
        original=copy.deepcopy(V)
        with patch.object(s,'fetch_one',return_value=row),patch.object(storage,'read_artifact',return_value=artifact):
            self.assertEqual(s.snapshot_directory(None,V,frozen)['items'],directory['items'])
            # An explicit legacy marker never gets relabelled by the fallback.
            with self.assertRaisesRegex(ValueError,'SNAPSHOT_DIRECTORY_CORRUPT'):
                s.snapshot_directory(None,{**V,'source_metadata_json':{'directory_types_version':'legacy'}},frozen)
        self.assertEqual(V,original)

    def test_unmarked_directory_still_rejects_arbitrary_types_and_boundary_changes(self):
        from app.services import patient_record_structure_storage as storage
        p=payload(14);units=s.build_units(p,V)
        frozen=dict(version_id='v',parse_run_id='p',input_hash='hash',units=units,payload=p)
        marked={**V,'source_metadata_json':{'directory_types_version':'mda-source-types/v2'}}
        for key,value in (('document_type','伪造类型'),('unit_ids',[]),('type_status','伪造状态')):
            directory=s.build_directory(p,marked,units,'sid');directory['items'][0][key]=value
            artifact={**{k:v for k,v in frozen.items() if k!='payload'},'directory':directory}
            row=dict(structure_id='sid',result_json=json.dumps(directory),state_json=json.dumps({'ruleset':s.DIRECTORY_RULESET}))
            with patch.object(s,'fetch_one',return_value=row),patch.object(storage,'read_artifact',return_value=artifact):
                with self.assertRaisesRegex(ValueError,'SNAPSHOT_DIRECTORY_CORRUPT'):
                    s.snapshot_directory(None,V,frozen)

    def test_unit_missing_duplicate_reordered_and_invalid_ranges_rejected(self):
        p=payload(10);units=s.build_units(p,V);nodes=s.build_directory(p,V,units,'sid')['items']
        for broken in (units[:-1],units+[units[-1]],list(reversed(units))):
            with self.assertRaises(ValueError):structure.validate_coverage(broken,{},nodes,source_kind='mda_medcase')
        changed=copy.deepcopy(nodes);changed[0]['start_page']=1
        with self.assertRaises(ValueError):structure.validate_coverage(units,{},changed,source_kind='mda_medcase')

    def test_first_middle_last_and_empty_keyword_not_empty_source(self):
        p=payload();units=s.build_units(p,V)
        matches=find_matches(units,'目标')
        details={next(u['source']['locator']['detail_id'] for u in units if u['unit_id']==m['unit_id']) for m in matches}
        self.assertTrue({'0','100','199'}<=details)
        self.assertEqual(find_matches(units,''),[])
        manifest=s.build_manifest(p,V,units)
        self.assertEqual(completeness([],{'status':'complete'},manifest=manifest)['status'],'complete')
        self.assertFalse(completeness([],{'status':'complete'},manifest=manifest)['empty_source'])
        empty=s.build_manifest(payload(0),V,[])
        self.assertEqual(completeness([],{'status':'complete'},manifest=empty)['status'],'empty')

    def test_search_across_segment_boundary_keeps_real_unit_intersections(self):
        p=payload(1);p.data[0]['data_content']='甲'*3999+'目标'+'😀尾'
        units=s.build_units(p,V)
        hits=find_snapshot_matches(units,'目标')
        self.assertEqual(len(hits),1)
        hit=hits[0];self.assertEqual(hit['detail_match_start'],3999);self.assertEqual(hit['detail_match_end'],4001)
        self.assertEqual(len(hit['locators']),2)
        by_id={u['unit_id']:u for u in units}
        self.assertEqual(''.join(by_id[l['unit_id']]['full_text'][l['start']:l['end']] for l in hit['locators']),'目标')
