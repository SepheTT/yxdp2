"""Deterministic MDA directory, exact Unicode coverage; synthetic rows only."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from datetime import date
from unittest.mock import patch
from app.services import patient_record_identity as identity
from app.services import patient_record_snapshots as s
from app.services import patient_record_structure as structure
from app.services import patient_record_visit_summary as visit_summary
from app.services.patient_record_reading import public_snapshot_reading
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
    def test_detail_label_preserves_clinical_titles_and_dates(self):
        for title in ('注射用青霉素[80万U]', 'CT: 右肺复查', 'SpO2: 98%',
                      '“复查”记录', '[2025-12-15] 查房记录'):
            with self.subTest(title=title):
                self.assertEqual(
                    s.detail_label({'data_content': f'{title}\n正文', 'visit_date': date(2025, 12, 15)}),
                    {'title': title, 'date': '2025-12-15'},
                )
        self.assertEqual(s.detail_label({
            'data_content': '医嘱：注射用青霉素[80万U]',
            'data_json': {'drug_name': '注射用青霉素[80万U]', 'order_start_date': 20251215},
        }), {'title': '注射用青霉素[80万U]', 'date': '20251215'})

    def test_detail_label_omits_json_and_machine_keys(self):
        for content in ('{"drug_name":"示例药"}', '[\n  "示例值"\n]', 'drug_name: 示例药',
                        '"department": "示例科室"', '前缀｛技术数据｝'):
            with self.subTest(content=content):
                self.assertEqual(s.detail_label({'data_content': content, 'visit_date': '{"a":1}'}),
                                 {'title': '原文', 'date': None})
        self.assertEqual(s.detail_label({'data_content': ' \n '}), {'title': '空明细', 'date': None})

    def test_visit_summary_bounds_identity_and_preserves_fields_with_many_details(self):
        text = '主要诊断：合成诊断   姓名：合成身份'
        cover = dict(version_id='v', source_code='CASE_COVER', data_type='BASIC_INFO', data_json={},
                     full_text=text, locator=dict(detail_id='cover', unit_id='unit', detail_start=7))
        unrelated = {**cover, 'full_text': '其他记录：合成内容'}
        with patch.object(visit_summary, 'fetch_all', side_effect=[[cover], [], []]):
            summary = visit_summary.for_versions(None, ['v'])['v']
        self.assertEqual(summary['diagnosis']['value'], '合成诊断')
        self.assertNotIn('surgery', summary)
        evidence = summary['diagnosis']
        self.assertEqual(text[evidence['start'] - 7:evidence['end'] - 7], '合成诊断')
        with patch.object(visit_summary, 'fetch_all', side_effect=[[cover, *([unrelated] * 15)], [], []]):
            summary = visit_summary.for_versions(None, ['v'])['v']
        self.assertEqual(summary['diagnosis']['value'], '合成诊断')

    def test_pdf_summary_reads_confirmed_date_and_never_limits_before_checking_conflicts(self):
        def fact(dimension, excerpt, **fields):
            return dict(version_id='v', dimension=dimension, page_no=1, unit_id='unit', excerpt=excerpt,
                        payload_json={'fields': fields})

        diagnosis = fact('diagnosis', '合成诊断甲', category='主要诊断', name='合成诊断甲')
        conflict = fact('diagnosis', '合成诊断乙', category='主要诊断', name='合成诊断乙')
        department = fact('basic_info', '合成科室', name='科室', value='合成科室')
        date = dict(version_id='v', raw_value='2026年1月2日', source_ref_json={
            'field': 'admission_date', 'value': '2026年1月2日', 'page_no': 2, 'snippet': '入院日期 2026年1月2日'})
        with patch.object(visit_summary, 'fetch_all', side_effect=[[], [*([diagnosis] * 26), conflict, department], [date]]) as query:
            result = visit_summary.for_versions(None, ['v'])['v']
        self.assertNotIn('diagnosis', result)
        self.assertEqual(result['department']['value'], '合成科室')
        self.assertEqual(result['admission_date']['page'], 2)
        self.assertNotIn('LIMIT', query.call_args_list[1].args[1])

    def test_visit_summary_uses_exact_diagnosis_and_ignores_unlabelled_surgery(self):
        fields = {'department': '合成科室', 'diagnosis': '摘要文字'}
        raw = json.dumps(fields, ensure_ascii=False)
        binding = {'detail_id': 'summary', 'unit_id': 'summary-unit', 'detail_start': 5}
        summary_row = dict(version_id='v', source_code='SUMMARY', data_type='CASE_INFO',
                           full_text=raw, data_json=fields, locator=binding)
        cover_row = dict(version_id='v', source_code='CASE_COVER', data_type='BASIC_INFO', data_json={},
                         full_text='手术及操作名称\n护理操作',
                         locator={**binding, 'detail_id': 'cover', 'unit_id': 'cover-unit'})
        with patch.object(visit_summary, 'fetch_all', side_effect=[[summary_row, cover_row], [], []]):
            result = visit_summary.for_versions(None, ['v', 'other'])
        self.assertEqual(result['other'], {})
        self.assertNotIn('surgery', result['v'])
        diagnosis = result['v']['diagnosis']
        self.assertEqual(diagnosis['label'], '摘要诊断')
        self.assertEqual(diagnosis['detail_id'], 'summary')
        self.assertEqual(raw[diagnosis['start'] - 5:diagnosis['end'] - 5], diagnosis['value'])

    def test_visit_summary_preserves_literal_surgery_values_and_source_offsets(self):
        for value in ('不适用', '（未行手术）', '--', '合成手术'):
            with self.subTest(value=value):
                text = f'手术名称： {value}   其他字段：合成其他值'
                cover = dict(version_id='v', source_code='CASE_COVER', data_type='BASIC_INFO', data_json={},
                             full_text=text, locator=dict(detail_id='cover', unit_id='unit', detail_start=7))
                with patch.object(visit_summary, 'fetch_all', side_effect=[[cover], [], []]):
                    surgery = visit_summary.for_versions(None, ['v'])['v'].get('surgery')
                self.assertIsNotNone(surgery)
                self.assertEqual(surgery['label'], '手术名称')
                self.assertEqual(surgery['value'], value)
                self.assertEqual(surgery['detail_id'], 'cover')
                self.assertEqual(text[surgery['start'] - 7:surgery['end'] - 7], value)

    def cover_summary(self, text):
        row = dict(version_id='v', source_code='CASE_COVER', data_type='BASIC_INFO', data_json={},
                   full_text=text, locator=dict(detail_id='cover', unit_id='unit', detail_start=7))
        with patch.object(visit_summary, 'fetch_all', side_effect=[[row], [], []]) as query:
            summary = visit_summary.for_versions(None, ['v'])['v']
        return summary, query.call_args_list[0].args[1]

    def test_cover_summary_binds_only_diagnosis_name_before_condition_and_code(self):
        for adjacent in ('有', '临床未确定'):
            with self.subTest(adjacent=adjacent):
                text = f'主要诊断：合成诊断 B12.3  {adjacent}'
                summary, _ = self.cover_summary(text)
                diagnosis = summary['diagnosis']
                self.assertEqual(diagnosis['value'], '合成诊断')
                self.assertEqual(text[diagnosis['start'] - 7:diagnosis['end'] - 7], '合成诊断')

    def test_cover_summary_reads_the_explicit_surgery_table_with_original_offsets(self):
        for name, row, anchor in (
            ('合成术式', '2026-01-02 合成术式 2级 择期 手术', '合成术式'),
            ('合成一期续术', '2026-01-02 合成一期 2级 择期\n# 续术 手术', '合成一期'),
        ):
            with self.subTest(name=name):
                text = '手术及操作名称\n' + row
                summary, sql = self.cover_summary(text)
                surgery = summary.get('surgery')
                self.assertIsNotNone(surgery)
                self.assertEqual(surgery['value'], name)
                self.assertEqual(surgery['detail_id'], 'cover')
                self.assertEqual(text[surgery['start'] - 7:surgery['end'] - 7], anchor)
                self.assertIn("OR u.content_json::jsonb->>'data_source' = 'CASE_COVER'", sql)
                self.assertIn("'{locator,snapshot_sha256}'=v.file_sha256", sql)

    def test_cover_summary_collects_both_logical_rows_in_cover_order(self):
        text = (
            '手术及操作名称  等级  类型\n\n日期\n\n'
            '2026-01-03 合成术名 2级 择期\n\n# 甲 手术\n\n'
            '2026-01-02 合成乙术 二级 择期\n\n# 手术\n'
            '其他事项：\n2026-01-04 合成其他事项 2级 择期 手术'
        )
        summary, _ = self.cover_summary(text)
        surgery = summary['surgery']
        self.assertEqual(surgery['value'], '合成术名甲；合成乙术')
        self.assertEqual(surgery['unit_id'], 'unit')
        self.assertEqual(text[surgery['start'] - 7:surgery['end'] - 7], '合成术名')

    def test_cover_summary_optional_level_and_section_boundary(self):
        header = '手术及操作名称\n'
        for row in ('2026-01-02 合成术式 手术', '2026-01-02 合成术式 二级 择期 手术',
                    '2026-01-02 合成术式 择期\n# 手术'):
            with self.subTest(row=row):
                self.assertEqual(self.cover_summary(header + row)[0]['surgery']['value'], '合成术式')
        for body in ('', '护理操作', '2026-01-02 护理操作 2级 择期 操作',
                     '2026-02-31 合成术式 2级 择期 手术',
                     '其他事项：\n2026-01-04 合成其他事项 2级 择期 手术',
                     '2026-01-02 合成操作 二级 择期\n下一节：\n# 手术'):
            with self.subTest(body=body):
                self.assertNotIn('surgery', self.cover_summary(header + body)[0])

    def test_cover_summary_uses_first_surgery_fragment_unit_across_content_units(self):
        before = '手术及操作名称\n日期\n'
        first = '2026-01-02 合成甲术 2级 择期\n'
        last = '# 手术\n2026-01-03 合成乙术 手术\n'
        def unit(value, uid, start):
            return dict(full_text=value, locator=dict(detail_id='cover', unit_id=uid,
                        detail_start=start, detail_end=start + len(value)))
        row = dict(version_id='v', source_code='CASE_COVER', data_type='BASIC_INFO', data_json={},
                   **unit(before, 'header-unit', 0))
        row['cover_units'] = [unit(before, 'header-unit', 0), unit(first, 'first-unit', len(before)),
                              unit(last, 'last-unit', len(before + first))]
        with patch.object(visit_summary, 'fetch_all', side_effect=[[row], [], []]):
            surgery = visit_summary.for_versions(None, ['v'])['v']['surgery']
        self.assertEqual(surgery['value'], '合成甲术；合成乙术')
        self.assertEqual(surgery['unit_id'], 'first-unit')
        self.assertEqual((before + first + last)[surgery['start']:surgery['end']], '合成甲术')

    def test_pdf_summary_reads_the_same_admission_date_spellings_as_identity_candidates(self):
        for value in ('2026 年 1 月 2 日', '2026/01/02', '2026年1月2日'):
            with self.subTest(value=value):
                candidate, = identity.extract_rules({'page_no': 2, 'text': f'入院日期：{value}'})
                self.assertEqual(candidate['value'], value)
                confirmed = dict(version_id='v', raw_value=candidate['value'], source_ref_json=candidate)
                with patch.object(visit_summary, 'fetch_all', side_effect=[[], [], [confirmed]]):
                    summary = visit_summary.for_versions(None, ['v'])['v']
                self.assertEqual(summary.get('admission_date'), dict(value=value, label='入院日期', page=2))

    def test_public_snapshot_projection_removes_raw_fields_without_changing_original(self):
        payload = dict(source_kind='mda_medcase', raw={'original': True}, data_json={'field': '原件'},
                       data_content='药品频次：qd', units=[dict(full_text='药品频次：qd',
                       content={'data_type': 'MEDICATION', 'data_json': {'field': '原件'}, 'raw_metadata': {'a': 1}})])
        public = public_snapshot_reading(payload, is_admin=False)
        self.assertNotIn('raw', public)
        self.assertNotIn('data_json', public)
        self.assertEqual(public['data_content'], payload['data_content'])
        self.assertEqual(public['units'][0]['content'], {'data_type': 'MEDICATION'})
        self.assertIn('data_json', payload['units'][0]['content'])
        self.assertEqual(public_snapshot_reading(payload, is_admin=True), payload)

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
