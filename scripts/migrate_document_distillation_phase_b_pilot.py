#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json

from app.core.database import fetch_one, get_conn
from app.services.document_distillation_lifecycle_service import (
    activate_version, create_document, mark_in_review, register_version,
)

COLLECTION_ID = "knowledge-scope-chat-pilot-20260711"
RUN_ID = "scope-full-anti-seizure-adr-20260711-r7"


def migrate(*, apply: bool) -> dict[str, object]:
    with get_conn() as conn:
        collection = fetch_one(conn, "SELECT * FROM knowledge_item_collections WHERE collection_id=%s FOR UPDATE", (COLLECTION_ID,))
        if not collection:
            raise RuntimeError("pilot_migration_collection_missing")
        summary = json.loads(collection.get("source_summary_json") or "{}")
        manifest_id = str(summary.get("source_manifest_id") or "")
        if not manifest_id:
            raise RuntimeError("pilot_migration_manifest_missing")
        document = create_document(conn, title=str(summary.get("source_title") or "抗癫痫指南"), owner_user_id="system",
            source_authority=str(summary.get("source_authority") or "guideline"), logical_source_key=str(summary.get("source_id") or COLLECTION_ID))
        predicted_version_id = "version_" + hashlib.sha256(f"{document['document_id']}|{manifest_id}".encode()).hexdigest()[:32]
        operation_id = "migration_" + hashlib.sha256(f"phase_b_v1|{document['document_id']}|{predicted_version_id}|{RUN_ID}|{COLLECTION_ID}".encode()).hexdigest()[:32]
        version = register_version(conn, document_id=document["document_id"], run_id=RUN_ID, collection_id=COLLECTION_ID,
            source_manifest_id=manifest_id, source_file_sha256=str(summary.get("source_packet_hash") or manifest_id),
            scope_hash=str(summary.get("scope_hash") or ""), distillation_config_hash=str(summary.get("prompt_hash") or ""),
            coverage_complete=True, structure_blocker_count=0, unsupported_table_count=0, created_by="system", operation_id=operation_id)
        already_applied = version.get("lifecycle_status") == "current"
        if not already_applied:
            if version["lifecycle_status"] == "staged":
                version = mark_in_review(conn, document["document_id"], version["version_id"], actor="system")
            version = activate_version(conn, document["document_id"], version["version_id"], actor="system", reason="Phase B pilot migration")
        result = {"apply": apply, "already_applied": already_applied, "operation_id": operation_id,
                  "document_id": document["document_id"], "version_id": version["version_id"], "version_number": version["version_number"],
                  "lifecycle_status": version["lifecycle_status"], "collection_id": COLLECTION_ID, "run_id": RUN_ID,
                  "writes_rules": 0, "writes_indexes": 0, "writes_skills": 0}
        if apply:
            conn.commit()
        else:
            conn.rollback()
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    print(json.dumps(migrate(apply=args.apply), ensure_ascii=False, indent=2, sort_keys=True))
