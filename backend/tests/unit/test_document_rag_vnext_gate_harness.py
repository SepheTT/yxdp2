"""Deterministic contract tests for the offline Document RAG vNext gate.

These tests deliberately do not construct a 120-query release corpus.  The
only committed manifest fixture is invalid and cannot be mistaken for human
gold.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = ROOT / "scripts" / "document_rag_vnext_gate.py"
FIXTURE_DIR = (
    ROOT / "backend" / "tests" / "fixtures" / "document_rag_vnext_gate"
)
SPEC = importlib.util.spec_from_file_location("document_rag_vnext_gate", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)


def _scope() -> dict[str, str]:
    return {
        "doc_id": "doc-1",
        "source_file_id": "file-1",
        "source_file_sha256": "sha256:source-file",
        "parse_run_id": "parse-1",
        "projection_id": "projection-1",
        "structure_annotation_id": "annotation-1",
        "document_ir_hash": "sha256:ir",
        "annotation_hash": "sha256:annotation",
        "projection_hash": "sha256:projection",
        "retrieval_tier": "canonical",
    }


def _evidence(chunk_id: str) -> dict:
    evidence_text = f"Exact evidence text for {chunk_id}."
    source_ref = {"page_number": 1, "source_unit_id": f"unit-{chunk_id}"}
    return {
        "chunk_id": chunk_id,
        "source_unit_id": f"unit-{chunk_id}",
        "evidence_text": evidence_text,
        "evidence_text_hash": gate.sha256_uri_text(evidence_text),
        "source_ref": source_ref,
        "source_ref_hash": gate.digest(source_ref),
        "doc_id": "doc-1",
        "parse_run_id": "parse-1",
        "projection_id": "projection-1",
    }


def _query(
    query_id: str,
    *,
    stratum: str,
    mode: str,
    semantics: str,
    chunks: tuple[str, ...] = (),
    structural_ids: tuple[str, ...] = (),
) -> dict:
    refs = [_evidence(chunk_id) for chunk_id in chunks]
    query = {
        "query_id": query_id,
        "query_text": f"test query {query_id}",
        "primary_stratum": stratum,
        "route": "semantic" if mode == "point" else mode,
        "evaluation_mode": mode,
        "gold_scope": _scope(),
        "gold_source_unit_ids": [ref["source_unit_id"] for ref in refs]
        or [f"negative-unit-{query_id}"],
        "evidence_refs": refs,
        "expected_candidate_chunk_ids": list(chunks),
        "expected_model_evidence_chunk_ids": list(chunks),
        "expected_structural_ids": list(structural_ids),
        "expected_response_semantics": semantics,
        "negative_limitation_code": (
            "unresolved_source_boundary" if mode == "negative" else None
        ),
    }
    query["human_verified_receipt"] = {
        "schema_version": gate.HUMAN_RECEIPT_SCHEMA,
        "status": "human_verified",
        "verified_by": "reviewer-1",
        "verification_method": "manual_source_review",
        "verified_at": "2026-08-16T00:00:00Z",
        "gold_hash": gate.digest(gate.query_gold_payload(query)),
    }
    return query


def _result(query: dict) -> dict:
    items = [
        {
            **ref,
            "evidence_quote": ref["evidence_text"],
        }
        for ref in query["evidence_refs"]
    ]
    result = {
        "query_id": query["query_id"],
        "candidate_items": copy.deepcopy(items),
        "model_evidence_items": copy.deepcopy(items),
        "returned_structural_ids": list(query["expected_structural_ids"]),
        "response_semantics": query["expected_response_semantics"],
        "limitation_code": query["negative_limitation_code"],
        "warmup_latency_ms": [100, 100, 100, 100, 100],
        "measured_latency_ms": [100, 101, 102, 103, 104],
        "cold_latency_ms": 110,
        "measured_stage_latency_ms": {
            stage: [10, 10, 10, 10, 10] for stage in gate.STAGE_TIMING_FIELDS
        },
    }
    if query["evaluation_mode"] == "exhaustive":
        result["complete_receipt"] = {
            "complete": True,
            "structural_set_hash": gate.digest(
                sorted(query["expected_structural_ids"])
            ),
            "doc_id": "doc-1",
            "parse_run_id": "parse-1",
            "projection_id": "projection-1",
        }
    return result


def _passing_ablations() -> dict[str, dict[str, float]]:
    return {
        "analyzer_ablation": {
            "baseline_lexical_hard_recall_at_36": 0.80,
            "cjk_lexical_hard_recall_at_36": 0.85,
            "baseline_overall_recall_at_36": 0.90,
            "cjk_overall_recall_at_36": 0.89,
            "baseline_pg_index_bytes": 1000,
            "cjk_pg_index_bytes": 1500,
            "baseline_build_duration_ms": 1000,
            "cjk_build_duration_ms": 1500,
        },
        "rerank_ablation": {
            "baseline_precision_at_12": 0.70,
            "rerank_precision_at_12": 0.73,
            "baseline_recall_at_12": 0.90,
            "rerank_recall_at_12": 0.89,
            "baseline_p95_ms": 2800,
            "rerank_p95_ms": 3500,
        },
    }


class ManifestContractTests(unittest.TestCase):
    def test_d18_identity_and_budget_defaults_are_frozen(self):
        self.assertEqual(
            gate.FROZEN_CONFIG_VALUES,
            {
            "parser_contract_version": "kb_parser/v10",
                "document_ir_schema_version": "document_ir/v3",
                "structure_annotation_schema_version": "document_structure_annotation/v2",
                "structure_ruleset_version": "document_structure_rules/v12",
                "retrieval_projection_schema_version": "document_retrieval_projection/v3",
                "tokenizer_version": "unicode_tokenizer/v1",
                "lexical_analyzer_version": "cjk_lexical_analyzer/v1",
                "child_max_tokens": 384,
                "token_overlap": 48,
                "parent_max_tokens": 1800,
                "sentence_boundary_policy": "unicode_sentence_then_oversized_token_window/v1",
                "unnumbered_heading_policy": "semantic_group_or_flat_boundary/v5",
                "candidate_budget": 36,
                "model_evidence_budget": 12,
                "max_expanded_parents": 4,
                "context_token_budget": 3200,
                "hard_deadline_ms": 3500,
                "warmup_runs": 5,
                "measured_runs": 5,
            },
        )

    def test_invalid_sample_cannot_use_duplicates_or_tags_to_fill_strata(self):
        manifest = json.loads(
            (FIXTURE_DIR / "sample-invalid-manifest.json").read_text(encoding="utf-8")
        )

        errors = gate.validate_manifest(manifest)
        codes = {error["code"] for error in errors}
        self.assertIn("human_verified_gold_required", codes)
        self.assertIn("synthetic_gold_forbidden", codes)
        self.assertIn("query_count_mismatch", codes)
        self.assertIn("duplicate_query_text", codes)
        self.assertIn("human_verified_status_required", codes)

        counts = {
            error["path"].split(":", 1)[1]: error["detail"]["observed"]
            for error in errors
            if error["code"] == "stratum_count_mismatch"
        }
        self.assertEqual(counts["ordinary"], 2)
        self.assertEqual(counts["lexical-hard"], 0)
        self.assertEqual(counts["table"], 0)

    def test_human_receipt_hash_signs_exact_source_and_evidence_identity(self):
        query = _query(
            "receipt",
            stratum="ordinary",
            mode="point",
            semantics="answerable",
            chunks=("chunk-1",),
        )
        config = {
            **gate.FROZEN_CONFIG_VALUES,
            "embedding_identity": {
                "model": "embedding-model",
                "revision": "revision-1",
                "dimension": 1024,
            },
            "reranker_identity": {"model": "reranker", "revision": "revision-1"},
            "model_identity": {"model": "answer-model", "revision": "revision-1"},
        }
        environment = {
            "commit_sha": "commit",
            "dirty_worktree_digest": "sha256:dirty",
            "corpus_manifest_hash": "sha256:corpus",
            "hardware_identity": "test-hardware",
            "os_identity": "test-os",
            "process_manifest_hash": "sha256:processes",
        }
        manifest = {
            "schema_version": gate.MANIFEST_SCHEMA,
            "manifest_kind": "human_verified_gold",
            "manifest_id": "receipt-contract-only-not-release-gold",
            "frozen_config": {"config": config, "digest": gate.digest(config)},
            "frozen_environment": {
                "environment": environment,
                "digest": gate.digest(environment),
            },
            "queries": [query],
        }
        manifest["human_verification_receipt"] = {
            "schema_version": gate.HUMAN_RECEIPT_SCHEMA,
            "status": "human_verified",
            "verified_by": "reviewer-1",
            "verification_method": "manual_source_review",
            "verified_at": "2026-08-16T00:00:00Z",
            "reviewed_query_count": gate.REQUIRED_QUERY_COUNT,
            "manifest_hash": gate.digest(gate._receipt_payload(manifest)),
        }
        baseline_codes = {error["code"] for error in gate.validate_manifest(manifest)}
        self.assertNotIn("human_gold_hash_mismatch", baseline_codes)
        self.assertNotIn("human_manifest_hash_mismatch", baseline_codes)

        manifest["queries"][0]["gold_scope"]["source_file_sha256"] = "sha256:tampered"
        tampered_codes = {error["code"] for error in gate.validate_manifest(manifest)}
        self.assertIn("human_gold_hash_mismatch", tampered_codes)
        self.assertIn("human_manifest_hash_mismatch", tampered_codes)


class MetricEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.queries = [
            _query(
                "point",
                stratum="ordinary",
                mode="point",
                semantics="answerable",
                chunks=("chunk-point",),
            ),
            _query(
                "exhaustive",
                stratum="section-list",
                mode="exhaustive",
                semantics="partial",
                chunks=("chunk-list",),
                structural_ids=("node-1", "node-2"),
            ),
            _query(
                "flow",
                stratum="flow",
                mode="flow",
                semantics="unknown",
                chunks=("chunk-flow",),
                structural_ids=("edge-1", "edge-2"),
            ),
            _query(
                "negative",
                stratum="negative-unresolved",
                mode="negative",
                semantics="empty",
            ),
        ]
        self.manifest = {"queries": self.queries}
        self.results = {query["query_id"]: _result(query) for query in self.queries}
        self.run = {
            "baseline_retrieval_p95_ms": 100,
            "baseline_index_size_bytes": 1000,
            "observed_index_size_bytes": 1500,
            "baseline_build_duration_ms": 1000,
            "observed_build_duration_ms": 1200,
            **_passing_ablations(),
        }

    def test_metrics_are_independent_hard_outcomes(self):
        aggregate, failures = gate.evaluate_results(
            self.manifest, self.run, self.results
        )

        self.assertEqual(failures, [])
        self.assertTrue(gate.metric_gate_passed(aggregate))
        self.assertEqual(aggregate["metrics"]["candidate_recall_at_36"], 1.0)
        self.assertEqual(aggregate["metrics"]["model_evidence_recall_at_12"], 1.0)
        self.assertEqual(aggregate["metrics"]["exhaustive_set_equality"], 1.0)
        self.assertEqual(aggregate["metrics"]["flow_path_set_equality"], 1.0)
        self.assertEqual(
            aggregate["metrics"]["empty_unknown_partial_accuracy"], 1.0
        )
        self.assertEqual(aggregate["metrics"]["warm_cache_p95_ms"], 104.0)
        self.assertEqual(aggregate["metrics"]["cold_start_p95_ms"], 110.0)
        self.assertEqual(aggregate["metrics"]["stage_p95_ms"]["embedding"], 10.0)
        self.assertEqual(aggregate["metrics"]["observed_index_size_bytes"], 1500.0)
        self.assertEqual(aggregate["metrics"]["index_size_ratio"], 1.5)
        self.assertTrue(all(aggregate["dimension_verdicts"].values()))
        self.assertEqual(aggregate["ablations"]["cjk_analyzer"]["selection"], "active")
        self.assertEqual(aggregate["ablations"]["rerank"]["selection"], "active")
        analyzer_metrics = aggregate["ablations"]["cjk_analyzer"]["metrics"]
        self.assertEqual(analyzer_metrics["lexical_hard_recall_gain_pp"], 5.0)
        self.assertEqual(analyzer_metrics["overall_recall_delta_pp"], -1.0)
        self.assertEqual(analyzer_metrics["pg_index_size_ratio"], 1.5)
        self.assertEqual(analyzer_metrics["build_duration_ratio"], 1.5)
        rerank_metrics = aggregate["ablations"]["rerank"]["metrics"]
        self.assertEqual(rerank_metrics["precision_gain_pp"], 3.0)
        self.assertEqual(rerank_metrics["recall_delta_pp"], -1.0)
        self.assertEqual(rerank_metrics["rerank_p95_ms"], 3500)
        self.assertEqual(rerank_metrics["p95_ratio"], 1.25)

    def test_scope_set_semantics_latency_and_size_fail_separately(self):
        results = copy.deepcopy(self.results)
        results["point"]["candidate_items"][0]["projection_id"] = "foreign"
        results["point"]["candidate_items"][0]["evidence_text"] = "tampered"
        results["exhaustive"]["returned_structural_ids"] = ["node-1"]
        results["flow"]["response_semantics"] = "answerable"
        results["flow"]["model_evidence_items"][0]["evidence_quote"] = "not in evidence"
        results["negative"]["measured_latency_ms"][-1] = 3600
        run = {**self.run, "observed_index_size_bytes": 2100}

        aggregate, failures = gate.evaluate_results(self.manifest, run, results)
        codes = {failure["code"] for failure in failures}
        self.assertIn("cross_scope_result", codes)
        self.assertIn("evidence_identity_mismatch", codes)
        self.assertIn("quote_outside_evidence", codes)
        self.assertIn("exhaustive_set_or_receipt_mismatch", codes)
        self.assertIn("response_semantics_mismatch", codes)
        self.assertIn("latency_budget_failed", codes)
        self.assertIn("index_size_budget_failed", codes)
        self.assertFalse(aggregate["dimension_verdicts"]["scope_authorization"])
        self.assertFalse(aggregate["dimension_verdicts"]["exact_evidence_identity"])
        self.assertFalse(aggregate["dimension_verdicts"]["structural_set_equality"])
        self.assertFalse(aggregate["dimension_verdicts"]["response_semantics"])
        self.assertFalse(aggregate["dimension_verdicts"]["latency"])
        self.assertFalse(aggregate["dimension_verdicts"]["index_size"])
        self.assertFalse(gate.metric_gate_passed(aggregate))

    def test_ablation_thresholds_just_outside_boundary_select_off(self):
        run = copy.deepcopy(self.run)
        analyzer = run["analyzer_ablation"]
        analyzer["cjk_lexical_hard_recall_at_36"] = 0.849
        analyzer["cjk_overall_recall_at_36"] = 0.889
        analyzer["cjk_pg_index_bytes"] = 1501
        analyzer["cjk_build_duration_ms"] = 1501
        rerank = run["rerank_ablation"]
        rerank["rerank_precision_at_12"] = 0.729
        rerank["rerank_recall_at_12"] = 0.889
        rerank["rerank_p95_ms"] = 3501

        aggregate, failures = gate.evaluate_results(
            self.manifest, run, self.results
        )
        ablations = aggregate["ablations"]

        self.assertEqual(ablations["cjk_analyzer"]["selection"], "off")
        self.assertEqual(ablations["rerank"]["selection"], "off")
        self.assertFalse(any(ablations["cjk_analyzer"]["dimension_verdicts"].values()))
        self.assertFalse(any(ablations["rerank"]["dimension_verdicts"].values()))
        self.assertEqual(
            {failure["code"] for failure in failures},
            {"cjk_analyzer_ablation_failed", "rerank_ablation_failed"},
        )
        self.assertFalse(gate.metric_gate_passed(aggregate))
        self.assertEqual(
            gate.choose_exit_code(
                manifest_errors=[],
                input_errors=[],
                drift_errors=[],
                metric_passed=gate.metric_gate_passed(aggregate),
            ),
            gate.EXIT_METRIC_FAIL,
        )


class HarnessOutputTests(unittest.TestCase):
    def test_raw_budget_is_enforced_and_drift_remains_exit_four_class(self):
        query = _query(
            "raw-contract",
            stratum="ordinary",
            mode="point",
            semantics="answerable",
            chunks=("chunk-1",),
        )
        manifest = {
            "queries": [query],
            "human_verification_receipt": {"manifest_hash": "manifest-hash"},
            "frozen_config": {"digest": "config-hash"},
            "frozen_environment": {"digest": "expected-environment-hash"},
        }
        run = {
            "record_type": "run_receipt",
            "schema_version": gate.RUN_RECEIPT_SCHEMA,
            "manifest_hash": "manifest-hash",
            "config_digest": "config-hash",
            "environment_digest": "observed-environment-hash",
            "warmup_runs": 5,
            "measured_runs": 5,
            "cold_start_restarted": True,
            "baseline_retrieval_p95_ms": 100,
            "baseline_index_size_bytes": 100,
            "observed_index_size_bytes": 100,
            "baseline_build_duration_ms": 100,
            "observed_build_duration_ms": 100,
            **_passing_ablations(),
        }
        result = {
            **_result(query),
            "record_type": "query_result",
            "schema_version": gate.QUERY_RESULT_SCHEMA,
            "manifest_hash": run["manifest_hash"],
            "config_digest": run["config_digest"],
            "environment_digest": run["environment_digest"],
        }

        observed_run, _, errors = gate.validate_raw_results(
            manifest, [run, result]
        )
        self.assertEqual(errors, [])
        self.assertEqual(
            {error["code"] for error in gate.environment_drift_errors(manifest, observed_run)},
            {"environment_drift"},
        )

        result["candidate_items"] = [
            copy.deepcopy(result["candidate_items"][0]) for _ in range(37)
        ]
        _, _, errors = gate.validate_raw_results(manifest, [run, result])
        self.assertIn("query_result_budget_exceeded", {error["code"] for error in errors})

        missing_analyzer = copy.deepcopy(run)
        del missing_analyzer["analyzer_ablation"]
        result["candidate_items"] = result["candidate_items"][:1]
        _, _, errors = gate.validate_raw_results(
            manifest, [missing_analyzer, result]
        )
        self.assertIn("ablation_receipt_required", {error["code"] for error in errors})
        self.assertEqual(
            gate.choose_exit_code(
                manifest_errors=[],
                input_errors=errors,
                drift_errors=[],
                metric_passed=True,
            ),
            gate.EXIT_INVALID_MANIFEST,
        )

        invalid_rerank = copy.deepcopy(run)
        del invalid_rerank["rerank_ablation"]["rerank_precision_at_12"]
        result["environment_digest"] = invalid_rerank["environment_digest"]
        _, _, errors = gate.validate_raw_results(manifest, [invalid_rerank, result])
        self.assertIn("ablation_metric_invalid", {error["code"] for error in errors})

    def test_invalid_fixture_is_deterministic_and_never_claims_gate0(self):
        manifest = FIXTURE_DIR / "sample-invalid-manifest.json"
        results = FIXTURE_DIR / "sample-invalid-results.jsonl"
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            first_path = Path(first)
            second_path = Path(second)
            self.assertEqual(
                gate.run_gate(
                    manifest_path=manifest,
                    results_path=results,
                    output_dir=first_path,
                ),
                gate.EXIT_INVALID_MANIFEST,
            )
            self.assertEqual(
                gate.run_gate(
                    manifest_path=manifest,
                    results_path=results,
                    output_dir=second_path,
                ),
                gate.EXIT_INVALID_MANIFEST,
            )
            names = {
                "raw.jsonl",
                "aggregate.json",
                "config-digest.json",
                "verdict.json",
            }
            self.assertEqual({path.name for path in first_path.iterdir()}, names)
            for name in names:
                self.assertEqual(
                    (first_path / name).read_bytes(), (second_path / name).read_bytes()
                )
            verdict = json.loads((first_path / "verdict.json").read_text())
            self.assertFalse(verdict["gate0_passed"])
            self.assertFalse(verdict["release_authorized"])
            self.assertIn("real, exact 120-query human-verified", verdict["release_gate_note"])

    def test_exit_codes_have_stable_precedence(self):
        self.assertEqual(
            gate.choose_exit_code(
                manifest_errors=[], input_errors=[], drift_errors=[], metric_passed=True
            ),
            gate.EXIT_PASS,
        )
        self.assertEqual(
            gate.choose_exit_code(
                manifest_errors=[], input_errors=[], drift_errors=[], metric_passed=False
            ),
            gate.EXIT_METRIC_FAIL,
        )
        self.assertEqual(
            gate.choose_exit_code(
                manifest_errors=[{}], input_errors=[], drift_errors=[{}], metric_passed=True
            ),
            gate.EXIT_INVALID_MANIFEST,
        )
        self.assertEqual(
            gate.choose_exit_code(
                manifest_errors=[], input_errors=[], drift_errors=[{}], metric_passed=True
            ),
            gate.EXIT_ENVIRONMENT_DRIFT,
        )


if __name__ == "__main__":
    unittest.main()
