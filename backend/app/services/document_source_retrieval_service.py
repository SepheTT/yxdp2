from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from pathlib import Path
from typing import Any

from app.retrieval.pg_fts import replace_retrieval_chunks_by_run
from app.retrieval.vector_qdrant import delete_qdrant_by_run, upsert_document_source_semantic_chunks
from app.retrieval.pg_fts import get_retrieval_chunks_table
from app.core.database import fetch_one


SOURCE_SCOPE = "document_source"
SOURCE_PROJECTION_SCHEMA = "document_source_retrieval/v1"
DEFAULT_WORKBENCH_ROOT = Path(__file__).resolve().parents[3] / "storage" / "document-distillation-workbench"
_MAX_CHUNK_CHARS = 1100
_EXCLUDED_BLOCK_ROLES = {"header", "footer", "bibliography", "reference", "metadata", "publication_metadata"}


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _stable_chunk_id(run_id: str, source_identity: dict[str, Any], text: str) -> str:
    digest = hashlib.sha256(
        _canonical_json([run_id, source_identity, _sha256(text)]).encode("utf-8")
    ).hexdigest()[:40]
    return f"docsrc_{digest}"


def _compact(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _sentence_windows(text: str, *, max_chars: int = _MAX_CHUNK_CHARS) -> list[str]:
    normalized = _compact(text)
    if not normalized:
        return []
    if len(normalized) <= max_chars:
        return [normalized]
    fragments = [
        part.strip()
        for part in re.split(r"(?<=[。！？；!?;])\s*|(?<=\.)\s+", normalized)
        if part.strip()
    ]
    windows: list[str] = []
    current = ""
    for fragment in fragments:
        if len(fragment) > max_chars:
            if current:
                windows.append(current)
                current = ""
            windows.extend(
                fragment[offset : offset + max_chars]
                for offset in range(0, len(fragment), max_chars)
            )
            continue
        candidate = f"{current} {fragment}".strip() if current else fragment
        if len(candidate) <= max_chars:
            current = candidate
        else:
            windows.append(current)
            current = fragment
    if current:
        windows.append(current)
    return windows


def _source_chunk(
    *,
    run_id: str,
    document_id: str,
    file_id: str,
    title: str,
    page_no: Any,
    paragraph_id: str,
    text: str,
    source_identity: dict[str, Any],
) -> dict[str, Any]:
    return {
        "chunk_id": _stable_chunk_id(run_id, source_identity, text),
        "source_scope": SOURCE_SCOPE,
        "run_id": run_id,
        "doc_id": document_id or None,
        "file_id": file_id or None,
        "doc_title": title,
        "doc_version": run_id,
        "page_no": int(page_no) if page_no not in {None, ""} else None,
        "paragraph_id": paragraph_id,
        "text": text,
        "lifecycle_status": "active",
        "is_searchable": True,
    }


def _render_table_row(
    table: dict[str, Any],
    row: dict[str, Any],
    cells_by_id: dict[str, dict[str, Any]],
) -> str:
    captions = [_compact(value) for value in table.get("caption") or [] if _compact(value)]
    footnotes = [_compact(value) for value in table.get("footnote") or [] if _compact(value)]
    cells: list[str] = []
    for cell_id in row.get("cell_ids") or []:
        cell = cells_by_id.get(str(cell_id))
        if not cell:
            continue
        value = _compact(cell.get("text"))
        if not value:
            continue
        headers = [_compact(header) for header in cell.get("header_path_json") or [] if _compact(header)]
        label = " > ".join(dict.fromkeys(headers))
        cells.append(f"{label}: {value}" if label and value not in headers else value)
    pieces = []
    if captions:
        pieces.append("表题：" + "；".join(captions))
    pieces.append("表格行：" + "；".join(cells or [_compact(row.get("text"))]))
    if footnotes:
        pieces.append("表注：" + "；".join(footnotes))
    return "\n".join(piece for piece in pieces if piece and not piece.endswith("："))


def build_document_source_chunks(
    document_ir: dict[str, Any],
    *,
    run_id: str,
    document_id: str = "",
    file_id: str = "",
) -> list[dict[str, Any]]:
    """Project Document IR into bounded, table-aware, run-scoped retrieval chunks."""
    run_key = str(run_id or "").strip()
    if not run_key:
        raise ValueError("document_source_run_id_required")
    title = _compact(document_ir.get("source_title")) or "未命名文档"
    chunks: list[dict[str, Any]] = []
    for block in document_ir.get("blocks") or []:
        block_id = str(block.get("block_id") or "").strip()
        role = str(block.get("role_hint") or block.get("source_role") or "").strip().lower()
        text = str(block.get("text") or "").strip()
        if not block_id or not text or role in _EXCLUDED_BLOCK_ROLES:
            continue
        for index, window in enumerate(_sentence_windows(text), start=1):
            identity = {"kind": "block", "block_id": block_id, "window": index}
            chunks.append(
                _source_chunk(
                    run_id=run_key,
                    document_id=document_id,
                    file_id=file_id,
                    title=title,
                    page_no=block.get("page_no"),
                    paragraph_id=f"block:{block_id}:window:{index}",
                    text=window,
                    source_identity=identity,
                )
            )

    tables_by_id = {
        str(table.get("table_id") or ""): table
        for table in document_ir.get("tables") or []
        if str(table.get("table_id") or "")
    }
    cells_by_id = {
        str(cell.get("cell_id") or ""): cell
        for cell in document_ir.get("table_cells") or []
        if str(cell.get("cell_id") or "")
    }
    for row in document_ir.get("table_rows") or []:
        table_id = str(row.get("table_id") or "").strip()
        row_id = str(row.get("row_id") or "").strip()
        table = tables_by_id.get(table_id)
        if not table or not row_id:
            continue
        rendered = _render_table_row(table, row, cells_by_id)
        if not rendered:
            continue
        structure_status = str(table.get("structure_status") or "unknown")
        text = f"表格结构状态：{structure_status}\n{rendered}"
        chunks.append(
            _source_chunk(
                run_id=run_key,
                document_id=document_id,
                file_id=file_id,
                title=title,
                page_no=row.get("page_no") or table.get("page_no"),
                paragraph_id=f"table:{table_id}:row:{row_id}",
                text=text,
                source_identity={"kind": "table_row", "table_id": table_id, "row_id": row_id},
            )
        )
    return chunks


def _atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, path)


def index_document_source_run(
    document_ir: dict[str, Any],
    *,
    run_id: str,
    document_id: str = "",
    file_id: str = "",
    parse_run_id: str = "",
    document_ir_hash: str = "",
    run_dir: Path | None = None,
) -> dict[str, Any]:
    chunks = build_document_source_chunks(
        document_ir,
        run_id=run_id,
        document_id=document_id,
        file_id=file_id,
    )
    pg_count = replace_retrieval_chunks_by_run(chunks, run_id=run_id)
    if pg_count != len(chunks):
        raise RuntimeError(f"document source PG index incomplete: {pg_count}/{len(chunks)}")
    delete_qdrant_by_run(run_id)
    semantic = upsert_document_source_semantic_chunks(chunks)
    mode = "hybrid" if semantic.get("semantic_ready") else "lexical_only"
    receipt = {
        "schema_version": SOURCE_PROJECTION_SCHEMA,
        "run_id": str(run_id),
        "source_run_id": str(run_id),
        "document_id": str(document_id or ""),
        "parse_run_id": str(parse_run_id or document_ir.get("parse_run_id") or ""),
        "document_ir_hash": str(document_ir_hash or document_ir.get("ir_hash") or ""),
        "chunk_count": len(chunks),
        "content_hash": _sha256(
            [{"chunk_id": chunk["chunk_id"], "text": chunk["text"]} for chunk in chunks]
        ),
        "retrieval_mode": mode,
        "embedding_status": semantic.get("embedding_status"),
        "semantic_ready": bool(semantic.get("semantic_ready")),
    }
    if run_dir is not None:
        _atomic_write_json(Path(run_dir) / "document_source_index_receipt.json", receipt)
    return receipt


def retry_document_source_index(
    conn: Any,
    *,
    run_dir: Path,
    document_id: str,
    source_run_id: str,
    parse_run_id: str,
    document_ir_hash: str,
) -> dict[str, Any]:
    """Strictly rebuild retrieval from the immutable, identity-bound IR only."""
    root = Path(run_dir)
    manifest_path = root / "source_manifest.json"
    ir_path = root / "document_ir.json"
    if not manifest_path.is_file() or not ir_path.is_file():
        raise ValueError("source_reparse_required")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        document_ir = json.loads(ir_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError("source_reparse_required") from exc
    governance = manifest.get("document_governance") if isinstance(manifest.get("document_governance"), dict) else {}
    identity = {
        "document_id": str(governance.get("document_id") or manifest.get("document_id") or ""),
        "source_run_id": str(manifest.get("run_id") or root.name),
        "parse_run_id": str(manifest.get("parse_run_id") or document_ir.get("parse_run_id") or ""),
        "document_ir_hash": str(manifest.get("document_ir_hash") or document_ir.get("ir_hash") or ""),
    }
    expected = {
        "document_id": str(document_id),
        "source_run_id": str(source_run_id),
        "parse_run_id": str(parse_run_id),
        "document_ir_hash": str(document_ir_hash),
    }
    if identity != expected or str(document_ir.get("ir_hash") or "") != str(document_ir_hash):
        raise ValueError("source_reparse_required")
    parse_row = fetch_one(
        conn,
        """SELECT parse_run_id FROM document_parse_runs
           WHERE parse_run_id=%s AND distillation_run_id=%s
             AND document_id=%s AND document_ir_hash=%s AND parse_status='success'""",
        (parse_run_id, source_run_id, document_id, document_ir_hash),
    )
    if not parse_row:
        raise ValueError("source_reparse_required")

    receipt_path = root / "document_source_index_receipt.json"
    receipt: dict[str, Any] = {}
    if receipt_path.is_file():
        try:
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            receipt = {}
    table_name = get_retrieval_chunks_table()
    chunk_count = int(
        (
            fetch_one(
                conn,
                f"""SELECT COUNT(*) AS n FROM {table_name}
                    WHERE run_id=%s AND source_scope='document_source'
                      AND is_searchable IS TRUE""",
                (source_run_id,),
            )
            or {}
        ).get("n")
        or 0
    )
    receipt_identity = {key: str(receipt.get(key) or "") for key in expected}
    if (
        receipt.get("retrieval_mode") in {"hybrid", "lexical_only"}
        and receipt_identity == expected
        and chunk_count > 0
        and int(receipt.get("chunk_count") or 0) == chunk_count
    ):
        return {**receipt, "reused": True}
    rebuilt = index_document_source_run(
        document_ir,
        run_id=source_run_id,
        document_id=document_id,
        file_id=str(manifest.get("source_file_id") or ""),
        parse_run_id=parse_run_id,
        document_ir_hash=document_ir_hash,
        run_dir=root,
    )
    return {**rebuilt, "reused": False}


def ensure_document_source_index(run_dir: Path) -> dict[str, Any]:
    """Idempotently index an exact run, deriving IR from its own old source packet when needed."""
    root = Path(run_dir)
    receipt_path = root / "document_source_index_receipt.json"
    if receipt_path.is_file():
        try:
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            receipt = {}
        if receipt.get("retrieval_mode") in {"hybrid", "lexical_only"}:
            return receipt
    ir_path = root / "document_ir.json"
    manifest_path = root / "source_manifest.json"
    if not manifest_path.is_file():
        return {
            "schema_version": SOURCE_PROJECTION_SCHEMA,
            "run_id": root.name,
            "retrieval_mode": "unavailable",
            "embedding_status": "document_ir_missing",
            "semantic_ready": False,
        }
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if ir_path.is_file():
        document_ir = json.loads(ir_path.read_text(encoding="utf-8"))
    else:
        source_packet_path = root / "source_packet.json"
        if not source_packet_path.is_file():
            return {
                "schema_version": SOURCE_PROJECTION_SCHEMA,
                "run_id": root.name,
                "retrieval_mode": "unavailable",
                "embedding_status": "document_ir_missing",
                "semantic_ready": False,
            }
        from app.services.document_distillation_ir_service import build_document_ir

        source_packet = json.loads(source_packet_path.read_text(encoding="utf-8"))
        document_ir = build_document_ir(manifest=manifest, source_packet=source_packet)
        _atomic_write_json(ir_path, document_ir)
    return index_document_source_run(
        document_ir,
        run_id=root.name,
        document_id=str(manifest.get("document_id") or ""),
        file_id=str(manifest.get("source_file_id") or ""),
        run_dir=root,
    )


def ensure_document_source_indexes(
    run_ids: list[str],
    *,
    workbench_root: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Best-effort exact-run backfill for Default Agent source retrieval."""
    root = Path(workbench_root or DEFAULT_WORKBENCH_ROOT).resolve()
    receipts: dict[str, dict[str, Any]] = {}
    for raw_run_id in dict.fromkeys(run_ids):
        run_id = str(raw_run_id or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", run_id):
            continue
        run_dir = (root / run_id).resolve()
        try:
            run_dir.relative_to(root)
        except ValueError:
            continue
        if not run_dir.is_dir():
            receipts[run_id] = {
                "schema_version": SOURCE_PROJECTION_SCHEMA,
                "run_id": run_id,
                "retrieval_mode": "unavailable",
                "embedding_status": "run_artifacts_missing",
                "semantic_ready": False,
            }
            continue
        try:
            receipts[run_id] = ensure_document_source_index(run_dir)
        except Exception as exc:  # noqa: BLE001 - one bad historical run must not hide the other tiers
            receipts[run_id] = {
                "schema_version": SOURCE_PROJECTION_SCHEMA,
                "run_id": run_id,
                "retrieval_mode": "unavailable",
                "embedding_status": type(exc).__name__,
                "semantic_ready": False,
            }
    return receipts
