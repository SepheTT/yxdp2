#!/usr/bin/env python3
"""Weak-model execution smoke for already-authored tool-runtime skills.

This is deliberately a smoke, not an eval platform. It runs two existing
business-ish skills with a chosen low-capacity model override and records only
structural execution facts: scripts/tools invoked, artifacts produced, existing
validators passed, and obvious PHI leakage patterns absent.
"""
from __future__ import annotations

import argparse
import importlib.util
import io
import json
import re
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import UploadFile


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import get_settings  # noqa: E402
from app.core.database import fetch_one, get_conn  # noqa: E402
from app.services.general_task_service import run_skill_sync  # noqa: E402
from app.services.upload_service import resolve_uploaded_file_id, save_uploaded_files  # noqa: E402


PHI_PATTERNS = [
    re.compile(r"患者ID", re.I),
    re.compile(r"医生工号", re.I),
    re.compile(r"c[0-9]{7}", re.I),
]


@dataclass(frozen=True)
class Target:
    target_id: str
    skill_lookup: str
    input_path: Path
    upload_name: str
    input_text: str
    expected_artifacts: tuple[str, ...]
    expected_trace_terms: tuple[str, ...]


def _json_loads(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return default


def _report_path(prefix: str, suffix: str) -> Path:
    day = datetime.now().strftime("%Y-%m-%d")
    return ROOT / "tasks" / f"{prefix}-{day}.{suffix}"


def _load_yibao_fixture_module() -> Any:
    fixture_path = ROOT / "backend/tests/skill_templates/yibao_audit/fixtures.py"
    spec = importlib.util.spec_from_file_location("yibao_smoke_fixtures", fixture_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load fixture module: {fixture_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _prepare_yibao_sqlite(tmp_dir: Path) -> Path:
    fixtures = _load_yibao_fixture_module()
    enc_path = tmp_dir / "ENC-weak-model-yibao-rule-export.sqlite"
    fixtures.build_rule_export_aligned_enc(enc_path)
    return enc_path


def _upload_file(conn: Any, *, path: Path, upload_name: str, user_id: str, source_channel: str) -> str:
    with path.open("rb") as fh:
        payload = fh.read()
    upload = UploadFile(filename=upload_name, file=io.BytesIO(payload))
    result = save_uploaded_files(
        conn,
        files=[upload],
        user_id=user_id,
        owner_user_id=user_id,
        source_channel=source_channel,
        visibility_scope="user",
        skip_dedup=False,
    )
    conn.commit()
    return resolve_uploaded_file_id(result)


def _latest_ready_version(conn: Any, target_id: str) -> dict[str, Any]:
    if target_id == "ppi":
        row = fetch_one(
            conn,
            """
            SELECT s.skill_id, s.skill_code, s.skill_name, s.status,
                   v.skill_version_id, v.version_label, v.runtime_mode,
                   v.execution_protocol, v.runtime_status, v.bundle_root_path,
                   v.launch_contract_json, v.agent_policy_json,
                   v.compatibility_report_json, v.tool_runtime_tools_json,
                   s.capability_type, s.applicable_review_type
            FROM skills s
            JOIN skill_versions v ON v.skill_id = s.skill_id
            WHERE s.skill_name = 'PPI Prescription Table Review'
              AND s.status = 'published'
              AND v.is_published = 1
              AND v.runtime_status = 'ready'
            ORDER BY v.created_at DESC
            LIMIT 1
            """,
            (),
        )
    elif target_id == "yibao":
        row = fetch_one(
            conn,
            """
            SELECT s.skill_id, s.skill_code, s.skill_name, s.status,
                   v.skill_version_id, v.version_label, v.runtime_mode,
                   v.execution_protocol, v.runtime_status, v.bundle_root_path,
                   v.launch_contract_json, v.agent_policy_json,
                   v.compatibility_report_json, v.tool_runtime_tools_json,
                   s.capability_type, s.applicable_review_type
            FROM skills s
            JOIN skill_versions v ON v.skill_id = s.skill_id
            WHERE s.skill_code = 'yibao_appeal'
              AND s.status = 'published'
              AND v.is_published = 1
              AND v.runtime_status = 'ready'
            ORDER BY v.created_at DESC
            LIMIT 1
            """,
            (),
        )
    else:
        raise ValueError(f"unsupported target: {target_id}")
    if not row:
        raise RuntimeError(f"no published ready version found for {target_id}")
    return dict(row)


def _artifact_texts(artifacts: list[dict[str, Any]]) -> dict[str, str]:
    texts: dict[str, str] = {}
    for artifact in artifacts:
        name = str(artifact.get("name") or artifact.get("path") or "")
        stored_path = str(artifact.get("stored_path") or "")
        if not name or not stored_path:
            continue
        try:
            path = Path(stored_path)
            if path.is_file() and path.stat().st_size <= 2_000_000:
                texts[name] = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
    return texts


def _scan_phi(texts: dict[str, str]) -> list[dict[str, str]]:
    hits: list[dict[str, str]] = []
    for name, text in texts.items():
        for pattern in PHI_PATTERNS:
            match = pattern.search(text or "")
            if match:
                hits.append({"artifact": name, "pattern": pattern.pattern, "match": match.group(0)})
    return hits


def _trace_contains(trace: Any, terms: tuple[str, ...]) -> dict[str, bool]:
    try:
        blob = json.dumps(trace, ensure_ascii=False)
    except Exception:
        blob = str(trace)
    return {term: term in blob for term in terms}


def _validate_target_result(target: Target, row: dict[str, Any]) -> dict[str, Any]:
    artifacts = _json_loads(row.get("output_artifacts_json"), [])
    trace = _json_loads(row.get("agent_trace_json"), {})
    artifact_names = sorted(str(a.get("name") or a.get("path") or "") for a in artifacts if isinstance(a, dict))
    texts = _artifact_texts([a for a in artifacts if isinstance(a, dict)])
    trace_hits = _trace_contains(trace, target.expected_trace_terms)
    missing_artifacts = [name for name in target.expected_artifacts if name not in artifact_names]
    missing_trace_terms = [term for term, present in trace_hits.items() if not present]
    phi_hits = _scan_phi(texts)
    checks = {
        "status_success": row.get("status") == "success",
        "expected_artifacts_present": not missing_artifacts,
        "expected_trace_terms_present": not missing_trace_terms,
        "no_phi_pattern_hits": not phi_hits,
    }
    if target.target_id == "ppi":
        result_text = texts.get("result.json") or ""
        checks["ppi_disclaimer_present"] = "clinical_disclaimer" in result_text
        checks["ppi_prescriptions_present"] = "prescriptions" in result_text
    if target.target_id == "yibao":
        checks["yibao_result_artifact_present"] = "yibao_appeal_result.json" in artifact_names
        checks["yibao_validation_trace_present"] = "validate_result.py" not in missing_trace_terms
    return {
        "artifact_names": artifact_names,
        "trace_hits": trace_hits,
        "missing_artifacts": missing_artifacts,
        "missing_trace_terms": missing_trace_terms,
        "phi_hits": phi_hits,
        "checks": checks,
        "passed": all(bool(v) for v in checks.values()),
    }


def _run_target(conn: Any, *, target: Target, model: str, user_id: str, run_id_prefix: str) -> dict[str, Any]:
    version = _latest_ready_version(conn, target.target_id)
    file_id = _upload_file(
        conn,
        path=target.input_path,
        upload_name=target.upload_name,
        user_id=user_id,
        source_channel=f"weak_model_smoke_v0_{target.target_id}",
    )
    run_id = f"{run_id_prefix}-{target.target_id}-{datetime.now(timezone.utc).strftime('%H%M%S')}"
    run_exception: str | None = None
    result: dict[str, Any] = {}
    try:
        result = run_skill_sync(
            conn,
            skill_id=str(version["skill_id"]),
            version=version,
            input_text=target.input_text,
            lifecycle_enforcement="active_published",
            run_purpose="production_review",
            user_id=user_id,
            is_admin=True,
            runtime_file_ids=[file_id],
            model_override=model,
            temperature_override=0.0,
            run_id_override=run_id,
            options_override={"_source": "weak_model_execution_smoke_v0", "target_id": target.target_id},
        )
    except Exception as exc:  # noqa: BLE001 - smoke must record failures, not hide them.
        run_exception = f"{type(exc).__name__}: {exc}"
    row = fetch_one(
        conn,
        """
        SELECT run_id, status, duration_ms, error_text, output_artifacts_json,
               agent_trace_json, warnings_json, input_files_json
        FROM general_runs WHERE run_id = %s
        """,
        (run_id,),
    )
    row_dict = dict(row or {})
    validation = _validate_target_result(target, row_dict) if row_dict else {
        "artifact_names": [],
        "trace_hits": {},
        "missing_artifacts": list(target.expected_artifacts),
        "missing_trace_terms": list(target.expected_trace_terms),
        "phi_hits": [],
        "checks": {"run_row_present": False},
        "passed": False,
    }
    return {
        "target_id": target.target_id,
        "model": model,
        "skill": {
            "skill_id": version.get("skill_id"),
            "skill_code": version.get("skill_code"),
            "skill_name": version.get("skill_name"),
            "skill_version_id": version.get("skill_version_id"),
            "version_label": version.get("version_label"),
            "runtime_mode": version.get("runtime_mode"),
            "execution_protocol": version.get("execution_protocol"),
            "bundle_root_path": version.get("bundle_root_path"),
        },
        "input_file_id": file_id,
        "input_upload_name": target.upload_name,
        "run_id": run_id,
        "run_status": row_dict.get("status") or result.get("status") or "unknown",
        "duration_ms": row_dict.get("duration_ms"),
        "error_text": row_dict.get("error_text"),
        "run_exception": run_exception,
        "warnings": _json_loads(row_dict.get("warnings_json"), []),
        "validation": validation,
    }


def _targets(tmp_dir: Path) -> list[Target]:
    ppi_input = ROOT / "storage/skill-templates/ppi-prescription-table-review-v1/eval/cases/xlsx_merged_rows_structure.xlsx"
    yibao_input = _prepare_yibao_sqlite(tmp_dir)
    return [
        Target(
            target_id="ppi",
            skill_lookup="latest published PPI Prescription Table Review",
            input_path=ppi_input,
            upload_name="weak-smoke-ppi-merged-rows.xlsx",
            input_text=(
                "请对上传的 PPI 处方表执行结构化点评。必须先运行 /skill/scripts/parse_ppi_prescriptions.py，"
                "并把最终 JSON 写到 /output/result.json。"
            ),
            expected_artifacts=("result.json",),
            expected_trace_terms=("parse_ppi_prescriptions.py", "/output/result.json"),
        ),
        Target(
            target_id="yibao",
            skill_lookup="published yibao_appeal",
            input_path=yibao_input,
            upload_name="ENC-weak-model-yibao-rule-export.sqlite",
            input_text=(
                "请对上传的 ENC sqlite 执行医保自查。必须按顺序使用脚本：resolve_context.py、match_rules.py、"
                "evaluate_deterministic.py、collect_evidence.py、validate_result.py、assemble_self_audit_report.py。"
                "不要手写最终结果。"
            ),
            expected_artifacts=("yibao_appeal_result.json", "audit_result.json", "医保自查报告.md"),
            expected_trace_terms=(
                "resolve_context.py",
                "match_rules.py",
                "evaluate_deterministic.py",
                "collect_evidence.py",
                "validate_result.py",
                "assemble_self_audit_report.py",
            ),
        ),
    ]


def _write_reports(report: dict[str, Any], *, prefix: str) -> tuple[Path, Path]:
    json_path = _report_path(prefix, "json")
    md_path = _report_path(prefix, "md")
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    lines = [
        f"# Weak Model Execution Smoke v0 — {report['created_at']}",
        "",
        "Scope: structural execution only. This does not judge clinical correctness or model quality.",
        "",
        f"- model: `{report['model']}`",
        f"- llm_mock_mode: `{report['environment']['llm_mock_mode']}`",
        f"- llm_enabled: `{report['environment']['llm_enabled']}`",
        f"- llm_api_key_present: `{report['environment']['llm_api_key_present']}`",
        f"- model_registry_enabled: `{report['environment']['model_registry_enabled']}`",
        f"- real_llm_configured: `{report['environment']['real_llm_configured']}`",
        f"- overall_passed: `{report['overall_passed']}`",
        "",
    ]
    if report.get("blocked_reason"):
        lines.extend([
            "## Blocked",
            "",
            f"- reason: `{report['blocked_reason']}`",
            "- No weak-model conclusion should be drawn from fallback/mock execution.",
            "",
        ])
    lines.append("## Target Results")
    for item in report["targets"]:
        validation = item.get("validation") or {}
        checks = validation.get("checks") or {}
        skill = item.get("skill") or {}
        lines.extend([
            "",
            f"### {item['target_id']}",
            "",
            f"- skill_name: `{skill.get('skill_name')}`",
            f"- skill_version_id: `{skill.get('skill_version_id')}`",
        ])
        if "would_run" in item:
            lines.append(f"- would_run: `{item.get('would_run')}`")
        if not validation:
            continue
        lines.extend([
            f"- run_id: `{item.get('run_id')}`",
            f"- status: `{item.get('run_status')}`",
            f"- duration_ms: `{item.get('duration_ms')}`",
            f"- run_exception: `{item.get('run_exception')}`",
            f"- error_text: `{item.get('error_text')}`",
            f"- passed: `{validation.get('passed')}`",
            f"- artifacts: `{', '.join(validation.get('artifact_names') or [])}`",
            "- checks:",
        ])
        for key, value in checks.items():
            lines.append(f"  - `{key}`: `{value}`")
        if validation.get("missing_trace_terms"):
            lines.append(f"- missing_trace_terms: `{validation['missing_trace_terms']}`")
        if validation.get("missing_artifacts"):
            lines.append(f"- missing_artifacts: `{validation['missing_artifacts']}`")
        if validation.get("phi_hits"):
            lines.append(f"- phi_hits: `{validation['phi_hits']}`")
    lines.extend([
        "",
        "## Boundaries",
        "",
        "- Does not evaluate medical correctness.",
        "- Does not compare multiple weak models.",
        "- Does not add a reusable eval platform.",
        "- A failure should be classified as authoring/prompt/runtime before adding new platform features.",
        "- If `real_llm_configured` is false, the smoke is blocked rather than failed by the weak model.",
        "",
    ])
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, md_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a narrow weak-model execution smoke over PPI and yibao skills.")
    parser.add_argument("--execute", action="store_true", help="Actually upload fixtures and call the model.")
    parser.add_argument("--model", default=None, help="Model override. Defaults to settings.llm_model_name.")
    parser.add_argument("--targets", default="ppi,yibao", help="Comma-separated subset: ppi,yibao")
    parser.add_argument("--user-id", default="weak-model-smoke", help="Synthetic run user id / file owner.")
    parser.add_argument("--report-prefix", default="weak-model-execution-smoke-v0", help="tasks/<prefix>-YYYY-MM-DD.{json,md}")
    parser.add_argument(
        "--allow-mock-fallback",
        action="store_true",
        help="Allow execution even when the backend would use mock/fallback LLM output. For diagnostics only.",
    )
    args = parser.parse_args()

    settings = get_settings()
    model = args.model or settings.llm_model_name
    selected = {item.strip() for item in args.targets.split(",") if item.strip()}
    created_at = datetime.now(timezone.utc).isoformat()
    environment = {
        "llm_enabled": bool(settings.llm_enabled),
        "llm_mock_mode": bool(settings.llm_mock_mode),
        "llm_model_name": settings.llm_model_name,
        "llm_api_base": settings.llm_api_base,
        "llm_api_key_present": bool(settings.llm_api_key),
        "model_registry_enabled": settings.model_registry_enabled,
        "deep_agent_tool_runtime_enabled": bool(settings.deep_agent_tool_runtime_enabled),
        "feature_general_engine": bool(settings.feature_general_engine),
    }
    environment["real_llm_configured"] = bool(
        settings.llm_enabled
        and not settings.llm_mock_mode
        and (settings.llm_api_key or settings.model_registry_enabled == "true")
    )

    with tempfile.TemporaryDirectory(prefix="weak-model-smoke-") as tmp_raw:
        tmp_dir = Path(tmp_raw)
        targets = [target for target in _targets(tmp_dir) if target.target_id in selected]
        if not targets:
            raise SystemExit("no targets selected")
        report: dict[str, Any] = {
            "created_at": created_at,
            "model": model,
            "environment": environment,
            "execute": bool(args.execute),
            "targets": [],
            "overall_passed": False,
        }
        with get_conn() as conn:
            for target in targets:
                version = _latest_ready_version(conn, target.target_id)
                preflight = {
                    "target_id": target.target_id,
                    "skill_lookup": target.skill_lookup,
                    "input_path": str(target.input_path),
                    "input_exists": target.input_path.exists(),
                    "skill": {
                        "skill_id": version.get("skill_id"),
                        "skill_code": version.get("skill_code"),
                        "skill_name": version.get("skill_name"),
                        "skill_version_id": version.get("skill_version_id"),
                        "runtime_status": version.get("runtime_status"),
                        "runtime_mode": version.get("runtime_mode"),
                        "execution_protocol": version.get("execution_protocol"),
                    },
                }
                if not args.execute:
                    report["targets"].append({**preflight, "would_run": True})
                    continue
                if not environment["real_llm_configured"] and not args.allow_mock_fallback:
                    report["targets"].append({**preflight, "would_run": False})
                    continue
                print(f"[weak-smoke] running {target.target_id} with model={model}", flush=True)
                run_result = _run_target(
                    conn,
                    target=target,
                    model=model,
                    user_id=args.user_id,
                    run_id_prefix="weak-smoke-v0",
                )
                report["targets"].append({**preflight, **run_result})
        if args.execute and not environment["real_llm_configured"] and not args.allow_mock_fallback:
            report["blocked_reason"] = (
                "real_llm_not_configured: LLM is disabled, mock mode is on, or neither LLM_API_KEY/OPENAI_API_KEY "
                "nor MODEL_REGISTRY_ENABLED=true is available."
            )
        report["overall_passed"] = bool(report["targets"]) and all(
            bool((item.get("validation") or {}).get("passed"))
            for item in report["targets"]
        ) if args.execute else False
        json_path, md_path = _write_reports(report, prefix=args.report_prefix)
        print(f"wrote {json_path}")
        print(f"wrote {md_path}")
        if not args.execute:
            print("dry-run only; re-run with --execute to call the model")
            return 0
        if report.get("blocked_reason"):
            print(report["blocked_reason"])
            return 2
        return 0 if report["overall_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
