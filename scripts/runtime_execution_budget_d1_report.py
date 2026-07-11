#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import sys
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.database import get_conn  # noqa: E402


SCHEMA_VERSION = "execution_budget_d1_evidence_v1"
FAMILIES = (
    "default_agent",
    "ordinary_tool_runtime",
    "artifact_heavy",
    "clinical_contract",
)
TARGET_PER_FAMILY = 4
PPI_VALIDATORS = {
    "PPI-Single Agentic点评": ROOT
    / "storage/skill-templates/ppi-single-agentic/scripts/validate_result.py",
    "PPI-Single Agentic点评V2": ROOT
    / "storage/skill-templates/ppi-single-agentic-v2/scripts/validate_result.py",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _cell(value: Any) -> str:
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ")


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _accepted(attempt: dict[str, Any]) -> bool:
    return ((attempt.get("payload") or {}).get("acceptance") or {}).get("passed") is True


def collect_attempts(
    batch: dict[str, Any],
    supplements: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    attempts = [dict(attempt) for attempt in batch.get("attempts") or []]
    for payload in supplements:
        attempts.append(
            {
                "sample_id": payload.get("sample_id"),
                "family": payload.get("shadow_family"),
                "attempt_number": 1,
                "started_at": None,
                "ended_at": None,
                "process_returncode": 0 if (payload.get("acceptance") or {}).get("passed") else 4,
                "payload": payload,
                "stderr_tail": None,
                "source": "supplement",
            }
        )
    return attempts


def select_accepted_samples(attempts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    selected: dict[str, dict[str, Any]] = {}
    for attempt in attempts:
        sample_id = str(attempt.get("sample_id") or "")
        if sample_id and _accepted(attempt) and sample_id not in selected:
            selected[sample_id] = attempt
    return list(selected.values())


def _load_validator(path: Path):
    spec = importlib.util.spec_from_file_location(f"d1_validator_{path.parent.parent.name}", path)
    if not spec or not spec.loader:
        raise RuntimeError(f"validator_load_failed:{path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.validate


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_artifact(artifact: dict[str, Any], *, skill_name: str) -> dict[str, Any]:
    name = str(artifact.get("name") or artifact.get("path") or "")
    stored_path = Path(str(artifact.get("stored_path") or ""))
    checks: list[str] = []
    errors: list[str] = []
    if not stored_path.is_file():
        errors.append("file_missing")
        actual_size = 0
    else:
        actual_size = stored_path.stat().st_size
        checks.append("file_exists")
        if actual_size <= 0:
            errors.append("file_empty")
        else:
            checks.append("non_empty")
        recorded_size = int(artifact.get("size_bytes") or 0)
        if recorded_size and recorded_size != actual_size:
            errors.append("recorded_size_mismatch")
        elif recorded_size:
            checks.append("recorded_size_matches")

    suffix = stored_path.suffix.lower()
    contract: dict[str, Any] | None = None
    if stored_path.is_file() and actual_size > 0:
        try:
            if suffix == ".json":
                data = json.loads(stored_path.read_text(encoding="utf-8"))
                checks.append("json_parse")
                validator_path = PPI_VALIDATORS.get(skill_name)
                if validator_path:
                    validator_errors = list(_load_validator(validator_path)(data))
                    contract = {
                        "validator": str(validator_path.relative_to(ROOT)),
                        "passed": not validator_errors,
                        "errors": validator_errors,
                    }
                    if validator_errors:
                        errors.append("contract_validation_failed")
                    else:
                        checks.append("contract_validation")
            elif suffix in {".pptx", ".xlsx"}:
                required = "ppt/presentation.xml" if suffix == ".pptx" else "xl/workbook.xml"
                with zipfile.ZipFile(stored_path) as archive:
                    bad_member = archive.testzip()
                    members = archive.namelist()
                if bad_member:
                    errors.append("zip_crc_failed")
                elif required not in members:
                    errors.append("office_root_member_missing")
                else:
                    checks.extend(["zip_crc", "office_root_member"])
            elif suffix in {".html", ".htm"}:
                text = stored_path.read_text(encoding="utf-8", errors="replace").lower()
                if "<html" not in text:
                    errors.append("html_root_missing")
                else:
                    checks.append("html_root")
            elif suffix in {".md", ".txt", ".csv"}:
                stored_path.read_text(encoding="utf-8")
                checks.append("utf8_text")
            else:
                checks.append("non_empty_binary")
        except (OSError, UnicodeError, json.JSONDecodeError, zipfile.BadZipFile) as exc:
            errors.append(f"format_error:{type(exc).__name__}")

    return {
        "name": name,
        "size_bytes": actual_size,
        "sha256": _sha256(stored_path) if stored_path.is_file() else None,
        "format": suffix.removeprefix(".") or "unknown",
        "passed": not errors,
        "checks": checks,
        "errors": errors,
        "contract_validation": contract,
    }


def load_run_rows(conn: Any, run_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not run_ids:
        return {}
    rows = conn.execute(
        """
        SELECT gr.run_id, gr.parent_run_id, gr.run_purpose, gr.status,
               gr.output_artifacts_json, gr.agent_trace_json, s.skill_name
          FROM general_runs gr
          JOIN skills s ON s.skill_id = gr.skill_id
         WHERE gr.run_id = ANY(%s)
        """,
        (run_ids,),
    ).fetchall()
    return {str(row["run_id"]): dict(row) for row in rows}


def load_child_rows(conn: Any, parent_run_ids: list[str]) -> list[dict[str, Any]]:
    if not parent_run_ids:
        return []
    rows = conn.execute(
        """
        SELECT gr.run_id, gr.parent_run_id, gr.run_purpose, gr.status, s.skill_name,
               gr.agent_trace_json
          FROM general_runs gr
          JOIN skills s ON s.skill_id = gr.skill_id
         WHERE gr.parent_run_id = ANY(%s)
         ORDER BY gr.created_at, gr.run_id
        """,
        (parent_run_ids,),
    ).fetchall()
    result = []
    for row in rows:
        trace = json.loads(row.get("agent_trace_json") or "{}")
        shadow = trace.get("execution_budget_shadow") or {}
        usage = shadow.get("usage") or {}
        result.append(
            {
                "run_id": row["run_id"],
                "parent_run_id": row["parent_run_id"],
                "run_purpose": row["run_purpose"],
                "status": row["status"],
                "skill_name": row["skill_name"],
                "shadow_family": "ordinary_tool_runtime",
                "work_tool_calls": usage.get("work_tool_calls"),
                "llm_rounds": usage.get("llm_rounds"),
                "counting_rule": "observed_but_excluded_from_top_level_d1_target",
            }
        )
    return result


def _nearest_rank(values: list[int], percentile: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(percentile * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def _distribution(values: list[int]) -> dict[str, Any]:
    return {
        "count": len(values),
        "min": min(values) if values else None,
        "p50": _nearest_rank(values, 0.50),
        "p95": _nearest_rank(values, 0.95),
        "max": max(values) if values else None,
        "mean": round(sum(values) / len(values), 2) if values else None,
    }


def evaluate_stratification(samples: list[dict[str, Any]]) -> dict[str, Any]:
    sample_ids = {str(sample.get("sample_id") or "") for sample in samples}
    ordinary = [sample for sample in samples if sample.get("family") == "ordinary_tool_runtime"]
    artifact_formats = {
        str(artifact.get("format") or "")
        for sample in samples
        if sample.get("family") == "artifact_heavy"
        for artifact in sample.get("artifacts") or []
    }
    clinical_names = {
        str(sample.get("skill_name") or "")
        for sample in samples
        if sample.get("family") == "clinical_contract"
    }
    checks = {
        "default_direct": "d1-default-direct" in sample_ids,
        "default_task": "d1-default-task-plan" in sample_ids,
        "default_discovery": "d1-default-discovery" in sample_ids,
        "default_child": "d1-default-child" in sample_ids,
        "ordinary_retrieval": any("kb" in str(sample.get("sample_id") or "") for sample in ordinary),
        "ordinary_file_output": any(sample.get("artifacts") for sample in ordinary),
        "ordinary_task_and_work_mixed": any(
            int(sample.get("task_ops") or 0) > 0
            and int(sample.get("work_tool_calls") or 0) > 0
            for sample in ordinary
        ),
        "artifact_pptx": "pptx" in artifact_formats,
        "artifact_xlsx": "xlsx" in artifact_formats,
        "artifact_third_format": bool(artifact_formats - {"pptx", "xlsx"}),
        "clinical_ppi": any("PPI" in name for name in clinical_names),
        "clinical_chart_qc": any("病历" in name or "质控" in name for name in clinical_names),
        "clinical_yibao_or_prescription": any(
            "医保" in name or "处方" in name for name in clinical_names
        ),
    }
    return {
        "checks": checks,
        "all_passed": all(checks.values()),
        "artifact_formats": sorted(artifact_formats),
        "clinical_skills": sorted(clinical_names),
    }


def build_report(
    *,
    batch: dict[str, Any],
    supplements: list[dict[str, Any]],
    run_rows: dict[str, dict[str, Any]],
    child_runs: list[dict[str, Any]],
    baseline: dict[str, Any],
    source_paths: dict[str, Any],
) -> dict[str, Any]:
    attempts = collect_attempts(batch, supplements)
    accepted = select_accepted_samples(attempts)
    accepted_counts = Counter(str(attempt.get("family")) for attempt in accepted)
    failed = [attempt for attempt in attempts if not _accepted(attempt)]
    failures_by_skill = Counter(
        str((attempt.get("payload") or {}).get("skill_name") or "unknown") for attempt in failed
    )
    errors: list[str] = []
    if any(accepted_counts.get(family, 0) < TARGET_PER_FAMILY for family in FAMILIES):
        errors.append("accepted_family_targets_not_met")

    samples = []
    artifact_failures = 0
    for attempt in accepted:
        payload = attempt.get("payload") or {}
        run_id = str(payload.get("run_id") or "")
        row = run_rows.get(run_id)
        sample_errors: list[str] = []
        artifacts: list[dict[str, Any]] = []
        if not row:
            sample_errors.append("db_run_missing")
        else:
            if row.get("status") != payload.get("status"):
                sample_errors.append("db_status_mismatch")
            raw_artifacts = json.loads(row.get("output_artifacts_json") or "[]")
            artifacts = [validate_artifact(item, skill_name=str(row.get("skill_name") or "")) for item in raw_artifacts]
            if row.get("skill_name") == "病历质控new":
                trace = json.loads(row.get("agent_trace_json") or "{}")
                autofill = next(
                    (
                        step
                        for step in trace.get("steps") or []
                        if step.get("tool") == "document_report_autofill"
                    ),
                    None,
                )
                contract_passed = bool(
                    autofill
                    and autofill.get("publishable") is True
                    and int(autofill.get("contract_error_count") or 0) == 0
                )
                contract = {
                    "validator": "runtime:document_report_autofill",
                    "passed": contract_passed,
                    "contract_error_count": (
                        autofill.get("contract_error_count") if autofill else None
                    ),
                    "contract_warning_count": (
                        autofill.get("contract_warning_count") if autofill else None
                    ),
                }
                for artifact in artifacts:
                    if artifact["name"] == "report.md":
                        artifact["contract_validation"] = contract
                        if contract_passed:
                            artifact["checks"].append("runtime_contract_publishable")
                        else:
                            artifact["passed"] = False
                            artifact["errors"].append("runtime_contract_validation_failed")
            if row.get("skill_name") == "医保申诉":
                trace = json.loads(row.get("agent_trace_json") or "{}")
                steps = trace.get("steps") or []
                validate_step = next(
                    (step for step in steps if step.get("tool") == "yibao_validate_result_finalize"),
                    None,
                )
                assemble_step = next(
                    (step for step in steps if step.get("tool") == "yibao_assemble_result_finalize"),
                    None,
                )
                schema_step = next(
                    (step for step in steps if step.get("tool") == "yibao_finalize_schema_check"),
                    None,
                )
                contract_passed = bool(
                    validate_step
                    and validate_step.get("exit_code") == 0
                    and assemble_step
                    and assemble_step.get("exit_code") == 0
                    and schema_step
                    and schema_step.get("schema_version") == "yibao_appeal_result/v1"
                )
                contract = {
                    "validator": "runtime:yibao_finalize",
                    "passed": contract_passed,
                    "validate_exit_code": (
                        validate_step.get("exit_code") if validate_step else None
                    ),
                    "assemble_exit_code": (
                        assemble_step.get("exit_code") if assemble_step else None
                    ),
                    "schema_version": schema_step.get("schema_version") if schema_step else None,
                }
                for artifact in artifacts:
                    artifact["contract_validation"] = contract
                    if contract_passed:
                        artifact["checks"].append("runtime_contract_publishable")
                    else:
                        artifact["passed"] = False
                        artifact["errors"].append("runtime_contract_validation_failed")
            if any(not artifact["passed"] for artifact in artifacts):
                artifact_failures += 1
                sample_errors.append("artifact_validation_failed")
            if int(payload.get("artifact_count") or 0) != len(raw_artifacts):
                sample_errors.append("artifact_count_mismatch")
        if sample_errors:
            errors.append(f"sample_invalid:{attempt.get('sample_id')}")
        usage = ((payload.get("execution_budget_shadow") or {}).get("usage") or {})
        samples.append(
            {
                "sample_id": attempt.get("sample_id"),
                "family": attempt.get("family"),
                "run_id": run_id,
                "skill_name": payload.get("skill_name"),
                "status": payload.get("status"),
                "duration_ms": payload.get("duration_ms"),
                "work_tool_calls": usage.get("work_tool_calls"),
                "task_ops": usage.get("task_ops"),
                "discovery_ops": usage.get("discovery_ops"),
                "child_skill_calls": usage.get("child_skill_calls"),
                "llm_rounds": usage.get("llm_rounds"),
                "tool_results_failed": usage.get("tool_results_failed"),
                "artifacts": artifacts,
                "passed": not sample_errors,
                "errors": sample_errors,
            }
        )

    family_metrics = {}
    for family in FAMILIES:
        rows = [sample for sample in samples if sample["family"] == family]
        family_metrics[family] = {
            "accepted_samples": len(rows),
            "distinct_skills": len({str(row["skill_name"]) for row in rows}),
            "work_tool_calls": _distribution([int(row["work_tool_calls"] or 0) for row in rows]),
            "llm_rounds": _distribution([int(row["llm_rounds"] or 0) for row in rows]),
            "duration_ms": _distribution([int(row["duration_ms"] or 0) for row in rows]),
        }

    failure_rows = []
    for attempt in failed:
        payload = attempt.get("payload") or {}
        usage = ((payload.get("execution_budget_shadow") or {}).get("usage") or {})
        failure_rows.append(
            {
                "sample_id": attempt.get("sample_id"),
                "family": attempt.get("family"),
                "attempt_number": attempt.get("attempt_number"),
                "run_id": payload.get("run_id"),
                "skill_name": payload.get("skill_name"),
                "status": payload.get("status"),
                "error_text": payload.get("error_text"),
                "work_tool_calls": usage.get("work_tool_calls"),
                "llm_rounds": usage.get("llm_rounds"),
                "tool_results_failed": usage.get("tool_results_failed"),
            }
        )

    attempts_by_skill = Counter(
        str((attempt.get("payload") or {}).get("skill_name") or "unknown")
        for attempt in attempts
    )
    stratification = evaluate_stratification(samples)
    if not stratification["all_passed"]:
        errors.append("d1_stratification_requirements_not_met")
    complete = not errors and artifact_failures == 0
    readiness = baseline["calibration_readiness"]
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _now(),
        "writes_db": False,
        "sources": source_paths,
        "decision": {
            "status": "ready_for_manual_review" if complete else "not_ready",
            "d1_complete": complete,
            "proceed_to_d2": False,
            "profile_values_frozen": False,
            "proceed_to_a1b": False,
            "reason": (
                "d1_top_level_targets_and_artifact_checks_passed_manual_review_required"
                if complete
                else "d1_evidence_validation_failed"
            ),
        },
        "top_level_sampling": {
            "target": TARGET_PER_FAMILY * len(FAMILIES),
            "accepted": len(accepted),
            "target_met": all(
                accepted_counts.get(family, 0) >= TARGET_PER_FAMILY for family in FAMILIES
            ),
            "attempts": len(attempts),
            "failed_attempts": len(failed),
            "failure_rate": round(len(failed) / len(attempts), 6) if attempts else None,
            "accepted_by_family": {family: accepted_counts.get(family, 0) for family in FAMILIES},
            "batch_receipt_complete": bool((batch.get("summary") or {}).get("complete")),
            "supplement_accepted": sum(
                1 for attempt in attempts if attempt.get("source") == "supplement" and _accepted(attempt)
            ),
        },
        "family_metrics": family_metrics,
        "stratification": stratification,
        "accepted_samples": samples,
        "failed_attempts": failure_rows,
        "failure_summary": {
            "by_skill": dict(sorted(failures_by_skill.items())),
            "yibao_attempts": attempts_by_skill.get("医保申诉", 0),
            "yibao_failures": failures_by_skill.get("医保申诉", 0),
            "yibao_terminal_contract_failure_rate": (
                round(
                    failures_by_skill.get("医保申诉", 0)
                    / attempts_by_skill.get("医保申诉", 1),
                    6,
                )
                if attempts_by_skill.get("医保申诉", 0)
                else None
            ),
            "yibao_success_after_explicit_terminal_artifact_prompt": any(
                _accepted(attempt)
                and (attempt.get("payload") or {}).get("skill_name") == "医保申诉"
                for attempt in attempts
            ),
        },
        "derived_child_runs": child_runs,
        "counting_note": (
            "Derived child runs are retained in the all-runtime baseline but excluded from the "
            "16 planned top-level D1 sample target."
        ),
        "artifact_validation": {
            "artifact_count": sum(len(sample["artifacts"]) for sample in samples),
            "failed_sample_count": artifact_failures,
            "all_passed": artifact_failures == 0,
            "absolute_paths_committed": False,
        },
        "baseline_coverage": {
            "ready": readiness["ready"],
            "exact_success_shadow_family_counts": readiness["exact_success_shadow_family_counts"],
            "exact_success_shadow_family_work_sample_counts": readiness[
                "exact_success_shadow_family_work_sample_counts"
            ],
            "exact_success_shadow_family_work_call_counts": readiness[
                "exact_success_shadow_family_work_call_counts"
            ],
            "missing_families": readiness["missing_families"],
        },
        "limitations": [
            "D1 estimates variance, repeatability, and execution cost; it does not produce profile candidates.",
            "Nearest-rank P95 at four new samples per family is the maximum and is not calibration evidence.",
            "The first three Yibao attempts failed terminal contracts; the fourth succeeded on the same synthetic SQLite fixture after the prompt explicitly required all terminal artifacts, indicating prompt-sensitive completion behavior.",
            "D2 requires a separate manual decision and remains disabled.",
        ],
        "validation_errors": errors,
        "next_actions": [
            "manually review D1 workload diversity, variance, cost, and all retained failures",
            "review and harden Yibao terminal-artifact prompting before approving the clinical D2 stratum",
            "approve or amend the D2 sampling manifest in a separate decision; do not freeze profiles or enable A1b",
        ],
    }


def render_markdown(report: dict[str, Any]) -> str:
    decision = report["decision"]
    sampling = report["top_level_sampling"]
    lines = [
        "# Runtime Execution Budget D1 Evidence",
        "",
        f"- schema: `{report['schema_version']}`",
        f"- generated_at: `{report['generated_at']}`",
        "- writes_db: `false`",
        f"- status: `{decision['status']}`",
        f"- d1_complete: `{str(decision['d1_complete']).lower()}`",
        f"- proceed_to_d2: `{str(decision['proceed_to_d2']).lower()}`",
        f"- profile_values_frozen: `{str(decision['profile_values_frozen']).lower()}`",
        f"- proceed_to_a1b: `{str(decision['proceed_to_a1b']).lower()}`",
        "",
        "## Sampling Result",
        "",
        f"- planned top-level target: `{sampling['target']}`",
        f"- accepted top-level samples: `{sampling['accepted']}` (target met: `{str(sampling['target_met']).lower()}`)",
        f"- all top-level attempts retained: `{sampling['attempts']}`",
        f"- failed attempts: `{sampling['failed_attempts']}`",
        f"- failure rate: `{sampling['failure_rate']:.2%}`",
        f"- original batch complete: `{str(sampling['batch_receipt_complete']).lower()}`",
        f"- accepted supplements: `{sampling['supplement_accepted']}`",
        "",
        "The original batch remains incomplete because the planned Yibao sample failed twice. PPI V2 and a later Yibao terminal-artifact run are retained as distinct supplements; neither erases the three failed Yibao attempts.",
        "",
        "| family | accepted | distinct skills | work min/p50/max | LLM min/p50/max | duration ms min/p50/max |",
        "|---|---:|---:|---|---|---|",
    ]
    for family in FAMILIES:
        metrics = report["family_metrics"][family]
        work = metrics["work_tool_calls"]
        llm = metrics["llm_rounds"]
        duration = metrics["duration_ms"]
        lines.append(
            f"| {family} | {metrics['accepted_samples']} | {metrics['distinct_skills']} | "
            f"{work['min']}/{work['p50']}/{work['max']} | {llm['min']}/{llm['p50']}/{llm['max']} | "
            f"{duration['min']}/{duration['p50']}/{duration['max']} |"
        )

    lines.extend(
        [
            "",
            "## Stratification",
            "",
            f"- all_passed: `{str(report['stratification']['all_passed']).lower()}`",
            f"- artifact_formats: `{json.dumps(report['stratification']['artifact_formats'], ensure_ascii=False)}`",
            f"- clinical_skills: `{json.dumps(report['stratification']['clinical_skills'], ensure_ascii=False)}`",
            "",
        ]
    )
    for check, passed in report["stratification"]["checks"].items():
        lines.append(f"- {check}: `{'pass' if passed else 'fail'}`")

    lines.extend(
        [
            "",
            "## Accepted Samples",
            "",
            "| sample | family | skill | run | work | LLM | artifacts | validation |",
            "|---|---|---|---|---:|---:|---:|---|",
        ]
    )
    for sample in report["accepted_samples"]:
        lines.append(
            f"| {_cell(sample['sample_id'])} | {_cell(sample['family'])} | {_cell(sample['skill_name'])} | "
            f"`{_cell(sample['run_id'])}` | {_cell(sample['work_tool_calls'])} | {_cell(sample['llm_rounds'])} | "
            f"{len(sample['artifacts'])} | {'pass' if sample['passed'] else 'fail'} |"
        )

    lines.extend(
        [
            "",
            "## Artifact Validation",
            "",
            f"- artifact_count: `{report['artifact_validation']['artifact_count']}`",
            f"- all_passed: `{str(report['artifact_validation']['all_passed']).lower()}`",
            "- committed metadata contains names, sizes, hashes, and checks only; local absolute storage paths are excluded.",
            "",
            "| run | artifact | format | bytes | sha256 | checks | result |",
            "|---|---|---|---:|---|---|---|",
        ]
    )
    for sample in report["accepted_samples"]:
        for artifact in sample["artifacts"]:
            lines.append(
                f"| `{sample['run_id']}` | {_cell(artifact['name'])} | {_cell(artifact['format'])} | "
                f"{artifact['size_bytes']} | `{artifact['sha256']}` | {_cell(', '.join(artifact['checks']))} | "
                f"{'pass' if artifact['passed'] else 'fail'} |"
            )

    lines.extend(
        [
            "",
            "## Retained Failures",
            "",
            "| sample | attempt | skill | run | work | LLM | failed tools | terminal error |",
            "|---|---:|---|---|---:|---:|---:|---|",
        ]
    )
    for failure in report["failed_attempts"]:
        lines.append(
            f"| {_cell(failure['sample_id'])} | {_cell(failure['attempt_number'])} | "
            f"{_cell(failure['skill_name'])} | `{_cell(failure['run_id'])}` | {_cell(failure['work_tool_calls'])} | "
            f"{_cell(failure['llm_rounds'])} | {_cell(failure['tool_results_failed'])} | "
            f"{_cell(failure['error_text'])} |"
        )
    lines.extend(
        [
            "",
            f"Yibao terminal-contract failures: `{report['failure_summary']['yibao_failures']}/{report['failure_summary']['yibao_attempts']}` attempts. The final attempt succeeded after explicitly requiring all terminal artifacts.",
            "",
            "## Derived Child Observation",
            "",
            report["counting_note"],
            "",
            "| child run | parent | purpose | skill | status | work | LLM | counting |",
            "|---|---|---|---|---|---:|---:|---|",
        ]
    )
    for child in report["derived_child_runs"]:
        lines.append(
            f"| `{child['run_id']}` | `{child['parent_run_id']}` | {_cell(child['run_purpose'])} | "
            f"{_cell(child['skill_name'])} | {_cell(child['status'])} | {_cell(child['work_tool_calls'])} | "
            f"{_cell(child['llm_rounds'])} | excluded from top-level target |"
        )

    lines.extend(["", "## Decision Boundary", ""])
    for limitation in report["limitations"]:
        lines.append(f"- {limitation}")
    lines.extend(["", "## Next Actions", ""])
    for index, action in enumerate(report["next_actions"], 1):
        lines.append(f"{index}. {action}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the read-only D1 execution-budget evidence pack.")
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--supplement", type=Path, action="append", default=[])
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path, required=True)
    args = parser.parse_args(argv)

    batch = _read_json(args.batch)
    supplements = [_read_json(path) for path in args.supplement]
    attempts = collect_attempts(batch, supplements)
    run_ids = [str((attempt.get("payload") or {}).get("run_id") or "") for attempt in attempts]
    accepted_ids = [
        str((attempt.get("payload") or {}).get("run_id") or "")
        for attempt in attempts
        if _accepted(attempt)
    ]
    with get_conn() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        try:
            run_rows = load_run_rows(conn, [run_id for run_id in run_ids if run_id])
            child_rows = load_child_rows(conn, [run_id for run_id in accepted_ids if run_id])
        finally:
            conn.rollback()

    report = build_report(
        batch=batch,
        supplements=supplements,
        run_rows=run_rows,
        child_runs=child_rows,
        baseline=_read_json(args.baseline),
        source_paths={
            "batch": str(args.batch),
            "supplements": [str(path) for path in args.supplement],
            "baseline": str(args.baseline),
        },
    )
    args.output_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.output_md.write_text(render_markdown(report), encoding="utf-8")
    return 0 if report["decision"]["d1_complete"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
