"""Shared builders and a run harness for the ``general_workflow_v2`` M3 tests.

The harness patches only the host boundaries a unit test cannot own — the
Coordinator's database connection, the cancel probe, the checkpoint write and
the run-proof write.  Everything else (validator, scheduler, executors, source
propagation) runs for real, so a test failure means the production path is
wrong rather than the fixture.
"""

from __future__ import annotations

import json
import threading
from contextlib import ExitStack, contextmanager
from typing import Any
from unittest.mock import MagicMock, patch

RUNTIME = "app.services.general_workflow_v2_runtime"
SERVICE = "app.services.general_workflow_v2_service"
EXECUTORS = "app.services.general_workflow_v2_executors"


def ref(node_id: str, output_key: str, path: list[Any] | None = None) -> dict[str, Any]:
    return {"scope": "node", "node_id": node_id, "output_key": output_key, "path": list(path or [])}


def item_ref(output_key: str = "item", path: list[Any] | None = None) -> dict[str, Any]:
    return {"scope": "iteration", "output_key": output_key, "path": list(path or [])}


def node(
    node_id: str,
    node_type: str,
    config: dict[str, Any],
    *,
    label: str = "",
    error_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": node_type,
        "node_version": 1,
        "label": label or node_id,
        "position": {"x": 0, "y": 0},
        "config": config,
        "error_policy": error_policy or {"mode": "stop", "max_attempts": 1},
    }


def edge(edge_id: str, source: str, target: str, source_port: str = "default") -> dict[str, Any]:
    return {
        "id": edge_id,
        "source": source,
        "source_port": source_port,
        "target": target,
        "target_port": "control",
    }


def definition(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    *,
    frozen: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "format": "general_workflow_v2",
        "schema_version": 1,
        "nodes": nodes,
        "edges": edges,
        "frozen_dependencies": manifest(**(frozen or {})),
    }


def manifest(
    *,
    skills: dict[str, Any] | None = None,
    knowledge_scopes: dict[str, Any] | None = None,
    model_routes: dict[str, Any] | None = None,
    external_operations: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "skills": dict(skills or {}),
        "knowledge_scopes": dict(knowledge_scopes or {}),
        "model_routes": dict(model_routes or {}),
        "external_operations": dict(external_operations or {}),
    }


# -- ready-made node configs ----------------------------------------------
def start(node_id: str = "start", fields: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return node(node_id, "start_input", {
        "fields": fields or [
            {"key": "question", "label": "问题", "type": "text", "required": True},
        ],
    })


def output(
    node_id: str = "out",
    *,
    fields: list[dict[str, Any]] | None = None,
    value: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return node(node_id, "output", {
        "fields": fields or [
            {
                "key": "answer",
                "label": "回答",
                "value_ref": value or ref("start", "question"),
                "primary": True,
                "nullable": False,
            }
        ],
    })


def template(node_id: str, text: str, inputs: dict[str, Any]) -> dict[str, Any]:
    return node(node_id, "template_transform", {"template": text, "inputs": inputs})


def llm_node(
    node_id: str,
    *,
    prompt: str = "回答 {{q}}",
    inputs: dict[str, Any] | None = None,
    mode: str = "text",
    json_schema: Any = None,
    error_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return node(
        node_id,
        "llm",
        {
            "prompt_template": prompt,
            "inputs": inputs or {"q": ref("start", "question")},
            "output": {"mode": mode, "json_schema": json_schema},
            "generation": {"temperature": 0.2, "max_tokens": 1024},
        },
        error_policy=error_policy,
    )


# -- the run harness -------------------------------------------------------
class RunRecord:
    """What the Coordinator wrote while the run executed."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.checkpoints: list[dict[str, Any]] = []
        self.snapshot_writes: list[dict[str, Any]] = []

    @property
    def last_checkpoint(self) -> dict[str, Any]:
        return self.checkpoints[-1] if self.checkpoints else {}

    def node_statuses(self) -> dict[str, str]:
        statuses: dict[str, str] = {}
        for entry in self.last_checkpoint.get("nodes") or []:
            statuses[str(entry.get("node_id"))] = str(entry.get("status"))
        return statuses

    def event_types(self) -> list[str]:
        return [str(item.get("event_type")) for item in self.events]


class _ThreadWitness:
    """Records which thread touched a Coordinator-only write.

    The frozen contract says executors never share the Coordinator's connection.
    A unit test that only mocks would not notice a regression here, so the
    harness records the thread of every event / checkpoint / snapshot write and
    the tests assert they all happened on the thread that started the run.
    """

    def __init__(self) -> None:
        self.threads: set[int] = set()

    def note(self) -> None:
        self.threads.add(threading.get_ident())


@contextmanager
def workflow_v2_harness(
    *,
    cancelled: bool = False,
    cancel_after: int | None = None,
    cancel_event: Any | None = None,
    executor_conn: Any | None = None,
    run_snapshot: dict[str, Any] | None = None,
    trust_frozen: bool = True,
    model_snapshot: dict[str, Any] | None = None,
):
    """Patch the host boundaries and collect what the Coordinator wrote."""

    if model_snapshot is None:
        model_snapshot = {"used": True, "mode": "mock"}
    record = RunRecord()
    coordinator_conn = MagicMock()
    coordinator_conn.commit = MagicMock()
    # Table, document and fixed-batch runs take the run's session lock on the
    # coordinator connection; the harness grants it and leaves other SQL as is.
    plain_result = coordinator_conn.execute.return_value

    def coordinator_execute(sql, *args, **kwargs):
        if "pg_try_advisory_lock" in str(sql):
            granted = MagicMock()
            granted.fetchone.return_value = {"acquired": True}
            return granted
        return plain_result

    coordinator_conn.execute.side_effect = coordinator_execute
    worker_conn = executor_conn if executor_conn is not None else MagicMock()
    witness = _ThreadWitness()
    probe_calls = {"count": 0}

    @contextmanager
    def conn_factory():
        yield worker_conn

    def runtime_fetch_one(conn, sql, params=None):
        if "cancel_requested_at" in str(sql):
            probe_calls["count"] += 1
            is_cancelled = (
                cancelled
                or (cancel_after is not None and probe_calls["count"] > cancel_after)
                or (cancel_event is not None and cancel_event.is_set())
            )
            return {
                "status": "cancel_requested" if is_cancelled else "running",
                "cancel_requested_at": "now" if is_cancelled else None,
            }
        return None

    def runtime_execute(conn, sql, params=None):
        if "workflow_trace_json" in str(sql):
            witness.note()
            record.checkpoints.append(json.loads(params[0]))
        return None

    def service_fetch_one(conn, sql, params=None):
        if "skill_version_snapshot_json" in str(sql):
            return {"skill_version_snapshot_json": json.dumps(run_snapshot or {})}
        return None

    def service_execute(conn, sql, params=None):
        if "skill_version_snapshot_json" in str(sql):
            witness.note()
            record.snapshot_writes.append(json.loads(params[0]))
        return None

    def progress(event: dict[str, Any]) -> None:
        witness.note()
        record.events.append(event)

    patches = [
        patch(f"{RUNTIME}.fetch_one", side_effect=runtime_fetch_one),
        patch(f"{RUNTIME}.execute", side_effect=runtime_execute),
        patch(f"{SERVICE}.fetch_one", side_effect=service_fetch_one),
        patch(f"{SERVICE}.execute", side_effect=service_execute),
        patch(f"{SERVICE}.workflow_v2_enabled", return_value=True),
    ]
    if trust_frozen:
        # Scheduler/executor tests supply the frozen manifest directly and run
        # as a published Version.  The live readiness re-check that a published
        # Version normally goes through has its own dedicated tests in
        # test_general_workflow_v2_rag_wiring.
        patches.append(patch(f"{SERVICE}._assert_frozen_manifest_still_runnable"))
    if model_snapshot is not None:
        # Scheduler tests must not depend on whether the developer's environment
        # has a live model registry configured; ``_call_llm_raw`` is what these
        # tests stub.  Real target resolution has its own tests in
        # test_workflow_v2_publish_proof.
        patches.append(
            patch(f"{SERVICE}.resolve_workflow_v2_model", return_value=(None, model_snapshot))
        )
    with patches[0], patches[1], patches[2], patches[3], patches[4]:
        with ExitStack() as extra:
            for item in patches[5:]:
                extra.enter_context(item)
            yield {
                "record": record,
                "conn": coordinator_conn,
                "worker_conn": worker_conn,
                "conn_factory": conn_factory,
                "progress_callback": progress,
                "witness": witness,
            }


@contextmanager
def document_reader(files: dict[str, dict[str, Any]]):
    """Answer the ``document_extract`` queries by SQL shape.

    ``files`` maps ``file_id`` to ``{"doc": {...} | None, "inline": "..."}``.
    """

    def fetch_one(conn, sql, params=None):
        text = str(sql)
        file_id = str((params or ("",))[0])
        entry = files.get(file_id) or {}
        if "FROM kb_documents" in text:
            return entry.get("doc")
        if "inline_context" in text:
            return {"inline_context": entry.get("inline", "")}
        return None

    def fetch_all(conn, sql, params=None):
        doc_id = str((params or ("",))[0])
        for entry in files.values():
            doc = entry.get("doc") or {}
            if str(doc.get("doc_id") or "") == doc_id:
                return entry.get("chunks") or []
        return []

    # The extractor's safety check owns separate DB bindings. Answer those
    # queries too, while keeping its real canonical-source decision in play.
    safety = "app.services.document_table_page_safety_service"
    with patch(f"{EXECUTORS}.fetch_one", side_effect=fetch_one), \
         patch(f"{EXECUTORS}.fetch_all", side_effect=fetch_all), \
         patch(f"{safety}.fetch_one", side_effect=fetch_one), \
         patch(f"{safety}.fetch_all", side_effect=fetch_all):
        yield


def run(harness: dict[str, Any], workflow: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    from app.services.general_workflow_v2_runtime import execute_general_workflow_v2

    kwargs: dict[str, Any] = {
        "parent_skill_id": "sk-1",
        "workflow_definition": workflow,
        "input_text": "",
        "user_id": "u1",
        "is_admin": False,
        "parent_run_id": "run-1",
        "safe_mode": False,
        "runtime_file_ids": [],
        "runtime_files": [],
        "skill_version_id": "sv-1",
        "version_is_published": True,
        "run_purpose": "studio_eval",
        "workflow_inputs": {"question": "指南怎么说"},
        "runtime_options": {},
        "progress_callback": harness["progress_callback"],
        "conn_factory": harness["conn_factory"],
    }
    kwargs.update(overrides)
    return execute_general_workflow_v2(harness["conn"], **kwargs)
