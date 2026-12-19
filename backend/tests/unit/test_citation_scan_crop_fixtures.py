"""Frozen R1 evidence and the production citation image policy."""
import hashlib
import io
import json
import math
import os
from pathlib import Path
import unittest
from unittest.mock import patch
import subprocess

from app.services.citation_visual_service import Citation, citation_images, crop_parts, locate_regions, page_decision, _run
from app.services.text_supplement_contract import BBOX_SPACE, page_image_bbox


from backend.tests.fixtures.citation_scan_crop import R1_FIXTURE as FIXTURE


class CitationScanCropFixturesTests(unittest.TestCase):
    def test_frozen_r1_geometry_and_identifiers(self):
        positives = [c for c in FIXTURE['cases'] if c['expected'] == 'attach']
        self.assertEqual(['S064', 'S071', 'S087', 'S088'], [c['sample_id'] for c in positives])
        for case in positives:
            with self.subTest(sample=case['sample_id']):
                self.assertRegex(case['source_sha256'], r'^[a-f0-9]{64}$')
                self.assertRegex(case['ir_hash'], r'^sha256:[a-f0-9]{64}$')
                self.assertRegex(case['page']['image_sha256'], r'^sha256:[a-f0-9]{64}$')
                self.assertTrue(case['parse_run_id'])
                unit = case.get('block') or case['table']
                self.assertEqual(case['page_no'], unit['page_no'])
                self.assertNotEqual(case['reference_text'], case['recognized_text'])
                width, height = case['page']['width'], case['page']['height']
                # R1 renders are normalized to the display page at rotation zero.
                frame = {'width_px': width, 'height_px': height, 'pdf_rotation': 0,
                         'render_spec': {'page_rect': [0, 0, width, height], 'scale': 1}}
                if case['expected_region'] == 'table_fragment':
                    self.assertEqual([unit['bbox']], unit['fragment_bboxes'])
                    item = {'bbox': unit['fragment_bboxes'][0], 'bbox_space': BBOX_SPACE}
                else:
                    self.assertIn(case['recognized_text'], unit['text'])
                    item = unit
                box, transform = page_image_bbox(item, frame)
                self.assertEqual(unit['bbox'], box)
                self.assertEqual('identity', transform)
                padded = [max(0, box[0]-16), max(0, box[1]-20), min(1000, box[2]+16), min(1000, box[3]+20)]
                self.assertEqual(case['margin_bbox'], padded)
                pixels = [math.ceil(padded[2]*width/1000)-math.floor(padded[0]*width/1000),
                          math.ceil(padded[3]*height/1000)-math.floor(padded[1]*height/1000)]
                self.assertEqual(case['crop_pixels'], pixels)
                self.assertLess(case['audit']['visible_glyphs'], 24)
                self.assertTrue(case['audit']['image_bboxes'])
        formula = next(c for c in positives if c['sample_id'] == 'S087')
        self.assertLess(formula['margin_bbox'][3], formula['incorrect_manual_bbox'][1])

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
                self.assertEqual((case['expected'], case['cache_as_trusted']), page_decision(case['input']))

    def test_round2_rotation_cache_and_timeout(self):
        from PIL import Image
        from app.services.citation_visual_service import _cache

        png_file = io.BytesIO()
        Image.new('RGB', (300, 600), 'white').save(png_file, format='PNG')
        png = png_file.getvalue()
        metadata = {'width': 300, 'height': 600, 'rotation': 90, 'page_rect': [0, 0, 300, 600],
                    'zoom': 1, 'unrotated_page_size': [600, 300], 'cropbox': [0, 0, 600, 300]}
        region = {'kind': 'crop', 'page_no': 1, 'bbox_space': 'mineru_normalized_1000',
                  'bbox': [100, 200, 300, 400], 'source_page_size': [600, 300]}
        unproven = {k: v for k, v in region.items() if k != 'source_page_size'}
        citation = Citation('doc', 'parse', 'projection', Path('/tmp/unused.pdf'), 'test-sha',
                            'Title', 'recognized', (region, unproven), True)
        _cache.clear()
        self.addCleanup(_cache.clear)
        with patch('app.services.citation_visual_service._run', side_effect=[
                subprocess.TimeoutExpired('audit', 3), (metadata, png),
                {'status': 'error'}]) as run:
            result, images = citation_images(citation)
            self.assertEqual('required', result['state'])
            self.assertEqual(['crop', 'full_page'], [p['kind'] for p in result['pages']])
            self.assertEqual(3, run.call_count)
            self.assertEqual(2, len(images))
        # A timed-out render must release the isolated slot for the next call.
        _cache.clear()
        with patch('app.services.citation_visual_service._run', side_effect=[
                {'status': 'error'}, subprocess.TimeoutExpired('render', 8),
                (metadata, png)]) as run:
            result, _ = citation_images(Citation(**{**citation.__dict__, 'regions': (region,)}))
            self.assertEqual('unavailable', result['state'])
            result, _ = citation_images(Citation(**{**citation.__dict__, 'regions': (region,)}))
            self.assertEqual('required', result['state'])
            self.assertEqual(3, run.call_count)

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
                self.assertEqual([(13, table['fragment_bboxes'][0]), (14, table['fragment_bboxes'][1])],
                                 [(r['page_no'], r['bbox']) for r in regions])
                citation = Citation(sample['doc_id'], sample['parse_run_id'], sample['projection_id'], pdf,
                                    sample['source_sha256'], 'S050', missing_chunk['evidence_text'], regions, True)
                result, images = citation_images(citation)
                self.assertEqual('required', result['state'])
                self.assertEqual({13, 14}, {p['page_no'] for p in result['pages']})
                self.assertTrue(all(p['kind'] == 'table' for p in result['pages']))
                self.assertTrue(all(p['sha256'] == hashlib.sha256(images[p['image_id']]).hexdigest() for p in result['pages']))
                print('S050 continued row', missing_chunk['source_ref']['row_id'], '=>',
                      [(p['page_no'], p['width'], p['height']) for p in result['pages']])

    def test_round2_real_pdf_crop_and_fragment(self):
        root = os.environ.get('CITATION_R1_DIR')
        if not root:
            self.skipTest('set CITATION_R1_DIR to frozen R1 sample directory for original PDF checks')
        from PIL import Image, ImageChops
        evidence_dir = os.environ.get('CITATION_R2_EVIDENCE_DIR')
        samples = {sample['id']: sample for sample in json.loads((Path(root) / 'samples.json').read_text())}
        for case in FIXTURE['cases']:
            with self.subTest(sample=case['sample_id']):
                sample = samples[case['sample_id']]
                path = Path(sample['source_path'])
                self.assertEqual(case['source_sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
                self.assertEqual(case['ir_hash'], sample['ir_hash'])
                page = case['page_no']
                if case.get('block'):
                    block = case['block']
                    region = locate_regions({'blocks': [block]}, {'page_no': page, 'source_ref': {
                        'unit_kind': 'block', 'block_id': block['block_id']}})[0]
                    body = block['text']
                else:
                    table = case['table']
                    row = next(row for row in case['rows'] if row['is_header'])
                    region = locate_regions({'tables': [{**table, 'bbox_space': 'mineru_normalized_1000'}],
                        'table_rows': case['rows']}, {'page_no': page, 'source_ref': {
                        'unit_kind': 'table_row', 'table_id': table['table_id'], 'row_id': row['row_id']}})[0]
                    body = case['recognized_text']
                citation = Citation(sample['doc_id'], case['parse_run_id'], sample['projection_id'], path,
                                    case['source_sha256'], case['sample_id'], body, (region,), True)
                metadata, images = citation_images(citation)
                self.assertEqual('required' if case['expected'] == 'attach' else 'not_required', metadata['state'])
                if not images:
                    print(f'R1 {case["sample_id"]} page {page}: not_required, 0 images')
                    continue
                page_meta, png = _run(citation, page, 'render', 8)
                self.assertEqual(case['page']['image_sha256'], page_meta['image_sha256'])
                page_image = Image.open(io.BytesIO(png))
                expected = case['margin_bbox']
                w, h = page_image.size
                rect = (math.floor(expected[0]*w/1000), math.floor(expected[1]*h/1000),
                        math.ceil(expected[2]*w/1000), math.ceil(expected[3]*h/1000))
                parts = metadata['pages']
                self.assertEqual({page}, {part['page_no'] for part in parts})
                self.assertEqual({'table' if case.get('table') else 'crop'}, {part['kind'] for part in parts})
                height = 0
                for i, part in enumerate(parts):
                    data = images[part['image_id']]
                    self.assertEqual(part['sha256'], hashlib.sha256(data).hexdigest())
                    image = Image.open(io.BytesIO(data))
                    self.assertEqual(case['crop_pixels'][0], image.width)
                    top = rect[1]+height-(60 if i else 0)
                    self.assertIsNone(ImageChops.difference(image, page_image.crop((rect[0], top, rect[2], top+image.height))).getbbox())
                    if evidence_dir:
                        directory = Path(evidence_dir)
                        directory.mkdir(parents=True, exist_ok=True)
                        (directory / f"{case['sample_id']}-p{page}-{i+1}.png").write_bytes(data)
                    height += image.height-(60 if i else 0)
                self.assertEqual(case['crop_pixels'][1], height)
                self.assertEqual([], crop_parts(page_meta, png, {'page_no': page, 'kind': 'full_page'}, False))
                print(f"R1 {case['sample_id']} page {page}: {metadata['state']}, {len(parts)} image(s), {case['crop_pixels']} px, SHA {[p['sha256'] for p in parts]}")
