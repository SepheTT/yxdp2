from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from app.core.database import utc_now_iso

TASK_CREATE_TOOL_NAME = "task_create"
TASK_UPDATE_TOOL_NAME = "task_update"
TASK_LIST_TOOL_NAME = "task_list"
TASK_GET_TOOL_NAME = "task_get"
TASK_TOOL_NAMES = (
    TASK_CREATE_TOOL_NAME,
    TASK_UPDATE_TOOL_NAME,
    TASK_LIST_TOOL_NAME,
    TASK_GET_TOOL_NAME,
)

TASK_STATUS_PENDING = "pending"
TASK_STATUS_IN_PROGRESS = "in_progress"
TASK_STATUS_COMPLETED = "completed"
TASK_STATUSES = (TASK_STATUS_PENDING, TASK_STATUS_IN_PROGRESS, TASK_STATUS_COMPLETED)

_DEFAULT_MAX_TASKS = 20
_MAX_SUBJECT_CHARS = 120
_MAX_DESCRIPTION_CHARS = 1000
_MAX_METADATA_JSON_CHARS = 4096
_UNSUPPORTED_PHASE1_FIELDS = {
    "owner",
    "blocks",
    "blocked_by",
    "add_blocks",
    "add_blocked_by",
}


def _clean_text(value: Any, *, field_name: str, max_chars: int, required: bool = False) -> str:
    if value is None:
        text = ""
    elif isinstance(value, str):
        text = value.strip()
    else:
        raise ValueError(f"{field_name} must be a string")
    if required and not text:
        raise ValueError(f"{field_name} is required")
    if len(text) > max_chars:
        raise ValueError(f"{field_name} exceeds {max_chars} characters")
    return text


def _clean_metadata(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict) or isinstance(value, list):
        raise ValueError("metadata must be an object")
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"metadata must be JSON serializable: {exc}") from exc
    if len(encoded) > _MAX_METADATA_JSON_CHARS:
        raise ValueError(f"metadata exceeds {_MAX_METADATA_JSON_CHARS} JSON characters")
    return dict(value)


def _reject_unsupported_phase1_fields(args: dict[str, Any]) -> None:
    for field_name in sorted(_UNSUPPORTED_PHASE1_FIELDS):
        if field_name in args and args.get(field_name) not in (None, "", [], {}):
            raise ValueError(f"{field_name} is not supported by Phase 1 task tools")


def _copy_task(task: dict[str, Any]) -> dict[str, Any]:
    copied = dict(task)
    copied["metadata"] = dict(task.get("metadata") or {})
    return copied


def _compact_task(task: dict[str, Any]) -> dict[str, Any]:
    return {
        "task_id": task.get("task_id"),
        "subject": task.get("subject"),
        "status": task.get("status"),
        "updated_at": task.get("updated_at"),
    }


def _counts(tasks: list[dict[str, Any]]) -> dict[str, int]:
    counts = {status: 0 for status in TASK_STATUSES}
    for task in tasks:
        status = str(task.get("status") or "")
        if status in counts:
            counts[status] += 1
    total = len(tasks)
    return {
        "total": total,
        "pending": counts[TASK_STATUS_PENDING],
        "in_progress": counts[TASK_STATUS_IN_PROGRESS],
        "completed": counts[TASK_STATUS_COMPLETED],
    }


def _display_summary(counts: dict[str, int]) -> str:
    total = int(counts.get("total") or 0)
    completed = int(counts.get("completed") or 0)
    return f"{completed}/{total} 已完成" if total else "暂无任务"


@dataclass
class RuntimeTaskState:
    """Run-local task state for tool_runtime_v1; never persists outside run trace/events."""

    max_tasks: int = _DEFAULT_MAX_TASKS
    _tasks: dict[str, dict[str, Any]] = field(default_factory=dict)
    _next_id: int = 1

    def has_tasks(self) -> bool:
        return bool(self._tasks)

    def snapshot(self) -> list[dict[str, Any]]:
        return [_copy_task(task) for task in self._tasks.values()]

    def counts(self) -> dict[str, int]:
        return _counts(self.snapshot())

    def create(
        self,
        *,
        subject: Any,
        description: Any = "",
        metadata: Any = None,
    ) -> dict[str, Any]:
        if len(self._tasks) >= self.max_tasks:
            raise ValueError(f"task limit exceeded: max {self.max_tasks}")
        now = utc_now_iso()
        task_id = str(self._next_id)
        self._next_id += 1
        task = {
            "task_id": task_id,
            "subject": _clean_text(
                subject,
                field_name="subject",
                max_chars=_MAX_SUBJECT_CHARS,
                required=True,
            ),
            "description": _clean_text(
                description,
                field_name="description",
                max_chars=_MAX_DESCRIPTION_CHARS,
            ),
            "status": TASK_STATUS_PENDING,
            "metadata": _clean_metadata(metadata),
            "created_at": now,
            "updated_at": now,
        }
        self._tasks[task_id] = task
        return _copy_task(task)

    def update(
        self,
        *,
        task_id: Any,
        status: Any = None,
        subject: Any = None,
        description: Any = None,
        metadata: Any = None,
    ) -> dict[str, Any]:
        clean_id = _clean_text(task_id, field_name="task_id", max_chars=64, required=True)
        task = self._tasks.get(clean_id)
        if task is None:
            raise ValueError(f"task not found: {clean_id}")
        if status is not None:
            clean_status = _clean_text(status, field_name="status", max_chars=32, required=True)
            if clean_status not in TASK_STATUSES:
                raise ValueError(f"invalid task status: {clean_status}")
            task["status"] = clean_status
        if subject is not None:
            task["subject"] = _clean_text(
                subject,
                field_name="subject",
                max_chars=_MAX_SUBJECT_CHARS,
                required=True,
            )
        if description is not None:
            task["description"] = _clean_text(
                description,
                field_name="description",
                max_chars=_MAX_DESCRIPTION_CHARS,
            )
        if metadata is not None:
            task["metadata"] = _clean_metadata(metadata)
        task["updated_at"] = utc_now_iso()
        return _copy_task(task)

    def list(self) -> list[dict[str, Any]]:
        return self.snapshot()

    def get(self, *, task_id: Any) -> dict[str, Any]:
        clean_id = _clean_text(task_id, field_name="task_id", max_chars=64, required=True)
        task = self._tasks.get(clean_id)
        if task is None:
            raise ValueError(f"task not found: {clean_id}")
        return _copy_task(task)


def build_task_tool_specs() -> list[Any]:
    from app.services.tool_runtime.registry import Realm, ToolSpec

    return [
        # Side effects are limited to run-local task state, compact events, and trace snapshots.
        ToolSpec(TASK_CREATE_TOOL_NAME, Realm.RUN_STATE, "write", True, False),
        ToolSpec(TASK_UPDATE_TOOL_NAME, Realm.RUN_STATE, "write", True, False),
        ToolSpec(TASK_LIST_TOOL_NAME, Realm.RUN_STATE, "read", False, False),
        ToolSpec(TASK_GET_TOOL_NAME, Realm.RUN_STATE, "read", False, False),
    ]


def _task_create_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": TASK_CREATE_TOOL_NAME,
            "description": "Create a run-local planning/progress task. Task state is not evidence or a clinical conclusion.",
            "parameters": {
                "type": "object",
                "properties": {
                    "subject": {"type": "string", "description": "Short task title."},
                    "description": {"type": "string", "description": "Optional task detail."},
                    "metadata": {"type": "object", "description": "Optional small JSON metadata."},
                },
                "required": ["subject"],
                "additionalProperties": False,
            },
        },
    }


def _task_update_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": TASK_UPDATE_TOOL_NAME,
            "description": "Update one run-local task's progress. Task completion does not validate evidence or final output.",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "status": {"type": "string", "enum": list(TASK_STATUSES)},
                    "subject": {"type": "string"},
                    "description": {"type": "string"},
                    "metadata": {"type": "object"},
                },
                "required": ["task_id"],
                "additionalProperties": False,
            },
        },
    }


def _task_list_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": TASK_LIST_TOOL_NAME,
            "description": "List run-local planning/progress tasks for this run.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    }


def _task_get_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": TASK_GET_TOOL_NAME,
            "description": "Get one run-local planning/progress task by id.",
            "parameters": {
                "type": "object",
                "properties": {"task_id": {"type": "string"}},
                "required": ["task_id"],
                "additionalProperties": False,
            },
        },
    }


def _success_payload(
    *,
    task: dict[str, Any] | None = None,
    tasks: list[dict[str, Any]] | None = None,
    counts: dict[str, int],
    display_title: str,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": True,
        "counts": counts,
        "display_title": display_title,
        "display_summary": _display_summary(counts),
    }
    if task is not None:
        payload["task"] = task
        payload["task_id"] = task["task_id"]
    if tasks is not None:
        payload["tasks"] = tasks
    return payload


def _error_payload(exc: Exception) -> dict[str, Any]:
    return {"ok": False, "error": str(exc)}


def _emit_task_event(dispatch_ctx: Any, *, event_type: str, title: str, task: dict[str, Any]) -> None:
    counts = dispatch_ctx.task_state.counts()
    dispatch_ctx.emit(
        event_type,
        "done",
        title,
        payload={
            "task_id": task["task_id"],
            "task": _compact_task(task),
            "counts": counts,
            "display_title": title,
            "display_summary": _display_summary(counts),
        },
    )


def build_task_tool_catalog() -> dict[str, Any]:
    from app.services.tool_runtime.registry import ToolBuilder, ToolDispatchResult

    def create_executor(_run_ctx: Any, dispatch_ctx: Any):
        def execute(args: dict[str, Any]) -> Any:
            try:
                _reject_unsupported_phase1_fields(args)
                task = dispatch_ctx.task_state.create(
                    subject=args.get("subject"),
                    description=args.get("description", ""),
                    metadata=args.get("metadata"),
                )
                _emit_task_event(
                    dispatch_ctx,
                    event_type="agent_task_created",
                    title="任务已创建",
                    task=task,
                )
                return ToolDispatchResult(
                    _success_payload(
                        task=task,
                        counts=dispatch_ctx.task_state.counts(),
                        display_title="任务已创建",
                    )
                )
            except ValueError as exc:
                return ToolDispatchResult(_error_payload(exc))

        return execute

    def update_executor(_run_ctx: Any, dispatch_ctx: Any):
        def execute(args: dict[str, Any]) -> Any:
            try:
                _reject_unsupported_phase1_fields(args)
                task = dispatch_ctx.task_state.update(
                    task_id=args.get("task_id"),
                    status=args.get("status"),
                    subject=args.get("subject"),
                    description=args.get("description"),
                    metadata=args.get("metadata"),
                )
                _emit_task_event(
                    dispatch_ctx,
                    event_type="agent_task_updated",
                    title="任务已更新",
                    task=task,
                )
                return ToolDispatchResult(
                    _success_payload(
                        task=task,
                        counts=dispatch_ctx.task_state.counts(),
                        display_title="任务已更新",
                    )
                )
            except ValueError as exc:
                return ToolDispatchResult(_error_payload(exc))

        return execute

    def list_executor(_run_ctx: Any, dispatch_ctx: Any):
        def execute(_args: dict[str, Any]) -> Any:
            tasks = dispatch_ctx.task_state.list()
            return ToolDispatchResult(
                _success_payload(
                    tasks=tasks,
                    counts=dispatch_ctx.task_state.counts(),
                    display_title="任务列表",
                )
            )

        return execute

    def get_executor(_run_ctx: Any, dispatch_ctx: Any):
        def execute(args: dict[str, Any]) -> Any:
            try:
                task = dispatch_ctx.task_state.get(task_id=args.get("task_id"))
                return ToolDispatchResult(
                    _success_payload(
                        task=task,
                        counts=dispatch_ctx.task_state.counts(),
                        display_title="任务详情",
                    )
                )
            except ValueError as exc:
                return ToolDispatchResult(_error_payload(exc))

        return execute

    return {
        TASK_CREATE_TOOL_NAME: ToolBuilder(schema=_task_create_schema(), build_executor=create_executor),
        TASK_UPDATE_TOOL_NAME: ToolBuilder(schema=_task_update_schema(), build_executor=update_executor),
        TASK_LIST_TOOL_NAME: ToolBuilder(schema=_task_list_schema(), build_executor=list_executor),
        TASK_GET_TOOL_NAME: ToolBuilder(schema=_task_get_schema(), build_executor=get_executor),
    }
