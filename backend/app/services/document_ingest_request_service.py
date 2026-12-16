"""Ingest request lifecycle: identity, lease fencing, stage receipts, activation.

Implements D2 (request table), D9 (write-then-switch) and §6.3 (concurrency).
The invariants this module exists to hold:

* one non-terminal request per document, pinned by
  `kb_documents.current_ingest_request_id` under a row lock;
* a worker owns a request only while it holds the current
  `(lease_owner_token, lease_epoch)` — every durable write re-checks it;
* stage receipts are re-verified before a stage is skipped on resume;
* activation is one PG transaction that flips local + PG + pointers together,
  and Qdrant visibility follows from the pointer, never from a second flip.
"""
from __future__ import annotations

import logging
import threading
from typing import Any

from app.core.database import (
    dumps_json,
    execute,
    fetch_all,
    fetch_one,
    get_conn,
    loads_json,
    utc_now_iso,
)
from app.services import document_ingest_contract as contract

logger = logging.getLogger(__name__)


class IngestRequestConflict(Exception):
    """Another non-terminal request already owns this document."""

    def __init__(self, doc_id: str, request_id: str, operation_kind: str):
        self.doc_id = doc_id
        self.request_id = request_id
        self.operation_kind = operation_kind
        super().__init__(f"ingest_in_progress:{doc_id}:{request_id}")


class LeaseLost(Exception):
    """This worker is no longer the owner of the request (fenced)."""

    def __init__(self, request_id: str, reason: str = "lease_lost"):
        self.request_id = request_id
        self.reason = reason
        super().__init__(f"{reason}:{request_id}")


class RequestIdentityConflict(Exception):
    """A leased request is already pinned to a different layer identity."""

    def __init__(self, request_id: str, field: str):
        self.request_id = request_id
        self.field = field
        super().__init__(f"request_identity_conflict:{request_id}:{field}")


# ── Creation ─────────────────────────────────────────────────────────


def create_ingest_request(
    conn: Any,
    *,
    doc_id: str,
    operation_kind: str = contract.OPERATION_ENSURE,
    created_by: str = "system",
    target_parse_run_id: str | None = None,
    requested_identity_hash: str | None = None,
    requested_parse_fact_identity_hash: str | None = None,
    requested_annotation_identity_hash: str | None = None,
    requested_projection_identity_hash: str | None = None,
    target_structure_annotation_id: str | None = None,
    target_projection_id: str | None = None,
    structure_repair_id: str | None = None,
    queue_job_id: str | None = None,
    reuse_existing_ensure: bool = True,
    text_supplement_ack: dict | None = None,
    expected_active_pair: dict | None = None,
    reparse_intent: str = "kb_reparse",
) -> dict[str, Any]:
    """Create (or re-use) the single non-terminal request for a document.

    The caller must commit before enqueuing: the worker looks the row up by
    `request_id`, so an un-committed request would be claimed as missing.
    """
    if operation_kind not in contract.OPERATION_KINDS:
        raise ValueError(f"invalid_operation_kind:{operation_kind}")
    for field, value in (
        ("requested_parse_fact_identity_hash", requested_parse_fact_identity_hash),
        ("requested_annotation_identity_hash", requested_annotation_identity_hash),
        ("requested_projection_identity_hash", requested_projection_identity_hash),
        ("target_structure_annotation_id", target_structure_annotation_id),
        ("target_projection_id", target_projection_id),
        ("structure_repair_id", structure_repair_id),
    ):
        if value is not None and not str(value).strip():
            raise ValueError(f"empty_request_field:{field}")
    if requested_projection_identity_hash is not None and requested_annotation_identity_hash is None:
        raise ValueError("annotation_identity_required")
    if requested_annotation_identity_hash is not None and requested_parse_fact_identity_hash is None:
        raise ValueError("parse_fact_identity_required")
    if operation_kind == contract.OPERATION_STRUCTURE_REPAIR and not str(structure_repair_id or "").strip():
        raise ValueError("structure_repair_id_required")
    document = fetch_one(
        conn,
        """SELECT doc_id, source_file_id, active_parse_run_id,
                  active_retrieval_projection_id, current_ingest_request_id
             FROM kb_documents WHERE doc_id = %s FOR UPDATE""",
        (doc_id,),
    )
    if not document:
        raise ValueError(f"kb_document_not_found:{doc_id}")

    if operation_kind == contract.OPERATION_STRUCTURE_REPAIR and expected_active_pair is not None:
        current_pair = {"parse_run_id": document.get("active_parse_run_id"),
                        "projection_id": document.get("active_retrieval_projection_id")}
        if current_pair != expected_active_pair:
            raise ValueError("structure_repair_active_pair_changed")

    supplement_ack_proof = None
    if operation_kind in {contract.OPERATION_REPARSE, contract.OPERATION_ENSURE, contract.OPERATION_MIGRATION}:
        from app.services.text_supplement_service import guard_reparse

        supplement_ack_proof = guard_reparse(
            conn,
            doc_id,
            intent=reparse_intent,
            ack=text_supplement_ack,
            expected_active_pair=expected_active_pair,
            actor_user_id=created_by.removeprefix("library_reprocess:"),
        )


    current_request_id = str(document.get("current_ingest_request_id") or "").strip()
    if current_request_id:
        current = fetch_one(
            conn,
            "SELECT * FROM document_ingest_requests WHERE request_id = %s",
            (current_request_id,),
        )
        if current and str(current.get("request_status")) not in contract.TERMINAL_REQUEST_STATUSES:
            same_ensure = (
                reuse_existing_ensure
                and operation_kind == contract.OPERATION_ENSURE
                and str(current.get("operation_kind")) == contract.OPERATION_ENSURE
                and all(
                    requested is None or str(current.get(field) or "") == str(requested)
                    for field, requested in (
                        (
                            "requested_parse_fact_identity_hash",
                            requested_parse_fact_identity_hash,
                        ),
                        (
                            "requested_annotation_identity_hash",
                            requested_annotation_identity_hash,
                        ),
                        (
                            "requested_projection_identity_hash",
                            requested_projection_identity_hash,
                        ),
                    )
                )
            )
            if same_ensure:
                return dict(current)
            raise IngestRequestConflict(
                doc_id, current_request_id, str(current.get("operation_kind") or "")
            )
        # Terminal or vanished request: the pointer is stale, drop it.
        execute(
            conn,
            """UPDATE kb_documents SET current_ingest_request_id = NULL
                 WHERE doc_id = %s AND current_ingest_request_id = %s""",
            (doc_id, current_request_id),
        )

    file_row = fetch_one(
        conn,
        "SELECT file_id, file_sha256 FROM files WHERE file_id = %s",
        (document.get("source_file_id"),),
    ) if document.get("source_file_id") else None

    if operation_kind == contract.OPERATION_PROJECTION_REPAIR:
        target = str(target_parse_run_id or "").strip()
        if not target:
            raise ValueError("projection_repair_target_required")
        if target != str(document.get("active_parse_run_id") or "").strip():
            raise ValueError("projection_repair_target_not_active")

    now = utc_now_iso()
    request_id = contract.new_request_id()
    request_created_receipt = contract.stage_receipt(
        stage=contract.STAGE_REQUEST_CREATED,
        request_id=request_id,
        lease_owner_token="",
        lease_epoch=0,
        inputs={
            "source_document_id": doc_id,
            "source_file_id": document.get("source_file_id"),
            "source_file_sha256": (file_row or {}).get("file_sha256"),
            "operation_kind": operation_kind,
            "requested_parse_fact_identity_hash": requested_parse_fact_identity_hash,
            "requested_annotation_identity_hash": requested_annotation_identity_hash,
            "requested_projection_identity_hash": requested_projection_identity_hash,
            "target_parse_run_id": target_parse_run_id,
            "target_structure_annotation_id": target_structure_annotation_id,
            "target_projection_id": target_projection_id,
            "structure_repair_id": structure_repair_id,
        },
        outputs={"request_id": request_id, "outcome": "created"},
        completed_at=now,
    )
    execute(
        conn,
        """INSERT INTO document_ingest_requests(
             request_id, source_document_id, source_file_id, source_file_sha256,
             operation_kind, requested_identity_hash,
             requested_parse_fact_identity_hash, requested_annotation_identity_hash,
             requested_projection_identity_hash, target_parse_run_id,
             target_structure_annotation_id, target_projection_id, structure_repair_id,
             expected_old_active_parse_run_id,
             expected_old_active_retrieval_projection_id,
             request_status, last_completed_stage,
             stage_receipts_json, queue_job_id, lease_epoch, created_by, created_at, updated_at)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            request_id,
            doc_id,
            document.get("source_file_id"),
            (file_row or {}).get("file_sha256"),
            operation_kind,
            requested_identity_hash,
            requested_parse_fact_identity_hash,
            requested_annotation_identity_hash,
            requested_projection_identity_hash,
            target_parse_run_id,
            target_structure_annotation_id,
            target_projection_id,
            structure_repair_id,
            document.get("active_parse_run_id"),
            document.get("active_retrieval_projection_id"),
            contract.REQUEST_QUEUED,
            contract.STAGE_REQUEST_CREATED,
            dumps_json({contract.STAGE_REQUEST_CREATED: request_created_receipt}),
            queue_job_id,
            0,
            created_by,
            now,
            now,
        ),
    )
    if supplement_ack_proof:
        from app.services.text_supplement_service import audit

        audit(conn, "reparse_ack", request_id, doc_id, supplement_ack_proof, created_by)
    execute(
        conn,
        """UPDATE kb_documents
              SET current_ingest_request_id = %s,
                  last_ingest_stage = %s,
                  status_updated_at = NOW()
            WHERE doc_id = %s""",
        (request_id, contract.STAGE_REQUEST_CREATED, doc_id),
    )
    return fetch_one(
        conn, "SELECT * FROM document_ingest_requests WHERE request_id = %s", (request_id,)
    ) or {}


def attach_queue_job(conn: Any, *, request_id: str, queue_job_id: str) -> None:
    execute(
        conn,
        "UPDATE document_ingest_requests SET queue_job_id = %s, updated_at = %s WHERE request_id = %s",
        (queue_job_id, utc_now_iso(), request_id),
    )


def fail_request_enqueue(conn: Any, *, request_id: str, reason: str) -> None:
    """Compensate a failed queue delivery without creating a parse version (D9.1)."""
    execute(
        conn,
        """UPDATE document_ingest_requests
              SET request_status = %s, failure_stage = %s, failure_code = %s,
                  failure_detail = %s, updated_at = %s
            WHERE request_id = %s""",
        (
            contract.REQUEST_FAILED,
            contract.STAGE_REQUEST_CREATED,
            contract.FAILURE_QUEUE_UNAVAILABLE,
            str(reason)[:500],
            utc_now_iso(),
            request_id,
        ),
    )
    settle_unfinished_parse_runs(conn, request_id=request_id)
    # Only clear the pointer if it still points at *this* request.
    execute(
        conn,
        """UPDATE kb_documents SET current_ingest_request_id = NULL, status_updated_at = NOW()
            WHERE current_ingest_request_id = %s""",
        (request_id,),
    )


# ── Lease / fencing ──────────────────────────────────────────────────


def claim_request(conn: Any, *, request_id: str) -> dict[str, Any] | None:
    """Single-statement CAS claim. Returns None when the claim is refused.

    Refused means either a terminal request (replayed delivery) or a live lease
    held by another worker; both cases must exit rather than write anything.
    """
    owner_token = contract.new_lease_owner_token()
    row = fetch_one(
        conn,
        f"""UPDATE document_ingest_requests
               SET request_status = 'running',
                   lease_owner_token = %s,
                   lease_epoch = lease_epoch + 1,
                   lease_expires_at = NOW() + INTERVAL '{int(contract.LEASE_TTL_SECONDS)} seconds',
                   updated_at = %s
             WHERE request_id = %s
               AND (
                     request_status = 'queued'
                     OR (request_status = 'running'
                         AND (lease_expires_at IS NULL OR lease_expires_at < NOW()))
                   )
         RETURNING *""",
        (owner_token, utc_now_iso(), request_id),
    )
    return dict(row) if row else None


def renew_lease(conn: Any, *, request_id: str, lease_owner_token: str, lease_epoch: int) -> None:
    row = fetch_one(
        conn,
        f"""UPDATE document_ingest_requests
               SET lease_expires_at = NOW() + INTERVAL '{int(contract.LEASE_TTL_SECONDS)} seconds',
                   updated_at = %s
             WHERE request_id = %s AND lease_owner_token = %s AND lease_epoch = %s
         RETURNING request_id""",
        (utc_now_iso(), request_id, lease_owner_token, int(lease_epoch)),
    )
    if not row:
        raise LeaseLost(request_id)


def assert_lease(conn: Any, *, request_id: str, lease_owner_token: str, lease_epoch: int) -> dict[str, Any]:
    """Re-check ownership before and after every durable write (D2 fencing)."""
    row = fetch_one(
        conn,
        """SELECT * FROM document_ingest_requests
            WHERE request_id = %s AND lease_owner_token = %s AND lease_epoch = %s
              AND (lease_expires_at IS NULL OR lease_expires_at >= NOW())""",
        (request_id, lease_owner_token, int(lease_epoch)),
    )
    if not row:
        raise LeaseLost(request_id)
    if str(row.get("request_status")) in contract.TERMINAL_REQUEST_STATUSES:
        raise LeaseLost(request_id, reason="request_terminal")
    return dict(row)


class LeaseHeartbeat:
    """Keep one worker's lease alive across a long stage (§6.3).

    A single parse can burn most of the job timeout, so the lease has to be
    renewed *while* it runs or the TTL expires under a worker that is still
    working and a second worker claims the same request.

    Renewal takes its own connection per tick: psycopg connections are not safe
    to share across threads, so the owning flow's connection may never be
    touched from here, and holding a dedicated one open would pin a pool slot
    for the whole job.

    A lost lease is latched and never recovered — `fence()` then fails the
    owning flow *before* its next durable write instead of letting it keep
    writing under a lease somebody else now owns.
    """

    def __init__(
        self,
        *,
        request_id: str,
        lease_owner_token: str,
        lease_epoch: int,
        interval_seconds: float = contract.LEASE_RENEW_INTERVAL_SECONDS,
        conn_factory: Any = None,
        cancel_event: Any = None,
    ) -> None:
        self.request_id = request_id
        self.lease_owner_token = lease_owner_token
        self.lease_epoch = int(lease_epoch)
        self._interval = float(interval_seconds)
        self._conn_factory = conn_factory or get_conn
        self._cancel_event = cancel_event
        self._stop = threading.Event()
        self._lost: LeaseLost | None = None
        self._thread: threading.Thread | None = None

    # ── lifecycle ────────────────────────────────────────────────────

    def start(self) -> "LeaseHeartbeat":
        if self._thread is None:
            self._thread = threading.Thread(
                target=self._loop, name=f"lease-heartbeat-{self.request_id}", daemon=True
            )
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=5)

    def __enter__(self) -> "LeaseHeartbeat":
        return self.start()

    def __exit__(self, *exc_info: Any) -> None:
        self.stop()

    # ── fencing ──────────────────────────────────────────────────────

    @property
    def lost(self) -> LeaseLost | None:
        return self._lost

    def check(self) -> None:
        """Raise if renewal already observed the loss, without a round trip."""
        if self._cancel_event is not None and self._cancel_event.is_set():
            raise RuntimeError("ingest_cancelled")
        if self._lost is not None:
            raise self._lost

    def fence(self, conn: Any) -> dict[str, Any]:
        """Ownership gate for a durable write: latched loss first, then the row."""
        self.check()
        return assert_lease(
            conn,
            request_id=self.request_id,
            lease_owner_token=self.lease_owner_token,
            lease_epoch=self.lease_epoch,
        )

    # ── internals ────────────────────────────────────────────────────

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            if not self.renew_once():
                return

    def renew_once(self) -> bool:
        """One renewal attempt. Returns False once the lease is gone for good."""
        try:
            with self._conn_factory() as conn:
                renew_lease(
                    conn,
                    request_id=self.request_id,
                    lease_owner_token=self.lease_owner_token,
                    lease_epoch=self.lease_epoch,
                )
        except LeaseLost as exc:
            self._lost = exc
            self._stop.set()
            logger.warning(
                "Lease lost for request=%s (%s); fencing the owning worker", self.request_id, exc.reason
            )
            return False
        except Exception as exc:  # noqa: BLE001 - a transient DB error is retried next tick
            logger.warning("Lease renewal attempt failed for request=%s: %s", self.request_id, exc)
        return True


# ── Stage receipts ───────────────────────────────────────────────────


def load_stage_receipts(request_row: dict[str, Any]) -> dict[str, Any]:
    receipts = loads_json(request_row.get("stage_receipts_json"), {})
    return receipts if isinstance(receipts, dict) else {}


def parse_progress(request_row: dict[str, Any]) -> dict[str, int] | None:
    """Optional advisory progress; never a completed-stage or admission receipt."""
    value = load_stage_receipts(request_row).get("parser_progress")
    if not isinstance(value, dict):
        return None
    fields = ("total_pages", "processed_pages", "recognized_pages", "failed_pages")
    if any(isinstance(value.get(f), bool) or not isinstance(value.get(f), int) for f in fields):
        return None
    total, processed, recognized, failed = (value[f] for f in fields)
    if not 0 <= recognized <= processed <= total or failed != processed - recognized or total <= 0:
        return None
    return {f: value[f] for f in fields}


def record_parse_progress(conn: Any, *, request_id: str, lease_owner_token: str,
                          lease_epoch: int, progress: dict[str, int]) -> None:
    current = assert_lease(conn, request_id=request_id, lease_owner_token=lease_owner_token, lease_epoch=lease_epoch)
    receipts = load_stage_receipts(current)
    value = {**progress, "lease_epoch": int(lease_epoch), "updated_at": utc_now_iso()}
    valid = parse_progress({"stage_receipts_json": dumps_json({"parser_progress": value})})
    if valid is None:
        raise ValueError("invalid_parse_progress")
    old = receipts.get("parser_progress") or {}
    if old.get("lease_epoch") == lease_epoch:
        if old.get("total_pages") != value["total_pages"]:
            raise ValueError("parse_progress_total_changed")
        if (value["processed_pages"] < old.get("processed_pages", 0)
                or value["recognized_pages"] < old.get("recognized_pages", 0)):
            return
    receipts["parser_progress"] = value
    row = fetch_one(conn, """UPDATE document_ingest_requests
        SET stage_receipts_json=%s, updated_at=%s
        WHERE request_id=%s AND lease_owner_token=%s AND lease_epoch=%s
          AND request_status='running' AND (lease_expires_at IS NULL OR lease_expires_at >= NOW())
        RETURNING request_id""",
        (dumps_json(receipts), value["updated_at"], request_id, lease_owner_token, int(lease_epoch)))
    if not row:
        raise LeaseLost(request_id)


def record_incremental_request_identity(
    conn: Any,
    *,
    request_id: str,
    lease_owner_token: str,
    lease_epoch: int,
    requested_parse_fact_identity_hash: str | None = None,
    requested_annotation_identity_hash: str | None = None,
    requested_projection_identity_hash: str | None = None,
    target_parse_run_id: str | None = None,
    target_structure_annotation_id: str | None = None,
    target_projection_id: str | None = None,
) -> dict[str, Any]:
    """Pin newly available identities without allowing an earlier pin to move."""
    updates = {
        "requested_parse_fact_identity_hash": requested_parse_fact_identity_hash,
        "requested_annotation_identity_hash": requested_annotation_identity_hash,
        "requested_projection_identity_hash": requested_projection_identity_hash,
        "target_parse_run_id": target_parse_run_id,
        "target_structure_annotation_id": target_structure_annotation_id,
        "target_projection_id": target_projection_id,
    }
    requested = {key: str(value).strip() for key, value in updates.items() if value is not None}
    empty_field = next((field for field, value in requested.items() if not value), None)
    if empty_field:
        raise ValueError(f"empty_request_field:{empty_field}")
    if not requested:
        return assert_lease(
            conn,
            request_id=request_id,
            lease_owner_token=lease_owner_token,
            lease_epoch=lease_epoch,
        )

    current = assert_lease(
        conn,
        request_id=request_id,
        lease_owner_token=lease_owner_token,
        lease_epoch=lease_epoch,
    )
    for field, value in requested.items():
        existing = str(current.get(field) or "").strip()
        if existing and existing != value:
            raise RequestIdentityConflict(request_id, field)
    resulting_parse_identity = requested.get(
        "requested_parse_fact_identity_hash",
        str(current.get("requested_parse_fact_identity_hash") or "").strip(),
    )
    resulting_annotation_identity = requested.get(
        "requested_annotation_identity_hash",
        str(current.get("requested_annotation_identity_hash") or "").strip(),
    )
    resulting_projection_identity = requested.get(
        "requested_projection_identity_hash",
        str(current.get("requested_projection_identity_hash") or "").strip(),
    )
    if resulting_projection_identity and not resulting_annotation_identity:
        raise ValueError("annotation_identity_required")
    if resulting_annotation_identity and not resulting_parse_identity:
        raise ValueError("parse_fact_identity_required")

    assignments = ", ".join(f"{field} = COALESCE({field}, %s)" for field in requested)
    params = [*requested.values(), utc_now_iso(), request_id, lease_owner_token, int(lease_epoch)]
    row = fetch_one(
        conn,
        f"""UPDATE document_ingest_requests
                SET {assignments}, updated_at = %s
              WHERE request_id = %s AND lease_owner_token = %s AND lease_epoch = %s
                AND request_status = 'running'
                AND (lease_expires_at IS NULL OR lease_expires_at >= NOW())
          RETURNING *""",
        tuple(params),
    )
    if not row:
        raise LeaseLost(request_id)
    return dict(row)


# Alias used by callers that think in terms of gradually materialized layers.
record_incremental_request_identities = record_incremental_request_identity


def record_stage(
    conn: Any,
    *,
    request_id: str,
    lease_owner_token: str,
    lease_epoch: int,
    stage: str,
    inputs: dict[str, Any] | None = None,
    outputs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist one stage receipt, fenced on the current lease."""
    current = assert_lease(
        conn, request_id=request_id, lease_owner_token=lease_owner_token, lease_epoch=lease_epoch
    )
    receipts = load_stage_receipts(current)
    receipt = contract.stage_receipt(
        stage=stage,
        request_id=request_id,
        lease_owner_token=lease_owner_token,
        lease_epoch=lease_epoch,
        inputs=inputs,
        outputs=outputs,
        completed_at=utc_now_iso(),
    )
    receipts[stage] = receipt
    row = fetch_one(
        conn,
        """UPDATE document_ingest_requests
               SET stage_receipts_json = %s, last_completed_stage = %s, updated_at = %s
             WHERE request_id = %s AND lease_owner_token = %s AND lease_epoch = %s
               AND request_status = 'running'
               AND (lease_expires_at IS NULL OR lease_expires_at >= NOW())
         RETURNING request_id""",
        (
            dumps_json(receipts),
            stage,
            utc_now_iso(),
            request_id,
            lease_owner_token,
            int(lease_epoch),
        ),
    )
    if not row:
        raise LeaseLost(request_id)
    execute(
        conn,
        """UPDATE kb_documents SET last_ingest_stage = %s, status_updated_at = NOW()
            WHERE current_ingest_request_id = %s""",
        (stage, request_id),
    )
    return receipt


def reusable_stage_receipt(
    request_row: dict[str, Any],
    *,
    stage: str,
    inputs: dict[str, Any],
    outputs: dict[str, Any],
) -> dict[str, Any] | None:
    """Return the receipt only when it re-verifies against recomputed values.

    D2: a resume may never skip a stage on the strength of a stored marker; the
    inputs and the produced artifacts have to hash to the same receipt.
    """
    receipt = load_stage_receipts(request_row).get(stage)
    if contract.receipt_matches(receipt, inputs=inputs, outputs=outputs):
        return receipt
    return None


def replay_request_stage_receipts(
    request_row: dict[str, Any],
    *,
    expected: dict[str, tuple[dict[str, Any], dict[str, Any]]],
) -> tuple[dict[str, Any], ...]:
    """Replay exact persisted receipts for the current request attempt."""
    return contract.replay_stage_ledger(
        load_stage_receipts(request_row),
        request_id=str(request_row.get("request_id") or ""),
        # A linear ledger may contain request_created at epoch 0 and reused
        # immutable layers from an earlier attempt.  Each persisted receipt
        # replays its own epoch/write token; callers that need the current-attempt
        # fence use contract.replay_stage_receipt directly with exact tokens.
        lease_owner_token=None,
        lease_epoch=None,
        expected=expected,
    )


# ── Termination ──────────────────────────────────────────────────────


def finish_request(
    conn: Any,
    *,
    request_id: str,
    status: str,
    failure_stage: str | None = None,
    failure_code: str | None = None,
    failure_detail: str | None = None,
    clear_document_pointer: bool = True,
    lease_owner_token: str | None = None,
    lease_epoch: int | None = None,
) -> None:
    """Finish a request, using the strict lease fence when supplied.

    Gate 1 keeps the no-token branch solely for the live v2 canonical caller;
    every vNext caller must pass both fields (or call
    :func:`finish_request_fenced`).  Supplying only one is always an error.
    """
    if status not in contract.TERMINAL_REQUEST_STATUSES:
        raise ValueError(f"non_terminal_status:{status}")
    if (lease_owner_token is None) != (lease_epoch is None):
        raise ValueError("incomplete_lease_fence")
    if lease_owner_token is None:
        # Compatibility only: the current v2 worker predates the strict method.
        execute(
            conn,
            """UPDATE document_ingest_requests
              SET request_status = %s, failure_stage = %s, failure_code = %s,
                  failure_detail = %s, updated_at = %s
            WHERE request_id = %s AND request_status IN ('queued','running')""",
            (
                status,
                failure_stage,
                failure_code,
                (str(failure_detail)[:1000] if failure_detail else None),
                utc_now_iso(),
                request_id,
            ),
        )
    else:
        row = fetch_one(
            conn,
            """UPDATE document_ingest_requests
                  SET request_status = %s, failure_stage = %s, failure_code = %s,
                      failure_detail = %s, updated_at = %s
                WHERE request_id = %s AND lease_owner_token = %s AND lease_epoch = %s
                  AND request_status = 'running'
                  AND (lease_expires_at IS NULL OR lease_expires_at >= NOW())
            RETURNING request_id""",
            (
                status,
                failure_stage,
                failure_code,
                (str(failure_detail)[:1000] if failure_detail else None),
                utc_now_iso(),
                request_id,
                lease_owner_token,
                int(lease_epoch),
            ),
        )
        if not row:
            raise LeaseLost(request_id)
    settle_unfinished_parse_runs(conn, request_id=request_id)
    if clear_document_pointer:
        execute(
            conn,
            """UPDATE kb_documents SET current_ingest_request_id = NULL, status_updated_at = NOW()
                WHERE current_ingest_request_id = %s""",
            (request_id,),
        )


def settle_unfinished_parse_runs(conn: Any, *, request_id: str | None = None) -> int:
    """Mark a terminal request's own parse run failed if it never finished.

    A request owns at most one parse run (``origin_ingest_request_id``) and only
    that request's worker can complete it, so once the request is terminal an
    unfinished run is dead.  Finished runs (success/partial) are never touched.
    Without ``request_id`` this sweeps every such run (startup repair).
    """
    rows = fetch_all(
        conn,
        f"""UPDATE document_parse_runs AS r
               SET parse_status = 'failed', updated_at = %s
              FROM document_ingest_requests AS q
             WHERE q.request_id = r.origin_ingest_request_id
               AND q.request_status IN ('success','partial','failed')
               AND r.parse_status IN ('queued','running')
               {"AND q.request_id = %s" if request_id else ""}
         RETURNING r.parse_run_id""",
        (utc_now_iso(), request_id) if request_id else (utc_now_iso(),),
    )
    return len(rows)


def finish_request_fenced(
    conn: Any,
    *,
    request_id: str,
    lease_owner_token: str,
    lease_epoch: int,
    status: str,
    failure_stage: str | None = None,
    failure_code: str | None = None,
    failure_detail: str | None = None,
    clear_document_pointer: bool = True,
) -> None:
    """Strict terminal transition for vNext workers."""
    finish_request(
        conn,
        request_id=request_id,
        status=status,
        failure_stage=failure_stage,
        failure_code=failure_code,
        failure_detail=failure_detail,
        clear_document_pointer=clear_document_pointer,
        lease_owner_token=lease_owner_token,
        lease_epoch=lease_epoch,
    )


def find_recoverable_requests(conn: Any, *, limit: int = 50) -> list[dict[str, Any]]:
    """Non-terminal requests whose lease expired — startup repair re-delivers these."""
    return fetch_all(
        conn,
        """SELECT * FROM document_ingest_requests
            WHERE request_status IN ('queued','running')
              AND (lease_expires_at IS NULL OR lease_expires_at < NOW())
            ORDER BY created_at ASC
            LIMIT %s""",
        (int(limit),),
    )
