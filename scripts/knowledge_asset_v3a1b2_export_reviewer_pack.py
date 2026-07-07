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

from app.core.database import get_conn, init_db  # noqa: E402
from app.services.knowledge_item_service import (  # noqa: E402
    build_evidence_repair_pack,
    dumps_json,
    export_knowledge_item_reviewer_pack,
    load_json,
    render_evidence_repair_pack_markdown,
    render_reviewer_pack_markdown,
)
from app.services.knowledge_item_source_adapters import adapt_clinical_dictionaries_json_dir  # noqa: E402


DEFAULT_COLLECTION_ID = "knowledge-v3a1b1-53e20ab65ca289df5d16349b"
DEFAULT_SOURCE_DIR = ROOT / "backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries"
DEFAULT_NORMALIZATION_MAP = ROOT / "tasks/knowledge-asset-v3a1b-normalization-map-2026-07-07.json"
DEFAULT_UNIMPORTABLE = ROOT / "tasks/knowledge-asset-v3a1b1-unimportable-records-2026-07-07.json"
DEFAULT_REVIEWER_JSON = ROOT / "tasks/knowledge-asset-v3a1b2-reviewer-pack-2026-07-08.json"
DEFAULT_REVIEWER_MD = ROOT / "tasks/knowledge-asset-v3a1b2-reviewer-pack-2026-07-08.md"
DEFAULT_REPAIR_JSON = ROOT / "tasks/knowledge-asset-v3a1b2-evidence-repair-pack-2026-07-08.json"
DEFAULT_REPAIR_MD = ROOT / "tasks/knowledge-asset-v3a1b2-evidence-repair-pack-2026-07-08.md"


def main() -> int:
    parser = argparse.ArgumentParser(description="Export v3a-1b2 reviewer and evidence repair packs.")
    parser.add_argument("--collection-id", default=DEFAULT_COLLECTION_ID)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_REVIEWER_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_REVIEWER_MD)
    parser.add_argument("--unimportable-json", type=Path, default=DEFAULT_UNIMPORTABLE)
    parser.add_argument("--repair-pack-out", type=Path, default=DEFAULT_REPAIR_JSON)
    parser.add_argument("--repair-pack-md-out", type=Path, default=DEFAULT_REPAIR_MD)
    parser.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE_DIR)
    parser.add_argument("--normalization-map", type=Path, default=DEFAULT_NORMALIZATION_MAP)
    args = parser.parse_args()

    init_db()
    with get_conn() as conn:
        reviewer_pack = export_knowledge_item_reviewer_pack(conn, args.collection_id)

    unimportable_records = load_json(args.unimportable_json)
    adapter_result = adapt_clinical_dictionaries_json_dir(
        args.source_dir,
        normalization_map_sha256=_normalization_map_sha256(args.normalization_map),
    )
    repair_pack = build_evidence_repair_pack(
        unimportable_records if isinstance(unimportable_records, list) else [],
        canonical_records=adapter_result.get("canonical_records") or [],
    )

    _write_json(args.out_json, reviewer_pack)
    _write_text(args.out_md, render_reviewer_pack_markdown(reviewer_pack))
    _write_json(args.repair_pack_out, repair_pack)
    _write_text(args.repair_pack_md_out, render_evidence_repair_pack_markdown(repair_pack))
    print(f"wrote {args.out_json}")
    print(f"wrote {args.out_md}")
    print(f"wrote {args.repair_pack_out}")
    print(f"wrote {args.repair_pack_md_out}")
    return 0


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dumps_json(value) + "\n", encoding="utf-8")


def _write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")


def _normalization_map_sha256(path: Path) -> str | None:
    if not path.exists():
        return None
    data = load_json(path)
    if isinstance(data, dict):
        value = data.get("normalization_map_sha256")
        return str(value).strip() if value else None
    return None


if __name__ == "__main__":
    raise SystemExit(main())
