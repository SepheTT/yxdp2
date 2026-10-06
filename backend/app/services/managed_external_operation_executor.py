"""The single shared executor for hospital-managed external operations.

Every runtime that may touch an external system — ``default`` Skills,
``deep_agent + tool_runtime_v1`` Skills and (from M3) the ``general_workflow_v2``
``external_action`` node — calls this module. There is deliberately no second
HTTP client, no second auth path, no second redaction rule and no second error
vocabulary.

Safety properties this module owns:

- Only a fixed ``base_url`` plus a declared relative path. No caller-supplied
  URL, no credentials in the URL, no cross-target redirect.
- JSON in, JSON out. Undeclared request fields are dropped before sending;
  only declared response fields come back.
- Fixed 5 s connect / 30 s total timeout and a 2 MiB response ceiling.
- Secrets and full business payloads never enter logs, events, trace, model
  context or the returned result. Only field *names* are recorded.
- Reads are never auto-retried. Writes are single-shot per invocation key: the
  ``external_write_started`` event is committed on its own connection *before*
  the network call, and no database transaction is held while the network call
  runs.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator, Union
from urllib.parse import quote

from app.core.database import bounded_run_connection, fetch_all, get_conn, loads_json
from app.services.general_run_event_service import append_general_run_event
from app.services.managed_external_connection_service import (
    CONNECT_TIMEOUT_SECONDS,
    MAX_RESPONSE_BYTES,
    TOTAL_TIMEOUT_SECONDS,
    ManagedConnectionError,
    ResolvedOperation,
    build_auth_headers,
    resolve_operation_for_execution,
)

# The frozen stable error vocabulary. Nothing else may reach a caller.
EXTERNAL_OPERATION_ERROR_CODES = (
    "connection_not_found",
    "connection_inactive",
    "connection_not_ready",
    "operation_not_found",
    "operation_contract_mismatch",
    "invalid_input",
    "authentication_failed",
    "network_timeout",
    "remote_rejected",
    "response_too_large",
    "response_invalid",
    "duplicate_write_blocked",
    "write_result_unknown",
)

STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"
STATUS_NEEDS_MANUAL_CONFIRMATION = "needs_manual_confirmation"

EVENT_WRITE_STARTED = "external_write_started"
EVENT_WRITE_FINISHED = "external_write_finished"
EVENT_WRITE_SAMPLE = "external_write_sample"

TEST_MODE_REAL = "real"
TEST_MODE_SAMPLE = "sample"

# The one run purpose that may rehearse a write. Sample eligibility is decided
# from persisted `general_runs.run_purpose`, never from caller options.
STUDIO_EVAL_RUN_PURPOSE = "studio_eval"


@dataclass(frozen=True)
class ExternalOperationResult:
    """The one result contract shared by both Skill runtimes and Workflow."""

    status: str
    connection_id: str
    operation_id: str
    effect: str
    data: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    message: str = ""
    duration_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "connection_id": self.connection_id,
            "operation_id": self.operation_id,
            "effect": self.effect,
            "data": dict(self.data),
            "error_code": self.error_code,
            "message": self.message,
            "duration_ms": self.duration_ms,
        }


@dataclass(frozen=True)
class SkillWriteInvocation:
    """Skill invocation identity: one real send per run, connection, operation."""

    run_id: str

    def invocation_key(self, connection_id: str, operation_id: str) -> str:
        return f"skill:{self.run_id}:{connection_id}:{operation_id}"


@dataclass(frozen=True)
class WorkflowWriteInvocation:
    """Workflow invocation identity: one real send per run, node, iteration item.

    ``node_id`` is the external write node's own id, which the V2 validator
    already forces to be unique across the whole definition including iteration
    bodies. Top-level writes use ``iteration_index=None``.
    """

    run_id: str
    node_id: str
    iteration_index: int | None = None

    def invocation_key(self, connection_id: str, operation_id: str) -> str:
        index = "top" if self.iteration_index is None else str(int(self.iteration_index))
        return f"workflow:{self.run_id}:{self.node_id}:{index}"


Invocation = Union[SkillWriteInvocation, WorkflowWriteInvocation]


@contextmanager
def _guard_connection() -> Iterator[Any]:
    """A dedicated short-lived connection for the write guard.

    Deliberately not the caller's connection: the started event must commit on
    its own, and no transaction may stay open across the network call.
    """

    with bounded_run_connection(get_conn) as conn:
        yield conn


def _result(
    *,
    status: str,
    connection_id: str,
    operation_id: str,
    effect: str,
    data: dict[str, Any] | None = None,
    error_code: str | None = None,
    message: str = "",
    started: float | None = None,
) -> ExternalOperationResult:
    duration_ms = 0 if started is None else int((time.monotonic() - started) * 1000)
    return ExternalOperationResult(
        status=status,
        connection_id=connection_id,
        operation_id=operation_id,
        effect=effect,
        data=data or {},
        error_code=error_code,
        message=message,
        duration_ms=duration_ms,
    )


# -- request field mapping -------------------------------------------------


def _type_ok(value: Any, declared: str) -> bool:
    if declared == "text":
        return isinstance(value, str)
    if declared == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if declared == "boolean":
        return isinstance(value, bool)
    if declared == "object":
        return isinstance(value, dict)
    if declared == "list":
        return isinstance(value, list)
    return False


class _InputError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def map_request_fields(operation: dict[str, Any], inputs: Any) -> dict[str, dict[str, Any]]:
    """Drop undeclared fields, then enforce required-ness and declared types.

    Returns ``{"path": {...}, "query": {...}, "body": {...}}``. Even when a
    model bypasses the advertised schema it cannot add a field or retarget the
    request, because only declared keys survive this step.
    """

    if inputs is None:
        payload: dict[str, Any] = {}
    elif isinstance(inputs, dict):
        payload = inputs
    else:
        raise _InputError("inputs must be an object")

    declared = {str(item.get("field_key")): item for item in operation.get("request_fields") or []}
    buckets: dict[str, dict[str, Any]] = {"path": {}, "query": {}, "body": {}}
    for key, spec in declared.items():
        if key not in payload or payload.get(key) is None:
            if spec.get("required"):
                raise _InputError(f"missing required field: {key}")
            continue
        value = payload[key]
        if not _type_ok(value, str(spec.get("type") or "")):
            raise _InputError(f"field {key} must be {spec.get('type')}")
        buckets[str(spec.get("location"))][key] = value
    return buckets


def _build_url(base_url: str, path: str, path_values: dict[str, Any]) -> str:
    resolved = path
    for key, value in path_values.items():
        resolved = resolved.replace("{" + key + "}", quote(str(value), safe=""))
    return base_url.rstrip("/") + resolved


def extract_response_fields(operation: dict[str, Any], payload: Any) -> dict[str, Any]:
    """Project only the declared response fields out of a JSON body."""

    data: dict[str, Any] = {}
    for spec in operation.get("response_fields") or []:
        cursor: Any = payload
        for segment in spec.get("source_path") or []:
            if isinstance(cursor, dict) and segment in cursor:
                cursor = cursor[segment]
            else:
                cursor = None
                break
        key = str(spec.get("field_key"))
        if cursor is None:
            if spec.get("required"):
                raise _InputError(f"required response field is missing: {key}")
            continue
        if not _type_ok(cursor, str(spec.get("type") or "")):
            raise _InputError(f"response field {key} is not {spec.get('type')}")
        data[key] = cursor
    return data


# -- write guard -----------------------------------------------------------


def _existing_write_state(conn: Any, run_id: str, invocation_key: str) -> str | None:
    """Return ``started`` / ``success`` / ``failed`` / ``unknown`` for this key."""

    rows = fetch_all(
        conn,
        """
        SELECT event_type, status, payload_json
          FROM general_run_events
         WHERE run_id = %s AND event_type IN (%s, %s)
         ORDER BY seq ASC
        """,
        (run_id, EVENT_WRITE_STARTED, EVENT_WRITE_FINISHED),
    )
    state: str | None = None
    for row in rows:
        payload = loads_json(row.get("payload_json"), {}) or {}
        if str(payload.get("invocation_key") or "") != invocation_key:
            continue
        if str(row.get("event_type")) == EVENT_WRITE_STARTED:
            state = "started"
        else:
            state = str(row.get("status") or "unknown")
    return state


def _load_run_purpose(run_id: str) -> str | None:
    """Host-owned run purpose for one persisted run.

    This is the trust boundary for sample mode: the caller's runtime options
    cannot change ``general_runs.run_purpose``, so a production run can never
    talk itself into a fake external write.
    """

    with _guard_connection() as guard_conn:
        row = guard_conn.execute(
            "SELECT run_purpose FROM general_runs WHERE run_id = %s", (run_id,)
        ).fetchone()
        guard_conn.rollback()
    if row is None:
        return None
    value = row["run_purpose"] if isinstance(row, dict) else row[0]
    return str(value or "")


def _record_sample_write(
    *,
    run_id: str,
    invocation_key: str,
    connection_id: str,
    operation_id: str,
    request_field_keys: list[str],
    response_field_keys: list[str],
) -> None:
    """Host-owned audit fact that a sample write really ran in this run.

    Written by the host, never by the caller, and carrying field names only.
    A sample deliberately does not claim the invocation key: repeating a sample
    from the test workbench must stay free.
    """

    with _guard_connection() as guard_conn:
        append_general_run_event(
            guard_conn,
            run_id,
            event_type=EVENT_WRITE_SAMPLE,
            status="success",
            label="外部写入样例测试",
            payload={
                "invocation_key": invocation_key,
                "connection_id": connection_id,
                "operation_id": operation_id,
                "effect": "write",
                "test_mode": TEST_MODE_SAMPLE,
                "request_field_keys": sorted(request_field_keys),
                "response_field_keys": sorted(response_field_keys),
            },
        )
        guard_conn.commit()


def executed_external_write_modes(conn: Any, run_id: str) -> dict[str, str]:
    """Which external writes this run actually executed successfully, and how.

    Derived from host-written run events only — the caller cannot append to
    ``general_run_events`` — so this is the fact the publish gate trusts. A
    write that was never called, failed, or ended unknown is absent, and a
    ``sample`` entry can never be mistaken for a ``real`` one.

    Returns ``{"connection_id:operation_id": "sample" | "real"}``. When one
    operation has both, ``real`` wins: it is the stronger evidence.
    """

    rows = fetch_all(
        conn,
        """
        SELECT event_type, status, payload_json
          FROM general_run_events
         WHERE run_id = %s AND event_type IN (%s, %s)
         ORDER BY seq ASC
        """,
        (run_id, EVENT_WRITE_FINISHED, EVENT_WRITE_SAMPLE),
    )
    modes: dict[str, str] = {}
    for row in rows:
        if str(row.get("status") or "") != "success":
            continue
        payload = loads_json(row.get("payload_json"), {}) or {}
        connection_id = str(payload.get("connection_id") or "")
        operation_id = str(payload.get("operation_id") or "")
        if not connection_id or not operation_id:
            continue
        mode = (
            TEST_MODE_SAMPLE
            if str(row.get("event_type")) == EVENT_WRITE_SAMPLE
            else TEST_MODE_REAL
        )
        key = f"{connection_id}:{operation_id}"
        if modes.get(key) != TEST_MODE_REAL:
            modes[key] = mode
    return dict(sorted(modes.items()))


def unconfirmed_external_writes(conn: Any, run_id: str) -> list[str]:
    """Invocation keys of writes this run may have delivered but cannot confirm.

    A key is unconfirmed when the host committed ``external_write_started`` and
    either never wrote a terminal event (the worker died mid-flight) or wrote one
    whose outcome was ``unknown``. Callers must surface this rather than report a
    plain success or a plain cancellation: the external system may well have
    applied the write.
    """

    rows = fetch_all(
        conn,
        """
        SELECT event_type, status, payload_json
          FROM general_run_events
         WHERE run_id = %s AND event_type IN (%s, %s)
         ORDER BY seq ASC
        """,
        (run_id, EVENT_WRITE_STARTED, EVENT_WRITE_FINISHED),
    )
    state_by_key: dict[str, str] = {}
    for row in rows:
        payload = loads_json(row.get("payload_json"), {}) or {}
        key = str(payload.get("invocation_key") or "")
        if not key:
            continue
        if str(row.get("event_type")) == EVENT_WRITE_STARTED:
            state_by_key[key] = "started"
        else:
            state_by_key[key] = str(row.get("status") or "unknown")
    return sorted(key for key, state in state_by_key.items() if state in {"started", "unknown"})


def executed_workflow_write_nodes(conn: Any, run_id: str) -> dict[str, str]:
    """Which Workflow *write nodes* this run really executed, and how.

    Workflow write identity is ``{run_id, external_action_node_id,
    iteration_index}``, so the node id is read back out of the host-written
    ``invocation_key``.  Two nodes that reuse the same connection/operation stay
    distinct: executing one can never make the other look tested.

    Returns ``{node_id: "sample" | "real"}``; ``real`` wins when a node has both.
    """

    rows = fetch_all(
        conn,
        """
        SELECT event_type, status, payload_json
          FROM general_run_events
         WHERE run_id = %s AND event_type IN (%s, %s)
         ORDER BY seq ASC
        """,
        (run_id, EVENT_WRITE_FINISHED, EVENT_WRITE_SAMPLE),
    )
    modes: dict[str, str] = {}
    for row in rows:
        if str(row.get("status") or "") != "success":
            continue
        payload = loads_json(row.get("payload_json"), {}) or {}
        key = str(payload.get("invocation_key") or "")
        # ``workflow:<run_id>:<node_id>:<top|index>``
        if not key.startswith("workflow:"):
            continue
        parts = key.split(":")
        if len(parts) < 4:
            continue
        node_id = parts[-2]
        if not node_id:
            continue
        mode = (
            TEST_MODE_SAMPLE
            if str(row.get("event_type")) == EVENT_WRITE_SAMPLE
            else TEST_MODE_REAL
        )
        if modes.get(node_id) != TEST_MODE_REAL:
            modes[node_id] = mode
    return dict(sorted(modes.items()))


def _claim_write(
    *,
    run_id: str,
    invocation_key: str,
    connection_id: str,
    operation_id: str,
    request_field_keys: list[str],
) -> str | None:
    """Lock the run, reject a repeat, commit the started event, then return.

    Returns ``None`` when the caller may send, otherwise the blocking state.
    The transaction is committed before this function returns so the network
    call never runs inside it.
    """

    with _guard_connection() as guard_conn:
        run_row = guard_conn.execute(
            "SELECT run_id FROM general_runs WHERE run_id = %s FOR UPDATE", (run_id,)
        ).fetchone()
        if run_row is None:
            guard_conn.rollback()
            return "no_run"
        state = _existing_write_state(guard_conn, run_id, invocation_key)
        if state is not None:
            guard_conn.rollback()
            return state
        append_general_run_event(
            guard_conn,
            run_id,
            event_type=EVENT_WRITE_STARTED,
            status="running",
            label="外部写入开始",
            payload={
                "invocation_key": invocation_key,
                "connection_id": connection_id,
                "operation_id": operation_id,
                "effect": "write",
                "request_field_keys": sorted(request_field_keys),
            },
        )
        guard_conn.commit()
    return None


def _finish_write(
    *,
    run_id: str,
    invocation_key: str,
    connection_id: str,
    operation_id: str,
    result: ExternalOperationResult,
    response_field_keys: list[str],
) -> None:
    event_status = {
        STATUS_SUCCESS: "success",
        STATUS_FAILED: "failed",
        STATUS_NEEDS_MANUAL_CONFIRMATION: "unknown",
    }.get(result.status, "unknown")
    with _guard_connection() as guard_conn:
        append_general_run_event(
            guard_conn,
            run_id,
            event_type=EVENT_WRITE_FINISHED,
            status=event_status,
            label="外部写入结束",
            payload={
                "invocation_key": invocation_key,
                "connection_id": connection_id,
                "operation_id": operation_id,
                "effect": "write",
                "result_status": result.status,
                "error_code": result.error_code,
                "test_mode": TEST_MODE_REAL,
                "response_field_keys": sorted(response_field_keys),
                "duration_ms": result.duration_ms,
            },
        )
        guard_conn.commit()


# -- transport -------------------------------------------------------------


def _send(resolved: ResolvedOperation, buckets: dict[str, dict[str, Any]]) -> tuple[Any, str | None, str]:
    """Perform the single outbound call. Returns (payload, error_code, message)."""

    import httpx

    operation = resolved.operation
    method = str(operation.get("method") or "GET")
    url = _build_url(resolved.base_url, str(operation.get("path") or "/"), buckets["path"])
    try:
        headers = build_auth_headers(resolved.auth_type, resolved.auth_config, resolved.secret)
    except ManagedConnectionError as exc:
        return None, exc.code, exc.message
    headers = {"Accept": "application/json", **headers}
    body = buckets["body"] if method != "GET" else None

    try:
        with httpx.Client(
            timeout=httpx.Timeout(TOTAL_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS),
            follow_redirects=False,
        ) as client:
            with client.stream(
                method,
                url,
                params=buckets["query"] or None,
                json=body,
                headers=headers,
            ) as response:
                status_code = int(response.status_code)
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_bytes():
                    total += len(chunk)
                    if total > MAX_RESPONSE_BYTES:
                        return None, "response_too_large", "response exceeded 2 MiB"
                    chunks.append(chunk)
                raw = b"".join(chunks)
    except httpx.TimeoutException:
        return None, "network_timeout", "external system did not answer in time"
    except httpx.HTTPError as exc:
        return None, "network_timeout", f"transport failure: {type(exc).__name__}"

    if status_code in {401, 403}:
        return None, "authentication_failed", "external system rejected the credential"
    if status_code in {301, 302, 303, 307, 308}:
        # follow_redirects is off on purpose: a redirect would move the call to
        # a target the information centre never configured.
        return None, "remote_rejected", "external system attempted a redirect"
    if not 200 <= status_code < 300:
        return None, "remote_rejected", f"external system returned HTTP {status_code}"

    if not raw.strip():
        return {}, None, ""
    import json as _json

    try:
        payload = _json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None, "response_invalid", "external system did not return valid JSON"
    return payload, None, ""


# -- public entry point ----------------------------------------------------


def _resolve_target(
    *, connection_id: str, operation_id: str, effect: str
) -> ResolvedOperation:
    """Resolve the connection/operation/secret on a short, private connection.

    The owner lookup runs on its own pooled connection and that transaction is
    rolled back before this function returns, so no executor-owned transaction
    is open while the outbound request is in flight.
    """

    with _guard_connection() as lookup_conn:
        try:
            return resolve_operation_for_execution(
                lookup_conn,
                connection_id=connection_id,
                operation_id=operation_id,
                effect=effect,
            )
        finally:
            lookup_conn.rollback()


def execute_external_operation(
    *,
    connection_id: str,
    operation_id: str,
    effect: str,
    inputs: Any = None,
    invocation: Invocation | None = None,
    test_mode: str = TEST_MODE_REAL,
) -> ExternalOperationResult:
    """Run one managed external operation and return the shared result contract.

    Transaction boundary, stated precisely: the owner lookup is rolled back and
    the write claim is committed before the outbound request starts. The
    terminal event is written afterwards in another short transaction. The
    caller cannot hand in a connection and this call never extends its
    transaction with executor-owned database work.

    It does **not** end whatever transaction the surrounding runtime may already
    hold on its own host connection. Doing so would roll back legitimate work by
    other host tools in the same turn (task writes, child skill runs), which is
    a worse failure than a long-lived read transaction. What the frozen contract
    requires — that no lock taken *for this external write* is held across the
    network — is satisfied by the connections above.
    """

    started = time.monotonic()
    connection_id = str(connection_id or "").strip()
    operation_id = str(operation_id or "").strip()
    effect = str(effect or "").strip()

    def fail(code: str, message: str) -> ExternalOperationResult:
        return _result(
            status=STATUS_FAILED,
            connection_id=connection_id,
            operation_id=operation_id,
            effect=effect,
            error_code=code,
            message=message,
            started=started,
        )

    if effect not in {"read", "write"}:
        return fail("operation_contract_mismatch", f"unsupported effect: {effect}")
    if test_mode not in {TEST_MODE_REAL, TEST_MODE_SAMPLE}:
        return fail("invalid_input", f"unsupported test mode: {test_mode}")
    if test_mode == TEST_MODE_SAMPLE and effect != "write":
        # Sample only exists so a real write can be rehearsed. A read has no
        # side effect, so faking one would only hide a broken contract.
        return fail("invalid_input", "sample mode is only available for write operations")

    try:
        resolved = _resolve_target(
            connection_id=connection_id, operation_id=operation_id, effect=effect
        )
    except ManagedConnectionError as exc:
        code = exc.code if exc.code in EXTERNAL_OPERATION_ERROR_CODES else "operation_contract_mismatch"
        return fail(code, exc.message)

    operation = resolved.operation
    try:
        buckets = map_request_fields(operation, inputs)
    except _InputError as exc:
        return fail("invalid_input", exc.message)
    request_field_keys = [key for bucket in buckets.values() for key in bucket]

    if effect == "read":
        payload, error_code, message = _send(resolved, buckets)
        if error_code:
            return fail(error_code, message)
        try:
            data = extract_response_fields(operation, payload)
        except _InputError as exc:
            return fail("response_invalid", exc.message)
        return _result(
            status=STATUS_SUCCESS,
            connection_id=connection_id,
            operation_id=operation_id,
            effect=effect,
            data=data,
            started=started,
        )

    # -- write path --------------------------------------------------------
    if invocation is None:
        return fail("invalid_input", "external writes require a persisted run invocation")
    run_id = str(getattr(invocation, "run_id", "") or "")
    if not run_id:
        return fail("invalid_input", "external writes require a persisted run invocation")
    invocation_key = invocation.invocation_key(connection_id, operation_id)

    run_purpose = _load_run_purpose(run_id)
    if run_purpose is None:
        return fail("invalid_input", "external writes require a persisted run invocation")

    if test_mode == TEST_MODE_SAMPLE:
        # The purpose comes from the persisted run, not from runtime options, so
        # a production run cannot ask for a rehearsed write. Sample never opens
        # a socket and never claims the invocation key.
        if run_purpose != STUDIO_EVAL_RUN_PURPOSE:
            return fail(
                "invalid_input",
                "sample writes are only available in a saved-version test run",
            )
        sample = operation.get("sample_response")
        if not isinstance(sample, dict):
            return fail("response_invalid", "this operation has no sample response configured")
        try:
            data = extract_response_fields(operation, sample)
        except _InputError as exc:
            return fail("response_invalid", exc.message)
        _record_sample_write(
            run_id=run_id,
            invocation_key=invocation_key,
            connection_id=connection_id,
            operation_id=operation_id,
            request_field_keys=request_field_keys,
            response_field_keys=list(data),
        )
        return _result(
            status=STATUS_SUCCESS,
            connection_id=connection_id,
            operation_id=operation_id,
            effect=effect,
            data=data,
            message="样例测试结果，未真实写入外部系统",
            started=started,
        )

    blocking_state = _claim_write(
        run_id=run_id,
        invocation_key=invocation_key,
        connection_id=connection_id,
        operation_id=operation_id,
        request_field_keys=request_field_keys,
    )
    if blocking_state == "no_run":
        return fail("invalid_input", "external writes require a persisted run invocation")
    if blocking_state in {"success", "failed"}:
        return fail("duplicate_write_blocked", "this write was already sent in this run")
    if blocking_state is not None:
        # started without a terminal event, or a terminal event whose outcome
        # was never confirmed: the host cannot prove the request was not
        # delivered, so it demands a human decision instead of replaying.
        return _result(
            status=STATUS_NEEDS_MANUAL_CONFIRMATION,
            connection_id=connection_id,
            operation_id=operation_id,
            effect=effect,
            error_code="write_result_unknown",
            message="a previous attempt of this write was not confirmed; please check the external system",
            started=started,
        )

    payload, error_code, message = _send(resolved, buckets)
    if error_code in {"network_timeout", "response_too_large", "response_invalid"}:
        # The request may already have reached the external system, so the
        # outcome is unknown rather than failed. No automatic retry ever.
        result = _result(
            status=STATUS_NEEDS_MANUAL_CONFIRMATION,
            connection_id=connection_id,
            operation_id=operation_id,
            effect=effect,
            error_code="write_result_unknown",
            message="the external system did not confirm this write; please check it manually",
            started=started,
        )
    elif error_code:
        result = fail(error_code, message)
    else:
        try:
            data = extract_response_fields(operation, payload)
        except _InputError as exc:
            result = _result(
                status=STATUS_NEEDS_MANUAL_CONFIRMATION,
                connection_id=connection_id,
                operation_id=operation_id,
                effect=effect,
                error_code="write_result_unknown",
                message="the external system answered in an unexpected shape; please check it manually",
                started=started,
            )
        else:
            result = _result(
                status=STATUS_SUCCESS,
                connection_id=connection_id,
                operation_id=operation_id,
                effect=effect,
                data=data,
                started=started,
            )

    _finish_write(
        run_id=run_id,
        invocation_key=invocation_key,
        connection_id=connection_id,
        operation_id=operation_id,
        result=result,
        response_field_keys=list(result.data),
    )
    return result
