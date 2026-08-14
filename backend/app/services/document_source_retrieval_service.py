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
from app.core.database import fetch_all, fetch_one


SOURCE_SCOPE = "document_source"
SOURCE_PROJECTION_SCHEMA = "document_source_retrieval/v1"
DEFAULT_WORKBENCH_ROOT = Path(__file__).resolve().parents[3] / "storage" / "document-distillation-workbench"
DEFAULT_SOURCE_CHUNK_PAGE_SIZE = 20
MAX_SOURCE_CHUNK_PAGE_SIZE = 100
MAX_SOURCE_CHUNK_QUERY_CHARS = 200
_MAX_CHUNK_CHARS = 1100
_EXCLUDED_BLOCK_ROLES = {"header", "footer", "bibliography", "reference", "metadata", "publication_metadata"}
_VISUAL_BLOCK_KINDS = {"figure", "image", "chart", "flowchart", "diagram"}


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


def _header_label(header: Any) -> str:
    """Read one header-path entry as text.

    `assign_table_header_paths` stores each entry as an object carrying the
    header's own identity (`axis`/`cell_id`/`row_index`/`column_index`) next to
    its `text`. Only the text belongs in retrieval content; passing the whole
    object to `_compact` would stringify the dict itself. Plain strings are
    still accepted so historical rows keep rendering.
    """
    if isinstance(header, dict):
        return _compact(header.get("text"))
    return _compact(header)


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
        headers = [text for text in map(_header_label, cell.get("header_path_json") or []) if text]
        label = " > ".join(dict.fromkeys(headers))
        # Only a label that repeats the value verbatim is noise ("药物: 药物").
        # A multi-level path whose last level equals the value still carries the
        # levels above it, so it stays.
        cells.append(value if label == value else (f"{label}: {value}" if label else value))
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
        block_kind = str(block.get("block_kind") or "").strip().lower()
        text = str(block.get("text") or "").strip()
        if not block_id or not text or role in _EXCLUDED_BLOCK_ROLES or block_kind in _VISUAL_BLOCK_KINDS:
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


def _like_pattern(value: str) -> str:
    """Turn a user string into a literal ILIKE pattern.

    The text is a parameter, never SQL, so the only thing left to neutralise is
    the pattern language itself: an unescaped `%` or `_` would silently widen the
    filter instead of matching the characters the user typed.
    """
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def read_current_source_chunks(
    conn: Any,
    *,
    document_id: str,
    source_run_id: str | None,
    parse_run_id: str,
    source_file_id: str,
    source_document_id: str | None = None,
    offset: int = 0,
    limit: int = DEFAULT_SOURCE_CHUNK_PAGE_SIZE,
    q: str = "",
    page_no: int | None = None,
) -> dict[str, Any]:
    """Read one page of a document's *current* source-run chunks. Read-only.

    The caller must have resolved the identity from the database
    (`resolve_current_source_run`); nothing here is ever taken from the client.
    Every row is bound to that exact run, scope and source file at once, so an
    older run whose chunks are still indexed cannot leak into the page.

    `retrieval_chunks` carries no ordinal, and the ids inside `paragraph_id` are
    content hashes — sorting on them alone scrambles a page. Reading order comes
    from the parse run that produced the chunks (`document_blocks` /
    `document_tables`.`order_index`), with the identifiers only as a tiebreak so
    the order stays total and stable.

    Inside one unit the ordinal is likewise never parsed out of a hash: a block's
    windows are numbered in `paragraph_id`, but a table row carries `drow_<hash>`,
    whose real position only exists in `document_table_cells`.`row_index`, so the
    rows of one table are ordered by that column.

    `q` narrows that same page by a literal substring of the chunk text. It is a
    filter over the already-resolved current source, not a retrieval channel: no
    vectors, no model, no writes. `source_total` therefore always describes the
    unfiltered current source, and only that number decides whether the index is
    missing — a query that simply matches nothing is an empty result, not a
    broken document.

    `page_no` narrows the same read to one printed page of the source, so the
    caller can keep a side-by-side viewer and this list on the same page. It
    composes with `q`, `offset` and `limit` as one filtered result set:
    `matched_total`/`total` describe that filtered set, while `source_total`
    keeps describing the unfiltered document. A chunk whose page is unknown
    (`page_no IS NULL`) matches no page filter — it cannot be attributed to a
    page, so it stays out of every page view rather than being shown on the
    wrong one, and remains reachable through an unfiltered read or a search.
    """
    run_id = str(source_run_id or "").strip()
    parse_id = str(parse_run_id or "").strip()
    file_id = str(source_file_id or "").strip()
    canonical_doc_id = str(source_document_id or "").strip()
    if (not run_id and not canonical_doc_id) or not parse_id or not file_id:
        raise ValueError("document_source_index_unavailable")
    page_size = max(1, min(int(limit), MAX_SOURCE_CHUNK_PAGE_SIZE))
    start = max(0, int(offset))
    query_text = str(q or "").strip()
    table_name = get_retrieval_chunks_table()
    if canonical_doc_id:
        identity_sql = "c.run_id=%s AND c.source_scope='kb' AND c.doc_id=%s AND c.file_id=%s"
        identity = (parse_id, canonical_doc_id, file_id)
        identity_scope = "kb"
    else:
        identity_sql = "c.run_id=%s AND c.source_scope='document_source' AND c.file_id=%s"
        identity = (run_id, file_id)
        identity_scope = SOURCE_SCOPE

    def _count(where_extra: str, params: tuple) -> int:
        return int(
            (
                fetch_one(
                    conn,
                    f"""SELECT COUNT(*) AS n FROM {table_name} c
                        WHERE {identity_sql}
                          AND c.is_searchable IS TRUE
                          AND c.lifecycle_status='active'{where_extra}""",
                    params,
                )
                or {}
            ).get("n")
            or 0
        )

    source_total = _count("", identity)
    if source_total <= 0:
        # Fail closed: an empty page here is indistinguishable from "this
        # document has no readable 原文", which is exactly the wrong thing to
        # show. The index has to be rebuilt instead.
        raise ValueError("document_source_index_unavailable")

    # One filter clause and one parameter tuple, shared by the count and the
    # page, so the two can never describe different result sets.
    clauses: list[str] = []
    params: list[Any] = []
    if query_text:
        clauses.append(" AND c.chunk_text ILIKE %s ESCAPE '\\'")
        params.append(_like_pattern(query_text))
    page_filter = None if page_no is None else int(page_no)
    if page_filter is not None:
        clauses.append(" AND c.page_no=%s")
        params.append(page_filter)
    text_filter = "".join(clauses)
    filter_params: tuple = tuple(params)
    matched_total = source_total if not text_filter else _count(text_filter, identity + filter_params)

    rows = fetch_all(
        conn,
                f"""WITH ordered AS (
              SELECT c.chunk_id,
                     c.page_no,
                     c.paragraph_id,
                     c.chunk_text,
                     CASE split_part(c.paragraph_id,':',1) WHEN 'block' THEN 0 ELSE 1 END AS kind_rank,
                     COALESCE(b.order_index,t.order_index) AS order_index,
                     COALESCE(
                       CASE WHEN split_part(c.paragraph_id,':',3)='window'
                             AND split_part(c.paragraph_id,':',4) ~ '^[0-9]+$'
                            THEN split_part(c.paragraph_id,':',4)::int END,
                       r.row_index
                     ) AS unit_index
              FROM {table_name} c
              LEFT JOIN document_blocks b
                ON b.parse_run_id=%s
               AND split_part(c.paragraph_id,':',1)='block'
               AND b.block_id=split_part(c.paragraph_id,':',2)
              LEFT JOIN document_tables t
                ON t.parse_run_id=%s
               AND split_part(c.paragraph_id,':',1)='table'
               AND t.table_id=split_part(c.paragraph_id,':',2)
              LEFT JOIN (
                SELECT table_id,row_id,MIN(row_index) AS row_index
                  FROM document_table_cells
                 WHERE parse_run_id=%s
                 GROUP BY table_id,row_id
              ) r
                ON split_part(c.paragraph_id,':',1)='table'
               AND split_part(c.paragraph_id,':',3)='row'
               AND r.table_id=split_part(c.paragraph_id,':',2)
               AND r.row_id=split_part(c.paragraph_id,':',4)
              WHERE {identity_sql}
                AND c.is_searchable IS TRUE
                AND c.lifecycle_status='active'{text_filter}
            )
            SELECT chunk_id,page_no,paragraph_id,chunk_text FROM ordered
            ORDER BY page_no NULLS LAST,kind_rank,order_index NULLS LAST,
                     unit_index NULLS LAST,paragraph_id,chunk_id
            OFFSET %s LIMIT %s""",
        (parse_id, parse_id, parse_id) + identity + filter_params + (start, page_size),
    )
    return {
        "document_id": str(document_id),
        "source_run_id": run_id or None,
        "source_document_id": canonical_doc_id or None,
        "source_scope": identity_scope,
        "parse_run_id": parse_id,
        # `total` stays the paged total so existing callers keep working; it is
        # the matched count, which equals the source count when `q` is empty.
        "total": matched_total,
        "source_total": source_total,
        "matched_total": matched_total,
        "offset": start,
        "limit": page_size,
        # Echoes the page this read was filtered by (`None` = the whole source),
        # so a client cannot mistake a stale response for the page it is on.
        "page_no": page_filter,
        "items": [
            {
                "chunk_id": str(row.get("chunk_id") or ""),
                "page_no": row.get("page_no"),
                "paragraph_id": str(row.get("paragraph_id") or ""),
                "chunk_text": str(row.get("chunk_text") or ""),
            }
            for row in rows
        ],
    }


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
    # Explicit retry is the recovery path: it must be able to lift a run out of
    # a degraded index. Reusing a `lexical_only` receipt here would make that
    # impossible — the second call would keep answering "already indexed" and
    # never re-embed. Only a receipt proving a complete hybrid projection may be
    # reused; `is True` rather than truthiness so a malformed `1`/`"true"` does
    # not qualify.
    if (
        receipt.get("retrieval_mode") == "hybrid"
        and receipt.get("semantic_ready") is True
        and receipt.get("embedding_status") == "remote_ok"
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
