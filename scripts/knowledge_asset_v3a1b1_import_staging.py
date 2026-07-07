#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.database import get_conn  # noqa: E402
from app.services.knowledge_item_service import (  # noqa: E402
    dumps_json,
    import_clinical_dictionary_source_to_knowledge_staging,
)


DEFAULT_SOURCE_DIR = ROOT / "backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries"
DEFAULT_NORMALIZATION_MAP = ROOT / "tasks/knowledge-asset-v3a1b-normalization-map-2026-07-07.json"
DEFAULT_OUT_JSON = ROOT / "tasks/knowledge-asset-v3a1b1-import-report-2026-07-07.json"
DEFAULT_OUT_MD = ROOT / "tasks/knowledge-asset-v3a1b1-import-report-2026-07-07.md"
DEFAULT_UNIMPORTABLE = ROOT / "tasks/knowledge-asset-v3a1b1-unimportable-records-2026-07-07.json"
DEFAULT_SOURCE_REF_FAILURES = ROOT / "tasks/knowledge-asset-v3a1b1-source-ref-failures-2026-07-07.json"


def main() -> int:
    parser = argparse.ArgumentParser(description="Import v3a-1b1 clinical dictionary source into knowledge staging.")
    parser.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE_DIR)
    parser.add_argument("--normalization-map", type=Path, default=DEFAULT_NORMALIZATION_MAP)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_OUT_MD)
    parser.add_argument("--unimportable-out", type=Path, default=DEFAULT_UNIMPORTABLE)
    parser.add_argument("--source-ref-failures-out", type=Path, default=DEFAULT_SOURCE_REF_FAILURES)
    parser.add_argument("--collection-id")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    with get_conn() as conn:
        try:
            report = import_clinical_dictionary_source_to_knowledge_staging(
                conn,
                args.source_dir,
                args.normalization_map,
                collection_id=args.collection_id,
                dry_run=args.dry_run,
            )
            if args.dry_run:
                conn.rollback()
            else:
                conn.commit()
                report["committed"] = True
        except Exception:
            conn.rollback()
            raise

    _write_json(args.out_json, report)
    _write_json(args.unimportable_out, report.get("unimportable_records") or [])
    _write_json(args.source_ref_failures_out, report.get("source_ref_failures") or [])
    args.out_md.parent.mkdir(parents=True, exist_ok=True)
    args.out_md.write_text(_render_markdown(report), encoding="utf-8")
    print(f"wrote {args.out_json}")
    print(f"wrote {args.out_md}")
    print(f"wrote {args.unimportable_out}")
    print(f"wrote {args.source_ref_failures_out}")
    return 0


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dumps_json(value) + "\n", encoding="utf-8")


def _render_markdown(report: dict[str, Any]) -> str:
    manifest = report.get("source_manifest") or {}
    lines = [
        "# Knowledge Asset v3a-1b1 Import Report",
        "",
        "This is structured dictionary staging, not the 491/497 text corpus.",
        "",
        f"- writes_db: `{report.get('writes_db')}`",
        f"- committed: `{report.get('committed')}`",
        f"- collection_id: `{report.get('collection_id')}`",
        f"- source_authority: `{manifest.get('source_authority')}`",
        f"- source_manifest_id: `{report.get('source_manifest_id')}`",
        f"- canonical_record_count: `{report.get('canonical_record_count')}`",
        f"- imported_item_count: `{report.get('item_count', report.get('importable_record_count'))}`",
        f"- skipped_unimportable_count: `{report.get('skipped_unimportable_count')}`",
        f"- capsule_count: `{report.get('capsule_count', 0)}`",
        f"- max_execution_class: `{report.get('items_by_execution_class')}`",
        f"- item_review_status: `{report.get('items_by_review_status')}`",
        f"- capsule_review_status: `{report.get('capsules_by_review_status')}`",
        f"- rule_assets_inserted: `{report.get('rule_assets_inserted')}`",
        f"- rule_collections_inserted: `{report.get('rule_collections_inserted')}`",
        "",
        "## Notes",
        "",
        "- All imported items are staging material and must remain `support_only` until a later review/publish step.",
        "- Records without complete source refs are excluded from DB rows and written to the unimportable report.",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
