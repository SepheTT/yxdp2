"""Exact reserve-size oracle frozen at 1bc0c3c77; no models or live sources."""
import copy
import hashlib
import random
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services import agent_controlled_excerpt_tool_service as tool
from tests.unit.test_deep_retrieval_query_step import replay_query, result_bytes, receipt_bytes

BASELINE = Path(__file__).parents[1] / "fixtures/deep_retrieval_reviewer_reserve_baseline.txt"


def baseline_namespace():
    namespace = dict(tool.__dict__)
    exec(compile(BASELINE.read_text(), str(BASELINE), "exec"), namespace)
    return namespace


def trace_replay(n, *, measurement=False, legacy=False):
    shapes, reserves, captured = [], [], []
    namespace = baseline_namespace()
    original_reserve = namespace["_maximum_reviewer_input_bytes"] if legacy else tool._maximum_reviewer_input_bytes
    original_next = namespace["_next_model_input_bytes"]
    def legacy_measure(result, projection):
        value = original_next(result, projection)
        shapes.append(value)
        return value
    namespace["_next_model_input_bytes"] = legacy_measure
    original_shape = tool._ReviewerShapeBytes.measure
    def optimized_measure(instance, candidate):
        value = original_shape(instance, candidate)
        shapes.append(value)
        return value
    def reserve(**kwargs):
        captured.append(kwargs)
        value = original_reserve(**kwargs)
        reserves.append(value)
        return value
    def observe(stack, service, invocation):
        stack.enter_context(patch.object(tool, "_maximum_reviewer_input_bytes", side_effect=reserve))
        if not legacy:
            stack.enter_context(patch.object(tool._ReviewerShapeBytes, "measure", optimized_measure))
    result, callbacks = replay_query(n, measurement=measurement, observer=observe)
    return result, callbacks, shapes, reserves, captured


def capture_workset(n=1):
    return trace_replay(n)[4][0]


class ReviewerReserveShapeTests(unittest.TestCase):
    def test_frozen_oracle_source(self):
        self.assertEqual("3ac29d08d3598fb66733c07a91c8217a42ced557657a9b8f162985644e14b347", hashlib.sha256(BASELINE.read_bytes()).hexdigest())

    def test_all_eight_frozen_full_results_and_every_shape_equal(self):
        for n in (1, 50, 150, 350):
            for measurement in (False, True):
                with self.subTest(n=n, measurement=measurement):
                    old = trace_replay(n, measurement=measurement, legacy=True)
                    new = trace_replay(n, measurement=measurement)
                    self.assertEqual(result_bytes(old[0]), result_bytes(new[0]))
                    self.assertEqual(receipt_bytes(old[0]), receipt_bytes(new[0]))
                    self.assertEqual(old[1:4], new[1:4])
                    self.assertEqual(29, len(new[2]))
                    self.assertEqual(new[2].index(max(new[2])), old[2].index(max(old[2])))

    def test_full_scope_built_and_projected_once(self):
        for n in (50, 350):
            with patch.object(tool, "build_isolated_review_context", wraps=tool.build_isolated_review_context) as build, patch.object(tool, "project_isolated_review_agent_context", wraps=tool.project_isolated_review_agent_context) as project, patch.object(tool, "source_coverage", wraps=tool.source_coverage) as coverage:
                traced = trace_replay(n)
            self.assertEqual(1, build.call_count)
            self.assertEqual(1, project.call_count)
            self.assertEqual(29, len(traced[2]))
            self.assertLess(coverage.call_count, 29)

    def test_randomized_candidate_shapes_exact_size_and_no_mutation(self):
        rng = random.Random(20261010)
        for n, presentation in ((1, None), (50, "document-evidence-presentation/v1"), (350, "document-evidence-presentation/v2")):
            work = copy.deepcopy(capture_workset(n))
            if presentation is not None:
                work["context"]["evidence_presentation_version"] = presentation
            for index, unit in enumerate(work["host_state"]["read_units"]):
                unit["candidate_id"] = 'unit:' + ('长😀\\"\n\x00' * (index + 1))
            units = work["host_state"]["read_units"]
            refs = [unit["candidate_id"] for unit in units]
            question = '问题😀\x00\\"\n'
            coverage = tool.source_coverage(work["host_state"], delivery_requirement=work["context"].get("delivery_requirement"))
            def build(candidate):
                return tool.build_isolated_review_context(context=work["context"], question=question, candidate=candidate, read_units=units, revision_index=3, include_read_workset=True, include_execution_contract=True, tool_contract_version="default-agent-controlled-excerpt-tool/v24", source_coverage=coverage)
            first = tool.build_explanation_candidate(question=question, segments=[{"text":"初始", "evidence_refs":refs[:1]}], read_units=units)
            template = build(first)
            frozen = result_bytes((work, template))
            account = tool._ReviewerShapeBytes(template, work["projection"])
            for sample in range(32):
                count = rng.randint(1, 6)
                segments = [{"text": ''.join(rng.choices('字😀\x00\n\t\\"/', k=rng.randint(1, 200))), "evidence_refs":rng.sample(refs, rng.randint(1, 4))} for _ in range(count)]
                candidate = tool.build_explanation_candidate(question=question, segments=segments, read_units=units)
                self.assertEqual(tool._next_model_input_bytes({"reviewer_context":build(candidate)}, work["projection"]), account.measure(candidate))
            self.assertEqual(frozen, result_bytes((work, template)))

    def test_historical_wire_falls_back_to_full_builders(self):
        work = copy.deepcopy(capture_workset())
        work["policy"]["tool_contract_version"] = "default-agent-controlled-excerpt-tool/v23"
        with patch.object(tool, "_ReviewerShapeBytes", side_effect=AssertionError("historical wire optimized")), patch.object(tool, "build_isolated_review_context", wraps=tool.build_isolated_review_context) as build:
            new = tool._maximum_reviewer_input_bytes(**work)
        old = baseline_namespace()["_maximum_reviewer_input_bytes"](**work)
        self.assertEqual(old, new)
        self.assertEqual(29, build.call_count)

    def test_empty_workset_and_invalid_source_fail_closed(self):
        work = copy.deepcopy(capture_workset())
        work["host_state"]["read_units"] = []
        self.assertEqual(0, tool._maximum_reviewer_input_bytes(**work))
        work = copy.deepcopy(capture_workset())
        work["host_state"]["read_units"][-1]["text"] = "tampered"
        for fn in (tool._maximum_reviewer_input_bytes, baseline_namespace()["_maximum_reviewer_input_bytes"]):
            with self.assertRaises(ValueError):
                fn(**work)
