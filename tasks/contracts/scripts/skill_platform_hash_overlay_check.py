#!/usr/bin/env python3
"""Read-only guard for PR48a hash/overlay boundaries.

This script intentionally checks for signs that Foundation V0 changed the
production method_compile_hash semantics. It does not inspect git history and
does not write data.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


CANONICAL_HASH_FILES = (
    "backend/app/services/skill_normalizer/hash.py",
    "backend/app/services/skill_normalizer/pipeline.py",
    "backend/app/services/skill_normalizer/publish_gate.py",
    "backend/app/services/skill_normalizer/dryrun_service.py",
    "backend/app/services/table_batch_authoring_readiness_service.py",
    "backend/app/services/chart_qc_cache_service.py",
    "backend/app/services/portable_method_package_export_service.py",
)

FORBIDDEN_MARKERS = (
    "effective_method_compile_hash",
    "overlay_hash",
    "compute_effective_method_compile_hash",
    "clinical_resource_overlay",
    "clinical_overlay",
)

REQUIRED_ANCHORS = {
    "backend/app/services/skill_normalizer/hash.py": (
        "def compute_method_compile_hash(",
        "def compute_method_compile_hash_v2(",
    ),
    "backend/app/services/skill_normalizer/publish_gate.py": (
        "method_compile_hash",
        "PublishGateError",
    ),
    "backend/app/services/chart_qc_cache_service.py": (
        "method_compile_hash",
        "chart_qc_finding_cache",
    ),
    "backend/app/services/portable_method_package_export_service.py": (
        "method_compile_hash",
    ),
}


def _run_git(args: list[str]) -> str:
    proc = subprocess.run(["git", *args], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc.stdout


def repo_root() -> Path:
    return Path(_run_git(["rev-parse", "--show-toplevel"]).strip())


def main() -> int:
    root = repo_root()
    errors: list[str] = []

    for relative in CANONICAL_HASH_FILES:
        path = root / relative
        if not path.exists():
            errors.append(f"missing canonical hash file: {relative}")
            continue
        text = path.read_text(encoding="utf-8")
        for marker in FORBIDDEN_MARKERS:
            if marker in text:
                errors.append(f"forbidden V0 overlay/effective-hash marker {marker!r} in {relative}")

    for relative, anchors in REQUIRED_ANCHORS.items():
        path = root / relative
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        for anchor in anchors:
            if anchor not in text:
                errors.append(f"expected anchor {anchor!r} missing from {relative}")

    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1

    print("skill_platform_hash_overlay_check: OK")
    print("Foundation V0 has no effective hash, overlay hash, or production overlay path.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
