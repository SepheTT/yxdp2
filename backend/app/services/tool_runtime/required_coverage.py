from __future__ import annotations

import json
from pathlib import Path
from typing import Any

REQUIRED_CHECKS_SCHEMA_VERSION = "required_checks_v1"
REQUIRED_COVERAGE_SCHEMA_VERSION = "tool_runtime_required_coverage_v1"


def load_required_checks_from_bundle(bundle_root_path: str | None) -> dict[str, Any] | None:
    """Load the PPI-spike required-check config from a bundle snapshot."""

    if not bundle_root_path:
        return None
    path = Path(bundle_root_path) / "references" / "required_checks.json"
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    return normalize_required_checks_config(raw)


def normalize_required_checks_config(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("required_checks must be an object")
    config = raw.get("required_checks") if isinstance(raw.get("required_checks"), dict) else raw
    if not isinstance(config, dict):
        raise ValueError("required_checks must be an object")
    schema_version = str(config.get("schema_version") or "").strip()
    if schema_version != REQUIRED_CHECKS_SCHEMA_VERSION:
        raise ValueError(f"unsupported required_checks schema_version: {schema_version or '<missing>'}")
    mode = str(config.get("mode") or "observe").strip()
    if mode != "observe":
        raise ValueError("required_checks_v1 only supports mode=observe")
    checks = config.get("checks")
    if not isinstance(checks, list):
        raise ValueError("required_checks.checks must be a list")
    return {"schema_version": schema_version, "mode": mode, "checks": checks}


def evaluate_required_coverage(
    checks: dict[str, Any],
    coverage_events: list[dict[str, Any]],
    fixture_conditions: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate required work coverage without reading outputs or clinical input.

    `fixture_conditions` are opaque flags supplied by synthetic fixtures. This
    evaluator deliberately does not parse prescriptions, normalize outputs,
    findings, conclusions, or evidence semantics.
    """

    config = normalize_required_checks_config(checks)
    conditions = fixture_conditions if isinstance(fixture_conditions, dict) else {}
    events = [event for event in coverage_events if isinstance(event, dict)]
    passed: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for idx, check in enumerate(config["checks"]):
        if not isinstance(check, dict):
            raise ValueError(f"required_checks.checks[{idx}] must be an object")
        check_id = str(check.get("check_id") or "").strip()
        if not check_id:
            raise ValueError(f"required_checks.checks[{idx}].check_id is required")
        applies, skip_reason = _check_applies(check.get("when") or {"always": True}, conditions)
        if not applies:
            skipped.append({"check_id": check_id, "reason": skip_reason})
            continue
        expect = check.get("expect")
        if not isinstance(expect, dict):
            raise ValueError(f"required_checks.checks[{idx}].expect must be an object")
        count_at_least = _positive_int(expect.get("count_at_least"), default=1)
        match_count = sum(1 for event in events if _event_matches(expect, event))
        item = {
            "check_id": check_id,
            "title": str(check.get("title") or check_id),
            "matched_count": match_count,
            "count_at_least": count_at_least,
        }
        if match_count >= count_at_least:
            passed.append(item)
        else:
            item["on_missing"] = str(check.get("on_missing") or "warning")
            missing.append(item)

    status = "missing_present" if missing else "passed"
    return {
        "schema_version": REQUIRED_COVERAGE_SCHEMA_VERSION,
        "mode": config["mode"],
        "checked_count": len(passed) + len(missing),
        "passed_count": len(passed),
        "missing_count": len(missing),
        "skipped_count": len(skipped),
        "status": status,
        "passed": passed,
        "missing": missing,
        "skipped": skipped,
    }


def _check_applies(when: Any, fixture_conditions: dict[str, Any]) -> tuple[bool, str | None]:
    if not isinstance(when, dict):
        raise ValueError("required check when must be an object")
    if when.get("always") is True:
        return True, None
    condition_match = when.get("fixture_conditions")
    if isinstance(condition_match, dict):
        for key, expected in condition_match.items():
            if fixture_conditions.get(str(key)) != expected:
                return False, "fixture_condition_not_matched"
        return True, None
    raise ValueError("required check when must be always=true or fixture_conditions")


def _event_matches(expect: dict[str, Any], event: dict[str, Any]) -> bool:
    expected_event = str(expect.get("event") or "tool_call")
    if str(event.get("event") or "") != expected_event:
        return False
    expected_tool = expect.get("tool")
    if expected_tool is not None and str(event.get("tool") or "") != str(expected_tool):
        return False
    command_needles = _string_list(expect.get("command_contains"))
    if command_needles:
        command = ""
        args = event.get("args")
        if isinstance(args, dict):
            command = str(args.get("command") or "")
        if not all(needle in command for needle in command_needles):
            return False
    arg_needles = _string_list(expect.get("args_contains"))
    if arg_needles:
        args = event.get("args") if isinstance(event.get("args"), dict) else {}
        serialized = json.dumps(args, ensure_ascii=False, sort_keys=True)
        if not all(needle in serialized for needle in arg_needles):
            return False
    return True


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return value
    raise ValueError("matcher values must be strings or string lists")


def _positive_int(value: Any, *, default: int) -> int:
    if value is None:
        return default
    parsed = int(value)
    if parsed < 1:
        raise ValueError("count_at_least must be >= 1")
    return parsed
