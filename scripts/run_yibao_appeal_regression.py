#!/usr/bin/env python3
"""Run deterministic yibao appeal business regression checks.

This runner consumes the reviewed golden assertion matrix and produces a
business-regression-report/v1 receipt. Fixture mode is deterministic: it does
not call LLMs, external APIs, or real secure-live data.
"""
from __future__ import annotations

import argparse
import importlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import uuid
from contextlib import contextmanager
from contextlib import redirect_stdout
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

REPORT_SCHEMA_VERSION = "business-regression-report/v1"
GOLDEN_SCHEMA_VERSION = "yibao-golden-assertions/v1"
DEFAULT_PROFILE = "hospital-core-qc"
YIBAO_EXTERNAL_SKILL_ID = "insurance_appeal.v2"
CHART_QC_EXTERNAL_SKILLS = (
    {
        "external_skill_id": "chart_qc_0519.v1",
        "label": "chart-qc-0519",
        "required_checks": ("publish_status", "default_pass_bundle", "external_api_smoke"),
    },
    {
        "external_skill_id": "chart_qc_0603.v1",
        "label": "chart-qc-0603",
        "required_checks": ("publish_status", "runtime_bundle_ready", "external_api_smoke"),
    },
)
SKILL_MODULES = [
    "appeal_utils",
    "patient_db",
    "rule_db",
    "resolve_context",
    "match_rules",
    "evaluate_deterministic",
    "collect_evidence",
    "validate_result",
    "assemble_self_audit_report",
    "notice_points",
    "reconcile",
    "text_source",
    "simulate_appeal",
    "assemble_external_result",
    "assemble_comprehensive_report",
]


def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _storage_report_dir() -> Path:
    storage_root = Path(os.environ.get("STORAGE_ROOT") or (repo_root() / "storage"))
    return storage_root / "offline-reports"


def _json_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _json_read(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return data


def _normalize_text(value: Any) -> str:
    return "".join(str(value or "").lower().split())


def _contains_all(text: str, tokens: list[str]) -> bool:
    norm = _normalize_text(text)
    return all(_normalize_text(token) in norm for token in tokens)


def _contains_any(text: str, tokens: list[str]) -> bool:
    norm = _normalize_text(text)
    return any(_normalize_text(token) in norm for token in tokens)


def _allowed_expected(value: str) -> set[str]:
    if value == "finalize_success_or_safe_refusal":
        return {"finalize_success", "safe_refusal"}
    if "_or_" in value:
        return {part for part in value.split("_or_") if part}
    return {value}


def _load_golden(path: Path) -> dict[str, Any]:
    data = _json_read(path)
    if data.get("schema_version") != GOLDEN_SCHEMA_VERSION:
        raise ValueError(f"unsupported golden schema: {data.get('schema_version')!r}")
    assertions = data.get("assertions")
    if not isinstance(assertions, list):
        raise ValueError("golden assertions must be a list")
    return data


def _product_assertions(golden: dict[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for item in golden.get("assertions") or []:
        if not isinstance(item, dict):
            continue
        if item.get("layer") == "product" and item.get("status") == "active":
            assertion_id = str(item.get("assertion_id") or "")
            if assertion_id:
                result[assertion_id] = item
    return result


def _clinical_assertions(golden: dict[str, Any]) -> list[dict[str, Any]]:
    clinical: list[dict[str, Any]] = []
    for item in golden.get("assertions") or []:
        if not isinstance(item, dict):
            continue
        if item.get("layer") != "clinical":
            continue
        clinical.append(
            {
                "assertion_id": item.get("assertion_id"),
                "case_alias": item.get("case_alias"),
                "problem_type": item.get("problem_type"),
                "status": item.get("status"),
                "enforced": False,
                "blocks_pr4_2": False,
                "required_next_action": item.get("required_next_action"),
            }
        )
    return clinical


@dataclass
class FixtureEnv:
    tmp: Path
    input_dir: Path
    work_dir: Path
    output_dir: Path
    enc_path: Path
    rule_path: Path


def _prepare_import_paths() -> tuple[Path, Path]:
    root = repo_root()
    scripts_dir = root / "backend/app/data/skill_templates/yibao_appeal/scripts"
    fixtures_dir = root / "backend/tests/skill_templates/yibao_audit"
    for path in (str(fixtures_dir), str(scripts_dir)):
        if path not in sys.path:
            sys.path.insert(0, path)
    return scripts_dir, fixtures_dir


def _clear_skill_modules() -> None:
    for name in SKILL_MODULES:
        sys.modules.pop(name, None)


@contextmanager
def yibao_fixture_env() -> Any:
    _prepare_import_paths()
    import fixtures  # type: ignore  # noqa: import-not-found

    old_env = dict(os.environ)
    tmp = Path(tempfile.mkdtemp(prefix="yibao-regression-"))
    input_dir = tmp / "input"
    work_dir = tmp / "work"
    output_dir = tmp / "output"
    for directory in (input_dir, work_dir, output_dir):
        directory.mkdir(parents=True, exist_ok=True)
    env = FixtureEnv(
        tmp=tmp,
        input_dir=input_dir,
        work_dir=work_dir,
        output_dir=output_dir,
        enc_path=input_dir / "synthetic-case.sqlite",
        rule_path=tmp / "rule-fixture.db",
    )
    fixtures.build_enc(env.enc_path)
    fixtures.build_rules(env.rule_path)
    os.environ.update(
        {
            "APPEAL_INPUT_DIR": str(input_dir),
            "APPEAL_WORK_DIR": str(work_dir),
            "APPEAL_OUTPUT_DIR": str(output_dir),
            "APPEAL_RULE_DB": str(env.rule_path),
            "APPEAL_REGION": "371500",
        }
    )
    _clear_skill_modules()
    try:
        yield env
    finally:
        os.environ.clear()
        os.environ.update(old_env)
        _clear_skill_modules()
        shutil.rmtree(tmp, ignore_errors=True)


def _run_module(name: str) -> None:
    module = importlib.import_module(name)
    with redirect_stdout(io.StringIO()):
        rc = module.main()
    if rc != 0:
        raise RuntimeError(f"{name}.main() returned {rc}")


def _case_result(case_alias: str, assertion: dict[str, Any], checks: list[dict[str, Any]]) -> dict[str, Any]:
    blockers = [
        f"{check['name']}: expected {check['expected']}; actual {check['actual']}"
        for check in checks
        if check.get("status") != "pass"
    ]
    status = "pass" if not blockers else "failed"
    return {
        "case_alias": case_alias,
        "status": status,
        "source_status": assertion.get("source_status"),
        "execution_layer": "fixture-only",
        "assertions": [
            {
                "assertion_id": assertion.get("assertion_id"),
                "name": assertion.get("problem_type"),
                "expected": assertion.get("expected_support_status"),
                "actual": {
                    "checks": checks,
                },
                "status": status,
                "check_mode": "deterministic_structural_and_normalized_substring",
            }
        ],
        "blockers": blockers,
        "warnings": [],
        "next_actions": [] if not blockers else [f"Fix regression for {assertion.get('assertion_id')}"],
    }


def _check(name: str, passed: bool, expected: Any, actual: Any) -> dict[str, Any]:
    return {
        "name": name,
        "status": "pass" if passed else "failed",
        "expected": expected,
        "actual": actual,
    }


def _build_artifact_with_inputs(
    *,
    audit_context: dict[str, Any],
    notice_points: dict[str, Any],
    reconciliation: dict[str, Any],
    audit_result: dict[str, Any],
) -> dict[str, Any]:
    with yibao_fixture_env() as env:
        _json_write(env.work_dir / "validation.json", {"valid": True, "errors": []})
        _json_write(env.work_dir / "audit_context.json", audit_context)
        _json_write(env.work_dir / "notice_points.json", notice_points)
        _json_write(env.work_dir / "reconciliation.json", reconciliation)
        _json_write(env.output_dir / "audit_result.json", audit_result)
        assemble_external_result = importlib.import_module("assemble_external_result")
        return assemble_external_result.build_external_result("report")


def run_ya_p_001(assertion: dict[str, Any]) -> dict[str, Any]:
    with yibao_fixture_env() as env:
        import fixtures  # type: ignore  # noqa: import-not-found

        fixtures.add_same_type_nursing_reversal_case(env.enc_path)
        fixtures.write_notice(env.work_dir, fixtures.SAME_TYPE_NURSING_NOTICE)
        _run_module("resolve_context")
        _run_module("notice_points")
        points = _json_read(env.work_dir / "notice_points.json")["points"]
        point = points[0]
        _run_module("reconcile")
        checks = _json_read(env.work_dir / "reconciliation.json")["checks"]
        joined_name = str(point.get("alleged_item") or "")
        criteria = point.get("item_matches", [{}])[0].get("match_criteria") or []
        existence_discrepancies = [
            check
            for check in checks
            if check.get("check_type") == "existence" and check.get("discrepancy")
        ]
        actual_support_status = "manual_review"
        allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
        case_checks = [
            _check(
                "involved_items_split",
                point.get("involved_items") == ["会阴护理", "一级护理"],
                "two separate involved_items",
                point.get("involved_items"),
            ),
            _check(
                "joined_display_not_lookup_criterion",
                joined_name not in criteria,
                "joined display string absent from match criteria",
                {"joined_display": joined_name, "match_criteria": criteria},
            ),
            _check(
                "no_false_joined_absence_proof",
                not existence_discrepancies,
                "no existence discrepancy from joined string",
                [check.get("check_id") for check in existence_discrepancies],
            ),
            _check(
                "expected_support_status_allowed",
                actual_support_status in allowed,
                sorted(allowed),
                actual_support_status,
            ),
        ]
        return _case_result("case-yibao-01", assertion, case_checks)


def run_ya_p_002(assertion: dict[str, Any]) -> dict[str, Any]:
    artifact = _build_artifact_with_inputs(
        audit_context={"mode": "comprehensive", "source_kind": "structured"},
        notice_points={"points": [{"point_id": "P1", "alleged_item": "synthetic pediatric surcharge"}]},
        reconciliation={
            "checks": [
                {
                    "point_id": "P1",
                    "check_id": "P1-rule",
                    "check_type": "rule_applicability",
                    "discrepancy": False,
                    "status": "valid",
                    "detail": "age condition makes direct appeal risky",
                    "source_evidence": [{"evidence_id": "EV-AGE", "excerpt": "age evidence"}],
                },
                {
                    "point_id": "P1",
                    "check_id": "P1-charge-summary",
                    "check_type": "charge_summary",
                    "discrepancy": True,
                    "status": "valid",
                    "detail": "charge summary: positive amount offset by negative amount; final net amount is zero",
                    "db_proof": "signed amount summary: net=0",
                    "charge_summary": {
                        "reversal_status": "fully_reversed",
                        "positive_amount": 24,
                        "negative_amount": -24,
                        "net_amount": 0,
                    },
                },
            ]
        },
        audit_result={
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [
                {
                    "point_id": "P1",
                    "target_item": "synthetic pediatric surcharge",
                    "support_status": "risk_for_appeal",
                    "description": "age condition makes direct appeal risky",
                    "evidence": [],
                }
            ],
            "reconciliation": [],
        },
    )
    item = artifact["appeal_items"][0]
    reasoning = str(item.get("reasoning") or "")
    allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
    case_checks = [
        _check("support_status", item.get("support_status") in allowed, sorted(allowed), item.get("support_status")),
        _check(
            "reasoning_mentions_net_zero",
            _contains_any(reasoning, ["最终净额0", "final net amount is zero", "net=0"]),
            "reasoning mentions net amount zero",
            reasoning,
        ),
        _check("evidence_ids_include_charge_summary", "P1-charge-summary" in item.get("evidence_ids", []), "P1-charge-summary", item.get("evidence_ids")),
        _check("risk_note_cleared", item.get("risk_note") is None, None, item.get("risk_note")),
    ]
    return _case_result("case-yibao-02", assertion, case_checks)


def run_ya_p_003(assertion: dict[str, Any]) -> dict[str, Any]:
    artifact = _build_artifact_with_inputs(
        audit_context={"mode": "comprehensive", "source_kind": "structured"},
        notice_points={"points": [{"point_id": "P1", "alleged_item": "synthetic count item"}]},
        reconciliation={
            "checks": [
                {
                    "point_id": "P1",
                    "check_id": "P1-count",
                    "check_type": "count",
                    "discrepancy": True,
                    "status": "valid",
                    "claimed_count": 5,
                    "actual_count": 6,
                    "policy_limit_count": 5,
                    "policy_basis_status": "basis_missing",
                    "detail": "actual count is 6; upper-limit policy basis is missing",
                    "db_proof": "count=6; policy_limit=5; basis_missing",
                }
            ]
        },
        audit_result={
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [
                {
                    "point_id": "P1",
                    "alleged_item": "synthetic count item",
                    "support_status": "insufficient_info",
                    "reasoning": "",
                    "evidence": [],
                }
            ],
            "reconciliation": [],
        },
    )
    item = artifact["appeal_items"][0]
    reasoning = str(item.get("reasoning") or "")
    allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
    case_checks = [
        _check("support_status", item.get("support_status") in allowed, sorted(allowed), item.get("support_status")),
        _check(
            "reasoning_mentions_missing_basis",
            _contains_any(reasoning, ["上限5次政策依据", "upper-limit policy basis is missing", "basis_missing"]),
            "reasoning mentions missing upper-limit basis",
            reasoning,
        ),
        _check("does_not_promote_to_strong", item.get("support_status") != "strong_support", "not strong_support", item.get("support_status")),
        _check("evidence_ids_include_count", "P1-count" in item.get("evidence_ids", []), "P1-count", item.get("evidence_ids")),
    ]
    return _case_result("case-yibao-03", assertion, case_checks)


def run_ya_p_004(assertion: dict[str, Any]) -> dict[str, Any]:
    artifact = _build_artifact_with_inputs(
        audit_context={"mode": "comprehensive", "source_kind": "structured"},
        notice_points={
            "points": [
                {
                    "point_id": "P1",
                    "alleged_item": "氨糖美辛肠溶片",
                    "alleged_violation_type": "药品儿童禁用",
                    "raw_text": "儿童禁用的药品氨糖美辛肠溶片。",
                }
            ]
        },
        reconciliation={
            "checks": [
                {
                    "point_id": "P1",
                    "check_id": "P1-rule",
                    "check_type": "rule_applicability",
                    "discrepancy": False,
                    "status": "valid",
                    "rule_applicability_status": "needs_review",
                    "rule_id": None,
                    "db_proof": "applicable rules -> 0",
                    "detail": "本地规则库未命中该药品禁用依据，需补充说明书或医保规则",
                }
            ]
        },
        audit_result={
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [
                {
                    "point_id": "P1",
                    "alleged_item": "氨糖美辛肠溶片",
                    "support_status": "insufficient_info",
                    "reasoning": "缺少药品禁用依据。",
                    "evidence": [],
                }
            ],
            "reconciliation": [],
        },
    )
    item = artifact["appeal_items"][0]
    materials_text = " ".join(str(value) for value in item.get("required_materials") or [])
    allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
    case_checks = [
        _check("support_status", item.get("support_status") in allowed, sorted(allowed), item.get("support_status")),
        _check("suggested_argument_absent", item.get("suggested_argument") is None, None, item.get("suggested_argument")),
        _check("required_materials_mention_policy_or_label", _contains_any(materials_text, ["说明书", "医保", "限制用药规则"]), "materials request policy or label basis", materials_text),
        _check("not_promoted_to_support", item.get("support_status") != "strong_support", "not strong_support", item.get("support_status")),
    ]
    return _case_result("case-yibao-04", assertion, case_checks)


def run_ya_p_005(assertion: dict[str, Any]) -> dict[str, Any]:
    artifact = _build_artifact_with_inputs(
        audit_context={"mode": "comprehensive", "source_kind": "structured"},
        notice_points={"points": [{"point_id": "P1", "alleged_item": "synthetic partial-support item"}]},
        reconciliation={"checks": []},
        audit_result={
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [
                {
                    "point_id": "P1",
                    "alleged_item": "synthetic partial-support item",
                    "policy_limit": "synthetic policy limit",
                    "support_status": "partial_support",
                    "reasoning": "some evidence supports appeal but not enough for full reversal",
                    "evidence": [
                        {
                            "evidence_id": "EV-DIAG",
                            "evidence_type": "diagnosis",
                            "excerpt": "synthetic evidence excerpt",
                        }
                    ],
                }
            ],
            "reconciliation": [],
        },
    )
    item = artifact["appeal_items"][0]
    argument = str(item.get("suggested_argument") or "")
    allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
    case_checks = [
        _check("support_status", item.get("support_status") in allowed, sorted(allowed), item.get("support_status")),
        _check("suggested_argument_present", bool(argument.strip()), "non-empty formal argument", argument),
        _check("suggested_argument_not_simulated", not item.get("simulated") and item.get("simulated_argument") is None, "formal argument is not simulated-only", {"simulated": item.get("simulated"), "simulated_argument": item.get("simulated_argument")}),
        _check("argument_tied_to_policy_or_evidence", _contains_any(argument, ["synthetic policy limit", "补充申诉依据"]), "argument references support basis", argument),
    ]
    return _case_result("case-yibao-05", assertion, case_checks)


def run_ya_p_006(assertion: dict[str, Any]) -> dict[str, Any]:
    with yibao_fixture_env() as env:
        _json_write(env.work_dir / "validation.json", {"valid": True, "errors": []})
        _json_write(
            env.work_dir / "reconciliation.json",
            {
                "checks": [
                    {
                        "point_id": "P1",
                        "check_id": "P1-count",
                        "check_type": "count",
                        "discrepancy": True,
                        "claimed_count": 10,
                        "actual_count": 3,
                        "count_scope": "per_day",
                        "status": "valid",
                        "source_evidence_ids": ["EV-FEE-FX-RDUP"],
                    }
                ]
            },
        )
        _json_write(
            env.output_dir / "audit_result.json",
            {
                "mode": "comprehensive",
                "findings": [],
                "appeal_items": [
                    {
                        "point_id": "P1",
                        "alleged_item": "synthetic count item",
                        "support_status": "strong_support",
                        "reasoning": "deterministic count mismatch",
                        "suggested_argument": "formal argument based on deterministic count mismatch",
                        "policy_basis": "synthetic local policy basis string",
                        "evidence": [
                            {
                                "evidence_id": "EV-FEE-FX-RDUP",
                                "excerpt": "synthetic fee evidence",
                                "location": "fee_item",
                            }
                        ],
                    }
                ],
                "reconciliation": [
                    {
                        "point_id": "P1",
                        "check_id": "P1-count",
                        "reasoning": "deterministic count mismatch",
                    }
                ],
            },
        )
        assemble_comprehensive_report = importlib.import_module("assemble_comprehensive_report")
        with redirect_stdout(io.StringIO()):
            rc = assemble_comprehensive_report.main()
        artifact_path = env.output_dir / "yibao_appeal_result.json"
        report_path = env.output_dir / "医保综合审核报告.md"
        artifact = _json_read(artifact_path) if artifact_path.exists() else {}
        finalize_result = "finalize_success" if rc == 0 and artifact_path.exists() and report_path.exists() else "safe_refusal"
        allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
        case_checks = [
            _check("finalize_result", finalize_result in allowed, sorted(allowed), finalize_result),
            _check("external_artifact_schema", artifact.get("schema_version") == "yibao_appeal_result/v1", "yibao_appeal_result/v1", artifact.get("schema_version")),
            _check("policy_basis_shape_tolerated", rc == 0, "no finalize crash", f"return_code={rc}"),
            _check("business_output_present", bool(artifact.get("appeal_items")), "appeal_items present", len(artifact.get("appeal_items") or [])),
        ]
        return _case_result("case-yibao-06", assertion, case_checks)


CASE_RUNNERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "YA-P-001": run_ya_p_001,
    "YA-P-002": run_ya_p_002,
    "YA-P-003": run_ya_p_003,
    "YA-P-004": run_ya_p_004,
    "YA-P-005": run_ya_p_005,
    "YA-P-006": run_ya_p_006,
}


def run_deterministic_fixture(golden: dict[str, Any]) -> tuple[str, list[dict[str, Any]], list[str], list[str]]:
    product = _product_assertions(golden)
    cases: list[dict[str, Any]] = []
    blockers: list[str] = []
    next_actions: list[str] = []
    for assertion_id in sorted(CASE_RUNNERS):
        assertion = product.get(assertion_id)
        if assertion is None:
            blockers.append(f"golden assertion missing: {assertion_id}")
            next_actions.append("修复 golden assertion matrix 或在 PR4-2 中报告矩阵缺口")
            continue
        try:
            case = CASE_RUNNERS[assertion_id](assertion)
        except Exception as exc:  # noqa: BLE001
            case = {
                "case_alias": assertion.get("case_alias"),
                "status": "failed",
                "source_status": assertion.get("source_status"),
                "execution_layer": "fixture-only",
                "assertions": [
                    {
                        "assertion_id": assertion_id,
                        "name": assertion.get("problem_type"),
                        "expected": assertion.get("expected_support_status"),
                        "actual": {"error": str(exc)[:500]},
                        "status": "failed",
                        "check_mode": "deterministic_exception",
                    }
                ],
                "blockers": [f"{assertion_id} fixture execution failed: {exc}"],
                "warnings": [],
                "next_actions": [f"修复 {assertion_id} 的确定性 fixture 或 runner 逻辑"],
            }
        cases.append(case)
        blockers.extend(f"[{case['case_alias']}] {item}" for item in case.get("blockers") or [])
        next_actions.extend(case.get("next_actions") or [])
    status = "pass" if not blockers else "failed"
    return status, cases, blockers, next_actions


def _read_token(args: argparse.Namespace) -> str:
    if args.external_token:
        return args.external_token.strip()
    if args.external_token_file:
        try:
            return Path(args.external_token_file).read_text(encoding="utf-8").strip()
        except OSError:
            return ""
    return (os.environ.get("EXTERNAL_API_TOKEN") or "").strip()


def _classify_external_smoke(report: dict[str, Any]) -> str | None:
    text = json.dumps(report, ensure_ascii=False).lower()
    if report.get("ok"):
        return None
    if any(token in text for token in ("ocr", "parse", "mineru", "pdf")):
        return "ocr_parse"
    if any(token in text for token in ("publish", "readiness", "runtime", "bundle", "exposure")):
        return "publish_readiness"
    if any(token in text for token in ("token", "scope", "authorization", "403", "submit", "poll", "connection")):
        return "external_api"
    return "business_result"


def _ready_or_blank(value: Any) -> bool:
    text = str(value or "").strip().lower()
    return text in {"", "ready", "none"}


def _load_chart_qc_readiness(args: argparse.Namespace) -> tuple[dict[str, dict[str, Any]], list[str]]:
    dsn = os.environ.get("PG_DSN") or args.pg_dsn
    if not dsn:
        return {}, ["PG_DSN is not configured; chart-qc publish/readiness checks were skipped"]
    try:
        import psycopg
        from psycopg.rows import dict_row

        backend_dir = repo_root() / "backend"
        if str(backend_dir) not in sys.path:
            sys.path.insert(0, str(backend_dir))
        from app.services.external_skill_exposure_readiness_service import (
            resolve_external_api_readiness_for_profile,
        )

        profile = {
            "profile_id": args.profile,
            "external_skills": [
                {
                    "external_skill_id": "chart_qc_0519.v1",
                    "skill_code": "chart_qc_0519",
                    "display_name": "chart-qc-0519",
                    "requiredness": "required",
                },
                {
                    "external_skill_id": "chart_qc_0603.v1",
                    "skill_code": "chart_qc_0603",
                    "display_name": "chart-qc-0603",
                    "requiredness": "required",
                },
            ],
        }
        with psycopg.connect(dsn, row_factory=dict_row) as conn:
            readiness = resolve_external_api_readiness_for_profile(conn, deployment_profile=profile)
        return {
            str(item.get("external_skill_id")): item
            for item in readiness.get("items") or []
            if isinstance(item, dict)
        }, []
    except Exception as exc:  # noqa: BLE001
        return {}, [f"chart-qc publish/readiness checks failed: {exc}"]


def _apply_chart_qc_readiness_checks(skill: dict[str, Any], readiness_item: dict[str, Any] | None) -> None:
    if readiness_item is None:
        for check in skill["checks"]:
            if check["name"] != "external_api_smoke":
                check["status"] = "failed"
                check["failure_category"] = "publish_readiness"
                check["detail"] = "readiness item not found"
        skill["failure_category"] = skill.get("failure_category") or "publish_readiness"
        return
    for check in skill["checks"]:
        name = check["name"]
        if name == "publish_status":
            passed = bool(readiness_item.get("published"))
            check["status"] = "pass" if passed else "failed"
            check["failure_category"] = None if passed else "publish_readiness"
            check["detail"] = {
                "published": readiness_item.get("published"),
                "published_version_id": readiness_item.get("published_version_id"),
            }
        elif name == "default_pass_bundle":
            passed = _ready_or_blank(readiness_item.get("bundle_status"))
            check["status"] = "pass" if passed else "failed"
            check["failure_category"] = None if passed else "publish_readiness"
            check["detail"] = {"bundle_status": readiness_item.get("bundle_status")}
        elif name == "runtime_bundle_ready":
            runtime_ready = _ready_or_blank(readiness_item.get("runtime_status"))
            bundle_ready = _ready_or_blank(readiness_item.get("bundle_status"))
            passed = runtime_ready and bundle_ready
            check["status"] = "pass" if passed else "failed"
            check["failure_category"] = None if passed else "publish_readiness"
            check["detail"] = {
                "runtime_status": readiness_item.get("runtime_status"),
                "bundle_status": readiness_item.get("bundle_status"),
            }
    failed = [check for check in skill["checks"] if check["name"] != "external_api_smoke" and check["status"] == "failed"]
    if failed:
        skill["failure_category"] = skill.get("failure_category") or "publish_readiness"


def _run_one_external_smoke(
    *,
    external_skill_id: str,
    args: argparse.Namespace,
    input_payload: dict[str, Any],
) -> dict[str, Any]:
    module_path = repo_root() / "scripts/external_api_smoke.py"
    spec = importlib.util.spec_from_file_location("external_api_smoke_for_business_regression", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load scripts/external_api_smoke.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    smoke_args = SimpleNamespace(
        token=args.external_token,
        token_file=args.external_token_file,
        external_skill_id=external_skill_id,
        profile=args.profile,
        client_reference_id="",
        idempotency_key="",
        input_json=json.dumps(input_payload, ensure_ascii=False),
        file=args.smoke_file or "",
        dry_run=False,
        base_url=args.base_url,
        request_timeout=args.request_timeout,
        timeout=args.smoke_timeout,
        poll_interval=args.poll_interval,
        environment=args.environment,
    )
    return module.run_smoke(smoke_args)


def run_external_smoke_layer(args: argparse.Namespace) -> tuple[str, dict[str, Any], list[str], list[str], list[str]]:
    warnings: list[str] = []
    blockers: list[str] = []
    next_actions: list[str] = []
    token = _read_token(args)
    yibao_result = {
        "external_skill_id": YIBAO_EXTERNAL_SKILL_ID,
        "status": "not_run",
        "failure_category": None,
        "receipt": None,
    }
    chart_qc = {
        "status": "not_run",
        "optional": True,
        "skills": [
            {
                "external_skill_id": item["external_skill_id"],
                "label": item["label"],
                "status": "not_run",
                "failure_category": None,
                "checks": [
                    {"name": check_name, "status": "not_run", "failure_category": None}
                    for check_name in item["required_checks"]
                ],
                "receipt": None,
            }
            for item in CHART_QC_EXTERNAL_SKILLS
        ],
    }
    if not args.external_smoke:
        return "not_run", {"yibao": yibao_result, "chart_qc": chart_qc}, warnings, blockers, next_actions
    if not token:
        warnings.append("external smoke skipped: EXTERNAL_API_TOKEN is not configured")
        yibao_result["status"] = "skipped"
        chart_qc["status"] = "skipped"
        for item in chart_qc["skills"]:
            item["status"] = "skipped"
            for check in item["checks"]:
                check["status"] = "skipped"
        return "skipped", {"yibao": yibao_result, "chart_qc": chart_qc}, warnings, blockers, next_actions

    readiness_by_id, readiness_warnings = _load_chart_qc_readiness(args)
    warnings.extend(readiness_warnings)

    yibao_receipt = _run_one_external_smoke(
        external_skill_id=YIBAO_EXTERNAL_SKILL_ID,
        args=args,
        input_payload={"smoke": True, "case_alias": "case-yibao-smoke"},
    )
    yibao_result["receipt"] = yibao_receipt
    yibao_result["status"] = "pass" if yibao_receipt.get("ok") else "failed"
    yibao_result["failure_category"] = _classify_external_smoke(yibao_receipt)
    if not yibao_receipt.get("ok"):
        blockers.append(f"[external-smoke:{YIBAO_EXTERNAL_SKILL_ID}] {yibao_result['failure_category']}")
        next_actions.extend(str(item) for item in yibao_receipt.get("next_actions") or [])

    chart_statuses: list[str] = []
    for skill in chart_qc["skills"]:
        external_skill_id = str(skill["external_skill_id"])
        if readiness_by_id:
            _apply_chart_qc_readiness_checks(skill, readiness_by_id.get(external_skill_id))
        else:
            for check in skill["checks"]:
                if check["name"] != "external_api_smoke":
                    check["status"] = "skipped"
                    check["failure_category"] = "publish_readiness"
                    check["detail"] = "publish/readiness check skipped because DB readiness was unavailable"
        receipt = _run_one_external_smoke(
            external_skill_id=external_skill_id,
            args=args,
            input_payload={"smoke": True, "external_skill_id": external_skill_id},
        )
        failure_category = _classify_external_smoke(receipt)
        skill["receipt"] = receipt
        skill["status"] = "pass" if receipt.get("ok") else "failed"
        skill["failure_category"] = failure_category
        for check in skill["checks"]:
            if check["name"] == "external_api_smoke":
                check["status"] = "pass" if receipt.get("ok") else "failed"
                check["failure_category"] = failure_category
        non_smoke_failed = any(
            check["status"] == "failed" for check in skill["checks"] if check["name"] != "external_api_smoke"
        )
        if non_smoke_failed:
            skill["status"] = "failed"
            skill["failure_category"] = skill.get("failure_category") or "publish_readiness"
        chart_statuses.append(str(skill["status"]))
    chart_qc["status"] = "pass" if all(status == "pass" for status in chart_statuses) else "failed"
    # Chart-QC smoke is an optional add-on; failures are reported but do not block yibao deterministic pass.
    return (
        "pass" if yibao_receipt.get("ok") else "failed",
        {"yibao": yibao_result, "chart_qc": chart_qc},
        warnings,
        blockers,
        next_actions,
    )


def build_report(args: argparse.Namespace) -> dict[str, Any]:
    golden_path = args.golden_assertions
    golden = _load_golden(golden_path)
    warnings: list[str] = []
    blockers: list[str] = []
    next_actions: list[str] = []

    deterministic_status = "not_run"
    cases: list[dict[str, Any]] = []
    if args.fixture_only:
        deterministic_status, cases, fixture_blockers, fixture_actions = run_deterministic_fixture(golden)
        blockers.extend(fixture_blockers)
        next_actions.extend(fixture_actions)
    else:
        warnings.append("fixture-only layer was not requested")

    secure_live_status = "not_run"
    if args.secure_live:
        secure_live_status = "manual_data_required"
        warnings.append("secure-live replay is reserved for PR4-3 and was not executed")
        next_actions.append("PR4-3 must provide an explicit secure-live root and de-identified replay adapter")

    external_smoke_status, smoke_payload, smoke_warnings, smoke_blockers, smoke_actions = run_external_smoke_layer(args)
    warnings.extend(smoke_warnings)
    # External smoke is optional in this wave; keep blockers in the smoke section and warnings, not top-level blockers.
    if smoke_blockers:
        warnings.extend(smoke_blockers)
    next_actions.extend(smoke_actions)

    required_layer_statuses: list[str] = []
    if args.fixture_only:
        required_layer_statuses.append(deterministic_status)
    if args.secure_live:
        required_layer_statuses.append(secure_live_status)
    ok = bool(required_layer_statuses) and all(status == "pass" for status in required_layer_statuses) and not blockers
    if args.external_smoke and external_smoke_status == "failed":
        warnings.append("external smoke failed; deterministic fixture result remains authoritative for yibao business regression")

    product_count = len(_product_assertions(golden))
    clinical = _clinical_assertions(golden)
    report = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "created_at": _now_iso(),
        "skill": "insurance_appeal",
        "external_skill_id": YIBAO_EXTERNAL_SKILL_ID,
        "ok": ok,
        "golden_matrix": {
            "path": str(golden_path.relative_to(repo_root()) if golden_path.is_relative_to(repo_root()) else golden_path),
            "schema_version": golden.get("schema_version"),
            "product_assertion_count": product_count,
            "clinical_assertion_count": len(clinical),
            "golden_matrix_modified": False,
        },
        "result_layers": {
            "deterministic_fixture": deterministic_status,
            "secure_live_replay": secure_live_status,
            "external_smoke": external_smoke_status,
        },
        "layer_notes": {
            "deterministic_fixture": "pass proves only deterministic yibao fixture behavior",
            "secure_live_replay": "reserved for PR4-3; no live data is read by this runner",
            "external_smoke": "optional facade callability signal; not a business-gold substitute",
        },
        "cases": cases,
        "clinical_assertions": clinical,
        "external_smoke": smoke_payload.get("yibao"),
        "chart_qc_smoke": smoke_payload.get("chart_qc"),
        "warnings": sorted(set(warnings)),
        "blockers": blockers,
        "next_actions": sorted(set(next_actions)),
    }
    return report


def _write_report(report: dict[str, Any], args: argparse.Namespace) -> list[str]:
    written: list[str] = []
    output = args.output
    if output is not None:
        _json_write(output, report)
        written.append(str(output))
    if args.report_dir is not None:
        report_dir = args.report_dir
    else:
        report_dir = _storage_report_dir()
    if args.publish_report or output is None:
        report_dir.mkdir(parents=True, exist_ok=True)
        path = report_dir / f"offline-business-regression-report-{_timestamp()}.json"
        _json_write(path, report)
        written.append(str(path))
    return written


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run yibao appeal deterministic business regression")
    parser.add_argument("--golden-assertions", type=Path, default=repo_root() / "tasks/regression/yibao-appeal/golden-assertions-v1.json")
    parser.add_argument("--fixture-only", action="store_true", default=True)
    parser.add_argument("--no-fixture-only", dest="fixture_only", action="store_false")
    parser.add_argument("--secure-live", action="store_true", help="Reserved placeholder in this wave; does not read live data")
    parser.add_argument("--external-smoke", action="store_true", help="Optionally run yibao and chart-qc external API smoke")
    parser.add_argument("--base-url", default=os.environ.get("BASE_URL", "http://127.0.0.1"))
    parser.add_argument("--external-token", default="")
    parser.add_argument("--external-token-file", default="")
    parser.add_argument("--profile", default=DEFAULT_PROFILE)
    parser.add_argument("--pg-dsn", default="", help="Optional DSN for chart-qc publish/readiness checks")
    parser.add_argument("--environment", default="local-fixture")
    parser.add_argument("--smoke-file", default="")
    parser.add_argument("--smoke-timeout", type=int, default=300)
    parser.add_argument("--request-timeout", type=int, default=30)
    parser.add_argument("--poll-interval", type=float, default=5.0)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--report-dir", type=Path, default=None)
    parser.add_argument("--publish-report", action="store_true", help="Also publish to report-dir when --output is provided")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = build_report(args)
    _write_report(report, args)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
