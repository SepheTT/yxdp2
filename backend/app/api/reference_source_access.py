"""Current document authorization for reads reached from a report source."""

from fastapi import Depends, HTTPException, Response

from app.api.deps import get_db, get_is_admin, get_user_id
from app.services.library_access_service import resolve_readable_doc_ids
from app.services.library_file_service import get_file_or_raise

REFERENCE_SOURCE_CACHE_CONTROL = "private, no-store"


def reference_source_read(response: Response, reference_source: bool = False) -> bool:
    if reference_source:
        response.headers["Cache-Control"] = REFERENCE_SOURCE_CACHE_CONTROL
    return reference_source


def require_readable_reference_document(
    conn, *, doc_id: str | None, user_id: str, is_admin: bool, reference_source: bool,
) -> None:
    # Report links carry a locator. They never confer document access.
    if reference_source is True and (
        not doc_id or not resolve_readable_doc_ids(
            conn, user_id=user_id, is_admin=is_admin, requested_doc_ids=[doc_id],
        )
    ):
        raise HTTPException(status_code=404, detail="FILE_NOT_FOUND")


def read_library_file(conn, *, file_id, user_id, is_admin, reference_source, read_file=None):
    read_file = read_file or get_file_or_raise
    try:
        row = read_file(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
    except ValueError:
        raise HTTPException(status_code=404, detail="FILE_NOT_FOUND")
    require_readable_reference_document(
        conn, doc_id=row.get("doc_id"), user_id=user_id, is_admin=is_admin,
        reference_source=reference_source,
    )
    return row


def authorize_reference_document_read(
    doc_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    reference_source: bool = Depends(reference_source_read),
) -> bool:
    require_readable_reference_document(
        conn, doc_id=doc_id, user_id=user_id, is_admin=is_admin, reference_source=reference_source,
    )
    return reference_source
