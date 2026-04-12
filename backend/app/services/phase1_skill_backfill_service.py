from __future__ import annotations

from typing import Any

from app.core.database import dumps_json, loads_json
from app.services.launch_contract_service import infer_launch_contract
from app.services.skill_service import (
    _normalize_capability_family,
    _normalize_domain_engine,
    _normalize_output_object_types,
    _normalize_runtime_adapter,
    _normalize_skill_kind,
)


def infer_skill_canonical_patch(
    skill: dict[str, Any],
    *,
    latest_version: dict[str, Any] | None = None,
) -> dict[str, Any]:
    runtime_mode = str((latest_version or {}).get("runtime_mode") or "default").strip() or "default"
    execution_profile = str(skill.get("execution_profile") or "").strip()
    capability_type = skill.get("capability_type")
    patch = {
        "skill_kind": _normalize_skill_kind(skill.get("skill_kind"), runtime_mode=runtime_mode),
        "domain_engine": _normalize_domain_engine(
            skill.get("domain_engine"),
            execution_profile=execution_profile,
        ),
        "capability_family": _normalize_capability_family(
            skill.get("capability_family"),
            capability_type=capability_type,
            execution_profile=execution_profile,
            runtime_mode=runtime_mode,
        ),
    }
    return patch


def infer_skill_version_canonical_patch(
    skill: dict[str, Any],
    version: dict[str, Any],
) -> dict[str, Any]:
    execution_profile = str(skill.get("execution_profile") or "").strip()
    runtime_mode = str(version.get("runtime_mode") or "default").strip() or "default"
    reasoning_schema = loads_json(version.get("reasoning_schema_json"), None)
    launch_contract = infer_launch_contract(
        skill=skill,
        version=version,
        reasoning_schema=reasoning_schema,
    )
    output_object_types = _normalize_output_object_types(
        loads_json(version.get("output_object_types_json"), None),
        execution_profile=execution_profile,
        runtime_mode=runtime_mode,
    )
    patch = {
        "runtime_adapter": _normalize_runtime_adapter(
            version.get("runtime_adapter"),
            execution_profile=execution_profile,
            runtime_mode=runtime_mode,
        ),
        "launch_contract_json": dumps_json(launch_contract) if launch_contract is not None else None,
        "output_object_types_json": dumps_json(output_object_types),
    }
    return patch
