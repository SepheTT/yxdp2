"""Host record preflight must not waive declaration, bundle or script gates."""
from tests.support import test_env  # noqa: F401
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services.skill_service import _run_deep_agent_preflight


class RecordPreflightTests(unittest.TestCase):
    def version(self, root):
        return {
            'runtime_mode': 'deep_agent', 'execution_protocol': 'tool_runtime_v1',
            'bundle_root_path': root,
            'agent_policy_json': json.dumps({'max_steps': 12, 'sandbox_image': 'skill-runtime:latest'}),
            'input_schema_json': json.dumps({'fields': [{'key': 'encounter', 'type': 'encounter', 'required': True}]}),
            'output_schema_json': json.dumps({'fields': [], 'result_contract': {'kind': 'patient_record_report'}}),
            'authoring_meta_json': json.dumps({'evidence_required': True}),
            'tool_runtime_tools_json': json.dumps({'schema_version': 'tool_runtime_tools_v1',
                'enabled_tools': ['patient_record_read_original', 'search_skill_kb']}),
        }

    def test_invalid_record_declarations_are_still_rejected_with_available_sandbox(self):
        with tempfile.TemporaryDirectory() as root:
            for mutation in ('optional', 'multiple', 'no_context', 'no_evidence', 'unknown', 'server_owned', 'output_encounter'):
                value = self.version(root)
                if mutation in ('optional', 'multiple'):
                    schema = json.loads(value['input_schema_json'])
                    if mutation == 'optional': schema['fields'][0]['required'] = False
                    else: schema['fields'].append(deepcopy(schema['fields'][0]))
                    value['input_schema_json'] = json.dumps(schema)
                elif mutation == 'no_context': value['input_schema_json'] = '{"fields": []}'
                elif mutation == 'no_evidence': value['authoring_meta_json'] = '{}'
                elif mutation in ('unknown', 'server_owned'):
                    value['tool_runtime_tools_json'] = json.dumps(['invented' if mutation == 'unknown' else 'write_external_data'])
                else: value['output_schema_json'] = value['input_schema_json']
                with self.subTest(mutation=mutation), patch('app.services.skill_service.execute'), \
                     patch('subprocess.run', return_value=MagicMock(returncode=0)):
                    status, error = _run_deep_agent_preflight(MagicMock(), 'fixture', value)
                    self.assertEqual(status, 'failed')
                    self.assertTrue(error)

    def test_missing_bundle_and_referenced_script_are_still_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            for mutation in ('bundle', 'script'):
                value = self.version(root)
                if mutation == 'bundle': value['bundle_root_path'] = str(Path(root) / 'missing')
                else: value['logic_notes'] = 'Run /skill/scripts/missing.py'
                with self.subTest(mutation=mutation), patch('app.services.skill_service.execute'), \
                     patch('subprocess.run', return_value=MagicMock(returncode=0)):
                    status, error = _run_deep_agent_preflight(MagicMock(), 'fixture', value)
                    self.assertEqual(status, 'failed')
                    self.assertIn('bundle_root_path' if mutation == 'bundle' else 'referenced_skill_scripts', error)

    def test_node_or_code_requirement_still_checks_sandbox(self):
        with tempfile.TemporaryDirectory() as root:
            for capability in ('node_runtime', 'code_execution'):
                value = self.version(root)
                value['compatibility_report_json'] = json.dumps({'required_capabilities': [capability]})
                with self.subTest(capability=capability), patch('app.services.skill_service.execute'), \
                     patch('subprocess.run', return_value=MagicMock(returncode=1)):
                    status, error = _run_deep_agent_preflight(MagicMock(), 'fixture', value)
                    self.assertEqual(status, 'failed')
                    self.assertIn('sandbox image', error)
