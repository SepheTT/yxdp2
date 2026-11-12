#!/usr/bin/env python3
"""Copy selected active canonical KB documents into an isolated test stack.

The source database, source files, immutable Document IR artifacts, and source
Qdrant collection are read-only.  Only the explicitly named active
``(document, parse, projection)`` triples are copied.  This is an isolation
adapter for end-to-end tests; it does not parse, repair, re-rank, or manufacture
document structure.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from typing import Any, Iterable
from urllib.request import Request, urlopen

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class ActiveKbSnapshotError(RuntimeError):
    pass


_PARSE_MEMBER_TABLES = (
    "document_blocks",
    "document_tables",
    "document_table_cells",
    "document_figures",
    "document_figure_nodes",
    "document_figure_edges",
    "document_figure_structure_reviews",
    "document_coverage_units",
)


def select_active_kb_documents(conn: Any, doc_ids: list[str] | None = None) -> list[dict[str, Any]]:
    """Shared current-version authority used by snapshots and offline packages."""
    query = """SELECT d.* FROM kb_documents d
        JOIN documents n ON n.document_id=d.doc_id AND n.owner_kind='knowledge'
        JOIN document_parse_runs p ON p.parse_run_id=d.active_parse_run_id
          AND p.source_document_id=d.doc_id
        JOIN document_retrieval_projections r
          ON r.projection_id=d.active_retrieval_projection_id
          AND r.source_document_id=d.doc_id AND r.parse_run_id=p.parse_run_id
        WHERE r.projection_hash=d.active_projection_hash AND r.status='active'"""
    params: tuple[Any, ...] = ()
    if doc_ids is not None:
        query += " AND d.doc_id=ANY(%s)"
        params = (doc_ids,)
    return [dict(row) for row in conn.execute(query + " ORDER BY d.doc_id", params)]


def rewrite_path_prefixes(value: Any, mapping: dict[str, str]) -> Any:
    """Rewrite longest directory prefixes in nested JSON and JSON/text columns."""
    if isinstance(value, dict):
        return {key: rewrite_path_prefixes(item, mapping) for key, item in value.items()}
    if isinstance(value, list):
        return [rewrite_path_prefixes(item, mapping) for item in value]
    if isinstance(value, str):
        for source in sorted(mapping, key=len, reverse=True):
            value = value.replace(source.rstrip('/') + '/', mapping[source].rstrip('/') + '/')
            if value == source:
                value = mapping[source]
    return value


def _parent_first_structure_nodes(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order rows so each optional parent is inserted before its children."""
    remaining = list(rows)
    ordered: list[dict[str, Any]] = []
    inserted: set[tuple[str, str]] = set()
    while remaining:
        ready = []
        for row in remaining:
            parent = str(row.get("parent_node_id") or "").strip()
            key = (str(row.get("annotation_id") or ""), parent)
            if not parent or key in inserted:
                ready.append(row)
        if not ready:
            raise ActiveKbSnapshotError("snapshot_structure_node_parent_cycle")
        ready.sort(key=lambda row: (str(row.get("annotation_id") or ""), int(row.get("level") or 0), str(row.get("structure_node_id") or "")))
        for row in ready:
            remaining.remove(row)
            ordered.append(row)
            inserted.add((str(row.get("annotation_id") or ""), str(row.get("structure_node_id") or "")))
    return ordered


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fetch_all(conn: Any, query: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(query, params).fetchall()]


def _column_types(conn: Any, table: str) -> dict[str, str]:
    rows = conn.execute(
        """SELECT column_name,data_type
             FROM information_schema.columns
            WHERE table_schema='public' AND table_name=%s""",
        (table,),
    ).fetchall()
    return {str(row["column_name"]): str(row["data_type"]) for row in rows}


def _adapt(value: Any, data_type: str) -> Any:
    if data_type in {"json", "jsonb"} and isinstance(value, (dict, list)):
        return Jsonb(value)
    return value


def _insert_rows(conn: Any, table: str, rows: Iterable[dict[str, Any]]) -> int:
    values = list(rows)
    if not values:
        return 0
    columns = list(values[0])
    if any(list(row) != columns for row in values):
        raise ActiveKbSnapshotError(f"snapshot_column_shape_changed:{table}")
    types = _column_types(conn, table)
    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(table),
        sql.SQL(",").join(map(sql.Identifier, columns)),
        sql.SQL(",").join(sql.Placeholder() for _ in columns),
    )
    with conn.cursor() as cursor:
        cursor.executemany(
            statement,
            [
                tuple(_adapt(row[column], types.get(column, "")) for column in columns)
                for row in values
            ],
        )
    return len(values)


def _copy_file(source: Path, target: Path) -> None:
    if not source.is_file():
        raise ActiveKbSnapshotError(f"snapshot_source_file_missing:{source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def _copy_generation(raw: Any, *, storage_root: Path, doc_id: str, parse_run_id: str) -> str:
    try:
        paths = json.loads(str(raw or "{}"))
    except (TypeError, ValueError) as exc:
        raise ActiveKbSnapshotError("snapshot_artifact_paths_invalid") from exc
    if not isinstance(paths, dict):
        raise ActiveKbSnapshotError("snapshot_artifact_paths_invalid")
    source_dir = Path(str(paths.get("generation_dir") or ""))
    token = str(paths.get("projection_write_token") or source_dir.name).strip()
    if not token or not source_dir.is_dir():
        raise ActiveKbSnapshotError("snapshot_document_ir_generation_missing")
    target_dir = (
        storage_root / "document-ir" / doc_id / parse_run_id / "generations" / token
    )
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    if target_dir.exists():
        source_files = {
            path.relative_to(source_dir): _sha256(path)
            for path in source_dir.rglob("*")
            if path.is_file()
        }
        target_files = {
            path.relative_to(target_dir): _sha256(path)
            for path in target_dir.rglob("*")
            if path.is_file()
        }
        if target_files != source_files:
            raise ActiveKbSnapshotError("snapshot_document_ir_target_conflict")
    else:
        staging_dir = Path(
            tempfile.mkdtemp(prefix=f".{token}.staging-", dir=str(target_dir.parent))
        )
        try:
            # copytree(..., dirs_exist_ok=True) copies the contents into the private
            # staging directory.  The final rename is atomic on the same filesystem,
            # so readers never observe a half-copied canonical generation.
            shutil.copytree(source_dir, staging_dir, dirs_exist_ok=True)
            staging_dir.rename(target_dir)
        except Exception:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise
    files = paths.get("files")
    if not isinstance(files, dict) or not files:
        raise ActiveKbSnapshotError("snapshot_document_ir_files_missing")
    paths["generation_dir"] = str(target_dir)
    paths["files"] = {
        str(name): str(target_dir / Path(str(path)).name)
        for name, path in files.items()
    }
    return json.dumps(paths, ensure_ascii=False, separators=(",", ":"))


def _copy_artifact_path(
    source_path: Any,
    *,
    storage_root: Path,
    category: str,
    doc_id: str,
    identity: str,
) -> str | None:
    value = str(source_path or "").strip()
    if not value:
        return None
    source = Path(value)
    target = storage_root / category / doc_id / identity / source.name
    _copy_file(source, target)
    return str(target)


def _qdrant_json(method: str, url: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    request = Request(
        url,
        method=method,
        data=(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if payload is not None
            else None
        ),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=60) as response:
        body = json.loads(response.read().decode("utf-8"))
    if not isinstance(body, dict) or body.get("status") not in {"ok", None}:
        raise ActiveKbSnapshotError("snapshot_qdrant_response_invalid")
    return body


def _clone_qdrant_points(
    *,
    source_url: str,
    source_collection: str,
    target_url: str,
    target_collection: str,
    exact_scopes: list[tuple[str, str, str]],
) -> dict[str, Any]:
    source_base = source_url.rstrip("/")
    target_base = target_url.rstrip("/")
    info = _qdrant_json("GET", f"{source_base}/collections/{source_collection}")
    config = ((info.get("result") or {}).get("config") or {}).get("params") or {}
    vectors = config.get("vectors")
    if not isinstance(vectors, dict) or not isinstance(vectors.get("size"), int):
        raise ActiveKbSnapshotError("snapshot_qdrant_vector_config_invalid")
    _qdrant_json(
        "PUT",
        f"{target_base}/collections/{target_collection}",
        {"vectors": vectors, "on_disk_payload": bool(config.get("on_disk_payload", True))},
    )
    copied = 0
    by_scope: dict[str, int] = {}
    for doc_id, parse_run_id, projection_id in exact_scopes:
        offset: Any = None
        scope_count = 0
        while True:
            payload: dict[str, Any] = {
                "limit": 128,
                "with_payload": True,
                "with_vector": True,
                "filter": {
                    "must": [
                        {"key": "source_scope", "match": {"value": "kb"}},
                        {"key": "doc_id", "match": {"value": doc_id}},
                        {"key": "run_id", "match": {"value": parse_run_id}},
                        {"key": "projection_id", "match": {"value": projection_id}},
                    ]
                },
            }
            if offset is not None:
                payload["offset"] = offset
            page = _qdrant_json(
                "POST",
                f"{source_base}/collections/{source_collection}/points/scroll",
                payload,
            ).get("result") or {}
            points = page.get("points") or []
            if points:
                _qdrant_json(
                    "PUT",
                    f"{target_base}/collections/{target_collection}/points?wait=true",
                    {"points": points},
                )
                copied += len(points)
                scope_count += len(points)
            offset = page.get("next_page_offset")
            if offset is None:
                break
        by_scope[projection_id] = scope_count
    return {
        "source_collection": source_collection,
        "target_collection": target_collection,
        "vector_size": vectors["size"],
        "copied_point_count": copied,
        "points_by_projection": by_scope,
    }


def copy_active_kb_documents(
    *,
    source_dsn: str,
    target_dsn: str,
    source_qdrant_url: str,
    source_qdrant_collection: str,
    target_qdrant_url: str,
    target_qdrant_collection: str,
    target_storage_root: Path,
    manifest_documents: list[dict[str, Any]],
) -> dict[str, Any]:
    """Copy exactly the manifest-pinned active versions and return evidence."""

    if not manifest_documents:
        raise ActiveKbSnapshotError("snapshot_documents_missing")
    target_storage_root = target_storage_root.resolve()
    target_storage_root.mkdir(parents=True, exist_ok=True)
    evidence: list[dict[str, Any]] = []
    exact_scopes: list[tuple[str, str, str]] = []
    with (
        psycopg.connect(source_dsn, row_factory=dict_row) as source,
        psycopg.connect(target_dsn, row_factory=dict_row) as target,
    ):
        for expected in manifest_documents:
            key = str(expected.get("document_key") or "").strip()
            doc_id = str(expected.get("source_doc_id") or "").strip()
            parse_run_id = str(expected.get("source_active_parse_run_id") or "").strip()
            projection_id = str(expected.get("source_active_projection_id") or "").strip()
            projection_hash = str(expected.get("source_active_projection_hash") or "").strip()
            source_path = Path(str(expected.get("source_path") or ""))
            expected_file_hash = str(expected.get("file_sha256") or "").strip()
            if not all((key, doc_id, parse_run_id, projection_id, projection_hash, expected_file_hash)):
                raise ActiveKbSnapshotError(f"snapshot_manifest_identity_incomplete:{key}")
            selected = select_active_kb_documents(source, [doc_id])
            if len(selected) != 1:
                raise ActiveKbSnapshotError(f"snapshot_active_document_missing:{key}")
            current = source.execute(
                """SELECT d.*,f.*
                     FROM kb_documents d JOIN files f ON f.file_id=d.source_file_id
                    WHERE d.doc_id=%s""",
                (doc_id,),
            ).fetchone()
            if current is None:
                raise ActiveKbSnapshotError(f"snapshot_document_missing:{key}")
            if (
                str(current.get("active_parse_run_id") or "") != parse_run_id
                or str(current.get("active_retrieval_projection_id") or "") != projection_id
                or str(current.get("active_projection_hash") or "") != projection_hash
                or str(current.get("file_sha256") or "") != expected_file_hash
                or _sha256(source_path) != expected_file_hash
            ):
                raise ActiveKbSnapshotError(f"snapshot_manifest_drift:{key}")

            file_id = str(current["source_file_id"])
            suffix = source_path.suffix.lower() or ".bin"
            target_file = target_storage_root / "uploads" / f"{file_id}{suffix}"
            _copy_file(source_path, target_file)
            file_row = dict(source.execute("SELECT * FROM files WHERE file_id=%s", (file_id,)).fetchone())
            file_row.update(
                {
                    "stored_path": str(target_file),
                    "storage_backend": "local",
                    "storage_key": f"uploads/{file_id}{suffix}",
                    "storage_status": "available",
                    "folder_id": None,
                }
            )
            _insert_rows(target, "files", [file_row])

            document_row = dict(source.execute("SELECT * FROM kb_documents WHERE doc_id=%s", (doc_id,)).fetchone())
            active_values = {
                "active_parse_run_id": document_row.get("active_parse_run_id"),
                "latest_parse_run_id": document_row.get("latest_parse_run_id"),
                "active_retrieval_projection_id": document_row.get("active_retrieval_projection_id"),
                "active_projection_hash": document_row.get("active_projection_hash"),
            }
            document_row.update(
                {
                    "active_parse_run_id": None,
                    "latest_parse_run_id": None,
                    "active_retrieval_projection_id": None,
                    "active_projection_hash": None,
                    "current_ingest_request_id": None,
                    "active_job_id": None,
                    "owner_user_id": "default",
                    "visibility_scope": "user",
                }
            )
            _insert_rows(target, "kb_documents", [document_row])

            parse_row = dict(source.execute("SELECT * FROM document_parse_runs WHERE parse_run_id=%s", (parse_run_id,)).fetchone())
            parse_row.update(
                {
                    "distillation_run_id": None,
                    "document_id": None,
                    "origin_ingest_request_id": None,
                    "structure_repair_id": None,
                    "artifact_paths_json": _copy_generation(
                        parse_row.get("artifact_paths_json"),
                        storage_root=target_storage_root,
                        doc_id=doc_id,
                        parse_run_id=parse_run_id,
                    ),
                }
            )
            _insert_rows(target, "document_parse_runs", [parse_row])

            annotation_rows = _fetch_all(
                source,
                "SELECT * FROM document_structure_annotations WHERE source_document_id=%s AND parse_run_id=%s",
                (doc_id, parse_run_id),
            )
            for row in annotation_rows:
                row["artifact_path"] = _copy_artifact_path(
                    row.get("artifact_path"),
                    storage_root=target_storage_root,
                    category="document-structure-annotations",
                    doc_id=doc_id,
                    identity=str(row["annotation_id"]),
                )
            _insert_rows(target, "document_structure_annotations", annotation_rows)

            annotation_ids = [str(row["annotation_id"]) for row in annotation_rows]
            node_rows = (
                _fetch_all(
                    source,
                    """SELECT * FROM document_structure_nodes
                         WHERE annotation_id=ANY(%s)
                         ORDER BY annotation_id,level NULLS FIRST,
                                  start_page_number,start_page_order_index,structure_node_id""",
                    (annotation_ids,),
                )
                if annotation_ids
                else []
            )
            _insert_rows(
                target,
                "document_structure_nodes",
                _parent_first_structure_nodes(node_rows),
            )

            projection_rows = _fetch_all(
                source,
                "SELECT * FROM document_retrieval_projections WHERE projection_id=%s AND source_document_id=%s AND parse_run_id=%s",
                (projection_id, doc_id, parse_run_id),
            )
            if len(projection_rows) != 1 or str(projection_rows[0].get("projection_hash") or "") != projection_hash:
                raise ActiveKbSnapshotError(f"snapshot_projection_identity_invalid:{key}")
            projection_rows[0]["artifact_path"] = _copy_artifact_path(
                projection_rows[0].get("artifact_path"),
                storage_root=target_storage_root,
                category="document-retrieval-projections",
                doc_id=doc_id,
                identity=projection_id,
            )
            _insert_rows(target, "document_retrieval_projections", projection_rows)

            member_counts: dict[str, int] = {}
            for table in _PARSE_MEMBER_TABLES:
                rows = _fetch_all(
                    source,
                    sql.SQL("SELECT * FROM {} WHERE parse_run_id=%s").format(sql.Identifier(table)).as_string(source),
                    (parse_run_id,),
                )
                member_counts[table] = _insert_rows(target, table, rows)

            chunk_rows = _fetch_all(
                source,
                "SELECT * FROM kb_chunks WHERE doc_id=%s AND parse_run_id=%s AND projection_id=%s ORDER BY chunk_order",
                (doc_id, parse_run_id, projection_id),
            )
            retrieval_rows = _fetch_all(
                source,
                "SELECT * FROM retrieval_chunks WHERE source_scope='kb' AND doc_id=%s AND run_id=%s AND projection_id=%s ORDER BY chunk_id",
                (doc_id, parse_run_id, projection_id),
            )
            _insert_rows(target, "kb_chunks", chunk_rows)
            _insert_rows(target, "retrieval_chunks", retrieval_rows)
            target.execute(
                """UPDATE kb_documents
                      SET active_parse_run_id=%s,latest_parse_run_id=%s,
                          active_retrieval_projection_id=%s,active_projection_hash=%s
                    WHERE doc_id=%s""",
                (
                    active_values["active_parse_run_id"],
                    active_values["latest_parse_run_id"],
                    active_values["active_retrieval_projection_id"],
                    active_values["active_projection_hash"],
                    doc_id,
                ),
            )
            exact_scopes.append((doc_id, parse_run_id, projection_id))
            evidence.append(
                {
                    "document_key": key,
                    "file_id": file_id,
                    "doc_id": doc_id,
                    "fixture_path": str(source_path),
                    "fixture_sha256": expected_file_hash,
                    "fixture_byte_count": source_path.stat().st_size,
                    "document": {
                        "doc_id": doc_id,
                        "source_file_id": file_id,
                        **active_values,
                        "parse_status": document_row.get("parse_status"),
                        "index_status": document_row.get("index_status"),
                        "is_searchable": document_row.get("is_searchable"),
                        "availability_state": document_row.get("availability_state"),
                        "total_pages": document_row.get("total_pages"),
                    },
                    "parse_runs": [
                        {
                            "parse_run_id": parse_run_id,
                            "parse_status": parse_row.get("parse_status"),
                            "parse_strategy": parse_row.get("parse_strategy"),
                            "parser_backend": parse_row.get("parser_backend"),
                            "document_ir_hash": parse_row.get("document_ir_hash"),
                        }
                    ],
                    "chunks": chunk_rows,
                    "member_counts": member_counts,
                    "table_row_chunk_count": sum(
                        1 for row in chunk_rows if row.get("chunk_kind") == "table_row"
                    ),
                    "ready": bool(
                        document_row.get("parse_status") == "success"
                        and document_row.get("index_status") == "success"
                        and document_row.get("is_searchable")
                        and chunk_rows
                    ),
                    "source_mode": "active_snapshot",
                }
            )
        target.commit()

    qdrant = _clone_qdrant_points(
        source_url=source_qdrant_url,
        source_collection=source_qdrant_collection,
        target_url=target_qdrant_url,
        target_collection=target_qdrant_collection,
        exact_scopes=exact_scopes,
    )
    expected_points = sum(len(item["chunks"]) for item in evidence)
    if qdrant["copied_point_count"] != expected_points:
        raise ActiveKbSnapshotError(
            f"snapshot_qdrant_count_mismatch:{qdrant['copied_point_count']}:{expected_points}"
        )
    return {
        "schema_version": "isolated-active-kb-snapshot/v1",
        "documents": evidence,
        "qdrant": qdrant,
        "source_database_mutated": False,
        "source_files_mutated": False,
        "reparsed": False,
    }


__all__ = ["ActiveKbSnapshotError", "copy_active_kb_documents"]
