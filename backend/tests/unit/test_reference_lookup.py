"""Reference packages as author-declared check standards (refpkg PLAN v2).

Real entries throughout: lookup preparation, page assembly, sealed manifests
and the layered evidence gate. Only model answers are supplied. The drug-label
package is the installed r5 build when present; the charge-catalog and
lab-range adapters are synthetic and registered by this test only.
"""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.support.packet_v2 import version, row, frozen, snapshot, preparation, answer, LOC
from app.services import packet_v2_input as inputs, packet_v2_codec as codec, packet_layered_evidence as layered
from app.services import reference_lookup as lookup
from app.services.check_items_contract import authorize_source as real_authorize, build_check_items_report, validate_saved
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.tool_runtime.document_delivery import DocumentDelivery

PACKAGE = Path(os.path.expanduser('~/.yxdp2/labels/package-drugs-json-20261123-r5'))


class SyntheticAdapter:
    """A keyed reference table minting on the generic reference channel."""

    def __init__(self, key, label, entries, version_text='v1'):
        self.key, self.label, self.entries, self.version = key, label, entries, version_text

    def describe(self):
        return dict(label=self.label, mode_label='按名称查' + self.label, parameters=[
                    dict(key='name', label='名称', required=True), dict(key='route', label='分类')],
                    sections=sorted({s for e in self.entries.values() for s in e}))

    def available(self, conn=None, actor=None):
        return True

    def identity(self):
        return dict(package_version=self.version, sqlite_sha256=hashlib.sha256(self.version.encode()).hexdigest(),
                    manifest_hash=hashlib.sha256(self.key.encode()).hexdigest())

    def bindings_for(self, source_id):
        if source_id == 'SYNTHETIC':
            return {'name': 'name', 'route': 'kind'}
        return {'name': 'name'}

    def required_tools(self):
        return ()

    def normalize(self, fields, bindings):
        return lookup.normalized(fields, bindings, required=('name',))

    def reason_text(self, reasons):
        return '参考表里没有找到这一项；不能据此认定没有相关规定。' if reasons else ''

    def receipt_current(self, receipt):
        return receipt.document_id.startswith(f'refpkg:{self.key}:{self.version}:')

    def lookup(self, ctx, values, sections):
        entry = self.entries.get(values['name'])
        if entry is None:
            return dict(windows=[], reasons=['not_listed'], notice=self.reason_text(['not_listed']),
                        review_entry=dict(label='去参考表核对', href='/synthetic?q=' + values['name']), selection={})
        windows = []
        for section in sections:
            text = entry.get(section)
            if not text:
                continue
            receipt = ctx.registry.mint(document_id=f'refpkg:{self.key}:{self.version}:{values["name"]}',
                document_name=f'{self.label} · {values["name"]}', usage='citation', runtime_owner='tool_runtime',
                locator_kind='chunk', chunk_id=f'{values["name"]}#{section}', excerpt=text,
                evidence_text_hash=hashlib.sha256(text.encode()).hexdigest(), origin_run_id=ctx.registry.run_id,
                channel=lookup.CHANNEL, delivery_window=(0, len(text)))
            windows.append(dict(source_ref=receipt.source_ref, text=text, section=section,
                                title=f'{self.label} · {values["name"]}', level_text='名称一致', provider='package'))
        return dict(windows=windows, reasons=[] if windows else ['section_missing'], selection={})


CHARGES = SyntheticAdapter('charge-catalog', '收费目录', {
    '静脉输液': {'限价': '每组限价 10 元', '计价单位': '组'},
    '肌肉注射': {'限价': '每次限价 3 元', '计价单位': '次'},
})
RANGES = SyntheticAdapter('lab-range', '检验参考范围', {
    '血钾': {'参考范围': '3.5–5.3 mmol/L', '单位': 'mmol/L'},
    '血钠': {'参考范围': '137–147 mmol/L', '单位': 'mmol/L'},
})


def with_lookup(adapter_key, sections, standalone=('c1',), check_ids=('c1',), bindings=None, *, check_count=3):
    v = version(check_count=check_count)
    declared = [dict(id='lookup-1', adapter=adapter_key, matching_policy='exact/v1', field_bindings=bindings or {'name': 'name'},
        sections=list(sections), check_ids=list(check_ids), standalone_check_ids=list(standalone), source_locator=LOC)]
    v['skill_config']['material_plan']['fact_preparation']['reference_lookups'] = declared
    try:
        v['tool_runtime_tools'] = lookup.required_tools(declared)
    except ValueError:
        pass
    return v


class Harness:
    def build(self, names, adapter_key, sections, *, standalone=('c1',), projected=False, check_count=3):
        rows = [row(i, name=name) for i, name in enumerate(names, 1)]
        self.v = with_lookup(adapter_key, sections, standalone=standalone, check_count=check_count)
        self.f = frozen(self.v, projected=projected)
        self.s = snapshot(rows, self.v)
        for key in ('input_projection', 'citation_role_policy'):
            if key in self.f:
                self.s['packet_v2'][key] = deepcopy(self.f[key])
        from app.services.per_check_packet_contract import digest
        self.s['snapshot_hash'] = digest({k: v for k, v in self.s.items() if k != 'snapshot_hash'})
        self.p = preparation(rows)
        self.registry = HostReceiptRegistry(request_id='synthetic-run', scope=SCOPE_SKILL_KB, run_id='synthetic-run')
        self.registry.windowed_delivery = True
        for material in self.p['materials']:
            source = material.get('source')
            if source:
                self.registry.prepare_window(source['source_ref'], start=source['start'], end=source['end'],
                                             text=material['text'], source=source)
                self.registry.return_window(source['source_ref'])
        host = SimpleNamespace(run_id='synthetic-run', item_input=SimpleNamespace(conn=None, context={'user_id': 'author'},
                                                                                  registry=self.registry))
        self.materials, self.gaps, self.coverage = lookup.prepare(host, self.f, self.s,
                                                                  {r['row_id']: r for r in rows}, lambda: None)
        self.p['materials'].extend(self.materials)
        return rows

    def page(self, pairs):
        req = inputs.request(self.f, self.s, self.p, [list(p) for p in pairs])
        acc = TableRowAccumulator(registry=self.registry, run_id='synthetic-run',
                                  item_contract=self.v['output_schema']['result_contract'])
        acc.item_snapshot = self.s
        acc.item_input = SimpleNamespace(conn=None, context={'user_id': 'author'}, registry=self.registry,
            delivery=DocumentDelivery(self.registry, None, []), packet_request=req,
            packet_requests={req['request_id']: req}, packet_sent_requests=set())
        acc.item_revalidate = lambda: None
        layered.mark_sent(acc, req, req['messages'])
        return req, acc

    @staticmethod
    def submit(acc, value):
        result = acc._append_items(codec.submission(value, start_row=len(acc.item_rows)))
        assert result['ok'], result
        return acc.item_rows[value['object_id'], value['check_id']]

    @staticmethod
    def refs(req, predicate):
        return [ref for ref, m in req['manifest']['host_map'].items() if predicate(m)]


def authorize_package_only(source, ref, **kwargs):
    """Synthetic record rows carry no receipts; reference receipts use the real gate."""
    if source.get('channel') in ('read_drug_label', lookup.CHANNEL):
        return real_authorize(source, ref, **kwargs)
    return None


class ReferenceLookupTests(Harness, unittest.TestCase):
    def setUp(self):
        lookup.register(CHARGES)
        lookup.register(RANGES)
        self.addCleanup(lookup.unregister, CHARGES.key)
        self.addCleanup(lookup.unregister, RANGES.key)
        self.enterContext(patch('app.services.check_items_contract.authorize_source', side_effect=authorize_package_only))

    def test_page_delivers_each_lookup_window_only_with_its_own_objects(self):
        # P1.1: reference materials with object_ids are filtered per page.
        self.build(['静脉输液', '肌肉注射', '静脉输液'], CHARGES.key, ['限价'])
        self.assertEqual(len(self.materials), 2)
        req, _ = self.page([('o2', 'c1')])
        delivered = [m for m in req['manifest']['host_map'].values() if m.get('reference_lookup')]
        self.assertEqual([m['object_ids'] for m in delivered], [['o2']])
        req, _ = self.page([('o1', 'c1'), ('o3', 'c1')])
        delivered = [m for m in req['manifest']['host_map'].values() if m.get('reference_lookup')]
        self.assertEqual([m['object_ids'] for m in delivered], [['o1', 'o3']])
        body = json.loads(req['messages'][1]['content'])
        self.assertIn('o1', json.dumps(body, ensure_ascii=False))
        layered.validate_manifest(req['manifest'])  # sealed projection re-derives object_ids

    def test_checker_treats_package_and_author_reference_windows_alike(self):
        # Step one: the same answer citing an author-bound window or a package window.
        self.build(['静脉输液'], CHARGES.key, ['限价'])
        author = dict(kind='reference', text='每组限价 10 元', object_ids=[], check_ids=['c1'],
                      source=dict(deepcopy(self.p['materials'][0]['source']), source_ref='author-window', start=0,
                                  end=len('每组限价 10 元')))
        self.registry.prepare_window('author-window', start=0, end=author['source']['end'], text=author['text'],
                                     source=author['source'])
        self.registry.return_window('author-window')
        self.p['materials'].append(author)
        req, acc = self.page([('o1', 'c1')])
        package_ref = self.refs(req, lambda m: m.get('reference_lookup'))[0]
        author_ref = self.refs(req, lambda m: m['kind'] == 'reference' and not m.get('reference_lookup'))[0]
        items = []
        for ref in (package_ref, author_ref):
            acc.item_rows, acc.item_findings = {}, {}
            items.append(self.submit(acc, answer(label='有问题', basis=[
                dict(ref='E0001', role='object_original', quote='合成原行1'),
                dict(ref=ref, role='reference_original', quote='每组限价 10 元')])))
        package_item, author_item = items
        for item in items:
            self.assertEqual(item['adoption_status'], 'adopted')
            self.assertEqual(item['basis_status']['reference_original'], 'verified')
            self.assertEqual(item['hard_failures'], [])
        self.assertEqual([w['code'] for w in package_item['evidence_warnings']],
                         [w['code'] for w in author_item['evidence_warnings']])
        self.assertEqual(package_item['basis'][1]['reference_lookup']['section'], '限价')
        self.assertNotIn('reference_lookup', author_item['basis'][1])

    def test_shared_page_rejects_citing_another_objects_lookup_window(self):
        # P1.1: object ownership is checked for per-object standards, both role policies.
        for projected in (False, True):
            with self.subTest(projected=projected):
                self.build(['静脉输液', '肌肉注射'], CHARGES.key, ['限价'], projected=projected)
                req, acc = self.page([('o1', 'c1'), ('o2', 'c1')])
                foreign = self.refs(req, lambda m: m.get('object_ids') == ['o1'] and m.get('reference_lookup'))[0]
                own = self.refs(req, lambda m: m.get('object_ids') == ['o2'] and m.get('reference_lookup'))[0]
                bad = self.submit(acc, answer(oid='o2', label='有问题', basis=[
                    dict(ref=foreign, role='reference_original', quote='每组限价 10 元')]))
                self.assertEqual(bad['adoption_status'], 'rejected')
                self.assertIn('object_or_evidence_role_mismatch', bad['hard_failures'])
                acc.item_rows, acc.item_findings = {}, {}
                good = self.submit(acc, answer(oid='o2', label='有问题', basis=[
                    dict(ref=own, role='reference_original', quote='每次限价 3 元')]))
                self.assertEqual(good['adoption_status'], 'adopted')

    def test_changed_package_rejects_old_receipts_without_disguising_a_manual_result(self):
        # P1.2: drift is execution incompleteness, never a model "needs manual".
        self.build(['血钾'], RANGES.key, ['参考范围'])
        req, acc = self.page([('o1', 'c1')])
        ref = self.refs(req, lambda m: m.get('reference_lookup'))[0]
        with patch.object(RANGES, 'version', 'v2'):
            item = self.submit(acc, answer(label='有问题', basis=[dict(ref=ref, role='reference_original', quote='3.5–5.3 mmol/L')]))
        self.assertEqual(item['adoption_status'], 'rejected')
        self.assertEqual(item['conclusion_code'], 'not_checked')
        self.assertIn('check_items_reference_access_or_content_changed', item['hard_failures'])

    def test_standalone_gap_blocks_only_its_pair_and_combined_still_goes_to_the_model(self):
        # P1.2: pure package with no entry is decided by the host; combined is not blocked.
        self.build(['血钾', '血糖'], RANGES.key, ['参考范围'], standalone=('c1',))
        self.assertEqual([g['pair'] for g in self.gaps], [['o2', 'c1']])
        self.assertIn('不能据此认定', self.gaps[0]['notice'])
        self.assertEqual(self.gaps[0]['review_entry']['label'], '去参考表核对')
        self.p['pair_input_gaps'] = [dict(object_id='o2', check_id='c1', gaps=deepcopy(self.gaps))]
        planned = inputs.pages(self.f, self.s, self.p, input_cap=180000)
        blocked = {(b['object_id'], b['check_id']): b for b in planned['blocked_pairs']}
        self.assertEqual(blocked[('o2', 'c1')]['code'], 'reference_lookup_unavailable')
        self.assertNotIn(('o1', 'c1'), blocked)
        self.build(['血钾', '血糖'], RANGES.key, ['参考范围'], standalone=())
        self.assertEqual(self.gaps, [])
        state = {tuple(i['object_ids']): i['state'] for i in self.coverage[0]['identities']}
        self.assertEqual(state[('o2',)], 'unavailable')

    def test_three_object_kinds_share_one_core_without_business_words(self):
        # R42: medicines (installed package), charges and laboratory items (synthetic).
        cases = [(CHARGES.key, ['静脉输液', '未收录项目'], ['限价'], '每组限价 10 元'),
                 (RANGES.key, ['血钠', '未收录检验'], ['参考范围'], '137–147 mmol/L')]
        if PACKAGE.exists():
            cases.append(('drug-label', ['注射用奥美拉唑钠', '0.9%氯化钠注射液'], ['用法用量'], None))
        for key, names, sections, quote in cases:
            with self.subTest(adapter=key), patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': str(PACKAGE)}):
                self.build(names, key, sections, check_count=1)
                self.assertEqual([m['object_ids'] for m in self.materials], [['o1']])
                self.assertEqual([g['pair'] for g in self.gaps], [['o2', 'c1']])
                req, acc = self.page([('o1', 'c1')])
                ref = self.refs(req, lambda m: m.get('reference_lookup'))[0]
                text = req['manifest']['host_map'][ref]['text']
                item = self.submit(acc, answer(label='有问题', basis=[
                    dict(ref='E0001', role='object_original', quote='合成原行1'),
                    dict(ref=ref, role='reference_original', quote=quote or text[:20])]))
                self.assertEqual(item['adoption_status'], 'adopted')
                self.assertEqual(item['basis'][1]['reference_lookup']['adapter'], key)
                blocked = dict(object_id='o2', check_id='c1', code=lookup.UNAVAILABLE, gaps=self.gaps)
                report, _ = build_check_items_report(self.s, acc.item_rows, acc.item_findings,
                    {('o2', 'c1'): lookup.UNAVAILABLE}, dict(blocked_pairs=[blocked]))
                report['blocked_pairs'] = [blocked]
                validate_saved(report)
                self.assertEqual(report['completion']['status'], 'complete')
                self.assertEqual([item['conclusion_code'] for item in report['items']], ['issue', 'manual_required'])
        core = Path(lookup.__file__).read_text(encoding='utf-8')
        for word in ('药', '说明书', '收费', '检验'):
            self.assertNotIn(word, core)

    def test_reference_gap_does_not_cover_an_unread_original_or_incomplete_section(self):
        self.build(['血钾', '血糖'], RANGES.key, ['参考范围'], check_count=1)
        gap, = self.gaps
        for extra_gaps in ([dict(gap, sections_incomplete=['参考范围'])],
                           [dict(gap, code=lookup.UNBOUND), dict(code='packet_source_original_missing')]):
            with self.subTest(codes=[g['code'] for g in extra_gaps]):
                self.p['pair_input_gaps'] = [dict(object_id='o2', check_id='c1', gaps=extra_gaps)]
                plan = inputs.pages(self.f, self.s, self.p, input_cap=180000)
                blocked, = plan['blocked_pairs']
                self.assertIsNone(lookup.manual_review_gap(blocked))
                report, _ = build_check_items_report(self.s, {}, {},
                    {('o2', 'c1'): blocked['code']}, plan)
                self.assertEqual(report['items'][1]['conclusion_code'], 'not_checked')
                self.assertEqual(report['completion']['host_missing_pairs'], 2)

    def test_saved_report_reads_back_after_the_package_is_gone(self):
        # R41: history reads its own frozen basis, never the current package.
        self.build(['静脉输液'], CHARGES.key, ['限价'])
        req, acc = self.page([('o1', 'c1')])
        ref = self.refs(req, lambda m: m.get('reference_lookup'))[0]
        self.submit(acc, answer(label='有问题', basis=[dict(ref=ref, role='reference_original', quote='每组限价 10 元')]))
        report, _ = build_check_items_report(self.s, acc.item_rows, acc.item_findings)
        lookup.unregister(CHARGES.key)
        saved = json.loads(json.dumps(report, ensure_ascii=False))
        validate_saved(saved)
        self.assertEqual(saved['items'][0]['basis'][0]['reference_lookup']['title'], '收费目录 · 静脉输液')

    def test_unknown_or_unregistered_adapter_fails_the_declaration(self):
        with self.assertRaises(ValueError):
            frozen(with_lookup('not-installed', ['限价']))

    def test_missing_optional_field_does_not_block_the_lookup(self):
        # Closure note: only the adapter's required parameters can be missing.
        rows = [row(1, name='静脉输液'), row(2, name='')]
        rows[0]['raw_fields'].pop('kind')
        self.v = with_lookup(CHARGES.key, ['限价'], bindings={'name': 'name', 'route': 'kind'})
        self.f = frozen(self.v)
        self.s = snapshot(rows, self.v)
        registry = HostReceiptRegistry(request_id='synthetic-run', scope=SCOPE_SKILL_KB, run_id='synthetic-run')
        registry.windowed_delivery = True
        host = SimpleNamespace(run_id='synthetic-run', item_input=SimpleNamespace(conn=None, context={'user_id': 'a'}, registry=registry))
        materials, gaps, coverage = lookup.prepare(host, self.f, self.s, {r['row_id']: r for r in rows}, lambda: None)
        self.assertEqual([m['object_ids'] for m in materials], [['o1']])
        identities = {tuple(i['object_ids']): i for i in coverage[0]['identities']}
        self.assertNotIn('values', identities[('o1',)])
        self.assertEqual(identities[('o2',)]['reasons'], ['reference_identity_fields_missing'])
        self.assertEqual([g['pair'] for g in gaps], [['o2', 'c1']])

    def test_version_without_the_adapters_tool_is_refused(self):
        # Closure P1: the adapter's host tool must be frozen into the version.
        v = with_lookup(CHARGES.key, ['限价'])
        with patch.object(CHARGES, 'required_tools', return_value=('read_drug_label',)), \
                self.assertRaisesRegex(ValueError, 'reference_lookup_tool_dependency_required'):
            frozen(v)

    def test_same_version_label_replacement_rechecks_saved_answer_and_new_adoption(self):
        from tests.unit.test_reference_data_tools import label_package

        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            original = label_package(folder)
            with patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': str(original)}):
                self.build(['合成药片'], 'drug-label', ['用法用量'])
                req, acc = self.page([('o1', 'c1'), ('o1', 'c2')])
                ref = self.refs(req, lambda m: m.get('reference_lookup'))[0]
                response = answer(label='有问题', basis=[dict(ref=ref, role='reference_original', quote='合成用法原文')])
                self.assertEqual(self.submit(acc, response)['adoption_status'], 'adopted')
                self.submit(acc, answer(cid='c2'))
                saved, _ = build_check_items_report(self.s, acc.item_rows, acc.item_findings)
                manifest_path = original / 'manifest.json'
                manifest = json.loads(manifest_path.read_text())
                database = next(original.glob('*.sqlite*'))
                with sqlite3.connect(database) as db:
                    db.execute('CREATE TABLE replacement_marker (value TEXT)')
                manifest['sqlite_sha256'] = hashlib.sha256(database.read_bytes()).hexdigest()
                manifest_path.write_text(json.dumps(manifest))
                layered.revalidate(acc)
                self.assertEqual(acc.item_rows['o1', 'c1']['conclusion_code'], 'not_checked')
                self.assertEqual(acc.item_rows['o1', 'c2']['adoption_status'], 'adopted')
                del acc.item_rows['o1', 'c1']
                self.assertEqual(self.submit(acc, response)['conclusion_code'], 'not_checked')
                validate_saved(saved)
                self.assertEqual(saved['items'][0]['adoption_status'], 'adopted')

    def test_partial_label_sections_are_explained_in_the_model_request_and_workspace(self):
        from tests.unit.test_reference_data_tools import label_package
        from app.services.skill_result_view_service import workspace_packet_view

        with tempfile.TemporaryDirectory() as folder:
            path = label_package(Path(folder))
            with patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': str(path)}):
                self.build(['合成药片'], 'drug-label', ['用法用量', '禁忌'])
                self.p['coverage']['reference_lookups'] = self.coverage
                self.p['coverage']['reference_lookup_request_version'] = lookup.GAP_REQUEST_VERSION
                req, acc = self.page([('o1', 'c1'), ('o1', 'c2')])
                body = json.loads(req['messages'][1]['content'])
                first, other = body['targets'][0]['checks']
                self.assertEqual(first['reference_gaps'][0]['sections_missing'], ['禁忌'])
                self.assertNotIn('reference_gaps', other)
                self.assertEqual(self.gaps, [])
                report, _ = layered.report(self.s, acc.item_rows, acc.item_findings,
                                           metadata={'preparation_coverage': self.p['coverage']})
                view = workspace_packet_view({'output_object': report})
                note = view['preparation_coverage']['reference_lookups'][0]['identities'][0]
                self.assertIn('禁忌', note['notice'])
                self.assertTrue(note['review_entry']['href'])

    def test_freeze_rejects_invalid_declaration_per_aspect_and_old_preparation_is_local(self):
        for changes in (dict(field_bindings={'route': 'kind'}), dict(field_bindings={'name': 'unknown'}),
                        dict(sections=['不存在的章节'])):
            with self.subTest(changes=changes):
                invalid = with_lookup('drug-label', ['用法用量'])
                invalid['skill_config']['material_plan']['fact_preparation']['reference_lookups'][0].update(changes)
                with self.assertRaisesRegex(ValueError, '检查1'):
                    frozen(invalid)
        rows = self.build(['静脉输液'], CHARGES.key, ['限价'])
        bad = dict(self.f['fact_preparation']['reference_lookups'][0], id='bad', adapter='drug-label',
                   field_bindings={'route': 'kind'}, sections=['不存在的章节'], check_ids=['c2'], standalone_check_ids=[])
        self.f['fact_preparation']['reference_lookups'].append(bad)
        host = SimpleNamespace(run_id='synthetic-run', item_input=SimpleNamespace(conn=None, context={'user_id': 'a'},
                                                                               registry=self.registry))
        materials, blocked, coverage = lookup.prepare(host, self.f, self.s,
                                                       {r['row_id']: r for r in rows}, lambda: None)
        self.assertEqual([m['check_ids'] for m in materials], [['c1']])
        self.assertEqual([gap['pair'] for gap in blocked], [['o1', 'c2']])
        self.assertEqual(coverage[1]['identities'][0]['reasons'], ['reference_lookup_declaration_invalid'])


@unittest.skipUnless(PACKAGE.exists(), 'installed label package required')
class LabelAdapterTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': str(PACKAGE)}))

    def test_bindings_come_from_the_source_asset_not_its_classification_sections(self):
        from app.services.reference_lookup_label import LabelAdapter
        adapter = LabelAdapter()
        self.assertEqual(adapter.bindings_for('MEDICATION'), {'name': 'drug_name', 'route': 'route'})
        self.assertIsNone(adapter.bindings_for('orders'))
        self.assertIn('用法用量', adapter.describe()['sections'])

    def test_same_ingredient_or_variant_levels_are_reported_not_delivered(self):
        from app.services.reference_lookup_label import LabelAdapter
        registry = HostReceiptRegistry(request_id='r', scope=SCOPE_SKILL_KB, run_id='r')
        registry.windowed_delivery = True
        ctx = SimpleNamespace(conn=None, run_id='r', user_id='u', registry=registry, checkpoint=lambda: None)
        fake = dict(results=[dict(provider='package', source_ref='x', content='文字', section_name='用法用量',
                                  locator=dict(level='ingredient'), match_level='仅成分一致')], reason_codes=[])
        with patch('app.services.tool_runtime.reference_data_tools.label_sections', return_value=fake):
            found = LabelAdapter().lookup(ctx, dict(name='某产品'), ['用法用量'])
        self.assertEqual(found['windows'], [])
        self.assertIn('同成分的其他产品', found['notice'])

    def test_hospital_catalogue_unavailable_still_falls_back_to_the_package(self):
        from app.services.reference_lookup_label import LabelAdapter
        registry = HostReceiptRegistry(request_id='r', scope=SCOPE_SKILL_KB, run_id='r')
        registry.windowed_delivery = True
        ctx = SimpleNamespace(conn=SimpleNamespace(execute=lambda *a: None), run_id='r', user_id='u',
                              registry=registry, checkpoint=lambda: None)

        class NoCatalogue:
            def __init__(self, *a, **k):
                pass

            def read_product(self, product, sections):
                return dict(results=[], matched_doc_ids=[], reason_codes=['label_catalog_scope_unavailable'], selection={})
        with patch('app.services.material_blocks.label_sections.LabelReader', NoCatalogue):
            found = LabelAdapter().lookup(ctx, dict(name='注射用奥美拉唑钠'), ['用法用量'])
        self.assertTrue(found['windows'])
        self.assertEqual(found['windows'][0]['provider'], 'package')


if __name__ == '__main__':
    unittest.main()


class StorageAndAuthoringTests(unittest.TestCase):
    def setUp(self):
        lookup.register(CHARGES)
        self.addCleanup(lookup.unregister, CHARGES.key)

    def test_shared_storage_keeps_lookup_materials_and_coverage_unchanged(self):
        # P2: packing passes per-object reference materials through without loss.
        from app.services import packet_shared_storage as storage
        material = dict(kind='reference', text='每组限价 10 元', source=dict(source_ref='w', start=0, end=8),
                        object_ids=['o1', 'o3'], check_ids=['c1'], reference_lookup=dict(id='l', section='限价'))
        self.assertEqual(storage._restore_materials(storage._pack_materials([material], [], {}), [], []), [material])
        packed = storage._pack_pair_materials([material], {})
        self.assertEqual(storage._restore_pair_materials(packed, [], []), [material])
        coverage = dict(reference_lookups=[dict(id='l', identities=[dict(object_ids=['o1'], state='found')])])
        self.assertEqual(storage._pack_coverage(coverage, {}), coverage)

    def bridge_checkpoint(self, standard_update):
        from backend.tests.unit.test_authoring_runtime_bridge import checkpoint
        cp = checkpoint('medication')
        rule = next(r for r in cp['core_rules'] if r['key'] == 'C3')
        for answer_key in ('core_answer', 'effective_answer'):
            for standard in rule[answer_key]['standards']:
                standard.update(deepcopy(standard_update))
        return cp

    def test_compile_binds_fields_from_the_selected_source_and_marks_standalone_checks(self):
        # P1.3: C3 declares adapter and sections; the Bridge's source fixes the bindings.
        from backend.tests.unit.test_authoring_runtime_bridge import FIX, confirmation
        from app.services import authoring_runtime_bridge as bridge
        from app.services.packet_fact_preparation import FactPreparation
        cp = self.bridge_checkpoint(dict(mode='package', package=dict(adapter=CHARGES.key, sections=['限价'])))
        compiled = bridge.compile_bridge(cp, confirmation(cp), FIX['capabilities'](), name='x')
        prep = compiled['candidate']['skill_spec']['material_plan']['fact_preparation']
        FactPreparation.model_validate(prep)
        [declared] = prep['reference_lookups']
        checks = [c['check_id'] for c in compiled['candidate']['skill_spec']['output_schema']['result_contract']['checks']]
        self.assertEqual((declared['adapter'], declared['field_bindings'], declared['sections']), (CHARGES.key, {'name': 'name'}, ['限价']))
        self.assertEqual(declared['check_ids'], checks)
        self.assertEqual(declared['standalone_check_ids'], checks)
        combined = self.bridge_checkpoint(dict(mode='combined', parts=['own', 'package'],
                                               package=dict(adapter=CHARGES.key, sections=['限价'])))
        prep = bridge.compile_bridge(combined, confirmation(combined), FIX['capabilities'](), name='x')[
            'candidate']['skill_spec']['material_plan']['fact_preparation']
        self.assertEqual(prep['reference_lookups'][0]['standalone_check_ids'], [])

    def test_compile_records_a_source_the_adapter_cannot_look_up(self):
        from backend.tests.unit.test_authoring_runtime_bridge import FIX, confirmation
        from app.services import authoring_runtime_bridge as bridge
        from app.services.authoring_form_service import AuthoringFormError
        from app.services.packet_fact_preparation import FactPreparation

        cp = self.bridge_checkpoint(dict(mode='package', package=dict(adapter=CHARGES.key, sections=['限价'])))
        with patch.object(CHARGES, 'bindings_for', return_value=None):
            spec = bridge.compile_bridge(cp, confirmation(cp), FIX['capabilities'](), name='x')['candidate']['skill_spec']
            prep = spec['material_plan']['fact_preparation']
            FactPreparation.model_validate(prep)
            [declared] = prep['reference_lookups']
            self.assertEqual((declared['matching_policy'], declared['field_bindings']), ('source_unbound/v1', {}))

            invalid = self.bridge_checkpoint(dict(mode='package', package=dict(adapter=CHARGES.key, sections=['不存在'])))
            with self.assertRaisesRegex(AuthoringFormError, 'bridge_reference_lookup_invalid'):
                bridge.compile_bridge(invalid, confirmation(invalid), FIX['capabilities'](), name='x')

    def test_light_answers_require_a_package_and_sections_and_never_suggest_one(self):
        from app.services import authoring_light as light
        from app.schemas.authoring_light import Basis
        state = dict(core_answers={'C1': dict(key='C1', aspects=[dict(id='a', label='方面甲')], advanced_question_ids=[]),
            'C3': dict(key='C3', standards=[dict(aspect_id='a', mode='package', parts=[], file_ids=[], method='按查到的章节判断', note='')],
                       advanced_question_ids=[])})
        self.assertIn('请为“方面甲”选择要查的数据包和章节。', [e['message'] for e in light.errors(state, 'C3', {})])
        state['core_answers']['C3']['standards'][0]['package'] = dict(adapter=CHARGES.key, sections=['限价'])
        self.assertEqual(light.errors(state, 'C3', {}), [])
        self.assertIn('查「收费目录」，取：限价。', light.render(state, 'C3', {}))
        # Earlier standards serialize exactly as before (hash stability).
        self.assertNotIn('package', Basis(aspect_id='a', mode='own', method='m').model_dump())
        text = '逐条核对限价'
        reply = dict(name='', suggestions=[dict(answer=dict(key='C3', standards=[dict(aspect_id='a1', mode='package',
            package=dict(adapter=CHARGES.key, sections=['限价']), method=text)]), quote=text, evidence={'standards.0.mode': text})])
        projected = light.project_draft(text, reply)
        self.assertTrue(all('package' not in s for s in projected['answers'][2]['standards']))


class HospitalFirstTests(unittest.TestCase):
    """Closure P1: a pure reference-lookup skill reads hospital-confirmed labels first."""

    def test_compiled_pure_lookup_version_declares_the_tool_that_freezes_the_hospital_catalogue(self):
        from backend.tests.unit.test_authoring_runtime_bridge import FIX, confirmation, checkpoint
        from app.services import authoring_runtime_bridge as bridge
        from app.services.material_blocks import label_catalog as cards
        from app.services.reference_lookup_label import LabelAdapter
        from app.services.tool_runtime.tool_authority import normalize_tool_runtime_tools
        cp = checkpoint('medication')
        rule = next(r for r in cp['core_rules'] if r['key'] == 'C3')
        for answer_key in ('core_answer', 'effective_answer'):
            for standard in rule[answer_key]['standards']:
                standard.update(mode='package', package=dict(adapter='drug-label', sections=['用法用量']))
        with patch.object(LabelAdapter, 'bindings_for', return_value={'name': 'name'}), \
                patch.object(LabelAdapter, 'describe', return_value=dict(label='合成数据包')):
            spec = bridge.compile_bridge(cp, confirmation(cp), FIX['capabilities'](), name='x')['candidate']['skill_spec']
        self.assertNotIn('classifications', spec['material_plan']['fact_preparation'])
        self.assertIn('read_drug_label', spec['tool_runtime_tools'])
        declared = normalize_tool_runtime_tools(spec['tool_runtime_tools'], runtime_mode='deep_agent',
            execution_protocol='tool_runtime_v1', input_schema=dict(fields=[dict(key='record', type='encounter')]))
        row = dict(execution_protocol='tool_runtime_v1', tool_runtime_tools_json=json.dumps(declared))
        with patch.object(cards, 'fetch_one', return_value=row):
            self.assertIsNotNone(cards.tool_declaration(None, dict(skill_version_id='v', skill_id='s')))

    def test_confirmed_hospital_label_is_delivered_before_the_package(self):
        from tests.unit.test_reference_data_tools import ConfirmedLabelToolTests
        from tests.unit.test_label_catalog import document
        from app.services.tool_runtime import reference_data_tools as tools
        args = dict(name='某药口服溶液', route='口服', spec='5mg', approval_number='国药准字H20250001', sections=['用法用量'])
        rows = {'o1': dict(row_id='o1', raw_fields=dict(name='某药口服溶液', route='口服', spec='5mg',
                                                       approval='国药准字H20250001'))}
        snap = dict(objects=[dict(object_id='o1', members=[dict(row_id='o1')])])
        declared = dict(id='l', adapter='drug-label', matching_policy='exact/v1', sections=['用法用量'], check_ids=['c1'],
                        standalone_check_ids=['c1'], field_bindings=dict(name='name', route='route', spec='spec',
                                                                         approval_number='approval'))
        harness = ConfirmedLabelToolTests()
        with harness.hospital([document(text='【用法用量】本院原文。')], args) as reader, \
                patch.object(tools, 'label_package', side_effect=AssertionError('hospital section needs no package')), \
                patch('app.services.reference_lookup_label.LabelAdapter.identity', return_value=dict(package_version='p')):
            reader.registry.windowed_delivery = True
            host = SimpleNamespace(run_id='run', item_input=SimpleNamespace(conn=reader.conn, context={'user_id': 'actor'},
                                                                           registry=reader.registry))
            materials, gaps, _ = lookup.prepare(host, dict(fact_preparation=dict(reference_lookups=[declared])), snap,
                                                rows, lambda: None)
        self.assertEqual(gaps, [])
        [material] = materials
        self.assertEqual((material['text'], material['reference_lookup']['provider']), ('【用法用量】本院原文。', 'hospital'))
        self.assertEqual(material['source']['channel'], 'confirmed_label')

    def test_missing_package_keeps_hospital_original_and_blocks_only_objects_needing_fallback(self):
        from tests.unit.test_reference_data_tools import ConfirmedLabelToolTests, label_package
        from tests.unit.test_label_catalog import document

        args = dict(name='某药口服溶液', sections=['用法用量'])
        rows = {'o1': row(1, name=args['name']), 'o2': row(2, name='无卡条目')}
        snap = dict(objects=[dict(object_id=key, members=[dict(row_id=key)]) for key in rows])
        declared = dict(id='l', adapter='drug-label', matching_policy='exact/v1', sections=args['sections'],
                        check_ids=['c1'], standalone_check_ids=['c1'], field_bindings={'name': 'name'})
        with tempfile.TemporaryDirectory() as root:
            corrupt = label_package(Path(root))
            (corrupt / 'labels.sqlite').write_bytes(b'invalid sqlite bytes')
            for package_path in ('', str(corrupt)):
                with self.subTest(package='corrupt' if package_path else 'missing'), \
                        ConfirmedLabelToolTests().hospital([document()], args) as reader, \
                        patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': package_path, 'CHECK_RUNNER_LABEL_PACKAGE': ''}):
                    reader.registry.windowed_delivery = True
                    context = SimpleNamespace(conn=reader.conn, context={'user_id': 'actor'}, registry=reader.registry)
                    host = SimpleNamespace(run_id='run', item_input=context)
                    materials, gaps, coverage = lookup.prepare(host, dict(fact_preparation=dict(reference_lookups=[declared])),
                                                               snap, rows, lambda: None)
                    self.assertIsNone(coverage[0]['package'])
                    self.assertEqual([m['object_ids'] for m in materials], [['o1']])
                    self.assertEqual([g['pair'] for g in gaps], [['o2', 'c1']])

    def test_ambiguous_hospital_candidates_are_excluded_from_saved_and_reader_coverage(self):
        from tests.unit.test_reference_data_tools import ConfirmedLabelToolTests
        from tests.unit.test_label_catalog import document
        from app.services.skill_result_view_service import result_reader_view

        args = dict(name='某药口服溶液', sections=['用法用量'])
        rows = {'o1': row(1, name=args['name'])}
        v = with_lookup('drug-label', args['sections'])
        snap = snapshot(list(rows.values()), v)
        docs = [document('private-candidate-id'), document('another-private-id', manufacturer='另一厂')]
        with ConfirmedLabelToolTests().hospital(docs, args) as reader, \
                patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': str(PACKAGE)}):
            reader.registry.windowed_delivery = True
            host = SimpleNamespace(run_id='run', item_input=SimpleNamespace(conn=reader.conn, context={'user_id': 'actor'},
                                                                           registry=reader.registry))
            _, _, coverage = lookup.prepare(host, frozen(v), snap, rows, lambda: None)
        report, _ = layered.report(snap, {}, {}, metadata={'preparation_coverage': {'reference_lookups': coverage}})
        self.assertIn('needs_product_confirmation', coverage[0]['identities'][0]['reasons'])
        self.assertNotIn('private-candidate-id', json.dumps(report))
        legacy = deepcopy(report)
        legacy['preparation_coverage']['reference_lookups'][0]['identities'][0]['selection'] = {
            'candidates': [dict(doc_id='private-candidate-id', source_snapshot='private-snapshot')]}
        self.assertNotIn('private-candidate-id', json.dumps(result_reader_view(legacy, role='member')))


class ExportLabelTests(unittest.TestCase):
    def test_export_names_the_package_entry_and_section(self):
        from app.services.check_items_batch_report import _evidence_labels
        item = dict(basis=[dict(role='reference_original', document_name='x', reference_lookup=dict(
            adapter='a', title='收费目录 · 静脉输液', section='限价'), quote='q', wire_ref='E0002')])
        self.assertEqual(_evidence_labels(item, {})['E0002'], '收费目录 · 静脉输液 · 限价')


class WorkspaceEntryTests(unittest.TestCase):
    """The new authoring assistant's checking workspace (walkthrough C2 entry)."""

    def setUp(self):
        lookup.register(CHARGES)
        self.addCleanup(lookup.unregister, CHARGES.key)

    def test_save_requirements_accepts_a_package_standard_and_the_view_offers_available_packages(self):
        from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
        from app.services import authoring_light as light, authoring_workspace_checking as checking
        original = '逐条核对收费项目是否超过限价。'
        form = AuthoringFormInput(name='收费核对', processing='encounter',
                                  authoring_entry=AuthoringEntry(original_text=original, route='encounter'))
        answers = {**deepcopy(light.DEFAULTS)}
        answers['C1']['aspects'] = [dict(id='aspect', label='收费项目是否超过限价')]
        answers['C2'].update(range='收费明细', unit='每条原始记录分别判断')
        defaults = light.record_defaults(dict(core_answers=answers))
        answers.update({k: defaults[k] for k in ('C4', 'C5', 'C6', 'C7', 'C8', 'C9', 'C10')})
        answers['C3']['standards'] = [dict(aspect_id='aspect', mode='package', parts=[], file_ids=[], note='',
            method='超过查到的限价算问题', package=dict(adapter=CHARGES.key, sections=['限价']))]
        ws = dict(current=None, root_id='root', adapter_draft=dict(base=None))
        payload = dict(answers=list(answers.values()), confirmed=list(light.ORDER), independent=True, display_accepted=True)
        checking.perform_action(object(), dict(form_json=form.model_dump()), ws, 'save_requirements', payload,
                                base=None, request_id='r', user_id='author', is_admin=False)
        draft = ws['adapter_draft']
        self.assertFalse(any(draft['errors'].values()), draft['errors'])
        c3 = next(r for r in draft['checkpoint']['core_rules'] if r['key'] == 'C3')
        self.assertEqual(c3['effective_answer']['standards'][0]['package'], dict(adapter=CHARGES.key, sections=['限价']))
        self.assertIn('查「收费目录」，取：限价。', c3['adopted_text'])
        with patch('app.services.authoring_runtime_bridge.load_capabilities', side_effect=ValueError('no live sources')):
            try:
                view = checking.project_workspace(object(), dict(form_json=form.model_dump()), ws, user_id='author', is_admin=False)
            except ValueError:
                draft.pop('checkpoint')
                view = checking.project_workspace(object(), dict(form_json=form.model_dump()), ws, user_id='author', is_admin=False)
        self.assertIn(CHARGES.key, [p['key'] for p in view['reference_packages']])


class RestrictedReaderTests(unittest.TestCase):
    """A restricted original is hidden only from a viewer who cannot read it now."""

    ITEM = dict(object_id='o1', check_id='c1', adoption_status='adopted', reason='剂量与标准不符。',
                recommendation='核对剂量。', basis=[dict(role='reference', quote='一次1片', reference_lookup=dict(
                    id='lookup-1', provider='hospital', level_text='本院已确认说明书', section='用法用量',
                    review_entry=dict(label='查看原文', href='/library?file_id=f1&reference_source=1')))])

    def project(self, readable):
        with patch('app.api.reference_source_access.get_file_or_raise', return_value={'file_id': 'f1', 'doc_id': 'd1'}), \
                patch('app.api.reference_source_access.resolve_readable_doc_ids',
                      return_value=['d1'] if readable else []) as access:
            with lookup.reference_viewer(object(), user_id='author', is_admin=False):
                item = lookup.reader_item(deepcopy(self.ITEM))
        access.assert_called_once_with(unittest.mock.ANY, user_id='author', is_admin=False, requested_doc_ids=['d1'])
        return item

    def test_author_who_can_read_the_card_sees_reason_and_quote(self):
        item = self.project(True)
        self.assertEqual(item['reason'], '剂量与标准不符。')
        self.assertEqual(item['basis'][0]['quote'], '一次1片')

    def test_viewer_without_access_or_without_viewer_context_stays_redacted(self):
        self.assertEqual(self.project(False)['basis'][0]['quote'], '')
        anonymous = lookup.reader_item(deepcopy(self.ITEM))
        self.assertIn('受限资料', anonymous['reason'])
        self.assertEqual(anonymous['basis'][0]['quote'], '')
