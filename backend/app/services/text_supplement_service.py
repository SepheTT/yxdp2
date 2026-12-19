"""Library-only draft and confirmation ledger; canonical repair owns activation."""

from __future__ import annotations

import base64
import copy
import hashlib
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.core.storage import require_local_path
from app.schemas.auth import CurrentUser
from app.services.document_ocr_quality import REPLACE_SOURCE_MESSAGE, UNRELIABLE
from app.services.document_distillation_scope import canonical_hash
from app.services.document_ir_repository_service import load_document_ir
from app.services.text_supplement_contract import (
    BBOX_SPACE,
    CONFIRMATION_SCHEMA,
    LIMITS,
    MANIFEST_KEY,
    STATES,
    DraftInput,
    SupplementError,
    apply_operations,
    block_hash,
    check_limits,
    check_draft_hard_limits,
    narrow_correction,
    normalize_comparison_regions,
    require_segment_inverse,
    effective_operations,
    empty_counts,
    effective_inverse_operations,
    inverse_block_hash,
    source_bbox_from_page_image,
    units_for_page,
    validate_batch,
    validate_operation,
    validate_segmented_source,
)


def actor_snapshot(conn, user_id: str) -> dict:
    actor = fetch_one(conn, "SELECT user_id,role,username,display_name FROM users WHERE user_id=%s", (user_id,))
    if not actor:
        raise SupplementError("supplement_permission_denied", 403)
    return dict(actor)


def worker_user(conn, user_id: str) -> CurrentUser:
    actor = actor_snapshot(conn, user_id)
    return CurrentUser(actor["user_id"], actor["role"], actor.get("display_name") or actor["username"], "worker")


def actor_name(conn, user_id: str | None) -> str:
    if not user_id:
        return "系统/历史记录未提供"
    record = fetch_one(conn, "SELECT display_name,username FROM users WHERE user_id=%s", (user_id,)) or {}
    return record.get("display_name") or record.get("username") or "系统/历史记录未提供"


def _has_write_permission(row: dict, user: CurrentUser) -> bool:
    owner = row.get("file_owner_user_id", row.get("owner_user_id"))
    return user.role == "admin" and (row.get("visibility_scope") == "system" or owner == user.user_id)


def document(conn, doc_id: str, user, *, write: bool = False, lock: bool = False) -> dict:
    row = fetch_one(
        conn,
        "SELECT d.*,f.original_name,f.file_sha256,f.stored_path,f.storage_key,f.storage_backend,"
        "f.owner_user_id AS file_owner_user_id,f.lifecycle_status FROM kb_documents d "
        "JOIN files f ON f.file_id=d.source_file_id WHERE d.doc_id=%s" + (" FOR UPDATE OF d" if lock else ""),
        (doc_id,),
    )
    if not row:
        raise SupplementError("supplement_document_not_found", 404)
    from app.services.library_file_service import get_file_or_raise

    try:
        file_row = get_file_or_raise(
            conn, file_id=row["source_file_id"], user_id=user.user_id, is_admin=user.role == "admin"
        )
    except ValueError as exc:
        raise SupplementError("supplement_document_not_found", 404) from exc
    row = {
        **dict(row),
        **{k: v for k, v in file_row.items() if k in {"stored_path", "storage_key", "storage_backend", "visibility_scope"}},
        "file_id": row["source_file_id"],
    }
    if write:
        actor = actor_snapshot(conn, user.user_id)
        if (
            actor["role"] != "admin"
            or actor["user_id"] != user.user_id
            or not _has_write_permission(row, user)
        ):
            raise SupplementError("supplement_permission_denied", 403)
        if row.get("lifecycle_status") != "active":
            raise SupplementError("supplement_file_not_active", 409)
    return row


def can_write(row: dict, user) -> bool:
    return _has_write_permission(row, user) and row.get("lifecycle_status", "active") == "active"


def pair(row: dict) -> dict:
    return {
        "parse_run_id": str(row.get("active_parse_run_id") or ""),
        "projection_id": str(row.get("active_retrieval_projection_id") or ""),
    }


def current_bundle(conn, row: dict) -> dict:
    if not row.get("active_parse_run_id"):
        raise SupplementError("supplement_body_unavailable", 409)
    return load_document_ir(conn, row["active_parse_run_id"])


def base_identity(row: dict, loaded: dict) -> dict:
    return {
        "file_id": row["source_file_id"],
        "source_file_sha256": row["file_sha256"],
        "base_parse_run_id": row["active_parse_run_id"],
        "base_projection_id": row.get("active_retrieval_projection_id") or "",
        "base_document_ir_hash": loaded["document_ir"]["ir_hash"],
        "raw_artifact_hash": loaded.get("raw_artifact_hash") or "",
    }


def require_base(row: dict, loaded: dict, base: dict) -> None:
    if base != base_identity(row, loaded):
        raise SupplementError(
            "supplement_base_changed",
            409,
            ui_state="needs_reanchor",
            message="正文版本已变化，尚未保存，请保留输入并重新选位置。",
        )


def require_pair(row: dict, expected: dict) -> None:
    if expected != pair(row):
        raise SupplementError("supplement_active_pair_changed", 409)


def audit(conn, kind: str, subject: str, doc_id: str | None, payload: dict, actor: str) -> dict:
    event = {
        "event_id": "tse_" + uuid.uuid4().hex,
        "event_kind": kind,
        "subject_id": subject,
        "doc_id": doc_id,
        "payload": payload,
        "actor_user_id": actor,
        "created_at": utc_now_iso(),
    }
    execute(
        conn,
        "INSERT INTO text_supplement_events(event_id,event_kind,subject_id,doc_id,payload_json,actor_user_id,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s)",
        (event["event_id"], kind, subject, doc_id, dumps_json(payload), actor, event["created_at"]),
    )
    return event


def events(conn, subject: str, kind: str | None = None) -> list[dict]:
    rows = fetch_all(
        conn,
        "SELECT * FROM text_supplement_events WHERE subject_id=%s"
        + (" AND event_kind=%s" if kind else "")
        + " ORDER BY created_at,event_id",
        (subject, kind) if kind else (subject,),
    )
    return [{**dict(r), "payload": loads_json(r["payload_json"], {})} for r in rows]


def latest_drafts(conn, doc_id: str) -> list[dict]:
    return [
        decode_draft(r)
        for r in fetch_all(
            conn,
            "SELECT DISTINCT ON (draft_id) * FROM text_supplement_drafts WHERE doc_id=%s ORDER BY draft_id,revision DESC",
            (doc_id,),
        )
    ]


def decode_draft(row: dict) -> dict:
    return {**dict(row), "payload": loads_json(row["payload_json"], {})}


def get_draft(conn, doc_id: str, draft_id: str) -> dict:
    row = fetch_one(
        conn,
        "SELECT * FROM text_supplement_drafts WHERE doc_id=%s AND draft_id=%s ORDER BY revision DESC LIMIT 1",
        (doc_id, draft_id),
    )
    if not row:
        raise SupplementError("supplement_draft_not_found", 404)
    return decode_draft(row)


def receipt_for(conn, draft: dict) -> dict | None:
    receipts = events(conn, draft["draft_id"], "confirm")
    return next(
        (
            e["payload"]
            for e in reversed(receipts)
            if e["payload"]["revision"] == draft["revision"] and e["payload"]["payload_hash"] == draft["payload_hash"]
        ),
        None,
    )


def operation_display(op: dict, ir: dict) -> dict:
    """UI-only context from frozen pre-edit text; never change signed payloads."""
    blocks = {b['block_id']: b for b in ir.get('blocks') or []}
    inverse = op.get('inverse') or {}
    original = dict(blocks)
    original.update({b['block_id']: b for b in inverse.get('before_blocks') or []})
    for segment in inverse.get('restore_segments') or []:
        b = segment.get('source_block') or {}
        if b.get('block_id') and 'text' in b:
            original[b['block_id']] = b
    ranges = op.get('ranges') or []
    old = '｜'.join(r['expected_text'] for r in ranges)
    new = op.get('text') or ''
    if ranges:
        # Ranges are in logical heading order, which may differ from OCR order.
        first = min(ranges, key=lambda r: original.get(r['unit_id'], {}).get('page_order_index', 0))
        last = ranges[-1]
        before = str(original.get(first['unit_id'], {}).get('text') or '')[max(0,first['start']-12):first['start']]
        after = str(original.get(last['unit_id'], {}).get('text') or '')[last['end']:last['end']+12]
        old, new = before + old + after, before + new + after
    elif op.get('operation_kind') == 'revert':
        old = '；'.join(c.get('before_text') or '（没有）' for c in op.get('inverse_preview') or [])
        new = '；'.join(c.get('after_text') or '（删除这段）' for c in op.get('inverse_preview') or [])
    ids = [r['block_id'] for r in op.get('effective_ranges') or []]
    ids += [r['unit_id'] for r in ranges]
    ids += [b['block_id'] for b in inverse.get('after_blocks') or []]
    if op.get('operation_kind') == 'revert':
        ids += [b['block_id'] for b in blocks.values() if any(
            s.get('operation_id') == op.get('reverts_operation_id')
            or s.get('revert_operation_id') == op.get('operation_id')
            for s in b.get('text_supplement_segments') or [])]
    return {'display_change': {'before_text': old, 'after_text': new},
            'location_unit_ids': list(dict.fromkeys(k for k in ids if k in blocks))}


def state_for(
    draft: dict,
    *,
    base_matches: bool,
    active: list[dict],
    history: list[dict],
    request: dict | None,
    rejected: dict | None,
    confirmed: dict | None,
    writable: bool,
    image_available: bool = True,
    apply_enabled: bool = True,
) -> dict:
    op_id = draft["draft_id"] + ":" + str(draft["revision"])
    live = next((p for p in active if p["operation_id"] == op_id), None)
    if draft["payload"].get("operation_kind") == "revert" and any(p["operation_id"] == op_id for p in active):
        live = next(p for p in active if p["operation_id"] == op_id)
    if request and request.get("request_status") in {"queued", "running"}:
        state = "applying"
    elif any(p["operation_id"] == op_id for p in history):
        state = "active" if live else "superseded"
    elif rejected:
        state = "rejected"
    elif not base_matches:
        state = "needs_reanchor"
    elif request and request.get("request_status") in {"failed", "partial", "blocked"}:
        state = "failed"
    else:
        state = "confirmed" if confirmed else "pending"
    located = bool(draft["payload"].get("comparison_regions"))
    failure_code = (request or {}).get("failure_code") or ""
    retryable = (
        state == "failed"
        and (request or {}).get("request_status") == "failed"
        and failure_code in {"enqueue_failed", "queue_unavailable", "worker_interrupted", "lease_expired", "lease_lost"}
    )
    rejection = (rejected or {}).get("reason")
    rejection_messages = {
        "replace_file": "应换文件",
        "not_on_source": "原图上没有这段",
        "transcription_error": "抄错了，重来",
        "proxy_uncertain": "代核无法确认，已拒绝",
    }
    message = rejection_messages.get(rejection, rejection) or (
        "需要框选原图位置后确认。"
        if not located
        else (
            "原图暂不可用，请打开编辑器重试。"
            if not image_available and state == "pending"
            else (
                "补录应用暂未开放，草稿和确认记录已保留。"
                if state == "confirmed" and not apply_enabled
                else "这次没有生效，原来的内容照常可用。请查看原因。" if state == "failed" else ""
            )
        )
    )
    return {
        "ui_state": state,
        "ui_state_label": STATES[state],
        "reason_code": failure_code
        or rejection
        or (
            "page_image_or_region_required"
            if not located or not image_available
            else "structure_repair_activation_disabled" if state == "confirmed" and not apply_enabled else None
        ),
        "message": message,
        "can_edit": writable
        and draft["payload"].get("operation_kind") != "revert"
        and state in {"pending", "confirmed", "needs_reanchor", "failed"},
        "can_confirm": writable and state == "pending" and located and image_available,
        "can_apply": writable and state == "confirmed" and apply_enabled,
        "can_retry": writable and retryable and apply_enabled,
        "can_revert": writable and state == "active" and draft["payload"].get("operation_kind") != "revert",
        "read_only": not writable,
        "effective_ranges": (live or {}).get("effective_ranges", []),
        "request_id": (request or {}).get("request_id"),
        "repair_id": (request or {}).get("repair_id"),
        "failure_stage": (request or {}).get("failure_stage"),
        "confirmation": confirmed,
    }


def unavailable_listing(row: dict) -> dict:
    return {
        "items": [],
        "next_cursor": None,
        "expected_active_pair": pair(row),
        "limits": LIMITS,
        "summary": {
            "counts": empty_counts(),
            "effective_count": 0,
            "can_write": False,
            "actionable_pending_count": 0,
            "unavailable": True,
            "message": "这份资料的正文暂不可用，请检查解析记录和原文件。",
        },
    }


def account_names(conn, doc_id: str) -> dict:
    return {
        r["user_id"]: r.get("display_name") or r.get("username") or "账号记录未提供"
        for r in fetch_all(
            conn,
            "SELECT DISTINCT u.user_id,u.display_name,u.username FROM users u JOIN text_supplement_drafts d ON d.created_by=u.user_id WHERE d.doc_id=%s",
            (doc_id,),
        )
    }


def list_document(conn, row: dict, user, *, cursor: str | None = None, limit: int = 50) -> dict:
    from app.services.document_ingest_contract import unified_ingest_mode, MODE_ACTIVE

    apply_enabled = unified_ingest_mode() == MODE_ACTIVE
    from app.services.document_ir_repository_service import DocumentIrRepositoryError

    try:
        loaded = current_bundle(conn, row)
    except (SupplementError, DocumentIrRepositoryError, OSError):
        return unavailable_listing(row)
    ir = loaded["document_ir"]
    active = effective_operations(ir)
    # A superseded version still proves an operation once served. Never infer this from a failed request.
    history = list(ir.get(MANIFEST_KEY) or [])
    rows = fetch_all(
        conn, "SELECT e.* FROM text_supplement_events e WHERE doc_id=%s ORDER BY created_at,event_id", (row["doc_id"],)
    )
    all_events = [{**r, "payload": loads_json(r["payload_json"], {})} for r in rows]
    for e in all_events:
        if e["event_kind"] == "served":
            history.extend(e["payload"].get("operations") or [])
    requests = fetch_all(
        conn,
        "SELECT r.repair_id,q.* FROM document_structure_repairs r JOIN document_ingest_requests q ON q.structure_repair_id=r.repair_id WHERE r.source_document_id=%s AND r.repair_kind='text_supplement' ORDER BY q.created_at",
        (row["doc_id"],),
    )
    image_pages = {
        r["page_no"]
        for r in fetch_all(
            conn,
            "SELECT DISTINCT page_no FROM text_supplement_page_images WHERE doc_id=%s AND file_sha256=%s",
            (row["doc_id"], row["file_sha256"]),
        )
    }
    try:
        if not require_local_path(row).is_file():
            image_pages = set()
    except (OSError, ValueError):
        image_pages = set()
    names = account_names(conn, row["doc_id"])
    result = []
    for d in latest_drafts(conn, row["doc_id"]):
        de = [
            e for e in all_events if e["subject_id"] == d["draft_id"] and e["payload"].get("revision") == d["revision"]
        ]
        confirmed = next(
            (
                e["payload"]
                for e in reversed(de)
                if e["event_kind"] == "confirm" and e["payload"].get("payload_hash") == d["payload_hash"]
            ),
            None,
        )
        rejected = next((e["payload"] for e in reversed(de) if e["event_kind"] == "reject"), None)
        apply_event = next((e for e in reversed(de) if e["event_kind"] == "apply"), None)
        request = next(
            (r for r in reversed(requests) if apply_event and r["repair_id"] == apply_event["payload"]["repair_id"]),
            None,
        )
        state = state_for(
            d,
            base_matches=d["payload"]["base"] == base_identity(row, loaded),
            active=[*active, *effective_inverse_operations(ir)],
            history=history,
            request=request,
            rejected=rejected,
            confirmed=confirmed,
            writable=can_write(row, user),
            image_available=d["payload"]["page_no"] in image_pages,
            apply_enabled=apply_enabled,
        )
        result.append(
            {
                **{k: v for k, v in d.items() if k != "payload_json"},
                "created_by_name": names.get(d["created_by"], "账号记录未提供"),
                **operation_display(next((p for p in [*active, *history]
                    if p.get('operation_id') == d['draft_id'] + ':' + str(d['revision'])), d['payload']), ir),
                **state,
            }
        )
    result.sort(key=lambda d: d["draft_id"])
    counts = empty_counts()
    for d in result:
        counts[d["ui_state"]] += 1
    start = next((i + 1 for i, d in enumerate(result) if d["draft_id"] == cursor), 0) if cursor else 0
    selected = result if limit == 0 else result[start : start + min(limit, 100)]
    return {
        "items": selected,
        "next_cursor": selected[-1]["draft_id"] if start + len(selected) < len(result) else None,
        "summary": {
            "counts": counts,
            "effective_count": len(active),
            "can_write": can_write(row, user),
            "actionable_pending_count": counts["pending"] if can_write(row, user) else 0,
        },
        "limits": LIMITS,
        "expected_active_pair": pair(row),
    }


def save_draft(
    conn,
    row: dict,
    user,
    body: dict,
    *,
    draft_id: str | None = None,
    expected_revision: int | None = None,
    internal: bool = False,
) -> dict:
    loaded = current_bundle(conn, row)
    payload = copy.deepcopy(body) if internal else DraftInput.model_validate(body).model_dump()
    require_base(row, loaded, payload["base"])
    normalize_comparison_regions(payload)
    validate_operation(loaded["document_ir"], payload, inverse=internal and payload.get("operation_kind") == "revert")
    payload = narrow_correction(payload)
    check_draft_hard_limits(payload)
    if draft_id:
        old = get_draft(conn, row["doc_id"], draft_id)
        if old["revision"] != expected_revision:
            raise SupplementError("supplement_revision_changed", 409)
        view = list_document(conn, row, user, limit=0)
        current = next(d for d in view["items"] if d["draft_id"] == draft_id)
        if not current["can_edit"]:
            raise SupplementError("supplement_draft_read_only", 409)
        revision = old["revision"] + 1
    else:
        key = payload.get("import_key")
        if key:
            duplicate = fetch_one(
                conn,
                "SELECT * FROM text_supplement_drafts WHERE doc_id=%s AND import_key=%s ORDER BY revision DESC LIMIT 1",
                (row["doc_id"], key),
            )
            if duplicate:
                if loads_json(duplicate["payload_json"], {}) != payload:
                    raise SupplementError("supplement_import_key_conflict", 409)
                return {
                    **next(
                        d
                        for d in list_document(conn, row, user, limit=0)["items"]
                        if d["draft_id"] == duplicate["draft_id"]
                    ),
                    "duplicate": True,
                    "limits": LIMITS,
                }
        draft_id, revision = "tsd_" + uuid.uuid4().hex, 1
    others = [
        d["payload"]
        for d in list_document(conn, row, user, limit=0)["items"]
        if d["draft_id"] != draft_id
        and d["ui_state"] in {"pending", "confirmed"}
        and d["payload"]["base"] == payload["base"]
    ]
    validate_batch(loaded["document_ir"], [*others, payload], confirm=False)
    payload_hash, now = canonical_hash(payload), utc_now_iso()
    execute(
        conn,
        "INSERT INTO text_supplement_drafts(draft_id,revision,doc_id,payload_json,payload_hash,import_key,created_by,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            draft_id,
            revision,
            row["doc_id"],
            dumps_json(payload),
            payload_hash,
            payload.get("import_key"),
            user.user_id,
            now,
        ),
    )
    result = next(d for d in list_document(conn, row, user, limit=0)["items"] if d["draft_id"] == draft_id)
    return {**result, "limits": LIMITS}


def draft_detail(conn, row, user, draft_id):
    item = next((d for d in list_document(conn, row, user, limit=0)["items"] if d["draft_id"] == draft_id), None)
    if item is None:
        raise SupplementError("supplement_draft_not_found", 404)
    revisions = [
        decode_draft(r)
        for r in fetch_all(
            conn,
            "SELECT * FROM text_supplement_drafts WHERE doc_id=%s AND draft_id=%s ORDER BY revision DESC",
            (row["doc_id"], draft_id),
        )
    ]
    names = account_names(conn, row["doc_id"])
    return {
        **item,
        "history": events(conn, draft_id),
        "revision_history": [
            {
                **{k: v for k, v in r.items() if k != "payload_json"},
                "created_by_name": names.get(r["created_by"], "账号记录未提供"),
            }
            for r in revisions
        ],
    }


def render_page(conn, row: dict, page_no: int) -> dict:
    import fitz

    source = require_local_path(row)
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    if source_hash != str(row["file_sha256"]).removeprefix("sha256:"):
        raise SupplementError("supplement_source_file_changed", 409)
    with fitz.open(str(source)) as pdf:
        if not 1 <= page_no <= len(pdf):
            raise SupplementError("supplement_page_unavailable", 404)
        page = pdf[page_no - 1]
        spec = {
            "renderer": "pymupdf/" + fitz.VersionBind,
            "scale": 2,
            "alpha": False,
            "page_rect": list(page.rect),
            "unrotated_page_size": [page.cropbox.width, page.cropbox.height],
            "pdf_rotation": page.rotation,
        }
        png = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False).tobytes("png")
        image_hash = hashlib.sha256(png).hexdigest()
        render_id = "tsimg_" + canonical_hash([row["source_file_id"], source_hash, page_no, spec, image_hash])[7:]
        pix = fitz.Pixmap(png)
        meta = {
            "render_id": render_id,
            "sha256": image_hash,
            "source_file_sha256": source_hash,
            "width_px": pix.width,
            "height_px": pix.height,
            "pdf_rotation": page.rotation,
            "render_spec": spec,
            "bbox_space": BBOX_SPACE,
            "page_count": len(pdf),
        }
    execute(
        conn,
        "INSERT INTO text_supplement_page_images(render_id,doc_id,file_sha256,page_no,metadata_json,png_base64,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(render_id) DO NOTHING",
        (
            render_id,
            row["doc_id"],
            row["file_sha256"],
            page_no,
            dumps_json(meta),
            base64.b64encode(png).decode(),
            utc_now_iso(),
        ),
    )
    return {
        **meta,
        "url": f'/api/v1/library/documents/{row["doc_id"]}/text-supplements/page-image?render_id={render_id}',
    }


def page_image(conn, row: dict, render_id: str) -> tuple[dict, bytes]:
    image = fetch_one(
        conn, "SELECT * FROM text_supplement_page_images WHERE render_id=%s AND doc_id=%s", (render_id, row["doc_id"])
    )
    if not image:
        raise SupplementError("supplement_page_image_unavailable", 404)
    png = base64.b64decode(image["png_base64"])
    meta = loads_json(image["metadata_json"], {})
    if hashlib.sha256(png).hexdigest() != meta["sha256"]:
        raise SupplementError("supplement_page_image_corrupt", 409)
    return {**meta, "page_no": image["page_no"], "source_file_sha256": image["file_sha256"]}, png


def editor(conn, row: dict, user, page_no: int) -> dict:
    loaded = current_bundle(conn, row)
    units = units_for_page(loaded["document_ir"], page_no)
    represented = {
        str(b.get("source_item_id") or (b.get("source_ref") or {}).get("source_item_id") or "")
        for b in loaded["document_ir"].get("blocks") or []
    }
    raw = loaded.get("raw_ocr_payload") or {}
    for page in raw.get("pages") or []:
        if int(page.get("page_idx", -1)) + 1 != page_no:
            continue
        for index, item in enumerate(page.get("items") or []):
            if (
                item.get("type") not in {"header", "footer", "page_number", "page_header", "page_footer"}
                or item.get("item_id") in represented
            ):
                continue
            units.append(
                {
                    "unit_id": "raw:" + str(item.get("item_id") or index),
                    "kind": item["type"],
                    "origin": "raw_only",
                    "block_id": None,
                    "text": str((item.get("content") or {}).get("text") or item.get("text") or ""),
                    "bbox": None,
                    "coordinate_status": "unknown",
                    "source_bbox": item.get("bbox"),
                    "source_bbox_space": "legacy_unknown",
                    "text_hash": hashlib.sha256(
                        str((item.get("content") or {}).get("text") or item.get("text") or "").encode()
                    ).hexdigest(),
                    "block_hash": canonical_hash(item),
                    "page_order_index": int(
                        item.get("page_order_index") if item.get("page_order_index") is not None else index
                    ),
                    "body_order_index": None,
                    "editable": False,
                    "anchor_allowed": False,
                }
            )
    units.sort(key=lambda u: (u["page_order_index"], u["unit_id"]))
    try:
        image = render_page(conn, row, page_no)
        image_error = None
    except (OSError, RuntimeError, ValueError) as exc:
        image, image_error = None, str(exc)
    if image:
        # Rendering checks the file SHA; dimensions/rotation are from that exact PDF.
        original_units = {u["unit_id"]: u for u in units_for_page(loaded["document_ir"], page_no, page_image=image)}
        units = [original_units.get(u["unit_id"], u) for u in units]
    listing = list_document(conn, row, user, limit=0)
    return {
        **base_identity(row, loaded),
        "page_no": page_no,
        "page_count": (image or {}).get("page_count")
        or len(raw.get("pages") or [])
        or max([int(b.get("page_no") or 1) for b in loaded["document_ir"].get("blocks") or []], default=1),
        "units": units,
        "page_image": image,
        "page_image_error": image_error,
        "drafts": [d for d in listing["items"] if d["payload"]["page_no"] == page_no],
        "summary": listing["summary"],
        "limits": LIMITS,
        "expected_active_pair": pair(row),
    }


def confirm(conn, row: dict, user, draft_id: str, body: dict, *, proxy: dict | None = None) -> dict:
    draft = get_draft(conn, row["doc_id"], draft_id)
    if draft["revision"] != body["expected_revision"] or draft["payload_hash"] != body["payload_hash"]:
        raise SupplementError("supplement_revision_changed", 409)
    previous = receipt_for(conn, draft)
    if previous:
        if previous["render_id"] != body["render_id"] or previous["page_image_sha256"] != body["image_sha256"]:
            raise SupplementError("supplement_confirmation_image_changed", 409)
        return previous
    loaded = current_bundle(conn, row)
    require_base(row, loaded, draft["payload"]["base"])
    rejected = [e for e in events(conn, draft_id, "reject") if e["payload"].get("revision") == draft["revision"]]
    if rejected:
        raise SupplementError("supplement_draft_rejected", 409)
    validate_operation(
        loaded["document_ir"], draft["payload"], confirm=True, inverse=draft["payload"]["operation_kind"] == "revert"
    )
    confirmed_items = [
        d
        for d in list_document(conn, row, user, limit=0)["items"]
        if d["draft_id"] != draft_id and d["ui_state"] == "confirmed"
    ]
    simulation = [
        {
            **d["payload"],
            "operation_id": d["draft_id"] + ":" + str(d["revision"]),
            "draft_id": d["draft_id"],
            "revision": d["revision"],
            "confirmation_receipt": d["confirmation"],
        }
        for d in confirmed_items
    ]
    simulation.append(
        {
            **draft["payload"],
            "operation_id": draft_id + ":" + str(draft["revision"]),
            "draft_id": draft_id,
            "revision": draft["revision"],
            "confirmation_receipt": {"schema_version": CONFIRMATION_SCHEMA},
        }
    )
    validate_batch(loaded["document_ir"], simulation)
    apply_operations(loaded["document_ir"], simulation)
    image, _ = page_image(conn, row, body["render_id"])
    if (
        image["sha256"] != body["image_sha256"]
        or image["page_no"] != draft["payload"]["page_no"]
        or image["source_file_sha256"] != row["file_sha256"]
    ):
        raise SupplementError("supplement_confirmation_image_changed", 409)
    # Confirm against current bytes as well; a stale cached render cannot attest a changed PDF.
    if hashlib.sha256(require_local_path(row).read_bytes()).hexdigest() != str(row["file_sha256"]).removeprefix(
        "sha256:"
    ):
        raise SupplementError("supplement_source_file_changed", 409)
    receipt = {
        "schema_version": CONFIRMATION_SCHEMA,
        "draft_id": draft_id,
        "revision": draft["revision"],
        "payload_hash": draft["payload_hash"],
        "base": draft["payload"]["base"],
        "page_no": image["page_no"],
        "comparison_regions": draft["payload"]["comparison_regions"],
        "bbox_space": BBOX_SPACE,
        "render_id": image["render_id"],
        "page_image_sha256": image["sha256"],
        "render_spec": image["render_spec"],
        "confirmed_at": utc_now_iso(),
        "decision": "confirm_revert" if draft["payload"]["operation_kind"] == "revert" else "confirm",
        **(proxy or {"confirmer_type": "human", "confirmed_by": actor_snapshot(conn, user.user_id)}),
    }
    receipt["receipt_hash"] = canonical_hash(receipt)
    audit(conn, "confirm", draft_id, row["doc_id"], receipt, user.user_id)
    return receipt


def authorize_proxy(conn, user, items: list[dict]) -> dict:
    if not items:
        raise SupplementError("supplement_authorization_items_required")
    frozen = []
    for item in items:
        row = document(conn, item["doc_id"], user, write=True, lock=True)
        draft = get_draft(conn, row["doc_id"], item["draft_id"])
        if draft["revision"] != item["revision"] or draft["payload_hash"] != item["payload_hash"]:
            raise SupplementError("supplement_revision_changed", 409)
        require_base(row, current_bundle(conn, row), draft["payload"]["base"])
        frozen.append(
            {
                "doc_id": row["doc_id"],
                "draft_id": draft["draft_id"],
                "revision": draft["revision"],
                "payload_hash": draft["payload_hash"],
            }
        )
    if len({x["draft_id"] for x in frozen}) != len(frozen):
        raise SupplementError("supplement_authorization_duplicate")
    now = datetime.now(timezone.utc)
    auth = {
        "authorization_id": "tsa_" + uuid.uuid4().hex,
        "purpose": "claude_proxy",
        "items": frozen,
        "items_hash": canonical_hash(frozen),
        "authorized_by_user_id": user.user_id,
        "account_snapshot": actor_snapshot(conn, user.user_id),
        "authorized_at": now.isoformat(),
        "expires_at": (now + timedelta(hours=24)).isoformat(),
    }
    audit(conn, "authorize_proxy", auth["authorization_id"], None, auth, user.user_id)
    return auth


def proxy_authorization(conn, authorization_id: str, *, for_apply: bool = False) -> tuple[dict, Any]:
    records = events(conn, authorization_id)
    auth = next((e["payload"] for e in records if e["event_kind"] == "authorize_proxy"), None)
    if not auth or (not for_apply and any(e["event_kind"] == "revoke_proxy" for e in records)):
        raise SupplementError("supplement_proxy_not_authorized", 403)
    if not for_apply and datetime.fromisoformat(auth["expires_at"]) <= datetime.now(timezone.utc):
        raise SupplementError("supplement_proxy_authorization_expired", 409)
    actor = actor_snapshot(conn, auth["authorized_by_user_id"])
    if actor["role"] != "admin":
        raise SupplementError("supplement_proxy_not_authorized", 403)
    return auth, CurrentUser(
        user_id=actor["user_id"],
        role=actor["role"],
        display_name=actor.get("display_name") or actor["username"],
        auth_method="server_proxy",
    )


def create_review_package(conn, authorization_id: str, *, executed_by: str) -> dict:
    """Trusted server command only. No public route accepts a proxy confirmer."""
    auth, user = proxy_authorization(conn, authorization_id)
    items = []
    for item in auth["items"]:
        row = document(conn, item["doc_id"], user, write=True, lock=True)
        d = get_draft(conn, row["doc_id"], item["draft_id"])
        if (d["revision"], d["payload_hash"]) != (item["revision"], item["payload_hash"]):
            raise SupplementError("supplement_revision_changed", 409)
        require_base(row, current_bundle(conn, row), d["payload"]["base"])
        image = render_page(conn, row, d["payload"]["page_no"])
        _, png = page_image(conn, row, image["render_id"])
        items.append(
            {**item, "payload": d["payload"], "page_image": image, "png_base64": base64.b64encode(png).decode()}
        )
    run = {
        "review_run_id": "tsreview_" + uuid.uuid4().hex,
        "authorization_id": authorization_id,
        "items": items,
        "executed_by": executed_by,
    }
    run["package_hash"] = canonical_hash(run)
    # Image bytes live in immutable image assets; keep only their binding in the audit.
    audit(
        conn,
        "review_package",
        run["review_run_id"],
        None,
        {**run, "items": [{k: v for k, v in x.items() if k != "png_base64"} for x in items]},
        user.user_id,
    )
    return run


def confirm_proxy(
    conn, authorization_id: str, review_run_id: str, results: list[dict], *, report_sha256: str, executed_by: str
) -> list[dict]:
    if not re.fullmatch(r"[0-9a-f]{64}", report_sha256) or not executed_by:
        raise SupplementError("supplement_proxy_report_required")
    auth, user = proxy_authorization(conn, authorization_id, for_apply=True)
    records = events(conn, review_run_id, "review_package")
    run = records[0]["payload"] if records else None
    if not run or run["authorization_id"] != authorization_id or run["executed_by"] != executed_by:
        raise SupplementError("supplement_proxy_review_changed", 409)
    output = []
    for result in results:
        item = next((x for x in run["items"] if x["draft_id"] == result.get("draft_id")), None)
        if (
            not item
            or any(result.get(k) != item[k] for k in ("revision", "payload_hash"))
            or result.get("page_image_sha256") != item["page_image"]["sha256"]
            or result.get("page_no") != item["payload"]["page_no"]
            or result.get("comparison_regions") != item["payload"]["comparison_regions"]
        ):
            raise SupplementError("supplement_proxy_review_changed", 409)
        row = document(conn, item["doc_id"], user, write=True, lock=True)
        d = get_draft(conn, row["doc_id"], item["draft_id"])
        if (d["revision"], d["payload_hash"]) != (item["revision"], item["payload_hash"]):
            raise SupplementError("supplement_revision_changed", 409)
        expected_decision = "confirm_revert" if d["payload"]["operation_kind"] == "revert" else "confirm"
        if result.get("decision") in {"confirm", "confirm_revert"} and result["decision"] != expected_decision:
            raise SupplementError("supplement_proxy_decision_invalid")
        prior = receipt_for(conn, d)
        if (
            prior
            and prior.get("confirmer_type") == "human"
            and result.get("decision") not in {"confirm", "confirm_revert"}
        ):
            raise SupplementError("supplement_human_confirmation_protected", 409)
        if prior and result.get("decision") in {"confirm", "confirm_revert"}:
            if prior.get("confirmer_type") == "claude_proxy" and prior.get("authorization_id") != authorization_id:
                raise SupplementError("supplement_proxy_review_changed", 409)
            if (
                prior["revision"] != item["revision"]
                or prior["payload_hash"] != item["payload_hash"]
                or prior["page_image_sha256"] != result["page_image_sha256"]
            ):
                raise SupplementError("supplement_proxy_review_changed", 409)
            output.append(prior)
            continue
        proxy_authorization(conn, authorization_id)
        require_base(row, current_bundle(conn, row), d["payload"]["base"])
        if result.get("decision") == "pending":
            output.append({"draft_id": d["draft_id"], "ui_state": "pending"})
            continue
        if result.get("decision") == "reject":
            audit(
                conn,
                "reject",
                d["draft_id"],
                row["doc_id"],
                {"revision": d["revision"], "reason": result.get("reason") or "proxy_uncertain"},
                user.user_id,
            )
            output.append({"draft_id": d["draft_id"], "ui_state": "rejected"})
            continue
        if result.get("decision") not in {"confirm", "confirm_revert"}:
            raise SupplementError("supplement_proxy_decision_invalid")
        proof = {
            "confirmer_type": "claude_proxy",
            "proxy_name": "Claude",
            "authorization_id": authorization_id,
            "authorized_by_user_id": auth["authorized_by_user_id"],
            "account_snapshot": auth["account_snapshot"],
            "authorized_at": auth["authorized_at"],
            "review_run_id": review_run_id,
            "report_sha256": report_sha256,
            "executed_by": executed_by,
        }
        receipt = confirm(
            conn,
            row,
            user,
            d["draft_id"],
            {
                "expected_revision": item["revision"],
                "payload_hash": item["payload_hash"],
                "render_id": item["page_image"]["render_id"],
                "image_sha256": result["page_image_sha256"],
            },
            proxy=proof,
        )
        output.append(receipt)
    audit(
        conn,
        "proxy_report",
        review_run_id,
        None,
        {"report_sha256": report_sha256, "results": results, "executed_by": executed_by},
        user.user_id,
    )
    return output


def apply_confirmed(conn, row: dict, user, items: list[dict], expected_active_pair: dict, idempotency_key: str) -> dict:
    from app.services import document_ingest_contract as contract

    if contract.unified_ingest_mode() != contract.MODE_ACTIVE:
        raise SupplementError("structure_repair_activation_disabled", 409)
    existing = events(conn, row["doc_id"] + ":" + idempotency_key, "apply_batch")
    signature = canonical_hash({"items": items, "expected_active_pair": expected_active_pair})
    if existing:
        if existing[0]["payload"]["signature"] != signature:
            raise SupplementError("supplement_idempotency_conflict", 409)
        return batch_reply(conn, row, user, existing[0]["payload"])
    require_pair(row, expected_active_pair)
    if not items or len({x["draft_id"] for x in items}) != len(items):
        raise SupplementError("supplement_apply_items_invalid")
    loaded = current_bundle(conn, row)
    states = {d["draft_id"]: d for d in list_document(conn, row, user, limit=0)["items"]}
    operations = []
    for item in items:
        d = get_draft(conn, row["doc_id"], item["draft_id"])
        if not states.get(d["draft_id"], {}).get("can_apply"):
            raise SupplementError("supplement_draft_not_applicable", 409)
        receipt = receipt_for(conn, d)
        if d["revision"] != item["revision"] or not receipt:
            raise SupplementError("supplement_confirmation_required", 409)
        require_base(row, loaded, d["payload"]["base"])
        image, _ = page_image(conn, row, receipt["render_id"])
        source_bbox = source_bbox_from_page_image(d["payload"]["comparison_regions"][0]["bbox"], image)
        operations.append(
            {
                **d["payload"],
                "source_bbox": source_bbox,
                "source_page_size": image["render_spec"]["unrotated_page_size"],
                "operation_id": d["draft_id"] + ":" + str(d["revision"]),
                "draft_id": d["draft_id"],
                "revision": d["revision"],
                "payload_hash": d["payload_hash"],
                "confirmation_receipt": receipt,
            }
        )
    if hashlib.sha256(require_local_path(row).read_bytes()).hexdigest() != str(row["file_sha256"]).removeprefix(
        "sha256:"
    ):
        raise SupplementError("supplement_source_file_changed", 409)
    # Build once before enqueue to reject overlap/inverse/limits without changing visible state.
    apply_operations(loaded["document_ir"], operations)
    repair_id = "dsr_" + uuid.uuid4().hex
    repair_hash = canonical_hash(operations)
    execute(
        conn,
        "INSERT INTO document_structure_repairs(repair_id,source_document_id,source_file_id,source_file_sha256,base_parse_run_id,base_document_ir_hash,raw_artifact_hash,source_item_id,source_blocks_json,candidate_hash,repair_kind,repair_payload_json,source_span_receipts_json,repair_hash,created_by,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'text_supplement',%s,%s,%s,%s,%s)",
        (
            repair_id,
            row["doc_id"],
            row["source_file_id"],
            row["file_sha256"],
            row["active_parse_run_id"],
            loaded["document_ir"]["ir_hash"],
            loaded.get("raw_artifact_hash") or "",
            repair_id,
            "[]",
            repair_hash,
            dumps_json({"operations": operations, "expected_active_pair": expected_active_pair}),
            dumps_json([p["confirmation_receipt"] for p in operations]),
            repair_hash,
            user.user_id,
            utc_now_iso(),
        ),
    )
    result = {"repair_id": repair_id, "signature": signature, "ui_state": "applying"}
    for p in operations:
        audit(
            conn,
            "apply",
            p["draft_id"],
            row["doc_id"],
            {"revision": p["revision"], "repair_id": repair_id},
            user.user_id,
        )
    audit(conn, "apply_batch", row["doc_id"] + ":" + idempotency_key, row["doc_id"], result, user.user_id)
    from app.services.kb_service import enqueue_canonical_ingest, IngestEnqueueError
    from app.services.document_ingest_request_service import IngestRequestConflict

    try:
        queued = enqueue_canonical_ingest(
            conn,
            doc_id=row["doc_id"],
            operation_kind=contract.OPERATION_STRUCTURE_REPAIR,
            created_by=user.user_id,
            structure_repair_id=repair_id,
            job_action="text-supplement",
        )
        result["request_id"] = queued.get("request_id")
    except IngestRequestConflict as exc:
        raise SupplementError("document_ingest_in_progress", 409) from exc
    except IngestEnqueueError:
        result["ui_state"] = "failed"
    return batch_reply(conn, row, user, result)


def batch_reply(conn, row, user, result):
    current = document(conn, row["doc_id"], user)
    listing = list_document(conn, current, user, limit=0)
    items = [d for d in listing["items"] if d.get("repair_id") == result["repair_id"]]
    counts = empty_counts()
    for item in items:
        counts[item["ui_state"]] += 1
    state = next(
        (
            key
            for key in (
                "applying",
                "failed",
                "needs_reanchor",
                "active",
                "superseded",
                "confirmed",
                "pending",
                "rejected",
            )
            if counts[key]
        ),
        result.get("ui_state") or "applying",
    )
    return {
        **result,
        "ui_state": state,
        "ui_state_label": STATES[state],
        "counts": counts,
        "request_id": next((i.get("request_id") for i in items if i.get("request_id")), result.get("request_id")),
    }


def build_text_repair(conn, row: dict, base_ir: dict, repair: dict, payload: dict) -> dict:
    """Worker-side authority check. No imported JSON can manufacture this repair."""
    doc = document(conn, row["doc_id"], worker_user(conn, repair["created_by"]), write=True, lock=True)
    require_pair(doc, payload["expected_active_pair"])
    operations = payload["operations"]
    if canonical_hash(operations) != repair["repair_hash"]:
        raise SupplementError("supplement_repair_hash_invalid", 409)
    for op in operations:
        d = get_draft(conn, row["doc_id"], op["draft_id"])
        if (
            d["revision"] != op["revision"]
            or d["payload_hash"] != op["payload_hash"]
            or receipt_for(conn, d) != op["confirmation_receipt"]
        ):
            raise SupplementError("supplement_confirmation_changed", 409)
        image, _ = page_image(conn, doc, op["confirmation_receipt"]["render_id"])
        if image["sha256"] != op["confirmation_receipt"]["page_image_sha256"]:
            raise SupplementError("supplement_confirmation_image_changed", 409)
        if (op.get("source_bbox") != source_bbox_from_page_image(op["comparison_regions"][0]["bbox"], image)
                or op.get("source_page_size") != image["render_spec"]["unrotated_page_size"]):
            raise SupplementError("supplement_source_position_changed", 409)
    from app.services.document_mineru_ir_service import _pdf_text_geometry
    from app.parsing.text_layer_audit import _unmappable_text_layer_pages

    source_path = require_local_path(row)
    expected_sha256 = str(repair["source_file_sha256"]).removeprefix("sha256:")
    if hashlib.sha256(source_path.read_bytes()).hexdigest() != expected_sha256:
        raise SupplementError("supplement_source_file_changed", 409)
    geometry = _pdf_text_geometry(source_path)
    for page in _unmappable_text_layer_pages(source_path, set(geometry)):
        geometry[page]["text_layer_unmappable"] = True
    result = apply_operations(base_ir, operations, pdf_geometry=geometry)
    return result


def revert_draft(conn, row: dict, user, draft_id: str, operation_id: str, expected_active_pair: dict) -> dict:
    require_pair(row, expected_active_pair)
    loaded = current_bundle(conn, row)
    ir = loaded["document_ir"]
    original = next(
        (p for p in effective_operations(ir) if p["operation_id"] == operation_id and p["draft_id"] == draft_id), None
    )
    if not original or not original.get("inverse"):
        raise SupplementError("supplement_inverse_conflict", 409, dependencies=[])
    inverse = original["inverse"]
    current = {b["block_id"]: b for b in ir.get("blocks") or []}
    if inverse.get("mode") == "segments" and not inverse.get("restore_segments"):
        removed_ids = {
            b["block_id"]
            for b in ir.get("blocks") or []
            if b.get("text_supplement_segments")
            and all(s.get("operation_id") == operation_id for s in b["text_supplement_segments"])
        }
    else:
        removed_ids = {b["block_id"] for b in inverse.get("after_blocks") or []} - {
            b["block_id"] for b in inverse.get("before_blocks") or []
        }
    dependencies = [
        p["operation_id"]
        for p in effective_operations(ir)
        if p["operation_id"] != operation_id
        and (
            ((p.get("anchor") or {}).get("anchor_unit_id") in removed_ids)
            or ((p.get("anchor") or {}).get("next_unit_id") in removed_ids)
            or any(r["unit_id"] in removed_ids for r in p.get("ranges") or [])
        )
    ]
    if dependencies:
        raise SupplementError("supplement_inverse_conflict", 409, dependencies=dependencies)

    if inverse.get("mode") == "segments":
        require_segment_inverse(ir, operation_id, inverse)
        found = "".join(
            s["text"]
            for b in ir.get("blocks") or []
            for s in b.get("text_supplement_segments") or []
            if s.get("operation_id") == operation_id
        )
        if found != inverse["expected_text"]:
            raise SupplementError(
                "supplement_inverse_conflict",
                409,
                dependencies=[p["operation_id"] for p in effective_operations(ir) if p["operation_id"] != operation_id],
            )
        if any(
            not (s.get("source_block") or {}).get("source_ref")
            and not s.get("confirmation_receipt")
            and not s.get("receipt_hash")
            for s in inverse["restore_segments"]
        ):
            raise SupplementError("supplement_inverse_old_source_unavailable", 409)
    else:
        for after in inverse["after_blocks"]:
            if after["block_id"] not in current or inverse_block_hash(current[after["block_id"]]) != inverse_block_hash(
                after
            ):
                raise SupplementError(
                    "supplement_inverse_conflict",
                    409,
                    dependencies=[
                        s.get("operation_id")
                        for s in current.get(after["block_id"], {}).get("text_supplement_segments") or []
                        if s.get("operation_id") != operation_id
                    ],
                )
        if any(not b.get("source_ref") for b in inverse["before_blocks"]):
            raise SupplementError("supplement_inverse_old_source_unavailable", 409)
    payload = {
        "base": base_identity(row, loaded),
        "page_no": original["page_no"],
        "operation_kind": "revert",
        "text": "",
        "comparison_regions": original["comparison_regions"],
        "bbox_space": BBOX_SPACE,
        "small_scope_ack": False,
        "ranges": [],
        "anchor": None,
        "reverts_operation_id": operation_id,
        "inverse": inverse,
        "original_render_id": original["confirmation_receipt"]["render_id"],
        "draft_source_note": "撤销这处：将恢复旧识别内容，可能包含原错字。",
    }
    preview_ir = apply_operations(ir, [{**payload, "operation_id": "inverse-preview"}])
    before = {b["block_id"]: b for b in ir.get("blocks") or []}
    after = {b["block_id"]: b for b in preview_ir.get("blocks") or []}
    payload["inverse_preview"] = [
        {"before_text": before.get(k, {}).get("text", ""), "after_text": after.get(k, {}).get("text", "")}
        for k in sorted(before.keys() | after.keys())
        if before.get(k, {}).get("text", "") != after.get(k, {}).get("text", "")
    ]
    return save_draft(conn, row, user, payload, internal=True)


def trace(conn, row: dict, page_no: int, parse_run_id: str, projection_id: str) -> dict:
    projection = fetch_one(
        conn,
        "SELECT projection_id,activated_at FROM document_retrieval_projections WHERE source_document_id=%s AND parse_run_id=%s AND projection_id=%s",
        (row["doc_id"], parse_run_id, projection_id),
    )
    if not projection:
        raise SupplementError("supplement_version_not_found", 404)
    touched = fetch_one(conn, "SELECT draft_id FROM text_supplement_drafts WHERE doc_id=%s LIMIT 1", (row["doc_id"],))
    if not touched:
        return {"parse_run_id": parse_run_id, "projection_id": projection_id, "page_no": page_no, "items": []}
    ir = load_document_ir(conn, parse_run_id)["document_ir"]
    live = effective_operations(ir)
    names = account_names(conn, row["doc_id"])
    served = fetch_all(
        conn,
        "SELECT payload_json,created_at FROM text_supplement_events WHERE doc_id=%s AND event_kind='served' ORDER BY created_at",
        (row["doc_id"],),
    )
    items = []
    for op in live:
        if page_no and op["page_no"] != page_no:
            continue
        ranges = []
        for b in ir.get("blocks") or []:
            cursor = 0
            for s in b.get("text_supplement_segments") or []:
                end = cursor + len(s["text"])
                if s.get("operation_id") == op["operation_id"]:
                    ranges.append({"block_id": b["block_id"], "start": cursor, "end": end})
                cursor = end
        draft = (
            fetch_one(
                conn,
                "SELECT created_by,created_at FROM text_supplement_drafts WHERE draft_id=%s AND revision=%s",
                (op["draft_id"], op["revision"]),
            )
            or {}
        )
        first_served = next(
            (
                e["created_at"]
                for e in served
                if any(
                    p["operation_id"] == op["operation_id"]
                    for p in loads_json(e["payload_json"], {}).get("operations") or []
                )
            ),
            None,
        )
        items.append(
            {
                **op,
                **operation_display(op, ir),
                "drafted_by": names.get(draft.get("created_by"), "账号记录未提供"),
                "drafted_at": draft.get("created_at"),
                "activated_at": first_served or projection.get("activated_at"),
                "effective_ranges": ranges,
                "snapshot_url": f'/api/v1/library/documents/{row["doc_id"]}/text-supplements/page-image?render_id={op["confirmation_receipt"]["render_id"]}',
            }
        )
    return {"parse_run_id": parse_run_id, "projection_id": projection_id, "page_no": page_no, "items": items}


def all_library(conn, user, *, ui_states: list[str], only_mine: bool, q: str, cursor: str | None, limit: int) -> dict:
    if user.role != "admin":
        raise SupplementError("supplement_permission_denied", 403)
    if any(s not in STATES for s in ui_states):
        raise SupplementError("supplement_ui_state_invalid")
    docs = fetch_all(
        conn,
        "SELECT DISTINCT d.doc_id,d.source_file_id,f.original_name FROM kb_documents d JOIN files f ON f.file_id=d.source_file_id JOIN text_supplement_drafts t ON t.doc_id=d.doc_id WHERE (%s=FALSE OR d.owner_user_id=%s) AND f.original_name ILIKE %s ORDER BY d.doc_id",
        (only_mine, user.user_id, "%" + q + "%"),
    )
    counts = empty_counts()
    groups = []
    actionable = 0
    matching = 0
    for d in docs:
        try:
            row = document(conn, d["doc_id"], user)
        except SupplementError as exc:
            if exc.status == 404:
                continue
            raise
        listing = list_document(conn, row, user, limit=0)
        for state, n in listing["summary"]["counts"].items():
            counts[state] += n
        actionable += listing["summary"]["actionable_pending_count"]
        filtered = [x for x in listing["items"] if not ui_states or x["ui_state"] in ui_states]
        if not filtered and not listing["summary"].get("unavailable"):
            continue
        matching += sum(n for s, n in listing["summary"]["counts"].items() if not ui_states or s in ui_states)
        groups.append(
            {
                "doc_id": d["doc_id"],
                "file_id": d["source_file_id"],
                "title": d["original_name"],
                "unavailable": listing["summary"].get("unavailable", False),
                "message": listing["summary"].get("message"),
                "counts": listing["summary"]["counts"],
                "items": filtered[:50],
                "next_item_cursor": filtered[49]["draft_id"] if len(filtered) > 50 else listing["next_cursor"],
                "can_write": can_write(row, user),
                "read_only": not can_write(row, user),
            }
        )
    selected = [g for g in groups if not cursor or g["doc_id"] > cursor][: min(limit, 100)]
    return {
        "groups": selected,
        "counts_by_state": counts,
        "matching_count": matching,
        "actionable_pending_count": actionable,
        "next_cursor": (
            selected[-1]["doc_id"] if selected and any(g["doc_id"] > selected[-1]["doc_id"] for g in groups) else None
        ),
    }


def version_manifest(ir: dict) -> list[dict]:
    result = [
        {
            "change_id": p["operation_id"],
            "change_kind": "text_supplement",
            "page_no": p["page_no"],
            "text": "".join(
                s["text"]
                for b in ir.get("blocks") or []
                for s in b.get("text_supplement_segments") or []
                if s.get("operation_id") == p["operation_id"]
            ),
            "operation_kind": p["operation_kind"],
            "display_change": operation_display(p, ir)['display_change'],
            "confirmation": p["confirmation_receipt"],
        }
        for p in effective_operations(ir)
    ]
    for change in result:
        context = change['display_change']
        change['text'] = (context['before_text'] + ' → ' + context['after_text']
                          if context['before_text'] else context['after_text'])
    for key, id_key, kind in (("tables", "table_id", "table_repair"), ("figures", "figure_id", "figure_repair")):
        for item in ir.get(key) or []:
            if item.get("repair_id"):
                caption = item.get("caption") or []
                text = "；".join(str(x) for x in caption) if isinstance(caption, list) else str(caption)
                if not text:
                    text = (
                        f'{item.get("row_count", "?")} 行 × {item.get("column_count", "?")} 列'
                        if kind == "table_repair"
                        else "流程图节点和连线修订"
                    )
                result.append(
                    {
                        "change_id": item["repair_id"],
                        "change_kind": kind,
                        "unit_id": item[id_key],
                        "page_no": item.get("page_no"),
                        "repair_hash": item.get("repair_hash"),
                        "text": text,
                    }
                )
    return sorted(result, key=lambda x: x["change_id"])


_ROLLBACK_RETRIEVAL_UNAVAILABLE_REASON = "这个版本的检索数据已清理，不能退回。"
_ROLLBACK_RETRIEVAL_UNAVAILABLE_CODES = {"three_way_mismatch", "rollback_target_unavailable"}


def body_versions(conn, row: dict, user) -> dict:
    rows = fetch_all(
        conn,
        """SELECT p.*,r.structure_repair_id,r.created_by AS parse_actor,
        r.created_at AS parse_created_at,r.artifact_paths_json,r.ocr_quality_json,s.repair_kind,
        q.operation_kind AS activation_operation,q.created_by AS activation_actor,
        q.expected_old_active_parse_run_id,q.expected_old_active_retrieval_projection_id
        FROM document_retrieval_projections p JOIN document_parse_runs r ON r.parse_run_id=p.parse_run_id
        LEFT JOIN document_structure_repairs s ON s.repair_id=r.structure_repair_id
        LEFT JOIN LATERAL (SELECT q0.* FROM document_ingest_requests q0
            WHERE q0.source_document_id=p.source_document_id AND q0.target_projection_id=p.projection_id
            ORDER BY q0.created_at DESC LIMIT 1) q ON TRUE
        WHERE p.source_document_id=%s AND (p.activated_at IS NOT NULL OR p.status='active')
          AND p.status IN ('active','superseded','verified') ORDER BY p.created_at DESC,p.projection_id""",
        (row["doc_id"],),
    )
    rollback_projection_ids = [
        v["projection_id"]
        for v in rows
        if v.get("status") in {"superseded", "verified"}
        and {"parse_run_id": v["parse_run_id"], "projection_id": v["projection_id"]} != pair(row)
    ]
    retained_projection_ids = {
        v["projection_id"]
        for v in fetch_all(
            conn,
            "SELECT DISTINCT projection_id FROM retrieval_chunks "
            "WHERE source_scope='kb' AND doc_id=%s AND projection_id=ANY(%s)",
            (row["doc_id"], rollback_projection_ids),
        )
    } if rollback_projection_ids else set()
    earliest_by_parse = {}
    for version in rows:
        key = version["parse_run_id"]
        if key not in earliest_by_parse or version["created_at"] < earliest_by_parse[key]["created_at"]:
            earliest_by_parse[key] = version
    first_parse = min((v.get("parse_created_at") or v["created_at"] for v in rows), default="")
    result = []
    for v in rows:
        target = {"parse_run_id": v["parse_run_id"], "projection_id": v["projection_id"]}
        blocked = None
        manifest = []
        ops = []
        try:
            loaded = load_document_ir(conn, v["parse_run_id"])
            ir = loaded["document_ir"]
            manifest = version_manifest(ir)
            ops = ir.get(MANIFEST_KEY) or []
        except (ValueError, OSError, RuntimeError):
            blocked = "历史正文产物不可用，不能证明完整回退影响。"
            ir = {}
            loaded = {}
        if v.get("status") not in {"active", "superseded", "verified"}:
            blocked = "历史索引不可用。"
        if v["projection_id"] in rollback_projection_ids and v["projection_id"] not in retained_projection_ids:
            blocked = _ROLLBACK_RETRIEVAL_UNAVAILABLE_REASON
        if target != pair(row) and (v.get("ocr_quality_json") or {}).get("outcome") == UNRELIABLE:
            blocked = REPLACE_SOURCE_MESSAGE
        base_parse = loaded.get("manifest", {}).get("base_parse_run_id")
        projection_rebuild = (
            v.get("activation_operation") == "projection_repair"
            or earliest_by_parse[v["parse_run_id"]]["projection_id"] != v["projection_id"]
        )
        kind = (
            "projection_rebuild"
            if projection_rebuild
            else {"text_supplement": "text_supplement", "table": "table_repair", "figure_graph": "figure_repair"}.get(
                v.get("repair_kind")
            )
            or (
                "reparse"
                if v.get("activation_operation") == "reparse"
                or (v.get("parse_created_at") or v["created_at"]) != first_parse
                else "initial_parse"
            )
        )
        parent = {
            "parse_run_id": v.get("expected_old_active_parse_run_id"),
            "projection_id": v.get("expected_old_active_retrieval_projection_id"),
        }
        repair_ids = [m["change_id"] for m in manifest if m["change_kind"] != "text_supplement"]
        repair_records = (
            {
                r["repair_id"]: r
                for r in fetch_all(
                    conn,
                    "SELECT repair_id,created_by,created_at FROM document_structure_repairs WHERE repair_id=ANY(%s)",
                    (repair_ids,),
                )
            }
            if repair_ids
            else {}
        )
        for change in manifest:
            if change["change_kind"] != "text_supplement":
                record = repair_records.get(change["change_id"])
                change["confirmation_type"] = "human" if record else "unknown"
                change["confirmed_by"] = actor_name(conn, (record or {}).get("created_by"))
                change["confirmed_at"] = (record or {}).get("created_at")
        actor = v.get("activation_actor") or (None if projection_rebuild else v.get("parse_actor"))
        result.append(
            {
                "body_version_id": v["projection_id"],
                **target,
                "ir_hash": ir.get("ir_hash"),
                "parent_pair": parent if all(parent.values()) else None,
                "current": target == pair(row),
                "created_at": v["created_at"],
                "activated_at": v.get("activated_at"),
                "change_kind": kind,
                "actor": actor_name(conn, actor),
                "confirmation_summary": [
                    p["confirmation_receipt"] for p in ops if p.get("base", {}).get("base_parse_run_id") == base_parse
                ],
                "delta_operations": [{**p, **operation_display(p, ir)} for p in ops if p.get("base", {}).get("base_parse_run_id") == base_parse],
                "effective_supplements": [{**p, **operation_display(p, ir)} for p in effective_operations(ir)],
                "repair_manifest": manifest,
                "delta_repairs": (
                    [m for m in manifest if m["change_id"] == v.get("structure_repair_id")]
                    if not projection_rebuild
                    else []
                ),
                "can_rollback": can_write(row, user) and target != pair(row) and not blocked,
                "blocked_reason": blocked,
            }
        )
    return {
        "versions": result,
        "activation_events": [
            {**e["payload"], "actor": actor_name(conn, e["payload"].get("actor"))}
            for e in events(conn, row["doc_id"], "rollback")
        ],
    }


def rollback_preview(conn, row: dict, user, target_pair: dict, expected_active_pair: dict) -> dict:
    require_pair(row, expected_active_pair)
    versions = body_versions(conn, row, user)["versions"]
    current = next((v for v in versions if v["current"]), None)
    target = next(
        (
            v
            for v in versions
            if {"parse_run_id": v["parse_run_id"], "projection_id": v["projection_id"]} == target_pair
        ),
        None,
    )
    if not current or not target or not target["can_rollback"] or current["blocked_reason"]:
        blocked_reason = (target or {}).get("blocked_reason") or "不能精确退回该版本。"
        raise SupplementError(
            "supplement_rollback_unavailable",
            409,
            blocked_reason=blocked_reason,
            message=blocked_reason,
        )
    left = {x["change_id"]: x for x in current["repair_manifest"]}
    right = {x["change_id"]: x for x in target["repair_manifest"]}
    from app.services import document_retrieval_projection_repository_service as projection_repo
    from app.services import document_structure_annotation_repository_service as annotation_repo
    from app.services.canonical_ingest_service import CanonicalIngestError, _verify_three_way_v3

    projection_row = fetch_one(
        conn,
        "SELECT * FROM document_retrieval_projections WHERE source_document_id=%s AND parse_run_id=%s AND projection_id=%s",
        (row["doc_id"], target_pair["parse_run_id"], target_pair["projection_id"]),
    )
    annotation_row = fetch_one(
        conn,
        "SELECT * FROM document_structure_annotations WHERE annotation_id=%s AND status='verified'",
        ((projection_row or {}).get("structure_annotation_id"),),
    )
    if not projection_row or not annotation_row:
        raise SupplementError("supplement_rollback_unavailable", 409, blocked_reason="历史索引或章节产物不完整。")
    try:
        annotation = annotation_repo.load_structure_annotation(dict(annotation_row))
        projection = projection_repo.load_retrieval_projection(dict(projection_row), structure_annotation=annotation)
        _verify_three_way_v3(
            conn,
            doc_id=row["doc_id"],
            parse_run_id=target_pair["parse_run_id"],
            projection=projection,
            write_token=projection_row["write_token"],
            require_verified_local=True,
        )
    except CanonicalIngestError as exc:
        if exc.code not in _ROLLBACK_RETRIEVAL_UNAVAILABLE_CODES:
            raise
        raise SupplementError(
            "supplement_rollback_unavailable",
            409,
            blocked_reason=_ROLLBACK_RETRIEVAL_UNAVAILABLE_REASON,
            message=_ROLLBACK_RETRIEVAL_UNAVAILABLE_REASON,
        ) from exc
    except (ValueError, OSError, RuntimeError) as exc:
        raise SupplementError(
            "supplement_rollback_unavailable", 409, blocked_reason="历史索引不可用，不能精确回退。"
        ) from exc
    preview = {
        "target_pair": target_pair,
        "expected_active_pair": expected_active_pair,
        "removed_changes": [left[k] for k in sorted(left) if k not in right or left[k] != right[k]],
        "restored_changes": [right[k] for k in sorted(right) if k not in left or left[k] != right[k]],
        "retained_count": sum(left[k] == right[k] for k in left.keys() & right.keys()),
        "body_unchanged": current["ir_hash"] == target["ir_hash"],
        "can_rollback": True,
        "blocked_reason": None,
    }
    preview["preview_hash"] = canonical_hash(preview)
    return preview


def rollback(conn, row: dict, user, body: dict) -> dict:
    if not body["reason"].strip():
        raise SupplementError("supplement_rollback_reason_required")
    preview = rollback_preview(conn, row, user, body["target_pair"], body["expected_active_pair"])
    if preview["preview_hash"] != body["preview_hash"]:
        raise SupplementError("supplement_rollback_preview_changed", 409)
    from app.services.canonical_ingest_service import rollback_active_projection_pair, CanonicalIngestError

    try:
        result = rollback_active_projection_pair(
            conn,
            doc_id=row["doc_id"],
            target_parse_run_id=body["target_pair"]["parse_run_id"],
            target_projection_id=body["target_pair"]["projection_id"],
            expected_current_active_parse_run_id=body["expected_active_pair"]["parse_run_id"],
            expected_current_active_projection_id=body["expected_active_pair"]["projection_id"],
            actor=user.user_id,
        )
    except CanonicalIngestError as exc:
        blocked_reason = (
            _ROLLBACK_RETRIEVAL_UNAVAILABLE_REASON
            if exc.code in _ROLLBACK_RETRIEVAL_UNAVAILABLE_CODES
            else exc.detail if exc.code == "ocr_quality_rejected" else str(exc)
        )
        raise SupplementError(
            "supplement_rollback_unavailable",
            409,
            blocked_reason=blocked_reason,
            message=blocked_reason,
        ) from exc
    audit(
        conn,
        "rollback",
        row["doc_id"],
        row["doc_id"],
        {
            "change_kind": "rollback",
            "from_pair": body["expected_active_pair"],
            "to_pair": body["target_pair"],
            "reason": body["reason"],
            "actor": user.user_id,
            "time": utc_now_iso(),
            "preview": preview,
        },
        user.user_id,
    )
    return result


def retry(conn, row: dict, user, draft_id: str) -> dict:
    from app.services.document_ingest_contract import unified_ingest_mode, MODE_ACTIVE

    if unified_ingest_mode() != MODE_ACTIVE:
        raise SupplementError("structure_repair_activation_disabled", 409)
    listing = list_document(conn, row, user, limit=0)
    item = next((x for x in listing["items"] if x["draft_id"] == draft_id), None)
    if not item or not item["can_retry"]:
        raise SupplementError("supplement_retry_blocked", 409)
    from app.services.kb_service import enqueue_canonical_ingest, IngestEnqueueError

    try:
        result = enqueue_canonical_ingest(
            conn,
            doc_id=row["doc_id"],
            operation_kind="structure_repair",
            created_by=user.user_id,
            structure_repair_id=item["repair_id"],
            job_action="text-supplement-retry",
        )
    except IngestEnqueueError:
        return batch_reply(conn, row, user, {"ui_state": "failed", "repair_id": item["repair_id"]})
    return batch_reply(conn, row, user, {**result, "ui_state": "applying", "repair_id": item["repair_id"]})


def reparse_preflight(conn, row: dict, intent: str) -> dict:
    if intent not in {"library_reprocess", "mineru_rebuild", "kb_reparse"}:
        raise SupplementError("supplement_reparse_intent_invalid")
    active_ir = current_bundle(conn, row)["document_ir"] if row.get("active_parse_run_id") else {}
    effective = effective_operations(active_ir)
    page_repairs = dict(active_ir.get("page_repair_manifest") or {})
    for block in active_ir.get("blocks", []):
        proof = (block.get("source_ref") or {}).get("page_text_repair")
        if proof and str(block["page_no"]) not in page_repairs:
            page_repairs[str(block["page_no"])] = proof
    info = {
        "doc_id": row["doc_id"],
        "file_id": row["source_file_id"],
        "title": row.get("original_name") or row.get("title"),
        "expected_active_pair": pair(row),
        "intent": intent,
        "effective_count": len(effective),
        "effective_manifest_hash": canonical_hash(effective),
        "source_file_sha256": row.get("file_sha256"),
        "requires_confirmation": bool(effective or page_repairs),
    }
    if page_repairs:
        info["reviewed_page_count"] = len(page_repairs)
        info["reviewed_pages_sha256"] = canonical_hash(page_repairs)
    info["ack_hash"] = canonical_hash(info)
    warnings = []
    if effective:
        warnings.append(f"{len(effective)}处正文补录")
    if page_repairs:
        warnings.append(f"{len(page_repairs)}页已核对的正文或表图")
    info["message"] = (
        f"这份文件有{'及'.join(warnings)}。本次重新解析不会自动带入，请确认后重新定位并核对。" if warnings else ""
    )
    return info


def guard_reparse(
    conn,
    doc_id: str,
    *,
    intent: str,
    ack: dict | None,
    expected_active_pair: dict | None,
    actor_user_id: str | None = None,
) -> dict | None:
    row = fetch_one(
        conn,
        """SELECT d.*, f.file_sha256, f.original_name,
                  f.owner_user_id AS file_owner_user_id, f.visibility_scope AS file_visibility_scope
             FROM kb_documents d JOIN files f ON f.file_id=d.source_file_id
            WHERE d.doc_id=%s FOR UPDATE OF d""",
        (doc_id,),
    )
    if not row or not row.get("active_parse_run_id"):
        return None
    touched = fetch_one(conn, """
        SELECT draft_id AS evidence_id FROM text_supplement_drafts WHERE doc_id=%s
        UNION ALL
        SELECT repair_id AS evidence_id FROM document_structure_repairs
        WHERE source_document_id=%s AND repair_kind='page_text'
        LIMIT 1
        """, (doc_id, doc_id))
    if not touched:
        return None
    info = reparse_preflight(conn, row, intent)
    if not info["requires_confirmation"]:
        return None
    if (
        not ack
        or ack.get("acknowledged") is not True
        or ack.get("ack_hash") != info["ack_hash"]
        or expected_active_pair != pair(row)
    ):
        raise SupplementError(
            "text_supplement_reparse_confirmation_required",
            409,
            **info,
            preflight_url=f"/api/v1/library/documents/{doc_id}/reparse-preflight",
        )
    actor = worker_user(conn, actor_user_id or "")
    if not _has_write_permission({**row, "visibility_scope": row["file_visibility_scope"]}, actor):
        raise SupplementError("supplement_permission_denied", 403)
    return {
        "ack_hash": info["ack_hash"],
        "intent": intent,
        "expected_active_pair": expected_active_pair,
        "actor_user_id": actor.user_id,
    }


def guard_activation(conn, request: dict, new_parse_run_id: str) -> None:
    if request.get("operation_kind") == "structure_repair" and request.get("structure_repair_id"):
        repair = fetch_one(
            conn,
            "SELECT repair_kind,created_by FROM document_structure_repairs WHERE repair_id=%s",
            (request["structure_repair_id"],),
        )
        if (repair or {}).get("repair_kind") == "text_supplement":
            document(conn, request["source_document_id"], worker_user(conn, repair["created_by"]), write=True, lock=True)
        return
    if request.get("operation_kind") not in {"ensure", "reparse", "migration"} or new_parse_run_id == request.get(
        "expected_old_active_parse_run_id"
    ):
        return
    saved = events(conn, request["request_id"], "reparse_ack")
    proof = saved[0]["payload"] if saved else None
    guard_reparse(
        conn,
        request["source_document_id"],
        intent=(proof or {}).get("intent") or "kb_reparse",
        ack={"acknowledged": True, "ack_hash": proof["ack_hash"]} if proof else None,
        expected_active_pair=(proof or {}).get("expected_active_pair"),
        actor_user_id=(proof or {}).get("actor_user_id"),
    )


def release_blockers(conn, doc_ids: list) -> list[dict]:
    ids = sorted({str(x) for x in doc_ids if x})
    if not ids:
        return []
    rows = fetch_all(
        conn,
        "SELECT d.doc_id,d.source_file_id,d.active_parse_run_id,f.original_name FROM kb_documents d JOIN files f ON f.file_id=d.source_file_id WHERE d.doc_id=ANY(%s) FOR SHARE OF d",
        (ids,),
    )
    blocked = []
    for row in rows:
        if not row.get("active_parse_run_id"):
            continue
        ir = load_document_ir(conn, row["active_parse_run_id"])["document_ir"]
        count = len(effective_operations(ir))
        if count:
            blocked.append(
                {
                    "doc_id": row["doc_id"],
                    "file_id": row["source_file_id"],
                    "title": row["original_name"],
                    "effective_count": count,
                }
            )
    return blocked


def reorder(conn, row: dict, user, items: list[dict]) -> dict:
    if len(items) < 2 or len({i["draft_id"] for i in items}) != len(items):
        raise SupplementError("supplement_reorder_invalid")
    listing = list_document(conn, row, user, limit=0)
    by_id = {d["draft_id"]: d for d in listing["items"]}
    selected = [by_id.get(i["draft_id"]) for i in items]
    if any(not d or not d["can_edit"] or d["revision"] != i["revision"] for i, d in zip(items, selected)):
        raise SupplementError("supplement_revision_changed", 409)

    def gap(d):
        a = d["payload"].get("anchor") or {}
        return (
            d["payload"]["page_no"],
            a.get("relation"),
            a.get("anchor_unit_id"),
            a.get("next_unit_id"),
            a.get("offset"),
        )

    first = selected[0]
    if not first["payload"].get("anchor") or any(gap(d) != gap(first) for d in selected):
        raise SupplementError("supplement_reorder_invalid")
    group = [d for d in listing["items"] if d["can_edit"] and gap(d) == gap(first)]
    if {d["draft_id"] for d in group} != {d["draft_id"] for d in selected}:
        raise SupplementError("supplement_reorder_group_changed", 409)
    loaded = current_bundle(conn, row)
    payloads = []
    for index, d in enumerate(selected):
        require_base(row, loaded, d["payload"]["base"])
        p = copy.deepcopy(d["payload"])
        p["anchor"]["sequence"] = index
        payloads.append(p)
    validate_batch(loaded["document_ir"], payloads, confirm=False)
    output = []
    for d, p in zip(selected, payloads):
        revision = d["revision"] + 1
        h = canonical_hash(p)
        execute(
            conn,
            "INSERT INTO text_supplement_drafts(draft_id,revision,doc_id,payload_json,payload_hash,import_key,created_by,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                d["draft_id"],
                revision,
                row["doc_id"],
                dumps_json(p),
                h,
                p.get("import_key"),
                user.user_id,
                utc_now_iso(),
            ),
        )
        output.append({"draft_id": d["draft_id"], "revision": revision, "ui_state": "pending"})
    return {"items": output}


def verify_served_body_sources(conn, candidates: list[dict], *, touched_doc_ids: set[str]) -> None:
    """Revalidate served positions using server-owned IR, projection and ledger.

    Discovery is by document ledger, never by a marker in an untrusted chunk.
    Nothing from the internal proof is attached to the returned candidates.
    Gateway ACL/current-version checks still run before and after this replay.
    """
    from app.services.document_ir_repository_service import load_document_ir_view
    from app.services.document_retrieval_projection_repository_service import load_retrieval_projection

    versions = {}
    for candidate in candidates:
        ref = loads_json(candidate.get("source_ref"), {}) if isinstance(candidate.get("source_ref"), str) else candidate.get("source_ref") or {}
        if not (ref.get("unit_kind") == "block" or candidate.get("source_type") in {"paragraph", "heading"}
                or candidate.get("source_unit_type") in {"paragraph", "heading"}):
            continue
        doc_id = candidate.get("doc_id")
        if doc_id not in touched_doc_ids:
            continue
        exact = candidate.get("exact_evidence_scope") or {}
        parse = exact.get("active_parse_run_id") or exact.get("parse_run_id") or candidate.get("parse_run_id")
        projection_id = exact.get("active_projection_id") or exact.get("projection_id") or candidate.get("projection_id")
        key = (doc_id, parse, projection_id)
        if key not in versions:
            loaded = load_document_ir_view(conn, parse, shared=True)
            record = fetch_one(conn, "SELECT * FROM document_retrieval_projections WHERE projection_id=%s", (projection_id,))
            if (loaded.get("source_document_id") != doc_id or loaded.get("parse_run_id") != parse
                    or not record or record.get("source_document_id") != doc_id or record.get("parse_run_id") != parse):
                raise SupplementError("supplement_evidence_version_invalid", 409)
            ir = loaded["document_ir"]
            projection = load_retrieval_projection(record, document_ir=ir)
            # Compare frozen confirmations against the actual ledger, rather
            # than accepting a self-consistent hash embedded in an IR artifact.
            for block in ir.get("blocks") or []:
                if block.get("text_supplement_segments"):
                    validate_segmented_source(block, ir)
            for op in effective_operations(ir):
                receipt = op.get("confirmation_receipt") or {}
                draft_row = fetch_one(conn, """SELECT payload_hash FROM text_supplement_drafts
                    WHERE doc_id=%s AND draft_id=%s AND revision=%s""", (doc_id, op["draft_id"], op["revision"]))
                confirmed = fetch_all(conn, """SELECT payload_json FROM text_supplement_events
                    WHERE doc_id=%s AND subject_id=%s AND event_kind='confirm'""", (doc_id, op["draft_id"]))
                if (not draft_row or draft_row["payload_hash"] != receipt.get("payload_hash")
                        or not any(loads_json(e["payload_json"], {}) == receipt for e in confirmed)):
                    raise SupplementError("supplement_evidence_confirmation_invalid", 409)
            versions[key] = {c["chunk_id"]: c for c in projection["chunks"]}
        chunk = versions[key].get(candidate.get("chunk_id") or candidate.get("kb_chunk_id"))
        if (not chunk or ref != chunk["source_ref"]
                or any(candidate.get(k) != chunk.get(k) for k in ("source_unit_id", "page_no", "paragraph_id", "evidence_text_hash"))
                or str(candidate.get("evidence_text") or candidate.get("text") or "") != chunk["evidence_text"]
                or candidate.get("parse_run_id", parse) != parse
                or candidate.get("projection_id", projection_id) != projection_id):
            raise SupplementError("supplement_evidence_position_invalid", 409)
