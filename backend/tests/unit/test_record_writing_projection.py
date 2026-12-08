"""Prose delivery and review projection over synthetic, identity-free material."""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
import hashlib
import json
import unittest
from unittest.mock import Mock

from app.services import author_result_service as author
from app.services.material_blocks import record_writing as writing
from app.services.check_result_completion import derive, for_saved_run, record_writing_parts
from app.services.skill_result_view_service import author_view, completion_view


SHAPE = dict(kind='sections', show='all', sections=[
    dict(key='context', title='活动背景'), dict(key='ticketing', title='票务安排'),
    dict(key='handoff', title='场地交接')])


def version():
    return dict(output_schema=dict(author_shape=deepcopy(SHAPE)), skill_config=dict(
        creation_intent=dict(kind='writing'), record_reading_contract='bound_document_v1',
        material_plan=dict(reading_scope=dict(mode='full_bound_source')),
        writing_section_requirements=dict(context='依据原文说明活动背景与开放安排。',
            ticketing='依据原文说明票务款项和需要核对的订单事项。',
            handoff='依据原文说明场地交接与执行日期；未知内容如实保留。')))


def fact(fid, text):
    return dict(fact_id=fid, assertion=text, dimension='不能充当成稿的原文别名',
        record_evidence_status='verified', record_refs=[dict(source_ref='receipt-' + fid,
            excerpt=text, version_id='v', parse_run_id='p', page_no=2, unit_id='u-' + fid,
            start=4, end=4 + len(text), locator=dict(detail_id='detail-' + fid),
            physical_spans=[dict(unit_id='u-' + fid, start=4, end=4 + len(text))])])


def report(*, judgement=False, manual=False):
    """A checked host result; independent review itself belongs to runtime tests."""
    facts = [fact('f1', '活动方案登记为筹备阶段，开放时间未定。'),
        fact('f2', '票务款项状态为待结算。'), fact('f3', '场地交接尚未完成。')]
    body = ['活动仍处于筹备阶段，开放时间待确认。[S1]\n',
        '票务款项尚未结算，建议先核对订单。[S2][S4]\n',
        '场地交接仍待完成，应按约定安排复核。[S3]\n']
    sources = {f'S{n}': dict(source_kind='record', source=deepcopy(f['record_refs'][0]))
        for n, f in enumerate(facts, 1)}
    sources['S4'] = dict(source_kind='reference', source=dict(source_ref='basis-1',
        document_name='合成订单要求', document_id='doc', version_id='kv', page_no=3,
        excerpt='交付前应按订单核对各项约定。', start=0, end=16))
    prose, segments, sections, claims = '', [], [], []
    for index, definition in enumerate(SHAPE['sections']):
        start = len(prose)
        heading = '## ' + definition['title'] + '\n'
        heading_id, ident = f'segment-{2 * index + 1}', f'segment-{2 * index + 2}'
        segments.append(dict(segment_id=heading_id, start=start, end=start + len(heading),
            text=heading, section_key=definition['key'], kind='structure', status='structure',
            evidence_refs=[], missing_check_ids=[], diagnostics=[], review_receipt=None))
        prose += heading
        text = body[index]
        flagged = manual and index == 1
        segments.append(dict(segment_id=ident, start=len(prose), end=len(prose) + len(text), text=text,
            section_key=definition['key'], kind='claim', evidence_refs=[f'S{index + 1}'] + (['S4'] if index == 1 else []),
            missing_check_ids=[], status='flagged' if flagged else 'verified',
            diagnostics=[dict(code='detail_unverified', message='订单日期尚未核实')] if flagged else [],
            review_receipt=dict(protocol_validated=True, batch_index=1, local_segment_id=f'segment-{index + 1}',
                candidate_hash='candidate-hash', evidence_hash='evidence-hash', review_hash='review-hash',
                verdict='unknown' if flagged else 'supported')))
        prose += text
        claims.append(ident)
        sections.append(dict(key=definition['key'], title=definition['title'], start=start, end=len(prose),
            segment_ids=[heading_id, ident], review_completed=True, completed=True, status='completed'))
    writing = dict(schema_version='record-writing-prose/v1', manifest_id='manifest-1', prose=prose,
        prose_hash=hashlib.sha256(prose.encode()).hexdigest(), sources=sources, segments=segments,
        sections=sections, diagnostics=[], missing_checks={}, completed=True, status='completed',
        review=dict(status='completed', batches=[dict(batch_index=1, segment_ids=claims,
            local_to_global={f'segment-{n}': ident for n, ident in enumerate(claims, 1)},
            candidate_hash='candidate-hash', evidence_hash='evidence-hash', review_hash='review-hash', status='completed')]),
        reading=dict(total_chars=100, acquired_chars=100, delivered_chars=100, processed_chars=100,
            pending_acquisition=[], pending_read=[], pending_assessment=[], gaps=[],
            source_read_complete=True, manifest_complete=True, completed=True))
    return dict(encounter_ref=dict(encounter_id='e', version_id='v'), facts=facts, issues=[],
        ledger=[], ledger_status='not_applicable', analysis_completion='completed', gaps=[], record_writing=writing)


def claim(r, index=0):
    return [s for s in r['record_writing']['segments'] if s['kind'] == 'claim'][index]


def set_text(r, index, text):
    """Change a synthetic candidate and maintain its exact original offsets."""
    writing = r['record_writing']
    target = claim(r, index)
    start, end = target['start'], target['end']
    delta = len(text) - (end - start)
    writing['prose'] = writing['prose'][:start] + text + writing['prose'][end:]
    for segment in writing['segments']:
        if segment is target:
            segment.update(text=text, end=start + len(text))
        elif segment['start'] >= end:
            segment['start'] += delta
            segment['end'] += delta
    for section in writing['sections']:
        if section['start'] > start:
            section['start'] += delta
        if section['end'] >= end:
            section['end'] += delta
    writing['prose_hash'] = hashlib.sha256(writing['prose'].encode()).hexdigest()


def partial(r, index=1, *, blocked=False):
    segment = claim(r, index)
    segment.update(status='blocked' if blocked else 'unreviewed', review_receipt=None,
        diagnostics=[dict(code='source_invalid', reason='writing_source_ref_not_delivered',
            message='本句出处未实际送达。')] if blocked else [])
    writing = r['record_writing']
    writing.update(completed=False, status='partial')
    writing['review']['status'] = 'partial'
    writing['sections'][index].update(completed=False, review_completed=blocked, status='partial')


def proof_report():
    """A host-checked S proof; it is never an original-source catalogue row."""
    from app.services.material_blocks.record_writing import encoded
    r = report()
    set_text(r, 2, '本次范围核查未见交接日期记载。[S5]\n')
    claim(r, 2).update(evidence_refs=[], missing_check_ids=['S5'])
    body = dict(check_id='S5', target='交接日期', search_terms=['交接日期'], reading_scope='manifest-1',
        matches=[], notice='零命中不代表事件未发生')
    body_hash = hashlib.sha256(encoded(body).encode()).hexdigest()
    r['record_writing']['missing_checks']['S5'] = dict(target='交接日期', checked=True, sent=True,
        body=body, body_hash=body_hash, sent_hash=body_hash, review_hash='sha256:' + 'a' * 64)
    return r


class RecordWritingProjectionTests(unittest.TestCase):
    def test_real_declaration_and_three_neutral_sections_preserve_model_prose(self):
        from app.services.material_blocks.record_writing import declaration, enabled
        self.assertTrue(enabled(version()))
        self.assertEqual([s.key for s in declaration(version()).sections], ['context', 'ticketing', 'handoff'])
        r, model = report(), Mock(side_effect=AssertionError('no organizer'))
        before = deepcopy(r)
        output = author.organize(version(), dict(status='success', output_object=r, record_writing_active=True), call_model=model)
        self.assertEqual(output['state'], 'done')
        self.assertEqual(list(output['sections']), ['context', 'ticketing', 'handoff'])
        for index, section in enumerate(SHAPE['sections']):
            expected = claim(r, index)['text'].replace(f'[S{index + 1}]', '').replace('[S4]', '').strip()
            self.assertIn(expected, output['sections'][section['key']])
        self.assertNotIn(r['facts'][0]['assertion'], output['sections']['context'])
        self.assertNotIn('不能充当成稿的原文别名', json.dumps(output['sections'], ensure_ascii=False))
        self.assertEqual(r, before)
        self.assertEqual(output['record_writing'], before['record_writing'])
        self.assertEqual(output['result_completion']['record_writing']['sections'], dict(expected=3, completed=3))
        self.assertEqual(output['result_completion']['record_writing']['judgements'],
            dict(total=None, automatic=None, manual=None, automatic_rate=None))
        self.assertIsNone(output['result_completion']['issue_count'])
        model.assert_not_called()

    def test_full_sources_and_original_offset_mapping_are_preserved(self):
        r = report()
        long = '完整原文关系保持。' * 160
        r['record_writing']['sources']['S1']['source']['excerpt'] = long
        output = author.project_record_writing(version(), r)
        ref = next(s for s in output['refs'].values() if s['source_ref'] == 'receipt-f1')
        self.assertEqual(ref['quote'], long)
        self.assertNotIn('quote_delivery', ref)
        for field in ('version_id', 'parse_run_id', 'page_no', 'unit_id', 'start', 'end', 'locator', 'physical_spans'):
            self.assertEqual(ref[field], r['facts'][0]['record_refs'][0][field])
        for segment in output['record_writing']['segments']:
            self.assertEqual(segment['text'], output['record_writing']['prose'][segment['start']:segment['end']])
        self.assertEqual({s['source_kind'] for s in output['refs'].values()}, {'record', 'reference'})

    def test_flagged_details_stay_local_without_downgrading_the_section(self):
        for code in ('detail_unverified', 'support_unestablished'):
            with self.subTest(code=code):
                r = report(manual=True)
                claim(r, 1)['diagnostics'][0]['code'] = code
                output = author.project_record_writing(version(), r)
                self.assertEqual(output['state'], 'done')
                self.assertEqual(output['unverified'], [])
                self.assertIn('票务款项尚未结算', output['sections']['ticketing'])
                self.assertIn('（待核：', output['sections']['ticketing'])
                self.assertIn('（待核：订单日期尚未核实）', output['sections']['ticketing'])
                self.assertNotIn('细节待核', output['sections']['context'])
                c = output['result_completion']
                self.assertEqual((c['state'], c['manual_count']), ('complete', 1))
                self.assertEqual(c['pending'], [])
                self.assertIsNone(c['record_writing']['judgements']['automatic_rate'])

    def test_invalid_or_missing_review_is_unreviewed_not_a_detail_or_supported(self):
        for fault in ('missing', 'invalid', 'verdict', 'diagnostic'):
            with self.subTest(fault=fault):
                r = report(manual=True)
                s = claim(r, 1)
                if fault == 'missing':
                    s['review_receipt'] = None
                elif fault == 'invalid':
                    s['review_receipt']['protocol_validated'] = False
                elif fault == 'verdict':
                    s['review_receipt']['verdict'] = 'invalid-label'
                else:
                    s['diagnostics'] = [dict(code='conflict', message='没有完成严重程度分类')]
                output = author.project_record_writing(version(), r)
                self.assertEqual(output['state'], 'not_checked')
                self.assertIn('（待核：', output['sections']['ticketing'])
                self.assertNotIn('细节待核', output['sections']['ticketing'])
                self.assertEqual(output['result_completion']['manual_count'], 0)

    def test_non_supported_without_reason_preserves_sentence_and_local_unverified_notice(self):
        for verdict in ('unsupported', 'conflict', 'unknown'):
            with self.subTest(verdict=verdict):
                r=report()
                segment=claim(r,1)
                segment.update(status='unreviewed',diagnostics=[],review_issues=[])
                segment['review_receipt']['verdict']=verdict
                writing=r['record_writing']
                writing.update(completed=False,status='partial')
                writing['review']['status']='partial'
                writing['sections'][1].update(completed=False,review_completed=False,status='partial')
                output=author.project_record_writing(version(),r)
                view=completion_view(author_view(output),r,completion=derive(r,status='failed',version=version()))
                self.assertIn('票务款项尚未结算',output['sections']['ticketing'])
                self.assertIn('（待核：',output['sections']['ticketing'])
                self.assertNotIn('细节待核',output['sections']['ticketing'])
                self.assertNotIn('待核：',output['sections']['context'])
                self.assertNotIn('待核：',output['sections']['handoff'])
                self.assertEqual(claim(output,1)['review_receipt']['verdict'],verdict)
                completion=view['result_completion']
                self.assertEqual(completion['record_writing']['segments']['verified'],2)
                self.assertEqual(completion['record_writing']['segments']['unreviewed'],1)
                self.assertEqual(completion['state'],'incomplete')

    def test_supported_with_host_literal_miss_preserves_original_and_local_notice_in_readback(self):
        r=report()
        set_text(r,1,'票务款项于2026-11-17结算。[S2][S4]\n')
        segment=claim(r,1)
        before={key:deepcopy(segment[key]) for key in ('text','start','end','evidence_refs','review_receipt')}
        start=segment['text'].index('2026-11-17')
        mention=dict(type='date',text='2026-11-17',start=start,end=start+10,matched_refs=[])
        segment.update(status='unreviewed',literal_audit=dict(scope='detected_literal_mentions_only',
            status='literal_missing',mentions=[mention],unmatched=[mention]))
        writing=r['record_writing']
        writing.update(completed=False,status='partial')
        writing['review']['status']='partial'
        writing['sections'][1].update(completed=False,review_completed=False,status='partial')
        r=json.loads(json.dumps(r,ensure_ascii=False))
        output=author.project_record_writing(version(),r)
        readback=completion_view(author_view(output),r,completion=derive(r,status='failed',version=version()))
        self.assertIn('票务款项于2026-11-17结算',output['sections']['ticketing'])
        self.assertIn('（待核：',output['sections']['ticketing'])
        self.assertNotIn('待核：',output['sections']['context'])
        self.assertNotIn('待核：',output['sections']['handoff'])
        self.assertEqual({key:claim(output,1)[key] for key in before},before)
        self.assertEqual(claim(output,1)['literal_audit'],claim(r,1)['literal_audit'])
        self.assertEqual(readback['result_completion']['record_writing']['segments']['unreviewed'],1)

    def test_one_bad_source_only_leaves_a_gap_and_other_body_survives_saved_view(self):
        r = report()
        bad_text = '这是必须只留审计的错误对象断言。[S2]\n'
        set_text(r, 1, bad_text)
        partial(r, blocked=True)
        output = author.project_record_writing(version(), r)
        view = completion_view(author_view(output), r, completion=derive(r, status='failed', version=version()))
        self.assertNotIn('必须只留审计', json.dumps({k: output[k] for k in ('sections', 'notes', 'refs')}, ensure_ascii=False))
        self.assertIn(bad_text, output['record_writing']['prose'])
        self.assertIn('此句已隐去', output['sections']['ticketing'])
        self.assertIn('标注的出处不在本次读取的病历内容里', output['sections']['ticketing'])
        self.assertIn('活动仍处于筹备阶段', view['sections'][0]['text'])
        self.assertIn('场地交接仍待完成', view['sections'][2]['text'])
        self.assertNotIn('receipt-f2', {ref['source_ref'] for ref in view['refs'].values()})
        self.assertEqual(view['state_label'], '未完成')
        self.assertEqual(view['result_completion']['record_writing']['segments']['blocked'], 1)

    def test_uncited_tail_does_not_inherit_the_previous_source(self):
        r = report()
        set_text(r, 2, '尾段没有明确出处，尚不能作支持结论。\n')
        claim(r, 2).update(evidence_refs=[], review_receipt=None, status='unreviewed')
        output = author.project_record_writing(version(), r)
        self.assertIn('尾段没有明确出处', output['sections']['handoff'])
        self.assertIn('（待核：', output['sections']['handoff'])
        self.assertIn('尾段没有明确出处', output['record_writing']['prose'])
        self.assertEqual(output['sources']['handoff'], [])
        self.assertEqual(output['result_completion']['state'], 'incomplete')

    def test_uncited_claims_keep_original_text_without_guessing_their_meaning(self):
        for text in ('场地已经开放。\n', '本次未见交接日期记载。\n', '建议再查看入口。\n'):
            with self.subTest(text=text):
                r = report()
                set_text(r, 2, text)
                claim(r, 2).update(evidence_refs=[], missing_check_ids=[])
                output = author.project_record_writing(version(), r)
                self.assertIn(text.strip(), output['sections']['handoff'])
                self.assertIn('（待核：', output['sections']['handoff'])
                self.assertIn(text, output['record_writing']['prose'])
                segment = claim(dict(record_writing=output['record_writing']), 2)
                self.assertEqual(segment['text'], output['record_writing']['prose'][segment['start']:segment['end']])
                self.assertEqual(output['result_completion']['state'], 'incomplete')
                self.assertEqual(output['result_completion']['record_writing']['segments']['unreviewed'], 1)
                self.assertIn('活动仍处于筹备阶段', output['sections']['context'])

    def test_explicit_negative_with_its_own_source_keeps_the_normal_prose(self):
        r = report()
        set_text(r, 2, '原文明确场地尚未交接。[S3]\n')
        output = author.project_record_writing(version(), r)
        self.assertIn('原文明确场地尚未交接。', output['sections']['handoff'])
        self.assertNotIn('尚未核实该项', output['sections']['handoff'])
        self.assertTrue(output['sources']['handoff'])
        self.assertEqual(output['state'], 'done')
        self.assertEqual(output['result_completion']['state'], 'complete')

    def test_targeted_absence_receipt_is_not_registered_as_an_original_quote(self):
        r = proof_report()
        output = author.project_record_writing(version(), r)
        self.assertEqual(output['sections']['handoff'], '本次范围核查未见交接日期记载。')
        self.assertEqual(output['sources']['handoff'], [])
        self.assertEqual(output['state'], 'done')
        self.assertNotIn('S5', output['record_writing']['sources'])
        for fault in ('missing', 'checked', 'sent', 'scope', 'target', 'check_id', 'hash', 'sent_hash',
                'review_hash', 'receipt', 'reading', 'manifest', 'source_collision'):
            with self.subTest(fault=fault):
                bad = deepcopy(r)
                q = bad['record_writing']['missing_checks']['S5']
                if fault == 'missing':
                    bad['record_writing']['missing_checks'].clear()
                elif fault in ('checked', 'sent'):
                    q[fault] = False
                elif fault == 'scope':
                    q['body']['reading_scope'] = 'another-scope'
                elif fault == 'target':
                    q['target'] = '另一目标'
                elif fault == 'check_id':
                    q['body']['check_id'] = 'S6'
                elif fault == 'hash':
                    q['body_hash'] = 'invalid'
                elif fault in ('sent_hash', 'review_hash'):
                    q[fault] = 'invalid'
                elif fault == 'receipt':
                    claim(bad, 2)['review_receipt']['verdict'] = 'unknown'
                elif fault == 'reading':
                    bad['record_writing']['reading'].update(processed_chars=99)
                elif fault == 'manifest':
                    bad['record_writing']['reading']['manifest_complete'] = False
                else:
                    bad['record_writing']['sources']['S5'] = deepcopy(bad['record_writing']['sources']['S3'])
                output = author.project_record_writing(version(), bad)
                self.assertEqual(output['state'], 'not_checked')
                self.assertIn('（待核：', output['sections']['handoff'])
                self.assertIn('未见交接日期记载', output['sections']['handoff'])
                self.assertIn('[S5]', output['sections']['handoff'])
                self.assertEqual(output['sources']['handoff'], [])
                self.assertIn('未见交接日期记载', output['record_writing']['prose'])
        # An original's explicit negative state uses S, not a missing-proof inference.
        self.assertIn('场地交接仍待完成', author.project_record_writing(version(), report())['sections']['handoff'])

    def test_proof_role_uses_host_membership_and_mixed_s_refs_do_not_forge_quotes(self):
        r = proof_report()
        set_text(r, 2, '原文明确场地尚未交接[S3]，本次范围核查未见交接日期记载[S5]。\n')
        claim(r, 2)['evidence_refs'] = ['S3']
        output = author.project_record_writing(version(), r)
        self.assertEqual(output['state'], 'done')
        self.assertNotIn('[S5]', output['sections']['handoff'])
        self.assertIn('【出处：', output['sections']['handoff'])
        self.assertEqual(len(output['sources']['handoff']), 1)
        self.assertEqual(output['refs'][output['sources']['handoff'][0]]['source_ref'], 'receipt-f3')
        self.assertNotIn('proof', {ref['source_kind'] for ref in output['refs'].values()})
        for wrong_role in ('proof_as_original', 'original_as_proof'):
            with self.subTest(wrong_role=wrong_role):
                bad = proof_report() if wrong_role == 'proof_as_original' else report()
                claim(bad, 2).update(evidence_refs=['S5'] if wrong_role == 'proof_as_original' else [],
                    missing_check_ids=[] if wrong_role == 'proof_as_original' else ['S3'])
                projected = author.project_record_writing(version(), bad)
                self.assertEqual(projected['state'], 'not_checked')
                self.assertIn('（待核：', projected['sections']['handoff'])
                if wrong_role == 'proof_as_original':
                    # The sentence stays; an unlinked marker stays only in the frozen prose.
                    self.assertIn(writing.CITATION_TOKEN.sub('', claim(bad, 2)['text']).strip(), projected['sections']['handoff'])
                    self.assertNotIn('[S', projected['sections']['handoff'])
                else:  # An unchecked absence proof keeps its literal marker, never a quote link.
                    self.assertIn(claim(bad, 2)['text'].strip(), projected['sections']['handoff'])
                self.assertEqual(projected['sources']['handoff'], [])

    def test_unknown_or_malformed_inline_markers_do_not_inherit_a_valid_s(self):
        for token in ('Q1', 'X1', 'S0', 'S01', 'S-1', 's3', 'S 3'):
            for mixed in (False, True):
                with self.subTest(token=token, mixed=mixed):
                    r = report()
                    text = '不能授信的本句。' + ('[S3]' if mixed else '') + f'[{token}]\n'
                    set_text(r, 2, text)
                    claim(r, 2).update(evidence_refs=['S3'] if mixed else [], missing_check_ids=[])
                    output = author.project_record_writing(version(), r)
                    self.assertIn(text, output['record_writing']['prose'])
                    self.assertIn('不能授信的本句', output['sections']['handoff'])
                    self.assertNotIn(f'[{token}]', output['sections']['handoff'])
                    self.assertIn('（待核：', output['sections']['handoff'])
                    self.assertEqual(len(output['sources']['handoff']), int(mixed))
                    self.assertEqual(output['result_completion']['record_writing']['segments']['unreviewed'], 1)
                    self.assertEqual(output['state'], 'not_checked')
        r = report()
        set_text(r, 2, '不存在的合法形状来源。[S999]\n')
        claim(r, 2)['evidence_refs'] = ['S999']
        output = author.project_record_writing(version(), r)
        self.assertEqual(output['result_completion']['record_writing']['segments']['blocked'], 0)
        self.assertEqual(output['result_completion']['record_writing']['segments']['unreviewed'], 1)
        self.assertIn('不存在的合法形状来源。（待核', output['sections']['handoff'])
        self.assertIn('[S999]', output['record_writing']['prose'])
        self.assertIn('（待核：', output['sections']['handoff'])

    def test_legacy_q_failure_stays_unreviewed_in_saved_readback(self):
        r = report()
        for index in range(3):
            set_text(r, index, f'旧失败草稿不能追认。[Q{index + 1}]\n')
            claim(r, index).update(evidence_refs=[], missing_check_ids=[f'Q{index + 1}'],
                status='unreviewed', review_receipt=None)
        writing = r['record_writing']
        writing.update(sources={}, status='partial', completed=False)
        writing['review']['status'] = 'partial'
        output = author.project_record_writing(version(), r)
        saved = dict(status='failed', output_object_json=json.dumps(r),
            skill_version_snapshot_json=json.dumps(dict(author_shape=output['shape'])))
        completion = for_saved_run(saved)
        view = completion_view(author_view(output), r, completion=completion)
        self.assertEqual(view['result_completion'], output['result_completion'])
        self.assertEqual(completion['record_writing']['segments'],
            dict(verified=0, flagged=0, unreviewed=3, blocked=0))
        self.assertEqual(completion['record_writing']['sections'], dict(expected=3, completed=0))
        self.assertEqual(view['state'], 'not_checked')
        self.assertEqual(view['refs'], {})
        self.assertTrue(all('（待核：' in section['text'] for section in view['sections']))
        self.assertFalse(any(f'[Q{n}]' in section['text'] for n, section in enumerate(view['sections'], 1)))
        self.assertIn('[Q1]', output['record_writing']['prose'])

    def test_host_unreviewed_checkpoint_and_explicit_blocks_keep_their_own_states(self):
        r = report()
        r['record_writing']['sources'].clear()
        for index in range(3):
            partial(r, index)
        output = author.project_record_writing(version(), r)
        self.assertEqual(output['result_completion']['record_writing']['segments'],
            dict(verified=0, flagged=0, unreviewed=3, blocked=0))
        self.assertEqual(output['refs'], {})
        self.assertTrue(all('（待核：' in text for text in output['sections'].values()))
        for token in ('Q1', 'X1'):
            with self.subTest(token=token):
                bad = report()
                set_text(bad, 2, f'未知标记先拒复核。[S3][{token}]\n')
                bad['record_writing']['sources'].pop('S3')
                partial(bad, 2)
                claim(bad, 2)['diagnostics'] = [dict(code='unknown_citation', message='未知标记尚未核实')]
                projected = author.project_record_writing(version(), bad)
                self.assertEqual(projected['result_completion']['record_writing']['segments']['unreviewed'], 1)
                self.assertEqual(projected['result_completion']['record_writing']['segments']['blocked'], 0)
                self.assertIn('（待核：', projected['sections']['handoff'])
                self.assertNotIn(f'[{token}]', projected['sections']['handoff'])
                self.assertNotIn('[S3]', projected['sections']['handoff'])
        blocked = proof_report()
        partial(blocked, 2, blocked=True)
        blocked['record_writing']['missing_checks']['S5']['checked'] = False
        projected = author.project_record_writing(version(), blocked)
        self.assertEqual(projected['result_completion']['record_writing']['segments']['blocked'], 1)
        self.assertIn('此句已隐去', projected['sections']['handoff'])

    def test_missing_canonical_data_never_infers_a_source_hard_block_from_old_credit(self):
        for flagged in (False, True):
            for fault in ('missing', 'canonical_missing', 'identity_missing'):
                with self.subTest(flagged=flagged, fault=fault):
                    r = report(manual=flagged)
                    if fault == 'missing':
                        r['record_writing']['sources'].pop('S2')
                    elif fault == 'canonical_missing':
                        r['record_writing']['sources']['S2'].pop('source')
                    else:
                        r['record_writing']['sources']['S2']['source'].pop('source_ref')
                    before = deepcopy(r)
                    output = author.project_record_writing(version(), r)
                    self.assertEqual(r, before)
                    self.assertIn('票务款项尚未结算', output['sections']['ticketing'])
                    self.assertNotIn('[S2]', output['sections']['ticketing'])
                    self.assertIn('（待核：', output['sections']['ticketing'])
                    self.assertNotIn('细节待核', output['sections']['ticketing'])
                    self.assertEqual(output['result_completion']['record_writing']['segments'],
                        dict(verified=2, flagged=0, unreviewed=1, blocked=0))

    def test_legacy_host_block_without_reason_stays_hidden_with_an_explicit_reason_gap(self):
        r = report()
        partial(r, 1, blocked=True)
        claim(r, 1)['diagnostics'] = []
        output = author.project_record_writing(version(), r)
        self.assertNotIn('票务款项尚未结算', output['sections']['ticketing'])
        self.assertIn('此句已隐去：这句的出处没能核对', output['sections']['ticketing'])
        self.assertNotIn('receipt-f2', {ref['source_ref'] for ref in output['refs'].values()})

    def test_mixed_proof_and_literal_miss_keeps_original_but_neither_proves_the_absence(self):
        r = proof_report()
        text = '场地计划于2026-11-17交接[S3]，本次范围未见交接日期[S5]。\n'
        set_text(r, 2, text)
        s = claim(r, 2)
        s.update(evidence_refs=['S3'], status='unreviewed', literal_audit=dict(status='literal_missing'))
        before = deepcopy(r)
        output = author.project_record_writing(version(), r)
        self.assertEqual(r, before)
        self.assertIn('场地计划于2026-11-17交接', output['sections']['handoff'])
        self.assertIn('本次范围未见交接日期[S5]', output['sections']['handoff'])
        self.assertIn('（待核：', output['sections']['handoff'])
        self.assertEqual(len(output['sources']['handoff']), 1)
        self.assertEqual(output['refs'][output['sources']['handoff'][0]]['source_ref'], 'receipt-f3')
        self.assertEqual(output['result_completion']['record_writing']['segments']['unreviewed'], 1)

    def test_review_classified_absence_without_a_proof_is_a_gap_not_a_fact(self):
        r = report()
        set_text(r, 2, '本次未见交接日期记载。[S3]\n')
        claim(r, 2).update(status='unreviewed', diagnostics=[dict(code='absence_unverified',
            message='缺失主张没有完成全范围针对性核查')])
        output = author.project_record_writing(version(), r)
        self.assertIn('（待核：', output['sections']['handoff'])
        self.assertIn('未见交接日期记载', output['sections']['handoff'])
        self.assertEqual(output['state'], 'not_checked')
        self.assertIn('未见交接日期记载', output['record_writing']['prose'])

    def test_hash_offsets_and_section_receipt_gaps_cannot_claim_completion(self):
        for fault in ('hash', 'offset', 'omitted_id', 'no_review', 'no_prose'):
            with self.subTest(fault=fault):
                r = report()
                if fault == 'hash':
                    r['record_writing']['prose_hash'] = 'different'
                elif fault == 'offset':
                    claim(r)['start'] += 1
                elif fault == 'omitted_id':
                    r['record_writing']['sections'][0]['segment_ids'].pop()
                elif fault == 'no_review':
                    r['record_writing']['review']['status'] = 'pending'
                else:
                    r['record_writing'].update(prose='', segments=[], prose_hash=hashlib.sha256(b'').hexdigest())
                self.assertEqual(derive(r, version=version())['state'], 'incomplete')

    def test_real_top_level_snapshot_preserves_all_denominators_and_terminal_states(self):
        from app.services.general_task_service import build_skill_version_snapshot
        snapshot = build_skill_version_snapshot(version())
        self.assertNotIn('output_schema', snapshot)
        self.assertEqual(len(snapshot['author_shape']['sections']), 3)
        for state in ('success', 'failed', 'cancelled', 'stopped', 'blocked', 'running'):
            for mode in ('empty', 'partial', 'complete'):
                with self.subTest(state=state, mode=mode):
                    r = report()
                    if mode == 'empty':
                        r['record_writing'].update(sections=[], completed=False, status='partial')
                    elif mode == 'partial':
                        partial(r)
                    expected = derive(r, status=state, version=version())
                    saved = dict(status=state, output_object_json=json.dumps(r), skill_version_snapshot_json=json.dumps(snapshot))
                    self.assertEqual(for_saved_run(saved), expected)
                    self.assertEqual(expected['expected'], 3)
                    self.assertEqual(expected['checked'], {'empty': 0, 'partial': 2, 'complete': 3}[mode])
                    self.assertEqual(expected['state'], 'processing' if state == 'running' else
                        'complete' if mode == 'complete' and state == 'success' else 'incomplete')

    def test_frozen_shape_precedes_nested_versions_and_legacy_fallback_is_shape_free(self):
        r = report()
        conflict = dict(author_shape=dict(kind='sections', sections=[dict(key='other', title='其他')]))
        for field in ('output_schema', 'output_schema_json'):
            frozen = dict(author_shape=deepcopy(SHAPE), **{field: json.dumps(conflict) if field.endswith('_json') else conflict})
            self.assertEqual(derive(r, version=frozen), derive(r, version=version()))
        self.assertEqual(derive(r, version=dict(output_schema_json=json.dumps(version()['output_schema']))), derive(r, version=version()))
        self.assertEqual(len(record_writing_parts(r)[2]), 3)
        empty = dict(author_shape=dict(kind='sections', sections=[]), output_schema=version()['output_schema'])
        self.assertEqual(record_writing_parts(r, empty)[2], [])
        old = report()
        old['record_writing'] = dict(reading=old['record_writing']['reading'], sections=[dict(key='context',
            fact_ids=['f1'], issue_ids=[], completed=True, status='completed')], status='completed', completed=True)
        self.assertEqual(derive(old, version=version())['state'], 'incomplete')

    def test_unread_source_and_interrupt_are_separate_from_flagged_details(self):
        r = report(manual=True)
        r['record_writing']['reading'].update(processed_chars=99, source_read_complete=True, completed=True)
        c = derive(r, status='cancelled', version=version())
        self.assertEqual(c['state'], 'incomplete')
        self.assertEqual(c['manual_count'], 1)
        self.assertFalse(c['record_writing']['reading']['completed'])
        self.assertEqual(c['checked'], 3)

    def test_model_metadata_without_host_flag_or_writing_declaration_cannot_project(self):
        model = Mock(side_effect=AssertionError('untrusted metadata must not reach organizer'))
        for active, declared in ((False, True), (True, False)):
            v = version()
            if not declared:
                v['skill_config']['creation_intent']['kind'] = 'check'
            output = author.organize(v, dict(status='success', output_object=report(), record_writing_active=active), call_model=model)
            self.assertEqual(output['state'], 'not_checked')
            self.assertEqual(output['sections'], {})
        model.assert_not_called()


if __name__ == '__main__':
    unittest.main()
