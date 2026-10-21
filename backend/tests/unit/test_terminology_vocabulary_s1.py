"""Approved S1 semantic and frozen-material contracts; synthetic only."""
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from app.services.terminology_vocabulary import DATA_DIR, LEGACY_REF, load_seed, match_term, project_per_day
from app.services.table_supply_days import compute_supply_days
from app.services.table_review_service import digest

class SemanticTests(unittest.TestCase):
    def setUp(self): self.snapshot=load_seed()
    def match(self,raw,dimension='frequency'):return match_term(raw,dimension,self.snapshot)
    def test_reviewed_positive_terms(self):
        for dimension,pairs in [('frequency',[('每日一次','qd'),('每日1次','qd'),('1次/日','qd'),('qd','qd'),('每日两次','bid'),('bid','bid'),('q12h','q12h')]),('route',[('静滴','iv_drip'),('静点','iv_drip'),('ivgtt','iv_drip'),('静脉滴注','iv_drip'),('静注','iv_injection'),('静脉注射','iv_injection'),('po','oral'),('口服','oral')])]:
            for raw,cid in pairs:
                with self.subTest(raw=raw):
                    r=self.match(raw,dimension);self.assertEqual((r['status'],r['concept_id']),('matched',cid));self.assertEqual(r['raw_text'],raw)
    def test_count_and_interval_remain_distinct(self):
        for count,interval,multiplier in [('bid','q12h','2'),('qd','q24h','1')]:
            a,b=self.match(count),self.match(interval)
            self.assertNotEqual(a['concept_id'],b['concept_id']);self.assertNotEqual(a['timing'],b['timing'])
            self.assertEqual(project_per_day(a)['doses_per_day'],multiplier);self.assertEqual(project_per_day(b)['doses_per_day'],multiplier)
        self.assertEqual(self.match('q24h')['standard_mappings'],[])
        self.assertEqual(self.match('qd')['standard_mappings'][0]['code'],'09');self.assertEqual(self.match('bid')['standard_mappings'][0]['code'],'01')
    def test_routes_ambiguity_broader_and_substring_boundaries(self):
        self.assertEqual(self.match('iv','route')['status'],'ambiguous')
        self.assertEqual(self.match('静脉注射或静脉滴注','route')['status'],'broader_only')
        for raw in ['pivot','药品po','po药品','iv+drip','iv/drip','i.v.','泵入','管路冲洗']:
            self.assertFalse(self.match(raw,'route')['recognized'],raw)
        for raw in ['po/ivgtt','口服、静滴']:self.assertEqual(self.match(raw,'route')['status'],'ambiguous')
        for raw in ['药bid','bid药','bid prn','qd/必要时','qd+bid','bid；q12h','qd 按需']:self.assertFalse(self.match(raw)['recognized'],raw)
    def test_missing_unknown_actual_other(self):
        for raw,status in [(None,'missing'),('  ','missing'),('未登记','unknown'),('其他','matched')]:self.assertEqual(self.match(raw)['status'],status)
        self.assertEqual(self.match('其他')['concept_id'],'frequency_other');self.assertIsNone(project_per_day(self.match('其他'))['doses_per_day'])
        for raw,dim in [('未登记','frequency'),('iv','route'),('注射用药','route')]:
            self.assertFalse(self.match(raw,dim)['recognized']);self.assertIsNone(project_per_day(self.match(raw,dim))['doses_per_day'])
    def test_events_never_get_daily_count(self):
        for raw in ['st','prn','必要时','按需','术前30min','术前 0.5 小时','术前','术中']:
            r=self.match(raw);self.assertEqual(r['status'],'matched',raw);self.assertEqual(r['timing']['kind'],'event');self.assertIsNone(project_per_day(r,allow_cross_day_average=True)['doses_per_day'])
    def test_cross_day_average_and_daily_events(self):
        r=self.match('qod');self.assertEqual(project_per_day(r)['status'],'unsupported')
        self.assertEqual(project_per_day(r,allow_cross_day_average=True),dict(status='computed',doses_per_day='0.5',basis='cross_day_average'))
        self.assertEqual([self.match(raw)['timing']['event'] for raw in ['qm','qn','Hs']],['morning','night','bedtime'])
        self.assertEqual(project_per_day(self.match('q48h'))['status'],'unsupported')
    def test_cross_day_aliases(self):
        self.assertEqual(self.match('q2d')['concept_id'], 'qod')
        for n in range(3, 7):
            for text in (f'q{n}d', f'每{n}天一次', f'每{n}天1次'):
                with self.subTest(text=text):
                    matched = self.match(text)
                    self.assertEqual(matched['concept_id'], f'q{n}d')
                    self.assertEqual(matched['timing'], dict(kind='cross_day', count='1', period_days=str(n)))
                    self.assertEqual(project_per_day(matched)['status'], 'unsupported')
                    self.assertEqual(project_per_day(matched, allow_cross_day_average=True)['status'], 'computed')
    def test_registered_parameter_grammars(self):
        for raw,kind,number in [('q1.5h','interval_hours','1.5'),('每 12 小时','interval_hours','12'),('每日 5 次','count_per_day','5'),('5次/天','count_per_day','5'),('2次/d','count_per_day','2'),('2/day','count_per_day','2')]:
            r=self.match(raw);self.assertEqual(r['status'],'matched',raw);self.assertEqual(r['timing'],dict(kind=kind,**({'hours':number} if kind=='interval_hours' else {'count':number})));self.assertEqual(r['raw_text'],raw)
        for raw in ['5/day','q1.5h']:self.assertEqual(self.match(raw)['standard_mappings'],[])
        for raw in ['q0h','q-1h','每日0次','-2/day','0/day','每日乱码次','q8h q12h','q1 2h','q12\nh q24h','b id','every 12 hours','术前0min']:self.assertFalse(self.match(raw)['recognized'],raw)
    def test_width_whitespace_original_offsets(self):
        for raw,cid,dim in [(' Ｑ１２Ｈ ','q12h','frequency'),('静 脉\n滴 注','iv_drip','route'),(' iv\n drip ','iv_drip','route'),('每日\n １ 次','qd','frequency')]:
            r=self.match(raw,dim);self.assertEqual((r['status'],r['concept_id']),('matched',cid));self.assertEqual(r['span'],[0,len(raw)]);self.assertEqual(raw[slice(*r['span'])],r['raw_text'])
        for raw,dim in [('q1\n2h','frequency'),('iv+\ndrip','route')]:self.assertFalse(self.match(raw,dim)['recognized'])
    def test_immutable_snapshot_hash_fail_closed(self):
        self.assertEqual(self.snapshot.ref['content_hash'],hashlib.sha256((DATA_DIR/'frequency-route.v1.json').read_bytes()).hexdigest());self.assertEqual(load_seed(self.snapshot.ref).ref,self.snapshot.ref)
        with self.assertRaises(TypeError):self.snapshot.payload['aliases'][0]['concept_id']='qd'
        for key,value in [('content_hash','wrong'),('seed_version','missing/v1'),('matcher_version','wrong/v2'),('scope_id','hospital-A')]:
            ref=self.snapshot.ref;ref[key]=value
            with self.assertRaises(ValueError):load_seed(ref)
        original=Path.read_bytes
        with patch.object(Path,'read_bytes',lambda p:original(p)+b' ' if p.name=='frequency-route.v1.json' else original(p)):
            with self.assertRaisesRegex(ValueError,'hash_mismatch'):load_seed()
    def test_national_source_records_and_string_codes(self):
        concepts=self.snapshot.payload['concepts']
        self.assertEqual(sum('national_routes' in c['source_refs'] for c in concepts),26);self.assertEqual(sum('national_frequencies' in c['source_refs'] for c in concepts),14)
        self.assertTrue(all(isinstance(m['code'],str) for c in concepts for m in c['standard_mappings']))
        self.assertEqual(self.match('阴道用药','route')['concept_id'],'vaginal');self.assertEqual(self.match('气管内用药','route')['concept_id'],'intratracheal')

class SupplyTests(unittest.TestCase):
    def test_q3d_pack_supply_days(self):
        result = self.compute(specification='15mg*14粒', quantity='1', packaging='盒', dose='15mg', frequency='q3d')
        self.assertEqual(result['status'], 'computed')
        self.assertEqual(result['days'], '42')
        self.assertEqual(result['frequency_projection']['basis'], 'cross_day_average')
    def compute(self,**changes):
        fields=dict(specification='20mg',quantity='28粒',dose='20mg',frequency='qd',route='口服');fields.update(changes);return compute_supply_days(fields)
    def test_rates_averages_and_events(self):
        for frequency,days in [('每日一次','28'),('每日1次','28'),('1次/日','28'),('每日两次','14'),('bid','14'),('q12h','14'),('q24h','28'),('qm','28'),('qn','28'),('Hs','28'),('qod','56')]:
            r=self.compute(frequency=frequency);self.assertEqual(r['days'],days,frequency);self.assertEqual(r['terminology']['frequency']['raw_text'],frequency)
        r=self.compute(frequency='qod');self.assertEqual(r['frequency_projection']['basis'],'cross_day_average');self.assertIn('跨日平均',r['meaning'])
        for frequency in ['st','prn','必要时','术前30min','术中','q0h','unknown','qd/必要时']:self.assertEqual(self.compute(frequency=frequency)['status'],'gap')
    def test_confirmed_injection_ceil_unknown_route_gap(self):
        fields=dict(specification='40mg',quantity='1支',dose='30mg')
        for route in ['ivgtt','静滴','静注','im','ih','sc']:
            r=self.compute(**fields,route=route);self.assertEqual(r['days'],'1');self.assertIn('ceil',r['formula'])
        for route in ['iv','','unknown','静脉注射或静脉滴注','其他用药途径']:
            r=self.compute(**fields,route=route);self.assertEqual(r['reason'],'route_ambiguous_or_unsupported_for_container')
        self.assertEqual(self.compute(**fields,route='iv',raw_name='注射用合成药')['days'],'1');self.assertEqual(self.compute(**fields,route='',dosage_form='注射剂')['days'],'1')
        self.assertEqual(self.compute(**fields,route='口服')['days'],'1.333333333333333333333333333')
        r=compute_supply_days(dict(fields,frequency='qd',route='口服'),{'route':{'ref_id':'route-source'}})
        self.assertIn('route-source',r['input_refs'])
    def test_arithmetic_packs_dimensions(self):
        self.assertEqual(self.compute(specification='0.02g',frequency='bid')['days'],'14')
        self.assertEqual(self.compute(specification='20mg×14片/盒',quantity='2盒',dose='1片')['days'],'28');self.assertEqual(self.compute(specification='20mg×14片/盒',quantity='14片')['days'],'14')
        for changes in [dict(dose='20ml'),dict(quantity='0'),dict(quantity='-1'),dict(dose='1片'),dict(specification='100ml:0.9g:2g'),dict(quantity='1盒'),dict(specification='20mg×14片/盒',quantity='2'),dict(quantity='2盒',packaging='瓶')]:self.assertEqual(self.compute(**changes)['status'],'gap',changes)
        self.assertEqual(self.compute(specification='100ml:0.9g',quantity='1瓶',dose='100ml')['days'],'1')
    def test_raw_inputs_dosage_form_evidence(self):
        refs={'frequency':dict(ref_id='freq',raw_text=' Ｑ１２Ｈ '),'dosage_form':dict(ref_id='form',raw_text='注射剂')}
        r=compute_supply_days(dict(specification='40mg',quantity='1瓶',dose='30mg',frequency='Ｑ１２Ｈ',dosage_form='注射剂'),refs)
        self.assertEqual(r['terminology']['frequency']['raw_text'],' Ｑ１２Ｈ ');self.assertEqual(r['raw_inputs']['frequency'],' Ｑ１２Ｈ ');self.assertEqual(r['days'],'0.5');self.assertIn('form',r['input_refs'])
