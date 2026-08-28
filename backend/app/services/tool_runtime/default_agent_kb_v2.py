from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re
import unicodedata
from typing import Any, Iterable, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.database import fetch_all
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.document_dual_layer_rag_service import (
    _validate_answerability_result,
)
from app.services.knowledge_source_projection_service import (
    SCOPE_SYSTEM_KB,
    HostReceiptRegistry,
)
from app.services.tool_runtime.registry import ToolBuilder, ToolDispatchResult


DEFAULT_AGENT_KB_V2_FINALIZE_TOOL_NAME = "finalize_kb_answer_v2"
CLAIM_EVIDENCE_CONTRACT_VERSION = "default_agent_kb_claim_evidence_validation/v1"
KB_DECISION_CONTRACT_VERSION = "default_agent_kb_decision_v2"
KB_TERMINAL_REASON = "default_agent_kb_v2"
KB_TERMINAL_STEP = "default_agent_kb_grounding_v2_finalize"
CLAIM_UNCOVERED_REASON = "claim_numeric_evidence_uncovered"
FINALIZER_INVALID_CODE = "agent_finalizer_kb_claim_evidence_invalid"
KB_V2_PUBLIC_PAYLOAD_MAX_BYTES = 128 * 1024

KB_NUMERIC_NONE_TEXT = (
    "当前证据未直接支持回答中的具体剂量、频次、疗程或配制操作，"
    "系统未展示这些结论。请查看原文或缩小问题范围。"
)
KB_EMPTY_TEXT = "当前知识库检索结果未提供可逐字核验的回答依据，系统未展示模型补充内容。"
KB_RETRIEVAL_FAILURE_TEXT = "本轮知识库检索未完成，系统未展示未经证据验证的回答。请稍后重试。"
KB_CONFLICT_TEXT = "当前可核验证据存在冲突，系统未合并或选择其中一个结论。请分别查看原文。"
KB_CLARIFICATION_TEXT = "当前问题缺少完成证据核验所需的对象或范围，请补充后重试。"
KB_PARTIAL_LIMITATION_TEXT = "部分主张缺少逐字证据覆盖，系统已隐藏这些内容。"

class DefaultAgentKbV2ContractError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ClaimAtom:
    atom_type: str
    source_text: str
    normalized_text: str
    start: int
    end: int
    composite: bool = False


class DefaultAgentKbV2ClaimSupport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str = ""
    exact_quote: str = ""
    evidence_token_id: str = Field(
        "",
        description="The exact Evidence Token returned on the same search candidate.",
    )
    evidence_subject: str = ""
    target_relation: Literal["same_target", "related_other", "uncertain"] = "uncertain"


class DefaultAgentKbV2ResolvedClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = ""
    question_span: str = ""
    target_text: str = ""
    supports: list[DefaultAgentKbV2ClaimSupport] = Field(default_factory=list)


class DefaultAgentKbV2UnresolvedClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = ""
    question_span: str = ""
    reason: str = ""


class DefaultAgentKbV2ModelResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_targets: list[str] = Field(default_factory=list)
    retrieval_focus_terms: list[str] = Field(default_factory=list)
    disposition_hint: Literal["none", "needs_clarification", "conflict"] = "none"
    clarifying_question: str = ""
    resolved_claims: list[DefaultAgentKbV2ResolvedClaim] = Field(default_factory=list)
    unresolved_claims: list[DefaultAgentKbV2UnresolvedClaim] = Field(default_factory=list)


DEFAULT_AGENT_KB_V2_FINALIZE_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": DEFAULT_AGENT_KB_V2_FINALIZE_TOOL_NAME,
        "description": (
            "在调用 search_skill_kb 且取得结果后，以逐主张、逐字引文和 Evidence Token "
            "提交最终回答。调用本工具即结束本轮；不得先输出自由文本答案。"
        ),
        "parameters": DefaultAgentKbV2ModelResult.model_json_schema(),
    },
}


@dataclass(frozen=True)
class DurableKbToken:
    token_id: str
    source_invocation_id: str
    candidate_id: str
    quote_text: str
    source_chunk_id: str | None
    source_ref: str | None
    result_index: int
    document_id: str | None
    page_no: int | None


@dataclass(frozen=True)
class DefaultAgentKbEvidenceContext:
    run_id: str
    attempt_id: str
    search_invocation_ids: tuple[str, ...]
    tokens: dict[str, DurableKbToken]
    registry: HostReceiptRegistry

    @property
    def model_visible_token_ids(self) -> frozenset[str]:
        return frozenset(self.tokens)

    @property
    def visible_candidates(self) -> list[dict[str, Any]]:
        return [
            {
                "candidate_id": token.candidate_id,
                "evidence_tier": "source_document",
                "doc_title": (
                    self.registry.get(token.source_ref).document_name
                    if token.source_ref and self.registry.get(token.source_ref)
                    else ""
                ),
                "page_no": token.page_no,
                "source_type": "paragraph",
                "section_path": [],
                "text": token.quote_text,
                "evidence_token_id": token.token_id,
            }
            for token in self.tokens.values()
        ]


_NUMBER = r"(?:\d+(?:\.\d+)?|\.\d+)"
_RANGE = rf"{_NUMBER}(?:\s*[~～—–-]\s*{_NUMBER})?"
_DOSE_UNIT = r"(?:μg|ug|mcg|mg|g|kg|mL|ml|L|l|IU|U|mmol|mol)"
_FORMULATION_TERM = r"(?:干混悬剂|混悬液|胶囊|颗粒剂|颗粒|注射液|片剂|片|口服液|溶液剂|乳膏|喷雾剂)"

_COMPOSITE_PATTERNS = (
    re.compile(rf"{_NUMBER}\s*{_DOSE_UNIT}\s*(?:×|x|X|\*)\s*{_NUMBER}(?:\s*(?:粒|片|袋|支|次))?", re.I),
    re.compile(rf"{_NUMBER}\s*{_DOSE_UNIT}\s*\+\s*{_NUMBER}\s*{_DOSE_UNIT}", re.I),
    re.compile(
        rf"{_NUMBER}\s*{_DOSE_UNIT}(?:\s*/\s*{_DOSE_UNIT})?"
        rf"[^，。；\n]{{0,16}}(?:加水(?:配制|稀释)?|按体积量取|拆分|混合|稀释|研碎|换算|倍增)",
        re.I,
    ),
    re.compile(
        rf"{_NUMBER}\s*(?:%|{_DOSE_UNIT}\s*/\s*{_DOSE_UNIT})"
        rf"[^，。；\n]{{0,16}}按[^，。；\n]{{0,12}}{_NUMBER}\s*(?:mL|ml|L|l)"
        rf"[^，。；\n]{{0,8}}(?:量取|给药)",
        re.I,
    ),
    re.compile(r"(?:两|2)种规格(?:进行)?组合|组合(?:现有)?规格|规格组合"),
    re.compile(r"按[^，。；\n]{0,16}体积(?:量取|给药)|按体积量取"),
    re.compile(r"(?:总剂量|剂量)[^，。；\n]{0,12}(?:拆分|分成)[^，。；\n]{0,8}次"),
    re.compile(
        rf"(?:剂型|制剂|{_FORMULATION_TERM})"
        rf"[^，。；\n]{{0,12}}(?:换算|转换为)[^，。；\n]{{0,16}}"
        rf"(?:剂型|制剂|{_FORMULATION_TERM})"
    ),
)
_PREPARATION_PATTERN = re.compile(
    r"按体积量取|加水(?:配制|稀释)?|相加|拆分|倍增|稀释|研碎|配制|换算|混合|组合规格|规格组合"
)
_DOSE_PATTERN = re.compile(rf"{_RANGE}\s*{_DOSE_UNIT}(?:\s*/\s*\([^)]{{1,24}}\)|\s*/\s*(?:kg|m2|m²|d|day))?", re.I)
_FREQUENCY_PATTERNS = (
    re.compile(r"每日\s*\d+\s*次"),
    re.compile(r"每\s*\d+\s*(?:小时|h)"),
    re.compile(r"\d+\s*次\s*/\s*(?:d|日|天)", re.I),
    re.compile(r"\b(?:qd|bid|tid|qid|q\d+h)\b", re.I),
    re.compile(r"(?:早餐|午餐|晚餐|睡前)(?:前|后)(?:和|及|、)?(?:早餐|午餐|晚餐|睡前)?(?:前|后)?"),
)
_DURATION_PATTERN = re.compile(
    rf"{_RANGE}\s*(?:(?:天|日|周|个月|月)(?:疗程)?|(?:d|day|days|wk|week|weeks)\b)",
    re.I,
)
_ROUTE_PATTERN = re.compile(r"口服|静脉滴注|静脉注射|静滴|静注|肌内注射|肌注|鼻内给药|鼻内|皮下注射|外用|吸入")
_FORMULATION_PATTERN = re.compile(_FORMULATION_TERM)
_THRESHOLD_PATTERNS = (
    re.compile(r"大于|小于|至少|不超过|不少于|不低于|高于|低于|阈值"),
    re.compile(rf"(?:大于|小于|至少|不超过|不少于|不低于|高于|低于|≥|≤|>|<)\s*{_RANGE}(?:\s*{_DOSE_UNIT}|\s*%)?", re.I),
    re.compile(rf"{_RANGE}\s*%"),
    re.compile(rf"{_NUMBER}\s*[:：/]\s*{_NUMBER}"),
)


def normalize_claim_atom_text(value: str) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).lower()
    text = re.sub(r"(?<=[0-9a-z])\s*[x*×]\s*(?=\d)", "×", text)
    text = text.replace("／", "/").replace("·", "·").replace("•", "·")
    text = re.sub(r"[~〜—–-]", "～", text)
    text = re.sub(r"[，,；;：:]", lambda match: {",": "，", ";": "；", ":": "："}.get(match.group(0), match.group(0)), text)
    text = re.sub(r"\s+", "", text)
    return text


def _atom(atom_type: str, match: re.Match[str], *, composite: bool = False) -> ClaimAtom:
    source = match.group(0)
    return ClaimAtom(
        atom_type=atom_type,
        source_text=source,
        normalized_text=normalize_claim_atom_text(source),
        start=match.start(),
        end=match.end(),
        composite=composite,
    )


def extract_high_risk_claim_atoms(text: str) -> tuple[ClaimAtom, ...]:
    value = str(text or "")
    atoms: list[ClaimAtom] = []
    for pattern in _COMPOSITE_PATTERNS:
        atoms.extend(_atom("preparation_method", match, composite=True) for match in pattern.finditer(value))
    atoms.extend(_atom("preparation_method", match, composite=True) for match in _PREPARATION_PATTERN.finditer(value))
    for match in _DOSE_PATTERN.finditer(value):
        atoms.append(_atom("dose_amount", match))
        unit_match = re.search(_DOSE_UNIT, match.group(0), re.I)
        if unit_match:
            start = match.start() + unit_match.start()
            end = match.start() + unit_match.end()
            source = value[start:end]
            atoms.append(ClaimAtom("unit", source, normalize_claim_atom_text(source), start, end))
    for pattern in _FREQUENCY_PATTERNS:
        atoms.extend(_atom("frequency", match) for match in pattern.finditer(value))
    atoms.extend(_atom("duration", match) for match in _DURATION_PATTERN.finditer(value))
    atoms.extend(_atom("route", match) for match in _ROUTE_PATTERN.finditer(value))
    atoms.extend(_atom("formulation", match) for match in _FORMULATION_PATTERN.finditer(value))
    for pattern in _THRESHOLD_PATTERNS:
        atoms.extend(_atom("quantitative_threshold", match) for match in pattern.finditer(value))
    unique: dict[tuple[str, int, int, bool], ClaimAtom] = {}
    for item in atoms:
        unique[(item.atom_type, item.start, item.end, item.composite)] = item
    return tuple(sorted(unique.values(), key=lambda item: (item.start, item.end, item.atom_type)))


def _sha256_text(value: str) -> str:
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()


def _token_payload_hash(payload: dict[str, Any]) -> str:
    return canonical_sha256(payload)


def _candidate_id(item: dict[str, Any], payload: dict[str, Any]) -> str:
    return str(
        item.get("candidate_id")
        or payload.get("candidate_id")
        or item.get("source_chunk_id")
        or payload.get("source_chunk_id")
        or item.get("ref_id")
        or payload.get("ref_id")
        or item.get("source_ref")
        or payload.get("source_ref")
        or ""
    ).strip()


def load_default_agent_kb_evidence_context(
    conn: Any,
    *,
    run_id: str,
    attempt_id: str,
) -> DefaultAgentKbEvidenceContext:
    rows = fetch_all(
        conn,
        """SELECT invocation.invocation_id,receipt.status,receipt.result_json,receipt.evidence_refs
             FROM domain_tool_invocations invocation
             JOIN domain_tool_receipts receipt ON receipt.invocation_id=invocation.invocation_id
            WHERE invocation.run_id=%s AND invocation.attempt_id=%s
              AND invocation.tool_name='search_skill_kb'
            ORDER BY invocation.created_at,invocation.invocation_id""",
        (run_id, attempt_id),
    )
    if not rows:
        raise DefaultAgentKbV2ContractError("default_agent_kb_v2_search_required")
    invocation_ids = tuple(str(row["invocation_id"]) for row in rows)
    registry = HostReceiptRegistry(
        request_id=f"kb-v2:{run_id}",
        scope=SCOPE_SYSTEM_KB,
        run_id=run_id,
    )
    result_items: dict[tuple[str, int], dict[str, Any]] = {}
    expected_token_ids: set[str] = set()
    for row in rows:
        result = dict(row.get("result_json") or {})
        private = result.get("_host_finalizer")
        if isinstance(private, dict):
            for receipt in private.get("source_receipts") or []:
                if not isinstance(receipt, dict):
                    raise DefaultAgentKbV2ContractError("default_agent_kb_v2_source_receipt_invalid")
                registry.restore_public(receipt)
        results = result.get("results")
        if not isinstance(results, list):
            continue
        for index, item in enumerate(results):
            if not isinstance(item, dict):
                raise DefaultAgentKbV2ContractError("default_agent_kb_v2_candidate_invalid")
            token_id = str(item.get("evidence_token_id") or "").strip()
            if not token_id:
                raise DefaultAgentKbV2ContractError("default_agent_kb_v2_candidate_token_missing")
            expected_token_ids.add(token_id)
            result_items[(str(row["invocation_id"]), index)] = item

    token_rows = fetch_all(
        conn,
        """SELECT token_id,source_invocation_id,sequence,canonical_payload_json,
                  canonical_payload_hash
             FROM agent_host_evidence_tokens
            WHERE runtime_run_id=%s
            ORDER BY sequence,token_id""",
        (run_id,),
    )
    tokens: dict[str, DurableKbToken] = {}
    for row in token_rows:
        source_invocation_id = str(row.get("source_invocation_id") or "")
        if source_invocation_id not in invocation_ids:
            continue
        payload = row.get("canonical_payload_json")
        if not isinstance(payload, dict) or _token_payload_hash(payload) != str(row.get("canonical_payload_hash") or ""):
            raise DefaultAgentKbV2ContractError("default_agent_kb_v2_durable_token_hash_invalid")
        token_id = str(row.get("token_id") or "")
        if token_id != str(payload.get("token_id") or ""):
            raise DefaultAgentKbV2ContractError("default_agent_kb_v2_durable_token_identity_invalid")
        try:
            result_index = int(payload.get("result_index"))
        except (TypeError, ValueError) as exc:
            raise DefaultAgentKbV2ContractError("default_agent_kb_v2_durable_token_index_invalid") from exc
        item = result_items.get((source_invocation_id, result_index))
        if item is None or str(item.get("evidence_token_id") or "") != token_id:
            raise DefaultAgentKbV2ContractError("default_agent_kb_v2_model_visible_token_invalid")
        durable_candidate_id = _candidate_id({}, payload)
        visible_candidate_id = str(item.get("candidate_id") or "").strip()
        if (
            durable_candidate_id
            and visible_candidate_id
            and durable_candidate_id != visible_candidate_id
        ):
            raise DefaultAgentKbV2ContractError("default_agent_kb_v2_candidate_identity_mismatch")
        candidate_id = durable_candidate_id or visible_candidate_id
        if not candidate_id:
            raise DefaultAgentKbV2ContractError("default_agent_kb_v2_candidate_identity_missing")
        source_ref = str(payload.get("source_ref") or "").strip() or None
        receipt = registry.get(source_ref) if source_ref else None
        if receipt is None:
            raise DefaultAgentKbV2ContractError("default_agent_kb_v2_source_receipt_missing")
        source_chunk_id = str(payload.get("source_chunk_id") or "").strip() or None
        if source_chunk_id and receipt.chunk_id and source_chunk_id != receipt.chunk_id:
            raise DefaultAgentKbV2ContractError("default_agent_kb_v2_source_chunk_mismatch")
        tokens[token_id] = DurableKbToken(
            token_id=token_id,
            source_invocation_id=source_invocation_id,
            candidate_id=candidate_id,
            quote_text=str(payload.get("quote_text") or ""),
            source_chunk_id=source_chunk_id,
            source_ref=source_ref,
            result_index=result_index,
            document_id=receipt.document_id,
            page_no=receipt.page_no,
        )
    if set(tokens) != expected_token_ids:
        raise DefaultAgentKbV2ContractError("default_agent_kb_v2_durable_token_set_invalid")
    return DefaultAgentKbEvidenceContext(
        run_id=run_id,
        attempt_id=attempt_id,
        search_invocation_ids=invocation_ids,
        tokens=tokens,
        registry=registry,
    )


def validate_claim_evidence_coverage(
    *,
    claim_text: str,
    citations: Iterable[dict[str, Any]],
    durable_tokens: dict[str, DurableKbToken],
) -> dict[str, Any]:
    text = str(claim_text or "").strip()
    claim_hash = _sha256_text(text)
    valid_citations: list[dict[str, Any]] = []
    rejection_codes: list[str] = []
    for citation in citations or ():
        if not isinstance(citation, dict):
            rejection_codes.append("citation_shape_invalid")
            continue
        token_id = str(citation.get("evidence_token_id") or "").strip()
        candidate_id = str(citation.get("candidate_id") or "").strip()
        quote = str(citation.get("exact_quote") or "")
        token = durable_tokens.get(token_id)
        if token is None:
            rejection_codes.append("evidence_token_invalid")
            continue
        if not candidate_id or candidate_id != token.candidate_id:
            rejection_codes.append("candidate_token_mismatch")
            continue
        if not quote or quote not in token.quote_text:
            rejection_codes.append("exact_quote_token_mismatch")
            continue
        valid_citations.append({
            "candidate_id": candidate_id,
            "exact_quote": quote,
            "evidence_token_id": token_id,
            **(
                {"evidence_subject": str(citation.get("evidence_subject") or "")}
                if citation.get("evidence_subject") is not None
                else {}
            ),
            **(
                {"target_relation": str(citation.get("target_relation") or "")}
                if citation.get("target_relation") is not None
                else {}
            ),
        })
    atoms = extract_high_risk_claim_atoms(text)
    atom_results: list[dict[str, Any]] = []
    for atom in atoms:
        supporting = [
            citation
            for citation in valid_citations
            if atom.normalized_text
            and atom.normalized_text in normalize_claim_atom_text(citation["exact_quote"])
        ]
        atom_results.append({
            "atom_type": atom.atom_type,
            "atom_hash": _sha256_text(
                f"{atom.atom_type}\0{atom.normalized_text}\0{int(atom.composite)}"
            ),
            "covered": bool(supporting),
            "supporting_token_ids": sorted({item["evidence_token_id"] for item in supporting}),
            "supporting_quote_hashes": sorted({_sha256_text(item["exact_quote"]) for item in supporting}),
            "reason": "" if supporting else CLAIM_UNCOVERED_REASON,
            "composite": bool(atom.composite),
        })
    uncovered_count = sum(1 for item in atom_results if not item["covered"])
    valid = bool(text and valid_citations) and uncovered_count == 0
    if not valid_citations:
        rejection_codes.append("claim_citation_required")
    return {
        "contract_version": CLAIM_EVIDENCE_CONTRACT_VERSION,
        "status": "valid" if valid else "invalid",
        "claim_hash": claim_hash,
        "atoms": atom_results,
        "uncovered_atom_count": uncovered_count,
        "supporting_token_ids": sorted({item["evidence_token_id"] for item in valid_citations}),
        "rejection_codes": list(dict.fromkeys(rejection_codes)),
        "validated_citations": valid_citations,
    }


def _safe_unresolved(count: int) -> list[dict[str, str]]:
    if count <= 0:
        return []
    return [{
        "text": "部分主张因证据覆盖不足未展示",
        "question_span": "",
        "reason": CLAIM_UNCOVERED_REASON,
    }]


def _reattach_declared_evidence_tokens(
    validated: dict[str, Any],
    raw_result: dict[str, Any],
) -> dict[str, Any]:
    declared: dict[tuple[str, str, str, str, str], set[str]] = {}
    for claim in raw_result.get("resolved_claims") or []:
        if not isinstance(claim, dict):
            continue
        claim_text = str(claim.get("text") or "").strip()
        for support in claim.get("supports") or []:
            if not isinstance(support, dict):
                continue
            key = (
                claim_text,
                str(support.get("candidate_id") or ""),
                str(support.get("exact_quote") or ""),
                str(support.get("evidence_subject") or ""),
                str(support.get("target_relation") or "uncertain"),
            )
            declared.setdefault(key, set()).add(
                str(support.get("evidence_token_id") or "").strip()
            )
    result = dict(validated)
    claims: list[dict[str, Any]] = []
    for claim in validated.get("resolved_claims") or []:
        projected = dict(claim)
        supports: list[dict[str, Any]] = []
        for support in claim.get("supports") or []:
            projected_support = dict(support)
            key = (
                str(claim.get("text") or "").strip(),
                str(support.get("candidate_id") or ""),
                str(support.get("exact_quote") or ""),
                str(support.get("evidence_subject") or ""),
                str(support.get("target_relation") or "uncertain"),
            )
            token_ids = declared.get(key, set())
            if len(token_ids) == 1:
                token_id = next(iter(token_ids))
                if token_id:
                    projected_support["evidence_token_id"] = token_id
            supports.append(projected_support)
        projected["supports"] = supports
        claims.append(projected)
    result["resolved_claims"] = claims
    return result


def _render(answerability: str, claims: list[dict[str, Any]], *, has_limitations: bool) -> str:
    if answerability == "conflict":
        return KB_CONFLICT_TEXT
    if answerability == "needs_clarification":
        return KB_CLARIFICATION_TEXT
    if answerability == "none" or not claims:
        return KB_NUMERIC_NONE_TEXT
    texts = [str(claim.get("text") or "").strip() for claim in claims if str(claim.get("text") or "").strip()]
    output = texts[0] if len(texts) == 1 else "\n".join(
        f"{index}. {text}" for index, text in enumerate(texts, start=1)
    )
    if has_limitations:
        output = f"{output}\n\n{KB_PARTIAL_LIMITATION_TEXT}"
    return output


_TERMINAL_CORE_KEYS = (
    "contract_version",
    "decision_status",
    "answerability",
    "question_targets",
    "resolved_claims",
    "unresolved_claims",
    "evidence_refs",
    "claim_set_hash",
    "model_visible_token_set_hash",
    "output",
    "terminal_origin",
    "trace_step",
)


def _seal_terminal(core: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "ok": True,
        "status": "success",
        "terminal": True,
        "terminal_reason": KB_TERMINAL_REASON,
        **core,
    }
    payload["result_hash"] = canonical_sha256({key: payload.get(key) for key in _TERMINAL_CORE_KEYS})
    if len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > KB_V2_PUBLIC_PAYLOAD_MAX_BYTES:
        raise DefaultAgentKbV2ContractError("default_agent_kb_v2_payload_too_large")
    return payload


def build_default_agent_kb_v2_terminal(
    *,
    question: str,
    raw_result: dict[str, Any],
    context: DefaultAgentKbEvidenceContext,
) -> dict[str, Any]:
    try:
        parsed = DefaultAgentKbV2ModelResult.model_validate(raw_result).model_dump()
    except Exception as exc:  # noqa: BLE001 - stable tool contract failure
        raise DefaultAgentKbV2ContractError("default_agent_kb_v2_schema_invalid") from exc
    validated = _reattach_declared_evidence_tokens(
        _validate_answerability_result(
            parsed,
            question=str(question or "").strip(),
            visible_candidates=context.visible_candidates,
        ),
        parsed,
    )
    accepted: list[dict[str, Any]] = []
    validation_summaries: list[dict[str, Any]] = []
    rejected_count = 0
    for claim in validated.get("resolved_claims") or []:
        result = validate_claim_evidence_coverage(
            claim_text=str(claim.get("text") or ""),
            citations=list(claim.get("supports") or []),
            durable_tokens=context.tokens,
        )
        validation_summaries.append({
            "claim_hash": result["claim_hash"],
            "status": result["status"],
            "uncovered_atom_count": result["uncovered_atom_count"],
            "atom_hashes": [item["atom_hash"] for item in result["atoms"]],
        })
        if result["status"] != "valid":
            rejected_count += 1
            continue
        accepted.append({
            "text": str(claim.get("text") or "").strip(),
            "question_span": str(claim.get("question_span") or ""),
            "target_text": str(claim.get("target_text") or ""),
            "supports": list(result["validated_citations"]),
        })
    prior_unresolved_count = len(validated.get("unresolved_claims") or [])
    unresolved = _safe_unresolved(prior_unresolved_count + rejected_count)
    requested = str(validated.get("answerability") or "none")
    if accepted:
        answerability = "partial" if unresolved else "direct"
    elif requested in {"conflict", "needs_clarification"} and rejected_count == 0:
        answerability = requested
    else:
        answerability = "none"
    evidence_refs = sorted({
        str(support.get("evidence_token_id") or "")
        for claim in accepted
        for support in claim.get("supports") or []
        if str(support.get("evidence_token_id") or "")
    })
    output = _render(answerability, accepted, has_limitations=bool(unresolved))
    core = {
        "contract_version": KB_DECISION_CONTRACT_VERSION,
        "decision_status": "ok",
        "answerability": answerability,
        "question_targets": list(validated.get("question_targets") or []),
        "resolved_claims": accepted,
        "unresolved_claims": unresolved,
        "evidence_refs": evidence_refs,
        "claim_set_hash": canonical_sha256(accepted),
        "model_visible_token_set_hash": canonical_sha256(sorted(context.model_visible_token_ids)),
        "output": output,
        "terminal_origin": "runtime_model_claims",
        "trace_step": {
            "step": KB_TERMINAL_STEP,
            "contract_version": KB_DECISION_CONTRACT_VERSION,
            "claim_evidence_contract_version": CLAIM_EVIDENCE_CONTRACT_VERSION,
            "decision_status": "ok",
            "answerability": answerability,
            "resolved_claim_count": len(accepted),
            "rejected_claim_count": rejected_count,
            "unresolved_claim_count": len(unresolved),
            "evidence_token_count": len(evidence_refs),
            "validation_hash": canonical_sha256(validation_summaries),
        },
    }
    return _seal_terminal(core)


def build_default_agent_kb_no_evidence_terminal(
    *,
    outcome: str,
    error_code: str = "",
    model_visible_token_ids: Iterable[str] = (),
) -> dict[str, Any]:
    if outcome not in {"empty", "error"}:
        raise ValueError("default_agent_kb_v2_no_evidence_outcome_invalid")
    output = KB_EMPTY_TEXT if outcome == "empty" else KB_RETRIEVAL_FAILURE_TEXT
    visible_token_ids = sorted({str(item) for item in model_visible_token_ids if str(item)})
    core = {
        "contract_version": KB_DECISION_CONTRACT_VERSION,
        "decision_status": "ok",
        "answerability": "none",
        "question_targets": [],
        "resolved_claims": [],
        "unresolved_claims": [],
        "evidence_refs": [],
        "claim_set_hash": canonical_sha256([]),
        "model_visible_token_set_hash": canonical_sha256(visible_token_ids),
        "output": output,
        "terminal_origin": f"host_search_{outcome}",
        "trace_step": {
            "step": KB_TERMINAL_STEP,
            "contract_version": KB_DECISION_CONTRACT_VERSION,
            "claim_evidence_contract_version": CLAIM_EVIDENCE_CONTRACT_VERSION,
            "decision_status": "ok",
            "answerability": "none",
            "retrieval_outcome": outcome,
            "retrieval_error_code": str(error_code or "")[:160],
            "resolved_claim_count": 0,
            "rejected_claim_count": 0,
            "unresolved_claim_count": 0,
            "evidence_token_count": 0,
            "validation_hash": canonical_sha256([]),
        },
    }
    return _seal_terminal(core)


def _terminal_core(payload: dict[str, Any]) -> dict[str, Any]:
    return {key: payload.get(key) for key in _TERMINAL_CORE_KEYS}


def revalidate_default_agent_kb_v2_terminal(
    *,
    question: str,
    payload: dict[str, Any],
    context: DefaultAgentKbEvidenceContext,
) -> dict[str, Any]:
    origin = str(payload.get("terminal_origin") or "")
    if origin in {"host_search_empty", "host_search_error"}:
        trace = payload.get("trace_step") if isinstance(payload.get("trace_step"), dict) else {}
        expected = build_default_agent_kb_no_evidence_terminal(
            outcome="empty" if origin.endswith("empty") else "error",
            error_code=str(trace.get("retrieval_error_code") or ""),
            model_visible_token_ids=context.model_visible_token_ids,
        )
    elif origin == "runtime_model_claims":
        answerability = str(payload.get("answerability") or "none")
        unresolved = list(payload.get("unresolved_claims") or [])
        raw = {
            "question_targets": list(payload.get("question_targets") or []),
            "retrieval_focus_terms": [],
            "disposition_hint": answerability if answerability in {"conflict", "needs_clarification"} else "none",
            "clarifying_question": "",
            "resolved_claims": list(payload.get("resolved_claims") or []),
            "unresolved_claims": unresolved,
        }
        expected = build_default_agent_kb_v2_terminal(
            question=question,
            raw_result=raw,
            context=context,
        )
    else:
        raise DefaultAgentKbV2ContractError(FINALIZER_INVALID_CODE)
    expected_core = _terminal_core(expected)
    actual_core = _terminal_core(payload)
    if origin == "runtime_model_claims":
        # Rejected model claims are intentionally absent from the terminal's
        # resolved claim set, so the persistent finalizer can only and must
        # revalidate the retained exact set.  Keep aggregate rejection telemetry
        # integrity-bound by result_hash, but exclude those two non-authoritative
        # counters from the semantic equality check.
        actual_trace = actual_core.get("trace_step")
        expected_trace = expected_core.get("trace_step")
        if not isinstance(actual_trace, dict) or not isinstance(expected_trace, dict):
            raise DefaultAgentKbV2ContractError(FINALIZER_INVALID_CODE)
        rejected_count = actual_trace.get("rejected_claim_count")
        validation_hash = str(actual_trace.get("validation_hash") or "")
        if (
            isinstance(rejected_count, bool)
            or not isinstance(rejected_count, int)
            or rejected_count < 0
            or not re.fullmatch(r"[0-9a-f]{64}", validation_hash)
            or (rejected_count > 0 and not list(payload.get("unresolved_claims") or []))
        ):
            raise DefaultAgentKbV2ContractError(FINALIZER_INVALID_CODE)
        normalized_trace = dict(actual_trace)
        normalized_trace["rejected_claim_count"] = expected_trace.get("rejected_claim_count")
        normalized_trace["validation_hash"] = expected_trace.get("validation_hash")
        actual_core["trace_step"] = normalized_trace
    if expected_core != actual_core:
        raise DefaultAgentKbV2ContractError(FINALIZER_INVALID_CODE)
    expected_hash = canonical_sha256(_terminal_core(payload))
    if str(payload.get("result_hash") or "") != expected_hash:
        raise DefaultAgentKbV2ContractError(FINALIZER_INVALID_CODE)
    return dict(payload)


def redact_default_agent_kb_v2_result(payload: dict[str, Any]) -> dict[str, Any]:
    value = dict(payload or {})
    value.pop("question_targets", None)
    value.pop("resolved_claims", None)
    value.pop("unresolved_claims", None)
    value.pop("output", None)
    return value


def build_default_agent_kb_v2_finalize_tool(conn: Any) -> ToolBuilder:
    def _build(run_ctx: Any, _dispatch_ctx: Any):
        def _execute(args: dict[str, Any]) -> ToolDispatchResult:
            audit = run_ctx.audit_source_context if isinstance(run_ctx.audit_source_context, dict) else {}
            attempt_id = str(audit.get("attempt_id") or "").strip()
            if not attempt_id:
                rows = fetch_all(
                    conn,
                    "SELECT attempt_id FROM agent_host_runs WHERE runtime_run_id=%s",
                    (run_ctx.run_id,),
                )
                attempt_id = str((rows[0] if rows else {}).get("attempt_id") or "")
            try:
                context = load_default_agent_kb_evidence_context(
                    conn,
                    run_id=str(run_ctx.run_id),
                    attempt_id=attempt_id,
                )
                terminal = build_default_agent_kb_v2_terminal(
                    question=str(audit.get("current_user_message") or ""),
                    raw_result=dict(args or {}),
                    context=context,
                )
                return ToolDispatchResult(terminal)
            except DefaultAgentKbV2ContractError as exc:
                return ToolDispatchResult({
                    "ok": False,
                    "status": "failed",
                    "terminal": True,
                    "terminal_reason": KB_TERMINAL_REASON,
                    "contract_version": KB_DECISION_CONTRACT_VERSION,
                    "decision_status": "contract_invalid",
                    "answerability": None,
                    "error": exc.code,
                    "output": "本轮证据判定失败。",
                    "trace_step": {
                        "step": KB_TERMINAL_STEP,
                        "contract_version": KB_DECISION_CONTRACT_VERSION,
                        "decision_status": "contract_invalid",
                        "answerability": None,
                        "validation_error_kind": exc.code,
                    },
                })
        return _execute

    return ToolBuilder(
        schema=DEFAULT_AGENT_KB_V2_FINALIZE_SCHEMA,
        build_executor=_build,
        redact_result=redact_default_agent_kb_v2_result,
        display_projection=lambda _args, _payload=None: {
            "display_title": "核验证据并生成回答",
            "display_summary": "逐主张核验知识库原文",
        },
    )
