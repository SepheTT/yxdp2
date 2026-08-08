"""Admin API for the single managed external connection owner.

Everything here is admin-only. Authors reach the same data through the
member-safe catalog in ``general_authoring``, which never exposes address,
auth or secret metadata.

The API layer does no SQL and no crypto: it validates request shape, delegates
to ``managed_external_connection_service`` and maps that service's stable error
codes onto HTTP status codes.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.schemas.managed_external_connections import (
    CreateExternalConnectionRequest,
    ExternalOperationPayload,
    ExternalOperationUpdateRequest,
    UpdateExternalConnectionRequest,
)
from app.services.managed_external_connection_service import (
    ManagedConnectionError,
    check_connection,
    create_connection,
    create_operation,
    delete_operation,
    get_connection,
    list_connections,
    update_connection,
    update_operation,
)

router = APIRouter(prefix="/managed-external-connections", tags=["managed-external-connections"])

# Codes that describe a missing object rather than a bad request.
_NOT_FOUND_CODES = {"connection_not_found", "operation_not_found"}
# Codes that describe a conflict with an existing or published fact.
_CONFLICT_CODES = {
    "connection_exists",
    "operation_exists",
    "operation_contract_immutable",
    "operation_referenced_by_published",
}


def _raise(exc: ManagedConnectionError) -> None:
    if exc.code in _NOT_FOUND_CODES:
        status_code = 404
    elif exc.code in _CONFLICT_CODES:
        status_code = 409
    else:
        status_code = 422
    raise HTTPException(status_code=status_code, detail={"error": exc.code, "message": exc.message})


@router.get("")
def api_list_connections(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    return ok({"connections": list_connections(conn)})


@router.post("")
def api_create_connection(
    payload: CreateExternalConnectionRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        connection = create_connection(
            conn,
            payload.model_dump(exclude_unset=True),
            actor=current_user.user_id,
        )
    except ManagedConnectionError as exc:
        _raise(exc)
    conn.commit()
    return ok(connection)


@router.get("/{connection_id}")
def api_get_connection(
    connection_id: str,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        return ok(get_connection(conn, connection_id))
    except ManagedConnectionError as exc:
        _raise(exc)


@router.patch("/{connection_id}")
def api_update_connection(
    connection_id: str,
    payload: UpdateExternalConnectionRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        connection = update_connection(
            conn,
            connection_id,
            payload.model_dump(exclude_unset=True),
            actor=current_user.user_id,
        )
    except ManagedConnectionError as exc:
        _raise(exc)
    conn.commit()
    return ok(connection)


@router.post("/{connection_id}/check")
def api_check_connection(
    connection_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Reachability + credential check. Never calls a business operation."""

    try:
        connection = check_connection(conn, connection_id, actor=current_user.user_id)
    except ManagedConnectionError as exc:
        _raise(exc)
    conn.commit()
    return ok(connection)


@router.post("/{connection_id}/operations")
def api_create_operation(
    connection_id: str,
    payload: ExternalOperationPayload,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        connection = create_operation(
            conn,
            connection_id,
            payload.model_dump(),
            actor=current_user.user_id,
        )
    except ManagedConnectionError as exc:
        _raise(exc)
    conn.commit()
    return ok(connection)


@router.patch("/{connection_id}/operations/{operation_id}")
def api_update_operation(
    connection_id: str,
    operation_id: str,
    payload: ExternalOperationUpdateRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Partial update. Execution-contract fields are frozen once published."""

    try:
        connection = update_operation(
            conn,
            connection_id,
            operation_id,
            payload.model_dump(exclude_unset=True),
            actor=current_user.user_id,
        )
    except ManagedConnectionError as exc:
        _raise(exc)
    conn.commit()
    return ok(connection)


@router.delete("/{connection_id}/operations/{operation_id}")
def api_delete_operation(
    connection_id: str,
    operation_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Only operations no published version references can be removed.

    Connections themselves have no delete endpoint on purpose: deactivating
    preserves the audit trail of what a historical run actually called.
    """

    try:
        connection = delete_operation(
            conn, connection_id, operation_id, actor=current_user.user_id
        )
    except ManagedConnectionError as exc:
        _raise(exc)
    conn.commit()
    return ok(connection)
