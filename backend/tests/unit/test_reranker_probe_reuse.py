"""Real adapter algorithm; fake tokenizer/model boundary, no weights or services."""
import copy
import math
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import torch
from FlagEmbedding.inference.reranker.encoder_only.base import BaseReranker
from app.retrieval import reranker as runtime
from app.retrieval import reranker_probe_reuse as adapter


class Batch(dict):
    def to(self, _device):
        return self


class Tokenizer:
    def __call__(self, texts, **kwargs):
        # Distinct content and length; obey the requested existing truncation.
        return {'input_ids': [[ord(c) for c in t][:kwargs['max_length']] for t in texts]}

    def prepare_for_model(self, q, d, **kwargs):
        ids = q + d[:max(0, kwargs['max_length'] - len(q))]
        return {'input_ids': ids, 'attention_mask': [1] * len(ids)}

    def pad(self, items, **kwargs):
        length = max(len(i['input_ids']) for i in items)
        return Batch({key: torch.tensor([i[key]+[0]*(length-len(i[key])) for i in items])
                      for key in ['input_ids', 'attention_mask']})


class Model:
    def __init__(self, fail_above=None):
        self.inputs = []
        self.fail_above = fail_above
        self.training = True

    def to(self, _device):
        return self

    def eval(self):
        self.training = False
        return self

    def __call__(self, **kw):
        ids = kw['input_ids']
        self.inputs.append({'ids': ids.tolist(), 'mask': kw['attention_mask'].tolist(),
                            'failed': self.fail_above is not None and len(ids) > self.fail_above})
        if self.inputs[-1]['failed']:
            raise RuntimeError('simulated allocation failure')
        return SimpleNamespace(logits=ids.float().sum(dim=1) / 10000)


def fixture(cls, fail_above=None):
    obj = object.__new__(cls)
    obj.pool = None
    obj.batch_size, obj.max_length, obj.query_max_length = 128, 512, None
    obj.normalize, obj.use_fp16, obj.target_devices = False, False, ['cpu']
    obj.tokenizer, obj.model = Tokenizer(), Model(fail_above)
    return obj


def pairs(n):
    return [('query', f'{i:04}-' + 'x' * ((i * 17) % 47 + 1)) for i in range(n)]


class ProbeReuseTests(unittest.TestCase):
    def test_single_boundary_multibatch_tail_and_input_order(self):
        for count in [1, 36, 127, 128, 129, 257]:
            with self.subTest(count=count):
                old, new = fixture(BaseReranker), fixture(adapter.ProbeReuseReranker)
                source = pairs(count)
                before = copy.deepcopy(source)
                expected = old.compute_score_single_gpu(source, normalize=True)
                actual = new.compute_score_single_gpu(source, normalize=True)
                self.assertEqual(actual, expected)
                self.assertEqual(source, before)
                self.assertEqual(len(actual), count)
                self.assertTrue(all(math.isfinite(x) for x in actual))
                self.assertEqual(len(new.model.inputs), math.ceil(count / 128))
                self.assertEqual(len(old.model.inputs), len(new.model.inputs)+1)
                self.assertEqual(old.model.inputs[0], old.model.inputs[1])
                self.assertEqual(old.model.inputs[1:], new.model.inputs)
                self.assertFalse(new.model.training)

    def test_failed_probe_reduces_batch_without_using_failed_scores(self):
        old, new = fixture(BaseReranker, 96), fixture(adapter.ProbeReuseReranker, 96)
        self.assertEqual(old.compute_score_single_gpu(pairs(129)), new.compute_score_single_gpu(pairs(129)))
        self.assertEqual([len(v['ids']) for v in new.model.inputs], [128, 96, 33])
        self.assertEqual([v['failed'] for v in new.model.inputs], [True, False, False])
        self.assertEqual(old.model.inputs[2:], new.model.inputs[1:])

    def test_single_pair_form_normalization_and_no_cross_request_reuse(self):
        old, new = fixture(BaseReranker), fixture(adapter.ProbeReuseReranker)
        for value in [['first', 'text'], ['different', 'source']]:
            self.assertEqual(old.compute_score_single_gpu(value), new.compute_score_single_gpu(value))
        self.assertEqual(len(new.model.inputs), 2)
        self.assertNotEqual(new.model.inputs[0], new.model.inputs[1])

    def test_verified_cpu_runtime_reuses_the_first_batch(self):
        versions = {'FlagEmbedding': '1.4.0', 'torch': '2.13.0', 'transformers': '4.57.6'}
        old, new = fixture(BaseReranker), fixture(BaseReranker)
        source = pairs(36)
        expected = old.compute_score_single_gpu(source, normalize=True)
        with patch.object(adapter, 'version', side_effect=versions.__getitem__), \
                patch.object(BaseReranker, 'get_detailed_inputs', side_effect=lambda values: values):
            actual = adapter.score_existing(new, source, normalize=True)
        self.assertEqual(actual, expected)
        self.assertEqual(len(old.model.inputs), 2)
        self.assertEqual(len(new.model.inputs), 1)
        self.assertEqual(new.model.inputs[0], old.model.inputs[0])

    def test_unverified_cpu_torch_version_remains_rejected(self):
        versions = {'FlagEmbedding': '1.4.0', 'torch': '2.12.0', 'transformers': '4.57.6'}
        with patch.object(adapter, 'version', side_effect=versions.__getitem__):
            with self.assertRaisesRegex(RuntimeError, 'unsupported_version:torch'):
                adapter.score_existing(fixture(BaseReranker), pairs(1))

    def test_dependency_guard_rejects_version_and_source_before_loading(self):
        with patch.object(adapter, 'version', return_value='unknown'), patch.object(BaseReranker, '__init__') as load:
            with self.assertRaisesRegex(RuntimeError, 'unsupported_version'):
                adapter.ProbeReuseReranker('not-downloaded')
            load.assert_not_called()
        with patch.object(adapter, 'UPSTREAM_SHA256', 'modified'), patch.object(BaseReranker, '__init__') as load:
            with self.assertRaisesRegex(RuntimeError, 'source_mismatch'):
                adapter.ProbeReuseReranker('not-downloaded')
            load.assert_not_called()

    def test_default_off_and_explicit_loader_wiring(self):
        for enabled in [False, True]:
            with self.subTest(enabled=enabled), patch.object(runtime, '_reranker', None), patch.object(runtime, '_reranker_load_failed', False), patch.object(runtime, 'get_settings', return_value=SimpleNamespace(reranker_model_name='same', reranker_use_fp16=False, reranker_reuse_probe_enabled=enabled)), patch('FlagEmbedding.FlagReranker') as old, patch.object(adapter, 'ProbeReuseReranker') as new:
                runtime._get_reranker()
                old.assert_called_once_with('same', use_fp16=False)
                new.assert_not_called()

    def test_config_default_is_disabled(self):
        from app.core import config
        with patch.dict('os.environ', {'RERANKER_REUSE_PROBE_ENABLED': 'false',
                                    'SOURCE_QA_CPU_PROBE_REUSE_ENABLED': 'false'}):
            config._get_settings_cached.cache_clear()
            self.assertFalse(config.get_settings().reranker_reuse_probe_enabled)
            self.assertFalse(config.get_settings().source_qa_cpu_probe_reuse_enabled)
        config._get_settings_cached.cache_clear()


if __name__ == '__main__':
    unittest.main()
