"""Synthetic formatting variants: no clinical rules, models or live data."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest
from unittest.mock import patch

from app.services import authoring_reference_scope as owner
from app.services import content_deployment_service as service
from app.services.content_release_contract import ContentReleaseError
from app.services.content_reference_relocation import normalize_reference_text


def identity(doc):
    return dict(file_id=doc+'-file', file_hash='a'*64, document_ir_hash=doc+'-ir',
        projection_identity_hash=doc+'-projection-id', projection_hash=doc+'-hash',
        exact=dict(doc_id=doc, active_parse_run_id=doc+'-parse', active_projection_id=doc+'-projection'))


class ReferenceRelocationTests(unittest.TestCase):
    def source(self, texts, *, pages=None, clauses=None):
        pages = pages or [3]*len(texts)
        ranges = [dict(chunk_id=f's{i}', unit_id=f'su{i}', page_no=pages[i], order=i,
            start=0, end=len(text), text_hash=owner.text_hash(text)) for i, text in enumerate(texts)]
        return owner.freeze(identity('source'), ranges, '合成确认范围', clauses=clauses)

    def target(self, texts, *, pages=None):
        pages = pages or [3]*len(texts)
        units = [dict(kb_chunk_id=f't{i}', source_unit_id=f'tu{i}', page_no=pages[i],
            ir_order=i, chars=len(text), source_ref_json={}) for i, text in enumerate(texts)]
        hits = {f't{i}':dict(chunk_id=f't{i}', text=text) for i, text in enumerate(texts)}
        return units, hits

    def move(self, source_texts, target_texts, *, source_pages=None, target_pages=None, clauses=None):
        source = self.source(source_texts, pages=source_pages, clauses=clauses)
        units, hits = self.target(target_texts, pages=target_pages)
        witnesses = {span['chunk_id']:text for span,text in zip(source['ranges'], source_texts)}
        before = deepcopy(source)
        with patch.object(owner, 'document_identity', return_value=identity('target')):
            moved = service._relocate_confirmed_scope(None, source, object(), units, hits, source_texts=witnesses)
            owner.validate_current(None, object(), moved, units)
        self.assertEqual(source, before)
        for span in moved['ranges']:
            self.assertEqual(span['end'], len(hits[span['chunk_id']]['text']))
            self.assertEqual(span['text_hash'], owner.text_hash(hits[span['chunk_id']]['text']))
        return moved

    def test_three_observed_encoding_shapes_with_synthetic_content(self):
        pairs = [
            (r'材料甲：$12 \text{ mg}^{\text{a}}$ 或 $24 \text{ mg}^{\text{b}}$',
             r'材料甲：$12 \text{ mg}^{\text{a}} \text{或} 24 \text{ mg}^{\text{b}}$'),
            (r'材料乙：$3 \text{ ml}^{\text{x}}$ 或 $6 \text{ ml}^{\text{y}}$',
             r'材料乙：$3 \text{ ml}^{\text{x}} \text{或} 6 \text{ ml}^{\text{y}}$'),
            (r'检验对象Q_{2}AB，持续≥3d。', r'检验对象\mathrm{Q}_2\mathrm{AB}，持续\geqslant 3d。'),
        ]
        for source,target in pairs:
            with self.subTest(source=source):
                self.assertEqual(normalize_reference_text(source), normalize_reference_text(target))
                self.move([source], [target])

    def test_whole_contiguous_units_can_split_and_merge(self):
        self.assertEqual(len(self.move([r'收费总额\(x\pm 2\)元'], ['收费总额', 'x±2元'])['ranges']), 2)
        self.assertEqual(len(self.move(['检查值', r'\mathbf{Q}_{2}≥3'], ['检查值Q_2≥3'])['ranges']), 1)

    def test_neighbor_page_allowed_but_distant_page_rejected(self):
        self.move([r'检验Q\geq 4'], ['检验Q≥4'], target_pages=[4])
        with self.assertRaisesRegex(ContentReleaseError, 'range_not_found'):
            self.move([r'检验Q\geq 4'], ['检验Q≥4'], target_pages=[5])

    def test_two_normalized_occurrences_rejected_even_with_exact_hit(self):
        with self.assertRaisesRegex(ContentReleaseError, 'range_ambiguous'):
            self.move(['检查Q≥3'], ['检查Q≥3', r'检查Q\geq 3'])

    def test_multiple_cross_unit_occurrences_rejected(self):
        with self.assertRaisesRegex(ContentReleaseError, 'range_ambiguous'):
            self.move([r'费用\mathrm{Q}≥3'], ['费用', 'Q≥3', '费用Q', '≥3'])

    def test_numbers_letters_names_units_and_operators_cannot_change(self):
        source = r'材料甲\mathrm{Q}_{2}≥3mg'
        for target in ['材料甲Q_2≥4mg', '材料乙Q_2≥3mg', '材料甲R_2≥3mg',
                       '材料甲Q_2≥3ml', '材料甲Q_2≤3mg', '材料甲Q^2≥3mg', '材料甲q_2≥3mg']:
            with self.subTest(target=target), self.assertRaisesRegex(ContentReleaseError, 'range_not_found'):
                self.move([source], [target])

    def test_cannot_skip_intervening_target_text_or_expand_partial_unit(self):
        for target in (['检查Q', '未确认字符', '≥3'], ['前缀检查Q≥3'], ['检查Q≥3后缀']):
            with self.subTest(target=target), self.assertRaisesRegex(ContentReleaseError, 'range_not_found'):
                self.move([r'检查\mathrm{Q}≥3'], target)

    def test_clauses_remain_separate_and_partition_new_target_units(self):
        clauses = [dict(title='收费', pages=[3], chunk_ids=['s0']), dict(title='检查', pages=[3], chunk_ids=['s1'])]
        moved = self.move([r'收费\mathbf{Q}≥3', r'检查\mathrm{R}≤4'], ['收费Q', '≥3', '检查R≤4'], clauses=clauses)
        self.assertEqual([c['chunk_ids'] for c in moved['clauses']], [['t0', 't1'], ['t2']])
        with self.assertRaisesRegex(ContentReleaseError, 'range_not_found'):
            self.move([r'收费\mathbf{Q}≥3', r'检查\mathrm{R}≤4'], ['收费Q≥3检查R≤4'], clauses=clauses)

    def test_target_structural_closure_remains_mandatory(self):
        source = self.source([r'检查\mathrm{Q}≥3'])
        units,hits = self.target(['检查Q≥3', '尚未确认的同源窗口'])
        units[1]['source_unit_id'] = units[0]['source_unit_id']
        with patch.object(owner, 'document_identity', return_value=identity('target')):
            with self.assertRaisesRegex(ValueError, 'reconfirmation_required'):
                service._relocate_confirmed_scope(None, source, object(), units, hits, source_texts={'s0':r'检查\mathrm{Q}≥3'})

    def test_source_witness_hash_mismatch_rejected(self):
        source = self.source([r'检查\mathrm{Q}≥3'])
        units,hits = self.target(['检查Q≥4'])
        with self.assertRaisesRegex(ContentReleaseError, 'source_text_invalid'):
            service._relocate_confirmed_scope(None, source, object(), units, hits, source_texts={'s0':r'检查\mathrm{Q}≥4'})

    def test_existing_exact_hash_path_needs_no_witness(self):
        source = self.source(['原样文字'])
        units,hits = self.target(['原样文字'])
        with patch.object(owner, 'document_identity', return_value=identity('target')):
            moved = service._relocate_confirmed_scope(None, source, object(), units, hits)
        self.assertEqual(moved['ranges'][0]['text_hash'], source['ranges'][0]['text_hash'])

    def test_all_allowed_symbol_and_wrapper_mappings(self):
        pairs = [(r'\(\text{\mathbf{Q}}_{2}^{x}\)', 'Q_2^x'),
                 (r'\mathrm{Q}\geqslant 3\times 2\pm 1', 'Q≥3×2±1'),
                 (r'\mathbf{Q}\leqslant 3', 'Q≤3'),
                 (r'\mathit{Q}\geq 3\sim 4', 'Q≥3～4'),
                 (r'\mathsf{Q}\leq 3~4', 'Q≤3～4'),
                 (r'\mathtt{Q} \text{mg}', 'Qmg')]
        for source,target in pairs:
            with self.subTest(source=source):
                self.move([source], [target])

    def test_unknown_malformed_markup_and_script_grouping_stay_literal(self):
        for source,target in [(r'\unknown{Q}', 'Q'), (r'\geqslantx', '≥x'),
                              (r'\mathrm{Q', 'Q'), ('$3', '3'),
                              (r'Q_{12}', 'Q_12'), (r'Q_{2}', 'Q2'),
                              (r'\\text{Q}', r'\Q'), (r'\$Q$', r'\Q'),
                              (r'\text{A\}B}', r'A\B}')]:
            with self.subTest(source=source), self.assertRaisesRegex(ContentReleaseError, 'range_not_found'):
                self.move([source], [target])

    def test_page_gaps_and_group_edges_cannot_expand_the_page_window(self):
        for pages in ([1,5], [1,2]):
            with self.subTest(pages=pages), self.assertRaisesRegex(ContentReleaseError, 'range_not_found'):
                self.move(['检查Q', '≥3'], ['检查Q≥3'], source_pages=pages, target_pages=[3])

    def test_internal_source_page_boundaries_cannot_disappear(self):
        with self.assertRaisesRegex(ContentReleaseError, 'range_not_found'):
            self.move(['甲', '乙', '丙', '丁戊己'], ['甲乙丙', '丁', '戊', '己'],
                source_pages=[1,2,3,4], target_pages=[1,2,3,4])


class ReferenceWitnessCodecTests(unittest.TestCase):
    def payload(self):
        from tests.unit.test_general_skill_release_codec import GeneralSkillProjectionTests
        payload = GeneralSkillProjectionTests().packet_payload()
        scope = payload['version']['output_schema']['result_contract']['checks'][0]['references'][0]['confirmed_scope']
        text = r'检查\mathrm{Q}≥3'
        scope['ranges'][0].update(end=len(text), text_hash=owner.text_hash(text))
        payload['reference_texts'] = {scope['scope_hash']:{'chunk':text}}
        return payload

    def test_bound_redundant_originals_do_not_change_existing_content_hash(self):
        from app.services.general_skill_release_codec import general_skill_content_hash
        payload = self.payload()
        plain = deepcopy(payload); plain.pop('reference_texts')
        self.assertEqual(general_skill_content_hash(payload), general_skill_content_hash(plain))

    def test_missing_extra_or_changed_witnesses_rejected(self):
        from app.services.general_skill_release_codec import general_skill_content_hash
        for mutation in ('missing_scope', 'extra_scope', 'missing_chunk', 'changed_text'):
            with self.subTest(mutation=mutation):
                payload = self.payload(); witnesses = payload['reference_texts']
                scope = next(iter(witnesses))
                if mutation == 'missing_scope': witnesses.clear()
                elif mutation == 'extra_scope': witnesses['x'*64] = {'chunk':'extra'}
                elif mutation == 'missing_chunk': witnesses[scope].clear()
                else: witnesses[scope]['chunk'] += '4'
                with self.assertRaisesRegex(ContentReleaseError, 'source_text_invalid'):
                    general_skill_content_hash(payload)


if __name__ == '__main__':
    unittest.main()
