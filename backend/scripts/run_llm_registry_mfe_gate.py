#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.core.database import get_conn  # noqa: E402
from app.services.llm_health_service import record_mfe_gate_result  # noqa: E402
from scripts.eval_phase1_model_fit import run_evaluation  # noqa: E402

_DEFAULT_MANIFEST_PATH = _BACKEND_DIR / "tests" / "fixtures" / "mfe1_eval" / "sample_manifest.json"
# Must stay in sync with the model named in _DEFAULT_MANIFEST_PATH, otherwise a
# no-argument invocation fails with mfe_gate_model_not_found.
_DEFAULT_MODEL = "legacy-model-x"


def _select_models(report: dict[str, Any], *, model: str | None, all_models: bool) -> list[dict[str, Any]]:
    models = list(report.get("models") or [])
    if all_models:
        return models
    target = str(model or _DEFAULT_MODEL).strip()
    selected = [item for item in models if str(item.get("model") or "").strip() == target]
    if not selected:
        available = ", ".join(str(item.get("model") or "") for item in models)
        raise ValueError(f"mfe_gate_model_not_found: {target}; available={available}")
    return selected


def build_gate_result(
    *,
    manifest: str | Path | None = None,
    model: str | None = None,
    all_models: bool = False,
) -> dict[str, Any]:
    report = run_evaluation(manifest or _DEFAULT_MANIFEST_PATH)
    selected = _select_models(report, model=model, all_models=all_models)
    passed = bool(selected) and all(bool(item.get("passed")) for item in selected)
    return {
        "gate": "llm_registry_mfe1_m2_7",
        "passed": passed,
        "manifest": report.get("manifest"),
        "evaluation_id": report.get("evaluation_id"),
        "selected_models": [
            {
                "model": item.get("model"),
                "status": item.get("status"),
                "passed": item.get("passed"),
                "failures": item.get("failures") or [],
                "metrics": item.get("metrics") or {},
                "case_count": item.get("case_count"),
                "completed_case_count": item.get("completed_case_count"),
                "pending_case_count": item.get("pending_case_count"),
            }
            for item in selected
        ],
        "report": report,
    }


def record_gate_result(*, gate_phase: str, gate_result: dict[str, Any]) -> None:
    with get_conn() as conn:
        record_mfe_gate_result(
            conn,
            gate_phase=gate_phase,
            passed=bool(gate_result.get("passed")),
            result=gate_result,
        )
        conn.commit()


def _write_output(path: str | Path, payload: dict[str, Any]) -> None:
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the LLM registry MFE-1 gate")
    parser.add_argument("--manifest", default=str(_DEFAULT_MANIFEST_PATH), help="MFE-1 manifest path")
    parser.add_argument("--model", default=_DEFAULT_MODEL, help=f"Model name to gate; defaults to {_DEFAULT_MODEL}")
    parser.add_argument("--all-models", action="store_true", help="Require every model in the manifest to pass")
    parser.add_argument(
        "--gate-phase",
        default="preflight",
        choices=("daily", "preflight", "postflight", "mfe"),
        help="Gate phase to record when --record-db is used",
    )
    parser.add_argument("--record-db", action="store_true", help="Persist result to llm_capability_health")
    parser.add_argument("--output", help="Optional JSON report path for CI artifacts")
    parser.add_argument("--json", action="store_true", help="Print the full JSON payload")
    args = parser.parse_args(argv)

    gate_result = build_gate_result(
        manifest=args.manifest,
        model=args.model,
        all_models=args.all_models,
    )
    if args.output:
        _write_output(args.output, gate_result)
    if args.record_db:
        record_gate_result(gate_phase=args.gate_phase, gate_result=gate_result)

    selected = ", ".join(
        f"{item.get('model')}={item.get('status')}" for item in gate_result.get("selected_models") or []
    )
    print(f"llm_registry_mfe_gate passed={gate_result['passed']} selected=[{selected}]")
    if args.json:
        print(json.dumps(gate_result, ensure_ascii=False, indent=2))
    return 0 if gate_result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
