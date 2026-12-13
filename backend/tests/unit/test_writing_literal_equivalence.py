"""Writing spelling equivalences are exact and never grant semantic support."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest
from unittest.mock import patch

from app.services import patient_record_result_contract as gate
from app.services.material_blocks import record_writing as writing
from tests.unit.test_record_writing_deterministic import audited, host, generated, body


class LiteralEquivalenceTests(unittest.TestCase):
    def audit(self, text, source):
        return gate.literal_prose_audit(text, [dict(citation='S1', text=source)])

    def test_exact_equivalences_across_three_objects_and_source_offsets(self):
        cases = (
            ('2025-07-26', '2025年7月26日'), ('2025.7.26', '2025/07/26'),
            ('2025－07－26', '2025-07-26'), ('20 mg', '２０毫克'),
            ('0.2g', '0.20g'), ('1,000mg', '1000毫克'), ('1mL', '1ml'),
            ('5×10^9/L', '5 x 10⁹/l'), ('5×10^9/L', '5 10^9/L'),
            ('5*10^9/L', '5e9/L'), ('5×10^-3/L', '5×10⁻³/L'),
            ('5×１０⁹/L', '5×10^9/L'),
            ('q12h', 'Q12H'), ('Q12H', '每12小时'),
            ('左氧氟沙星氯化钠注射液', '左氧氟沙星氯化钠注\n射液'),
            ('Ⅰ期', 'I期'), ('91 U/L', '91U/L'),
        )
        for subject in ('用药', '收费', '检验'):
            for candidate, source in cases:
                with self.subTest(subject=subject, candidate=candidate, source=source):
                    text = subject+'：'+candidate+'。[S1]'
                    audit = self.audit(text, subject+'：'+source+'。')
                    self.assertTrue(audit['mentions'])
                    self.assertEqual(audit['unmatched'], [])
                    self.assertEqual(audit['equivalence_version'], gate.LITERAL_EQUIVALENCE_VERSION)
                    for mention in audit['mentions']:
                        self.assertEqual(text[mention['start']:mention['end']], mention['text'])
                        self.assertEqual(mention['matched_refs'], ['S1'])

    def test_near_values_aliases_dimensions_and_frequency_are_not_equivalent(self):
        cases = (
            ('2025-07-26', '2025-07-27'), ('7月26日', '2025年7月26日'),
            ('10mg', '100mg'), ('3mg', '3.7mg'), ('1mg', '1mcg'),
            ('1mM', '1mm'), ('1M', '1m'), ('1Mg', '1mg'), ('1S', '1s'),
            ('5m\ng', '5m'), ('5m g', '5m'),
            ('20mg/d', '20mg/次'), ('20mg', '20mg/L'), ('1g', '1000mg'),
            ('5×10^9/L', '5×10^8/L'), ('5×10^9/L', '5×10^9/mL'),
            ('5×１０⁹/L', '109/L'),
            ('1,000mg', '1,00mg'), ('q12h', 'q24h'), ('q12h', '12h'),
            ('每12小时', '12小时'), ('12h', 'q12h'), ('abc12h', 'abc12h'),
            ('利伐沙班片', '利伐沙班'), ('拜阿司匹灵', '阿司匹林'), ('Ⅰ期', 'I级'),
        )
        for subject in ('用药', '收费', '检验'):
            for candidate, source in cases:
                with self.subTest(subject=subject, candidate=candidate, source=source):
                    audit = self.audit(subject+'：'+candidate+'。[S1]', subject+'：'+source+'。')
                    self.assertEqual(audit['status'], 'literal_missing')

    def test_frequency_is_one_whole_mention_and_score_verb_is_not_a_volume(self):
        text = '用药频次Q12H。[S1]'
        audit = self.audit(text, '每12小时')
        self.assertEqual([(m['type'], m['text']) for m in audit['mentions']], [('frequency', 'Q12H')])
        text = '评分由0分升至20分。[S1]'
        self.assertEqual(self.audit(text, '未记载评分')['mentions'], [])
        volume = self.audit('体积由0分升至20分升。[S1]', '0分升；20分升')
        self.assertEqual([m['text'] for m in volume['mentions']], ['0分升', '20分升'])
        self.assertEqual(volume['unmatched'], [])

    def test_cited_units_stay_separate_and_hashes_cover_untouched_originals(self):
        units = [dict(citation='S1', text='5×10^9/'), dict(citation='S2', text='L')]
        before = deepcopy(units)
        audit = gate.literal_prose_audit('结果5×10^9/L。[S1][S2]', units)
        self.assertEqual(audit['status'], 'literal_missing')
        self.assertEqual(units, before)
        self.assertEqual(audit['evidence_units'][0]['text_hash'], 'sha256:'+gate.evidence.digest(units[0]['text']))

    def test_writing_clock_spelling_is_exact_and_keeps_source_offsets(self):
        for candidate, source, matches in (
                ('10时25分', '记录10\n时25分。', True),
                ('10时25分', '记录10:25。', True),
                ('10:25', '记录１０ 点 ２５ 分。', True),
                ('10时25分3秒', '记录10:25:03。', True),
                ('10时25分', '记录10:35。', False),
                ('10时25分', '记录10:25:03。', False),
                ('10时25分', '记录110:25。', False),
                ('28时25分', '记录28:25。', False),
                ('10ml', '记录10 mL。', True),
                ('10ml', '记录100 ml。', False),
                ('10ml', '记录10 mL/h。', False),
        ):
            with self.subTest(candidate=candidate, source=source):
                text = '记录' + candidate + '。[S1]'
                audit = gate.literal_prose_audit(text, [dict(citation='S1', text=source)],
                    spelling_version=gate.WRITING_LITERAL_VERSION)
                self.assertEqual(audit['mentions'][0]['text'], candidate)
                self.assertEqual(audit['status'], 'no_literal_miss' if matches else 'literal_missing')

    def test_checkpoint_clock_recheck_needs_matching_frozen_excerpt_and_keeps_other_misses(self):
        source = '记录10\n时25分。'
        text = '记录10时25分，总量10ml。[S1]'
        audit = gate.literal_prose_audit(text, [dict(citation='S1', text=source)],
            spelling_version=gate.WRITING_LITERAL_V2)
        decision = dict(completed=True, result='needs_check', valid_source_refs=['S1'],
            diagnostics=[dict(code='literal_unmatched',message='旧诊断')], literal_audit=audit)
        segment = dict(deterministic_audit=decision)
        before = deepcopy(segment)
        matched = writing.checkpoint_writing_source_audit(segment, valid=True, read_excerpt=lambda _: source)
        self.assertEqual([m['text'] for m in matched['literal_audit']['unmatched']], ['10ml'])
        self.assertEqual(matched['result'], 'needs_check')
        self.assertEqual(segment, before)
        self.assertEqual(writing.checkpoint_writing_source_audit(segment, valid=True,
            read_excerpt=lambda _: '10:25'), decision)
        reader = unittest.mock.Mock(return_value=source)
        self.assertEqual(writing.checkpoint_writing_source_audit(segment, valid=False, read_excerpt=reader)['result'], 'blocked')
        reader.assert_not_called()

    def test_three_objects_use_formal_writing_audit_and_keep_real_mismatch(self):
        for subject in ('用药', '收费', '检验'):
            source = subject+'日期2025年7月26日，数量20毫克，频次每12小时。'
            candidate = subject+'日期2025-07-26，数量20mg，频次q12h。[S1]'
            engine, result = audited(source, candidate)
            self.assertEqual(result['status'], 'success')
            for s in engine.segments:
                if s['kind'] == 'claim':
                    self.assertEqual(s['status'], 'source_checked')
                    self.assertTrue(writing.saved_writing_source_audit(result['output_object']['record_writing'], s)['completed'])
            engine, result = audited(source, candidate.replace('07-26', '07-27'))
            self.assertTrue(all(s['status'] == 'unreviewed' for s in engine.segments if s['kind'] == 'claim'))

    def test_old_saved_receipts_keep_old_algorithm_and_old_outcome(self):
        current = gate.literal_prose_audit
        def legacy(text, units, **kwargs):
            return current(text, units, equivalences=False)
        with patch.object(gate, 'literal_prose_audit', side_effect=legacy):
            _, result = audited('日期2025年7月26日。', '日期2025-07-26。[S1]')
        state = result['output_object']['record_writing']
        for s in state['segments']:
            if s['kind'] == 'claim':
                old = deepcopy(s)
                decision = writing.saved_writing_source_audit(state, s)
                self.assertTrue(decision['completed'])
                self.assertEqual(decision['reason_code'], 'literal_unmatched')
                self.assertEqual(s, old)

    def test_writing_spelling_recognises_explicit_layout_and_preserves_signs_and_dimensions(self):
        exact = (
            ('- 0.9%', '体积0.9%'), ('- 5%', '体积5%'), ('4IU-6IU', '4IU 至 6IU'),
            ('11:28', '2026-04-2211:28'), ('16次/分', 'R16次/分;'),
            ('1次/天', '一次/天'), ('3个月后', '3月后复查'),
        )
        different = (
            ('-6IU', '4IU-6IU'), ('4IU--6IU', '4IU 至 6IU'), ('- -5%', '5%'),
            ('11:28', '2026-04-22111:28'), ('16次/分', 'R116次/分;'),
            ('1次/天', '一次/周'), ('1次/天', '11次/天'), ('1次/天', '十一次/天'),
            ('5mg/次', '5mg/片，口服一片/次'),
            ('3个月后', '2026年 3月后复查'), ('3个月后', '第3月后复查'), ('1mM', 'R1mm'),
        )
        for cases, expected in ((exact, 'no_literal_miss'), (different, 'literal_missing')):
            for candidate, source in cases:
                with self.subTest(candidate=candidate, source=source):
                    audit = gate.literal_prose_audit(candidate + '。[S1]', [dict(citation='S1', text=source)],
                        spelling_version=gate.WRITING_LITERAL_VERSION)
                    self.assertTrue(audit['mentions'])
                    self.assertEqual(audit['status'], expected)
                    for mention in audit['mentions']:
                        self.assertEqual(candidate[mention['start']:mention['end']], mention['text'])

    def test_v4_lone_chinese_numeral_in_source_matches_digit_only_with_proven_boundary(self):
        exact = (
            ('每次2粒', '每次两粒'), ('1支', '静滴一支'), ('3片', '口服三 片'),
            ('10天', '疗程十天'), ('2次', '每日两次'), ('2个月后', '两个月后复查'),
            ('5mg', '五mg'),
        )
        different = (
            ('2粒', '十二粒'), ('10支', '二十支'), ('2片', '一百零二片'), ('2毫升', '一点二毫升'),
            ('3粒', '两粒'), ('2片', '第二片'), ('10支', '数十支'), ('2粒', '两盒'), ('2片', '十二片'),
            ('12小时', 'q12小时一次'), ('2粒', '十 二粒'), ('2片', '一百零\n二片'), ('2毫升', '一点 二毫升'),
            ('1片', '二分之一片'), ('2毫升', '负二毫升'), ('2毫升', '-二毫升'), ('2粒', '1,两粒'),
        )
        for subject in ('用药', '收费', '检验'):
            for cases, expected in ((exact, 'no_literal_miss'), (different, 'literal_missing')):
                for candidate, source in cases:
                    with self.subTest(subject=subject, candidate=candidate, source=source):
                        text = subject + candidate + '。[S1]'
                        audit = gate.literal_prose_audit(text, [dict(citation='S1', text=subject + source)],
                            spelling_version=gate.WRITING_LITERAL_VERSION)
                        self.assertEqual(audit['equivalence_version'], 'literal-spelling/v4')
                        self.assertTrue(audit['mentions'])
                        self.assertEqual(audit['status'], expected)
                        for mention in audit['mentions']:
                            self.assertEqual(text[mention['start']:mention['end']], mention['text'])

    def test_chinese_numeral_rule_is_v4_only_and_never_changes_the_written_side(self):
        for version in (gate.LITERAL_EQUIVALENCE_VERSION, gate.WRITING_LITERAL_V2, gate.WRITING_LITERAL_V3):
            with self.subTest(version=version):
                audit = gate.literal_prose_audit('每次2粒。[S1]', [dict(citation='S1', text='每次两粒')],
                    spelling_version=version)
                self.assertEqual(audit['equivalence_version'], version)
                self.assertEqual(audit['status'], 'literal_missing')
        self.assertEqual(gate.WRITING_LITERAL_V3, 'literal-spelling/v3')
        # Written Chinese numerals are not detected mentions; nothing is rewritten on that side.
        written = gate.literal_prose_audit('每次两粒。[S1]', [dict(citation='S1', text='每次3粒')],
            spelling_version=gate.WRITING_LITERAL_VERSION)
        self.assertEqual(written['mentions'], [])
        legacy = gate.literal_prose_audit('每次2粒。[S1]', [dict(citation='S1', text='每次两粒')], equivalences=False)
        self.assertEqual(legacy['status'], 'literal_missing')

    def test_new_runs_freeze_v4_and_old_v3_receipts_rerun_without_chinese_numerals(self):
        engine, result = audited('口服每次两粒。', '每次2粒。[S1]')
        state = result['output_object']['record_writing']
        claim = next(s for s in state['segments'] if s['kind'] == 'claim')
        self.assertEqual(claim['literal_audit']['equivalence_version'], gate.WRITING_LITERAL_VERSION)
        self.assertEqual(claim['status'], 'source_checked')
        original = gate.literal_prose_audit

        def v3(text, units, **kwargs):
            return original(text, units, spelling_version=gate.WRITING_LITERAL_V3)

        with patch.object(gate, 'literal_prose_audit', side_effect=v3):
            _, saved = audited('口服每次两粒。', '每次2粒。[S1]')
        state = saved['output_object']['record_writing']
        claim = next(s for s in state['segments'] if s['kind'] == 'claim')
        for recheck in (False, True):
            with self.subTest(recheck=recheck):
                decision = writing.saved_writing_source_audit(state, claim, recheck_spelling=recheck)
                self.assertTrue(decision['completed'])
                self.assertEqual(decision['literal_audit']['equivalence_version'], gate.WRITING_LITERAL_V3)
                self.assertEqual([m['text'] for m in decision['literal_audit']['unmatched']], ['2粒'])

    def test_old_v1_recheck_and_v2_clock_recheck_do_not_gain_chinese_numerals(self):
        original = gate.literal_prose_audit

        def v1(text, units, **kwargs):
            return original(text, units, spelling_version=gate.LITERAL_EQUIVALENCE_VERSION)

        with patch.object(gate, 'literal_prose_audit', side_effect=v1):
            _, saved = audited('R16次/分；每次两粒。', '16次/分，每次2粒。[S1]')
        state = saved['output_object']['record_writing']
        segment = next(s for s in state['segments'] if s['kind'] == 'claim')
        new = writing.saved_writing_source_audit(state, segment, recheck_spelling=True)
        self.assertEqual(new['literal_audit']['equivalence_version'], gate.WRITING_LITERAL_V3)
        self.assertEqual([m['text'] for m in new['literal_audit']['unmatched']], ['2粒'])
        source = '记录10\n时25分，每次两粒。'
        audit = original('记录10时25分，每次2粒。[S1]', [dict(citation='S1', text=source)],
            spelling_version=gate.WRITING_LITERAL_V2)
        decision = dict(completed=True, result='needs_check', valid_source_refs=['S1'],
            diagnostics=[dict(code='literal_unmatched', message='旧诊断')], literal_audit=audit)
        rechecked = writing.checkpoint_writing_source_audit(dict(deterministic_audit=decision), valid=True,
            read_excerpt=lambda _: source)
        self.assertEqual([m['text'] for m in rechecked['literal_audit']['unmatched']], ['2粒'])

    def test_reprojection_requires_an_intact_v1_audit_and_keeps_unmatched_details(self):
        original = gate.literal_prose_audit

        def v1(text, units, **kwargs):
            return original(text, units, spelling_version=gate.LITERAL_EQUIVALENCE_VERSION)

        with patch.object(gate, 'literal_prose_audit', side_effect=v1):
            _, saved = audited('R16次/分；5mg/片。', '16次/分，5mg/次。[S1]')
        state = saved['output_object']['record_writing']
        segment = next(s for s in state['segments'] if s['kind'] == 'claim')
        before = deepcopy(state)
        old = writing.saved_writing_source_audit(state, segment)
        new = writing.saved_writing_source_audit(state, segment, recheck_spelling=True)
        self.assertEqual([m['text'] for m in old['literal_audit']['unmatched']], ['16次/分', '5mg/次'])
        self.assertEqual([m['text'] for m in new['literal_audit']['unmatched']], ['5mg/次'])
        self.assertEqual(new['binding'], old['binding'])
        self.assertEqual(state, before)
        tampered = deepcopy(segment)
        tampered['deterministic_audit']['binding']['prose_hash'] = 'changed'
        self.assertFalse(writing.saved_writing_source_audit(state, tampered, recheck_spelling=True)['completed'])

    def test_unknown_version_has_no_credit_and_cannot_unhide_a_hard_block(self):
        _, result = audited()
        state = result['output_object']['record_writing']
        for s in state['segments']:
            if s['kind'] == 'claim':
                s['literal_audit']['equivalence_version'] = 'unknown'
                self.assertFalse(writing.saved_writing_source_audit(state, s)['completed'])
        engine = host()
        generated(engine, body(engine, '不能展示的正文。[S1]'))
        with patch.object(gate, '_record_ref', return_value=(None, 'frozen_identity_mismatch')):
            engine.audit_prose()
        state = engine.source_audit_state()
        for marker in ('unknown', None):
            for s in engine.segments:
                if s['kind'] != 'claim':
                    continue
                damaged = deepcopy(s)
                damaged['literal_audit'] = {'equivalence_version': marker}
                decision = writing.saved_writing_source_audit(state, damaged)
                self.assertEqual(decision['result'], 'blocked')
                self.assertFalse(decision['completed'])
