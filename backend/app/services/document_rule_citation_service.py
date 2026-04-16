from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.core.database import fetch_all, loads_json

_RULE_REF_RE = re.compile(r"(规则)\s*0*(\d{1,4})|(指标(?:名称)?)\s*0*(\d{1,3})")
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.*\S)\s*$")
_TEXT_SUFFIXES = {".md", ".markdown", ".txt"}
_RULE_REF_PREFIXES = ("规则", "指标")


def normalize_rule_ref(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    match = _RULE_REF_RE.search(text)
    if not match:
        return text.replace(" ", "")
    if match.group(1):
        return f"规则{int(match.group(2)):04d}"
    return f"指标{int(match.group(4))}"


def _looks_like_rule_ref(value: str) -> bool:
    return any(value.startswith(prefix) for prefix in _RULE_REF_PREFIXES)


def _normalize_rule_ref_candidates(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        normalized = normalize_rule_ref(text)
        if _looks_like_rule_ref(normalized):
            return normalized
    return ""


def _normalize_inline_text(value: Any, *, max_chars: int = 260) -> str:
    collapsed = " ".join(str(value or "").split()).strip()
    if not collapsed:
        return ""
    return collapsed[:max_chars].strip()


def _entry_dedupe_key(rule_ref: str, entry: dict[str, Any]) -> tuple[str, str, str, str, int, str]:
    anchor = entry.get("source_anchor") if isinstance(entry.get("source_anchor"), dict) else {}
    return (
        rule_ref,
        str(entry.get("source_type") or "").strip(),
        str(entry.get("doc_title") or "").strip(),
        str(entry.get("quote_text") or "").strip(),
        int(entry.get("line_no") or anchor.get("line_no") or 0),
        str(anchor.get("path") or anchor.get("file_id") or anchor.get("kb_doc_id") or "").strip(),
    )


def _read_text_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _iter_text_reference_files(input_dir: Path) -> list[Path]:
    if not input_dir.is_dir():
        return []
    files: list[Path] = []
    for path in sorted(input_dir.iterdir()):
        if not path.is_file():
            continue
        if path.name.endswith(".parsed.txt"):
            continue
        if path.suffix.lower() not in _TEXT_SUFFIXES:
            continue
        files.append(path)
    return files


def _build_excerpt(lines: list[str], start_index: int, *, max_lines: int = 5, max_chars: int = 260) -> str:
    parts: list[str] = []
    blank_streak = 0
    for index in range(start_index, min(len(lines), start_index + max_lines)):
        line = lines[index].strip()
        if not line:
            blank_streak += 1
            if len(parts) >= 2 or blank_streak >= 2:
                break
            continue
        blank_streak = 0
        if index > start_index and _HEADING_RE.match(line):
            break
        if index > start_index and _RULE_REF_RE.search(line):
            break
        parts.append(line)
        if len(" ".join(parts)) >= max_chars:
            break
    excerpt = " ".join(parts)
    return excerpt[:max_chars].strip()


def build_rule_citation_registry_from_rule_asset_rows(
    rows: list[dict[str, Any]],
    *,
    max_entries_per_rule: int = 3,
) -> dict[str, list[dict[str, Any]]]:
    registry: dict[str, list[dict[str, Any]]] = {}
    seen_keys: set[tuple[str, str, str, str, int, str]] = set()

    for row in rows:
        if not isinstance(row, dict):
            continue
        source_trace = loads_json(row.get("source_trace_json"), {})
        if not isinstance(source_trace, dict):
            source_trace = {}
        raw_row = source_trace.get("raw_row")
        raw_row_text = ""
        if isinstance(raw_row, dict):
            raw_row_text = " | ".join(
                str(value or "").strip()
                for value in raw_row.values()
                if str(value or "").strip()
            )

        normalized = _normalize_rule_ref_candidates(
            row.get("rule_code"),
            row.get("rule_name"),
            row.get("source_text"),
            raw_row_text,
        )
        if not normalized:
            continue

        sheet_name = str(
            row.get("source_sheet_name")
            or source_trace.get("sheet_name")
            or ""
        ).strip()
        row_number = int(
            row.get("source_row_number")
            or source_trace.get("row_number")
            or 0
        )
        heading = str(source_trace.get("heading") or row.get("rule_name") or "").strip()
        if not heading and sheet_name and row_number > 0:
            heading = f"{sheet_name}#R{row_number}"
        elif not heading and sheet_name:
            heading = sheet_name

        doc_title = str(
            row.get("kb_doc_title")
            or row.get("source_original_name")
            or row.get("collection_name")
            or row.get("rule_name")
            or ""
        ).strip()
        quote_text = _normalize_inline_text(
            row.get("source_text")
            or raw_row_text
            or row.get("rule_name")
        )
        entry = {
            "source_type": "rule_asset_source",
            "rule_id": str(row.get("rule_id") or "").strip(),
            "rule_code": str(row.get("rule_code") or "").strip(),
            "collection_id": str(row.get("collection_id") or "").strip(),
            "collection_name": str(row.get("collection_name") or "").strip(),
            "doc_title": doc_title,
            "heading": heading or normalized,
            "line_no": row_number,
            "quote_text": quote_text,
            "source_anchor": {
                "file_id": str(row.get("source_file_id") or "").strip() or None,
                "kb_doc_id": str(row.get("kb_doc_id") or "").strip() or None,
                "sheet_name": sheet_name or None,
                "row_number": row_number or None,
            },
            "source_trace": source_trace,
        }
        dedupe_key = _entry_dedupe_key(normalized, entry)
        if dedupe_key in seen_keys:
            continue
        seen_keys.add(dedupe_key)
        registry.setdefault(normalized, []).append(entry)

    for rule_ref, entries in list(registry.items()):
        registry[rule_ref] = entries[:max_entries_per_rule]
    return registry


def build_rule_citation_registry_from_directory(
    input_dir: Path,
    *,
    max_entries_per_rule: int = 3,
) -> dict[str, list[dict[str, Any]]]:
    registry: dict[str, list[dict[str, Any]]] = {}
    seen_keys: set[tuple[str, str, int]] = set()

    for path in _iter_text_reference_files(input_dir):
        text = _read_text_file(path)
        if not text.strip():
            continue
        lines = text.splitlines()
        current_heading = ""
        doc_title = path.name

        for index, raw_line in enumerate(lines):
            line = raw_line.strip()
            if not line:
                continue
            heading_match = _HEADING_RE.match(line)
            if heading_match:
                current_heading = heading_match.group(1).strip()

            matches = list(_RULE_REF_RE.finditer(line))
            if not matches:
                continue

            excerpt = _build_excerpt(lines, index)
            for match in matches:
                normalized = normalize_rule_ref(match.group(0))
                if not normalized:
                    continue
                key = (normalized, doc_title, index + 1)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                entry = {
                    "source_type": "reference_kb",
                    "doc_title": doc_title,
                    "heading": current_heading or line,
                    "line_no": index + 1,
                    "quote_text": excerpt or line,
                    "source_anchor": {
                        "path": str(path),
                        "line_no": index + 1,
                        "heading": current_heading or None,
                    },
                }
                registry.setdefault(normalized, []).append(entry)

    for rule_ref, entries in list(registry.items()):
        registry[rule_ref] = entries[:max_entries_per_rule]
    return registry


def merge_rule_citation_registries(
    *registries: dict[str, list[dict[str, Any]]] | None,
    max_entries_per_rule: int = 3,
) -> dict[str, list[dict[str, Any]]]:
    merged: dict[str, list[dict[str, Any]]] = {}
    seen: set[tuple[str, str, str, str, int, str]] = set()

    for registry in registries:
        if not isinstance(registry, dict):
            continue
        for rule_ref, entries in registry.items():
            normalized = normalize_rule_ref(rule_ref)
            if not _looks_like_rule_ref(normalized):
                continue
            for entry in entries or []:
                if not isinstance(entry, dict):
                    continue
                dedupe_key = _entry_dedupe_key(normalized, entry)
                if dedupe_key in seen:
                    continue
                seen.add(dedupe_key)
                bucket = merged.setdefault(normalized, [])
                if len(bucket) < max_entries_per_rule:
                    bucket.append(dict(entry))
    return merged


def load_rule_citation_registry_from_db(
    conn: Any,
    *,
    capability_type: str | None = None,
    collection_ids: list[str] | None = None,
    rule_ids: list[str] | None = None,
    max_entries_per_rule: int = 3,
) -> dict[str, list[dict[str, Any]]]:
    selected_rule_ids = [
        str(item or "").strip()
        for item in (rule_ids or [])
        if str(item or "").strip()
    ]
    selected_collection_ids = [
        str(item or "").strip()
        for item in (collection_ids or [])
        if str(item or "").strip()
    ]
    try:
        if selected_rule_ids:
            rows = fetch_all(
                conn,
                """
                SELECT ra.rule_id, ra.collection_id, rc.collection_name, ra.rule_code, ra.rule_name,
                       ras.source_file_id, ras.kb_doc_id, ras.source_sheet_name, ras.source_row_number,
                       ras.source_text, ras.source_trace_json,
                       kd.doc_title AS kb_doc_title,
                       COALESCE(sf.original_name, kbf.original_name) AS source_original_name
                FROM rule_assets ra
                JOIN rule_collections rc ON rc.collection_id = ra.collection_id
                JOIN rule_asset_sources ras ON ras.rule_id = ra.rule_id
                LEFT JOIN kb_documents kd ON kd.doc_id = ras.kb_doc_id
                LEFT JOIN files sf ON sf.file_id = ras.source_file_id
                LEFT JOIN files kbf ON kbf.file_id = kd.source_file_id
                WHERE ra.status = 'published'
                  AND rc.status = 'published'
                  AND ra.scope = 'case'
                  AND ra.rule_id = ANY(%s)
                ORDER BY rc.collection_name ASC, ra.rule_code ASC, ras.created_at ASC
                """,
                (selected_rule_ids,),
            )
        elif selected_collection_ids:
            rows = fetch_all(
                conn,
                """
                SELECT ra.rule_id, ra.collection_id, rc.collection_name, ra.rule_code, ra.rule_name,
                       ras.source_file_id, ras.kb_doc_id, ras.source_sheet_name, ras.source_row_number,
                       ras.source_text, ras.source_trace_json,
                       kd.doc_title AS kb_doc_title,
                       COALESCE(sf.original_name, kbf.original_name) AS source_original_name
                FROM rule_assets ra
                JOIN rule_collections rc ON rc.collection_id = ra.collection_id
                JOIN rule_asset_sources ras ON ras.rule_id = ra.rule_id
                LEFT JOIN kb_documents kd ON kd.doc_id = ras.kb_doc_id
                LEFT JOIN files sf ON sf.file_id = ras.source_file_id
                LEFT JOIN files kbf ON kbf.file_id = kd.source_file_id
                WHERE ra.status = 'published'
                  AND rc.status = 'published'
                  AND ra.scope = 'case'
                  AND ra.collection_id = ANY(%s)
                ORDER BY rc.collection_name ASC, ra.rule_code ASC, ras.created_at ASC
                """,
                (selected_collection_ids,),
            )
        else:
            normalized_capability = str(capability_type or "").strip()
            if not normalized_capability:
                return {}
            rows = fetch_all(
                conn,
                """
                SELECT ra.rule_id, ra.collection_id, rc.collection_name, ra.rule_code, ra.rule_name,
                       ras.source_file_id, ras.kb_doc_id, ras.source_sheet_name, ras.source_row_number,
                       ras.source_text, ras.source_trace_json,
                       kd.doc_title AS kb_doc_title,
                       COALESCE(sf.original_name, kbf.original_name) AS source_original_name
                FROM rule_assets ra
                JOIN rule_collections rc ON rc.collection_id = ra.collection_id
                JOIN rule_asset_sources ras ON ras.rule_id = ra.rule_id
                LEFT JOIN kb_documents kd ON kd.doc_id = ras.kb_doc_id
                LEFT JOIN files sf ON sf.file_id = ras.source_file_id
                LEFT JOIN files kbf ON kbf.file_id = kd.source_file_id
                WHERE ra.status = 'published'
                  AND rc.status = 'published'
                  AND ra.scope = 'case'
                  AND (ra.capability_type IS NULL OR ra.capability_type = %s)
                ORDER BY rc.collection_name ASC, ra.rule_code ASC, ras.created_at ASC
                """,
                (normalized_capability,),
            )
    except Exception:
        return {}
    return build_rule_citation_registry_from_rule_asset_rows(
        rows,
        max_entries_per_rule=max_entries_per_rule,
    )


def resolve_rule_citation(
    rule_ref: Any,
    registry: dict[str, list[dict[str, Any]]] | None,
) -> dict[str, Any] | None:
    normalized = normalize_rule_ref(rule_ref)
    if not normalized or not isinstance(registry, dict):
        return None
    candidates = [item for item in (registry.get(normalized) or []) if isinstance(item, dict)]
    if not candidates:
        return None

    def _score(entry: dict[str, Any]) -> tuple[int, int]:
        doc_title = str(entry.get("doc_title") or "")
        source_type = str(entry.get("source_type") or "")
        score = 0
        if source_type == "rule_asset_source":
            score += 3
        if normalized.startswith("规则") and "规则" in doc_title:
            score += 2
        if normalized.startswith("指标") and ("指标" in doc_title or "规范" in doc_title):
            score += 2
        if str(entry.get("quote_text") or "").strip():
            score += 1
        line_no = int(entry.get("line_no") or 0)
        return (score, -line_no if line_no else 0)

    return sorted(candidates, key=_score, reverse=True)[0]
