"""Lossless literal grouping, transport proofs and immutable v2 replay."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from tests.support.packet_v2 import row, frozen, snapshot, preparation
from app.services import packet_v2_background as bg, packet_v2_input as inputs
from app.services.check_items_contract import digest, ItemIdentityError


def text(*, start='2026-01-01 00:00:00', end='2026-01-01 12:00:00',
         executed='2026-01-01 06:00:00', recorded='2026-01-02 09:00:00',
         amount='001.000 mg', route='原途径', frequency='原频次', note='未执行\n续行',
         title='合成记录\r\n'):
    return (f'{title}名称：合成对象\r\n开始时间：{start}\r\n结束时间：{end}\r\n'
        f'执行时间：{executed}\r\n记录日期：{recorded}\r\n数量：{amount}\r\n'
        f'途径：{route}\r\n频次：{frequency}\r\n空字段：\r\n说明：{note}\n')


def public(ref, **kwargs):
    return dict(ref=ref, kind='background_row', basis_roles=['background'], text=text(**kwargs))


class GroupingCodecTests(unittest.TestCase):
    def decoded(self, encoded):
        return {p['ref']: p for p, _ in bg.decode(encoded)}

    def test_only_times_stay_per_row_with_exact_e_identity_and_multiplicity(self):
        rows = [public('E0001'), public('E0002', start='2026-01-09 00:00:00'), public('E0003')]
        encoded = bg.encode(rows)
        self.assertEqual(len(encoded['groups']), 1)
        group = encoded['groups'][0]
        self.assertEqual(len(group['text_parts']), 11)
        self.assertEqual(group['rows'], [])
        shared = group['value_groups'][0]
        self.assertEqual(shared['rows'], [[p['ref'], *[v for i, v in enumerate(bg.split_text(p['text'])[1])
            if i in (1, 2, 3, 4)]] for p in rows])
        self.assertEqual(self.decoded(encoded), {p['ref']: p for p in rows})
        self.assertIn('未执行\n续行\n', shared['values'])
        self.assertIn('001.000 mg\r\n', shared['values'])

    def test_non_time_changes_never_merge(self):
        for field, value in dict(amount='001.00 mg', route='另一途径', frequency='另一频次',
                note='已执行\n续行', title='另一模板\r\n').items():
            with self.subTest(field=field):
                rows = [public('E0001'), public('E0002', **{field: value})]
                encoded = bg.encode(rows)
                self.assertTrue(all('value_groups' not in g for g in encoded['groups']))
                self.assertEqual(self.decoded(encoded), {p['ref']: p for p in rows})

    def test_missing_any_time_or_no_time_keeps_each_original_separate(self):
        for field in ('start', 'end', 'executed', 'recorded'):
            with self.subTest(field=field):
                rows = [public('E0001', **{field: ''}), public('E0002', **{field: ''}), public('E0003')]
                encoded = bg.encode(rows)
                self.assertEqual(len(encoded['groups']), 1)
                self.assertEqual(len(encoded['groups'][0]['rows']), 3)
                self.assertNotIn('value_groups', encoded['groups'][0])
                self.assertEqual(self.decoded(encoded), {p['ref']: p for p in rows})
        rows = [dict(public(f'E{i:04d}'), text='甲：000\n乙：否\n') for i in (1, 2)]
        self.assertNotIn('value_groups', bg.encode(rows)['groups'][0])

    def test_all_empty_values_newlines_units_and_precision_roundtrip(self):
        rows = [public('E0001', amount='', note='否\r\n备注：不可省略\n'),
            public('E0002', amount='0001.0000 μg', note='null\nNone\n否\n'),
            public('E0003', start=' 2026-01-01 00:00:00 ', recorded='00000001')]
        rows.extend(dict(public(f'E{i:04d}'), text=value) for i, value in enumerate(
            ('', '\n', '单行否定', '甲:\n乙:\n', '甲：\t\n时间：\r\n'), 4))
        for templates in (False, True):
            with self.subTest(templates=templates):
                self.assertEqual(self.decoded(bg.encode(rows, templates=templates)), {p['ref']: p for p in rows})

    def test_common_metadata_changes_never_merge_or_coerce_types(self):
        for a, b in ((['c1'], ['c2']), (None, ''), (True, 1), (1, 1.0), ('001', '01')):
            with self.subTest(a=a, b=b):
                rows = [dict(public('E0001'), annotation=a), dict(public('E0002'), annotation=b)]
                encoded = bg.encode(rows)
                self.assertEqual(len(encoded['groups']), 2)
                decoded = self.decoded(encoded)
                self.assertEqual(decoded, {p['ref']: p for p in rows})
                for original in rows:
                    self.assertIs(type(decoded[original['ref']]['annotation']), type(original['annotation']))

    def test_english_time_roles_and_unknown_templates(self):
        original = 'title\nname: same\nstart_time: 0001\nend_date: 0002\nrecord_timestamp: 0003\n'
        rows = [dict(public('E0001'), text=original), dict(public('E0002'), text=original.replace('0001', '0010'))]
        group = bg.encode(rows)['groups'][0]
        self.assertEqual(group['value_groups'][0]['rows'], [['E0001', '0001\n', '0002\n', '0003\n'], ['E0002', '0010\n', '0002\n', '0003\n']])
        self.assertEqual(self.decoded(bg.encode(rows)), {p['ref']: p for p in rows})

    def test_invalid_shared_values_or_time_rows_are_rejected(self):
        encoded = bg.encode([public('E0001'), public('E0002')])
        for mode in ('length','type','missing_time','shared_time','extra_field','no_template','legacy'):
            with self.subTest(mode=mode):
                candidate = deepcopy(encoded)
                group = candidate['groups'][0]
                shared = group['value_groups'][0]
                if mode == 'length': shared['rows'][0].pop()
                elif mode == 'type': shared['values'][0] = 1
                elif mode == 'missing_time': shared['rows'][0][1] = ' \r\n'
                elif mode == 'shared_time': shared['values'][1] = '2026-01-01'
                elif mode == 'extra_field': shared['interval'] = 'continuous'
                elif mode == 'no_template': del group['text_parts']
                elif mode == 'legacy': candidate['schema_version'] = bg.LEGACY_ENCODING
                with self.assertRaises(ItemIdentityError):
                    list(bg.decode(candidate))


class GroupingRequestTests(unittest.TestCase):
    def fixture(self, n=32):
        rows = [row(i) for i in range(1, n+1)]
        f, s, p = frozen(modern=True), snapshot(rows), preparation(rows)
        for i, material in enumerate(p['materials'][:-1]):
            material['text'] = text(start=f'2026-01-{i % 28+1:02d} 00:00:00', note='否\n'+'合成重复属性'*20)
            material['source']['end'] = len(material['text'])
        return f, s, p

    def test_plain_first_and_smallest_final_frozen_counter_representation(self):
        f, s, p = self.fixture()
        request = inputs.request(f, s, p, [('o1', 'c1')])
        self.assertEqual(request['manifest']['background_encoding'], 'original/v1')
        from app.services.packet_v2_capacity import count_request
        seen = []
        def counter(frozen_value, messages):
            receipt = count_request(frozen_value, messages)
            seen.append((messages, receipt))
            return receipt
        with patch.object(inputs, 'plain_fits', return_value=False), \
                patch('app.services.packet_v2_capacity.count_request', side_effect=counter):
            request = inputs.request(f, s, p, [('o1', 'c1')])
        self.assertEqual(len(seen), 4)
        self.assertEqual(request['capacity_receipt'], min((r for _, r in seen), key=lambda r: r['input_upper_tokens']))
        self.assertEqual(request['messages'], seen[-1][0])
        self.assertEqual(request['manifest']['background_encoding'], bg.ENCODING)
        self.assertEqual(inputs.validate_manifest(request['manifest']), request['messages'])
        self.assertEqual(len(json.loads(request['messages'][1]['content'])['background_do_not_answer']['groups']), 1)

    def test_value_groups_are_last_resort_after_a_lighter_form_fits(self):
        # The model reads less transformed rows more reliably: stop at the first
        # lossless form that fits instead of always taking the smallest one.
        f, s, p = self.fixture()
        from app.services.packet_v2_capacity import count_request
        seen = []
        def counter(frozen_value, messages):
            receipt = count_request(frozen_value, messages)
            seen.append(receipt)
            return receipt
        with patch.object(inputs, 'plain_fits', side_effect=[False, False, True]), \
                patch('app.services.packet_v2_capacity.count_request', side_effect=counter):
            request = inputs.request(f, s, p, [('o1', 'c1')])
        self.assertEqual(len(seen), 3)
        background = json.loads(request['messages'][1]['content'])['background_do_not_answer']
        self.assertTrue(all('value_groups' not in g for g in background['groups']))
        self.assertEqual(inputs.validate_manifest(request['manifest']), request['messages'])

    def test_shared_value_tamper_invalidates_every_dependent_e_even_with_fresh_spans(self):
        f, s, p = self.fixture()
        with patch.object(inputs, 'plain_fits', return_value=False):
            request = inputs.request(f, s, p, [('o1', 'c1')])
        m = deepcopy(request['manifest'])
        messages = json.loads(m['serialized_messages'])
        body = json.loads(messages[1]['content'])
        group = body['background_do_not_answer']['groups'][0]['value_groups'][0]
        affected = [r[0] for r in group['rows']]
        self.assertEqual(len(affected), 31)
        group['values'][-1] += '篡改'
        messages[1]['content'], spans = bg.serialize_spans(body)
        m['serialized_messages'] = bg.dumps(messages)
        m['messages_hash'] = digest(m['serialized_messages'])
        entries = {e['ref']: e for e in m['entries']}
        for value, paths in bg.publics(body):
            entries[value['ref']]['fragments'] = [dict(path=list(path), message_index=1, start=spans[path][0],
                end=spans[path][1], serialized_hash=digest(messages[1]['content'][slice(*spans[path])])) for path in paths]
        for keep in affected:
            with self.subTest(ref=keep):
                # Update all other host rows to match the tampered message, so
                # each original row independently must still reject it.
                candidate = deepcopy(m)
                for value, _ in bg.publics(body):
                    if value['ref'] == keep:
                        continue
                    host = candidate['host_map'][value['ref']]
                    host.update(text=value['text'], text_hash=digest(value['text']))
                    entry = next(e for e in candidate['entries'] if e['ref'] == value['ref'])
                    entry['material_hash'] = digest(host)
                candidate['manifest_hash'] = digest({k:v for k,v in candidate.items() if k != 'manifest_hash'})
                with self.assertRaisesRegex(ItemIdentityError, 'packet_sent_manifest_range_invalid'):
                    inputs.validate_manifest(candidate)

    def test_followup_uses_same_frozen_codec_and_required_sources(self):
        f, s, p = self.fixture()
        with patch.object(inputs, 'plain_fits', return_value=False):
            first = inputs.request(f, s, p, [('o1', 'c1')])
            follow = inputs.request(f, s, p, [('o1', 'c1')], round_index=1, repairs=[])
        a, b = [json.loads(r['messages'][1]['content'])['background_do_not_answer'] for r in (first, follow)]
        self.assertEqual(a, b)
        self.assertEqual(first['manifest']['required_sources'], follow['manifest']['required_sources'])
        self.assertNotEqual(first['request_id'], follow['request_id'])
        inputs.validate_manifest(follow['manifest'])

    def test_new_freeze_identity_and_bound_projection_include_v3(self):
        from app.services.packet_v2_contract import bound_content
        f, _, _ = self.fixture()
        self.assertEqual(bound_content(f)['background_encoding'], bg.ENCODING)
        old = dict(f, background_encoding=bg.LEGACY_ENCODING)
        self.assertNotEqual(digest(bound_content(f)), digest(bound_content(old)))
        self.assertNotEqual(digest({k:v for k,v in f.items() if k not in ('run_id','packet_spec_hash','snapshot_hash')}),
            digest({k:v for k,v in old.items() if k not in ('run_id','packet_spec_hash','snapshot_hash')}))

    def test_historical_v2_golden_first_and_followup_requests_are_byte_identical(self):
        rows = [row(i) for i in range(1, 33)]
        f, s, p = frozen(modern=True), snapshot(rows), preparation(rows)
        f['background_encoding'] = bg.LEGACY_ENCODING
        for material in p['materials'][:-1]:
            material['text'] = 'title\nname: synthetic\ndate: 2026-01-01\nvalue: 001.00\nnote: no\n'
            material['source']['end'] = len(material['text'])
        expected = {
            (False, False): ('1d7ece23be334158a46738d6888cea1289ac25256f86c9be63d9563d6ccaa8ed', '74c3e5bd4db3d0447803f5f8e5859237e5f6a1af6b958a6d62a73267ab7d2deb'),
            (False, True): ('8ecae5d7d2867aa6e5f5487c4f0280f2770f9a3dda35c809e567bc274d08e6e1', '510d3d62eca572f04db7f4fac924aa43bd7703db6bd3fa3a9788e855b80b89a6'),
            (True, False): ('d36d5d06aa40c36c2849fc0b98999d95b8b9444d87e6dbe698cd69f2899e4396', '240fe7b62025fcc1317ac7b230a507bf5a6045210e06b1829425d68b540e635b'),
            (True, True): ('a76704935c9602c5a9df18219ae530c495b0f92cc4d872f22927d4e754ba5620', '617db07542e7551048c073fdb1390fa09b61eb7219161b4d3fd3d7f31741d4b4')}
        for force, repair in expected:
            with self.subTest(force=force, repair=repair), patch.object(inputs, 'plain_fits', return_value=not force):
                r = inputs.request(f, s, p, [('o2', 'c1')], round_index=int(repair), page_key='replay-fixture',
                    repairs=[] if repair else None)
                self.assertEqual((digest(r['messages']), r['manifest']['manifest_hash']), expected[force, repair])
                inputs.validate_manifest(r['manifest'])

    def test_mixed_manifest_and_body_encoding_versions_are_rejected(self):
        f, s, p = self.fixture()
        with patch.object(inputs, 'plain_fits', return_value=False):
            r = inputs.request(f, s, p, [('o1', 'c1')])
        m = deepcopy(r['manifest'])
        m['background_encoding'] = bg.LEGACY_ENCODING
        m['manifest_hash'] = digest({k:v for k,v in m.items() if k != 'manifest_hash'})
        with self.assertRaisesRegex(ItemIdentityError, 'packet_background_encoding_invalid'):
            inputs.validate_manifest(m)

    def test_shared_public_metadata_tamper_is_rejected_with_fresh_hashes(self):
        f, s, p = self.fixture()
        for material in p['materials'][1:-1]:
            material['check_ids'] = ['c1']
        with patch.object(inputs, 'plain_fits', return_value=False):
            r = inputs.request(f, s, p, [('o1', 'c1')])
        inputs.validate_manifest(r['manifest'])
        for key, value in (('check_ids',['c2']), ('column_id','different'), ('unknown','extra')):
            with self.subTest(key=key):
                m = deepcopy(r['manifest'])
                messages = json.loads(m['serialized_messages'])
                body = json.loads(messages[1]['content'])
                body['background_do_not_answer']['common'][key] = value
                messages[1]['content'], spans = bg.serialize_spans(body)
                m['serialized_messages'] = bg.dumps(messages)
                m['messages_hash'] = digest(m['serialized_messages'])
                entries = {e['ref']:e for e in m['entries']}
                for public, paths in bg.publics(body):
                    entries[public['ref']]['fragments'] = [dict(path=list(path),message_index=1,
                        start=spans[path][0],end=spans[path][1],serialized_hash=digest(
                            messages[1]['content'][slice(*spans[path])])) for path in paths]
                m['manifest_hash'] = digest({k:v for k,v in m.items() if k != 'manifest_hash'})
                with self.assertRaisesRegex(ItemIdentityError, 'packet_sent_manifest_range_invalid'):
                    inputs.validate_manifest(m)


if __name__ == '__main__':
    unittest.main()
