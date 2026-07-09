#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.document_distillation_workbench import (  # noqa: E402,F401
    DEFAULT_RUN_DIR,
    QUALITY_THRESHOLDS,
    VALID_ITEM_TYPES,
    build_item_ids,
    canonical_json,
    compute_quality,
    extract_fenced_json,
    ensure_parsed_artifacts,
    load_decisions,
    load_manifest,
    main,
    max_execution_class_for,
    parse_raw,
    parse_source_packet,
    prepare_run,
    quote_hash,
    raw_output_path,
    raw_receipt_path,
    render_closeout,
    reviewer_decisions_path,
    route_item,
    seal_raw_receipt,
    sha256_uri_bytes,
    sha256_uri_text,
    validate_pack,
    validate_raw_receipt,
    write_json,
    write_redacted_summary,
    write_text,
)


if __name__ == "__main__":
    main()
