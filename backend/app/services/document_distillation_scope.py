from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Any, Iterable


SCOPE_ARTIFACT_MODE = "scope_driven_v1"
DEFAULT_EXCLUDED_ROLES = {
    "bibliography",
    "metadata",
    "methodology",
    "header",
    "footer",
    "unmapped_source_text",
}
ELIGIBLE_ROLES = {"recommendation", "explanatory_body", "table_candidate", "definition", "other"}
TERMINAL_STATUSES = {
    "extracted",
    "no_eligible_knowledge",
    "excluded_with_reason",
    "needs_structure_review",
    "coverage_blocked",
    "blocked_needs_human",
}

_QUESTION_RE = re.compile(r"临\s*床\s*问\s*题\s*(\d{1,3})(?!\d)")
_RECOMMENDATION_RE = re.compile(r"推\s*荐\s*意\s*见\s*(\d{1,3})(?!\d)")
_BIBLIOGRAPHY_RE = re.compile(
    r"(?:[\[［]?\s*参\s*考\s*文\s*献\s*[\]］]?|\bReferences\b)",
    flags=re.IGNORECASE,
)
_SECTION_RE = re.compile(r"(?m)^(\d{1,2}(?:\.\d+){0,2})(?!\d)[ \u3000]+([^\n]{2,80})")
_METADATA_MARKERS = (
    "利益冲突声明",
    "外审专家",
    "方法学组",
    "通信作者",
    "作者贡献",
    "本文编辑",
    "版权所有",
)


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_uri(value: bytes | str) -> str:
    raw = value.encode("utf-8") if isinstance(value, str) else value
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def canonical_hash(value: Any) -> str:
    return sha256_uri(canonical_json(value))


def _node_id(source_id: str, role: str, label: str, ordinal: str, seed: str) -> str:
    return "node_" + hashlib.sha256(f"{source_id}|{role}|{label}|{ordinal}|{seed}".encode()).hexdigest()[:24]


def _structural_block_id(parent_id: str, start: int, end: int, role: str, text: str) -> str:
    return "sblock_" + hashlib.sha256(f"{parent_id}|{start}|{end}|{role}|{sha256_uri(text)}".encode()).hexdigest()[:24]


def _boundary_id(parent_id: str, start: int, role: str, label: str) -> str:
    return "boundary_" + hashlib.sha256(f"{parent_id}|{start}|{role}|{label}".encode()).hexdigest()[:20]


def _looks_metadata(text: str) -> bool:
    compact = re.sub(r"\s+", "", text)
    if len(compact) > 600:
        return False
    return any(marker in compact for marker in _METADATA_MARKERS)


def _heading_matches(text: str) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    for match in _BIBLIOGRAPHY_RE.finditer(text):
        matches.append({"start": match.start(), "role": "bibliography", "label": "bibliography", "ordinal": ""})
    for match in _QUESTION_RE.finditer(text):
        matches.append(
            {
                "start": match.start(),
                "role": "clinical_question",
                "label": f"临床问题 {match.group(1)}",
                "ordinal": match.group(1),
            }
        )
    for match in _RECOMMENDATION_RE.finditer(text):
        matches.append(
            {
                "start": match.start(),
                "role": "recommendation",
                "label": f"推荐意见 {match.group(1)}",
                "ordinal": match.group(1),
            }
        )
    for match in _SECTION_RE.finditer(text):
        label_text = match.group(2).strip()
        if len(label_text) > 32 or re.search(r"[。！？；，,]", label_text):
            continue
        role = "methodology" if re.search(r"指南(?:制订|制定)过程|方法学|文献检索|外部评审|指南传播", label_text) else "explanatory_body"
        matches.append(
            {
                "start": match.start(),
                "role": role,
                "label": f"{match.group(1)} {label_text}",
                "ordinal": match.group(1),
            }
        )
    priority = {"bibliography": 0, "recommendation": 1, "clinical_question": 2, "methodology": 3, "explanatory_body": 4}
    matches.sort(key=lambda value: (int(value["start"]), priority[value["role"]]))
    deduped: list[dict[str, Any]] = []
    for value in matches:
        if deduped and int(deduped[-1]["start"]) == int(value["start"]):
            continue
        deduped.append(value)
    return deduped


def build_structure_artifacts(packet: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    source_id = str(packet.get("source_id") or "")
    packet_blocks = list(packet.get("blocks") or [])
    raw_blocks = sorted(
        [value for value in packet_blocks if value.get("role_hint") != "table_candidate"],
        key=lambda value: (
            int(value.get("page_no") or 0),
            int(value.get("order_index") or 0),
            str(value.get("locator") or ""),
        ),
    ) + sorted(
        [value for value in packet_blocks if value.get("role_hint") == "table_candidate"],
        key=lambda value: (
            str((value.get("source_ref") or {}).get("table_id") or ""),
            int((value.get("source_ref") or {}).get("row_index") or 0),
            int(value.get("page_no") or 0),
            str(value.get("locator") or ""),
        ),
    )
    structural_blocks: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    nodes_by_id: dict[str, dict[str, Any]] = {}
    active_node_id = ""
    bibliography_node_id = ""
    in_bibliography = False
    methodology_ordinal = ""
    active_table_id = ""

    def new_node(role: str, label: str, ordinal: str, seed: str, confidence: str) -> dict[str, Any]:
        node_id = _node_id(source_id, role, label, ordinal, seed)
        node = {
            "structure_node_id": node_id,
            "parent_id": None,
            "role": role,
            "label": label,
            "ordinal": ordinal,
            "page_numbers": [],
            "structural_block_ids": [],
            "candidate_boundary_ids": [],
            "source_role_confidence": confidence,
            "eligible_for_distillation": role in ELIGIBLE_ROLES,
            "status": "ready",
        }
        nodes.append(node)
        nodes_by_id[node_id] = node
        return node

    def append_segment(
        raw: dict[str, Any],
        start: int,
        end: int,
        role: str,
        label: str,
        ordinal: str,
        owner_id: str = "",
        confidence: str = "deterministic",
    ) -> str:
        text = str(raw.get("text") or "")[start:end]
        if not text.strip():
            return owner_id
        block_id = _structural_block_id(str(raw["block_id"]), start, end, role, text)
        block = {
            "block_id": block_id,
            "parent_page_block_id": raw["block_id"],
            "raw_start_offset": start,
            "raw_end_offset": end,
            "raw_text_hash": sha256_uri(text),
            "source_doc_id": raw.get("source_doc_id") or source_id,
            "source_title": raw.get("source_title") or packet.get("source_title"),
            "page_no": int(raw.get("page_no") or 0),
            "paragraph_id": f"{raw.get('paragraph_id') or raw['block_id']}:{start}-{end}",
            "locator": f"{raw.get('locator') or ''};chars:{start}-{end}",
            "block_kind": raw.get("block_kind") or "text_segment",
            "role_hint": raw.get("role_hint") or "body",
            "source_role": role,
            "text": text,
            "block_hash": sha256_uri(text),
        }
        if isinstance(raw.get("source_ref"), dict):
            block["source_ref"] = dict(raw["source_ref"])
        structural_blocks.append(block)
        node = nodes_by_id.get(owner_id)
        if node is None:
            node = new_node(role, label, ordinal, f"{raw['block_id']}:{start}", confidence)
            owner_id = str(node["structure_node_id"])
        node["structural_block_ids"].append(block_id)
        page_no = int(raw.get("page_no") or 0)
        if page_no and page_no not in node["page_numbers"]:
            node["page_numbers"].append(page_no)
        node["candidate_boundary_ids"].append(_boundary_id(str(raw["block_id"]), start, role, label))
        return owner_id

    current_question_id = ""
    for raw in raw_blocks:
        text = str(raw.get("text") or "")
        if not text:
            continue
        role_hint = str(raw.get("role_hint") or "")
        if role_hint in {"header", "footer"}:
            append_segment(raw, 0, len(text), role_hint, role_hint, "", "", "deterministic")
            continue
        if role_hint == "unmapped_source_text":
            node_id = append_segment(
                raw,
                0,
                len(text),
                role_hint,
                "unmapped structured-page text",
                "",
                "",
                "flat_fallback",
            )
            nodes_by_id[node_id]["status"] = "needs_structure_review"
            continue
        if role_hint == "table_candidate":
            source_ref = raw.get("source_ref") if isinstance(raw.get("source_ref"), dict) else {}
            table_id = str(source_ref.get("table_id") or "")
            owner_id = active_node_id if table_id and table_id == active_table_id else ""
            active_node_id = append_segment(
                raw,
                0,
                len(text),
                "table_candidate",
                f"Table {table_id or raw.get('block_id')}",
                "",
                owner_id,
                "deterministic",
            )
            active_table_id = table_id
            continue
        if in_bibliography:
            bibliography_node_id = append_segment(
                raw,
                0,
                len(text),
                "bibliography",
                "bibliography",
                "",
                bibliography_node_id,
            )
            continue

        active_table_id = ""
        headings = _heading_matches(text)
        positions = [int(value["start"]) for value in headings]
        if not headings:
            if raw.get("block_kind") == "section_heading":
                active_node_id = append_segment(
                    raw,
                    0,
                    len(text),
                    "explanatory_body",
                    text.strip(),
                    "",
                    "",
                    "deterministic",
                )
                continue
            if _looks_metadata(text):
                append_segment(raw, 0, len(text), "metadata", "publication metadata", "", "", "heuristic")
                continue
            role = (nodes_by_id.get(active_node_id) or {}).get("role", "explanatory_body")
            label = (nodes_by_id.get(active_node_id) or {}).get("label", f"Page {raw.get('page_no')} body")
            active_node_id = append_segment(raw, 0, len(text), role, str(label), "", active_node_id, "heuristic")
            continue

        first = positions[0]
        if first > 0:
            prefix = text[:first]
            has_bibliography = any(value["role"] == "bibliography" for value in headings)
            if has_bibliography and _looks_metadata(prefix):
                prefix_role, prefix_owner, prefix_label = "metadata", "", "publication metadata"
            else:
                active = nodes_by_id.get(active_node_id) or {}
                prefix_role = str(active.get("role") or "explanatory_body")
                prefix_owner = active_node_id if active else ""
                prefix_label = str(active.get("label") or f"Page {raw.get('page_no')} body")
            active_node_id = append_segment(raw, 0, first, prefix_role, prefix_label, "", prefix_owner, "heuristic")

        for index, heading in enumerate(headings):
            start = int(heading["start"])
            end = positions[index + 1] if index + 1 < len(positions) else len(text)
            role = str(heading["role"])
            label = str(heading["label"])
            ordinal = str(heading["ordinal"])
            if role == "explanatory_body" and methodology_ordinal and ordinal.startswith(f"{methodology_ordinal}."):
                role = "methodology"
            if role == "bibliography":
                bibliography_node_id = append_segment(raw, start, end, role, label, ordinal, bibliography_node_id)
                active_node_id = bibliography_node_id
                in_bibliography = True
                continue
            owner_id = append_segment(raw, start, end, role, label, ordinal)
            active_node_id = owner_id
            if role == "methodology" and "." not in ordinal:
                methodology_ordinal = ordinal
            elif role == "explanatory_body" and "." not in ordinal:
                methodology_ordinal = ""
            if role == "clinical_question":
                current_question_id = owner_id
            elif role == "recommendation" and current_question_id:
                nodes_by_id[owner_id]["parent_id"] = current_question_id

    structure_map = {
        "schema_version": "document_structure_map/v1",
        "source_id": source_id,
        "nodes": nodes,
        "metrics": {
            "raw_page_block_count": len(raw_blocks),
            "structural_block_count": len(structural_blocks),
            "clinical_question_count": len({node["ordinal"] for node in nodes if node["role"] == "clinical_question" and node["ordinal"]}),
            "numbered_recommendation_count": len({node["ordinal"] for node in nodes if node["role"] == "recommendation" and node["ordinal"]}),
            "bibliography_node_count": sum(1 for node in nodes if node["role"] == "bibliography"),
            "needs_structure_review_count": sum(1 for node in nodes if node.get("status") == "needs_structure_review"),
        },
    }
    structure_map["structure_map_hash"] = canonical_hash({key: value for key, value in structure_map.items() if key != "structure_map_hash"})
    structural_packet = {
        "schema_version": "document_distillation_structural_packet/v1",
        "source_id": source_id,
        "source_title": packet.get("source_title"),
        "parent_packet_hash": canonical_hash(packet),
        "blocks": structural_blocks,
    }
    return structural_packet, structure_map


def build_scope_contract(
    structure_map: dict[str, Any],
    payload: dict[str, Any],
    *,
    confirmed_by: str,
    confirmed_at: str,
) -> dict[str, Any]:
    mode = str(payload.get("mode") or "full")
    if mode not in {"full", "selected", "custom"}:
        raise ValueError("scope_mode_invalid")
    nodes = list(structure_map.get("nodes") or [])
    eligible_ids = [str(node["structure_node_id"]) for node in nodes if node.get("eligible_for_distillation")]
    requested = [str(value) for value in payload.get("selected_structure_node_ids") or [] if str(value)]
    if mode == "full":
        selected = eligible_ids
    else:
        selected = requested or (eligible_ids if mode == "custom" else [])
        unknown = sorted(set(selected) - set(eligible_ids))
        if unknown:
            raise ValueError("scope_structure_node_unknown")
        if not selected:
            raise ValueError("scope_selection_required")
    desired_outlets = sorted({str(value) for value in payload.get("desired_outlets") or [] if str(value)})
    contract = {
        "schema_version": "document_distillation_scope/v1",
        "mode": mode,
        "objective_text": str(payload.get("objective_text") or "").strip(),
        "selected_structure_node_ids": selected,
        "selected_knowledge_types": sorted({str(value) for value in payload.get("selected_knowledge_types") or [] if str(value)}),
        "excluded_source_roles": sorted(DEFAULT_EXCLUDED_ROLES),
        "desired_outlets": desired_outlets,
        "completeness_policy": "full_accounting" if mode == "full" else "selected_accounting",
        "compiled_by_model": bool(payload.get("compiled_by_model", False)),
        "confirmed_by_user": True,
        "confirmed_by": confirmed_by,
        "confirmed_at": confirmed_at,
        "structure_map_hash": structure_map["structure_map_hash"],
    }
    contract["scope_hash"] = canonical_hash({key: value for key, value in contract.items() if key != "scope_hash"})
    return contract


def build_structure_units(
    manifest: dict[str, Any],
    structural_packet: dict[str, Any],
    structure_map: dict[str, Any],
    scope: dict[str, Any],
) -> list[dict[str, Any]]:
    if scope.get("structure_map_hash") != structure_map.get("structure_map_hash"):
        raise ValueError("scope_structure_map_stale")
    selected = set(scope.get("selected_structure_node_ids") or [])
    blocks_by_id = {str(block["block_id"]): block for block in structural_packet.get("blocks") or []}
    nodes_by_id = {str(node["structure_node_id"]): node for node in structure_map.get("nodes") or []}
    units: list[dict[str, Any]] = []
    node_fragment_limits = {
        str(key): max(1, int(value))
        for key, value in (manifest.get("structure_node_fragment_limits") or {}).items()
    }
    for node in structure_map.get("nodes") or []:
        node_id = str(node["structure_node_id"])
        if node_id not in selected or not node.get("eligible_for_distillation"):
            continue
        block_ids = [str(value) for value in node.get("structural_block_ids") or []]
        context_ids: list[str] = []
        parent = nodes_by_id.get(str(node.get("parent_id") or ""))
        if parent and parent.get("role") == "clinical_question":
            context_ids = [str(value) for value in parent.get("structural_block_ids") or []]
        if node.get("role") == "table_candidate":
            context_ids.extend(
                block_id
                for block_id in block_ids
                if blocks_by_id.get(block_id, {}).get("block_kind") in {"table_caption", "table_footnote"}
            )
        context_ids = list(dict.fromkeys(context_ids))
        fragments = [fragment for block_id in block_ids for fragment in build_evidence_fragments(blocks_by_id[block_id])]
        groups: list[list[dict[str, Any]]] = []
        current: list[dict[str, Any]] = []
        current_chars = 0
        fragment_limit = node_fragment_limits.get(node_id, 6)
        for fragment in fragments:
            size = len(str(fragment.get("quote_text") or ""))
            if current and (len(current) >= fragment_limit or current_chars + size > 2200):
                groups.append(current)
                current, current_chars = [], 0
            current.append(fragment)
            current_chars += size
        if current:
            groups.append(current)
        groups = groups or [[]]
        for child_index, group in enumerate(groups, start=1):
            fragment_ids = [str(value["evidence_span_id"]) for value in group]
            evidence_block_ids = list(dict.fromkeys(str(value["source_block_id"]) for value in group))
            visible_block_ids = list(dict.fromkeys([*context_ids, *evidence_block_ids]))
            blocks = [blocks_by_id[value] for value in visible_block_ids if value in blocks_by_id]
            unit_id = sha256_uri(
                f"{manifest.get('source_file_sha256')}|{scope['scope_hash']}|{node_id}|{child_index}|{'|'.join(fragment_ids)}|{manifest.get('prompt_version')}"
            )
            context_chars = sum(len(str(blocks_by_id[value].get("text") or "")) for value in context_ids if value in blocks_by_id)
            evidence_chars = sum(len(str(value.get("quote_text") or "")) for value in group)
            units.append(
                {
                    "unit_id": unit_id,
                    "structure_node_id": node_id,
                    "structure_child_index": child_index,
                    "structure_child_count": len(groups),
                    "role": node.get("role"),
                    "label": node.get("label"),
                    "block_ids": [block["block_id"] for block in blocks],
                    "context_block_ids": context_ids,
                    "evidence_block_ids": evidence_block_ids,
                    "evidence_fragment_ids": fragment_ids,
                    "page_numbers": sorted({int(block.get("page_no") or 0) for block in blocks if int(block.get("page_no") or 0) > 0}),
                    "character_count": context_chars + evidence_chars,
                    "estimated_input_tokens": max(1, (context_chars + evidence_chars + 3) // 4),
                }
            )
    return units


def _normalize_with_raw_ranges(value: str) -> tuple[str, list[tuple[int, int]]]:
    output: list[str] = []
    ranges: list[tuple[int, int]] = []
    for raw_index, raw_char in enumerate(value):
        for char in unicodedata.normalize("NFKC", raw_char):
            if char.isspace():
                if output and output[-1] == " ":
                    start, _end = ranges[-1]
                    ranges[-1] = (start, raw_index + 1)
                else:
                    output.append(" ")
                    ranges.append((raw_index, raw_index + 1))
            else:
                output.append(char)
                ranges.append((raw_index, raw_index + 1))
    while output and output[0] == " ":
        output.pop(0)
        ranges.pop(0)
    while output and output[-1] == " ":
        output.pop()
        ranges.pop()
    return "".join(output), ranges


def match_normalize(value: str) -> str:
    return _normalize_with_raw_ranges(str(value or ""))[0]


def verify_evidence_span(block_text: str, proposed_text: str, *, max_quote_chars: int = 1600) -> dict[str, Any]:
    proposed = match_normalize(proposed_text)
    if not proposed:
        raise ValueError("evidence_span_empty")
    normalized, ranges = _normalize_with_raw_ranges(block_text)
    starts: list[int] = []
    cursor = 0
    while True:
        found = normalized.find(proposed, cursor)
        if found < 0:
            break
        starts.append(found)
        cursor = found + 1
    if not starts:
        raise ValueError("evidence_span_not_exact")
    if len(starts) > 1:
        raise ValueError("evidence_span_ambiguous")
    start_index = starts[0]
    end_index = start_index + len(proposed) - 1
    raw_start = ranges[start_index][0]
    raw_end = ranges[end_index][1]
    raw_text = block_text[raw_start:raw_end]
    if len(raw_text) > max_quote_chars:
        raise ValueError("evidence_span_too_long")
    return {
        "quote_text": raw_text,
        "quote_hash": sha256_uri(raw_text),
        "raw_start_offset": raw_start,
        "raw_end_offset": raw_end,
        "normalized_match_hash": sha256_uri(proposed),
    }


def build_evidence_fragments(block: dict[str, Any], *, max_fragment_chars: int = 700) -> list[dict[str, Any]]:
    text = str(block.get("text") or "")
    spans = [(match.start(), match.end()) for match in re.finditer(r".+?(?:[。！？；]\s*|\n{2,}|$)", text, flags=re.DOTALL) if match.group(0).strip()]
    if not spans and text.strip():
        spans = [(0, len(text))]
    fragments: list[dict[str, Any]] = []
    for span_start, span_end in spans:
        cursor = span_start
        while cursor < span_end:
            end = min(span_end, cursor + max_fragment_chars)
            if end < span_end:
                newline = text.rfind("\n", cursor, end)
                if newline > cursor:
                    end = newline + 1
            quote = text[cursor:end]
            if quote.strip():
                fragment_id = "espan_" + hashlib.sha256(
                    f"{block['block_id']}|{cursor}|{end}|{sha256_uri(quote)}".encode()
                ).hexdigest()[:24]
                fragments.append(
                    {
                        "evidence_span_id": fragment_id,
                        "source_block_id": block["block_id"],
                        "raw_start_offset": cursor,
                        "raw_end_offset": end,
                        "quote_text": quote,
                        "quote_hash": sha256_uri(quote),
                    }
                )
            cursor = end
    return fragments


def build_coverage_ledger(
    structure_map: dict[str, Any],
    scope: dict[str, Any],
    items: Iterable[dict[str, Any]],
    node_results: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    item_list = list(items)
    items_by_node: dict[str, list[str]] = {}
    bibliography_candidates = 0
    for item in item_list:
        node_id = str(item.get("structure_node_id") or "")
        items_by_node.setdefault(node_id, []).append(str(item.get("item_id") or ""))
        if any(str(ref.get("source_role") or "") == "bibliography" for ref in item.get("source_refs") or []):
            bibliography_candidates += 1
    selected = set(scope.get("selected_structure_node_ids") or [])
    ledger_nodes: list[dict[str, Any]] = []
    for node in structure_map.get("nodes") or []:
        node_id = str(node["structure_node_id"])
        in_scope = node_id in selected
        result = node_results.get(node_id) or {}
        item_ids = items_by_node.get(node_id, [])
        if not in_scope or not node.get("eligible_for_distillation"):
            status = "excluded_with_reason"
            reason = "outside_scope" if not in_scope else f"source_role:{node.get('role')}"
        elif node.get("status") == "needs_structure_review":
            status, reason = "needs_structure_review", "structure_boundary_ambiguous"
        elif result.get("coverage_blocked"):
            status, reason = "coverage_blocked", str(result.get("reason") or "continuation_limit")
        elif item_ids:
            status, reason = "extracted", ""
        elif node.get("role") in {"recommendation", "table_candidate"}:
            status, reason = "blocked_needs_human", "explicit_structure_has_no_candidate"
        else:
            status, reason = "no_eligible_knowledge", str(result.get("no_item_reason") or "model_returned_no_items")
        ledger_nodes.append(
            {
                "structure_node_id": node_id,
                "role": node.get("role"),
                "in_scope": in_scope,
                "terminal_status": status,
                "candidate_item_ids": item_ids,
                "exclusion_reason": reason,
                "model_call_ids": list(result.get("model_call_ids") or []),
                "continuation_count": int(result.get("continuation_count") or 0),
            }
        )
    in_scope_nodes = [value for value in ledger_nodes if value["in_scope"] and value["role"] not in DEFAULT_EXCLUDED_ROLES]
    counts = {status: sum(1 for value in in_scope_nodes if value["terminal_status"] == status) for status in TERMINAL_STATUSES}
    recommendation_nodes = [value for value in in_scope_nodes if value["role"] == "recommendation"]
    metrics = {
        "total_structure_nodes": len(ledger_nodes),
        "in_scope_eligible_nodes": len(in_scope_nodes),
        "terminally_accounted_nodes": sum(1 for value in in_scope_nodes if value["terminal_status"] in TERMINAL_STATUSES),
        "unaccounted_nodes": sum(1 for value in in_scope_nodes if value["terminal_status"] not in TERMINAL_STATUSES),
        "numbered_clinical_questions_detected": int((structure_map.get("metrics") or {}).get("clinical_question_count") or 0),
        "numbered_recommendations_detected": int((structure_map.get("metrics") or {}).get("numbered_recommendation_count") or 0),
        "numbered_recommendations_accounted": len(recommendation_nodes),
        "bibliography_nodes_excluded": sum(1 for value in ledger_nodes if value["role"] == "bibliography"),
        "bibliography_derived_candidate_count": bibliography_candidates,
        "candidate_count": len(item_list),
        **{f"{key}_count": value for key, value in counts.items()},
    }
    blocking_count = (
        metrics["unaccounted_nodes"]
        + counts["needs_structure_review"]
        + counts["coverage_blocked"]
        + counts["blocked_needs_human"]
        + bibliography_candidates
    )
    review_ready = blocking_count == 0 and all(item.get("source_refs") for item in item_list)
    ledger = {
        "schema_version": "document_distillation_coverage/v1",
        "scope_hash": scope.get("scope_hash"),
        "structure_map_hash": structure_map.get("structure_map_hash"),
        "nodes": ledger_nodes,
        "metrics": metrics,
        "review_ready": review_ready,
    }
    ledger["coverage_hash"] = canonical_hash({key: value for key, value in ledger.items() if key != "coverage_hash"})
    return ledger


def validate_resolution_payload(
    structure_map: dict[str, Any],
    scope: dict[str, Any],
    payload: dict[str, Any],
    *,
    reviewer_id: str,
    reviewed_at: str,
) -> dict[str, Any]:
    if payload.get("expected_structure_map_hash") != structure_map.get("structure_map_hash"):
        raise ValueError("structure_resolution_stale")
    if payload.get("expected_scope_hash") != scope.get("scope_hash"):
        raise ValueError("coverage_resolution_stale")
    nodes_by_id = {str(node["structure_node_id"]): node for node in structure_map.get("nodes") or []}
    sealed: list[dict[str, Any]] = []
    for decision in payload.get("decisions") or []:
        node_id = str(decision.get("structure_node_id") or "")
        node = nodes_by_id.get(node_id)
        if not node:
            raise ValueError("resolution_node_unknown")
        action = str(decision.get("action") or "")
        if action not in {"confirm_role", "confirm_boundary", "exclude_with_reason", "keep_blocked", "retry"}:
            raise ValueError("resolution_action_invalid")
        reason = str(decision.get("reason") or "").strip()
        if action == "exclude_with_reason" and not reason:
            raise ValueError("resolution_reason_required")
        boundary_id = str(decision.get("candidate_boundary_id") or "")
        if action == "confirm_boundary" and boundary_id not in set(node.get("candidate_boundary_ids") or []):
            raise ValueError("resolution_boundary_unknown")
        role = str(decision.get("source_role") or "")
        if action == "confirm_role" and role not in {"recommendation", "clinical_question", "explanatory_body", "table_candidate", "bibliography", "metadata", "methodology", "other"}:
            raise ValueError("resolution_role_invalid")
        sealed.append(
            {
                "structure_node_id": node_id,
                "action": action,
                "candidate_boundary_id": boundary_id,
                "source_role": role,
                "reason": reason,
                "pdf_spot_check_passed": bool(decision.get("pdf_spot_check_passed")),
                "reviewer_id": reviewer_id,
                "reviewed_at": reviewed_at,
            }
        )
    return {
        "schema_version": "document_distillation_resolution/v1",
        "expected_structure_map_hash": structure_map["structure_map_hash"],
        "expected_scope_hash": scope["scope_hash"],
        "decisions": sealed,
    }
