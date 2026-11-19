"""Product adapter between ordinary Chat sessions and ``default_agent_v1``.

Python owns assignment, ingress idempotency, dispatch and the durable Chat
projection.  Node/Pi owns the agent loop and its committed session entries.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import re
import uuid
from typing import Any

from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, get_conn, utc_now_iso
from app.services.agent_default_tool_spec_service import get_default_agent_tool_specs
from app.services.agent_material_prepare_policy import discovery_only
from app.services.agent_model_gateway_service import ensure_route_binding
from app.services.agent_runtime_node_client import AgentRuntimeNodeClient, AgentRuntimeNodeError, reconcile_lookup_logging
from app.services.agent_runtime_readiness_service import agent_runtime_readiness
from app.services.agent_session_binding_service import (
    provision_run, provision_session, lost_runtime_run_binding, log_runtime_run_deferred,
    clear_runtime_run_deferred, runtime_reconcile_log_batch,
)
from app.services.default_agent_model_governance import (
    list_qualified_models,
    resolve_qualified_model,
)


logger = logging.getLogger(__name__)

PI_DEFAULT_AGENT_TERMINAL_CONTRACT = "pi_default_agent_terminal/v1"
DEFAULT_AGENT_CHAT_PREPARE_BODY_CONTRACT = "default_agent_chat_prepare_body/v1"


class AgentChatAdapterError(ValueError):
    def __init__(self, code: str, *, status_code: int = 409) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_EFFECT_RANK = {"read": 0, "draft_write": 1, "artifact_write": 2}


def _utc() -> datetime:
    return datetime.now(timezone.utc)


def _canonical_hash(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _turn_request_hash(content: str, request_identity: dict[str, Any] | None) -> str:
    return _canonical_hash({
        "content": content,
        "request_identity": dict(request_identity or {}),
    })


def _utc_epoch_milliseconds(value: Any) -> int:
    parsed: datetime
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        candidate = value.strip()
        if not candidate:
            raise AgentChatAdapterError("agent_chat_initial_message_timestamp_unavailable")
        if candidate.endswith(("Z", "z")):
            candidate = f"{candidate[:-1]}+00:00"
        try:
            parsed = datetime.fromisoformat(candidate)
        except ValueError as exc:
            raise AgentChatAdapterError(
                "agent_chat_initial_message_timestamp_unavailable"
            ) from exc
    else:
        raise AgentChatAdapterError("agent_chat_initial_message_timestamp_unavailable")

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    else:
        parsed = parsed.astimezone(timezone.utc)
    epoch_delta = parsed - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (
        epoch_delta.days * 86_400_000
        + epoch_delta.seconds * 1_000
        + epoch_delta.microseconds // 1_000
    )


def _initial_message_timestamp_ms(
    *,
    turn: dict[str, Any],
    user: dict[str, Any],
    context: dict[str, Any],
) -> int:
    frozen = context.get("initial_message_timestamp_ms")
    if frozen is not None:
        if isinstance(frozen, bool) or not isinstance(frozen, int) or frozen < 0:
            raise AgentChatAdapterError("agent_chat_initial_message_timestamp_unavailable")
        return frozen
    for persisted in (user.get("created_at"), turn.get("created_at")):
        try:
            return _utc_epoch_milliseconds(persisted)
        except AgentChatAdapterError:
            continue
    raise AgentChatAdapterError("agent_chat_initial_message_timestamp_unavailable")


def _default_agent_chat_prepare_body(
    *,
    turn: dict[str, Any],
    user: dict[str, Any],
    context: dict[str, Any],
) -> dict[str, Any]:
    """Build ``default_agent_chat_prepare_body/v1`` from persisted turn facts."""

    runtime_run_id = str(context.get("runtime_run_id") or "")
    if not runtime_run_id:
        raise AgentChatAdapterError("agent_chat_runtime_run_id_missing")
    content = str(context.get("execution_request") or user.get("content") or "")
    file_ids = list(context.get("runtime_file_ids") or [])
    if discovery_only(context):
        content += '\n\n[材料准备] 本轮只查找并推荐技能，不读取或处理材料。请先 list_skills，再从候选中选择。'
    elif file_ids:
        content += ("\n\n[本轮文件上下文]\n上传文件将在本 run 的沙箱 /input 中只读提供，"
            "保留原文件名；先用 list_files 查看 /input，工具回执会给出文件 ID 与路径。"
            "文件不可读时工具会明确报错。文件 ID：" + json.dumps(file_ids, ensure_ascii=False))
    return {
        "run_id": runtime_run_id,
        "session_id": str(turn["runtime_session_id"]),
        "initial_messages": [{
            "role": "user",
            "content": content,
            "timestamp": _initial_message_timestamp_ms(
                turn=turn,
                user=user,
                context=context,
            ),
        }],
        "prepare_request_id": f"chat-turn:{turn['chat_session_id']}:{turn['client_message_id']}",
    }


def replay_accepted_turn(
    conn,
    *,
    chat_session_id: str,
    client_message_id: str,
    content: str,
    request_identity: dict[str, Any] | None = None,
    lock_session: bool = False,
) -> dict[str, Any] | None:
    """Replay a first-acceptance snapshot before resolving mutable context."""

    if not _CLIENT_ID_RE.fullmatch(str(client_message_id or "")):
        raise AgentChatAdapterError("client_message_id_invalid", status_code=422)
    if lock_session:
        session = fetch_one(
            conn,
            "SELECT session_id FROM chat_sessions WHERE session_id=%s FOR UPDATE",
            (chat_session_id,),
        )
        if session is None:
            raise AgentChatAdapterError("chat_session_not_found", status_code=404)
    existing = fetch_one(
        conn,
        "SELECT * FROM chat_agent_turns WHERE chat_session_id=%s AND client_message_id=%s",
        (chat_session_id, client_message_id),
    )
    if existing is None:
        return None
    if str(existing.get("message_hash") or "") != _turn_request_hash(content, request_identity):
        raise AgentChatAdapterError("client_message_id_conflict")
    return {**existing, "deduplicated": True}


def require_default_agent_runtime_ready(*, require_ready: bool = True) -> str:
    settings = get_settings()
    if not settings.feature_default_agent_chat:
        raise AgentChatAdapterError("agent_default_chat_disabled", status_code=503)
    if require_ready:
        readiness = agent_runtime_readiness("default_agent_v1")
        if readiness.get("ready") is not True:
            raise AgentChatAdapterError("agent_default_runtime_not_ready", status_code=503)
    return "pi_v1"


def model_catalog(conn, *, user_id: str, session_id: str | None = None) -> dict[str, Any]:
    if session_id:
        session = fetch_one(
            conn,
            "SELECT * FROM chat_sessions WHERE session_id=%s AND user_id=%s",
            (session_id, user_id),
        )
        if session is None:
            raise AgentChatAdapterError("chat_session_not_found", status_code=404)
        runtime_kind = str(session.get("runtime_kind") or "legacy")
    else:
        runtime_kind = require_default_agent_runtime_ready()
        session = None

    if runtime_kind == "legacy":
        from app.services.system_settings_service import get_available_llm_models, get_effective_llm_model

        values = get_available_llm_models(conn)
        default_model = get_effective_llm_model(conn)
        models = [{"id": item, "name": item, "default": item == default_model} for item in values]
        return {"runtime_kind": "legacy", "selection_locked": False, "models": models}

    models = [
        {key: item[key] for key in ("id", "name", "default")}
        for item in list_qualified_models(conn)
    ]
    active_binding = None
    if session is not None:
        active_binding = fetch_one(
            conn,
            """SELECT session_id FROM agent_session_bindings
                 WHERE resource_kind='chat_session' AND resource_id=%s
                   AND runtime_profile='default_agent_v1' AND state IN ('provisioning','active')
                 LIMIT 1""",
            (session_id,),
        )
    selection_locked = bool(active_binding) or bool(session and int(session.get("message_count") or 0) > 0)
    return {"runtime_kind": "pi_v1", "selection_locked": selection_locked, "models": models}


def validate_pi_model(conn, model_name: str | None) -> None:
    if model_name is None or not str(model_name).strip():
        return
    try:
        resolve_qualified_model(conn, str(model_name))
    except Exception as exc:
        raise AgentChatAdapterError("agent_default_model_unqualified", status_code=422) from exc


def pi_model_selection_locked(conn, *, chat_session_id: str) -> bool:
    row = fetch_one(
        conn,
        """SELECT message_count,EXISTS(
                 SELECT 1 FROM agent_session_bindings binding
                  WHERE binding.resource_kind='chat_session'
                    AND binding.resource_id=chat_sessions.session_id
                    AND binding.runtime_profile='default_agent_v1'
                    AND binding.state IN ('provisioning','active')
               ) AS has_binding
             FROM chat_sessions WHERE session_id=%s""",
        (chat_session_id,),
    )
    return bool(row and (row.get("has_binding") or int(row.get("message_count") or 0) > 0))


def ensure_runtime_session_binding(
    *,
    chat_session_id: str,
    subject_user_id: str,
    department_id: str | None,
    node: AgentRuntimeNodeClient,
) -> dict[str, Any]:
    with get_conn() as conn:
        session = fetch_one(
            conn,
            "SELECT * FROM chat_sessions WHERE session_id=%s AND user_id=%s FOR UPDATE",
            (chat_session_id, subject_user_id),
        )
        if session is None:
            raise AgentChatAdapterError("chat_session_not_found", status_code=404)
        if session.get("runtime_kind") != "pi_v1" or session.get("runtime_lifecycle_state") != "open":
            raise AgentChatAdapterError("agent_chat_session_not_open")
        active = fetch_one(
            conn,
            """SELECT * FROM agent_session_bindings
                 WHERE resource_kind='chat_session' AND resource_id=%s
                   AND runtime_profile='default_agent_v1' AND state IN ('provisioning','active')
                 ORDER BY created_at DESC LIMIT 1""",
            (chat_session_id,),
        )
        if active is not None:
            conn.commit()
            return active
        generation = int((fetch_one(
            conn,
            """SELECT COUNT(*) AS count FROM agent_session_bindings
                 WHERE resource_kind='chat_session' AND resource_id=%s
                   AND runtime_profile='default_agent_v1'""",
            (chat_session_id,),
        ) or {}).get("count") or 0) + 1
        conn.commit()

    seed = f"{chat_session_id}:default_agent_v1:{generation}"
    runtime_session_id = f"agent_chat_{uuid.uuid5(uuid.NAMESPACE_URL, seed).hex}"
    return provision_session(
        request_id=f"chat-session:{chat_session_id}:generation:{generation}",
        session_id=runtime_session_id,
        subject_user_id=subject_user_id,
        department_id=str(department_id or "unassigned"),
        resource_kind="chat_session",
        resource_id=chat_session_id,
        runtime_profile="default_agent_v1",
        node=node,
        allow_default_agent=True,
    )


def _next_seq(conn, session_id: str) -> int:
    row = fetch_one(
        conn,
        "SELECT COALESCE(MAX(seq),0)+1 AS next_seq FROM chat_messages WHERE session_id=%s",
        (session_id,),
    )
    return int((row or {}).get("next_seq") or 1)


def _insert_message(
    conn,
    *,
    message_id: str,
    session_id: str,
    role: str,
    content: str,
    message_type: str = "text",
    **meta: Any,
) -> dict[str, Any]:
    now = utc_now_iso()
    seq = _next_seq(conn, session_id)
    execute(
        conn,
        """INSERT INTO chat_messages(
               message_id,session_id,seq,role,message_type,content,
               tool_call_id,tool_name,tool_args_json,tool_result_json,
               attachment_ids_json,attachment_snapshot_json,referenced_ids_json,
               token_count,duration_ms,model_name,client_message_id,
               runtime_session_id,runtime_ref_id,runtime_cursor_epoch,runtime_event_seq,
               created_at,artifact_json
             ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            message_id, session_id, seq, role, message_type, content,
            meta.get("tool_call_id"), meta.get("tool_name"), meta.get("tool_args_json"),
            meta.get("tool_result_json"), meta.get("attachment_ids_json"),
            meta.get("attachment_snapshot_json"), meta.get("referenced_ids_json"),
            meta.get("token_count"), meta.get("duration_ms"), meta.get("model_name"),
            meta.get("client_message_id"), meta.get("runtime_session_id"),
            meta.get("runtime_ref_id"), meta.get("runtime_cursor_epoch"),
            meta.get("runtime_event_seq"), now, meta.get("artifact_json"),
        ),
    )
    execute(
        conn,
        """UPDATE chat_sessions SET message_count=message_count+1,last_message_at=%s,updated_at=%s
             WHERE session_id=%s""",
        (now, now, session_id),
    )
    return {"message_id": message_id, "seq": seq, "created_at": now}


def explicitly_declines_skills(content: str) -> bool:
    """Only the current user's unquoted, unambiguous opt-out owns this flag."""
    text = re.sub(r'```[\s\S]*?```|《[^》]*》|[“「"]+[^”」"]*[”」"]+', '', content)
    return bool(re.search(r'(?:^|[，,。；;！!？?\n\s])(?:请)?(?:不要|不|无需|不用|不必)'
        r'(?:再|先)?(?:运行|执行|使用|调用)(?:任何|所有)?(?:技能|能力|skills?)'
        r'(?=$|[，,。；;！!？?\n\s])', text, re.I)
        or re.search(r"\b(?:do not|don't|no need to)\s+(?:run|use|invoke)\s+(?:any\s+)?skills?\b", text, re.I))


def accept_turn(
    conn,
    *,
    chat_session_id: str,
    runtime_session_id: str,
    client_message_id: str,
    content: str,
    dispatch_context: dict[str, Any],
    request_identity: dict[str, Any] | None = None,
    message_meta: dict[str, Any] | None = None,
    selection_source_turn_id: str | None = None,
    selection_skill_id: str | None = None,
    selection_skill_version_id: str | None = None,
    capability_selection_decision: str | None = None,
    retry_source_message_id: str | None = None,
) -> dict[str, Any]:
    if not _CLIENT_ID_RE.fullmatch(str(client_message_id or "")):
        raise AgentChatAdapterError("client_message_id_invalid", status_code=422)
    context = dict(dispatch_context)
    if message_meta and message_meta.get('attachment_snapshot_json'):
        snapshots = _json_array(message_meta['attachment_snapshot_json'])
        snapshot_hits = [entry for snapshot in snapshots if isinstance(snapshot, dict)
            for entry in snapshot.get('limit_hits') or [] if isinstance(entry, dict)]
        if snapshot_hits:
            context['attachment_delivery_hits'] = snapshot_hits
    context.pop("capability_native_opt_out", None)
    if capability_selection_decision is not None and (
        capability_selection_decision != "native"
        or not str(selection_source_turn_id or "").strip()
        or selection_skill_id is not None
        or selection_skill_version_id is not None
    ):
        raise AgentChatAdapterError("capability_selection_decision_invalid", status_code=422)
    # Idempotency is bound only to fields the client can replay exactly.  The
    # frozen dispatch context may contain inherited files or resolved KB scope;
    # those are durable first-acceptance facts and must not make a later retry
    # conflict merely because ambient session state changed.
    turn_hash = _turn_request_hash(content, request_identity)
    session = fetch_one(
        conn,
        "SELECT * FROM chat_sessions WHERE session_id=%s FOR UPDATE",
        (chat_session_id,),
    )
    if session is None:
        raise AgentChatAdapterError("chat_session_not_found", status_code=404)
    if session.get("runtime_kind") != "pi_v1" or session.get("runtime_lifecycle_state") != "open":
        raise AgentChatAdapterError("agent_chat_session_not_open")
    existing = replay_accepted_turn(
        conn,
        chat_session_id=chat_session_id,
        client_message_id=client_message_id,
        content=content,
        request_identity=request_identity,
    )
    if existing is not None:
        return existing

    # Same session lock and acceptance transaction; replay returned above.
    # Never overwrite a user title, including a concurrent rename.
    if int(session.get("message_count") or 0) == 0:
        from app.services.chat_service import derive_local_chat_title
        execute(conn, """UPDATE chat_sessions SET title=%s,updated_at=%s
            WHERE session_id=%s AND message_count=0
              AND (title IS NULL OR BTRIM(title) IN ('', '新对话'))""",
            (derive_local_chat_title(content), _utc(), chat_session_id))

    selection_origin: dict[str, Any] | None = None
    if retry_source_message_id:
        prior = fetch_one(conn, """SELECT turn.*,message.content AS retry_content
            FROM chat_agent_turns turn JOIN chat_messages message ON message.message_id=turn.user_message_id
            WHERE turn.chat_session_id=%s AND (turn.user_message_id=%s OR turn.client_message_id=%s)
            FOR UPDATE OF turn""", (chat_session_id, retry_source_message_id, retry_source_message_id))
        if prior is None or prior.get("state") != "terminal" or prior.get("retry_content") != content:
            raise AgentChatAdapterError("agent_chat_retry_source_invalid")
        prior_context = _turn_context(prior)
        for key in ("execution_request", "runtime_file_ids", "kb_scope", "content_work_context",
                    "structured_skill_target", "selected_content_source", "answer_mode", "source_qa", "attachment_delivery_hits"):
            if key in prior_context:
                context[key] = prior_context[key]
        if prior_context.get("capability_native_opt_out") is True:
            if selection_source_turn_id or selection_skill_id or selection_skill_version_id:
                raise AgentChatAdapterError("capability_selection_decision_invalid", status_code=422)
            # The selection card is already consumed. Restore its accepted
            # continuation, rather than consuming it again or trusting the client.
            if prior_context.get("selection_source_turn_id"):
                context["selection_source_turn_id"] = prior_context["selection_source_turn_id"]
            context.pop("structured_skill_target", None)
            context.pop("selected_content_source", None)
            context["capability_native_opt_out"] = True
    if selection_source_turn_id:
        selection_origin = _resolve_selection_origin(
            conn,
            chat_session_id=chat_session_id,
            selection_source_turn_id=selection_source_turn_id,
            skill_id=str(selection_skill_id or ""),
            skill_version_id=str(selection_skill_version_id or ""),
            decision=capability_selection_decision,
        )
        prior_turn = selection_origin.get("continuation_turn")
        if isinstance(prior_turn, dict):
            return {**prior_turn, "deduplicated": True}
        origin_context = selection_origin["origin_context"]
        origin_content_context = origin_context.get("content_work_context")
        context["selection_source_turn_id"] = selection_source_turn_id
        context["execution_request"] = str(
            origin_context.get("execution_request")
            or (
                origin_content_context.get("original_request")
                if isinstance(origin_content_context, dict)
                else ""
            )
            or content
        )
        if isinstance(origin_context.get("content_work_context"), dict):
            context["content_work_context"] = dict(origin_context["content_work_context"])
        if isinstance(selection_origin.get("content_source"), dict):
            context["selected_content_source"] = dict(selection_origin["content_source"])
        if capability_selection_decision == "native":
            context["runtime_file_ids"] = list(origin_context.get("runtime_file_ids") or [])
            context["kb_scope"] = dict(origin_context.get("kb_scope") or {})
            context.pop("structured_skill_target", None)
            context.pop("selected_content_source", None)
            context["capability_native_opt_out"] = True

    if explicitly_declines_skills(content):
        context["capability_native_opt_out"] = True
        context.pop("structured_skill_target", None)
        context.pop("selected_content_source", None)

    from app.services.chat_source_continuation_policy import KEY, freeze
    from app.core.config import get_settings
    context[KEY] = freeze(get_settings().chat_source_continuation_enabled)
    from app.services.source_read_lifecycle_service import KEY as READ_KEY, VERSION as READ_VERSION
    context[READ_KEY] = READ_VERSION

    run_seed = f"{chat_session_id}\0{client_message_id}"
    runtime_run_id = "agent_run_" + hashlib.sha256(run_seed.encode("utf-8")).hexdigest()[:48]
    context["runtime_run_id"] = runtime_run_id
    user_message_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"chat-user:{run_seed}"))
    parent_message_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"chat-parent:{run_seed}"))
    turn_id = "chat_turn_" + hashlib.sha256(run_seed.encode("utf-8")).hexdigest()[:48]
    meta = dict(message_meta or {})
    if meta.get('tool_args_json'):
        user_meta = json.loads(meta['tool_args_json'])
        if user_meta.get('composer_record'):
            user_meta['composer_record_turn_id'] = turn_id
            meta['tool_args_json'] = json.dumps(user_meta, ensure_ascii=False)
    user = _insert_message(
        conn,
        message_id=user_message_id,
        session_id=chat_session_id,
        role="user",
        content=content,
        client_message_id=client_message_id,
        runtime_session_id=runtime_session_id,
        **meta,
    )
    context["initial_message_timestamp_ms"] = _utc_epoch_milliseconds(user.get("created_at"))
    if isinstance(context.get("content_work_context"), dict):
        context["content_work_context"] = {
            **context["content_work_context"],
            "origin_turn_id": str(
                context["content_work_context"].get("origin_turn_id") or turn_id
            ),
        }
    row = fetch_one(
        conn,
        """INSERT INTO chat_agent_turns(
               turn_id,chat_session_id,client_message_id,message_hash,dispatch_context_json,
               runtime_session_id,user_message_id,state,state_version,created_at,updated_at
             ) VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s,'accepted',0,%s,%s) RETURNING *""",
        (
            turn_id, chat_session_id, client_message_id, turn_hash,
            json.dumps(context, ensure_ascii=False, separators=(",", ":")),
            runtime_session_id, user_message_id, _utc(), _utc(),
        ),
    )
    if row is None:
        raise AgentChatAdapterError("agent_chat_turn_insert_failed", status_code=503)
    if selection_origin is not None:
        origin_context = dict(selection_origin["origin_context"])
        origin_context["selection_resolution"] = {
            **({"decision": "native"} if capability_selection_decision == "native" else {}),
            "skill_id": str(selection_skill_id or ""),
            "skill_version_id": str(selection_skill_version_id or ""),
            "continuation_turn_id": turn_id,
        }
        execute(
            conn,
            "UPDATE chat_agent_turns SET dispatch_context_json=%s::jsonb,updated_at=%s WHERE turn_id=%s",
            (
                json.dumps(origin_context, ensure_ascii=False, separators=(",", ":")),
                _utc(),
                selection_source_turn_id,
            ),
        )
    _insert_message(
        conn,
        message_id=parent_message_id,
        session_id=chat_session_id,
        role="assistant",
        content="",
        message_type="tool_call",
        tool_call_id=f"default-agent:{client_message_id}",
        tool_name="default_agent",
        tool_args_json=json.dumps(
            {"mode": dispatch_context.get("answer_mode", "default_agent_chat"), "client_message_id": client_message_id},
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        runtime_session_id=runtime_session_id,
        runtime_ref_id=f"turn:{turn_id}:parent",
    )
    return {**row, "runtime_run_id_planned": runtime_run_id, "user_seq": user["seq"], "deduplicated": False}


def _resolve_selection_origin(
    conn,
    *,
    chat_session_id: str,
    selection_source_turn_id: str,
    skill_id: str,
    skill_version_id: str,
    decision: str | None = None,
) -> dict[str, Any]:
    """Validate and atomically consume one persisted Host selection card."""

    from app.services.tool_runtime.orchestration_tools import (
        is_capability_selection_control,
    )

    if decision != "native" and (not skill_id or not skill_version_id):
        raise AgentChatAdapterError("selection_source_stale")
    origin = fetch_one(
        conn,
        """SELECT turn.*,message.seq AS user_seq
             FROM chat_agent_turns turn
             JOIN chat_messages message ON message.message_id=turn.user_message_id
            WHERE turn.turn_id=%s AND turn.chat_session_id=%s
            FOR UPDATE OF turn""",
        (selection_source_turn_id, chat_session_id),
    )
    if origin is None or str(origin.get("state") or "") != "terminal":
        raise AgentChatAdapterError("selection_source_stale")
    origin_context = _turn_context(origin)
    resolution = origin_context.get("selection_resolution")
    if isinstance(resolution, dict):
        if (
            resolution.get("decision") != decision
            or str(resolution.get("skill_id") or "") != skill_id
            or str(resolution.get("skill_version_id") or "") != skill_version_id
        ):
            raise AgentChatAdapterError("selection_already_resolved")
        continuation = fetch_one(
            conn,
            "SELECT * FROM chat_agent_turns WHERE turn_id=%s AND chat_session_id=%s",
            (str(resolution.get("continuation_turn_id") or ""), chat_session_id),
        )
        if continuation is None:
            raise AgentChatAdapterError("selection_source_stale")
        return {
            "origin_context": origin_context,
            "continuation_turn": continuation,
        }
    later_user = fetch_one(
        conn,
        """SELECT message_id FROM chat_messages
            WHERE session_id=%s AND role='user' AND seq>%s
            LIMIT 1""",
        (chat_session_id, int(origin.get("user_seq") or 0)),
    )
    if later_user is not None:
        raise AgentChatAdapterError("selection_source_stale")

    rows = fetch_all(
        conn,
        """SELECT invocation.tool_name,receipt.status,receipt.effect_committed,
                  receipt.termination_eligible,receipt.result_json,
                  receipt.business_refs,receipt.artifact_refs,
                  host.capability_state_json,
                  EXISTS(
                    SELECT 1 FROM general_runs child
                     WHERE COALESCE(child.options_json,'{}')::jsonb
                               ->> 'parent_agent_run_id'=invocation.run_id
                       AND COALESCE(child.options_json,'{}')::jsonb
                               ->> 'parent_agent_invocation_id'=invocation.invocation_id::text
                  ) AS child_run_exists
             FROM domain_tool_invocations invocation
             JOIN domain_tool_receipts receipt ON receipt.invocation_id=invocation.invocation_id
             JOIN agent_host_runs host ON host.runtime_run_id=invocation.run_id
            WHERE invocation.run_id=%s
              AND invocation.tool_name IN ('request_skill_selection','run_skill')
              AND receipt.status='succeeded'
            ORDER BY invocation.created_at,invocation.invocation_id""",
        (str(origin.get("runtime_run_id") or ""),),
    )
    controls: list[dict[str, Any]] = []
    for receipt in rows:
        result = receipt.get("result_json")
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except json.JSONDecodeError:
                result = {}
        capability_state = receipt.get("capability_state_json")
        if isinstance(capability_state, str):
            try:
                capability_state = json.loads(capability_state)
            except json.JSONDecodeError:
                capability_state = {}
        if not isinstance(result, dict) or not is_capability_selection_control(
            tool_name=str(receipt.get("tool_name") or ""),
            receipt_status=str(receipt.get("status") or ""),
            effect_committed=receipt.get("effect_committed") is True,
            termination_eligible=receipt.get("termination_eligible") is True,
            result=result,
            business_refs=receipt.get("business_refs"),
            artifact_refs=receipt.get("artifact_refs"),
            capability_executed=bool(
                capability_state.get("capability_executed")
                if isinstance(capability_state, dict)
                else False
            ),
            child_run_exists=bool(receipt.get("child_run_exists")),
        ):
            continue
        controls.append(result)
    if len(controls) != 1:
        raise AgentChatAdapterError("selection_source_stale")

    if decision == "native":
        return {"origin_context": origin_context, "continuation_turn": None}

    matches: list[dict[str, Any]] = []
    for result in controls:
        selection = result.get("selection") if isinstance(result, dict) else None
        candidates = selection.get("candidates") if isinstance(selection, dict) else None
        if not isinstance(candidates, list):
            continue
        for candidate in candidates:
            if (
                isinstance(candidate, dict)
                and str(candidate.get("skill_id") or "") == skill_id
                and str(candidate.get("skill_version_id") or "") == skill_version_id
            ):
                matches.append(candidate)
    if len(matches) != 1 or str(matches[0].get("action") or "") != "inline":
        raise AgentChatAdapterError("selection_source_stale")
    selected_content_source = matches[0].get("content_source")
    if not isinstance(selected_content_source, dict):
        raise AgentChatAdapterError("selection_source_stale")
    return {
        "origin_context": origin_context,
        "continuation_turn": None,
        "content_source": dict(selected_content_source),
    }


def _turn_context(turn: dict[str, Any]) -> dict[str, Any]:
    value = turn.get("dispatch_context_json")
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise AgentChatAdapterError("agent_chat_dispatch_context_invalid")
    return dict(value)


def dispatch_turn(*, turn_id: str, node: AgentRuntimeNodeClient) -> dict[str, Any]:
    persisted_controlled_contract: dict[str, Any] | None = None
    with get_conn() as conn:
        turn = fetch_one(conn, "SELECT * FROM chat_agent_turns WHERE turn_id=%s", (turn_id,))
        if turn is None:
            raise AgentChatAdapterError("agent_chat_turn_not_found", status_code=404)
        from app.services.source_qa_service import is_source_turn, dispatch as dispatch_source_qa
        if is_source_turn(turn):
            return {"binding": turn, "source_qa": dispatch_source_qa(turn_id)}
        context = _turn_context(turn)
        runtime_run_id = str(context.get("runtime_run_id") or "")
        if not runtime_run_id:
            raise AgentChatAdapterError("agent_chat_runtime_run_id_missing")
        if turn.get("runtime_run_id"):
            return {"binding": turn, "node": node.lookup_run(str(turn["runtime_run_id"]))}
        from app.services.agent_controlled_excerpt_contract_service import (
            load_controlled_publication_contract,
        )

        persisted_controlled_contract = load_controlled_publication_contract(
            conn,
            chat_session_id=str(turn["chat_session_id"]),
            lock=True,
        )
        frozen_contract = context.get("controlled_publication_contract")
        from app.services.document_composable_chat_service import validate_dispatch_binding
        try:
            pinned_document = validate_dispatch_binding(conn, session_id=str(turn["chat_session_id"]), dispatch=context)
        except ValueError as exc:
            raise AgentChatAdapterError(str(exc), status_code=409) from exc
        if (
            ("controlled_publication_contract" in context)
            != (persisted_controlled_contract is not None)
            or (
                persisted_controlled_contract is not None
                and frozen_contract != persisted_controlled_contract
            )
        ):
            raise AgentChatAdapterError(
                "agent_controlled_publication_contract_drift", status_code=409
            )
        user = fetch_one(conn, "SELECT content,created_at FROM chat_messages WHERE message_id=%s", (turn["user_message_id"],))
        if user is None:
            raise AgentChatAdapterError("agent_chat_user_message_missing")
        # Materialize the immutable model route before Node starts the run.  The
        # Python Host freezes this binding on its first /host/start; allowing the
        # model gateway to create it lazily after round one would change the
        # frozen target and make the mandatory next-round replay conflict.
        route_binding, _route = ensure_route_binding(
            conn,
            session_id=str(turn["runtime_session_id"]),
        )
        if route_binding is None:
            raise AgentChatAdapterError("agent_model_route_rebind_required")
        execute(
            conn,
            "UPDATE chat_agent_turns SET state='provisioning',state_version=state_version+1,updated_at=%s WHERE turn_id=%s",
            (_utc(), turn_id),
        )
        conn.commit()

    specs = get_default_agent_tool_specs(
        controlled_contract=persisted_controlled_contract,
        composable_qfo=(
            persisted_controlled_contract is None
            and bool(getattr(get_settings(), "default_agent_composable_qfo_enabled", False))
        ),
        fixed_document=pinned_document is not None,
        material_prepare=discovery_only(context),
    )
    effects = [str(item.get("max_effect") or "read") for item in specs]
    max_effect = max(effects, key=lambda item: _EFFECT_RANK.get(item, -1))
    result = provision_run(
        body=_default_agent_chat_prepare_body(turn=turn, user=user, context=context),
        allowed_tools=[str(item["name"]) for item in specs],
        max_effect=max_effect,
        grant_expires_at=_utc() + timedelta(hours=2),
        node=node,
    )
    binding = dict(result.get("binding") or {})
    lookup = dict(result.get("node") or {})
    with get_conn() as conn:
        updated = fetch_one(
            conn,
            """UPDATE chat_agent_turns
                  SET runtime_run_id=%s,state=%s,state_version=state_version+1,
                      last_heartbeat_at=%s,updated_at=%s,error_code=NULL
                WHERE turn_id=%s AND runtime_run_id IS NULL RETURNING *""",
            (
                runtime_run_id,
                "waiting" if lookup.get("engine_state") in {"waiting_authorization", "suspended_manual"} else "running",
                _utc(), _utc(), turn_id,
            ),
        )
        conn.commit()
    return {"binding": updated or binding, "node": lookup}


_PROGRESS_MAP = {
    "run.accepted": ("announce", "running", "已发起"),
    "run.started": ("started", "running", "开始执行"),
    "model.started": ("llm_wait", "running", "正在思考…"),
    "model.completed": ("llm_done", "running", "思考完成"),
    "tool.started": ("tool_call_started", "running", "执行工具"),
    "tool.completed": ("tool_call_finished", "done", "工具完成"),
    "run.waiting": ("waiting", "running", "等待后台任务"),
    "run.reconciling": ("reconciling", "running", "正在恢复"),
    "run.suspended": ("suspended", "failed", "需要人工处理"),
    "run.failed": ("failed", "failed", "执行失败"),
    "run.cancelled": ("cancelled", "cancelled", "已取消"),
    "run.completed": ("completed", "done", "执行完成"),
}


def progress_events(node_payload: dict[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for raw in node_payload.get("events") or []:
        if not isinstance(raw, dict):
            continue
        event_type = str(raw.get("event_type") or "")
        mapped = _PROGRESS_MAP.get(event_type)
        if mapped is None or event_type == "message.committed":
            continue
        payload = raw.get("payload") if isinstance(raw.get("payload"), dict) else {}
        label = str(payload.get("tool_label") or mapped[2])[:200]
        status = mapped[1]
        if event_type == "tool.completed" and payload.get("succeeded") is False:
            status, label = "error", str(payload.get("tool_label") or "工具失败")[:200]
            mapped = ("tool_call_failed", status, label)
        result.append({
            "seq": int(raw.get("seq") or 0),
            "event_type": mapped[0],
            "status": status,
            "label": label,
            **({"detail": str(payload.get("error_code"))[:120]} if payload.get("error_code") else {}),
        })
    return result


def _all_committed_messages(node: AgentRuntimeNodeClient, runtime_session_id: str) -> tuple[int, list[dict[str, Any]]]:
    after = 0
    epoch = 1
    items: list[dict[str, Any]] = []
    for _ in range(100):
        page = node.committed_messages(session_id=runtime_session_id, after_seq=after, limit=200)
        epoch = int(page.get("cursor_epoch") or epoch)
        batch = [dict(item) for item in page.get("items") or [] if isinstance(item, dict)]
        items.extend(batch)
        after = int(page.get("next_after_seq") or after)
        if not page.get("has_more"):
            return epoch, items
    raise AgentChatAdapterError("agent_chat_committed_messages_unbounded")


def _json_array(value: Any) -> list[Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return []
    return list(value) if isinstance(value, list) else []


def _existing_terminal_projection(
    conn,
    *,
    chat_session_id: str,
    runtime_run_id: str,
) -> dict[str, Any]:
    final = fetch_one(
        conn,
        "SELECT message_id,content,artifact_json FROM chat_messages WHERE session_id=%s AND runtime_ref_id=%s",
        (chat_session_id, f"run:{runtime_run_id}:final"),
    )
    terminal = fetch_one(
        conn,
        "SELECT tool_result_json,content FROM chat_messages WHERE session_id=%s AND runtime_ref_id=%s",
        (chat_session_id, f"run:{runtime_run_id}:terminal"),
    )
    payload: Any = (terminal or {}).get("tool_result_json") or (terminal or {}).get("content") or {}
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            payload = {}
    stored_result = dict(payload) if isinstance(payload, dict) else {}
    safe_result = {
        "contract_version": PI_DEFAULT_AGENT_TERMINAL_CONTRACT,
        "run_id": str(stored_result.get("run_id") or runtime_run_id),
        "status": str(stored_result.get("status") or "failed"),
        "error_code": stored_result.get("error_code"),
        **({k: stored_result[k] for k in ('runtime_limits', 'answer_display') if k in stored_result}),
        **({"input_capacity_chars": stored_result["input_capacity_chars"]} if "input_capacity_chars" in stored_result else {}),
    }
    from app.services.chat_artifact_service import extract_knowledge_grounding

    grounding = extract_knowledge_grounding((final or {}).get("artifact_json"))
    return {
        "status": safe_result["status"],
        "final_text": str((final or {}).get("content") or ""),
        "safe_result": safe_result,
        "knowledge_grounding_message_id": (final or {}).get("message_id") if grounding else None,
        "knowledge_grounding": grounding,
        "deduplicated": True,
    }


def _qualified_default_agent_projection(
    conn,
    *,
    runtime_run_id: str,
    committed: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str]:
    """Bind product text to the unique Python-qualified Completion receipt."""

    completions = fetch_all(
        conn,
        """SELECT * FROM completion_receipts
             WHERE run_id=%s AND completion_kind='default_agent_turn_v1' AND qualified=TRUE""",
        (runtime_run_id,),
    )
    if len(completions) != 1:
        return None, None, "agent_chat_completion_not_qualified"
    completion = completions[0]
    finalizations = fetch_all(
        conn,
        """SELECT * FROM assistant_finalization_receipts
             WHERE run_id=%s
               AND attempt_id=(SELECT attempt_id FROM agent_run_bindings WHERE run_id=%s)""",
        (runtime_run_id, runtime_run_id),
    )
    if len(finalizations) != 1:
        return None, completion, "agent_chat_finalization_receipt_invalid"
    finalization = finalizations[0]
    finalization_ref = f"assistant_finalization:{finalization['receipt_id']}"
    business_refs = [str(item) for item in _json_array(completion.get("business_refs"))]
    if (
        len(business_refs) != 2
        or business_refs[0] != finalization_ref
        or not business_refs[1].startswith("entry:")
    ):
        return None, completion, "agent_chat_completion_business_ref_mismatch"
    if (
        _json_array(completion.get("tool_receipt_refs"))
        != _json_array(finalization.get("tool_receipt_refs"))
        or _json_array(completion.get("model_receipt_refs"))
        != _json_array(finalization.get("model_receipt_refs"))
    ):
        return None, completion, "agent_chat_completion_receipt_ref_mismatch"
    final_text = str(finalization.get("final_text") or "")
    if hashlib.sha256(final_text.encode("utf-8")).hexdigest() != str(
        finalization.get("final_text_hash") or ""
    ):
        return None, completion, "agent_chat_finalization_hash_mismatch"
    entry_ref = business_refs[1]
    matches: list[dict[str, Any]] = []
    for item in committed:
        if item.get("kind") != "assistant" or str(item.get("ref_id") or "") != entry_ref:
            continue
        message = item.get("message") if isinstance(item.get("message"), dict) else {}
        content = message.get("content")
        text = "".join(
            str(part.get("text") or "")
            for part in content or []
            if isinstance(part, dict) and part.get("type") == "text"
        )
        if text == final_text:
            matches.append(item)
    if len(matches) != 1:
        return None, completion, "agent_chat_final_message_not_committed"
    return {**matches[0], "qualified_final_text": final_text, "finalization": finalization}, completion, ""


def _controlled_protocol_incomplete_error(conn, *, runtime_run_id: str) -> str:
    """Expose only the authoritative failure code; never publish rejected text."""
    row = fetch_one(
        conn,
        """SELECT finalization.finalization_kind,completion.qualified,completion.failure_codes
             FROM assistant_finalization_receipts finalization
             JOIN completion_receipts completion
               ON completion.run_id=finalization.run_id
              AND completion.completion_kind='default_agent_turn_v1'
            WHERE finalization.run_id=%s
              AND finalization.finalization_kind='default_agent_controlled_protocol_incomplete_v1'""",
        (runtime_run_id,),
    )
    failures = _json_array((row or {}).get("failure_codes"))
    if row is not None and row.get("qualified") is False and "completion_default_controlled_protocol_incomplete" in failures:
        return "provider_stop_without_terminal_action"
    return ""


def _runtime_terminal_error_code(lookup: dict[str, Any]) -> str:
    """Project the Runtime owner's already-sanitized terminal code to Chat."""

    value = str(lookup.get("terminal_error_code") or "").strip()
    if re.fullmatch(r"[a-z][a-z0-9_.:-]{2,159}", value):
        return value
    return ""


def _reconcile_failed_host_run(
    conn,
    *,
    runtime_run_id: str,
    attempt_id: str,
    terminal_status: str,
) -> None:
    """Idempotently close only the exact failed/cancelled Host attempt."""

    if terminal_status not in {"failed", "cancelled"} or not attempt_id:
        return
    execute(
        conn,
        """UPDATE agent_host_runs
              SET state='terminal',state_version=state_version+1,
                  terminal_at=COALESCE(terminal_at,%s),
                  last_heartbeat_at=%s,updated_at=%s
            WHERE runtime_run_id=%s AND attempt_id=%s
              AND state IN ('active','finalizing','lifecycle_blocked')""",
        (_utc(), _utc(), _utc(), runtime_run_id, attempt_id),
    )


def _lost_runtime_run_binding(conn, *, turn: dict[str, Any], run_id: str) -> tuple[dict[str, Any], str] | None:
    """Check live identity and both inactivity thresholds under row locks."""
    if str(turn.get("runtime_run_id") or "") != run_id:
        return None
    session_id = str(turn.get("runtime_session_id") or "")
    return lost_runtime_run_binding(conn, run_id=run_id, session_id=session_id, turns=[turn], now=_utc())


def project_terminal_turn(
    *, turn_id: str, lookup: dict[str, Any], node: AgentRuntimeNodeClient,
    lost_runtime_run_id: str | None = None,
) -> dict[str, Any]:
    with get_conn() as conn:
        turn = fetch_one(conn, "SELECT * FROM chat_agent_turns WHERE turn_id=%s", (turn_id,))
    if turn is None:
        raise AgentChatAdapterError("agent_chat_turn_not_found", status_code=404)
    outcome = "failed" if lost_runtime_run_id else str(lookup.get("terminal_outcome") or "failed")
    runtime_run_id = str(turn.get("runtime_run_id") or "")
    runtime_session_id = str(turn.get("runtime_session_id") or "")
    attempt_id = str(lookup.get("attempt_id") or "")
    terminal_status_hint = (
        "cancelled" if outcome in {"cancelled", "aborted"}
        else "failed" if outcome == "failed"
        else "success"
    )
    if turn.get("state") == "terminal":
        with get_conn() as conn:
            _reconcile_failed_host_run(
                conn,
                runtime_run_id=runtime_run_id,
                attempt_id=attempt_id,
                terminal_status=terminal_status_hint,
            )
            result = _existing_terminal_projection(
                conn,
                chat_session_id=str(turn["chat_session_id"]),
                runtime_run_id=runtime_run_id,
            )
            conn.commit()
            return result
    # A lost run/session cannot supply committed messages. Only a failed
    # receipt is possible, with ownership/grace rechecked before any write.
    epoch, committed = (int(turn.get("last_cursor_epoch") or 1), []) if lost_runtime_run_id else _all_committed_messages(node, runtime_session_id)
    final_item: dict[str, Any] | None = None
    completion: dict[str, Any] | None = None
    error_code = "agent_runtime_run_lost" if lost_runtime_run_id else ""
    if outcome == "succeeded":
        with get_conn() as conn:
            final_item, completion, error_code = _qualified_default_agent_projection(
                conn, runtime_run_id=runtime_run_id, committed=committed,
            )
    elif outcome == "failed" and not lost_runtime_run_id:
        with get_conn() as conn:
            error_code = _controlled_protocol_incomplete_error(
                conn, runtime_run_id=runtime_run_id,
            ) or _runtime_terminal_error_code(lookup)
    qualified = outcome == "succeeded" and final_item is not None and completion is not None
    terminal_status = (
        "success" if qualified
        else "cancelled" if outcome in {"cancelled", "aborted"}
        else "failed"
    )
    finalization = dict((final_item or {}).get("finalization") or {})
    final_text = str((final_item or {}).get("qualified_final_text") or "") if qualified else ""
    safe_result = {
        "contract_version": PI_DEFAULT_AGENT_TERMINAL_CONTRACT,
        "run_id": runtime_run_id,
        "status": terminal_status,
        "error_code": (
            None if terminal_status == "success"
            else error_code or f"agent_run_{terminal_status}"
        ),
    }
    with get_conn() as conn:
        locked = fetch_one(conn, "SELECT * FROM chat_agent_turns WHERE turn_id=%s FOR UPDATE", (turn_id,))
        if locked is None:
            raise AgentChatAdapterError("agent_chat_turn_not_found", status_code=404)
        if locked.get("state") == "terminal":
            _reconcile_failed_host_run(
                conn,
                runtime_run_id=runtime_run_id,
                attempt_id=attempt_id,
                terminal_status=terminal_status,
            )
            result = _existing_terminal_projection(
                conn,
                chat_session_id=str(locked["chat_session_id"]),
                runtime_run_id=runtime_run_id,
            )
            conn.commit()
            return result
        if lost_runtime_run_id:
            if str(locked.get("runtime_session_id") or "") != runtime_session_id:
                return {"deferred": True}
            eligible = _lost_runtime_run_binding(conn, turn=locked, run_id=lost_runtime_run_id)
            if eligible is None:
                # Keep a bound, newly observed failure eligible for the
                # existing background projection retry, without extending grace.
                if str(locked.get("runtime_run_id") or "") == lost_runtime_run_id:
                    execute(conn, """UPDATE chat_agent_turns
                        SET state='projection_failed',error_code='agent_chat_reconcile_failed'
                        WHERE turn_id=%s""", (turn_id,))
                    conn.commit()
                return {"deferred": True}
            binding, lost_reason = eligible
            attempt_id = str(binding.get("attempt_id") or "")
            execute(
                conn,
                """UPDATE agent_run_bindings SET state='failed',failed_at=COALESCE(failed_at,%s)
                     WHERE run_id=%s AND state='active'""",
                (_utc(), runtime_run_id),
            )
        _reconcile_failed_host_run(
            conn,
            runtime_run_id=runtime_run_id,
            attempt_id=attempt_id,
            terminal_status=terminal_status,
        )
        enhanced_answer = _turn_context(locked).get('answer_mode') == 'enhanced' and not discovery_only(_turn_context(locked))
        if enhanced_answer:
            projected = finalization.get("artifact_projection_json") or {}
            parts = projected.get("composable_response_parts") or {}
            answer_error = parts.get("answer_error_code")
            if qualified and parts.get("answer_outcome") == "execution_failed" and answer_error:
                # The qualified Host receipt still owns the failure notice.
                # The chat terminal separately reports whether an answer was delivered.
                terminal_status = "failed"
                safe_result.update(status=terminal_status, error_code=answer_error)
            publications = [projected.get("controlled_excerpt_publication")]
            publications += list(projected.get("composable_evidence_publications") or [])
            actually_reviewed = any(isinstance(pub, dict) and isinstance(pub.get("review"), dict)
                and pub["review"].get("reviewer_kind") == "isolated_same_route_semantic_review"
                and pub["review"].get("review_hash") and pub["review"].get("candidate_hash") for pub in publications)
            safe_result["answer_display"] = {"mode": "enhanced",
                "execution": "generated" if terminal_status == "success" else "cancelled" if terminal_status == "cancelled" else "incomplete",
                "verification": "performed" if actually_reviewed else "unknown" if terminal_status == "success" else "incomplete"}
        if safe_result.get("error_code") == "agent_chat_input_too_large":
            host = fetch_one(conn, "SELECT frozen_target_json FROM agent_host_runs WHERE runtime_run_id=%s", (runtime_run_id,))
            capacity = ((host or {}).get("frozen_target_json") or {}).get("model_capacity") or {}
            if type(capacity.get("S")) is int and capacity["S"] > 0:
                # The existing estimator charges half a character plus overhead;
                # this is a total-request estimate, never a new message limit.
                safe_result["input_capacity_chars"] = capacity["S"] * 2
        from app.services.runtime_limit_visibility import safe_build_visibility as build_visibility
        context = _turn_context(locked)
        visibility = build_visibility(status=terminal_status, error_target=safe_result,
            trace=lambda: dict(limit_hits=[*(context.get('runtime_limit_hits') or []),
                *(context.get('attachment_delivery_hits') or []),
                *((context.get('content_work_context') or {}).get('limit_hits') or [])]), run_id=runtime_run_id,
            frozen_ref=dict(run_id=runtime_run_id, turn_id=turn_id, path='agent_host_runs.frozen_target_json'))
        safe_result['runtime_limits'] = visibility
        safe_result.setdefault('answer_display', {'mode': 'ordinary'})['runtime_limits'] = visibility
        result_json = json.dumps(safe_result, ensure_ascii=False, separators=(",", ":"))
        # The compact terminal receipt controls whether the associated final
        # text is displayed. Persist it first so history has the same
        # tool-result -> final-text ordering as the UI safety contract.  Both
        # rows remain in this transaction, so this does not expose a partial
        # result if projection fails.
        _insert_message(
            conn,
            message_id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"chat-terminal:{runtime_run_id}")),
            session_id=str(locked["chat_session_id"]),
            role="assistant",
            content=result_json,
            message_type="tool_result",
            tool_call_id=f"default-agent:{locked['client_message_id']}",
            tool_name="default_agent",
            tool_result_json=result_json,
            runtime_session_id=runtime_session_id,
            runtime_ref_id=f"run:{runtime_run_id}:terminal",
            runtime_cursor_epoch=epoch,
        )
        final_message_id: str | None = None
        if qualified:
            artifact = dict(finalization.get("artifact_projection_json") or {})
            artifact['answer_display'] = safe_result.get('answer_display')
            if enhanced_answer:
                artifact["answer_mode"] = "enhanced"
                artifact["answer_display"] = safe_result.get("answer_display")
            final_message_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"chat-final:{runtime_run_id}"))
            _insert_message(
                conn,
                message_id=final_message_id,
                session_id=str(locked["chat_session_id"]),
                role="assistant",
                content=final_text,
                runtime_session_id=runtime_session_id,
                runtime_ref_id=f"run:{runtime_run_id}:final",
                runtime_cursor_epoch=epoch,
                runtime_event_seq=int(final_item.get("seq") or 0),
                artifact_json=json.dumps(artifact, ensure_ascii=False, separators=(",", ":")),
            )
        execute(
            conn,
            """UPDATE chat_agent_turns SET state='terminal',state_version=state_version+1,
                      last_cursor_epoch=%s,last_heartbeat_at=%s,error_code=%s,
                      terminal_at=%s,updated_at=%s WHERE turn_id=%s""",
            (
                epoch, _utc(), safe_result["error_code"], _utc(), _utc(), turn_id,
            ),
        )
        conn.commit()
    if lost_runtime_run_id:
        clear_runtime_run_deferred(runtime_run_id)
        logger.info("agent_runtime_run_lost run_id=%s turn_id=%s reason=%s", runtime_run_id, turn_id, lost_reason)
    from app.services.chat_artifact_service import validate_knowledge_grounding

    grounding = validate_knowledge_grounding(
        finalization.get("artifact_projection_json", {}).get("knowledge_grounding")
        if isinstance(finalization.get("artifact_projection_json"), dict)
        else None
    ) if qualified else None
    return {
        "status": terminal_status,
        "final_text": final_text,
        "safe_result": safe_result,
        "knowledge_grounding_message_id": final_message_id if grounding else None,
        "knowledge_grounding": grounding,
        "deduplicated": False,
    }


@runtime_reconcile_log_batch(logger)
def reconcile_session(
    *,
    chat_session_id: str,
    node: AgentRuntimeNodeClient | None = None,
    runtime_projection_only: bool = False,
) -> dict[str, int]:
    """Recover a session, or only project its already-bound Runtime runs.

    The background projection owner must not dispatch unbound sibling turns
    or take over Source QA work merely because they share a Chat session.
    Ordinary session recovery retains its accepted/prepare recovery path.
    """
    owned = node is None
    client = node or AgentRuntimeNodeClient()
    counts = {"dispatched": 0, "projected": 0, "running": 0, "failed": 0}
    try:
        with get_conn() as conn:
            turns = fetch_all(
                conn,
                """SELECT turn.* FROM chat_agent_turns turn
                    WHERE turn.chat_session_id=%s
                      AND (NOT %s OR (
                        turn.runtime_session_id IS NOT NULL
                        AND turn.runtime_run_id IS NOT NULL
                      ))
                      AND (
                        turn.state<>'terminal'
                        OR EXISTS (
                          SELECT 1 FROM agent_host_runs host
                           WHERE host.runtime_run_id=turn.runtime_run_id
                             AND host.state<>'terminal'
                        )
                      )
                     ORDER BY turn.created_at,turn.turn_id""",
                (chat_session_id, runtime_projection_only),
            )
        for turn in turns:
            from app.services.source_qa_service import is_source_turn, dispatch as dispatch_source_qa
            if is_source_turn(turn):
                dispatch_source_qa(str(turn["turn_id"]))
                continue
            try:
                if not turn.get("runtime_run_id"):
                    dispatched = dispatch_turn(turn_id=str(turn["turn_id"]), node=client)
                    lookup = dict(dispatched.get("node") or {})
                    counts["dispatched"] += 1
                else:
                    try:
                        with reconcile_lookup_logging():
                            lookup = client.lookup_run(str(turn["runtime_run_id"]))
                    except AgentRuntimeNodeError as exc:
                        if exc.code != "agent_runtime_node_not_found" or exc.status_code != 404 or not exc.reachable:
                            raise
                        result = project_terminal_turn(
                            turn_id=str(turn["turn_id"]), lookup={}, node=client,
                            lost_runtime_run_id=str(turn["runtime_run_id"]),
                        )
                        if not result.get("deferred"):
                            counts["projected"] += 1
                        else:
                            counts["failed"] += 1
                            log_runtime_run_deferred(logger, run_id=str(turn["runtime_run_id"]),
                                turn_id=str(turn["turn_id"]), error_code=exc.code, state="missing")
                        continue
                clear_runtime_run_deferred(str(turn.get("runtime_run_id") or ""))
                if lookup.get("engine_state") == "terminal":
                    project_terminal_turn(turn_id=str(turn["turn_id"]), lookup=lookup, node=client)
                    counts["projected"] += 1
                else:
                    with get_conn() as conn:
                        execute(
                            conn,
                            """UPDATE chat_agent_turns SET state=%s,last_heartbeat_at=%s,updated_at=%s
                                 WHERE turn_id=%s AND state<>'terminal'""",
                            (
                                "waiting" if lookup.get("engine_state") in {"waiting_authorization", "suspended_manual"} else "running",
                                _utc(), _utc(), turn["turn_id"],
                            ),
                        )
                        conn.commit()
                    counts["running"] += 1
            except Exception as exc:
                known_failure = isinstance(exc, AgentRuntimeNodeError) and exc.code in {
                    "agent_runtime_node_not_found", "agent_runtime_node_unreachable", "agent_runtime_node_server_error",
                }
                if known_failure:
                    log_runtime_run_deferred(logger, run_id=str(turn.get("runtime_run_id") or ""),
                        turn_id=turn.get("turn_id"), error_code=exc.code, state="projection_failed")
                else:
                    logger.exception(
                        "agent_chat_turn_projection_failed",
                        extra={
                            "turn_id": str(turn.get("turn_id") or ""),
                            "runtime_run_id": str(turn.get("runtime_run_id") or ""),
                        },
                    )
                counts["failed"] += 1
                with get_conn() as conn:
                    execute(
                        conn,
                        # Dispatch may fail before identity writeback, or may
                        # commit that identity before raising. Check the live
                        # row, not the stale pre-dispatch snapshot. Unbound
                        # ordinary turns have no legal failed/terminal state.
                        """UPDATE chat_agent_turns SET state='projection_failed',error_code='agent_chat_reconcile_failed',
                                  updated_at=CASE WHEN %s THEN updated_at ELSE %s END WHERE turn_id=%s AND state<>'terminal'
                                  AND runtime_session_id IS NOT NULL AND runtime_run_id IS NOT NULL""",
                        (known_failure, _utc(), turn["turn_id"]),
                    )
                    conn.commit()
        return counts
    finally:
        if owned:
            client.close()


def session_progress(
    conn,
    *,
    chat_session_id: str,
    is_admin: bool = False,
    node: AgentRuntimeNodeClient | None = None,
) -> dict[str, dict[str, Any]]:
    owned = node is None
    client = node or AgentRuntimeNodeClient()
    try:
        turns = fetch_all(
            conn,
            "SELECT * FROM chat_agent_turns WHERE chat_session_id=%s ORDER BY created_at,turn_id",
            (chat_session_id,),
        )
        result: dict[str, dict[str, Any]] = {}
        for turn in turns:
            from app.services.source_qa_service import is_source_turn, snapshot
            if is_source_turn(turn):
                qa = snapshot(str(turn["turn_id"]))
                result[f"default-agent:{turn['client_message_id']}"] = {
                    "runId": qa["run_id"], "status": qa["status"], "events": qa["events"], "sourceQa": qa}
                continue
            run_id = str(turn.get("runtime_run_id") or _turn_context(turn).get("runtime_run_id") or "")
            if not run_id:
                continue
            try:
                events = client.events(run_id, after_seq=0)
                lookup = client.lookup_run(run_id)
                status = (
                    "success" if lookup.get("terminal_outcome") == "succeeded"
                    else "cancelled" if lookup.get("terminal_outcome") in {"cancelled", "aborted"}
                    else "failed" if lookup.get("engine_state") == "terminal"
                    else "running"
                )
                mapped = progress_events(events)
            except Exception:
                mapped = []
                turn_state = str(turn.get("state") or "")
                if turn_state == "terminal":
                    terminal = fetch_one(
                        conn,
                        """SELECT tool_result_json,content FROM chat_messages
                             WHERE session_id=%s AND runtime_ref_id=%s""",
                        (chat_session_id, f"run:{run_id}:terminal"),
                    )
                    raw_terminal: Any = (
                        (terminal or {}).get("tool_result_json")
                        or (terminal or {}).get("content")
                        or {}
                    )
                    if isinstance(raw_terminal, str):
                        try:
                            raw_terminal = json.loads(raw_terminal)
                        except json.JSONDecodeError:
                            raw_terminal = {}
                    persisted_status = str(
                        raw_terminal.get("status") if isinstance(raw_terminal, dict) else ""
                    )
                    status = persisted_status if persisted_status in {
                        "success", "failed", "cancelled",
                    } else "failed"
                elif turn_state in {"projection_failed", "lifecycle_blocked"}:
                    status = "failed"
                else:
                    status = "running"
            try:
                from app.services.agent_runtime_chat_activity_service import project_pi_chat_activity

                activity = project_pi_chat_activity(
                    conn,
                    run_id=run_id,
                    run_status=status,
                    is_admin=is_admin,
                )
            except Exception:
                logger.exception("pi chat activity history projection failed run=%s", run_id)
                activity = None
            result[f"default-agent:{turn['client_message_id']}"] = {
                "runId": run_id,
                "status": status,
                "events": mapped,
                **({"activity": activity} if activity is not None else {}),
                "last_heartbeat_at": (
                    turn["last_heartbeat_at"].isoformat()
                    if hasattr(turn.get("last_heartbeat_at"), "isoformat")
                    else turn.get("last_heartbeat_at")
                ),
            }
        return result
    finally:
        if owned:
            client.close()


def cancel_turn(*, runtime_run_id: str, subject_user_id: str, node: AgentRuntimeNodeClient) -> dict[str, Any]:
    with get_conn() as conn:
        turn = fetch_one(
            conn,
            """SELECT turn.* FROM chat_agent_turns turn
                 JOIN chat_sessions session ON session.session_id=turn.chat_session_id
                WHERE (turn.runtime_run_id=%s OR (turn.dispatch_context_json ? 'source_qa' AND turn.dispatch_context_json->>'runtime_run_id'=%s)) AND session.user_id=%s""",
            (runtime_run_id, runtime_run_id, subject_user_id),
        )
    if turn is None:
        raise AgentChatAdapterError("agent_chat_turn_not_found", status_code=404)
    from app.services.source_qa_service import is_source_turn, cancel
    if is_source_turn(turn):
        return {**cancel(str(turn["turn_id"])), "run_id": runtime_run_id}
    response = node.cancel_run(runtime_run_id)
    lookup = node.lookup_run(runtime_run_id)
    if lookup.get("engine_state") == "terminal":
        project_terminal_turn(turn_id=str(turn["turn_id"]), lookup=lookup, node=node)
    return {"ok": True, "run_id": runtime_run_id, **response, "engine_state": lookup.get("engine_state")}
