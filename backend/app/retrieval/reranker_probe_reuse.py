"""Opt-in first-probe reuse for verified FlagEmbedding 1.4.0 runtimes.

Only compute_score_single_gpu is adapted from
FlagEmbedding/inference/reranker/encoder_only/base.py (MIT).
The sole scoring change retains the successful probe and starts after it.
No shared library/class is patched; no score survives across requests.

MIT License

Copyright (c) 2022 staoxiao

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""
from __future__ import annotations

import hashlib
import inspect
from importlib.metadata import version
from pathlib import Path
from typing import Any, List, Union, Tuple, Optional

import numpy as np
import torch
from tqdm import tqdm, trange
from FlagEmbedding.inference.reranker.encoder_only.base import BaseReranker, sigmoid

SUPPORTED_VERSIONS = {"FlagEmbedding": "1.4.0", "transformers": "4.57.6"}
SUPPORTED_TORCH_BY_DEVICE = {"mps": "2.10.0", "cpu": "2.13.0"}
UPSTREAM_SHA256 = "26b993fd9d8b442327d6727e203f343cf4dcc3df6125d7a621a38163a00b647e"


def assert_probe_reuse_compatible(*, device: str = "mps") -> None:
    for package, expected in SUPPORTED_VERSIONS.items():
        if version(package) != expected:
            raise RuntimeError(f"reranker_probe_reuse_unsupported_version:{package}")
    expected_torch = SUPPORTED_TORCH_BY_DEVICE.get(device)
    if expected_torch is None or version("torch") != expected_torch:
        raise RuntimeError("reranker_probe_reuse_unsupported_version:torch")
    source = Path(inspect.getfile(BaseReranker))
    if hashlib.sha256(source.read_bytes()).hexdigest() != UPSTREAM_SHA256:
        raise RuntimeError("reranker_probe_reuse_upstream_source_mismatch")


class ProbeReuseReranker(BaseReranker):
    def __init__(self, *args: Any, **kwargs: Any):
        # Fail before loading a model; never assume a new dependency is compatible.
        self.pool = None  # Upstream destructor also runs after a rejected init.
        assert_probe_reuse_compatible()
        super().__init__(*args, **kwargs)

    @torch.no_grad()
    def compute_score_single_gpu(
        self,
        sentence_pairs: Union[List[Tuple[str, str]], Tuple[str, str]],
        batch_size: Optional[int] = None,
        query_max_length: Optional[int] = None,
        max_length: Optional[int] = None,
        normalize: Optional[bool] = None,
        device: Optional[str] = None,
        **kwargs: Any
    ) -> List[float]:
        """_summary_

        Args:
            sentence_pairs (Union[List[Tuple[str, str]], Tuple[str, str]]): Input sentence pairs to compute scores.
            batch_size (Optional[int], optional): Number of inputs for each iter. Defaults to :data:`None`.
            query_max_length (Optional[int], optional): Maximum length of tokens of queries. Defaults to :data:`None`.
            max_length (Optional[int], optional): Maximum length of tokens. Defaults to :data:`None`.
            normalize (Optional[bool], optional): If True, use Sigmoid to normalize the results. Defaults to :data:`None`.
            device (Optional[str], optional): Device to use for computation. Defaults to :data:`None`.

        Returns:
            List[float]: Computed scores of queries and passages.
        """
        if batch_size is None: batch_size = self.batch_size
        if max_length is None: max_length = self.max_length
        if query_max_length is None:
            if self.query_max_length is not None:
                query_max_length = self.query_max_length
            else:
                query_max_length = max_length * 3 // 4
        if normalize is None: normalize = self.normalize

        if device is None:
            device = self.target_devices[0]

        if device == "cpu": self.use_fp16 = False
        if self.use_fp16: self.model.half()

        self.model.to(device)
        self.model.eval()

        assert isinstance(sentence_pairs, list)
        if isinstance(sentence_pairs[0], str):
            sentence_pairs = [sentence_pairs]

        # tokenize without padding to get the correct length
        all_inputs = []
        for start_index in trange(0, len(sentence_pairs), batch_size, desc="pre tokenize",
                                  disable=len(sentence_pairs) < batch_size):
            sentences_batch = sentence_pairs[start_index:start_index + batch_size]
            queries = [s[0] for s in sentences_batch]
            passages = [s[1] for s in sentences_batch]
            queries_inputs_batch = self.tokenizer(
                queries,
                return_tensors=None,
                add_special_tokens=False,
                max_length=query_max_length,
                truncation=True,
                **kwargs
            )['input_ids']
            passages_inputs_batch = self.tokenizer(
                passages,
                return_tensors=None,
                add_special_tokens=False,
                max_length=max_length,
                truncation=True,
                **kwargs
            )['input_ids']
            for q_inp, d_inp in zip(queries_inputs_batch, passages_inputs_batch):
                item = self.tokenizer.prepare_for_model(
                    q_inp,
                    d_inp,
                    truncation='only_second',
                    max_length=max_length,
                    padding=False,
                )
                all_inputs.append(item)
        # sort by length for less padding
        length_sorted_idx = np.argsort([-len(x['input_ids']) for x in all_inputs])
        all_inputs_sorted = [all_inputs[i] for i in length_sorted_idx]

        # adjust batch size
        flag = False
        while flag is False:
            try:
                test_inputs_batch = self.tokenizer.pad(
                    all_inputs_sorted[:min(len(all_inputs_sorted), batch_size)],
                    padding=True,
                    return_tensors='pt',
                    **kwargs
                ).to(device)
                scores = self.model(**test_inputs_batch, return_dict=True).logits.view(-1, ).float()
                flag = True
            except RuntimeError as e:
                batch_size = batch_size * 3 // 4
            except torch.cuda.OutOfMemoryError as e:
                batch_size = batch_size * 3 // 4

        # The successful memory probe is already the first scored batch.
        all_scores = scores.cpu().numpy().tolist()
        for start_index in tqdm(range(batch_size, len(all_inputs_sorted), batch_size), desc="Compute Scores",
                                disable=len(all_inputs_sorted) < batch_size):
            sentences_batch = all_inputs_sorted[start_index:start_index + batch_size]
            inputs = self.tokenizer.pad(
                sentences_batch,
                padding=True,
                return_tensors='pt',
                **kwargs
            ).to(device)

            scores = self.model(**inputs, return_dict=True).logits.view(-1, ).float()
            all_scores.extend(scores.cpu().numpy().tolist())

        all_scores = [all_scores[idx] for idx in np.argsort(length_sorted_idx)]

        if normalize:
            all_scores = [sigmoid(score) for score in all_scores]

        return all_scores


def score_existing(reranker, pairs, **kwargs):
    """Request-local method choice; one existing model, no class/environment mutation."""
    if type(reranker) is not BaseReranker or reranker.use_fp16:
        raise RuntimeError("reranker_probe_reuse_unverified_runtime")
    devices = reranker.target_devices
    if devices not in (["mps"], ["cpu"]):
        raise RuntimeError("reranker_probe_reuse_unverified_runtime")
    device = devices[0]
    assert_probe_reuse_compatible(device=device)
    if isinstance(pairs[0], str):
        pairs = [pairs]
    detailed = reranker.get_detailed_inputs(pairs)
    return ProbeReuseReranker.compute_score_single_gpu(
        reranker, detailed, device=device, **kwargs)
