from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel

from app.api.deps import get_db, require_role
from app.core.database import dumps_json, execute, fetch_one, loads_json, utc_now_iso
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services.review_access_policy import check_review_read_access

router = APIRouter(prefix="/review-artifacts", tags=["review-artifacts"])

_REQUIRED_META_FIELDS = {
    "blueprint_id",
    "blueprint_version",
    "generated_at",
    "model_name",
    "source_case_id",
    "source_run_id",
    "source_case_skill_run_id",
}
_IMMUTABLE_META_FIELDS = (
    "blueprint_id",
    "blueprint_version",
    "source_run_id",
    "source_case_skill_run_id",
)


class UpdateReviewArtifactRequest(BaseModel):
    content_json: dict[str, Any]


def _artifact_or_404(conn: Any, artifact_id: str) -> dict[str, Any]:
    row = fetch_one(conn, "SELECT * FROM review_artifact WHERE artifact_id = %s", (artifact_id,))
    if not row:
        raise HTTPException(status_code=404, detail="artifact not found")
    item = dict(row)
    item["content_json"] = loads_json(item.get("content_json"), item.get("content_json"))
    return item


def _assert_read_access(conn: Any, artifact: dict[str, Any], user: CurrentUser) -> None:
    error = check_review_read_access(
        conn,
        run_id=str(artifact.get("review_run_id") or ""),
        user_id=user.user_id,
        role=user.role,
        department=user.department,
        is_department_head=user.is_department_head,
    )
    if error == "run_not_found":
        raise HTTPException(status_code=404, detail="run not found")
    if error:
        raise HTTPException(status_code=403, detail=error)


def _validate_content_json(content: dict[str, Any]) -> None:
    meta = content.get("_meta")
    sections = content.get("sections")
    if not isinstance(meta, dict):
        raise HTTPException(status_code=422, detail="content_json._meta must be an object")
    missing_meta = sorted(key for key in _REQUIRED_META_FIELDS if key not in meta)
    if missing_meta:
        raise HTTPException(status_code=422, detail={"code": "missing_meta_fields", "fields": missing_meta})
    empty_meta = sorted(key for key in _REQUIRED_META_FIELDS if not str(meta.get(key) or "").strip())
    if empty_meta:
        raise HTTPException(status_code=422, detail={"code": "empty_meta_fields", "fields": empty_meta})
    if not isinstance(sections, list) or not sections:
        raise HTTPException(status_code=422, detail="content_json.sections must be a non-empty array")
    for index, section in enumerate(sections):
        if not isinstance(section, dict):
            raise HTTPException(status_code=422, detail=f"sections[{index}] must be an object")
        for key in ("section_id", "block_type", "title", "data"):
            if key not in section:
                raise HTTPException(status_code=422, detail=f"sections[{index}].{key} is required")
        for key in ("section_id", "block_type", "title"):
            if not str(section.get(key) or "").strip():
                raise HTTPException(status_code=422, detail=f"sections[{index}].{key} must be non-empty")


def _merge_editable_content_json(
    *,
    old_content: Any,
    new_content: dict[str, Any],
    edited_at: str,
) -> dict[str, Any]:
    if not isinstance(old_content, dict):
        raise HTTPException(status_code=422, detail={"code": "stored_artifact_content_invalid"})
    old_meta = old_content.get("_meta")
    new_meta = new_content.get("_meta")
    if not isinstance(old_meta, dict) or not isinstance(new_meta, dict):
        raise HTTPException(status_code=422, detail={"code": "artifact_meta_invalid"})

    for field in _IMMUTABLE_META_FIELDS:
        old_value = str(old_meta.get(field) or "").strip()
        new_value = str(new_meta.get(field) or "").strip()
        if old_value != new_value:
            raise HTTPException(
                status_code=422,
                detail={"code": "blueprint_id_immutable", "field": field},
            )

    merged = dict(new_content)
    merged_meta = dict(new_meta)
    # Server-side audit anchors stay authoritative even when the raw JSON editor
    # sends edited values back.
    merged_meta["generated_at"] = old_meta.get("generated_at")
    merged_meta["last_edited_at"] = edited_at
    merged["_meta"] = merged_meta
    return merged


def _stringify(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    text = str(value).strip()
    return text or "-"


def _table_lines(rows: list[Any]) -> list[str]:
    shaped = [row for row in rows if isinstance(row, dict)]
    if not shaped:
        return ["- 无"]
    keys: list[str] = []
    for row in shaped:
        for key in row:
            if key not in keys:
                keys.append(str(key))
    lines = [
        "| " + " | ".join(keys) + " |",
        "| " + " | ".join("---" for _ in keys) + " |",
    ]
    for row in shaped:
        cells = [_stringify(row.get(key)).replace("|", "\\|").replace("\n", " ") for key in keys]
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def render_artifact_markdown(artifact: dict[str, Any]) -> str:
    content = artifact.get("content_json")
    if isinstance(content, str):
        content = loads_json(content, {})
    if not isinstance(content, dict):
        content = {}
    title = str(content.get("title") or artifact.get("title") or artifact.get("artifact_kind") or "Artifact")
    lines = [f"# {title}", ""]
    warnings = content.get("_warnings")
    if isinstance(warnings, list) and warnings:
        lines.extend(["## 生成提示", ""])
        for warning in warnings:
            lines.append(f"- {_stringify(warning)}")
        lines.append("")
    sections = content.get("sections")
    if not isinstance(sections, list):
        raw = content.get("raw_output") or content.get("value") or content
        lines.extend(["## 原始内容", "", _stringify(raw), ""])
        return "\n".join(lines).strip() + "\n"
    for section in sections:
        if not isinstance(section, dict):
            continue
        lines.extend([f"## {section.get('title') or section.get('section_id') or '未命名章节'}", ""])
        data = section.get("data")
        block_type = str(section.get("block_type") or "")
        if block_type == "table":
            rows = (data or {}).get("rows") if isinstance(data, dict) else []
            lines.extend(_table_lines(rows if isinstance(rows, list) else []))
        elif block_type == "structured_fields":
            if isinstance(data, dict):
                for key, value in data.items():
                    label = str(key).replace("_", " ")
                    lines.append(f"- **{label}**：{_stringify(value)}")
            else:
                lines.append(_stringify(data))
        elif block_type == "recommendation_list":
            items = (data or {}).get("items") if isinstance(data, dict) else data
            if isinstance(items, list):
                for idx, item in enumerate(items, start=1):
                    lines.append(f"{idx}. {_stringify(item)}")
            else:
                lines.append(_stringify(items))
        else:
            text = (data or {}).get("text") if isinstance(data, dict) else data
            lines.append(_stringify(text))
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def _download_filename(artifact: dict[str, Any]) -> str:
    title = str(artifact.get("title") or artifact.get("artifact_kind") or "artifact").strip()
    safe = re.sub(r"[\\/:*?\"<>|\s]+", "_", title).strip("_") or "artifact"
    return f"{safe}.md"


@router.get("/{artifact_id}")
def get_review_artifact(
    artifact_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    artifact = _artifact_or_404(conn, artifact_id)
    _assert_read_access(conn, artifact, current_user)
    return ok(artifact)


@router.patch("/{artifact_id}")
def update_review_artifact(
    artifact_id: str,
    payload: UpdateReviewArtifactRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    artifact = _artifact_or_404(conn, artifact_id)
    _assert_read_access(conn, artifact, current_user)
    _validate_content_json(payload.content_json)
    now = utc_now_iso()
    content_json = _merge_editable_content_json(
        old_content=artifact.get("content_json"),
        new_content=payload.content_json,
        edited_at=now,
    )
    _validate_content_json(content_json)
    execute(
        conn,
        "UPDATE review_artifact SET content_json = %s, updated_at = %s WHERE artifact_id = %s",
        (dumps_json(content_json), now, artifact_id),
    )
    updated = _artifact_or_404(conn, artifact_id)
    return ok(updated)


@router.post("/{artifact_id}/confirm")
def confirm_review_artifact(
    artifact_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    artifact = _artifact_or_404(conn, artifact_id)
    _assert_read_access(conn, artifact, current_user)
    execute(
        conn,
        "UPDATE review_artifact SET status = %s, updated_at = %s WHERE artifact_id = %s",
        ("confirmed", utc_now_iso(), artifact_id),
    )
    return ok(_artifact_or_404(conn, artifact_id))


@router.get("/{artifact_id}/export")
def export_review_artifact(
    artifact_id: str,
    format: str = Query(default="md"),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    if format != "md":
        raise HTTPException(status_code=400, detail="unsupported_export_format")
    artifact = _artifact_or_404(conn, artifact_id)
    _assert_read_access(conn, artifact, current_user)
    markdown = render_artifact_markdown(artifact)
    filename = _download_filename(artifact)
    encoded_name = urllib.parse.quote(filename)
    return Response(
        content=markdown,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}"},
    )
