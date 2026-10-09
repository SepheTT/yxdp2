"""Offline paired Query replay. Requires isolated tests bootstrap; no model calls.

Temporarily wraps domain functions with perf_counter; no production logging.
Run with the backend test environment and an explicit disposable TEST_PG_DSN.
"""
from pathlib import Path
import hashlib
import json
import os
import statistics
import subprocess
import time
import types
from unittest.mock import patch

if not os.environ.get("TEST_PG_DSN"):
    raise SystemExit("An explicit isolated TEST_PG_DSN is required")

from tests.unit.test_deep_retrieval_query_step import replay_query, result_bytes, receipt_bytes
from app.services import agent_controlled_excerpt_tool_service as after
from app.services import document_source_limited_explanation_service as review
from tests.unit.test_deep_retrieval_reviewer_reserve import trace_replay

BASE = "1bc0c3c777bfbdafb60971feea6b46d8eb66c682"
source = subprocess.check_output([
    "git", "show", f"{BASE}:backend/app/services/agent_controlled_excerpt_tool_service.py"
], text=True)
before = types.ModuleType("query_step_baseline")
exec(compile(source, "query_step_baseline.py", "exec"), before.__dict__)
output = Path("tasks/platform-capability/deep-retrieval-pr4b-reviewer-reserve.evidence")
output.mkdir(parents=True, exist_ok=True)
records, equivalence, stages, overhead = [], [], [], []


def run(n, service, *, instrument=False, measurement=False):
    timers = {}
    def observe(stack, module, invocation):
        # Only record invocation identity, stage, milliseconds and counts.
        names = ["execute_controlled_excerpt_tool"]
        if instrument:
            names += ["_contract", "_budgeted_result", "_maximum_reviewer_input_bytes",
                      "build_isolated_review_context", "project_isolated_review_agent_context",
                      "build_explanation_candidate", "source_coverage", "_json_bytes",
                      "_fixed_terminal", "fixed_controlled_excerpt_result", "_measure_next_input"]
        targets = [(module, name, name) for name in names]
        if instrument:
            targets += [(review, name, "review."+name) for name in (
                "_object_hash", "_validate_full_unit", "controlled_scope_documents",
                "evidence_model_view", "with_evidence_model_view", "with_uniform_review_schema",
                "with_host_bound_review_decisions", "_validated_review_context_binding", "_review_source_input")]
            targets += [(review.copy, "deepcopy", "copy.deepcopy"), (review.json, "dumps", "json.dumps")]
        if instrument and hasattr(module, "_ReviewerShapeBytes"):
            targets += [(module._ReviewerShapeBytes, name, "shape."+name) for name in ("__init__", "measure")]
        for target, name, stage_name in targets:
            original = getattr(target, name)
            def wrapped(*args, _name=stage_name, _fn=original, **kwargs):
                start = time.perf_counter()
                try:
                    return _fn(*args, **kwargs)
                finally:
                    value = timers.setdefault(_name, [0., 0])
                    value[0] += (time.perf_counter() - start) * 1000
                    value[1] += 1
            stack.enter_context(patch.object(target, name, new=wrapped))
    result, callbacks = replay_query(n, service, measurement=measurement, observer=observe)
    return result, callbacks, timers


# Cold samples retained separately, not silently removed from the evidence.
for n in (50, 150, 350):
    for version, module in (("before", before), ("after", after)):
        _, _, timers = run(n, module)
        records.append({"n": n, "version": version, "sample": "cold",
                        "elapsed_ms": round(timers["execute_controlled_excerpt_tool"][0], 3)})
    for sample in range(3):
        outputs = {}
        order = (("before", before), ("after", after)) if sample % 2 == 0 else (("after", after), ("before", before))
        for version, module in order:
            result, callbacks, timers = run(n, module)
            outputs[version] = (result_bytes(result), callbacks, receipt_bytes(result))
            records.append({"n": n, "version": version, "sample": sample,
                            "elapsed_ms": round(timers["execute_controlled_excerpt_tool"][0], 3)})
        assert outputs["before"] == outputs["after"]
        equivalence.append({"n": n, "sample": sample, "full_result_bytes_equal": True,
                            "receipt_bytes_equal_fixed_identity_and_time": True,
                            "sha256": hashlib.sha256(outputs["before"][0]).hexdigest(),
                            "result_bytes": len(outputs["before"][0])})
    for version, module in (("before", before), ("after", after)):
        result, callbacks, timers = run(n, module, instrument=True, measurement=True)
        _, _, control = run(n, module, measurement=True)
        overhead.append({"n": n, "version": version,
                         "instrumented_ms": round(timers["execute_controlled_excerpt_tool"][0], 3),
                         "entry_timer_only_ms": round(control["execute_controlled_excerpt_tool"][0], 3)})
        for name, (ms, count) in timers.items():
            stages.append({"invocation_id": f"synthetic-{version}-{n}", "stage": name,
                           "elapsed_ms": round(ms), "count": count})
    # Pair every measurement callback and the complete private/public result.
    old, old_callbacks, _ = run(n, before, measurement=True)
    new, new_callbacks, _ = run(n, after, measurement=True)
    assert result_bytes(old) == result_bytes(new) and old_callbacks == new_callbacks
    assert receipt_bytes(old) == receipt_bytes(new)
# Freeze latest-main complete output bytes and each of the unchanged 29 shapes.
shape_equivalence = []
for n in (1, 50, 150, 350):
    for measurement in (False, True):
        old = trace_replay(n, measurement=measurement, legacy=True)
        new = trace_replay(n, measurement=measurement)
        assert result_bytes(old[0]) == result_bytes(new[0])
        assert receipt_bytes(old[0]) == receipt_bytes(new[0])
        assert old[1:4] == new[1:4]
        shape_equivalence.append({"n":n, "measurement":measurement,
            "max_reserve_bytes":new[3][0], "shape_bytes":new[2],
            "first_max_shape_index":new[2].index(max(new[2])),
            "full_result_bytes_equal":True, "receipt_bytes_equal":True,
            "callbacks_equal":True, "result_bytes":len(result_bytes(new[0])),
            "sha256":hashlib.sha256(result_bytes(new[0])).hexdigest()})
summary = []
for n in (50, 150, 350):
    medians = {v: statistics.median(r["elapsed_ms"] for r in records if r["n"] == n and r["version"] == v and r["sample"] != "cold") for v in ("before", "after")}
    summary.append({"n": n, **medians, "reduction_percent": round(100 * (1 - medians["after"] / medians["before"]), 2)})
report = {"baseline_sha": BASE, "baseline_file_sha256": hashlib.sha256(source.encode()).hexdigest(),
          "real_model_calls": 0, "shape_equivalence":shape_equivalence, "summary": summary, "samples": records, "equivalence": equivalence,
          "timings_nested_not_additive": stages, "instrumentation_control_pairs": overhead}
(output / "scale-and-equivalence.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
print(json.dumps(summary, ensure_ascii=False))
