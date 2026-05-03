"""Known fake sandbox markers that must not satisfy production readiness."""

from __future__ import annotations

FAKE_SANDBOX_SOURCES: set[str] = {
    "chart_studio_auto_pass",
    "create_bingli_zhikong_new2",
}

FAKE_SANDBOX_WARNINGS: set[str] = {
    "static_validation_only_not_real_case_smoke",
    "auto_sandbox_from_markdown_import",
}


def sandbox_response_is_fake(response: dict) -> bool:
    source = str(response.get("source") or "").strip()
    if source in FAKE_SANDBOX_SOURCES:
        return True
    warnings = response.get("warnings")
    if isinstance(warnings, list):
        if any(str(item).strip() in FAKE_SANDBOX_WARNINGS for item in warnings):
            return True
    return source == ""


__all__ = ["FAKE_SANDBOX_SOURCES", "FAKE_SANDBOX_WARNINGS", "sandbox_response_is_fake"]
