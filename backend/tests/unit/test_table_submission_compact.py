"""Compact wire inputs use the same delivered-original and persisted contracts."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services.table_submission_codec import source_refs, expand_submission, cell_locators
from app.services.check_items_contract import COLUMNS, digest, item_prompt
from app.services.tool_runtime.table_rows_tool import builder
from app.services import per_check_packet_service as packets
from tests.unit import test_table_check_items as fixtures
from tests.unit import test_per_check_packet_executor as packet_fixtures


class CompactTableTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.TableItems()
        self.fx.setUp()

    def compact(self, basis=None):
        row = self.fx.row(basis=basis if basis is not None else [dict(cell_ref='c1')])
        del row['cells']['object_id']
        return dict(start_row=0, rows=[row])

    def test_omitted_identity_and_columns_match_explicit_persisted_report(self):
        old = self.fx.row(basis=[dict(source_ref=self.fx.refs[0], quote='合成药A')])
        self.fx.append([old])
        expected = self.fx.finish()['output_object']
        self.fx.setUp()
        args = self.compact()
        receipt = self.fx.acc.append(args)
        self.assertTrue(receipt['ok'])
        self.assertNotIn('columns', args)
        self.assertNotIn('object_id', args['rows'][0]['cells'])
        actual = self.fx.finish()['output_object']
        # Cell identity is new display metadata; accepted judgement and evidence are unchanged.
        projected = deepcopy(actual)
        for basis in [projected['items'][0]['basis'][0], projected['evidence_floor']['findings'][0]['basis'][0]]:
            self.assertEqual(basis.pop('cell_ref'), 'c1')
            self.assertEqual(basis['column_name'], '药品')
            basis['column_name'] = '对象原文'
        self.assertEqual(projected, expected)
        self.assertEqual(actual['items'][0]['basis'][0]['quote'], '合成药A')

    def test_cell_column_and_coordinate_expand_to_full_cell(self):
        for locator in ('c1', dict(row=2, column='药品')):
            expanded = expand_submission(self.compact([dict(cell_ref=locator)]),
                registry=self.fx.registry, object_ids=['one'], frozen_object=self.fx.obj, columns=COLUMNS)
            self.assertTrue(expanded['rows'][0]['basis'] == [dict(source_ref=self.fx.refs[0], quote='合成药A')])
        self.fx.obj['rows'][1]['fields'].pop('药品')
        expanded = expand_submission(self.compact([dict(cell_ref='药品')]),
            registry=self.fx.registry, object_ids=['one'], frozen_object=self.fx.obj, columns=COLUMNS)
        self.assertEqual(expanded['rows'][0]['basis'][0]['quote'], '合成药A')

    def test_cell_display_metadata_is_host_owned_and_only_attached_after_acceptance(self):
        self.fx.acc.append(self.compact([dict(cell_ref={'row': 2, 'column': '药品'})]))
        basis = self.fx.acc.item_rows['one', 'c0']['basis'][0]
        self.assertEqual(basis['cell_ref'], {'row': 2, 'column': '药品'})
        self.assertEqual(basis['column_name'], '药品')
        self.assertEqual(basis['fields'], self.fx.obj['rows'][0]['fields'])
        self.fx.setUp()
        window = self.fx.registry.delivery_windows[self.fx.refs[0]]
        window.update(actually_sent=False, sent_ranges=[])
        self.fx.acc.append(self.compact([dict(cell_ref='c1')]))
        self.assertEqual(self.fx.acc.item_rows['one', 'c0']['basis'], [])

    def test_unknown_ambiguous_or_conflicting_cell_is_rejected(self):
        for claim in (dict(cell_ref='不存在'), dict(cell_ref='药品'), dict(cell_ref='c1', quote='篡改'),
                      dict(cell_ref='c1', source_ref='foreign'), dict(cell_ref='c1', page_no=1),
                      dict(cell_ref=None), dict(cell_ref={'row': 2}), dict(cell_ref='c999')):
            with self.subTest(claim=claim):
                self.fx.setUp()
                rows = [self.fx.row(basis=[deepcopy(claim), dict(cell_ref='c2')]),
                        self.fx.row('c1', basis=[dict(cell_ref='c3')]), self.fx.row('c2')]
                original_rows = deepcopy(rows)
                receipt = self.fx.append(rows)
                self.assertTrue(receipt['ok'])
                self.assertEqual(receipt['saved_rows'], 3)
                self.assertEqual(len(receipt['accepted_pairs']), 3)
                self.assertEqual(receipt['rejected_rows'], [])
                self.assertEqual(rows, original_rows)
                item = self.fx.acc.item_rows['one', 'c0']
                self.assertEqual(item['conclusion_code'], 'manual_required')
                self.assertEqual(item['gap_reasons'], ['citation_rejected'])
                self.assertEqual([b['quote'] for b in item['basis']], ['10mg'])
                self.assertEqual(item['rejected_citations'], [dict(
                    index=0, code='invalid_basis_claim', claim=claim, role=None)])
                corrections = receipt['correction_rows']
                self.assertEqual([c['check_id'] for c in corrections], ['c0'])
                self.assertEqual(corrections[0]['gaps'][0]['rejected_citations'][0]['claim'], claim)
                report = self.fx.finish()['output_object']
                self.assertEqual([i['conclusion_code'] for i in report['items']],
                                 ['manual_required', 'no_concern', 'no_concern'])
                self.assertEqual(report['completion']['resolved_pairs'], 2)

    def test_bad_cell_without_other_basis_uses_existing_floor_and_correction(self):
        receipt = self.fx.append([self.fx.row(basis=[dict(cell_ref='c999')]), self.fx.row('c1')])
        self.assertTrue(receipt['ok'])
        item = self.fx.acc.item_rows['one', 'c0']
        self.assertEqual(item['basis'], [])
        self.assertEqual(set(item['gap_reasons']), {'object_original_basis_missing', 'citation_rejected'})
        correction = self.fx.append([self.fx.row(basis=[dict(cell_ref='c1')])])
        self.assertTrue(correction['ok'])
        self.assertEqual(correction['saved_rows'], 2)
        self.assertEqual(correction['correction_rows'], [])
        item = self.fx.acc.item_rows['one', 'c0']
        self.assertEqual(item['conclusion_code'], 'no_concern')
        self.assertEqual(item['rejected_citations'], [])
        self.assertEqual(item['submission_correction']['attempts'], 1)
        self.assertEqual(self.fx.acc.item_rows['one', 'c1']['conclusion_code'], 'no_concern')

    def test_unavailable_or_ambiguous_original_only_rejects_that_basis(self):
        for kind in ('missing', 'duplicate', 'empty_cell'):
            with self.subTest(kind=kind):
                obj = fixtures.obj()
                if kind == 'empty_cell':
                    obj['rows'][0]['fields']['药品'] = None
                with patch.object(fixtures, 'obj', return_value=obj):
                    self.fx.setUp()
                if kind == 'missing':
                    self.fx.registry.delivery_windows.pop(self.fx.refs[0])
                elif kind == 'duplicate':
                    registry = self.fx.registry
                    window = registry.delivery_windows[self.fx.refs[0]]
                    ref = 'duplicate'
                    registry.prepare_window(ref, start=0, end=window['end'], text=window['text'],
                        source=dict(window['source'], source_ref=ref, unit_id=ref))
                result = self.fx.append([self.fx.row(basis=[dict(cell_ref='c1')]),
                                         self.fx.row('c1', basis=[dict(cell_ref='c3')])])
                self.assertTrue(result['ok'])
                self.assertEqual(result['saved_rows'], 2)
                self.assertEqual(len(self.fx.acc.item_rows['one', 'c0']['rejected_citations']), 1)
                self.assertEqual(self.fx.acc.item_rows['one', 'c1']['conclusion_code'], 'no_concern')

    def test_model_cell_values_preserve_locators_and_original_delivery(self):
        body = json.loads(self.fx.message['content'])
        self.assertEqual(body['cell_refs'], [
            dict(cell_ref='c1', row=2, column='药品', value='合成药A'),
            dict(cell_ref='c2', row=2, column='剂量', value='10mg'),
            dict(cell_ref='c3', row=3, column='药品', value='合成药B'),
            dict(cell_ref='c4', row=3, column='剂量', value='20mg')])
        for original, window in zip(body['table_originals'], self.fx.registry.delivery_windows.values()):
            self.assertEqual(original, dict(source=window['source'], text=window['text']))
            self.assertEqual(window['sent_ranges'], [[0, len(original['text'])]])
        self.fx.obj['rows'][0]['fields'] = {'数值': 0, '空值': None}
        self.assertEqual([c['value'] for c in cell_locators(self.fx.obj)][:2], ['0', ''])

    def test_table_prompt_and_tool_default_to_cell_refs_including_local_rules(self):
        for local_rules in (False, True):
            with self.subTest(local_rules=local_rules):
                contract = deepcopy(self.fx.acc.item_contract)
                if local_rules:
                    contract['local_rules'] = [dict(rule_id='synthetic')]
                description = builder(contract).schema['function']['parameters']['properties']['rows']['items']['properties']['basis']['description']
                for text in (item_prompt(contract), description):
                    self.assertIn('对象原文一律用 cell_ref：{"cell_ref":"c编号"}', text)
                    self.assertIn('不手抄原文，不拼接多个单元格；一个单元格一条basis', text)
                    self.assertIn('资料原文仍用返回编号+逐字quote', text)
                    self.assertNotIn('仍可source_ref+quote', text)

    def test_record_prompt_and_tool_keep_source_ref_quote_contract(self):
        from app.services.check_items_contract import declaration
        from tests.unit.test_check_items_contract import version
        for local_rules in (False, True):
            with self.subTest(local_rules=local_rules):
                contract = declaration(version())
                if local_rules:
                    contract['local_rules'] = [dict(rule_id='synthetic')]
                self.assertIn('仍可source_ref+quote', item_prompt(contract))
                description = builder(contract).schema['function']['parameters']['properties']['rows']['items']['properties']['basis']['description']
                self.assertIn('source_ref+', description)
                self.assertNotIn('对象原文一律用 cell_ref', description)

    def test_cell_cannot_authorize_unsent_or_changed_input(self):
        w = self.fx.registry.delivery_windows[self.fx.refs[0]]
        w.update(actually_sent=False, sent_ranges=[])
        self.assertTrue(self.fx.acc.append(self.compact())['ok'])
        item = self.fx.acc.item_rows['one', 'c0']
        self.assertEqual(item['conclusion_code'], 'manual_required')
        self.assertIn('citation_rejected', item['gap_reasons'])

    def test_multi_object_omission_is_rejected_without_guessing(self):
        acc = self.fx.acc
        acc.item_snapshot['object_ids'].append('two')
        acc.item_snapshot['objects'].append(dict(acc.item_snapshot['objects'][0], object_id='two'))
        acc.item_snapshot.pop('snapshot_hash')
        acc.item_snapshot['snapshot_hash'] = digest(acc.item_snapshot)
        result = acc.append(self.compact([self.fx.claim()]))
        self.assertTrue(result['rejected_rows'])
        self.assertFalse(acc.item_rows)

    def test_short_alias_same_source_stable_and_original_persisted(self):
        payload = dict(ok=True, results=[dict(source_ref=self.fx.refs[0], content='合成药A')])
        projected = source_refs(payload, self.fx.registry, compact=True)
        alias = projected['results'][0]['source_ref']
        self.assertLess(len(alias), 24)
        self.assertTrue(source_refs(payload, self.fx.registry, compact=True) == projected)
        self.assertTrue(payload['results'][0]['source_ref'] == self.fx.refs[0])
        self.fx.acc.append(self.compact([dict(source_ref=alias, quote='合成药A')]))
        item = self.fx.finish()['output_object']['items'][0]
        self.assertEqual(item['conclusion_code'], 'no_concern')
        self.assertTrue(item['basis'][0]['source_ref'] == self.fx.refs[0])

    def test_forged_and_foreign_run_alias_fail_even_when_local_ordinal_exists(self):
        real = fixtures.TableRowAccumulator
        with patch.object(fixtures, 'TableRowAccumulator', lambda **kw: real(**dict(kw, run_id='other-run'))):
            foreign = fixtures.TableItems(); foreign.setUp()
        self.assertNotEqual(foreign.refs[0], self.fx.refs[0])
        alias = source_refs(dict(source_ref=foreign.refs[0]), foreign.registry, compact=True)['source_ref']
        for bad in ('r_forged', alias):
            self.fx.setUp()
            source_refs(dict(source_ref=self.fx.refs[0]), self.fx.registry, compact=True)
            self.fx.acc.append(self.compact([dict(source_ref=bad, quote='合成药A')]))
            item = self.fx.acc.item_rows['one', 'c0']
            self.assertEqual(item['conclusion_code'], 'manual_required')
            self.assertEqual(item['basis'], [])

    def test_same_original_gets_same_alias_in_every_packet_registry(self):
        other = fixtures.TableItems(); other.setUp()
        first = source_refs(dict(source_ref=self.fx.refs[0]), self.fx.registry, compact=True)
        second = source_refs(dict(source_ref=other.refs[0]), other.registry, compact=True)
        self.assertEqual(first, second)

    def test_prefixed_delivered_original_is_verified_and_persisted(self):
        ref = self.fx.refs[0]
        self.fx.acc.append(self.compact([dict(source_ref='r_' + ref, quote='合成药A')]))
        item = self.fx.acc.item_rows['one', 'c0']
        self.assertEqual(item['conclusion_code'], 'no_concern')
        self.assertTrue(item['basis'][0]['source_ref'] == ref)

    def test_prefixed_40_hex_original_passes_verbatim_validator(self):
        from app.services.check_items_contract import resolve_item_basis
        ref = 'a' * 40
        registry = self.fx.registry
        window = registry.delivery_windows[self.fx.refs[0]]
        registry.prepare_window(ref, start=window['start'], end=window['end'], text=window['text'],
                                source=dict(window['source'], source_ref=ref, unit_id=ref))
        registry.return_window(ref)
        registry.send_window(ref, window['start'], window['text'])
        claims = source_refs([dict(source_ref='r_' + ref, quote='合成药A')], registry)
        accepted, rejected = resolve_item_basis(claims, registry=registry, run_id='run',
            context=dict(table_ref=window['source']['table_ref']), conn=None, delivery=self.fx.acc.item_input.delivery)
        self.assertEqual(len(accepted), 1)
        self.assertFalse(rejected)
        self.assertTrue(accepted[0]['source_ref'] == ref)
        self.assertEqual(accepted[0]['quote'], '合成药A')

    def test_prefixed_original_does_not_bypass_delivery_or_quote_checks(self):
        for kind in ('unknown', 'unsent', 'wrong_quote'):
            with self.subTest(kind=kind):
                self.fx.setUp()
                ref, quote = self.fx.refs[0], '合成药A'
                if kind == 'unknown':
                    ref = 'f' * 40
                elif kind == 'unsent':
                    self.fx.registry.delivery_windows[ref].update(actually_sent=False, sent_ranges=[])
                else:
                    quote = '篡改原文'
                self.fx.acc.append(self.compact([dict(source_ref='r_' + ref, quote=quote)]))
                item = self.fx.acc.item_rows['one', 'c0']
                self.assertEqual(item['conclusion_code'], 'manual_required')
                self.assertEqual(item['basis'], [])

    def test_compact_projection_hides_repeated_original_identifiers(self):
        ref = self.fx.refs[0]
        payload = dict(source_ref=ref, unit_id=ref, source_chunk_id='read-locator',
                       nested=dict(source_ref=ref, chunk_id='chunk-locator'), content='原文')
        view = source_refs(payload, self.fx.registry, compact=True)
        self.assertNotIn(ref, json.dumps(view))
        self.assertEqual(view['unit_id'], view['source_ref'])
        self.assertEqual(view['source_chunk_id'], 'read-locator')
        self.assertEqual(view['nested']['chunk_id'], 'chunk-locator')
        self.assertTrue(payload['unit_id'] == ref)

    def test_alias_transport_only_marks_exact_sent_prefix(self):
        ref = self.fx.refs[0]
        window = self.fx.registry.delivery_windows[ref]
        window.update(actually_sent=False, sent_ranges=[])
        payload = dict(results=[dict(source_ref=ref, content=window['text'][:3])])
        payload = source_refs(payload, self.fx.registry, compact=True)
        self.fx.acc.item_input.delivery.input_sent([dict(role='tool',content=json.dumps(payload))])
        self.assertTrue(window['sent_ranges'] == [[0, 3]])
        self.fx.acc.append(self.compact())
        self.assertEqual(self.fx.acc.item_rows['one', 'c0']['conclusion_code'], 'manual_required')

    def test_legacy_verbatim_and_idempotent_compact_retry(self):
        self.assertTrue(self.fx.append([self.fx.row()])['ok'])
        self.fx.setUp()
        args = self.compact()
        self.assertTrue(self.fx.acc.append(args)['ok'])
        self.assertTrue(self.fx.acc.append(args)['already_saved'])
        explicit = dict(columns=COLUMNS, start_row=0, rows=[self.fx.row(basis=[dict(source_ref=self.fx.refs[0], quote='合成药A')])])
        self.assertTrue(self.fx.acc.append(explicit)['already_saved'])

    def test_reference_alias_is_checked_and_sealed_as_original(self):
        ref = 'kb_' + 'a' * 64
        text = '合成规范：对象不得重复'
        registry = self.fx.registry
        registry.prepare_window(ref, start=0, end=len(text), text=text, source=dict(
            source_ref=ref, source_role='reference', source_kind='reference', origin_run_id='run',
            runtime_owner='tool_runtime', document_id='doc', document_name='规范', page_no=1))
        payload = dict(ok=True, results=[dict(source_ref=ref, content=text, page_no=1, doc_title='规范')])
        self.fx.acc.returned('read_skill_kb_section', payload)
        view = source_refs(payload, registry, compact=True)
        self.fx.budget.input_sent([dict(role='tool', content=json.dumps(view))])
        alias = view['results'][0]['source_ref']
        row = self.fx.row(code='issue', basis=[dict(cell_ref='c1'), dict(source_ref=alias, quote=text, page_no=1)])
        del row['cells']['object_id']
        from app.services.check_items_contract import authorize_source
        def auth(source, *args, **kwargs):
            return None if source['source_kind'] == 'reference' else authorize_source(source, *args, **kwargs)
        with patch('app.services.check_items_contract.authorize_source', side_effect=auth):
            self.assertTrue(self.fx.acc.append(dict(start_row=0, rows=[row]))['ok'])
            report = self.fx.finish()['output_object']
        item = report['items'][0]
        self.assertEqual(item['conclusion_code'], 'issue')
        self.assertEqual(item['basis'][1]['source_ref'], ref)
        self.assertEqual(item['basis'][1]['quote'], text)
        self.assertNotIn(alias, json.dumps(report))

    def test_fixed_columns_are_filled_for_document_accumulator(self):
        from app.services.structured_table_result_service import TableRowAccumulator
        acc = TableRowAccumulator()
        acc.expected_columns = ['内容']
        receipt = acc.append(dict(start_row=0, rows=[dict(cells={'内容':'合成内容'}, basis=[])]))
        self.assertTrue(receipt['ok'])
        self.assertTrue(acc.table['columns'] == ['内容'])
        unknown = TableRowAccumulator()
        self.assertFalse(unknown.append(dict(start_row=0, rows=[]))['ok'])

    def test_model_view_and_schema_use_compact_contract(self):
        schema = builder(self.fx.acc.item_contract).schema['function']['parameters']
        self.assertNotIn('columns', schema['required'])
        self.assertNotIn('object_id', schema['properties']['rows']['items']['properties']['cells']['required'])
        self.assertIn('page_no', schema['properties']['rows']['items']['properties']['basis']['items']['properties'])
        from app.services.deep_agent_tool_runtime_service import _model_tool_payload
        tools = SimpleNamespace(spec_table={}, dispatch_context=SimpleNamespace(table_row_accumulator=self.fx.acc))
        payload = dict(ok=True, results=[dict(source_ref=self.fx.refs[0], content='原文')])
        view = _model_tool_payload(tools, 'search_skill_kb', payload)
        self.assertTrue(view['results'][0]['source_ref'] != self.fx.refs[0])
        self.assertNotIn(self.fx.refs[0], json.dumps(view))


class CompactPacketTests(unittest.TestCase):
    def test_packet_parse_fills_identity_and_columns_with_legacy_compatibility(self):
        resource = packet_fixtures.PacketExecutorTests().resource()
        args = packets.example_submission(resource)
        del args['columns']
        del args['rows'][0]['cells']['object_id']
        args['rows'][0]['basis'] = [dict(cell_ref='c1')]
        response = dict(tool_calls=[dict(function=dict(name='append_table_rows', arguments=json.dumps(args)))])
        parsed = packets.parse(response, resource)
        self.assertTrue(parsed['columns'] == COLUMNS)
        self.assertEqual(parsed['rows'][0]['cells']['object_id'], 'o')
        schema = packets.submission_tool(resource)['function']['parameters']
        self.assertNotIn('columns', schema['required'])
        self.assertNotIn('object_id', schema['properties']['rows']['items']['properties']['cells']['required'])

    def test_packet_message_alias_delivery_and_normalization(self):
        fx = fixtures.TableItems(); fx.setUp()
        resource = packet_fixtures.PacketExecutorTests().resource()
        resource['input']['originals'] = json.loads(fx.message['content'])['table_originals']
        request = packets.messages(resource, registry=fx.registry, frozen_object=fx.obj)
        body = json.loads(request[1]['content'])
        self.assertTrue(body['originals'][0]['source']['source_ref'] != fx.refs[0])
        self.assertTrue(all(ref not in json.dumps(body) for ref in fx.refs), 'long original ID exposed to model')
        self.assertEqual(body['cell_refs'][0]['cell_ref'], 'c1')
        self.assertTrue(source_refs(body, fx.registry)['originals'] == resource['input']['originals'])

    def test_packet_seal_equals_legacy_with_actual_alias_transport(self):
        fx = fixtures.TableItems(); fx.setUp()
        resource = packet_fixtures.PacketExecutorTests().resource()
        resource['object'] = deepcopy(fx.acc.item_snapshot['objects'][0])
        resource['check'] = deepcopy(fx.acc.item_snapshot['checks'][0])
        resource['input']['originals'] = json.loads(fx.message['content'])['table_originals']
        from app.services.per_check_packet_input import staged_registry
        windows = fx.registry.export_delivery_windows()
        resource['input']['windows'] = staged_registry('run', windows['windows']).export_delivery_windows()
        sealed = []
        for compact in (False, True):
            acc = packets.accumulator_for(None, fx.acc, fx.acc.item_snapshot, resource, None)
            acc.item_revalidate = lambda: None
            request = packets.messages(resource, registry=acc.registry, frozen_object=acc.item_input.frozen_object)
            acc.item_input.delivery.input_sent(request)
            ref = json.loads(request[1]['content'])['originals'][0]['source']['source_ref']
            row = fx.row(basis=[dict(source_ref=fx.refs[0], quote='合成药A')])
            args = dict(columns=COLUMNS, start_row=0, rows=[row])
            if compact:
                del args['columns']
                del row['cells']['object_id']
                row['basis'] = [dict(cell_ref='c1', source_ref=ref)]
            response = dict(tool_calls=[dict(function=dict(name='append_table_rows', arguments=json.dumps(args)))])
            self.assertTrue(acc._append_items(packets.parse(response, resource))['ok'])
            self.assertEqual(acc.item_rows['one', 'c0']['conclusion_code'], 'no_concern')
            item = dict(parent_run_id='run', item_key='packet', attempt=1)
            sealed.append(packets.seal_packet(item, resource, acc, 'technical_complete'))
        from app.services.common_result_exit_service import verify_submission
        for saved in sealed:
            self.assertTrue(verify_submission(saved['submission'], run_id='run',
                version_id=resource['identity']['version_id'], original_input=packets.packet_seal_input(item, resource), check_input=True))
        # Signatures differ because metadata is sealed too; compare every payload field
        # after removing just the two new display fields on each accepted basis.
        compact = deepcopy(sealed[1]['submission']['output_object'])
        for basis in [compact['items'][0]['basis'][0], compact['findings'][0]['basis'][0]]:
            self.assertEqual(basis.pop('cell_ref'), 'c1')
            self.assertEqual(basis['column_name'], '药品')
            basis['column_name'] = '对象原文'
        self.assertEqual(compact, sealed[0]['submission']['output_object'])
        self.assertEqual(sealed[0]['delivery'], sealed[1]['delivery'])
