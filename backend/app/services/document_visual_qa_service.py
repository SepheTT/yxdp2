"""Original-page visual Q&A for tables and flowcharts.

Generated descriptions and parsed structural relations are retrieval locators
only.  The answer call receives the user's question plus a fresh render of the
original PDF page, so a bad graph/table projection cannot anchor the answer.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.config import Settings, get_settings
from app.core.database import fetch_one
from app.core.storage import FileResolverError, require_local_path
from app.llm.client import LLMClient
from app.services.document_ir_repository_service import (
    DocumentIrRepositoryError,
    load_document_ir,
)
from app.services.document_parsed_content_service import render_pdf_figure_crop
from app.services.document_structural_qa_adapter import select_structural_visual_page
from app.services.llm_registry_service import (
    DOCUMENT_VISUAL_QA_TASK,
    ProviderNotConfigured,
    ResolvedProvider,
    resolve_provider_for_exact_task_route,
)


VISUAL_PAGE_QA_CONTRACT = "document_visual_page_qa/v1"
_FLOW_QUESTION_RE = re.compile(
    r"流程图|诊疗流程|治疗流程|处理流程|临床路径|箭头|分支|路径|节点|流转|决策框"
)


class VisualPageQaCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Protocol identity is host-owned; a supplied conflicting value still fails.
    contract_version: Literal[VISUAL_PAGE_QA_CONTRACT] = VISUAL_PAGE_QA_CONTRACT
    answerability: Literal["direct", "partial", "insufficient"]
    answer_text: str = Field(default="", max_length=8000)
    evidence_texts: list[str] = Field(default_factory=list, max_length=12)
    uncertainty_reason: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def validate_answer_evidence(self) -> "VisualPageQaCandidate":
        self.answer_text = self.answer_text.strip()
        self.evidence_texts = [
            str(value).strip() for value in self.evidence_texts if str(value).strip()
        ]
        self.uncertainty_reason = self.uncertainty_reason.strip()
        return self


def is_flow_visual_question(question: str) -> bool:
    return bool(_FLOW_QUESTION_RE.search(str(question or "")))


def _is_loopback_api_base(value: str) -> bool:
    host = (urlsplit(str(value or "")).hostname or "").strip().lower()
    return host in {"127.0.0.1", "localhost", "::1"}


def _resolve_visual_route(conn: Any, settings: Settings) -> ResolvedProvider:
    policy = str(settings.knowledge_document_visual_policy or "disabled")
    if policy == "disabled":
        raise ProviderNotConfigured("visual_policy_disabled")
    resolved = resolve_provider_for_exact_task_route(
        conn,
        task_name=DOCUMENT_VISUAL_QA_TASK,
        capability="vision",
    )
    if policy == "local_trusted" and not _is_loopback_api_base(resolved.api_base):
        raise ProviderNotConfigured("visual_external_transmission_not_authorized")
    if policy not in {"local_trusted", "external_authorized"}:
        raise ProviderNotConfigured("visual_policy_invalid")
    return resolved


def _source_file_row(conn: Any, *, source_document_id: str, parse_run_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """SELECT f.*
             FROM document_parse_runs p
             JOIN files f ON f.file_id = p.source_file_id
            WHERE p.parse_run_id=%s AND p.source_document_id=%s""",
        (parse_run_id, source_document_id),
    )
    if not row:
        raise FileNotFoundError("visual_source_file_missing")
    return dict(row)


def render_pdf_page(source_path: Path, page_no: int) -> tuple[bytes, str]:
    """Render a full original PDF page at high resolution."""
    if int(page_no) < 1 or source_path.suffix.lower() != ".pdf":
        raise ValueError("visual_page_invalid")
    try:
        import fitz  # type: ignore

        with fitz.open(str(source_path)) as document:
            if page_no > len(document):
                raise ValueError("visual_page_invalid")
            page = document[page_no - 1]
            payload = page.get_pixmap(matrix=fitz.Matrix(2.5, 2.5), alpha=False).tobytes("png")
    except (OSError, RuntimeError, TypeError) as exc:
        raise ValueError("visual_page_unavailable") from exc
    return payload, "sha256:" + hashlib.sha256(payload).hexdigest()


def _render_visual_asset(
    source_path: Path,
    ir: dict[str, Any],
    candidate: dict[str, Any],
) -> tuple[bytes, str, str, list[Any]]:
    """Prefer an original figure crop for readability; fall back to full page."""
    page_no = int(candidate.get("page_no") or 0)
    from app.services.document_ocr_quality import EXCLUDED_PAGES
    if page_no in ir.get(EXCLUDED_PAGES, []):
        raise ValueError("visual_page_unavailable")
    if str(candidate.get("kind") or "") == "flow":
        figure = next(
            (
                item
                for item in ir.get("figures") or []
                if isinstance(item, dict)
                and str(item.get("figure_id") or "")
                == str(candidate.get("source_unit_id") or "")
            ),
            None,
        )
        if figure is not None:
            try:
                payload, asset_hash = render_pdf_figure_crop(source_path, figure)
                return (
                    payload,
                    asset_hash,
                    "figure_crop",
                    list(figure.get("bbox") or []),
                )
            except Exception:  # noqa: BLE001 - the full page remains the source of truth
                pass
    payload, asset_hash = render_pdf_page(source_path, page_no)
    return payload, asset_hash, "full_page", [0, 0, 1000, 1000]


def _source_key(identity: dict[str, Any]) -> str:
    body = "|".join(f"{key}={identity[key]}" for key in sorted(identity))
    return "visual_page_" + hashlib.sha256(body.encode("utf-8")).hexdigest()[:32]


def _page_source(
    *,
    ir: dict[str, Any],
    page_no: int,
    kind: str,
    source_unit_id: str,
    asset_hash: str,
    asset_kind: str,
    bbox: list[Any],
    evidence_texts: list[str] | None = None,
) -> dict[str, Any]:
    identity = {
        "source_document_id": str(ir.get("source_id") or ""),
        "parse_run_id": str(ir.get("parse_run_id") or ""),
        "document_ir_hash": str(ir.get("ir_hash") or ""),
        "unit_kind": "visual_page",
        "page_no": int(page_no),
        "source_unit_id": str(source_unit_id or ""),
        "asset_hash": str(asset_hash),
        "asset_kind": str(asset_kind),
        "bbox": list(bbox),
    }
    scope_label = "图形区域" if asset_kind == "figure_crop" else "整页"
    source_text = f"原始 PDF 第 {page_no} 页{scope_label}（{kind}视觉证据）"
    return {
        "source_key": _source_key(identity),
        **identity,
        "claim_kind": "visual_page_answer",
        "source_bucket": "document_visual_page",
        "source_role": "visual_page",
        "bbox": list(bbox),
        "paragraph_id": f"visual-page:{page_no}",
        "locator": f"page:{page_no}",
        "quote_text": source_text,
        "matched_excerpt": source_text,
        "raw_text_hash": "sha256:" + hashlib.sha256(source_text.encode("utf-8")).hexdigest(),
        "visual_evidence_texts": list(evidence_texts or []),
    }


def _limitation(code: str, message: str, *, kind: str) -> dict[str, Any]:
    return {
        "contract_version": VISUAL_PAGE_QA_CONTRACT,
        "answer_status": "needs_clarification",
        "answerability": "needs_clarification",
        "answer_text": "",
        "answer_markdown": message,
        "evidence_tier": "none",
        "clarifying_question": message,
        "missing_information": code,
        "knowledge_citations": [],
        "raw_block_matches": [],
        "absence_proven": False,
        "answer_interpretation": "original_page_visual_required",
        "limitations": ["document_scope_only", code],
        "safe_actions": ["open_parsed_content", "clarify_question"],
        "retrieval_path": f"{kind}_original_page_visual",
        "retrieval_mode": "original_page",
        "reranker_applied": False,
    }


def resolve_visual_page_question(
    conn: Any,
    context: dict[str, Any],
    question: str,
    *,
    kind: Literal["flow", "table"],
    require_anchor: bool = False,
    settings: Settings | None = None,
    client: LLMClient | None = None,
) -> dict[str, Any] | None:
    """Answer one structural question from a freshly rendered original page."""
    source_document_id = str(context.get("source_document_id") or "").strip()
    parse_run_id = str(context.get("parse_run_id") or "").strip()
    if not source_document_id or not parse_run_id:
        return None
    try:
        loaded = load_document_ir(conn, parse_run_id)
    except DocumentIrRepositoryError:
        return _limitation(
            "visual_source_unavailable",
            "当前活动解析产物不可读取，无法定位原始页面。",
            kind=kind,
        )
    from app.services.document_ocr_quality import filter_ir_for_ocr_quality, unreliable_pages
    ir = filter_ir_for_ocr_quality(loaded.get("document_ir") or {}, unreliable_pages(loaded.get("ocr_quality")))
    if (
        str(loaded.get("source_document_id") or "") != source_document_id
        or str(ir.get("parse_run_id") or "") != parse_run_id
    ):
        return _limitation(
            "visual_source_version_mismatch",
            "活动解析版本已经变化，无法使用旧页面回答。",
            kind=kind,
        )
    candidate = select_structural_visual_page(
        ir,
        question,
        kind=kind,
        require_anchor=require_anchor,
    )
    if candidate is None:
        return None
    page_no = int(candidate["page_no"])
    effective_settings = settings or get_settings()
    try:
        resolved = _resolve_visual_route(conn, effective_settings)
    except ProviderNotConfigured:
        # Visual Q&A is an optional enhancement.  A disabled or unconfigured
        # route must preserve the existing structural/prose answer path rather
        # than presenting a permanent configuration state as a retryable read
        # failure.
        return None
    try:
        file_row = _source_file_row(
            conn,
            source_document_id=source_document_id,
            parse_run_id=parse_run_id,
        )
        source_path = require_local_path(file_row)
        image_bytes, asset_hash, asset_kind, asset_bbox = _render_visual_asset(
            source_path,
            ir,
            candidate,
        )
        payload, receipt = (client or LLMClient()).call_structured_multimodal_exact(
            task_name=DOCUMENT_VISUAL_QA_TASK,
            context={
                "question": str(question or "").strip(),
                "document_title": str(context.get("document_title") or context.get("title") or ""),
                "source_document_id": source_document_id,
                "parse_run_id": parse_run_id,
                "page_no": page_no,
                "visual_kind": kind,
                "image_scope": asset_kind,
            },
            image_bytes=image_bytes,
            image_mime_type="image/png",
            output_model=VisualPageQaCandidate,
            resolved=resolved,
            source_context={
                "source_kind": "document_distillation",
                "source_id": f"{parse_run_id}:page:{page_no}",
                "source_document_id": source_document_id,
                "parse_run_id": parse_run_id,
                "page_no": page_no,
                "asset_hash": asset_hash,
            },
            structured_tool_name="submit_document_visual_page_qa_v1",
        )
    except Exception:  # noqa: BLE001 - visual transport/shape failures are fail-closed
        return _limitation(
            "visual_page_unavailable",
            "已定位相关页面，但当前无法调用原页视觉读取，请稍后重试。",
            kind=kind,
        )
    if str(receipt.get("asset_hash") or "") != asset_hash:
        return _limitation(
            "visual_asset_hash_mismatch",
            "视觉页面版本校验失败，本次未生成答案。",
            kind=kind,
        )
    answerability = str(payload.get("answerability") or "insufficient")
    if answerability == "insufficient":
        reason = str(payload.get("uncertainty_reason") or "").strip()
        message = "原始页面中未能看清足够依据。"
        if reason:
            message += f"原因：{reason}"
        return _limitation("visual_evidence_insufficient", message, kind=kind)
    answer_text = str(payload.get("answer_text") or "").strip()
    evidence_texts = [str(value) for value in payload.get("evidence_texts") or []]
    if not answer_text or not evidence_texts:
        return _limitation(
            "visual_evidence_insufficient",
            "原始页面未形成同时包含可见文字依据的可靠答案。",
            kind=kind,
        )
    source = _page_source(
        ir=ir,
        page_no=page_no,
        kind=kind,
        source_unit_id=str(candidate.get("source_unit_id") or ""),
        asset_hash=asset_hash,
        asset_kind=asset_kind,
        bbox=asset_bbox,
        evidence_texts=evidence_texts,
    )
    return {
        "contract_version": VISUAL_PAGE_QA_CONTRACT,
        "answer_status": "answered" if answerability == "direct" else "partial",
        "answerability": answerability,
        "answer_text": answer_text,
        "answer_markdown": answer_text,
        "evidence_tier": "source_document",
        "clarifying_question": "",
        "missing_information": str(payload.get("uncertainty_reason") or "").strip(),
        "knowledge_citations": [],
        "raw_block_matches": [source],
        "absence_proven": False,
        "answer_interpretation": "original_page_visual",
        "limitations": ["document_scope_only"],
        "safe_actions": ["open_parsed_content", "report_possible_omission"],
        "retrieval_path": f"{kind}_original_page_visual",
        "retrieval_mode": "original_page",
        "reranker_applied": False,
        "visual_qa_receipt": {
            key: receipt.get(key)
            for key in (
                "task",
                "model_name",
                "model_id",
                "model_alias",
                "provider_id",
                "config_version",
                "prompt_hash",
                "asset_hash",
                "llm_mode",
            )
        },
    }


def _bound_tool_context(conn: Any, *, frozen: dict[str, Any], session_id: str, user_id: str) -> dict[str, Any]:
    from app.services.document_composable_chat_service import (
        BINDING_KEY, IDENTITY_KEYS, document_binding, load_document_binding, validate_document_scope,
    )
    from app.services.agent_runtime_contracts import canonical_sha256
    contract = frozen.get("composable_qfo_contract") or {}
    if (canonical_sha256(contract) != frozen.get("composable_qfo_contract_hash")
            or contract.get("actor_user_id") != user_id or contract.get("chat_session_id") != session_id):
        raise ValueError("document_visual_contract_drift")
    scope = contract.get("document_context") or {}
    documents = scope.get("documents") or []
    if (scope.get("scope_kind") != "fixed_document" or len(documents) != 1
            or frozen.get("chat_session_id") != session_id or frozen.get("subject_user_id") != user_id):
        raise ValueError("document_visual_scope_invalid")
    context = document_binding(documents[0])
    persisted = load_document_binding(conn, session_id=session_id)
    if context is None or persisted is None or any(context.get(key) != persisted.get(key) for key in (*IDENTITY_KEYS, BINDING_KEY)):
        raise ValueError("document_composable_scope_drift")
    validate_document_scope(conn, persisted, user_id=user_id, is_admin=frozen.get("caller_role") == "admin")
    return persisted


def execute_bound_visual_page_tool(conn: Any, invocation: dict[str, Any]) -> dict[str, Any]:
    """Read through the existing resolver; the model cannot supply a source identity."""
    args = invocation.get("args_json") or {}
    if (set(args) != {"question", "kind"} or args.get("kind") not in {"flow", "table"}
            or not isinstance(args.get("question"), str) or not 1 <= len(args["question"].strip()) <= 1200):
        raise ValueError("document_visual_arguments_invalid")
    frozen = invocation.get("frozen_target_json") or {}
    identity = {"frozen": frozen, "session_id": str(invocation["resource_id"]), "user_id": str(invocation["subject_user_id"])}
    context = _bound_tool_context(conn, **identity)
    answer = resolve_visual_page_question(conn, context, args["question"], kind=args["kind"], require_anchor=True)
    _bound_tool_context(conn, **identity)
    if answer is None:
        answer = _limitation("visual_page_not_located", "未定位到指定图表或原页视觉读取当前不可用，请明确页码和图表。", kind=args["kind"])
    return {
        "ok": True, "terminal": True, "terminal_reason": DOCUMENT_VISUAL_QA_TASK,
        "output": str(answer.get("answer_markdown") or answer.get("answer_text") or ""),
        "document_grounded_answer": answer,
        "display_title": "查看原页图表", "display_summary": "已按原页读取，出处随答案提供",
    }


def revalidate_bound_visual_tool_answer(
    conn: Any, *, frozen: dict[str, Any], session_id: str, user_id: str, rows: list[dict[str, Any]],
) -> dict[str, Any] | None:
    visual_rows = [row for row in rows if row.get("tool_name") == "document_read_visual_page"]
    if not visual_rows:
        return None
    if len(visual_rows) != 1 or visual_rows[0].get("status") != "succeeded" or visual_rows[0].get("effect_committed") is not True:
        raise ValueError("document_visual_receipt_invalid")
    context = _bound_tool_context(conn, frozen=frozen, session_id=session_id, user_id=user_id)
    answer = (visual_rows[0].get("result_json") or {}).get("document_grounded_answer")
    if not isinstance(answer, dict) or answer.get("contract_version") != VISUAL_PAGE_QA_CONTRACT:
        raise ValueError("document_visual_answer_invalid")
    sources = answer.get("raw_block_matches") or []
    if answer.get("answer_status") in {"answered", "partial"} and not sources:
        raise ValueError("document_visual_source_missing")
    for source in sources:
        validate_visual_page_source(conn, source=source, document_contexts=[context])
    return answer


def visual_tool_display_answer(answer: dict[str, Any], publications: list[dict[str, Any]], unfinished_status: str) -> dict[str, Any]:
    """Keep the vision receipt intact; expose Host coverage in the existing answer card."""
    text = "\n\n".join(part for part in [
        *(str(item["body_markdown"]) for item in publications), str(answer["answer_markdown"]), unfinished_status,
    ] if part)
    display = {**answer, "answer_markdown": text, "answer_text": text}
    if unfinished_status and answer.get("answer_status") in {"answered", "partial"}:
        display["answer_status"] = "partial"
        display["answerability"] = "partial"
    return display


def validate_visual_page_source(
    conn: Any,
    *,
    source: dict[str, Any],
    document_contexts: list[dict[str, Any]],
) -> dict[str, Any]:
    source_document_id = str(source.get("source_document_id") or "")
    parse_run_id = str(source.get("parse_run_id") or "")
    owners = [
        item
        for item in document_contexts
        if isinstance(item, dict)
        and str(item.get("source_document_id") or "") == source_document_id
        and str(item.get("parse_run_id") or "") == parse_run_id
    ]
    if len(owners) != 1 or str(source.get("unit_kind") or "") != "visual_page":
        raise ValueError("document_source_identity_mismatch")
    identity = {
        key: source.get(key)
        for key in (
            "source_document_id",
            "parse_run_id",
            "document_ir_hash",
            "unit_kind",
            "page_no",
            "source_unit_id",
            "asset_hash",
            "asset_kind",
            "bbox",
        )
    }
    if _source_key(identity) != str(source.get("source_key") or ""):
        raise ValueError("document_source_identity_mismatch")
    try:
        loaded = load_document_ir(conn, parse_run_id)
        from app.services.document_ocr_quality import filter_ir_for_ocr_quality, unreliable_pages
        ir = filter_ir_for_ocr_quality(loaded.get("document_ir") or {}, unreliable_pages(loaded.get("ocr_quality")))
        if (
            str(loaded.get("source_document_id") or "") != source_document_id
            or str(ir.get("ir_hash") or "") != str(source.get("document_ir_hash") or "")
        ):
            raise ValueError("document_source_hash_mismatch")
        file_row = _source_file_row(
            conn,
            source_document_id=source_document_id,
            parse_run_id=parse_run_id,
        )
        candidate = {
            "kind": "flow" if str(source.get("asset_kind") or "") == "figure_crop" else "table",
            "page_no": int(source.get("page_no") or 0),
            "source_unit_id": str(source.get("source_unit_id") or ""),
        }
        _payload, asset_hash, asset_kind, bbox = _render_visual_asset(
            require_local_path(file_row),
            ir,
            candidate,
        )
    except (DocumentIrRepositoryError, FileNotFoundError, FileResolverError, ValueError) as exc:
        raise ValueError("document_source_hash_mismatch") from exc
    if (
        asset_hash != str(source.get("asset_hash") or "")
        or asset_kind != str(source.get("asset_kind") or "")
        or bbox != list(source.get("bbox") or [])
    ):
        raise ValueError("document_source_hash_mismatch")
    return {
        "source_key": source.get("source_key"),
        "source_kind": "document_visual_page",
        "trust_label": "原始页面视觉证据",
        "source_text": str(source.get("quote_text") or ""),
        "complete_block_available": True,
        "page_no": source.get("page_no"),
        "locator": source.get("locator"),
        "source_role": "visual_page",
        "asset_hash": source.get("asset_hash"),
        "matched_excerpt": source.get("matched_excerpt"),
        "source_file_id": str(file_row["file_id"]),
        "source_file_sha256": str(file_row.get("file_sha256") or ""),
        "source_unit_id": str(source.get("source_unit_id") or ""),
        "asset_kind": asset_kind,
    }


__all__ = [
    "VISUAL_PAGE_QA_CONTRACT",
    "VisualPageQaCandidate",
    "is_flow_visual_question",
    "render_pdf_page",
    "resolve_visual_page_question",
    "validate_visual_page_source",
]
