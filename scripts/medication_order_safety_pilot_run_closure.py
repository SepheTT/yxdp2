#!/usr/bin/env python3
"""Close the Medication Order Safety v0 pilot run loop.

Default mode is read-only/no-DB: validate product registration, canonical
package contract shape, contract-aware compile behavior, and synthetic runtime
fail-closed smoke.

Use ``--execute-db`` only when you intentionally want to create a local draft
skill version through the real ``create_skill_from_plan`` path. Created skills
are deleted by default after verification unless ``--keep-created`` is set.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

PACKAGE_ROOT = BACKEND_ROOT / "app" / "chart_platform" / "method_packages" / "medication_order_safety_v0"
PRODUCT_ID = "medication_order_safety_case_review"
REVIEW_TYPE = "medication_order_safety_review"
PHARMACY_CONTRACT_ID = "pharmacy_l1_core_v0_contract"


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    return value if isinstance(value, dict) else {}


def _ok(status: bool, **extra: Any) -> dict[str, Any]:
    return {"passed": bool(status), **extra}


def _package_checks() -> dict[str, Any]:
    from app.blueprint.validator import validate_compiled_schema

    facts_contract = _read_json(PACKAGE_ROOT / "source" / "facts_contract.json")
    report_template = _read_json(PACKAGE_ROOT / "source" / "report_template.json")
    launch_contract = _read_json(PACKAGE_ROOT / "compiled" / "launch_contract.json")
    reasoning_schema = _read_json(PACKAGE_ROOT / "source" / "reasoning_schema.json")
    runtime_bundle = _read_json(PACKAGE_ROOT / "compiled" / "runtime_bundle.json")
    skill_config = _read_json(PACKAGE_ROOT / "source" / "skill_config.json")

    errors_without = validate_compiled_schema(reasoning_schema)
    errors_with = validate_compiled_schema(reasoning_schema, active_contract_ids=[PHARMACY_CONTRACT_ID])
    units = reasoning_schema.get("reasoning_units") if isinstance(reasoning_schema.get("reasoning_units"), list) else []
    first_unit = units[0] if units and isinstance(units[0], dict) else {}
    output_contract = first_unit.get("output_contract") if isinstance(first_unit.get("output_contract"), dict) else {}
    allowed_statuses = output_contract.get("allowed_statuses") if isinstance(output_contract.get("allowed_statuses"), list) else []

    checks = {
        "facts_contract_id": facts_contract.get("contract_id") == PHARMACY_CONTRACT_ID,
        "report_template_id": report_template.get("template_id") == "medication_order_safety_case_report_v0",
        "launch_contract": launch_contract.get("mode") == "job"
        and launch_contract.get("result_surface") == "review_detail"
        and launch_contract.get("needs_case_pdf") is True,
        "skill_config_pilot_only": ((skill_config.get("run_contract") or {}).get("pilot_only") is True),
        "reasoning_units_non_empty": bool(units),
        "runtime_bundle_embeds_reasoning_schema": runtime_bundle.get("reasoning_schema") == reasoning_schema,
        "allowed_statuses_excludes_ok": "ok" not in {str(item).strip().lower() for item in allowed_statuses},
        "direct_evidence_required": output_contract.get("required_evidence_for_non_insufficient") is True,
        "pharmacy_paths_rejected_without_contract": any("pharmacy_core" in str(error) for error in errors_without),
        "pharmacy_paths_accepted_with_contract": errors_with == [],
    }
    return _ok(
        all(checks.values()),
        checks=checks,
        unit_count=len(units),
        compile_errors_without_contract=errors_without,
        compile_errors_with_contract=errors_with,
    )


def _product_checks() -> dict[str, Any]:
    from app.services.skill_normalizer.dry_run_planner import dry_run_skill_plan
    from app.services.skill_normalizer.product_registry_v1 import get_product_entry

    entry = get_product_entry(PRODUCT_ID)
    plan = dry_run_skill_plan("用药医嘱安全检查", hint={"product_id": PRODUCT_ID}).payload()
    recommendation = plan.get("recommendation") if isinstance(plan.get("recommendation"), dict) else {}
    payload = entry.payload() if entry is not None else {}
    description = str(payload.get("description") or "")
    checks = {
        "entry_exists": entry is not None,
        "review_type": getattr(entry, "review_type", None) == REVIEW_TYPE,
        "runtime_adapter": getattr(entry, "runtime_adapter", None) == "clinical_case",
        "support_status_pilot": getattr(entry, "support_status", None) == "pilot",
        "facts_contract_preset": getattr(entry, "facts_contract_preset", None) == PHARMACY_CONTRACT_ID,
        "canonical_package_path": getattr(entry, "canonical_package_path", None) == "chart_platform/method_packages/medication_order_safety_v0",
        "needs_case_pdf": getattr(entry, "needs_case_pdf", None) is True,
        "pilot_copy_present": "试点" in description,
        "dry_run_recommends_product": recommendation.get("product_id") == PRODUCT_ID,
        "dry_run_recommends_pharmacy_contract": (recommendation.get("suggested_capability_bundle") or {}).get("facts_contract_preset")
        == PHARMACY_CONTRACT_ID,
    }
    return _ok(all(checks.values()), checks=checks, payload=payload, plan_recommendation=recommendation)


def _runtime_smoke_checks() -> dict[str, Any]:
    from scripts.medication_order_safety_pilot_smoke import run_scenarios

    report = run_scenarios(["missing_context", "disallowed_pass", "renal_missingness", "order_subset_issue", "source_backed_issue"])
    return _ok(bool(report.get("passed")), smoke=report)


def _verify_created_version(conn: Any, *, skill_id: str, skill_version_id: str) -> dict[str, Any]:
    from app.core.database import fetch_one, loads_json

    row = fetch_one(
        conn,
        """
        SELECT s.skill_id, s.skill_code, s.skill_name, s.applicable_review_type,
               s.execution_profile, s.skill_scope, s.capability_type, s.status,
               sv.skill_version_id, sv.runtime_adapter, sv.package_id,
               sv.facts_contract_json, sv.report_template_json, sv.launch_contract_json,
               sv.reasoning_schema_json, sv.runtime_bundle_json, sv.authoring_bundle_json,
               sv.compiled_dsl_json, sv.method_version, sv.method_compile_hash,
               sv.is_published
        FROM skills s
        JOIN skill_versions sv ON sv.skill_id = s.skill_id
        WHERE s.skill_id = %s AND sv.skill_version_id = %s
        """,
        (skill_id, skill_version_id),
    )
    if not row:
        return _ok(False, error="created_version_not_found")

    facts_contract = loads_json(row.get("facts_contract_json"), {})
    report_template = loads_json(row.get("report_template_json"), {})
    launch_contract = loads_json(row.get("launch_contract_json"), {})
    reasoning_schema = loads_json(row.get("reasoning_schema_json"), {})
    runtime_bundle = loads_json(row.get("runtime_bundle_json"), {})
    authoring_bundle = loads_json(row.get("authoring_bundle_json"), {})
    compiled_dsl = loads_json(row.get("compiled_dsl_json"), {})
    checks = {
        "skill_review_type": row.get("applicable_review_type") == REVIEW_TYPE,
        "skill_is_draft": row.get("status") == "draft" and not bool(row.get("is_published")),
        "runtime_adapter": row.get("runtime_adapter") == "clinical_case",
        "package_id": row.get("package_id") == "canonical-medication-order-safety-v0-package",
        "facts_contract": facts_contract.get("contract_id") == PHARMACY_CONTRACT_ID,
        "report_template": report_template.get("template_id") == "medication_order_safety_case_report_v0",
        "launch_contract": launch_contract.get("result_surface") == "review_detail",
        "reasoning_schema": bool(reasoning_schema.get("reasoning_units")),
        "runtime_bundle": runtime_bundle.get("reasoning_schema") == reasoning_schema,
        "authoring_bundle": authoring_bundle.get("product_id") == PRODUCT_ID,
        "compiled_dsl": compiled_dsl.get("dsl_schema_version") == "clinical_case_compiled_dsl/v1",
        "method_version": str(row.get("method_version") or "").startswith("medication-order-safety-method/"),
        "method_compile_hash": str(row.get("method_compile_hash") or "").startswith("sha256:"),
    }
    return _ok(
        all(checks.values()),
        checks=checks,
        skill_id=skill_id,
        skill_version_id=skill_version_id,
        kept_fields={
            "package_id": row.get("package_id"),
            "runtime_adapter": row.get("runtime_adapter"),
            "method_version": row.get("method_version"),
            "facts_contract_id": facts_contract.get("contract_id"),
            "report_template_id": report_template.get("template_id"),
        },
    )


def _execute_db_creation(*, owner_user_id: str, keep_created: bool) -> dict[str, Any]:
    from app.core.database import get_conn
    from app.services.skill_normalizer.create_skill_from_plan import create_skill_from_plan
    from app.services.skill_normalizer.dry_run_planner import dry_run_skill_plan
    from app.services.skill_service import delete_skill

    plan = dry_run_skill_plan("用药医嘱安全检查", hint={"product_id": PRODUCT_ID}).payload()
    with get_conn() as conn:
        result = create_skill_from_plan(conn, plan, owner_user_id=owner_user_id)
        verification = _verify_created_version(
            conn,
            skill_id=result["skill_id"],
            skill_version_id=result["skill_version_id"],
        )
        cleanup = {"attempted": False, "deleted": False}
        if not keep_created:
            cleanup["attempted"] = True
            delete_skill(conn, result["skill_id"])
            cleanup["deleted"] = True
        conn.commit()
    return _ok(bool(verification.get("passed")), created=result, verification=verification, cleanup=cleanup)


def build_closure_report(*, execute_db: bool = False, owner_user_id: str = "medication-order-safety-smoke", keep_created: bool = False) -> dict[str, Any]:
    product = _product_checks()
    package = _package_checks()
    runtime = _runtime_smoke_checks()
    db_creation = {"executed": False, "passed": True}
    if execute_db:
        db_creation = {"executed": True, **_execute_db_creation(owner_user_id=owner_user_id, keep_created=keep_created)}
    checks = {
        "product": bool(product.get("passed")),
        "package": bool(package.get("passed")),
        "runtime_smoke": bool(runtime.get("passed")),
        "db_creation": bool(db_creation.get("passed")),
    }
    return {
        "schema_version": "medication_order_safety_pilot_run_closure/v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "product_id": PRODUCT_ID,
        "review_type": REVIEW_TYPE,
        "execute_db": execute_db,
        "passed": all(checks.values()),
        "checks": checks,
        "product": product,
        "package": package,
        "runtime_smoke": runtime,
        "db_creation": db_creation,
        "scope_note": "Pilot closure smoke only; no new L1 fields, graph branch, reasoning_mode, deterministic engine, or clinical validation claim.",
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Medication Order Safety v0 Pilot Run Closure",
        "",
        f"- Generated at: `{report.get('generated_at')}`",
        f"- Product: `{report.get('product_id')}`",
        f"- Review type: `{report.get('review_type')}`",
        f"- DB creation executed: `{report.get('execute_db')}`",
        f"- Overall passed: `{report.get('passed')}`",
        "",
        "## Check Summary",
        "",
    ]
    for key, passed in (report.get("checks") or {}).items():
        lines.append(f"- `{key}`: `{passed}`")
    runtime = (report.get("runtime_smoke") or {}).get("smoke") or {}
    lines.extend(["", "## Runtime Smoke Scenarios", ""])
    for item in runtime.get("scenarios") or []:
        lines.append(
            f"- `{item.get('scenario')}`: passed=`{item.get('passed')}`, actual_status=`{json.dumps(item.get('actual_status') or {}, ensure_ascii=False)}`"
        )
    db_creation = report.get("db_creation") or {}
    if db_creation.get("executed"):
        verification = db_creation.get("verification") or {}
        lines.extend(
            [
                "",
                "## DB Creation",
                "",
                f"- Created skill id: `{(db_creation.get('created') or {}).get('skill_id')}`",
                f"- Created version id: `{(db_creation.get('created') or {}).get('skill_version_id')}`",
                f"- Verification passed: `{verification.get('passed')}`",
                f"- Cleanup: `{json.dumps(db_creation.get('cleanup') or {}, ensure_ascii=False)}`",
            ]
        )
    lines.extend(["", f"Scope: {report.get('scope_note')}"])
    return "\n".join(lines) + "\n"


def write_outputs(report: dict[str, Any], output_prefix: Path) -> tuple[Path, Path]:
    output_prefix.parent.mkdir(parents=True, exist_ok=True)
    json_path = output_prefix.with_suffix(".json")
    md_path = output_prefix.with_suffix(".md")
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute-db", action="store_true", help="Create a local draft skill version through create_skill_from_plan.")
    parser.add_argument("--keep-created", action="store_true", help="Keep the draft skill created by --execute-db instead of deleting it.")
    parser.add_argument("--owner-user-id", default="medication-order-safety-smoke", help="Owner id for --execute-db draft creation.")
    parser.add_argument(
        "--output-prefix",
        default=f"tasks/medication-order-safety-run-closure-smoke-{date.today().isoformat()}",
        help="Output path prefix. The script writes .json and .md files.",
    )
    parser.add_argument("--print-json", action="store_true", help="Also print the report JSON to stdout.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = build_closure_report(
        execute_db=bool(args.execute_db),
        owner_user_id=str(args.owner_user_id or "medication-order-safety-smoke"),
        keep_created=bool(args.keep_created),
    )
    json_path, md_path = write_outputs(report, REPO_ROOT / args.output_prefix)
    if args.print_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Wrote {_display_path(json_path)}")
        print(f"Wrote {_display_path(md_path)}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
