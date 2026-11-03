"""Structure boundaries and exact IR replay, without OCR or model calls."""
import copy
import unittest
from app.services.document_label_heading_service import heading_matches, structural_blocks, page_number_noise
from app.services.document_distillation_scope import canonical_hash
from app.services.document_structure_annotation_service import build_document_structure_annotation
from app.services.document_retrieval_projection_service import build_document_retrieval_projection_v3, rebuild_v3_evidence_text


def block(text, index=0, page=1):
    return {'block_id': f'b{index}', 'block_kind': 'paragraph', 'role_hint': 'body',
            'text': text, 'page_no': page, 'page_order_index': index, 'order_index': index}


class LabelHeadingTests(unittest.TestCase):
    def test_glued_multiple_start_and_detached_headings(self):
        for text, expected in [('溶液。【适应症】本品适用于：【用法用量】每日一次。',
                               ['溶液。', '【适应症】', '本品适用于：', '【用法用量】', '每日一次。']),
                               ('【禁忌】过敏者禁用。', ['【禁忌】', '过敏者禁用。']),
                               ('包装10瓶/盒。【有效期】', ['包装10瓶/盒。', '【有效期】'])]:
            original = block(text); frozen = copy.deepcopy(original)
            spans = structural_blocks(original)
            self.assertEqual([s['text'] for s in spans], expected)
            self.assertEqual(original, frozen)
            for span in spans:
                ref = span['label_heading_span']
                self.assertEqual(text[ref['char_start']:ref['char_end']], span['text'])
        detached = structural_blocks(block('【适应症】'))[0]
        self.assertEqual(detached['block_id'], 'b0')
        self.assertEqual(detached['block_kind'], 'section_heading')

    def test_cross_references_never_establish_sections(self):
        for text in ['参见【注意事项】', '详见【用法用量】。', '（【禁忌】）', '(见【规格】)',
                     '参见【注意事项】和【不良反应】。', '【注意事项】中所示数据反映了试验结果。',
                     '本品禁用于对本品或【成份】项下辅料过敏者。', '“【适应症】”一节介绍用途。']:
            with self.subTest(text=text):
                self.assertEqual(heading_matches(text), [])
                self.assertEqual(structural_blocks(block(text)), [block(text)])
        self.assertEqual([m[1] for m in heading_matches('参见【注意事项】。溶液。【适应症】')], ['适应症'])

    def test_parser_heading_reference_is_body_only_in_new_ruleset(self):
        source = {**block('见【用法用量】项。'), 'block_kind':'section_heading', 'role_hint':'heading'}
        self.assertEqual(structural_blocks(source), [source])
        recovered = structural_blocks(source, repair_reference_headings=True)[0]
        self.assertEqual(recovered['block_kind'], 'paragraph')
        self.assertEqual(recovered['text'], source['text'])
        ir = {'schema_version':'document_ir/v3','blocks':[block('溶液。【老年用药】'), source], 'ir_hash':'sha256:fixture'}
        a = build_document_structure_annotation(ir, source_document_id='doc',parse_run_id='parse',annotation_id='a')
        self.assertEqual(a['unit_annotations'][-1]['section_path_json'], ['老年用药'])

    def test_page_number_requires_page_agreement_and_does_not_eat_dates_or_doses(self):
        for text in ['第 2 页', '- 2 -']:
            self.assertTrue(page_number_noise(block(text, page=2)))
        for text in ['第3页', '12/2022', '2', '2 mg', '2/1']:
            self.assertFalse(page_number_noise(block(text, page=2)))
        self.assertTrue(page_number_noise({**block('2', page=2), 'role_hint': 'footer'}))

    def test_structure_projection_replays_original_offsets_and_skips_noise(self):
        ir = {'schema_version': 'document_ir/v3', 'source_id': 'doc', 'parse_run_id': 'parse',
              'source_file_sha256': 'f'*64, 'blocks': [block('【性状】溶液。【适应症】'),
              block('本品适用于:', 1), block('第一种用途。', 2), block('第1页', 3),
              block('第二种用途。', 4, 2)]}
        ir['ir_hash'] = canonical_hash(ir); original = copy.deepcopy(ir)
        a = build_document_structure_annotation(ir, source_document_id='doc', parse_run_id='parse', annotation_id='a')
        p = build_document_retrieval_projection_v3(ir, a, source_document_id='doc', parse_run_id='parse',
              projection_id='p', embedding_identity={'model':'test','revision':'v1','dimension':8})
        self.assertEqual(ir, original)
        self.assertNotIn('第1页', [c['evidence_text'] for c in p['chunks']])
        for ch in p['chunks']:
            self.assertEqual(rebuild_v3_evidence_text(ir, ch), ch['evidence_text'])
            if ch['evidence_text'] in {'本品适用于:', '第一种用途。', '第二种用途。'}:
                self.assertEqual(ch['section_path_json'], ['适应症'])

    def test_parser_sub_headings_stay_inside_their_label_section(self):
        # 沙库巴曲缬沙坦钠片: MinerU typed "风险总结：" as a title; it must not replace
        # 【孕妇及哺乳期妇女用药】, and the next 【】 heading still starts its own section.
        def heading(text, index):
            return {**block(text, index), 'block_kind': 'section_heading', 'role_hint': 'heading'}
        ir = {'schema_version': 'document_ir/v3', 'ir_hash': 'sha256:fixture', 'blocks': [
            block('【孕妇及哺乳期妇女用药】', 0), block('妊娠：', 1), heading('风险总结：', 2),
            block('怀孕妇女应用本品可对胎儿造成损害。', 3), heading('临床考虑：', 4),
            block('如果观察到羊水过少，要考虑替代药物治疗。', 5), block('【儿童用药】', 6),
            block('尚未确立安全性。', 7)]}
        paths = lambda rules: [u['section_path_json'] for u in build_document_structure_annotation(
            ir, source_document_id='doc', parse_run_id='parse', annotation_id='a', ruleset_version=rules)['unit_annotations']]
        self.assertEqual(paths('document_structure_rules/v16'), [
            ['孕妇及哺乳期妇女用药'], ['孕妇及哺乳期妇女用药'],
            ['孕妇及哺乳期妇女用药', '风险总结：'], ['孕妇及哺乳期妇女用药', '风险总结：'],
            ['孕妇及哺乳期妇女用药', '临床考虑：'], ['孕妇及哺乳期妇女用药', '临床考虑：'],
            ['儿童用药'], ['儿童用药']])
        # Stored v15 annotations replay unchanged.
        self.assertEqual(paths('document_structure_rules/v15')[3], ['风险总结：'])

if __name__ == '__main__': unittest.main()
