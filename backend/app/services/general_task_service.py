"""General Engine task service — independent execution path for general_flexible skills.

Completely isolated from the medical review pipeline. Writes to `general_runs` table only.
"""
from __future__ import annotations

import logging
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

import httpx

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_one, get_conn, utc_now_iso

logger = logging.getLogger(__name__)

# Module-level singleton executor (max_workers=4 for single-tenant)
_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="general-task")


# ─── Public API ──────────────────────────────────────────────────────


def create_general_task(conn: Any, payload: dict) -> dict:
    """Validate, persist queued run, and submit background execution.

    Validation chain (5 gates):
    1. skill exists
    2. execution_profile == "general_flexible"
    3. skill is published
    4. skill is installed (user_id='system', status='active')
    5. has a published skill_version
    """
    skill_id = payload.get("skill_id")
    skill_match_method = "explicit"

    if not skill_id:
        skill_id, skill_match_method = _resolve_general_skill(conn)
        if not skill_id:
            raise ValueError("NO_MATCHING_SKILL")

    # Gate 1: skill exists
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise ValueError(f"skill not found: {skill_id}")

    # Gate 2: execution_profile
    if skill.get("execution_profile") != "general_flexible":
        raise ValueError("skill is not a general_flexible skill")

    # Gate 3: published
    if skill.get("status") != "published":
        raise ValueError("skill is not published")

    # Gate 4: installed
    install = fetch_one(
        conn,
        "SELECT install_id FROM skill_installs WHERE installed_skill_id = %s AND user_id = 'system' AND status = 'active'",
        (skill_id,),
    )
    if not install:
        raise ValueError("skill not installed")

    # Gate 5: has published version
    version = fetch_one(
        conn,
        "SELECT * FROM skill_versions WHERE skill_id = %s AND is_published = 1 ORDER BY created_at DESC, skill_version_id DESC LIMIT 1",
        (skill_id,),
    )
    if not version:
        raise ValueError("skill has no published version")

    # Persist queued run
    now = utc_now_iso()
    run_id = str(uuid.uuid4())

    skill_snapshot = {
        "skill_id": skill_id,
        "skill_name": skill.get("skill_name"),
        "skill_version_id": version.get("skill_version_id"),
        "clinical_intent": version.get("clinical_intent"),
    }

    execute(
        conn,
        """INSERT INTO general_runs
           (run_id, skill_id, skill_version_id, user_id, engine_profile,
            input_text, input_files_json, options_json,
            skill_snapshot_json, status, created_at)
           VALUES (%s, %s, %s, 'system', 'general_flexible',
                   %s, %s, %s, %s, 'queued', %s)""",
        (
            run_id,
            skill_id,
            version.get("skill_version_id"),
            payload.get("input_text", ""),
            dumps_json(payload.get("input_files", [])),
            dumps_json(payload.get("options", {})),
            dumps_json(skill_snapshot),
            now,
        ),
    )

    # Critical: commit before submitting to thread pool (transaction visibility)
    conn.commit()

    # Submit background execution with failure fallback
    try:
        _EXECUTOR.submit(_run_task, run_id, payload, version)
    except Exception:
        logger.exception("Failed to submit general task %s to executor", run_id)
        try:
            execute(
                conn,
                "UPDATE general_runs SET status = 'failed', error_text = %s WHERE run_id = %s",
                ("executor submit failed", run_id),
            )
            conn.commit()
        except Exception:
            logger.exception("Failed to mark run %s as failed after submit error", run_id)

    return {
        "run_id": run_id,
        "status": "queued",
        "engine_profile": "general_flexible",
    }


def get_general_task(conn: Any, run_id: str) -> Optional[dict]:
    """Retrieve a general task run by run_id."""
    row = fetch_one(conn, "SELECT * FROM general_runs WHERE run_id = %s", (run_id,))
    if not row:
        return None
    return {
        "run_id": row["run_id"],
        "skill_id": row["skill_id"],
        "status": row["status"],
        "engine_profile": row.get("engine_profile", "general_flexible"),
        "output": row.get("output"),
        "error": row.get("error_text"),
        "started_at": row.get("started_at"),
        "ended_at": row.get("ended_at"),
        "duration_ms": row.get("duration_ms"),
        "created_at": row["created_at"],
    }


def _resolve_general_skill(conn: Any) -> tuple[Optional[str], str]:
    """Auto-match: find a general_flexible + published + installed skill.

    Single match: return directly. Multiple: pick most recently updated.
    Returns (skill_id, "auto") or (None, "auto").
    """
    rows = fetch_one(
        conn,
        """SELECT s.skill_id FROM skills s
           JOIN skill_installs si ON si.installed_skill_id = s.skill_id
           WHERE s.execution_profile = 'general_flexible'
             AND s.status = 'published'
             AND si.user_id = 'system' AND si.status = 'active'
           ORDER BY s.updated_at DESC, s.skill_id DESC
           LIMIT 1""",
        (),
    )
    if rows:
        return rows["skill_id"], "auto"
    return None, "auto"


# ─── Background execution ───────────────────────────────────────────


def _run_task(run_id: str, payload: dict, version: dict) -> None:
    """Execute a general task in a background thread with an independent DB connection."""
    try:
        with get_conn() as conn:
            now = utc_now_iso()
            execute(
                conn,
                "UPDATE general_runs SET status = 'running', started_at = %s WHERE run_id = %s",
                (now, run_id),
            )
            conn.commit()

            system_prompt = _build_system_prompt(version)
            user_message = payload.get("input_text", "")

            start_ts = time.monotonic()
            output = _call_llm_raw(system_prompt, user_message)
            duration_ms = int((time.monotonic() - start_ts) * 1000)

            ended_at = utc_now_iso()
            execute(
                conn,
                "UPDATE general_runs SET status = 'success', output = %s, ended_at = %s, duration_ms = %s WHERE run_id = %s",
                (output, ended_at, duration_ms, run_id),
            )
            conn.commit()
    except Exception as exc:
        logger.exception("General task %s failed", run_id)
        try:
            with get_conn() as err_conn:
                execute(
                    err_conn,
                    "UPDATE general_runs SET status = 'failed', error_text = %s, ended_at = %s WHERE run_id = %s",
                    (str(exc)[:500], utc_now_iso(), run_id),
                )
                err_conn.commit()
        except Exception:
            logger.exception("Failed to mark general task %s as failed in DB", run_id)


# ─── System prompt construction ──────────────────────────────────────


def _build_system_prompt(version: dict) -> str:
    """Build system prompt from skill version metadata.

    Priority: skill_md_path file → clinical_intent → fallback.
    """
    # Try reading SKILL.md file
    md_path_str = version.get("skill_md_path")
    if md_path_str:
        content = _read_skill_md_safe(md_path_str)
        if content:
            return content

    # Fallback to clinical_intent
    clinical_intent = version.get("clinical_intent")
    if clinical_intent and clinical_intent.strip():
        return clinical_intent.strip()

    # Final fallback
    return "You are a helpful assistant."


def _read_skill_md_safe(md_path_str: str) -> Optional[str]:
    """Read skill markdown file with path traversal protection."""
    settings = get_settings()
    storage_root = settings.storage_root.resolve()

    try:
        md_path = Path(md_path_str)
        if not md_path.is_absolute():
            md_path = storage_root / md_path
        resolved = md_path.resolve()

        if not resolved.is_relative_to(storage_root):
            logger.warning("skill_md_path traversal blocked: %s", md_path_str)
            return None

        if resolved.is_file():
            return resolved.read_text(encoding="utf-8").strip() or None
    except Exception:
        logger.warning("Failed to read skill_md_path: %s", md_path_str, exc_info=True)

    return None


# ─── LLM raw call ───────────────────────────────────────────────────


def _call_llm_raw(system_prompt: str, user_message: str) -> str:
    """Call LLM and return raw text output (no structured/JSON parsing).

    Mock condition aligned with LLMClient (client.py:L101-104):
    not llm_enabled or llm_mock_mode or not llm_api_key
    """
    settings = get_settings()

    if not settings.llm_enabled or settings.llm_mock_mode or not settings.llm_api_key:
        return f"[mock] General task response for: {user_message[:100]}"

    url = _normalize_chat_url(settings.llm_api_base)

    payload: dict[str, Any] = {
        "model": settings.llm_model_name,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        "temperature": settings.llm_temperature,
        "top_p": settings.llm_top_p,
        "max_tokens": settings.llm_max_tokens,
        # Keep raw-call behavior aligned with global LLM settings.
        "enable_thinking": bool(getattr(settings, "llm_enable_thinking", False)),
    }
    if settings.llm_reasoning_split:
        payload["extra_body"] = {"reasoning_split": True}

    attempts = max(1, settings.llm_retry_attempts + 1)
    resp: Optional[httpx.Response] = None
    last_error: Optional[Exception] = None

    with httpx.Client(timeout=httpx.Timeout(settings.llm_timeout_seconds, connect=10.0)) as client:
        for attempt in range(attempts):
            try:
                resp = client.post(
                    url,
                    headers={"Authorization": f"Bearer {settings.llm_api_key}"},
                    json=payload,
                )
                resp.raise_for_status()
                last_error = None
                break
            except (httpx.TimeoutException, httpx.ConnectError) as exc:
                last_error = exc
                if attempt >= attempts - 1:
                    break
                backoff = max(0.2, settings.llm_retry_backoff_seconds) * float(attempt + 1)
                time.sleep(min(backoff, 4.0))
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code >= 500:
                    last_error = exc
                    if attempt >= attempts - 1:
                        break
                    backoff = max(0.2, settings.llm_retry_backoff_seconds) * float(attempt + 1)
                    time.sleep(min(backoff, 4.0))
                else:
                    raise

    if last_error is not None or resp is None:
        raise last_error if last_error is not None else RuntimeError("LLM request failed without response")

    data = resp.json()
    text = data["choices"][0]["message"]["content"] or ""

    # Strip <think> blocks if present (reasoning models)
    if settings.llm_reasoning_split:
        text = _strip_think(text)

    return text.strip()


def _normalize_chat_url(base: str) -> str:
    """Normalize LLM API base URL to chat completions endpoint."""
    normalized = base.rstrip("/")
    if normalized.endswith("/chat/completions"):
        return normalized
    if normalized.endswith("/v1"):
        return f"{normalized}/chat/completions"
    return f"{normalized}/v1/chat/completions"


def _strip_think(text: str) -> str:
    """Remove <think>...</think> blocks from reasoning model output."""
    return re.sub(r"<think>[\s\S]*?</think>", "", text).strip()
