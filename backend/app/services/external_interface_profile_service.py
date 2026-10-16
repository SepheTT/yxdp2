from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.schemas.external_interface import EXTERNAL_INTERFACE_SCHEMA_VERSION, ExternalInterfaceV1




@dataclass(frozen=True)
class ExternalInterfaceProfile:
    profile_id: str
    label: str
    adapter_kind: str
    interface_payload: dict[str, Any]
    setup_requirements: tuple[str, ...] = ()

    def contract(self) -> ExternalInterfaceV1:
        return ExternalInterfaceV1.model_validate(self.interface_payload)

    def readiness_payload(self, *, materialization_status: str) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "label": self.label,
            "adapter_kind": self.adapter_kind,
            "materialization_status": materialization_status,
            "setup_requirements": list(self.setup_requirements),
        }


GENERAL_TEXT_JSON_PROFILE = ExternalInterfaceProfile(
    profile_id="general_task.text_json.v1",
    label="Text JSON API",
    adapter_kind="general_json_skill",
    interface_payload={
        "schema_version": EXTERNAL_INTERFACE_SCHEMA_VERSION,
        "accepts_text": True,
        "accepts_files": False,
        "files_required": False,
        "file_count": {"min": 0, "max": 0},
        "file_policy": {"allowed_content_types": [], "max_file_size_bytes": 50 * 1024 * 1024},
        "domain_shape": "general_task",
        "runtime_file_purpose": None,
        "result_shape": "general_result",
        "caller_supplied_fields": ["input.input_text"],
        "admin_fixed_fields": ["skill_id", "skill_version_id"],
    },
)

GENERAL_FILE_PDF_PROFILE = ExternalInterfaceProfile(
    profile_id="general_task.file_pdf.v1",
    label="File Task API",
    adapter_kind="general_file_skill",
    interface_payload={
        "schema_version": EXTERNAL_INTERFACE_SCHEMA_VERSION,
        "accepts_text": True,
        "accepts_files": True,
        "files_required": True,
        "file_count": {"min": 1, "max": 5},
        "file_policy": {
            "allowed_content_types": ["application/pdf"],
            "max_file_size_bytes": 50 * 1024 * 1024,
        },
        "domain_shape": "general_task",
        "runtime_file_purpose": "task_materials",
        "result_shape": "general_result",
        "caller_supplied_fields": ["input.input_text", "files"],
        "admin_fixed_fields": ["skill_id", "skill_version_id"],
    },
)





ENABLED_EXTERNAL_INTERFACE_PROFILES: tuple[ExternalInterfaceProfile, ...] = (
    GENERAL_TEXT_JSON_PROFILE,
    GENERAL_FILE_PDF_PROFILE,
)

_FUTURE_PROFILES_NOT_YET_ENABLED: tuple[dict[str, str | None], ...] = (
    {
        "profile_id": "medication_analysis.clinical_case.single_pdf.v1",
        "todo": "DB audit, projection review, and KB setup validation",
        "blocking_pr": None,
    },
)


def enabled_external_interface_profiles() -> tuple[ExternalInterfaceProfile, ...]:
    return ENABLED_EXTERNAL_INTERFACE_PROFILES


def match_external_interface_profile(row: dict[str, Any]) -> ExternalInterfaceProfile | None:
    """Return a certified profile candidate for a skill version row.

    The matcher uses only version/skill metadata loaded by the readiness resolver.
    It does not read launch contracts or mutate boundary metadata.
    """

    capability = _normalized(row.get("capability_type"))
    runtime_adapter = _normalized(row.get("runtime_adapter"))
    execution_profile = _normalized(row.get("execution_profile"))
    return None


def profile_by_id(profile_id: str) -> ExternalInterfaceProfile | None:
    normalized = str(profile_id or "").strip()
    for profile in ENABLED_EXTERNAL_INTERFACE_PROFILES:
        if profile.profile_id == normalized:
            return profile
    return None


def _normalized(value: Any) -> str:
    return str(value or "").strip().lower()
