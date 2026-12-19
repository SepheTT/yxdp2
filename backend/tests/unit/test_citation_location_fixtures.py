"""Frozen R1 original-page geometry and conservative warning policy."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch

from app.services import citation_location_service as locations
from app.services.citation_location_service import Citation, citation_location, locate_regions, match_visible, page_decision, location_bbox, _audited_pages
from app.services.citation_text_audit import audit_page
from app.services.text_supplement_contract import BBOX_SPACE, page_image_bbox


from backend.tests.fixtures.citation_scan_crop import R1_FIXTURE as FIXTURE


class CitationLocationFixturesTests(unittest.TestCase):
    def test_frozen_r1_geometry_and_identifiers(self):
        positives = [c for c in FIXTURE['cases'] if c['expected'] == 'attach']
        self.assertEqual(['S064', 'S071', 'S087', 'S088'], [c['sample_id'] for c in positives])
        for case in positives:
            with self.subTest(sample=case['sample_id']):
                self.assertRegex(case['source_sha256'], r'^[a-f0-9]{64}$')
                self.assertRegex(case['ir_hash'], r'^sha256:[a-f0-9]{64}$')
                self.assertTrue(case['parse_run_id'])
                unit = case.get('block') or case['table']
                self.assertEqual(case['page_no'], unit['page_no'])
                self.assertNotEqual(case['reference_text'], case['recognized_text'])
                self.assertEqual(unit['bbox'], location_bbox({**unit, 'bbox_space': 'mineru_normalized_1000'},
                    {'width': case['page']['width'], 'height': case['page']['height'], 'rotation': 0,
                     'cropbox': [0, 0, case['page']['width'], case['page']['height']],
                     'cropbox_size': [case['page']['width'], case['page']['height']]}))
                self.assertLess(case['audit']['visible_glyphs'], 24)
                self.assertTrue(case['audit']['image_bboxes'])
        formula = next(c for c in positives if c['sample_id'] == 'S087')
        self.assertLess(formula['block']['bbox'][3], formula['incorrect_manual_bbox'][1])

    def test_frozen_table_cell_has_no_box_and_fragments_are_page_specific(self):
        case = next(c for c in FIXTURE['cases'] if c['sample_id'] == 'S088')
        self.assertEqual(5, len(case['rows']))
        self.assertEqual(13, len(case['cells']))
        self.assertTrue(all(cell['bbox'] is None for cell in case['cells']))
        cell = next(c for c in case['cells'] if c['cell_id'] == case['header_cell_id'])
        self.assertTrue(cell['is_header'])
        self.assertEqual(2, cell['page_no'])
        self.assertIn(case['recognized_text'], cell['text'])
        self.assertEqual((None, None), page_image_bbox(cell, None))
        self.assertEqual([2], case['table']['page_numbers'])
        continuation = FIXTURE['continuation_table']
        table = continuation['table']
        self.assertEqual({13: [273, 133, 939, 884], 14: [275, 131, 939, 370]},
                         dict(zip(table['page_numbers'], table['fragment_bboxes'])))
        headers = [row for row in continuation['rows'] if row['is_header']]
        self.assertEqual([13], [row['page_no'] for row in headers])
        self.assertEqual({13}, {row['page_no'] for row in continuation['rows']})
        self.assertEqual(2, len(set(table['row_ids']) - {row['row_id'] for row in continuation['rows']}))
        self.assertEqual([14], continuation['missing_row_provenance_pages'])

    def test_frozen_electronic_negatives_have_clean_visible_matching_text(self):
        negatives = [case for case in FIXTURE['cases'] if case['expected'] == 'omit']
        self.assertEqual([('S027', 704), ('S041', 663)],
                         [(c['sample_id'], c['audit']['visible_glyphs']) for c in negatives])
        for case in negatives:
            with self.subTest(sample=case['sample_id']):
                audit = case['audit']
                for key in ('hidden_glyphs', 'bad_glyphs', 'possible_occluded_glyphs', 'unresolved_spans'):
                    self.assertEqual(0, audit[key])
                for key in ('reasons', 'unmappable_fonts', 'image_bboxes'):
                    self.assertEqual([], audit[key])
                self.assertEqual(''.join(case['block']['text'].split()), ''.join(case['visible_lines'][0]['text'].split()))
                box = case['block']['bbox']
                span = case['visible_lines'][0]['bbox']
                self.assertLess(max(box[0], span[0]), min(box[2], span[2]))
                self.assertLess(max(box[1], span[1]), min(box[3], span[3]))

    def test_existing_geometry_guard_rotation_and_invalid_coordinates(self):
        item = {'bbox': [100, 200, 300, 400], 'bbox_space': 'mineru_normalized_1000', 'source_page_size': [100, 200]}
        expected = {0: [100, 200, 300, 400], 90: [600, 100, 800, 300],
                    180: [700, 600, 900, 800], 270: [200, 700, 400, 900]}
        for rotation, box in expected.items():
            with self.subTest(rotation=rotation):
                w, h = (200, 100) if rotation in (90, 270) else (100, 200)
                # Nonzero origin (crop box) and explicit dimensions. Existing guard
                # accepts only a scale/render frame whose dimensions match.
                frame = {'width_px': w*2, 'height_px': h*2, 'pdf_rotation': rotation,
                         'render_spec': {'page_rect': [10, 20, 10+w, 20+h], 'scale': 2, 'unrotated_page_size': [100, 200]}}
                self.assertEqual((box, 'identity' if rotation == 0 else f'rotate_{rotation}'), page_image_bbox(item, frame))
                self.assertEqual((None, None), page_image_bbox(item, {**frame, 'width_px': 3}))
                if rotation:
                    self.assertEqual((None, None), page_image_bbox({k: v for k, v in item.items() if k != 'source_page_size'}, frame))
        for bad in (None, [], [10, 5, 1, 2], [-1, 10, 30, 40], [0, 2, 3, 1001], [0, 2, float('nan'), 4]):
            with self.subTest(bbox=bad):
                self.assertEqual((None, None), page_image_bbox({'bbox': bad, 'bbox_space': BBOX_SPACE}, None))

    def test_round2_page_audit_decisions(self):
        for case in FIXTURE['synthetic_audit_cases']:
            with self.subTest(case=case['name']):
                self.assertEqual(case['cache_as_trusted'], page_decision(case['input']))

    def test_real_pdf_script_visibility_and_column_break_require_warning(self):
        import fitz

        prefix = 'Example reference value 10'
        end = 70 + fitz.get_text_length(prefix, fontname='helv', fontsize=12)
        cases = (
            ('ordinary', end, 100, 12, (0, 0, 0), '2', 'omit'),
            ('superscript', end, 94, 8, (0, 0, 0), '2', 'attach'),
            ('subscript', end, 104, 8, (0, 0, 0), '2', 'attach'),
            ('white', end, 100, 12, (1, 1, 1), '2', 'attach'),
            ('column-break', end + 160, 100, 12, (0, 0, 0), '2', 'attach'),
            ('unicode-script', end, 100, 12, (0, 0, 0), '²', 'attach'),
        )
        for name, x, y, size, color, char, expected in cases:
            with self.subTest(case=name), fitz.open() as pdf:
                page = pdf.new_page()
                page.insert_text((70, 100), prefix, fontsize=12)
                page.insert_text((x, y), char, fontsize=size, color=color)
                audit = audit_page(pdf, 1)
                region = {'kind': 'block', 'bbox_space': 'mineru_normalized_1000',
                          'bbox': [110, 99, 650 if name == 'column-break' else 390, 126]}
                unique, exact = match_visible(audit, prefix + '2', region)
                self.assertEqual(expected == 'omit', page_decision({**audit, 'unique_position': unique,
                                 'exact_text': exact, 'table_provenance': True}))

    def test_omitted_scripts_at_either_end_of_literal_keep_warning(self):
        import fitz

        prefix = 'Example reference value 10'
        end = 70 + fitz.get_text_length(prefix, fontname='helv', fontsize=12)
        for name, x, y, expected in (
            ('omitted superscript', end, 90, True),
            ('omitted subscript', end, 108, True),
            ('partly overlapping superscript', end, 94, True),
            ('omitted leading superscript', 64, 90, True),
            ('omitted interior superscript', 110, 90, True),
            ('no script', end, None, False),
        ):
            with self.subTest(case=name), fitz.open() as pdf:
                page = pdf.new_page()
                page.insert_text((70, 100), prefix, fontsize=12)
                if y is not None:
                    page.insert_text((x, y), '2', fontsize=8)
                page.insert_text((70, 200), 'Independent text', fontsize=12)
                with fitz.open(stream=pdf.tobytes(), filetype='pdf') as reopened:
                    audit = audit_page(reopened, 1)
                region = {'kind': 'block', 'page_no': 1, 'bbox_space': 'mineru_normalized_1000',
                          'bbox': [110, 90, 390, 145]}
                citation = Citation('doc', 'parse', 'projection', Path('/unused.pdf'), 'fixture',
                                    'Title', prefix, (region,))
                with patch.object(locations, '_get_audits', return_value={1: audit}):
                    result = citation_location(citation)
                self.assertEqual(expected, result['suggest_review'])
                self.assertTrue(result['citation_location']['pages'][0]['boxes'])

    def test_frozen_scan_click_keeps_box_during_audit_and_after_failure(self):
        root = os.environ.get('CITATION_R1_DIR')
        if not root:
            self.skipTest('set CITATION_R1_DIR for original frozen scan concurrency checks')
        samples = {s['id']: s for s in json.loads((Path(root) / 'samples.json').read_text())}

        def frozen_citation(sample_id):
            case = next(c for c in FIXTURE['cases'] if c['sample_id'] == sample_id)
            sample = samples[sample_id]
            path = Path(sample['source_path'])
            self.assertEqual(case['source_sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
            block = case['block']
            return Citation(sample['doc_id'], case['parse_run_id'], sample['projection_id'], path,
                            case['source_sha256'], sample_id, block['text'], ({**block, 'kind': 'block'},))

        scan, other = frozen_citation('S064'), frozen_citation('S071')
        expected = [{'bbox': [416, 786, 788, 856], 'role': 'citation'}]
        actual_audit = locations._run_audit
        _audited_pages.clear()
        self.addCleanup(_audited_pages.clear)

        for audited, fails in ((scan, False), (other, False), (other, True)):
            with self.subTest(audited=audited.title, fails=fails):
                _audited_pages.pop((audited.sha, audited.regions[0]['page_no']), None)
                started, release = threading.Event(), threading.Event()

                def blocked_audit(citation, pages):
                    started.set()
                    if not release.wait(10):
                        raise AssertionError('audit gate was not released')
                    if fails:
                        raise subprocess.TimeoutExpired('audit', 4)
                    return actual_audit(citation, pages)

                with patch.object(locations, '_run_audit', side_effect=blocked_audit), ThreadPoolExecutor() as executor:
                    pending = executor.submit(citation_location, audited)
                    try:
                        self.assertTrue(started.wait(3))
                        meta = locations.original_meta(scan)
                        self.assertTrue(meta['suggest_review'])
                        self.assertEqual(expected, meta['citation_location']['pages'][0]['boxes'])
                        self.assertEqual(scan.sha, meta['citation_location']['source_file_sha256'])
                        click = citation_location(scan, geometry_only=True)
                        self.assertEqual(meta['citation_location'], click['citation_location'])
                        if audited is other:
                            hot = citation_location(scan)
                            self.assertEqual(expected, hot['citation_location']['pages'][0]['boxes'])
                        # No-slot automatic requests still fail conservatively.
                        self.assertTrue(citation_location(audited)['suggest_review'])
                    finally:
                        release.set()
                    self.assertTrue(pending.result(timeout=8)['suggest_review'])
                if fails:
                    result = locations.original_meta(other)
                    self.assertTrue(result['suggest_review'])
                    self.assertEqual([132, 40, 495, 85], result['citation_location']['pages'][0]['boxes'][0]['bbox'])

    def test_cross_table_continuation_covers_inherited_header_fragments(self):
        from backend.tests.unit.test_document_table_continuation_projection import fixture, table, v3
        from app.services.document_retrieval_projection_service import rebuild_v3_evidence_text

        for page in (3, 4):
            with self.subTest(page=page):
                ir = fixture()
                base_box, next_box = [20, 30, 400, 500], [510, 70, 900, 400]
                ir['tables'][0].update(bbox=base_box, bbox_space=BBOX_SPACE,
                                       page_order_index=29, region_ordinal=0)
                table(ir, 'next', 6, page, data=[('转速', '80')]).update(
                    bbox=next_box, bbox_space=BBOX_SPACE, page_order_index=30, region_ordinal=1)
                projection = v3(ir, 'projection-crop')
                chunk = next(c for c in projection['chunks'] if c['source_ref'].get('row_id') == 'next-r1')
                self.assertEqual('table_row/continuation-v2', chunk['source_ref']['serialized_evidence_kind'])
                self.assertIn('参数: 转速；规格: 80', rebuild_v3_evidence_text(ir, chunk))
                regions = locate_regions(ir, chunk)
                self.assertEqual({(3, tuple(base_box)), (page, tuple(next_box))},
                                 {(r['page_no'], tuple(r['bbox'])) for r in regions})
                self.assertEqual(2, len(regions))
                if page == 3:
                    geometry = {'width': 600, 'height': 800, 'rotation': 0, 'cropbox': [0, 0, 600, 800],
                                'cropbox_size': [600, 800]}
                    citation = Citation('doc', 'parse', 'projection', Path('/unused.pdf'), 'fixture',
                                        'Title', chunk['evidence_text'], regions)
                    with patch.object(locations, '_get_audits', return_value={3: {'geometry': geometry}}):
                        located = citation_location(citation)['citation_location']['pages'][0]
                    self.assertEqual({'citation', 'header'}, set(located['roles']))
                    self.assertEqual(2, len(located['boxes']))

    def test_unproven_geometry_keeps_page_and_warning(self):
        region = {'kind': 'block', 'page_no': 1, 'bbox_space': 'mineru_normalized_1000',
                  'bbox': [100, 200, 300, 400]}
        citation = Citation('doc', 'parse', 'projection', Path('/tmp/unused.pdf'), 'test-sha',
                            'Title', 'recognized', (region,))
        with patch('app.services.citation_location_service._get_audits', return_value={}):
            result = citation_location(citation)
        self.assertTrue(result['suggest_review'])
        self.assertEqual([{'page_no': 1, 'boxes': [], 'complete': False, 'geometry': None, 'roles': ['citation']}],
                         result['citation_location']['pages'])
        geometry = {'width': 300, 'height': 600, 'rotation': 90,
                    'cropbox': [0, 0, 600, 300], 'cropbox_size': [600, 300]}
        self.assertIsNone(location_bbox(region, geometry))
        self.assertEqual([600, 100, 800, 300], location_bbox({**region, 'source_page_size': [600, 300]}, geometry))
        self.assertIsNone(location_bbox(region, {**geometry, 'cropbox': [10, 10, 610, 310]}))

    def test_round2_continuation_table_has_no_invented_row(self):
        continuation = FIXTURE['continuation_table']
        table = continuation['table']
        root = os.environ.get('CITATION_R1_DIR')
        if root:
            frozen = json.loads((Path(root) / 'blind/S050/IR.json').read_text())
            self.assertEqual(continuation['ir_hash'], frozen['ir_hash'])
            ir = frozen['units']
        else:
            ir = {'tables': [table], 'table_rows': [{**row, 'table_id': table['table_id']}
                                                    for row in continuation['rows']]}
        row = next(row for row in continuation['rows'] if row['is_header'])
        chunk = {'page_no': 13, 'source_ref': {'unit_kind': 'table_row',
                 'table_id': table['table_id'], 'row_id': row['row_id']}}
        self.assertEqual([13], [item['page_no'] for item in locate_regions(ir, chunk)])
        missing = next(row_id for row_id in table['row_ids'] if row_id not in {r['row_id'] for r in continuation['rows']})
        with self.assertRaises(ValueError):
            locate_regions(ir, {'page_no': 14, 'source_ref': {**chunk['source_ref'], 'row_id': missing}})
        if root:
            from app.services.document_ir_repository_service import canonical_hash
            from app.services.document_retrieval_projection_service import rebuild_v3_evidence_text
            sample = next(s for s in json.loads((Path(root) / 'samples.json').read_text()) if s['id'] == 'S050')
            pdf = Path(sample['source_path'])
            storage = pdf.parent.parent
            full_ir_dir = storage / 'document-ir' / sample['doc_id'] / sample['parse_run_id']
            ir_file, = full_ir_dir.glob('generations/*/document_ir.json')
            full_ir = json.loads(ir_file.read_text())
            manifest = json.loads((ir_file.parent / 'source_manifest.json').read_text())
            self.assertEqual(sample['ir_hash'], full_ir['ir_hash'])
            self.assertEqual(manifest['artifact_hashes']['document_ir.json'], canonical_hash(full_ir))
            projection_dir = storage / 'document-retrieval-projections' / sample['doc_id'] / sample['parse_run_id'] / sample['projection_id']
            projection_file, = projection_dir.glob('generations/*/retrieval_projection.json')
            projection = json.loads(projection_file.read_text())
            self.assertEqual(sample['projection_hash'], projection['projection_hash'])
            self.assertEqual(sample['ir_hash'], projection['document_ir_hash'])
            self.assertEqual(sample['source_sha256'], hashlib.sha256(pdf.read_bytes()).hexdigest())
            missing_ids = set(table['row_ids']) - {r['row_id'] for r in continuation['rows']}
            missing_chunks = [c for c in projection['chunks'] if c['source_ref'].get('row_id') in missing_ids]
            self.assertEqual(missing_ids, {c['source_ref']['row_id'] for c in missing_chunks})
            for missing_chunk in missing_chunks:
                self.assertEqual(14, missing_chunk['page_no'])
                self.assertEqual(missing_chunk['evidence_text'], rebuild_v3_evidence_text(full_ir, missing_chunk))
                regions = locate_regions(full_ir, missing_chunk)
                self.assertEqual({(13, tuple(table['fragment_bboxes'][0])), (14, tuple(table['fragment_bboxes'][1]))},
                                 {(r['page_no'], tuple(r['bbox'])) for r in regions})
                citation = Citation(sample['doc_id'], sample['parse_run_id'], sample['projection_id'], pdf,
                                    sample['source_sha256'], 'S050', missing_chunk['evidence_text'], regions)
                result = citation_location(citation)
                self.assertTrue(result['suggest_review'])
                pages = result['citation_location']['pages']
                self.assertEqual([14, 13], [p['page_no'] for p in pages])
                self.assertEqual(['header'], [b['role'] for b in pages[1]['boxes']])
                print('S050 continued row', missing_chunk['source_ref']['row_id'], '=>',
                      [(p['page_no'], p['boxes']) for p in pages])

    def test_real_frozen_pdf_original_locations(self):
        root = os.environ.get('CITATION_R1_DIR')
        if not root:
            self.skipTest('set CITATION_R1_DIR to frozen R1 sample directory for original PDF checks')
        samples = {sample['id']: sample for sample in json.loads((Path(root) / 'samples.json').read_text())}
        for case in FIXTURE['cases']:
            with self.subTest(sample=case['sample_id']):
                sample = samples[case['sample_id']]
                path = Path(sample['source_path'])
                self.assertEqual(case['source_sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
                self.assertEqual(case['ir_hash'], sample['ir_hash'])
                storage = path.parent.parent
                ir_file, = (storage / ('ir' if (storage / 'ir').exists() else 'document-ir') / sample['doc_id'] / sample['parse_run_id']).glob('generations/*/document_ir.json')
                ir = json.loads(ir_file.read_text())
                self.assertEqual(case['ir_hash'], ir['ir_hash'])
                projection_file, = (storage / ('projections' if (storage / 'projections').exists() else 'document-retrieval-projections') / sample['doc_id'] / sample['parse_run_id'] / sample['projection_id']).glob('generations/*/retrieval_projection.json')
                projection = json.loads(projection_file.read_text())
                self.assertEqual(sample['projection_hash'], projection['projection_hash'])
                self.assertEqual(ir['ir_hash'], projection['document_ir_hash'])
                from app.services.document_retrieval_projection_service import rebuild_v3_evidence_text
                unit = case.get('block') or case['table']
                identity_key = 'block_id' if case.get('block') else 'table_id'
                chunks = [c for c in projection['chunks'] if c['source_ref'].get(identity_key) == unit[identity_key]
                          and c['page_no'] == case['page_no'] and case.get('recognized_text', unit.get('text', '')) in c['evidence_text']]
                if not chunks and case.get('block'):
                    chunks = [c for c in projection['chunks'] if c['source_ref'].get(identity_key) == unit[identity_key]
                              and c['evidence_text'] == unit['text']]
                self.assertTrue(chunks)
                chunk = chunks[0]
                self.assertEqual(chunk['evidence_text'], rebuild_v3_evidence_text(ir, chunk))
                regions = locate_regions(ir, chunk)
                citation = Citation(sample['doc_id'], case['parse_run_id'], sample['projection_id'], path,
                                    case['source_sha256'], case['sample_id'], chunk['evidence_text'], regions)
                result = citation_location(citation)
                self.assertEqual(case['expected'] == 'attach', result['suggest_review'])
                pages = result['citation_location']['pages']
                self.assertEqual(case['page_no'], pages[0]['page_no'])
                expected = {'S064': [416, 786, 788, 856], 'S071': [132, 40, 495, 85],
                            'S087': [337, 214, 443, 247]}.get(case['sample_id'], unit['bbox'])
                self.assertIn(expected, [b['bbox'] for b in pages[0]['boxes']])
                self.assertEqual(result['citation_location'], citation_location(citation, geometry_only=True)['citation_location'])
                print('R1', case['sample_id'], 'page', pages[0]['page_no'], 'review', result['suggest_review'],
                      'boxes', pages[0]['boxes'], 'sha', result['citation_location']['source_file_sha256'])
