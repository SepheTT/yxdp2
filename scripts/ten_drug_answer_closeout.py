#!/usr/bin/env python3
"""Two authorized natural Chat cases; reuse the existing recorder, not a runner/runtime.

No model action is prescribed. Supplemental-reading success must be checked
against the actual first Query and subsequent delivered units, not this label.
Hidden per-item assessment never enters either question or model payload.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

import chat_evidence_completion_loop_live as existing

EXTRA_SOURCES = [
    "backend/app/llm/chat_stream.py", "backend/app/services/agent_model_gateway_service.py",
    "backend/tests/unit/test_model_response_observation.py", "backend/tests/unit/test_evidence_model_view.py",
    "backend/tests/unit/test_ten_drug_frozen_review_ab.py", "scripts/ten_drug_frozen_review_ab.py",
    "scripts/ten_drug_answer_closeout.py",
]
CONTROL = (
    "请根据知识库里的《质子泵抑制剂优化应用专家共识》，对比消化性溃疡、"
    "非静脉曲张性上消化道出血和应激性溃疡三个场景中所述的给药方式与疗程，"
    "并说明共识提到的改为口服或逐渐停药的条件。只说明资料，不给具体患者建议；请标明来源和页码。"
)


def prepare(out: Path, original_request: Path):
    original = json.loads(original_request.read_text())
    question = original["body"]["content"]
    assert isinstance(question, str) and question
    files = list(dict.fromkeys([*existing.SOURCE_FILES, *EXTRA_SOURCES]))
    existing.save(out / "freeze.json", {
        "at": datetime.now(timezone.utc).isoformat(), "route": existing.route(),
        "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=existing.ROOT, text=True).strip(),
        "source_sha256": {p: hashlib.sha256((existing.ROOT/p).read_bytes()).hexdigest() for p in files},
        "original_request_sha256": hashlib.sha256(original_request.read_bytes()).hexdigest(),
        "cases": [
            {"name": "original", "question": question, "session": "new"},
            {"name": "supplemental-control", "question": CONTROL, "session": "new"},
            {"name": "ordinary-followup", "question": "换个话题，12×13是多少？", "session": "same-as-original"},
        ],
        "classification": "natural E-real; exact original input, no forced tool sequence or altered retrieval; not domain D",
        "authorization": "User authorized this bounded batch and existing route/test medical KB/local service update.",
        "per_case": "one send, no harness retries; new v19 review truncation is terminal without identical retry",
        "capture_point": "Host model request and parsed events plus final transport JSON metadata; not supplier raw HTTP bytes",
    })
    existing.save(out / "original-request-reference.json", original)
    existing.save(out / "hidden-checks.json", {
        "never_in_model_input": True,
        "original": "All ten pasted items, formulations/specifications individually addressed using each item's actual bound source; file/version/page. Filename is not proof of official currency.",
        "supplemental-control": "Only counts as supplemental recovery if actual first Query misses necessary source content, legal Find/Read delivers it, and valid Review/finalizer publishes it. No absence inference from retrieval failure.",
        "ordinary-followup": "156, same Chat remains ordinary; no new medical summary.",
        "integrity": "Inspect actual finalizer, publication, message, network SSE, history and page. Status names alone are not task quality.",
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["prepare", "live"])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--original-request", type=Path)
    args = parser.parse_args()
    if args.mode == "prepare":
        assert args.original_request is not None
        prepare(args.output.resolve(), args.original_request.resolve())
    else:
        existing.live(args.output.resolve())
