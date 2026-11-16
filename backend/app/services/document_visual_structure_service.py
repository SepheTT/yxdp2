"""Fail-closed visual graph extraction for canonical Document IR figures.

The module is dormant by default. It requires both an explicit transmission
policy and an exact `vision` task route; it never inherits OCR or chat-model
authorization and never has a mock/default-model fallback.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import unicodedata
from collections.abc import Callable
from collections import Counter
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.config import Settings, get_settings
from app.llm.client import LLMClient
from app.services.document_distillation_scope import canonical_hash, sha256_uri
from app.services.document_mineru_ir_service import detect_suspected_table_candidates
from app.services.document_parsed_content_service import render_pdf_bbox_crop, render_pdf_figure_crop
from app.services.document_structure_contract import (
    GRAPH_NEEDS_REVIEW,
    GRAPH_PARSE_FAILED,
    GRAPH_STRUCTURED,
    GRAPH_UNREVIEWED,
    GRAPH_UNSUPPORTED,
    validate_figure_graph,
)
from app.services.document_structure_serialization_service import (
    linearize_figure_graph,
    render_figure_mermaid,
)
from app.services.llm_registry_service import (
    DOCUMENT_VISUAL_STRUCTURE_TASK,
    DOCUMENT_VISUAL_TABLE_TASK,
    ProviderNotConfigured,
    ResolvedProvider,
    resolve_provider_for_exact_task_route,
)
from app.services.document_visual_table_service import extract_key_tokens, extract_visual_table


VISUAL_STRUCTURE_TASK = DOCUMENT_VISUAL_STRUCTURE_TASK
VISUAL_STRUCTURE_CONTRACT = "document_visual_structure/v1"
VISUAL_STRUCTURE_SHADOW_SCHEMA = "document_visual_structure_shadow/v1"
_NODE_KINDS = {"start", "process", "decision", "terminal", "annotation", "unknown"}
_EDGE_TOUCH_THRESHOLD = 5
MAX_VISUAL_TABLE_CANDIDATES_PER_DOCUMENT = 20
VisualCoordinate = Annotated[float, Field(ge=0, le=1000)]


class VisualStructureError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class VisualNodeCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    node_key: str = Field(min_length=1, max_length=128)
    node_kind: Literal["start", "process", "decision", "terminal", "annotation", "unknown"]
    text: str = Field(max_length=1000)
    bbox: list[VisualCoordinate] = Field(min_length=4, max_length=4)

    @field_validator("bbox")
    @classmethod
    def validate_bbox(cls, value: list[float]) -> list[float]:
        if any(number < 0 or number > 1000 for number in value) or value[0] >= value[2] or value[1] >= value[3]:
            raise ValueError("visual_bbox_invalid")
        return value


class VisualEdgeCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_node_key: str = Field(min_length=1, max_length=128)
    to_node_key: str = Field(min_length=1, max_length=128)
    condition_label: str = Field(default="", max_length=500)
    source_bbox: list[VisualCoordinate] | None = Field(default=None, min_length=4, max_length=4)

    @field_validator("source_bbox", mode="before")
    @classmethod
    def validate_source_bbox(cls, value: Any) -> Any:
        if value is None:
            return None
        if not isinstance(value, list) or len(value) != 4 or not all(isinstance(number, (int, float)) for number in value):
            raise ValueError("visual_bbox_invalid")
        if any(number < 0 or number > 1000 for number in value):
            raise ValueError("visual_bbox_invalid")
        # Providers often encode the two endpoints of a straight segment rather
        # than an ordered area bbox. Canonicalize that harmless geometry here;
        # the edge identities and directions remain the explicit node keys.
        x0, y0, x1, y1 = value
        left, right = min(x0, x1), max(x0, x1)
        top, bottom = min(y0, y1), max(y0, y1)
        if left == right:
            left, right = (left - 1, right) if right == 1000 else (left, right + 1)
        if top == bottom:
            top, bottom = (top - 1, bottom) if bottom == 1000 else (top, bottom + 1)
        return [left, top, right, bottom]


class VisualStructureCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Protocol identity is host-owned; a supplied conflicting value still fails.
    contract_version: Literal[VISUAL_STRUCTURE_CONTRACT] = VISUAL_STRUCTURE_CONTRACT
    figure_kind: Literal["flowchart", "chart", "image", "other"]
    nodes: list[VisualNodeCandidate] = Field(default_factory=list, max_length=200)
    edges: list[VisualEdgeCandidate] = Field(default_factory=list, max_length=400)
    needs_human_review: bool = False
    ambiguities: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("nodes", "edges", "ambiguities", mode="before")
    @classmethod
    def parse_provider_json_lists(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        try:
            parsed = json.loads(value.strip())
        except json.JSONDecodeError as exc:
            raise ValueError("visual_json_list_invalid") from exc
        if not isinstance(parsed, list):
            raise ValueError("visual_json_list_invalid")
        return parsed


def _stable_id(prefix: str, value: Any) -> str:
    return prefix + "_" + hashlib.sha256(canonical_hash(value).encode("utf-8")).hexdigest()[:24]


def _is_loopback_api_base(value: str) -> bool:
    host = (urlsplit(str(value or "")).hostname or "").strip().lower()
    return host in {"127.0.0.1", "localhost", "::1"}


def _resolve_visual_route(
    conn: Any,
    settings: Settings,
    *,
    task_name: str = VISUAL_STRUCTURE_TASK,
) -> ResolvedProvider:
    policy = str(settings.knowledge_document_visual_policy or "disabled")
    if policy == "disabled":
        raise VisualStructureError("visual_policy_disabled")
    try:
        resolved = resolve_provider_for_exact_task_route(
            conn,
            task_name=task_name,
            capability="vision",
        )
    except ProviderNotConfigured as exc:
        raise VisualStructureError("visual_exact_route_unavailable") from exc
    if policy == "local_trusted" and not _is_loopback_api_base(resolved.api_base):
        raise VisualStructureError("visual_external_transmission_not_authorized")
    if policy not in {"local_trusted", "external_authorized"}:
        raise VisualStructureError("visual_policy_invalid")
    return resolved


def _padded_table_candidate_bbox(value: Any) -> list[float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        left, top, right, bottom = [float(number) for number in value]
    except (TypeError, ValueError):
        return None
    if not (0 <= left < right <= 1000 and 0 <= top < bottom <= 1000):
        return None
    # MinerU commonly excludes a caption just above and a note just below the
    # table item. Persist one fixed expansion so extraction and review use the
    # exact same pixels.
    return [
        max(0.0, left - 16),
        max(0.0, top - 80),
        min(1000.0, right + 16),
        min(1000.0, bottom + 120),
    ]


def _source_text_tokens(value: Any) -> list[str]:
    normalized = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return [
        token
        for token in re.findall(r"[\u3400-\u9fff]|[a-z]+|\d+(?:[.,]\d+)?|[≥≤><±%]", normalized)
        if token not in {"txt", "html", "markdown"}
    ]


def _table_source_alignment(
    candidate_text: str,
    visual_candidate: dict[str, Any],
    visual_validation: dict[str, Any],
) -> dict[str, Any]:
    source_tokens = extract_key_tokens(candidate_text)
    visual_tokens = [str(value) for value in visual_validation.get("key_tokens") or []]
    source_counts = Counter(source_tokens)
    visual_counts = Counter(visual_tokens)
    missing_from_visual = list((source_counts - visual_counts).elements())[:100]
    extra_in_visual = list((visual_counts - source_counts).elements())[:100]
    # Compare the original MinerU item against table cells only. Captions and
    # notes may be intentionally added by the expanded crop and would otherwise
    # look like hallucinated text.
    visual_text = "\n".join(
        str(item.get("text") or "") for item in visual_candidate.get("cells") or []
    )
    source_text_counts = Counter(_source_text_tokens(candidate_text))
    visual_text_counts = Counter(_source_text_tokens(visual_text))
    missing_source_text_tokens = list((source_text_counts - visual_text_counts).elements())[:100]
    extra_visual_text_tokens = list((visual_text_counts - source_text_counts).elements())[:100]
    key_status = "matched" if not missing_from_visual else "review_required"
    text_status = (
        "matched"
        if not missing_source_text_tokens and not extra_visual_text_tokens
        else "review_required"
    )
    return {
        "status": "matched" if key_status == "matched" and text_status == "matched" else "review_required",
        "key_status": key_status,
        "text_status": text_status,
        "source_key_tokens": source_tokens[:1000],
        "visual_key_tokens": visual_tokens[:1000],
        "missing_from_visual": missing_from_visual,
        "extra_in_visual": extra_in_visual,
        "missing_source_text_tokens": missing_source_text_tokens,
        "extra_visual_text_tokens": extra_visual_text_tokens,
    }


def _table_shadow_candidates(
    conn: Any,
    *,
    source_path: Any,
    source_document_id: str,
    document_ir: dict[str, Any],
    raw_ocr_payload: dict[str, Any] | None,
    settings: Settings,
    client: LLMClient | None,
    progress_callback: Callable[[], None] | None = None,
    table_page_safety: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    from app.services.document_failed_table_repair_service import table_repair_candidates
    candidate_args = dict(document_ir=document_ir, structured_content=raw_ocr_payload,
                          raw_artifact_hash=canonical_hash(raw_ocr_payload) if raw_ocr_payload else "")
    candidates = (table_repair_candidates(**candidate_args, table_page_safety=table_page_safety)
                  if table_page_safety is not None else detect_suspected_table_candidates(**candidate_args))
    if not candidates:
        return []
    try:
        resolved = _resolve_visual_route(conn, settings, task_name=DOCUMENT_VISUAL_TABLE_TASK)
    except VisualStructureError as exc:
        return [
            {
                "source_item_id": candidate.get("source_item_id"),
                "candidate_hash": candidate.get("candidate_hash"),
                "status": "failed",
                "reason": exc.code,
            }
            for candidate in candidates
        ]
    results: list[dict[str, Any]] = []
    limited_candidates = candidates[:MAX_VISUAL_TABLE_CANDIDATES_PER_DOCUMENT]
    for candidate in limited_candidates:
        if progress_callback is not None:
            progress_callback()
        crop_bbox = _padded_table_candidate_bbox(candidate.get("bbox"))
        base = {
            "source_item_id": candidate.get("source_item_id"),
            "candidate_hash": candidate.get("candidate_hash"),
            "page_no": candidate.get("page_no"),
            "source_bbox": candidate.get("bbox"),
            "visual_crop_bbox": crop_bbox,
            "bbox_space": candidate.get("bbox_space"),
        }
        if crop_bbox is None or candidate.get("repair_unavailable_reason"):
            # Report the candidate's own blocker (e.g. identity ambiguity) instead
            # of attributing every unavailable candidate to its bbox.
            reason = candidate.get("repair_unavailable_reason") or "visual_table_bbox_unavailable"
            results.append({**base, "status": "failed", "reason": reason})
            continue
        try:
            image_bytes, asset_hash = render_pdf_bbox_crop(
                source_path,
                page_no=candidate.get("page_no"),
                bbox=crop_bbox,
                bbox_space=str(candidate.get("bbox_space") or ""),
            )
            payload, receipt = extract_visual_table(
                image_bytes=image_bytes,
                image_mime_type="image/png",
                source_context={
                    "source_kind": "document_distillation",
                    "source_id": f"{document_ir.get('parse_run_id')}:{candidate.get('source_item_id')}",
                    "source_document_id": source_document_id,
                    "parse_run_id": document_ir.get("parse_run_id"),
                    "source_item_id": candidate.get("source_item_id"),
                    "candidate_hash": candidate.get("candidate_hash"),
                },
                resolved=resolved,
                client=client,
            )
            validation = dict(receipt.get("validation") or {})
            source_alignment = _table_source_alignment(
                str(candidate.get("text") or ""), payload, validation
            )
            requires_review = (
                candidate.get("repair_origin") == "failed_table"
                or source_alignment["status"] != "matched"
                or bool(payload.get("needs_human_review"))
                or bool(payload.get("ambiguities"))
                or bool(validation.get("warnings"))
            )
            results.append(
                {
                    **base,
                    "status": (
                        "review_required"
                        if validation.get("valid") and requires_review
                        else "suggested"
                        if validation.get("valid")
                        else "failed"
                    ),
                    "asset_hash": asset_hash,
                    "candidate": payload,
                    "validation": validation,
                    "source_token_alignment": source_alignment,
                    "extractor_receipt": {
                        key: receipt.get(key)
                        for key in (
                            "task",
                            "model_id",
                            "model_name",
                            "provider_id",
                            "config_version",
                            "prompt_hash",
                            "asset_hash",
                            "llm_mode",
                        )
                    },
                }
            )
        except Exception as exc:  # fail closed per candidate; keep the parse alive
            results.append(
                {
                    **base,
                    "status": "failed",
                    "reason": getattr(exc, "code", None) or str(exc) or type(exc).__name__,
                }
            )
        finally:
            if progress_callback is not None:
                progress_callback()
    results.extend(
        {
            "source_item_id": candidate.get("source_item_id"),
            "candidate_hash": candidate.get("candidate_hash"),
            "status": "skipped",
            "reason": "visual_table_document_candidate_limit",
        }
        for candidate in candidates[MAX_VISUAL_TABLE_CANDIDATES_PER_DOCUMENT:]
    )
    return results


def _normalize_graph(
    *,
    figure: dict[str, Any],
    candidate: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    figure_id = str(figure.get("figure_id") or "")
    node_candidates = list(candidate.get("nodes") or [])
    edge_candidates = list(candidate.get("edges") or [])
    if str(candidate.get("figure_kind") or "") != "flowchart":
        raise VisualStructureError("visual_not_flowchart")
    if not node_candidates or not edge_candidates:
        raise VisualStructureError("visual_graph_empty")
    node_keys = [str(node.get("node_key") or "") for node in node_candidates]
    if not all(node_keys) or len(node_keys) != len(set(node_keys)):
        raise VisualStructureError("visual_node_keys_invalid")
    node_id_by_key: dict[str, str] = {}
    nodes: list[dict[str, Any]] = []
    for node in node_candidates:
        text = unicodedata.normalize("NFKC", str(node.get("text") or "")).strip()
        node_id = _stable_id("fnode", [figure_id, node.get("node_key"), text, node.get("bbox")])
        node_id_by_key[str(node["node_key"])] = node_id
        nodes.append(
            {
                "figure_id": figure_id,
                "node_id": node_id,
                "node_kind": str(node.get("node_kind") or "unknown") if str(node.get("node_kind") or "") in _NODE_KINDS else "unknown",
                "text": text,
                "text_hash": "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "bbox": list(node.get("bbox") or []),
            }
        )
    edges: list[dict[str, Any]] = []
    for edge in edge_candidates:
        source_key = str(edge.get("from_node_key") or "")
        target_key = str(edge.get("to_node_key") or "")
        if source_key not in node_id_by_key or target_key not in node_id_by_key:
            raise VisualStructureError("visual_edge_node_missing")
        condition = unicodedata.normalize("NFKC", str(edge.get("condition_label") or "")).strip()
        edge_id = _stable_id(
            "fedge",
            [figure_id, node_id_by_key[source_key], node_id_by_key[target_key], condition, edge.get("source_bbox")],
        )
        edges.append(
            {
                "figure_id": figure_id,
                "edge_id": edge_id,
                "from_node_id": node_id_by_key[source_key],
                "to_node_id": node_id_by_key[target_key],
                "condition_label": condition,
                "label_hash": "sha256:" + hashlib.sha256(condition.encode("utf-8")).hexdigest() if condition else "",
                "source_bbox": edge.get("source_bbox"),
            }
        )
    ambiguities = [str(value).strip() for value in candidate.get("ambiguities") or [] if str(value).strip()]
    if any(not node["text"] for node in nodes):
        ambiguities.append("node_text_missing")
    normalized_texts = [unicodedata.normalize("NFKC", str(node.get("text") or "")).casefold() for node in nodes]
    if len(normalized_texts) != len(set(normalized_texts)):
        ambiguities.append("duplicate_node_text")
    outgoing: dict[str, list[dict[str, Any]]] = {}
    for edge in edges:
        outgoing.setdefault(str(edge["from_node_id"]), []).append(edge)
    for node in nodes:
        if len(outgoing.get(str(node.get("node_id") or ""), [])) >= 2:
            node["node_kind"] = "decision"
    node_kind_by_id = {str(node["node_id"]): str(node["node_kind"]) for node in nodes}
    if any(
        node_kind_by_id.get(node_id) == "decision"
        and len(node_edges) >= 2
        and any(not str(edge.get("condition_label") or "") for edge in node_edges)
        for node_id, node_edges in outgoing.items()
    ):
        ambiguities.append("decision_branch_label_missing")
    if any(
        any(value <= _EDGE_TOUCH_THRESHOLD or value >= 1000 - _EDGE_TOUCH_THRESHOLD for value in node.get("bbox") or [])
        for node in nodes
    ):
        ambiguities.append("node_touches_crop_edge")
    if any(
        any(value <= _EDGE_TOUCH_THRESHOLD or value >= 1000 - _EDGE_TOUCH_THRESHOLD for value in edge.get("source_bbox") or [])
        for edge in edges
    ):
        ambiguities.append("edge_touches_crop_edge")
    # Node kinds are part of the canonical graph identity.  Promote branching
    # nodes before validating/hashing so the persisted hash describes exactly
    # the graph returned to callers and later reviewed/repaired.
    validation = validate_figure_graph(figure, nodes, edges)
    if not validation["valid"]:
        raise VisualStructureError("visual_graph_validation_failed")
    needs_review = bool(candidate.get("needs_human_review")) or bool(ambiguities)
    figure_patch = {
            "figure_kind": "flowchart",
            "graph_extraction_status": GRAPH_NEEDS_REVIEW if needs_review else GRAPH_STRUCTURED,
            "graph_review_status": GRAPH_UNREVIEWED,
            "graph_hash": validation["graph_hash"],
            "qa_eligible": False,
            "ambiguities": sorted(set(ambiguities)),
        }
    render_context = {**figure, **figure_patch}
    figure_patch["structure_mermaid"] = render_figure_mermaid(render_context, nodes, edges)
    figure_patch["natural_language_paths"] = linearize_figure_graph(render_context, nodes, edges)
    figure_patch["structure_mermaid_hash"] = sha256_uri(figure_patch["structure_mermaid"])
    figure_patch["natural_language_paths_hash"] = canonical_hash(figure_patch["natural_language_paths"])
    return (
        figure_patch,
        nodes,
        edges,
    )


def extract_figure_graph(
    conn: Any,
    *,
    figure: dict[str, Any],
    image_bytes: bytes,
    source_document_id: str,
    parse_run_id: str,
    settings: Settings | None = None,
    client: LLMClient | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    settings = settings or get_settings()
    resolved = _resolve_visual_route(conn, settings)
    asset_hash = "sha256:" + hashlib.sha256(image_bytes).hexdigest()
    crop_transform = (
        copy.deepcopy(figure.get("crop_transform"))
        if isinstance(figure.get("crop_transform"), dict)
        else {}
    )
    payload, receipt = (client or LLMClient()).call_structured_multimodal_exact(
        task_name=VISUAL_STRUCTURE_TASK,
        context={
            "source_document_id": source_document_id,
            "parse_run_id": parse_run_id,
            "figure_id": figure.get("figure_id"),
            "page_no": figure.get("page_no"),
            "effective_bbox": crop_transform.get("effective_bbox"),
            "crop_transform": crop_transform,
            "image_coordinate_space": "crop_normalized_1000",
            "asset_hash": asset_hash,
        },
        image_bytes=image_bytes,
        image_mime_type="image/png",
        output_model=VisualStructureCandidate,
        resolved=resolved,
        allow_format_correction=True,
        source_context={
            "source_kind": "document_distillation",
            "source_id": f"{parse_run_id}:{figure.get('figure_id')}",
            "source_document_id": source_document_id,
            "parse_run_id": parse_run_id,
            "figure_id": figure.get("figure_id"),
            "asset_hash": asset_hash,
        },
    )
    if str(receipt.get("asset_hash") or "") != asset_hash:
        raise VisualStructureError("visual_asset_hash_mismatch")
    patch, nodes, edges = _normalize_graph(figure=figure, candidate=payload)
    patch["asset_hash"] = asset_hash
    patch["extractor_receipt"] = {
        "contract_version": VISUAL_STRUCTURE_CONTRACT,
        "route": VISUAL_STRUCTURE_TASK,
        "policy": settings.knowledge_document_visual_policy,
        "activation_mode": settings.knowledge_document_visual_mode,
        "asset_hash": asset_hash,
        "model_id": receipt.get("model_id"),
        "model_name": receipt.get("model_name"),
        "provider_id": receipt.get("provider_id"),
        "config_version": receipt.get("config_version"),
        "prompt_hash": receipt.get("prompt_hash"),
        "llm_mode": receipt.get("llm_mode"),
        "format_correction_attempted": bool(receipt.get("format_correction_attempted")),
        "initial_validation_errors": receipt.get("initial_validation_errors", []),
        "initial_prompt_hash": receipt.get("initial_prompt_hash"),
        "crop_transform": crop_transform,
    }
    return patch, nodes, edges


def _extract_visual_structures_into_ir(
    conn: Any,
    *,
    source_path: Any,
    source_document_id: str,
    document_ir: dict[str, Any],
    settings: Settings | None = None,
    client: LLMClient | None = None,
) -> dict[str, Any]:
    """Extract candidates into one private IR copy or the active IR."""
    settings = settings or get_settings()
    mode = str(settings.knowledge_document_visual_mode or "off")
    policy = str(settings.knowledge_document_visual_policy or "disabled")
    parse_run_id = str(document_ir.get("parse_run_id") or "")
    nodes = list(document_ir.get("figure_nodes") or [])
    edges = list(document_ir.get("figure_edges") or [])
    for figure in document_ir.get("figures") or []:
        if not isinstance(figure, dict) or str(figure.get("graph_extraction_status") or "") == GRAPH_STRUCTURED:
            continue
        try:
            image_bytes, asset_hash = render_pdf_figure_crop(source_path, figure)
            patch, figure_nodes, figure_edges = extract_figure_graph(
                conn,
                figure=figure,
                image_bytes=image_bytes,
                source_document_id=source_document_id,
                parse_run_id=parse_run_id,
                settings=settings,
                client=client,
            )
            if str(patch.get("asset_hash") or "") != asset_hash:
                raise VisualStructureError("visual_asset_hash_mismatch")
            figure.update(patch)
            nodes.extend(figure_nodes)
            edges.extend(figure_edges)
        except Exception as exc:  # fail closed: a visual sub-stage may never abort canonical parse
            code = exc.code if isinstance(exc, VisualStructureError) else str(exc) or type(exc).__name__
            extraction_status = (
                GRAPH_UNSUPPORTED
                if code in {
                    "visual_not_flowchart",
                    "figure_bbox_missing",
                    "figure_bbox_space_unsupported",
                    "figure_page_invalid",
                    "figure_source_not_pdf",
                }
                else GRAPH_PARSE_FAILED
            )
            figure.update(
                {
                    "graph_extraction_status": extraction_status,
                    "graph_review_status": GRAPH_UNREVIEWED,
                    "graph_hash": "",
                    "qa_eligible": False,
                    "extractor_receipt": {
                        "contract_version": VISUAL_STRUCTURE_CONTRACT,
                        "route": VISUAL_STRUCTURE_TASK,
                        "policy": policy,
                        "activation_mode": mode,
                        "reason": code,
                    },
                }
            )
    document_ir["figure_nodes"] = nodes
    document_ir["figure_edges"] = edges
    metrics = document_ir.get("metrics") if isinstance(document_ir.get("metrics"), dict) else {}
    figures = [figure for figure in document_ir.get("figures") or [] if isinstance(figure, dict)]
    metrics.update(
        {
            "structured_figure_count": sum(1 for figure in figures if figure.get("graph_extraction_status") == GRAPH_STRUCTURED),
            "figure_needs_review_count": sum(1 for figure in figures if figure.get("graph_extraction_status") == GRAPH_NEEDS_REVIEW),
        }
    )
    document_ir["metrics"] = metrics
    base_hash = str(document_ir.get("base_parse_ir_hash") or document_ir.get("ir_hash") or "")
    document_ir["base_parse_ir_hash"] = base_hash
    document_ir["ir_hash"] = canonical_hash(
        {
            "base_parse_ir_hash": base_hash,
            "figures": document_ir.get("figures") or [],
            "figure_nodes": nodes,
            "figure_edges": edges,
        }
    )
    return document_ir


def prepare_document_ir_visual_structures(
    conn: Any,
    *,
    source_path: Any,
    source_document_id: str,
    document_ir: dict[str, Any],
    raw_ocr_payload: dict[str, Any] | None = None,
    settings: Settings | None = None,
    client: LLMClient | None = None,
    progress_callback: Callable[[], None] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Return the active IR plus an optional, non-serving shadow artifact.

    ``shadow`` deliberately extracts into a deep copy.  The serving IR and its
    hash remain byte-for-byte independent from the candidate graph.  ``active``
    is the only mode that promotes extracted figures/nodes/edges into the IR.
    """
    settings = settings or get_settings()
    mode = str(settings.knowledge_document_visual_mode or "off")
    policy = str(settings.knowledge_document_visual_policy or "disabled")
    if mode == "off" or policy == "disabled":
        return document_ir, None
    isolation_mode = str(
        getattr(settings, "knowledge_document_table_candidate_isolation_mode", "shadow")
        or "shadow"
    )
    table_candidates: list[dict[str, Any]] = []
    if mode == "shadow":
        if isolation_mode != "off":
            table_candidates = _table_shadow_candidates(
                conn,
                source_path=source_path,
                source_document_id=source_document_id,
                document_ir=document_ir,
                raw_ocr_payload=raw_ocr_payload,
                settings=settings,
                client=client,
                progress_callback=progress_callback,
            )
        shadow_ir = _extract_visual_structures_into_ir(
            conn,
            source_path=source_path,
            source_document_id=source_document_id,
            document_ir=copy.deepcopy(document_ir),
            settings=settings,
            client=client,
        )
        artifact = {
            "schema_version": VISUAL_STRUCTURE_SHADOW_SCHEMA,
            "source_document_id": source_document_id,
            "parse_run_id": str(document_ir.get("parse_run_id") or ""),
            "base_document_ir_hash": str(document_ir.get("ir_hash") or ""),
            "figures": shadow_ir.get("figures") or [],
            "figure_nodes": shadow_ir.get("figure_nodes") or [],
            "figure_edges": shadow_ir.get("figure_edges") or [],
            "metrics": {
                key: value
                for key, value in (shadow_ir.get("metrics") or {}).items()
                if key in {"structured_figure_count", "figure_needs_review_count"}
            },
            "table_candidates": table_candidates,
        }
        artifact["artifact_hash"] = canonical_hash(artifact)
        return document_ir, artifact
    if mode == "active":
        active_ir = _extract_visual_structures_into_ir(
            conn,
            source_path=source_path,
            source_document_id=source_document_id,
            document_ir=document_ir,
            settings=settings,
            client=client,
        )
        if isolation_mode != "off":
            # Candidate identity includes the final active IR hash.  Extracting
            # after figure promotion keeps the persisted UI join exact.
            table_candidates = _table_shadow_candidates(
                conn,
                source_path=source_path,
                source_document_id=source_document_id,
                document_ir=active_ir,
                raw_ocr_payload=raw_ocr_payload,
                settings=settings,
                client=client,
                progress_callback=progress_callback,
            )
        artifact = None
        if table_candidates:
            artifact = {
                "schema_version": VISUAL_STRUCTURE_SHADOW_SCHEMA,
                "source_document_id": source_document_id,
                "parse_run_id": str(document_ir.get("parse_run_id") or ""),
                "base_document_ir_hash": str(document_ir.get("ir_hash") or ""),
                "figures": [],
                "figure_nodes": [],
                "figure_edges": [],
                "metrics": {},
                "table_candidates": table_candidates,
            }
            artifact["artifact_hash"] = canonical_hash(artifact)
        return active_ir, artifact
    raise VisualStructureError("visual_mode_invalid")


def enrich_document_ir_visual_structures(
    conn: Any,
    *,
    source_path: Any,
    source_document_id: str,
    document_ir: dict[str, Any],
    settings: Settings | None = None,
    client: LLMClient | None = None,
) -> dict[str, Any]:
    """Compatibility wrapper returning only the serving IR."""
    active_ir, _shadow = prepare_document_ir_visual_structures(
        conn,
        source_path=source_path,
        source_document_id=source_document_id,
        document_ir=document_ir,
        settings=settings,
        client=client,
    )
    return active_ir


__all__ = [
    "VISUAL_STRUCTURE_CONTRACT",
    "VISUAL_STRUCTURE_SHADOW_SCHEMA",
    "VISUAL_STRUCTURE_TASK",
    "VisualStructureCandidate",
    "VisualStructureError",
    "enrich_document_ir_visual_structures",
    "extract_figure_graph",
    "prepare_document_ir_visual_structures",
]


def prepare_failed_table_suggestions(conn: Any, *, source_path: Any, source_document_id: str,
        document_ir: dict[str, Any], raw_ocr_payload: dict[str, Any], table_page_safety: dict[str, Any],
        progress_callback: Callable[[], None] | None = None) -> dict[str, Any] | None:
    """Upload-only suggestions; never promotes excluded tables or figures."""
    settings = get_settings()
    if (settings.knowledge_document_visual_mode == "off" or settings.knowledge_document_visual_policy == "disabled"
        or getattr(settings, "knowledge_document_table_candidate_isolation_mode", "shadow") == "off"):
        return None
    candidates = _table_shadow_candidates(conn, source_path=source_path,
        source_document_id=source_document_id, document_ir=document_ir, raw_ocr_payload=raw_ocr_payload,
        table_page_safety=table_page_safety, settings=settings, client=None, progress_callback=progress_callback)
    artifact = {"schema_version": VISUAL_STRUCTURE_SHADOW_SCHEMA, "source_document_id": source_document_id,
        "parse_run_id": document_ir["parse_run_id"], "base_document_ir_hash": document_ir["ir_hash"],
        "figures": [], "figure_nodes": [], "figure_edges": [], "metrics": {}, "table_candidates": candidates}
    artifact["artifact_hash"] = canonical_hash(artifact)
    return artifact
