"""Offline physical-scope tests; no model, patient fixture or database required."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import fitz
from app.services.material_blocks import full_read as reading


class RecordFullReadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        path = self.root / 'source.pdf'
        with fitz.open() as pdf:
            for _ in range(3):
                pdf.new_page()
            pdf.save(path)
        self.context = dict(general_run_id='run', encounter_id='record', version_id='version',
            document_id='document', file_id='file', parse_run_id='parse', version_revision=1,
            file_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), directory=dict(items=[
                dict(document_id='section', unit_ids=['first'])]))
        self.version = {k:self.context[k] for k in ('version_id','document_id','file_id','file_sha256','parse_run_id')}
        self.version.update(revision=1, status='active', source_kind='pdf', stored_path=str(path),
            storage_backend='local', storage_key=None)
        self.run = dict(parse_run_id='parse', source_document_id='document', source_file_id='file',
            source_file_sha256=self.context['file_sha256'], parse_strategy='complete_transcription',
            parse_status='success', artifact_paths_json='{}')
        self.texts = dict(first='药物甲 1mg；', tail='拟收项目乙；', last='复查检验丙。')
        self.units = [dict(unit_id=uid, page_no=i+1, order_index=i, chars=len(text),
            content_version=hashlib.md5(text.encode()).hexdigest(), locator=None, navigation_only=False)
            for i,(uid,text) in enumerate(self.texts.items())]
        self.pages = [dict(page_no=n, status='success', artifact_sha256='artifact', raw_response_sha256=None)
            for n in range(1,4)]
        self.one = self.enterContext(patch.object(reading, 'fetch_one', side_effect=self.fetch_one))
        self.all = self.enterContext(patch.object(reading, 'fetch_all', side_effect=self.fetch_all))

    def fetch_one(self, conn, query, params):
        return deepcopy(self.version if 'encounter_versions' in query else self.run)

    def fetch_all(self, conn, query, params):
        return deepcopy(self.units if 'document_content_units' in query else self.pages)

    def manifest(self):
        if self.context.get('source_kind') != 'mda_medcase':
            self.context['page_manifest'] = hashlib.sha256(json.dumps(self.pages, sort_keys=True).encode()).hexdigest()
        return reading.build_manifest(None, self.context)

    def original(self, uid='first', start=0, end=None, **source):
        text = self.texts[uid]
        end = len(text) if end is None else end
        page = next(u['page_no'] for u in self.units if u['unit_id'] == uid)
        return dict(text=text[start:end], source=dict(version_id='version', parse_run_id='parse',
            unit_id=uid, page_no=page, start=start, end=end, **source))

    def test_manifest_includes_unclassified_tail_and_queries_only_metadata(self):
        manifest = self.manifest()
        self.assertTrue(manifest['manifest_complete'])
        self.assertEqual(manifest['units'][-1]['classification'], 'unclassified')
        self.assertEqual(manifest['total_chars'], sum(map(len, self.texts.values())))
        for call in self.one.call_args_list + self.all.call_args_list:
            query = call.args[1].lower()
            self.assertNotIn('select *', query)
            self.assertNotRegex(query, r'(?:select|,)\s*full_text\s*(?:,|from)')
        self.assertNotIn(self.texts['first'], json.dumps(manifest, ensure_ascii=False))

    def pdf_tables(self):
        from app.services import patient_record_access as access
        rows = [['对象','值'],['用药甲','5mg']]
        html = '<table><tr><td>项目</td><td>结果</td></tr><tr><td>检验乙</td><td>5</td></tr></table>'
        raw = [dict(unit_id=uid,page_no=i+1,order_index=i,unit_type='text',full_text=text)
            for i,(uid,text) in enumerate(self.texts.items())]
        raw.extend([
            dict(unit_id='json-table',page_no=1,order_index=4,unit_type='table',
                full_text=json.dumps(dict(rows=rows)),table_ref=dict(raw_structure=dict(rows=rows))),
            dict(unit_id='html-table',page_no=1,order_index=5,unit_type='table',
                full_text=html,table_ref=dict(raw_structure=dict(html=html))),
            dict(unit_id='plain-table',page_no=1,order_index=6,unit_type='table',
                full_text='收费丙 20元',table_ref=dict(raw_structure=dict(rows=[['其他代表']]))),
            dict(unit_id='empty-table',page_no=1,order_index=7,unit_type='table',
                full_text='',table_ref=dict(raw_structure=dict(rows=[])))])
        for unit in raw[3:]:
            text=unit['full_text']
            self.units.append(dict(unit_id=unit['unit_id'],page_no=unit['page_no'],
                order_index=unit['order_index'],unit_type=unit['unit_type'],chars=len(text),
                content_version=hashlib.md5(text.encode()).hexdigest(),locator=None,navigation_only=False))
        def page(conn,version,run,number,**kwargs):
            self.assertEqual(kwargs,dict(view='all'))
            return dict(page=dict(status='success'),units=deepcopy([u for u in raw if u['page_no']==number]))
        owner=self.enterContext(patch.object(access,'page_content',side_effect=page))
        return raw,owner

    def test_pdf_table_manifest_matches_default_reader_text_and_keeps_every_unit(self):
        raw,owner=self.pdf_tables()
        expected=dict(self.texts, **{'json-table':'对象 值\n用药甲 5mg',
            'html-table':'项目 结果\n检验乙 5','plain-table':'收费丙 20元','empty-table':''})
        manifest=self.manifest()
        self.assertEqual(manifest['total_chars'],sum(map(len,expected.values())))
        self.assertEqual({u['unit_id'] for u in manifest['units']},set(expected))
        self.assertEqual(manifest['empty_unit_ids'],['empty-table'])
        for unit in manifest['units']:
            text=expected[unit['unit_id']]
            self.assertEqual((unit['chars'],unit['content_version']),
                (len(text),hashlib.md5(text.encode()).hexdigest()))
        originals=[dict(text=text,source=dict(version_id='version',parse_run_id='parse',unit_id=uid,
            page_no=next(u['page_no'] for u in raw if u['unit_id']==uid),start=0,end=len(text)))
            for uid,text in expected.items() if text]
        reading.verify_originals(manifest,originals)
        self.assertEqual([call.args[3] for call in owner.call_args_list],[1])
        self.assertNotIn('用药甲',json.dumps(manifest,ensure_ascii=False))
        self.assertFalse(reading.Coverage(manifest).summary()['source_read_complete'])

    def test_pdf_table_page_read_failure_or_missing_unit_cannot_shrink_denominator(self):
        from fastapi import HTTPException
        raw,owner=self.pdf_tables()
        owner.side_effect=HTTPException(409,'PAGE_ARTIFACT_MISSING_OR_CORRUPT')
        with self.assertRaisesRegex(HTTPException,'PAGE_ARTIFACT_MISSING_OR_CORRUPT'):
            self.manifest()
        owner.side_effect=lambda *a,**kw:dict(page=dict(status='success'),units=raw[:3])
        with self.assertRaisesRegex(ValueError,reading.MISMATCH):
            self.manifest()

    def test_pdf_empty_full_text_table_uses_rows_including_unicode_tail_after_500(self):
        raw,_=self.pdf_tables()
        table=next(u for u in raw if u['unit_id']=='json-table')
        rows=[['项目', '值']]+[[f'对象{i}',f'{i}💊检验收费'] for i in range(620)]
        text='\n'.join(' '.join(row) for row in rows)
        table.update(full_text='',table_ref=dict(raw_structure=dict(rows=rows)))
        stored=next(u for u in self.units if u['unit_id']==table['unit_id'])
        stored.update(chars=0,content_version=hashlib.md5(b'').hexdigest())
        manifest=self.manifest()
        entry=next(u for u in manifest['units'] if u['unit_id']==table['unit_id'])
        self.assertEqual((entry['representation'],entry['chars'],entry['content_version']),
            ('table_text',len(text),hashlib.md5(text.encode()).hexdigest()))
        self.assertNotIn('json-table',manifest['empty_unit_ids'])
        original=dict(text=text,source=dict(version_id='version',parse_run_id='parse',
            unit_id='json-table',page_no=1,start=0,end=len(text)))
        reading.verify_originals(manifest,[original],allow_incomplete=True)
        changed=deepcopy(original);changed['text']=text[:-1]+'错'
        with self.assertRaisesRegex(ValueError,reading.MISMATCH):
            reading.verify_originals(manifest,[changed],allow_incomplete=True)
        with self.assertRaisesRegex(ValueError,'interval_missing'):
            reading.verify_originals(dict(manifest,units=[entry]),[dict(text=text[:-1],
                source=dict(original['source'],end=len(text)-1))])

    def test_nonempty_stored_table_without_physical_text_remains_an_explicit_gap(self):
        raw,_=self.pdf_tables()
        table=next(u for u in raw if u['unit_id']=='json-table')
        structure=dict(row_count=1)
        table.update(full_text=json.dumps(structure),table_ref=dict(raw_structure=structure))
        stored=next(u for u in self.units if u['unit_id']==table['unit_id'])
        stored.update(chars=len(table['full_text']),content_version=hashlib.md5(table['full_text'].encode()).hexdigest())
        manifest=self.manifest()
        self.assertIn(dict(code='table_original_unavailable',page_no=1,unit_id='json-table'),manifest['gaps'])
        self.assertIn('json-table',{u['unit_id'] for u in manifest['units']})
        self.assertFalse(reading.Coverage(manifest).summary()['source_read_complete'])

    def test_declared_pdf_tail_page_missing_cannot_be_complete(self):
        self.pages.pop()
        manifest = self.manifest()
        self.assertFalse(manifest['manifest_complete'])
        self.assertIn(dict(code='parse_page_list_mismatch', missing_pages=[3], unexpected_pages=[]), manifest['gaps'])

    def test_empty_units_and_blank_or_failed_pages_remain_visible(self):
        self.units[-1].update(chars=0, content_version=hashlib.md5(b'').hexdigest())
        self.pages[1]['status'] = 'failed'
        manifest = self.manifest()
        self.assertEqual(manifest['empty_unit_ids'], ['last'])
        self.assertIn(dict(code='parse_page_empty', page_no=3), manifest['gaps'])
        self.assertIn(dict(code='parse_page_unavailable', page_no=2, status='failed'), manifest['gaps'])
        self.assertFalse(reading.Coverage(manifest).summary()['source_read_complete'])

    def test_directory_unit_not_in_parse_is_a_gap(self):
        self.context['directory']['items'][0]['unit_ids'].append('lost')
        self.assertIn(dict(code='directory_units_missing', unit_ids=['lost']), self.manifest()['gaps'])

    def test_original_file_and_frozen_version_drift_are_rejected(self):
        self.version['revision'] = 2
        with self.assertRaisesRegex(ValueError, reading.MISMATCH):
            self.manifest()
        self.version['revision'] = 1
        Path(self.version['stored_path']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, reading.MISMATCH):
            self.manifest()

    def test_page_manifest_drift_is_not_replaced_by_live_status(self):
        self.manifest()
        self.pages[0]['artifact_sha256'] = 'changed'
        with self.assertRaisesRegex(ValueError, reading.MISMATCH):
            reading.build_manifest(None, self.context)

    def test_virtual_pdf_fragment_maps_to_physical_unit_ranges(self):
        manifest = self.manifest()
        a,b = self.texts['first'], self.texts['tail']
        self.units[1]['page_no'] = 1
        manifest['units'][1]['page_no'] = 1
        fragment = dict(text=(a+b)[2:-2], source=dict(version_id='version', parse_run_id='parse',
            unit_id='virtual-not-a-db-unit', page_no=1, start=2, end=len(a+b)-2, physical_spans=[
                dict(unit_id='first', start=0, end=len(a), chunk_start=0, chunk_end=len(a)),
                dict(unit_id='tail', start=0, end=len(b), chunk_start=len(a), chunk_end=len(a+b))]))
        self.assertEqual(list(reading.physical_parts(fragment)), [('first',2,len(a),a[2:]), ('tail',0,len(b)-2,b[:-2])])
        coverage = reading.Coverage(manifest)
        coverage.observe([fragment])
        self.assertEqual(coverage.summary()['acquired_chars'], len(fragment['text']))
        self.assertEqual(coverage.summary()['delivered_chars'], 0)
        fragment['source']['physical_spans'][1]['chunk_start'] += 1
        with self.assertRaisesRegex(ValueError, reading.MISMATCH):
            coverage.observe([fragment])

    def test_three_ledgers_are_separate_atomic_and_deduplicated(self):
        coverage = reading.Coverage(self.manifest())
        originals = [self.original(uid) for uid in self.texts]
        with self.assertRaisesRegex(ValueError, 'out_of_order'):
            coverage.observe(originals, stage='delivered')
        coverage.observe(originals)
        self.assertEqual(coverage.summary()['delivered_chars'], 0)  # Tool return is not a send.
        with self.assertRaisesRegex(ValueError, 'out_of_order'):
            coverage.observe(originals, stage='processed')
        coverage.observe(originals, stage='delivered')
        coverage.observe(originals[:1], stage='processed')
        self.assertFalse(coverage.summary()['source_read_complete'])
        self.assertEqual(len(coverage.summary()['pending_assessment']), 2)
        coverage.observe(originals, stage='processed')
        coverage.observe(originals, stage='processed')
        summary = coverage.summary()
        self.assertTrue(summary['source_read_complete'])
        self.assertEqual(summary['processed_chars'], summary['total_chars'])
        self.assertEqual(summary['delivered_percent'], 100)

    def test_coverage_observation_verifies_only_touched_units_atomically(self):
        class Untouched(dict):
            reads = 0

            def __getitem__(self, key):
                type(self).reads += 1
                return super().__getitem__(key)

        manifest = self.manifest()
        manifest['units'][-1] = Untouched(manifest['units'][-1])
        coverage = reading.Coverage(manifest)
        first, tail = self.original(), self.original('tail')
        coverage.observe([first])
        Untouched.reads = 0
        forged = deepcopy(first)
        forged['text'] = '错' + forged['text'][1:]
        with self.assertRaisesRegex(ValueError, reading.MISMATCH):
            coverage.observe([tail, forged])
        coverage.observe([first], stage='delivered')
        coverage.observe([first], stage='processed')
        self.assertEqual(Untouched.reads, 0)
        self.assertEqual(coverage.summary()['acquired_chars'], len(first['text']))

    def test_ranges_hashes_and_cross_source_identity_are_verified(self):
        manifest, original = self.manifest(), self.original()
        reading.verify_originals(manifest, [original], allow_incomplete=True)
        for key,value in [('version_id','other'), ('parse_run_id','other'), ('source_kind','mda_medcase')]:
            changed = deepcopy(original); changed['source'][key] = value
            with self.assertRaisesRegex(ValueError, reading.MISMATCH):
                reading.verify_originals(manifest, [changed], allow_incomplete=True)
        changed = deepcopy(original); changed['text'] = '错' + changed['text'][1:]
        with self.assertRaisesRegex(ValueError, reading.MISMATCH):
            reading.verify_originals(manifest, [changed], allow_incomplete=True)
        with self.assertRaisesRegex(ValueError, 'interval_missing'):
            reading.verify_originals(manifest, [original])
        coverage = reading.Coverage(manifest)
        prefix = self.original(end=2)
        coverage.observe([prefix])
        changed = deepcopy(prefix); changed['text'] = '错' + changed['text'][1:]
        with self.assertRaisesRegex(ValueError, reading.MISMATCH):
            coverage.observe([changed], stage='delivered')
        self.assertEqual(coverage.summary()['delivered_chars'], 0)

    def test_interval_union_difference_and_unknown_denominator(self):
        self.assertEqual(reading.union([[2,5],[0,3],[5,7],[4,4]]), [[0,7]])
        self.assertEqual(reading.subtract(10,[[-3,2],[3,5],[4,8],[12,14]]), [[2,3],[8,10]])
        manifest = self.manifest(); manifest['manifest_complete'] = False
        self.assertIsNone(reading.Coverage(manifest).summary()['delivered_percent'])

    def snapshot_fixture(self, detail_text='已执行项目'):
        from app.services import patient_record_snapshots as snapshots
        from app.schemas.patient_record_snapshots import SourceLocator
        self.context.update(source_kind='mda_medcase', expected_detail_count=3)
        self.version.update(source_kind='mda_medcase', raw_sha256='raw', normalized_sha256='normalized',
            directory_types_version='mda-source-types/v3', read_started='start', read_completed='end')
        self.run['parse_strategy'] = 'snapshot_transcription/v1'
        data = [dict(id='detail', data_content=detail_text, data_source='LONGTERM_ORDER', data_type='MEDICATION',
            source_order=0, visit_date=None, decode_status='decoded_object', data_json={}),
            dict(id='summary', data_content='导航摘要', data_source='SUMMARY', data_type='SUMMARY',
                source_order=1, visit_date=None, decode_status='decoded_object', data_json={}),
            dict(id='empty', data_content='', data_source='SUMMARY', data_type='SUMMARY',
                source_order=2, visit_date=None, decode_status='decoded_object', data_json={})]
        payload = SimpleNamespace(data=data, source=SimpleNamespace(completeness='unknown'), raw=dict(data=data),
            model_dump=lambda: dict(synthetic=True))
        units = snapshots.build_units(payload, self.version)
        manifest = snapshots.build_manifest(payload, self.version, units)
        paths = {}
        for name,value in [('normalized',payload.model_dump()),('manifest',manifest)]:
            path = self.root / (name+'.json'); path.write_text(json.dumps(value))
            paths[name] = dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        sha = paths['manifest']['sha256']
        self.context.update(source_manifest=sha, manifest_ref=sha, page_manifest=sha)
        self.run['artifact_paths_json'] = json.dumps(paths)
        self.units = [dict(unit_id=u['unit_id'], page_no=None, order_index=u['order_index'], chars=len(u['full_text']),
            content_version=hashlib.md5(u['full_text'].encode()).hexdigest(), navigation_only=u['content']['data_source']=='SUMMARY',
            data_type=u['content']['data_type'], data_source=u['content']['data_source'],
            locator=SourceLocator.model_validate(dict(u['source']['locator'],manifest_sha256=sha)).model_dump()) for u in units]
        self.texts = {u['unit_id']:u['full_text'] for u in units}
        self.context['directory']['items'][0]['unit_ids'] = [u['unit_id'] for u in self.units]
        self.enterContext(patch.object(snapshots,'read_original',return_value=payload))
        return paths

    def test_import_source_types_are_checked_against_original_before_row_representation(self):
        self.snapshot_fixture()
        row = self.manifest()['units'][0]
        self.assertEqual((row['data_type'],row['data_source'],row['representation']),
            ('MEDICATION','LONGTERM_ORDER','structured_row'))
        self.assertTrue(row['row_complete'])
        for key,value in [('data_type','LAB_ITEM'),('data_source','LABORATORY_REPORT'),('navigation_only',True)]:
            previous = self.units[0][key]; self.units[0][key] = value
            with self.assertRaisesRegex(ValueError, reading.MISMATCH):
                self.manifest()
            self.units[0][key] = previous

    def test_unverified_directory_or_partial_detail_cannot_claim_a_complete_structured_row(self):
        from app.services.patient_record_snapshots import writing_unit_source_selectors

        self.snapshot_fixture(detail_text='完整原行。'*5000)
        manifest = self.manifest()
        rows = [u for u in manifest['units'] if u['data_type']=='MEDICATION']
        self.assertGreater(len(rows), 1)
        self.assertTrue(all(u['representation']=='structured_row' and not u['row_complete'] for u in rows))
        self.assertEqual(dict(writing_unit_source_selectors(manifest)), {
            u['unit_id']: ('LONGTERM_ORDER', 'LONGTERM_ORDER_BASE') for u in rows})
        self.version['directory_types_version'] = None
        manifest = self.manifest()
        self.assertTrue(all(u['representation'] is None and not u['row_complete'] for u in manifest['units']))
        self.assertEqual(list(writing_unit_source_selectors(manifest)), [])

    def test_import_manifest_rebuilt_from_original_details_including_empty(self):
        self.snapshot_fixture()
        manifest = self.manifest()
        self.assertTrue(manifest['manifest_complete'])
        self.assertEqual(manifest['source_proof']['empty_detail_count'], 1)
        self.units.pop()
        with self.assertRaisesRegex(ValueError, reading.MISMATCH):
            self.manifest()

    def test_import_navigation_is_read_but_locator_drift_is_rejected(self):
        self.snapshot_fixture()
        manifest = self.manifest()
        self.assertTrue(manifest['units'][-1]['navigation_only'])
        originals = [self.original(u['unit_id'], locator=dict(u['locator'],record_document_id='section')) for u in self.units]
        reading.verify_originals(manifest, originals)
        coverage = reading.Coverage(manifest)
        for stage in ('acquired','delivered','processed'):
            coverage.observe(originals, stage=stage)
        self.assertTrue(coverage.summary()['source_read_complete'])
        originals[-1]['source']['locator']['manifest_sha256'] = '0'*64
        with self.assertRaisesRegex(ValueError, reading.MISMATCH):
            coverage.observe(originals)

    def test_import_manifest_complete_flag_cannot_hide_missing_detail(self):
        paths = self.snapshot_fixture()
        path = Path(paths['manifest']['path']); value = json.loads(path.read_text())
        value.update(complete=True, details=value['details'][:1], detail_count=1)
        path.write_text(json.dumps(value)); paths['manifest']['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.context.update(source_manifest=paths['manifest']['sha256'], manifest_ref=paths['manifest']['sha256'], page_manifest=paths['manifest']['sha256'])
        self.run['artifact_paths_json'] = json.dumps(paths)
        with self.assertRaisesRegex(ValueError, reading.MISMATCH):
            self.manifest()


if __name__ == '__main__':
    unittest.main()
