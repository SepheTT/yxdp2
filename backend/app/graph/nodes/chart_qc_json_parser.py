from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any


_FENCE_RE = re.compile(r"```(?:json)?", re.IGNORECASE)


@dataclass(frozen=True)
class ChartQcJsonParseResult:
    ok: bool
    objects: list[Any] = field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    raw_digest: str = ""
    raw_preview: str = ""
    object_count: int = 0
    repair_actions: tuple[str, ...] = ()

    def diagnostic_detail(self) -> dict[str, Any]:
        detail: dict[str, Any] = {
            "raw_digest": self.raw_digest,
            "object_count": self.object_count,
            "repair_actions": list(self.repair_actions),
        }
        if self.error_code:
            detail["error_code"] = self.error_code
        if self.error_message:
            detail["error_message"] = self.error_message
        return detail


def parse_chart_qc_json_output(raw: str | None) -> ChartQcJsonParseResult:
    """Parse chart-QC model JSON with explicit, limited repair semantics.

    Allowed repairs:
    - strip markdown JSON fences
    - trim non-JSON prefix before the first JSON object/array
    - trim non-JSON suffix after the first complete JSON object/array

    Deliberately not allowed:
    - closing missing braces
    - inventing fields
    - silently accepting multiple top-level JSON objects
    """
    raw_text = "" if raw is None else str(raw)
    raw_digest = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()[:16]
    raw_preview = raw_text[:200]
    actions: list[str] = []

    text = raw_text.strip()
    if not text:
        return ChartQcJsonParseResult(
            ok=False,
            error_code="json_parse_failed",
            error_message="Expecting value: empty response",
            raw_digest=raw_digest,
            raw_preview=raw_preview,
        )

    stripped = _FENCE_RE.sub("", text).replace("```", "").strip()
    if stripped != text:
        actions.append("strip_fences")
        text = stripped

    first_json_pos = _first_json_pos(text)
    if first_json_pos is None:
        return ChartQcJsonParseResult(
            ok=False,
            error_code="json_parse_failed",
            error_message="Expecting value: no JSON object or array found",
            raw_digest=raw_digest,
            raw_preview=raw_preview,
            repair_actions=tuple(actions),
        )
    if first_json_pos > 0:
        text = text[first_json_pos:].lstrip()
        actions.append("trim_prefix")

    decoder = json.JSONDecoder()
    try:
        obj, end = decoder.raw_decode(text)
    except json.JSONDecodeError as exc:
        error_code = "json_parse_truncated" if _looks_truncated(exc, text) else "json_parse_failed"
        return ChartQcJsonParseResult(
            ok=False,
            error_code=error_code,
            error_message=exc.msg,
            raw_digest=raw_digest,
            raw_preview=raw_preview,
            repair_actions=tuple(actions),
        )

    remainder = text[end:].strip()
    if remainder:
        next_pos = _first_json_pos(remainder)
        if next_pos == 0:
            return ChartQcJsonParseResult(
                ok=False,
                error_code="unsupported_batched_response",
                error_message="Multiple top-level JSON values are not supported for chart-QC reasoning output",
                raw_digest=raw_digest,
                raw_preview=raw_preview,
                object_count=2,
                repair_actions=tuple(actions),
            )
        actions.append("trim_suffix")

    return ChartQcJsonParseResult(
        ok=True,
        objects=[obj],
        raw_digest=raw_digest,
        raw_preview=raw_preview,
        object_count=1,
        repair_actions=tuple(actions),
    )


def _first_json_pos(text: str) -> int | None:
    object_pos = text.find("{")
    if object_pos >= 0:
        return object_pos
    array_pos = text.find("[")
    if array_pos >= 0:
        return array_pos
    return None


def _looks_truncated(exc: json.JSONDecodeError, text: str) -> bool:
    if exc.msg == "Unterminated string starting at":
        return True
    if exc.pos >= max(0, len(text) - 2):
        return exc.msg in {
            "Expecting value",
            "Expecting property name enclosed in double quotes",
            "Expecting ',' delimiter",
            "Expecting ':' delimiter",
        }
    return False
