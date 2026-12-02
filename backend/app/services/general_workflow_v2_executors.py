"""The thirteen ``general_workflow_v2`` node executors.

Every executor here only calls services that already exist: the file/document
readers, ``_build_skill_runtime_tools → search_skill_kb``, the general_task LLM
route, ``run_skill_sync`` for child Skill runs and the single shared managed
external operation executor.  There is deliberately no second retriever, no
second HTTP client, no second Skill runtime and no second grounding validator.

Executors are pure with respect to run state: they read the values upstream
nodes really produced and return a :class:`NodeResult`.  They never write
``general_runs``, ``general_run_events`` or the checkpoint — the Coordinator is
the single writer.

Three provenance facts are tracked separately for every value, exactly as the
frozen contract requires:

* the value itself, so downstream nodes see real data;
* the knowledge ``source_ref``s that value carries (per list element and per
  object field, so filtering or picking one field narrows the sources); and
* *control* refs — what a condition actually decided on — which travel only
  along the branch that was really taken.
"""

from __future__ import annotations

from app.services.general_run_persistence import execute_run_write as execute

from copy import deepcopy
from app.llm.provider_quota import find_quota_error, ProviderQuotaExhausted, CODE as QUOTA_CODE

from app.services.document_figure_text_access import exclude_figure_text_sql

import json
import hashlib
import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


class ObservedLlmText(str):
    """String-compatible transport metadata; existing mock/caller text stays valid."""
    def __new__(cls, text, *, response=None, requested_output=None):
        value = super().__new__(cls, text)
        value.limit_hits = []
        response = response or {}
        if response.get('choices', [{}])[0].get('finish_reason') == 'length':
            from app.services.runtime_limit_visibility import safe_hit as hit
            value.limit_hits.append(hit('output_cap', limit_key='workflow.llm.output_tokens',
                used=(response.get('usage') or {}).get('completion_tokens'), measurement='actual',
                source='unknown', effect='incomplete', phase='submit',
                constraints=[dict(key='requested_max_tokens', value=requested_output, source='skill_declared')],
                unfinished=[dict(kind='unsubmitted', known=False, unknown_reason='model_output_truncated')]))
        return value

from app.core.database import dumps_json, fetch_all, fetch_one, loads_json
from app.services.general_workflow_v2_registry import (
    CASE_PORT_PREFIX,
    DEFAULT_OUTPUT_PORT,
    ELSE_OUTPUT_PORT,
    MAX_ITERATION_ITEMS,
    START_FIELD_TYPES,
    TYPE_BOOLEAN,
    TYPE_ENUM,
    TYPE_ENCOUNTER,
    TYPE_FILE,
    TYPE_NUMBER,
    TYPE_TEXT,
)
from app.services.knowledge_source_projection_service import (
    HostReceiptRegistry,
    RUNTIME_OWNER_WORKFLOW,
    SourceReceipt,
)

logger = logging.getLogger(__name__)

# -- limits ----------------------------------------------------------------
# Node trace and inter-node text stay bounded: a checkpoint must never inline
# an unbounded document, an unbounded model answer or a business payload.
MAX_RETRIEVAL_TEXT_CHARS = 60000
from app.services.tool_runtime.kb_delivery import MAX_KB_CHUNK_CHARS, delivered_text
MAX_HIT_EXCERPT_CHARS = MAX_KB_CHUNK_CHARS
MAX_DOCUMENT_TEXT_CHARS = 16000
MAX_TRACE_TEXT_CHARS = 400
MAX_TRACE_HITS = 10
MAX_TRACE_ITEMS = 20
MAX_DOCUMENT_LIST_FILES = 50

_TEMPLATE_VAR_RE = re.compile(r"\{\{\s*([A-Za-z][A-Za-z0-9_]{0,63})\s*\}\}")


# -- thread-safe run registry ---------------------------------------------
class WorkflowReceiptRegistry(HostReceiptRegistry):
    """Run-scoped receipt registry safe for concurrent retrieval nodes.

    V2 lets two side-effect-free ``knowledge_retrieval`` nodes run at the same
    time, and both mint into this one registry.  The base class derives the next
    ``source_ref`` from ``len(receipts)``, so two threads could mint the same ref
    and silently rebind one source onto another.  Minting and access logging are
    therefore serialised here; reads stay lock-free.
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._mint_lock = threading.Lock()

    def mint(self, **kwargs: Any) -> SourceReceipt:
        with self._mint_lock:
            # The workflow host, not a hit/model field, owns this run identity.
            # Preserve explicit origins so restored/foreign receipts still fail
            # the delivery gate instead of silently acquiring a new identity.
            if kwargs.get('runtime_owner') == RUNTIME_OWNER_WORKFLOW:
                kwargs.setdefault('origin_run_id', self.run_id)
            return super().mint(**kwargs)

    def record_access(self, **kwargs: Any) -> dict[str, Any]:
        with self._mint_lock:
            return super().record_access(**kwargs)


# -- values ----------------------------------------------------------------
@dataclass(frozen=True)
class RuntimeValue:
    """One resolved value plus the knowledge sources it actually carries."""

    value: Any
    refs: frozenset[str] = frozenset()
    # Aligned with ``value`` when it is a list; ``None`` when per-element
    # provenance is not known (then the whole-value refs apply).
    element_refs: tuple[frozenset[str], ...] | None = None
    # Per-object-field provenance.  ``merge.wait_all`` sets it so that reading
    # one branch's field does not drag in the other branch's sources.
    field_refs: dict[str, frozenset[str]] | None = None

    def all_refs(self) -> frozenset[str]:
        collected = set(self.refs)
        for group in self.element_refs or ():
            collected.update(group)
        for group in (self.field_refs or {}).values():
            collected.update(group)
        return frozenset(collected)


class NodeFailure(Exception):
    """A node-level failure carrying one stable, user-safe error code."""

    def __init__(self, code: str, message: str = "", *, retryable: bool = False) -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.retryable = retryable


class RunCancelled(Exception):
    """The run was cancelled; the Coordinator turns this into a terminal state."""


@dataclass
class NodeResult:
    """The one shape every executor returns."""

    status: str = "success"
    outputs: dict[str, RuntimeValue] = field(default_factory=dict)
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # Which control output ports carry the run forward.  Only ``condition``
    # narrows this; every other node activates its single ``default`` port.
    active_ports: tuple[str, ...] = (DEFAULT_OUTPUT_PORT,)
    # Sources this node's *branch decision* rests on.  They travel down the
    # activated port only, so a branch that was not taken never shows them.
    control_refs: frozenset[str] = frozenset()
    # ``merge`` composes its inputs' own provenance, so re-adding the ambient
    # control refs of every arriving branch would cross-wire independent ones.
    inherits_control_refs: bool = True
    trace: dict[str, Any] = field(default_factory=dict)

    @property
    def source_refs(self) -> frozenset[str]:
        refs: set[str] = set()
        for item in self.outputs.values():
            refs.update(item.all_refs())
        return frozenset(refs)


# -- execution context -----------------------------------------------------
@dataclass
class ExecutionContext:
    """Everything an executor may touch, resolved by the host up front."""

    parent_skill_id: str
    parent_run_id: str
    user_id: str
    is_admin: bool
    run_purpose: str
    safe_mode: bool
    lifecycle_enforcement: str
    registry: HostReceiptRegistry
    manifest: dict[str, Any]
    runtime_file_ids: list[str]
    runtime_files: list[dict[str, Any]]
    workflow_inputs: dict[str, Any] | None
    input_text: str
    runtime_options: dict[str, Any]
    # The one host-resolved external write mode for this whole run.  Derived
    # from the persisted run purpose, never from a caller flag alone.
    evidence_version: dict = field(default_factory=dict)
    original_documents: dict[str, dict] = field(default_factory=dict)
    external_write_test_mode: str = "real"
    # A short-lived DB connection per executor call.  Concurrent executors must
    # never share the Coordinator's transaction.
    conn_factory: Callable[[], Any] = None  # type: ignore[assignment]
    # Every external write in the run is serialised behind this lock, so a
    # fan-out or an iteration body can never interleave two outbound writes.
    write_lock: threading.Lock = field(default_factory=threading.Lock)
    document_section_definition: dict | None = None
    workspace_material: dict | None = None
    workspace_binding: dict | None = None
    document_section_floor: dict | None = None
    user_table_definition: dict | None = None
    # Host-frozen encounter batch: its check_records loop follows BATCH_OBJECT_MAX.
    encounter_batch_active: bool = False
    user_table_item: dict | None = None
    user_table_passages: tuple = ()
    user_table_deliveries: tuple = ()
    user_table_calls: list = field(default_factory=list)
    user_table_child: dict = field(default_factory=dict)
    user_table_stop: threading.Event | None = None
    table_marker: dict | None = None
    table_item_deadline: float = 0.0
    table_store_failed: bool = False
    table_stop: threading.Event | None = None
    table_stop_errors: list = field(default_factory=list)
    table_journal_drain: Callable | None = None
    llm_invoke_factory: Callable | None = None
    deadline: float = 0.0
    # One immutable chat target for the whole run; see ``llm_invoke``.
    llm_invoke: Callable[..., str] | None = None
    # Set by the Coordinator; the iteration executor reuses the same scheduler.
    run_iteration_body: Callable[..., Any] | None = None
    cancel_check: Callable[[], None] | None = None
    budget_check: Callable[[], None] | None = None
    # Non-raising cancel read, safe to call from a watchdog thread.
    cancel_probe: Callable[[], bool] | None = None

    def check_budget(self) -> None:
        if self.cancel_check is not None:
            self.cancel_check()
        if self.budget_check is not None:
            self.budget_check()


# -- value reference resolution -------------------------------------------
class ValueResolver:
    """Resolves ValueRefs against the values nodes have actually produced."""

    def __init__(
        self,
        outputs: dict[str, dict[str, RuntimeValue]],
        *,
        iteration_vars: dict[str, RuntimeValue] | None = None,
        parent: "ValueResolver | None" = None,
    ) -> None:
        self.outputs = outputs
        self.iteration_vars = iteration_vars or {}
        self.parent = parent

    def lookup(self, node_id: str, output_key: str) -> RuntimeValue | None:
        node_outputs = self.outputs.get(node_id)
        if node_outputs is None:
            return self.parent.lookup(node_id, output_key) if self.parent else None
        if output_key not in node_outputs:
            return None
        return node_outputs[output_key]

    def resolve(self, ref: Any, *, field_name: str) -> RuntimeValue:
        if not isinstance(ref, dict):
            raise NodeFailure("workflow_value_ref_invalid", f"{field_name} 不是合法的取值引用")
        scope = ref.get("scope")
        if scope == "iteration":
            key = str(ref.get("output_key") or "")
            base = self.iteration_vars.get(key)
            if base is None:
                raise NodeFailure(
                    "workflow_value_ref_invalid",
                    f"{field_name} 引用了当前不可用的逐项变量",
                )
        elif scope == "node":
            node_id = str(ref.get("node_id") or "")
            output_key = str(ref.get("output_key") or "")
            base = self.lookup(node_id, output_key)
            if base is None:
                # The referenced step is on a branch this run never took, or it
                # produced no such output.  Never guess a value here.
                raise NodeFailure(
                    "workflow_value_ref_unreachable",
                    f"{field_name} 引用的步骤在本次运行中没有产生结果",
                )
        else:
            raise NodeFailure("workflow_value_ref_invalid", f"{field_name} 使用了不支持的引用范围")
        return _walk_path(base, ref.get("path") or [], field_name=field_name)

    def has_value(self, ref: Any) -> bool:
        if not isinstance(ref, dict) or ref.get("scope") != "node":
            return False
        return self.lookup(str(ref.get("node_id") or ""), str(ref.get("output_key") or "")) is not None


def _walk_path(base: RuntimeValue, path: Any, *, field_name: str) -> RuntimeValue:
    current = base
    for segment in path or []:
        value = current.value
        if isinstance(segment, bool) or not isinstance(segment, (int, str)):
            raise NodeFailure("workflow_value_ref_invalid", f"{field_name} 的取值路径不合法")
        if isinstance(segment, int):
            if not isinstance(value, list) or not 0 <= segment < len(value):
                raise NodeFailure(
                    "workflow_value_ref_invalid",
                    f"{field_name} 的取值路径指向了不存在的列表项",
                )
            element_refs = current.element_refs
            refs = element_refs[segment] if element_refs and segment < len(element_refs) else current.refs
            current = RuntimeValue(value=value[segment], refs=refs)
            continue
        if not isinstance(value, dict) or segment not in value:
            raise NodeFailure(
                "workflow_value_ref_invalid",
                f"{field_name} 的取值路径指向了不存在的字段",
            )
        # Field-level provenance wins when the producer declared it; otherwise
        # the whole value's refs still apply.
        field_refs = current.field_refs
        refs = field_refs.get(segment, frozenset()) if field_refs is not None else current.refs
        current = RuntimeValue(value=value[segment], refs=refs)
    return current


def _refs_of(values: list[RuntimeValue]) -> frozenset[str]:
    refs: set[str] = set()
    for item in values:
        refs.update(item.refs)
    return frozenset(refs)


def _summary_text(value: Any, limit: int = MAX_TRACE_TEXT_CHARS) -> str:
    """Bounded, user-safe rendering of one value for the checkpoint."""

    if value is None:
        return ""
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except (TypeError, ValueError):  # pragma: no cover - defensive
            text = str(value)
    return text[:limit]


def outputs_summary(outputs: dict[str, RuntimeValue]) -> dict[str, Any]:
    """Reopen-oriented projection: every output key, bounded, plus its sources."""

    summary: dict[str, Any] = {}
    for key, item in outputs.items():
        entry: dict[str, Any] = {"preview": _summary_text(item.value)}
        if isinstance(item.value, list):
            entry["count"] = len(item.value)
        refs = sorted(item.all_refs())
        if refs:
            entry["source_refs"] = refs[:MAX_TRACE_ITEMS]
        summary[key] = entry
    return summary


# -- 1. start_input --------------------------------------------------------
def exec_start_input(ctx: ExecutionContext, node: dict[str, Any], resolver: ValueResolver) -> NodeResult:
    config = node.get("config") or {}
    fields = [item for item in (config.get("fields") or []) if isinstance(item, dict)]
    raw = dict(ctx.workflow_inputs or {})
    if not raw:
        try:
            decoded = json.loads(ctx.input_text)
        except (TypeError, ValueError):
            decoded = None
        if isinstance(decoded, dict):
            raw = decoded
        elif len(fields) == 1 and str(fields[0].get("type") or "") == TYPE_TEXT:
            # A single text field is the only shape a bare prompt can fill
            # unambiguously; every other type needs a typed input.
            raw = {str(fields[0].get("key") or ""): ctx.input_text}
    allowed_files = {str(item) for item in ctx.runtime_file_ids}

    outputs: dict[str, RuntimeValue] = {}
    provided: list[str] = []
    for spec in fields:
        key = str(spec.get("key") or "")
        declared = str(spec.get("type") or "")
        value = raw.get(key)
        if value is None or value == "" or value == []:
            if spec.get("required"):
                raise NodeFailure("workflow_input_invalid", f"缺少必填项：{spec.get('label') or key}")
            outputs[key] = RuntimeValue(value=None)
            continue
        outputs[key] = RuntimeValue(value=_coerce_start_value(spec, declared, value, allowed_files))
        provided.append(key)
    return NodeResult(
        outputs=outputs,
        trace={
            "field_keys": [str(item.get("key") or "") for item in fields],
            "provided_field_keys": provided,
        },
    )


def _coerce_start_value(spec: dict[str, Any], declared: str, value: Any, allowed_files: set[str]) -> Any:
    """Accept only values that already match the declared type.

    V2 does not do implicit runtime string conversion: ``"12"`` is not a number
    and ``"true"`` is not a boolean.  Text is produced by ``template_transform``,
    which is the one explicit textualisation boundary in the frozen contract.
    """

    if declared in (TYPE_ENCOUNTER, 'list<encounter>'):
        from app.services.workflow_v2_encounter_input import encounter_value, encounter_list
        try:
            return (encounter_list if declared == 'list<encounter>' else encounter_value)(value)
        except ValueError as exc:
            raise NodeFailure('workflow_input_invalid', str(exc)) from exc
    label = str(spec.get("label") or spec.get("key") or "")
    if declared not in START_FIELD_TYPES:
        raise NodeFailure("workflow_input_invalid", f"{label} 使用了不支持的类型")
    if declared == TYPE_NUMBER:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise NodeFailure("workflow_input_invalid", f"{label} 需要一个数字")
        return value
    if declared == TYPE_BOOLEAN:
        if not isinstance(value, bool):
            raise NodeFailure("workflow_input_invalid", f"{label} 需要是或否")
        return value
    if declared == TYPE_ENUM:
        options = [str(item) for item in (spec.get("options") or [])]
        if not isinstance(value, str) or value not in options:
            raise NodeFailure("workflow_input_invalid", f"{label} 只能是：{', '.join(options)}")
        return value
    if declared == TYPE_FILE:
        if not isinstance(value, str):
            raise NodeFailure("workflow_input_invalid", f"{label} 需要一个文件")
        if value not in allowed_files:
            raise NodeFailure("workflow_input_file_unreadable", f"{label} 的文件在本次运行中不可读")
        return value
    if declared == "list<file>":
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            raise NodeFailure("workflow_input_invalid", f"{label} 需要一组文件")
        missing = [item for item in value if item not in allowed_files]
        if missing:
            raise NodeFailure("workflow_input_file_unreadable", f"{label} 中有文件在本次运行中不可读")
        return list(value)
    if not isinstance(value, str):
        raise NodeFailure("workflow_input_invalid", f"{label} 需要一段文本")
    return value


# -- 2. document_extract ---------------------------------------------------
def exec_document_extract(ctx: ExecutionContext, node: dict[str, Any], resolver: ValueResolver) -> NodeResult:
    config = node.get("config") or {}
    mode = str(config.get("input_mode") or "")
    resolved = resolver.resolve(config.get("file_ref"), field_name="file_ref")
    with ctx.conn_factory() as conn:
        if mode == "single":
            file_id = str(resolved.value or "")
            text, metadata = _extract_one_document(ctx, conn, file_id)
            if file_id in ctx.runtime_file_ids:
                from app.services.evidence_floor_service import original_records
                ctx.original_documents[hashlib.sha256(text.encode()).hexdigest()] = original_records(text)
            return NodeResult(
                outputs={
                    "text": RuntimeValue(value=text),
                    "metadata": RuntimeValue(value=metadata),
                },
                trace={
                    "input_mode": mode,
                    "file_count": 1,
                    "text_length": len(text),
                    "files": [metadata],
                    'limit_hits': metadata.get('limit_hits', []),
                },
            )
        file_ids = resolved.value if isinstance(resolved.value, list) else None
        if file_ids is None:
            raise NodeFailure("workflow_document_unreadable", "读取文档需要一组文件")
        if len(file_ids) > MAX_DOCUMENT_LIST_FILES:
            error = NodeFailure(
                "workflow_document_unreadable",
                f"一次最多读取 {MAX_DOCUMENT_LIST_FILES} 个文件",
            )
            from app.services.runtime_limit_visibility import safe_hit as hit
            error.limit_hits=[hit('object_count_cap',phase='read',limit_key='workflow.file_count',
                effective_value=MAX_DOCUMENT_LIST_FILES,used=0,attempted=len(file_ids),unit='objects',
                source='platform_default',measurement='actual',effect='incomplete',
                owner=dict(node_id=node.get('id')),unfinished=[dict(kind='not_started',known=True,
                    scope_ref=dict(file_ids=[str(fid) for fid in file_ids]),remaining=len(file_ids))])]
            raise error
        items: list[dict[str, Any]] = []
        total = 0
        for file_id in file_ids:
            ctx.check_budget()
            text, metadata = _extract_one_document(ctx, conn, str(file_id))
            if str(file_id) in ctx.runtime_file_ids:
                from app.services.evidence_floor_service import original_records
                ctx.original_documents[hashlib.sha256(text.encode()).hexdigest()] = original_records(text)
            total += len(text)
            items.append({"text": text, "metadata": metadata})
    return NodeResult(
        outputs={"items": RuntimeValue(value=items)},
        trace={
            "input_mode": mode,
            "file_count": len(items),
            "text_length": total,
            "files": [item["metadata"] for item in items][:MAX_TRACE_ITEMS],
            'limit_hits': [entry for item in items for entry in item['metadata'].get('limit_hits', [])],
        },
    )


def _document_window(text, metadata, *, original_chars=None):
    """The text port is a bounded prefix; source safety and capacity stay separate."""
    from app.services.runtime_limit_visibility import safe_hit as hit
    original = len(text) if original_chars is None else original_chars
    delivered = text[:MAX_DOCUMENT_TEXT_CHARS]
    metadata.update(original_chars=original, delivered_chars=len(delivered),
        truncated=original > len(delivered))
    if metadata['truncated']:
        metadata['limit_hits'] = [hit('read_window_cap', limit_key='document_extract.max_chars',
            effective_value=MAX_DOCUMENT_TEXT_CHARS, used=len(delivered), attempted=original,
            phase='read', measurement='actual', source='platform_default', effect='incomplete',
            owner=dict(file_id=metadata['file_id']), unfinished=[dict(kind='unread',
                scope_ref=dict(file_id=metadata['file_id']), range=dict(start=len(delivered), end=original),
                expected=original, delivered=len(delivered), remaining=original-len(delivered), known=True)])]
    return delivered, metadata


def _extract_one_document(ctx: ExecutionContext, conn: Any, file_id: str) -> tuple[str, dict[str, Any]]:
    """Read one already-resolved run file.  Never triggers a KB write."""

    if file_id not in {str(item) for item in ctx.runtime_file_ids}:
        raise NodeFailure("workflow_document_unreadable", "该文件不属于本次运行或不可读")
    row = next(
        (item for item in ctx.runtime_files if str(item.get("file_id") or "") == file_id),
        None,
    )
    if row is None:
        raise NodeFailure("workflow_document_unreadable", "该文件在本次运行中未解析成功")
    file_name = str(row.get("original_name") or row.get("storage_key") or "")
    doc = fetch_one(
        conn,
        "SELECT doc_id, total_pages, parse_status FROM kb_documents "
        "WHERE source_file_id = %s AND is_searchable IS TRUE",
        (file_id,),
    )
    metadata: dict[str, Any] = {
        "file_id": file_id,
        "file_name": file_name,
        "page_count": None,
        "parse_status": "unknown",
    }
    doc_id = str((doc or {}).get("doc_id") or "")
    if doc_id:
        metadata["page_count"] = doc.get("total_pages")
        metadata["parse_status"] = str(doc.get("parse_status") or "unknown")
    from app.services.document_table_page_safety_service import (
        read_degraded_safe_text,
    )

    safe = read_degraded_safe_text(conn, file_id, max_chars=MAX_DOCUMENT_TEXT_CHARS)
    if safe["state"] in {"degraded", "indeterminate"}:
        metadata["source_safety_state"] = safe["state"]
        metadata["warnings"] = safe["warnings"]
        metadata["excluded_page_numbers"] = safe["excluded_page_numbers"]
        metadata["parse_status"] = "success" if safe["state"] == "degraded" else "omitted"
        return _document_window(str(safe.get('content') or ''), metadata,
            original_chars=safe.get('original_chars'))
    if doc_id:
        from app.services.document_version_scope_service import active_version_predicate

        active = active_version_predicate(alias="kc") + " AND " + exclude_figure_text_sql("kc.source_ref_json")
        chunks = fetch_all(
            conn,
            f"SELECT kc.chunk_order, kc.chunk_text FROM kb_chunks kc "
            f"WHERE kc.doc_id = %s AND {active} ORDER BY kc.chunk_order",
            (doc_id,),
        )
        if chunks:
            text = "\n\n".join(str(item.get("chunk_text") or "") for item in chunks)
            return _document_window(text, metadata)

    inline = fetch_one(conn, "SELECT inline_context FROM files WHERE file_id = %s", (file_id,))
    stored = str((inline or {}).get("inline_context") or "")
    if stored:
        metadata["parse_status"] = "inline"
        return _document_window(stored, metadata)
    if Path(file_name).suffix.lower() == ".pdf":
        raise NodeFailure("workflow_document_not_parsed", f"{file_name} 尚未完成解析")
    try:
        from app.core.storage import require_local_path
        from app.services.ingest_service import extract_inline_context

        delivery = {}
        text = extract_inline_context(require_local_path(row), max_chars=MAX_DOCUMENT_TEXT_CHARS,
            delivery=delivery)
    except Exception as exc:  # noqa: BLE001 - the concrete reader error is host-internal
        if find_quota_error(exc): raise find_quota_error(exc)
        logger.warning("workflow_v2 document read failed for %s: %s", file_id, exc)
        raise NodeFailure("workflow_document_extract_failed", f"{file_name} 读取失败") from exc
    if not text:
        raise NodeFailure("workflow_document_not_parsed", f"{file_name} 没有可用文本")
    metadata["parse_status"] = "inline"
    return _document_window(text[:delivery['delivered_chars']] if delivery.get('truncated') else text,
        metadata, original_chars=delivery.get('original_chars'))


# -- 2b. grounded_structure_extract --------------------------------------
def exec_grounded_structure_extract(
    ctx: ExecutionContext,
    node: dict[str, Any],
    resolver: ValueResolver,
) -> NodeResult:
    config = node.get("config") or {}
    resolved = resolver.resolve(config.get("file_ref"), field_name="file_ref")
    file_id = str(resolved.value or "")
    if not file_id:
        raise NodeFailure("workflow_grounded_extraction_invalid", "请选择一个可读取的文件")
    if config.get("exact_only") is not True:
        raise NodeFailure("workflow_grounded_extraction_invalid", "该节点固定要求精确原文校验")
    ctx.check_budget()
    with ctx.conn_factory() as conn:
        source_units, source_scope = _grounded_source_units_for_file(ctx, conn, file_id)
    scope = str(config.get("scope") or "custom")
    allowed_fact_types = {
        "medication": {"medication"},
        "lab": {"lab"},
        "diagnosis": {"diagnosis"},
        "guideline": {"recommendation", "condition", "exception"},
        "custom": {"medication", "lab", "diagnosis", "recommendation", "condition", "exception", "custom"},
    }[scope]
    if not source_units:
        empty_fact_set = {
            "schema_version": "grounded_fact_set/v1",
            "source_scope": {
                **source_scope,
                "schema_ref": str(config.get("schema_ref") or ""),
                "scope": scope,
            },
            "extractor": {
                "engine": "current",
                "engine_version": "not_invoked",
                "model_registry_snapshot": {},
                "prompt_hash": "",
                "schema_hash": "",
                "extraction_passes": 0,
            },
            "coverage": {
                "eligible_units": 0,
                "processed_units": 0,
                "failed_units": 0,
                "eligible_chars": 0,
                "processed_chars": 0,
                "complete": False,
            },
            "facts": [],
            "unresolved": [{"reason_code": "source_omitted_for_safety"}],
            "warnings": list(source_scope.get("warnings") or []),
        }
        return NodeResult(
            outputs={
                "object": RuntimeValue(value=empty_fact_set),
                "records": RuntimeValue(value=[]),
                "source_refs": RuntimeValue(value=[]),
                "coverage": RuntimeValue(value=empty_fact_set["coverage"]),
                "unresolved": RuntimeValue(value=empty_fact_set["unresolved"]),
            },
            trace={
                "scope": scope,
                "file_count": 1,
                "eligible_units": 0,
                "processed_units": 0,
                "verified_fact_count": 0,
                "review_required_count": 0,
                "source_ref_count": 0,
                "coverage_complete": False,
                "warnings": list(source_scope.get("warnings") or []),
            },
        )
    try:
        from app.services.grounded_extraction import GroundedExtractionError, extract_grounded_fact_set

        fact_set = extract_grounded_fact_set(
            source_units=source_units,
            source_scope={
                **source_scope,
                "schema_ref": str(config.get("schema_ref") or ""),
                "scope": scope,
            },
            task_name="grounded_structure_extract",
            source_context={
                "source_kind": "general_run",
                "source_id": ctx.parent_run_id,
                "run_id": ctx.parent_run_id,
                "user_id": ctx.user_id,
                "file_id": file_id,
            },
            mode="interactive",
        )
    except GroundedExtractionError as exc:
        code = str(exc)
        if "budget" in code:
            raise NodeFailure("workflow_grounded_extraction_budget_exceeded", "文件超出本次结构化抽取预算") from exc
        if "registry" in code:
            raise NodeFailure(
                "workflow_grounded_extraction_unavailable",
                "结构化事实抽取尚未配置可用模型",
                retryable=True,
            ) from exc
        if "scope_unsupported" in code:
            raise NodeFailure(
                "workflow_grounded_extraction_invalid",
                "当前抽取引擎不支持所选事实范围",
            ) from exc
        raise NodeFailure("workflow_grounded_extraction_failed", "结构化事实抽取失败") from exc
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        logger.warning("workflow grounded extraction failed file_id=%s error=%s", file_id, type(exc).__name__)
        raise NodeFailure("workflow_grounded_extraction_failed", "结构化事实抽取失败") from exc

    scoped_facts = [fact for fact in fact_set.facts if fact.fact_type in allowed_fact_types]
    verified_facts = [fact for fact in scoped_facts if fact.status == "verified" and fact.source_refs]
    omitted_facts = [fact for fact in scoped_facts if fact not in verified_facts]
    # exact_only is an execution contract, not a UI hint. Downstream ports may
    # contain only facts that passed the exact span verifier. Keep redacted
    # diagnostics for review without forwarding unverified model text.
    fact_set.unresolved.extend(
        {
            "fact_id": fact.fact_id,
            "fact_type": fact.fact_type,
            "reason_code": "exact_verification_required",
            "alignment_status": fact.alignment_status,
            "reason_codes": list(fact.reason_codes),
        }
        for fact in omitted_facts
    )
    fact_set.facts = verified_facts
    records = [fact.model_dump(mode="json") for fact in verified_facts]
    source_refs = sorted(
        {
            ref.locator.runtime_source_key
            or ref.locator.unit_id
            for fact in verified_facts
            for ref in fact.source_refs
        }
    )
    verified = len(verified_facts)
    review_required = len(omitted_facts)
    return NodeResult(
        outputs={
            "object": RuntimeValue(value=fact_set.model_dump(mode="json")),
            "records": RuntimeValue(value=records),
            "source_refs": RuntimeValue(value=source_refs),
            "coverage": RuntimeValue(value=fact_set.coverage.model_dump(mode="json")),
            "unresolved": RuntimeValue(value=list(fact_set.unresolved)),
        },
        trace={
            "scope": scope,
            "file_count": 1,
            "eligible_units": fact_set.coverage.eligible_units,
            "processed_units": fact_set.coverage.processed_units,
            "verified_fact_count": verified,
            "review_required_count": review_required,
            "source_ref_count": len(source_refs),
            "coverage_complete": fact_set.coverage.complete,
        },
    )


def _grounded_source_units_for_file(
    ctx: ExecutionContext,
    conn: Any,
    file_id: str,
) -> tuple[list[Any], dict[str, Any]]:
    if file_id not in {str(item) for item in ctx.runtime_file_ids}:
        raise NodeFailure("workflow_grounded_extraction_invalid", "该文件不属于本次运行或不可读")
    row = next(
        (item for item in ctx.runtime_files if str(item.get("file_id") or "") == file_id),
        None,
    )
    if row is None:
        raise NodeFailure("workflow_grounded_extraction_invalid", "该文件在本次运行中不可读")
    file_record = fetch_one(
        conn,
        """SELECT file_id, stored_path, storage_backend, storage_key, original_name,
                  file_sha256, file_size_bytes
             FROM files
            WHERE file_id = %s AND lifecycle_status = 'active'""",
        (file_id,),
    )
    if not file_record:
        raise NodeFailure("workflow_grounded_extraction_invalid", "该文件在本次运行中不可读")
    row = {**row, **dict(file_record)}
    from app.services.document_table_page_safety_service import (
        filter_document_ir_for_table_page_safety,
        resolve_canonical_source_safety,
    )
    from app.services.document_ocr_quality import EXCLUDED_PAGES, filter_ir_for_ocr_quality

    safety = resolve_canonical_source_safety(conn, file_id)
    if safety["state"] == "indeterminate":
        return [], {
            "source_kind": "omitted",
            "file_id": file_id,
            "warnings": safety["warnings"],
            "excluded_page_numbers": [],
        }
    active_run_id = safety.get("parse_run_id")
    if active_run_id:
        from app.services.document_ir_repository_service import load_document_ir
        from app.services.grounded_extraction.sources import build_document_ir_source_units
        from app.services.grounded_extraction.runtime_sources import (
            normalize_file_sha256,
            persist_runtime_source_units,
        )

        loaded = load_document_ir(conn, active_run_id)
        document_ir = filter_ir_for_ocr_quality(loaded["document_ir"], safety.get(EXCLUDED_PAGES, []))
        if safety.get("table_page_safety") is not None:
            artifact_safety = loaded.get("table_page_safety")
            if artifact_safety != safety.get("table_page_safety"):
                return [], {
                    "source_kind": "omitted",
                    "file_id": file_id,
                    "warnings": [
                        {
                            "code": "document_source_safety_indeterminate",
                            "excluded_page_numbers": [],
                        }
                    ],
                    "excluded_page_numbers": [],
                }
            document_ir = filter_document_ir_for_table_page_safety(
                document_ir,
                artifact_safety,
            )
        try:
            review_rows = fetch_all(
                conn,
                """SELECT review_id,figure_id,graph_hash,decision,reviewer_user_id,reviewed_at
                     FROM document_figure_structure_reviews
                    WHERE parse_run_id=%s
                    ORDER BY reviewed_at DESC,review_id DESC""",
                (active_run_id,),
            )
        except Exception as exc:  # noqa: BLE001 - prose/matrix units remain usable; graphs fail closed
            logger.warning(
                "workflow figure review projection unavailable run_id=%s parse_run_id=%s error=%s",
                ctx.parent_run_id,
                active_run_id,
                type(exc).__name__,
            )
            review_rows = []
        latest_reviews: dict[str, dict[str, Any]] = {}
        for review in review_rows:
            figure_id = str(review.get("figure_id") or "")
            if figure_id and figure_id not in latest_reviews:
                latest_reviews[figure_id] = dict(review)
        units = build_document_ir_source_units(
            document_ir,
            structure_reviews=latest_reviews,
        )
        try:
            file_sha = normalize_file_sha256(str(row.get("file_sha256") or ""))
        except ValueError as exc:
            raise NodeFailure("workflow_grounded_extraction_failed", "文件身份校验失败") from exc
        parser_version = str(document_ir.get("parser_backend") or "document-ir/v2")
        for unit in units:
            unit.locator.file_id = file_id
            unit.locator.file_sha256 = file_sha
            unit.locator.run_id = ctx.parent_run_id
            unit.locator.parser_version = parser_version
        try:
            units = persist_runtime_source_units(
                run_id=ctx.parent_run_id,
                file_id=file_id,
                file_sha256=file_sha,
                parser_version=parser_version,
                units=units,
            )
        except (OSError, ValueError) as exc:
            logger.warning(
                "workflow document IR source persistence failed run_id=%s file_id=%s error=%s",
                ctx.parent_run_id,
                file_id,
                type(exc).__name__,
            )
            raise NodeFailure("workflow_grounded_extraction_failed", "原文凭证保存失败") from exc
        return units, {
            "source_kind": "document_ir",
            "file_id": file_id,
            "doc_id": safety["doc_id"],
            "parse_run_id": active_run_id,
            "projection_id": safety["projection_id"],
            "document_ir_hash": document_ir.get("ir_hash"),
            "parser_backend": parser_version,
            "source_safety_state": safety["state"],
            "warnings": safety["warnings"],
            "excluded_page_numbers": safety["excluded_page_numbers"],
        }

    from app.core.storage import require_local_path
    from app.parsing.non_pdf_parser import parse_non_pdf_document
    from app.parsing.pdf_router import parse_pdf_routed
    from app.parsing.native_document_packet import sha256_uri
    from app.services.grounded_extraction.schemas import SourceLocator, SourceUnit

    path = require_local_path(row)
    parsed = (
        parse_pdf_routed(path, parse_strategy="fast", vlm_page_limit_mode="truncate")
        if path.suffix.lower() == ".pdf"
        else parse_non_pdf_document(path)
    )
    if parsed.parse_status == "failed" or not parsed.pages:
        raise NodeFailure("workflow_grounded_extraction_failed", "文件没有可用于抽取的内容")
    from app.services.grounded_extraction.runtime_sources import (
        normalize_file_sha256,
        persist_runtime_source_units,
    )

    try:
        file_sha = normalize_file_sha256(str(row.get("file_sha256") or sha256_uri(path.read_bytes())))
    except ValueError as exc:
        raise NodeFailure("workflow_grounded_extraction_failed", "文件身份校验失败") from exc
    parser_version = str(
        (parsed.metadata or {}).get("parser_backend")
        or (parsed.parse_sources or [""])[0]
        or "legacy"
    )
    units: list[SourceUnit] = []
    for index, page in enumerate(parsed.pages, start=1):
        text = str(page.get("text") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if not text:
            continue
        page_no = int(page.get("page_no") or index)
        text_hash = sha256_uri(text)
        structural_path = f"/pages/{index - 1}"
        unit_seed = f"{file_sha}|{structural_path}|{text_hash}"
        unit_id = "runtime_unit_" + hashlib.sha256((unit_seed + "|unit").encode("utf-8")).hexdigest()[:24]
        units.append(
            SourceUnit(
                unit_id=unit_id,
                text=text,
                text_hash=text_hash,
                locator=SourceLocator(
                    locator_space="runtime_file_unit",
                    source_id=ctx.parent_run_id,
                    source_version=file_sha,
                    unit_id=unit_id,
                    source_text_hash=text_hash,
                    page_no=page_no,
                    page_semantics=(
                        "logical_partition"
                        if str((parsed.metadata or {}).get("page_semantics") or "") == "logical_partition"
                        else "runtime_unit"
                    ),
                    structural_path=structural_path,
                    file_id=file_id,
                    file_sha256=file_sha,
                    run_id=ctx.parent_run_id,
                    parser_version=parser_version,
                ),
            )
        )
    if not units:
        raise NodeFailure("workflow_grounded_extraction_failed", "文件没有可用于抽取的内容")
    try:
        units = persist_runtime_source_units(
            run_id=ctx.parent_run_id,
            file_id=file_id,
            file_sha256=file_sha,
            parser_version=parser_version,
            units=units,
        )
    except (OSError, ValueError) as exc:
        logger.warning(
            "workflow runtime source persistence failed run_id=%s file_id=%s error=%s",
            ctx.parent_run_id,
            file_id,
            type(exc).__name__,
        )
        raise NodeFailure("workflow_grounded_extraction_failed", "原文凭证保存失败") from exc
    return units, {
        "source_kind": "runtime_file",
        "run_id": ctx.parent_run_id,
        "file_id": file_id,
        "file_sha256": file_sha,
        "parser_backend": parser_version,
    }


# -- 3. knowledge_retrieval ------------------------------------------------
def _exec_knowledge_retrieval(ctx: ExecutionContext, node: dict[str, Any], resolver: ValueResolver) -> NodeResult:
    retrieval_started = time.monotonic()
    node_id = str(node.get("id") or "")
    config = node.get("config") or {}
    query = resolver.resolve(config.get("query_ref"), field_name="query_ref")
    query_text = str(query.value or "").strip()
    if not query_text:
        raise NodeFailure("workflow_retrieval_failed", "检索问题为空")

    scope = (ctx.manifest.get("knowledge_scopes") or {}).get(node_id)
    doc_ids = [str(item) for item in ((scope or {}).get("resolved_doc_ids") or [])]
    if not doc_ids:
        raise NodeFailure("workflow_knowledge_scope_empty", "该检索步骤没有可用的知识范围")

    from app.services.general_task_service import _build_skill_runtime_tools

    content_version = 'v1'
    queries = [query_text]


    with ctx.conn_factory() as conn:
        _, executors, _ = _build_skill_runtime_tools(
            conn,
            ctx.parent_skill_id,
            user_id=ctx.user_id,
            is_admin=ctx.is_admin,
            # The exact frozen doc ids are handed in explicitly; the tool then
            # intersects them with the Skill's live enabled reference bindings
            # and the caller's ACL, so drift in either direction narrows scope.
            runtime_options={"kb_scope": {"doc_ids": doc_ids}},
            receipt_registry=ctx.registry,
            receipt_runtime_owner=RUNTIME_OWNER_WORKFLOW,
            run_purpose=ctx.run_purpose,
        )
        search = executors.get("search_skill_kb")
        if search is None:
            raise NodeFailure(
                "workflow_knowledge_unreadable",
                "所选知识文档当前不可读或未绑定到本流程",
            )
        try:
            queries = [query_text]
            content_version = 'v1'
            payloads = [loads_json(search({"query": q, **({'top_k': 12} if content_version in {'v2', 'v3', 'v4', 'v5'} else {})}, _run_id=ctx.parent_run_id), {}) or {}
                        for q in queries]
        except Exception as exc:  # noqa: BLE001 - stack details stay host-internal
            if find_quota_error(exc): raise find_quota_error(exc)
            logger.warning("workflow_v2 retrieval call failed on %s: %s", node_id, exc)
            raise NodeFailure("workflow_retrieval_unavailable", "知识检索暂时不可用", retryable=True) from exc
    retrieval_health = [dict(status='failed' if p.get('error') else p.get('retrieval_status', 'unknown'),
        semantic_attempted=(p.get('retrieval_trace') or {}).get('semantic_attempted'),
        semantic_degraded=any(str(code).startswith('semantic_') for code in p.get('limitations', [])))
        for p in payloads]
    failed = [str(payload.get("error_code") or payload.get("error"))[:80] for payload in payloads if payload.get("error")]
    if failed:
        # One failing query group must not fail the whole item: keep the other
        # groups' passages; dimensions lacking basis degrade on their own.
        logger.warning("workflow_v2 retrieval: %d/%d query groups failed on %s: %s",
                       len(failed), len(payloads), node_id, sorted(set(failed)))
        if len(failed) == len(payloads) and not False:
            raise NodeFailure("workflow_retrieval_failed", "知识检索失败")
        payloads = [{"results": []} if payload.get("error") else payload for payload in payloads]

    hits: list[dict[str, Any]] = []
    element_refs: list[frozenset[str]] = []
    texts: list[str] = []
    seen_refs = set()
    # Reserve space for every query. Blind concatenation can fill all twelve
    # slots before the dispensing query's relevant passage is even considered.
    returned = [payloads[0].get('results') or []]
    for item in [hit for group in returned for hit in group]:
        if not isinstance(item, dict):
            continue
        source_ref = str(item.get("source_ref") or "")
        content = str(item.get("content") or item.get("text") or "")
        hits.append({
            "doc_title": str(item.get("doc_title") or ""),
            "page_no": item.get("page_no"),
            "excerpt": delivered_text(item),
            **{k:item[k] for k in ("truncated", "original_chars", "delivered_start", "delivered_end") if k in item},
            "source_ref": source_ref,
        })
        element_refs.append(frozenset({source_ref} if source_ref else set()))
        if content:
            texts.append(content)
    refs = frozenset({ref for group in element_refs for ref in group})
    original_joined = "\n\n".join(texts)
    joined = original_joined[:MAX_RETRIEVAL_TEXT_CHARS]
    delivery_hits=[]
    if len(original_joined)>len(joined):
        from app.services.runtime_limit_visibility import safe_hit as limit_hit
        delivery_hits=[limit_hit('read_window_cap',phase='retrieve',
            limit_key='workflow.retrieval_text_chars',effective_value=MAX_RETRIEVAL_TEXT_CHARS,
            used=len(joined),unit='chars',measurement='actual',source='platform_default',effect='unknown',
            owner=dict(node_id=node_id),unfinished=[dict(kind='unread',known=True,
                scope_ref=dict(node_id=node_id,output='text'),expected=len(original_joined),
                delivered=len(joined),remaining=len(original_joined)-len(joined))])]
    if getattr(ctx,'user_table_item',None) is not None:
        from app.services.table_review_result_contract import render_guideline_passages
        passages, joined = render_guideline_passages(registry=ctx.registry,
            run_id=ctx.parent_run_id,item_key=ctx.user_table_item['item_key'],hits=hits,
            allowed_document_ids=frozenset(doc_ids),max_chars=MAX_RETRIEVAL_TEXT_CHARS)
        ctx.user_table_passages += passages
        refs = frozenset(p['source_ref'] for p in passages)
        ctx.user_table_calls.append({'tool':'search_skill_kb','node_id':node_id,'query':query_text,
            'allowed_document_ids':doc_ids,'returned_hits':hits,'delivered_passages':list(passages),
            'retrieval_health':retrieval_health})
    return NodeResult(
        outputs={
            # ``text`` is what a downstream LLM reads; its refs are candidates,
            # not adoptions.  Only an explicit used_source_refs turns one into
            # a displayed citation.
            "text": RuntimeValue(value=joined, refs=refs),
            "hits": RuntimeValue(value=hits, refs=refs, element_refs=tuple(element_refs)),
            "source_refs": RuntimeValue(value=sorted(refs)),
        },
        trace={
            "scope_count": len(doc_ids),
            "hit_count": len(hits),
            "source_ref_count": len(refs),
            "limit_hits": delivery_hits,
            "text_delivery": dict(original_chars=len(original_joined),delivered_chars=len(joined),
                hits_retained=len(hits),downstream_consumption='unknown'),

            # Candidate hits stay visible in the step detail; whether the answer
            # adopted them is a separate fact recorded on the LLM/output nodes.
            "candidate_hits": [
                {
                    "doc_title": hit["doc_title"],
                    "page_no": hit["page_no"],
                    "excerpt": hit["excerpt"][:MAX_TRACE_TEXT_CHARS],
                    "source_ref": hit["source_ref"],
                }
                for hit in hits[:MAX_TRACE_HITS]
            ],
        },
    )


def exec_knowledge_retrieval(ctx, node, resolver):
    try:
        return _exec_knowledge_retrieval(ctx,node,resolver)
    except Exception as exc:
        if getattr(ctx,'user_table_item',None) is not None:
            ctx.user_table_calls.append({'tool':'search_skill_kb','node_id':node.get('id'),
                'status':'failed','error_code':getattr(exc,'code','workflow_retrieval_unavailable')})
        raise


# -- 4. llm ----------------------------------------------------------------
_LLM_SYSTEM_PROMPT = (
    "你是通用工作流中的一个受限步骤。只使用宿主提供的变量完成本步骤任务，"
    "不要杜撰宿主没有给出的资料。"
)


def exec_llm(ctx: ExecutionContext, node: dict[str, Any], resolver: ValueResolver) -> NodeResult:
    config = node.get("config") or {}
    output_spec = config.get("output") if isinstance(config.get("output"), dict) else {}
    mode = str(output_spec.get("mode") or "text")
    generation = config.get("generation") if isinstance(config.get("generation"), dict) else {}

    resolved: dict[str, RuntimeValue] = {}
    for key, ref in (config.get("inputs") or {}).items():
        resolved[str(key)] = resolver.resolve(ref, field_name=f"inputs.{key}")
    candidate_refs = _refs_of(list(resolved.values()))

    prompt = _render_template(
        str(config.get("prompt_template") or ""),
        resolved,
        code="workflow_llm_failed",
    )
    if getattr(ctx,'user_table_item',None) is not None:
        from app.services.user_table_review import RESULT_PROMPT, bind_deliveries
        prompt += RESULT_PROMPT
        bind_deliveries(ctx,prompt,candidate_refs)
    catalog = _source_catalog(ctx.registry, candidate_refs)
    prompt = _append_source_protocol(prompt, catalog, mode=mode, schema=output_spec.get('json_schema'))

    if ctx.llm_invoke is None:  # pragma: no cover - always wired by the Coordinator
        raise NodeFailure("workflow_llm_route_unavailable", "模型路由不可用")
    def invoke(system_prompt, user_message):
        try:
            return ctx.llm_invoke(
                system_prompt=system_prompt,
                user_message=user_message,
                # Reuse the frozen node's generation settings and model route.
                temperature=generation.get("temperature"),
                max_tokens=generation.get("max_tokens"),
            )
        except NodeFailure:
            raise
        except Exception as exc:  # noqa: BLE001 - provider errors are transient by policy
            from app.services.tool_loop_budget import ToolLoopBudgetExceeded
            if isinstance(exc, ToolLoopBudgetExceeded):
                from app.services.runtime_limits import stop_label
                raise NodeFailure(exc.reason, stop_label(exc.reason), retryable=False) from exc
            if find_quota_error(exc): raise find_quota_error(exc)
            logger.warning("workflow_v2 llm call failed on %s: %s", node.get("id"), exc)
            raise NodeFailure("workflow_llm_failed", "模型调用失败", retryable=True) from exc

    from app.services.evidence_floor_service import evidence_prompt
    raw = invoke(_LLM_SYSTEM_PROMPT + evidence_prompt(getattr(ctx, 'evidence_version', None)), prompt)
    parse_audit = {}
    try:
        text, obj, claimed, declared_refs = _parse_llm_output(
            raw, mode=mode, has_sources=bool(catalog), audit=parse_audit)
    except NodeFailure as exc:
        exc.limit_hits = getattr(raw, 'limit_hits', [])
        if not hasattr(exc, 'rejection_diagnostics'):
            exc.rejection_diagnostics = [{'code': 'json_object_invalid', 'path': '/'}]
        raise
    from app.services.evidence_floor_service import _judgement, evidence_config
    judging = _judgement(text if mode == "text" else json.dumps(obj, ensure_ascii=False), evidence_config(getattr(ctx, 'evidence_version', None)))
    rejected_claims = []
    if declared_refs and claimed is None and not judging:
        # The model answered with a used_source_refs field the host cannot read
        # as a list of refs.  That is a broken claim, not "no citation".
        raise NodeFailure("workflow_llm_source_ref_invalid", "模型返回的引用声明格式不合法")
    if declared_refs and claimed is None and judging:
        rejected_claims.append({"reason": "source_ref_declaration_invalid"})
    adopted: frozenset[str] = frozenset()
    if claimed:
        unknown = [
            ref for ref in claimed
            if ref not in candidate_refs or ctx.registry.get(ref) is None
        ]
        if unknown and getattr(ctx,'user_table_item',None) is None and not judging:
            # An explicit claim on a source this node was never given is a
            # fabricated citation, which must fail rather than be dropped.
            raise NodeFailure(
                "workflow_llm_source_ref_invalid",
                "模型引用了本步骤没有提供的资料",
            )
        if unknown and judging:
            rejected_claims.extend({"source_ref": ref, "reason": "source_not_delivered_to_node"} for ref in unknown)
        adopted = frozenset(ref for ref in claimed if ref in candidate_refs and ctx.registry.get(ref) is not None)

    floor = None
    if getattr(ctx, 'user_table_item', None) is None:
        from app.services.evidence_floor_service import (audit_evidence_floor, audit_structured_floor,
            original_records, delivered_sources)
        # Only the node's actual inputs with receipt lineage count as knowledge.
        # Record inputs come from the original host input, never generated upstream values.
        records = original_records(ctx.workflow_inputs or ctx.input_text)
        for value in resolved.values():
            if isinstance(value.value, str):
                original = ctx.original_documents.get(hashlib.sha256(value.value.encode()).hexdigest())
                if original:
                    records["rows"].extend(original["rows"])
        sources = delivered_sources(ctx.registry, candidate_refs)
        # Catalogue excerpts are exactly what this model turn saw, including truncation.
        by_ref = {entry["source_ref"]: entry for entry in catalog}
        sources = [dict(source, excerpt=by_ref[source["source_ref"]]["excerpt"]) for source in sources
                   if source["source_ref"] in by_ref]
        from app.services.common_result_exit_service import submit_result
        if mode == 'object':
            _assert_object_matches_schema(obj, output_spec.get('json_schema'))
        submitted = submit_result({'output': text if mode == 'text' else json.dumps(obj, ensure_ascii=False)},
            version=ctx.evidence_version, original_input=records, sources=sources,
            run_id=ctx.parent_run_id, rejected_claims=rejected_claims)
        floor = submitted.get('trace', {}).get('evidence_floor')
        if mode == 'object':
            obj = json.loads(submitted['output'])
        else:
            text = submitted['output']
    if mode == "object":
        if floor is None:
            _assert_object_matches_schema(obj, output_spec.get("json_schema"))
        outputs = {
            "object": RuntimeValue(value=obj, refs=adopted),
            "used_source_refs": RuntimeValue(value=sorted(adopted)),
        }
        preview = _summary_text(obj)
    else:
        outputs = {
            "text": RuntimeValue(value=text, refs=adopted),
            "used_source_refs": RuntimeValue(value=sorted(adopted)),
        }
        preview = _summary_text(text)
    return NodeResult(
        outputs=outputs,
        trace={
            **({"evidence_floor": floor} if floor and floor["findings"] else {}),
            'limit_hits': getattr(raw, 'limit_hits', []),
            "output_mode": mode,
            **parse_audit,
            "candidate_source_ref_count": len(candidate_refs),
            "used_source_ref_count": len(adopted),
            "used_source_refs": sorted(adopted)[:MAX_TRACE_ITEMS],
            'output_preview': preview,
        },
    )


def _source_catalog(registry: HostReceiptRegistry, refs: frozenset[str]) -> list[dict[str, Any]]:
    catalog: list[dict[str, Any]] = []
    for ref in sorted(refs):
        receipt = registry.get(ref)
        if receipt is None:
            continue
        catalog.append({
            "source_ref": receipt.source_ref,
            "document_name": receipt.document_name,
            "page_no": receipt.page_no,
            "excerpt": (receipt.excerpt or "")[:MAX_HIT_EXCERPT_CHARS],
        })
    return catalog


def _append_source_protocol(
    prompt: str,
    catalog: list[dict[str, Any]],
    *,
    mode: str,
    schema: Any,
) -> str:
    if mode == "object":
        instruction = (
            "\n\n请只返回一个 JSON 对象，字段必须符合下面的结构约定：\n"
            + json.dumps(schema, ensure_ascii=False)
        )
        if catalog:
            instruction += (
                "\n\n可引用的资料如下（source_ref 由系统生成，不得编造）：\n"
                + json.dumps(catalog, ensure_ascii=False)
                + '\n请返回 {"result": <上述结构的对象>, "used_source_refs": [实际采用的 source_ref]}。'
                "未采用的资料不要列入。"
            )
        return prompt + instruction
    if not catalog:
        return prompt
    return (
        prompt
        + "\n\n可引用的资料如下（source_ref 由系统生成，不得编造）：\n"
        + json.dumps(catalog, ensure_ascii=False)
        + '\n请返回 {"text": "回答正文", "used_source_refs": [实际采用的 source_ref]}。'
        "只列出回答确实采用的资料；没有采用任何资料时返回空数组。"
    )


def _parse_llm_output(
    raw: str, *, mode: str, has_sources: bool, audit: dict | None = None
) -> tuple[str, Any, list[str] | None, bool]:
    """Returns ``(text, object, claimed_refs, declared_refs)``.

    ``claimed_refs`` is ``None`` when the model declared a ``used_source_refs``
    field the host cannot read as a list of strings — a malformed claim, which
    is different from not citing anything at all.
    """

    if mode == 'object':
        payload = _parse_structured_json(raw, audit=audit)
    else:
        payload = _loads_json_object(raw)
    if mode == "object":
        if not isinstance(payload, dict):
            raise NodeFailure("workflow_llm_output_invalid", "模型没有返回结构化结果")
        if has_sources and isinstance(payload.get("result"), dict):
            declared = "used_source_refs" in payload
            return "", payload["result"], _claimed_refs(payload.get("used_source_refs")), declared
        return "", payload, [], False
    if has_sources and payload is not None and isinstance(payload.get("text"), str):
        declared = "used_source_refs" in payload
        return payload["text"], None, _claimed_refs(payload.get("used_source_refs")), declared
    # A plain answer stays a valid plain answer; it simply carries no citation.
    return str(raw or ""), None, [], False


def _parse_structured_json(raw, *, audit=None, path='/'):
    from app.services.material_blocks import report_json
    try:
        return report_json.parse(raw, unwrap=False)
    except json.JSONDecodeError as error:
        repaired = report_json.repair(raw, audit=audit, unwrap=False)
        if repaired is not None:
            return repaired
        failure = NodeFailure('workflow_llm_output_invalid', '模型JSON语法不可用')
        failure.json_parse_error = {**report_json.diagnostics(raw, error), 'path': path,
                                    'message': error.msg, 'line': error.lineno, 'column': error.colno}
        raise failure from None
    except (ValueError, TypeError, RecursionError):
        # Duplicate keys / deep or non-string data are not missing punctuation.
        raise NodeFailure('workflow_llm_output_invalid', '模型JSON结构不可用') from None




def _loads_json_object(raw: str) -> dict[str, Any] | None:
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _claimed_refs(raw: Any) -> list[str] | None:
    if raw is None:
        return []
    if not isinstance(raw, list):
        return None
    if any(not isinstance(item, str) for item in raw):
        return None
    return [item for item in raw]


_JSON_SCHEMA_PY_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "number": (int, float),
    "boolean": (bool,),
    "object": (dict,),
    "array": (list,),
}


def _assert_object_matches_schema(value: Any, schema: Any) -> None:
    """Enforce the restricted schema the node declared; no free-text rescue."""

    def walk(node: Any, spec: Any, path: str) -> None:
        if not isinstance(spec, dict):
            raise NodeFailure("workflow_llm_output_invalid", "结构化输出定义无效")
        declared = str(spec.get("type") or "")
        expected = _JSON_SCHEMA_PY_TYPES.get(declared)
        if expected is None:
            raise NodeFailure("workflow_llm_output_invalid", "结构化输出定义无效")
        if isinstance(node, bool) and declared != "boolean":
            # ``bool`` is a Python ``int``; without this a true/false would pass
            # as a number.
            raise NodeFailure("workflow_llm_output_invalid", f"{path} 的类型不符合定义")
        if not isinstance(node, expected):
            raise NodeFailure("workflow_llm_output_invalid", f"{path} 的类型不符合定义")
        enum = spec.get("enum")
        if isinstance(enum, list) and enum and node not in enum:
            raise NodeFailure("workflow_llm_output_invalid", f"{path} 不在允许的取值范围内")
        if declared == "object":
            properties = spec.get("properties") if isinstance(spec.get("properties"), dict) else {}
            for key in spec.get("required") or []:
                if str(key) not in node:
                    raise NodeFailure("workflow_llm_output_invalid", f"{path} 缺少字段 {key}")
            for key, child in properties.items():
                if str(key) in node:
                    walk(node[str(key)], child, f"{path}.{key}")
        elif declared == "array":
            for index, child in enumerate(node):
                walk(child, spec.get("items"), f"{path}[{index}]")

    walk(value, schema, "$")


# -- 5. template_transform -------------------------------------------------
def exec_template_transform(ctx: ExecutionContext, node: dict[str, Any], resolver: ValueResolver) -> NodeResult:
    config = node.get("config") or {}
    template = str(config.get("template") or "")
    resolved: dict[str, RuntimeValue] = {}
    for key, ref in (config.get("inputs") or {}).items():
        resolved[str(key)] = resolver.resolve(ref, field_name=f"inputs.{key}")
    text = _render_template(template, resolved, code="workflow_template_value_missing")
    used = set(_TEMPLATE_VAR_RE.findall(template))
    refs = _refs_of([value for key, value in resolved.items() if key in used])
    return NodeResult(
        outputs={"text": RuntimeValue(value=text, refs=refs)},
        trace={
            "variable_keys": sorted(used),
            "text_length": len(text),
            "output_preview": _summary_text(text),
        },
    )


def _render_template(template: str, values: dict[str, RuntimeValue], *, code: str) -> str:
    missing: list[str] = []

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            missing.append(key)
            return ""
        value = values[key].value
        if value is None:
            missing.append(key)
            return ""
        if isinstance(value, (dict, list)):
            # An object or list has no single business rendering; the author
            # must select a concrete field with a path instead.
            missing.append(key)
            return ""
        if isinstance(value, bool):
            return "true" if value else "false"
        return str(value)

    rendered = _TEMPLATE_VAR_RE.sub(replace, template)
    if missing:
        raise NodeFailure(code, f"模板变量没有可用的取值：{', '.join(sorted(set(missing)))}")
    return rendered


# -- 6. list_operator ------------------------------------------------------
_MISSING = object()


def exec_list_operator(ctx: ExecutionContext, node: dict[str, Any], resolver: ValueResolver) -> NodeResult:
    config = node.get("config") or {}
    source = resolver.resolve(config.get("list_ref"), field_name="list_ref")
    if not isinstance(source.value, list):
        raise NodeFailure("workflow_list_input_invalid", "处理列表需要一个列表输入")
    element_refs = list(source.element_refs or [source.refs] * len(source.value))
    if len(element_refs) != len(source.value):
        element_refs = [source.refs] * len(source.value)
    items = list(zip(source.value, element_refs))
    original_count = len(items)

    # The frozen order is filter → unique → sort → slice.
    filter_rule = config.get("filter")
    if isinstance(filter_rule, dict):
        operator = str(filter_rule.get("operator") or "")
        path = filter_rule.get("path") or []
        expected = filter_rule.get("value")
        # A filter is the one rule whose whole job is deciding about missing
        # values, so a missing path is data, not a configuration error.
        items = [pair for pair in items if _filter_matches(_dig(pair[0], path), operator, expected)]

    unique_rule = config.get("unique_by")
    if isinstance(unique_rule, dict):
        seen: set[str] = set()
        deduped: list[tuple[Any, frozenset[str]]] = []
        for pair in items:
            key_value = _dig(pair[0], unique_rule.get("path") or [])
            if key_value is _MISSING:
                raise NodeFailure("workflow_list_value_missing", "去重字段在某些列表项上不存在")
            key = json.dumps(key_value, ensure_ascii=False, sort_keys=True, default=str)
            if key in seen:
                continue
            seen.add(key)
            deduped.append(pair)
        items = deduped

    sort_rule = config.get("sort")
    if isinstance(sort_rule, dict):
        path = sort_rule.get("path") or []
        reverse = str(sort_rule.get("direction") or "asc") == "desc"
        keys = [_dig(pair[0], path) for pair in items]
        if any(value is _MISSING for value in keys):
            raise NodeFailure("workflow_list_value_missing", "排序字段在某些列表项上不存在")
        try:
            items = [pair for _, pair in sorted(
                zip(keys, items), key=lambda entry: _sort_key(entry[0]), reverse=reverse,
            )]
        except TypeError as exc:  # pragma: no cover - _sort_key normalises types
            raise NodeFailure("workflow_list_value_missing", "排序字段的取值类型不一致") from exc

    slice_rule = config.get("slice")
    if isinstance(slice_rule, dict):
        offset = int(slice_rule.get("offset") or 0)
        limit = int(slice_rule.get("limit") or 0)
        items = items[offset:offset + limit]

    values = [pair[0] for pair in items]
    refs_per_item = tuple(pair[1] for pair in items)
    kept = frozenset({ref for group in refs_per_item for ref in group})
    return NodeResult(
        outputs={
            "items": RuntimeValue(value=values, refs=kept, element_refs=refs_per_item),
            "first": RuntimeValue(
                value=values[0] if values else None,
                refs=refs_per_item[0] if refs_per_item else frozenset(),
            ),
            "last": RuntimeValue(
                value=values[-1] if values else None,
                refs=refs_per_item[-1] if refs_per_item else frozenset(),
            ),
            "count": RuntimeValue(value=len(values)),
        },
        trace={"input_count": original_count, "output_count": len(values)},
    )


def _dig(value: Any, path: Any) -> Any:
    current = value
    for segment in path or []:
        if isinstance(segment, bool):
            return _MISSING
        if isinstance(segment, int):
            if not isinstance(current, list) or not 0 <= segment < len(current):
                return _MISSING
            current = current[segment]
            continue
        if not isinstance(current, dict) or str(segment) not in current:
            return _MISSING
        current = current[str(segment)]
    return current


def _sort_key(value: Any) -> tuple[int, float, str]:
    if value is None:
        return (2, 0.0, "")
    if isinstance(value, bool):
        return (1, 0.0, str(value))
    if isinstance(value, (int, float)):
        return (0, float(value), "")
    return (1, 0.0, str(value))


def _filter_matches(value: Any, operator: str, expected: Any) -> bool:
    if operator == "exists":
        return value is not _MISSING and value is not None and value != "" and value != [] and value != {}
    if value is _MISSING:
        return False
    if operator == "equals":
        return value == expected
    if operator == "not_equals":
        return value != expected
    if operator == "contains":
        if isinstance(value, (str, list)):
            return expected in value
        return False
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    if not isinstance(expected, (int, float)) or isinstance(expected, bool):
        return False
    return {
        "gt": value > expected,
        "gte": value >= expected,
        "lt": value < expected,
        "lte": value <= expected,
    }.get(operator, False)


# -- 7. skill --------------------------------------------------------------
# How often the forwarder re-reads the parent's cancel state while a child run
# is in flight.
CHILD_CANCEL_POLL_SECONDS = 1.0


class _ChildCancelForwarder:
    """Forwards a parent cancellation onto the child Run row.

    ``run_skill_sync`` is synchronous: once it is entered, this thread is the
    only place that can still observe the parent being cancelled.  It writes
    ``cancel_requested_at`` onto the child's own row so a cooperating child
    runtime stops at its next checkpoint.  It never writes parent state, never
    kills anything, and never lets the parent claim the child stopped — what
    really happened to the child's writes is decided afterwards from the child's
    own host events.
    """

    def __init__(self, ctx: "ExecutionContext", *, child_run_id: str) -> None:
        self._ctx = ctx
        self._child_run_id = child_run_id
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.forwarded = False

    def start(self) -> None:
        if self._ctx.cancel_probe is None:
            return
        self._thread = threading.Thread(
            target=self._run, name=f"workflow-v2-child-cancel-{self._child_run_id[:8]}", daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=CHILD_CANCEL_POLL_SECONDS * 2)

    def _run(self) -> None:
        while not self._stop.wait(CHILD_CANCEL_POLL_SECONDS):
            try:
                if not self._ctx.cancel_probe():
                    continue
                with self._ctx.conn_factory() as conn:
                    from app.core.database import execute as _execute
                    from app.core.database import utc_now_iso as _now

                    _execute(
                        conn,
                        "UPDATE general_runs SET cancel_requested_at = %s "
                        "WHERE run_id = %s AND cancel_requested_at IS NULL",
                        (_now(), self._child_run_id),
                    )
                    conn.commit()
                self.forwarded = True
            except Exception:  # noqa: BLE001 - a forwarder fault must not kill the run
                logger.warning(
                    "workflow_v2 could not forward cancellation to child run %s",
                    self._child_run_id,
                )
            return


def _unknown_child_write(node_id: str, child_run_id: str, *, reason: str, count: int | None) -> NodeFailure:
    failure = NodeFailure(
        "write_result_unknown",
        "该能力可能已经向外部系统写入但无法确认结果，请人工核对",
    )
    failure.operation_record = {  # type: ignore[attr-defined]
        "node_id": node_id,
        "child_run_id": child_run_id,
        "effect": "write",
        "status": "needs_manual_confirmation",
        "reason": reason,
        "unconfirmed_write_count": count,
    }
    return failure


def _assert_child_writes_confirmed(
    ctx: "ExecutionContext", conn: Any, *, node_id: str, child_run_id: str
) -> None:
    """Refuse to report a child whose external writes cannot be accounted for.

    "The parent was cancelled" is not an answer to "did the ticket get created".
    Two cases produce the same honest outcome:

    * the child's host events show a write that started but never confirmed; and
    * the host cannot *read* those events at all.

    The second one used to be tolerated, which meant an unavailable event store
    silently turned "cannot prove anything about the write" into "succeeded".
    A state this run reports to a user has to be provable, so an unreadable
    event log fails closed exactly like an unconfirmed write.
    """

    from app.services.managed_external_operation_executor import unconfirmed_external_writes

    try:
        pending = unconfirmed_external_writes(conn, child_run_id)
    except Exception as exc:  # noqa: BLE001 - the store error itself stays host-side
        logger.warning(
            "workflow_v2 could not read child write events for %s: %s", child_run_id, exc,
        )
        raise _unknown_child_write(
            node_id, child_run_id, reason="write_event_read_failed", count=None,
        ) from exc
    if not pending:
        return
    raise _unknown_child_write(
        node_id, child_run_id, reason="unconfirmed_write", count=len(pending),
    )


def _json_text_input(value: Any) -> str:
    """Serialize data, never silently reinterpret a resource as document content."""
    def contains_resource(item):
        if isinstance(item, dict):
            if (set(item) & {"file_id", "artifact_id", "encounter_id", "resource_ref"}
                    or item.get("type") in ("file", "artifact", "encounter")
                    or item.get("kind") in ("file", "artifact", "encounter")):
                return True
            return any(contains_resource(v) for v in item.values())
        return isinstance(item, list) and any(contains_resource(v) for v in item)

    if not isinstance(value, (dict, list)) or contains_resource(value):
        raise NodeFailure("workflow_skill_input_invalid", "JSON 文本交接需要结构化数据或数据列表，不能传空值或资源引用")
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise NodeFailure("workflow_skill_input_invalid", "该结果无法按 JSON 文本交接") from exc


def exec_skill(ctx: ExecutionContext, node: dict[str, Any], resolver: ValueResolver) -> NodeResult:
    node_id = str(node.get("id") or "")
    config = node.get("config") or {}
    frozen = (ctx.manifest.get("skills") or {}).get(node_id)
    if not isinstance(frozen, dict) or not frozen.get("skill_version_id"):
        raise NodeFailure("workflow_skill_version_drift", "该能力步骤没有冻结的精确版本")
    if str(frozen.get("skill_id") or "") != str(config.get("skill_id") or ""):
        raise NodeFailure("workflow_skill_version_drift", "该能力步骤的选择与冻结版本不一致")

    if config.get('skill_version_id') is not None and config['skill_version_id'] != frozen['skill_version_id']:
        raise NodeFailure('workflow_skill_version_drift', '精确版本与冻结版本不一致')

    mapping: dict[str, RuntimeValue] = {}
    for key, ref in (config.get("input_mapping") or {}).items():
        mapping[str(key)] = resolver.resolve(ref, field_name=f"input_mapping.{key}")
    from app.services.general_workflow_v2_service import skill_input_encodings, _child_schema_fields
    try:
        encodings = skill_input_encodings(config, mapping)
    except ValueError as exc:
        raise NodeFailure("workflow_skill_input_invalid", "输入编码声明无效") from exc

    from app.services.general_workflow_service import _accessible_frozen_child

    if bool(frozen.get("external_write_capable")):
        # ``run_skill_sync`` takes no deadline and none of the child runtimes
        # (prompt tool loop, deep-agent sandbox, the shared write executor)
        # cooperate on one, so this host cannot enforce the registry's Skill
        # ceiling on a call that may write to an external system — and it must
        # not abort a single-shot write mid-flight either.  Rather than pretend,
        # M3 refuses the combination outright.  A direct ``external_action``
        # step keeps working: that one goes through the bounded shared executor.
        raise NodeFailure(
            "workflow_skill_unavailable",
            "该能力会写入外部系统，当前版本的流程步骤不支持调用它；"
            "请改用「获取外部数据或写入外部系统」步骤",
        )
    # Read-only children still run, and they do get a real host-enforced
    # ceiling: the Coordinator schedules them through a future it abandons at
    # ``NODE_TIMEOUT_SECONDS['skill']``.
    ctx.check_budget()
    user_limits = getattr(ctx, 'user_table_limits', {})
    skill_limits = getattr(ctx, 'skill_runtime_limits', {})
    frozen_limits = (user_limits.get(node_id) if isinstance(user_limits,dict) else None) or (skill_limits.get(node_id) if isinstance(skill_limits,dict) else None)

    child_run_id = getattr(ctx, 'user_table_resume_child', None) or str(uuid.uuid4())
    if ctx.user_table_item is not None:
        ctx.user_table_child = {'run_id': child_run_id, 'skill_id': frozen['skill_id'],
                                'skill_version_id': frozen['skill_version_id'], 'status': 'running'}
    with ctx.conn_factory() as conn:
        managed = 'workspace_step' in frozen
        if managed:
            from app.services.managed_workflow import parent_step
            from app.services.workspace_material_binding import reused_step, step_handoff, step_input_files
            step_files = step_input_files(ctx.workspace_binding or {}, ctx.workspace_material or {},
                                          node_id=node_id, default=ctx.runtime_file_ids)
            try:
                _, _, child_version = parent_step(conn, parent_run_id=ctx.parent_run_id,
                    node_id=node_id, user_id=ctx.user_id, starting=True)
                reused = reused_step(conn, ctx.workspace_binding or {}, ctx.workspace_material or {},
                                     node_id=node_id, user_id=ctx.user_id)
            except ValueError as exc:
                raise NodeFailure('workflow_skill_unavailable', '该步骤的材料或版本发生变化') from exc
            if reused is not None:
                # The host verified this exact child against the partial plan;
                # its sealed result stays with the earlier trial. What it hands
                # on is rebuilt from that child's current checked readback.
                try:
                    handoff = step_handoff(conn, ctx.workspace_binding or {}, ctx.workspace_material or {},
                                           node_id=node_id, child_run_id=reused['run_id'], user_id=ctx.user_id)
                except ValueError as exc:
                    raise NodeFailure('workflow_skill_source_invalid', '沿用的步骤结果无法核对') from exc
                return NodeResult(outputs={'text': RuntimeValue(handoff['text'] if handoff else reused.get('output')),
                    'object': RuntimeValue(handoff['object'] if handoff else
                                           loads_json(reused.get('output_object_json'), None)),
                    'artifacts': RuntimeValue([]), 'source_refs': RuntimeValue([])},
                    trace={'child_run_id': reused['run_id'], 'reused': True, 'terminal_status': 'success',
                           'source_ref_count': 0})
        else:
            child_version = _accessible_frozen_child(
                conn,
                frozen=frozen,
                user_id=ctx.user_id,
                is_admin=ctx.is_admin,
                draft_parent_id=ctx.parent_skill_id if ctx.document_section_definition is not None and ctx.run_purpose == 'studio_eval' else None,
            )
        if not child_version:
            raise NodeFailure("workflow_skill_unavailable", "该能力当前不可用或无权调用")
        if frozen_limits is not None:
            from datetime import datetime, timezone, timedelta
            parent_deadline = min(ctx.deadline, getattr(ctx,'table_item_deadline',0) or ctx.deadline)
            deadline = datetime.now(timezone.utc) + timedelta(seconds=max(0, parent_deadline-time.monotonic()))
            child_version = {**dict(child_version), '_runtime_limits': {**frozen_limits,
                'parent_deadline_at': deadline.isoformat()}}

        _, _, child_types = _child_schema_fields(loads_json(child_version.get("input_schema_json"), {}))
        encoded = {}
        for key in encodings:
            if child_types.get(key) != "text":
                raise NodeFailure("workflow_skill_input_invalid", "JSON 文本只能交给明确的文本输入")
            encoded[key] = _json_text_input(mapping[key].value)

        from app.services.patient_record_publish_service import has_encounter_input
        encounter_child = has_encounter_input(child_version)
        from app.services.runtime_limits import ACTIVE_WORKFLOW_STEP

        workspace_child = ACTIVE_WORKFLOW_STEP.get() or (node_id, 'root')
        if encounter_child:
            from app.services.encounter_skill_run_launch import create_child, execute_child
            try:
                created = create_child(conn, skill_id=str(frozen['skill_id']),
                    version_id=str(frozen['skill_version_id']),
                    inputs={k: encoded[k] if k in encoded else v.value for k, v in mapping.items()},
                    user_id=ctx.user_id, parent_run_id=ctx.parent_run_id, content_hash=frozen.get('content_hash'),
                    safe_mode=ctx.safe_mode, options={'_source': 'workflow_v2',
                        'workflow_parent_run_id': ctx.parent_run_id, 'workflow_node_id': node_id},
                    **({'workflow_child': workspace_child} if managed else {}))
                child_run_id = created['run_id']
                if frozen_limits is not None:
                    saved_child=fetch_one(conn,'SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',(child_run_id,))
                    snapshot=loads_json(saved_child['skill_version_snapshot_json'],{})
                    from app.services.runtime_limits import record_text_budget
                    snapshot['_runtime_limits']=record_text_budget(
                        child_version['_runtime_limits'], snapshot.get('_runtime_limits') or {})
                    execute(conn,'UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',
                        (dumps_json(snapshot),child_run_id))
                    conn.commit()
            except Exception as exc:
                raise NodeFailure('workflow_skill_unavailable', '该就诊或冻结能力当前不可用') from exc
        else:
            from app.services.skill_run_service import _build_input_text, validate_inputs

            general_input = {key: encoded[key] if key in encoded else item.value
                             for key, item in mapping.items()}
            string_mapping = {
                key: (
                    json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list, bool))
                    else ("" if value is None else str(value))
                )
                for key, value in general_input.items()
            }
            if validate_inputs(dict(child_version), string_mapping):
                raise NodeFailure("workflow_skill_input_invalid", "传给该能力的输入不完整")
            child_input = _build_input_text(dict(child_version), string_mapping)

            from app.services.general_task_service import run_skill_sync

        if ctx.user_table_item is not None:
            # Bind the exact child before dispatch; continuation can see an
            # in-flight child even if the parent stops waiting for this node.
            from app.services import workflow_v2_iteration_store as store
            document_object = None
            if ctx.document_section_definition is not None:
                from app.services.document_section_organize import repair_object
                document_object = repair_object(ctx.user_table_item)
            store.update_table(conn, ctx.user_table_item, status='running', result={
                **({'repair_object': document_object} if document_object is not None else {}),
                'child_run': dict(ctx.user_table_child), 'tool_calls': list(ctx.user_table_calls)})
            ctx.check_budget()
            if ctx.cancel_probe and ctx.cancel_probe():
                raise RunCancelled()

        # The child run id is generated up front so the parent's cancellation can
        # be forwarded to that exact row while the child is still running.
        watchdog = _ChildCancelForwarder(ctx, child_run_id=child_run_id)
        watchdog.start()
        try:
            if encounter_child:
                child = execute_child(conn, child_run_id)
            else:
                child = run_skill_sync(
                    conn,
                    skill_id=str(frozen["skill_id"]),
                    version=dict(child_version),
                    input_text=child_input,
                    general_input=general_input,
                    user_id=ctx.user_id,
                    is_admin=ctx.is_admin,
                    safe_mode=ctx.safe_mode,
                    runtime_file_ids=([] if ctx.user_table_item is not None
                                      else step_files if managed else list(ctx.runtime_file_ids)),
                    run_id_override=child_run_id,
                    parent_run_id=ctx.parent_run_id,
                    # The parent froze this exact version while it was published; a
                    # later child release must not retarget or invalidate it.
                    lifecycle_enforcement="allow_non_active",
                    run_purpose=ctx.run_purpose,
                    **({'workflow_child': workspace_child} if managed else {}),
                    **({'execution_check': ctx.check_budget} if ctx.user_table_item is not None else {}),
                    options_override={
                        "_source": "workflow_v2",
                        **({'_document_section': document_object} if ctx.document_section_definition is not None else {}),
                        **({'_table_capture_tool_receipts': True,
                            '_table_object_binding':dict(parent_run_id=ctx.parent_run_id,item_key=ctx.user_table_item['item_key'])}
                           if ctx.user_table_item is not None and ctx.document_section_definition is None else {}),
                        "workflow_parent_run_id": ctx.parent_run_id,
                        "workflow_node_id": node_id,
                        # The parent's host-resolved test mode reaches the child, so
                        # a sample test on the parent graph cannot let a bound child
                        # Skill write for real.  The child runtime still re-derives
                        # it from its own persisted run purpose, so this can never
                        # turn a production run into a rehearsal.
                        "external_write_test_mode": ctx.external_write_test_mode,
                    },
                )
        except NodeFailure:
            raise
        except Exception as exc:  # noqa: BLE001 - child failure detail stays internal
            if ctx.document_section_definition is not None:
                from app.services.document_section_organize import capture_diagnostics
                capture_diagnostics(ctx,conn,child_run_id)
            if find_quota_error(exc): raise find_quota_error(exc)
            logger.warning("workflow_v2 child skill run failed on %s: %s", node_id, exc)
            _assert_child_writes_confirmed(ctx, conn, node_id=node_id, child_run_id=child_run_id)
            raise NodeFailure("workflow_skill_run_failed", f"调用该能力失败（{type(exc).__name__}）"
                              if ctx.user_table_item is not None else "调用该能力失败") from exc
        finally:
            watchdog.stop()

        returned_trace = child.get('trace') or {}
        returned_trace = returned_trace.get('agent_trace', returned_trace)
        if returned_trace.get('result_submission') and child.get('run_id') != child_run_id:
            raise NodeFailure('workflow_skill_source_invalid', '子运行对象身份无法验证')
        child_run_id = str(child.get("run_id") or child_run_id)
        # Checked before the terminal status: a child that left a write it could
        # not confirm must never be reported as a plain failure or a plain
        # cancellation, whichever the parent would otherwise have produced.
        _assert_child_writes_confirmed(ctx, conn, node_id=node_id, child_run_id=child_run_id)
        if child.get("error_stage") == QUOTA_CODE:
            raise ProviderQuotaExhausted()
        if str(child.get("status") or "success") != "success":
            if ctx.document_section_definition is not None:
                from app.services.document_section_organize import capture_diagnostics
                capture_diagnostics(ctx,conn,child_run_id)
            if ctx.document_section_definition is not None and child.get('error_stage')=='source_identity':
                raise NodeFailure('document_section_identity_drift')
            if ctx.user_table_item is not None and ctx.document_section_definition is None:
                from app.services.user_table_review import capture_child
                capture_child(ctx, conn, child_run_id=child_run_id, frozen=frozen)
            raise NodeFailure("workflow_skill_run_failed", "该能力没有成功完成")

        if ctx.document_section_definition is not None:
            from app.services.document_section_organize import capture_child
            value=capture_child(ctx,conn,child_run_id,frozen)
            return NodeResult(outputs={'object':RuntimeValue(value),'text':RuntimeValue(child.get('output') or ''),
                'artifacts':RuntimeValue([]),'source_refs':RuntimeValue([])},trace={'child_run_id':child_run_id})

        if ctx.user_table_item is not None:
            from app.services.user_table_review import capture_child
            audit = capture_child(ctx, conn, child_run_id=child_run_id, frozen=frozen)
            # Sources remain in the child's sealed ledger. Importing them into
            # the parent would incorrectly require the parent's KB bindings and
            # could turn a full KB chunk into text the child had actually read.
            return NodeResult(outputs={
                'text': RuntimeValue(audit['output_text']),
                'object': RuntimeValue(child.get('output_object')),
                'artifacts': RuntimeValue([]),
                'source_refs': RuntimeValue([s['source_ref'] for s in audit['source_refs']]),
            }, trace={'child_run_id': child_run_id, 'terminal_status': audit['status'],
                      'source_ref_count': len(audit['source_refs'])})

        if encounter_child:
            from app.services.common_result_exit_service import adopt_child_result, adopted_floor
            try:
                new_items=isinstance(child.get('output_object'),dict) and child['output_object'].get('schema_version')=='check_items/v1'
                if returned_trace.get('result_submission') or new_items:
                    saved_input=fetch_one(conn,'SELECT inputs_json FROM general_runs WHERE run_id=%s',(child_run_id,)) if new_items else {}
                    child = adopt_child_result(child, run_id=child_run_id,
                        version_id=str(frozen['skill_version_id']), parent_version=ctx.evidence_version,
                        original_input=loads_json((saved_input or {}).get('inputs_json'),None),check_input=new_items)
            except ValueError as exc:
                raise NodeFailure('workflow_skill_source_invalid', '子运行提交结果无法验证') from exc
            from app.services.runtime_limit_visibility import safe_for_saved_run
            completion = safe_for_saved_run({**child, 'skill_version_snapshot': child.get('skill_version_snapshot') or child_version})
            child_summary = {'child_run_id': child_run_id, 'status': 'success',
                'child_run_purpose': child.get('run_purpose') or 'production_review',
                **({'result_completion': completion} if completion else {})}
            # Medical sources stay in the bound child's canonical report. The
            # parent receives only an index and cannot reuse those receipts.
            return NodeResult(outputs={
                'text': RuntimeValue(value=None),
                'object': RuntimeValue(value=child_summary),
                'artifacts': RuntimeValue(value=[]), 'source_refs': RuntimeValue(value=[]),
            }, trace={**child_summary, 'terminal_status': 'success', 'source_ref_count': 0,
                      **({'evidence_floor': adopted_floor(child)} if returned_trace.get('result_submission') or new_items else {})})

        handoff = None
        if managed:
            # A managed step may hand on only what its adapter verifies from the
            # saved child now; the raw child output never reaches the next step.
            try:
                handoff = step_handoff(conn, ctx.workspace_binding or {}, ctx.workspace_material or {},
                                       node_id=node_id, child_run_id=child_run_id, user_id=ctx.user_id)
            except ValueError as exc:
                raise NodeFailure('workflow_skill_source_invalid', '该步骤的结果无法核对') from exc

        from app.services.general_workflow_runtime import _remint_child_grounding

        prior_trace = child.get('trace') or {}
        prior_trace = prior_trace.get('agent_trace', prior_trace)
        if prior_trace.get('result_submission'):
            # Sources remain child-owned. Parent bindings cannot change a saved
            # child decision, and may never enlarge its delivered excerpt.
            row = fetch_one(conn, 'SELECT skill_id,skill_version_id,parent_run_id FROM general_runs WHERE run_id=%s', (child_run_id,))
            if (not row or row.get('parent_run_id') != ctx.parent_run_id
                    or row.get('skill_id') != frozen['skill_id']
                    or row.get('skill_version_id') != frozen['skill_version_id']):
                raise NodeFailure('workflow_skill_source_invalid', '子运行身份无法验证')
            reminted = []
        else:
            try:
                reminted = _remint_child_grounding(
                    conn,
                    parent_skill_id=ctx.parent_skill_id,
                    parent_run_id=ctx.parent_run_id,
                    child_run_id=child_run_id,
                    frozen=frozen,
                    user_id=ctx.user_id,
                    is_admin=ctx.is_admin,
                    registry=ctx.registry,
                )
            except ValueError as exc:
                raise NodeFailure("workflow_skill_source_invalid", "子运行的知识来源无法验证") from exc

    refs = frozenset(reminted)
    from app.services.common_result_exit_service import adopt_child_result, submit_result
    from app.services.evidence_floor_service import persisted_deliveries
    prior_trace = child.get('trace') or {}
    prior_trace = prior_trace.get('agent_trace', prior_trace)
    try:
        if 'evidence_floor' in prior_trace:
            child = adopt_child_result(child, run_id=child_run_id,
                version_id=str(frozen['skill_version_id']), parent_version=ctx.evidence_version)
        else:
            # Compatibility for historical executors without a floor. This is
            # the common submission boundary, never a wrapper quote validator.
            child = submit_result(child, version=ctx.evidence_version,
                original_input=ctx.workflow_inputs or ctx.input_text,
                sources=persisted_deliveries(child), run_id=child_run_id)
    except ValueError as exc:
        raise NodeFailure('workflow_skill_source_invalid', '子运行提交结果无法验证') from exc
    artifacts = [item for item in (child.get('artifacts') or []) if isinstance(item, dict)]
    output_object = child.get('output_object') if isinstance(child.get('output_object'), dict) else None
    output_text = child.get("output")
    if handoff is not None:
        output_text, output_object = handoff['text'], handoff['object']
    from app.services.runtime_limit_visibility import safe_for_saved_run
    completion = safe_for_saved_run({**child, 'skill_version_snapshot': child.get('skill_version_snapshot') or child_version})
    return NodeResult(
        outputs={
            "text": RuntimeValue(value=output_text, refs=refs),
            "object": RuntimeValue(value=output_object, refs=refs),
            "artifacts": RuntimeValue(value=artifacts),
            "source_refs": RuntimeValue(value=sorted(refs)),
        },
        artifacts=artifacts,
        trace={
            "child_run_id": child_run_id,
            "child_run_purpose": child.get('run_purpose') or 'production_review',
            **({'result_completion': completion} if completion else {}),
            "terminal_status": "success",
            "source_ref_count": len(refs),
            **({"evidence_floor": child["trace"]["evidence_floor"]} if child.get("evidence_floor_active") else {}),
            "external_write_test_mode": ctx.external_write_test_mode,
            "artifact_names": [str(item.get("name") or "") for item in artifacts][:MAX_TRACE_ITEMS],
            "output_preview": _summary_text(output_text),
        },
    )


# -- 8. condition ----------------------------------------------------------
def exec_condition(ctx: ExecutionContext, node: dict[str, Any], resolver: ValueResolver) -> NodeResult:
    config = node.get("config") or {}
    try:
        left = resolver.resolve(config.get("left_ref"), field_name="left_ref")
    except NodeFailure as exc:
        raise NodeFailure("workflow_condition_input_missing", exc.message) from exc
    matched_case = ""
    for case in config.get("cases") or []:
        if not isinstance(case, dict):
            continue
        if _condition_matches(left.value, str(case.get("operator") or ""), case.get("right")):
            matched_case = str(case.get("case_id") or "")
            break
    port = f"{CASE_PORT_PREFIX}{matched_case}" if matched_case else ELSE_OUTPUT_PORT
    control_refs = left.all_refs()
    return NodeResult(
        outputs={
            # The decision itself is not a citation, so ``matched_case`` carries
            # no data refs.  What the decision rested on travels as control
            # lineage down the port that was actually taken.
            "matched_case": RuntimeValue(value=matched_case),
            "matched": RuntimeValue(value=bool(matched_case)),
        },
        active_ports=(port,),
        control_refs=control_refs,
        trace={
            "matched_case": matched_case,
            "matched": bool(matched_case),
            "control_source_refs": sorted(control_refs)[:MAX_TRACE_ITEMS],
        },
    )


def _condition_matches(left: Any, operator: str, right: Any) -> bool:
    if operator == "exists":
        return left is not None and left != "" and left != [] and left != {}
    if operator == "is_empty":
        return left is None or left == "" or left == [] or left == {}
    if operator == "equals":
        return left == right
    if operator == "not_equals":
        return left != right
    if operator == "contains":
        if isinstance(left, (str, list)):
            return right in left
        raise NodeFailure("workflow_condition_type_mismatch", "包含判断只能用于文本或列表")
    if isinstance(left, bool) or not isinstance(left, (int, float)):
        raise NodeFailure("workflow_condition_type_mismatch", "大小比较只能用于数字")
    if isinstance(right, bool) or not isinstance(right, (int, float)):
        raise NodeFailure("workflow_condition_type_mismatch", "大小比较只能用于数字")
    return {
        "gt": left > right,
        "gte": left >= right,
        "lt": left < right,
        "lte": left <= right,
    }.get(operator, False)


# -- 9. merge --------------------------------------------------------------
def exec_merge(ctx: ExecutionContext, node: dict[str, Any], resolver: ValueResolver) -> NodeResult:
    config = node.get("config") or {}
    mode = str(config.get("mode") or "")
    entries = [item for item in (config.get("inputs") or []) if isinstance(item, dict)]
    active = [item for item in entries if resolver.has_value(item.get("value_ref"))]

    if mode == "first_active":
        if not active:
            raise NodeFailure("workflow_merge_no_active_input", "没有任何一个分支到达汇总步骤")
        if len(active) > 1:
            raise NodeFailure(
                "workflow_merge_multiple_active_inputs",
                "汇总一个实际分支时只能有一个分支到达",
            )
        entry = active[0]
        key = str(entry.get("key") or "")
        value = resolver.resolve(entry.get("value_ref"), field_name=f"inputs.{key}")
        return NodeResult(
            outputs={
                "selected_key": RuntimeValue(value=key),
                "value": value,
            },
            # The selected input already carries its own branch's data and
            # control lineage; re-adding the ambient union would leak the other
            # branches' sources.
            inherits_control_refs=False,
            trace={"mode": mode, "selected_key": key, "output_preview": _summary_text(value.value)},
        )

    values: dict[str, Any] = {}
    field_refs: dict[str, frozenset[str]] = {}
    for entry in entries:
        key = str(entry.get("key") or "")
        if not resolver.has_value(entry.get("value_ref")):
            raise NodeFailure("workflow_merge_upstream_failed", f"{key} 对应的步骤没有完成")
        resolved = resolver.resolve(entry.get("value_ref"), field_name=f"inputs.{key}")
        values[key] = resolved.value
        # Field-level provenance: reading ``values.a`` downstream must not drag
        # in the sources that only branch ``b`` used.
        field_refs[key] = resolved.all_refs()
    return NodeResult(
        outputs={
            "values": RuntimeValue(
                value=values,
                refs=frozenset({ref for group in field_refs.values() for ref in group}),
                field_refs=field_refs,
            )
        },
        inherits_control_refs=False,
        trace={"mode": mode, "selected_key": None, "input_keys": sorted(values)},
    )


# -- 10. iteration ---------------------------------------------------------
def exec_iteration(ctx: ExecutionContext, node: dict[str, Any], resolver: ValueResolver) -> NodeResult:
    node_id = str(node.get("id") or "")
    config = node.get("config") or {}
    source = resolver.resolve(config.get("items_ref"), field_name="items_ref")
    if not isinstance(source.value, list):
        raise NodeFailure("workflow_iteration_input_invalid", "逐项处理需要一个列表输入")
    if (getattr(ctx,'user_table_definition',None) is not None and node_id == 'review_objects'
            or getattr(ctx, 'encounter_batch_active', False) and node_id == 'check_records'):
        from app.schemas.skill_runs import BATCH_OBJECT_MAX
        limit = BATCH_OBJECT_MAX
    else:
        limit = MAX_ITERATION_ITEMS
    if len(source.value) > limit:
        error = NodeFailure(
            "workflow_iteration_limit_exceeded",
            f"逐项处理一次最多 {limit} 项",
        )
        from app.services.runtime_limit_visibility import safe_hit as hit
        error.limit_hits=[hit('object_count_cap',phase='assess',limit_key='workflow.iteration_items',
            effective_value=limit,used=0,attempted=len(source.value),unit='objects',measurement='actual',
            source='platform_default',effect='incomplete',owner=dict(node_id=node_id),
            unfinished=[dict(kind='not_started',known=True,scope_ref=dict(item_indices=list(range(len(source.value)))),
                remaining=len(source.value))])]
        raise error
    if ctx.run_iteration_body is None:  # pragma: no cover - wired by the coordinator
        raise NodeFailure("workflow_iteration_body_invalid", "逐项处理不可用")
    element_refs = list(source.element_refs or [frozenset()] * len(source.value))
    if len(element_refs) != len(source.value):
        element_refs = [frozenset()] * len(source.value)
    return ctx.run_iteration_body(
        node=node,
        node_id=node_id,
        items=list(source.value),
        item_refs=element_refs,
        parent_resolver=resolver,
    )


# -- 11. external_action ---------------------------------------------------
def exec_external_action(
    ctx: ExecutionContext,
    node: dict[str, Any],
    resolver: ValueResolver,
    *,
    iteration_index: int | None = None,
) -> NodeResult:
    node_id = str(node.get("id") or "")
    config = node.get("config") or {}
    connection_id = str(config.get("connection_id") or "").strip()
    operation_id = str(config.get("operation_id") or "").strip()
    declared_effect = str(config.get("effect") or "").strip()

    from app.services.general_workflow_v2_service import (
        DependencyUnavailable,
        resolve_external_operation,
    )

    with ctx.conn_factory() as conn:
        try:
            # The single owner re-derives the effect and readiness; the stored
            # config value is only a consistency check.
            resolved = resolve_external_operation(
                conn,
                node_id=node_id,
                connection_id=connection_id,
                operation_id=operation_id,
                effect=declared_effect,
                user_id=ctx.user_id,
                is_admin=ctx.is_admin,
            )
        except DependencyUnavailable as exc:
            raise NodeFailure(exc.code, exc.message) from exc
    effect = str(resolved.get("effect") or declared_effect)

    inputs: dict[str, Any] = {}
    for key, ref in (config.get("input_mapping") or {}).items():
        inputs[str(key)] = resolver.resolve(ref, field_name=f"input_mapping.{key}").value

    from app.services.managed_external_operation_executor import (
        STATUS_NEEDS_MANUAL_CONFIRMATION,
        STATUS_SUCCESS,
        TEST_MODE_REAL,
        WorkflowWriteInvocation,
        execute_external_operation,
    )

    if effect == "write":
        test_mode = ctx.external_write_test_mode
        invocation = WorkflowWriteInvocation(
            run_id=ctx.parent_run_id,
            node_id=node_id,
            iteration_index=iteration_index,
        )
        # Every outbound write in this run is serialised, so an iteration body
        # or a fan-out can never have two writes in flight at once.
        with ctx.write_lock:
            ctx.check_budget()
            result = execute_external_operation(
                connection_id=connection_id,
                operation_id=operation_id,
                effect=effect,
                inputs=inputs,
                invocation=invocation,
                test_mode=test_mode,
            )
    else:
        test_mode = TEST_MODE_REAL
        result = execute_external_operation(
            connection_id=connection_id,
            operation_id=operation_id,
            effect=effect,
            inputs=inputs,
            test_mode=test_mode,
        )

    operation_record = {
        "connection_id": result.connection_id,
        "connection_display_name": resolved.get("connection_display_name"),
        "operation_id": result.operation_id,
        "operation_display_name": resolved.get("operation_display_name"),
        "effect": result.effect,
        "status": result.status,
        "test_mode": test_mode,
        "error_code": result.error_code,
        "duration_ms": result.duration_ms,
        # Field *names* only: no business values and no credentials.
        "request_field_keys": sorted(inputs),
        "response_field_keys": sorted(result.data),
    }
    if result.status != STATUS_SUCCESS:
        failure = NodeFailure(
            str(result.error_code or "remote_rejected"),
            result.message or "外部操作未成功",
        )
        failure.operation_record = operation_record  # type: ignore[attr-defined]
        failure.needs_manual_confirmation = result.status == STATUS_NEEDS_MANUAL_CONFIRMATION  # type: ignore[attr-defined]
        raise failure
    return NodeResult(
        outputs={
            "data": RuntimeValue(value=dict(result.data)),
            "status": RuntimeValue(value=result.status),
            "operation_record": RuntimeValue(value=operation_record),
        },
        trace={
            "connection_display_name": resolved.get("connection_display_name"),
            "operation_display_name": resolved.get("operation_display_name"),
            "effect": effect,
            "status": result.status,
            "test_mode": test_mode,
            "operation_record": operation_record,
        },
    )


# -- 12. output ------------------------------------------------------------
def exec_output(ctx: ExecutionContext, node: dict[str, Any], resolver: ValueResolver) -> NodeResult:
    config = node.get("config") or {}
    output_object: dict[str, Any] = {}
    primary_value: Any = None
    adopted: set[str] = set()
    for spec in config.get("fields") or []:
        if not isinstance(spec, dict):
            continue
        key = str(spec.get("key") or "")
        ref = spec.get("value_ref")
        if not resolver.has_value(ref):
            if spec.get("nullable"):
                output_object[key] = None
                continue
            raise NodeFailure("workflow_output_missing", f"返回字段 {spec.get('label') or key} 没有可用结果")
        try:
            resolved = resolver.resolve(ref, field_name=f"fields.{key}")
        except NodeFailure as exc:
            if spec.get("nullable"):
                output_object[key] = None
                continue
            raise NodeFailure("workflow_output_missing", exc.message) from exc
        if resolved.value is None and not spec.get("nullable"):
            raise NodeFailure("workflow_output_missing", f"返回字段 {spec.get('label') or key} 没有可用结果")
        output_object[key] = resolved.value
        # Only what the returned fields really carry becomes a displayed source.
        adopted.update(resolved.all_refs())
        if spec.get("primary"):
            primary_value = resolved.value
    text = (
        primary_value
        if isinstance(primary_value, str)
        else json.dumps(primary_value, ensure_ascii=False)
        if primary_value is not None
        else ""
    )
    return NodeResult(
        outputs={
            "output_object": RuntimeValue(value=output_object),
            "output_text": RuntimeValue(value=text),
            "adopted_source_refs": RuntimeValue(value=sorted(adopted)),
        },
        # ``output`` collects exactly what its fields carry; the ambient control
        # lineage of the taken path is applied by the Coordinator.
        trace={
            "field_keys": sorted(output_object),
            "primary_key": next(
                (
                    str(item.get("key") or "")
                    for item in config.get("fields") or []
                    if isinstance(item, dict) and item.get("primary")
                ),
                "",
            ),
            "source_ref_count": len(adopted),
            "adopted_source_refs": sorted(adopted)[:MAX_TRACE_ITEMS],
            "output_preview": _summary_text(text),
        },
    )


def exec_document_prepare(ctx, node, resolver):
    from app.services.document_section_organize import prepare
    return prepare(ctx)


def exec_document_merge(ctx, node, resolver):
    from app.services.document_section_organize import merge
    return merge(ctx)


def exec_table_prepare(ctx, node, resolver):
    if node['config'].get('mode') == 'user_table_review/v1':
        from app.services.user_table_review import prepare
        if ctx.user_table_definition is None:
            raise NodeFailure('workflow_table_input_invalid')
        inputs={k:resolver.resolve(node['config'][k+'_ref'],field_name=k+'_ref').value for k in ('file','mapping')}
        return prepare(ctx,inputs)
    raise NodeFailure('workflow_table_profile_invalid', '表格审核组合不可用')


def exec_table_review_result(ctx, node, resolver):
    if node['config'].get('mode') == 'user_table_review/v1':
        from app.services.user_table_review import result_node
        return result_node(ctx,node,resolver)
    raise NodeFailure('workflow_table_profile_invalid', '表格审核组合不可用')


NODE_EXECUTORS: dict[str, Callable[..., NodeResult]] = {
    'document_prepare': exec_document_prepare,
    'document_merge': exec_document_merge,
    "table_prepare": exec_table_prepare, "table_review_result": exec_table_review_result,
    "start_input": exec_start_input,
    "document_extract": exec_document_extract,
    "grounded_structure_extract": exec_grounded_structure_extract,
    "knowledge_retrieval": exec_knowledge_retrieval,
    "llm": exec_llm,
    "template_transform": exec_template_transform,
    "list_operator": exec_list_operator,
    "skill": exec_skill,
    "condition": exec_condition,
    "merge": exec_merge,
    "iteration": exec_iteration,
    "external_action": exec_external_action,
    "output": exec_output,
}


__all__ = [
    "ExecutionContext",
    "NodeFailure",
    "NodeResult",
    "NODE_EXECUTORS",
    "outputs_summary",
    "RunCancelled",
    "RuntimeValue",
    "ValueResolver",
    "WorkflowReceiptRegistry",
]
