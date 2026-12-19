"""Durable, read-only Q&A on the normal Chat turn and worker infrastructure.

The mode owns text delivery, never an old semantic Review/CompletionReceipt.
Claim is committed before effects. An expired claimed turn is failed, never
reclaimed for another paid attempt with unknown consumption.
"""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
from datetime import datetime, timezone, timedelta
import json
import re
import time
import uuid

from app.core.database import get_conn, fetch_one, fetch_all, execute, loads_json
from app.services.document_ocr_quality import EXCLUDED_PAGES, UNRELIABLE, source_replacement_notice, unreliable_pages
from app.services.source_qa_contract import (VERSION, LEGACY_VERSION, EVIDENCE_POLICY, PARENT_SIBLING_POLICY,
    PARENT_SIBLING_POLICY_V2, PARENT_SIBLING_POLICY_V3, PARENT_SIBLING_POLICIES, SECTION_CONTEXT_POLICY,
    TABLE_GROUP_POLICY, WHOLE_DOCUMENT_POLICY, WHOLE_DOCUMENT_POLICIES, WHOLE_DOCUMENT_MAX_TARGETS, TOTAL_CAPACITY_POLICY,
    ANSWER_FIDELITY_POLICY, ANSWER_FIDELITY_POLICIES, UNIT_AWARE_ANSWER_FIDELITY_POLICY,
    CAPTION_NAVIGATION_POLICY, SUPPORTED_EVIDENCE_POLICIES, FIGURE_TEXT_POLICY,
    SUPPLEMENT_INPUT_POLICY, SUPPLEMENT_INPUT_POLICIES,
    generation_system, partition_generation_system, digest, object_value, freeze, validate_frozen, parse_answer,
    name_citation_violations, annotate_name_violations, display_result)
from app.services.source_qa_retrieval_policy import (VERSION as RETRIEVAL_POLICY,
    SUPPORTED_VERSIONS as RETRIEVAL_POLICIES, RELEVANCE_VERSIONS, admit_objects, lookup_capacity,
    retrieval_query, query_key, CROSS_DOCUMENT_READ_POLICY)

from app.services.source_qa_failure import failure_notice
from app.services.source_qa_progress import append_event, events_for_state, source_summary

def now():
    return datetime.now(timezone.utc)


def is_source_turn(turn):
    return "source_qa" in object_value(turn.get("dispatch_context_json"))


def previous_source_identity(conn, *, session_id, actor):
    # Acceptance is before the current user message is inserted. The latest
    # user message owns the boundary, even when it was accepted on another path.
    row = fetch_one(conn, """SELECT t.dispatch_context_json->'source_qa' AS frozen
        FROM chat_messages m LEFT JOIN chat_agent_turns t
          ON t.user_message_id=m.message_id AND t.chat_session_id=m.session_id
        WHERE m.session_id=%s AND m.role='user'
        ORDER BY m.seq DESC LIMIT 1""", (session_id,))
    previous = object_value((row or {}).get("frozen"))
    if previous.get("actor_user_id") != actor or previous.get("chat_session_id") != session_id:
        return {}
    try:
        validate_frozen(previous)
    except ValueError:
        return {}
    context = previous["context"]
    requirement = context.get("delivery_requirement") or {}
    titles = {d["source_document_id"]: d["document_title"] for d in context.get("documents", [])}
    part_titles = {p["doc_id"]: p["title"] for p in (previous.get("source_partitions") or {}).get("parts", [])}
    return {**requirement, "source_identity_bindings": [
        {**binding, "document_title": titles.get(binding["doc_id"]),
         "part_title": part_titles.get(binding["doc_id"])}
        for binding in requirement.get("source_identity_bindings", [])]}


def _freeze_ocr_coverage(conn, *, actor, is_admin, question, scope, context):
    from app.services.agent_composable_delivery_service import _title
    from app.services.agent_controlled_excerpt_tool_service import _explicit_source_pages
    from app.services.library_access_service import resolve_readable_doc_ids

    documents = context.get("documents", [])
    targets = set((context.get("delivery_requirement") or {}).get("target_document_ids", []))
    selected = list(dict.fromkeys((scope or {}).get("doc_ids") or []))
    single_selection = selected[0] if len(selected) == 1 else None
    quoted_titles = {_title(title) for title in re.findall(r"《([^》]+)》", question)}
    single_page_source = len(documents) == 1 and bool(_explicit_source_pages(question))
    filenames = {
        _title(name) for name in re.findall(
            r"(?<![\w.])([^\s《》\"'，。；：！？(),;:!?]+\.(?:pdf|docx?|md|txt|rtf|csv|tsv|xlsx?|html?))(?![a-z0-9_.])",
            question, flags=re.I)
    }

    def named(title):
        key = _title(title)
        return bool(key and (key in quoted_titles or key in filenames))

    runs = {d["parse_run_id"]: d for d in documents}
    coverage = []
    if runs:
        rows = fetch_all(conn, """SELECT parse_run_id,source_document_id,ocr_quality_json
            FROM document_parse_runs WHERE parse_run_id=ANY(%s) AND ocr_quality_json->>'outcome'='partial'""",
            (list(runs),))
        for row in rows:
            doc = runs[row["parse_run_id"]]
            doc_id, title = doc["source_document_id"], doc["document_title"]
            pages = unreliable_pages(loads_json(row["ocr_quality_json"], {}))
            if pages and doc_id == row["source_document_id"]:
                coverage.append(dict(doc_id=doc_id, title=title, pages=pages,
                    parse_run_id=doc["parse_run_id"], projection_id=doc["retrieval_projection_id"],
                    named=(doc_id in targets if targets else
                           doc_id == single_selection or named(title) or
                           single_page_source and not (quoted_titles or filenames))))

    unavailable_ids = resolve_readable_doc_ids(conn, user_id=actor, is_admin=is_admin,
        requested_doc_ids=selected or None, only_ocr_unavailable=True)
    if unavailable_ids:
        rows = fetch_all(conn, """SELECT d.doc_id,d.doc_title,f.original_name,r.parse_run_id,r.ocr_quality_json
            FROM kb_documents d JOIN files f ON f.file_id=d.source_file_id
            JOIN document_parse_runs r ON r.parse_run_id=d.latest_parse_run_id AND r.source_document_id=d.doc_id
            WHERE d.doc_id=ANY(%s) AND d.is_searchable IS FALSE
              AND r.source_file_sha256=f.file_sha256 AND r.ocr_quality_json->>'outcome'=%s
              AND (%s OR f.folder_id=ANY(%s))""",
            (unavailable_ids, UNRELIABLE, not (scope or {}).get("collection_ids"), (scope or {}).get("collection_ids") or []))
        served_titles = {_title(d["document_title"]) for d in documents}
        for row in rows:
            title = row["doc_title"] or row["original_name"]
            if (row["doc_id"] in targets if targets else
                    row["doc_id"] == single_selection or
                    _title(title) not in served_titles and (named(title) or named(row["original_name"]))):
                coverage.append(dict(doc_id=row["doc_id"], title=title, parse_run_id=row["parse_run_id"],
                    pages=unreliable_pages(loads_json(row["ocr_quality_json"], {})), named=True, unavailable=True))
    return coverage


def _ocr_coverage(frozen, sources, source_ids):
    coverage = (frozen.get("context") or {}).get("ocr_coverage") or []
    if not coverage:
        return []
    used = {(sources[key].get("doc_id"), sources[key].get("parse_run_id"), sources[key].get("projection_id"))
            for key in source_ids if key in sources}
    return [item for item in coverage if item["pages"] and
            (item["named"] or (item["doc_id"], item["parse_run_id"], item.get("projection_id")) in used)]


def _ocr_answer_notice(frozen, coverage):
    if not coverage:
        return ""
    from app.services.agent_controlled_excerpt_tool_service import _explicit_source_pages

    requested = set(_explicit_source_pages(frozen["question"]))
    exhaustive = re.search(r"列全|全部|所有|完整|全文|逐页|逐项|逐条|一项不漏", frozen["question"])
    lines = []
    for item in coverage:
        title = item["title"]
        pages = "、".join(map(str, item["pages"]))
        lines.append(source_replacement_notice(title, item["pages"]))
        missing = requested.intersection(item["pages"])
        if missing:
            lines.append(f"《{title}》第 {'、'.join(map(str, sorted(missing)))} 页所问内容尚未核实。")
        elif exhaustive and not item.get("unavailable"):
            lines.append(f"《{title}》只能根据可核实的内容作答，第 {pages} 页涉及的条目尚未核实，无法确认已列全。")
    return "\n\n" + "\n".join(lines)


def _label_source_notices(traces):
    return list(dict.fromkeys(notice for trace in traces for key in ('ocr_notices', 'product_notices')
        for notice in trace.get('package_source', {}).get(key, [])))


def accept_context(conn, *, session, actor, is_admin, question, scope):
    started = time.monotonic()
    from app.core.config import get_settings
    from app.services.agent_controlled_excerpt_contract_service import build_composable_qfo_contract
    identity_policy = {}
    if getattr(get_settings(), "source_qa_field_identity_enabled", False):
        from app.services.agent_composable_delivery_service import source_qa_antecedent_requested
        from app.services.source_qa_identity_service import POLICY
        identity_policy["source_identity_policy"] = POLICY
        if source_qa_antecedent_requested(question):
            identity_policy["previous_source_identity"] = previous_source_identity(
                conn, session_id=session["session_id"], actor=actor)
    contract = build_composable_qfo_contract(conn, chat_session_id=session["session_id"],
        actor_user_id=actor, is_admin=is_admin, kb_scope=scope, user_request=question,
        selected_source_classes=True, **identity_policy)
    context = (contract or {}).get("document_context", {})
    if not contract and "previous_source_identity" in identity_policy:
        # A revoked or unavailable antecedent cannot fall through to package
        # search or let historical assistant prose supply a new answer.
        from app.services.agent_composable_delivery_service import freeze_delivery_requirement
        from app.services.source_qa_identity_evidence import LiveEvidence
        from app.services.source_qa_identity_service import Resolver
        context["delivery_requirement"] = freeze_delivery_requirement(
            question, [], source_identity_resolver=Resolver([], LiveEvidence(conn, [])),
            previous_source_identity=identity_policy["previous_source_identity"])
    # This new mode explicitly freezes existing exact continuation semantics.
    from app.services.document_source_continuation_service import VERSION as CONTINUATION_VERSION
    from app.services.document_source_quote_publication_service import controlled_scope_documents
    members = controlled_scope_documents(context) if context.get("documents") else []
    context["documents"] = [{**d, "source_continuation_policy": CONTINUATION_VERSION}
        for d in members]
    if coverage := _freeze_ocr_coverage(conn, actor=actor, is_admin=is_admin, question=question, scope=scope, context=context):
        context["ocr_coverage"] = coverage
    history = fetch_all(conn, """SELECT role,content FROM chat_messages
        WHERE session_id=%s AND message_type='text' AND role IN ('user','assistant')
        ORDER BY seq DESC LIMIT 4""", (session["session_id"],))
    history.reverse()
    # Capacity boundary, never use prior assistant text as source authority.
    # The host evidence notice is not part of the answer; a model shown it copies it.
    from app.services.source_qa_contract import strip_recognition_notice
    history = [{"role": h["role"], "content": (strip_recognition_notice(h["content"]) if h["role"] == "assistant"
                else h["content"])[:2000]} for h in history]
    from app.services.label_qa_source_service import freeze_source
    from app.services.source_qa_partitions import freeze_parts, resolve_document_table
    partitions = None
    if identity_policy:
        targets = (context.get("delivery_requirement") or {}).get("target_document_ids") or []
        labels = {}
        if len(targets) > 1:
            rows = fetch_all(conn, "SELECT doc_id,version_label FROM kb_documents WHERE doc_id=ANY(%s)", (targets,))
            labels = {row["doc_id"]: row["version_label"] for row in rows}
        partitions = freeze_parts(context, version_labels=labels, question=question,
                                  resolve_table=lambda doc, selector: resolve_document_table(conn, doc, selector))
    package_source = None if partitions else freeze_source(actor_user_id=actor, scope=scope, context=context)
    if identity_policy:
        context["source_qa_acceptance_ms"] = round((time.monotonic() - started) * 1000, 3)
    return freeze(question=question, actor=actor, session_id=session["session_id"],
        context=context, history=history, scope=scope,
        package_source=package_source,
        cross_document_read=True, answer_fidelity_policy=UNIT_AWARE_ANSWER_FIDELITY_POLICY,
        target_delivery=bool(identity_policy),
        **({"source_partitions": partitions} if partitions is not None else {}))


def load_turn(turn_id, *, conn=None):
    with (nullcontext(conn) if conn is not None else get_conn()) as connection:
        turn = fetch_one(connection, "SELECT * FROM chat_agent_turns WHERE turn_id=%s", (turn_id,))
    if turn is None or not is_source_turn(turn):
        raise ValueError("source_qa_turn_missing")
    frozen = object_value(turn["dispatch_context_json"])["source_qa"]
    validate_frozen(frozen)
    return turn, frozen


async def enqueue(turn_id):
    from arq import create_pool
    from app.services.sandbox_arq_utils import get_arq_redis_settings
    pool = await create_pool(get_arq_redis_settings())
    try:
        await pool.enqueue_job("run_source_qa_job", turn_id, _job_id="source-qa:" + turn_id)
    finally:
        await pool.aclose()


async def reconcile_source_qa_turns(ctx):
    with get_conn() as conn:
        rows = fetch_all(conn, """SELECT turn_id FROM chat_agent_turns
            WHERE state IN ('accepted','running') AND dispatch_context_json ? 'source_qa'
            ORDER BY created_at LIMIT 20""")
    for row in rows:
        await asyncio.to_thread(dispatch, row["turn_id"])
    return {"checked": len(rows)}


def dispatch(turn_id):
    turn, frozen = load_turn(turn_id)
    if turn["state"] == "accepted":
        created = turn["created_at"]
        if isinstance(created, str):
            created = datetime.fromisoformat(created)
        if (now() - created).total_seconds() >= frozen["deadline_seconds"]:
            finish(turn_id, None, None, error="source_qa_queue_expired")
        else:
            asyncio.run(enqueue(turn_id))
    elif turn["state"] == "running":
        state = object_value(turn["dispatch_context_json"]).get("source_qa_execution", {})
        if float(state.get("deadline_epoch") or 0) < time.time():
            finish(turn_id, state.get("token"), None, error="source_qa_worker_expired_consumption_unknown")
    return snapshot(turn_id)


def snapshot(turn_id):
    turn, frozen = load_turn(turn_id)
    state = object_value(turn["dispatch_context_json"]).get("source_qa_execution", {})
    result = state.get("result", {})
    status = result.get("status", "running")
    return {"status": status, "stage": state.get("stage", "retrieving"),
        "run_id": turn.get("runtime_run_id") or object_value(turn["dispatch_context_json"])["runtime_run_id"],
        "final_text": result.get("body", ""), "message_id": result.get("message_id"),
        "mode": "source_qa", "semantic_review": "not_performed", "terminal": turn["state"] == "terminal",
        "events": events_for_state(state, terminal=turn["state"] == "terminal"),
        "sourceQa": display_result(version=frozen["version"], turn_id=turn_id,
            result=result, sources=state.get("sources", {}), stage=state.get("stage"),
            terminal=turn["state"] == "terminal", question=frozen["question"], scope=frozen["scope"],
            traces=state.get("traces", []), frozen=frozen)}



async def stream_turn(turn_id, client_message_id, request):
    from app.llm.data_stream_format import (format_tool_call, format_tool_result,
        format_text_delta, format_finish, format_run_progress, format_keepalive, format_data_part)
    tool_id = "default-agent:" + client_message_id
    yield format_tool_call(tool_id, "default_agent", {"mode": "source_qa", "semantic_review": "not_performed"})
    await asyncio.to_thread(dispatch, turn_id)
    previous_seq = 0
    while not await request.is_disconnected():
        state = await asyncio.to_thread(snapshot, turn_id)
        pending = [event for event in state["events"] if event["seq"] > previous_seq]
        if pending:
            yield format_run_progress(tool_id, state["run_id"], pending)
            previous_seq = pending[-1]["seq"]
        if state["terminal"]:
            yield format_tool_result(tool_id, json.dumps(state, ensure_ascii=False))
            yield format_text_delta(state["final_text"])
            yield format_finish("stop" if state["status"] == "success" else "error")
            return
        await asyncio.to_thread(dispatch, turn_id)
        yield format_keepalive()
        await asyncio.sleep(0.5)


def checkpoint(turn_id, token, *, audit_only=False, progress=None, **values):
    with get_conn() as conn:
        execute(conn, "SET LOCAL statement_timeout='1000ms'")
        turn = fetch_one(conn, "SELECT * FROM chat_agent_turns WHERE turn_id=%s FOR UPDATE", (turn_id,))
        context = object_value(turn["dispatch_context_json"])
        validate_frozen(context["source_qa"])
        state = context["source_qa_execution"]
        if turn["state"] != "running" or state["token"] != token or (not audit_only and (state.get("cancelled") or time.time() >= state["deadline_epoch"])):
            raise ValueError("source_qa_cancelled_or_expired")
        if values or progress:
            state.update(values)
            if progress:
                append_event(state, **progress)
            execute(conn, "UPDATE chat_agent_turns SET dispatch_context_json=%s::jsonb,last_heartbeat_at=%s,updated_at=%s WHERE turn_id=%s",
                (json.dumps(context, ensure_ascii=False), now(), now(), turn_id))
        conn.commit()
        return state


def cancel(turn_id):
    with get_conn() as conn:
        turn = fetch_one(conn, "SELECT * FROM chat_agent_turns WHERE turn_id=%s FOR UPDATE", (turn_id,))
        context = object_value(turn["dispatch_context_json"])
        state = context.setdefault("source_qa_execution", {})
        if turn["state"] != "terminal":
            state["cancelled"] = True
            execute(conn, "UPDATE chat_agent_turns SET dispatch_context_json=%s::jsonb WHERE turn_id=%s",
                (json.dumps(context), turn_id))
            conn.commit()
    return {"ok": True, "cancel_requested": True}


def prepare_tables(conn, *, frozen, doc, auth, verified, budget, deadline, check_execution, previously_read=(), reserve_read_actions=0):
    """Expand only verified retrieved table identities, within the shared budget."""
    from app.services.document_table_result_service import read_table
    from app.services.document_source_reading_service import DocumentSourceReadingError
    units, states, handled = [], [], set()
    seen = set()
    unsupported = {"table_result_table_missing", "table_result_members_incomplete",
        "table_result_complex_header", "table_result_matrix_unsupported",
        "table_result_cell_binding_invalid", "table_result_projection_members_incomplete",
        "table_result_projection_scope_invalid"}
    for seed in verified:
        table_id = (seed.get("structural_ref") or {}).get("table_id")
        if seed.get("source_type") != "table_row" or not table_id or table_id in seen:
            continue
        seen.add(table_id)
        check_execution()
        identity = {"document_id": doc["source_document_id"], "table_id": table_id,
            "parse_run_id": seed["parse_run_id"], "projection_id": seed["projection_id"]}
        try:
            plan, opened = read_table(conn,
                invocation={"deadline_at": now() + timedelta(seconds=max(0, deadline-time.monotonic()))},
                context=doc, auth=auth, seed=seed, selection=None, budget=budget,
                binding_id=frozen["chat_session_id"], check_execution=check_execution, allow_partial=True,
                previously_read=previously_read, reserve_read_actions=reserve_read_actions)
        except DocumentSourceReadingError as exc:
            if str(exc) not in unsupported:
                raise
            states.append({**identity, "kind": "table", "complete": False,
                "reason": str(exc), "scope": "结构不足；检索命中不代表完整表格"})
            continue
        handled.add(table_id)
        units.extend(opened)
        states.append({**identity, "kind": "table", "complete": plan["complete"],
            "expected_rows": len(plan["row_ids"]), "delivered_rows": len(opened),
            "delivered_chunk_ids": plan["delivered_chunk_ids"],
            "reason": plan.get("incomplete_reason"), "scope": "仅该同版表格，不代表全文"})
    remaining = [v for v in verified if (v.get("structural_ref") or {}).get("table_id") not in handled]
    return units, states, remaining


def prepare_table_groups(conn, *, frozen, documents, auth, units, budget, check_execution, previously_read=()):
    """Complete each delivered table row's small table (continuation parts included)."""
    from app.services.document_table_result_service import read_table_group
    from app.services.document_source_reading_service import DocumentSourceReadingError
    opened, states, seen = [], [], set()
    for doc in documents:
        for seed in [u for u in units if u.get("doc_id") == doc["source_document_id"] and u.get("source_type") == "table_row"]:
            table_id = (seed.get("structural_ref") or {}).get("table_id")
            if (doc["source_document_id"], table_id) in seen or not budget.remaining_bytes:
                continue
            check_execution()
            try:
                rows, state = read_table_group(conn, context=doc, auth=auth, seed=seed, budget=budget,
                    binding_id=frozen["chat_session_id"], check_execution=check_execution,
                    previously_read=[*previously_read, *units, *opened])
            except DocumentSourceReadingError as exc:
                states.append({"kind": "table_group", "document_id": doc["source_document_id"], "table_ids": [table_id],
                    "complete": False, "reason": str(exc), "scope": "结构不足；检索命中不代表完整表格"})
                seen.add((doc["source_document_id"], table_id))
                continue
            opened.extend(rows)
            states.append(state)
            seen.update((doc["source_document_id"], t) for t in state["table_ids"])
    return opened, states


def in_table_order(units, group_units, group_states):
    """Each read table group becomes one contiguous block in source order, placed
    where its first row was delivered; retrieval rank no longer splits it."""
    by_chunk = {u["chunk_id"]: u for u in [*units, *group_units]}
    order = {}
    for state in group_states:
        chunk_ids = [c for c in state.get("ordered_chunk_ids") or [] if c in by_chunk]
        for chunk_id in chunk_ids:
            order[chunk_id] = chunk_ids
    result, placed = [], set()
    for unit in [*units, *group_units]:
        block = order.get(unit["chunk_id"], [unit["chunk_id"]])
        for chunk_id in block:
            if chunk_id not in placed:
                placed.add(chunk_id)
                result.append(by_chunk[chunk_id])
    return result


def retrieve(frozen, query, budget, deadline, check_execution, previously_read=(), progress=None, *, supplement=False):
    # Preserve the patient reader's independent budget and trace contract.
    if frozen.get("patient_record_context"):
        from app.services.patient_record_sourceqa_reading import retrieve as patient_retrieve
        return patient_retrieve(frozen, query, budget, deadline, check_execution, previously_read, progress, supplement=supplement)
    # A phase budget is smaller than the turn budget, never additional credit.
    # Every reader (including optional expansion) sees the same phase ceiling.
    # Charge consumed actions/bytes even when a reader raises or is cancelled.
    from dataclasses import replace
    current = frozen.get("retrieval_policy") == RETRIEVAL_POLICY
    phase = budget
    reserve_bytes = 4096 if current and not supplement else 0
    if current and not supplement:
        phase = replace(budget,
            max_actions=max(budget.action_count, budget.max_actions - 1),
            max_total_bytes=max(budget.consumed_bytes, budget.max_total_bytes - 4096))
    if any(u.get('source_type') == 'label_package' for u in previously_read):
        previously_read = [u for u in previously_read if u.get('source_type') != 'label_package']
    try:
        units, trace = _retrieve(frozen, query, phase, deadline, check_execution,
                                previously_read, progress, supplement=supplement,
                                whole_read_max_bytes=(max(frozen["max_read_bytes"],
                                    frozen.get("whole_document_max_bytes") or 0) - reserve_bytes)
                                    if _whole_target_set(frozen) else None)
    finally:
        if phase is not budget:
            budget.action_count = phase.action_count
            budget.consumed_bytes = phase.consumed_bytes
            budget.max_total_bytes = max(budget.max_total_bytes, phase.max_total_bytes + reserve_bytes)
    if current:
        trace["reading_phase"] = "supplement" if supplement else "initial"
        trace["phase_budget"] = vars(phase).copy()
        trace["budget"] = vars(budget).copy()
    return units, trace


def _figure_text_context(frozen, doc):
    # Do not rewrite frozen contexts or historical request hash preimages.
    part = next((p for p in (frozen.get("source_partitions") or {}).get("parts", ())
                 if p.get("selection_only") and p["doc_id"] == doc["source_document_id"]), None)
    if part:
        doc = {**doc, "require_complete_source_excerpt": True}
        if part.get("complete_context"):
            doc["require_complete_source_excerpt_context"] = True
    if frozen.get("figure_text_policy") == FIGURE_TEXT_POLICY:
        return {**doc, "figure_text_policy": FIGURE_TEXT_POLICY}
    return {k: v for k, v in doc.items() if k != "figure_text_policy"} if "figure_text_policy" in doc else doc


WHOLE_DOCUMENT_MAX_UNITS = 600
WHOLE_DOCUMENT_INPUT_RESERVE = 12000
# The transport rejects estimates above qwen3.8-27b's 100K input tokens (the
# estimate already carries ~15% margin over measured usage); keep the whole
# read under 85K so a supplement and feedback still fit. Output is separate.
WHOLE_DOCUMENT_MAX_INPUT_TOKENS = 85000
WHOLE_DOCUMENT_TRANSPORT_TOKENS = 98000  # below the transport's 100K input guard


def whole_document_fits(frozen, units, document_count, *, decision=None, traces=()) -> bool:
    """A whole read is used only if the model input it becomes leaves room for
    the rest of the turn (another document's share, a supplement, feedback),
    in bytes and in the transport's token estimate (English-heavy text costs
    far more tokens per byte than Chinese)."""
    from app.services.material_blocks.run_budget import estimate_tokens
    sources = {}
    admit_units(frozen, sources, units)
    messages, input_bytes = generation_messages(frozen, sources, traces, None, True)
    # This is only a staged whole-read fit check, not an allowance for the
    # ordinary path. New turns acquire that allowance after complete delivery.
    ceiling = (max(frozen["max_input_bytes"], frozen.get("whole_document_max_input_bytes") or 0)
        if _whole_target_set(frozen) else input_limit(frozen))
    byte_limit = ceiling // document_count - WHOLE_DOCUMENT_INPUT_RESERVE
    token_limit = WHOLE_DOCUMENT_MAX_INPUT_TOKENS // document_count
    tokens = estimate_tokens({"messages": messages})
    if decision is not None:
        decision.update(model_input_bytes=input_bytes, model_input_tokens=tokens,
            model_input_bytes_before_history_trim=input_bytes, model_input_tokens_before_history_trim=tokens,
            history_bytes=len(json.dumps(frozen['history'], ensure_ascii=False).encode()),
            history_tokens=estimate_tokens(frozen['history']),
            system_bytes=len(messages[0]['content'].encode()) if messages else 0,
            system_tokens=estimate_tokens(messages[0]['content']) if messages else 0,
            history_trimmed=False, model_input_byte_limit=byte_limit, model_input_token_limit=token_limit)
    if input_bytes <= byte_limit and tokens <= token_limit:
        return True
    if frozen.get('whole_document_policy') == WHOLE_DOCUMENT_POLICY and frozen['history']:
        messages, input_bytes = generation_messages({**frozen, 'history': []}, sources, traces, None, True)
        tokens = estimate_tokens({'messages': messages})
        if decision is not None:
            decision.update(history_trimmed=True, model_input_bytes=input_bytes, model_input_tokens=tokens)
    return input_bytes <= byte_limit and tokens <= token_limit


def over_input(frozen, messages, input_bytes, traces=()) -> bool:
    """Beyond the model input ceiling: bytes, and for the enlarged whole-document
    ceiling also the transport's token estimate (its hard limit is 100K)."""
    if input_bytes > input_limit(frozen, traces):
        return True
    if input_limit(frozen, traces) > frozen["max_input_bytes"]:
        from app.services.material_blocks.run_budget import estimate_tokens
        return estimate_tokens({"messages": messages}) > WHOLE_DOCUMENT_TRANSPORT_TOKENS
    return False


def input_limit(frozen, traces=()) -> int:
    """Model input ceiling: the frozen whole-document ceiling for a targeted turn."""
    from app.services.source_qa_target_delivery import enabled
    target_budget = enabled(frozen) and any(not d.get("explicit_pages") for t in traces
                                             for d in t.get("target_delivery", []))
    if (whole_document_scope(frozen, traces) or target_budget) and frozen.get("whole_document_max_input_bytes"):
        return max(frozen["max_input_bytes"], frozen["whole_document_max_input_bytes"])
    return frozen["max_input_bytes"]


def _whole_target_set(frozen) -> set[str]:
    """Only explicit, authorized targets can authorize a new whole-read probe."""
    if (frozen.get("whole_document_scope_policy") != TOTAL_CAPACITY_POLICY
            or frozen.get("whole_document_policy") != WHOLE_DOCUMENT_POLICY):
        return set()
    context = frozen.get("context") or {}
    targets = set((context.get("delivery_requirement") or {}).get("target_document_ids") or [])
    if partition := frozen.get("source_partitions"):
        targets = {part["doc_id"] for part in partition["parts"]}
    available = {d.get("source_document_id") for d in context.get("documents") or []}
    return targets if targets <= available else set()


def whole_document_scope(frozen, traces=()) -> bool:
    """New turns earn whole-read budgets from an actual complete-set receipt.

    Old frozen turns keep their original at-most-two-documents allowance.
    Neither eligibility nor a rejected probe raises an ordinary turn's limits.
    """
    if frozen.get("whole_document_policy") not in WHOLE_DOCUMENT_POLICIES:
        return False
    if frozen.get("whole_document_scope_policy") == TOTAL_CAPACITY_POLICY:
        targets = _whole_target_set(frozen)
        return bool(targets) and any(targets <= {
            d.get("document_id") for d in t.get("whole_document") or []
            if d.get("fallback_path") == "whole_document" and not d.get("rejection_reason")
        } for t in traces)
    context = frozen.get("context") or {}
    targets = (context.get("delivery_requirement") or {}).get("target_document_ids")
    documents = [d for d in context.get("documents") or [] if not targets or d.get("source_document_id") in targets]
    return 0 < len(documents) <= WHOLE_DOCUMENT_MAX_TARGETS


def _read_whole_targets(conn, *, frozen, documents, candidates, meta, auth, budget,
                        decisions, previously_read, allowed_types, query, check_execution,
                        max_total_bytes=None):
    """Stage the complete target set against one shared capacity, then charge
    one bounded read. A rejected set publishes nothing and keeps the ordinary
    query path's original action credit. ACL/version checks stay in the reader.
    """
    from app.services.document_source_reading_service import ReadingBudget, prepare_small_document_query_read
    if (not _whole_target_set(frozen) or previously_read
            or budget.action_count >= budget.max_actions or not budget.remaining_bytes):
        return None
    # Trial credit is private to the all-or-nothing read. It is never available
    # to ranked fragments, sibling reads or supplements after a rejection.
    whole_limit = (max_total_bytes if max_total_bytes is not None else
        max(frozen["max_read_bytes"], frozen.get("whole_document_max_bytes") or 0))
    remaining = max(0, whole_limit - budget.consumed_bytes)
    units, reads, source_bytes, unit_count = [], [], 0, 0
    for doc, decision in zip(documents, decisions):
        check_execution()
        staged = ReadingBudget(max_total_bytes=remaining - source_bytes, max_actions=1)
        read = prepare_small_document_query_read(conn, question=query,
            candidates=[c for c in candidates if c.get('doc_id') == doc['source_document_id']],
            retrieval_meta=meta, context=doc, authorization_context=auth, budget=staged,
            accepted_retrieval_statuses={'complete', 'degraded'}, supported_source_types=allowed_types,
            max_units=WHOLE_DOCUMENT_MAX_UNITS - unit_count, max_bytes=staged.max_total_bytes,
            source_accounting=True, decision=decision)
        unit_count += max(decision.get('unit_count') or 0, len(read['citeable_units']) if read else 0)
        if read is None:
            # Every target falls back if the set cannot be delivered together.
            reason = decision.get('rejection_reason') or 'unit_count_exceeded'
            for item in decisions:
                item.update(attempted=True, rejection_reason=reason,
                    fallback_path='target_sections_existing_query_read', delivered_unit_count=0)
            return None
        source_bytes += staged.consumed_bytes
        units.extend(read['citeable_units'])
        reads.append({k: v for k, v in read.items() if k not in {'citeable_units', 'navigation_contexts'}})
    fit = {}
    if not whole_document_fits(frozen, units, 1, decision=fit, traces=[{'reads': reads}]):
        for decision in decisions:
            decision.update(fit, attempted=True, rejection_reason='model_input_exceeded',
                fallback_path='target_sections_existing_query_read', delivered_unit_count=0)
        return None
    check_execution()
    budget.max_total_bytes = whole_limit
    budget.begin()
    budget.consume(source_bytes, per_call_remaining=budget.remaining_bytes)
    for decision in decisions:
        decision.update(fit, fallback_path='whole_document', rejection_reason=None)
        decision['unsupported_units'] = [{k: v for k, v in u.items() if k != 'text'}
            for u in decision['unsupported_units']]
    return units, reads


def _retrieve(frozen, query, budget, deadline, check_execution, previously_read=(), progress=None,
              *, whole_read_max_bytes=None, supplement=False):
    from app.services.agent_controlled_excerpt_tool_service import _controlled_retrieval_kwargs
    from app.services.document_dual_layer_rag_service import retrieve_dual_layer_candidates
    from app.services.document_retrieval_gateway import AuthorizationContext
    from app.services.source_qa_target_delivery import enabled, plan
    from app.services.document_source_reading_service import (
        revalidate_query_candidates_before_model, prepare_query_read, prepare_small_document_query_read,
        read_bound_parent_siblings)
    progress = progress or (lambda **event: None)
    read_started = time.monotonic()
    check_execution()
    context = frozen["context"]
    documents = [_figure_text_context(frozen, d) for d in context.get("documents", [])]
    allowed_types = {"paragraph", "heading", "table_row"}
    if frozen.get("figure_text_policy") == FIGURE_TEXT_POLICY:
        allowed_types.add("figure_text")
    requirement = context.get("delivery_requirement", {})
    targets = requirement.get("target_document_ids")
    if partition := frozen.get("source_partitions"):
        targets = {part["doc_id"] for part in partition["parts"]}
        documents = [d for d in documents if d["source_document_id"] in targets]
    elif targets:
        documents = [d for d in documents if d["source_document_id"] in targets]
    decisions = []
    if frozen.get('whole_document_policy') == WHOLE_DOCUMENT_POLICY:
        for doc in documents:
            reason = ('scope_too_wide' if not (whole_document_scope(frozen) or _whole_target_set(frozen)) else
                      'already_read' if any(u.get('doc_id') == doc['source_document_id'] for u in previously_read)
                      else 'no_admitted_candidate')
            decisions.append(dict(document_id=doc['source_document_id'], attempted=False,
                unit_count=None, source_bytes=None, expanded_bytes=None, delivered_bytes=0,
                model_input_bytes=None, model_input_tokens=None, history_bytes=None, system_bytes=None,
                history_trimmed=False, rejection_reason='not_attempted:' + reason,
                fallback_path='existing_query_read', delivered_unit_count=0,
                unsupported_unit_count=None, unsupported_units=[]))
    if not documents:
        return [], {"status": "no_authorized_sources"}
    auth = AuthorizationContext(kind="user_chat", actor_user_id=frozen["actor_user_id"], session_id=frozen["chat_session_id"])
    with get_conn() as raw_conn:
        from app.services.document_retrieval_gateway import _DeadlineBudget, _deadline_connection
        read_deadline = _DeadlineBudget(deadline)
        conn = _deadline_connection(raw_conn, read_deadline)
        from app.services.agent_controlled_excerpt_tool_service import _explicit_source_pages
        pages = _explicit_source_pages(frozen["question"])
        if pages and len(documents) == 1:
            from app.services.document_source_reading_service import read_exact_source_pages
            progress(stage="reading", label="按指定位置读取资料")
            read = read_exact_source_pages(conn, context=documents[0], authorization_context=auth,
                pages=pages, budget=budget, check_execution=check_execution, query=query)
            progress(label="指定位置读取完成", detail=source_summary(read["citeable_units"]), elapsed_ms=(time.monotonic()-read_started)*1000)
            for decision in decisions:
                decision.update(rejection_reason='not_attempted:explicit_pages', fallback_path='exact_pages',
                    delivered_unit_count=len(read['citeable_units']))
            page_scope = {}
            if enabled(frozen) and _whole_target_set(frozen):
                doc = documents[0]
                page_scope["target_delivery"] = [{"document_id": doc["source_document_id"],
                    "document_title": doc["document_title"], "required": [], "sections": [], "explicit_pages": True}]
            return read["citeable_units"], {"reads": [{k:v for k,v in read.items() if k != "citeable_units"}],
                **({'whole_document': decisions} if decisions else {}),
                **page_scope, "retrieval": {"status": "exact_location_no_embedding"}, "budget": vars(budget).copy()}
        if enabled(frozen) and _whole_target_set(frozen):
            def check_target_read():
                read_deadline.check("target_delivery")
                check_execution()

            progress(stage="reading", label="读取已认准的资料")
            units, trace = plan(conn, frozen=frozen, documents=documents, auth=auth, query=query,
                budget=budget, source_limit=whole_read_max_bytes or budget.max_total_bytes,
                check=check_target_read, allowed=allowed_types, previously_read=previously_read,
                max_units=WHOLE_DOCUMENT_MAX_UNITS, max_tokens=WHOLE_DOCUMENT_MAX_INPUT_TOKENS,
                byte_reserve=WHOLE_DOCUMENT_INPUT_RESERVE)
            progress(label="资料读取完成", detail=source_summary(units))
            return units, {**trace, "retrieval": {"status": "exact_target_projection"}, "budget": vars(budget).copy()}
        cross_document_read = (frozen.get("cross_document_read_policy") == CROSS_DOCUMENT_READ_POLICY
            and len(documents) > 1 and not supplement and not targets and not requirement.get("source_references"))
        kwargs, policy = _controlled_retrieval_kwargs(query, context, deadline_monotonic=deadline)
        candidates, meta = retrieve_dual_layer_candidates(conn, query=query,
            scope={"ordinary_kb_doc_ids": [d["source_document_id"] for d in documents]},
            authorization_context=auth, rank_only_fusion=policy.get("strategy") == "existing_kb",
            **({"allow_figure_text": True} if frozen.get("figure_text_policy") == FIGURE_TEXT_POLICY else {}),
            ranking_execution=frozen.get("ranking_execution"),
            scoring_execution=frozen.get("scoring_execution"),
            cross_document_read=cross_document_read,
            **({"preserve_query_reserves": True} if frozen.get("evidence_policy") == EVIDENCE_POLICY else {}),
            **({"prioritize_query_terms": True} if frozen.get("evidence_policy") in SUPPORTED_EVIDENCE_POLICIES else {}),
            **({"ranking_policy": frozen["retrieval_policy"]} if frozen.get("retrieval_policy") in RETRIEVAL_POLICIES else {}),
            **({"named_doc_ids": tuple(targets)} if targets else {}), **kwargs)
        if meta.get("retrieval_status") not in {"complete", "degraded"}:
            raise ValueError("source_qa_retrieval_unavailable")
        progress(label="检索完成", detail=f"取得 {len(candidates)} 个候选定位；尚不等于已读来源。", elapsed_ms=(time.monotonic()-read_started)*1000)
        from app.services.source_qa_progress import retrieval_notice
        notice = retrieval_notice(meta)
        if notice:
            progress(label=notice["text"])
        if frozen.get("retrieval_policy") == RETRIEVAL_POLICY:
            # Supplement reads cannot spend their last action reopening evidence
            # already delivered. Match complete versioned unit identity, not text.
            known = {(u.get("doc_id"), u.get("parse_run_id"), u.get("projection_id"),
                      u.get("chunk_id")) for u in previously_read}
            meta["already_read_candidate_ids"] = [c["candidate_id"] for c in candidates
                if (c.get("doc_id"), c.get("parse_run_id"), c.get("projection_id"), c.get("chunk_id")) in known]
            candidates = [c for c in candidates if c["candidate_id"] not in meta["already_read_candidate_ids"]]
        if frozen.get("figure_text_policy") != FIGURE_TEXT_POLICY:
            candidates = [c for c in candidates if c.get("source_type") != "figure_text"]
        if _whole_target_set(frozen):
            complete = _read_whole_targets(conn, frozen=frozen, documents=documents, candidates=candidates,
                meta=meta, auth=auth, budget=budget, decisions=decisions, previously_read=previously_read,
                allowed_types=allowed_types, query=query, check_execution=check_execution,
                max_total_bytes=whole_read_max_bytes)
            if complete is not None:
                units, reads = complete
                progress(label="资料全文读取完成", detail=f"已读取全部 {len(documents)} 份资料。" + source_summary(units))
                return units, {'retrieval': meta, 'reads': reads, 'whole_document': decisions,
                    'budget': vars(budget).copy()}
        groups = {d["source_document_id"]: [c for c in candidates if c.get("doc_id") == d["source_document_id"]] for d in documents}
        units, reads = [], []
        # Preserve the historical admission path for pre-policy requests.
        admitted = []
        for index in range(5):
            for doc in documents:
                items = groups[doc["source_document_id"]]
                if index < len(items) and len(admitted) < 5:
                    admitted.append(items[index])
        new_reading = frozen.get("retrieval_policy") in RETRIEVAL_POLICIES
        if new_reading:
            admitted = admit_objects(candidates, documents,
                rank_documents=frozen.get("evidence_policy") in SUPPORTED_EVIDENCE_POLICIES,
                ranking_basis=meta.get("ranking_basis") if frozen.get("retrieval_policy") in RELEVANCE_VERSIONS else None,
                selection_audit=meta.get("selection_audit"),
                cross_document_read=cross_document_read)
        if frozen.get("evidence_policy") in SUPPORTED_EVIDENCE_POLICIES:
            first_rank = {}
            for index, candidate in enumerate(admitted):
                first_rank.setdefault(candidate["doc_id"], index)
            documents = sorted(documents, key=lambda d: first_rank.get(d["source_document_id"], len(admitted)))
        meta["admitted_candidates"] = [{k: c.get(k) for k in (
            "candidate_id", "chunk_id", "doc_id", "parse_run_id", "projection_id",
            "source_type", "structural_ref", "retrieval_scores", "_rerank_score")} for c in admitted]
        expansion = None
        eager_table = True
        if frozen.get("evidence_policy") == EVIDENCE_POLICY:
            # An individual fact may need one row, not its entire table. Only
            # the existing bounded enumeration forms retain eager expansion;
            # all other questions can still request the normal explicit table read.
            from app.services.document_table_routing_service import enumeration
            eager_table = enumeration(frozen["question"]) is not None
        for doc in documents:
            if budget.action_count >= budget.max_actions or not budget.remaining_bytes:
                # The budget cut off explicit targets and documents retrieval
                # selected; in a wide scope, never-selected documents were not unread.
                selected = {c.get("doc_id") for c in admitted}
                for decision in decisions:
                    if not decision['attempted'] and (targets or decision['document_id'] in selected):
                        decision['rejection_reason'] = 'not_attempted:reading_budget_exhausted'
                break
            group = [c for c in admitted if c.get("doc_id") == doc["source_document_id"]]
            if not group:
                continue
            check_execution()
            read_started = time.monotonic()
            progress(stage="reading", label="读取资料中", detail=str(doc.get("source_document_title") or doc.get("doc_title") or "读取已授权候选"))
            common = dict(question=query, retrieval_meta=meta, context=doc, authorization_context=auth,
                accepted_retrieval_statuses={"complete", "degraded"})
            verified = revalidate_query_candidates_before_model(conn, candidates=group, **common)
            if frozen["version"] == VERSION and not new_reading:
                table_units, table_states, verified = prepare_tables(conn, frozen=frozen,
                    doc=doc, auth=auth, verified=verified, budget=budget, deadline=deadline,
                    check_execution=check_execution, previously_read=previously_read)
                units.extend(table_units)
                reads.extend(table_states)
                if not verified or budget.action_count >= budget.max_actions or not budget.remaining_bytes:
                    continue
            # Deliver ranked distinct object anchors before optional full expansion.
            # All documents get this bounded opportunity before any table can spend
            # the remaining Opens. Only the highest admitted object can auto-expand.
            if new_reading and eager_table and verified and admitted and verified[0].get("candidate_id") == admitted[0].get("candidate_id"):
                if verified[0].get("source_type") == "table_row":
                    expansion = (doc, verified[0])
            # A request about one or two specific documents reads each whole when
            # it fits its share of the budget (labels typically do).
            whole = ({"max_units": WHOLE_DOCUMENT_MAX_UNITS, "max_bytes": budget.max_total_bytes // len(documents),
                      "fits": lambda units: whole_document_fits(frozen, units, len(documents))}
                     if whole_document_scope(frozen) and frozen.get('whole_document_scope_policy') != TOTAL_CAPACITY_POLICY
                     and not any(u.get("doc_id") == doc["source_document_id"] for u in previously_read) else {})
            decision = next((d for d in decisions if d['document_id'] == doc['source_document_id']), None)
            if whole and decision is not None:
                whole.update(source_accounting=True, decision=decision,
                    fits=lambda items: whole_document_fits(frozen, items, len(documents), decision=decision))
            before_read = (budget.action_count, budget.consumed_bytes)
            read = prepare_small_document_query_read(conn, candidates=verified, budget=budget,
                supported_source_types=allowed_types, **whole, **common)
            if read is not None and whole and decision is not None:
                scope = {k: v for k, v in read.items() if k not in {'citeable_units', 'navigation_contexts'}}
                # Recheck the actual read receipt, plus already delivered material,
                # before accepting/charging this document in the turn.
                if not whole_document_fits(frozen, [*previously_read, *units, *read['citeable_units']], 1,
                        decision=decision, traces=[{'reads': [*reads, scope]}]):
                    budget.action_count, budget.consumed_bytes = before_read
                    decision.update(rejection_reason='model_input_exceeded', unsupported_context_delivered=0)
                    read = None
            if read is None:
                if decision is not None and decision['attempted']:
                    decision['fallback_path'] = 'target_sections_existing_query_read'
                    progress(label='全文未能交付，改读相关章节',
                        detail=('目标资料部分表格行无法核实，已改读相关章节。未读部分不能据此认定为原文未包含。'
                                if decision.get('rejection_reason') == 'table_row_context_invalid'
                                else '目标资料全文超出本次读取容量，已回退到相关章节读取；未读部分不能据此认定为原文未包含。'))
                read = prepare_query_read(conn=conn, candidates=verified, budget=budget,
                    supported_source_types=allowed_types,
                    **({"navigate_table_captions": True} if frozen.get("caption_navigation_policy") == CAPTION_NAVIGATION_POLICY else {}),
                    **({"include_following_context": True, "complete_intro_context": True} if frozen.get("retrieval_policy") == RETRIEVAL_POLICY else {}), **common)
            elif whole and decision is not None and decision['attempted']:
                decision['fallback_path'] = 'whole_document'
                if expansion and expansion[0]['source_document_id'] == doc['source_document_id']:
                    expansion = None
            check_execution()
            units.extend(read["citeable_units"])
            reads.append({k:v for k,v in read.items() if k not in {"citeable_units", "navigation_contexts"}})
            progress(label="资料读取完成", detail=f"本次交付 {len(read['citeable_units'])} 个来源单元；累计读取 {budget.consumed_bytes} 字节。" + source_summary(read["citeable_units"]), elapsed_ms=(time.monotonic()-read_started)*1000)
        if expansion and budget.action_count < budget.max_actions and budget.remaining_bytes:
            doc, seed = expansion
            # Actual delivery, not a hit in storage, grants reuse. read_table
            # independently revalidates all identities and charges each new Open.
            known = {}
            for u in [*previously_read, *units]:
                known[(u["doc_id"], u["parse_run_id"], u["projection_id"], u["chunk_id"])] = u
            read_started = time.monotonic()
            progress(label="核对并读取表格完整范围")
            table_units, table_states, _ = prepare_tables(conn, frozen=frozen, doc=doc,
                auth=auth, verified=[seed], budget=budget, deadline=deadline,
                check_execution=check_execution, previously_read=list(known.values()),
                reserve_read_actions=1 if meta.get("ranking_degraded") and frozen.get("retrieval_policy") != RETRIEVAL_POLICY else 0)
            units.extend(table_units)
            reads.extend(table_states)
            progress(label="表格范围读取结果", detail=("仍有未完整读取的结构范围；不代表完整结果。" if any(t.get("complete") is False for t in table_states) else "已记录本次表格读取范围。") + source_summary(table_units), elapsed_ms=(time.monotonic()-read_started)*1000)
        if frozen.get("parent_sibling_policy") in PARENT_SIBLING_POLICIES:
            # Only delivered, finally admitted paragraph anchors can authorize
            # a sibling Open. Pre-rank navigation parents never become evidence.
            delivered = {(u.get("doc_id"), u.get("chunk_id")): u for u in units}
            for doc in documents:
                if any(d['document_id'] == doc['source_document_id'] and d['fallback_path'] == 'whole_document' for d in decisions):
                    continue
                seeds = [delivered[(c.get("doc_id"), c.get("chunk_id"))]
                         for c in admitted if (c.get("doc_id"), c.get("chunk_id")) in delivered
                         and c.get("doc_id") == doc["source_document_id"]]
                if not seeds:
                    continue
                policy = ({"max_delivered_per_parent": 6, "max_bytes_per_parent": 6000,
                           "reserve_actions": 1, "reserve_bytes": 4096,
                           "skip_invalid_parents": True}
                          if frozen.get("parent_sibling_policy") in {PARENT_SIBLING_POLICY_V2, PARENT_SIBLING_POLICY_V3} else {})
                if frozen.get("retrieval_policy") == RETRIEVAL_POLICY:
                    # The outer phase ceiling already reserves the supplement.
                    policy.update(reserve_actions=0, reserve_bytes=0)
                if frozen.get("parent_sibling_policy") == PARENT_SIBLING_POLICY_V3:
                    policy.update(reserve_actions=0, charge_actions=False)
                siblings = read_bound_parent_siblings(conn, context=doc,
                    authorization_context=auth, seeds=seeds, budget=budget,
                    check_execution=check_execution, previously_read=[*previously_read, *units],
                    **policy)
                units.extend(siblings["citeable_units"])
                reads.append({k: v for k, v in siblings.items() if k != "citeable_units"})
                progress(label="同级来源读取结果", detail=f"交付 {len(siblings['citeable_units'])} 个同级单元；仍未读 {len(siblings['unread_siblings'])} 个。" + source_summary(siblings["citeable_units"]))
        if frozen.get("table_group_policy") == TABLE_GROUP_POLICY:
            group_documents = [doc for doc in documents if not any(d['document_id'] == doc['source_document_id']
                and d['fallback_path'] == 'whole_document' for d in decisions)]
            group_units, group_states = prepare_table_groups(conn, frozen=frozen, documents=group_documents, auth=auth,
                units=units, budget=budget, check_execution=check_execution, previously_read=previously_read)
            units[:] = in_table_order(units, group_units, group_states)
            reads.extend({k: v for k, v in state.items() if k != "ordered_chunk_ids"} for state in group_states)
            if group_units:
                progress(label="表格整表读取结果", detail=f"交付同表 {len(group_units)} 行。" + source_summary(group_units))
    if frozen.get("ranking_execution") or frozen.get("retrieval_policy") == RETRIEVAL_POLICY:
        delivered = {(u.get("doc_id"), u.get("chunk_id")) for u in units}
        meta["unread_admitted"] = [{"candidate_id": c["candidate_id"], "reason": "not_delivered_within_reading_budget_or_structure"}
            for c in admitted if (c.get("doc_id"), c.get("chunk_id")) not in delivered]
    for decision in decisions:
        delivered = [u for u in units if u.get('doc_id') == decision['document_id']]
        decision.update(delivered_unit_count=len(delivered), delivered_bytes=sum(len(u['text'].encode()) for u in delivered))
        # No duplicate original text in the durable decision; coverage is by ID.
        for item in decision['unsupported_units']:
            item['context_delivered'] = decision['fallback_path'] == 'whole_document' or any(
                item['text'] in u['text'] for u in delivered)
        decision['unsupported_context_delivered'] = sum(u['context_delivered'] for u in decision['unsupported_units'])
        decision['unsupported_units'] = [{k: v for k, v in u.items() if k != 'text'} for u in decision['unsupported_units']]
    return units, {"retrieval": meta, "reads": reads, "budget": vars(budget).copy(),
                   **({'whole_document': decisions} if decisions else {})}


def admit_units(frozen, sources, units):
    """Issue per-request lookup refs only after the canonical reader succeeds.

    A reader may return empty candidate_id before its caller issues the ref.
    Identity dedup uses full source/version identity, never that empty field.
    """
    for original in units:
        if any(original.get("page_no") in item["pages"] and
               (original.get("doc_id"), original.get("parse_run_id"), original.get("projection_id")) ==
               (item["doc_id"], item["parse_run_id"], item.get("projection_id"))
               for item in frozen.get("context", {}).get("ocr_coverage", [])):
            continue
        if original.get("source_type") == "figure_text":
            if frozen.get("figure_text_policy") != FIGURE_TEXT_POLICY:
                raise ValueError("source_qa_figure_text_policy_required")
            from app.services.document_source_reading_service import _require_structural_identity
            _require_structural_identity(original)
        unit = dict(original)
        if unit.get('source_type') == 'label_package':
            from app.services.label_qa_source_service import revalidate_source, source_identity
            revalidate_source(unit, snapshot=frozen.get('package_source') or {}, actor=frozen['actor_user_id'])
            identity = source_identity(unit)
        else:
            identity = {k: unit[k] for k in ("doc_id", "parse_run_id", "projection_id",
                "chunk_id", "source_unit_id", "evidence_text_hash", "source_identity")}
        unit["candidate_id"] = "unit:" + digest({"frozen_hash": frozen["hash"], "identity": identity})[:32]
        existing = next((v for v in sources.values() if v["candidate_id"] == unit["candidate_id"]), None)
        if existing is not None:
            if any(existing.get(k) != unit.get(k) for k in ("text", "source_identity", "structural_ref", "exact_evidence_scope")):
                raise ValueError("source_qa_issued_identity_changed")
            continue
        sources["S" + str(len(sources)+1)] = unit


def model_sources(sources, version=LEGACY_VERSION, *, section_context=False, table_rows_in_order=False, whole_document=False, table_positions=False):
    if any(u.get('source_type') == 'label_package' for u in sources.values()):
        from app.services.label_qa_source_service import public_metadata
        ordinary = {k: u for k, u in sources.items() if u.get('source_type') != 'label_package'}
        values = {v['citation']: v for v in model_sources(ordinary, version, section_context=section_context, table_rows_in_order=table_rows_in_order, whole_document=whole_document, table_positions=table_positions)} if ordinary else {}
        return [values[key] if key in values else {
            'citation': key, 'unit_ref': unit['candidate_id'], 'document_title': unit['doc_title'],
            'page_no': None, 'locator': unit['paragraph_id'], 'text': unit['text'],
            **public_metadata(unit)} for key, unit in sources.items()]
    from app.services.agent_controlled_excerpt_tool_service import _public_units
    if version == LEGACY_VERSION:
        values = _public_units(list(sources.values()), {"medical_document_evidence": True,
            "complete_evidence_model_view": True, "joined_reading_groups": True})
        for key, unit in zip(sources, values):
            unit["citation"] = key
        return values
    if version != VERSION:
        raise ValueError("source_qa_frozen_mismatch")
    values = _public_units(list(sources.values()), {"medical_document_evidence": True,
        "complete_evidence_model_view": True, "joined_reading_groups": False})
    identities = {u["candidate_id"]: (key, u) for key, u in sources.items()}
    if len(identities) != len(sources):
        raise ValueError("source_qa_duplicate_source_identity")
    seen = set()
    for visible in values:
        ref = visible.get("unit_ref")
        if ref not in identities or ref in seen:
            raise ValueError("source_qa_projection_identity_mismatch")
        seen.add(ref)
        key, authority = identities[ref]
        # Text comes from the already verified independent unit, never re-sliced
        # from joined display text. Public and expanded citation have one scope.
        visible["citation"] = key
        visible["text"] = authority["text"]
        if table_positions and authority.get('_table_model_view'):
            # Presentation travels separately from the unchanged citation binding.
            visible['_table_model_view'] = authority['_table_model_view']
            ref = authority['structural_ref']
            visible['_model_table_key'] = (authority['doc_id'], authority['parse_run_id'], authority['projection_id'], ref['table_id'])
        if whole_document and authority.get('_whole_document_view'):
            if authority.get('source_type') == 'table_row':
                ref = authority['structural_ref']
                visible['_whole_table_key'] = (authority['doc_id'], authority['parse_run_id'], authority['projection_id'], ref['table_id'])
            if authority.get('_whole_document_context'):
                visible['_whole_document_context'] = [dict(item, document_title=authority.get('doc_title', ''))
                    for item in authority['_whole_document_context']]
        if authority.get("source_scope") == "patient_record" and authority.get("system_annotations"):
            visible["system_annotations"] = {"citable": False,
                "notice": "［签名］、［手写内容未识别——可能改变本句的肯定或否定（例如“拒绝”），以原页为准］、［图片，见原页］是系统位置标注，不是原文。图片内容未识别，不得从两侧文字补全肯定或否定；关键内容请看原页。"}
        if authority.get("source_scope") == "patient_record" and authority.get("table_headers"):
            visible["table_header_context"] = {"text": "\n".join(authority["table_headers"]), "citable": False}
        if authority.get("reading_status"):
            visible["reading_status"] = authority["reading_status"]
        group = authority.get("reading_group")
        if group:
            # Relationship only, not a second citation or joined-text authority.
            visible["reading_group"] = {k: group[k] for k in (
                "schema_version", "group_id", "document_id", "parse_run_id", "projection_id",
                "complete", "recognition_status", "human_review_status") if k in group}
            visible["reading_group"]["citable"] = False
            members = []
            for member in group.get("members", []):
                matches = [sid for sid, u in sources.items()
                    if u.get("doc_id") == authority.get("doc_id")
                    and u.get("parse_run_id") == authority.get("parse_run_id")
                    and u.get("projection_id") == authority.get("projection_id")
                    and u.get("chunk_id") == member.get("chunk_id")]
                if len(matches) > 1:
                    raise ValueError("source_qa_group_member_ambiguous")
                members.append({**{k: member[k] for k in ("locator", "page_no", "chunk_order", "char_start", "char_end") if k in member},
                    "citation": matches[0] if matches else None, "delivered": bool(matches)})
            visible["reading_group"]["members"] = members
            visible["reading_group"]["all_members_delivered"] = bool(members) and all(m["delivered"] for m in members)
    if seen != set(identities):
        raise ValueError("source_qa_projection_identity_mismatch")
    by_ref = {v["unit_ref"]: v for v in values}
    ordered = [by_ref[u["candidate_id"]] for u in sources.values()]
    if section_context:
        section_order = with_section_context(ordered, list(sources.values()), table_rows_in_order=table_rows_in_order)
        # Canonical Browse already supplied reading order for a complete read.
        return ordered if whole_document and any(u.get('_whole_document_view') for u in sources.values()) else section_order
    return ordered


def with_section_context(visible, authorities, *, table_rows_in_order=False):
    """Name each unit's section and keep a section's units together in reading order.

    Retrieval rank scatters a heading and the line under it (【药代动力学】 and
    "本品未进行该项试验……"); the path is organization only, never citable.
    """
    groups: dict[tuple, list] = {}
    for unit, authority in zip(visible, authorities):
        path = (authority.get("source_identity") or {}).get("section_path_json") or []
        if isinstance(path, list) and path and all(isinstance(p, str) for p in path):
            unit["section"] = " > ".join(path)
        # A read table group arrives as one block in source order; keep it.
        parent = None if table_rows_in_order and authority.get("source_type") == "table_row" else authority.get("semantic_parent_id")
        key = (authority.get("doc_id"), parent or unit.get("citation"))
        groups.setdefault(key, []).append((authority.get("child_order_in_parent"), unit))
    ordered = []
    for members in groups.values():
        ordered.extend(unit for _, unit in sorted(
            members, key=lambda m: m[0] if isinstance(m[0], int) and not isinstance(m[0], bool) else float("inf")))
    return ordered


def compact_model_payload(frozen, payload, system):
    """Apply the generation model view to any Source QA model input."""
    from app.services.source_qa_model_view import VERSIONS as MODEL_VIEW_POLICIES, compact_payload
    if frozen.get("model_view_policy") not in MODEL_VIEW_POLICIES:
        return payload
    has_reading_scope = "reading_scope" in payload
    projected = compact_payload({**payload, "reading_scope": payload.get("reading_scope", [])}, system,
                                version=frozen["model_view_policy"])
    if not has_reading_scope:
        projected.pop("reading_scope")
    return projected


def generation_messages(frozen, sources, traces, feedback, can_lookup, *, answerability=None):
    from app.services.source_qa_model_view import VERSION as POSITION_MODEL_VIEW, VERSION_V4
    new_whole = frozen.get('whole_document_policy') == WHOLE_DOCUMENT_POLICY
    trim_history = new_whole and any(d.get('history_trimmed') and d.get('fallback_path') == 'whole_document'
        for t in traces for d in t.get('whole_document', []))
    payload = {"question": frozen["question"], "history_for_understanding_only": [] if trim_history else frozen["history"],
        "sources": model_sources(sources, frozen["version"],
            section_context=frozen.get("section_context_policy") == SECTION_CONTEXT_POLICY,
            table_rows_in_order=frozen.get("table_group_policy") == TABLE_GROUP_POLICY,
            whole_document=new_whole, table_positions=frozen.get('model_view_policy') == POSITION_MODEL_VIEW), "can_lookup": can_lookup,
        "scope": "本次已读资料；未证明全文穷尽",
        "reading_scope": [{"reads": t.get("reads", [])} for t in traces
            if not (frozen.get("supplement_input_policy") == SUPPLEMENT_INPUT_POLICY
                    and t.get("model_reading_scope_omitted"))], "feedback": feedback}
    if new_whole and any(d.get('attempted') and d.get('rejection_reason')
                         for t in traces for d in t.get('whole_document', [])):
        payload['reading_scope'].append({'notice': '目标资料全文未能交付，已回退到相关章节读取；未读部分不能认定为原文未包含。'})
    from app.services.runtime_limit_visibility import source_qa_unread_documents
    unread_documents = source_qa_unread_documents(frozen, traces)
    if unread_documents:
        payload['reading_scope'].append({'unread_documents': unread_documents,
            'notice': '以上资料本次未读完。不得据此写“资料未提及”“未列出”或“没有”；尚未核实的部分只能写“本次未读到”。'})
    ocr_coverage = _ocr_coverage(frozen, sources, sources)
    if ocr_coverage:
        payload['reading_scope'].append({'unreliable_pages': [
            {'document_title': item['title'], 'pages': item['pages']} for item in ocr_coverage],
            'notice': '这些页无法作为依据。用其余原文作答。依赖这些页才能回答的事项写“尚未核实”，不得据此推断原文没有记载或完整列出。换件提示由系统附加。'})
    if label_notices := _label_source_notices(traces):
        payload['reading_scope'].append({'label_source_notices': label_notices})
    for trace in traces:
        if trace.get('record_lookup') and not trace.get('model_reading_scope_omitted'):
            lookup = record_lookup_delivery(trace['record_lookup']['requested_ids'], sources)
            reasons = {r['entry_id']: r['reason'] for r in trace['record_lookup']['unread']}
            for unread in lookup['unread']:
                unread['reason'] = reasons.get(unread['entry_id'], 'supplement_input_capacity_exceeded')
            payload['reading_scope'].append({'record_lookup': lookup})
    if answerability is not None:
        payload["answerability"] = answerability
    from app.services.patient_record_sourceqa_facts import navigation_from_traces
    navigation = navigation_from_traces(traces)
    if frozen.get('patient_record_context') and (navigation or any('_record_fact_packet' in u for u in sources.values())):
        from app.services.patient_record_sourceqa_facts import model_materials
        payload['record_materials'] = model_materials(sources, question=frozen['question'], navigation=navigation)
    system = generation_system(frozen["version"], frozen.get("operation_notice_policy"),
        frozen.get("evidence_policy"), frozen.get("answer_fidelity_policy"), frozen.get("recognition_policy"), frozen.get("self_contained_policy"),
        frozen.get("section_context_policy"))
    partition = frozen.get("source_partitions")
    if partition:
        from app.services.source_qa_partitions import SYSTEM as PART_SYSTEM, SELECTION_SYSTEM, table_available
        part_format = PART_SYSTEM
        if any(p.get("selection_only") for p in partition["parts"]):
            part_format += "\n" + SELECTION_SYSTEM
        system = partition_generation_system(system, part_format, allow_table=table_available(partition, sources))
    if new_whole and frozen.get('model_view_policy') in {VERSION_V4, POSITION_MODEL_VIEW} and any(
            u.get('_whole_document_view') and u.get('source_type') == 'table_row' for u in sources.values()):
        system += ("\n全文表格中，row 和 table 指向的 tables 表头、表注、关系是该 S 编号 text 的结构化视图，"
                   "替代重复渲染文本。引用范围仍绑定原行及核验过的上下文，不包含同表其他行；"
                   "表注只按本行 linked_footnotes/whole_table_footnotes 索引使用；context_rows 只说明位置，不证明人群或剂量归属。")
    if unread_documents:
        system += '\n本次存在未读完的目标资料，名单见 reading_scope。不得把本次未读到写成资料未提及、未列出或没有；保留已有原文支持的事实，未核实部分只能说“本次未读到”。'
    from app.services.source_qa_target_delivery import INSTRUCTIONS, enabled, visible_coverage
    targeted = enabled(frozen) and any(t.get("target_delivery") for t in traces)
    if targeted:
        system += "\n" + INSTRUCTIONS
        from app.services.source_qa_target_delivery import restrict_table_notes
        for unit in payload["sources"]:
            restrict_table_notes(unit, sources[unit["citation"]])
    payload = compact_model_payload(frozen, payload, system)
    if targeted:
        payload["reading_scope"].extend(visible_coverage(sources, payload, traces))
    if partition:
        from app.services.source_qa_partitions import model_parts
        payload["parts"] = model_parts(partition, sources, {u["citation"] for u in payload["sources"]})
        if partition.get("unverified_subquestions"):
            payload["question"] = "请仅回答 parts 中列出的已核实子问。"
            payload["history_for_understanding_only"] = []
    packing = {"separators": (",", ":")} if targeted else {}
    messages = [{"role": "system", "content": system},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, **packing)}]
    return messages, len(json.dumps(messages, ensure_ascii=False).encode())


def record_whole_document_input(frozen, sources, traces, *, messages=None, input_bytes=None):
    """Record the final delivered input separately from a rejected trial input."""
    decisions = [d for t in traces for d in t.get('whole_document', [])]
    if not decisions:
        return
    from app.services.material_blocks.run_budget import estimate_tokens
    if messages is None:
        messages, input_bytes = generation_messages(frozen, sources, traces, None, True)
    payload = json.loads(messages[1]['content'])
    history = payload['history_for_understanding_only']
    for decision in decisions:
        decision.update(actual_model_input_bytes=input_bytes, actual_model_input_tokens=estimate_tokens({'messages': messages}),
            actual_history_bytes=len(json.dumps(history, ensure_ascii=False).encode()),
            actual_history_tokens=estimate_tokens(history),
            system_bytes=len(messages[0]['content'].encode()), system_tokens=estimate_tokens(messages[0]['content']))
        citations = {key for key, u in sources.items() if u.get('doc_id') == decision['document_id']}
        visible = [u for u in payload['sources'] if u['citation'] in citations]
        table_numbers = {u['table'] for u in visible if u.get('table')}
        decision['delivered_model_view_bytes'] = len(json.dumps({'sources': visible,
            'tables': [payload['tables'][i-1] for i in sorted(table_numbers)]}, ensure_ascii=False).encode())


def initial_fact_delivery(frozen, sources, traces, *, answerability=None):
    """Defer complete target facts, without truncating originals or computations."""
    from copy import deepcopy
    from app.services.patient_record_sourceqa_facts import navigation_from_traces, SELECTION_POLICY
    navigation = navigation_from_traces(traces)
    if navigation is None:
        return {}
    limit = int(frozen['max_input_bytes'] * .70)
    _, size = generation_messages(frozen, sources, traces, None, True, answerability=answerability)
    if size <= limit:
        return {}
    medication_chunks, other_chunks = set(), set()
    for unit in sources.values():
        packet = unit.get('_record_fact_packet', {})
        if packet.get('selection_policy') != SELECTION_POLICY:
            continue
        for fact in packet.get('facts', []):
            (medication_chunks if fact.get('dimension') == 'record.medications' else other_chunks).update(fact['source_chunks'])
    deferred = {sid: deepcopy(u) for sid, u in sources.items() if u['chunk_id'] in medication_chunks - other_chunks}
    if deferred:
        # The packet carrier may be a shared/non-medication unit.
        packet = next(u['_record_fact_packet'] for u in sources.values()
            if u.get('_record_fact_packet', {}).get('selection_policy') == SELECTION_POLICY)
        next(iter(deferred.values()))['_record_fact_packet'] = deepcopy(packet)
    if medication_chunks:
        for sid in deferred:
            del sources[sid]
        for unit in sources.values():
            if unit.get('_record_fact_packet', {}).get('selection_policy') == SELECTION_POLICY:
                packet = deepcopy(unit['_record_fact_packet'])
                packet['facts'] = [f for f in packet.get('facts', []) if f.get('dimension') != 'record.medications']
                packet['calculations'] = []
                unit['_record_fact_packet'] = packet
        # No model has seen source numbers yet. Keep admission's contiguous IDs.
        remaining = list(sources.values())
        sources.clear()
        sources.update((f'S{i}', u) for i, u in enumerate(remaining, 1))
        # All certain entries use the same citation-free lookup index as unknown entries.
        rows = [*navigation.get('medication_index', []), *navigation.get('target_medication_index', [])]
        navigation['medication_index'] = list({r['entry_id']: r for r in rows}.values())
        navigation['medication_coverage'] = {**navigation['medication_coverage'],
            'category_complete': False, 'target_facts_complete': False, 'delivered_count': 0}
        navigation['initial_delivery_degraded'] = 'target_facts_to_index'
    _, compact_size = generation_messages(frozen, sources, traces, None, True, answerability=answerability)
    navigation['initial_delivery_budget'] = dict(before_bytes=size, after_bytes=compact_size, target_bytes=limit)
    if compact_size > limit:
        raise ValueError('patient_record_initial_delivery_target_exceeded')
    return deferred


def displayed_record_lookup_ids(frozen, messages):
    if not frozen.get('patient_record_context'):
        return None
    payload = json.loads(messages[1]['content'])
    return {r['entry_id'] for r in payload.get('record_materials', {}).get('medication_index', [])}


def record_lookup_delivery(requested, sources, read_units=(), reason=None):
    """Delivery means all fact originals survived the model-input admission."""
    from app.services.patient_record_sourceqa_facts import model_materials
    delivered = {f.get('entry_id') for f in model_materials(sources)['facts']
                 if f.get('dimension') == 'record.medications'}
    read = {f.get('entry_id') for u in read_units for f in u.get('_record_fact_packet', {}).get('facts', [])
            if f.get('dimension') == 'record.medications'}
    return dict(requested_ids=list(requested), delivered_ids=[i for i in requested if i in delivered],
        unread=[dict(entry_id=i, reason=reason or ('supplement_input_capacity_exceeded' if i in read
            else 'fact_original_not_delivered')) for i in requested if i not in delivered])


def deferred_fact_lookup(query, deferred):
    """Reuse already read originals; deferred units acquire citations only on lookup."""
    from copy import deepcopy
    from app.services.patient_record_sourceqa_facts import lookup_entry_ids
    requested = lookup_entry_ids(query)
    packets = [u.get('_record_fact_packet', {}) for u in deferred.values()]
    facts = [f for p in packets for f in p.get('facts', [])
        if f.get('dimension') == 'record.medications' and f.get('entry_id') in requested]
    if not requested or requested != {f.get('entry_id') for f in facts}:
        return None  # Unknown IDs still go through the original frozen reader.
    chunks = {cid for f in facts for cid in f['source_chunks']}
    units = [deepcopy(u) for u in deferred.values() if u['chunk_id'] in chunks]
    for unit in units:
        unit.pop('_record_fact_packet', None)
    packet = deepcopy(next(p for p in packets if p.get('facts')))
    packet['facts'] = facts
    packet['calculations'] = [c for p in packets for c in p.get('calculations', []) if c.get('entry_id') in requested]
    units[0]['_record_fact_packet'] = packet
    return units, {'retrieval': {'status': 'deferred_facts_lookup'}, 'query': query,
        'reads': [{'kind': 'patient_record_facts', 'complete': True,
            'delivered_chunk_ids': [u['chunk_id'] for u in units],
            'scope': '按编号交付先前已读取的完整事实原文；不证明全文穷尽'}]}


def admit_supplement(frozen, sources, units, traces, feedback, *, answerability=None):
    """Keep the longest ranked new-source prefix that fits the next model input."""
    if frozen.get("supplement_input_policy") not in SUPPLEMENT_INPUT_POLICIES:
        before = len(sources)
        admit_units(frozen, sources, units)
        return len(sources) - before
    candidate_sources = dict(sources)
    admit_units(frozen, candidate_sources, units)
    original_count = len(sources)
    while len(candidate_sources) > original_count:
        messages, input_bytes = generation_messages(frozen, candidate_sources, traces, feedback, False, answerability=answerability)
        if not over_input(frozen, messages, input_bytes, traces):
            break
        candidate_sources.popitem()
    if frozen.get("supplement_input_policy") == SUPPLEMENT_INPUT_POLICY:
        # Even zero new sources can overflow on this lookup's scope/feedback.
        # Omit only the model projection; keep complete reads in audit traces.
        messages, input_bytes = generation_messages(frozen, candidate_sources, traces, feedback, False, answerability=answerability)
        if over_input(frozen, messages, input_bytes, traces):
            if traces:
                traces[-1]["model_reading_scope_omitted"] = "supplement_input_capacity"
            messages, input_bytes = generation_messages(frozen, candidate_sources, traces, feedback, False, answerability=answerability)
            if over_input(frozen, messages, input_bytes, traces) and isinstance(feedback, dict):
                if traces:
                    traces[-1]["input_capacity_omitted_feedback"] = dict(feedback)
                # can_lookup=False retains the end-of-lookup instruction in the
                # existing system contract. No source or safety rule is removed.
                feedback.clear()
                messages, input_bytes = generation_messages(frozen, candidate_sources, traces, feedback, False, answerability=answerability)
            if over_input(frozen, messages, input_bytes, traces):
                raise ValueError("source_qa_input_capacity_exceeded")
    sources.update(candidate_sources)
    return len(sources) - original_count


def revalidate(conn, frozen, sources, *, deadline=None, cited_version=False):
    if frozen.get("patient_record_context"):
        from app.services.patient_record_sourceqa_reading import revalidate as patient_revalidate
        return patient_revalidate(conn, frozen, sources)
    if deadline is not None:
        from app.services.document_retrieval_gateway import _DeadlineBudget, _deadline_connection
        conn = _deadline_connection(conn, _DeadlineBudget(deadline))
    from app.services.document_retrieval_gateway import AuthorizationContext
    from app.services.document_source_reading_service import revalidate_selected_query_units
    if partition := frozen.get("source_partitions"):
        from app.services.source_qa_partitions import identity
        allowed_part_versions = {identity(p) for p in partition["parts"]}
        if any(identity(unit) not in allowed_part_versions for unit in sources.values()):
            raise ValueError("source_qa_part_identity_mismatch")
    auth = AuthorizationContext(kind="user_chat", actor_user_id=frozen["actor_user_id"], session_id=frozen["chat_session_id"])
    if frozen.get('package_source'):
        allowed = {d['source_document_id'] for d in frozen['context'].get('documents', [])}
        if any(u.get('source_type') != 'label_package' and u.get('doc_id') not in allowed for u in sources.values()):
            raise ValueError('source_qa_source_outside_frozen_scope')
    for unit in sources.values():
        if unit.get('source_type') == 'label_package':
            from app.services.label_qa_source_service import revalidate_source, source_identity
            revalidate_source(unit, snapshot=frozen.get('package_source') or {}, actor=frozen['actor_user_id'])
            expected = 'unit:' + digest({'frozen_hash': frozen['hash'], 'identity': source_identity(unit)})[:32]
            if unit.get('candidate_id') != expected:
                raise ValueError('source_qa_issued_identity_changed')
    for doc in frozen["context"].get("documents", []):
        units = [u for u in sources.values() if u["doc_id"] == doc["source_document_id"]]
        if units:
            if any(u.get("source_type") == "figure_text" for u in units) and frozen.get("figure_text_policy") != FIGURE_TEXT_POLICY:
                raise ValueError("source_qa_figure_text_policy_required")
            revalidate_selected_query_units(conn, context=_figure_text_context(frozen, doc), authorization_context=auth,
                                            selected_candidates=units, cited_version=cited_version)


def revalidate_for_view(conn, frozen, source):
    """Showing a cited source later: as strict as answering, except that when a rebuild
    superseded the live version it was cited from, that version is re-read and compared.
    Permission and availability are checked before the version, so they still close."""
    return revalidate(conn, frozen, {"source": source}, cited_version=True)


def read_package_sources(frozen, sources, traces):
    from app.services.label_qa_source_service import read_sources
    if (frozen.get('package_source') or {}).get('available'):
        with get_conn() as conn:
            units, trace = read_sources(conn, frozen=frozen, delivered_units=list(sources.values()))
    else:
        units, trace = read_sources(None, frozen=frozen, delivered_units=[])
    traces.append({'package_source': trace, 'model_reading_scope_omitted': True})
    delivered = []
    for unit in units:
        tentative = dict(sources)
        admit_units(frozen, tentative, [unit])
        _, size = generation_messages(frozen, tentative, traces, None, False)
        # Keep existing evidence and correction/lookup headroom. Supplemental
        # originals have their own allowance and never spend KB reading credit.
        if size > frozen['max_input_bytes'] - 8192:
            trace['reason_codes'].append('model_input_capacity_exceeded')
            continue
        delivered.extend(k for k in tentative if k not in sources)
        sources.update(tentative)
    trace['model_delivered_ids'] = delivered
    trace['model_delivered_count'] = len(delivered)
    return trace


def table_answer(turn_id, token, frozen, request, sources, budget, deadline, *, delivered=None):
    from app.services.document_table_result_service import read_table, initial_segments
    from app.services.document_retrieval_gateway import AuthorizationContext
    from app.services.document_source_reading_service import DocumentSourceReadingError
    seed = sources[request["source"]]
    table_options = {}
    if frozen.get("source_partitions"):
        from app.services.source_qa_partitions import table_part, render_table
        part = table_part(frozen, sources, delivered or set(), request["source"])
        table_options["table_selector"] = part.get("table_selector", {})
    doc = next(d for d in frozen["context"]["documents"] if d["source_document_id"] == seed["doc_id"])
    selection = {k: request[k] for k in ("column", "equals", "output_column")}
    selection["unit_ref"] = seed["candidate_id"]
    try:
        with get_conn() as conn:
            plan, units = read_table(conn, invocation={"deadline_at": now() + timedelta(seconds=max(0, deadline-time.monotonic()))},
                context=doc, auth=AuthorizationContext(kind="user_chat", actor_user_id=frozen["actor_user_id"], session_id=frozen["chat_session_id"]),
                seed=seed, selection=selection, budget=budget, binding_id=frozen["chat_session_id"],
                check_execution=lambda: checkpoint(turn_id, token),
                previously_read=list(sources.values()) if frozen["version"] == VERSION else (), **table_options)
    except DocumentSourceReadingError as exc:
        if not table_options or str(exc) not in {"table_result_requested_table_missing", "table_result_requested_table_ambiguous"}:
            raise
        plan, units = {"clarification": str(exc)}, []
    admit_units(frozen, sources, units)
    if frozen.get("source_partitions"):
        answer = render_table(frozen, sources, delivered, request["source"], plan)
        checkpoint(turn_id, token, sources=sources, table_result=plan, budget=vars(budget))
        return answer
    by_chunk = {u["chunk_id"]: u for u in sources.values()}
    units = [by_chunk[u["chunk_id"]] for u in units]
    aliases = {v["candidate_id"]: k for k,v in sources.items()}
    segments = initial_segments(plan, units)
    body = "\n\n".join(s["text"] + " " + "".join("["+aliases[r]+"]" for r in s["evidence_refs"]) for s in segments)
    body += "\n\n以上仅为该表在上述原值条件下的结果，不代表全文或实际应用范围穷尽。"
    checkpoint(turn_id, token, sources=sources, table_result=plan, budget=vars(budget))
    return {"kind": "answer", "body": body, "completeness": "answered",
        "source_ids": list(dict.fromkeys(aliases[r] for s in segments for r in s["evidence_refs"]))}


def name_citation_outcome(answer, frozen, sources, *, can_correct):
    """Return a correction request or a publishable, visibly qualified answer.

    This lexical check never raises a semantic rejection. Format/identity
    validation remains the separate parse_answer and finish/revalidate path.
    """
    policy = frozen.get("answer_fidelity_policy")
    if policy not in ANSWER_FIDELITY_POLICIES or answer.get("kind") != "answer":
        return answer, None
    violations = name_citation_violations(answer["body"], frozen["question"], sources,
        exclude_issued_source_ids=policy in {ANSWER_FIDELITY_POLICY, UNIT_AWARE_ANSWER_FIDELITY_POLICY},
        exclude_measurements=policy == UNIT_AWARE_ANSWER_FIDELITY_POLICY)
    if not violations:
        return answer, None
    if can_correct:
        details = "; ".join(f'{v["name"]} 不在 {"、".join("[" + ref + "]" for ref in v["refs"])} 原文中'
                            for v in violations)
        return None, {"previous_output": answer, "mechanical_error": details,
            "instruction": "只修正名称或引用的对应关系，不增加事实，不编造来源。"}
    return {**answer, "body": annotate_name_violations(answer["body"], violations),
            "name_citation_violations": [{"name": v["name"], "refs": v["refs"]} for v in violations]}, None


# The legacy path retains its original first-round citation range limit.
LEGACY_FIRST_CITATION_RANGE = 10


def parse_with_name_fallback(raw, sources, frozen, fallback, *, strict_ranges=False, record_lookup_entry_ids=None,
                             delivered=None, delivered_notes=None, can_correct=True, lenient=False):
    """A malformed name-only correction cannot erase a previously valid answer.

    ``lenient`` is enabled only by the ordinary document Q&A loop: it fills a
    missing completeness and, on the last attempt, drops only units whose own
    citations are checked violations. A valid pre-correction answer still wins.
    """
    from app.services.source_qa_target_delivery import enabled
    targeted = enabled(frozen)
    if targeted:
        sources = {ref: {**unit, "_target_table_notes": {**(unit.get("_target_table_notes") or {}),
                                                       "markers": (delivered_notes or {}).get(ref, [])}}
                   for ref, unit in sources.items() if ref in (delivered or set())}
    if frozen.get("source_partitions"):
        from app.services.source_qa_partitions import parse
        return parse(raw, frozen, sources, delivered or set(), can_correct=can_correct, lenient=lenient), False
    if targeted and (frozen["context"].get("delivery_requirement") or {}).get("target_document_ids"):
        raise ValueError("source_qa_part_binding_required")
    from app.services.source_qa_contract import CITATION_FORMAT_POLICIES, CITATION_FORMAT_POLICY_V2, SELF_CONTAINED_POLICY
    options = dict(transport_complete=True,
        normalize_citation_ranges=frozen.get("citation_format_policy") in CITATION_FORMAT_POLICIES,
        normalize_citation_lists=frozen.get("citation_format_policy") == CITATION_FORMAT_POLICY_V2,
        normalize_verified_footnotes=targeted,
        allow_self_contained=frozen.get("self_contained_policy") == SELF_CONTAINED_POLICY,
        max_citation_range=LEGACY_FIRST_CITATION_RANGE if strict_ranges else None,
        record_lookup_entry_ids=record_lookup_entry_ids, default_partial_completeness=lenient)
    try:
        answer = parse_answer(raw, sources, **options)
    except ValueError:
        if fallback is not None:
            return name_citation_outcome(fallback, frozen, sources, can_correct=False)[0], True
        if not lenient or can_correct:
            raise
        answer = parse_answer(raw, sources, **options, drop_unverified=True)
    if fallback is not None and answer["kind"] != "answer":
        return name_citation_outcome(fallback, frozen, sources, can_correct=False)[0], True
    return answer, False


def format_correction_feedback(frozen, raw, exc):
    code = str(exc)
    instruction = "仅纠正格式或未签发引用；不编造来源，不增加事实。"
    if code == "source_qa_citation_range_too_wide":
        instruction += "每处只引用直接支持该句的几条原文，不要用一整段编号区间覆盖“未提及”等结论。"
    if partition := frozen.get("source_partitions"):
        from app.services.source_qa_partitions import TABLE_FILTER_POLICY
        if code in {"source_qa_parts_shape", "source_qa_part_shape"}:
            answer_parts, table_parts = [], []
            for part in partition["parts"]:
                if part.get("table_filter_required") and partition.get("table_filter_policy") == TABLE_FILTER_POLICY:
                    table_parts.append(part["id"])
                elif part.get("selection_only"):
                    answer_parts.append({"id": part["id"], "citations": ["S编号"]})
                else:
                    answer_parts.append({"id": part["id"], "body": "有据正文[S编号]", "completeness": "answered"})
            if answer_parts:
                skeleton = json.dumps({"kind": "answer", "parts": answer_parts}, ensure_ascii=False)
                instruction += 'answer 顶层只有 kind 和 parts。用实际已送达编号替换占位，本资料无相关内容时写 insufficient。' + skeleton
            if table_parts:
                instruction += f"分项{'、'.join(table_parts)}须按系统提示使用 table 格式，使用该项已送达的种子行。"
    return {"previous_output": raw, "mechanical_error": code, "instruction": instruction}


def finish(turn_id, token, answer, *, error=None):
    from app.services.agent_runtime_chat_adapter import _insert_message
    with get_conn() as conn:
        turn = fetch_one(conn, "SELECT * FROM chat_agent_turns WHERE turn_id=%s FOR UPDATE", (turn_id,))
        context = object_value(turn["dispatch_context_json"])
        state = context.setdefault("source_qa_execution", {})
        if turn["state"] == "terminal" or state.get("token") != token:
            return
        state.setdefault("token", str(uuid.uuid4()))
        frozen = context["source_qa"]
        validate_frozen(frozen)
        if state.get("cancelled"):
            answer, error = None, "source_qa_cancelled"
        elif time.time() >= state.get("deadline_epoch", 0):
            answer, error = None, error or "source_qa_deadline"
        sources = state.get("sources", {})
        if answer:
            if frozen.get("source_partitions"):
                from app.services.source_qa_partitions import render, render_table, visible_ids
                attempts = state.get("attempts") or []
                delivered = visible_ids(attempts[-1]["messages"] if attempts else [])
                if answer.get("table_seed"):
                    proof = render_table(frozen, sources, delivered, answer["table_seed"], state.get("table_result") or {})
                else:
                    proof = render(frozen, sources, delivered, answer["partition_answers"])
                if any(proof[field] != answer[field] for field in ("body", "source_ids", "completeness")):
                    raise ValueError("source_qa_part_publication_mismatch")
            revalidate(conn, frozen, sources, deadline=time.monotonic()+max(0, state["deadline_epoch"]-time.time()))
            if time.time() >= state.get("deadline_epoch", 0):
                raise ValueError("source_qa_deadline")
        # Lock the same session used by acceptance and message sequence allocation.
        owner = fetch_one(conn, "SELECT * FROM chat_sessions WHERE session_id=%s FOR UPDATE", (turn["chat_session_id"],))
        if not owner or owner["user_id"] != frozen["actor_user_id"] or owner.get("runtime_lifecycle_state") != "open":
            # Record failure without adding content to a now differently owned
            # or closed conversation. This is not a publishable text receipt.
            state["result"] = {"status": "failed", "error": "source_qa_owner_changed", "body": "", "source_ids": []}
            state["stage"] = "completed"
            append_event(state, "本次未完成", detail="会话状态已变化，未发布结果。", terminal="failed")
            execute(conn, "UPDATE chat_agent_turns SET state='terminal',dispatch_context_json=%s::jsonb,error_code=%s,terminal_at=%s,updated_at=%s WHERE turn_id=%s",
                (json.dumps(context), "source_qa_owner_changed", now(), now(), turn_id))
            conn.commit()
            return
        message_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "source-qa-result:" + turn_id))
        failure = failure_notice(error, {**state, **({"stage": "queued"} if error == "source_qa_queue_expired" else {})},
                                 partitioned=bool(frozen.get("source_partitions"))) if not answer else None
        body = answer["body"] if answer else failure["message"]
        from app.services.source_qa_contract import RECOGNITION_POLICY, source_recognition_notice, strip_recognition_notice
        if answer and not frozen.get("source_partitions"):
            # Partitioned bodies are labelled by render(), which finish re-checks above.
            from app.services.source_qa_contract import annotate_table_context_citations
            body = annotate_table_context_citations(body, sources)
        if answer and frozen.get("recognition_policy") == RECOGNITION_POLICY:
            body = strip_recognition_notice(body) + source_recognition_notice(sources, answer.get("source_ids", []))
        if answer:
            coverage = _ocr_coverage(frozen, sources, answer.get("source_ids", []))
            body += _ocr_answer_notice(frozen, coverage)
            if label_notices := _label_source_notices(state.get('traces', [])):
                body += '\n\n' + '\n'.join(label_notices)
        if frozen["version"] == LEGACY_VERSION:
            body = "**资料问答 · 未独立语义核验**\n\n" + body
        result = {"version": frozen["version"], "mode": "source_qa", "semantic_review": "not_performed",
            "status": "cancelled" if error == "source_qa_cancelled" else "failed" if error else "success",
            "completeness": (answer or {}).get("completeness"), "body": body, "error": error,
            "message_id": message_id, "source_ids": (answer or {}).get("source_ids", []),
            "frozen_hash": frozen["hash"], "body_hash": digest(body),
            "source_hash": digest(sources), "calls": state.get("calls", 0)}
        if failure:
            result["failure"] = failure
        if answer and answer.get("basis"):
            result["basis"] = answer["basis"]
        if answer and answer.get("name_citation_violations"):
            result["name_citation_violations"] = answer["name_citation_violations"]
        if answer and answer.get("citation_normalizations"):
            result["citation_normalizations"] = answer["citation_normalizations"]
        for field in ("unverified_citation_removals", "completeness_defaulted"):
            if answer and answer.get(field):
                result[field] = answer[field]
        from app.services.runtime_limit_visibility import safe_source_qa_visibility as source_qa_visibility
        result['runtime_limits'] = state['runtime_limits'] = source_qa_visibility(
            frozen, state, result, turn_id=turn_id, input_ceiling=lambda: input_limit(frozen, state.get("traces") or []))
        append_event(state, {"success":"回答已生成", "cancelled":"已取消"}.get(result["status"], "本次未完成"),
            detail=failure["message"] if failure else "资料问答未执行独立模型核查。", terminal=result["status"])
        # Text and local source mapping commit atomically. No Review claim is made.
        public = display_result(version=frozen["version"], turn_id=turn_id,
            result=result, sources=sources, question=frozen["question"], scope=frozen["scope"],
            traces=state.get("traces", []), frozen=frozen)
        artifact = {"source_qa": {**result, **public}}
        _insert_message(conn, message_id=str(uuid.uuid5(uuid.NAMESPACE_URL, "source-qa-terminal:" + turn_id)),
            session_id=turn["chat_session_id"], role="assistant", message_type="tool_result", content=json.dumps(result, ensure_ascii=False),
            tool_call_id="default-agent:" + turn["client_message_id"], tool_name="default_agent", tool_result_json=json.dumps(result, ensure_ascii=False),
            runtime_ref_id="run:" + context["runtime_run_id"] + ":terminal")
        _insert_message(conn, message_id=message_id, session_id=turn["chat_session_id"], role="assistant",
            content=body, artifact_json=json.dumps(artifact, ensure_ascii=False),
            runtime_session_id=turn["runtime_session_id"], runtime_ref_id="source-qa:" + turn_id)
        state["result"] = result
        state["stage"] = "completed"
        execute(conn, "UPDATE chat_agent_turns SET state='terminal',state_version=state_version+1,dispatch_context_json=%s::jsonb,error_code=%s,terminal_at=%s,updated_at=%s WHERE turn_id=%s",
            (json.dumps(context, ensure_ascii=False), error, now(), now(), turn_id))
        conn.commit()


async def run_source_qa_job(ctx, turn_id):
    token = str(uuid.uuid4())
    with get_conn() as conn:
        turn = fetch_one(conn, "SELECT * FROM chat_agent_turns WHERE turn_id=%s FOR UPDATE", (turn_id,))
        if not turn or not is_source_turn(turn) or turn["state"] != "accepted":
            return {"claimed": False}
        context = object_value(turn["dispatch_context_json"])
        frozen = context["source_qa"]
        validate_frozen(frozen)
        cancelled = context.get("source_qa_execution", {}).get("cancelled", False)
        context["source_qa_execution"] = {"token": token, "calls": 0, "stage": "retrieving",
            "deadline_epoch": time.time() + frozen["deadline_seconds"], "cancelled": cancelled,
            "consumption": "unknown_until_recorded"}
        append_event(context["source_qa_execution"], "开始检索资料", detail="仅展示实际执行记录；本模式无独立模型核查。")
        execute(conn, "UPDATE chat_agent_turns SET state='running',dispatch_context_json=%s::jsonb,updated_at=%s WHERE turn_id=%s",
            (json.dumps(context), now(), turn_id))
        conn.commit()
    return await execute_source_qa(frozen, turn_id=turn_id, token=token,
        runtime_run_id=context["runtime_run_id"])


def resolve_source_qa_target(*, task_name, source_context):
    from app.core.config import get_settings
    from app.llm.registry_runtime import ChatCompletionTarget
    from app.services.llm_registry_service import resolve_provider_for_exact_task_route
    from app.services.system_settings_service import get_effective_qwen36_thinking_mode
    settings = get_settings()
    if settings.llm_mock_mode or not settings.llm_enabled:
        raise ValueError('MODEL_MOCK_REJECTED')
    with get_conn() as conn:
        resolved = resolve_provider_for_exact_task_route(conn, task_name=task_name, capability='chat')
        mode, source = get_effective_qwen36_thinking_mode(conn, settings=settings, task_name=task_name)
    return ChatCompletionTarget(settings=settings, task_name=task_name, source_context=source_context,
        model_name=resolved.model_name, api_base=resolved.api_base, api_key=resolved.api_key,
        registry_mode='true', resolved=resolved, exact_route=True,
        qwen36_thinking_mode=mode, qwen36_thinking_source=source)


def validate_source_qa_target(target):
    from app.core.forbidden_models import assert_model_allowed, assert_api_base_allowed
    from app.llm.request_options import is_qwen_thinking_model
    assert_model_allowed(target.model_name, where='source_qa')
    assert_api_base_allowed(target.api_base, where='source_qa')
    if (not getattr(target, 'resolved', None) or target.model_name != getattr(target.resolved, 'model_name', None)
            or not getattr(target, 'exact_route', False)
            or (is_qwen_thinking_model(target.model_name)
                and target.qwen36_thinking_mode not in {'off', 'disabled'})):
        raise ValueError('source_qa_model_route_mismatch')


async def execute_source_qa(frozen, *, turn_id, token, runtime_run_id,
                            checkpoint_fn=None, finish_fn=None, resolve_target=None, enhanced=None):
    from app.services.document_retrieval_gateway import source_span_read_request
    with source_span_read_request():
        return await _execute_source_qa(frozen, turn_id=turn_id, token=token,
            runtime_run_id=runtime_run_id, checkpoint_fn=checkpoint_fn,
            finish_fn=finish_fn, resolve_target=resolve_target, enhanced=enhanced)


async def _execute_source_qa(frozen, *, turn_id, token, runtime_run_id,
                            checkpoint_fn=None, finish_fn=None, resolve_target=None, enhanced=None):
    """The same retrieval/generation/correction loop, with explicit durable adapters."""
    from app.services.document_source_reading_service import ReadingBudget
    from app.llm.chat_stream import stream_chat_completion_to_target
    checkpoint = checkpoint_fn or globals()["checkpoint"]
    finish = finish_fn or globals()["finish"]
    resolve_target = resolve_target or resolve_source_qa_target
    budget = ReadingBudget(max_total_bytes=max(frozen["max_read_bytes"], frozen.get("whole_document_max_bytes") or 0)
                           if whole_document_scope(frozen) else frozen["max_read_bytes"], max_actions=3)
    deadline = time.monotonic() + frozen["deadline_seconds"]
    sources, traces, attempts = {}, [], []
    def progress(*, stage=None, **event):
        checkpoint(turn_id, token, progress=event, **({"stage": stage} if stage else {}))
    try:
        checkpoint(turn_id, token)
        requirement = frozen["context"].get("delivery_requirement", {})
        partition = frozen.get("source_partitions")
        if (not partition and any(item.get("unavailable") for item in _ocr_coverage(frozen, {}, []))
                and not requirement.get("target_document_ids")):
            finish(turn_id, token, {"body": "指定资料没有可核实的内容，本次无法依据该资料作答。",
                "completeness": "insufficient", "source_ids": []})
            return {"completed": True}
        if partition and not partition["parts"]:
            from app.services.source_qa_partitions import render
            finish(turn_id, token, render(frozen, {}, set(), {}))
            return {"completed": True}
        if requirement.get("needs_clarification") and not partition:
            from app.services.agent_composable_delivery_service import clarification_text
            if requirement.get("source_identity_policy"):
                body = "本次未能在可用资料中核实指定的资料或要求。请检查资料名称、版本和所选范围。"
            else:
                body = clarification_text("本次没有作答：问题里指定的资料名称或版本在可用资料中对应不到唯一一份，请明确选择所指资料。", requirement)
            finish(turn_id, token, {"body": body, "completeness": "insufficient", "source_ids": []})
            return {"completed": True}
        navigation_only = any(part.get("navigation_only") for part in requirement.get("source_identity_bindings", ()))
        if requirement.get("source_identity_policy") and not partition and (navigation_only
                or requirement.get("target_document_ids") or requirement.get("source_identity_gaps")):
            # Publication remains gated until every part has verified identity
            # and citations bound to the same frozen document version.
            body = ("本次已定位到资料，但还需核对文件身份。" if navigation_only
                    else "本次问题需要按资料分别核对。请分别选定每份资料后提问。")
            finish(turn_id, token, {"body": body,
                "completeness": "insufficient", "source_ids": []})
            return {"completed": True}
        from app.services.source_qa_contract import SELF_CONTAINED_POLICY
        has_documents = bool(frozen["context"].get("documents"))
        if not has_documents and frozen.get("self_contained_policy") != SELF_CONTAINED_POLICY:
            finish(turn_id, token, {"body": "本次没有可用的授权资料，无法给出有依据的资料回答。请选择可访问资料。", "completeness": "insufficient", "source_ids": []})
            return {"completed": True}
        query = retrieval_query(frozen["question"], frozen["history"], frozen.get("retrieval_policy"))
        # Previous USER text supplies only referential context, never factual evidence.
        retrieval_started = time.monotonic()
        units, trace = (await asyncio.to_thread(retrieve, frozen, query, budget, deadline, lambda: checkpoint(turn_id, token), progress=progress)
                        if has_documents else ([], {"reads": []}))
        if enhanced is not None or frozen.get("target_delivery_policy"):
            trace["elapsed_seconds"] = time.monotonic() - retrieval_started
        traces.append(trace)
        admit_units(frozen, sources, units)
        if enhanced is None and frozen.get('package_source'):
            await asyncio.to_thread(read_package_sources, frozen, sources, traces)
        deferred_facts = initial_fact_delivery(frozen, sources, traces)
        record_whole_document_input(frozen, sources, traces)
        if enhanced is not None:
            enhanced.set_navigation(traces)
        checkpoint(turn_id, token, sources=sources, traces=traces, budget=vars(budget), stage="generating")
        if not partition and not sources and any(read.get(EXCLUDED_PAGES) for read in trace.get("reads", [])):
            finish(turn_id, token, {"body": "指定页面的内容尚未核实。",
                "completeness": "insufficient", "source_ids": []})
            return {"completed": True}
        if partition and not sources:
            from app.services.source_qa_partitions import render
            finish(turn_id, token, render(frozen, {}, set(), {}))
            return {"completed": True}
        if enhanced is not None:
            checkpoint(turn_id, token, stage="verifying")
        answerability = await enhanced.before_generate(sources, deadline) if enhanced is not None else None
        deferred_facts.update(initial_fact_delivery(frozen, sources, traces, answerability=answerability))
        if enhanced is not None:
            enhanced.set_navigation(traces)
        checkpoint(turn_id, token, sources=sources, traces=traces, deferred_fact_sources=deferred_facts)
        checkpoint(turn_id, token, stage="generating")
        target = resolve_target(task_name="default_agent_turn_v1", source_context={
            "source_kind": "chat_session", "source_id": frozen["chat_session_id"],
            "session_id": frozen["chat_session_id"], "run_id": runtime_run_id})
        validate_source_qa_target(target)
        route = {"model": target.model_name, "thinking": target.qwen36_thinking_mode,
            "endpoint_hash": digest(target.api_base), "task": target.task_name,
            "config_version": getattr(target.resolved, "config_version", None),
            "provider_id": getattr(target.resolved, "provider_id", None),
            "thinking_source": getattr(target, "qwen36_thinking_source", None)}
        checkpoint(turn_id, token, model_route=route)
        supplemented, corrected, feedback = False, False, None
        name_fallback_answer = None
        attempted_queries = {query_key(query)}
        for index in range(frozen["max_calls"]):
            with get_conn() as conn:
                revalidate(conn, frozen, sources, deadline=deadline)
            can_lookup = has_documents and not supplemented and index < 2
            lookup_reason = None
            if frozen.get("retrieval_policy") in RETRIEVAL_POLICIES:
                can_lookup, lookup_reason = lookup_capacity(budget, deadline,
                    supplemented=supplemented, call_index=index)
                if deferred_facts and lookup_reason in {'reading_actions_exhausted', 'reading_bytes_exhausted'}:
                    can_lookup = True  # Cached originals require no additional reading credit.
            can_lookup = can_lookup and has_documents
            assembly_started = time.monotonic()
            messages, input_bytes = generation_messages(frozen, sources, traces, feedback, can_lookup, answerability=answerability)
            assembly_seconds = time.monotonic() - assembly_started
            record_whole_document_input(frozen, sources, traces, messages=messages, input_bytes=input_bytes)
            if index == 0 and any(t.get('record_facts_audit', {}).get('selection_policy') for t in traces):
                if input_bytes > int(frozen['max_input_bytes'] * .70):
                    raise ValueError('patient_record_initial_delivery_target_exceeded')
            from app.services.source_qa_target_delivery import delivered_notes as target_notes, enabled
            targeted = enabled(frozen)
            if input_bytes > input_limit(frozen, traces) or (targeted and over_input(frozen, messages, input_bytes, traces)):
                raise ValueError("source_qa_input_capacity_exceeded")
            checkpoint(turn_id, token, calls=index+1, input_bytes=input_bytes,
                **({'traces': traces} if any(t.get('whole_document') or t.get('target_delivery') for t in traces) else {}),
                progress={"label": "生成回答中", "detail": f"第 {index+1} 次生成调用；使用本次已读取资料。"})  # reserve before outbound
            raw, terminal = "", {}
            last_check = 0.0
            attempt = {"messages": messages, "raw": "", "terminal": {}, "input_bytes": input_bytes,
                       "status": "failed"}
            if targeted:
                attempt["assembly_seconds"] = assembly_seconds
            if enhanced is not None:
                attempt["started_epoch"] = time.time()
            attempts.append(attempt)
            started = time.monotonic()
            try:
                async with asyncio.timeout(max(0.01, deadline-time.monotonic())):
                    async for event in stream_chat_completion_to_target(target, messages=messages,
                        tools=None, temperature=0.1, max_tokens=4096,
                        logical_call_id=f"source-qa:{turn_id}:{index}", emit_terminal_receipt=True):
                        if time.monotonic() - last_check > 0.25:
                            checkpoint(turn_id, token)
                            last_check = time.monotonic()
                        if event.type == "text":
                            if not raw:
                                attempt["first_content_seconds"] = time.monotonic()-started
                            raw += str(event.data or "")
                        elif event.type == "terminal_receipt":
                            terminal = dict(event.data or {})
            finally:
                attempt.update(raw=raw, terminal=terminal, elapsed_seconds=time.monotonic()-started)
                checkpoint(turn_id, token, audit_only=True, attempts=attempts, progress={"label": "生成调用结束", "detail": "完整接收" if terminal.get("stop_reason") in {"stop", "end_turn"} and not terminal.get("error_code") else "响应未完整接收", "elapsed_ms": (time.monotonic()-started)*1000})
            if terminal.get("stop_reason") not in {"stop", "end_turn"} or terminal.get("error_code"):
                raise ValueError("source_qa_transport_incomplete")
            try:
                delivered = None
                if partition or targeted:
                    from app.services.source_qa_partitions import visible_ids
                    delivered = visible_ids(messages)
                answer, name_fallback_used = parse_with_name_fallback(
                    raw, sources, frozen, name_fallback_answer, strict_ranges=not corrected and index != 2,
                    record_lookup_entry_ids=displayed_record_lookup_ids(frozen, messages),
                    can_correct=(not corrected and index + 1 < frozen["max_calls"]) if partition
                    else not (corrected or index == 2),
                    lenient=enhanced is None and not frozen.get("patient_record_context"),
                    **({"delivered_notes": target_notes(sources, json.loads(messages[-1]["content"]))}
                       if targeted else {}),
                    **({"delivered": delivered} if partition or targeted else {}))
            except ValueError as exc:
                if corrected or index == 2 or (partition and index + 1 == frozen["max_calls"]):
                    raise
                corrected = True
                progress(label="执行既有格式纠正", detail="响应未通过格式或已签发引用检查；尚未发布。")
                feedback = format_correction_feedback(frozen, raw, exc)
                continue
            attempt["status"] = "completed"
            if answer.get("body_quotes_escaped"):
                # Audit only: the raw output stays as received; record the repaired quotes.
                attempt["body_quotes_escaped"] = answer["body_quotes_escaped"]
                checkpoint(turn_id, token, audit_only=True, attempts=attempts)
            if name_fallback_used:
                progress(label="名称纠正未被采纳", detail="保留上一份合法回答并就地标注名称与引用不符。")
            parsed_answer = answer
            answer, name_feedback = (answer, None) if name_fallback_used or partition else name_citation_outcome(
                answer, frozen, sources, can_correct=not corrected and index < frozen["max_calls"] - 1)
            if name_feedback is not None:
                corrected = True
                name_fallback_answer = parsed_answer
                feedback = name_feedback
                progress(label="核对名称与引用", detail="名称未见于该句引用的原文；进行一次原生纠正。")
                continue
            if answer["kind"] == "lookup":
                if not has_documents:
                    raise ValueError("source_qa_lookup_unavailable")
                from app.services.source_qa_contract import record_lookup_ids
                requested_ids = (record_lookup_ids(answer['query'], displayed_record_lookup_ids(frozen, messages))
                    if frozen.get('patient_record_context') else [])
                lookup_trace = {}
                if requested_ids:
                    lookup_trace['record_lookup'] = record_lookup_delivery(requested_ids, sources, reason='read_not_completed')
                    traces.append(lookup_trace)  # Retain the request even if reading raises.
                cached = deferred_fact_lookup(answer['query'], deferred_facts)
                if frozen.get("retrieval_policy") in RETRIEVAL_POLICIES:
                    available, reason = lookup_capacity(budget, deadline,
                        supplemented=supplemented, call_index=index)
                    if cached is not None and reason in {'reading_actions_exhausted', 'reading_bytes_exhausted'}:
                        available = True
                    if not available or query_key(answer["query"]) in attempted_queries:
                        if requested_ids:
                            lookup_trace['record_lookup'] = record_lookup_delivery(requested_ids, sources,
                                reason=reason or 'same_query_already_retrieved')
                        traces.append({"lookup_not_executed": reason or "same_query_already_retrieved",
                            "budget": vars(budget).copy()})
                        supplemented = True
                        feedback = "本次已无可执行的补查。请仅用已提供的来源回答能确认的部分，并明确具体缺口；不要再次请求补查。"
                        checkpoint(turn_id, token, traces=traces, progress={"label":"未执行补查", "detail":"读取条件不足或同一查询已执行，继续依据已有资料回答。"})
                        if index < frozen["max_calls"] - 1:
                            continue
                        raise ValueError("source_qa_lookup_unavailable")
                    attempted_queries.add(query_key(answer["query"]))
                if supplemented or index == 2:
                    raise ValueError("source_qa_supplement_limit")
                supplemented = True
                checkpoint(turn_id, token, stage="supplementing", progress={"label":"开始补充检索与读取"})
                retrieval_started = time.monotonic()
                if cached is not None:
                    new_units, trace = cached
                    with get_conn() as conn:
                        revalidate(conn, frozen, {str(i):u for i,u in enumerate(new_units)}, deadline=deadline)
                else:
                    new_units, trace = await asyncio.to_thread(retrieve, frozen, answer["query"], budget, deadline, lambda: checkpoint(turn_id, token), list(sources.values()), progress=progress, supplement=True)
                if requested_ids:
                    lookup_trace.update(trace)
                    trace = lookup_trace
                else:
                    traces.append(trace)
                if enhanced is not None or frozen.get("target_delivery_policy"):
                    trace["elapsed_seconds"] = time.monotonic() - retrieval_started
                feedback = {"instruction": "补查已结束；用现有证据回答并明确剩余缺口，不再请求补查。"}
                if requested_ids:
                    # Give trial admission the same unread reasons as the final input.
                    trace['record_lookup'] = record_lookup_delivery(requested_ids, sources, new_units)
                delivered = admit_supplement(frozen, sources, new_units, traces, feedback, answerability=answerability)
                if requested_ids:
                    trace['record_lookup'] = record_lookup_delivery(requested_ids, sources, new_units)
                if frozen.get("supplement_input_policy") in SUPPLEMENT_INPUT_POLICIES:
                    trace["delivery"] = {"new_sources": delivered, "reason":
                        "supplement_input_capacity_exceeded" if new_units and not delivered else None}
                checkpoint(turn_id, token, sources=sources, traces=traces, budget=vars(budget), stage="generating")
                continue
            if answer["kind"] == "table":
                progress(stage="reading", label="读取并构造表格筛选结果")
                answer = await asyncio.to_thread(table_answer, turn_id, token, frozen, answer, sources, budget, deadline,
                    **({"delivered": delivered} if partition else {}))
            progress(stage="verifying", label="校验来源与准备发布", detail="执行来源身份和绑定检查，不代表独立语义审核。")
            if enhanced is not None:
                answer = await enhanced.finalize(answer, sources, deadline)
            finish(turn_id, token, answer, **({"error": enhanced.receipt["revision_reason"]} if enhanced is not None and answer is None else {}))
            return {"completed": answer is not None}
        raise ValueError("source_qa_call_limit")
    except Exception as exc:
        for trace in traces:
            for unread in trace.get('record_lookup', {}).get('unread', []):
                if unread['reason'] == 'read_not_completed':
                    unread['reason'] = type(exc).__name__ + ':' + str(exc)[:160]
        # Fail closed; never give the accepted turn to a new worker for free retry.
        try:
            checkpoint(turn_id, token, audit_only=True, attempts=attempts, sources=sources, traces=traces, budget=vars(budget))
        except ValueError:
            pass
        finish(turn_id, token, None, error=type(exc).__name__ + ":" + str(exc)[:160])
        return {"completed": False, "error": type(exc).__name__}
