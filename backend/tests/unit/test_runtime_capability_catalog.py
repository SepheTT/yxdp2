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


def _registry_present(source, path):
    if (APP / path).is_file():
        return True
    with (ROOT / 'tasks/platform-capability/inventory/capabilities.csv').open(encoding='utf-8-sig') as snapshot:
        frozen = {(r['catalog_id'], r['item_id']) for r in csv.DictReader(snapshot) if r['catalog_id'] == source}
    if not frozen or not frozen <= compiler.REMOVED_CODE_KEYS:
        raise AssertionError('missing registry without complete explicit retirement: ' + path)
    return False


def _static_keys():
    """Inspect registry ASTs without importing executors of retired runtimes."""
    keys = sources.registered_source_keys()
    def add(source, ids):
        keys.extend(SourceKey(source_id=source, item_id=i) for i in ids)
    for source, path, name in (
        ('pipeline_contracts', 'skills_runtime/pipeline_contracts.py', '_CONTRACTS'),
        ('qc_checkers', 'qc_rules/checkers/__init__.py', '_CHECKERS'),
        ('clinical_domain_profiles', 'graph/domain_profile.py', 'DOMAIN_PROFILE_REGISTRY'),
        ('policy_references', 'security/product_capability_policy_catalog.py', 'BACKEND_POLICY_REFERENCE_CATALOG'),
    ):
        if _registry_present(source, path):
            add(source, [ast.literal_eval(k) for k in _assigned(path, name).keys])
    for source, path, function, keyword in (
        ('clinical_steps', 'services/skill_normalizer/capability_catalog.py', '_entry', None),
        ('method_types', 'services/skill_normalizer/registry.py', 'MethodTypeRegistryEntry', 'review_type'),
        ('products', 'services/skill_normalizer/product_registry_v1.py', 'ProductEntry', 'product_id'),
    ):
        if _registry_present(source, path):
            add(source, _call_ids(path, function, keyword))
    for source, path, name in (
        ('workflow_v1_general', 'services/general_workflow_service.py', 'GENERAL_WORKFLOW_NODE_TYPES'),
        ('workflow_v1_legacy', 'services/workflow_service.py', '_ALLOWED_NODE_TYPES'),
    ):
        if _registry_present(source, path):
            add(source, _literal_strings(_assigned(path, name)))
    add('rag_dependencies', _call_ids('services/document_rag_reset_service.py', '_spec'))
    for name in ('COMPLETION_VALIDATOR_IDS', 'COMPLETION_SUPPORTED_FORMATS', 'GENERIC_OUTPUT_OBJECT_TYPES'):
        node = _assigned('services/artifact_file_validation.py', name)
        ids = _literal_strings(node)
        for n in ast.walk(node):
            if isinstance(n, ast.Name) and n.id.startswith('COMPLETION_VALIDATOR_'):
                ids.update(_literal_strings(_assigned('services/artifact_file_validation.py', n.id)))
        add('output_contracts', [name + ':' + i for i in ids])
    for name, prefix in (('RuntimeMode', 'RuntimeMode:'), ('ExecutionProtocol', 'ExecutionProtocol:')):
        add('runtime_declarations', [prefix + i for i in _literal_strings(_assigned('schemas/skills.py', name))])
    adapters = _literal_strings(_assigned('services/skill_service.py', 'ALLOWED_RUNTIME_ADAPTERS'))
    adapters.add('default_chat_agent')
    add('runtime_declarations', ['adapter:' + i for i in adapters])
    surfaces = _assigned('services/launch_contract_service.py', '_VALID_SURFACES')
    add('launch_surfaces', ['launch:' + ast.literal_eval(k) for k in surfaces.keys])
    add('launch_surfaces', ['surface:' + s for value in surfaces.values for s in _literal_strings(value)])
    registry = json.loads((ROOT / 'frontend/src/lib/product-capability-registry.json').read_text())
    add('frontend_navigation', [e['id'] for e in registry['entries']])
    registry = json.loads((APP / 'chart_platform/presets/facts/registry.json').read_text())
    add('facts_extensions', [e['extension_id'] for e in registry['extensions']])
    # Graph registrations, not all function names or imported nodes.
    if _registry_present('clinical_graph_nodes', 'graph/workflow.py'):
        add('clinical_graph_nodes', {n.args[0].value for n in ast.walk(_tree('graph/workflow.py'))
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == 'add_node'
            and n.args and isinstance(n.args[0], ast.Constant)})
    for node in ast.walk(_assigned('llm/chat_tools.py', 'CHAT_TOOLS')):
        if isinstance(node, ast.Dict):
            add('legacy_chat_tools', [v.value for k, v in zip(node.keys, node.values)
                if isinstance(k, ast.Constant) and k.value == 'name' and isinstance(v, ast.Constant)])
    # Tool specs are declarations. Reading their AST cannot allocate a sandbox.
    for path in (APP / 'services/tool_runtime').glob('*.py'):
        add('tool_runtime', _call_ids(str(path.relative_to(APP)), 'ToolSpec', 'name') |
            _call_ids(str(path.relative_to(APP)), 'ToolSpec'))
    add('authoring_presets', [p.stem for p in (APP / 'chart_platform/presets').glob('**/*.json')
        if any(part in p.parts for part in ('facts_contracts', 'report_templates', 'sections'))])
    add('repo_packages', [p.parent.name for p in (APP / 'chart_platform/method_packages').glob('*/skill.pkg.json')])
    for directory in ('canonical_cases', 'adversarial_case'):
        for path in (ROOT / 'backend/tests/fixtures/nl_authoring' / directory).glob('*.json'):
            add('authoring_fixtures', [json.loads(path.read_text())['fixture_id']])
    from app.services.general_workflow_v2_registry import BASE_TYPES, START_FIELD_TYPES
    add('input_value_types', ['input:' + t for t in START_FIELD_TYPES] + ['value:' + t for t in BASE_TYPES])
    import yaml
    vocab = yaml.safe_load((APP / 'chart_parser/vocab/subtypes.yaml').read_text())
    add('document_vocabulary', [e['code'] for e in vocab['subtypes']])
    for path in (APP / 'qc_rules/catalog').glob('**/*.yaml'):
        data = yaml.safe_load(path.read_text())
        add('qc_rule_library', [path.stem])
        add('qc_rule_library', [path.stem + ':' + (r.get('rule_id') or r['rule_code']) for r in data.get('rules', [])])
    for path in (APP / 'skill_runtime/blueprints').glob('*.py'):
        add('clinical_blueprints', _call_ids(str(path.relative_to(APP)), 'blueprint', 'artifact_kind'))
    for node in ast.walk(_tree('external/adapters.py')):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'adapter_kind' for t in node.targets):
            if isinstance(node.value, ast.Constant):add('external_adapters',[node.value.value])
    from app.services.external_interface_profile_service import ENABLED_EXTERNAL_INTERFACE_PROFILES
    add('external_interface_profiles', [p.profile_id for p in ENABLED_EXTERNAL_INTERFACE_PROFILES])
    checkpoint = (ROOT / 'docs/skill-authoring/CAPABILITIES.md').read_text()
    data = json.loads(re.search(r'<!-- skill-authoring-capabilities-json -->\s*```json\s*(.*?)```', checkpoint, re.S).group(1))
    add('authoring_checkpoint', [e['id'] for e in data['capabilities']])
    # Seed templates have no production registration owner after retirement.
    # No storage inventory reads; the complete frozen registrations must be retired.
    assert 'skill-templates' not in (APP / 'services/bootstrap.py').read_text()
    prompts = [n for n in _tree('services/general_task_service.py').body
               if isinstance(n, ast.FunctionDef) and n.name in ('_build_skill_runtime_tools', '_build_uploaded_file_tools')]
    for prompt in prompts:
        for node in ast.walk(prompt):
            if isinstance(node, ast.Dict):
                add('prompt_runtime_tools', [v.value for k, v in zip(node.keys, node.values)
                    if isinstance(k, ast.Constant) and k.value == 'name' and isinstance(v, ast.Constant)])
    # This owner builds only schema/closure objects, not executor sessions.
    from app.services.agent_default_tool_spec_service import _catalog_schemas
    add('gateway', [schema['function']['name'] for schema in _catalog_schemas(include_web_search=True)])
    add('gateway', ['document_source_quote', 'effect_probe.increment'])
    add('gateway', _literal_strings(_assigned('services/agent_authoring_revision_service.py', 'AUTHORING_GET_TOOL')) |
        _literal_strings(_assigned('services/agent_authoring_revision_service.py', 'AUTHORING_REVISE_TOOL')))
    from app.services.tool_runtime.task_tools import build_task_tool_specs
    from app.services.tool_runtime.network_tools import build_network_tool_specs
    from app.services.tool_runtime.rich_artifact_tools import build_rich_artifact_tool_specs
    from app.services.tool_runtime.rich_document_draft_tools import build_rich_document_draft_tool_specs
    from app.services.tool_runtime.orchestration_tools import build_orchestration_tool_specs
    from app.services.tool_runtime.file_tools import build_file_tool_specs
    from app.services.tool_runtime.external_operation_tools import build_external_operation_tool_specs
    from app.services.tool_runtime.case_context_tool import READ_CASE_CONTEXT_TOOL_NAME
    from app.services.deep_agent_tool_runtime_service import _sandbox_tool_specs
    specs = [*build_task_tool_specs(), *build_network_tool_specs(web_search_enabled=True),
             *build_rich_artifact_tool_specs(), *build_rich_document_draft_tool_specs(), *build_orchestration_tool_specs(),
             *build_file_tool_specs(sqlite_tools_enabled=True,validation_tools_enabled=True),
             *build_external_operation_tool_specs({'read':[{}],'write':[{}]}), *_sandbox_tool_specs()]
    add('tool_runtime', [s.name for s in specs] + [READ_CASE_CONTEXT_TOOL_NAME])
    add('prompt_runtime_tools', ['search_skill_kb'] + [s.name for s in build_external_operation_tool_specs({'read':[{}],'write':[{}]})])
    catalogs = json.loads((ROOT / 'tasks/platform-capability/inventory/catalogs.json').read_text())
    for catalog in catalogs:
        if catalog.get('kind') == 'subcatalog':add(catalog['catalog_id'],catalog['item_ids'])
    return keys


class PolicyTests(unittest.TestCase):
    def test_deployed_policy_is_exact_offline_output(self):
        snapshot = (ROOT / 'tasks/platform-capability/inventory/capabilities.csv').read_bytes()
        compiled = compiler.compile_policy(snapshot)
        path = APP / 'services/runtime_capability_catalog_policy.json'
        self.assertEqual(path.read_text(), compiler.encoded_policy(compiled))
        policy = CatalogPolicy.model_validate(compiled)
        self.assertEqual(policy.baseline_counts, {'keep':310, 'merge':115, 'retire':371, 'needs_user_decision':32})
        self.assertEqual(policy.confirmed_pending_counts, {'keep':2, 'merge':23, 'retire':7})
        retired = next(d for d in policy.decisions if d.source_key.item_id == 'platform.nanobot')
        self.assertEqual(retired.verdict, 'excluded')
        self.assertIsNone(retired.canonical_ref)
        self.assertNotIn('source.frontend_navigation/platform.nanobot', policy.targets)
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

    def test_all_registered_keys_are_covered_and_new_keys_fail(self):
        policy, _ = service._load_catalog_metadata()
        sources.assert_source_coverage(_static_keys(), policy)
        with self.assertRaisesRegex(ValueError, 'uncovered'):
            sources.assert_source_coverage([*_static_keys(), SourceKey(source_id='workflow_v2',item_id='new_node')], policy)
        catalogs = json.loads((ROOT / 'tasks/platform-capability/inventory/catalogs.json').read_text())
        self.assertEqual(set(policy.source_catalogs), {c['catalog_id'] for c in catalogs} | {'material_blocks','material_templates','packet_v2'})
        with (ROOT / 'tasks/platform-capability/inventory/capabilities.csv').open(encoding='utf-8-sig') as snapshot:
            rows = list(csv.DictReader(snapshot))
        current = {(k.source_id,k.item_id) for k in _static_keys()}
        additions = set(compiler.NEW_CODE_KEYS)
        # Dynamic/synthesized inventory has no code registration array. Its
        # exact frozen keys are reconciled below, never called a live DB count.
        snapshot_only = compiler.DYNAMIC | {'guardrail_contracts'}
        self.assertEqual(current - {(r['catalog_id'],r['item_id']) for r in rows},
                         {(d.source_key.source_id,d.source_key.item_id) for d in policy.decisions
                          if d.source_key.source_id in ('material_blocks','material_templates') or
                          (d.source_key.source_id,d.source_key.item_id) in additions or
                          d.source_key.source_id in {c['catalog_id'] for c in catalogs if c.get('kind')=='subcatalog'}})
        removed = set(compiler.REMOVED_CODE_KEYS)
        self.assertFalse(removed & current, 'a key listed as removed is still registered in code')
        self.assertFalse({(r['catalog_id'],r['item_id']) for r in rows if r['catalog_id'] not in snapshot_only} - current - removed)
        self.assertEqual({(d.source_key.source_id,d.source_key.item_id) for d in policy.decisions
                          if d.source_key.source_id not in ('material_blocks','material_templates') and
                          (d.source_key.source_id,d.source_key.item_id) not in additions and
                          d.source_key.source_id not in {c['catalog_id'] for c in catalogs if c.get('kind')=='subcatalog'}},
                         {(r['catalog_id'],r['item_id']) for r in rows})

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
        for view, count in (('tools',10),('input_types',7),('material_blocks',8),('templates',2),('nodes',17)):
            self.assertEqual(len(result[view]), count)
        self.assertEqual({e['variant'] for e in result['entries'] if e['kind']=='template'}, {'medication_review','general_record_check'})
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
        # Only templates and blocks with an approved real-data proof reach members;
        # trial ones stay admin/dev-only.
        self.assertTrue(all(t['status'] == 'accepted' for t in member['templates']))
        self.assertTrue(all(b['catalog_status'] == 'accepted' for b in member['material_blocks']))
        for entry in (e for e in member['entries'] if e['kind'] in ('template', 'block')):
            visible = [b for b in entry['bindings'] if b['availability']['available']]
            self.assertTrue(visible, entry['id'])
            for binding in visible:
                self.assertTrue(any(
                    r['kind'] == 'real_data' and r['status'] in ('passed', 'stale') and r['approved_by']
                    for r in binding['acceptance_refs']), binding['id'])
        self.assertTrue(any(t['status'] == 'trial' for t in admin['templates']))
        self.assertFalse({(t['id'], t['variant']) for t in admin['templates'] if t['status'] == 'trial'}
                         & {(t['id'], t['variant']) for t in member['templates']})
        from app.services.general_workflow_v2_registry import NODE_SPECS
        self.assertEqual(len(member['nodes']), len(NODE_SPECS))
        self.assertEqual({node['type'] for node in member['nodes']}, set(NODE_SPECS))
        self.assertEqual(len(member['input_types']), 7)
        self.assertTrue(all(e['status'] in ('trial', 'accepted') for e in member['entries']))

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
        # A complete historical approval stays public after fingerprint drift.
        proven = any(r['status'] in ('passed', 'stale') and r['approved_by'] and r['approved_at'] and
                     r['implementation_hash'] and r['dependencies']
                     for r in batch['acceptance_refs'])
        self.assertEqual((batch['category'], batch['status'], batch['audience'], batch['selectable']),
                         ('input', 'accepted', ['member', 'admin', 'dev'], True) if proven
                         else ('input', 'trial', ['admin', 'dev'], True))
        self.assertTrue(all(batch['explanation'].values()))
        self.assertEqual(batch['id'] in {e['id'] for e in self.build(role='member')['entries']}, proven)
        # The single-record workflow_v2 binding still has no accepted proof.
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
        # The live member actor wins over the admin role argument: no trial template leaks.
        self.assertTrue(all(t['status'] == 'accepted' for t in result['templates']))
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
        self.assertEqual(len(result['tools']),10)
        with patch.dict(executors.NODE_EXECUTORS, {'llm':None}):
            result=self.build(role='admin')
        node=next(e for e in result['entries'] if e['id']=='workflow.llm')
        self.assertFalse(node['selectable'])
        self.assertIn('runtime_handler_unavailable',node['availability']['reasons'])

    def test_unknown_live_registry_item_is_not_silently_kept(self):
        keys = [*sources.registered_source_keys(),SourceKey(source_id='tool_runtime',item_id='new_tool')]
        with patch.object(sources,'registered_source_keys',return_value=keys), self.assertRaisesRegex(ValueError,'uncovered'):
            self.build(role='admin')

    def test_acceptance_is_exact_safe_and_incomplete_stale_proof_never_accepts(self):
        policy,index=service._load_catalog_metadata()
        record=index.records[0].model_copy(update={'status':'passed','implementation_hash':'old_hash','approved_by':None})
        refs=service._acceptance_for(record.entry_ref,{'id':record.binding_ref},'new_hash',AcceptanceIndex(schema_version='runtime_capability_acceptance_v1',records=[record]))
        self.assertEqual(refs[0].status,'stale')
        other=record.entry_ref.model_copy(update={'variant':'wrong_variant'})
        refs=service._acceptance_for(other,{'id':record.binding_ref},'old_hash',index)
        self.assertEqual(refs[0].status,'pending')
        data=index.model_dump();data['records'][0]['result_ref']='https://unsafe.example/patient'
        with self.assertRaises(ValueError):AcceptanceIndex.model_validate(data)
        with patch.object(service,'_load_catalog_metadata',return_value=(policy,index.model_copy(update={'records':[record]}))):
            self.assertFalse(any(e['status']=='accepted' for e in self.build(role='admin')['entries']))
