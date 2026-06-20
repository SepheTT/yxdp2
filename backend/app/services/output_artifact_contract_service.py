from __future__ import annotations

from typing import Any


class OutputArtifactContractError(RuntimeError):
    """Raised when a run finishes without required output artifacts."""

    error_stage = "output_artifact_contract"


def _normalize_artifact_path(raw: Any) -> str:
    value = str(raw or "").strip().replace("\\", "/")
    while value.startswith("/"):
        value = value[1:]
    if value.startswith("output/"):
        value = value[len("output/"):]
    value = value.strip("/")
    if not value or value in {".", ".."} or ".." in value.split("/"):
        raise ValueError("artifact path must be a safe relative /output path")
    if len(value) > 240:
        raise ValueError("artifact path must be <= 240 characters")
    return value


def normalize_output_artifact_contract(raw: Any) -> dict[str, Any] | None:
    """Normalize the minimal runtime success contract for produced artifacts.

    This contract intentionally checks artifact presence only. It does not parse
    clinical content, validate JSON schema, or judge result quality.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("output_artifact_contract must be an object")
    schema_version = str(raw.get("schema_version") or "output_artifact_contract_v1").strip()
    if schema_version != "output_artifact_contract_v1":
        raise ValueError("output_artifact_contract.schema_version must be output_artifact_contract_v1")

    required_raw = raw.get("required_artifacts")
    if required_raw is None:
        required_raw = raw.get("required")
    if required_raw is None:
        return None
    if not isinstance(required_raw, list):
        raise ValueError("output_artifact_contract.required_artifacts must be an array")

    required: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in required_raw:
        path_raw = item.get("path") if isinstance(item, dict) else item
        path = _normalize_artifact_path(path_raw)
        if path in seen:
            continue
        seen.add(path)
        required.append({"path": path})

    if not required:
        return None
    return {"schema_version": schema_version, "required_artifacts": required}


def artifact_paths_from_run(artifacts: Any) -> set[str]:
    paths: set[str] = set()
    if not isinstance(artifacts, list):
        return paths
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            continue
        for key in ("name", "path"):
            value = artifact.get(key)
            if value is None:
                continue
            try:
                paths.add(_normalize_artifact_path(value))
            except ValueError:
                continue
    return paths


def missing_required_artifacts(contract: Any, artifacts: Any) -> list[str]:
    normalized = normalize_output_artifact_contract(contract)
    if not normalized:
        return []
    present = artifact_paths_from_run(artifacts)
    missing: list[str] = []
    for item in normalized.get("required_artifacts") or []:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "").strip()
        if path and path not in present:
            missing.append(path)
    return missing
