#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
for path in (str(BACKEND_ROOT), str(REPO_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

from backend.tests.support.golden_utils import LEGACY_BASELINE_PATH, write_legacy_baseline  # noqa: E402


def main() -> int:
    payload = write_legacy_baseline(LEGACY_BASELINE_PATH)
    print(f"wrote {LEGACY_BASELINE_PATH}")
    print(f"cases={len(payload['cases'])}")
    print("coverage=" + ",".join(sorted(payload["coverage_matrix"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
