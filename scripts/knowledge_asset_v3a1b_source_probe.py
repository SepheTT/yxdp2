#!/usr/bin/env python3
from __future__ import annotations

import json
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
    build_probe_report,
    canonical_json,
)


SOURCE_DIR = ROOT / "backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries"
OUT_JSON = ROOT / "tasks/knowledge-asset-v3a1b-adapter-probe-2026-07-07.json"
OUT_MD = ROOT / "tasks/knowledge-asset-v3a1b-adapter-probe-2026-07-07.md"


def main() -> int:
    result = adapt_clinical_dictionaries_json_dir(
        SOURCE_DIR,
        source_authority=SOURCE_AUTHORITY_CLINICAL_DICTIONARIES,
    )
    report = build_probe_report(result)
    _write_json(OUT_JSON, report)
    OUT_MD.write_text(_render_markdown(report), encoding="utf-8")
    print(f"wrote {OUT_JSON}")
    print(f"wrote {OUT_MD}")
    return 0


def _write_json(path: Path, value: Any) -> None:
    path.write_text(canonical_json(value) + "\n", encoding="utf-8")


def _render_markdown(report: dict[str, Any]) -> str:
    manifest = report["source_manifest"]
    skipped = report["skipped_unimportable_reason_distribution"]
    lines = [
        "# Knowledge Asset v3a-1b0 Adapter Probe",
        "",
        f"- source_authority: `{manifest['source_authority']}`",
        f"- source_manifest_id: `{manifest['source_manifest_id']}`",
        f"- source_sha256: `{manifest['source_sha256']}`",
        f"- schema_fingerprint: `{manifest['schema_fingerprint']}`",
        "- writes_db: `false`",
        f"- canonical_record_count: `{report['canonical_record_count']}`",
        f"- source_ref_coverage: `{report['source_ref_coverage']}`",
        f"- quote_text_coverage: `{report['quote_text_coverage']}`",
        f"- stable_item_key_collision_count: `{report['stable_item_key_collision_count']}`",
        f"- degraded_identity_count: `{report['degraded_identity_count']}`",
        "",
        "## Item Types",
        "",
    ]
    for item_type, count in sorted(report["item_type_hint_distribution"].items()):
        lines.append(f"- `{item_type}`: {count}")
    lines.extend(["", "## Per-File Source Ref Coverage", ""])
    for relative_path, row in sorted(report["per_file_source_ref_coverage"].items()):
        lines.append(f"- `{relative_path}`: {row['covered']}/{row['total']} ({row['coverage']})")
    lines.extend(["", "## Skipped / Unimportable", ""])
    if skipped:
        for reason, count in sorted(skipped.items()):
            lines.append(f"- `{reason}`: {count}")
    else:
        lines.append("- none")
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "- T1 reports canonical record counts produced by the adapter.",
            "- v3a-1b0 still does not import records into PostgreSQL.",
        ]
    )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
