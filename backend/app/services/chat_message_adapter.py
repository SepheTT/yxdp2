"""Adapter: CoreMessage (DB rows) ↔ UiChatMessageResponse (AI SDK v4 Message)."""

from __future__ import annotations

import json
import uuid
from typing import Any, Optional

from app.llm.output_sanitizer import sanitize_llm_text, strip_internal_tool_markup
from app.services.document_source_public_view import FIGURE_NOTICE, NOTICE as PUBLIC_NOTICE, publication_view


def _sanitize_display_text(role: str, content: str) -> str:
    if role != "assistant":
        return content
    return sanitize_llm_text(content, strip_think=True)


def _sanitize_tool_payload_text(content: str) -> str:
    return strip_internal_tool_markup(content)


def _public_default_agent_terminal_result(content: str) -> str:
    """Remove host-only receipt identifiers from persisted Pi terminal rows."""

    try:
        payload = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        return content
    if not isinstance(payload, dict):
        return content
    is_public_terminal = payload.get("contract_version") == "pi_default_agent_terminal/v1"
    is_legacy_terminal = any(
        key in payload
        for key in ("final_message_ref", "finalization_receipt_id", "completion_receipt_id")
    )
    if not is_public_terminal and not is_legacy_terminal:
        return content
    public = {
        "contract_version": "pi_default_agent_terminal/v1",
        "run_id": payload.get("run_id"),
        "status": payload.get("status"),
        "error_code": payload.get("error_code"),
    }
    return json.dumps(public, ensure_ascii=False, separators=(",", ":"))


def _document_answer_from_artifact(value: Any) -> Optional[dict[str, Any]]:
    if not value:
        return None
    try:
        payload = json.loads(value) if isinstance(value, str) else value
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    answer = payload.get("document_grounded_answer")
    if not isinstance(answer, dict):
        return None
    # Must stay a superset-free mirror of the frontend type guard in
    # `frontend/src/lib/document-grounded-chat.ts`: a status the live stream
    # can render but this adapter drops would make an answer disappear on
    # reload.
    if answer.get("answer_status") not in {
        "model_general_answer",
        "answered",
        "partial",
        "needs_clarification",
        "evidence_conflict",
        "covered_by_approved_knowledge",
        "covered_by_approved_multi_document_knowledge",
        "possible_distillation_gap",
        "evidence_review_required",
        "evidence_validation_failed",
        "retrieval_error",
        "generation_error",
        "experiment_unavailable",
        "not_found_in_document",
        "not_found_in_selected_documents",
    }:
        return None
    from app.services.document_grounded_chat_service import attach_document_answer_source_keys

    return attach_document_answer_source_keys(answer)


_KB_FAST_ANSWER_STATUSES = {
    "succeeded",
    "retrieval_empty",
    "retrieval_error",
    "source_unavailable",
    "evidence_insufficient",
    "generation_incomplete",
    "model_visible_output_empty",
    "empty_guard",
    "model_error",
    "citation_invalid",
    "citation_missing",
    "source_conflict",
    "evidence_first",
}


def _controlled_excerpt_publication_payload(value: Any) -> Optional[dict[str, Any]]:
    if not value:
        return None
    try:
        payload = json.loads(value) if isinstance(value, str) else value
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    publication = payload.get("controlled_excerpt_publication")
    if not isinstance(publication, dict):
        return None
    return publication


def _controlled_excerpt_from_artifact(value: Any) -> Optional[dict[str, Any]]:
    """Project only an explicitly supported committed publication envelope."""

    publication = _controlled_excerpt_publication_payload(value)
    if publication is None:
        return None
    original_publication = publication
    from app.services.document_evidence_status_service import validate_extension
    try:
        publication = validate_extension(publication)
    except (ValueError, KeyError, TypeError):
        return None
    schema_version = str(publication.get("schema_version") or "")
    template_version = str(publication.get("template_version") or "")
    version_matrix = {
        "document-source-excerpt-publication/v2": (
            "controlled_full_unit_excerpt", "document-source-excerpt-literal-markdown/v2", None,
        ),
        "document-source-excerpt-publication/v3": (
            "controlled_full_unit_excerpt", "document-source-excerpt-literal-markdown/v3", None,
        ),
        "document-source-excerpt-publication/v4": (
            "controlled_full_unit_excerpt", "document-source-excerpt-literal-markdown/v4", None,
        ),
        "document-source-excerpt-publication/v5": (
            "controlled_full_unit_excerpt", "document-source-excerpt-literal-markdown/v5", None,
        ),
        "document-source-excerpt-publication/v6": (
            "controlled_full_unit_excerpt", "document-source-excerpt-literal-markdown/v6", None,
        ),
        "document-source-excerpt-publication/v7": (
            "controlled_full_unit_excerpt", "document-source-excerpt-literal-markdown/v7", None,
        ),
        "document-source-limited-explanation-publication/v1": (
            "controlled_limited_source_explanation", "document-source-limited-explanation-plain/v1", None,
        ),
        "document-source-limited-explanation-publication/v2": (
            "controlled_limited_source_explanation", "document-source-limited-explanation-plain/v2",
            "document-source-limited-explanation-review/v2",
        ),
        "document-source-limited-explanation-publication/v3": (
            "controlled_limited_source_explanation", "document-source-limited-explanation-plain/v3",
            "document-source-limited-explanation-review/v2",
        ),
        "document-source-limited-explanation-publication/v4": (
            "controlled_limited_source_explanation", "document-source-limited-explanation-plain/v2",
            "document-source-limited-explanation-review/v3",
        ),
        "document-source-limited-explanation-publication/v5": (
            "controlled_limited_source_explanation", "document-source-limited-explanation-plain/v3",
            "document-source-limited-explanation-review/v3",
        ),
        "document-source-limited-explanation-publication/v6": (
            "controlled_limited_source_explanation", "document-source-limited-explanation-plain/v4",
            "document-source-limited-explanation-review/v3",
        ),
        "document-source-limited-explanation-publication/v7": (
            "controlled_limited_source_explanation", "document-source-limited-explanation-plain/v4",
            "document-source-limited-explanation-review/v3",
        ),
        "document-source-limited-explanation-publication/v8": (
            "controlled_limited_source_explanation", "document-source-limited-explanation-plain/v5",
            "document-source-limited-explanation-review/v3",
        ),
        "document-source-limited-explanation-publication/v9": (
            "controlled_limited_source_explanation", "document-source-limited-explanation-plain/v5",
            "document-source-limited-explanation-review/v3",
        ),
    }
    expected = version_matrix.get(schema_version)
    if (
        expected is None
        or publication.get("mode") != expected[0]
        or template_version != expected[1]
        or not isinstance(publication.get("status"), str)
        or not isinstance(publication.get("body_markdown"), str)
        or not isinstance(publication.get("publication_hash"), str)
        or not isinstance(publication.get("excerpts"), list)
        or not isinstance(publication.get("sources"), list)
    ):
        return None
    if schema_version in {
            "document-source-limited-explanation-publication/v1",
            "document-source-limited-explanation-publication/v2",
            "document-source-limited-explanation-publication/v3",
            "document-source-limited-explanation-publication/v4",
            "document-source-limited-explanation-publication/v5",
            "document-source-limited-explanation-publication/v6",
            "document-source-limited-explanation-publication/v7",
            "document-source-limited-explanation-publication/v8",
            "document-source-limited-explanation-publication/v9",
        }:
        review = publication.get("review")
        if not isinstance(publication.get("segments"), list) or not isinstance(review, dict):
            return None
        if expected[2] is not None and review.get("schema_version") != expected[2]:
            return None
    from app.services.document_evidence_status_service import NEUTRAL_VERSIONS

    if original_publication.get("schema_version") in NEUTRAL_VERSIONS:
        return publication_view(original_publication)
    return dict(original_publication)


def _controlled_excerpts_from_artifact(value: Any) -> list[dict[str, Any]]:
    """Restore every committed composable publication without choosing a last one."""

    if not value:
        return []
    try:
        payload = json.loads(value) if isinstance(value, str) else value
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(payload, dict):
        return []
    raw = payload.get("composable_evidence_publications")
    if not isinstance(raw, list):
        publication = _controlled_excerpt_from_artifact(payload)
        return [publication] if publication is not None else []
    restored: list[dict[str, Any]] = []
    for item in raw:
        publication = _controlled_excerpt_from_artifact(
            {"controlled_excerpt_publication": item}
        )
        if publication is None:
            return []
        restored.append(publication)
    return restored


def _unsupported_controlled_excerpt_from_artifact(value: Any) -> Optional[dict[str, str]]:
    """Keep a known controlled result separate when its version is unsupported."""

    publication = _controlled_excerpt_publication_payload(value)
    if publication is None or publication.get("mode") not in {
        "controlled_full_unit_excerpt",
        "controlled_limited_source_explanation",
    }:
        return None
    if _controlled_excerpt_from_artifact(value) is not None:
        return None
    return {
        "status": "unsupported_controlled_publication",
        "schema_version": str(publication.get("schema_version") or "unknown"),
    }


def _project_fast_request_scope(answer: dict[str, Any]) -> tuple[list[str], list[str]]:
    scope = answer.get("request_scope")
    if scope is None:
        return [], []
    if not isinstance(scope, dict):
        return [], []

    projected: list[list[str]] = []
    for field in ("selected_document_ids", "selected_collection_ids"):
        values = scope.get(field)
        if not isinstance(values, list) or len(values) > 100:
            return [], []
        cleaned: list[str] = []
        seen: set[str] = set()
        for value in values:
            if not isinstance(value, str):
                return [], []
            normalized = value.strip()
            if not normalized or normalized in seen:
                return [], []
            seen.add(normalized)
            cleaned.append(normalized)
        projected.append(cleaned)
    return projected[0], projected[1]


def _kb_fast_answer_from_artifact(value: Any) -> Optional[dict[str, Any]]:
    """Project only the persisted Fast route, status, and frozen request scope."""

    if not value:
        return None
    try:
        payload = json.loads(value) if isinstance(value, str) else value
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    answer = payload.get("kb_fast_answer")
    if not isinstance(answer, dict):
        return None
    status = answer.get("status")
    answer_mode = answer.get("answer_mode")
    if (
        answer.get("schema_version") != "kb_fast_answer_run/v1"
        or status not in _KB_FAST_ANSWER_STATUSES
        or answer_mode not in {"fast_answer", "evidence_first"}
        or not isinstance(answer.get("run_id"), str)
        or not answer.get("run_id")
        or not isinstance(answer.get("source_user_message_id"), str)
        or not answer.get("source_user_message_id")
    ):
        return None
    selected_document_ids, selected_collection_ids = _project_fast_request_scope(answer)
    return {
        "status": status,
        "answerMode": answer_mode,
        "selectedDocumentIds": selected_document_ids,
        "selectedCollectionIds": selected_collection_ids,
    }


def _merge_artifact_metas(
    ui_msg: dict[str, Any], new_metas: list[dict[str, Any]]
) -> None:
    """Union-merge new_metas into ui_msg['artifact_metas'] by artifact_id."""
    if not new_metas:
        return
    existing = ui_msg.get("artifact_metas") or []
    seen = {m.get("artifact_id") for m in existing if m.get("artifact_id")}
    for m in new_metas:
        aid = m.get("artifact_id")
        if aid and aid not in seen:
            existing.append(m)
            seen.add(aid)
    ui_msg["artifact_metas"] = existing


def _maybe_inject_run_skill_metas(
    part: dict[str, Any],
    by_run: dict[str, list[dict[str, Any]]],
    artifacts_enabled: bool,
) -> None:
    """Inject run_skill artifact_metas into the toolInvocation.result JSON string.

    Rules:
    - Only applies to tool-invocation parts where toolName == 'run_skill'
    - If the existing result JSON already has a non-empty artifact_metas, do not overwrite
    - Else, look up by run_id from by_run and inject, re-serializing the result
    """
    if not artifacts_enabled:
        return
    if part.get("type") != "tool-invocation":
        return
    inv = part.get("toolInvocation") or {}
    if inv.get("toolName") != "run_skill":
        return
    raw = inv.get("result")
    if raw is None:
        return
    try:
        result_obj = json.loads(raw) if isinstance(raw, str) else raw
    except (json.JSONDecodeError, TypeError):
        return
    if not isinstance(result_obj, dict):
        return
    if result_obj.get("artifact_metas"):
        return  # already populated by the stream path — don't overwrite
    run_id = result_obj.get("run_id")
    if not run_id:
        return
    metas = by_run.get(str(run_id))
    if not metas:
        return
    result_obj["artifact_metas"] = metas
    inv["result"] = json.dumps(result_obj, ensure_ascii=False)


def core_to_ui_messages(
    core_messages: list[dict[str, Any]],
    *,
    artifacts_enabled: bool = False,
    artifact_lookup: Optional[dict[str, dict[str, list[dict[str, Any]]]]] = None,
    document_feedback_lookup: Optional[dict[str, dict[str, Any]]] = None,
    skill_run_card_lookup: dict[str, dict[str, Any]] | None = None,
    evidence_display_lookup: Optional[dict[str, list[dict[str, Any]]]] = None,
) -> list[dict[str, Any]]:
    """Convert CoreMessage DB rows to UiChatMessageResponse dicts.

    Pure function: does NOT touch the DB. The caller (service layer) must pre-fetch
    artifact_lookup = {"by_msg": {...}, "by_run": {...}} and pass it in.

    Merging rules:
    - tool_call + tool_result are matched by tool_call_id (not by adjacency)
    - Matched pairs become a single tool-invocation part with state="result"
    - Unmatched tool_calls become pending tool-invocation with state="call"
    - Unmatched tool_results are rendered as text (graceful degradation)
    - Consecutive same-role text messages merge into one UiChatMessageResponse

    Artifact injection (v5):
    - AI-generated metas are injected at row level by row['message_id'] lookup,
      avoiding the merge-id-collision bug where merged rows would lose their source ids.
    - run_skill tool_result metas are injected INSIDE toolInvocation.result JSON,
      so the frontend's parseRunSkillResult() sees them without any extra code path.

    Knowledge grounding:
    - An assistant row whose artifact_json carries a valid frozen
      `knowledge_grounding` payload restores it as `knowledgeGrounding`. Invalid
      payloads are dropped (fail-closed), and a source-only artifact_json never
      sets `hasArtifact`.
    - `knowledgeGroundingMessageId` accompanies it with the `message_id` of the
      row the kept payload came from. Adjacent same-role rows merge, so the UI
      message id may name a different row (or a generated uuid) — this field is
      the only id that still addresses the persisted owner. Not rendered; set
      exactly when a grounding payload is selected, first row wins.

    Fast Answer status:
    - A validated `kb_fast_answer_run/v1` persisted artifact contributes only its
      answer mode, terminal status, and frozen request scope. Receipts,
      telemetry, source identities, and prior answer material remain server-side.
    """
    lookup = artifact_lookup or {}
    by_msg: dict[str, list[dict[str, Any]]] = lookup.get("by_msg") or {}
    by_run: dict[str, list[dict[str, Any]]] = lookup.get("by_run") or {}
    feedback_by_msg = document_feedback_lookup or {}

    # Build lookup: tool_call_id → tool_result row (for non-adjacent matching)
    result_by_tcid: dict[str, dict] = {}
    matched_result_ids: set[str] = set()
    for row in core_messages:
        if row.get("message_type") == "tool_result" and row.get("tool_call_id"):
            result_by_tcid[row["tool_call_id"]] = row

    # Also build adjacency index for legacy data (no tool_call_id)
    # Map index of tool_call → index of next tool_result (if adjacent)
    adjacent_result: dict[int, int] = {}
    for i, row in enumerate(core_messages):
        if row.get("message_type") == "tool_call" and not row.get("tool_call_id"):
            if i + 1 < len(core_messages) and core_messages[i + 1].get("message_type") == "tool_result":
                adjacent_result[i] = i + 1

    ui_messages: list[dict[str, Any]] = []

    for idx, row in enumerate(core_messages):
        role = row["role"]
        msg_type = row.get("message_type", "text")
        row_msg_id = row.get("message_id") or ""

        if msg_type in {'skill_run_request', 'skill_run_card'}:
            msg = dict(id=row_msg_id, role=role, content=row.get('content') or '',
                       messageType=msg_type, createdAt=row.get('created_at'), parts=[])
            if msg_type == 'skill_run_request':
                msg['content'] = row.get('content') or '使用此技能处理所选材料'
                msg['parts'] = [dict(type='text', text=msg['content'])]
            else:
                msg['skillRunCard'] = (skill_run_card_lookup or {}).get(row_msg_id) or dict(
                    schema='chat_skill_run_card/v1', status='unavailable', title='当前无法查看此运行')
            ui_messages.append(msg)
            continue

        # Row-level metas (applies to assistant text rows; tool_call/result use by_run)
        row_metas: list[dict[str, Any]] = []
        if artifacts_enabled and row_msg_id and row_msg_id in by_msg:
            row_metas = by_msg[row_msg_id]

        if msg_type == "tool_call":
            tool_call_id = row.get("tool_call_id") or row.get("message_id", str(uuid.uuid4()))
            tool_name = row.get("tool_name", "unknown")
            try:
                args = json.loads(row.get("tool_args_json") or "{}")
            except (json.JSONDecodeError, TypeError):
                args = {}

            # Match tool_result: by tool_call_id (new data) or adjacency (legacy data)
            result_row = None
            if row.get("tool_call_id"):
                result_row = result_by_tcid.get(row["tool_call_id"])
            elif idx in adjacent_result:
                result_row = core_messages[adjacent_result[idx]]

            if result_row:
                matched_result_ids.add(result_row.get("message_id", ""))
                result_content = _sanitize_tool_payload_text(
                    result_row.get("content") or result_row.get("tool_result_json") or ""
                )
                if tool_name == "default_agent":
                    result_content = _public_default_agent_terminal_result(result_content)
                part = {
                    "type": "tool-invocation",
                    "toolInvocation": {
                        "toolCallId": tool_call_id,
                        "toolName": tool_name,
                        "args": args,
                        "state": "result",
                        "result": result_content,
                    },
                }
                # Inject artifact_metas into the tool_result JSON (run_skill only)
                _maybe_inject_run_skill_metas(part, by_run, artifacts_enabled)
            else:
                # No result yet — pending
                part = {
                    "type": "tool-invocation",
                    "toolInvocation": {
                        "toolCallId": tool_call_id,
                        "toolName": tool_name,
                        "args": args,
                        "state": "call",
                    },
                }

            if (ui_messages and ui_messages[-1]["role"] == "assistant"
                and ui_messages[-1].get("messageType") not in {"skill_run_request", "skill_run_card"}):
                ui_messages[-1]["parts"].append(part)
            else:
                ui_messages.append({
                    "id": tool_call_id,
                    "role": "assistant",
                    "content": "",
                    "parts": [part],
                    "createdAt": row.get("created_at"),
                })
            continue

        if msg_type == "tool_result":
            # Skip if already matched with a tool_call above
            if row.get("message_id", "") in matched_result_ids:
                continue
            # Unmatched tool_result — render as text (graceful degradation)
            if row.get("tool_name") == "default_agent":
                row = dict(row)
                row["content"] = _public_default_agent_terminal_result(
                    _sanitize_tool_payload_text(
                        row.get("content") or row.get("tool_result_json") or ""
                    )
                )
            msg_type = "text"

        # Regular text message — handle artifact placeholder
        content = row.get("content", "")
        artifact_raw = row.get("artifact_json")
        document_answer = _document_answer_from_artifact(artifact_raw) if role == "assistant" else None
        controlled_excerpt = (
            _controlled_excerpt_from_artifact(artifact_raw) if role == "assistant" else None
        )
        controlled_excerpts = (
            _controlled_excerpts_from_artifact(artifact_raw) if role == "assistant" else []
        )
        controlled_excerpt_unsupported = (
            _unsupported_controlled_excerpt_from_artifact(artifact_raw)
            if role == "assistant"
            else None
        )
        kb_fast_answer = _kb_fast_answer_from_artifact(artifact_raw) if role == "assistant" else None
        source_qa = None
        answer_mode = None
        answer_display = None
        if role == "assistant" and artifact_raw:
            try:
                a = json.loads(artifact_raw) if isinstance(artifact_raw, str) else artifact_raw
                answer_mode = a.get("answer_mode") if isinstance(a, dict) else None
                answer_display = a.get("answer_display") if isinstance(a, dict) else None
                v = a.get("source_qa") if isinstance(a, dict) else None
                if isinstance(v, dict) and v.get("version") in {"source-qa/v1", "source-qa/v2"}:
                    # Historical metadata is not a bypass around the live ACL
                    # check in the source-expansion endpoint.
                    source_qa = {key: v.get(key) for key in (
                        "version", "turn_id", "status", "completeness", "semantic_review", "display", "question", "scope")}
                    source_qa["sources"] = {
                        key: {
                            "title": item.get("title"),
                            "page": item.get("page"),
                            "locator": item.get("locator"),
                            **(
                                {
                                    field: item.get(field)
                                    for field in ("source_type", "match_label", "package_version", "data_license")
                                }
                                if item.get("source_type") == "label_package"
                                else {}
                            ),
                            **(
                                {"recognition_notice": item["recognition_notice"]}
                                if item.get("recognition_notice")
                                in {"程序识别；人工核验状态未确认", PUBLIC_NOTICE, FIGURE_NOTICE}
                                else {}
                            ),
                        }
                        for key, item in (v.get("sources") or {}).items()
                        if isinstance(item, dict)
                    }
            except (ValueError, TypeError):
                pass
        knowledge_grounding = None
        if role == "assistant" and artifact_raw:
            from app.services.chat_artifact_service import extract_knowledge_grounding

            knowledge_grounding = extract_knowledge_grounding(artifact_raw)
        if artifact_raw and document_answer is None:
            if artifacts_enabled:
                from app.services.chat_artifact_service import restore_artifact_in_content
                content = restore_artifact_in_content(content, artifact_raw)
            else:
                # Flag off: restore as plain text (no XML tags, no iframe)
                from app.services.chat_artifact_service import restore_artifact_as_plaintext
                content = restore_artifact_as_plaintext(content, artifact_raw)
        content = _sanitize_display_text(role, content)
        if source_qa is not None:
            from app.services.source_qa_contract import display_saved_recognition_notice

            content = display_saved_recognition_notice(content)
        if controlled_excerpt_unsupported is not None:
            content = "该受控资料结果的合同版本当前不受支持，未作为普通回答展示。请重试或刷新后再核对。"
        from app.services.chat_artifact_service import artifact_json_has_artifact

        has_artifact = (
            artifacts_enabled
            and document_answer is None
            and artifact_json_has_artifact(artifact_raw)
        )
        text_part = {"type": "text", "text": content}
        runtime_ref = str(row.get("runtime_ref_id") or "")
        reference_owner = row_msg_id if role == "assistant" and runtime_ref.startswith("run:") and runtime_ref.endswith(":final") else None
        composer_record = None
        if role == 'user':
            try:
                meta = json.loads(row.get('tool_args_json') or '{}')
                record = meta.get('composer_record')
                if (isinstance(record, dict)
                        and all(isinstance(record.get(k), str) and record[k] for k in ('encounter_id', 'version_id', 'label'))
                        and isinstance(meta.get('composer_record_turn_id'), str) and meta['composer_record_turn_id']):
                    composer_record = {**record, 'source_turn_id': meta['composer_record_turn_id']}
            except (ValueError, TypeError, AttributeError):
                pass

        if (
            ui_messages
            and composer_record is None
            and not ui_messages[-1].get('composerRecord')
            and ui_messages[-1]["role"] == row["role"]
            and ui_messages[-1].get("messageType") not in {"skill_run_request", "skill_run_card"}
            and source_qa is None
            and not ui_messages[-1].get("sourceQa")
            and document_answer is None
            and controlled_excerpt is None
            and not controlled_excerpts
            and controlled_excerpt_unsupported is None
            and ui_messages[-1].get("documentGroundedAnswer") is None
            and ui_messages[-1].get("controlledExcerptPublication") is None
            and not ui_messages[-1].get("controlledExcerptPublications")
        ):
            # Merge into existing message
            ui_messages[-1]["parts"].append(text_part)
            ui_messages[-1]["content"] += content
            if reference_owner:
                ui_messages[-1]["modelReferenceSourceMessageId"] = reference_owner
            if has_artifact:
                ui_messages[-1]["hasArtifact"] = True
            # v5: row-level merge metas (existing ui_msg['id'] may differ from row_msg_id
            # because of adjacency merge — so we merge row_metas, not by ui_msg['id'])
            if row_metas:
                _merge_artifact_metas(ui_messages[-1], row_metas)
            if knowledge_grounding is not None and not ui_messages[-1].get("knowledgeGrounding"):
                ui_messages[-1]["knowledgeGrounding"] = knowledge_grounding
                # The merge target's id belongs to an earlier row; the grounding
                # is owned by this one.
                ui_messages[-1]["knowledgeGroundingMessageId"] = row_msg_id
            if kb_fast_answer is not None and not ui_messages[-1].get("kbFastAnswer"):
                ui_messages[-1]["kbFastAnswer"] = kb_fast_answer
        else:
            msg: dict[str, Any] = {
                "id": row_msg_id or str(uuid.uuid4()),
                "role": row["role"],
                "content": content,
                "parts": [text_part],
                "createdAt": row.get("created_at"),
            }
            if reference_owner:
                msg["modelReferenceSourceMessageId"] = reference_owner
            if composer_record is not None:
                msg['composerRecord'] = composer_record
            if has_artifact:
                msg["hasArtifact"] = True
            if row_metas:
                msg["artifact_metas"] = list(row_metas)
            if knowledge_grounding is not None:
                msg["knowledgeGrounding"] = knowledge_grounding
                # msg['id'] falls back to a generated uuid when the row has no
                # message_id — that names no row, so carry the row's own id.
                msg["knowledgeGroundingMessageId"] = row_msg_id
            if source_qa is not None:
                msg["sourceQa"] = source_qa
            if answer_mode == "enhanced":
                msg["answerMode"] = answer_mode
                msg["answerDisplay"] = answer_display
            if kb_fast_answer is not None:
                msg["kbFastAnswer"] = kb_fast_answer
            if document_answer is not None:
                msg["documentGroundedAnswer"] = document_answer
                if row_msg_id in feedback_by_msg:
                    msg["documentFeedback"] = feedback_by_msg[row_msg_id]
            if controlled_excerpt is not None:
                msg["controlledExcerptPublication"] = controlled_excerpt
                msg["controlledExcerptMessageId"] = row_msg_id
            if controlled_excerpts:
                msg["controlledExcerptPublications"] = controlled_excerpts
                try:
                    payload = json.loads(artifact_raw) if isinstance(artifact_raw, str) else artifact_raw
                    outcome = (payload.get("composable_response_parts") or {}).get("answer_outcome") if isinstance(payload, dict) else None
                except (ValueError, TypeError):
                    outcome = None
                if outcome in {"answered", "partial", "excerpt_only", "insufficient_evidence", "needs_clarification", "execution_failed"}:
                    msg["evidenceAnswerOutcome"] = outcome
                msg["controlledExcerptMessageId"] = row_msg_id
                if row_msg_id in feedback_by_msg:
                    msg["documentFeedback"] = feedback_by_msg[row_msg_id]
            if controlled_excerpt_unsupported is not None:
                msg["controlledExcerptUnavailable"] = controlled_excerpt_unsupported
                msg["controlledExcerptMessageId"] = row_msg_id
            if (document_answer is not None or controlled_excerpt is not None or controlled_excerpts) and row_msg_id:
                display = (evidence_display_lookup or {}).get(row_msg_id)
                if display:
                    publications = [*controlled_excerpts]
                    if controlled_excerpt:
                        publications.append(controlled_excerpt)
                    if document_answer and isinstance(document_answer.get("publication"), dict):
                        publications.append(document_answer["publication"])
                    hashes = {p.get("publication_hash") for p in publications}
                    bound = [item for item in display if isinstance(item, dict)
                             and item.get("message_id") == row_msg_id
                             and item.get("publication_hash") in hashes]
                    if bound:
                        msg["evidenceDisplay"] = bound
            ui_messages.append(msg)

    return ui_messages


def _truncate_tool_content_for_replay(content: str, max_chars: int = 4000) -> str:
    """Truncate tool_result content during history replay to prevent context bloat."""
    if len(content) <= max_chars:
        return content
    try:
        from app.api.v1.chat import _truncate_tool_result
        return _truncate_tool_result(content, max_chars)
    except ImportError:
        return content[:max_chars - 10] + "\n...[截断]"


def build_core_messages_for_llm(
    system_prompt: str,
    core_history: list[dict[str, Any]],
    new_user_text: str,
) -> list[dict[str, str]]:
    """Build OpenAI-compatible messages[] for LLM call.

    When chat_orchestration_v2 is enabled:
    - Assistant text preceding tool_calls is merged into the tool_calls message content
    - Tool results are truncated to prevent context bloat across turns
    """
    from app.core.config import get_settings
    orch_v2 = get_settings().chat_orchestration_v2

    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})

    # Build tool_call_id → tool_result index (same approach as core_to_ui_messages)
    _result_by_tcid: dict[str, dict] = {}
    for row in core_history:
        if row.get("message_type") == "tool_result" and row.get("tool_call_id"):
            _result_by_tcid[row["tool_call_id"]] = row
    # Adjacent fallback for legacy data without tool_call_id
    _adjacent_result_idx: dict[int, int] = {}
    for i, row in enumerate(core_history):
        if row.get("message_type") == "tool_call" and not row.get("tool_call_id"):
            if i + 1 < len(core_history) and core_history[i + 1].get("message_type") == "tool_result":
                _adjacent_result_idx[i] = i + 1
    _matched_result_ids: set[str] = set()

    pending_assistant_text: Optional[str] = None

    for idx, row in enumerate(core_history):
        role = row.get("role", "user")
        content = row.get("content", "")
        msg_type = row.get("message_type", "text")

        if msg_type in {'skill_run_request', 'skill_run_card'}:
            continue

        # Always summarize artifacts in LLM history regardless of feature flag.
        artifact_raw = row.get("artifact_json")
        if artifact_raw:
            from app.services.chat_artifact_service import artifact_to_summary
            content = artifact_to_summary(content, artifact_raw)

        if msg_type == "tool_call":
            tool_call_id = row.get("tool_call_id") or row.get("message_id", "")
            tool_name = row.get("tool_name", "unknown")
            tool_args = row.get("tool_args_json") or "{}"

            # Find matching result (by tool_call_id or adjacency)
            result_row = None
            if row.get("tool_call_id"):
                result_row = _result_by_tcid.get(row["tool_call_id"])
            elif idx in _adjacent_result_idx:
                result_row = core_history[_adjacent_result_idx[idx]]

            tc_entry = {
                "id": tool_call_id,
                "type": "function",
                "function": {"name": tool_name, "arguments": tool_args},
            }

            if result_row:
                _matched_result_ids.add(result_row.get("message_id", ""))
                # Emit paired assistant(tool_calls) + tool(result) immediately
                merged_content = pending_assistant_text if orch_v2 else None
                messages.append({
                    "role": "assistant",
                    "content": merged_content,
                    "tool_calls": [tc_entry],
                })
                pending_assistant_text = None
                result_content = _sanitize_tool_payload_text(
                    result_row.get("content") or result_row.get("tool_result_json") or ""
                )
                if orch_v2:
                    result_content = _truncate_tool_content_for_replay(result_content)
                messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call_id,
                    "content": result_content,
                })
            else:
                # No result — skip this tool_call in LLM replay (pending execution)
                pass
            continue

        if msg_type == "tool_result":
            # Skip if already matched above
            if row.get("message_id", "") in _matched_result_ids:
                continue
            # Unmatched result — skip (should not happen with proper data)
            continue

        if role == "assistant" and orch_v2:
            # Buffer assistant text — may merge with following tool_calls
            if pending_assistant_text is not None:
                messages.append({"role": "assistant", "content": pending_assistant_text})
            pending_assistant_text = _sanitize_display_text(role, content)
            continue

        if role in ("user", "assistant", "system"):
            # Flush any pending assistant text first
            if pending_assistant_text is not None:
                messages.append({"role": "assistant", "content": pending_assistant_text})
                pending_assistant_text = None

            msg_content = content or ""
            if role == "assistant":
                msg_content = _sanitize_display_text(role, msg_content)
            has_attachments = False
            if role == "user":
                att_ids = row.get("attachment_ids_json")
                if att_ids:
                    try:
                        ids_list = json.loads(att_ids)
                        if ids_list:
                            has_attachments = True
                            msg_content += f"\n[此消息附带了 {len(ids_list)} 个文件]"
                    except (json.JSONDecodeError, TypeError):
                        pass
            if msg_content or has_attachments:
                messages.append({"role": role, "content": msg_content})

    # EOF flush
    if pending_assistant_text is not None:
        messages.append({"role": "assistant", "content": pending_assistant_text})

    if new_user_text:
        messages.append({"role": "user", "content": new_user_text})

    return messages
