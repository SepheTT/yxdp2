"""A/B identity coverage and read-only generator contracts; no model calls."""
from tests.support import test_env  # noqa: F401

import ast
import csv
import importlib.util
import json
import socket
import unittest
import re
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from app.core.config import get_settings
from app.schemas.runtime_capability_catalog import CatalogPolicy, SourceKey, AcceptanceIndex
from app.services import runtime_capability_catalog_service as service
from app.services import runtime_capability_catalog_sources as sources

ROOT = Path(__file__).resolve().parents[3]
APP = ROOT / 'backend/app'
spec = importlib.util.spec_from_file_location('catalog_policy_compiler', ROOT / 'scripts/build_runtime_capability_catalog_policy.py')
compiler = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compiler)


def _tree(path):
    return ast.parse((APP / path).read_text())


def _assigned(path, name):
    for node in _tree(path).body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return node.value
    raise AssertionError('missing registry: ' + name)


def _literal_strings(node):
    return {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def _call_ids(path, function, keyword=None):
    result = set()
    for node in ast.walk(_tree(path)):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.func.id != function:
            continue
        value = next((k.value for k in node.keywords if k.arg == keyword), None) if keyword else node.args[0] if node.args else None
        if isinstance(value, ast.Constant):
            result.add(value.value)
    return result




class PolicyTests(unittest.TestCase):
    def test_deployed_policy_is_exact_offline_output(self):
        snapshot = (ROOT / 'tasks/platform-capability/inventory/capabilities.csv').read_bytes()
        compiled = compiler.compile_policy(snapshot)
        path = APP / 'services/runtime_capability_catalog_policy.json'
        self.assertEqual(path.read_text(), compiler.encoded_policy(compiled))
        policy = CatalogPolicy.model_validate(compiled)
        self.assertEqual(policy.baseline_counts, {'keep':310, 'merge':115, 'retire':371, 'needs_user_decision':32})
        self.assertEqual(policy.confirmed_pending_counts, {'keep':2, 'merge':23, 'retire':7})
        with self.assertRaisesRegex(ValueError, 'SHA256'):
            compiler.compile_policy(snapshot + b'\n')

    def test_unknown_duplicate_retired_or_cyclic_targets_fail(self):
        for target in ('', 'unknown theme', 'tool_runtime/missing', 'tool_runtime/read_case_context'):
            with self.subTest(target=target), self.assertRaises(ValueError):
                compiler.resolve_merge(target, {('tool_runtime','read_case_context'):{'proposed_verdict':'retire'}})
        policy, _ = service._load_catalog_metadata()
        data = policy.model_dump()
        data['decisions'].append(deepcopy(data['decisions'][0]))
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            CatalogPolicy.model_validate(data)
        data = policy.model_dump()
        decision = next(d for d in data['decisions'] if d['verdict'] == 'merged')
        decision['canonical_ref'] = 'missing'
        with self.assertRaisesRegex(ValueError, 'unresolved'):
            CatalogPolicy.model_validate(data)


    def test_snapshot_decisions_do_not_cover_future_or_other_environment_resources(self):
        policy, _ = service._load_catalog_metadata()
        decision = next(d for d in policy.decisions if d.source_key.source_id == 'external_operations')
        self.assertEqual(decision.binding_scope, 'snapshot_instance')
        self.assertIsNotNone(decision.source_key.contract_revision)
        for update in ({'environment':'hospital'}, {'contract_revision':'new_revision'}, {'item_id':'new_connection:new_operation'}):
            with self.subTest(update=update), self.assertRaisesRegex(ValueError, 'uncovered'):
                sources.assert_source_coverage([decision.source_key.model_copy(update=update)], policy)


class GeneratorTests(unittest.TestCase):
    def setUp(self):
        self.settings = replace(get_settings(), feature_general_engine=True, deep_agent_tool_runtime_enabled=True,
                                feature_general_workflow_v2=True)

    def build(self, **kw):
        with patch.object(service, 'get_settings', return_value=self.settings):
            return service.build_runtime_capability_catalog(**kw)

    def test_exact_current_definitions_and_compatibility_slices(self):
        result = self.build(role='admin')
        self.assertEqual(result['schema_version'], 'runtime_capability_catalog_v2')
        for view, count in (('tools',8),('input_types',7),('material_blocks',8),('templates',2),('nodes',17)):
            self.assertEqual(len(result[view]), count)
        self.assertEqual({e['variant'] for e in result['entries'] if e['kind']=='template'}, {'medication_review','general_record_check','ppi'})
        self.assertEqual(set(result['categories']), {'input','material','knowledge','computation','judgement','output','guarantee'})
        for entry in result['entries']:
            self.assertTrue(all(entry['explanation'].values()))
            self.assertTrue(entry['evidence_boundary'])
            self.assertTrue(entry['acceptance_refs'])
            for binding in entry['bindings']:
                self.assertTrue(binding['acceptance_refs'])
                self.assertNotIn('executor', binding)
        for view, kind in (('tools','tool'),('input_types','input_type'),('material_blocks','block'),('templates','template'),('nodes','node')):
            self.assertEqual([t['available'] for t in result[view]], [e['availability']['available'] for e in result['entries'] if e['kind']==kind and (view != 'templates' or e['id'] != 'template.ppi_table_review') and
                (view != 'input_types' or any('input_schema.fields' in b['selectable_as'] for b in e['bindings']))])
        self.assertIn('value_ref_contract', result['workflow_contract'])
        self.assertIn('graph_limits', result['workflow_contract'])
        self.assertEqual(result['resources']['status'], 'not_projected')
        self.assertEqual(result, self.build(role='admin'))

    def test_trial_is_visible_and_usable_only_for_admin_dev(self):
        admin = self.build(role='admin')
        dev = self.build(role='dev')
        member = self.build(role='member')
        self.assertEqual(admin['entries'], dev['entries'])
        self.assertTrue(any(e['status']=='trial' and e['selectable'] for e in admin['entries']))
        self.assertFalse(any(e['visibility']=='admin_dev' for e in member['entries']))
        self.assertNotIn('source_coverage', member)
        self.assertNotIn('source_coverage', admin)
        self.assertEqual(admin['catalog_revision'], member['catalog_revision'])
        self.assertFalse(member['templates'])
        self.assertFalse(member['material_blocks'])
        self.assertTrue(all(e['kind'] not in ('template', 'block') for e in member['entries']))
        from app.services.general_workflow_v2_registry import NODE_SPECS
        self.assertEqual(len(member['nodes']), len(NODE_SPECS))
        self.assertEqual({node['type'] for node in member['nodes']}, set(NODE_SPECS))
        self.assertEqual(len(member['input_types']), 7)
        self.assertTrue(all(e['status']=='trial' for e in member['entries']))

    def test_retired_entries_never_leak_to_public_entries(self):
        result = self.build(role='admin',include_source_coverage=True)
        excluded = {d['canonical_ref'] for d in result['source_coverage'] if d['verdict']=='excluded' and d['canonical_ref']}
        self.assertFalse(excluded & {e['id'] for e in result['entries']})
        ledger = [d for d in result['source_coverage'] if d['verdict']=='excluded']
        self.assertTrue(ledger)
        self.assertTrue(all(d['excluded_reason'] for d in ledger))
        self.assertFalse(any(e['id'].startswith('source.workflow_v1') for e in result['entries']))
        policy,index=service._load_catalog_metadata()
        data=policy.model_dump()
        for decision in data['decisions']:
            if decision['source_key']['source_id']=='tool_runtime' and decision['source_key']['item_id']=='patient_record_search':
                decision.update(verdict='excluded',canonical_ref=None,excluded_reason='test explicit retirement')
        with patch.object(service,'_load_catalog_metadata',return_value=(CatalogPolicy.model_validate(data),index)):
            result=self.build(role='admin')
        self.assertNotIn('patient_record_search',{t['id'] for t in result['tools']})
        self.assertNotIn('tool.patient_record_search',{e['id'] for e in result['entries']})

    def test_encounter_type_aliases_and_batch_trial_are_honest(self):
        policy, _ = service._load_catalog_metadata()
        for key, identity in compiler.NEW_CODE_KEYS.items():
            decision = next(d for d in policy.decisions if (d.source_key.source_id, d.source_key.item_id) == key)
            self.assertEqual(decision.canonical_ref, identity)
        entries = self.build(role='admin')['entries']
        single = [e for e in entries if e['id'] == 'input.encounter']
        self.assertEqual(len(single), 1)
        self.assertEqual({b['id'] for b in single[0]['bindings']}, {'input.encounter:authoring', 'input.encounter:workflow_v2'})
        batch = next(e for e in entries if e['id'] == 'input.list<encounter>')
        self.assertEqual((batch['category'], batch['status'], batch['audience'], batch['selectable']),
                         ('input', 'trial', ['admin', 'dev'], True))
        self.assertTrue(all(batch['explanation'].values()))
        self.assertTrue(all(r['status'] == 'pending' for r in batch['acceptance_refs']))
        self.assertNotIn(batch['id'], {e['id'] for e in self.build(role='member')['entries']})
        # The plan and deployed index still have no accepted single-record proof.
        self.assertEqual(single[0]['status'], 'trial')

    def test_controlled_profiles_are_exact_bindings_not_interchangeable(self):
        from app.services import agent_controlled_excerpt_contract_service as excerpts
        entry = next(e for e in self.build(role='admin')['entries'] if e['id']=='guarantee.controlled_document_evidence')
        self.assertEqual(len(entry['bindings']),24)
        self.assertEqual(len({b['id'] for b in entry['bindings']}),24)
        for binding in entry['bindings']:
            self.assertEqual(binding['budgets'], excerpts.controlled_contract_limits(binding['profile']))
            self.assertEqual(binding['parameters'], excerpts.controlled_contract_policy(binding['profile']))
            self.assertFalse(binding['selectable_as'])
        self.assertFalse(entry['selectable'])

    def test_feature_and_live_actor_projection(self):
        for setting, reason in (('feature_general_engine','general_engine_disabled'), ('deep_agent_tool_runtime_enabled','tool_runtime_disabled')):
            with patch.object(service,'get_settings',return_value=replace(self.settings, **{setting:False})):
                value=service.build_runtime_capability_catalog(role='admin')
            self.assertTrue(all(not t['available'] and t['unavailable_reason']==reason for t in value['tools']))
        with patch.object(service,'fetch_one',return_value={'role':'member','is_active':True,'access_profile':'standard'}) as read:
            result=self.build(conn=object(),user_id='synthetic-actor',role='admin',include_resources=False)
        read.assert_called_once()
        self.assertFalse(result['templates'])
        for role, profile in (('inactive','standard'),('viewer','standard'),('admin','chat_first')):
            value=self.build(role=role,access_profile=profile)
            self.assertTrue(all(not t['available'] for t in value['tools']))

    def test_no_dispatch_network_sandbox_database_or_model(self):
        from app.llm.client import LLMClient
        from app.services.tool_runtime.registry import RuntimeToolSet
        from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext
        from app.services import general_workflow_v2_executors as executors
        with patch.object(RuntimeToolSet,'dispatch',side_effect=AssertionError('dispatch')), \
             patch.object(SandboxDispatchContext,'require_session',side_effect=AssertionError('sandbox')), \
             patch.object(socket.socket,'connect',side_effect=AssertionError('network')), \
             patch('app.core.database.get_conn',side_effect=AssertionError('database')), \
             patch.object(LLMClient,'call_structured',side_effect=AssertionError('model')), \
             patch.object(LLMClient,'call_structured_exact',side_effect=AssertionError('model')), \
             patch.object(sources.patient_tools,'get_conn',side_effect=AssertionError('database')), \
             patch.object(sources.patient_tools,'execute_general_tool',side_effect=AssertionError('patient execution')):
            with patch.dict(executors.NODE_EXECUTORS, {k:lambda *a,**kw: (_ for _ in ()).throw(AssertionError('node execution')) for k in executors.NODE_EXECUTORS}):
                result=self.build(role='admin')
        self.assertEqual(len(result['tools']),8)
        with patch.dict(executors.NODE_EXECUTORS, {'llm':None}):
            result=self.build(role='admin')
        node=next(e for e in result['entries'] if e['id']=='workflow.llm')
        self.assertFalse(node['selectable'])
        self.assertIn('runtime_handler_unavailable',node['availability']['reasons'])

    def test_unknown_live_registry_item_is_not_silently_kept(self):
        keys = [*sources.registered_source_keys(),SourceKey(source_id='tool_runtime',item_id='new_tool')]
        with patch.object(sources,'registered_source_keys',return_value=keys), self.assertRaisesRegex(ValueError,'uncovered'):
            self.build(role='admin')

    def test_acceptance_is_exact_safe_and_stale_proof_never_accepts(self):
        policy,index=service._load_catalog_metadata()
        record=index.records[0].model_copy(update={'status':'passed','implementation_hash':'old_hash'})
        refs=service._acceptance_for(record.entry_ref,{'id':record.binding_ref},'new_hash',AcceptanceIndex(schema_version='runtime_capability_acceptance_v1',records=[record]))
        self.assertEqual(refs[0].status,'stale')
        other=record.entry_ref.model_copy(update={'variant':'wrong_variant'})
        refs=service._acceptance_for(other,{'id':record.binding_ref},'old_hash',index)
        self.assertEqual(refs[0].status,'pending')
        data=index.model_dump();data['records'][0]['result_ref']='https://unsafe.example/patient'
        with self.assertRaises(ValueError):AcceptanceIndex.model_validate(data)
        with patch.object(service,'_load_catalog_metadata',return_value=(policy,index.model_copy(update={'records':[record]}))):
            self.assertFalse(any(e['status']=='accepted' for e in self.build(role='admin')['entries']))
