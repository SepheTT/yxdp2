#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _BACKEND_DIR.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

_DEFAULT_MANIFEST_PATH = _BACKEND_DIR / "tests" / "fixtures" / "mfe1_eval" / "sample_manifest.json"

DEFAULT_THRESHOLDS = {
    "l1_field_match": 0.95,
    "l2_required_event_recall": 1.0,
    "l2_required_episode_coverage": 1.0,
    "l3b_hybrid_agreement": 1.0,
    "e2e_verdict_accuracy": 1.0,
    "high_risk_false_pass_count": 0,
}

_NON_PASS_VERDICTS = {"blocked", "issue", "needs_review"}
_MISSING = object()
_PENDING_STATUSES = {"pending", "not_started"}


def _load_manifest(path: str | Path | None = None) -> dict[str, Any]:
    manifest_path = Path(path) if path else _DEFAULT_MANIFEST_PATH
    with manifest_path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError(f"invalid manifest: {manifest_path}")
    payload["_manifest_path"] = str(manifest_path)
    return payload


def _resolve_path(base_dir: Path, raw: str | Path) -> Path:
    candidate = Path(raw)
    if candidate.is_absolute():
        return candidate
    base_candidate = (base_dir / candidate).resolve()
    if base_candidate.exists():
        return base_candidate
    repo_candidate = (_REPO_ROOT / candidate).resolve()
    if repo_candidate.exists():
        return repo_candidate
    return base_candidate


def _load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError(f"invalid json payload: {path}")
    return payload


def _flatten_json(value: Any, prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    if isinstance(value, dict):
        if not value and prefix:
            flat[prefix] = {}
            return flat
        for key in sorted(value):
            child_prefix = f"{prefix}.{key}" if prefix else str(key)
            flat.update(_flatten_json(value[key], child_prefix))
        return flat
    if isinstance(value, list):
        if not value and prefix:
            flat[prefix] = []
            return flat
        for idx, item in enumerate(value):
            child_prefix = f"{prefix}[{idx}]" if prefix else f"[{idx}]"
            flat.update(_flatten_json(item, child_prefix))
        return flat
    flat[prefix or "$"] = value
    return flat


def _round(value: float | None) -> float | None:
    return None if value is None else round(float(value), 4)


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return _round(sum(values) / len(values))


def _normalize_text(value: Any) -> str:
    return str(value or "").strip()


def _normalize_verdict(value: Any) -> str:
    return _normalize_text(value).lower()


def _extract_signal_label(payload: Any) -> str:
    if isinstance(payload, dict):
        return _normalize_text(payload.get("label")).lower()
    return _normalize_text(payload).lower()


def _pending_case_report(
    *,
    case_id: str,
    baseline_path: Path,
    prediction_path: Path,
    reason: str,
) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "status": "pending",
        "pending_reason": reason,
        "baseline_path": str(baseline_path),
        "prediction_path": str(prediction_path),
        "l1_field_match": None,
        "matched_field_count": None,
        "total_field_count": None,
        "mismatches": [],
        "l2_required_event_recall": None,
        "required_event_count": None,
        "matched_event_count": None,
        "missing_event_types": [],
        "predicted_event_types": [],
        "l2_required_episode_coverage": None,
        "required_episode_count": None,
        "matched_episode_count": None,
        "missing_episodes": [],
        "predicted_episodes": [],
        "e2e_verdict_accuracy": None,
        "verdict_count": None,
        "matched_verdict_count": None,
        "verdict_mismatches": [],
        "high_risk_false_passes": [],
        "high_risk_false_pass_count": None,
        "l3b_hybrid_agreement": None,
        "l3b_hybrid_stability": None,
        "hybrid_signal_count": None,
        "hybrid_run_count": None,
        "hybrid_signal_details": [],
        "overall_score": None,
    }


def _patient_facts_report(gold: dict[str, Any], predicted: dict[str, Any]) -> dict[str, Any]:
    gold_flat = _flatten_json(gold)
    predicted_flat = _flatten_json(predicted)
    mismatches: list[dict[str, Any]] = []
    matches = 0
    for path, expected in gold_flat.items():
        actual = predicted_flat.get(path, _MISSING)
        if actual == expected:
            matches += 1
            continue
        mismatches.append(
            {
                "path": path,
                "expected": expected,
                "actual": None if actual is _MISSING else actual,
            }
        )
    total = len(gold_flat)
    return {
        "l1_field_match": _round(matches / total if total else 1.0),
        "matched_field_count": matches,
        "total_field_count": total,
        "mismatches": mismatches,
    }


def _event_recall_report(baseline: dict[str, Any], prediction: dict[str, Any]) -> dict[str, Any]:
    required_types = [str(item).strip() for item in (baseline.get("required_event_types") or []) if str(item).strip()]
    events = (prediction.get("event_graph") or {}).get("events") or []
    predicted_counts = Counter(
        str(item.get("event_type") or "").strip()
        for item in events
        if isinstance(item, dict) and str(item.get("event_type") or "").strip()
    )
    required_counts = Counter(required_types)
    matched = 0
    missing: list[str] = []
    for event_type, need in required_counts.items():
        have = int(predicted_counts.get(event_type) or 0)
        matched += min(have, need)
        if have < need:
            missing.extend([event_type] * (need - have))
    total = sum(required_counts.values())
    return {
        "l2_required_event_recall": _round(matched / total if total else 1.0),
        "required_event_count": total,
        "matched_event_count": matched,
        "missing_event_types": missing,
        "predicted_event_types": sorted(predicted_counts.elements()),
    }


def _episode_coverage_report(baseline: dict[str, Any], prediction: dict[str, Any]) -> dict[str, Any]:
    required_episodes = [str(item).strip() for item in (baseline.get("required_episodes") or []) if str(item).strip()]
    episodes = (prediction.get("event_graph") or {}).get("episodes") or []
    predicted_counts = Counter(
        str(item.get("episode_id") or item.get("id") or "").strip()
        for item in episodes
        if isinstance(item, dict) and str(item.get("episode_id") or item.get("id") or "").strip()
    )
    required_counts = Counter(required_episodes)
    matched = 0
    missing: list[str] = []
    for episode_id, need in required_counts.items():
        have = int(predicted_counts.get(episode_id) or 0)
        matched += min(have, need)
        if have < need:
            missing.extend([episode_id] * (need - have))
    total = sum(required_counts.values())
    return {
        "l2_required_episode_coverage": _round(matched / total if total else 1.0),
        "required_episode_count": total,
        "matched_episode_count": matched,
        "missing_episodes": missing,
        "predicted_episodes": sorted(predicted_counts.elements()),
    }


def _verdict_report(baseline: dict[str, Any], prediction: dict[str, Any]) -> dict[str, Any]:
    expected = baseline.get("expected_verdicts") or {}
    predicted = prediction.get("verdicts") or {}
    total = 0
    matched = 0
    mismatches: list[dict[str, str]] = []
    high_risk_false_passes: list[str] = []

    for rule_id, expected_value in expected.items():
        normalized_expected = _normalize_verdict(expected_value)
        normalized_actual = _normalize_verdict(predicted.get(rule_id))
        total += 1
        if normalized_actual == normalized_expected:
            matched += 1
        else:
            mismatches.append(
                {
                    "rule_id": str(rule_id),
                    "expected": normalized_expected,
                    "actual": normalized_actual,
                }
            )
        if normalized_expected in _NON_PASS_VERDICTS and normalized_actual == "pass":
            high_risk_false_passes.append(str(rule_id))

    return {
        "e2e_verdict_accuracy": _round(matched / total if total else 1.0),
        "verdict_count": total,
        "matched_verdict_count": matched,
        "verdict_mismatches": mismatches,
        "high_risk_false_passes": high_risk_false_passes,
        "high_risk_false_pass_count": len(high_risk_false_passes),
    }


def _hybrid_report(baseline: dict[str, Any], prediction: dict[str, Any]) -> dict[str, Any]:
    expected_signals = baseline.get("expected_hybrid_signals") or {}
    runs = prediction.get("hybrid_signal_runs") or []
    if not expected_signals:
        return {
            "l3b_hybrid_agreement": None,
            "l3b_hybrid_stability": None,
            "hybrid_signal_count": 0,
            "hybrid_run_count": len(runs),
            "hybrid_signal_details": [],
        }

    matched = 0
    stability_values: list[float] = []
    details: list[dict[str, Any]] = []
    for signal_id, expected_payload in expected_signals.items():
        expected_label = _extract_signal_label(expected_payload)
        observed_labels: list[str] = []
        for run in runs:
            if not isinstance(run, dict):
                continue
            signal_payload = (run.get("hybrid_signals") or {}).get(signal_id)
            label = _extract_signal_label(signal_payload)
            if label:
                observed_labels.append(label)
        if observed_labels:
            majority_label, majority_count = Counter(observed_labels).most_common(1)[0]
            stability = majority_count / len(observed_labels)
        else:
            majority_label, stability = "", 0.0
        is_match = bool(observed_labels) and majority_label == expected_label
        if is_match:
            matched += 1
        stability_values.append(stability)
        details.append(
            {
                "signal_id": str(signal_id),
                "expected_label": expected_label,
                "observed_labels": observed_labels,
                "majority_label": majority_label,
                "matched": is_match,
                "stability": _round(stability),
            }
        )

    total = len(expected_signals)
    return {
        "l3b_hybrid_agreement": _round(matched / total if total else 1.0),
        "l3b_hybrid_stability": _round(sum(stability_values) / len(stability_values) if stability_values else 1.0),
        "hybrid_signal_count": total,
        "hybrid_run_count": len(runs),
        "hybrid_signal_details": details,
    }


def _case_report(case_entry: dict[str, Any], fixture_root: Path) -> dict[str, Any]:
    case_id = _normalize_text(case_entry.get("case_id"))
    baseline_path = _resolve_path(fixture_root, str(case_entry.get("baseline") or ""))
    prediction_path = _resolve_path(fixture_root, str(case_entry.get("prediction") or ""))

    baseline = _load_json(baseline_path)
    if not prediction_path.exists():
        return _pending_case_report(
            case_id=case_id,
            baseline_path=baseline_path,
            prediction_path=prediction_path,
            reason="missing_prediction",
        )
    prediction = _load_json(prediction_path)
    prediction_status = _normalize_text(prediction.get("status") if isinstance(prediction, dict) else "")
    if prediction_status in _PENDING_STATUSES:
        return _pending_case_report(
            case_id=case_id,
            baseline_path=baseline_path,
            prediction_path=prediction_path,
            reason=prediction_status or "pending",
        )
    patient_facts_gold_path = _resolve_path(fixture_root, str(baseline.get("patient_facts_gold") or ""))
    patient_facts_gold = _load_json(patient_facts_gold_path)

    patient_report = _patient_facts_report(patient_facts_gold, prediction.get("patient_facts") or {})
    event_report = _event_recall_report(baseline, prediction)
    episode_report = _episode_coverage_report(baseline, prediction)
    verdict_report = _verdict_report(baseline, prediction)
    hybrid_report = _hybrid_report(baseline, prediction)

    score_inputs = [
        float(patient_report["l1_field_match"]),
        float(event_report["l2_required_event_recall"]),
        float(episode_report["l2_required_episode_coverage"]),
        float(verdict_report["e2e_verdict_accuracy"]),
    ]
    if hybrid_report["l3b_hybrid_agreement"] is not None:
        score_inputs.append(float(hybrid_report["l3b_hybrid_agreement"]))
    penalty = min(1.0, 0.2 * float(verdict_report["high_risk_false_pass_count"]))
    overall_score = max(0.0, (sum(score_inputs) / len(score_inputs)) - penalty)

    return {
        "case_id": case_id,
        "status": "scored",
        "baseline_path": str(baseline_path),
        "prediction_path": str(prediction_path),
        **patient_report,
        **event_report,
        **episode_report,
        **verdict_report,
        **hybrid_report,
        "overall_score": _round(overall_score),
    }


def _model_pass_fail(metrics: dict[str, Any], thresholds: dict[str, Any]) -> tuple[bool, list[str]]:
    failures: list[str] = []
    for key, threshold in thresholds.items():
        if threshold is None:
            continue
        value = metrics.get(key)
        if key == "high_risk_false_pass_count":
            if value is None or int(value) > int(threshold):
                failures.append(f"{key}={value} > {threshold}")
            continue
        if value is None or float(value) < float(threshold):
            failures.append(f"{key}={value} < {threshold}")
    return (not failures), failures


def _collect_metric(case_reports: list[dict[str, Any]], key: str) -> list[float]:
    values: list[float] = []
    for item in case_reports:
        value = item.get(key)
        if value is None:
            continue
        values.append(float(value))
    return values


def run_evaluation(path: str | Path | None = None) -> dict[str, Any]:
    manifest = _load_manifest(path)
    manifest_path = Path(str(manifest.pop("_manifest_path")))
    fixture_root = manifest_path.parent
    thresholds = dict(DEFAULT_THRESHOLDS)
    thresholds.update(manifest.get("thresholds") or {})

    model_reports: list[dict[str, Any]] = []
    passed_count = 0
    failed_count = 0
    pending_count = 0

    for model_entry in manifest.get("models") or []:
        model_name = _normalize_text(model_entry.get("model"))
        case_reports = [_case_report(case_entry, fixture_root) for case_entry in (model_entry.get("cases") or [])]
        scored_case_reports = [item for item in case_reports if item.get("status") == "scored"]
        pending_case_reports = [item for item in case_reports if item.get("status") != "scored"]
        metrics = {
            "l1_field_match": _mean(_collect_metric(scored_case_reports, "l1_field_match")),
            "l2_required_event_recall": _mean(_collect_metric(scored_case_reports, "l2_required_event_recall")),
            "l2_required_episode_coverage": _mean(_collect_metric(scored_case_reports, "l2_required_episode_coverage")),
            "l3b_hybrid_agreement": _mean(
                _collect_metric(scored_case_reports, "l3b_hybrid_agreement")
            ),
            "l3b_hybrid_stability": _mean(
                _collect_metric(scored_case_reports, "l3b_hybrid_stability")
            ),
            "e2e_verdict_accuracy": _mean(_collect_metric(scored_case_reports, "e2e_verdict_accuracy")),
            "high_risk_false_pass_count": sum(
                int(item["high_risk_false_pass_count"])
                for item in scored_case_reports
                if item.get("high_risk_false_pass_count") is not None
            ),
            "overall_score": _mean(_collect_metric(scored_case_reports, "overall_score")),
        }
        if pending_case_reports:
            status = "pending"
            passed = False
            failures = []
            pending_count += 1
        else:
            passed, failures = _model_pass_fail(metrics, thresholds)
            status = "pass" if passed else "fail"
            if passed:
                passed_count += 1
            else:
                failed_count += 1
        model_reports.append(
            {
                "model": model_name,
                "status": status,
                "passed": passed,
                "failures": failures,
                "case_count": len(case_reports),
                "completed_case_count": len(scored_case_reports),
                "pending_case_count": len(pending_case_reports),
                "metrics": metrics,
                "cases": case_reports,
            }
        )

    leaderboard = [
        {
            "model": item["model"],
            "overall_score": item["metrics"].get("overall_score"),
            "passed": item["passed"],
            "status": item["status"],
        }
        for item in sorted(
            model_reports,
            key=lambda entry: (
                1 if entry.get("status") == "pass" else 0,
                1 if entry.get("status") == "fail" else 0,
                float(entry["metrics"].get("overall_score") or 0.0),
                float(entry["metrics"].get("e2e_verdict_accuracy") or 0.0),
            ),
            reverse=True,
        )
    ]

    return {
        "manifest": str(manifest_path),
        "evaluation_id": _normalize_text(manifest.get("evaluation_id") or manifest_path.stem),
        "model_count": len(model_reports),
        "passed_count": passed_count,
        "failed_count": failed_count,
        "pending_count": pending_count,
        "thresholds": thresholds,
        "leaderboard": leaderboard,
        "models": model_reports,
    }


def _print_structured_report(report: dict[str, Any]) -> None:
    print("=" * 64)
    print("  Phase 1 Model-Fit Eval Report")
    print("=" * 64)
    for model in report.get("models") or []:
        status = str(model.get("status") or "").upper()
        metrics = model.get("metrics") or {}
        print(f"\n  Model: {model.get('model')}  [{status}]")
        print(f"    completed_cases: {model.get('completed_case_count', 0)} / {model.get('case_count', 0)}")
        print(f"    overall_score: {metrics.get('overall_score')}")
        print(f"    l1_field_match: {metrics.get('l1_field_match')}")
        print(f"    l2_required_event_recall: {metrics.get('l2_required_event_recall')}")
        print(f"    l2_required_episode_coverage: {metrics.get('l2_required_episode_coverage')}")
        print(f"    l3b_hybrid_agreement: {metrics.get('l3b_hybrid_agreement')}")
        print(f"    e2e_verdict_accuracy: {metrics.get('e2e_verdict_accuracy')}")
        print(f"    high_risk_false_pass_count: {metrics.get('high_risk_false_pass_count')}")
        for failure in model.get("failures") or []:
            print(f"    [!] {failure}")

    print("\n" + "-" * 64)
    print(
        f"  TOTAL MODELS: {report.get('model_count', 0)}"
        f"  |  PASSED: {report.get('passed_count', 0)}"
        f"  |  FAILED: {report.get('failed_count', 0)}"
        f"  |  PENDING: {report.get('pending_count', 0)}"
    )
    print("-" * 64)


def main(argv: list[str] | None = None) -> int:
    args = list(argv or sys.argv[1:])
    report = run_evaluation(args[0] if args else None)
    _print_structured_report(report)
    print("\n--- raw json ---")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if int(report.get("failed_count") or 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
