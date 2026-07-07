#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.knowledge_item_source_adapters import (  # noqa: E402
    SOURCE_AUTHORITY_CLINICAL_DICTIONARIES,
    adapt_clinical_dictionaries_json_dir,
    build_normalization_draft,
    canonical_json,
)


SOURCE_DIR = ROOT / "backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries"
OUT_MAP = ROOT / "tasks/knowledge-asset-v3a1b-normalization-map-2026-07-07.json"
OUT_UNRESOLVED = ROOT / "tasks/knowledge-asset-v3a1b-unresolved-terms-2026-07-07.json"
OUT_MANIFEST = ROOT / "tasks/knowledge-asset-v3a1b-source-manifest-with-normalization-2026-07-07.json"


def main() -> int:
    result = adapt_clinical_dictionaries_json_dir(
        SOURCE_DIR,
        source_authority=SOURCE_AUTHORITY_CLINICAL_DICTIONARIES,
    )
    mapping, unresolved = build_normalization_draft(result["canonical_records"])
    updated = adapt_clinical_dictionaries_json_dir(
        SOURCE_DIR,
        source_authority=SOURCE_AUTHORITY_CLINICAL_DICTIONARIES,
        normalization_map_sha256=mapping["normalization_map_sha256"],
    )
    mapping["source_manifest_id"] = updated["source_manifest"]["source_manifest_id"]
    mapping["source_authority"] = updated["source_manifest"]["source_authority"]
    _write_json(OUT_MAP, mapping)
    _write_json(OUT_UNRESOLVED, unresolved)
    _write_json(OUT_MANIFEST, updated["source_manifest"])
    print(f"wrote {OUT_MAP}")
    print(f"wrote {OUT_UNRESOLVED}")
    print(f"wrote {OUT_MANIFEST}")
    return 0


def _write_json(path: Path, value: Any) -> None:
    path.write_text(canonical_json(value) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
