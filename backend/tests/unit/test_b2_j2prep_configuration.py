"""Pure draft/probe preparation verification. Never invoke the probe entrypoint."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('prepared_probe_r3', ROOT/'tasks/b2-runtime/gate/probe-thinking-budget.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class ProbePreparationTests(unittest.TestCase):
    def test_wire_shape_matches_existing_packet_owner_not_nested_sdk_options(self):
        variants = probe.payloads('synthetic-allowed')
        self.assertEqual(len(variants), 3)
        self.assertEqual([p['max_tokens'] for _, p in variants], [32, 32, 32])
        self.assertEqual([p.get('thinking_budget') for _, p in variants], [None, 32, 128])
        self.assertEqual([p['enable_thinking'] for _, p in variants], [False, True, True])
        self.assertTrue(all('chat_template_kwargs' not in p and 'thinking_budget' not in p['extra_body'] for _, p in variants))
        self.assertTrue(all(p['stream'] is False for _, p in variants))

    def test_bound_cannot_be_claimed_from_small_requested_cap(self):
        template = json.loads((ROOT/'tasks/b2-runtime/gate/probe-thinking-budget-bound.example.json').read_text())
        with self.assertRaisesRegex(ValueError, 'reviewed_relay_total_output_bound_required'):
            probe.validate_bound(template, template['route'], probe.payloads('synthetic'))
        with TemporaryDirectory() as d:
            evidence = Path(d)/'synthetic-bound.txt'; evidence.write_text('synthetic only, no relay proof')
            template.update(total_output_bound_tokens=256, reviewed_by='synthetic-test',
                evidence_path=str(evidence), evidence_sha256=hashlib.sha256(evidence.read_bytes()).hexdigest())
            cap, ceiling = probe.validate_bound(template, template['route'], probe.payloads('synthetic'))
            self.assertEqual(cap, 256)
            self.assertLess(ceiling, 3000)
            template['total_output_bound_tokens'] = 4096
            with self.assertRaisesRegex(ValueError, 'probe_hard_bound_not_below_3000'):
                probe.validate_bound(template, template['route'], probe.payloads('synthetic'))

    def test_usage_counts_reasoning_once_and_reports_exceedance(self):
        body = dict(choices=[dict(message=dict(content='{"answer":0}', reasoning_content='synthetic'), finish_reason='stop')],
            usage=dict(prompt_tokens=10, completion_tokens=100, total_tokens=110,
                       completion_tokens_details=dict(reasoning_tokens=80)))
        payload = probe.payloads('synthetic')[1][1]
        value = probe.metrics('budget_32', 200, body, payload)
        self.assertEqual(value['accounted_tokens'], 110)
        self.assertEqual(value['visible_tokens'], 20)
        self.assertTrue(value['completion_exceeds_max_tokens'])
        self.assertTrue(value['reasoning_exceeds_requested_budget'])
        self.assertEqual(probe.classify([value]), 'requested_cap_exceeded_or_bucketed')
        self.assertNotIn('synthetic', json.dumps(value))

    def test_missing_usage_is_unknown_and_http_error_has_no_error_body(self):
        payload = probe.payloads('synthetic')[0][1]
        for body in ({}, {'error': {'message': 'sensitive-body'}}, {'usage': [], 'choices': 'invalid'}):
            value = probe.metrics('disabled', 400, body, payload)
            self.assertIsNone(value['reasoning_tokens'])
            self.assertIsNone(value['accounted_tokens'])
            self.assertNotIn('sensitive-body', json.dumps(value))
            self.assertEqual(value['http_status'], 400)


class CapacityDraftTests(unittest.TestCase):
    def test_complete_payload_preserves_all_legacy_capacity_keys(self):
        from app.services.runtime_limits import validate_capacity, capacity_limits, admit_target_payload
        from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET
        before = json.loads((ROOT/'tasks/b2-runtime/r3-evidence/route-metadata.json').read_text())['target']['model_capacity']
        payload = json.loads((ROOT/'tasks/b2-runtime/approval-patch-draft.json').read_text())
        self.assertEqual(set(payload), {'model_capacity'})
        after = validate_capacity(payload['model_capacity'])
        self.assertEqual({k:v for k,v in after.items() if k != 'packet_v2'}, before)
        a, b = (SimpleNamespace(model_capacity=v, source_context=None) for v in (before, after))
        self.assertEqual(capacity_limits(a), capacity_limits(b))
        token = ACTIVE_TOOL_LOOP_BUDGET.set(None)
        try:
            with patch('app.services.runtime_limits.target_run_limits', return_value=None):
                p1 = dict(max_tokens=50000, messages=[dict(role='user', content='synthetic')]); p2 = deepcopy(p1)
                self.assertEqual(admit_target_payload(a, p1), admit_target_payload(b, p2))
                self.assertEqual(p1, p2)
                self.assertEqual(p2['max_tokens'], 16384)
        finally:
            ACTIVE_TOOL_LOOP_BUDGET.reset(token)

    def test_packet_profiles_validate_but_do_not_claim_live_approval(self):
        from app.services.packet_v2_capacity import freeze_capacity
        from app.services.packet_v2_contract import approved_generation_defaults, RuntimeConfig
        value = json.loads((ROOT/'tasks/b2-runtime/approval-patch-draft.json').read_text())['model_capacity']
        cfg = dict(approved_generation_defaults(value['packet_v2']['authoring_defaults']), model='synthetic')
        frozen = freeze_capacity(SimpleNamespace(model_capacity=value), cfg)
        self.assertEqual(frozen['input_budget'], 100000)
        self.assertEqual(frozen['output_reserve_tokens'], 278528)
        self.assertNotIn('thinking_budget', frozen['request_options'])
        stage = deepcopy(cfg); stage.update({k:v for k,v in cfg['narrative_preparation'].items()
            if k in ('thinking','thinking_budget','max_tokens','output_reserve_tokens') and v is not None})
        runtime = RuntimeConfig.model_validate(stage).model_dump()
        extracted = freeze_capacity(SimpleNamespace(model_capacity=value), runtime)
        self.assertEqual(extracted['output_reserve_tokens'], 8192)
        self.assertFalse(extracted['request_options']['enable_thinking'])


if __name__ == '__main__':
    unittest.main()
