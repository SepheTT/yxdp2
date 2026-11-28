from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Optional

from app.core.config import get_settings
from app.core.database import fetch_all, fetch_one
from app.llm.output_sanitizer import strip_internal_tool_markup
from app.services.artifact_file_validation import validate_run_artifact_file

logger = logging.getLogger(__name__)

_MAX_OUTPUT_CHARS = 50_000
_STDOUT_HTML_FILENAME = "_chat_output.html"
_HTML_RE = re.compile(
    r"<(?:html|div|table|h[1-6]|p|ul|ol|section|article)\b",
    re.IGNORECASE,
)
_MARKDOWN_RE = re.compile(r"(?:^#{1,6}\s|^\*\*|^\- |^\d+\.\s|```)", re.MULTILINE)
_OUTPUT_PATH_LABEL_RE = re.compile(
    r"(文件位置|文件路径|保存位置|保存路径|输出位置|输出路径|输出文件|生成文件|产物位置|产物路径|文件已保存)"
)
_OUTPUT_PATH_ONLY_RE = re.compile(r"^(?:[-*]\s*|\d+\.\s*)?`?/?output/[^\s`]+`?\s*$")


def _detect_output_format(text: str) -> str:
    stripped = (text or "").strip()
    if _HTML_RE.search(stripped):
        return "html"
    if _MARKDOWN_RE.search(stripped):
        return "markdown"
    return "text"


def _artifact_root(run_id: str) -> Path:
    return Path(get_settings().storage_root) / "artifacts" / run_id


def _artifact_path(run_id: str, relative_path: str) -> Optional[Path]:
    rel = Path(relative_path)
    if (
        not relative_path
        or rel.is_absolute()
        or any(part in {"", ".", ".."} for part in rel.parts)
    ):
        return None
    artifact_root = _artifact_root(run_id).resolve()
    candidate = (artifact_root / rel).resolve()
    if candidate != artifact_root and not str(candidate).startswith(str(artifact_root) + os.sep):
        return None
    return candidate


def _format_size_label(size_bytes: int) -> str:
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes} B"


def build_skill_output_summary(*, artifact_type: str, size_bytes: int) -> str:
    type_label = {
        "html": "HTML",
        "svg": "SVG",
    }.get(artifact_type, artifact_type.upper())
    size_label = _format_size_label(size_bytes)
    return (
        f"[技能已成功生成 {type_label} 产物（约 {size_label}），产物已直接展示给用户。"
        "请在下一条消息中简要说明已完成,不要重复调用同一技能,也不要尝试输出产物内容——"
        "UI 已经显示，重复调用只会浪费资源。]"
    )


def _filter_response_artifacts(
    artifacts: list[dict[str, Any]],
    inline_artifact: Optional[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not artifacts or not inline_artifact or inline_artifact.get("source") != "artifact_file":
        return artifacts

    selected_filename = str(inline_artifact.get("filename") or "")
    filtered: list[dict[str, Any]] = []
    skipped = False
    for art in artifacts:
        artifact_path = str(art.get("path") or art.get("name") or "")
        if not skipped and artifact_path == selected_filename:
            skipped = True
            continue
        filtered.append(art)
    return filtered


def _artifact_output_path_replacements(artifacts: list[dict[str, Any]]) -> list[tuple[str, str]]:
    replacements: list[tuple[str, str]] = []
    seen: set[str] = set()
    for art in artifacts:
        rel_path = str(art.get("path") or art.get("name") or "").strip().lstrip("/")
        if not rel_path:
            continue
        filename = Path(rel_path).name or rel_path
        for variant in (f"/output/{rel_path}", f"output/{rel_path}"):
            if variant not in seen:
                seen.add(variant)
                replacements.append((variant, filename))
    return replacements


def _replace_output_paths_with_filenames(
    line: str,
    replacements: list[tuple[str, str]],
) -> str:
    for output_path, filename in replacements:
        line = re.sub(r"`?" + re.escape(output_path) + r"`?", filename, line)
    return line


def _sanitize_user_visible_output_paths(output: str, artifacts: list[dict[str, Any]]) -> str:
    """Hide sandbox-only /output paths from chat text while keeping artifacts[] intact."""
    if not output or not artifacts:
        return output
    replacements = _artifact_output_path_replacements(artifacts)
    if not replacements:
        return output

    cleaned_lines: list[str] = []
    removed_location_line = False
    for line in output.splitlines():
        mentions_artifact_path = any(path in line for path, _ in replacements)
        if mentions_artifact_path and (
            _OUTPUT_PATH_LABEL_RE.search(line) or _OUTPUT_PATH_ONLY_RE.match(line.strip())
        ):
            removed_location_line = True
            continue
        cleaned_lines.append(_replace_output_paths_with_filenames(line, replacements))

    cleaned = "\n".join(cleaned_lines).strip()
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    if not cleaned and removed_location_line:
        return "已生成文件，可通过下方文件按钮下载。"
    return cleaned


_STORED_ARTIFACT_CONFIGS: tuple[dict[str, Any], ...] = (
    {"exts": (".html", ".htm"), "kind": "stored_html", "artifact_type": "html"},
    {"exts": (".svg",),           "kind": "stored_svg",  "artifact_type": "svg"},
)


def _select_stored_artifact(
    skill_name: str,
    run_result: dict[str, Any],
    config: dict[str, Any],
) -> Optional[dict[str, Any]]:
    run_id = str(run_result.get("run_id") or "")
    if not run_id:
        return None

    for art in (run_result.get("artifacts") or []):
        rel_path = str(art.get("path") or art.get("name") or "").strip()
        if not rel_path:
            continue
        lower = rel_path.lower()
        if not any(lower.endswith(ext) for ext in config["exts"]):
            continue
        file_path = _artifact_path(run_id, rel_path)
        if file_path is None or not file_path.is_file():
            continue
        size_bytes = int(art.get("size_bytes") or file_path.stat().st_size or 0)
        summary = build_skill_output_summary(
            artifact_type=config["artifact_type"],
            size_bytes=size_bytes,
        )
        return {
            "kind": config["kind"],
            "artifact_type": config["artifact_type"],
            "title": f"{skill_name} 输出",
            "run_id": run_id,
            "filename": rel_path,
            "summary": summary,
            "size_bytes": size_bytes,
            "source": "artifact_file",
        }
    return None


def select_existing_html_artifact(
    skill_name: str,
    run_result: dict[str, Any],
) -> Optional[dict[str, Any]]:
    return _select_stored_artifact(skill_name, run_result, _STORED_ARTIFACT_CONFIGS[0])


def select_existing_svg_artifact(
    skill_name: str,
    run_result: dict[str, Any],
) -> Optional[dict[str, Any]]:
    return _select_stored_artifact(skill_name, run_result, _STORED_ARTIFACT_CONFIGS[1])


def persist_stdout_html_artifact(run_id: str, html_text: str, *, title: str) -> dict[str, Any]:
    html_bytes = html_text.encode("utf-8")
    artifact_dir = _artifact_root(run_id)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    file_path = artifact_dir / _STDOUT_HTML_FILENAME
    file_path.write_bytes(html_bytes)
    summary = build_skill_output_summary(artifact_type="html", size_bytes=len(html_bytes))
    return {
        "kind": "stored_html",
        "artifact_type": "html",
        "title": title,
        "run_id": run_id,
        "filename": _STDOUT_HTML_FILENAME,
        "summary": summary,
        "size_bytes": len(html_bytes),
        "source": "stdout_html",
    }


def _guess_run_file_content_type(rel_path: str) -> str:
    lower = rel_path.lower()
    if lower.endswith(".html") or lower.endswith(".htm"):
        return "html"
    if lower.endswith(".svg"):
        return "svg"
    if lower.endswith(".md") or lower.endswith(".markdown"):
        return "markdown"
    if lower.endswith(".txt"):
        return "text"
    return "code"


def bridge_run_artifacts_to_session(
    conn,
    *,
    session_id: str,
    user_id: str,
    run_id: str,
    skill_name: str,
    tool_result_payload: dict[str, Any],
    tool_call_message_id: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Write run_skill outputs into session_artifacts + artifact_versions.

    No feature flag here — JOB path indexing is "always on" from Phase 1.
    Returns a list of ArtifactMeta dicts (shape aligned with ArtifactMeta Pydantic model).
    """
    from app.services.session_artifact_service import (
        append_artifact_id_to_message,
        create_artifact,
        derive_artifact_capabilities,
        is_artifact_editable,
        OUTPUT_PSEUDO_PATH,
    )
    from app.services.chat_artifact_metrics import emit_artifact_metric

    metas: list[dict[str, Any]] = []
    if not run_id:
        return metas

    persisted_ids: list[str] = []

    def _persist(
        *,
        content_type: str,
        title: str,
        path: Optional[str],
        size_bytes: Optional[int],
        language: Optional[str] = None,
    ) -> bool:
        previewable, editable = derive_artifact_capabilities(content_type, path)
        try:
            row = create_artifact(
                conn,
                session_id=session_id,
                user_id=user_id,
                source_type="job_run",
                source_run_id=run_id,
                source_artifact_path=path,
                title=title,
                content_type=content_type,
                language=language,
                size_bytes=size_bytes,
                editable=editable,
                previewable=previewable,
            )
        except Exception:
            logger.exception(
                "bridge_run_artifacts: create_artifact failed (run=%s path=%s)",
                run_id, path,
            )
            emit_artifact_metric(
                "job_run_indexing_error_total",
                tags={"source": "from_run_output" if path in (None, OUTPUT_PSEUDO_PATH) else "from_run_file"},
                user_id=user_id,
                session_id=session_id,
            )
            return False
        if not row or not row.get("artifact_id"):
            return False
        persisted_ids.append(row["artifact_id"])
        emit_artifact_metric(
            "job_run_indexing_total",
            tags={"source": "from_run_output" if path in (None, OUTPUT_PSEUDO_PATH) else "from_run_file"},
            user_id=user_id,
            session_id=session_id,
        )
        metas.append({
            "artifact_id": row["artifact_id"],
            "title": row.get("title") or title,
            "content_type": row.get("content_type") or content_type,
            "current_version": int(row.get("current_version") or 1),
            "editable": is_artifact_editable(row),
            "source_type": "job_run",
        })
        return True

    # 1) file-type artifacts (artifact_file / stdout_html / artifacts[])
    inline = tool_result_payload.get("inline_artifact")
    persisted_file_artifacts = 0
    if isinstance(inline, dict) and inline.get("kind") in ("stored_html", "stored_svg"):
        if _persist(
            content_type=str(inline.get("artifact_type") or "html"),
            title=str(inline.get("title") or f"{skill_name} 输出"),
            path=str(inline.get("filename") or "_chat_output.html"),
            size_bytes=(int(inline["size_bytes"]) if isinstance(inline.get("size_bytes"), (int, float)) else None),
        ):
            persisted_file_artifacts += 1

    for art in (tool_result_payload.get("artifacts") or []):
        rel_path = str(art.get("path") or art.get("name") or "").strip()
        if not rel_path:
            continue
        validation = validate_run_artifact_file(run_id, rel_path)
        if not validation.valid:
            logger.warning(
                "bridge_run_artifacts: skipping invalid run artifact (run=%s path=%s reason=%s)",
                run_id,
                rel_path,
                validation.reason,
            )
            emit_artifact_metric(
                "job_run_indexing_skipped_total",
                tags={"source": "from_run_file", "reason": validation.reason},
                user_id=user_id,
                session_id=session_id,
            )
            continue
        ctype = _guess_run_file_content_type(rel_path)
        title_val = str(art.get("name") or art.get("path") or skill_name)
        size_val = art.get("size_bytes")
        if _persist(
            content_type=ctype,
            title=title_val,
            path=rel_path,
            size_bytes=(int(size_val) if isinstance(size_val, (int, float)) else None),
        ):
            persisted_file_artifacts += 1

    # 2) primary text output (when no file artifact OR when output is a substantial document)
    output_text = str(tool_result_payload.get("output") or "")
    output_format = str(tool_result_payload.get("output_format") or "").lower()
    original_format = str(tool_result_payload.get("original_output_format") or "").lower()
    # When an HTML/Markdown stored_html/file artifact is already persisted above,
    # avoid double-indexing the same content as __output__.
    has_file_artifact = persisted_file_artifacts > 0
    if (
        output_text
        and not has_file_artifact
        and (
            output_format in {"html", "markdown"}
            or original_format in {"html", "markdown"}
            or len(output_text) > 200
        )
    ):
        content_type = (
            "html" if output_format == "html" or original_format == "html"
            else "markdown" if output_format == "markdown" or original_format == "markdown"
            else "text"
        )
        _persist(
            content_type=content_type,
            title=f"{skill_name} 输出",
            path=None,  # → OUTPUT_PSEUDO_PATH
            size_bytes=len(output_text.encode("utf-8")),
        )

    # 3) optional association with the tool_call message
    if tool_call_message_id and persisted_ids:
        for aid in persisted_ids:
            try:
                append_artifact_id_to_message(conn, tool_call_message_id, aid)
            except Exception:
                logger.exception(
                    "bridge_run_artifacts: append_artifact_id_to_message failed "
                    "(msg=%s art=%s)", tool_call_message_id, aid,
                )

    return metas


def verify_artifact_delivery(
    conn,
    *,
    session_id: str,
    user_id: str,
    role: str,
    run_id: str,
    completion: Any,
    tool_call_message_id: Optional[str] = None,
) -> dict[str, Any]:
    """Prove that required child files are indexed, associated, and downloadable."""

    from app.services.run_artifact_service import resolve_accessible_artifact_path
    from app.services.session_artifact_service import is_artifact_editable

    if str(getattr(completion, "kind", "") or "") != "artifact":
        return {"ok": True, "artifact_metas": [], "qualifying_count": 0}
    formats = {
        str(item or "").strip().lower().lstrip(".")
        for item in getattr(completion, "formats", [])
        if str(item or "").strip()
    }
    min_count = max(1, int(getattr(completion, "min_count", 0) or 0))
    rows = fetch_all(
        conn,
        """SELECT * FROM session_artifacts
            WHERE session_id=%s AND source_type='job_run' AND source_run_id=%s
            ORDER BY created_at,artifact_id""",
        (session_id, run_id),
    )
    metas: list[dict[str, Any]] = []
    for row in rows:
        relative_path = str(row.get("source_artifact_path") or "")
        suffix = Path(relative_path).suffix.lower().lstrip(".")
        if formats and suffix not in formats:
            continue
        try:
            file_path = resolve_accessible_artifact_path(
                conn,
                run_id=run_id,
                artifact_path=relative_path,
                user_id=user_id,
                role=role,
            )
        except ValueError:
            continue
        validation = validate_run_artifact_file(run_id, relative_path)
        if not validation.valid or not file_path.is_file():
            continue
        metas.append({
            "artifact_id": str(row.get("artifact_id") or ""),
            "title": str(row.get("title") or Path(relative_path).name),
            "content_type": str(row.get("content_type") or "code"),
            "current_version": int(row.get("current_version") or 1),
            "editable": is_artifact_editable(row),
            "source_type": "job_run",
        })
    verified_ids = {
        str(meta.get("artifact_id") or "")
        for meta in metas
        if str(meta.get("artifact_id") or "")
    }
    associated_ids: set[str] = set()
    if tool_call_message_id:
        message = fetch_one(
            conn,
            """SELECT artifact_ids_json FROM chat_messages
                WHERE message_id=%s AND session_id=%s""",
            (tool_call_message_id, session_id),
        )
        raw_ids = (message or {}).get("artifact_ids_json")
        if raw_ids:
            try:
                parsed_ids = json.loads(raw_ids) if isinstance(raw_ids, str) else raw_ids
            except (json.JSONDecodeError, TypeError):
                parsed_ids = []
            if isinstance(parsed_ids, list):
                associated_ids = {
                    str(item) for item in parsed_ids if str(item or "").strip()
                }
    association_ok = bool(tool_call_message_id) and verified_ids.issubset(associated_ids)
    return {
        "ok": len(metas) >= min_count and association_ok,
        "artifact_metas": metas,
        "qualifying_count": len(metas),
        "min_count": min_count,
        "formats": sorted(formats),
        "message_association_ok": association_ok,
    }


def build_skill_tool_result(
    skill_name: str,
    run_result: dict[str, Any],
    *,
    html_threshold_chars: int = 4000,
) -> dict[str, Any]:
    from app.services.chat_artifact_service import validate_knowledge_grounding

    output = strip_internal_tool_markup(str(run_result.get("output") or ""))
    artifacts = list(run_result.get("artifacts") or [])
    output = _sanitize_user_visible_output_paths(output, artifacts)
    warnings = list(run_result.get("warnings") or [])
    runtime_mode = run_result.get("runtime_mode", "default")
    run_id = run_result.get("run_id")
    original_output_format = _detect_output_format(output)

    inline_artifact = select_existing_html_artifact(skill_name, run_result)
    if inline_artifact is None:
        inline_artifact = select_existing_svg_artifact(skill_name, run_result)
    if inline_artifact is None and original_output_format == "html" and len(output) > html_threshold_chars and run_id:
        try:
            inline_artifact = persist_stdout_html_artifact(
                str(run_id),
                output,
                title=f"{skill_name} 输出",
            )
        except Exception:
            logger.exception("Failed to persist stdout HTML artifact for run %s", run_id)
            warnings.append("HTML 产物持久化失败，已降级为普通文本输出")

    if inline_artifact:
        response: dict[str, Any] = {
            "skill_name": skill_name,
            "output": inline_artifact["summary"],
            "output_format": "text",
            "original_output_format": inline_artifact["artifact_type"],
            "runtime_mode": runtime_mode,
            "run_id": run_id,
            "inline_artifact": inline_artifact,
        }
    else:
        truncated_output = output
        if len(truncated_output) > _MAX_OUTPUT_CHARS:
            truncated_output = truncated_output[:_MAX_OUTPUT_CHARS] + "\n\n[输出已截断]"
        response = {
            "skill_name": skill_name,
            "output": truncated_output,
            "output_format": _detect_output_format(truncated_output),
            "runtime_mode": runtime_mode,
            "run_id": run_id,
        }

    artifacts = _filter_response_artifacts(artifacts, inline_artifact)
    if artifacts:
        response["artifacts"] = artifacts
    if warnings:
        response["warnings"] = warnings

    trace = run_result.get('trace') or {}
    floor = trace.get('agent_trace', trace).get('evidence_floor')
    if floor is not None:
        response['evidence_floor'] = floor
        response['evidence_authority'] = 'child_result_submission'
    report = run_result.get('output_object')
    if report is not None:
        response['output_object'] = report
    writing = report.get('record_writing') if isinstance(report, dict) else None
    if writing:
        from app.services.check_result_completion import writing_table_gap_notice
        from app.services.material_blocks.record_writing import writing_checkpoint_present, writing_checkpoint_valid
        valid = not writing_checkpoint_present(writing) or writing_checkpoint_valid(writing, run_id=run_id)
        if valid and (notice := writing_table_gap_notice(writing.get('reading') or {})):
            response['material_scope'] = (notice + '如追问未能读取的表格，请回答“此项尚未核实”。'
                '写作正文是整理结果，核对事实须回到原文出处。')
    grounded_fact_sets = run_result.get("grounded_fact_sets")
    if isinstance(grounded_fact_sets, list) and grounded_fact_sets:
        response["grounded_fact_sets"] = grounded_fact_sets

    grounding = validate_knowledge_grounding(run_result.get("knowledge_grounding"))
    if grounding is not None and grounding.get("sources"):
        response["knowledge_grounding"] = grounding

    return response
