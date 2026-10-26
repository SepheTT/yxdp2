"""Explicit, durable model-reference actions; never a QFO evidence publication."""
from __future__ import annotations

import json
from typing import Any

from app.core.database import execute, fetch_all, fetch_one, get_conn
from app.services.chat_service import append_message
from app.services.document_grounded_chat_service import build_document_model_general_answer


def reference_eligibility(receipts: list[dict[str, Any]]) -> str | None:
    """Only an ordinary Stop after successful reading qualifies, not an error."""
    queried = False
    missing = False
    published = False
    for receipt in receipts:
        if receipt.get("status") != "succeeded" or receipt.get("effect_committed") is not True:
            return None
        result = receipt.get("result_json") or {}
        if not isinstance(result, dict) or result.get("ok") is not True:
            return None
        if result.get("phase") == "completion_review":
            continue
        publication_result = result.get("publication_result") or {}
        if not isinstance(publication_result, dict):
            return None
        meta = publication_result.get("retrieval_meta") or {}
        if not isinstance(meta, dict):
            return None
        if (result.get("review_failure") or result.get("error") or result.get("failure_kind")
                or result.get("phase") == "review_rejected"
                or meta.get("failure_kind") not in {None, "model_stopped"}):
            return None
        if result.get("phase") == "query":
            if result.get("retrieval_status") != "complete":
                return None
            queried = True
        if result.get("local_completion") is True:
            if (result.get("phase") == "stop" and queried
                    and publication_result.get("answer_status") == "not_found_in_document"
                    and meta.get("status") == "complete"
                    and meta.get("failure_kind") == "model_stopped"):
                missing = True
            elif (publication_result.get("publication") or {}).get("status") == "published":
                published = True
            else:
                return None
            queried = False
    return ("partial" if published else "insufficient_support") if missing else None


def reference_sources(conn: Any, session_id: str, message_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not message_ids:
        return {}
    sources = fetch_all(conn, """
        SELECT message.message_id, message.seq, turn.runtime_run_id, host.attempt_id,
               question.message_id AS user_message_id,
               COALESCE(NULLIF(turn.dispatch_context_json->>'execution_request', ''), question.content) AS question,
               question.seq AS question_seq
          FROM chat_messages message
          JOIN chat_agent_turns turn ON turn.chat_session_id=message.session_id
               AND message.runtime_ref_id='run:' || turn.runtime_run_id || ':final'
          JOIN agent_host_runs host ON host.runtime_run_id=turn.runtime_run_id
          JOIN chat_messages question ON question.message_id=turn.user_message_id
         WHERE message.session_id=%s AND message.message_id=ANY(%s)
           AND message.role='assistant' AND message.message_type='text'
           AND turn.state='terminal' AND turn.error_code IS NULL AND host.state='terminal'
    """, (session_id, message_ids))
    if not sources:
        return {}
    receipts = fetch_all(conn, """
        SELECT invocation.run_id, invocation.attempt_id, receipt.status, receipt.effect_committed, receipt.result_json
          FROM domain_tool_invocations invocation
          LEFT JOIN domain_tool_receipts receipt ON receipt.invocation_id=invocation.invocation_id
         WHERE invocation.run_id=ANY(%s) AND invocation.tool_name='document_source_quote'
         ORDER BY invocation.created_at, invocation.tool_batch_id, invocation.tool_batch_index,
                  invocation.invocation_id
    """, ([source["runtime_run_id"] for source in sources],))
    output = {}
    for source in sources:
        status = reference_eligibility([receipt for receipt in receipts
            if receipt["run_id"] == source["runtime_run_id"] and receipt["attempt_id"] == source["attempt_id"]])
        if status:
            output[source["message_id"]] = {**source, "kind": status}
    return output


def attach_reference_actions(conn: Any, session_id: str, messages: list[dict[str, Any]]) -> None:
    sources = reference_sources(conn, session_id, [m.get("modelReferenceSourceMessageId") or m["id"] for m in messages if m.get("role") == "assistant"])
    for message in messages:
        source = sources.get(message.get("modelReferenceSourceMessageId") or message.get("id"))
        if source:
            message["modelReferenceAction"] = {"sourceMessageId": source["message_id"], "kind": source["kind"]}


class ModelReferenceError(ValueError):
    def __init__(self, code: str, status_code: int = 409):
        super().__init__(code)
        self.status_code = status_code


def create_model_reference(*, session_id: str, source_message_id: str, user_id: str, is_admin: bool = False) -> dict[str, str]:
    # One durable action per source answer, regardless of client retries/keys.
    action_key = f"model-reference:{source_message_id}"
    with get_conn() as conn:
        session = fetch_one(conn, "SELECT * FROM chat_sessions WHERE session_id=%s FOR UPDATE", (session_id,))
        if not session or session.get("user_id") != user_id:
            raise ModelReferenceError("model_reference_session_forbidden", 403)
        if session.get("runtime_kind") != "pi_v1" or session.get("session_type") not in {None, "chat"}:
            raise ModelReferenceError("model_reference_session_unsupported", 422)
        existing = fetch_one(conn, "SELECT message_id,artifact_json FROM chat_messages WHERE session_id=%s AND client_message_id=%s", (session_id, action_key))
        if existing:
            artifact = json.loads(existing.get("artifact_json") or "{}")
            return {"message_id": existing["message_id"], "state": artifact.get("model_reference_state", "unknown")}
        active = fetch_one(conn, "SELECT turn_id FROM chat_agent_turns WHERE chat_session_id=%s AND state <> 'terminal' LIMIT 1", (session_id,))
        if active:
            raise ModelReferenceError("model_reference_chat_busy")
        source = reference_sources(conn, session_id, [source_message_id]).get(source_message_id)
        if not source:
            raise ModelReferenceError("model_reference_source_ineligible", 422)
        # Validate fixed-source ACL/version before offering an alternate answer.
        from app.services.document_composable_chat_service import document_binding, validate_document_scope
        binding = document_binding(session.get("document_context_json"))
        if binding:
            validate_document_scope(conn, binding, user_id=user_id, is_admin=is_admin)
        previous = fetch_all(conn, """SELECT content FROM chat_messages
            WHERE session_id=%s AND role='user' AND seq < %s ORDER BY seq DESC LIMIT 2""",
            (session_id, source["question_seq"]))
        previous_questions = [row["content"] for row in reversed(previous) if len(row["content"]) <= 4000]
        audit = {"trigger": "user", "trigger_user_id": user_id, "source_assistant_message_id": source_message_id,
                 "source_user_message_id": source["user_message_id"]}
        pending = {
            "answer_status": "model_general_answer", "answer_origin": "model_general_knowledge",
            "evidence_tier": "none", "knowledge_citations": [], "raw_block_matches": [],
            "answer_text": "模型参考请求已登记；若连接中断，请刷新查看结果，不会自动重复生成。",
            "answer_markdown": "模型参考回答（未经知识库文献验证）\n\n请求已登记；若连接中断，请刷新查看结果，不会自动重复生成。",
            "audit": audit,
        }
        message = append_message(conn, session_id, "assistant", pending["answer_markdown"],
            client_message_id=action_key, artifact_json=json.dumps({"document_grounded_answer": pending, "model_reference_state": "pending"}, ensure_ascii=False))
        # append_message commits the claim before any provider request. Crashes do
        # not release the action for a potentially billable automatic replay.
        message_id = message["message_id"]
    try:
        result = build_document_model_general_answer(source["question"], actor_user_id=user_id,
            source_user_message_id=source["user_message_id"], previous_questions=previous_questions,
            strict_route=True, chat_session_id=session_id)
        result["audit"].update(audit)
        state = "complete"
    except Exception as exc:
        # Never expose provider error text or silently re-route after failure.
        result = {**pending, "answer_text": "模型参考回答生成失败，本次不会自动重试。",
            "answer_markdown": "模型参考回答（未经知识库文献验证）\n\n生成失败，本次不会自动重试。"}
        result["audit"] = {**audit, "failure_kind": type(exc).__name__}
        state = "failed"
    with get_conn() as conn:
        # This writes only the claimed action, never the source question/answer.
        execute(conn, "UPDATE chat_messages SET content=%s,artifact_json=%s WHERE message_id=%s AND session_id=%s",
            (result["answer_markdown"], json.dumps({"document_grounded_answer": result, "model_reference_state": state}, ensure_ascii=False), message_id, session_id))
        conn.commit()
    return {"message_id": message_id, "state": state}
