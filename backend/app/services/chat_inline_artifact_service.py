from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any, Optional

from app.core.config import get_settings
from app.llm.output_sanitizer import strip_internal_tool_markup

logger = logging.getLogger(__name__)

_MAX_OUTPUT_CHARS = 50_000
_STDOUT_HTML_FILENAME = "_chat_output.html"
_HTML_RE = re.compile(
    r"<(?:html|div|table|h[1-6]|p|ul|ol|section|article)\b",
    re.IGNORECASE,
)
_MARKDOWN_RE = re.compile(r"(?:^#{1,6}\s|^\*\*|^\- |^\d+\.\s|```)", re.MULTILINE)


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
    type_label = "HTML" if artifact_type == "html" else artifact_type.upper()
    return f"[技能已生成 {type_label} 输出，约 {_format_size_label(size_bytes)}]"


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


def select_existing_html_artifact(
    skill_name: str,
    run_result: dict[str, Any],
) -> Optional[dict[str, Any]]:
    run_id = str(run_result.get("run_id") or "")
    if not run_id:
        return None

    for art in (run_result.get("artifacts") or []):
        rel_path = str(art.get("path") or art.get("name") or "").strip()
        if not rel_path or not rel_path.lower().endswith(".html"):
            continue
        file_path = _artifact_path(run_id, rel_path)
        if file_path is None or not file_path.is_file():
            continue
        size_bytes = int(art.get("size_bytes") or file_path.stat().st_size or 0)
        summary = build_skill_output_summary(artifact_type="html", size_bytes=size_bytes)
        return {
            "kind": "stored_html",
            "artifact_type": "html",
            "title": f"{skill_name} 输出",
            "run_id": run_id,
            "filename": rel_path,
            "summary": summary,
            "size_bytes": size_bytes,
            "source": "artifact_file",
        }
    return None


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


def build_skill_tool_result(
    skill_name: str,
    run_result: dict[str, Any],
    *,
    html_threshold_chars: int = 4000,
) -> dict[str, Any]:
    output = strip_internal_tool_markup(str(run_result.get("output") or ""))
    artifacts = list(run_result.get("artifacts") or [])
    warnings = list(run_result.get("warnings") or [])
    runtime_mode = run_result.get("runtime_mode", "default")
    run_id = run_result.get("run_id")
    original_output_format = _detect_output_format(output)

    inline_artifact = select_existing_html_artifact(skill_name, run_result)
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
    return response
