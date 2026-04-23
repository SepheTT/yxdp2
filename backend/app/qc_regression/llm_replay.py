from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


class ReplayMissError(RuntimeError):
    """Raised when replay mode cannot find a matching recorded trace."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_trace_root(trace_dir: str, *, repo_root: Path) -> Path:
    root = Path(str(trace_dir or "").strip() or "storage/llm_traces/")
    if not root.is_absolute():
        root = repo_root / root
    return root.resolve(strict=False)


def _normalize_messages(messages: list[dict[str, str]]) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for message in messages:
        normalized.append(
            {
                "role": str((message or {}).get("role") or "").strip(),
                "content": str((message or {}).get("content") or ""),
            }
        )
    return normalized


def build_llm_trace_fingerprint(
    messages: list[dict[str, str]],
    *,
    model: str,
    temperature: float | None,
    max_tokens: int | None,
) -> str:
    payload = {
        "model": str(model or "").strip(),
        "temperature": temperature,
        "max_tokens": max_tokens,
        "messages": _normalize_messages(messages),
    }
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class TraceStore:
    root: Path

    def _trace_path(self, fingerprint: str) -> Path:
        return self.root / fingerprint[:2] / f"{fingerprint}.json"

    def write_trace(self, record: dict[str, Any]) -> Path:
        fingerprint = str(record.get("fingerprint") or "").strip()
        if not fingerprint:
            raise ValueError("trace record missing fingerprint")
        path = self._trace_path(fingerprint)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        return path

    def read_trace(self, fingerprint: str) -> dict[str, Any]:
        path = self._trace_path(fingerprint)
        if not path.exists():
            raise ReplayMissError(f"llm trace not found for fingerprint={fingerprint}")
        return json.loads(path.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class ReplayLLMAdapter:
    trace_store: TraceStore
    mode: str

    @classmethod
    def from_settings(cls, settings: Any) -> "ReplayLLMAdapter":
        repo_root = Path(getattr(settings, "repo_root", Path.cwd()))
        root = _normalize_trace_root(getattr(settings, "qc_llm_trace_dir", ""), repo_root=repo_root)
        mode = str(getattr(settings, "qc_llm_mode", "live") or "live").strip().lower()
        return cls(trace_store=TraceStore(root=root), mode=mode)

    def build_record(
        self,
        *,
        messages: list[dict[str, str]],
        model: str,
        temperature: float | None,
        max_tokens: int | None,
        response_text: str,
    ) -> dict[str, Any]:
        fingerprint = build_llm_trace_fingerprint(
            messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        return {
            "schema_version": "v1",
            "recorded_at": _utc_now_iso(),
            "mode": self.mode,
            "fingerprint": fingerprint,
            "request": {
                "model": model,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "messages": _normalize_messages(messages),
            },
            "response": {
                "text": str(response_text or ""),
            },
        }

    def record_response(
        self,
        *,
        messages: list[dict[str, str]],
        model: str,
        temperature: float | None,
        max_tokens: int | None,
        response_text: str,
    ) -> Path:
        record = self.build_record(
            messages=messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            response_text=response_text,
        )
        return self.trace_store.write_trace(record)

    def replay_response(
        self,
        *,
        messages: list[dict[str, str]],
        model: str,
        temperature: float | None,
        max_tokens: int | None,
    ) -> str:
        fingerprint = build_llm_trace_fingerprint(
            messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        record = self.trace_store.read_trace(fingerprint)
        return str(((record or {}).get("response") or {}).get("text") or "")

    def call(
        self,
        *,
        messages: list[dict[str, str]],
        model: str,
        temperature: float | None,
        max_tokens: int | None,
        live_callable: Callable[[], str],
    ) -> str:
        if self.mode == "replay":
            return self.replay_response(
                messages=messages,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
            )

        response_text = live_callable()
        if self.mode == "record":
            self.record_response(
                messages=messages,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                response_text=response_text,
            )
        return response_text
