"""Frozen R1 evidence and the existing coordinate validator (no crop service yet)."""
import math
import unittest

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

    @unittest.skip('Round 2: wire synthetic_audit_cases and 4 attach / 2 omit R1 cases to the real page audit; compare trust/cache decision')
    def test_round2_page_audit_decisions(self):
        pass

    @unittest.skip('Round 2: actual PDF SHA, physical page, canonical block/window/table fragment, render bytes/hash and full-page denial')
    def test_round2_real_pdf_crop_and_fragment(self):
        pass
