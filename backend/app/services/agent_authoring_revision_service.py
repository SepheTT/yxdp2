"""PostgreSQL truth and governed actions for experimental Pi Authoring."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
import uuid
from typing import Any

from app.core.config import get_settings
from app.core.database import fetch_one
from app.schemas.general_authoring import GeneralAuthoringModelDraft
from app.services.agent_authoring_governance_service import apply_skill_identity_command
from app.services.agent_capability_grant_service import AgentGrantError, verify_tool_grant
from app.services.agent_runtime_contracts import (
    AgentRuntimeContractError,
    canonical_sha256,
    validate_contract,
)
from app.services.general_authoring_session_service import (
    build_diff,
    snapshot_hash,
    validate_candidate_for_session,
)


AUTHORING_GET_TOOL = "authoring.draft.get"
AUTHORING_REVISE_TOOL = "authoring.draft.revise"
AUTHORING_COMPLETION_KIND = "authoring_revision_v1"
AUTHORING_VALIDATOR_REF = "validator:general_authoring_candidate:v1"
_SNAPSHOT_FIELDS = (
    "object_type", "display_name", "description", "skill_spec", "environment_requirements",
)


class AgentAuthoringError(ValueError):
    def __init__(self, code: str, *, status_code: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


def _utc(value: datetime | None = None) -> datetime:
    current = value or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def _enabled(allow_authoring: bool | None) -> bool:
    if allow_authoring is not None:
        return allow_authoring
    settings = get_settings()
    return bool(settings.agent_runtime_enabled and settings.agent_runtime_experimental_authoring_enabled)


def require_experimental_authoring(allow_authoring: bool | None = None) -> None:
    if not _enabled(allow_authoring):
        raise AgentAuthoringError("agent_experimental_authoring_forbidden", status_code=403)


def _validator_input_snapshot(candidate: dict[str, Any]) -> dict[str, Any]:
    """Project canonical field names back to existing Pydantic input aliases."""

    projected = deepcopy(candidate)
    spec = projected.get("skill_spec")
    output = spec.get("output_schema") if isinstance(spec, dict) else None
    if isinstance(output, dict) and "model_config_values" in output:
        if "model_config" in output:
            raise AgentAuthoringError("authoring_candidate_schema_invalid")
        output["model_config"] = output.pop("model_config_values")
    return projected


def canonical_candidate_snapshot(
    candidate: dict[str, Any],
    *,
    from_canonical_truth: bool = False,
) -> dict[str, Any]:
    """Return the five-field, fully defaulted JSON truth used for JCS hashing."""

    validate_contract("authoring-candidate-snapshot.schema.json", candidate)
    input_candidate = _validator_input_snapshot(candidate) if from_canonical_truth else candidate
    payload = {"schema_version": "general_authoring_draft_v1", **input_candidate}
    model = GeneralAuthoringModelDraft.model_validate(payload)
    dumped = model.model_dump(mode="json", exclude_none=True)
    snapshot = {field: dumped[field] for field in _SNAPSHOT_FIELDS}
    validate_contract("authoring-candidate-snapshot.schema.json", snapshot)
    return snapshot


def _validation_session() -> dict[str, Any]:
    return {
        "object_type": "skill",
        "operation": "create",
        "resources": [],
        "base": {},
    }


def validate_authoring_snapshot(
    conn,
    *,
    snapshot: dict[str, Any],
    user_id: str,
) -> list[str]:
    return validate_candidate_for_session(
        conn,
        session=_validation_session(),
        candidate=_validator_input_snapshot(snapshot),
        user_id=user_id,
        is_admin=False,
    )


def _draft_payload(draft: dict[str, Any], revision: dict[str, Any]) -> dict[str, Any]:
    return {
        "draft_id": str(draft["draft_id"]),
        "object_type": str(draft["object_type"]),
        "state": str(draft["state"]),
        "revision": int(revision["revision"]),
        "content_hash": str(revision["content_hash"]),
        "snapshot": dict(revision["snapshot_json"]),
        "validation_status": str(revision["validation_status"]),
        "validation_refs": list(revision.get("validation_refs") or []),
        "applied_at": draft.get("applied_at"),
        "published_at": draft.get("published_at"),
    }


def create_authoring_draft(
    conn,
    *,
    create_request_id: str,
    candidate_snapshot: dict[str, Any],
    owner_user_id: str,
    owner_department_id: str,
    now: datetime | None = None,
    allow_authoring: bool | None = None,
) -> dict[str, Any]:
    """Atomically create revision 0 or replay the same owner request."""

    require_experimental_authoring(allow_authoring)
    try:
        request_id = str(uuid.UUID(create_request_id))
    except ValueError as exc:
        raise AgentAuthoringError("authoring_draft_create_request_id_invalid") from exc
    if not owner_user_id or not owner_department_id:
        raise AgentAuthoringError("authoring_draft_department_required")
    try:
        snapshot = canonical_candidate_snapshot(candidate_snapshot)
    except (AgentRuntimeContractError, ValueError) as exc:
        raise AgentAuthoringError("authoring_candidate_schema_invalid") from exc
    content_hash = canonical_sha256(snapshot)
    projection_hash = snapshot_hash(snapshot)
    fetch_one(
        conn,
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 73026)) AS locked",
        (f"agent-runtime-v1:authoring-create:{owner_user_id}:{request_id}",),
    )
    existing = fetch_one(
        conn,
        """
        SELECT draft.*, revision.*
        FROM authoring_drafts draft
        JOIN authoring_draft_revisions revision
          ON revision.draft_id = draft.draft_id AND revision.revision = 0
        WHERE draft.owner_user_id = %s AND draft.create_request_id = %s
        """,
        (owner_user_id, request_id),
    )
    if existing is not None:
        if (
            str(existing.get("owner_department_id") or "") != owner_department_id
            or str(existing.get("content_hash") or "") != content_hash
        ):
            raise AgentAuthoringError("authoring_draft_create_conflict", status_code=409)
        return _draft_payload(existing, existing)
    blocking = validate_authoring_snapshot(conn, snapshot=snapshot, user_id=owner_user_id)
    if blocking:
        raise AgentAuthoringError("authoring_candidate_unqualified")
    draft_id = str(uuid.uuid4())
    created = _utc(now)
    draft = fetch_one(
        conn,
        """
        INSERT INTO authoring_drafts (
          draft_id, create_request_id, object_type, owner_user_id,
          owner_department_id, state, current_revision, created_at, updated_at
        ) VALUES (%s, %s, 'skill', %s, %s, 'active', 0, %s, %s)
        RETURNING *
        """,
        (draft_id, request_id, owner_user_id, owner_department_id, created, created),
    )
    revision = fetch_one(
        conn,
        """
        INSERT INTO authoring_draft_revisions (
          draft_id, revision, snapshot_json, content_hash, editable_projection_hash,
          validation_status, validation_refs, source_kind, source_invocation_id,
          created_by_user_id, created_at
        ) VALUES (
          %s, 0, %s::jsonb, %s, %s, 'qualified', %s::jsonb,
          'initial', NULL, %s, %s
        )
        RETURNING *
        """,
        (
            draft_id,
            json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")),
            content_hash,
            projection_hash,
            json.dumps([AUTHORING_VALIDATOR_REF]),
            owner_user_id,
            created,
        ),
    )
    if draft is None or revision is None:
        raise AgentAuthoringError("authoring_draft_create_failed", status_code=503)
    return _draft_payload(draft, revision)


def owned_authoring_draft(
    conn,
    *,
    draft_id: str,
    owner_user_id: str,
    owner_department_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    draft = fetch_one(
        conn,
        """
        SELECT * FROM authoring_drafts
        WHERE draft_id = %s AND owner_user_id = %s AND owner_department_id = %s
          AND state = 'active'
        """,
        (draft_id, owner_user_id, owner_department_id),
    )
    if draft is None:
        raise AgentAuthoringError("authoring_draft_not_found", status_code=404)
    revision = fetch_one(
        conn,
        """
        SELECT * FROM authoring_draft_revisions
        WHERE draft_id = %s AND revision = %s
        """,
        (draft_id, draft["current_revision"]),
    )
    if revision is None:
        raise AgentAuthoringError("authoring_draft_revision_missing", status_code=503)
    return draft, revision


def _rejected(code: str, message: str) -> dict[str, Any]:
    return {
        "status": "rejected", "effect_committed": False, "termination_eligible": False,
        "result": {}, "error_code": code, "error_message_safe": message,
        "business_refs": [], "evidence_refs": [], "outbox": None,
    }


def execute_authoring_action(
    conn,
    *,
    invocation: dict[str, Any],
    body: dict[str, Any],
    grant_token: str,
    now: datetime | None = None,
    allow_authoring: bool | None = None,
    derivation_key: str | None = None,
) -> dict[str, Any]:
    """Apply one registered Authoring tool and return its Receipt outcome."""

    try:
        require_experimental_authoring(allow_authoring)
    except AgentAuthoringError as exc:
        return _rejected(exc.code, "experimental authoring is disabled")
    tool_name = str(body["tool_name"])
    schema = (
        "authoring-draft-get-args.schema.json"
        if tool_name == AUTHORING_GET_TOOL
        else "authoring-draft-revise-args.schema.json"
    )
    args = dict(body.get("args") or {})
    try:
        validate_contract(schema, args)
    except AgentRuntimeContractError:
        return _rejected("agent_authoring_tool_args_invalid", "authoring tool arguments were rejected")
    draft_id = str(args["draft_id"])
    if tool_name == AUTHORING_REVISE_TOOL and (
        int(body["tool_batch_size"]) != 1 or int(body["tool_batch_index"]) != 0
    ):
        return _rejected(
            "authoring_write_tool_must_be_sole_call",
            "authoring.draft.revise must be the only call in its tool batch",
        )
    try:
        grant = verify_tool_grant(
            conn,
            run_id=str(body["run_id"]),
            attempt_id=str(body["attempt_id"]),
            grant_id=str(body["grant_id"]),
            grant_token=grant_token,
            tool_name=tool_name,
            resource_kind="authoring_draft",
            resource_id=draft_id,
            required_effect="read" if tool_name == AUTHORING_GET_TOOL else "draft_write",
            now=now,
            derivation_key=derivation_key,
        )
    except AgentGrantError as exc:
        return _rejected(exc.code, "tool authorization was rejected")
    if str(grant.get("runtime_profile") or "") != AUTHORING_COMPLETION_KIND:
        return _rejected("agent_authoring_profile_mismatch", "tool authorization profile was rejected")
    if tool_name == AUTHORING_GET_TOOL:
        try:
            draft, revision = owned_authoring_draft(
                conn,
                draft_id=draft_id,
                owner_user_id=str(grant["subject_user_id"]),
                owner_department_id=str(grant["department_id"]),
            )
        except AgentAuthoringError as exc:
            return _rejected(exc.code, "authoring draft was not found")
        return {
            "status": "succeeded", "effect_committed": False, "termination_eligible": False,
            "result": _draft_payload(draft, revision), "error_code": None,
            "error_message_safe": None,
            "business_refs": [f"authoring_draft:{draft_id}:revision:{revision['revision']}"],
            "evidence_refs": list(revision.get("validation_refs") or []), "outbox": None,
        }

    draft = fetch_one(
        conn,
        """
        SELECT * FROM authoring_drafts
        WHERE draft_id = %s AND owner_user_id = %s AND owner_department_id = %s
          AND state = 'active'
        FOR UPDATE
        """,
        (draft_id, grant["subject_user_id"], grant["department_id"]),
    )
    if draft is None:
        return _rejected("authoring_draft_not_found", "authoring draft was not found")
    prior_committed = fetch_one(
        conn,
        """
        SELECT receipt.receipt_id
        FROM domain_tool_invocations prior
        JOIN domain_tool_receipts receipt ON receipt.invocation_id = prior.invocation_id
        WHERE prior.run_id = %s
          AND prior.tool_name = 'authoring.draft.revise'
          AND receipt.status = 'succeeded'
          AND receipt.effect_committed = TRUE
        LIMIT 1
        """,
        (body["run_id"],),
    )
    if prior_committed is not None:
        return _rejected(
            "authoring_run_revision_already_committed",
            "this run already committed its authoring revision",
        )
    current = fetch_one(
        conn,
        "SELECT * FROM authoring_draft_revisions WHERE draft_id = %s AND revision = %s",
        (draft_id, draft["current_revision"]),
    )
    if current is None:
        raise AgentAuthoringError("authoring_draft_revision_missing", status_code=503)
    base = dict(args["base_revision"])
    if (
        int(base["revision"]) != int(draft["current_revision"])
        or str(base["content_hash"]) != str(current["content_hash"])
    ):
        return _rejected("authoring_revision_conflict", "the authoring draft revision changed")
    candidate = deepcopy(dict(current["snapshot_json"]))
    for command in args["commands"]:
        apply_skill_identity_command(candidate, dict(command["arguments"]))
    try:
        candidate = canonical_candidate_snapshot(candidate, from_canonical_truth=True)
    except (AgentRuntimeContractError, ValueError):
        return _rejected("authoring_candidate_schema_invalid", "the revised candidate was invalid")
    blocking = validate_authoring_snapshot(
        conn,
        snapshot=candidate,
        user_id=str(grant["subject_user_id"]),
    )
    if blocking:
        return _rejected("authoring_candidate_unqualified", "the revised candidate did not pass host validation")
    new_revision = int(draft["current_revision"]) + 1
    content_hash = canonical_sha256(candidate)
    validation_refs = [AUTHORING_VALIDATOR_REF, f"authoring_draft:{draft_id}:revision:{new_revision}"]
    created = _utc(now)
    inserted = fetch_one(
        conn,
        """
        INSERT INTO authoring_draft_revisions (
          draft_id, revision, snapshot_json, content_hash, editable_projection_hash,
          validation_status, validation_refs, source_kind, source_invocation_id,
          created_by_user_id, created_at
        ) VALUES (
          %s, %s, %s::jsonb, %s, %s, 'qualified', %s::jsonb,
          'agent_tool', %s, %s, %s
        )
        RETURNING *
        """,
        (
            draft_id, new_revision,
            json.dumps(candidate, ensure_ascii=False, separators=(",", ":")),
            content_hash, snapshot_hash(candidate), json.dumps(validation_refs),
            invocation["invocation_id"], grant["subject_user_id"], created,
        ),
    )
    updated = fetch_one(
        conn,
        """
        UPDATE authoring_drafts
        SET current_revision = %s, updated_at = %s
        WHERE draft_id = %s AND current_revision = %s
        RETURNING *
        """,
        (new_revision, created, draft_id, base["revision"]),
    )
    if inserted is None or updated is None:
        raise AgentAuthoringError("authoring_revision_write_conflict", status_code=409)
    business_ref = f"authoring_draft:{draft_id}:revision:{new_revision}"
    return {
        "status": "succeeded", "effect_committed": True, "termination_eligible": True,
        "result": {
            "draft_id": draft_id, "new_revision": new_revision, "content_hash": content_hash,
            "diff": build_diff(dict(current["snapshot_json"]), candidate),
            "validation_refs": validation_refs,
        },
        "error_code": None, "error_message_safe": None,
        "business_refs": [business_ref], "evidence_refs": validation_refs,
        "outbox": {
            "event_type": "agent.authoring_draft.revised", "aggregate_kind": "authoring_draft",
            "aggregate_id": draft_id,
            "payload": {
                "draft_id": draft_id, "revision": new_revision,
                "content_hash": content_hash, "business_ref": business_ref,
            },
        },
    }
