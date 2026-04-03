"""Deep Agent runtime service for general_flexible + runtime_mode=deep_agent.

Orchestrates: bound file resolution → sandbox staging → agent execution → artifact collection.
"""
from __future__ import annotations

import json as _json
import logging
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_all, fetch_one, utc_now_iso

logger = logging.getLogger(__name__)


class DeepAgentError(RuntimeError):
    """Carries partial trace for failed deep agent runs."""

    def __init__(self, message: str, partial_trace: dict | None = None):
        super().__init__(message)
        self.partial_trace = partial_trace


# ─── Context compression helpers ─────────────────────────────────────

_CONTEXT_CHAR_LIMIT = 48000
_PROTECTED_COUNT = 2  # system + original user


def _maybe_trim_history(messages: list[dict], trace_steps: list[dict]) -> None:
    """Trim oldest turn units when total chars exceed limit.

    Protects messages[0] (system) and messages[1] (original user request).
    A turn unit is: assistant + following user = 2 msgs, or standalone assistant = 1 msg.
    """
    total = sum(len(m.get("content", "") or "") for m in messages)
    trimmed = 0

    while total > _CONTEXT_CHAR_LIMIT and len(messages) > _PROTECTED_COUNT:
        idx = _PROTECTED_COUNT
        if idx >= len(messages):
            break
        # Determine turn size: assistant + following user = 2, standalone = 1
        turn_size = 1
        if (messages[idx].get("role") == "assistant"
                and idx + 1 < len(messages)
                and messages[idx + 1].get("role") == "user"):
            turn_size = 2

        for _ in range(turn_size):
            if len(messages) <= _PROTECTED_COUNT:
                break
            removed = messages.pop(_PROTECTED_COUNT)
            total -= len(removed.get("content", "") or "")
            trimmed += 1

    if trimmed > 0:
        trace_steps.append({
            "tool": "context_trim",
            "messages_removed": trimmed,
            "remaining_messages": len(messages),
            "remaining_chars": total,
            "timestamp": utc_now_iso(),
        })


# ─── Bound file resolution ──────────────────────────────────────────

def resolve_bound_files(conn: Any, skill_id: str, *, user_id: str = "system", is_admin: bool = False) -> list[dict]:
    """Resolve bound files for a skill: skill_kb_bindings → kb_documents → files.

    Returns list of dicts with file_id, stored_path, file_sha256, original_name.
    Only includes files that are searchable, active, AND readable by the caller.
    """
    from app.services.library_access_service import resolve_readable_doc_ids_for_skill

    # Get doc_ids the caller can actually read AND that are bound to this skill
    readable_doc_ids = resolve_readable_doc_ids_for_skill(
        conn, user_id=user_id, is_admin=is_admin, skill_id=skill_id,
    )
    if not readable_doc_ids:
        return []

    placeholders = ", ".join(["%s"] * len(readable_doc_ids))
    rows = fetch_all(conn, f"""
        SELECT f.file_id, f.stored_path, f.file_sha256, f.original_name
        FROM kb_documents kd
        JOIN files f ON f.file_id = kd.source_file_id
        WHERE kd.doc_id IN ({placeholders})
          AND kd.is_searchable IS TRUE
          AND f.lifecycle_status = 'active'
        ORDER BY f.original_name
    """, tuple(readable_doc_ids))

    from app.core.config import normalize_stored_path
    result = []
    for r in rows:
        d = dict(r)
        d["stored_path"] = normalize_stored_path(d.get("stored_path", ""))
        result.append(d)
    return result


def freeze_bound_files_snapshot(files: list[dict]) -> str:
    """Create a JSON snapshot of bound files for immutable audit."""
    snapshot = [
        {
            "file_id": f["file_id"],
            "stored_path": f["stored_path"],
            "file_sha256": f["file_sha256"],
            "original_name": f.get("original_name"),
        }
        for f in files
    ]
    return dumps_json(snapshot)


# ─── DinD path mapping ───────────────────────────────────────────────


# ─── Host staging ────────────────────────────────────────────────────

def _get_staged_dir() -> Path:
    settings = get_settings()
    return Path(settings.sandbox_staged_dir)


def _stage_file_list(staged_dir: Path, files: list[dict]) -> None:
    """Copy a list of file dicts into staged_dir with dedup and path-traversal protection."""
    from app.core.config import normalize_stored_path

    for bf in files:
        raw_path = bf["stored_path"]
        src = Path(raw_path)
        if not src.is_file():
            # Rebase path for cross-environment compatibility (Docker ↔ local)
            src = Path(normalize_stored_path(raw_path))
        if src.is_file():
            raw_name = bf.get("original_name") or src.name
            dest_name = Path(raw_name).name  # strips directory components
            if not dest_name or dest_name in (".", ".."):
                dest_name = src.name
            dest = staged_dir / dest_name
            if dest.exists():
                stem = dest.stem
                suffix = dest.suffix
                dest = staged_dir / f"{stem}_{bf['file_id'][:8]}{suffix}"
            shutil.copy2(str(src), str(dest))
            bf["_staged_name"] = dest.name
        else:
            logger.warning("File not found on disk: %s (also tried: %s)", raw_path, normalize_stored_path(raw_path))


def stage_input_files(run_id: str, bound_files: list[dict], *, runtime_files: list[dict] | None = None) -> Path:
    """Copy bound files and runtime-uploaded files to a host temp dir for Docker bind mount.

    Returns the host directory path (to mount as /input:ro).

    For runtime PDF files that have been OCR'd into kb_chunks, an additional
    `.parsed.txt` file is exported alongside the original PDF so that sandbox
    scripts can read the text content directly (without needing pymupdf).
    """
    staged_dir = _get_staged_dir() / run_id / "input"
    staged_dir.mkdir(parents=True, exist_ok=True)

    _stage_file_list(staged_dir, bound_files)
    if runtime_files:
        _stage_file_list(staged_dir, runtime_files)
        _export_parsed_text_for_pdfs(staged_dir, runtime_files)

    return staged_dir


def _export_parsed_text_for_pdfs(staged_dir: Path, runtime_files: list[dict]) -> None:
    """For PDF runtime files with KB-parsed chunks, export a .parsed.txt alongside."""
    from app.core.database import fetch_all, fetch_one, get_conn

    for rf in runtime_files:
        stored = rf.get("stored_path", "")
        if not stored.lower().endswith(".pdf"):
            continue
        file_id = rf.get("file_id")
        if not file_id:
            continue
        staged_name = rf.get("_staged_name", "")
        if not staged_name:
            continue

        try:
            with get_conn() as conn:
                doc_row = fetch_one(conn,
                    "SELECT doc_id FROM kb_documents WHERE source_file_id = %s AND is_searchable = TRUE",
                    (file_id,))
                if not doc_row:
                    continue
                chunks = fetch_all(conn,
                    "SELECT page_no, chunk_text FROM retrieval_chunks WHERE doc_id = %s ORDER BY paragraph_id",
                    (doc_row["doc_id"],))
                if not chunks:
                    continue

            # Clean HTML artifacts and group by page_no
            from app.services.general_task_service import _clean_ocr_html

            pages: dict[int, list[str]] = {}
            last_page = 1
            for c in chunks:
                pg = c.get("page_no")
                if pg is None:
                    pg = last_page
                else:
                    pg = int(pg)
                    last_page = pg
                pages.setdefault(pg, []).append(_clean_ocr_html(c["chunk_text"]))

            # Build page-structured text with <<<PAGE N>>> markers
            parts: list[str] = []
            for pg in sorted(pages.keys()):
                parts.append(f"<<<PAGE {pg}>>>")
                parts.append("\n".join(pages[pg]))
            text = "\n".join(parts)

            txt_name = Path(staged_name).stem + ".parsed.txt"
            txt_path = staged_dir / txt_name
            txt_path.write_text(text, encoding="utf-8")
            logger.info("Exported parsed text for %s → %s (%d chars, %d pages)", staged_name, txt_name, len(text), len(pages))
        except Exception:
            logger.warning("Failed to export parsed text for %s", staged_name, exc_info=True)


def cleanup_staged_dir(run_id: str) -> None:
    """Remove the host staged directory for a run."""
    staged_dir = _get_staged_dir() / run_id
    if staged_dir.exists():
        shutil.rmtree(str(staged_dir), ignore_errors=True)


def janitor_cleanup_stale(max_age_hours: int = 2) -> int:
    """Clean up staged directories older than max_age_hours. Returns count removed."""
    staged_root = _get_staged_dir()
    if not staged_root.exists():
        return 0

    import os
    now = time.time()
    removed = 0
    for entry in staged_root.iterdir():
        if entry.is_dir():
            age_hours = (now - entry.stat().st_mtime) / 3600
            if age_hours > max_age_hours:
                shutil.rmtree(str(entry), ignore_errors=True)
                removed += 1
                logger.info("Janitor cleaned stale staged dir: %s (age=%.1fh)", entry.name, age_hours)
    return removed


# ─── Artifact persistence ────────────────────────────────────────────

def _get_artifacts_dir() -> Path:
    settings = get_settings()
    return Path(settings.storage_root) / "artifacts"


def _persist_artifacts(run_id: str, staged_output_dir: Path, artifacts: list[dict]) -> list[dict]:
    """Move artifacts from staged output dir to persistent storage.

    Returns updated artifact list with persistent stored_path.
    """
    persist_dir = _get_artifacts_dir() / run_id
    persist_dir.mkdir(parents=True, exist_ok=True)

    updated = []
    for art in artifacts:
        src = staged_output_dir / art["path"]
        if not src.is_file():
            logger.warning("Artifact source not found: %s", src)
            continue
        dest = persist_dir / art["path"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        updated.append({
            **art,
            "stored_path": str(dest),
        })

    return updated


# ─── Sandbox execution ───────────────────────────────────────────────

def run_deep_agent(
    *,
    run_id: str,
    system_prompt: str,
    user_input: str,
    bound_files: list[dict],
    agent_policy: dict,
    version_meta: dict,
    llm_config: Optional[dict] = None,
    runtime_files: list[dict] | None = None,
    progress_callback: Any | None = None,
) -> dict:
    """Execute a deep agent run in sandbox.

    Returns dict with keys: output, artifacts, warnings, trace, sandbox_session_id.
    """
    settings = get_settings()
    image = agent_policy.get("sandbox_image") or settings.sandbox_image
    max_steps = agent_policy.get("max_steps", 12)
    timeout = settings.sandbox_timeout_seconds

    # Stage input files
    input_dir = stage_input_files(run_id, bound_files, runtime_files=runtime_files)
    run_staged_dir = _get_staged_dir() / run_id
    output_dir = run_staged_dir / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    sandbox_session_id = str(uuid.uuid4())
    warnings: list[str] = []
    artifacts: list[dict] = []
    output_text = ""
    last_stderr = ""  # for classify_exit disambiguation

    # Initialized before try — safe to reference in DeepAgentError packaging
    trace_steps: list[dict] = []
    llm_call_count = 0
    total_start = time.monotonic()
    last_success_output = ""

    # Planning mode vs single-step mode (mutually exclusive)
    planning_enabled = settings.deep_agent_planning
    awaiting_final_answer = False
    use_await_guard = not planning_enabled
    allow_followup = bool(agent_policy.get("allow_followup_code_after_success", False))
    _session_backend = "unknown"  # updated once session is created
    default_llm_max_tokens = 2048

    def _emit_progress(
        *,
        event_type: str = "progress",
        status: str = "running",
        label: str,
        detail: str = "",
        payload: Optional[dict[str, Any]] = None,
    ) -> None:
        if progress_callback is None:
            return
        progress_callback(
            {
                "event_type": event_type,
                "status": status,
                "label": label,
                "detail": detail,
                "payload": payload or {},
            }
        )

    def _build_partial_trace() -> dict:
        return {
            "steps": trace_steps,
            "planning_enabled": planning_enabled,
            "total_llm_calls": llm_call_count,
            "total_duration_ms": int((time.monotonic() - total_start) * 1000),
            "sandbox_backend": _session_backend,
        }

    try:
        from app.services.sandbox_backend_adapter import create_sandbox_session, classify_exit

        # Mount bundle directory if available
        skill_dir = version_meta.get("bundle_root_path") if version_meta else None
        # Path mapping is handled inside the adapter — pass raw paths
        with create_sandbox_session(
            image=image,
            input_dir=str(input_dir),
            skill_dir=skill_dir,
            timeout=agent_policy.get("timeout_override") or timeout,
            network_disabled=not agent_policy.get("network_enabled", True),
        ) as session:
            _session_backend = session.backend_name
            _emit_progress(
                event_type="sandbox_ready",
                label="沙箱已启动",
                detail=f"backend={session.backend_name}",
                payload={"backend": session.backend_name, "start_ms": session.start_ms},
            )
            # Build agent instructions
            file_lines = [
                f"- /input/{bf.get('_staged_name') or bf.get('original_name', Path(bf['stored_path']).name)}"
                for bf in bound_files
            ]
            if runtime_files:
                file_lines.extend(
                    f"- /input/{rf.get('_staged_name') or rf.get('original_name', Path(rf['stored_path']).name)}  [用户上传]"
                    for rf in runtime_files
                )
            file_listing = "\n".join(file_lines)
            skill_section = ""
            if skill_dir:
                skill_section = (
                    f"- 技能资源在 /skill 目录下（只读），包含脚本、参考文件和资源\n"
                )

            # Advertise Node.js only when the skill actually requires it
            capabilities = (version_meta.get("required_capabilities") or []) if version_meta else []
            has_node = "node_runtime" in capabilities
            if has_node:
                runtime_line = "- 已预装：Python 3.11 + Node.js 20（ESM 模式）\n"
                lang_line = "- 可以用 ```python 或 ```javascript（ESM）代码块\n"
                cjs_line = (
                    "- 如需执行 /skill 目录下的 .cjs 脚本，请用 ```bash 代码块：node /skill/scripts/xxx.cjs\n"
                )
            else:
                runtime_line = "- 已预装：Python 3.11\n"
                lang_line = "- 可以用 ```python 代码块\n"
                cjs_line = ""

            # Dynamic package list from active manifest (or static fallback)
            from app.services.sandbox_build_service import get_active_packages_for_prompt
            _pkgs = get_active_packages_for_prompt()
            _py_list = _pkgs.get("python", [])
            _npm_list = _pkgs.get("npm", [])
            # Truncate to 20 packages for prompt brevity
            if len(_py_list) > 20:
                py_pkg_line = f"- Python 包：{'、'.join(_py_list[:20])}等 {len(_py_list)} 个包\n"
            else:
                py_pkg_line = f"- Python 包：{'、'.join(_py_list)}\n" if _py_list else ""
            if has_node and _npm_list:
                npm_pkg_line = f"- Node.js 全局包：{'、'.join(_npm_list)}\n"
            else:
                npm_pkg_line = ""

            instructions = (
                f"{system_prompt}\n\n"
                f"## 可用文件\n{file_listing}\n\n"
                f"## 沙箱环境\n"
                f"{runtime_line}"
                f"{py_pkg_line}"
                f"{lang_line}"
                f"{cjs_line}"
                f"{npm_pkg_line}"
                f"- /input — 绑定文件（只读）\n"
                f"{skill_section}"
                f"- /work — 工作目录\n"
                f"- /output — 结果文件写到此处\n"
                f"{'- 已启用联网，可进行 HTTP 请求' if agent_policy.get('network_enabled') else '- 不能联网，不能额外安装包'}\n"
                f"- 最多 {max_steps} 步\n"
            )

            # Output and HTML rules
            instructions += (
                "\n## 重要：代码执行方式\n"
                "- 你必须使用 ```python 或 ```bash 代码块来执行代码\n"
                "- 禁止使用 function call、tool_call 或任何非代码块格式来执行操作\n"
                "- 写文件请用 Python 代码：open('/output/xxx', 'w').write(content)\n"
                "- 如果写入 /work 或 /output 下的子目录文件，先创建父目录（例如 Path('/output/foo').mkdir(parents=True, exist_ok=True)）\n"
                "- 不要使用 write_file、create_file 等不存在的工具\n"
                "\n## 输出规则\n"
                "- 生成 PPT 请优先使用 python-pptx 库（已安装），生成 Excel 用 openpyxl，生成 Word 用 python-docx\n"
                "- 大文件（HTML、PPT、代码、数据等）必须写到 /output/ 目录，不要直接 print 到 stdout\n"
                "- stdout 有字符限制，超长输出会被截断导致结果不完整\n"
                "- 小段文本结果可以直接 print\n"
                "\n## HTML 输出规则\n"
                "如果生成 HTML 文件到 /output：\n"
                "- 禁止引用外部 URL（CDN、远程图片、fetch 等），运行时环境不保证外部网络可用\n"
                "- 所有 CSS 必须用 <style> 内联\n"
                "- 所有 JS 必须用 <script> 内联\n"
                "- 图片使用 SVG 内联或 data: URI\n"
                "- 如需生成幻灯片/PPT 样式的 HTML，在 <body> 标签上添加 data-artifact-mode=\"slides\"，"
                "每页用 <section class=\"slide\"> 包裹\n"
            )

            # Context compression instructions (v16 Phase 3)
            if settings.deep_agent_context_compression and planning_enabled:
                offload_hint = (
                    "- 如果某步输出过长，系统会将完整输出保存到 /work/step_N_stdout.txt，\n"
                    "  你可以在后续代码中读取该文件：\n"
                    "  Python: data = open('/work/step_N_stdout.txt').read()\n"
                    "  Bash:   cat /work/step_N_stdout.txt\n"
                )
                if has_node:
                    offload_hint += (
                        "  JavaScript (ESM): import { readFileSync } from 'node:fs'; "
                        "const data = readFileSync('/work/step_N_stdout.txt', 'utf8')\n"
                    )
                instructions += offload_hint

            # Planning instructions (v16 Phase 2)
            if planning_enabled:
                instructions += (
                    "\n## 执行策略\n"
                    "- 简单任务（单文件、单步骤可完成）：直接写代码执行\n"
                    "- 复杂任务（多文件、需要分阶段、预计 >1 次执行、需要错误恢复）：\n"
                    "  先输出 <<<PLAN>>>...<<<END_PLAN>>> 规划，再逐步执行\n"
                )

            # ReAct-style agent loop: LLM sees full conversation history
            import re as _re
            from app.services.general_task_service import call_llm_raw_messages

            _PLAN_RE = _re.compile(r"<<<PLAN>>>(.*?)<<<END_PLAN>>>", _re.DOTALL)
            _REPLAN_RE = _re.compile(r"<<<REPLAN>>>(.*?)<<<END_REPLAN>>>", _re.DOTALL)

            configured_max_tokens = None
            llm_kwargs: dict = {"max_tokens": default_llm_max_tokens}
            if llm_config:
                configured_max_tokens = llm_config.get("max_tokens")
                llm_kwargs = {
                    "model": llm_config.get("model", "") or "",
                    "temperature": llm_config.get("temperature"),
                    "max_tokens": llm_config.get("max_tokens") or default_llm_max_tokens,
                }

            # Build initial messages list
            messages: list[dict[str, str]] = [
                {"role": "system", "content": instructions},
                {"role": "user", "content": user_input},
            ]

            # While state machine: plan/exec/forced-continue tracked independently
            plan_used = 0
            plan_budget = 3 if planning_enabled else 0
            exec_count = 0
            SAFETY_CAP = max_steps * 2 + 10
            iteration = 0

            # Offload reference tracking (two-phase detection)
            prev_offload_trace_idx: Optional[int] = None
            prev_offload_path: str = ""

            def _flush_pending_offload() -> None:
                nonlocal prev_offload_path, prev_offload_trace_idx
                if prev_offload_path and prev_offload_trace_idx is not None:
                    if prev_offload_trace_idx < len(trace_steps):
                        trace_steps[prev_offload_trace_idx].setdefault("offload_referenced", False)
                        trace_steps[prev_offload_trace_idx].setdefault("offload_ref_and_exec_ok", False)
                    prev_offload_path = ""
                    prev_offload_trace_idx = None

            while iteration < SAFETY_CAP:
                iteration += 1
                step_start = time.monotonic()

                # Context compression: trim before LLM call
                if settings.deep_agent_context_compression:
                    _maybe_trim_history(messages, trace_steps)

                # Call LLM with full conversation history
                effective_llm_kwargs = dict(llm_kwargs)
                if configured_max_tokens is None:
                    if planning_enabled and exec_count == 0 and plan_used == 0:
                        effective_llm_kwargs["max_tokens"] = 1024
                    else:
                        effective_llm_kwargs["max_tokens"] = default_llm_max_tokens

                _emit_progress(
                    event_type="llm_wait",
                    label=f"第 {iteration} 轮思考中",
                    detail=f"已执行 {exec_count} 步代码，等待模型响应",
                    payload={
                        "iteration": iteration,
                        "exec_count": exec_count,
                        "max_tokens": effective_llm_kwargs.get("max_tokens"),
                    },
                )
                llm_response = call_llm_raw_messages(messages, **effective_llm_kwargs)
                llm_call_count += 1

                # Empty response = failure
                if not llm_response.strip():
                    raise DeepAgentError(
                        "LLM returned empty response",
                        partial_trace=_build_partial_trace(),
                    )

                messages.append({"role": "assistant", "content": llm_response})

                # ── 1. Sentinel detection (planning mode only) ──
                if planning_enabled:
                    clean_text = _re.sub(r"```[\s\S]*?```", "", llm_response)
                    plan_match = _PLAN_RE.search(clean_text)
                    replan_match = _REPLAN_RE.search(clean_text)

                    if plan_match or replan_match:
                        if plan_budget <= 0:
                            # Budget exhausted: strip sentinel, continue parsing
                            stripped = _PLAN_RE.sub("", llm_response)
                            stripped = _REPLAN_RE.sub("", stripped).strip()
                            if not stripped:
                                # Sentinel-only → forced continue
                                messages.append({"role": "user", "content":
                                    "[系统] 规划预算已耗尽，请直接执行代码或输出最终结果。"})
                                warnings.append("plan_budget exhausted, forced continue")
                                continue
                            # Has remaining content → update and fall through
                            llm_response = stripped
                            messages[-1] = {"role": "assistant", "content": llm_response}
                        else:
                            plan_budget -= 1
                            plan_used += 1
                            plan_text = (plan_match or replan_match).group(1).strip()
                            trace_steps.append({
                                "step": iteration,
                                "tool": "replan" if replan_match else "plan",
                                "plan_text": plan_text[:2000],
                                "timestamp": utc_now_iso(),
                            })
                            _emit_progress(
                                event_type="plan",
                                label="规划完成",
                                detail=plan_text[:200],
                                payload={"iteration": iteration, "tool": "replan" if replan_match else "plan"},
                            )
                            messages.append({
                                "role": "user",
                                "content": (
                                    "[系统] 计划已记录。现在不要重复计划，请直接执行下一步；"
                                    "如果需要操作，请输出代码块；如果任务已经完成，请直接输出最终结果。"
                                ),
                            })
                            continue  # Does not consume exec_count

                # ── 2. Code extraction + execution ──
                extracted = _extract_code_block(llm_response)
                if extracted:
                    # awaiting_final_answer guard (single-step mode only)
                    if use_await_guard and awaiting_final_answer and not allow_followup:
                        warnings.append(
                            "Model returned extra code after successful execution; "
                            "falling back to last execution result"
                        )
                        output_text = last_success_output or output_text or "代码执行成功（无文本输出）。"
                        _flush_pending_offload()
                        break

                    exec_count += 1
                    if exec_count > max_steps:
                        warnings.append(f"max_steps ({max_steps}) reached")
                        _flush_pending_offload()
                        break

                    code_block, lang = extracted

                    # ── Offload phase 1: detect reference in code (before execute) ──
                    _prev_offload_referenced = False
                    if prev_offload_path:
                        _prev_offload_referenced = prev_offload_path in code_block
                        if prev_offload_trace_idx is not None and prev_offload_trace_idx < len(trace_steps):
                            trace_steps[prev_offload_trace_idx]["offload_referenced"] = _prev_offload_referenced

                    if not agent_policy.get("allow_code_execution", True):
                        warnings.append(f"Step {exec_count}: code execution disabled by policy")
                        output_text = llm_response
                        break

                    # Build command based on language
                    # For Python/JS: write to temp file to avoid shell quoting issues with large code
                    if lang == "javascript":
                        if len(code_block) > 500:
                            cmd = f"cat > /work/_step.mjs << '__CODEEOF__'\n{code_block}\n__CODEEOF__\ncd /work && node --input-type=module /work/_step.mjs"
                        else:
                            cmd = f"cd /work && node --input-type=module -e {_shell_quote(code_block)}"
                    elif lang == "bash":
                        cmd = f"cd /work && bash -c {_shell_quote(code_block)}"
                    else:
                        if len(code_block) > 500:
                            cmd = f"cat > /work/_step.py << '__CODEEOF__'\n{code_block}\n__CODEEOF__\ncd /work && python3 /work/_step.py"
                        else:
                            cmd = f"cd /work && python3 -c {_shell_quote(code_block)}"

                    # Execute in sandbox
                    cmd_summary = code_block[:100]
                    _emit_progress(
                        event_type="execute",
                        label=f"执行第 {exec_count} 步代码",
                        detail=cmd_summary,
                        payload={"iteration": iteration, "exec_count": exec_count, "language": lang},
                    )
                    exit_code, stdout, stderr = session.execute_command(cmd, timeout=30)
                    last_stderr = stderr
                    duration_ms = int((time.monotonic() - step_start) * 1000)

                    trace_steps.append({
                        "step": iteration,
                        "tool": "execute",
                        "command_summary": cmd_summary,
                        "exit_code": exit_code,
                        "duration_ms": duration_ms,
                        "timestamp": utc_now_iso(),
                    })

                    # ── Offload phase 2: backfill exec_ok (after execute) ──
                    if prev_offload_path and prev_offload_trace_idx is not None:
                        if prev_offload_trace_idx < len(trace_steps):
                            trace_steps[prev_offload_trace_idx]["offload_ref_and_exec_ok"] = (
                                _prev_offload_referenced and exit_code == 0
                            )
                        prev_offload_path = ""
                        prev_offload_trace_idx = None

                    if exit_code != 0:
                        warnings.append(f"Step {exec_count}: command failed (exit={exit_code})")
                        _emit_progress(
                            event_type="execute_failed",
                            status="error",
                            label=f"第 {exec_count} 步执行失败",
                            detail=stderr[:200],
                            payload={"iteration": iteration, "exec_count": exec_count, "exit_code": exit_code},
                        )
                        observation = f"执行失败 (exit={exit_code}):\n{stderr[:2000]}"
                        if "is not running" in stderr:
                            warnings.append("Sandbox container stopped, aborting remaining steps")
                            _flush_pending_offload()
                            raise DeepAgentError(
                                "Sandbox container stopped mid-execution",
                                partial_trace=_build_partial_trace(),
                            )
                    else:
                        last_success_output = stdout[:32000] if stdout else ""
                        output_text = last_success_output
                        _emit_progress(
                            event_type="execute_done",
                            label=f"第 {exec_count} 步执行完成",
                            detail=(stdout[:200] if stdout else "执行成功，无输出"),
                            payload={"iteration": iteration, "exec_count": exec_count, "exit_code": exit_code},
                        )
                        if use_await_guard:
                            awaiting_final_answer = True

                        # Offload: only in planning mode when stdout was truncated
                        offload_prefix = ""
                        if (settings.deep_agent_context_compression
                                and planning_enabled
                                and session.last_stdout_was_truncated):
                            offload_path = f"/work/step_{exec_count}_stdout.txt"
                            ok = session.offload_last_stdout(offload_path)
                            if ok:
                                preview, line_count = session.get_last_stdout_preview(10)
                                offload_prefix = (
                                    f"输出过长（{line_count} 行），完整内容在 {offload_path}。\n"
                                    f"前 10 行预览：\n{preview}\n"
                                    f"如需完整数据，请在代码中读取该文件。\n\n"
                                )
                                trace_steps.append({
                                    "tool": "offload",
                                    "file": offload_path,
                                    "line_count": line_count,
                                    "timestamp": utc_now_iso(),
                                })
                                prev_offload_trace_idx = len(trace_steps) - 1
                                prev_offload_path = offload_path

                        # Dual-template observation = offload prefix + mode-specific suffix
                        content_preview = offload_prefix if offload_prefix else (
                            (stdout[:4000] if stdout else "(执行成功，无输出)") + "\n\n"
                        )
                        if planning_enabled:
                            observation = (
                                f"{content_preview}"
                                f"[系统] 第 {exec_count} 步执行成功。如任务尚未完成，请继续执行下一步。"
                                f"严禁编造数据，必须使用上述执行结果中的真实数据。"
                            )
                        else:
                            observation = (
                                f"{content_preview}"
                                f"[系统] 代码执行成功。请直接用文字回答用户问题，不要再写代码块。"
                                f"严禁编造数据，必须使用上述执行结果中的真实数据。"
                            )

                    messages.append({"role": "user", "content": observation})
                else:
                    # ── 3. No code block → final answer ──
                    if _has_unclosed_explicit_code_block(llm_response):
                        warnings.append("incomplete_code_block_retry")
                        messages.append({
                            "role": "user",
                            "content": (
                                "[系统] 你的代码块输出被截断了。请重新输出完整代码块，"
                                "必须同时包含开始和结束的 ``` 标记，不要只输出解释。"
                            ),
                        })
                        continue
                    output_text = llm_response
                    _emit_progress(
                        event_type="final_answer",
                        label="生成最终结果",
                        detail=llm_response[:200],
                        payload={"iteration": iteration},
                    )
                    _flush_pending_offload()
                    break

            # While normal exit (SAFETY_CAP) → fallback or fail
            _flush_pending_offload()
            if not output_text and last_success_output:
                output_text = last_success_output
                warnings.append("SAFETY_CAP reached, using last successful output")
            elif not output_text:
                raise DeepAgentError(
                    "Agent loop exhausted without producing output",
                    partial_trace=_build_partial_trace(),
                )

            # Collect output artifacts
            artifacts = session.collect_output_artifacts(str(output_dir))

        # Move artifacts to persistent storage before staged dir cleanup
        if artifacts:
            artifacts = _persist_artifacts(run_id, output_dir, artifacts)

    except DeepAgentError:
        raise
    except Exception as exc:
        logger.exception("Deep agent execution failed for run %s", run_id)
        # Flush any pending offload trace before packaging error
        _poidx = locals().get("prev_offload_trace_idx")
        _popath = locals().get("prev_offload_path", "")
        if _popath and _poidx is not None and _poidx < len(trace_steps):
            trace_steps[_poidx].setdefault("offload_referenced", False)
            trace_steps[_poidx].setdefault("offload_ref_and_exec_ok", False)
        raise DeepAgentError(
            f"sandbox execution failed: {exc}",
            partial_trace=_build_partial_trace(),
        ) from exc
    finally:
        # Always clean up staged dir (input files + any remaining temp output)
        cleanup_staged_dir(run_id)

    total_duration_ms = int((time.monotonic() - total_start) * 1000)

    # Classify final sandbox exit reason from last execute_command
    last_exit_code = trace_steps[-1].get("exit_code", 0) if trace_steps else 0
    sandbox_exit_reason = classify_exit(last_exit_code, last_stderr)

    trace = {
        "steps": trace_steps,
        "plan_count": plan_used,
        "exec_count": exec_count,
        "planning_enabled": planning_enabled,
        "total_llm_calls": llm_call_count,
        "total_duration_ms": total_duration_ms,
        "sandbox_start_ms": session.start_ms,
        "sandbox_exit_reason": sandbox_exit_reason,
        "sandbox_backend": session.backend_name,
    }

    return {
        "output": output_text,
        "artifacts": artifacts,
        "warnings": warnings,
        "trace": trace,
        "sandbox_session_id": sandbox_session_id,
    }


def _extract_code_block(text: str) -> Optional[tuple[str, str]]:
    """Extract code from markdown code blocks.

    Returns (code, language) or None.
    language: "python" | "javascript" | "bash"
    """
    import re
    # First try blocks with explicit language tag
    match = re.search(r"```(python|javascript|js|bash|sh)\s*\n(.*?)```", text, re.DOTALL)
    if match:
        lang = match.group(1)
        code = match.group(2).strip()
        if lang in ("js", "javascript"):
            lang = "javascript"
        elif lang in ("bash", "sh"):
            lang = "bash"
        return (code, lang)
    # No unlabeled fallback — only explicit language tags trigger execution.
    # Prevents formatted text (tables, ASCII art) from being mis-extracted as code.
    return None


def _has_unclosed_explicit_code_block(text: str) -> bool:
    """Detect truncated explicit code fences like ```python without a closing fence."""
    import re

    match = re.search(r"```(python|javascript|js|bash|sh)\s*\n", text, re.DOTALL)
    if not match:
        return False
    return "```" not in text[match.end():]


def _shell_quote(s: str) -> str:
    """Quote a string for shell execution."""
    import shlex
    return shlex.quote(s)
