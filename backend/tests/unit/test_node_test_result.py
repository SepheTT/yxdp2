"""Real Node reporter counterexamples and wrapper wiring, without DB calls."""
from tests.support.node_test_result import assert_node_tests_passed
import importlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch


WRAPPERS = (
    ('test_workflow_form_page_frontend', 'WorkflowFormPageFrontendTests', 'test_shared_workflow_form_dom'),
    ('test_workflow_cards_runs_frontend', 'CardsRunsFrontendTests', 'test_projection_and_results_dom_zero_skips'),
    ('test_workflow_detail_runs_frontend', 'WorkflowDetailFrontendTests', 'test_fixed_workflow_input_guidance'),
    ('test_workflow_detail_runs_frontend', 'WorkflowDetailFrontendTests', 'test_publish_local_time_and_automatic_toast_expiry'),
    ('test_deep_retrieval_post_explain_failure', 'PostExplainDispatchTests', 'test_post_explain_transport_regressions'),
    ('test_authoring_walkthrough_ux', 'AuthoringWalkthroughFrontendTests', 'test_handling_model_and_professional_input_projection_zero_skips'),
    ('test_authoring_form_frontend', 'AuthoringFormFrontendTests', 'test_authoring_form_dom'),
    ('test_ability_details', 'AbilityDetailsFrontendTests', 'test_details_and_entry_dom'),
    ('test_authoring_annotation_user_facing', 'UserFacingAnnotationDOMTests', 'test_annotation_list_dom'),
    ('test_deep_retrieval_tool_deadline_closeout', 'DeadlineNodeAcceptanceTests', 'test_compiled_host_closeout_without_model_retry'),
    ('test_middle_retest_defects', 'RecognitionPolicyContractTests', 'test_node_consumer_contract_for_table_paragraph_and_heading'),
)


class NodeTestResultTests(unittest.TestCase):
    def run_fixture(self, reporter, outcome):
        node = os.environ.get('AGENT_RUNTIME_TEST_NODE_BIN') or shutil.which('node')
        self.assertTrue(node, 'Node is required; counterexamples must not skip')
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / 'fixture.test.cjs'
            fixture.write_text("const {test} = require('node:test');\n"
                "test('known passing name', () => {});\n" + {
                    'pass': '',
                    'fail': "test('known failing name', () => {throw new Error('intentional failure')});\n",
                    'skip': "test('known skipped name', {skip: true}, () => {});\n",
                }[outcome])
            return subprocess.run([node, '--test', '--test-reporter='+reporter, str(fixture)],
                capture_output=True, text=True, timeout=30)

    def test_actual_spec_and_tap_accept_passed_name(self):
        for reporter in ('spec', 'tap'):
            with self.subTest(reporter=reporter):
                result = self.run_fixture(reporter, 'pass')
                counts = assert_node_tests_passed(self, result, expected_names=('known passing name',))
                self.assertEqual(counts['tests'], 1)
                with self.assertRaises(AssertionError):
                    assert_node_tests_passed(self, result, expected_names=('missing name',))

    def assert_all_wrappers_reject(self, result):
        # TestResult catches subTest failures; calling methods directly would miss them.
        for module_name, class_name, method in WRAPPERS:
            with self.subTest(wrapper=module_name+'.'+method):
                module = importlib.import_module('tests.unit.'+module_name)
                case = getattr(module, class_name)(method)
                with patch('subprocess.run', return_value=result):
                    recorded = unittest.TestResult()
                    case.run(recorded)
                self.assertFalse(recorded.errors, recorded.errors)
                self.assertFalse(recorded.skipped, recorded.skipped)
                self.assertTrue(recorded.failures, 'wrapper accepted failing/skipped Node tests')

    def test_actual_one_failure_rejected_by_every_wrapper(self):
        for reporter in ('spec', 'tap'):
            with self.subTest(reporter=reporter):
                result = self.run_fixture(reporter, 'fail')
                self.assertNotEqual(result.returncode, 0)
                self.assert_all_wrappers_reject(result)
                # Counts must also reject failure even if the launcher reports success.
                result.returncode = 0
                self.assert_all_wrappers_reject(result)

    def test_actual_one_skip_with_success_exit_rejected_by_every_wrapper(self):
        for reporter in ('spec', 'tap'):
            with self.subTest(reporter=reporter):
                result = self.run_fixture(reporter, 'skip')
                self.assertEqual(result.returncode, 0)
                self.assert_all_wrappers_reject(result)

    def test_incomplete_empty_duplicate_cancelled_and_todo_summaries_rejected(self):
        for prefix in ('#', 'ℹ'):
            clean = {key: 0 for key in ('tests', 'pass', 'fail', 'cancelled', 'skipped', 'todo')}
            clean.update(tests=1, **{'pass': 1})
            invalid = [{}, dict(clean, tests=0, **{'pass': 0}), dict(clean, cancelled=1), dict(clean, todo=1)]
            invalid += [{key: value for key, value in clean.items() if key != missing} for missing in clean]
            for counts in invalid:
                with self.subTest(prefix=prefix, counts=counts):
                    output = '\n'.join(f'{prefix} {key} {value}' for key, value in counts.items())
                    with self.assertRaises(AssertionError):
                        assert_node_tests_passed(self, subprocess.CompletedProcess([], 0, output, ''))
            output = '\n'.join(f'{prefix} {key} {value}' for key, value in clean.items())
            with self.assertRaises(AssertionError):
                assert_node_tests_passed(self, subprocess.CompletedProcess([], 0, output+'\n'+output, ''))
