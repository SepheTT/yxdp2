"""Synthetic basis delivery, frozen declarations and host retrieval wiring."""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
from dataclasses import asdict
import json
import os
import unittest
import uuid
from unittest.mock import Mock, patch

from app.services.check_runner import basis, contract
from app.services.check_runner.model import BasisItem, CheckItem, Group, ToolSpec, Unit
from app.services.check_runner.tools import REGISTRY
from app.services.general_task_service import build_skill_version_snapshot
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.material_blocks import label_catalog


def version(tools=None):
    return dict(runtime_mode='deep_agent', execution_protocol='tool_runtime_v1', evidence_required=True,
        skill_config_json=dict(check_runner={'version': 1}), input_schema_json={'fields': []},
        output_schema_json=dict(result_contract=dict(schema_version='check_runner/v1', kind='check_runner_report',
            scopes=[dict(scope_id='s1', text='所有条目', mode='each')],
            checks=[dict(check_id='c1', label='检查一', instruction='核对名称', source_quote='核对名称',
                         scope_id='s1', tools=tools or [])])))


def result(ref='ref1', text='依据正文'):
    return dict(title='资料一〔来源已确认〕', section='章节一', page_no=2, text=text,
                source_ref=ref, locator=dict(provider='fixture', level='exact', document_id='d1'))


class CollectTests(unittest.TestCase):
    def setUp(self):
        self.units = [Unit('u1', 'g1', '条目一', {'自定列': '名称一', '空列': '  ', '数值列': 0}, {}),
                      Unit('u2', 'g1', '条目二', {'自定列': '名称二'}, {})]
        self.groups = [Group('g1', '组1', ('u1', 'u2'))]
        self.checks = [CheckItem('c1', '检查一', '核对', 's1'), CheckItem('c2', '检查二', '核对', 's1')]

    def collect(self, **kwargs):
        args = dict(targets=[('c1', 'u1')], units=self.units, groups=self.groups,
                    check_items=self.checks, tool_bindings={}, tool_options={}, providers={},
                    kb_search=Mock(return_value=[]))
        args.update(kwargs)
        return basis.collect(**args)

    def test_query_uses_check_and_instruction_top_four_and_group_text(self):
        search = Mock(side_effect=[[result()], [], [result('ref2')], []])
        rows, gaps = self.collect(targets=[('c1', 'u1'), ('c2', 'g1')], kb_search=search)
        self.assertEqual(search.call_args_list, [unittest.mock.call('检查一 条目一', 4),
                                               unittest.mock.call('核对 条目一', 4),
                                               unittest.mock.call('检查二 条目一 条目二', 4),
                                               unittest.mock.call('核对 条目一 条目二', 4)])
        self.assertEqual([r.basis_id for r in rows], ['b1', 'b2'])
        self.assertTrue(all(isinstance(row, BasisItem) for row in rows))
        self.assertEqual(asdict(rows[0]), dict(basis_id='b1', kind='guideline', **result()))
        self.assertEqual(gaps, dict(module_missing={}, no_guideline=[], truncated=[], ref_followed=0, ref_added=0))

    def test_deduplicates_across_targets_checks_and_modules_with_continuous_ids(self):
        self.checks[0] = CheckItem('c1', '检查一', '核对', 's1', ('drug_label',))
        provider = Mock(return_value=dict(results=[result(), result('ref2')], reason_codes=[]))
        rows, gaps = self.collect(targets=[('c1', 'u1'), ('c2', 'u2')],
            kb_search=Mock(return_value=[result()]), providers={'drug_label': provider})
        self.assertEqual([r.basis_id for r in rows], ['b1', 'b2'])
        self.assertEqual([r.source_ref for r in rows], ['ref1', 'ref2'])
        self.assertEqual([r.kind for r in rows], ['guideline', 'label'])
        self.assertEqual(asdict(rows[1]), dict(basis_id='b2', kind='label', **result('ref2')))
        self.assertEqual(gaps['module_missing'], {})

    def test_no_enabled_module_and_group_targets_never_call_provider(self):
        provider = Mock(side_effect=AssertionError('unexpected provider call'))
        self.collect(providers={'drug_label': provider})
        self.checks[0] = CheckItem('c1', '检查一', '核对', 's1', ('drug_label',))
        self.collect(targets=[('c1', 'g1')], providers={'drug_label': provider})
        provider.assert_not_called()

    def test_registry_inputs_and_defaults_are_generic_and_not_mutated(self):
        spec = ToolSpec('module_one', '模块一', '取资料',
                        (('value', '名称', True), ('empty', '其他', False), ('number', '数值', False)),
                        {'sections': ['章节一'], 'limit': 2})
        self.checks[0] = CheckItem('c1', '检查一', '核对', 's1', ('module_one',))
        bindings = {'module_one': {'value': '自定列', 'empty': '空列', 'number': '数值列', 'ignored': '自定列'}}
        options = {'module_one': {'limit': 3}}
        before = deepcopy((bindings, options, spec.default_options))
        def provide(inputs, opts):
            self.assertEqual(inputs, {'value': '名称一', 'number': '0'})
            self.assertEqual(opts, {'sections': ['章节一'], 'limit': 3})
            opts['sections'].append('章节二')
            return dict(results=[result()], reason_codes=[])
        with patch.dict(REGISTRY, module_one=spec):
            self.collect(providers={'module_one': provide}, tool_bindings=bindings, tool_options=options)
        self.assertEqual((bindings, options, spec.default_options), before)

    def test_empty_provider_and_search_record_unique_gaps_without_failure(self):
        self.checks[0] = CheckItem('c1', '检查一', '核对', 's1', ('drug_label',))
        rows, gaps = self.collect(targets=[('c1', 'u1'), ('c1', 'u1'), ('c1', 'u2'), ('c2', 'g1')],
            providers={'drug_label': Mock(return_value=dict(results=[], reason_codes=['not_found']))})
        self.assertEqual(rows, [])
        self.assertEqual(gaps, dict(module_missing={'drug_label': {'u1': ['not_found'], 'u2': ['not_found']}},
                                   no_guideline=['c1', 'c2'], truncated=[], ref_followed=0, ref_added=0))

    def test_one_missed_target_does_not_mark_check_with_another_hit_as_missing(self):
        rows, gaps = self.collect(targets=[('c1', 'u1'), ('c1', 'u2')],
                                 kb_search=Mock(side_effect=[[], [], [result()], []]))
        self.assertEqual(len(rows), 1)
        self.assertEqual(gaps['no_guideline'], [])

    def test_budget_keeps_each_hit_check_and_delivers_actual_prefixes(self):
        originals = {ref: result(ref, char * 40) for ref, char in [('r1', '甲'), ('r2', '乙'), ('r3', '丙')]}
        search = Mock(side_effect=[[originals['r1'], originals['r2']], [], [originals['r3']], [], [], []])
        checks = self.checks + [CheckItem('c3', '检查三', '核对', 's1')]
        rows, gaps = self.collect(targets=[('c1', 'u1'), ('c2', 'u2'), ('c3', 'g1')],
                                 check_items=checks, kb_search=search, max_chars=12)
        self.assertEqual({r.source_ref for r in rows}, {'r1', 'r3'})
        self.assertEqual([r.basis_id for r in rows], ['b1', 'b2'])
        self.assertLessEqual(sum(len(r.text) for r in rows), 12)
        self.assertTrue(all(r.text and originals[r.source_ref]['text'].startswith(r.text) for r in rows))
        self.assertEqual(gaps['truncated'], ['b1', 'b2'])
        self.assertEqual(gaps['no_guideline'], ['c3'])
        self.assertEqual(len(originals['r1']['text']), 40)

    def test_budget_shared_sources_cover_multiple_checks_without_wasting_space(self):
        rows, gaps = self.collect(targets=[('c1', 'u1'), ('c2', 'u2')],
            kb_search=Mock(return_value=[result('shared', '正文' * 20)]), max_chars=4)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].text, '正文正文')
        self.assertEqual(gaps['truncated'], ['b1'])

    def test_unused_share_returns_to_next_round_and_ids_follow_first_appearance(self):
        rows, gaps = self.collect(targets=[('c1', 'u1'), ('c2', 'u2')], max_chars=12,
            kb_search=Mock(side_effect=[[result('r1', '甲' * 40), result('r2', '乙' * 40)], [], [result('r3', '丙')], []]))
        self.assertEqual([(r.basis_id, r.source_ref) for r in rows], [('b1', 'r1'), ('b2', 'r2'), ('b3', 'r3')])
        self.assertEqual(sum(len(r.text) for r in rows), 12)
        self.assertEqual(gaps['truncated'], ['b1', 'b2'])

    def test_module_only_hit_stays_available_and_still_records_no_guideline(self):
        self.checks[0] = CheckItem('c1', '检查一', '核对', 's1', ('drug_label',))
        rows, gaps = self.collect(providers={'drug_label': Mock(return_value=dict(results=[result()], reason_codes=[]))})
        self.assertEqual([r.kind for r in rows], ['label'])
        self.assertEqual(gaps, dict(module_missing={}, no_guideline=['c1'], truncated=[], ref_followed=0, ref_added=0))

    def test_budget_zero_and_invalid_budgets(self):
        rows, _ = self.collect(max_chars=0, kb_search=Mock(return_value=[result()]))
        self.assertEqual(rows, [])
        for value in (-1, True, '12'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'basis_budget_invalid'):
                self.collect(max_chars=value)

    def test_empty_targets_do_no_work(self):
        search, provider = Mock(), Mock()
        rows, gaps = self.collect(targets=[], kb_search=search, providers={'drug_label': provider})
        self.assertEqual((rows, gaps), ([], dict(module_missing={}, no_guideline=[], truncated=[], ref_followed=0, ref_added=0)))
        search.assert_not_called()
        provider.assert_not_called()


class SnapshotTests(unittest.TestCase):
    def test_snapshot_freezes_validated_contract_including_enabled_modules(self):
        v = version(['drug_label'])
        snapshot = build_skill_version_snapshot(v)
        self.assertEqual(snapshot['_check_runner_contract'], contract.declaration(v))
        v['output_schema_json']['result_contract']['checks'][0]['tools'].clear()
        persisted = json.loads(json.dumps(snapshot))
        self.assertTrue(label_catalog.declaration({'skill_version_snapshot_json': persisted})['medication_kb_lookup'])
        self.assertNotIn('_material_plan_snapshot', snapshot)

    def test_legacy_and_new_contract_without_module_keep_existing_plan(self):
        for snapshot in ({}, build_skill_version_snapshot(version()),
                         {'skill_config_json': {'check_runner': {'version': 1}}}):
            for plan in ({}, {'medication_kb_lookup': False, 'other': True}):
                snap = {**snapshot, '_material_plan_snapshot': {'plan': plan}}
                self.assertEqual(label_catalog.declaration({'skill_version_snapshot_json': json.dumps(snap)}), plan)

    def test_other_module_does_not_enable_lookup(self):
        snapshot = build_skill_version_snapshot(version(['drug_interaction_db']))
        self.assertEqual(label_catalog.declaration({'skill_version_snapshot_json': snapshot}), {})

    def test_existing_reader_declaration_is_preserved(self):
        snap = {'_material_plan_snapshot': {'plan': {'other': True}, 'record_reading_contract': 'skill_loop_v1'}}
        self.assertEqual(label_catalog.declaration({'skill_version_snapshot_json': snap}),
                         {'other': True, 'medication_kb_lookup': True})

    def test_invalid_new_version_cannot_be_frozen(self):
        for mutate in (lambda v: v.update(evidence_required=False),
                       lambda v: v['skill_config_json'].update(check_runner={'version': 2}),
                       lambda v: v['output_schema_json']['result_contract']['checks'][0].update(tools=['unknown'])):
            v = version(['drug_label'])
            mutate(v)
            with self.subTest(version=v), self.assertRaises(ValueError):
                build_skill_version_snapshot(v)

    def test_invalid_frozen_contract_does_not_grant_lookup(self):
        invalid = contract.declaration(version(['drug_label']))
        invalid['checks'][0]['scope_id'] = 'missing'
        for value in (invalid, {'checks': [{'tools': ['drug_label']}]}, 'invalid'):
            self.assertEqual(label_catalog.declaration({'skill_version_snapshot_json': {'_check_runner_contract': value}}), {})

    def test_json_columns_and_module_on_later_check_are_frozen(self):
        v = version()
        second = {**v['output_schema_json']['result_contract']['checks'][0], 'check_id': 'c2', 'tools': ['drug_label']}
        v['output_schema_json']['result_contract']['checks'].append(second)
        for key in ('skill_config_json', 'input_schema_json', 'output_schema_json'):
            v[key] = json.dumps(v[key])
        snapshot = build_skill_version_snapshot(v)
        self.assertTrue(label_catalog.declaration({'skill_version_snapshot_json': json.dumps(snapshot)})['medication_kb_lookup'])


class KBSearchTests(unittest.TestCase):
    def setUp(self):
        self.conn = Mock()
        self.registry = HostReceiptRegistry(request_id='synthetic', run_id='run1', scope='skill_kb')
        self.hit = dict(doc_id='d1', doc_title='资料一', chunk_id='ch1', page_no=2,
            text='依据正文', exact_evidence_scope=dict(retrieval_tier='canonical', doc_id='d1',
                active_parse_run_id='p1', active_projection_id='pr1'))

    def test_factory_injects_frozen_documents_actor_run_and_mints_citable_receipt(self):
        bindings = ['d1']
        def factory(conn, **kwargs):
            self.assertIs(conn, self.conn)
            self.assertEqual(kwargs['skill_id'], 'skill1')
            self.assertEqual(kwargs['bound_doc_ids'], ['d1'])
            self.assertEqual(kwargs['actor_user_id'], 'actor1')
            self.assertEqual(kwargs['linearrag_trace'], [])
            def execute(args):
                self.assertEqual(args, dict(query='检查一 条目一', top_k=2, _runtime_general_run_id='run1'))
                ref = kwargs['receipt_minter'](self.hit)
                return dict(results=[dict(doc_title='资料一', page_no=2, content='依据正文', source_ref=ref)])
            return execute
        with patch('app.services.tool_runtime.search_skill_kb_tool.build_search_skill_kb_payload_executor', side_effect=factory):
            search = basis.build_kb_search(self.conn, run_id='run1', actor='actor1', skill_id='skill1',
                                          bound_doc_ids=bindings, registry=self.registry)
            bindings.append('unbound')
            rows = search('检查一 条目一', 2)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        receipt = self.registry.get(row['source_ref'])
        self.assertEqual((receipt.document_id, receipt.origin_run_id, receipt.runtime_owner), ('d1', 'run1', 'tool_runtime'))
        self.assertEqual((row['title'], row['text'], row['section'], row['page_no']), ('资料一', '依据正文', None, 2))
        self.assertEqual(row['locator']['exact_evidence_scope'], self.hit['exact_evidence_scope'])
        self.assertEqual(row['locator']['chunk_id'], 'ch1')

    def test_factory_drops_uncitable_hits_and_search_errors_are_not_silenced(self):
        def factory(conn, **kwargs):
            self.assertIsNone(kwargs['receipt_minter']({**self.hit, 'exact_evidence_scope': None}))
            return Mock(side_effect=[dict(results=[dict(doc_title='资料一', content='正文')]),
                                     dict(error='synthetic_search_failure')])
        with patch('app.services.tool_runtime.search_skill_kb_tool.build_search_skill_kb_payload_executor', side_effect=factory):
            search = basis.build_kb_search(self.conn, run_id='run1', actor='actor1', skill_id='skill1',
                                          bound_doc_ids=['d1'], registry=self.registry)
        self.assertEqual(search('检查一', 2), [])
        with self.assertRaisesRegex(ValueError, 'synthetic_search_failure'):
            search('检查二', 2)

    def test_real_executor_preserves_gateway_receipt_and_delivered_prefix(self):
        from app.services import document_retrieval_gateway as gateway
        self.hit['text'] = '甲' * 4100
        bundle = Mock(candidates=[self.hit], receipt={'retrieval_status': 'complete'}, trace={}, limitations=[])
        with patch.object(gateway, 'search', return_value=bundle) as retrieve:
            search = basis.build_kb_search(self.conn, run_id='run1', actor='actor1', skill_id='skill1',
                                          bound_doc_ids=['d1'], registry=self.registry)
            rows = search('检查一', 2)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['text'], '甲' * 4000)
        receipt = self.registry.get(rows[0]['source_ref'])
        self.assertEqual(receipt.excerpt, rows[0]['text'])
        self.assertEqual(retrieve.call_args.kwargs['authorization_context'].persisted_run_id, 'run1')


class SnapshotPGTests(unittest.TestCase):
    """Real persistence; only an isolated schema with synthetic rows is touched."""
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg.rows import dict_row
        cls.schema = 'basis_' + uuid.uuid4().hex
        cls.conn = psycopg.connect(os.environ['TEST_PG_DSN'], row_factory=dict_row, connect_timeout=2)
        cls.conn.execute(f'CREATE SCHEMA {cls.schema}')
        cls.conn.execute(f'SET search_path={cls.schema}')
        cls.conn.execute('''CREATE TABLE general_runs(run_id text PRIMARY KEY, user_id text,
            status text, skill_version_snapshot_json jsonb, options_json jsonb, output_object_json text, trace_json text, agent_trace_json text, completion_state text, limit_codes text[], completion_summary_json text)''')
        cls.conn.commit()

    @classmethod
    def tearDownClass(cls):
        cls.conn.rollback()
        cls.conn.execute(f'DROP SCHEMA {cls.schema} CASCADE')
        cls.conn.commit()
        cls.conn.close()

    def insert(self, snapshot):
        run_id = uuid.uuid4().hex
        self.conn.execute('INSERT INTO general_runs(run_id,user_id,status,skill_version_snapshot_json,options_json) VALUES(%s,%s,%s,%s,%s)',
                          (run_id, 'actor1', 'running', json.dumps(snapshot), '{}'))
        self.conn.commit()
        return run_id

    def freeze(self, run_id):
        with patch.object(label_catalog, 'inventory', return_value=[]), \
             patch.object(label_catalog, 'incomplete_identities', return_value=[]), \
             patch.object(label_catalog, 'setting', return_value={}):
            label_catalog.freeze(self.conn, run_id, 'actor1', [])
        self.conn.commit()

    def test_committed_snapshot_allows_freeze_and_reloaded_scope(self):
        run_id = self.insert(build_skill_version_snapshot(version(['drug_label'])))
        self.freeze(run_id)
        scope = label_catalog.load_scope(self.conn, run_id, 'actor1')
        self.assertEqual(scope['run_id'], run_id)
        self.assertTrue(scope['catalog_complete'])
        self.conn.execute('UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s', ('{}', run_id))
        self.conn.commit()
        with self.assertRaisesRegex(ValueError, 'label_catalog_scope_unavailable'):
            label_catalog.load_scope(self.conn, run_id, 'actor1')

    def test_legacy_and_disabled_contract_cannot_freeze_or_load(self):
        for snapshot in ({}, build_skill_version_snapshot(version())):
            run_id = self.insert(snapshot)
            self.freeze(run_id)
            with self.assertRaisesRegex(ValueError, 'label_catalog_scope_unavailable'):
                label_catalog.load_scope(self.conn, run_id, 'actor1')


if __name__ == '__main__':
    unittest.main()
