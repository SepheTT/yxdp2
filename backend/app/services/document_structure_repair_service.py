"""Audited manual repair of a detected missing table.

The repair record is immutable input. Lifecycle state remains owned by the
canonical ingest request and the active parse/projection pointers.
"""
from __future__ import annotations

import copy
import json
import re
import unicodedata
import uuid
from pathlib import Path
from typing import Any

from app.core.database import dumps_json, execute, fetch_one, loads_json, utc_now_iso
from app.core.storage import FileResolverError, require_local_path
from app.services import document_ingest_contract as contract
from app.services import document_mineru_ir_service as mineru_ir
from app.services.document_distillation_scope import canonical_hash, sha256_uri
from app.services.document_ir_repository_service import load_document_ir
from app.services.document_parsed_content_service import get_structure_candidate
from app.services.document_parsed_content_service import get_figure_content
from app.services.document_parsed_content_service import table_source_identity_hash
from app.services.document_structure_contract import (
    CELL_SOURCE_BLANK,
    CELL_SOURCE_VALUE,
    GRAPH_ACCEPTED,
    GRAPH_STRUCTURED,
    graph_qa_eligible,
    validate_figure_graph,
)
from app.services.document_structure_serialization_service import (
    linearize_figure_graph,
    render_figure_mermaid,
)


MAX_ROWS = 200
MAX_COLUMNS = 20
MAX_CELL_CHARS = 4_000
MAX_PAYLOAD_BYTES = 256 * 1024
INHERIT_MARKER = "^"
MAX_FIGURE_NODES = 200
MAX_FIGURE_EDGES = 400
FIGURE_NODE_KINDS = frozenset({"start", "process", "decision", "terminal", "annotation", "unknown"})


class DocumentStructureRepairError(ValueError):
    def __init__(
        self,
        code: str,
        *,
        status: int = 422,
        detail: dict[str, Any] | None = None,
    ):
        super().__init__(code)
        self.code = code
        self.status = status
        self.detail = detail


def _normalize_text(value: Any) -> str:
    return re.sub(
        r"[ \t]+\n",
        "\n",
        str(value or "").replace("\r\n", "\n").replace("\r", "\n"),
    ).strip()


def _alignment_key(value: Any) -> str:
    without_latex_commands = re.sub(r"\\[A-Za-z]+", "", str(value or ""))
    normalized = unicodedata.normalize("NFKC", without_latex_commands).casefold()
    return "".join(
        character
        for character in normalized
        if unicodedata.category(character)[:1] in {"L", "N"}
    )


def _exact_alignment_key(value: Any) -> str:
    """Preserve clinical operators, decimal punctuation, units and suffixes."""
    normalized = unicodedata.normalize("NFKC", str(value or ""))
    replacements = {
        r"\geq": "≥",
        r"\ge": "≥",
        r"\leq": "≤",
        r"\le": "≤",
        r"\pm": "±",
        r"\%": "%",
    }
    for source, target in replacements.items():
        normalized = normalized.replace(source, target)
    normalized = re.sub(r"\\(?:mathrm|text|operatorname)\s*\{([^{}]*)\}", r"\1", normalized)
    normalized = re.sub(r"\\[,;:!]", "", normalized)
    normalized = normalized.replace(r"\(", "").replace(r"\)", "")
    normalized = normalized.replace(r"\[", "").replace(r"\]", "").replace("$", "")
    normalized = normalized.replace("{", "").replace("}", "")
    return "".join(character for character in normalized if not character.isspace())


def normalize_table_repair_payload(payload: dict[str, Any]) -> dict[str, Any]:
    caption = [_normalize_text(value) for value in payload.get("caption") or [] if _normalize_text(value)]
    footnote = [_normalize_text(value) for value in payload.get("footnote") or [] if _normalize_text(value)]
    raw_matrix = payload.get("matrix")
    if not isinstance(raw_matrix, list) or len(raw_matrix) < 2 or len(raw_matrix) > MAX_ROWS:
        raise DocumentStructureRepairError("table_matrix_row_count_invalid")
    matrix: list[list[str]] = []
    column_count = 0
    for raw_row in raw_matrix:
        if not isinstance(raw_row, list):
            raise DocumentStructureRepairError("table_matrix_row_invalid")
        row = [_normalize_text(value) for value in raw_row]
        if not column_count:
            column_count = len(row)
        if column_count < 2 or column_count > MAX_COLUMNS or len(row) != column_count:
            raise DocumentStructureRepairError("table_matrix_not_rectangular")
        if any(len(value) > MAX_CELL_CHARS for value in row):
            raise DocumentStructureRepairError("table_cell_too_large")
        matrix.append(row)
    if any(value == INHERIT_MARKER for value in matrix[0]):
        raise DocumentStructureRepairError("table_header_cannot_inherit")
    if any(not value for value in matrix[0]):
        raise DocumentStructureRepairError("table_header_required")
    for row_index in range(1, len(matrix)):
        for column_index, value in enumerate(matrix[row_index]):
            if value == INHERIT_MARKER:
                cursor = row_index - 1
                while cursor >= 0 and matrix[cursor][column_index] == INHERIT_MARKER:
                    cursor -= 1
                if cursor < 0 or not matrix[cursor][column_index]:
                    raise DocumentStructureRepairError("table_inherit_origin_missing")
    normalized = {"caption": caption, "matrix": matrix, "footnote": footnote}
    if len(json.dumps(normalized, ensure_ascii=False).encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise DocumentStructureRepairError("table_repair_payload_too_large")
    return normalized


def _normalize_bbox(value: Any) -> list[float] | None:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise DocumentStructureRepairError("figure_graph_bbox_invalid")
    try:
        bbox = [float(number) for number in value]
    except (TypeError, ValueError) as exc:
        raise DocumentStructureRepairError("figure_graph_bbox_invalid") from exc
    if (
        any(number < 0 or number > 1000 for number in bbox)
        or bbox[0] >= bbox[2]
        or bbox[1] >= bbox[3]
    ):
        raise DocumentStructureRepairError("figure_graph_bbox_invalid")
    return bbox


def normalize_figure_graph_repair_payload(
    payload: dict[str, Any],
    *,
    figure_id: str,
) -> dict[str, Any]:
    raw_nodes = payload.get("nodes")
    raw_edges = payload.get("edges")
    if not isinstance(raw_nodes, list) or not 2 <= len(raw_nodes) <= MAX_FIGURE_NODES:
        raise DocumentStructureRepairError("figure_graph_node_count_invalid")
    if not isinstance(raw_edges, list) or not 1 <= len(raw_edges) <= MAX_FIGURE_EDGES:
        raise DocumentStructureRepairError("figure_graph_edge_count_invalid")
    nodes: list[dict[str, Any]] = []
    node_ids: set[str] = set()
    for raw in raw_nodes:
        if not isinstance(raw, dict):
            raise DocumentStructureRepairError("figure_graph_node_invalid")
        node_id = str(raw.get("node_id") or "").strip()
        text = _normalize_text(raw.get("text"))
        node_kind = str(raw.get("node_kind") or "unknown").strip().lower()
        if not node_id or len(node_id) > 200 or node_id in node_ids:
            raise DocumentStructureRepairError("figure_graph_node_id_invalid")
        if not text or len(text) > 1000:
            raise DocumentStructureRepairError("figure_graph_node_text_invalid")
        if node_kind not in FIGURE_NODE_KINDS:
            raise DocumentStructureRepairError("figure_graph_node_kind_invalid")
        node_ids.add(node_id)
        nodes.append(
            {
                "figure_id": figure_id,
                "node_id": node_id,
                "node_kind": node_kind,
                "text": text,
                "text_hash": sha256_uri(text),
                "bbox": _normalize_bbox(raw.get("bbox")),
            }
        )
    edges: list[dict[str, Any]] = []
    edge_ids: set[str] = set()
    outgoing: dict[str, list[dict[str, Any]]] = {}
    for raw in raw_edges:
        if not isinstance(raw, dict):
            raise DocumentStructureRepairError("figure_graph_edge_invalid")
        edge_id = str(raw.get("edge_id") or "").strip()
        source = str(raw.get("from_node_id") or "").strip()
        target = str(raw.get("to_node_id") or "").strip()
        condition = _normalize_text(raw.get("condition_label"))
        if not edge_id or len(edge_id) > 200 or edge_id in edge_ids:
            raise DocumentStructureRepairError("figure_graph_edge_id_invalid")
        if source not in node_ids or target not in node_ids or source == target:
            raise DocumentStructureRepairError("figure_graph_edge_reference_invalid")
        if len(condition) > 500:
            raise DocumentStructureRepairError("figure_graph_condition_too_large")
        edge_ids.add(edge_id)
        edge = {
            "figure_id": figure_id,
            "edge_id": edge_id,
            "from_node_id": source,
            "to_node_id": target,
            "condition_label": condition,
            "label_hash": sha256_uri(condition) if condition else "",
            "source_bbox": _normalize_bbox(raw.get("source_bbox")),
        }
        edges.append(edge)
        outgoing.setdefault(source, []).append(edge)
    node_by_id = {str(node["node_id"]): node for node in nodes}
    for source, source_edges in outgoing.items():
        if len(source_edges) < 2:
            continue
        node_by_id[source]["node_kind"] = "decision"
        if any(not edge["condition_label"] for edge in source_edges):
            raise DocumentStructureRepairError("figure_graph_decision_condition_required")
        if len({str(edge["to_node_id"]) for edge in source_edges}) != len(source_edges):
            raise DocumentStructureRepairError("figure_graph_decision_target_duplicate")
    starts = [str(node["node_id"]) for node in nodes if node["node_kind"] == "start"]
    terminals = {str(node["node_id"]) for node in nodes if node["node_kind"] == "terminal"}
    if not starts or not terminals:
        raise DocumentStructureRepairError("figure_graph_start_terminal_required")
    reachable = set(starts)
    frontier = list(starts)
    while frontier:
        source = frontier.pop()
        for edge in outgoing.get(source, []):
            target = str(edge["to_node_id"])
            if target not in reachable:
                reachable.add(target)
                frontier.append(target)
    if not terminals.intersection(reachable):
        raise DocumentStructureRepairError("figure_graph_terminal_unreachable")
    normalized = {
        "caption": [_normalize_text(value) for value in payload.get("caption") or [] if _normalize_text(value)],
        "notes": [_normalize_text(value) for value in payload.get("notes") or [] if _normalize_text(value)],
        "nodes": nodes,
        "edges": edges,
    }
    if len(json.dumps(normalized, ensure_ascii=False).encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise DocumentStructureRepairError("figure_graph_payload_too_large")
    validation = validate_figure_graph({"figure_id": figure_id}, nodes, edges)
    if not validation["valid"]:
        raise DocumentStructureRepairError(
            "figure_graph_validation_failed",
            detail={"errors": validation["errors"]},
        )
    normalized["graph_hash"] = validation["graph_hash"]
    return normalized


def _page_word_receipts(
    source_path: Path,
    *,
    page_no: int,
    fragments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    try:
        import fitz  # type: ignore

        with fitz.open(str(source_path)) as document:
            if page_no < 1 or page_no > len(document):
                raise DocumentStructureRepairError("source_page_unavailable")
            page_words = list(document[page_no - 1].get_text("words") or [])
    except DocumentStructureRepairError:
        raise
    except (OSError, RuntimeError, ValueError, TypeError) as exc:
        raise DocumentStructureRepairError("source_text_layer_unavailable") from exc
    words = [
        {
            "text": str(word[4] or ""),
            "key": _alignment_key(word[4]),
            "exact_key": _exact_alignment_key(word[4]),
            "block_no": int(word[5]),
            "line_no": int(word[6]),
            "word_no": int(word[7]),
        }
        for word in page_words
        if len(word) >= 8 and _alignment_key(word[4])
    ]
    if not words:
        raise DocumentStructureRepairError("source_text_layer_unavailable")
    source_page_text = " ".join(str(word[4] or "") for word in page_words if len(word) >= 5)
    source_page_text_hash = sha256_uri(source_page_text)
    receipts: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for source_fragment in fragments:
        fragment = str(source_fragment.get("text") or "")
        key = _alignment_key(fragment)
        exact_key = _exact_alignment_key(fragment)
        if not key or not exact_key or exact_key in seen_keys:
            continue
        seen_keys.add(exact_key)
        match: tuple[int, int] | None = None
        for start in range(len(words)):
            combined = ""
            for end in range(start, len(words)):
                combined += words[end]["exact_key"]
                if len(combined) > len(exact_key):
                    break
                if combined == exact_key:
                    match = (start, end)
                    break
            if match is not None:
                break
        if match is None:
            raise DocumentStructureRepairError(
                "source_text_not_verified",
                detail={
                    "code": "source_text_not_verified",
                    "location": dict(source_fragment.get("location") or {}),
                },
            )
        start_word, end_word = words[match[0]], words[match[1]]
        receipts.append(
            {
                "page_no": page_no,
                "native_word_span": {
                    "start": [start_word["block_no"], start_word["line_no"], start_word["word_no"]],
                    "end": [end_word["block_no"], end_word["line_no"], end_word["word_no"]],
                },
                "source_page_text_hash": source_page_text_hash,
                "normalized_fragment_hash": sha256_uri(key),
                "exact_fragment_hash": sha256_uri(exact_key),
                "fragment_text_hash": sha256_uri(fragment),
            }
        )
    return receipts


def _multi_page_word_receipts(
    source_path: Path,
    *,
    page_numbers: list[int],
    fragments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Verify every edited fragment against one of the table's source pages."""
    normalized_pages = list(dict.fromkeys(int(page) for page in page_numbers if int(page) > 0))
    if not normalized_pages:
        raise DocumentStructureRepairError("source_page_unavailable")
    try:
        import fitz  # type: ignore

        page_indexes: list[tuple[int, list[dict[str, Any]], str]] = []
        with fitz.open(str(source_path)) as document:
            for page_no in normalized_pages:
                if page_no > len(document):
                    raise DocumentStructureRepairError("source_page_unavailable")
                page_words = list(document[page_no - 1].get_text("words") or [])
                words = [
                    {
                        "text": str(word[4] or ""),
                        "exact_key": _exact_alignment_key(word[4]),
                        "block_no": int(word[5]),
                        "line_no": int(word[6]),
                        "word_no": int(word[7]),
                    }
                    for word in page_words
                    if len(word) >= 8 and _alignment_key(word[4])
                ]
                source_page_text = " ".join(
                    str(word[4] or "") for word in page_words if len(word) >= 5
                )
                page_indexes.append((page_no, words, sha256_uri(source_page_text)))
    except DocumentStructureRepairError:
        raise
    except (OSError, RuntimeError, ValueError, TypeError) as exc:
        raise DocumentStructureRepairError("source_text_layer_unavailable") from exc
    if not any(words for _page_no, words, _page_hash in page_indexes):
        raise DocumentStructureRepairError("source_text_layer_unavailable")

    receipts: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for source_fragment in fragments:
        fragment = str(source_fragment.get("text") or "")
        key = _alignment_key(fragment)
        exact_key = _exact_alignment_key(fragment)
        if not key or not exact_key or exact_key in seen_keys:
            continue
        seen_keys.add(exact_key)
        receipt: dict[str, Any] | None = None
        for page_no, words, source_page_text_hash in page_indexes:
            match: tuple[int, int] | None = None
            for start in range(len(words)):
                combined = ""
                for end in range(start, len(words)):
                    combined += words[end]["exact_key"]
                    if len(combined) > len(exact_key):
                        break
                    if combined == exact_key:
                        match = (start, end)
                        break
                if match is not None:
                    break
            if match is None:
                continue
            start_word, end_word = words[match[0]], words[match[1]]
            receipt = {
                "page_no": page_no,
                "native_word_span": {
                    "start": [start_word["block_no"], start_word["line_no"], start_word["word_no"]],
                    "end": [end_word["block_no"], end_word["line_no"], end_word["word_no"]],
                },
                "source_page_text_hash": source_page_text_hash,
                "normalized_fragment_hash": sha256_uri(key),
                "exact_fragment_hash": sha256_uri(exact_key),
                "fragment_text_hash": sha256_uri(fragment),
            }
            break
        if receipt is None:
            raise DocumentStructureRepairError(
                "source_text_not_verified",
                detail={
                    "code": "source_text_not_verified",
                    "location": dict(source_fragment.get("location") or {}),
                },
            )
        receipts.append(receipt)
    return receipts


def _existing_table_source_receipts(
    source_path: Path,
    *,
    table: dict[str, Any],
    source_identity_hash: str,
    source_file_sha256: str,
) -> list[dict[str, Any]]:
    """Bind a manual table replacement to its immutable source object.

    Existing table values may contain parser-normalized notation (for example
    LaTeX superscripts) that cannot be matched byte-for-byte against the PDF
    text layer.  Requiring every submitted value to round-trip through that
    text layer makes even an unchanged, human-reviewed table impossible to
    save.  The repair is therefore bound to the exact active table identity,
    source PDF hash, pages, crop identity and parser source ids.  The edited
    payload and actor remain immutable in the repair record.
    """
    raw_page_numbers = table.get("page_numbers") or (
        [table.get("page_no")] if table.get("page_no") is not None else []
    )
    try:
        page_numbers = list(
            dict.fromkeys(int(value) for value in raw_page_numbers if int(value) > 0)
        )
    except (TypeError, ValueError) as exc:
        raise DocumentStructureRepairError("source_page_unavailable") from exc
    if not page_numbers:
        raise DocumentStructureRepairError("source_page_unavailable")
    try:
        import fitz  # type: ignore

        with fitz.open(str(source_path)) as document:
            if any(page_no > len(document) for page_no in page_numbers):
                raise DocumentStructureRepairError("source_page_unavailable")
    except DocumentStructureRepairError:
        raise
    except (OSError, RuntimeError, ValueError, TypeError) as exc:
        raise DocumentStructureRepairError("source_file_unavailable") from exc

    return [
        {
            "source_kind": "existing_table_source",
            "verification_mode": "admin_visual_review",
            "table_id": str(table.get("table_id") or ""),
            "page_numbers": page_numbers,
            "source_file_sha256": str(source_file_sha256 or ""),
            "base_table_source_identity_hash": str(source_identity_hash or ""),
            "table_asset_hash": str(table.get("table_asset_hash") or ""),
            "fragment_bboxes": copy.deepcopy(table.get("fragment_bboxes") or []),
            "source_item_ids": sorted(
                str(value) for value in table.get("source_item_ids") or [] if str(value)
            ),
            "source_fragment_ids": sorted(
                str(value) for value in table.get("source_fragment_ids") or [] if str(value)
            ),
        }
    ]


def _source_fragments(payload: dict[str, Any]) -> list[dict[str, Any]]:
    values = [
        {
            "text": value,
            "location": {"field": "caption", "index": index},
        }
        for index, value in enumerate(payload.get("caption") or [], start=1)
    ]
    values.extend(
        {
            "text": value,
            "location": {
                "field": "matrix",
                "row": row_index,
                "column": column_index,
            },
        }
        for row_index, row in enumerate(payload.get("matrix") or [], start=1)
        for column_index, value in enumerate(row, start=1)
        if value and value != INHERIT_MARKER
    )
    values.extend(
        {
            "text": value,
            "location": {"field": "footnote", "index": index},
        }
        for index, value in enumerate(payload.get("footnote") or [], start=1)
    )
    return values


def create_table_structure_repair(
    conn: Any,
    file_row: dict[str, Any],
    *,
    source_item_id: str,
    expected_parse_run_id: str,
    expected_document_ir_hash: str,
    expected_raw_artifact_hash: str,
    expected_candidate_hash: str,
    payload: dict[str, Any],
    created_by: str,
) -> dict[str, Any]:
    if contract.unified_ingest_mode() != contract.MODE_ACTIVE:
        raise DocumentStructureRepairError("structure_repair_activation_disabled", status=409)
    candidate = get_structure_candidate(conn, file_row, source_item_id=source_item_id)
    expected = {
        "parse_run_id": str(expected_parse_run_id or ""),
        "document_ir_hash": str(expected_document_ir_hash or ""),
        "raw_artifact_hash": str(expected_raw_artifact_hash or ""),
        "candidate_hash": str(expected_candidate_hash or ""),
    }
    actual = {
        "parse_run_id": str(candidate.get("parse_run_id") or ""),
        "document_ir_hash": str(candidate.get("document_ir_hash") or ""),
        "raw_artifact_hash": str(candidate.get("raw_artifact_hash") or ""),
        "candidate_hash": str(candidate.get("candidate_hash") or ""),
    }
    if expected != actual:
        raise DocumentStructureRepairError("parsed_content_version_changed", status=409)
    normalized = normalize_table_repair_payload(payload)
    try:
        source_path = require_local_path(file_row)
    except FileResolverError as exc:
        raise DocumentStructureRepairError("source_file_unavailable", status=422) from exc
    try:
        candidate_page_no = int(candidate.get("page_no"))
    except (TypeError, ValueError) as exc:
        raise DocumentStructureRepairError("source_page_unavailable") from exc
    if candidate_page_no < 1:
        raise DocumentStructureRepairError("source_page_unavailable")
    receipts = _page_word_receipts(
        source_path,
        page_no=candidate_page_no,
        fragments=_source_fragments(normalized),
    )
    source_file_sha256 = str(
        file_row.get("file_sha256") or candidate.get("source_file_sha256") or ""
    )
    identity = {
        "source_document_id": str(file_row.get("doc_id") or candidate.get("source_document_id") or ""),
        "source_file_id": str(file_row.get("file_id") or ""),
        "source_file_sha256": source_file_sha256,
        "base_parse_run_id": actual["parse_run_id"],
        "base_document_ir_hash": actual["document_ir_hash"],
        "raw_artifact_hash": actual["raw_artifact_hash"],
        "source_item_id": str(source_item_id),
        "source_blocks": candidate.get("derived_blocks") or [],
        "candidate_hash": actual["candidate_hash"],
        "repair_kind": "table",
        "repair_payload": normalized,
        "source_span_receipts": receipts,
        "repair_contract_version": contract.STRUCTURE_REPAIR_CONTRACT_VERSION,
    }
    repair_hash = canonical_hash(identity)
    existing = fetch_one(
        conn,
        """SELECT repair_id FROM document_structure_repairs
            WHERE source_document_id=%s AND base_parse_run_id=%s
              AND source_item_id=%s AND repair_hash=%s""",
        (
            identity["source_document_id"],
            identity["base_parse_run_id"],
            identity["source_item_id"],
            repair_hash,
        ),
    )
    repair_id = str((existing or {}).get("repair_id") or "") or "dsr_" + uuid.uuid4().hex
    if not existing:
        execute(
            conn,
            """INSERT INTO document_structure_repairs(
                 repair_id,source_document_id,source_file_id,source_file_sha256,
                 base_parse_run_id,base_document_ir_hash,raw_artifact_hash,
                 source_item_id,source_blocks_json,candidate_hash,repair_kind,
                 repair_payload_json,source_span_receipts_json,repair_hash,created_by,created_at)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'table',%s,%s,%s,%s,%s)""",
            (
                repair_id,
                identity["source_document_id"],
                identity["source_file_id"],
                source_file_sha256,
                identity["base_parse_run_id"],
                identity["base_document_ir_hash"],
                identity["raw_artifact_hash"],
                identity["source_item_id"],
                dumps_json(identity["source_blocks"]),
                identity["candidate_hash"],
                dumps_json(normalized),
                dumps_json(receipts),
                repair_hash,
                str(created_by),
                utc_now_iso(),
            ),
        )
    request = fetch_one(
        conn,
        """SELECT request_id,request_status FROM document_ingest_requests
            WHERE structure_repair_id=%s ORDER BY created_at DESC LIMIT 1""",
        (repair_id,),
    )
    if not request or str(request.get("request_status") or "") in {
        contract.REQUEST_FAILED,
        contract.REQUEST_PARTIAL,
    }:
        from app.services.document_ingest_request_service import IngestRequestConflict
        from app.services.kb_service import IngestEnqueueError, enqueue_canonical_ingest

        try:
            enqueue_canonical_ingest(
                conn,
                doc_id=identity["source_document_id"],
                operation_kind=contract.OPERATION_STRUCTURE_REPAIR,
                created_by=str(created_by),
                structure_repair_id=repair_id,
                job_action="structure-repair",
            )
        except IngestRequestConflict as exc:
            raise DocumentStructureRepairError(
                "document_ingest_in_progress",
                status=409,
            ) from exc
        except IngestEnqueueError:
            # The canonical enqueue path has already persisted a terminal failed
            # request. Return that auditable state instead of turning a recoverable
            # delivery failure into an opaque API 500.
            pass
    return get_structure_repair(conn, file_row, repair_id=repair_id)


def create_existing_table_structure_repair(
    conn: Any,
    file_row: dict[str, Any],
    *,
    table_id: str,
    expected_parse_run_id: str,
    expected_document_ir_hash: str,
    expected_table_source_identity_hash: str,
    payload: dict[str, Any],
    created_by: str,
) -> dict[str, Any]:
    """Create an immutable replacement for one already-detected table."""
    if contract.unified_ingest_mode() != contract.MODE_ACTIVE:
        raise DocumentStructureRepairError("structure_repair_activation_disabled", status=409)
    parse_run_id = str(file_row.get("active_parse_run_id") or "")
    if not parse_run_id or parse_run_id != str(expected_parse_run_id or ""):
        raise DocumentStructureRepairError("parsed_content_version_changed", status=409)
    loaded = load_document_ir(conn, parse_run_id)
    document_ir = loaded.get("document_ir") or {}
    document_ir_hash = str(document_ir.get("ir_hash") or "")
    source_identity_hash = table_source_identity_hash(document_ir, table_id)
    if (
        document_ir_hash != str(expected_document_ir_hash or "")
        or source_identity_hash != str(expected_table_source_identity_hash or "")
    ):
        raise DocumentStructureRepairError("parsed_content_version_changed", status=409)
    table = next(
        (
            item
            for item in document_ir.get("tables") or []
            if str(item.get("table_id") or "") == str(table_id or "")
        ),
        None,
    )
    if not table:
        raise DocumentStructureRepairError("table_not_found", status=404)
    normalized = normalize_table_repair_payload(payload)
    try:
        source_path = require_local_path(file_row)
    except FileResolverError as exc:
        raise DocumentStructureRepairError("source_file_unavailable", status=422) from exc
    receipts = _existing_table_source_receipts(
        source_path,
        table=table,
        source_identity_hash=source_identity_hash,
        source_file_sha256=str(
            file_row.get("file_sha256") or document_ir.get("source_file_sha256") or ""
        ),
    )
    source_file_sha256 = str(file_row.get("file_sha256") or document_ir.get("source_file_sha256") or "")
    source_marker = {
        "source_kind": "existing_table",
        "table_id": str(table_id),
        "table_source_identity_hash": source_identity_hash,
    }
    identity = {
        "source_document_id": str(file_row.get("doc_id") or loaded.get("source_document_id") or ""),
        "source_file_id": str(file_row.get("file_id") or ""),
        "source_file_sha256": source_file_sha256,
        "base_parse_run_id": parse_run_id,
        "base_document_ir_hash": document_ir_hash,
        "raw_artifact_hash": str(loaded.get("raw_artifact_hash") or ""),
        "source_item_id": str(table_id),
        "source_blocks": [source_marker],
        "candidate_hash": source_identity_hash,
        "repair_kind": "table",
        "repair_source_kind": "existing_table",
        "repair_payload": normalized,
        "source_span_receipts": receipts,
        "repair_contract_version": contract.STRUCTURE_REPAIR_CONTRACT_VERSION,
    }
    repair_hash = canonical_hash(identity)
    existing = fetch_one(
        conn,
        """SELECT repair_id FROM document_structure_repairs
            WHERE source_document_id=%s AND base_parse_run_id=%s
              AND source_item_id=%s AND repair_hash=%s""",
        (
            identity["source_document_id"],
            identity["base_parse_run_id"],
            identity["source_item_id"],
            repair_hash,
        ),
    )
    repair_id = str((existing or {}).get("repair_id") or "") or "dsr_" + uuid.uuid4().hex
    if not existing:
        execute(
            conn,
            """INSERT INTO document_structure_repairs(
                 repair_id,source_document_id,source_file_id,source_file_sha256,
                 base_parse_run_id,base_document_ir_hash,raw_artifact_hash,
                 source_item_id,source_blocks_json,candidate_hash,repair_kind,
                 repair_payload_json,source_span_receipts_json,repair_hash,created_by,created_at)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'table',%s,%s,%s,%s,%s)""",
            (
                repair_id,
                identity["source_document_id"],
                identity["source_file_id"],
                source_file_sha256,
                identity["base_parse_run_id"],
                identity["base_document_ir_hash"],
                identity["raw_artifact_hash"],
                identity["source_item_id"],
                dumps_json(identity["source_blocks"]),
                identity["candidate_hash"],
                dumps_json(normalized),
                dumps_json(receipts),
                repair_hash,
                str(created_by),
                utc_now_iso(),
            ),
        )
    request = fetch_one(
        conn,
        """SELECT request_id,request_status FROM document_ingest_requests
            WHERE structure_repair_id=%s ORDER BY created_at DESC LIMIT 1""",
        (repair_id,),
    )
    if not request or str(request.get("request_status") or "") in {
        contract.REQUEST_FAILED,
        contract.REQUEST_PARTIAL,
    }:
        from app.services.document_ingest_request_service import IngestRequestConflict
        from app.services.kb_service import IngestEnqueueError, enqueue_canonical_ingest

        try:
            enqueue_canonical_ingest(
                conn,
                doc_id=identity["source_document_id"],
                operation_kind=contract.OPERATION_STRUCTURE_REPAIR,
                created_by=str(created_by),
                structure_repair_id=repair_id,
                job_action="structure-repair",
            )
        except IngestRequestConflict as exc:
            raise DocumentStructureRepairError("document_ingest_in_progress", status=409) from exc
        except IngestEnqueueError:
            pass
    return get_structure_repair(conn, file_row, repair_id=repair_id)


def create_figure_graph_structure_repair(
    conn: Any,
    file_row: dict[str, Any],
    *,
    figure_id: str,
    expected_parse_run_id: str,
    expected_document_ir_hash: str,
    expected_graph_hash: str,
    expected_asset_hash: str,
    payload: dict[str, Any],
    created_by: str,
) -> dict[str, Any]:
    """Create an immutable edited-graph repair; never mutate a reviewed graph in place."""
    if contract.unified_ingest_mode() != contract.MODE_ACTIVE:
        raise DocumentStructureRepairError("structure_repair_activation_disabled", status=409)
    parse_run_id = str(file_row.get("active_parse_run_id") or "")
    if not parse_run_id or parse_run_id != str(expected_parse_run_id or ""):
        raise DocumentStructureRepairError("parsed_content_version_changed", status=409)
    loaded = load_document_ir(conn, parse_run_id)
    document_ir = loaded.get("document_ir") or {}
    figure = get_figure_content(conn, file_row, figure_id)
    actual = {
        "document_ir_hash": str(document_ir.get("ir_hash") or ""),
        "graph_hash": str(figure.get("graph_hash") or ""),
        "asset_hash": str(figure.get("asset_hash") or ""),
    }
    expected = {
        "document_ir_hash": str(expected_document_ir_hash or ""),
        "graph_hash": str(expected_graph_hash or ""),
        "asset_hash": str(expected_asset_hash or ""),
    }
    if expected != actual:
        raise DocumentStructureRepairError("parsed_content_version_changed", status=409)
    if str(figure.get("graph_extraction_status") or "") not in {"structured", "needs_human_review"}:
        raise DocumentStructureRepairError("figure_structure_not_repairable", status=422)
    normalized = normalize_figure_graph_repair_payload(payload, figure_id=str(figure_id))
    source_file_sha256 = str(file_row.get("file_sha256") or "")
    raw_artifact_hash = str(loaded.get("raw_artifact_hash") or "")
    source_blocks = [
        {"block_id": str(value)}
        for value in figure.get("source_block_ids") or []
        if str(value)
    ]
    receipts = [
        {
            "source_kind": "figure_crop_asset",
            "figure_id": str(figure_id),
            "page_no": figure.get("page_no"),
            "asset_hash": actual["asset_hash"],
            "base_graph_hash": actual["graph_hash"],
            "source_file_sha256": source_file_sha256,
        }
    ]
    identity = {
        "source_document_id": str(file_row.get("doc_id") or ""),
        "source_file_id": str(file_row.get("file_id") or file_row.get("source_file_id") or ""),
        "source_file_sha256": source_file_sha256,
        "base_parse_run_id": parse_run_id,
        "base_document_ir_hash": actual["document_ir_hash"],
        "raw_artifact_hash": raw_artifact_hash,
        "source_item_id": str(figure_id),
        "source_blocks": source_blocks,
        "candidate_hash": actual["graph_hash"],
        "repair_kind": "figure_graph",
        "repair_payload": normalized,
        "source_span_receipts": receipts,
        "repair_contract_version": contract.STRUCTURE_REPAIR_CONTRACT_VERSION,
    }
    repair_hash = canonical_hash(identity)
    existing = fetch_one(
        conn,
        """SELECT repair_id FROM document_structure_repairs
            WHERE source_document_id=%s AND base_parse_run_id=%s
              AND source_item_id=%s AND repair_hash=%s""",
        (
            identity["source_document_id"],
            identity["base_parse_run_id"],
            identity["source_item_id"],
            repair_hash,
        ),
    )
    repair_id = str((existing or {}).get("repair_id") or "") or "dsr_" + uuid.uuid4().hex
    if not existing:
        execute(
            conn,
            """INSERT INTO document_structure_repairs(
                 repair_id,source_document_id,source_file_id,source_file_sha256,
                 base_parse_run_id,base_document_ir_hash,raw_artifact_hash,
                 source_item_id,source_blocks_json,candidate_hash,repair_kind,
                 repair_payload_json,source_span_receipts_json,repair_hash,created_by,created_at)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'figure_graph',%s,%s,%s,%s,%s)""",
            (
                repair_id,
                identity["source_document_id"],
                identity["source_file_id"],
                source_file_sha256,
                parse_run_id,
                actual["document_ir_hash"],
                raw_artifact_hash,
                str(figure_id),
                dumps_json(source_blocks),
                actual["graph_hash"],
                dumps_json(normalized),
                dumps_json(receipts),
                repair_hash,
                str(created_by),
                utc_now_iso(),
            ),
        )
    request = fetch_one(
        conn,
        """SELECT request_id,request_status FROM document_ingest_requests
            WHERE structure_repair_id=%s ORDER BY created_at DESC LIMIT 1""",
        (repair_id,),
    )
    if not request or str(request.get("request_status") or "") in {
        contract.REQUEST_FAILED,
        contract.REQUEST_PARTIAL,
    }:
        from app.services.document_ingest_request_service import IngestRequestConflict
        from app.services.kb_service import IngestEnqueueError, enqueue_canonical_ingest

        try:
            enqueue_canonical_ingest(
                conn,
                doc_id=identity["source_document_id"],
                operation_kind=contract.OPERATION_STRUCTURE_REPAIR,
                created_by=str(created_by),
                structure_repair_id=repair_id,
                job_action="figure-graph-repair",
            )
        except IngestRequestConflict as exc:
            raise DocumentStructureRepairError("document_ingest_in_progress", status=409) from exc
        except IngestEnqueueError:
            pass
    return get_structure_repair(conn, file_row, repair_id=repair_id)


def get_structure_repair(
    conn: Any,
    file_row: dict[str, Any],
    *,
    repair_id: str,
) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """SELECT r.*,q.request_id,q.request_status,q.last_completed_stage,
                  q.failure_stage,q.failure_code,q.failure_detail
             FROM document_structure_repairs r
             LEFT JOIN LATERAL (
               SELECT * FROM document_ingest_requests q0
                WHERE q0.structure_repair_id=r.repair_id
                ORDER BY q0.created_at DESC LIMIT 1
             ) q ON TRUE
            WHERE r.repair_id=%s AND r.source_document_id=%s""",
        (str(repair_id), str(file_row.get("doc_id") or "")),
    )
    if not row:
        raise DocumentStructureRepairError("structure_repair_not_found", status=404)
    request_id = str(row.get("request_id") or "")
    result_parse = fetch_one(
        conn,
        """SELECT parse_run_id FROM document_parse_runs
            WHERE origin_ingest_request_id=%s ORDER BY created_at DESC LIMIT 1""",
        (request_id,),
    ) if request_id else None
    result_parse_run_id = str((result_parse or {}).get("parse_run_id") or "") or None
    result_projection = fetch_one(
        conn,
        """SELECT projection_id,status FROM document_retrieval_projections
            WHERE parse_run_id=%s ORDER BY created_at DESC LIMIT 1""",
        (result_parse_run_id,),
    ) if result_parse_run_id else None
    document = fetch_one(
        conn,
        """SELECT active_parse_run_id,active_retrieval_projection_id
             FROM kb_documents WHERE doc_id=%s""",
        (str(row.get("source_document_id") or ""),),
    ) or {}
    request_status = str(row.get("request_status") or "queued")
    if (
        request_status == contract.REQUEST_SUCCESS
        and result_parse_run_id
        and result_parse_run_id == str(document.get("active_parse_run_id") or "")
        and str((result_projection or {}).get("projection_id") or "")
        == str(document.get("active_retrieval_projection_id") or "")
    ):
        status = "active"
    elif request_status == contract.REQUEST_SUCCESS:
        # A completed repair is only current while its exact parse/projection
        # pair remains active. A later reparse or rollback must terminate UI
        # polling as stale instead of leaking the internal request status.
        status = "stale"
    elif request_status == contract.REQUEST_PARTIAL:
        status = "blocked"
    elif request_status == contract.REQUEST_FAILED and str(row.get("failure_code") or "").startswith("structure_repair_stale"):
        status = "stale"
    else:
        status = request_status
    return {
        "repair_id": row.get("repair_id"),
        "repair_kind": row.get("repair_kind"),
        "request_id": request_id or None,
        "status": status,
        "request_status": request_status,
        "last_completed_stage": row.get("last_completed_stage"),
        "failure_stage": row.get("failure_stage"),
        "failure_code": row.get("failure_code"),
        "failure_detail": row.get("failure_detail"),
        "base_parse_run_id": row.get("base_parse_run_id"),
        "result_parse_run_id": result_parse_run_id,
        "result_projection_id": (result_projection or {}).get("projection_id"),
        "created_at": row.get("created_at"),
    }


def _manual_table(
    *,
    repair: dict[str, Any],
    candidate: dict[str, Any],
    payload: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    repair_id = str(repair["repair_id"])
    repair_hash = str(repair["repair_hash"])
    table_id = "dtable_" + canonical_hash([repair_id, repair_hash])[7:31]
    page_no = int(candidate.get("page_no") or 0)
    matrix = payload["matrix"]
    resolved_orders = [
        int(block.get("order_index") or 0)
        for block in candidate.get("resolved_blocks") or []
    ]
    resolved_page_orders = [
        int(block.get("page_order_index") or block.get("order_index") or 0)
        for block in candidate.get("resolved_blocks") or []
    ]
    order_index = min(resolved_orders, default=0)
    page_order_index = min(resolved_page_orders, default=order_index)
    cells: list[dict[str, Any]] = []
    for row_index, row in enumerate(matrix, start=1):
        for column_index, value in enumerate(row, start=1):
            if value == INHERIT_MARKER:
                continue
            rowspan = 1
            for following in range(row_index, len(matrix)):
                if matrix[following][column_index - 1] != INHERIT_MARKER:
                    break
                rowspan += 1
            cell_id = "dcell_" + canonical_hash(
                [table_id, row_index, column_index, rowspan, value]
            )[7:31]
            cells.append(
                {
                    "cell_id": cell_id,
                    "table_id": table_id,
                    "page_no": page_no,
                    "row_index": row_index,
                    "column_index": column_index,
                    "rowspan": rowspan,
                    "colspan": 1,
                    "is_header": row_index == 1,
                    "text": value,
                    "cell_value_state": CELL_SOURCE_VALUE if value else CELL_SOURCE_BLANK,
                    "text_hash": sha256_uri(value),
                    "bbox": None,
                    "locator": f"table:{table_id};row:{row_index};col:{column_index}",
                    "source": "manual_structure_repair",
                }
            )
    header_rows = mineru_ir.assign_table_header_paths(cells)
    table = {
        "table_id": table_id,
        "source_item_id": candidate.get("source_item_id"),
        "source_item_ids": [candidate.get("source_item_id")],
        "page_no": page_no,
        "page_numbers": [page_no],
        "order_index": order_index,
        "page_order_index": page_order_index,
        "page_order_index_by_page": {page_no: 0},
        "unit_kind": "table",
        "bbox": candidate.get("bbox"),
        "bbox_space": candidate.get("bbox_space"),
        "caption": payload["caption"],
        "footnote": payload["footnote"],
        "structure_status": "structured",
        "parser": "manual_structure_repair",
        "source_block_ids": [
            str(value.get("block_id") or "") for value in candidate.get("derived_blocks") or []
        ],
        "header_rows_json": header_rows,
        "row_count": len(matrix),
        "column_count": len(matrix[0]),
        "matrix_source_version": "v3",
        "raw_artifact_hash": repair.get("raw_artifact_hash"),
        "repair_id": repair_id,
        "repair_hash": repair_hash,
        "source_span_receipts": loads_json(repair.get("source_span_receipts_json"), []) or [],
        "table_asset_hash": canonical_hash(
            {
                "repair_id": repair_id,
                "repair_hash": repair_hash,
                "source_item_id": candidate.get("source_item_id"),
                "cells": [cell["text_hash"] for cell in cells],
            }
        ),
    }
    table["page_order_index_by_page"] = {page_no: table["page_order_index"]}
    return table, cells


def _apply_manual_figure_graph(
    *,
    repaired_ir: dict[str, Any],
    repair: dict[str, Any],
    payload: dict[str, Any],
    new_parse_run_id: str,
) -> None:
    figure_id = str(repair.get("source_item_id") or "")
    figure = next(
        (
            value
            for value in repaired_ir.get("figures") or []
            if str(value.get("figure_id") or "") == figure_id
        ),
        None,
    )
    if not figure:
        raise DocumentStructureRepairError("structure_repair_stale_figure", status=409)
    current_nodes = [
        value
        for value in repaired_ir.get("figure_nodes") or []
        if str(value.get("figure_id") or "") == figure_id
    ]
    current_edges = [
        value
        for value in repaired_ir.get("figure_edges") or []
        if str(value.get("figure_id") or "") == figure_id
    ]
    current_validation = validate_figure_graph(figure, current_nodes, current_edges)
    if (
        not current_validation["valid"]
        or str(current_validation["graph_hash"] or "") != str(repair.get("candidate_hash") or "")
    ):
        raise DocumentStructureRepairError("structure_repair_stale_candidate", status=409)
    nodes = [dict(value) for value in payload.get("nodes") or []]
    edges = [dict(value) for value in payload.get("edges") or []]
    validation = validate_figure_graph(figure, nodes, edges)
    if not validation["valid"] or validation["graph_hash"] != payload.get("graph_hash"):
        raise DocumentStructureRepairError("figure_graph_validation_failed", status=409)
    repair_id = str(repair.get("repair_id") or "")
    repair_hash = str(repair.get("repair_hash") or "")
    reviewed_at = str(repair.get("created_at") or utc_now_iso())
    review = {
        "review_id": repair_id,
        "graph_hash": validation["graph_hash"],
        "decision": GRAPH_ACCEPTED,
        "reason": "管理员修订节点和连线后生成不可变结构版本",
        "reviewer_user_id": str(repair.get("created_by") or ""),
        "reviewed_at": reviewed_at,
        "parse_run_id": new_parse_run_id,
    }
    figure.update(
        {
            "caption": list(payload.get("caption") or figure.get("caption") or []),
            "note": list(payload.get("notes") or figure.get("note") or []),
            "figure_kind": "flowchart",
            "graph_extraction_status": GRAPH_STRUCTURED,
            "graph_review_status": GRAPH_ACCEPTED,
            "graph_hash": validation["graph_hash"],
            "parse_run_id": new_parse_run_id,
            "structure_review": review,
            "ambiguities": [],
            "repair_id": repair_id,
            "repair_hash": repair_hash,
            "parser": "manual_figure_graph_repair",
            "structure_mermaid": render_figure_mermaid(figure, nodes, edges),
            "natural_language_paths": linearize_figure_graph(figure, nodes, edges),
        }
    )
    figure["structure_mermaid_hash"] = sha256_uri(figure["structure_mermaid"])
    figure["natural_language_paths_hash"] = canonical_hash(figure["natural_language_paths"])
    figure["qa_eligible"] = graph_qa_eligible(figure)
    repaired_ir["figure_nodes"] = [
        value
        for value in repaired_ir.get("figure_nodes") or []
        if str(value.get("figure_id") or "") != figure_id
    ] + nodes
    repaired_ir["figure_edges"] = [
        value
        for value in repaired_ir.get("figure_edges") or []
        if str(value.get("figure_id") or "") != figure_id
    ] + edges


def build_repaired_ir_bundle(
    conn: Any,
    *,
    repair_id: str,
    document: dict[str, Any],
    new_parse_run_id: str,
) -> dict[str, Any]:
    repair = fetch_one(
        conn,
        "SELECT * FROM document_structure_repairs WHERE repair_id=%s",
        (str(repair_id),),
    )
    if not repair:
        raise DocumentStructureRepairError("structure_repair_not_found", status=404)
    if (
        str(repair.get("source_document_id") or "") != str(document.get("doc_id") or "")
        or str(repair.get("source_file_id") or "") != str(document.get("source_file_id") or "")
        or str(repair.get("source_file_sha256") or "") != str(document.get("file_sha256") or "")
        or str(repair.get("base_parse_run_id") or "") != str(document.get("active_parse_run_id") or "")
    ):
        raise DocumentStructureRepairError("structure_repair_stale_source", status=409)
    loaded = load_document_ir(conn, str(repair["base_parse_run_id"]))
    base_ir = loaded.get("document_ir") or {}
    if (
        str(base_ir.get("ir_hash") or "") != str(repair.get("base_document_ir_hash") or "")
        or str(loaded.get("raw_artifact_hash") or "") != str(repair.get("raw_artifact_hash") or "")
        or not isinstance(loaded.get("raw_ocr_payload"), dict)
    ):
        raise DocumentStructureRepairError("structure_repair_stale_artifact", status=409)
    payload = loads_json(repair.get("repair_payload_json"), {}) or {}
    repaired_ir = copy.deepcopy(base_ir)
    repaired_ir["parse_run_id"] = new_parse_run_id
    # Historical v1 fixtures/rows are table-only; an absent kind therefore has
    # one unambiguous compatibility interpretation.
    repair_kind = str(repair.get("repair_kind") or "table")
    remove_ids: set[str] = set()
    existing_table_repair = False
    if repair_kind == "table":
        expected_blocks = loads_json(repair.get("source_blocks_json"), []) or []
        source_marker = expected_blocks[0] if len(expected_blocks) == 1 and isinstance(expected_blocks[0], dict) else {}
        existing_table_repair = source_marker.get("source_kind") == "existing_table"
        if existing_table_repair:
            table_id = str(repair.get("source_item_id") or "")
            if (
                str(source_marker.get("table_id") or "") != table_id
                or str(source_marker.get("table_source_identity_hash") or "")
                != str(repair.get("candidate_hash") or "")
                or table_source_identity_hash(base_ir, table_id)
                != str(repair.get("candidate_hash") or "")
            ):
                raise DocumentStructureRepairError("structure_repair_stale_candidate", status=409)
            source_table = next(
                (
                    value
                    for value in base_ir.get("tables") or []
                    if str(value.get("table_id") or "") == table_id
                ),
                None,
            )
            if not source_table:
                raise DocumentStructureRepairError("structure_repair_stale_candidate", status=409)
            candidate = {
                **source_table,
                "source_item_id": table_id,
                "derived_blocks": [],
                "resolved_blocks": [
                    {
                        "order_index": source_table.get("order_index"),
                        "page_order_index": source_table.get("page_order_index"),
                    }
                ],
            }
            table, cells = _manual_table(repair=repair, candidate=candidate, payload=payload)
            table["source_block_ids"] = list(source_table.get("source_block_ids") or [])
            repaired_ir["tables"] = [
                value
                for value in repaired_ir.get("tables") or []
                if str(value.get("table_id") or "") != table_id
            ] + [table]
            repaired_ir["table_cells"] = [
                value
                for value in repaired_ir.get("table_cells") or []
                if str(value.get("table_id") or "") != table_id
            ] + cells
        else:
            candidate = next(
                (
                    value
                    for value in mineru_ir.detect_suspected_table_candidates(
                        document_ir=base_ir,
                        structured_content=loaded.get("raw_ocr_payload"),
                        raw_artifact_hash=str(loaded.get("raw_artifact_hash") or ""),
                    )
                    if str(value.get("source_item_id") or "") == str(repair.get("source_item_id") or "")
                ),
                None,
            )
            if not candidate or str(candidate.get("candidate_hash") or "") != str(repair.get("candidate_hash") or ""):
                raise DocumentStructureRepairError("structure_repair_stale_candidate", status=409)
            if expected_blocks != candidate.get("derived_blocks"):
                raise DocumentStructureRepairError("structure_repair_stale_blocks", status=409)
            remove_ids = {str(value.get("block_id") or "") for value in expected_blocks}
            candidate["resolved_blocks"] = [
                block for block in base_ir.get("blocks") or [] if str(block.get("block_id") or "") in remove_ids
            ]
            if len(candidate["resolved_blocks"]) != len(remove_ids):
                raise DocumentStructureRepairError("structure_repair_stale_blocks", status=409)
            table, cells = _manual_table(repair=repair, candidate=candidate, payload=payload)
            repaired_ir["blocks"] = [
                block
                for block in repaired_ir.get("blocks") or []
                if str(block.get("block_id") or "") not in remove_ids
            ]
            repaired_ir["tables"] = [*(repaired_ir.get("tables") or []), table]
            repaired_ir["table_cells"] = [*(repaired_ir.get("table_cells") or []), *cells]
    elif repair_kind == "figure_graph":
        _apply_manual_figure_graph(
            repaired_ir=repaired_ir,
            repair=dict(repair),
            payload=payload,
            new_parse_run_id=new_parse_run_id,
        )
    else:
        raise DocumentStructureRepairError("structure_repair_kind_invalid", status=409)
    repaired_ir["parser_sources"] = list(
        dict.fromkeys([*(repaired_ir.get("parser_sources") or []), "manual_structure_repair"])
    )
    from app.services import document_distillation_ir_service as ir_engine
    from app.services import document_distillation_scope as scope_engine
    from app.services.document_source_coverage_service import build_source_coverage_ledger

    repaired_ir = ir_engine.rebuild_document_ir_derived_fields(repaired_ir)
    # The raw source item must now be consumed by the table and absent from all blocks.
    if repair_kind == "table" and not existing_table_repair:
        remaining = [
            block
            for block in repaired_ir.get("blocks") or []
            if str(block.get("source_item_id") or (block.get("source_ref") or {}).get("source_item_id") or "")
            == str(repair.get("source_item_id") or "")
        ]
        if remaining:
            raise DocumentStructureRepairError("structure_repair_residual_source_item", status=409)
    coverage_ledger = build_source_coverage_ledger(repaired_ir)
    structural_packet, structure_map = scope_engine.build_structure_artifacts(
        ir_engine.build_scope_source_packet(repaired_ir)
    )
    manifest = {
        **dict(loaded.get("manifest") or {}),
        "parse_run_id": new_parse_run_id,
        "structure_repair_id": repair_id,
        "structure_repair_hash": repair.get("repair_hash"),
        "base_parse_run_id": repair.get("base_parse_run_id"),
    }
    visual_structure_shadow = copy.deepcopy(loaded.get("visual_structure_shadow"))
    if repair_kind == "figure_graph" and isinstance(visual_structure_shadow, dict):
        # Preserve the model/candidate audit trail, but never serve a shadow
        # bound to the superseded base IR as if it described the repaired IR.
        visual_structure_shadow.update(
            {
                "serving_disabled": True,
                "superseded_by_repair_id": repair_id,
                "superseded_by_parse_run_id": new_parse_run_id,
            }
        )
    return {
        "repair": dict(repair),
        "manifest": manifest,
        "source_packet": copy.deepcopy(loaded.get("source_packet") or {}),
        "document_ir": repaired_ir,
        "coverage_ledger": coverage_ledger,
        "structural_packet": structural_packet,
        "structure_map": structure_map,
        "raw_ocr_payload": copy.deepcopy(loaded.get("raw_ocr_payload")),
        "visual_structure_shadow": visual_structure_shadow,
    }
