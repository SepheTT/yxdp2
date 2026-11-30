"""Fixed smoke: inspect the workspace composition without importing app or PG."""
import ast
import json
from pathlib import Path
import unittest

if __package__:
    from .authoring_workspace_contract_fixtures import CASES, CHAIN_V2_CASES
else:
    from authoring_workspace_contract_fixtures import CASES, CHAIN_V2_CASES

ROOT = Path(__file__).resolve().parents[3]
SERVICES = ROOT / 'backend/app/services'
REGISTRY = SERVICES / 'authoring_workspace_adapters.py'
SHARED_KEYS = ROOT / 'frontend/src/components/skill-studio/authoring-v3/workspace-contract-keys.json'
REQUIRED_FACTS = {
    '01': {'text', 'material', 'status', 'shape'},
    '02': {'text', 'shape', 'report_schema'},
    '03': {'text', 'shape', 'batch_size'},
    '04': {'text', 'shape', 'error'},
    '05': {'text', 'shape', 'publish_error', 'rollback_error'},
    '06': {'text', 'shape', 'report_schema'},
    '07': {'text', 'shape', 'edit_status'},
    '08': {'text', 'shape', 'resume_status'},
    '09': {'form', 'code', 'message'},
    '10': {'text', 'shape', 'public_text'},
    '11': {'text', 'shape', 'invalid_ids'},
}


def assignments(tree, name):
    static = [node for node in tree.body if isinstance(node, ast.Assign)
              and any(isinstance(target, ast.Name) and target.id == name for target in node.targets)]
    stores = [node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id == name
              and isinstance(node.ctx, (ast.Store, ast.Del))]
    if len(stores) != len(static):
        raise AssertionError(f'{name} must use a static top-level assignment')
    return [node.value for node in static]


class WorkspaceRegistryContract(unittest.TestCase):
    def test_production_pairs_have_complete_fixtures(self):
        tree = ast.parse(REGISTRY.read_text())
        expected = ast.parse('{adapter.KEY: adapter for adapter in (modules,)}', mode='eval').body
        values = assignments(tree, 'ADAPTERS')
        self.assertEqual(len(values), 1, 'ADAPTERS must have one static composition')
        self.assertFalse(any(isinstance(node, ast.Name) and node.id == 'ADAPTERS' and isinstance(node.ctx, ast.Load)
                             for node in ast.walk(tree)), 'unrecognized ADAPTERS mutation or alias')
        actual = values[0]
        self.assertIsInstance(actual, ast.DictComp)
        self.assertEqual(len(actual.generators), 1)
        iteration = actual.generators[0].iter
        self.assertIsInstance(iteration, ast.Tuple)
        self.assertTrue(iteration.elts, 'empty workspace composition')
        # Check the entire expression except the adapter module names.
        actual.generators[0].iter = expected.generators[0].iter
        self.assertEqual(ast.dump(actual), ast.dump(expected), 'unrecognized adapter composition')

        imports = {alias.asname or alias.name: alias.name for node in tree.body
                   if isinstance(node, ast.ImportFrom) and node.module == 'app.services' and node.level == 0
                   for alias in node.names}
        keys = []
        pairs = []
        for adapter in iteration.elts:
            self.assertIsInstance(adapter, ast.Name, 'register a production adapter module')
            self.assertIn(adapter.id, imports)
            module = ast.parse((SERVICES / (imports[adapter.id] + '.py')).read_text())
            [value] = assignments(module, 'KEY')
            key = ast.literal_eval(value)
            self.assertIsInstance(key, str)
            self.assertTrue(key)
            declaration = assignments(module, 'WORKSPACE_CONTRACT_VARIANTS')
            self.assertLessEqual(len(declaration), 1)
            variants = ast.literal_eval(declaration[0]) if declaration else (None,)
            self.assertIsInstance(variants, tuple)
            self.assertTrue(variants)
            if declaration:
                self.assertTrue(all(isinstance(variant, str) and variant for variant in variants))
            keys.append(key)
            pairs.extend((key, variant) for variant in variants)

        self.assertCountEqual(keys, set(keys), 'duplicate adapter key')
        self.assertCountEqual(pairs, set(pairs), 'duplicate adapter mode')
        self.assertCountEqual(json.loads(SHARED_KEYS.read_text()), keys, 'front/back adapter keys differ')
        self.assertEqual(CASES.keys(), set(pairs), 'missing or stale adapter/mode fixture')
        for pair in pairs:
            with self.subTest(pair=pair):
                self.assertEqual(CASES[pair].keys(), REQUIRED_FACTS.keys())
                for group, required in REQUIRED_FACTS.items():
                    self.assertEqual(CASES[pair][group].keys(), required, f'incomplete check {group}')
                    self.assertTrue(all(CASES[pair][group].values()), f'empty fact for check {group}')

    def test_private_chain_v2_covers_the_runtime_fixture_groups(self):
        self.assertEqual(CHAIN_V2_CASES.keys(), REQUIRED_FACTS.keys() - {'09'})
        for group, facts in CHAIN_V2_CASES.items():
            self.assertEqual(facts.keys(), REQUIRED_FACTS[group], group)
            self.assertEqual(len(facts['shape']['step_quotes']), 3, group)


if __name__ == '__main__':
    unittest.main()
