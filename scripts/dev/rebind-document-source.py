#!/usr/bin/env python3
"""Dry-run or reverse one exact activation-time document source rebind."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.database import fetch_one, get_conn, loads_json
from app.services import document_ingest_contract as contract
from app.services.document_distillation_lifecycle_service import rebind_source_document


def load_reverse_plan(conn: Any, *, ingest_request_id: str) -> dict[str, Any]:
    request = fetch_one(
        conn,
        """SELECT request_id, request_status, stage_receipts_json
             FROM document_ingest_requests
            WHERE request_id=%s""",
        (ingest_request_id,),
    )
    if not request or str(request.get("request_status") or "") != contract.REQUEST_SUCCESS:
        raise ValueError("successful_ingest_request_required")
    receipts = loads_json(request.get("stage_receipts_json"), {})
    activated = receipts.get(contract.STAGE_ACTIVATED) if isinstance(receipts, dict) else None
    if not isinstance(activated, dict) or not contract.receipt_matches(
        activated,
        inputs=activated.get("inputs") if isinstance(activated.get("inputs"), dict) else {},
        outputs=activated.get("outputs") if isinstance(activated.get("outputs"), dict) else {},
    ):
        raise ValueError("activated_receipt_invalid")
    reconciliation = (activated.get("outputs") or {}).get(
        "document_knowledge_reconciliation"
    )
    if not isinstance(reconciliation, dict) or reconciliation.get("status") != "rebound":
        raise ValueError("rebound_receipt_required")
    required = (
        "document_id",
        "old_source_document_id",
        "new_source_document_id",
        "old_file_id",
        "new_file_id",
        "source_file_sha256",
    )
    if any(not str(reconciliation.get(key) or "") for key in required):
        raise ValueError("rebound_receipt_identity_incomplete")
    if reconciliation["old_source_document_id"] == reconciliation["new_source_document_id"]:
        raise ValueError("rebound_receipt_direction_invalid")
    current = fetch_one(
        conn,
        "SELECT source_document_id FROM distilled_documents WHERE document_id=%s AND status='active'",
        (reconciliation["document_id"],),
    )
    if str((current or {}).get("source_document_id") or "") != str(
        reconciliation["new_source_document_id"]
    ):
        raise ValueError("current_binding_drifted")
    return {
        "ingest_request_id": ingest_request_id,
        "document_id": reconciliation["document_id"],
        "from_source_document_id": reconciliation["new_source_document_id"],
        "to_source_document_id": reconciliation["old_source_document_id"],
        "from_file_id": reconciliation["new_file_id"],
        "to_file_id": reconciliation["old_file_id"],
        "source_file_sha256": reconciliation["source_file_sha256"],
    }


def reverse_rebind(
    conn: Any,
    *,
    ingest_request_id: str,
    apply: bool,
) -> dict[str, Any]:
    plan = load_reverse_plan(conn, ingest_request_id=ingest_request_id)
    if not apply:
        return {"mode": "dry_run", "status": "ready", **plan}
    changed = rebind_source_document(
        conn,
        document_id=str(plan["document_id"]),
        expected_source_document_id=str(plan["from_source_document_id"]),
        new_source_document_id=str(plan["to_source_document_id"]),
    )
    if not changed:
        conn.rollback()
        raise ValueError("reverse_rebind_cas_lost")
    conn.commit()
    return {"mode": "apply", "status": "reversed", **plan}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ingest-request-id", required=True)
    parser.add_argument("--reverse", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if not args.reverse:
        parser.error("--reverse is required; forward or hash-based rebinding is unsupported")
    try:
        with get_conn() as conn:
            result = reverse_rebind(
                conn,
                ingest_request_id=args.ingest_request_id,
                apply=bool(args.apply),
            )
    except (RuntimeError, ValueError) as exc:
        print(json.dumps({"status": "refused", "reason": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
