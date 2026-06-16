"""A5 minimal append-only run ledger (storage/a5-runs/manifest.jsonl, gitignored).

Not a runner state machine — just a durable log so cleanup never has to rely on
memory. cleanup uses this as the primary index, plus a DB reconciliation fallback.
"""
from __future__ import annotations

import json
from pathlib import Path

MANIFEST_DIR = Path("storage/a5-runs")
MANIFEST_PATH = MANIFEST_DIR / "manifest.jsonl"


def append(record: dict) -> None:
    MANIFEST_DIR.mkdir(parents=True, exist_ok=True)
    with MANIFEST_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def read() -> list[dict]:
    if not MANIFEST_PATH.exists():
        return []
    return [json.loads(line) for line in MANIFEST_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]


def entries_of(type_: str) -> list[dict]:
    return [r for r in read() if r.get("type") == type_]
