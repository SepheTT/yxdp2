#!/usr/bin/env python3
"""Offline, deterministic Document RAG vNext metric gate.

This harness evaluates already-captured retrieval results.  It never calls a
model, parser, database, or retrieval service and therefore cannot manufacture
the required human-reviewed gold corpus.  A release run must supply an exact
120-query ``human_verified_gold`` manifest.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any, Iterable


MANIFEST_SCHEMA = "document_rag_vnext_gate_manifest/v1"
RUN_RECEIPT_SCHEMA = "document_rag_vnext_gate_run_receipt/v1"
QUERY_RESULT_SCHEMA = "document_rag_vnext_gate_query_result/v1"
HUMAN_RECEIPT_SCHEMA = "document_rag_vnext_human_verified_receipt/v1"
OUTPUT_SCHEMA = "document_rag_vnext_gate_output/v1"

EXIT_PASS = 0
EXIT_METRIC_FAIL = 2
EXIT_INVALID_MANIFEST = 3
EXIT_ENVIRONMENT_DRIFT = 4

STRATUM_COUNTS = {
    "ordinary": 30,
    "lexical-hard": 20,
    "cross-paragraph": 20,
    "section-list": 15,
    "table": 15,
    "flow": 10,
    "negative-unresolved": 10,
}
REQUIRED_QUERY_COUNT = sum(STRATUM_COUNTS.values())
SCOPE_FIELDS = ("doc_id", "parse_run_id", "projection_id")
EXACT_SCOPE_FIELDS = (
    "doc_id",
    "source_file_id",
    "source_file_sha256",
    "parse_run_id",
    "projection_id",
    "structure_annotation_id",
    "document_ir_hash",
    "annotation_hash",
    "projection_hash",
)
EVIDENCE_IDENTITY_FIELDS = (
    "chunk_id",
    "source_unit_id",
    "evidence_text_hash",
    "source_ref_hash",
)
SEMANTICS = frozenset({"answerable", "empty", "unknown", "partial", "unresolved"})
MODE_BY_STRATUM = {
    "ordinary": "point",
    "lexical-hard": "point",
    "cross-paragraph": "point",
    "section-list": "exhaustive",
    "table": "exhaustive",
    "flow": "flow",
    "negative-unresolved": "negative",
}
FROZEN_CONFIG_VALUES = {
    "parser_contract_version": "kb_parser/v12",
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
}
STAGE_TIMING_FIELDS = ("embedding", "pg", "qdrant", "rerank", "hydrate")
DISALLOWED_REVIEWERS = frozenset({"", "system", "machine", "test", "synthetic", "unknown"})
ANALYZER_ABLATION_FIELDS = {
    "baseline_lexical_hard_recall_at_36": "fraction",
    "cjk_lexical_hard_recall_at_36": "fraction",
    "baseline_overall_recall_at_36": "fraction",
    "cjk_overall_recall_at_36": "fraction",
    "baseline_pg_index_bytes": "positive",
    "cjk_pg_index_bytes": "positive",
    "baseline_build_duration_ms": "positive",
    "cjk_build_duration_ms": "positive",
}
RERANK_ABLATION_FIELDS = {
    "baseline_precision_at_12": "fraction",
    "rerank_precision_at_12": "fraction",
    "baseline_recall_at_12": "fraction",
    "rerank_recall_at_12": "fraction",
    "baseline_p95_ms": "positive",
    "rerank_p95_ms": "positive",
}


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def sha256_uri_text(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _normalized_query(text: Any) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).casefold().split())


def _nonempty(value: Any) -> bool:
    return bool(str(value or "").strip())


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)) and float(value) >= 0


def _fraction(value: Any) -> bool:
    return _number(value) and float(value) <= 1.0


def _error(code: str, path: str, detail: Any = None) -> dict[str, Any]:
    result: dict[str, Any] = {"code": code, "path": path}
    if detail is not None:
        result["detail"] = detail
    return result


def _receipt_payload(manifest: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in manifest.items() if key != "human_verification_receipt"}


def query_gold_payload(query: dict[str, Any]) -> dict[str, Any]:
    return {
        key: query.get(key)
        for key in (
            "query_id",
            "query_text",
            "primary_stratum",
            "route",
            "evaluation_mode",
            "gold_scope",
            "gold_source_unit_ids",
            "evidence_refs",
            "expected_candidate_chunk_ids",
            "expected_model_evidence_chunk_ids",
            "expected_structural_ids",
            "expected_response_semantics",
            "negative_limitation_code",
        )
    }


def _validate_digest_envelope(
    envelope: Any,
    *,
    path: str,
    payload_key: str,
) -> list[dict[str, Any]]:
    if not isinstance(envelope, dict):
        return [_error("digest_envelope_required", path)]
    payload = envelope.get(payload_key)
    if not isinstance(payload, dict):
        return [_error("digest_payload_required", f"{path}.{payload_key}")]
    expected = digest(payload)
    if str(envelope.get("digest") or "") != expected:
        return [_error("digest_mismatch", f"{path}.digest", {"expected": expected})]
    return []


def _validate_identity(identity: Any, path: str) -> list[dict[str, Any]]:
    if not isinstance(identity, dict):
        return [_error("identity_required", path)]
    errors = []
    for field in ("model", "revision"):
        if not _nonempty(identity.get(field)):
            errors.append(_error("identity_field_required", f"{path}.{field}"))
    if path.endswith("embedding_identity"):
        dimension = identity.get("dimension")
        if not isinstance(dimension, int) or isinstance(dimension, bool) or dimension <= 0:
            errors.append(_error("embedding_dimension_invalid", f"{path}.dimension"))
    return errors


def validate_manifest(manifest: Any) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    if not isinstance(manifest, dict):
        return [_error("manifest_object_required", "$")]
    if manifest.get("schema_version") != MANIFEST_SCHEMA:
        errors.append(_error("manifest_schema_mismatch", "$.schema_version"))
    if manifest.get("manifest_kind") != "human_verified_gold":
        errors.append(_error("human_verified_gold_required", "$.manifest_kind"))
    if manifest.get("test_only_synthetic") is True:
        errors.append(_error("synthetic_gold_forbidden", "$.test_only_synthetic"))
    if not _nonempty(manifest.get("manifest_id")):
        errors.append(_error("manifest_id_required", "$.manifest_id"))

    config_envelope = manifest.get("frozen_config")
    errors.extend(
        _validate_digest_envelope(
            config_envelope, path="$.frozen_config", payload_key="config"
        )
    )
    config = config_envelope.get("config") if isinstance(config_envelope, dict) else {}
    if isinstance(config, dict):
        for field, expected in FROZEN_CONFIG_VALUES.items():
            if config.get(field) != expected:
                errors.append(
                    _error(
                        "frozen_config_mismatch",
                        f"$.frozen_config.config.{field}",
                        {"expected": expected, "observed": config.get(field)},
                    )
                )
        errors.extend(
            _validate_identity(config.get("embedding_identity"), "$.frozen_config.config.embedding_identity")
        )
        errors.extend(
            _validate_identity(config.get("reranker_identity"), "$.frozen_config.config.reranker_identity")
        )
        errors.extend(
            _validate_identity(config.get("model_identity"), "$.frozen_config.config.model_identity")
        )

    environment_envelope = manifest.get("frozen_environment")
    errors.extend(
        _validate_digest_envelope(
            environment_envelope,
            path="$.frozen_environment",
            payload_key="environment",
        )
    )
    environment = (
        environment_envelope.get("environment")
        if isinstance(environment_envelope, dict)
        else {}
    )
    if isinstance(environment, dict):
        for field in (
            "commit_sha",
            "dirty_worktree_digest",
            "corpus_manifest_hash",
            "hardware_identity",
            "os_identity",
            "process_manifest_hash",
        ):
            if not _nonempty(environment.get(field)):
                errors.append(_error("environment_field_required", f"$.frozen_environment.environment.{field}"))

    queries = manifest.get("queries")
    if not isinstance(queries, list):
        errors.append(_error("queries_array_required", "$.queries"))
        queries = []
    if len(queries) != REQUIRED_QUERY_COUNT:
        errors.append(
            _error(
                "query_count_mismatch",
                "$.queries",
                {"expected": REQUIRED_QUERY_COUNT, "observed": len(queries)},
            )
        )
    ids: set[str] = set()
    texts: set[str] = set()
    strata: Counter[str] = Counter()
    for index, query in enumerate(queries):
        path = f"$.queries[{index}]"
        if not isinstance(query, dict):
            errors.append(_error("query_object_required", path))
            continue
        query_id = str(query.get("query_id") or "").strip()
        if not query_id:
            errors.append(_error("query_id_required", f"{path}.query_id"))
        elif query_id in ids:
            errors.append(_error("duplicate_query_id", f"{path}.query_id", query_id))
        ids.add(query_id)
        query_text = _normalized_query(query.get("query_text"))
        if not query_text:
            errors.append(_error("query_text_required", f"{path}.query_text"))
        elif query_text in texts:
            errors.append(_error("duplicate_query_text", f"{path}.query_text", query_text))
        texts.add(query_text)
        stratum = str(query.get("primary_stratum") or "")
        if stratum not in STRATUM_COUNTS:
            errors.append(_error("primary_stratum_invalid", f"{path}.primary_stratum", stratum))
        else:
            strata[stratum] += 1
            expected_mode = MODE_BY_STRATUM[stratum]
            if query.get("evaluation_mode") != expected_mode:
                errors.append(
                    _error(
                        "evaluation_mode_mismatch",
                        f"{path}.evaluation_mode",
                        {"expected": expected_mode},
                    )
                )
        if not _nonempty(query.get("route")):
            errors.append(_error("route_required", f"{path}.route"))

        scope = query.get("gold_scope")
        if not isinstance(scope, dict):
            errors.append(_error("gold_scope_required", f"{path}.gold_scope"))
            scope = {}
        for field in EXACT_SCOPE_FIELDS:
            if not _nonempty(scope.get(field)):
                errors.append(_error("exact_scope_field_required", f"{path}.gold_scope.{field}"))
        if scope.get("retrieval_tier") != "canonical":
            errors.append(_error("canonical_scope_required", f"{path}.gold_scope.retrieval_tier"))

        source_units = query.get("gold_source_unit_ids")
        if not isinstance(source_units, list) or not source_units or not all(_nonempty(value) for value in source_units):
            errors.append(_error("gold_source_units_required", f"{path}.gold_source_unit_ids"))
            source_units = []
        elif len(source_units) != len(set(str(value) for value in source_units)):
            errors.append(_error("duplicate_gold_source_unit", f"{path}.gold_source_unit_ids"))

        evidence_refs = query.get("evidence_refs")
        if not isinstance(evidence_refs, list):
            errors.append(_error("evidence_refs_array_required", f"{path}.evidence_refs"))
            evidence_refs = []
        evidence_ids: list[str] = []
        for ref_index, ref in enumerate(evidence_refs):
            ref_path = f"{path}.evidence_refs[{ref_index}]"
            if not isinstance(ref, dict):
                errors.append(_error("evidence_ref_object_required", ref_path))
                continue
            for field in (*EVIDENCE_IDENTITY_FIELDS, *SCOPE_FIELDS):
                if not _nonempty(ref.get(field)):
                    errors.append(_error("evidence_identity_field_required", f"{ref_path}.{field}"))
            evidence_text = ref.get("evidence_text")
            if not isinstance(evidence_text, str) or not evidence_text:
                errors.append(_error("gold_evidence_text_required", f"{ref_path}.evidence_text"))
            elif ref.get("evidence_text_hash") != sha256_uri_text(evidence_text):
                errors.append(_error("gold_evidence_text_hash_mismatch", f"{ref_path}.evidence_text_hash"))
            source_ref = ref.get("source_ref")
            if not isinstance(source_ref, dict) or not source_ref:
                errors.append(_error("gold_source_ref_required", f"{ref_path}.source_ref"))
            elif ref.get("source_ref_hash") != digest(source_ref):
                errors.append(_error("gold_source_ref_hash_mismatch", f"{ref_path}.source_ref_hash"))
            for field in SCOPE_FIELDS:
                if str(ref.get(field) or "") != str(scope.get(field) or ""):
                    errors.append(_error("evidence_scope_mismatch", f"{ref_path}.{field}"))
            if ref.get("source_unit_id") not in source_units:
                errors.append(_error("evidence_source_unit_not_gold", f"{ref_path}.source_unit_id"))
            evidence_ids.append(str(ref.get("chunk_id") or ""))
        if len(evidence_ids) != len(set(evidence_ids)):
            errors.append(_error("duplicate_evidence_chunk", f"{path}.evidence_refs"))

        expected_candidate = query.get("expected_candidate_chunk_ids")
        expected_model = query.get("expected_model_evidence_chunk_ids")
        if expected_candidate != evidence_ids:
            errors.append(_error("candidate_gold_not_exact_evidence", f"{path}.expected_candidate_chunk_ids"))
        if expected_model != evidence_ids:
            errors.append(_error("model_gold_not_exact_evidence", f"{path}.expected_model_evidence_chunk_ids"))
        for field, values, budget in (
            ("expected_candidate_chunk_ids", expected_candidate, FROZEN_CONFIG_VALUES["candidate_budget"]),
            ("expected_model_evidence_chunk_ids", expected_model, FROZEN_CONFIG_VALUES["model_evidence_budget"]),
        ):
            if isinstance(values, list) and len(values) > budget:
                errors.append(
                    _error(
                        "gold_exceeds_frozen_budget",
                        f"{path}.{field}",
                        {"budget": budget, "observed": len(values)},
                    )
                )
        semantics = query.get("expected_response_semantics")
        if semantics not in SEMANTICS:
            errors.append(_error("response_semantics_invalid", f"{path}.expected_response_semantics"))
        if stratum == "negative-unresolved":
            if evidence_ids:
                errors.append(_error("negative_gold_must_not_bind_evidence", f"{path}.evidence_refs"))
            if semantics not in {"empty", "unknown", "partial", "unresolved"}:
                errors.append(_error("negative_semantics_required", f"{path}.expected_response_semantics"))
            if not _nonempty(query.get("negative_limitation_code")):
                errors.append(_error("negative_limitation_required", f"{path}.negative_limitation_code"))
        elif not evidence_ids:
            errors.append(_error("positive_evidence_required", f"{path}.evidence_refs"))

        structural = query.get("expected_structural_ids")
        if query.get("evaluation_mode") in {"exhaustive", "flow"}:
            if not isinstance(structural, list) or not structural or not all(_nonempty(value) for value in structural):
                errors.append(_error("structural_gold_required", f"{path}.expected_structural_ids"))
            elif len(structural) != len(set(str(value) for value in structural)):
                errors.append(_error("duplicate_structural_gold", f"{path}.expected_structural_ids"))
        elif structural not in (None, []):
            errors.append(_error("structural_gold_not_applicable", f"{path}.expected_structural_ids"))

        receipt = query.get("human_verified_receipt")
        if not isinstance(receipt, dict):
            errors.append(_error("human_verified_receipt_required", f"{path}.human_verified_receipt"))
        else:
            if receipt.get("schema_version") != HUMAN_RECEIPT_SCHEMA:
                errors.append(_error("human_receipt_schema_mismatch", f"{path}.human_verified_receipt.schema_version"))
            if receipt.get("status") != "human_verified":
                errors.append(_error("human_verified_status_required", f"{path}.human_verified_receipt.status"))
            reviewer = str(receipt.get("verified_by") or "").strip().casefold()
            if reviewer in DISALLOWED_REVIEWERS:
                errors.append(_error("human_reviewer_required", f"{path}.human_verified_receipt.verified_by"))
            if receipt.get("verification_method") != "manual_source_review":
                errors.append(_error("manual_source_review_required", f"{path}.human_verified_receipt.verification_method"))
            if not _nonempty(receipt.get("verified_at")):
                errors.append(_error("human_verified_at_required", f"{path}.human_verified_receipt.verified_at"))
            expected_gold_hash = digest(query_gold_payload(query))
            if receipt.get("gold_hash") != expected_gold_hash:
                errors.append(
                    _error(
                        "human_gold_hash_mismatch",
                        f"{path}.human_verified_receipt.gold_hash",
                        {"expected": expected_gold_hash},
                    )
                )

    for stratum, expected in STRATUM_COUNTS.items():
        if strata[stratum] != expected:
            errors.append(
                _error(
                    "stratum_count_mismatch",
                    f"$.queries.primary_stratum:{stratum}",
                    {"expected": expected, "observed": strata[stratum]},
                )
            )

    receipt = manifest.get("human_verification_receipt")
    if not isinstance(receipt, dict):
        errors.append(_error("manifest_human_receipt_required", "$.human_verification_receipt"))
    else:
        if receipt.get("schema_version") != HUMAN_RECEIPT_SCHEMA:
            errors.append(_error("human_receipt_schema_mismatch", "$.human_verification_receipt.schema_version"))
        if receipt.get("status") != "human_verified":
            errors.append(_error("human_verified_status_required", "$.human_verification_receipt.status"))
        reviewer = str(receipt.get("verified_by") or "").strip().casefold()
        if reviewer in DISALLOWED_REVIEWERS:
            errors.append(_error("human_reviewer_required", "$.human_verification_receipt.verified_by"))
        if receipt.get("verification_method") != "manual_source_review":
            errors.append(_error("manual_source_review_required", "$.human_verification_receipt.verification_method"))
        if not _nonempty(receipt.get("verified_at")):
            errors.append(_error("human_verified_at_required", "$.human_verification_receipt.verified_at"))
        if receipt.get("reviewed_query_count") != REQUIRED_QUERY_COUNT:
            errors.append(_error("reviewed_query_count_mismatch", "$.human_verification_receipt.reviewed_query_count"))
        if receipt.get("manifest_hash") != digest(_receipt_payload(manifest)):
            errors.append(_error("human_manifest_hash_mismatch", "$.human_verification_receipt.manifest_hash"))
    return errors


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def read_raw_results(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    records: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        return [], [_error("raw_results_unreadable", "$raw", str(exc))]
    for index, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except (TypeError, ValueError) as exc:
            errors.append(_error("raw_result_json_invalid", f"$raw[{index}]", str(exc)))
            continue
        if not isinstance(value, dict):
            errors.append(_error("raw_result_object_required", f"$raw[{index}]"))
            continue
        records.append(value)
    if not records:
        errors.append(_error("raw_results_empty", "$raw"))
    return records, errors


def _validate_ablation_receipt(
    value: Any,
    *,
    path: str,
    fields: dict[str, str],
) -> list[dict[str, Any]]:
    if not isinstance(value, dict):
        return [_error("ablation_receipt_required", path)]
    errors: list[dict[str, Any]] = []
    for field, field_type in fields.items():
        observed = value.get(field)
        valid = _fraction(observed) if field_type == "fraction" else _number(observed) and float(observed) > 0
        if not valid:
            errors.append(
                _error(
                    "ablation_metric_invalid",
                    f"{path}.{field}",
                    {"expected": field_type},
                )
            )
    return errors


def validate_raw_results(
    manifest: dict[str, Any], records: list[dict[str, Any]]
) -> tuple[dict[str, Any] | None, dict[str, dict[str, Any]], list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    run_records = [record for record in records if record.get("record_type") == "run_receipt"]
    query_records = [record for record in records if record.get("record_type") == "query_result"]
    unknown = [record for record in records if record.get("record_type") not in {"run_receipt", "query_result"}]
    if len(run_records) != 1:
        errors.append(_error("single_run_receipt_required", "$raw", len(run_records)))
    if unknown:
        errors.append(_error("unknown_raw_record_type", "$raw", len(unknown)))
    run = run_records[0] if len(run_records) == 1 else None
    if run is not None:
        if run.get("schema_version") != RUN_RECEIPT_SCHEMA:
            errors.append(_error("run_receipt_schema_mismatch", "$raw.run_receipt.schema_version"))
        for field in ("manifest_hash", "config_digest", "environment_digest"):
            if not _nonempty(run.get(field)):
                errors.append(_error("run_receipt_field_required", f"$raw.run_receipt.{field}"))
        if run.get("warmup_runs") != FROZEN_CONFIG_VALUES["warmup_runs"]:
            errors.append(_error("warmup_run_count_mismatch", "$raw.run_receipt.warmup_runs"))
        if run.get("measured_runs") != FROZEN_CONFIG_VALUES["measured_runs"]:
            errors.append(_error("measured_run_count_mismatch", "$raw.run_receipt.measured_runs"))
        if run.get("cold_start_restarted") is not True:
            errors.append(_error("cold_restart_receipt_required", "$raw.run_receipt.cold_start_restarted"))
        for field in (
            "baseline_retrieval_p95_ms",
            "baseline_index_size_bytes",
            "observed_index_size_bytes",
            "baseline_build_duration_ms",
            "observed_build_duration_ms",
        ):
            if not _number(run.get(field)) or float(run.get(field) or 0) <= 0:
                errors.append(_error("positive_run_metric_required", f"$raw.run_receipt.{field}"))
        errors.extend(
            _validate_ablation_receipt(
                run.get("analyzer_ablation"),
                path="$raw.run_receipt.analyzer_ablation",
                fields=ANALYZER_ABLATION_FIELDS,
            )
        )
        errors.extend(
            _validate_ablation_receipt(
                run.get("rerank_ablation"),
                path="$raw.run_receipt.rerank_ablation",
                fields=RERANK_ABLATION_FIELDS,
            )
        )

    by_id: dict[str, dict[str, Any]] = {}
    expected_ids = {str(query.get("query_id") or "") for query in manifest.get("queries") or []}
    for index, record in enumerate(query_records):
        path = f"$raw.query_results[{index}]"
        if record.get("schema_version") != QUERY_RESULT_SCHEMA:
            errors.append(_error("query_result_schema_mismatch", f"{path}.schema_version"))
        query_id = str(record.get("query_id") or "")
        if not query_id:
            errors.append(_error("query_result_id_required", f"{path}.query_id"))
        elif query_id in by_id:
            errors.append(_error("duplicate_query_result", f"{path}.query_id", query_id))
        by_id[query_id] = record
        if query_id not in expected_ids:
            errors.append(_error("unknown_query_result", f"{path}.query_id", query_id))
        for field in ("manifest_hash", "config_digest", "environment_digest"):
            expected = run.get(field) if run is not None else None
            if record.get(field) != expected:
                errors.append(
                    _error(
                        "query_result_run_identity_mismatch",
                        f"{path}.{field}",
                        {"expected_run_value": expected},
                    )
                )
        for field, count in (
            ("warmup_latency_ms", FROZEN_CONFIG_VALUES["warmup_runs"]),
            ("measured_latency_ms", FROZEN_CONFIG_VALUES["measured_runs"]),
        ):
            values = record.get(field)
            if not isinstance(values, list) or len(values) != count or not all(_number(value) for value in values):
                errors.append(_error("latency_samples_invalid", f"{path}.{field}", {"expected_count": count}))
        if not _number(record.get("cold_latency_ms")):
            errors.append(_error("cold_latency_invalid", f"{path}.cold_latency_ms"))
        stages = record.get("measured_stage_latency_ms")
        if not isinstance(stages, dict):
            errors.append(_error("stage_latency_required", f"{path}.measured_stage_latency_ms"))
        else:
            for field in STAGE_TIMING_FIELDS:
                values = stages.get(field)
                if not isinstance(values, list) or len(values) != FROZEN_CONFIG_VALUES["measured_runs"] or not all(_number(value) for value in values):
                    errors.append(_error("stage_latency_invalid", f"{path}.measured_stage_latency_ms.{field}"))
        for field in ("candidate_items", "model_evidence_items", "returned_structural_ids"):
            if not isinstance(record.get(field), list):
                errors.append(_error("query_result_array_required", f"{path}.{field}"))
        for field, budget in (
            ("candidate_items", FROZEN_CONFIG_VALUES["candidate_budget"]),
            ("model_evidence_items", FROZEN_CONFIG_VALUES["model_evidence_budget"]),
        ):
            items = record.get(field)
            if isinstance(items, list):
                if len(items) > budget:
                    errors.append(
                        _error(
                            "query_result_budget_exceeded",
                            f"{path}.{field}",
                            {"budget": budget, "observed": len(items)},
                        )
                    )
                if not all(isinstance(item, dict) for item in items):
                    errors.append(_error("query_result_item_object_required", f"{path}.{field}"))
        if record.get("response_semantics") not in SEMANTICS:
            errors.append(_error("response_semantics_invalid", f"{path}.response_semantics"))
    missing = sorted(expected_ids.difference(by_id))
    extra_count = max(0, len(query_records) - len(expected_ids))
    if missing:
        errors.append(_error("query_results_missing", "$raw.query_results", missing))
    if extra_count:
        errors.append(_error("query_result_count_excess", "$raw.query_results", extra_count))
    return run, by_id, errors


def environment_drift_errors(
    manifest: dict[str, Any], run: dict[str, Any] | None
) -> list[dict[str, Any]]:
    if run is None:
        return []
    errors = []
    expected = {
        "manifest_hash": str((manifest.get("human_verification_receipt") or {}).get("manifest_hash") or ""),
        "config_digest": str((manifest.get("frozen_config") or {}).get("digest") or ""),
        "environment_digest": str((manifest.get("frozen_environment") or {}).get("digest") or ""),
    }
    for field, value in expected.items():
        if str(run.get(field) or "") != value:
            errors.append(
                _error(
                    "environment_drift" if field == "environment_digest" else "config_drift",
                    f"$raw.run_receipt.{field}",
                    {"expected": value, "observed": run.get(field)},
                )
            )
    return errors


def _top_items(record: dict[str, Any], field: str, budget: int) -> list[dict[str, Any]]:
    values = record.get(field)
    return [dict(value) for value in values[:budget] if isinstance(value, dict)] if isinstance(values, list) else []


def _scope_matches(item: dict[str, Any], scope: dict[str, Any]) -> bool:
    return all(str(item.get(field) or "") == str(scope.get(field) or "") for field in SCOPE_FIELDS)


def _nearest_rank_p95(values: Iterable[float]) -> float:
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return 0.0
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def evaluate_ablations(
    run: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    analyzer = run["analyzer_ablation"]
    lexical_gain = float(analyzer["cjk_lexical_hard_recall_at_36"]) - float(
        analyzer["baseline_lexical_hard_recall_at_36"]
    )
    overall_delta = float(analyzer["cjk_overall_recall_at_36"]) - float(
        analyzer["baseline_overall_recall_at_36"]
    )
    analyzer_index_ratio = float(analyzer["cjk_pg_index_bytes"]) / float(
        analyzer["baseline_pg_index_bytes"]
    )
    analyzer_build_ratio = float(analyzer["cjk_build_duration_ms"]) / float(
        analyzer["baseline_build_duration_ms"]
    )
    analyzer_dimensions = {
        "lexical_hard_gain_at_least_5pp": lexical_gain >= 0.05 - 1e-12,
        "overall_recall_degradation_at_most_1pp": overall_delta >= -0.01 - 1e-12,
        "pg_index_increase_at_most_50pct": analyzer_index_ratio <= 1.5 + 1e-12,
        "build_duration_at_most_1_5x": analyzer_build_ratio <= 1.5 + 1e-12,
    }
    analyzer_active = all(analyzer_dimensions.values())

    rerank = run["rerank_ablation"]
    precision_gain = float(rerank["rerank_precision_at_12"]) - float(
        rerank["baseline_precision_at_12"]
    )
    recall_delta = float(rerank["rerank_recall_at_12"]) - float(
        rerank["baseline_recall_at_12"]
    )
    baseline_p95 = float(rerank["baseline_p95_ms"])
    rerank_p95 = float(rerank["rerank_p95_ms"])
    rerank_dimensions = {
        "precision_gain_at_least_3pp": precision_gain >= 0.03 - 1e-12,
        "recall_degradation_at_most_1pp": recall_delta >= -0.01 - 1e-12,
        "p95_within_3500ms": rerank_p95 <= FROZEN_CONFIG_VALUES["hard_deadline_ms"],
        "p95_within_baseline_1_25x": rerank_p95 <= baseline_p95 * 1.25 + 1e-12,
    }
    rerank_active = all(rerank_dimensions.values())

    results = {
        "cjk_analyzer": {
            "candidate": FROZEN_CONFIG_VALUES["lexical_analyzer_version"],
            "selection": "active" if analyzer_active else "off",
            "metrics": {
                **analyzer,
                "lexical_hard_recall_gain_pp": round(lexical_gain * 100.0, 12),
                "overall_recall_delta_pp": round(overall_delta * 100.0, 12),
                "pg_index_size_ratio": analyzer_index_ratio,
                "build_duration_ratio": analyzer_build_ratio,
            },
            "dimension_verdicts": analyzer_dimensions,
        },
        "rerank": {
            "selection": "active" if rerank_active else "off",
            "metrics": {
                **rerank,
                "precision_gain_pp": round(precision_gain * 100.0, 12),
                "recall_delta_pp": round(recall_delta * 100.0, 12),
                "p95_ratio": rerank_p95 / baseline_p95,
            },
            "dimension_verdicts": rerank_dimensions,
        },
    }
    failures: list[dict[str, Any]] = []
    if not analyzer_active:
        failures.append(
            _error(
                "cjk_analyzer_ablation_failed",
                "$aggregate.ablations.cjk_analyzer",
                [name for name, passed in analyzer_dimensions.items() if not passed],
            )
        )
    if not rerank_active:
        failures.append(
            _error(
                "rerank_ablation_failed",
                "$aggregate.ablations.rerank",
                [name for name, passed in rerank_dimensions.items() if not passed],
            )
        )
    return results, failures


def evaluate_results(
    manifest: dict[str, Any],
    run: dict[str, Any],
    results: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    failures: list[dict[str, Any]] = []
    expected_candidate_total = candidate_hits = 0
    expected_model_total = model_hits = 0
    cross_scope_errors = evidence_identity_errors = 0
    exhaustive_total = exhaustive_equal = 0
    flow_total = flow_equal = 0
    semantics_total = semantics_equal = 0
    empty_unknown_partial_total = empty_unknown_partial_equal = 0
    negative_total = negative_correct = 0
    quote_errors = 0
    measured_latencies: list[float] = []
    cold_latencies: list[float] = []
    stage_latencies: dict[str, list[float]] = {
        stage: [] for stage in STAGE_TIMING_FIELDS
    }
    by_stratum: dict[str, dict[str, int]] = {
        stratum: {"queries": 0, "candidate_exact": 0, "model_exact": 0, "outcome_exact": 0}
        for stratum in STRATUM_COUNTS
    }

    for query in manifest.get("queries") or []:
        query_id = str(query["query_id"])
        record = results[query_id]
        stratum = str(query["primary_stratum"])
        by_stratum[stratum]["queries"] += 1
        scope = query["gold_scope"]
        gold_refs = {str(ref["chunk_id"]): ref for ref in query.get("evidence_refs") or []}
        expected_candidate = [str(value) for value in query.get("expected_candidate_chunk_ids") or []]
        expected_model = [str(value) for value in query.get("expected_model_evidence_chunk_ids") or []]
        candidate_items = _top_items(record, "candidate_items", FROZEN_CONFIG_VALUES["candidate_budget"])
        model_items = _top_items(record, "model_evidence_items", FROZEN_CONFIG_VALUES["model_evidence_budget"])
        candidate_ids = [str(item.get("chunk_id") or "") for item in candidate_items]
        model_ids = [str(item.get("chunk_id") or "") for item in model_items]
        candidate_hit_count = len(set(expected_candidate).intersection(candidate_ids))
        model_hit_count = len(set(expected_model).intersection(model_ids))
        expected_candidate_total += len(expected_candidate)
        candidate_hits += candidate_hit_count
        expected_model_total += len(expected_model)
        model_hits += model_hit_count
        candidate_exact = candidate_hit_count == len(expected_candidate)
        model_exact = model_hit_count == len(expected_model)
        by_stratum[stratum]["candidate_exact"] += int(candidate_exact)
        by_stratum[stratum]["model_exact"] += int(model_exact)
        if not candidate_exact:
            failures.append(_error("candidate_recall_miss", query_id, sorted(set(expected_candidate).difference(candidate_ids))))
        if not model_exact:
            failures.append(_error("model_evidence_recall_miss", query_id, sorted(set(expected_model).difference(model_ids))))

        for item in [*candidate_items, *model_items]:
            if not _scope_matches(item, scope):
                cross_scope_errors += 1
                failures.append(_error("cross_scope_result", query_id, {field: item.get(field) for field in SCOPE_FIELDS}))
            chunk_id = str(item.get("chunk_id") or "")
            gold = gold_refs.get(chunk_id)
            evidence_text = item.get("evidence_text")
            source_ref = item.get("source_ref")
            self_consistent = bool(
                isinstance(evidence_text, str)
                and evidence_text
                and item.get("evidence_text_hash") == sha256_uri_text(evidence_text)
                and isinstance(source_ref, dict)
                and source_ref
                and item.get("source_ref_hash") == digest(source_ref)
            )
            gold_consistent = gold is None or not any(
                str(item.get(field) or "") != str(gold.get(field) or "")
                for field in EVIDENCE_IDENTITY_FIELDS
            )
            if not self_consistent or not gold_consistent:
                evidence_identity_errors += 1
                failures.append(_error("evidence_identity_mismatch", query_id, chunk_id))
        for item in model_items:
            quote = item.get("evidence_quote")
            evidence_text = item.get("evidence_text")
            if not isinstance(quote, str) or not quote or quote not in str(evidence_text or ""):
                quote_errors += 1
                failures.append(_error("quote_outside_evidence", query_id, item.get("chunk_id")))

        mode = query.get("evaluation_mode")
        returned_set = set(str(value) for value in record.get("returned_structural_ids") or [])
        gold_set = set(str(value) for value in query.get("expected_structural_ids") or [])
        outcome_exact = True
        if mode == "exhaustive":
            exhaustive_total += 1
            equal = returned_set == gold_set
            receipt = record.get("complete_receipt")
            receipt_valid = bool(
                isinstance(receipt, dict)
                and receipt.get("complete") is True
                and receipt.get("structural_set_hash") == digest(sorted(gold_set))
                and _scope_matches(receipt, scope)
            )
            outcome_exact = equal and receipt_valid
            exhaustive_equal += int(outcome_exact)
            if not outcome_exact:
                failures.append(_error("exhaustive_set_or_receipt_mismatch", query_id))
        elif mode == "flow":
            flow_total += 1
            outcome_exact = returned_set == gold_set
            flow_equal += int(outcome_exact)
            if not outcome_exact:
                failures.append(_error("flow_path_set_mismatch", query_id))
        semantics_total += 1
        semantic_match = record.get("response_semantics") == query.get("expected_response_semantics")
        semantics_equal += int(semantic_match)
        if query.get("expected_response_semantics") in {"empty", "unknown", "partial"}:
            empty_unknown_partial_total += 1
            empty_unknown_partial_equal += int(semantic_match)
        outcome_exact = outcome_exact and semantic_match
        if not semantic_match:
            failures.append(_error("response_semantics_mismatch", query_id))
        if mode == "negative":
            negative_total += 1
            complete = record.get("complete_receipt")
            correct = bool(
                not model_items
                and record.get("limitation_code") == query.get("negative_limitation_code")
                and not (isinstance(complete, dict) and complete.get("complete") is True)
            )
            negative_correct += int(correct)
            outcome_exact = outcome_exact and correct
            if not correct:
                failures.append(_error("negative_unresolved_semantics_mismatch", query_id))
        by_stratum[stratum]["outcome_exact"] += int(outcome_exact)
        measured_latencies.extend(float(value) for value in record.get("measured_latency_ms") or [])
        cold_latencies.append(float(record.get("cold_latency_ms") or 0))
        for stage in STAGE_TIMING_FIELDS:
            stage_latencies[stage].extend(
                float(value)
                for value in (record.get("measured_stage_latency_ms") or {}).get(stage, [])
            )

    candidate_recall = candidate_hits / expected_candidate_total if expected_candidate_total else 1.0
    model_recall = model_hits / expected_model_total if expected_model_total else 1.0
    exhaustive_rate = exhaustive_equal / exhaustive_total if exhaustive_total else 1.0
    flow_rate = flow_equal / flow_total if flow_total else 1.0
    semantics_rate = semantics_equal / semantics_total if semantics_total else 1.0
    empty_unknown_partial_rate = (
        empty_unknown_partial_equal / empty_unknown_partial_total
        if empty_unknown_partial_total
        else 1.0
    )
    negative_rate = negative_correct / negative_total if negative_total else 1.0
    p95_ms = _nearest_rank_p95(measured_latencies)
    max_measured_ms = max(measured_latencies, default=0.0)
    cold_p95_ms = _nearest_rank_p95(cold_latencies)
    max_cold_ms = max(cold_latencies, default=0.0)
    baseline_p95 = float(run["baseline_retrieval_p95_ms"])
    baseline_size = float(run["baseline_index_size_bytes"])
    observed_size = float(run["observed_index_size_bytes"])
    baseline_build = float(run["baseline_build_duration_ms"])
    observed_build = float(run["observed_build_duration_ms"])
    index_ratio = observed_size / baseline_size
    build_ratio = observed_build / baseline_build
    latency_pass = bool(
        p95_ms <= FROZEN_CONFIG_VALUES["hard_deadline_ms"]
        and p95_ms <= baseline_p95 * 1.25
        and max_measured_ms <= FROZEN_CONFIG_VALUES["hard_deadline_ms"]
        and max_cold_ms <= FROZEN_CONFIG_VALUES["hard_deadline_ms"]
    )
    if not latency_pass:
        failures.append(_error("latency_budget_failed", "$aggregate.latency"))
    if index_ratio > 2.0:
        failures.append(_error("index_size_budget_failed", "$aggregate.size", index_ratio))

    ablations, ablation_failures = evaluate_ablations(run)
    failures.extend(ablation_failures)
    aggregate = {
        "schema_version": OUTPUT_SCHEMA,
        "query_count": len(manifest.get("queries") or []),
        "stratum_counts": dict(sorted(Counter(query["primary_stratum"] for query in manifest.get("queries") or []).items())),
        "metrics": {
            "candidate_recall_at_36": candidate_recall,
            "model_evidence_recall_at_12": model_recall,
            "cross_scope_error_count": cross_scope_errors,
            "evidence_identity_error_count": evidence_identity_errors,
            "quote_outside_evidence_count": quote_errors,
            "exhaustive_set_equality": exhaustive_rate,
            "flow_path_set_equality": flow_rate,
            "response_semantics_accuracy": semantics_rate,
            "empty_unknown_partial_accuracy": empty_unknown_partial_rate,
            "negative_unresolved_accuracy": negative_rate,
            "warm_cache_p95_ms": p95_ms,
            "max_measured_latency_ms": max_measured_ms,
            "cold_start_p95_ms": cold_p95_ms,
            "max_cold_latency_ms": max_cold_ms,
            "stage_p95_ms": {
                stage: _nearest_rank_p95(values)
                for stage, values in stage_latencies.items()
            },
            "baseline_p95_ms": baseline_p95,
            "baseline_index_size_bytes": baseline_size,
            "observed_index_size_bytes": observed_size,
            "index_size_ratio": index_ratio,
            "baseline_build_duration_ms": baseline_build,
            "observed_build_duration_ms": observed_build,
            "build_duration_ratio": build_ratio,
        },
        "dimension_verdicts": {
            "candidate_recall": candidate_recall == 1.0,
            "model_evidence_recall": model_recall == 1.0,
            "exact_evidence_identity": evidence_identity_errors == 0 and quote_errors == 0,
            "scope_authorization": cross_scope_errors == 0,
            "structural_set_equality": exhaustive_rate == 1.0 and flow_rate == 1.0,
            "response_semantics": semantics_rate == 1.0 and empty_unknown_partial_rate == 1.0 and negative_rate == 1.0,
            "latency": latency_pass,
            "index_size": index_ratio <= 2.0,
            "cjk_analyzer_ablation": ablations["cjk_analyzer"]["selection"] == "active",
            "rerank_ablation": ablations["rerank"]["selection"] == "active",
        },
        "ablations": ablations,
        "by_stratum": by_stratum,
        "failure_count": len(failures),
        "failures": failures,
    }
    return aggregate, failures


def metric_gate_passed(aggregate: dict[str, Any]) -> bool:
    metrics = aggregate.get("metrics") or {}
    ablations = aggregate.get("ablations") or {}
    return bool(
        metrics.get("candidate_recall_at_36") == 1.0
        and metrics.get("model_evidence_recall_at_12") == 1.0
        and metrics.get("cross_scope_error_count") == 0
        and metrics.get("evidence_identity_error_count") == 0
        and metrics.get("quote_outside_evidence_count") == 0
        and metrics.get("exhaustive_set_equality") == 1.0
        and metrics.get("flow_path_set_equality") == 1.0
        and metrics.get("response_semantics_accuracy") == 1.0
        and metrics.get("empty_unknown_partial_accuracy") == 1.0
        and metrics.get("negative_unresolved_accuracy") == 1.0
        and metrics.get("warm_cache_p95_ms", float("inf")) <= FROZEN_CONFIG_VALUES["hard_deadline_ms"]
        and metrics.get("warm_cache_p95_ms", float("inf")) <= metrics.get("baseline_p95_ms", 0) * 1.25
        and metrics.get("max_measured_latency_ms", float("inf")) <= FROZEN_CONFIG_VALUES["hard_deadline_ms"]
        and metrics.get("max_cold_latency_ms", float("inf")) <= FROZEN_CONFIG_VALUES["hard_deadline_ms"]
        and metrics.get("index_size_ratio", float("inf")) <= 2.0
        and (ablations.get("cjk_analyzer") or {}).get("selection") == "active"
        and (ablations.get("rerank") or {}).get("selection") == "active"
    )


def choose_exit_code(
    *, manifest_errors: list[Any], input_errors: list[Any], drift_errors: list[Any], metric_passed: bool
) -> int:
    if manifest_errors or input_errors:
        return EXIT_INVALID_MANIFEST
    if drift_errors:
        return EXIT_ENVIRONMENT_DRIFT
    return EXIT_PASS if metric_passed else EXIT_METRIC_FAIL


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def _write_raw(path: Path, records: list[dict[str, Any]], errors: list[dict[str, Any]]) -> None:
    if records:
        body = "".join(canonical_json(record) + "\n" for record in records)
    else:
        body = canonical_json({"record_type": "input_error", "errors": errors}) + "\n"
    path.write_text(body, encoding="utf-8")


def run_gate(*, manifest_path: Path, results_path: Path, output_dir: Path) -> int:
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_errors: list[dict[str, Any]] = []
    try:
        manifest = _read_json(manifest_path)
    except (OSError, TypeError, ValueError) as exc:
        manifest = {}
        manifest_errors.append(_error("manifest_unreadable", "$", str(exc)))
    manifest_errors.extend(validate_manifest(manifest))
    records, input_errors = read_raw_results(results_path)
    run: dict[str, Any] | None = None
    results: dict[str, dict[str, Any]] = {}
    if not manifest_errors and not input_errors:
        run, results, raw_validation_errors = validate_raw_results(manifest, records)
        input_errors.extend(raw_validation_errors)
    drift_errors = environment_drift_errors(manifest, run) if not manifest_errors and not input_errors else []
    aggregate: dict[str, Any] = {
        "schema_version": OUTPUT_SCHEMA,
        "query_count": len(manifest.get("queries") or []) if isinstance(manifest, dict) else 0,
        "metrics": {},
        "failure_count": 0,
        "failures": [],
    }
    metric_failures: list[dict[str, Any]] = []
    if not manifest_errors and not input_errors and not drift_errors and run is not None:
        aggregate, metric_failures = evaluate_results(manifest, run, results)
    passed = metric_gate_passed(aggregate) if not metric_failures else False
    exit_code = choose_exit_code(
        manifest_errors=manifest_errors,
        input_errors=input_errors,
        drift_errors=drift_errors,
        metric_passed=passed,
    )
    status = {
        EXIT_PASS: "pass",
        EXIT_METRIC_FAIL: "metric_fail",
        EXIT_INVALID_MANIFEST: "invalid_manifest",
        EXIT_ENVIRONMENT_DRIFT: "environment_drift",
    }[exit_code]
    config_digest = {
        "schema_version": OUTPUT_SCHEMA,
        "manifest_hash": str((manifest.get("human_verification_receipt") or {}).get("manifest_hash") or "") if isinstance(manifest, dict) else "",
        "frozen_config_digest": str((manifest.get("frozen_config") or {}).get("digest") or "") if isinstance(manifest, dict) else "",
        "frozen_environment_digest": str((manifest.get("frozen_environment") or {}).get("digest") or "") if isinstance(manifest, dict) else "",
        "observed_config_digest": str((run or {}).get("config_digest") or ""),
        "observed_environment_digest": str((run or {}).get("environment_digest") or ""),
    }
    verdict = {
        "schema_version": OUTPUT_SCHEMA,
        "status": status,
        "exit_code": exit_code,
        "human_verified_manifest_valid": not manifest_errors,
        "offline_metrics_passed": exit_code == EXIT_PASS,
        "gate0_passed": False,
        "release_authorized": False,
        "manifest_errors": manifest_errors,
        "input_errors": input_errors,
        "environment_drift_errors": drift_errors,
        "metric_failures": metric_failures,
        "release_gate_note": (
            "A real, exact 120-query human-verified gold manifest remains a release gate; "
            "this harness result alone never proves Gate 0 or authorizes release."
        ),
    }
    _write_raw(output_dir / "raw.jsonl", records, [*manifest_errors, *input_errors])
    _write_json(output_dir / "aggregate.json", aggregate)
    _write_json(output_dir / "config-digest.json", config_digest)
    _write_json(output_dir / "verdict.json", verdict)
    return exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--results", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    return run_gate(
        manifest_path=args.manifest,
        results_path=args.results,
        output_dir=args.output_dir,
    )


if __name__ == "__main__":
    sys.exit(main())
