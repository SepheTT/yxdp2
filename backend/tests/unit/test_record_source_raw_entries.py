"""Explicit raw boundaries and physical identities; no clinical inference."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest

from app.services import patient_record_snapshots as owner
from app.services.packet_fact_preparation import SourceRows
from tests.support import packet_v2 as sample


def projection(data_type='SYNTHETIC', *, fields=(), typed_body=True, headings=(), code_only_is_structure=False):
    return dict(schema_version='raw-entry-projection/v1', split_version='explicit-source-boundaries/v2',
        description_sha256='a'*64, selectors=[dict(data_types=[data_type], data_sources=[],
            fields=list(fields), typed_body=typed_body, headings=list(headings),
            **({'code_only_is_structure':True} if code_only_is_structure else {}))])


def selection(data_type='SYNTHETIC', **kwargs):
    return dict(data_types=[data_type], name_field='entry_text', source_locator=sample.LOC,
        raw_projection=projection(data_type, **kwargs))


def material(text, *, data_type='SYNTHETIC', raw=None, cuts=(), did='detail', version='version'):
    fields = deepcopy(raw if raw is not None else dict(content=text))
    detail = dict(id=did, data_type=data_type, data_source='EXPLICIT_SOURCE', data_content=text,
        data_json=fields, decode_status='decoded_object', visit_date='2026-01-02', source_order=0)
    units = []
    starts = [0, *cuts, len(text)]
    for n, (lo, hi) in enumerate(zip(starts, starts[1:])):
        units.append(dict(unit_id=f'{did}-u{n}', full_text=text[lo:hi], page_no=None,
            source=dict(locator=dict(detail_id=did, detail_start=lo, detail_end=hi, manifest_sha256='manifest'))))
    snapshot = dict(manifest=dict(version_id=version, parse_run_id='parse', snapshot_sha256='snapshot'),
        payload=SimpleNamespace(data=[detail], raw=dict(data=[dict(id=did, data_type=data_type,
            data_source='EXPLICIT_SOURCE', visit_date=detail['visit_date'], data_json=fields)])), units=units)
    directory = dict(items=[dict(document_id='structure:one', unit_ids=[u['unit_id'] for u in units])])
    return snapshot, directory


def enumerate_text(text, *, spec=None, **kwargs):
    snapshot, directory = material(text, **kwargs)
    return owner.enumerate_source_rows(snapshot, directory, dict(selections=[spec or selection()]))


class RawEntries(unittest.TestCase):
    def test_projection_is_explicit_and_historical_declaration_has_no_new_bytes(self):
        old = dict(selections=[dict(data_types=['SYNTHETIC'], name_field='name', source_locator=sample.LOC)])
        self.assertEqual(SourceRows.model_validate(old).model_dump(), dict(selections=[dict(
            data_types=['SYNTHETIC'], name_field='name', field_value_sets={}, source_locator=sample.LOC)]))
        parsed = SourceRows.model_validate(dict(selections=[selection()])).model_dump()
        self.assertEqual(parsed['selections'][0]['raw_projection'], projection())

    def test_numbered_entries_cover_full_original_and_do_not_count_parent(self):
        for amount in (7, 12, 3):
            text = '\n'.join(f'{n}. 记载{n}' for n in range(1, amount+1))
            result = enumerate_text(text)
            self.assertEqual(len(result['all_rows']), 1)
            self.assertEqual(len(result['target_rows']), amount)
            self.assertEqual(len(result['objects']), amount)
            self.assertNotIn(result['all_rows'][0]['row_id'], result['objects'])
            spans = result['raw_projection_coverage'][0]['segments']
            self.assertEqual(spans[0]['start'], 0)
            self.assertEqual(spans[-1]['end'], len(text))
            self.assertTrue(all(a['end'] == b['start'] for a, b in zip(spans, spans[1:])))
            for row in result['target_rows']:
                self.assertEqual(row['parent_row_id'], result['all_rows'][0]['row_id'])
                self.assertNotIn('generation_id', row['raw_identity'])
                self.assertNotIn('occurrence_id', row['raw_identity'])

    def test_unknown_source_is_a_gap_but_known_source_without_explicit_scope_is_not(self):
        for declared_source,complete,reason in [('VERIFIED_OTHER',False,'raw_source_not_declared'),
                ('EXPLICIT_SOURCE',True,'no_explicit_scope')]:
            spec=selection('DIAGNOSIS_INFO',typed_body=False,headings=['明确标题'])
            spec['raw_projection']['selectors'][0]['data_sources']=[declared_source]
            result=enumerate_text('一般原始说明，无显式栏目',data_type='DIAGNOSIS_INFO',spec=spec)
            self.assertFalse(result['objects'])
            self.assertEqual(result['complete'],complete)
            self.assertEqual(result['raw_projection_coverage'][0]['reason'],reason)
            self.assertEqual(result['raw_projection_coverage'][0]['unexplained_chars']>0,not complete)

    def test_offsets_qualifiers_and_cross_unit_fragments_are_original(self):
        for newline in ('\n', '\r\n'):
            text = f'1. 不排除记载甲{newline}2. 既往记载乙'
            result = enumerate_text(text, cuts=(8,))
            self.assertEqual([r['raw_fields']['entry_text'] for r in result['target_rows']], ['不排除记载甲', '既往记载乙'])
            units = {u['unit_id']:u for u in material(text, cuts=(8,))[0]['units']}
            for row in result['target_rows']:
                fragments = [units[s['unit_id']]['full_text'][s['char_start']:s['char_end']] for s in row['sources']]
                self.assertEqual(''.join(fragments), row['raw_fields']['entry_text'])
            self.assertEqual(len(result['target_rows'][0]['sources']), 2)
            self.assertNotIn('diagnosis_time', result['target_rows'][0]['raw_fields'])
            self.assertIsNone(result['target_rows'][0]['raw_fields']['recorded_time_raw'])

    def test_empty_unbound_field_is_unknown_but_proven_empty_json_field_is_empty(self):
        spec=selection(fields=['entry'],typed_body=False)
        unbound=enumerate_text('非JSON的已有原文',raw=dict(entry=''),spec=spec)
        self.assertEqual(len(unbound['target_rows']),1)
        self.assertEqual(unbound['target_rows'][0]['projection_state'],'unresolved_block')
        self.assertFalse(unbound['target_rows'][0]['sources'])
        proven=enumerate_text('{"entry":""}',raw=dict(entry=''),spec=spec)
        self.assertFalse(proven['target_rows'])
        self.assertTrue(proven['complete'])

    def test_same_name_different_physical_location_stays_separate_and_stable(self):
        text = '1. 同名\n2. 同名'
        a = enumerate_text(text)
        b = enumerate_text(text)
        self.assertEqual(list(a['objects']), list(b['objects']))
        self.assertEqual(len(set(a['objects'])), 2)
        other = enumerate_text(text, did='other-detail')
        self.assertFalse(set(a['objects']) & set(other['objects']))

    def test_semicolon_quotes_codes_and_ambiguous_blocks(self):
        cases = [('2型记载；Ⅱ期记载；A01.2', ['2型记载', 'Ⅱ期记载'], 0),
            ('记载甲（限定；保留）；记载乙“说明；保留”', ['记载甲（限定；保留）', '记载乙“说明；保留”'], 0),
            ('记载甲（未闭合；记载乙', [], 1), ('无编号第一行\n第二行', [], 1)]
        for text, names, unknown in cases:
            with self.subTest(text=text):
                result = enumerate_text(text, spec=selection(code_only_is_structure=True))
                rows = result['target_rows']
                self.assertEqual([r['raw_fields']['entry_text'] for r in rows if r['projection_state']=='candidate_entry'], names)
                self.assertEqual(sum(r['projection_state']=='unresolved_block' for r in rows), unknown)
                self.assertTrue(all(o['source_status']=='unknown' for o in result['objects'].values()
                    if o['members'][0]['projection_state']=='unresolved_block'))

    def test_long_colon_line_cannot_cut_unclosed_entry_and_drop_its_physical_tail(self):
        # A date-shaped line is content, not a declared heading. The opening
        # bracket after character 25 must still make the whole item unknown.
        label='说明2026-01-02'+'甲'*17+'（'
        self.assertEqual(len(label),30)
        text='1. 合成记录\n'+label+'：尾部原文'
        for domain in ('MEDICATION','CHARGE','LABORATORY'):
            with self.subTest(domain=domain):
                result=enumerate_text(text,data_type=domain,spec=selection(domain))
                rows=result['target_rows']
                self.assertEqual([r['projection_state'] for r in rows],['unresolved_block'])
                self.assertEqual(len(result['objects']),1)
                self.assertEqual(next(iter(result['objects'].values()))['source_status'],'unknown')
                self.assertEqual(rows[0]['raw_fields']['entry_text'],text[3:])
                self.assertEqual(rows[0]['raw_identity']['physical_ranges'],[[3,len(text)]])
                self.assertEqual(''.join(text[s['char_start']:s['char_end']] for s in rows[0]['sources']),text[3:])
                coverage=result['raw_projection_coverage'][0];segments=coverage['segments']
                self.assertEqual(coverage['covered_chars'],len(text))
                self.assertEqual(segments[0]['start'],0)
                self.assertEqual(segments[-1]['end'],len(text))
                self.assertTrue(all(a['end']==b['start'] for a,b in zip(segments,segments[1:])))
                self.assertEqual([p['reason'] for p in segments if p['state']=='unresolved_block'],['unpaired_bracket_or_quote'])

    def test_code_only_is_retained_without_an_explicit_structural_declaration(self):
        for domain in ('MEDICATION','CHARGE','LABORATORY'):
            result = enumerate_text('A01.2',data_type=domain,spec=selection(domain))
            self.assertEqual(len(result['objects']),1)
            self.assertEqual(result['target_rows'][0]['raw_fields']['entry_text'],'A01.2')
            self.assertEqual(next(iter(result['objects'].values()))['source_status'],'unknown')

    def test_json_escaped_string_maps_characters_without_global_find(self):
        value = '1. 甲\\乙\n2. 乙"甲'
        text = json.dumps(dict(entry=value), ensure_ascii=True)
        result = enumerate_text(text, raw=dict(entry=value), spec=selection(fields=['entry'], typed_body=False))
        self.assertEqual(len(result['objects']), 2)
        self.assertTrue(all(row['sources'] for row in result['target_rows']))
        self.assertTrue(all(row['raw_identity']['pointer']=='/entry' for row in result['target_rows']))
        unbound = enumerate_text('正文没有字段取值', raw=dict(entry=value),
            spec=selection(fields=['entry'], typed_body=False))
        self.assertEqual(len(unbound['objects']), 1)
        self.assertEqual(next(iter(unbound['objects'].values()))['source_status'], 'unknown')
        self.assertEqual(unbound['target_rows'][0]['sources'], [])

    def test_literal_heading_scope_and_three_business_domains_share_projector(self):
        for typ, heading in [('MEDICATION', '用药条目'), ('CHARGE', '收费条目'), ('LABORATORY', '检验条目')]:
            text = f'普通背景：保留\n{heading}：\n1. 项甲\n2. 项乙\n其他栏目：背景'
            spec = selection(typ, typed_body=False, headings=[heading])
            result = enumerate_text(text, data_type=typ, spec=spec)
            self.assertEqual([r['raw_fields']['entry_text'] for r in result['target_rows']], ['项甲', '项乙'])
            self.assertEqual(len(result['all_rows']), 1)


if __name__ == '__main__':
    unittest.main()
