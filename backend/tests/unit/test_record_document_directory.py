"""Frozen legacy directories and document grouping for new synthetic snapshots."""
import copy
import json
import unittest
from pathlib import Path
from unittest.mock import patch
from app.services import patient_record_snapshots as s
from app.services import patient_record_structure_storage as storage

VERSION = dict(version_id='v', parse_run_id='p', file_sha256='a'*64, source_kind='mda_medcase')


def payload():
    rows = [
        ('a','LABORATORY_REPORT','2026-01-02','B','甲'),
        ('b','COURSE_RECORD','2026-01-01',None,'乙'),
        ('c','LABORATORY_REPORT','2026-01-01','A','丙'),
        ('d','LONGTERM_ORDER',None,None,'丁'),
        ('e','LABORATORY_REPORT','2026-01-01','A',''),
        ('f','COURSE_RECORD',None,None,'戊'),
        ('g','LONGTERM_ORDER',None,None,'己'),
        ('h','LABORATORY_REPORT',None,None,'庚'),
        ('i','LABORATORY_REPORT','2026-01-01',None,'辛'),
        ('j','SUMMARY',None,None,''),
        ('k','ULTRASOUND_REPORT','2026-01-02','B','壬'),
        ('l','ULTRASOUND_REPORT','2026-01-01','A','癸'),
        ('m','ULTRASOUND_REPORT','2026-01-01','A','子')]
    raw = dict(info=dict(id='synthetic',instid='synthetic'), data=[
        dict(id=key, mcid='synthetic', data_type='TEXT', data_source=code,
             visit_date=date, header_content=header, data_content=text)
        for key,code,date,header,text in rows])
    return s.normalize_payload(raw, '2026-01-01', '2026-01-01')


class DocumentDirectoryTests(unittest.TestCase):
    def version(self, marker='mda-source-types/v3'):
        return dict(VERSION, source_metadata_json=dict(directory_types_version=marker))

    def test_v3_groups_reports_dates_headers_and_nonadjacent_categories_with_empty_details(self):
        data = payload(); version = self.version(); units = s.build_units(data, version)
        directory = s.build_directory(data, version, units, 'sid')
        expected = [['c','e'],['i'],['a'],['h'],['b'],['f'],['d','g'],['j'],['l','m'],['k']]
        self.assertEqual([n['detail_ids'] for n in directory['items']], expected)
        self.assertEqual([uid for n in directory['items'] for uid in n['unit_ids']],
                         [u['unit_id'] for u in units])
        self.assertEqual(directory['coverage']['detail_count'], len(data.data))
        self.assertEqual(directory['coverage']['empty_count'], 2)
        self.assertEqual(directory['items'][0]['title'], '检验报告 2026-01-01')
        self.assertEqual(directory['items'][0]['detail_count'], 2)
        self.assertEqual(directory['items'][3]['title'], '检验报告')
        old_units = s.build_units(data, self.version('mda-source-types/v2'))
        self.assertEqual({u['unit_id']:u['full_text'] for u in units},
                         {u['unit_id']:u['full_text'] for u in old_units})
        self.assertEqual(s.build_directory(data, version, units, 'sid'), directory)
        with self.assertRaises(ValueError):
            s.build_directory(data, version, list(reversed(units)), 'sid')

    def test_empty_first_detail_and_blank_group_fields_keep_exact_ranges(self):
        raw = copy.deepcopy(payload().raw)
        raw['data'][2]['data_content'] = ''
        raw['data'][4]['data_content'] = '合成原文'
        raw['data'].append(dict(id='n',mcid='synthetic',data_type='TEXT',
            data_source='LABORATORY_REPORT',visit_date='',header_content='',data_content=''))
        data = s.normalize_payload(raw,'2026-01-01','2026-01-01')
        version = self.version(); units = s.build_units(data,version)
        result = s.build_directory(data,version,units,'sid')
        self.assertEqual(result['items'][0]['detail_ids'],['c','e'])
        self.assertEqual(result['items'][0]['start_unit_id'],result['items'][0]['unit_ids'][0])
        self.assertEqual(result['items'][3]['detail_ids'],['h','n'])
        self.assertEqual([u for n in result['items'] for u in n['unit_ids']], [u['unit_id'] for u in units])
        self.assertEqual(result['coverage']['detail_count'],14)

    def test_legacy_v2_and_early_unmarked_v2_rebuild_every_field_unchanged(self):
        golden = json.loads((Path(__file__).parents[1]/'fixtures/record_document_legacy.json').read_text())
        data = payload()
        for marker in (None, 'mda-source-types/v2'):
            with self.subTest(marker=marker):
                version = VERSION if marker is None else self.version(marker)
                units = s.build_units(data, version)
                result = s.build_directory(data, version, units, 'sid')
                self.assertEqual(units, golden['units'])
                self.assertEqual(result, golden['legacy' if marker is None else 'v2'])
                self.assertTrue(all('title' not in n and 'detail_count' not in n for n in result['items']))
                snap = dict(version_id='v',parse_run_id='p',input_hash='hash',units=units,payload=data)
                for frozen in ([result, golden['v2']] if marker is None else [result]):
                    artifact = {**{k:v for k,v in snap.items() if k!='payload'},'directory':frozen}
                    row = dict(structure_id='sid',result_json=json.dumps(frozen),state_json=json.dumps(dict(ruleset='mda-directory/v1')))
                    with patch.object(s,'fetch_one',return_value=row), patch.object(storage,'read_artifact',return_value=artifact):
                        self.assertEqual(s.snapshot_directory(None,version,snap)['items'],frozen['items'])
                        broken = copy.deepcopy(artifact); broken['directory']['items'][0]['title']='unexpected'
                        with patch.object(storage,'read_artifact',return_value=broken), self.assertRaises(ValueError):
                            s.snapshot_directory(None,version,snap)
        self.assertEqual(s.DIRECTORY_RULESET, 'mda-directory/v1')

    def test_v3_ruleset_is_used_in_hash_and_strict_directory_state(self):
        data = payload(); version = self.version(); units = s.build_units(data,version)
        snap = dict(version_id='v',parse_run_id='p',input_hash='hash',units=units,payload=data)
        result = s.build_directory(data,version,units,'sid')
        artifact = {**{k:v for k,v in snap.items() if k!='payload'},'directory':result}
        row = dict(structure_id='sid',result_json=json.dumps(result),state_json=json.dumps(dict(ruleset='mda-directory/v3')))
        with patch.object(s,'fetch_one',return_value=row), patch.object(storage,'read_artifact',return_value=artifact):
            self.assertEqual(s.snapshot_directory(None,version,snap)['items'], result['items'])
            row['state_json'] = json.dumps(dict(ruleset=s.DIRECTORY_RULESET))
            with self.assertRaisesRegex(ValueError, 'SNAPSHOT_DIRECTORY_CORRUPT'):
                s.snapshot_directory(None,version,snap)
        run = dict(parse_status='success',parse_run_id='p',artifact_paths_json=json.dumps(dict(manifest=dict(sha256='manifest'))))
        with patch.object(s,'fetch_one',return_value=None) as fetch:
            s.presentation_structure(None,version,run)
        expected = s.digest(dict(snapshot=version['file_sha256'],manifest='manifest',ruleset='mda-directory/v3',
                                 mapping=s.MAPPING_VERSION,segments=s.SEGMENT_VERSION))
        self.assertEqual(fetch.call_args.args[2][-1], expected)
