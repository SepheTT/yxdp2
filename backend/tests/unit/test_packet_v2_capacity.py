"""Frozen route capacity, no changes to v1 estimators or global configuration."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from tests.support.packet_v2 import version, frozen, row, snapshot, preparation, ROUTE
from app.core.config import get_settings
from app.services import packet_v2_input as inputs
from app.services.packet_capacity import PacketBudget
from app.services.material_blocks.run_budget import CAL3_ESTIMATE, LEGACY_ESTIMATE, estimate_tokens
from app.services.tool_loop_budget import ToolLoopBudget, ToolLoopBudgetExceeded


def approved(window=262144, input_limit=200000, effective=200000, output=32768):
    return dict(accepted_input_tokens=input_limit,effective_input_tokens=effective,output_tokens=output,source='synthetic-approved',
        packet_v2=dict(context_window_tokens=window,engineering_input_cap=180000,
            max_tokens_semantics='total_output',chat_template_identity='synthetic-template/v1',
            temperature_range=[0,1],top_p_range=[.1,1],thinking_modes=['enabled','disabled'],
            thinking_transport='chat_template_kwargs'))


class CapacityTests(unittest.TestCase):
    def test_non_v2_packet_admission_follows_parent_estimate_policy(self):
        for text, fitting_policy, crossing_policy in (
                ('0' * 7000, LEGACY_ESTIMATE, CAL3_ESTIMATE),
                ('a' * 16000, CAL3_ESTIMATE, LEGACY_ESTIMATE)):
            for policy in (fitting_policy, crossing_policy):
                with self.subTest(policy=policy, fitting_policy=fitting_policy):
                    parent = ToolLoopBudget(get_settings())
                    parent.estimate_policy = policy
                    parent.frozen_limits = dict(model_name='qwen3.6-35b-a3b')
                    parent.max_input = 6500
                    messages = [dict(role='user', content=text)]
                    tools = [dict(type='function', function=dict(name='submit_packet'))]
                    payload = parent.payload(messages, tools, {})
                    fit = estimate_tokens(payload, policy) <= parent.max_input
                    self.assertEqual(fit, policy == fitting_policy)
                    budget = PacketBudget(parent)
                    if fit:
                        self.assertEqual(budget.reserve_attempt(payload), estimate_tokens(payload, policy))
                    else:
                        with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'input_cap'):
                            budget.reserve_attempt(payload)

    def freeze(self,capacity=None,runtime=None):
        from app.services.packet_v2_capacity import freeze_capacity
        cfg=deepcopy(version()['skill_config']['packet_runtime']);cfg.update(runtime or {})
        return freeze_capacity(SimpleNamespace(**ROUTE,model_capacity=capacity or approved()),cfg)

    def test_64k_128k_lower_route_and_output_reserve_boundaries(self):
        for w,b in ((65536,49152),(131072,114688),(262144,180000)):
            contract=self.freeze(approved(window=w))
            self.assertEqual(contract['input_budget'],b)
        self.assertEqual(self.freeze(approved(effective=30000))['input_budget'],30000)
        self.assertEqual(self.freeze(approved(window=65536),dict(output_reserve_tokens=20000))['input_budget'],45536)
        for cfg in (dict(max_tokens=32769),dict(output_reserve_tokens=32769),dict(output_reserve_tokens=100)):
            with self.assertRaises(ValueError):self.freeze(runtime=cfg)
        with self.assertRaises(ValueError):self.freeze(approved(window=16384))

    def test_supported_params_freeze_and_unsupported_rejected_before_send(self):
        from app.services.packet_v2_contract import RuntimeConfig
        cfg=version()['skill_config']['packet_runtime'];cfg.update(temperature=.8,top_p=.8,max_tokens=8192,thinking='disabled')
        RuntimeConfig.model_validate(cfg)
        cap=self.freeze(runtime=cfg)
        self.assertEqual(cap['generation_params']['temperature'],.8)
        self.assertEqual(cap['generation_params']['thinking'],'disabled')
        for update in (dict(temperature=1.1),dict(top_p=.05),dict(thinking='provider_default')):
            with self.assertRaises(ValueError):self.freeze(runtime=update)
        unsupported=approved();unsupported['packet_v2']['thinking_modes']=['enabled']
        with self.assertRaises(ValueError):self.freeze(unsupported,dict(thinking='disabled'))
        with self.assertRaisesRegex(ValueError,'capacity'):self.freeze(dict(accepted_input_tokens=200000,effective_input_tokens=180000,output_tokens=16384))

    def test_separate_total_output_reserve_visible_output_requires_verified_bound(self):
        c=approved();c['packet_v2']['max_tokens_semantics']='visible_output'
        with self.assertRaises(ValueError):self.freeze(c)
        c['packet_v2']['total_output_limit_tokens']=30000
        cap=self.freeze(c)
        self.assertEqual(cap['output_reserve_tokens'],30000)
        self.assertEqual(cap['generation_params']['max_tokens'],16384)
        with self.assertRaises(ValueError):self.freeze(c,dict(output_reserve_tokens=20000))

    def test_p2_3_one_count_receipt_admits_old_character_estimator_counterexample(self):
        from app.services.packet_v2_capacity import count_request
        from tokenizers import Tokenizer,models,pre_tokenizers
        encoder=Tokenizer(models.WordLevel({'[UNK]':0,'hello':1,'world':2},unk_token='[UNK]'));encoder.pre_tokenizer=pre_tokenizers.Whitespace()
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'tokenizer.json';encoder.save(str(path))
            f=frozen();f['tokenizer_artifact']=dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            capacity=approved(effective=100000);capacity['packet_v2']['tokenizer_sha256']=f['tokenizer_artifact']['sha256']
            f['capacity_contract']=self.freeze(capacity,dict(tokenizer=dict(bundle_path='tokenizer.json',sha256=f['tokenizer_artifact']['sha256'])))
            messages=[dict(role='user',content='hello world '*40000)]
            receipt=count_request(f,messages)
            self.assertLess(receipt['input_upper_tokens'],100000)
            parent=ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=100000))
            parent.estimate_policy=CAL3_ESTIMATE
            budget=PacketBudget(parent)
            budget.packet_v2_snapshot=f
            budget.packet_count_receipt=receipt
            payload=dict(messages=messages,max_tokens=16384)
            self.assertGreater(estimate_tokens(payload,CAL3_ESTIMATE),budget.max_input)
            self.assertGreater(estimate_tokens(payload,LEGACY_ESTIMATE),budget.max_input)
            self.assertEqual(budget.reserve_attempt(payload),receipt['input_upper_tokens'])
            self.assertEqual(budget.total_input,receipt['input_upper_tokens'])
            wrong=deepcopy(payload);wrong['messages'][0]['content']+='changed'
            with self.assertRaises(ValueError):budget.reserve_attempt(wrong)

    def test_exact_token_count_uses_individual_gil_releasing_batches(self):
        from tokenizers import Tokenizer, models, pre_tokenizers
        messages = [dict(role='system', content='hello'), dict(role='user', content='hello world world')]
        encoder = Tokenizer(models.WordLevel({'[UNK]':0,'hello':1,'world':2,'[PAD]':3},unk_token='[UNK]'))
        encoder.pre_tokenizer = pre_tokenizers.Whitespace()
        encoder.enable_padding(pad_token='[PAD]', pad_id=3)
        expected = sum(len(encoder.encode(m['content'])) for m in messages)
        self.assertNotEqual(sum(map(len, encoder.encode_batch([m['content'] for m in messages]))), expected)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'tokenizer.json'
            encoder.save(str(path))
            asset = dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            observed = SimpleNamespace(encode_batch=unittest.mock.Mock(wraps=encoder.encode_batch))
            with patch.object(inputs, '_tokenizer', return_value=observed):
                self.assertEqual(inputs.input_upper(messages, asset), inputs.math.ceil(1.02*(expected+64))+2048)
        self.assertEqual([c.args for c in observed.encode_batch.call_args_list],
            [([m['content']],) for m in messages])

    def test_count_is_exact_boundary_and_margin_once(self):
        from app.services.packet_v2_capacity import count_request, admit_count
        f=frozen();f['capacity_contract']=self.freeze()
        receipt=count_request(f,[dict(role='user',content='synthetic')])
        cap=deepcopy(f['capacity_contract']);cap['input_budget']=receipt['input_upper_tokens']
        admit_count(cap,receipt)
        cap['input_budget']-=1
        with self.assertRaises(Exception):admit_count(cap,receipt)
        self.assertEqual(receipt['reserved_tokens'],receipt['input_upper_tokens']+16384)

    def test_256k_capacity_metadata_does_not_change_messages_or_page_boundaries(self):
        rows=[row(i) for i in range(1,6)];s=snapshot(rows);p=preparation(rows);f=frozen()
        before=inputs.pages(f,s,p,input_cap=180000)['pages']
        f['capacity_contract']=self.freeze()
        after=inputs.pages(f,s,p,input_cap=180000)['pages']
        self.assertEqual([p['target_pairs'] for p in before],[p['target_pairs'] for p in after])
        self.assertEqual([p['request']['messages'] for p in before],[p['request']['messages'] for p in after])

    def test_planning_skips_manifests_for_pages_over_capacity(self):
        from app.services import packet_v2_background
        records = [row(i) for i in range(1, 4)]
        f, s, p = frozen(), snapshot(records), preparation(records)
        with patch.object(packet_v2_background, 'serialize_spans', wraps=packet_v2_background.serialize_spans) as spans:
            plan = inputs.pages(f, s, p, input_cap=1)
        self.assertEqual(plan['pages'], [])
        self.assertTrue(plan['blocked_pairs'])
        self.assertEqual({pair['code'] for pair in plan['blocked_pairs']}, {'packet_single_object_capacity_blocked'})
        spans.assert_not_called()

    def test_planning_counts_identical_lossless_candidate_bytes_once(self):
        from app.services import packet_v2_background, packet_v2_capacity
        from app.services.packet_v2_required_sources import VERSION
        records = [row(i) for i in range(1, 4)]
        f, s, p = frozen(), snapshot(records), preparation(records)
        f['background_encoding'] = packet_v2_background.ENCODING
        f['capacity_contract']['input_budget'] = 1
        ids = list(s['object_ids'])
        reasons = {oid: ['source_set:test'] for oid in ids}
        p['required_sources'] = dict(schema_version=VERSION, rows={oid: [] for oid in ids},
            by_object={oid: dict(row_ids=ids, reasons=reasons, complete=True) for oid in ids})
        with patch.object(packet_v2_capacity, 'count_request', wraps=packet_v2_capacity.count_request) as count:
            plan = inputs.pages(f, s, p, input_cap=1)
        self.assertEqual(plan['pages'], [])
        wires = [call.args[1][1]['content'] for call in count.call_args_list]
        self.assertEqual(count.call_count, len(set(wires)))

    def test_planning_keeps_only_final_manifests_with_identical_seals(self):
        from app.services import packet_v2_background
        records = [row(i) for i in range(1, 4)]
        f, s, p = frozen(), snapshot(records), preparation(records)
        with patch.object(packet_v2_background, 'serialize_spans', wraps=packet_v2_background.serialize_spans) as spans:
            plan = inputs.pages(f, s, p, input_cap=180000)
        self.assertTrue(plan['pages'])
        self.assertEqual(spans.call_count, len(plan['pages']))
        for page in plan['pages']:
            self.assertEqual(page['request'], inputs.request(f, s, p, page['target_pairs']))

    def test_resolve_rejects_capacity_drift_even_without_registry_version_bump(self):
        from app.services import packet_v2_contract as contract
        from app.core.config import get_settings
        from contextlib import nullcontext
        f=frozen()
        target=SimpleNamespace(**ROUTE,model_capacity=deepcopy(__import__('tests.support.packet_v2',fromlist=['CAPACITY']).CAPACITY),api_base='http://127.0.0.1:9',api_key='')
        target.model_capacity['packet_v2']['context_window_tokens']=65536
        with patch('app.core.database.get_conn',return_value=nullcontext(None)),patch('app.services.patient_record_run_context.start_run_context'),patch('app.services.patient_record_processing.processing_policy'),patch('app.services.llm_registry_service.resolve_provider_for_model_name',return_value=target):
            with self.assertRaisesRegex(ValueError,'frozen_capacity_changed'):
                contract.resolve_target(f,run_id=f['run_id'],source_context={},settings=get_settings())

    def test_256k_baseline_wire_generation_is_byte_identical(self):
        from app.services.packet_v2_capacity import payload_for
        from app.llm.request_options import apply_llm_request_options
        f=frozen();messages=[dict(role='user',content='合成原始请求')]
        old=dict(model=f['runtime_config']['model'],messages=messages,temperature=.3,top_p=.95,max_tokens=16384,response_format=dict(type='json_object'))
        apply_llm_request_options(old,model_name=f['runtime_config']['model'],qwen36_thinking_mode='enabled',reasoning_split=True)
        # The shared builder now writes both Qwen3.6 transports; a v2 route
        # sends only the single transport its approved policy names.
        old.pop('enable_thinking')
        self.assertEqual(json.dumps(old,ensure_ascii=False),json.dumps(payload_for(f,messages),ensure_ascii=False))

    def test_route_owns_tokenizer_and_old_capacityless_v2_cannot_resume(self):
        from app.services.per_check_packet_contract import validate_packet_snapshot,digest
        with self.assertRaisesRegex(ValueError,'tokenizer_not_approved'):
            self.freeze(runtime=dict(tokenizer=dict(bundle_path='tokenizer.json',sha256='0'*64)))
        f=frozen();del f['capacity_contract']
        f['packet_spec_hash']=digest({k:v for k,v in f.items() if k not in ('run_id','packet_spec_hash','snapshot_hash')})
        f['snapshot_hash']=digest({k:v for k,v in f.items() if k!='snapshot_hash'})
        with self.assertRaisesRegex(ValueError,'capacity_snapshot_required'):
            validate_packet_snapshot(f,run_id=f['run_id'],version_id=f['skill_version_id'])
