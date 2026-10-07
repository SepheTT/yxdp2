from __future__ import annotations

from app.services.document_figure_text_access import exclude_figure_text_sql

from collections import defaultdict
from dataclasses import dataclass, field
import json
import re
import time
from typing import Any

from app.core.database import fetch_one, loads_json
from app.services.chat_artifact_service import validate_knowledge_grounding
from app.services.knowledge_source_projection_service import (
    HostReceiptRegistry,
    LOCATOR_KIND_CHUNK,
    LOCATOR_KIND_PAGE,
    LOCATOR_KIND_REFERENCE_FILE,
    RUNTIME_OWNER_WORKFLOW,
    SCOPE_SKILL_KB,
    USAGE_DETERMINISTIC,
    project_receipt_refs_with_usage,
)

WORKFLOW_TIMEOUT_SECONDS = 600


@dataclass
class NodeValue:
    value: Any
    lineage_refs: set[str] = field(default_factory=set)
    control_lineage_refs: set[str] = field(default_factory=set)


def _raise_node_failure(
    exc: Exception,
    *,
    trace: list[dict[str, Any]],
    node_id: str,
    node_type: str,
    started: float,
) -> None:
    trace.append({
        "node_id": node_id,
        "type": node_type,
        "status": "failed",
        "duration_ms": int((time.monotonic() - started) * 1000),
        "error": str(exc)[:500],
    })
    setattr(exc, "workflow_trace", list(trace))
    raise exc


def _check_cancelled(conn, run_id: str) -> None:
    row = fetch_one(
        conn,
        "SELECT status, cancel_requested_at FROM general_runs WHERE run_id = %s",
        (run_id,),
    )
    if row and (
        str(row.get("status") or "") in {"cancel_requested", "cancelled"}
        or bool(row.get("cancel_requested_at"))
    ):
        raise ValueError("CANCELLED")


def _extract_path(node_values: dict[str, NodeValue], ref: dict[str, Any]) -> NodeValue:
    node_id = str(ref.get("node_id") or "")
    path = str(ref.get("path") or "")
    source = node_values.get(node_id)
    if source is None or not re.fullmatch(r"\$(?:\.[A-Za-z_][A-Za-z0-9_]{0,63}){0,8}", path):
        raise ValueError("workflow_value_ref_invalid")
    value = source.value
    for part in path.split(".")[1:]:
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            value = None
            break
    return NodeValue(
        value=value,
        lineage_refs=set(source.lineage_refs),
        control_lineage_refs=set(source.control_lineage_refs),
    )


def _coerce_start_inputs(
    fields: list[dict[str, Any]],
    *,
    input_text: str,
    workflow_inputs: dict[str, Any] | None,
    runtime_file_ids: list[str],
) -> dict[str, Any]:
    declared_fields = fields or [{"key": "text", "type": "text", "required": True}]
    raw = dict(workflow_inputs or {})
    if not raw:
        try:
            decoded = json.loads(input_text)
        except (TypeError, ValueError):
            decoded = None
        if isinstance(decoded, dict):
            raw = decoded
        elif len(declared_fields) == 1:
            raw = {str(declared_fields[0].get("key") or "text"): input_text}
        else:
            raw = {"text": input_text}
    values: dict[str, Any] = {}
    allowed_files = {str(item) for item in runtime_file_ids}
    for field in declared_fields:
        key = str(field.get("key") or "")
        value = raw.get(key)
        if value is None or value == "":
            if field.get("required"):
                raise ValueError(f"workflow_input_required:{key}")
            values[key] = None
            continue
        field_type = str(field.get("type") or "text")
        if field_type == "number":
            try:
                number = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"workflow_input_invalid:{key}") from exc
            values[key] = int(number) if number.is_integer() else number
        elif field_type == "boolean":
            if isinstance(value, bool):
                values[key] = value
            elif str(value).strip().lower() in {"true", "1", "yes", "是"}:
                values[key] = True
            elif str(value).strip().lower() in {"false", "0", "no", "否"}:
                values[key] = False
            else:
                raise ValueError(f"workflow_input_invalid:{key}")
        elif field_type == "file":
            file_id = str(value)
            if file_id not in allowed_files:
                raise ValueError(f"workflow_input_file_not_resolved:{key}")
            values[key] = file_id
        else:
            values[key] = str(value)
    return values


def _render_prompt(template: str, inputs: dict[str, Any]) -> str:
    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        value = inputs.get(key)
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        return "" if value is None else str(value)

    return re.sub(r"\{\{\s*([A-Za-z][A-Za-z0-9_]*)\s*\}\}", replace, template)


def _evaluate_condition(left: Any, operator: str, right: Any) -> bool:
    if operator == "exists":
        return left is not None and left != "" and left != [] and left != {}
    if operator == "equals":
        return left == right
    if operator == "not_equals":
        return left != right
    if operator == "contains":
        if isinstance(left, (list, dict, str)):
            return right in left
        return False
    try:
        left_number = float(left)
        right_number = float(right)
    except (TypeError, ValueError):
        return False
    return {
        "gt": left_number > right_number,
        "gte": left_number >= right_number,
        "lt": left_number < right_number,
        "lte": left_number <= right_number,
    }.get(operator, False)


def _remint_child_grounding(
    conn,
    *,
    parent_skill_id: str,
    parent_run_id: str,
    child_run_id: str,
    frozen: dict[str, Any],
    user_id: str,
    is_admin: bool,
    registry: HostReceiptRegistry,
) -> set[str]:
    row = fetch_one(
        conn,
        """
        SELECT status, parent_run_id, skill_id, skill_version_id, trace_json
        FROM general_runs
        WHERE run_id = %s AND parent_run_id = %s
        """,
        (child_run_id, parent_run_id),
    )
    if (
        not row
        or str(row.get("status") or "") != "success"
        or str(row.get("skill_id") or "") != str(frozen.get("skill_id") or "")
        or str(row.get("skill_version_id") or "") != str(frozen.get("skill_version_id") or "")
    ):
        raise ValueError("workflow_child_grounding_mismatch")
    trace = loads_json(row.get("trace_json"), {})
    grounding = validate_knowledge_grounding(
        trace.get("knowledge_grounding") if isinstance(trace, dict) else None
    )
    if grounding is None:
        return set()

    from app.services.visibility_policy import visibility_where_for_files

    vis_sql, vis_params = visibility_where_for_files(
        user_id=user_id,
        is_admin=is_admin,
        table_alias="f",
    )
    reminted: set[str] = set()
    for source in grounding.get("sources") or []:
        document_id = str(source.get("document_id") or "")
        locator_kind = str(source.get("locator_kind") or "")
        doc = fetch_one(
            conn,
            f"""
            SELECT d.doc_id, d.doc_title, f.original_name,
                   d.active_parse_run_id, d.active_retrieval_projection_id
            FROM skill_kb_bindings skb
            JOIN kb_documents d ON d.doc_id = skb.doc_id
            JOIN files f ON f.file_id = d.source_file_id
            WHERE skb.skill_id = %s
              AND skb.enabled IS TRUE
              AND d.doc_id = %s
              AND f.lifecycle_status = 'active'
              AND {vis_sql}
            """,
            (parent_skill_id, document_id, *vis_params),
        )
        if not doc:
            raise ValueError("workflow_child_grounding_mismatch")
        source_parse_run_id = str(source.get("parse_run_id") or "").strip()
        source_projection_id = str(source.get("projection_id") or "").strip()
        if (
            not source_parse_run_id
            or not source_projection_id
            or source_parse_run_id
            != str(doc.get("active_parse_run_id") or "").strip()
            or source_projection_id
            != str(doc.get("active_retrieval_projection_id") or "").strip()
        ):
            raise ValueError("workflow_child_grounding_mismatch")
        chunk_id: str | None = None
        page_no: int | None = None
        excerpt: str | None = None
        evidence_text_hash: str | None = None
        if locator_kind == LOCATOR_KIND_CHUNK:
            requested_chunk = str(source.get("chunk_id") or "")
            from app.services.document_version_scope_service import active_version_predicate

            chunk = fetch_one(
                conn,
                f"""
                SELECT kb_chunk_id, page_no, chunk_text, evidence_text_hash
                FROM kb_chunks kc
                WHERE kc.doc_id = %s AND kc.kb_chunk_id = %s
                  AND kc.parse_run_id = %s AND kc.projection_id = %s
                  AND {active_version_predicate(alias="kc")}
                  AND {exclude_figure_text_sql("kc.source_ref_json")}
                """,
                (
                    document_id,
                    requested_chunk,
                    source_parse_run_id,
                    source_projection_id,
                ),
            )
            if not chunk:
                raise ValueError("workflow_child_grounding_mismatch")
            chunk_id = str(chunk["kb_chunk_id"])
            page_no = chunk.get("page_no")
            excerpt = str(chunk.get("chunk_text") or "")
            evidence_text_hash = str(chunk.get("evidence_text_hash") or "") or None
        elif locator_kind == LOCATOR_KIND_PAGE:
            page_no = source.get("page_no")
            if not isinstance(page_no, int) or page_no <= 0:
                raise ValueError("workflow_child_grounding_mismatch")
        elif locator_kind != LOCATOR_KIND_REFERENCE_FILE:
            raise ValueError("workflow_child_grounding_mismatch")
        receipt = registry.mint(
            document_id=document_id,
            document_name=str(doc.get("original_name") or doc.get("doc_title") or ""),
            usage=USAGE_DETERMINISTIC,
            runtime_owner=RUNTIME_OWNER_WORKFLOW,
            locator_kind=locator_kind,
            chunk_id=chunk_id,
            page_no=page_no,
            parse_run_id=source_parse_run_id,
            projection_id=source_projection_id,
            excerpt=excerpt,
            evidence_text_hash=evidence_text_hash,
            origin_run_id=child_run_id,
            channel="workflow_child",
        )
        reminted.add(receipt.source_ref)
    return reminted


def execute_general_workflow(
    conn,
    *,
    parent_skill_id: str,
    workflow_definition: dict[str, Any],
    input_text: str,
    user_id: str,
    is_admin: bool,
    parent_run_id: str,
    safe_mode: bool,
    runtime_file_ids: list[str] | None,
    model_override: str | None,
    temperature_override: float | None,
    lifecycle_enforcement: str,
    run_purpose: str,
    workflow_inputs: dict[str, Any] | None = None,
    progress_callback: Any | None = None,
    evidence_version: dict | None = None,
) -> dict[str, Any]:
    from app.services.general_workflow_service import (
        GENERAL_WORKFLOW_FORMAT,
        normalize_general_workflow_definition,
    )

    workflow = normalize_general_workflow_definition(workflow_definition)
    if workflow.get("format") != GENERAL_WORKFLOW_FORMAT:
        raise ValueError("runtime_unsupported")
    frozen_versions = workflow.get("frozen_versions")
    if not isinstance(frozen_versions, dict):
        raise ValueError("general_workflow_not_frozen")
    nodes = {
        str(node.get("id") or ""): node
        for node in workflow.get("nodes") or []
        if isinstance(node, dict) and node.get("id")
    }
    outgoing: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for edge in workflow.get("edges") or []:
        if isinstance(edge, dict) and edge.get("source") in nodes and edge.get("target") in nodes:
            outgoing[str(edge["source"])].append(edge)
    start_ids = [node_id for node_id, node in nodes.items() if node.get("type") == "start_input"]
    if len(start_ids) != 1:
        raise ValueError("general_workflow_invalid")

    deadline = time.monotonic() + WORKFLOW_TIMEOUT_SECONDS
    registry = HostReceiptRegistry(
        request_id=f"workflow:{parent_run_id}",
        run_id=parent_run_id,
        scope=SCOPE_SKILL_KB,
    )
    start_data = nodes[start_ids[0]].get("data") if isinstance(nodes[start_ids[0]].get("data"), dict) else {}
    node_values: dict[str, NodeValue] = {
        start_ids[0]: NodeValue(value=_coerce_start_inputs(
            list(start_data.get("fields") or []),
            input_text=input_text,
            workflow_inputs=workflow_inputs,
            runtime_file_ids=list(runtime_file_ids or []),
        ))
    }
    trace: list[dict[str, Any]] = [{"node_id": start_ids[0], "type": "start_input", "status": "success"}]
    current = start_ids[0]
    selected_output_refs: set[str] = set()
    active_control_refs: set[str] = set()
    result_floors = []

    while current:
        if time.monotonic() > deadline:
            raise ValueError("workflow_timeout")
        _check_cancelled(conn, parent_run_id)
        node = nodes[current]
        node_type = str(node.get("type") or "")
        data = node.get("data") if isinstance(node.get("data"), dict) else {}
        if node_type == "start_input":
            current = str(outgoing[current][0]["target"])
            continue
        started = time.monotonic()
        if progress_callback:
            progress_callback({
                "event_type": "progress",
                "status": "running",
                "label": str(data.get("label") or node_type),
                "payload": {"node_id": current, "node_type": node_type},
            })

        if node_type == "knowledge_retrieval":
            query = _extract_path(node_values, data["query_ref"])
            doc_ids = [str(item) for item in data.get("doc_ids") or []]
            from app.services.general_task_service import _build_skill_runtime_tools

            _, executors, _ = _build_skill_runtime_tools(
                conn,
                parent_skill_id,
                user_id=user_id,
                is_admin=is_admin,
                runtime_options={"kb_scope": {"doc_ids": doc_ids}},
                receipt_registry=registry,
                receipt_runtime_owner=RUNTIME_OWNER_WORKFLOW,
            )
            search = executors.get("search_skill_kb")
            if search is None:
                raise ValueError("workflow_retrieval_unavailable")
            try:
                payload = loads_json(search({"query": str(query.value or "")}, _run_id=parent_run_id), {})
            except Exception as exc:
                _raise_node_failure(exc, trace=trace, node_id=current, node_type=node_type, started=started)
            if payload.get("error"):
                _raise_node_failure(
                    ValueError("workflow_retrieval_failed"),
                    trace=trace,
                    node_id=current,
                    node_type=node_type,
                    started=started,
                )
            refs = {
                str(item.get("source_ref") or "")
                for item in (payload.get("results") or [])
                if isinstance(item, dict) and str(item.get("source_ref") or "")
            }
            hits = [dict(item) for item in (payload.get("results") or []) if isinstance(item, dict)]
            node_values[current] = NodeValue(
                value={
                    "text": "\n\n".join(str(item.get("content") or "") for item in hits if item.get("content")),
                    "hits": hits,
                    "source_refs": sorted(refs),
                },
                lineage_refs=query.lineage_refs | refs,
                control_lineage_refs=query.control_lineage_refs | active_control_refs,
            )
            next_edge = outgoing[current][0]
        elif node_type == "llm":
            inputs: dict[str, Any] = {}
            lineage: set[str] = set()
            controls: set[str] = set()
            for key, ref in (data.get("input_refs") or {}).items():
                resolved = _extract_path(node_values, ref)
                inputs[str(key)] = resolved.value
                lineage.update(resolved.lineage_refs)
                controls.update(resolved.control_lineage_refs)
            from app.services.general_task_service import _call_llm_raw

            try:
                output = _call_llm_raw(
                    "你是通用工作流中的一个受限 LLM 节点。只处理宿主传入的变量并完成节点任务。",
                    _render_prompt(str(data.get("prompt_template") or ""), inputs),
                    model=model_override or "",
                    temperature=temperature_override,
                    max_tokens=None,
                    source_context={
                        "source_kind": "general_run",
                        "source_id": parent_run_id,
                        "general_run_id": parent_run_id,
                    },
                )
            except Exception as exc:
                _raise_node_failure(exc, trace=trace, node_id=current, node_type=node_type, started=started)
            from app.services.common_result_exit_service import submit_result
            submitted = submit_result({'output': output}, registry=registry, refs=lineage,
                version=evidence_version, original_input=workflow_inputs or input_text, run_id=parent_run_id)
            result_floors.append(submitted['trace']['evidence_floor'])
            node_values[current] = NodeValue({"text": submitted['output']}, lineage, controls | active_control_refs)
            next_edge = outgoing[current][0]
        elif node_type == "skill":
            mapping: dict[str, Any] = {}
            lineage: set[str] = set()
            controls: set[str] = set()
            for key, ref in (data.get("input_mapping") or {}).items():
                resolved = _extract_path(node_values, ref)
                mapping[str(key)] = resolved.value
                lineage.update(resolved.lineage_refs)
                controls.update(resolved.control_lineage_refs)
            frozen = frozen_versions.get(current)
            if not isinstance(frozen, dict):
                raise ValueError("general_workflow_not_frozen")
            from app.services.general_workflow_service import _accessible_frozen_child

            child_version = _accessible_frozen_child(
                conn,
                frozen=frozen,
                user_id=user_id,
                is_admin=is_admin,
            )
            if not child_version:
                raise ValueError("workflow_child_version_not_found")
            from app.services.skill_run_service import _build_input_text, validate_inputs

            string_mapping = {
                key: json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
                for key, value in mapping.items()
            }
            if validate_inputs(dict(child_version), string_mapping):
                raise ValueError("workflow_child_input_invalid")
            child_input = _build_input_text(dict(child_version), string_mapping)
            from app.services.general_task_service import run_skill_sync

            try:
                child = run_skill_sync(
                    conn,
                    skill_id=str(frozen["skill_id"]),
                    version=dict(child_version),
                    input_text=child_input,
                    user_id=user_id,
                    is_admin=is_admin,
                    safe_mode=safe_mode,
                    runtime_file_ids=runtime_file_ids,
                    model_override=model_override,
                    temperature_override=temperature_override,
                    parent_run_id=parent_run_id,
                    # The parent graph froze this exact version while it was
                    # published. A later child release must not retarget or
                    # invalidate the frozen Workflow.
                    lifecycle_enforcement="allow_non_active",
                    run_purpose=run_purpose,
                    options_override={
                        "_source": "workflow",
                        "workflow_parent_run_id": parent_run_id,
                        "workflow_node_id": current,
                    },
                )
                child_run_id = str(child.get("run_id") or "")
                child_trace = child.get('trace') or {}
                child_trace = child_trace.get('agent_trace', child_trace) if isinstance(child_trace, dict) else {}
                if child_trace.get('result_submission'):
                    from app.services.common_result_exit_service import adopt_child_result
                    saved = fetch_one(conn, 'SELECT skill_id,skill_version_id,parent_run_id FROM general_runs WHERE run_id=%s', (child_run_id,))
                    if (not saved or saved.get('parent_run_id') != parent_run_id
                            or saved.get('skill_id') != frozen['skill_id']
                            or saved.get('skill_version_id') != frozen['skill_version_id']):
                        raise ValueError('workflow_child_grounding_mismatch')
                    child = adopt_child_result(child, run_id=child_run_id,
                        version_id=str(frozen['skill_version_id']), parent_version=evidence_version)
                    result_floors.append(child['trace']['evidence_floor'])
                else:
                    lineage.update(_remint_child_grounding(
                        conn,
                        parent_skill_id=parent_skill_id,
                        parent_run_id=parent_run_id,
                        child_run_id=child_run_id,
                        frozen=frozen,
                        user_id=user_id,
                        is_admin=is_admin,
                        registry=registry,
                    ))

            except Exception as exc:
                _raise_node_failure(exc, trace=trace, node_id=current, node_type=node_type, started=started)
            node_values[current] = NodeValue(
                {"text": child.get("output"), "run_id": child_run_id},
                lineage,
                controls | active_control_refs,
            )
            next_edge = outgoing[current][0]
        elif node_type == "condition":
            left = _extract_path(node_values, data["left"])
            if isinstance(data.get("right"), dict):
                right = _extract_path(node_values, data["right"])
                right_value = right.value
                controls = left.control_lineage_refs | right.control_lineage_refs | left.lineage_refs | right.lineage_refs
            else:
                right_value = data.get("right")
                controls = left.control_lineage_refs | left.lineage_refs
            branch = "yes" if _evaluate_condition(left.value, str(data.get("operator") or ""), right_value) else "no"
            active_control_refs.update(controls)
            node_values[current] = NodeValue(branch, set(), controls)
            next_edge = next(
                edge for edge in outgoing[current] if str(edge.get("sourceHandle") or "") == branch
            )
        elif node_type == "output":
            output_object: dict[str, Any] = {}
            primary_value: Any = ""
            controls: set[str] = set(active_control_refs)
            for field_spec in data.get("fields") or []:
                chosen: NodeValue | None = None
                for ref in field_spec.get("sources") or []:
                    if str(ref.get("node_id") or "") in node_values:
                        candidate = _extract_path(node_values, ref)
                        if chosen is not None:
                            raise ValueError("workflow_output_ambiguous")
                        chosen = candidate
                if chosen is None:
                    if field_spec.get("required") or field_spec.get("primary"):
                        raise ValueError("workflow_output_missing")
                    continue
                key = str(field_spec.get("key") or "")
                output_object[key] = chosen.value
                selected_output_refs.update(chosen.lineage_refs)
                controls.update(chosen.control_lineage_refs)
                if field_spec.get("primary"):
                    primary_value = chosen.value
            selected_output_refs.update(controls)
            output_text = primary_value if isinstance(primary_value, str) else json.dumps(primary_value, ensure_ascii=False)
            grounding = project_receipt_refs_with_usage(
                registry,
                selected_output_refs,
                usage=USAGE_DETERMINISTIC,
            )
            trace.append({
                "node_id": current,
                "type": node_type,
                "status": "success",
                "duration_ms": int((time.monotonic() - started) * 1000),
            })
            result: dict[str, Any] = {
                "status": "success",
                "output": output_text,
                "output_object": output_object,
                "error": None,
                "artifacts": [],
                "warnings": [],
                "workflow_trace": trace,
            }
            if grounding.get("sources"):
                result["knowledge_grounding"] = grounding
            from app.services.common_result_exit_service import inherit_floors
            return inherit_floors(result, result_floors)
        else:
            raise ValueError("runtime_unsupported")

        trace.append({
            "node_id": current,
            "type": node_type,
            "status": "success",
            "duration_ms": int((time.monotonic() - started) * 1000),
            **({"branch": node_values[current].value} if node_type == "condition" else {}),
            **({"child_run_id": child_run_id} if node_type == "skill" else {}),
        })
        _check_cancelled(conn, parent_run_id)
        current = str(next_edge.get("target") or "")

    raise ValueError("workflow_output_not_reached")
