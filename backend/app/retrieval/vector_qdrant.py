from __future__ import annotations

import hashlib
import json
import math
import os
import re
import urllib.error
import urllib.request
from typing import Any

from app.core.config import get_settings
from app.llm.embedding import embed_single, embed_texts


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


def _embed(text: str) -> list[float]:
    """Generate embedding via Qwen3-Embedding (or hash fallback)."""
    return embed_single(text)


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
        score = _cosine(query_vec, _embed(item.get("text", "")))
        enriched = dict(item)
        enriched["_semantic_score"] = float(score)
        scored.append(enriched)

    scored.sort(key=lambda x: x.get("_semantic_score", 0.0), reverse=True)
    return scored[:limit]


def _qdrant_request(method: str, url: str, payload: dict[str, Any] | None, *, max_retries: int = 3) -> tuple[int, dict[str, Any]]:
    settings = get_settings()
    headers = {"Content-Type": "application/json"}
    if settings.qdrant_api_key:
        headers["api-key"] = settings.qdrant_api_key

    body = None if payload is None else json.dumps(payload).encode("utf-8")

    last_code = 599
    last_data: dict[str, Any] = {}

    for attempt in range(max_retries):
        req = urllib.request.Request(url=url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=settings.qdrant_timeout_seconds) as resp:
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
        except Exception:
            last_code = 599
            last_data = {}

        if attempt < max_retries - 1:
            import time
            time.sleep(min(2 ** attempt, 8))

    return last_code, last_data


def _point_id(chunk_id: str) -> int:
    digest = hashlib.sha1(chunk_id.encode("utf-8")).hexdigest()
    return int(digest[:15], 16)


def _ensure_qdrant_collection(base_url: str, collection: str) -> bool:
    cache_key = f"{base_url}|{collection}"
    if cache_key in _QDRANT_READY:
        return True

    on_disk = os.getenv("QDRANT_ON_DISK", "true").strip().lower() in {"1", "true", "yes", "on"}
    dim = _get_embed_dim()
    payload = {"vectors": {"size": dim, "distance": "Cosine", "on_disk": on_disk}}
    if on_disk:
        payload["hnsw_config"] = {"on_disk": True}
    code, data = _qdrant_request("PUT", f"{base_url}/collections/{collection}", payload)
    if code < 300 or code == 409:
        _QDRANT_READY.add(cache_key)
        return True

    message = json.dumps(data, ensure_ascii=False)
    if "already exists" in message.lower():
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

        # Batch embed all texts in this window at once
        texts = [str(chunk.get("text") or "") for _, chunk in window]
        vectors = embed_texts(texts)
        if len(vectors) != len(window):
            # Fallback: embed individually if batch result size mismatches
            vectors = [_embed(t) for t in texts]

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
                "text": str(chunk.get("text") or "")[:1200],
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
        return 0
    base = settings.qdrant_url.rstrip("/")
    collection = settings.qdrant_collection
    if not _ensure_qdrant_collection(base, collection):
        if raise_on_error:
            raise RuntimeError("Qdrant collection is not available")
        return 0
    return _upsert_qdrant_points(base, collection, chunks, raise_on_error=raise_on_error)


def count_qdrant_points_by_doc(doc_id: str, *, source_scope: str = "kb") -> int | None:
    """Return Qdrant point count for a doc, or None when Qdrant is disabled."""
    doc_key = str(doc_id or "").strip()
    if not doc_key:
        return 0
    settings = get_settings()
    if settings.vector_backend != "qdrant" or not settings.qdrant_url:
        return None
    base = settings.qdrant_url.rstrip("/")
    collection = settings.qdrant_collection
    payload = {
        "filter": {
            "must": [
                {"key": "doc_id", "match": {"value": doc_key}},
                {"key": "source_scope", "match": {"value": str(source_scope or "kb")}},
            ]
        },
        "exact": True,
    }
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
    limit: int = 40,
    require_searchable: bool = False,
) -> list[dict]:
    settings = get_settings()
    if settings.vector_backend != "qdrant" or not settings.qdrant_url:
        return []
    if source_scope not in {"case", "kb"}:
        return []

    base = settings.qdrant_url.rstrip("/")
    collection = settings.qdrant_collection
    if not _ensure_qdrant_collection(base, collection):
        return []

    must_filters: list[dict[str, Any]] = [{"key": "source_scope", "match": {"value": source_scope}}]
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
    if source_scope == "kb" and filter_doc_ids:
        must_filters.append({
            "key": "doc_id",
            "match": {"any": filter_doc_ids},
        })
    # Do not add lifecycle_status/is_searchable payload filters here yet:
    # existing Qdrant points may not have those payload keys, and Qdrant `must`
    # filters exclude points with missing fields. KB eligibility is enforced by
    # the upstream active/readable doc_id resolver and the PG FTS branch.

    payload: dict[str, Any] = {
        "vector": _embed(query),
        "limit": int(max(1, min(limit * 3, 300))),
        "with_payload": True,
    }
    if must_filters:
        payload["filter"] = {"must": must_filters}

    code, data = _qdrant_request("POST", f"{base}/collections/{collection}/points/search", payload)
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

        text = str(chunk_payload.get("text") or "").strip()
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
                "_semantic_score": float(row.get("score") or 0.0),
            }
        )
        if len(hits) >= int(limit):
            break
    hits.sort(key=lambda item: float(item.get("_semantic_score", 0.0)), reverse=True)
    return hits[:limit]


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
