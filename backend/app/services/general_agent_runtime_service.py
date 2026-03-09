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

def _to_host_path(container_path: str) -> str:
    """Translate container-internal path to host path for Docker volume mounts.

    When the backend runs inside a Docker container, paths like
    /data/storage/sandbox_staged/... are valid inside the container but not on
    the Docker host.  SANDBOX_HOST_STORAGE_ROOT provides the host-side prefix
    so that `docker run -v` resolves correctly.

    No-op when SANDBOX_HOST_STORAGE_ROOT is empty (native deployment).
    """
    settings = get_settings()
    host_root = settings.sandbox_host_storage_root
    if not host_root:
        return container_path
    storage_root = str(settings.storage_root)
    if container_path.startswith(storage_root):
        return host_root.rstrip("/") + "/" + container_path[len(storage_root):].lstrip("/")
    return container_path


# ─── Host staging ────────────────────────────────────────────────────

def _get_staged_dir() -> Path:
    settings = get_settings()
    return Path(settings.sandbox_staged_dir)


def _stage_file_list(staged_dir: Path, files: list[dict]) -> None:
    """Copy a list of file dicts into staged_dir with dedup and path-traversal protection."""
    for bf in files:
        src = Path(bf["stored_path"])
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
            logger.warning("File not found on disk: %s", bf["stored_path"])


def stage_input_files(run_id: str, bound_files: list[dict], *, runtime_files: list[dict] | None = None) -> Path:
    """Copy bound files and runtime-uploaded files to a host temp dir for Docker bind mount.

    Returns the host directory path (to mount as /input:ro).
    """
    staged_dir = _get_staged_dir() / run_id / "input"
    staged_dir.mkdir(parents=True, exist_ok=True)

    _stage_file_list(staged_dir, bound_files)
    if runtime_files:
        _stage_file_list(staged_dir, runtime_files)

    return staged_dir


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
    trace_steps: list[dict] = []
    warnings: list[str] = []
    artifacts: list[dict] = []
    output_text = ""
    total_start = time.monotonic()

    try:
        from app.services.sandbox_backend_adapter import DockerSandboxSession

        # Mount bundle directory if available
        skill_dir = version_meta.get("bundle_root_path") if version_meta else None
        # DinD path mapping: translate container paths to host paths for volume mounts
        host_input_dir = _to_host_path(str(input_dir))
        if skill_dir:
            skill_dir = _to_host_path(skill_dir)

        with DockerSandboxSession(
            image=image,
            input_dir=host_input_dir,
            skill_dir=skill_dir,
            timeout=timeout,
            network_disabled=True,
        ) as session:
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
            # (determined by compatibility scanner detecting JS files in the bundle)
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

            instructions = (
                f"{system_prompt}\n\n"
                f"## 可用文件\n{file_listing}\n\n"
                f"## 沙箱环境\n"
                f"{runtime_line}"
                f"- Python 包：duckdb、openpyxl、pandas + numpy\n"
                f"{lang_line}"
                f"{cjs_line}"
                f"- /input — 绑定文件（只读）\n"
                f"{skill_section}"
                f"- /work — 工作目录\n"
                f"- /output — 结果文件写到此处\n"
                f"- 不能联网，不能额外安装包\n"
                f"- 最多 {max_steps} 步\n"
            )

            # Simple agent loop: LLM decides actions, sandbox executes
            from app.services.general_task_service import call_llm_raw

            llm_call_count = 0

            for step_idx in range(max_steps):
                step_start = time.monotonic()

                # Call LLM for next action
                llm_kwargs = {"max_tokens": 8000}  # default for deep_agent
                if llm_config:
                    llm_kwargs = {
                        "model": llm_config.get("model", "") or "",
                        "temperature": llm_config.get("temperature"),
                        "max_tokens": llm_config.get("max_tokens") or 8000,
                    }

                if step_idx == 0:
                    llm_system = instructions
                    llm_user = user_input
                else:
                    llm_system = instructions  # preserve full instructions
                    llm_user = (
                        f"用户原始请求: {user_input}\n\n"
                        f"上一步执行结果:\n{output_text[-12000:]}\n\n"
                        f"请基于以上真实执行结果继续。如果任务已完成，直接输出最终结果。"
                        f"严禁编造数据，必须使用上述执行结果中的真实数据。"
                    )

                llm_response = call_llm_raw(llm_system, llm_user, **llm_kwargs)
                llm_call_count += 1

                # Check if LLM wants to execute code
                extracted = _extract_code_block(llm_response)
                if extracted:
                    code_block, lang = extracted
                    if not agent_policy.get("allow_code_execution", True):
                        warnings.append(f"Step {step_idx + 1}: code execution disabled by policy")
                        output_text = llm_response
                        break

                    # Build command based on language
                    if lang == "javascript":
                        cmd = f"cd /work && node --input-type=module -e {_shell_quote(code_block)}"
                    elif lang == "bash":
                        cmd = f"cd /work && bash -c {_shell_quote(code_block)}"
                    else:
                        cmd = f"cd /work && python3 -c {_shell_quote(code_block)}"

                    # Execute in sandbox
                    cmd_summary = code_block[:100]
                    exit_code, stdout, stderr = session.execute_command(cmd, timeout=30)
                    duration_ms = int((time.monotonic() - step_start) * 1000)

                    trace_steps.append({
                        "step": step_idx + 1,
                        "tool": "execute",
                        "command_summary": cmd_summary,
                        "exit_code": exit_code,
                        "duration_ms": duration_ms,
                        "timestamp": utc_now_iso(),
                    })

                    if exit_code != 0:
                        warnings.append(f"Step {step_idx + 1}: command failed (exit={exit_code})")
                        output_text += f"\n[Step {step_idx + 1} error: {stderr[:500]}]"
                    else:
                        output_text = stdout[:32000] if stdout else llm_response
                else:
                    # No code block - LLM is providing final answer
                    output_text = llm_response
                    break

            # Collect output artifacts
            artifacts = session.collect_output_artifacts(str(output_dir))

        # Move artifacts to persistent storage before staged dir cleanup
        if artifacts:
            artifacts = _persist_artifacts(run_id, output_dir, artifacts)

    except Exception as exc:
        logger.exception("Deep agent execution failed for run %s", run_id)
        raise RuntimeError(f"sandbox execution failed: {exc}") from exc
    finally:
        # Always clean up staged dir (input files + any remaining temp output)
        cleanup_staged_dir(run_id)

    total_duration_ms = int((time.monotonic() - total_start) * 1000)

    trace = {
        "steps": trace_steps,
        "total_llm_calls": llm_call_count,
        "total_duration_ms": total_duration_ms,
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
    # Unlabeled fallback → python (backward compat)
    match = re.search(r"```\s*\n(.*?)```", text, re.DOTALL)
    if match:
        return (match.group(1).strip(), "python")
    return None


def _shell_quote(s: str) -> str:
    """Quote a string for shell execution."""
    import shlex
    return shlex.quote(s)
