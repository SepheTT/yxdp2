#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
SMOKE_SCRIPT = ROOT / "scripts" / "runtime_execution_budget_shadow_smoke.py"
FAMILIES = (
    "default_agent",
    "ordinary_tool_runtime",
    "artifact_heavy",
    "clinical_contract",
)
SCHEMA_VERSION = "execution_budget_d1_batch_receipt_v1"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sanitize_stderr(value: str | None) -> str | None:
    if not value:
        return None
    return value.replace(str(Path.home()), "<HOME>").replace(str(ROOT), "<REPO>")


def load_manifest(path: Path) -> dict[str, Any]:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    samples = manifest.get("samples")
    if manifest.get("schema_version") != "execution_budget_d1_manifest_v1":
        raise ValueError("unsupported_manifest_schema")
    if not isinstance(samples, list) or not samples:
        raise ValueError("manifest_samples_required")

    sample_ids = [str(sample.get("sample_id") or "") for sample in samples]
    if any(not sample_id for sample_id in sample_ids) or len(sample_ids) != len(set(sample_ids)):
        raise ValueError("manifest_sample_ids_must_be_unique")
    counts = Counter(str(sample.get("family") or "") for sample in samples)
    expected = int(manifest.get("new_success_target_per_family") or 0)
    if expected <= 0 or counts != Counter({family: expected for family in FAMILIES}):
        raise ValueError("manifest_family_targets_must_match")
    for sample in samples:
        if not sample.get("skill_id") or not sample.get("version_id") or not sample.get("input_text"):
            raise ValueError(f"manifest_sample_incomplete:{sample.get('sample_id')}")
        for relative_path in sample.get("input_files") or []:
            candidate = (ROOT / str(relative_path)).resolve()
            if not candidate.is_relative_to(ROOT) or not candidate.is_file():
                raise ValueError(f"manifest_input_file_invalid:{relative_path}")
    return manifest


def manifest_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_receipt(path: Path, *, manifest_path: Path, digest: str) -> dict[str, Any]:
    if path.is_file():
        receipt = json.loads(path.read_text(encoding="utf-8"))
        if receipt.get("manifest_sha256") != digest:
            raise ValueError("receipt_manifest_digest_mismatch")
        for attempt in receipt.get("attempts") or []:
            attempt["stderr_tail"] = sanitize_stderr(attempt.get("stderr_tail"))
        return receipt
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _now(),
        "manifest_path": str(manifest_path.relative_to(ROOT)),
        "manifest_sha256": digest,
        "attempts": [],
        "summary": {},
    }


def summarize(manifest: dict[str, Any], attempts: list[dict[str, Any]]) -> dict[str, Any]:
    accepted_samples = {
        str(attempt.get("sample_id"))
        for attempt in attempts
        if ((attempt.get("payload") or {}).get("acceptance") or {}).get("passed") is True
    }
    family_by_sample = {
        str(sample["sample_id"]): str(sample["family"])
        for sample in manifest["samples"]
    }
    accepted_by_family = Counter(family_by_sample[sample_id] for sample_id in accepted_samples)
    attempted_by_family = Counter(
        family_by_sample.get(str(attempt.get("sample_id")), "unknown") for attempt in attempts
    )
    failed_attempts = sum(
        1
        for attempt in attempts
        if not ((attempt.get("payload") or {}).get("acceptance") or {}).get("passed")
    )
    return {
        "sample_target": len(manifest["samples"]),
        "accepted_sample_count": len(accepted_samples),
        "failed_attempt_count": failed_attempts,
        "complete": len(accepted_samples) == len(manifest["samples"]),
        "accepted_by_family": {family: accepted_by_family.get(family, 0) for family in FAMILIES},
        "attempted_by_family": {family: attempted_by_family.get(family, 0) for family in FAMILIES},
    }


def _write_receipt(path: Path, receipt: dict[str, Any], manifest: dict[str, Any]) -> None:
    receipt["generated_at"] = _now()
    receipt["summary"] = summarize(manifest, receipt["attempts"])
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _accepted_sample_ids(receipt: dict[str, Any]) -> set[str]:
    return {
        str(attempt.get("sample_id"))
        for attempt in receipt.get("attempts") or []
        if ((attempt.get("payload") or {}).get("acceptance") or {}).get("passed") is True
    }


def _attempt_count(receipt: dict[str, Any], sample_id: str) -> int:
    return sum(1 for attempt in receipt.get("attempts") or [] if attempt.get("sample_id") == sample_id)


def run_sample(sample: dict[str, Any], *, attempt_number: int, run_purpose: str) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="yxdp2-d1-") as temporary_dir:
        payload_path = Path(temporary_dir) / "payload.json"
        command = [
            sys.executable,
            str(SMOKE_SCRIPT),
            "--skill-id",
            str(sample["skill_id"]),
            "--version-id",
            str(sample["version_id"]),
            "--input-text",
            str(sample["input_text"]),
            "--sample-id",
            str(sample["sample_id"]),
            "--run-purpose",
            run_purpose,
            "--expected-family",
            str(sample["family"]),
            "--min-artifacts",
            str(int(sample.get("min_artifacts") or 0)),
            "--output",
            str(payload_path),
        ]
        if sample.get("require_work"):
            command.append("--require-work")
        for relative_path in sample.get("input_files") or []:
            command.extend(["--input-file", str((ROOT / str(relative_path)).resolve())])

        environment = dict(os.environ)
        environment["EXECUTION_BUDGET_SHADOW_ENABLED"] = "true"
        environment["EXECUTION_BUDGET_PROFILES_ENABLED"] = "false"
        environment["PYTHONPATH"] = str(ROOT / "backend")
        started_at = _now()
        completed = subprocess.run(
            command,
            cwd=ROOT,
            env=environment,
            text=True,
            capture_output=True,
            check=False,
        )
        payload = {}
        if payload_path.is_file():
            payload = json.loads(payload_path.read_text(encoding="utf-8"))
        return {
            "sample_id": sample["sample_id"],
            "family": sample["family"],
            "attempt_number": attempt_number,
            "started_at": started_at,
            "ended_at": _now(),
            "process_returncode": completed.returncode,
            "payload": payload,
            "stderr_tail": sanitize_stderr(completed.stderr[-2000:]),
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the approved execution-budget D1 shadow batch.")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--sample-id", action="append", default=[])
    parser.add_argument("--max-new-attempts", type=int)
    args = parser.parse_args(argv)

    manifest_path = args.manifest.resolve()
    receipt_path = args.receipt.resolve()
    manifest = load_manifest(manifest_path)
    digest = manifest_digest(manifest_path)
    receipt = _load_receipt(receipt_path, manifest_path=manifest_path, digest=digest)
    selected = set(args.sample_id)
    samples = [sample for sample in manifest["samples"] if not selected or sample["sample_id"] in selected]
    if selected - {sample["sample_id"] for sample in manifest["samples"]}:
        raise SystemExit("unknown_sample_id")

    max_attempts = int(manifest.get("max_attempts_per_sample") or 1)
    new_attempts = 0
    for sample in samples:
        sample_id = str(sample["sample_id"])
        if sample_id in _accepted_sample_ids(receipt):
            print(f"SKIP {sample_id}: already accepted", flush=True)
            continue
        prior_attempts = _attempt_count(receipt, sample_id)
        if prior_attempts >= max_attempts:
            print(f"STOP {sample_id}: attempt limit reached", flush=True)
            continue
        if args.max_new_attempts is not None and new_attempts >= args.max_new_attempts:
            break
        attempt_number = prior_attempts + 1
        print(f"RUN {sample_id} attempt={attempt_number}", flush=True)
        attempt = run_sample(
            sample,
            attempt_number=attempt_number,
            run_purpose=str(manifest.get("run_purpose") or "execution_budget_shadow_d1"),
        )
        receipt["attempts"].append(attempt)
        _write_receipt(receipt_path, receipt, manifest)
        new_attempts += 1
        acceptance = ((attempt.get("payload") or {}).get("acceptance") or {})
        print(
            f"RESULT {sample_id} accepted={acceptance.get('passed')} "
            f"reasons={acceptance.get('reasons')}",
            flush=True,
        )

    _write_receipt(receipt_path, receipt, manifest)
    return 0 if receipt["summary"]["complete"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
