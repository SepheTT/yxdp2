"""Pure contract checks; never use a model, OCR, Redis, vector or database."""
import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app.schemas.patient_record_snapshots import SnapshotPayload, SourceLocator, decode_json
from app.services import patient_record_snapshots as service
from app.services.patient_record_identity import snapshot_candidates


def raw():
    return {'info':{'id':'s','instid':'h','mc_code':'00012345','visit_type':2,'visit_number':'00056789',
                    'visit_date':'2026-01-01','patient_name':'合成'},
            'data':[{'id':'明细/😀','mcid':'s','data_source':'OTHER','data_type':'OTHER',
                     'data_content':'  原文\n😀\n\n尾行 ','data_json':'"{\\"dose\\":\\"1 mg\\"}"'}]}


class SnapshotContractTests(unittest.TestCase):
    def test_list_serializes_nullable_read_links_and_binds_current_actor(self):
        from datetime import date
        from uuid import UUID
        from app.services.patient_record_access import read_where
        version=UUID('00000000-0000-0000-0000-000000000001')
        encounter=UUID('00000000-0000-0000-0000-000000000002')
        rows=[dict(source_record_id='s',mc_code='00012345',visit_type=2,visit_date=date(2026,1,1),
                   detail_count=1,last_read_at='historical',last_version_id=version,last_encounter_id=encounter,
                   read_state='readable'),
              dict(source_record_id='empty',mc_code=None,visit_type=1,visit_date=None,
                   detail_count=0,last_read_at=None,last_version_id=None,last_encounter_id=None,read_state='unread')]
        with patch.object(service,'fetch_one',return_value={'n':2}), patch.object(service,'fetch_all',side_effect=[rows, []]) as query:
            result=service.list_source_records(None,'current-user',mc_code='00012345',visit_date='2026-01-01',limit=50,offset=50)
        self.assertEqual(result['total'],2)
        self.assertEqual(result['items'][0]['last_version_id'],str(version))
        self.assertEqual(result['items'][0]['last_encounter_id'],str(encounter))
        self.assertEqual(result['items'][0]['visit_date'],'2026-01-01')
        self.assertIsNone(result['items'][1]['last_version_id'])
        self.assertIsNone(result['items'][1]['last_encounter_id'])
        self.assertEqual([row['read_state'] for row in result['items']], ['readable', 'unread'])
        sql, parameters = query.call_args_list[0].args[1:]
        self.assertEqual(query.call_args_list[1].args[2], (['s', 'empty'],))
        version_acl, version_args = read_where(user_id='current-user', role='member', table_alias='v')
        encounter_acl, encounter_args = read_where(user_id='current-user', role='member', table_alias='e')
        self.assertIn(version_acl, sql)
        self.assertIn(encounter_acl, sql)
        self.assertEqual(parameters, ('current-user', 'current-user', *version_args, False, 'current-user',
                                      *encounter_args, 'current-user', '00012345', '2026-01-01', 50, 50))

    def payload(self,value=None):
        return service.normalize_payload(value or raw(),'2026-01-01T00:00:00Z','2026-01-01T00:00:01Z')

    def test_double_encoding_preserves_raw_and_recomputes(self):
        payload=self.payload()
        self.assertEqual(payload.data[0]['data_json'],{'dose':'1 mg'})
        self.assertIsInstance(payload.raw['data'][0]['data_json'],str)
        self.assertEqual(SnapshotPayload.model_validate(payload.model_dump()),payload)

    def test_decode_failures_keep_body(self):
        for value,status in [(None,'missing'),('bad','invalid'),([],'unsupported'),('[]','unsupported'),('"\\"{}\\""','unsupported')]:
            with self.subTest(status=status,value=value):
                item=raw();item['data'][0]['data_json']=value
                payload=self.payload(item)
                self.assertEqual(payload.data[0]['decode_status'],status)
                self.assertEqual(payload.data[0]['data_content'],item['data'][0]['data_content'])

    def test_cross_record_duplicate_missing_institution_rejected(self):
        for kind in ('association','duplicate','institution','no_inst','body'):
            item=raw()
            if kind=='association':item['data'][0]['mcid']='wrong'
            if kind=='duplicate':item['data']*=2
            if kind=='institution':item['data'][0]['instid']='wrong'
            if kind=='no_inst':item['info']['instid']=None
            if kind=='body':item['data'][0]['data_content']=None
            with self.subTest(kind=kind), self.assertRaises(ValueError):self.payload(item)

    def test_normalized_raw_tampering_rejected(self):
        payload=self.payload().model_dump()
        for where,key in [('source','inst_id'),('info','mc_code')]:
            item=copy.deepcopy(payload);item[where][key]='wrong'
            with self.assertRaises(ValueError):SnapshotPayload.model_validate(item)
        payload['data'][0]['data_content']='rewritten'
        with self.assertRaises(ValueError):SnapshotPayload.model_validate(payload)

    def test_unicode_segments_exact_all_characters_and_empty_manifest(self):
        text='\n'+('  中文😀\n\n'*800)+('长'*9000)+'\n'
        item=raw();item['data'][0]['data_content']=text
        item['data'].append({**item['data'][0],'id':'empty','data_content':''})
        payload=self.payload(item);version={'version_id':'v','parse_run_id':'p','file_sha256':'a'*64}
        with patch('app.services.patient_record_models.call_model',side_effect=AssertionError('model forbidden')):
            units=service.build_units(payload,version);manifest=service.build_manifest(payload,version,units)
        self.assertEqual(''.join(u['full_text'] for u in units),text)
        self.assertTrue(all(u['page_no'] is None and u['coordinates'] is None and u['table_ref'] is None for u in units))
        self.assertEqual(manifest['detail_count'],2);self.assertEqual(manifest['empty_count'],1)
        for u in units:
            loc=u['source']['locator'];self.assertEqual(text[loc['detail_start']:loc['detail_end']],u['full_text'])
            SourceLocator.model_validate({**loc,'manifest_sha256':'b'*64})
        self.assertTrue(all(len(u['full_text'])<=4000 for u in units))

    def test_manifest_detects_missing_or_rewritten_segment(self):
        payload=self.payload();version={'version_id':'v','parse_run_id':'p','file_sha256':'a'*64}
        units=service.build_units(payload,version)
        with self.assertRaises(ValueError):service.build_manifest(payload,version,[])
        units[0]['full_text']='changed'
        with self.assertRaises(ValueError):service.build_manifest(payload,version,units)

    def test_hash_content_order_and_read_time(self):
        original=raw(); changed=copy.deepcopy(original);changed['data'][0]['data_content']+='x'
        self.assertNotEqual(service.digest(original),service.digest(changed))
        self.assertEqual(service.digest(self.payload().raw),service.digest(service.normalize_payload(original,'2026-02-01','2026-02-02').raw))
        original['data'].append({**original['data'][0],'id':'d2'})
        self.assertNotEqual(service.digest(original),service.digest({**original,'data':list(reversed(original['data']))}))

    def test_identity_candidates_json_sources_not_admission_date(self):
        candidates=snapshot_candidates(self.payload(),'v','a'*64)['candidates']
        self.assertNotIn('admission_date',{c['field'] for c in candidates})
        self.assertEqual({c['field'] for c in candidates},{'source','name','medical_record_no','inpatient_no'})
        self.assertTrue(all(c['page_no'] is None and c['locator']['json_pointer'].startswith('/info/') for c in candidates))

    def test_atomic_json_freezes_original_string_and_no_temp_files(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'original.json';sha=service.atomic_json(path,raw())
            self.assertEqual(sha,hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(len(list(path.parent.iterdir())),1)

    def test_locator_missing_cross_ranges_negative_pages_rejected(self):
        loc={'version_id':'v','parse_run_id':'p','snapshot_sha256':'a'*64,'manifest_sha256':'b'*64,
             'detail_id':'d','unit_id':'u','segment_index':0,'start':0,'end':2,'detail_start':4,'detail_end':6}
        for change in ({'end':0},{'detail_end':4},{'snapshot_sha256':'short'},{'page_no':1},{'version_id':''},{'end':3}):
            with self.subTest(change=change),self.assertRaises(ValueError):SourceLocator.model_validate({**loc,**change})

    def test_snapshot_directory_waits_for_verified_input_and_model_scheduler_stays_closed(self):
        from app.services import patient_record_structure_storage as structures, patient_record_facts_storage as facts
        version={'source_kind':'mda_medcase'}
        with patch.object(structures.parsing,'bound_run',side_effect=AssertionError('must not invoke PDF')), patch.object(
                structures,'call_model',side_effect=AssertionError('model forbidden')), patch.object(
                service,'load_snapshot',side_effect=ValueError('SNAPSHOT_NOT_READY')) as verified:
            self.assertIsNone(structures.schedule(None,version))
            verified.assert_called_once_with(None,version)
        with patch.object(facts,'fetch_one',return_value={'version_id':'v','status':'active','source_kind':'mda_medcase'}), patch.object(facts.parsing,'bound_run',return_value={'parse_status':'queued'}), patch.object(facts,'manifest',side_effect=AssertionError('unreadable snapshot must not be mapped')):
            self.assertIsNone(facts.schedule(None,{**version,'version_id':'v'}))

    def test_loader_only_accepts_literal_inserts(self):
        from scripts.import_his_sample import normalize_sample,TOKEN
        def tokens(sql):return [m.group() for m in TOKEN.finditer(sql) if not m.group().isspace()]
        self.assertEqual(normalize_sample(tokens("INSERT INTO public.mda_medcase_info (id,instid) VALUES ('a','b');"))[0][0],'mda_medcase_info')
        for statement in ("DROP TABLE mda_medcase_info;","INSERT INTO users (id) VALUES ('x');","INSERT INTO mda_medcase_info (id) VALUES (pg_sleep(1));","INSERT INTO mda_medcase_info (id) SELECT 'x';"):
            with self.assertRaises(ValueError):normalize_sample(tokens(statement))


    def test_snapshot_reset_channel_and_artifacts_are_protected(self):
        from app.services import document_rag_reset_service as reset
        inventory={category:[] for category in reset.REQUIRED_INVENTORY_CATEGORIES}
        inventory['files']=[{'file_id':'private-snapshot','source_channel':'patient_record_snapshot'}]
        manifest=reset.build_reset_manifest(reset_operation_id='test-reset',inventory=inventory,catalog_fks=[],
            semantic_references=[],dependency_records={'artifact_paths.patient_record_snapshots':[{'normalized':{'path':'/tmp/private-snapshot.json'}}]},
            preserved_inventory={category:[] for category in reset.REQUIRED_PRESERVED_CATEGORIES},
            catalog_scan_complete=True,semantic_scan_complete=True,generated_at='test')
        self.assertFalse(manifest['ready'])
        self.assertEqual(manifest['patient_record_contamination'][0]['id'],'private-snapshot')
        registry={r['key']:r for r in reset.dependency_registry()['entries']}
        self.assertEqual(registry['artifact_paths.patient_record_snapshots']['action'],'preserve')
        self.assertIn('document_content_units',registry['document_parse_runs.patient_records']['owner'])


    def test_entry_accepts_only_selection_not_external_rows_or_owner(self):
        from app.api.v1.patient_records import HisRecordReadBody, HisRecordsQueryBody, router
        self.assertEqual(HisRecordReadBody.model_validate({'source_record_id':'s'}).source_record_id,'s')
        for addition in ({'raw':{}},{'owner_user_id':'someone'},{'data':[]},{'processing_mode':'full'}):
            with self.assertRaises(ValueError):HisRecordReadBody.model_validate({'source_record_id':'s',**addition})
        with self.assertRaises(ValueError):HisRecordsQueryBody.model_validate({'limit':201})
        self.assertFalse(any(r.path=='/patient-records/snapshot-imports' and 'POST' in r.methods for r in router.routes))
        self.assertTrue(any(r.path=='/patient-records/his-records/read' and 'POST' in r.methods for r in router.routes))
