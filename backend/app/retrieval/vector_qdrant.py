from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any

from app.core.config import get_settings
from app.llm.embedding import (
    GATEWAY_BAD_RESPONSE_CODE,
    embed_single,
    embed_texts,
    embed_texts_with_diagnostics,
    embed_texts_with_status,
)


DISTILLED_PROJECTION_KIND = "distilled_skill_v1"
DOCUMENT_SOURCE_PROJECTION_KIND = "document_source_v1"
_EMBEDDING_FAILURE_KINDS = {
    "adapter_error", "http_status", "no_api_key", "response_shape", "result_count", "timeout", "transport",
}


def _get_embed_dim() -> int:
    try:
        return get_settings().embedding_dim
    except Exception:
        return 1024


EMBED_DIM = None  # lazily resolved
_QDRANT_READY: set[str] = set()


def _tokenize(text: str) -> list[str]:
    if not text:
        return []
    lowered = text.lower()
    latin = re.findall(r"[a-z0-9]+", lowered)
    cjk_chars = re.findall(r"[\u4e00-\u9fff]", lowered)
    cjk_bigrams = [f"{cjk_chars[idx]}{cjk_chars[idx + 1]}" for idx in range(len(cjk_chars) - 1)]
    return latin + cjk_chars + cjk_bigrams


def _embed(text: str, *, timeout: float | None = None) -> list[float]:
    """Generate embedding via Qwen3-Embedding (or hash fallback)."""
    if timeout is None:
        return embed_single(text)
    vectors = embed_texts([text], timeout=timeout)
    return vectors[0] if vectors else []


def _remaining_embedding_timeout(
    deadline_monotonic: float | None,
) -> float | None:
    if deadline_monotonic is None:
        return None
    remaining = float(deadline_monotonic) - time.monotonic()
    return remaining if remaining > 0 else 0.0


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def _local_search(chunks: list[dict], query: str, limit: int) -> list[dict]:
    query = (query or "").strip()
    if not chunks:
        return []
    if not query:
        return [dict(item, _semantic_score=0.0) for item in chunks[:limit]]

    query_vec = _embed(query)
    scored: list[dict] = []
    for item in chunks:
        score = _cosine(query_vec, _embed(item.get("search_text") or item.get("text", "")))
        enriched = dict(item)
        enriched["_semantic_score"] = float(score)
        scored.append(enriched)

    scored.sort(key=lambda x: x.get("_semantic_score", 0.0), reverse=True)
    return scored[:limit]


def _qdrant_request(
    method: str,
    url: str,
    payload: dict[str, Any] | None,
    *,
    max_retries: int = 3,
    deadline_monotonic: float | None = None,
) -> tuple[int, dict[str, Any]]:
    settings = get_settings()
    headers = {"Content-Type": "application/json"}
    if settings.qdrant_api_key:
        headers["api-key"] = settings.qdrant_api_key

    body = None if payload is None else json.dumps(payload).encode("utf-8")

    last_code = 599
    last_data: dict[str, Any] = {}

    for attempt in range(max_retries):
        remaining_seconds = (
            float(deadline_monotonic) - time.monotonic()
            if deadline_monotonic is not None
            else None
        )
        if remaining_seconds is not None and remaining_seconds <= 0:
            return 598, {"error": "retrieval_deadline_exceeded"}
        request_timeout = float(settings.qdrant_timeout_seconds)
        if remaining_seconds is not None:
            request_timeout = min(request_timeout, max(0.001, remaining_seconds))
        req = urllib.request.Request(url=url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=request_timeout) as resp:
                data = resp.read().decode("utf-8")
                return int(resp.status), json.loads(data) if data else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="ignore")
            try:
                parsed = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                parsed = {"raw": raw}
            last_code = int(exc.code)
            last_data = parsed
            # Don't retry client errors (4xx) except 429
            if 400 <= last_code < 500 and last_code != 429:
                return last_code, last_data
        except Exception as exc:
            last_code = 599
            reason = getattr(exc, "reason", exc)
            last_data = {"error": "qdrant_timeout"} if isinstance(reason, TimeoutError) else {}

        if attempt < max_retries - 1:
            backoff_seconds = float(min(2 ** attempt, 8))
            if deadline_monotonic is not None:
                remaining_seconds = float(deadline_monotonic) - time.monotonic()
                if remaining_seconds <= 0:
                    return 598, {"error": "retrieval_deadline_exceeded"}
                backoff_seconds = min(backoff_seconds, remaining_seconds)
            if backoff_seconds > 0:
                time.sleep(backoff_seconds)

    return last_code, last_data


def _is_missing_collection_error(data: Any, collection: str) -> bool:
    """True only for Qdrant's structured "collection doesn't exist" error body."""
    status = data.get("status") if isinstance(data, dict) else None
    error = status.get("error") if isinstance(status, dict) else None
    return isinstance(error, str) and f"Collection `{collection}` doesn't exist" in error


def _point_id(chunk_id: str) -> int:
    digest = hashlib.sha1(chunk_id.encode("utf-8")).hexdigest()
    return int(digest[:15], 16)


def distilled_embedding_identity() -> str | None:
    settings = get_settings()
    model_name = str(settings.embedding_model_name or "").strip()
    revision = str(getattr(settings, "embedding_model_revision", "") or "").strip()
    dimension = int(settings.embedding_dim or 0)
    if not model_name or not revision or dimension <= 0:
        return None
    canonical = json.dumps(
        {"dimension": dimension, "model_name": model_name, "revision": revision},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _vectors_are_valid(vectors: list[list[float]], *, expected: int, dimension: int) -> bool:
    if len(vectors) != expected:
        return False
    return all(
        len(vector) == dimension
        and all(isinstance(value, (int, float)) and math.isfinite(float(value)) for value in vector)
        for vector in vectors
    )


def _distilled_point_payload(chunk: dict[str, Any], identity: str) -> dict[str, Any]:
    return {
        "chunk_id": chunk.get("chunk_id"),
        "doc_title": chunk.get("doc_title"),
        "doc_version": chunk.get("doc_version"),
        "page_no": chunk.get("page_no"),
        "paragraph_id": chunk.get("paragraph_id"),
        "source_scope": "kb",
        "doc_id": chunk.get("doc_id"),
        "lifecycle_status": str(chunk.get("lifecycle_status") or "active"),
        "is_searchable": bool(chunk.get("is_searchable", True)),
        "projection_kind": DISTILLED_PROJECTION_KIND,
        "embedding_identity": identity,
        "item_id": chunk.get("item_id"),
        "source_chunk_id": chunk.get("source_chunk_id"),
        "quote_hash": chunk.get("quote_hash"),
        "retrieval_tier": str(chunk.get("retrieval_tier") or "approved_derived"),
        "lifecycle_identity": chunk.get("lifecycle_identity"),
        "lifecycle_hash": chunk.get("lifecycle_hash"),
        "evidence_text_hash": chunk.get("evidence_text_hash") or chunk.get("text_hash"),
        "search_text_hash": chunk.get("search_text_hash"),
        "text": str(chunk.get("evidence_text") or chunk.get("text") or "")[:1200],
    }


def _document_source_point_payload(chunk: dict[str, Any], identity: str) -> dict[str, Any]:
    return {
        "chunk_id": chunk.get("chunk_id"),
        "doc_title": chunk.get("doc_title"),
        "doc_version": chunk.get("doc_version"),
        "page_no": chunk.get("page_no"),
        "paragraph_id": chunk.get("paragraph_id"),
        "source_scope": "document_source",
        "run_id": chunk.get("run_id"),
        "doc_id": chunk.get("doc_id"),
        "file_id": chunk.get("file_id"),
        "lifecycle_status": "active",
        "is_searchable": True,
        "projection_kind": DOCUMENT_SOURCE_PROJECTION_KIND,
        "embedding_identity": identity,
        "text": str(chunk.get("evidence_text") or chunk.get("text") or "")[:1200],
    }


# String fields used by the existing exact-scope/lifecycle filters. Numeric
# case_version is deliberately absent (it is not a keyword field).
QDRANT_KEYWORD_FILTER_FIELDS = (
    "source_scope", "doc_id", "run_id", "projection_id", "retrieval_tier",
    "lifecycle_identity", "lifecycle_hash", "projection_kind",
    "embedding_identity", "projection_write_token", "case_id",
)


def _ensure_qdrant_payload_indexes(base_url: str, collection: str, *, patient_record: bool = False) -> bool:
    """Initialization/ingest only; bounded read queries never call ensure.

    Read existing schemas first. A failed/incorrect schema is not cached as
    ready, so a later initialization can finish the remaining indexes safely.
    """
    url = f"{base_url}/collections/{collection}"
    code, data = _qdrant_request("GET", url, None)
    if patient_record and code in {401, 403}:
        raise ValueError("PATIENT_RECORD_INDEX_VECTOR_NOT_AUTHORIZED")
    if code >= 300:
        return False
    schemas = (data.get("result") or {}).get("payload_schema") or {}
    for field in QDRANT_KEYWORD_FILTER_FIELDS:
        if field in schemas:
            if (schemas[field] or {}).get("data_type") != "keyword":
                return False
            continue
        code, _ = _qdrant_request(
            "PUT", f"{url}/index?wait=true",
            {"field_name": field, "field_schema": "keyword"},
        )
        if patient_record and code in {401, 403}:
            raise ValueError("PATIENT_RECORD_INDEX_VECTOR_NOT_AUTHORIZED")
        if code >= 300:
            return False
    return True


def _ensure_qdrant_collection(base_url: str, collection: str, *, patient_record: bool = False) -> bool:
    cache_key = f"{base_url}|{collection}"
    if cache_key in _QDRANT_READY:
        return True

    on_disk = os.getenv("QDRANT_ON_DISK", "true").strip().lower() in {"1", "true", "yes", "on"}
    dim = _get_embed_dim()
    # HNSW 索引图保留 Qdrant 默认（内存）；QDRANT_ON_DISK 只决定向量放不放磁盘。
    payload = {"vectors": {"size": dim, "distance": "Cosine", "on_disk": on_disk}}
    code, data = _qdrant_request("PUT", f"{base_url}/collections/{collection}", payload)
    if patient_record and code in {401, 403}:
        raise ValueError("PATIENT_RECORD_INDEX_VECTOR_NOT_AUTHORIZED")
    message = json.dumps(data, ensure_ascii=False)
    if code < 300 or code == 409 or "already exists" in message.lower():
        if not _ensure_qdrant_payload_indexes(base_url, collection, **({"patient_record": True} if patient_record else {})):
            return False
        _QDRANT_READY.add(cache_key)
        return True
    return False


def _upsert_qdrant_points(
    base_url: str,
    collection: str,
    chunks: list[dict],
    *,
    raise_on_error: bool = False,
) -> int:
    if not chunks:
        return 0

    rows: list[tuple[int, dict]] = []
    for chunk in chunks:
        chunk_id = chunk.get("chunk_id")
        if not chunk_id:
            continue
        pid = _point_id(str(chunk_id))
        rows.append((pid, chunk))

    try:
        configured_batch = int(os.getenv("QDRANT_UPSERT_BATCH_SIZE", "64"))
    except ValueError:
        configured_batch = 64
    batch_size = max(8, min(configured_batch, 256))
    written = 0
    for idx in range(0, len(rows), batch_size):
        window = rows[idx : idx + batch_size]

        patient_record = any(chunk.get("source_scope") == "patient_record" for _, chunk in window)
        texts = [str(chunk.get("search_text") or chunk.get("text") or "") for _, chunk in window]
        vectors, status, diagnostic = embed_texts_with_diagnostics(
            texts, split_gateway_403=not patient_record, split_timeout=True,
        )
        valid = _vectors_are_valid(vectors, expected=len(window), dimension=_get_embed_dim())
        if patient_record:
            if status == "placeholder" or diagnostic.get("http_status") in {400, 401, 403, 404}:
                raise ValueError("PATIENT_RECORD_INDEX_EMBEDDING_NOT_AUTHORIZED")
            if status != "remote_ok" or not valid:
                raise ValueError("PATIENT_RECORD_INDEX_EMBEDDING_UNAVAILABLE")
        elif status not in {"remote_ok", "placeholder"} or not valid:
            # Offline (no API key) keeps its deterministic placeholders; a failed
            # remote call must never index hash vectors as if they were real.
            if raise_on_error:
                details = [f"INDEX_EMBEDDING_UNAVAILABLE: {status}"]
                failure_kind = diagnostic.get("failure_kind")
                if failure_kind in _EMBEDDING_FAILURE_KINDS:
                    details.append(f"failure_kind={failure_kind}")
                elif not valid:
                    details.append("failure_kind=invalid_vectors")
                http_status = diagnostic.get("http_status")
                if type(http_status) is int and 100 <= http_status <= 599:
                    details.append(f"http_status={http_status}")
                if diagnostic.get("gateway_code") == GATEWAY_BAD_RESPONSE_CODE:
                    details.append(f"gateway_code={GATEWAY_BAD_RESPONSE_CODE}")
                elif diagnostic.get("upstream_rejection") is True:
                    details.append("gateway_code=upstream_error")
                details.extend((f"batch={idx // batch_size + 1}", f"batch_size={len(window)}"))
                raise RuntimeError(" ".join(details))
            return written

        points = []
        for i, (pid, chunk) in enumerate(window):
            payload = {
                "chunk_id": chunk.get("chunk_id"),
                "doc_title": chunk.get("doc_title"),
                "doc_version": chunk.get("doc_version"),
                "page_no": chunk.get("page_no"),
                "paragraph_id": chunk.get("paragraph_id"),
                "source_scope": chunk.get("source_scope"),
                "run_id": chunk.get("run_id"),
                "case_id": chunk.get("case_id"),
                "case_version": chunk.get("case_version"),
                "doc_id": chunk.get("doc_id"),
                "file_id": chunk.get("file_id"),
                "lifecycle_status": str(chunk.get("lifecycle_status") or "active"),
                "is_searchable": bool(chunk.get("is_searchable", False)),
                # Canonical evidence and its hash describe the same exact slice.
                # Only legacy previews may be bounded for transport.
                "text_hash": chunk.get("text_hash"),
                "projection_id": chunk.get("projection_id"),
                "structure_annotation_id": chunk.get("structure_annotation_id"),
                "source_unit_id": chunk.get("source_unit_id"),
                "semantic_parent_id": chunk.get("semantic_parent_id"),
                "child_order_in_parent": chunk.get("child_order_in_parent"),
                "window_index": chunk.get("window_index"),
                "window_count": chunk.get("window_count"),
                "evidence_text_hash": chunk.get("evidence_text_hash") or chunk.get("text_hash"),
                "search_text_hash": chunk.get("search_text_hash"),
                "section_path_json": chunk.get("section_path_json"),
                "structure_source_kind": chunk.get("structure_source_kind"),
                "source_ref": chunk.get("source_ref") or chunk.get("source_ref_json"),
                "retrieval_tier": chunk.get("retrieval_tier"),
                "lifecycle_identity": chunk.get("lifecycle_identity"),
                "lifecycle_hash": chunk.get("lifecycle_hash"),
                "projection_write_token": chunk.get("projection_write_token"),
                "text": (str(chunk.get("evidence_text") or chunk.get("text") or "")
                         if chunk.get("projection_id") else
                         str(chunk.get("evidence_text") or chunk.get("text") or "")[:1200]),
            }
            points.append(
                {
                    "id": pid,
                    "vector": vectors[i],
                    "payload": payload,
                }
            )

        code, _ = _qdrant_request(
            "PUT",
            f"{base_url}/collections/{collection}/points?wait=true",
            {"points": points},
        )
        if code >= 300:
            if code in {401, 403} and patient_record:
                raise ValueError("PATIENT_RECORD_INDEX_VECTOR_NOT_AUTHORIZED")
            if raise_on_error:
                raise RuntimeError(f"Qdrant upsert failed: status={code}")
            return written
        written += len(points)
    return written


def _search_qdrant(base_url: str, collection: str, chunks: list[dict], query: str, limit: int) -> list[dict]:
    if not _ensure_qdrant_collection(base_url, collection):
        return []

    _upsert_qdrant_points(base_url, collection, chunks)
    query_vec = _embed(query)
    code, data = _qdrant_request(
        "POST",
        f"{base_url}/collections/{collection}/points/search",
        {"vector": query_vec, "limit": limit, "with_payload": True},
    )
    if code >= 300:
        return []

    by_chunk_id = {str(item.get("chunk_id")): item for item in chunks if item.get("chunk_id")}
    rows = data.get("result")
    if not isinstance(rows, list):
        return []

    hits: list[dict] = []
    for row in rows:
        payload = row.get("payload") or {}
        chunk_id = str(payload.get("chunk_id") or "")
        if not chunk_id:
            continue
        source = by_chunk_id.get(chunk_id)
        if not source:
            source = {
                "chunk_id": chunk_id,
                "doc_title": payload.get("doc_title"),
                "doc_version": payload.get("doc_version"),
                "page_no": payload.get("page_no"),
                "paragraph_id": payload.get("paragraph_id"),
                "text": "",
            }

        enriched = dict(source)
        enriched["_semantic_score"] = float(row.get("score", 0.0))
        hits.append(enriched)

    return hits


def search_semantic(chunks: list[dict], query: str, limit: int = 5) -> list[dict]:
    query = (query or "").strip()
    if not chunks:
        return []

    settings = get_settings()
    if settings.vector_backend == "qdrant" and settings.qdrant_url:
        remote_hits = _search_qdrant(
            base_url=settings.qdrant_url.rstrip("/"),
            collection=settings.qdrant_collection,
            chunks=chunks,
            query=query,
            limit=limit,
        )
        if remote_hits:
            remote_hits.sort(key=lambda x: x.get("_semantic_score", 0.0), reverse=True)
            return remote_hits[:limit]

    return _local_search(chunks, query, limit)


def upsert_semantic_chunks(chunks: list[dict], *, raise_on_error: bool = False) -> int:
    settings = get_settings()
    if not chunks:
        return 0
    if settings.vector_backend != "qdrant" or not settings.qdrant_url:
        if any(chunk.get("source_scope") == "patient_record" for chunk in chunks):
            raise ValueError("PATIENT_RECORD_INDEX_ENDPOINT_DISABLED")
        return 0
    base = settings.qdrant_url.rstrip("/")
    collection = settings.qdrant_collection
    patient_record = any(chunk.get("source_scope") == "patient_record" for chunk in chunks)
    if not _ensure_qdrant_collection(base, collection, **({"patient_record": True} if patient_record else {})):
        if raise_on_error:
            raise RuntimeError("Qdrant collection is not available")
        return 0
    return _upsert_qdrant_points(base, collection, chunks, raise_on_error=raise_on_error)


def upsert_distilled_semantic_chunks(chunks: list[dict[str, Any]]) -> dict[str, Any]:
    """Strictly embed and upsert distilled Skill projection chunks.

    This path never accepts the hash placeholder returned by the compatibility
    embedding APIs. Partial writes are safe to retry because point IDs are
    derived from deterministic chunk IDs.
    """
    settings = get_settings()
    identity = distilled_embedding_identity()
    base_result = {
        "embedding_identity": identity,
        "expected_count": len(chunks),
        "written_count": 0,
        "semantic_ready": False,
    }
    if not chunks:
        return {**base_result, "embedding_status": "empty"}
    if identity is None:
        return {**base_result, "embedding_status": "identity_missing"}
    if settings.vector_backend != "qdrant" or not settings.qdrant_url:
        return {**base_result, "embedding_status": "qdrant_unavailable"}

    base = settings.qdrant_url.rstrip("/")
    collection = settings.qdrant_collection
    if not _ensure_qdrant_collection(base, collection):
        return {**base_result, "embedding_status": "qdrant_unavailable"}

    try:
        configured_batch = int(os.getenv("QDRANT_UPSERT_BATCH_SIZE", "64"))
    except ValueError:
        configured_batch = 64
    batch_size = max(8, min(configured_batch, 256))
    written = 0
    for offset in range(0, len(chunks), batch_size):
        window = chunks[offset : offset + batch_size]
        vectors, status = embed_texts_with_status(
            [str(chunk.get("search_text") or chunk.get("text") or "") for chunk in window],
            model=settings.embedding_model_name,
            split_timeout=True,
        )
        if status != "remote_ok":
            return {**base_result, "written_count": written, "embedding_status": status}
        if not _vectors_are_valid(vectors, expected=len(window), dimension=int(settings.embedding_dim)):
            return {**base_result, "written_count": written, "embedding_status": "invalid_vectors"}

        points = []
        for chunk, vector in zip(window, vectors):
            chunk_id = str(chunk.get("chunk_id") or "").strip()
            if not chunk_id:
                return {**base_result, "written_count": written, "embedding_status": "invalid_chunk"}
            points.append(
                {
                    "id": _point_id(chunk_id),
                    "vector": vector,
                    "payload": _distilled_point_payload(chunk, identity),
                }
            )
        code, _ = _qdrant_request(
            "PUT",
            f"{base}/collections/{collection}/points?wait=true",
            {"points": points},
        )
        if code >= 300:
            return {**base_result, "written_count": written, "embedding_status": "qdrant_error"}
        written += len(points)

    return {
        **base_result,
        "written_count": written,
        "semantic_ready": written == len(chunks),
        "embedding_status": "remote_ok",
    }


def upsert_document_source_semantic_chunks(
    chunks: list[dict[str, Any]],
    *,
    split_timeout: bool = False,
) -> dict[str, Any]:
    """Strictly embed run-scoped source chunks without accepting hash fallback."""
    settings = get_settings()
    identity = distilled_embedding_identity()
    base_result = {
        "embedding_identity": identity,
        "expected_count": len(chunks),
        "written_count": 0,
        "semantic_ready": False,
    }
    if not chunks:
        return {**base_result, "embedding_status": "empty"}
    if any(
        str(chunk.get("source_scope") or "") != "document_source"
        or not str(chunk.get("run_id") or "").strip()
        for chunk in chunks
    ):
        return {**base_result, "embedding_status": "invalid_chunk"}
    if identity is None:
        return {**base_result, "embedding_status": "identity_missing"}
    if settings.vector_backend != "qdrant" or not settings.qdrant_url:
        return {**base_result, "embedding_status": "qdrant_unavailable"}
    base = settings.qdrant_url.rstrip("/")
    collection = settings.qdrant_collection
    if not _ensure_qdrant_collection(base, collection):
        return {**base_result, "embedding_status": "qdrant_unavailable"}

    try:
        configured_batch = int(os.getenv("QDRANT_UPSERT_BATCH_SIZE", "64"))
    except ValueError:
        configured_batch = 64
    batch_size = max(8, min(configured_batch, 256))
    written = 0
    for offset in range(0, len(chunks), batch_size):
        window = chunks[offset : offset + batch_size]
        vectors, status = embed_texts_with_status(
            [str(chunk.get("search_text") or chunk.get("text") or "") for chunk in window],
            model=settings.embedding_model_name,
            split_timeout=split_timeout,
        )
        if status != "remote_ok":
            return {**base_result, "written_count": written, "embedding_status": status}
        if not _vectors_are_valid(vectors, expected=len(window), dimension=int(settings.embedding_dim)):
            return {**base_result, "written_count": written, "embedding_status": "invalid_vectors"}
        points = []
        for chunk, vector in zip(window, vectors):
            chunk_id = str(chunk.get("chunk_id") or "").strip()
            if not chunk_id:
                return {**base_result, "written_count": written, "embedding_status": "invalid_chunk"}
            points.append(
                {
                    "id": _point_id(chunk_id),
                    "vector": vector,
                    "payload": _document_source_point_payload(chunk, identity),
                }
            )
        code, _ = _qdrant_request(
            "PUT",
            f"{base}/collections/{collection}/points?wait=true",
            {"points": points},
        )
        if code >= 300:
            return {**base_result, "written_count": written, "embedding_status": "qdrant_error"}
        written += len(points)
    return {
        **base_result,
        "written_count": written,
        "semantic_ready": written == len(chunks),
        "embedding_status": "remote_ok",
    }


def count_distilled_qdrant_points(
    doc_id: str,
    *,
    embedding_identity: str | None = None,
    deadline_monotonic: float | None = None,
) -> int | None:
    doc_key = str(doc_id or "").strip()
    if not doc_key:
        return 0
    identity = embedding_identity or distilled_embedding_identity()
    if identity is None:
        return 0
    settings = get_settings()
    if settings.vector_backend != "qdrant" or not settings.qdrant_url:
        return None
    payload = {
        "filter": {
            "must": [
                {"key": "doc_id", "match": {"value": doc_key}},
                {"key": "source_scope", "match": {"value": "kb"}},
                {"key": "projection_kind", "match": {"value": DISTILLED_PROJECTION_KIND}},
                {"key": "embedding_identity", "match": {"value": identity}},
            ]
        },
        "exact": True,
    }
    code, data = _qdrant_request(
        "POST",
        f"{settings.qdrant_url.rstrip('/')}/collections/{settings.qdrant_collection}/points/count",
        payload,
        max_retries=1,
        deadline_monotonic=deadline_monotonic,
    )
    if code >= 300:
        raise RuntimeError(f"Qdrant distilled count failed: status={code}")
    result = data.get("result") if isinstance(data, dict) else {}
    return int(result.get("count") or 0) if isinstance(result, dict) else 0


def distilled_vector_health(doc_id: str, *, expected_count: int) -> dict[str, Any]:
    identity = distilled_embedding_identity()
    if identity is None:
        return {
            "retrieval_mode": "lexical_only",
            "semantic_ready": False,
            "embedding_identity": None,
            "expected_vector_count": int(expected_count),
            "actual_vector_count": 0,
            "embedding_status": "identity_missing",
        }
    try:
        actual = count_distilled_qdrant_points(doc_id, embedding_identity=identity)
    except Exception:
        actual = None
    ready = actual is not None and int(expected_count) > 0 and int(actual) == int(expected_count)
    return {
        "retrieval_mode": "hybrid" if ready else "lexical_only",
        "semantic_ready": ready,
        "embedding_identity": identity,
        "expected_vector_count": int(expected_count),
        "actual_vector_count": actual,
        "embedding_status": "remote_ok" if ready else "vectors_unavailable",
    }


def count_qdrant_points_by_doc(
    doc_id: str,
    *,
    source_scope: str = "kb",
    parse_run_id: str | None = None,
    projection_id: str | None = None,
    legacy_null_run: bool = False,
) -> int | None:
    """Return Qdrant point count for a doc, or None when Qdrant is disabled.

    D14: health/readiness compares `doc_id + run_id`, not a doc-level total that
    mixes every historical version. `parse_run_id` pins the active version;
    `legacy_null_run` counts only the pre-canonical points of that document.
    """
    doc_key = str(doc_id or "").strip()
    if not doc_key:
        return 0
    settings = get_settings()
    if settings.vector_backend != "qdrant" or not settings.qdrant_url:
        return None
    base = settings.qdrant_url.rstrip("/")
    collection = settings.qdrant_collection
    must: list[dict[str, Any]] = [
        {"key": "doc_id", "match": {"value": doc_key}},
        {"key": "source_scope", "match": {"value": str(source_scope or "kb")}},
    ]
    run_key = str(parse_run_id or "").strip()
    if run_key:
        must.append({"key": "run_id", "match": {"value": run_key}})
    elif legacy_null_run:
        must.append({"is_empty": {"key": "run_id"}})
    projection_key = str(projection_id or "").strip()
    if projection_key:
        if not run_key:
            raise ValueError("projection_scope_requires_parse_run")
        must.append({"key": "projection_id", "match": {"value": projection_key}})
    payload = {"filter": {"must": must}, "exact": True}
    code, data = _qdrant_request("POST", f"{base}/collections/{collection}/points/count", payload)
    if code >= 300:
        raise RuntimeError(f"Qdrant count failed: status={code}")
    result = data.get("result") if isinstance(data, dict) else {}
    if not isinstance(result, dict):
        return 0
    return int(result.get("count") or 0)


def search_semantic_remote(
    *,
    query: str,
    source_scope: str,
    run_id: str | None = None,
    case_id: str | None = None,
    case_version: int | None = None,
    doc_ids: list[str] | None = None,
    doc_run_pairs: list[tuple[str, str]] | None = None,
    doc_projection_triples: list[tuple[str, str, str]] | None = None,
    lifecycle_scopes: list[tuple[str, str, str, str]] | None = None,
    legacy_doc_ids: list[str] | None = None,
    limit: int = 40,
    require_searchable: bool = False,
    query_vector: list[float] | None = None,
    query_vector_is_authoritative: bool = False,
    deadline_monotonic: float | None = None,
    retrieval_trace: dict[str, Any] | None = None,
) -> list[dict]:
    """Semantic retrieval.

    KB scope mirrors the PG version contract (D9): canonical documents are
    matched as bounded ``(doc_id, run_id, projection_id)`` triples for v3 or
    ``(doc_id, run_id)`` pairs for v2, legacy documents as
    ``doc_id`` + missing/null ``run_id``. A staged version of a canonical
    document therefore cannot surface before its pointer flips, and two `any`
    sets can never cross-match one document's id with another's run.
    """
    if source_scope == "patient_record" and (
        not doc_projection_triples or len(doc_projection_triples) != 1 or
        len(doc_projection_triples[0]) != 3 or not all(doc_projection_triples[0]) or
        doc_ids or doc_run_pairs or legacy_doc_ids or lifecycle_scopes or run_id or case_id):
        return []
    settings = get_settings()
    if settings.vector_backend != "qdrant" or not settings.qdrant_url:
        return []
    if source_scope not in {"case", "kb", "patient_record"}:
        return []

    base = settings.qdrant_url.rstrip("/")
    collection = settings.qdrant_collection
    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        return []
    # A latency-bounded user query is read-only. Collection creation/repair is
    # owned by startup and explicit repair workflows, never by this path.
    if deadline_monotonic is None and not _ensure_qdrant_collection(base, collection):
        return []

    must_filters: list[dict[str, Any]] = [{"key": "source_scope", "match": {"value": source_scope}}]
    if source_scope == "patient_record":
        must_filters.extend({"key": key, "match": {"value": value}} for key, value in
            zip(("doc_id", "run_id", "projection_id"), doc_projection_triples[0]))
        must_filters.append({"key": "is_searchable", "match": {"value": True}})
    if source_scope == "case":
        case_key = str(case_id or "").strip()
        run_key = str(run_id or "").strip()
        if case_key:
            must_filters.append({"key": "case_id", "match": {"value": case_key}})
            if case_version is not None:
                must_filters.append({"key": "case_version", "match": {"value": int(case_version)}})
        elif run_key:
            must_filters.append({"key": "run_id", "match": {"value": run_key}})
        else:
            return []
    # PR5: push doc_ids filter to Qdrant query-time (not post-filter)
    filter_doc_ids = [str(item).strip() for item in (doc_ids or []) if str(item).strip()]
    canonical_pairs = list(
        dict.fromkeys(
            (str(doc).strip(), str(run).strip())
            for doc, run in (doc_run_pairs or [])
            if str(doc).strip() and str(run).strip()
        )
    )
    canonical_triples = list(
        dict.fromkeys(
            (str(doc).strip(), str(run).strip(), str(projection).strip())
            for doc, run, projection in (doc_projection_triples or [])
            if str(doc).strip() and str(run).strip() and str(projection).strip()
        )
    )
    exact_lifecycle_scopes = list(
        dict.fromkeys(
            (
                str(doc).strip(),
                str(tier).strip(),
                str(identity).strip(),
                str(lifecycle_hash).strip(),
            )
            for doc, tier, identity, lifecycle_hash in (lifecycle_scopes or [])
            if str(doc).strip()
            and str(tier).strip()
            and str(identity).strip()
            and str(lifecycle_hash).strip()
        )
    )
    legacy_ids = list(
        dict.fromkeys(str(item).strip() for item in (legacy_doc_ids or []) if str(item).strip())
    )
    version_groups: list[dict[str, Any]] = []
    if source_scope == "kb":
        for doc_id_value, run_id_value, projection_id_value in canonical_triples:
            version_groups.append(
                {
                    "must": [
                        {"key": "doc_id", "match": {"value": doc_id_value}},
                        {"key": "run_id", "match": {"value": run_id_value}},
                        {"key": "projection_id", "match": {"value": projection_id_value}},
                    ]
                }
            )
        for doc_id_value, run_id_value in canonical_pairs:
            version_groups.append(
                {
                    "must": [
                        {"key": "doc_id", "match": {"value": doc_id_value}},
                        {"key": "run_id", "match": {"value": run_id_value}},
                    ]
                }
            )
        for doc_id_value, tier_value, identity_value, lifecycle_hash_value in exact_lifecycle_scopes:
            version_groups.append(
                {
                    "must": [
                        {"key": "doc_id", "match": {"value": doc_id_value}},
                        {"is_empty": {"key": "run_id"}},
                        {"is_empty": {"key": "projection_id"}},
                        {"key": "retrieval_tier", "match": {"value": tier_value}},
                        {"key": "lifecycle_identity", "match": {"value": identity_value}},
                        {"key": "lifecycle_hash", "match": {"value": lifecycle_hash_value}},
                    ]
                }
            )
        if legacy_ids:
            # A legacy point carries no run_id at all, which Qdrant models as an
            # empty field — matching on doc_id alone would also return staged
            # canonical points for the same document.
            version_groups.append(
                {
                    "must": [
                        {"key": "doc_id", "match": {"any": legacy_ids}},
                        {"is_empty": {"key": "run_id"}},
                    ]
                }
            )
        if version_groups:
            # Nested filter inside `must`: satisfy the scope filters AND at least
            # one version group.
            must_filters.append({"should": version_groups})
        elif filter_doc_ids:
            must_filters.append({
                "key": "doc_id",
                "match": {"any": filter_doc_ids},
            })
        else:
            return []
    elif filter_doc_ids:
        must_filters.append({
            "key": "doc_id",
            "match": {"any": filter_doc_ids},
        })
    # Do not add lifecycle_status/is_searchable payload filters here yet:
    # existing Qdrant points may not have those payload keys, and Qdrant `must`
    # filters exclude points with missing fields. KB eligibility is enforced by
    # the upstream active/readable doc_id resolver and the PG FTS branch.

    if query_vector_is_authoritative:
        if not _vectors_are_valid(
            [query_vector] if query_vector is not None else [],
            expected=1,
            dimension=int(settings.embedding_dim),
        ):
            return []
        effective_query_vector = query_vector
    else:
        embedding_timeout = _remaining_embedding_timeout(deadline_monotonic)
        if embedding_timeout == 0.0:
            return []
        try:
            effective_query_vector = (
                _embed(query, timeout=embedding_timeout)
                if embedding_timeout is not None
                else _embed(query)
            )
        except Exception:
            return []
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            return []

    payload: dict[str, Any] = {
        "vector": effective_query_vector,
        "limit": int(max(1, min(limit * 3, 300))),
        "with_payload": True,
    }
    if must_filters:
        payload["filter"] = {"must": must_filters}
        if source_scope == "kb":
            must_not_filters: list[dict[str, Any]] = [
                {
                    "key": "retrieval_tier",
                    "match": {"value": "semantic_search_unit"},
                }
            ]
            # Distilled projections must enter through
            # search_distilled_semantic_remote(), which re-resolves lifecycle
            # and embedding identity from PostgreSQL. A caller that omits that
            # strict path may still use lexical retrieval, but cannot consume
            # the distilled Qdrant projection through this compatibility API.
            if not exact_lifecycle_scopes:
                must_not_filters.append(
                    {
                        "key": "projection_kind",
                        "match": {"value": DISTILLED_PROJECTION_KIND},
                    }
                )
            payload["filter"]["must_not"] = must_not_filters

    qdrant_started = time.monotonic()
    if retrieval_trace is not None:
        retrieval_trace["qdrant_attempted"] = True
    try:
        code, data = _qdrant_request(
            "POST",
            f"{base}/collections/{collection}/points/search",
            payload,
            deadline_monotonic=deadline_monotonic,
        )
    finally:
        if retrieval_trace is not None:
            retrieval_trace["qdrant_ms"] = round(
                retrieval_trace.get("qdrant_ms", 0.0)
                + (time.monotonic() - qdrant_started) * 1000, 1
            )
    if retrieval_trace is not None and (
        code in {408, 504, 598} or data.get("error") == "qdrant_timeout"
    ):
        retrieval_trace["qdrant_timed_out"] = True
    if code >= 300:
        return []
    rows = data.get("result")
    if not isinstance(rows, list):
        return []

    hits: list[dict] = []
    for row in rows:
        chunk_payload = row.get("payload") or {}
        chunk_id = str(chunk_payload.get("chunk_id") or "").strip()
        if not chunk_id:
            continue

        # Canonical payloads are evidence, not normalized search/display text.
        # Whitespace is part of the projection slice and its verified identity.
        text = str(chunk_payload.get("text") or "")
        if not chunk_payload.get("projection_id"):
            text = text.strip()
        hits.append(
            {
                "chunk_id": chunk_id,
                "source_scope": str(chunk_payload.get("source_scope") or source_scope).lower(),
                "run_id": chunk_payload.get("run_id"),
                "case_id": chunk_payload.get("case_id"),
                "case_version": chunk_payload.get("case_version"),
                "doc_id": chunk_payload.get("doc_id"),
                "file_id": chunk_payload.get("file_id"),
                "doc_title": chunk_payload.get("doc_title"),
                "doc_version": chunk_payload.get("doc_version"),
                "page_no": chunk_payload.get("page_no"),
                "paragraph_id": chunk_payload.get("paragraph_id"),
                "text": text,
                "text_hash": chunk_payload.get("text_hash"),
                "evidence_text": text,
                "evidence_text_hash": chunk_payload.get("evidence_text_hash") or chunk_payload.get("text_hash"),
                "search_text_hash": chunk_payload.get("search_text_hash"),
                "projection_id": chunk_payload.get("projection_id"),
                "structure_annotation_id": chunk_payload.get("structure_annotation_id"),
                "source_unit_id": chunk_payload.get("source_unit_id"),
                "semantic_parent_id": chunk_payload.get("semantic_parent_id"),
                "child_order_in_parent": chunk_payload.get("child_order_in_parent"),
                "window_index": chunk_payload.get("window_index"),
                "window_count": chunk_payload.get("window_count"),
                "section_path_json": chunk_payload.get("section_path_json"),
                "structure_source_kind": chunk_payload.get("structure_source_kind"),
                "source_ref": chunk_payload.get("source_ref"),
                "retrieval_tier": chunk_payload.get("retrieval_tier"),
                "lifecycle_identity": chunk_payload.get("lifecycle_identity"),
                "lifecycle_hash": chunk_payload.get("lifecycle_hash"),
                "_semantic_score": float(row.get("score") or 0.0),
            }
        )
        if len(hits) >= int(limit):
            break
    hits.sort(key=lambda item: float(item.get("_semantic_score", 0.0)), reverse=True)
    return hits[:limit]


def search_document_source_semantic_remote(
    *,
    query: str,
    run_ids: list[str],
    limit: int = 40,
    conn: Any | None = None,
    query_vector: list[float] | None = None,
    query_vector_is_authoritative: bool = False,
    query_embedding_status: str | None = None,
    deadline_monotonic: float | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Search source projections by an exact caller-authorized run set."""
    exact_run_ids = list(
        dict.fromkeys(str(value or "").strip() for value in run_ids if str(value or "").strip())
    )
    meta: dict[str, Any] = {
        "retrieval_mode": "lexical_only",
        "semantic_ready": False,
        "embedding_status": "not_started",
        "embedding_identity": distilled_embedding_identity(),
    }
    if not exact_run_ids or not str(query or "").strip():
        return [], meta
    settings = get_settings()
    identity = meta["embedding_identity"]
    if identity is None:
        return [], {**meta, "embedding_status": "identity_missing"}
    if settings.vector_backend != "qdrant" or not settings.qdrant_url:
        return [], {**meta, "embedding_status": "qdrant_unavailable"}
    if query_vector_is_authoritative:
        vectors = [query_vector] if query_vector is not None else []
        status = str(query_embedding_status or "invalid_vectors")
    else:
        embedding_timeout = _remaining_embedding_timeout(deadline_monotonic)
        if embedding_timeout == 0.0:
            return [], {**meta, "embedding_status": "retrieval_deadline_exceeded"}
        vectors, status = embed_texts_with_status(
            [str(query).strip()],
            model=settings.embedding_model_name,
            timeout=embedding_timeout,
        )
    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        return [], {**meta, "embedding_status": "retrieval_deadline_exceeded"}
    if status != "remote_ok" or not _vectors_are_valid(
        vectors,
        expected=1,
        dimension=int(settings.embedding_dim),
    ):
        return [], {**meta, "embedding_status": status if status != "remote_ok" else "invalid_vectors"}
    base = settings.qdrant_url.rstrip("/")
    collection = settings.qdrant_collection
    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        return [], {**meta, "embedding_status": "retrieval_deadline_exceeded"}
    if deadline_monotonic is None and not _ensure_qdrant_collection(base, collection):
        return [], {**meta, "embedding_status": "qdrant_unavailable"}
    code, data = _qdrant_request(
        "POST",
        f"{base}/collections/{collection}/points/search",
        {
            "vector": vectors[0],
            "limit": int(max(1, min(limit * 3, 300))),
            "with_payload": True,
            "filter": {
                "must": [
                    {"key": "source_scope", "match": {"value": "document_source"}},
                    {"key": "run_id", "match": {"any": exact_run_ids}},
                    {"key": "projection_kind", "match": {"value": DOCUMENT_SOURCE_PROJECTION_KIND}},
                    {"key": "embedding_identity", "match": {"value": identity}},
                ]
            },
        },
        deadline_monotonic=deadline_monotonic,
    )
    if code >= 300:
        return [], {**meta, "embedding_status": "qdrant_error"}
    rows = data.get("result") if isinstance(data, dict) else None
    hits: list[dict[str, Any]] = []
    for row in rows if isinstance(rows, list) else []:
        payload = row.get("payload") if isinstance(row, dict) else None
        payload = payload if isinstance(payload, dict) else {}
        chunk_id = str(payload.get("chunk_id") or "").strip()
        run_id = str(payload.get("run_id") or "").strip()
        if not chunk_id or run_id not in exact_run_ids:
            continue
        hits.append(
            {
                "chunk_id": chunk_id,
                "source_scope": "document_source",
                "run_id": run_id,
                "doc_id": payload.get("doc_id"),
                "file_id": payload.get("file_id"),
                "doc_title": payload.get("doc_title"),
                "doc_version": payload.get("doc_version"),
                "page_no": payload.get("page_no"),
                "paragraph_id": payload.get("paragraph_id"),
                "text": str(payload.get("text") or ""),
                "_semantic_score": float(row.get("score") or 0.0),
            }
        )
        if len(hits) >= int(limit):
            break
    if (
        conn is not None
        and hits
        and (
            deadline_monotonic is None
            or time.monotonic() < deadline_monotonic
        )
    ):
        from app.core.database import fetch_all
        from app.retrieval.pg_fts import get_retrieval_chunks_table

        ordered_chunk_ids = [str(hit.get("chunk_id") or "") for hit in hits]
        score_by_chunk = {
            str(hit.get("chunk_id") or ""): float(hit.get("_semantic_score") or 0.0)
            for hit in hits
        }
        table_name = get_retrieval_chunks_table()
        rows = fetch_all(
            conn,
            f"""SELECT chunk_id,source_scope,run_id,doc_id,file_id,doc_title,doc_version,
                       page_no,paragraph_id,chunk_text AS text
                FROM {table_name}
                WHERE chunk_id = ANY(%s)
                  AND run_id = ANY(%s)
                  AND source_scope = 'document_source'""",
            (ordered_chunk_ids, exact_run_ids),
        )
        by_chunk = {str(row.get("chunk_id") or ""): row for row in rows}
        hits = [
            {**by_chunk[chunk_id], "_semantic_score": score_by_chunk[chunk_id]}
            for chunk_id in ordered_chunk_ids
            if chunk_id in by_chunk
        ][: int(limit)]
        if not hits:
            return [], {
                **meta,
                "embedding_status": "index_mismatch",
            }
    return hits, {
        **meta,
        "retrieval_mode": "hybrid",
        "semantic_ready": True,
        "embedding_status": "remote_ok",
    }


def search_distilled_semantic_remote(
    conn: Any,
    *,
    query: str,
    doc_ids: list[str],
    limit: int = 40,
    query_vector: list[float] | None = None,
    query_vector_is_authoritative: bool = False,
    query_embedding_status: str | None = None,
    deadline_monotonic: float | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Search only live distilled projections with real, identity-bound vectors.

    The caller-supplied IDs are never authorization. This function resolves the
    searchable distilled subset from PostgreSQL and hydrates every Qdrant hit
    back from PostgreSQL before returning it.
    """
    requested = list(dict.fromkeys(str(value or "").strip() for value in doc_ids if str(value or "").strip()))
    base_meta: dict[str, Any] = {
        "retrieval_mode": "lexical_only",
        "semantic_ready": False,
        "embedding_status": "not_started",
        "embedding_identity": distilled_embedding_identity(),
        "requested_doc_count": len(requested),
        "searchable_doc_count": 0,
    }
    if not requested or not str(query or "").strip():
        return [], base_meta
    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        return [], {**base_meta, "embedding_status": "retrieval_deadline_exceeded"}

    from app.core.database import fetch_all
    from app.retrieval.pg_fts import get_retrieval_chunks_table
    from app.services.document_distillation_lifecycle_service import projected_kb_doc_id

    allowed_rows = fetch_all(
        conn,
        """
        SELECT doc_id
        FROM kb_documents
        WHERE doc_id = ANY(%s)
          AND source_channel = 'distillation'
          AND is_searchable IS TRUE
          AND index_status = 'success'
        """,
        (requested,),
    )
    searchable = {str(row.get("doc_id") or "") for row in allowed_rows if str(row.get("doc_id") or "")}
    current_rows = fetch_all(
        conn,
        "SELECT version_id FROM distilled_document_versions WHERE lifecycle_status='current'",
    ) if searchable else []
    current_doc_ids = {
        projected_kb_doc_id(str(row.get("version_id") or ""))
        for row in current_rows
        if str(row.get("version_id") or "")
    }
    allowed = [doc_id for doc_id in requested if doc_id in searchable and doc_id in current_doc_ids]
    base_meta["searchable_doc_count"] = len(allowed)
    identity = base_meta["embedding_identity"]
    if not allowed:
        return [], {**base_meta, "embedding_status": "no_searchable_distilled_docs"}
    if identity is None:
        return [], {**base_meta, "embedding_status": "identity_missing"}

    table_name = get_retrieval_chunks_table()
    count_rows = fetch_all(
        conn,
        f"""
        SELECT doc_id,COUNT(*) AS n
        FROM {table_name}
        WHERE doc_id = ANY(%s)
          AND source_scope = 'kb'
          AND lifecycle_status = 'active'
          AND is_searchable IS TRUE
        GROUP BY doc_id
        """,
        (allowed,),
    )
    expected_by_doc = {str(row["doc_id"]): int(row.get("n") or 0) for row in count_rows}
    healthy: list[str] = []
    actual_by_doc: dict[str, int | None] = {}
    try:
        for doc_id in allowed:
            if (
                deadline_monotonic is not None
                and time.monotonic() >= deadline_monotonic
            ):
                return [], {
                    **base_meta,
                    "embedding_status": "retrieval_deadline_exceeded",
                    "expected_vector_count": sum(expected_by_doc.values()),
                    "actual_vector_count": None,
                }
            actual = count_distilled_qdrant_points(
                doc_id,
                embedding_identity=identity,
                deadline_monotonic=deadline_monotonic,
            )
            actual_by_doc[doc_id] = actual
            if actual is not None and expected_by_doc.get(doc_id, 0) > 0 and actual == expected_by_doc[doc_id]:
                healthy.append(doc_id)
    except Exception:
        return [], {
            **base_meta,
            "embedding_status": "qdrant_unavailable",
            "expected_vector_count": sum(expected_by_doc.values()),
            "actual_vector_count": None,
        }
    meta = {
        **base_meta,
        "expected_vector_count": sum(expected_by_doc.values()),
        "actual_vector_count": sum(value or 0 for value in actual_by_doc.values()),
        "healthy_doc_count": len(healthy),
    }
    if not healthy:
        return [], {**meta, "embedding_status": "vectors_unavailable"}

    settings = get_settings()
    if query_vector_is_authoritative:
        vectors = [query_vector] if query_vector is not None else []
        status = str(query_embedding_status or "invalid_vectors")
    else:
        embedding_timeout = _remaining_embedding_timeout(deadline_monotonic)
        if embedding_timeout == 0.0:
            return [], {**meta, "embedding_status": "retrieval_deadline_exceeded"}
        vectors, status = embed_texts_with_status(
            [str(query).strip()],
            model=settings.embedding_model_name,
            timeout=embedding_timeout,
        )
    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        return [], {**meta, "embedding_status": "retrieval_deadline_exceeded"}
    if status != "remote_ok" or not _vectors_are_valid(vectors, expected=1, dimension=int(settings.embedding_dim)):
        return [], {**meta, "embedding_status": status if status != "remote_ok" else "invalid_vectors"}
    if settings.vector_backend != "qdrant" or not settings.qdrant_url:
        return [], {**meta, "embedding_status": "qdrant_unavailable"}

    must_filters = [
        {"key": "source_scope", "match": {"value": "kb"}},
        {"key": "doc_id", "match": {"any": healthy}},
        {"key": "projection_kind", "match": {"value": DISTILLED_PROJECTION_KIND}},
        {"key": "embedding_identity", "match": {"value": identity}},
    ]
    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        return [], {**meta, "embedding_status": "retrieval_deadline_exceeded"}
    code, data = _qdrant_request(
        "POST",
        f"{settings.qdrant_url.rstrip('/')}/collections/{settings.qdrant_collection}/points/search",
        {
            "vector": vectors[0],
            "limit": int(max(1, min(limit * 3, 300))),
            "with_payload": True,
            "filter": {"must": must_filters},
        },
        deadline_monotonic=deadline_monotonic,
    )
    if code >= 300:
        return [], {**meta, "embedding_status": "qdrant_error"}
    result_rows = data.get("result") if isinstance(data, dict) else None
    if not isinstance(result_rows, list):
        result_rows = []

    score_by_chunk: dict[str, float] = {}
    ordered_chunk_ids: list[str] = []
    for row in result_rows:
        payload = row.get("payload") if isinstance(row, dict) else None
        chunk_id = str((payload or {}).get("chunk_id") or "").strip()
        if not chunk_id:
            continue
        if chunk_id not in score_by_chunk:
            ordered_chunk_ids.append(chunk_id)
        score_by_chunk[chunk_id] = max(score_by_chunk.get(chunk_id, 0.0), float(row.get("score") or 0.0))
    if not ordered_chunk_ids:
        return [], {
            **meta,
            "retrieval_mode": "hybrid" if len(healthy) == len(allowed) else "lexical_only",
            "semantic_ready": len(healthy) == len(allowed),
            "embedding_status": "remote_ok",
        }

    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        return [], {**meta, "embedding_status": "retrieval_deadline_exceeded"}
    pg_rows = fetch_all(
        conn,
        f"""
        SELECT chunk_id,source_scope,doc_id,doc_title,doc_version,page_no,paragraph_id,chunk_text AS text
        FROM {table_name}
        WHERE chunk_id = ANY(%s)
          AND doc_id = ANY(%s)
          AND source_scope = 'kb'
          AND lifecycle_status = 'active'
          AND is_searchable IS TRUE
        """,
        (ordered_chunk_ids, healthy),
    )
    by_chunk = {str(row.get("chunk_id") or ""): row for row in pg_rows}
    hits: list[dict[str, Any]] = []
    for chunk_id in ordered_chunk_ids:
        source = by_chunk.get(chunk_id)
        if not source:
            continue
        hits.append({**source, "_semantic_score": score_by_chunk[chunk_id]})
        if len(hits) >= int(limit):
            break
    all_healthy = len(healthy) == len(allowed)
    return hits, {
        **meta,
        "retrieval_mode": "hybrid" if all_healthy else "lexical_only",
        "semantic_ready": all_healthy,
        "embedding_status": "remote_ok",
    }


def delete_qdrant_by_doc(doc_id: str, *, source_scope: str = "kb") -> bool:
    """Delete all Qdrant points for a given doc_id + source_scope.

    Used by reparse/reindex to clear stale vectors before re-indexing.
    Returns True on success, raises on failure.
    """
    import logging
    logger = logging.getLogger(__name__)

    settings = get_settings()
    if settings.vector_backend != "qdrant" or not settings.qdrant_url:
        return True  # No Qdrant configured, nothing to delete
    base = settings.qdrant_url.rstrip("/")
    collection = settings.qdrant_collection

    payload = {
        "filter": {
            "must": [
                {"key": "doc_id", "match": {"value": doc_id}},
                {"key": "source_scope", "match": {"value": source_scope}},
            ]
        }
    }
    # wait=true ensures delete completes before we return, preventing race with
    # subsequent upsert that would otherwise be erased by the deferred delete.
    code, data = _qdrant_request("POST", f"{base}/collections/{collection}/points/delete?wait=true", payload)
    if code >= 300:
        logger.warning("Qdrant delete failed for doc_id=%s: status=%d, response=%s", doc_id, code, data)
        raise RuntimeError(f"Qdrant delete failed: status={code}")
    return True


def delete_qdrant_by_run(
    run_id: str,
    *,
    source_scope: str = "document_source",
    projection_id: str | None = None,
    projection_write_token: str | None = None,
    exclude_token: bool = False,
) -> bool:
    """Delete the exact projection of one parse run.

    D9/D14: the `document_source` scope keeps its historical projection-kind
    guard; the `kb` scope is the canonical path and additionally accepts a
    `projection_write_token`, so a failed lease epoch can be reclaimed without
    touching the epoch that is currently staging (or the old active version).
    """
    run_key = str(run_id or "").strip()
    scope = str(source_scope or "").strip()
    if not run_key or scope not in {"document_source", "kb"}:
        raise ValueError("document_source_run_scope_required")
    settings = get_settings()
    if settings.vector_backend != "qdrant" or not settings.qdrant_url:
        return True
    base = settings.qdrant_url.rstrip("/")
    collection = settings.qdrant_collection
    must: list[dict[str, Any]] = [
        {"key": "run_id", "match": {"value": run_key}},
        {"key": "source_scope", "match": {"value": scope}},
    ]
    must_not: list[dict[str, Any]] = []
    if scope == "document_source":
        must.append({"key": "projection_kind", "match": {"value": DOCUMENT_SOURCE_PROJECTION_KIND}})
    projection_key = str(projection_id or "").strip()
    if projection_key:
        must.append({"key": "projection_id", "match": {"value": projection_key}})
    token = str(projection_write_token or "").strip()
    if token and exclude_token:
        must_not.append({"key": "projection_write_token", "match": {"value": token}})
    elif token:
        must.append({"key": "projection_write_token", "match": {"value": token}})
    query_filter: dict[str, Any] = {"must": must}
    if must_not:
        query_filter["must_not"] = must_not
    code, _ = _qdrant_request(
        "POST",
        f"{base}/collections/{collection}/points/delete?wait=true",
        {"filter": query_filter},
    )
    if code >= 300:
        raise RuntimeError(f"Qdrant source-run delete failed: status={code}")
    return True


def _kb_run_filter(
    run_id: str,
    *,
    projection_id: str | None = None,
    projection_write_token: str | None = None,
) -> dict[str, Any]:
    must: list[dict[str, Any]] = [
        {"key": "run_id", "match": {"value": str(run_id)}},
        {"key": "source_scope", "match": {"value": "kb"}},
    ]
    token = str(projection_write_token or "").strip()
    projection_key = str(projection_id or "").strip()
    if projection_key:
        must.append({"key": "projection_id", "match": {"value": projection_key}})
    if token:
        must.append({"key": "projection_write_token", "match": {"value": token}})
    return {"must": must}


def count_qdrant_points_by_run(
    run_id: str,
    *,
    projection_id: str | None = None,
    projection_write_token: str | None = None,
) -> int | None:
    """Exact-run point count. None means Qdrant is disabled, not zero."""
    run_key = str(run_id or "").strip()
    if not run_key:
        return 0
    settings = get_settings()
    if settings.vector_backend != "qdrant" or not settings.qdrant_url:
        return None
    base = settings.qdrant_url.rstrip("/")
    collection = settings.qdrant_collection
    code, data = _qdrant_request(
        "POST",
        f"{base}/collections/{collection}/points/count",
        {"filter": _kb_run_filter(run_key, projection_id=projection_id, projection_write_token=projection_write_token), "exact": True},
    )
    if code >= 300:
        raise RuntimeError(f"Qdrant count failed: status={code}")
    result = data.get("result") if isinstance(data, dict) else {}
    if not isinstance(result, dict):
        return 0
    return int(result.get("count") or 0)


def scroll_qdrant_chunk_identities_by_run(
    run_id: str,
    *,
    projection_id: str | None = None,
    projection_write_token: str | None = None,
    page_size: int = 512,
    max_points: int = 200_000,
) -> list[dict[str, Any]] | None:
    """Admin-only exact-run scroll used by the three-way gate (§9.2).

    Returns `chunk_id` + `text_hash` + `projection_write_token` for every point of
    the run. None means Qdrant is disabled — an inconclusive gate, not a pass.
    """
    run_key = str(run_id or "").strip()
    if not run_key:
        return []
    settings = get_settings()
    if settings.vector_backend != "qdrant" or not settings.qdrant_url:
        return None
    base = settings.qdrant_url.rstrip("/")
    collection = settings.qdrant_collection
    identities: list[dict[str, Any]] = []
    next_offset: Any = None
    while True:
        payload: dict[str, Any] = {
            "filter": _kb_run_filter(run_key, projection_id=projection_id, projection_write_token=projection_write_token),
            "limit": int(max(1, min(page_size, 1024))),
            "with_payload": True,
            "with_vector": False,
        }
        if next_offset is not None:
            payload["offset"] = next_offset
        code, data = _qdrant_request("POST", f"{base}/collections/{collection}/points/scroll", payload)
        # The first upsert creates a missing collection. Any other 404, or one during
        # pagination, is a read failure.
        if code == 404 and next_offset is None and _is_missing_collection_error(data, collection):
            return []
        if code >= 300:
            raise RuntimeError(f"Qdrant scroll failed: status={code}")
        result = data.get("result") if isinstance(data, dict) else {}
        points = result.get("points") if isinstance(result, dict) else None
        if not isinstance(points, list) or not points:
            break
        for point in points:
            point_payload = point.get("payload") or {}
            chunk_id = str(point_payload.get("chunk_id") or "").strip()
            if not chunk_id:
                continue
            identities.append(
                {
                    "point_id": str(point.get("id") or ""),
                    "chunk_id": chunk_id,
                    "text_hash": point_payload.get("text_hash"),
                    "evidence_text_hash": point_payload.get("evidence_text_hash") or point_payload.get("text_hash"),
                    "search_text_hash": point_payload.get("search_text_hash"),
                    "source_unit_id": point_payload.get("source_unit_id"),
                    "semantic_parent_id": point_payload.get("semantic_parent_id"),
                    "child_order_in_parent": point_payload.get("child_order_in_parent"),
                    "projection_id": point_payload.get("projection_id"),
                    "source_ref": point_payload.get("source_ref"),
                    "projection_write_token": point_payload.get("projection_write_token"),
                }
            )
            if len(identities) >= max_points:
                return identities
        next_offset = result.get("next_page_offset") if isinstance(result, dict) else None
        if next_offset is None:
            break
    return identities


def read_qdrant_projection_points(projection_id: str, *, expected_count: int) -> list[dict[str, Any]] | None:
    """Read actual vectors and payloads, including foreign tokens in this projection."""
    settings = get_settings()
    if settings.vector_backend != "qdrant" or not settings.qdrant_url:
        return None
    endpoint = f"{settings.qdrant_url.rstrip('/')}/collections/{settings.qdrant_collection}"
    code, data = _qdrant_request("GET", endpoint, None)
    if code != 200:
        raise RuntimeError("Qdrant collection readback unavailable")
    size = data["result"]["config"]["params"]["vectors"]["size"]
    if type(size) is not int or size <= 0:
        raise RuntimeError("Qdrant vector schema unavailable")
    query = {"filter": {"must": [{"key": "projection_id", "match": {"value": projection_id}}]},
             "limit": 128, "with_payload": True, "with_vector": True}
    points = []
    offsets = set()
    while True:
        code, data = _qdrant_request("POST", endpoint + "/points/scroll", query)
        if code != 200:
            raise RuntimeError("Qdrant projection readback unavailable")
        result = data["result"]
        batch = result["points"]
        if not isinstance(batch, list) or any(not isinstance(p, dict) or not isinstance(p.get("vector"), list)
                                              or len(p["vector"]) != size for p in batch):
            raise RuntimeError("Qdrant vector schema mismatch")
        points.extend(batch)
        if len(points) > expected_count:
            raise RuntimeError("Qdrant projection membership mismatch")
        offset = result.get("next_page_offset")
        if offset is None:
            return points
        if not batch or offset in offsets:
            raise RuntimeError("Qdrant projection membership mismatch")
        offsets.add(offset)
        query["offset"] = offset
