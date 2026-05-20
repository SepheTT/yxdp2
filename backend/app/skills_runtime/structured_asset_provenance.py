from __future__ import annotations

import hashlib
from typing import Any


def _text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def quote_hash(value: Any) -> str:
    text = _text(value)
    if not text:
        return ""
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_source_refs(asset: dict[str, Any]) -> list[dict[str, Any]]:
    raw_refs = asset.get("source_refs")
    refs: list[dict[str, Any]] = []
    if isinstance(raw_refs, list):
        refs.extend(item for item in raw_refs if isinstance(item, dict))

    legacy_source = asset.get("source")
    if isinstance(legacy_source, dict):
        refs.append(legacy_source)

    normalized: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for ref in refs:
        quote = _text(ref.get("quote_text") or ref.get("text") or ref.get("source_text"))
        item = {
            "doc_id": _text(ref.get("doc_id")),
            "doc_title": _text(ref.get("doc_title") or ref.get("title")),
            "doc_version": _text(ref.get("doc_version") or ref.get("version")),
            "section": _text(ref.get("section") or ref.get("heading")),
            "page_no": ref.get("page_no") if isinstance(ref.get("page_no"), int) else None,
            "paragraph_id": _text(ref.get("paragraph_id")),
            "source_chunk_id": _text(ref.get("source_chunk_id") or ref.get("chunk_id")),
            "quote_text": quote,
            "quote_hash": _text(ref.get("quote_hash")) or quote_hash(quote),
            "source_type": _text(ref.get("source_type")),
        }
        key = (
            item["doc_id"],
            item["doc_title"],
            item["source_chunk_id"],
            item["paragraph_id"],
        )
        if key in seen:
            continue
        seen.add(key)
        normalized.append(item)
    return normalized


def matched_asset(
    *,
    asset_type: str,
    asset_id: str,
    label: str = "",
    asset: dict[str, Any] | None = None,
    summary: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = {
        "asset_type": _text(asset_type),
        "asset_id": _text(asset_id),
        "label": _text(label),
        "summary": _text(summary),
        "source_refs": normalize_source_refs(asset or {}),
    }
    if extra:
        payload.update(extra)
    return payload


def evidence_candidates_from_matched_assets(
    matched_assets: list[dict[str, Any]],
    *,
    rule_ref: str = "",
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str, str]] = set()
    for asset in matched_assets:
        asset_type = _text(asset.get("asset_type"))
        asset_id = _text(asset.get("asset_id"))
        summary = _text(asset.get("summary") or asset.get("label"))
        for index, ref in enumerate(asset.get("source_refs") or [], start=1):
            if not isinstance(ref, dict):
                continue
            doc_id = _text(ref.get("doc_id"))
            doc_title = _text(ref.get("doc_title"))
            chunk_id = _text(ref.get("source_chunk_id"))
            paragraph_id = _text(ref.get("paragraph_id") or ref.get("section"))
            quote = _text(ref.get("quote_text")) or summary
            key = (asset_type, asset_id, doc_id, chunk_id, paragraph_id)
            if key in seen:
                continue
            seen.add(key)
            has_kb_location = bool(doc_id and (chunk_id or paragraph_id))
            candidate = {
                "_evidence_source": "kb",
                "source_scope": "kb",
                "source_kind": "kb",
                "source_id": doc_id,
                "doc_id": doc_id,
                "doc_title": doc_title,
                "doc_version": _text(ref.get("doc_version")) or "structured_asset",
                "page_no": ref.get("page_no") if isinstance(ref.get("page_no"), int) else None,
                "paragraph_id": paragraph_id,
                "text": quote,
                "retrieval_score": 1.15 if has_kb_location else 0.72,
                "rule_ref": _text(rule_ref),
                "structured_asset_ref": {
                    "asset_type": asset_type,
                    "asset_id": asset_id,
                    "label": _text(asset.get("label")),
                    "doc_id": doc_id,
                    "doc_title": doc_title,
                    "section": _text(ref.get("section")),
                    "paragraph_id": paragraph_id,
                    "source_chunk_id": chunk_id,
                    "source_type": _text(ref.get("source_type")),
                    "quote_hash": _text(ref.get("quote_hash")) or quote_hash(quote),
                },
            }
            if chunk_id:
                candidate["chunk_id"] = chunk_id
                candidate["source_chunk_id"] = chunk_id
            candidates.append(candidate)
    candidates.sort(
        key=lambda item: (
            bool(_text(item.get("source_id") or item.get("doc_id"))),
            bool(_text(item.get("source_chunk_id") or item.get("chunk_id"))),
            bool(_text(item.get("paragraph_id"))),
            float(item.get("retrieval_score") or 0.0),
        ),
        reverse=True,
    )
    return candidates
