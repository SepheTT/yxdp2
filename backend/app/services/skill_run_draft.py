"""Transient "generating" text for one running Skill.

This is a display-only side channel: it never enters ``general_run_events``,
never becomes evidence, and is discarded when the run reaches a terminal state.
The authoritative answer remains the validated run result.

Redis is optional: every operation degrades to a silent no-op so a cache
problem can never affect execution.
"""
from __future__ import annotations

import threading
import time
from typing import Any

DRAFT_TTL_SECONDS = 600
MAX_DRAFT_CHARS = 4000
FLUSH_INTERVAL_SECONDS = 0.15

_TEXT_KEY = "yxdp2:skill-run:draft:text:{run_id}"
_ROUND_KEY = "yxdp2:skill-run:draft:round:{run_id}"

_lock = threading.Lock()
_pending: dict[str, str] = {}
_last_flush: dict[str, float] = {}
_client: Any | None = None


def _redis() -> Any:
    global _client
    if _client is not None:
        return _client
    import redis

    from app.core.config import get_settings

    _client = redis.Redis.from_url(
        get_settings().redis_url,
        decode_responses=True,
        socket_connect_timeout=0.8,
        socket_timeout=0.8,
    )
    return _client


def _text_key(run_id: str) -> str:
    return _TEXT_KEY.format(run_id=run_id)


def _round_key(run_id: str) -> str:
    return _ROUND_KEY.format(run_id=run_id)


def begin(run_id: str) -> int:
    """Start a new draft round. The UI replaces older rounds instead of appending."""
    round_no = 0
    try:
        client = _redis()
        round_no = int(client.incr(_round_key(run_id)) or 1)
        client.expire(_round_key(run_id), DRAFT_TTL_SECONDS)
        client.delete(_text_key(run_id))
    except Exception:  # noqa: BLE001 - draft is best effort
        pass
    with _lock:
        _pending.pop(run_id, None)
    return round_no


def append(run_id: str, text: str) -> None:
    if not text:
        return
    chunk = ""
    with _lock:
        _pending[run_id] = _pending.get(run_id, "") + text
        now = time.monotonic()
        if now - _last_flush.get(run_id, 0.0) < FLUSH_INTERVAL_SECONDS:
            return
        chunk = _pending.pop(run_id, "")
        _last_flush[run_id] = now
    _write(run_id, chunk)


def end(run_id: str) -> None:
    chunk = ""
    with _lock:
        chunk = _pending.pop(run_id, "")
        _last_flush.pop(run_id, None)
    if chunk:
        _write(run_id, chunk)


def read(run_id: str) -> dict[str, Any] | None:
    try:
        client = _redis()
        text = client.get(_text_key(run_id))
        if not text:
            return None
        round_no = int(client.get(_round_key(run_id)) or 0)
        return {"text": str(text), "round": round_no}
    except Exception:  # noqa: BLE001
        return None


def clear(run_id: str) -> None:
    with _lock:
        _pending.pop(run_id, None)
        _last_flush.pop(run_id, None)
    try:
        client = _redis()
        client.delete(_text_key(run_id), _round_key(run_id))
    except Exception:  # noqa: BLE001
        pass


def _write(run_id: str, chunk: str) -> None:
    if not chunk:
        return
    try:
        client = _redis()
        key = _text_key(run_id)
        client.append(key, chunk)
        client.expire(key, DRAFT_TTL_SECONDS)
        length = int(client.strlen(key) or 0)
        if length > MAX_DRAFT_CHARS:
            tail = client.getrange(key, length - MAX_DRAFT_CHARS, -1)
            client.set(key, tail, ex=DRAFT_TTL_SECONDS)
    except Exception:  # noqa: BLE001 - never let display state fail the run
        pass


# ── Hospital opt-in ──────────────────────────────────────────────────────
# Only runs launched by hospital pages carry this option; every other run
# keeps the unchanged mainline model call and never touches this channel.
LIVE_OPTION = "hospital_live_view"


def enabled_for_run(run_id: str) -> bool:
    """Read on a short connection of its own, so the run's host transaction and
    its query sequence are untouched; any failure means "not enabled"."""
    if not run_id:
        return False
    try:
        from app.core.database import fetch_one, get_conn, loads_json

        with get_conn() as conn:
            row = fetch_one(conn, "SELECT options_json FROM general_runs WHERE run_id = %s", (run_id,))
    except Exception:  # noqa: BLE001 - display state never affects the run
        return False
    options = loads_json((row or {}).get("options_json"), {}) or {}
    return isinstance(options, dict) and options.get(LIVE_OPTION) is True


def visible_text(raw: str) -> str:
    """Only what the user may see: reasoning blocks and tool-call tokens removed
    with the same sanitizer the final answer uses; a half-received tag is held back."""
    from app.llm.output_sanitizer import sanitize_llm_text

    text = sanitize_llm_text(raw, strip_think=True)
    cut = text.rfind("<")
    if cut >= 0 and ">" not in text[cut:]:
        text = text[:cut]
    # Structured rounds (record writing, per-item checks) answer in JSON that the
    # host turns into the report afterwards; that is not prose a reader can follow,
    # so nothing is shown until the checked report is replayed.
    if text.lstrip().startswith(_STRUCTURED_PREFIXES):
        return ""
    return text[-MAX_DRAFT_CHARS:]


_STRUCTURED_PREFIXES = ("{", "[", "```")


class VisibleDraft:
    """Accumulates one round's raw deltas and publishes only the visible text."""

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.raw = ""
        self._last = 0.0

    def feed(self, delta: str) -> None:
        self.raw += delta or ""
        now = time.monotonic()
        if now - self._last >= FLUSH_INTERVAL_SECONDS:
            self._last = now
            _set(self.run_id, visible_text(self.raw))

    def close(self) -> None:
        _set(self.run_id, visible_text(self.raw))


def _set(run_id: str, text: str) -> None:
    try:
        client = _redis()
        client.set(_text_key(run_id), text, ex=DRAFT_TTL_SECONDS)
    except Exception:  # noqa: BLE001
        pass

