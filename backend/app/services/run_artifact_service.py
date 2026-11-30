"""Helpers for validating, resolving, and previewing persisted run artifacts."""
from __future__ import annotations

import html
import os
import re
from pathlib import Path
from typing import BinaryIO, Optional
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from app.core.config import get_settings
from app.core.database import fetch_one, loads_json
from app.services.object_access_policy import check_object_read_access

_LOCAL_REF_SCHEME_RE = re.compile(r"^(?:[a-z][a-z0-9+.\-]*:|//|#|data:|blob:)", re.IGNORECASE)
_STYLESHEET_LINK_RE = re.compile(
    r"""<link\b(?=[^>]*\brel\s*=\s*(["'])?stylesheet\1)(?=[^>]*\bhref\s*=\s*(["'])(?P<href>[^"']+)\2)[^>]*>""",
    re.IGNORECASE,
)
_HTML_SUFFIXES = {".html", ".htm"}
_WORKBOOK_SHEET = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}sheet'


def _legacy_workbook_has_diagnostics(path: Path | BinaryIO) -> bool:
    """Older exports did not record which role produced their workbook."""
    try:
        with ZipFile(path) as book, book.open('xl/workbook.xml') as manifest:
            names = [entry.get('name', '') for entry in ElementTree.parse(manifest).iter(_WORKBOOK_SHEET)]
    except (OSError, BadZipFile, KeyError, ElementTree.ParseError):
        return True
    return any(name in ('技术明细', '工具与引用') or name.endswith('技术详情') for name in names)


def ensure_run_read_access(
    conn,
    *,
    run_id: str,
    user_id: str,
    role: str,
) -> None:
    """Raise ValueError when the current user cannot read the run."""
    acl_error = check_object_read_access(
        conn,
        table_name="general_runs",
        id_column="run_id",
        id_value=run_id,
        user_id=user_id,
        role=role,
        owner_column="user_id",
    )
    if acl_error == "not_found":
        raise ValueError("ARTIFACT_RUN_NOT_FOUND")
    if acl_error:
        raise ValueError("ARTIFACT_ACCESS_DENIED")


def resolve_accessible_artifact_path(
    conn,
    *,
    run_id: str,
    artifact_path: str,
    user_id: str,
    role: str,
) -> Path:
    """Validate run access + relative path, returning the concrete artifact path."""
    ensure_run_read_access(conn, run_id=run_id, user_id=user_id, role=role)

    requested_rel = Path(artifact_path)
    if (
        not artifact_path
        or requested_rel.is_absolute()
        or any(part in {"", ".", ".."} for part in requested_rel.parts)
    ):
        raise ValueError("INVALID_ARTIFACT_PATH")

    if requested_rel.as_posix().startswith('exports/batch-admin-') and role != 'admin':
        raise ValueError('ARTIFACT_ACCESS_DENIED')

    batch_export = requested_rel.as_posix().startswith('exports/batch-')
    row = fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,))
    marker = loads_json((row or {}).get('inputs_json'), {}) or {}
    if marker.get('_document_sections'):
        from app.services.workspace_workflow_result import section_artifact_readable

        if not section_artifact_readable(conn, run_id, user_id=user_id):
            raise ValueError('ARTIFACT_ACCESS_DENIED')
    elif batch_export:
        # Generated batch snapshots inherit the live material ACL used by the
        # summary/export routes. Parent ownership alone cannot bypass revoked
        # encounter/table/child-source access on a later artifact download.
        from app.services import workspace_material_binding as materials

        if marker.get('_batch_check'):
            from app.services.batch_check_service import batch_read_access
            _, error = batch_read_access(conn, run_id, user_id)
        elif marker.get('_table_review'):
            from app.services.table_review_service import read_access
            _, error = read_access(conn, run_id, user_id)
            saved = materials.saved_row(conn, run_id)
            if not error and saved and materials.requires_result_readback(saved):
                # A saved export may still hold a group whose reviewer child no longer verifies.
                from app.services.workspace_workflow_result import table_has_unverified_items
                if table_has_unverified_items(conn, run_id, user_id=user_id):
                    error = 'workspace_table_result_withheld'
        elif (saved := materials.saved_row(conn, run_id)) and materials.requires_result_readback(saved):
            # A workspace-bound result is exported from its current readback.
            error = materials.read_access(conn, saved, user_id=user_id)
            if not error:
                error = _stale_snapshot(conn, run_id, requested_rel.as_posix(), user_id=user_id)
        else:
            error = 'batch_export_source_missing'
        if error:
            raise ValueError('ARTIFACT_ACCESS_DENIED')

    settings = get_settings()
    artifacts_dir = Path(settings.storage_root) / "artifacts" / run_id
    file_path = (artifacts_dir / requested_rel).resolve()
    artifacts_root = artifacts_dir.resolve()

    if file_path != artifacts_root and not str(file_path).startswith(str(artifacts_root) + os.sep):
        raise ValueError("INVALID_ARTIFACT_PATH")
    if not file_path.is_file():
        raise ValueError("ARTIFACT_NOT_FOUND")
    if (role != 'admin' and batch_export
            and requested_rel.suffix == '.xlsx' and _legacy_workbook_has_diagnostics(file_path)):
        raise ValueError('ARTIFACT_ACCESS_DENIED')
    return file_path


def _stale_snapshot(conn, run_id, relative, *, user_id):
    """A saved export is served only while the checked result it was rendered from still reads the same."""
    from fastapi import HTTPException
    from app.services.workspace_material_binding import artifact_basis

    try:
        basis = artifact_basis(conn, run_id, user_id=user_id)
    except (HTTPException, ValueError, TypeError, KeyError, OSError):
        return 'snapshot_basis_unavailable'
    if basis is None:
        return None
    row = fetch_one(conn, 'SELECT output_artifacts_json FROM general_runs WHERE run_id=%s', (run_id,))
    entry = next((item for item in loads_json((row or {}).get('output_artifacts_json'), []) or []
                  if isinstance(item, dict) and item.get('path') == relative), None)
    return None if entry and entry.get('readback_basis') == basis else 'snapshot_basis_changed'


def _safe_join(root: Path, relative: Path) -> Optional[Path]:
    candidate = (root / relative).resolve()
    root_resolved = root.resolve()
    if candidate != root_resolved and not str(candidate).startswith(str(root_resolved) + os.sep):
        return None
    return candidate


def _strip_ref_suffix(ref: str) -> str:
    return ref.split("#", 1)[0].split("?", 1)[0].strip()


def _read_text_file(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _resolve_run_skill_bundle_root(conn, run_id: str) -> Optional[Path]:
    row = fetch_one(
        conn,
        """
        SELECT srv.skill_id, srv.skill_version_id, sv.bundle_root_path
        FROM production_skill_runs_view srv
        LEFT JOIN skill_versions sv ON sv.skill_version_id = srv.skill_version_id
        WHERE srv.run_id = %s
          AND srv.runner_scope = 'general'
        """,
        (run_id,),
    )
    if not row:
        return None

    skill_id = str(row.get("skill_id") or "").strip()
    skill_version_id = str(row.get("skill_version_id") or "").strip()
    if not skill_id or not skill_version_id:
        return None

    settings = get_settings()
    bundle_root = row.get("bundle_root_path")
    if not bundle_root:
        bundle_root = str(settings.storage_root / "bundles" / skill_id / skill_version_id)

    bundle_path = Path(str(bundle_root))
    if not bundle_path.exists():
        parts = str(bundle_root).replace("\\", "/").split("/storage/")
        if len(parts) > 1:
            bundle_path = settings.storage_root / parts[-1]
    if not bundle_path.exists():
        return None
    return bundle_path


def _resolve_preview_dependency(
    conn,
    *,
    run_id: str,
    artifact_path: str,
    ref: str,
    bundle_root: Optional[Path],
) -> Optional[str]:
    ref_path = _strip_ref_suffix(ref)
    if not ref_path or _LOCAL_REF_SCHEME_RE.match(ref_path):
        return None

    settings = get_settings()
    run_root = (Path(settings.storage_root) / "artifacts" / run_id).resolve()
    artifact_dir = Path(artifact_path).parent
    requested = Path(ref_path)

    run_candidate = _safe_join(run_root, artifact_dir / requested)
    if run_candidate and run_candidate.is_file():
        return _read_text_file(run_candidate)

    if not bundle_root:
        return None

    stripped_parts = [part for part in requested.parts if part not in {"", ".", ".."}]
    if not stripped_parts:
        return None
    bundle_candidate = _safe_join(bundle_root, Path(*stripped_parts))
    if bundle_candidate and bundle_candidate.is_file():
        return _read_text_file(bundle_candidate)
    return None


def inline_local_html_stylesheets(
    conn,
    *,
    run_id: str,
    artifact_path: str,
    html_text: str,
) -> str:
    """Inline local stylesheet links for HTML preview.

    This is best-effort and intentionally conservative:
    - only `<link rel="stylesheet" ...>` is inlined
    - remote/data/blob links are left untouched
    - script tags remain untouched to avoid double runtimes in chat preview
    """
    bundle_root = _resolve_run_skill_bundle_root(conn, run_id)

    def _replace(match: re.Match[str]) -> str:
        href = str(match.group("href") or "").strip()
        css_text = _resolve_preview_dependency(
            conn,
            run_id=run_id,
            artifact_path=artifact_path,
            ref=href,
            bundle_root=bundle_root,
        )
        if css_text is None:
            return match.group(0)
        return (
            f'<style data-artifact-inline-source="{html.escape(href, quote=True)}">\n'
            f"{css_text}\n"
            "</style>"
        )

    return _STYLESHEET_LINK_RE.sub(_replace, html_text)


def load_previewable_artifact_text(
    conn,
    *,
    run_id: str,
    artifact_path: str,
    file_path: Optional[Path] = None,
) -> str:
    """Return the artifact text used by chat/artifact preview surfaces."""
    settings = get_settings()
    if file_path is None:
        artifacts_root = Path(settings.storage_root) / "artifacts" / run_id
        requested_rel = Path(artifact_path)
        file_path = _safe_join(artifacts_root, requested_rel)
        if file_path is None or not file_path.is_file():
            return ""

    try:
        raw_text = _read_text_file(file_path)
    except OSError:
        return ""

    if file_path.suffix.lower() not in _HTML_SUFFIXES:
        return raw_text
    return inline_local_html_stylesheets(
        conn,
        run_id=run_id,
        artifact_path=artifact_path,
        html_text=raw_text,
    )
