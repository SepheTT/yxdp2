from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml


MAP_SCHEMA_VERSION = "publish-gate-readiness-map/v1"
_MAP_PATH = Path(__file__).with_name("publish_gate_readiness_map.yml")


@dataclass
class PublishGateError(ValueError):
    code: str
    params: dict[str, Any] = field(default_factory=dict)
    legacy_message: str | None = None

    def __post_init__(self) -> None:
        self.code = str(self.code or "").strip() or "publish_gate_error"
        self.params = {str(key): value for key, value in dict(self.params or {}).items()}
        ValueError.__init__(self, self.legacy())

    def legacy(self) -> str:
        if self.legacy_message:
            return self.legacy_message
        return self.code

    def __str__(self) -> str:
        return self.legacy()


def parse_legacy_publish_gate_error(raw: str) -> PublishGateError:
    text = str(raw or "").strip()
    return PublishGateError(text or "publish_gate_error", legacy_message=text or "publish_gate_error")


def normalize_publish_gate_exception(exc: BaseException) -> PublishGateError:
    if isinstance(exc, PublishGateError):
        return exc
    return parse_legacy_publish_gate_error(str(exc))


class _FormatParams(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _format(template: str, error: PublishGateError) -> str:
    values = _FormatParams(code=error.code, legacy_message=str(error), **error.params)
    return str(template or "").format_map(values)


@lru_cache(maxsize=1)
def load_readiness_map() -> dict[str, Any]:
    payload = yaml.safe_load(_MAP_PATH.read_text(encoding="utf-8")) or {}
    if not isinstance(payload, dict):
        raise ValueError(f"{_MAP_PATH} must contain a YAML mapping")
    if payload.get("schema_version") != MAP_SCHEMA_VERSION:
        raise ValueError(f"{_MAP_PATH} schema_version must be {MAP_SCHEMA_VERSION}")
    codes = payload.get("codes")
    if not isinstance(codes, dict):
        raise ValueError(f"{_MAP_PATH} codes must be a mapping")
    default = payload.get("default")
    if not isinstance(default, dict):
        raise ValueError(f"{_MAP_PATH} default must be a mapping")
    return payload


def readiness_for_publish_gate_error(exc: BaseException) -> dict[str, Any]:
    error = normalize_publish_gate_exception(exc)
    payload = load_readiness_map()
    default = dict(payload["default"])
    mapping = dict((payload["codes"] or {}).get(error.code) or {})
    effective = {**default, **mapping}
    return {
        "code": error.code,
        "params": dict(error.params),
        "legacy_message": str(error),
        "severity": effective.get("severity") or "error",
        "message_zh": _format(str(effective.get("message_zh") or ""), error),
        "fix_hint_zh": _format(str(effective.get("fix_hint_zh") or ""), error),
    }


def readiness_http_detail_for_publish_gate_error(exc: BaseException) -> dict[str, Any] | None:
    error = normalize_publish_gate_exception(exc)
    payload = load_readiness_map()
    known_codes = set((payload.get("codes") or {}).keys())
    if not isinstance(exc, PublishGateError) and error.code not in known_codes:
        return None
    readiness = readiness_for_publish_gate_error(error)
    return {
        "code": readiness["code"],
        "message": readiness["message_zh"],
        "publish_gate_readiness": readiness,
    }
