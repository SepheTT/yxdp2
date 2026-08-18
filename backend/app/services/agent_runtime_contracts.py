"""Language-neutral Agent Runtime contract validation and canonical hashing."""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
import uuid
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
import rfc8785

CONTRACT_ROOT = Path(__file__).resolve().parents[1] / "contracts" / "agent-runtime" / "v1"


class AgentRuntimeContractError(ValueError):
    pass


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _validators() -> dict[str, Draft202012Validator]:
    schemas: dict[str, dict[str, Any]] = {}
    resources: list[tuple[str, Resource[Any]]] = []
    for path in sorted(CONTRACT_ROOT.glob("*.schema.json")):
        schema = _read_json(path)
        if not isinstance(schema, dict) or not isinstance(schema.get("$id"), str):
            raise AgentRuntimeContractError(f"agent_runtime_schema_invalid:{path.name}")
        Draft202012Validator.check_schema(schema)
        schemas[path.name] = schema
        resources.append((schema["$id"], Resource.from_contents(schema)))
    registry = Registry().with_resources(resources)
    return {
        name: Draft202012Validator(schema, registry=registry)
        for name, schema in schemas.items()
    }


def validate_contract(schema_name: str, value: Any) -> None:
    validator = _validators().get(schema_name)
    if validator is None:
        raise AgentRuntimeContractError(f"agent_runtime_schema_unknown:{schema_name}")
    errors = sorted(validator.iter_errors(value), key=lambda item: list(item.absolute_path))
    if errors:
        first = errors[0]
        path = "/" + "/".join(str(part) for part in first.absolute_path)
        raise AgentRuntimeContractError(f"agent_runtime_contract_invalid:{schema_name}:{path}:{first.message}")


def canonical_bytes(value: Any) -> bytes:
    return rfc8785.dumps(value)


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


@lru_cache(maxsize=1)
def _hash_manifest() -> dict[str, Any]:
    manifest = _read_json(CONTRACT_ROOT / "hash-preimages.json")
    if not isinstance(manifest, dict) or manifest.get("schema_version") != "agent-runtime.v1":
        raise AgentRuntimeContractError("agent_runtime_hash_manifest_invalid")
    return manifest


def project_hash_preimage(domain: str, value: Any) -> Any:
    definition = (_hash_manifest().get("domains") or {}).get(domain)
    if not isinstance(definition, dict) or not isinstance(definition.get("projection"), dict):
        raise AgentRuntimeContractError(f"agent_runtime_hash_domain_unknown:{domain}")
    projection = definition["projection"]
    if projection.get("kind") == "exact_object":
        keys = projection.get("keys")
        if not isinstance(value, dict) or not isinstance(keys, list) or sorted(value) != sorted(keys):
            raise AgentRuntimeContractError("agent_runtime_hash_exact_object_fields_invalid")
        return {key: value[key] for key in keys}
    if projection.get("kind") == "omit_keys":
        keys = projection.get("keys")
        if not isinstance(value, dict) or not isinstance(keys, list) or any(key not in value for key in keys):
            raise AgentRuntimeContractError("agent_runtime_hash_omit_object_invalid")
        return {key: item for key, item in value.items() if key not in keys}
    if projection.get("kind") == "json_pointer":
        pointer = projection.get("pointer")
        if not isinstance(value, dict) or not isinstance(pointer, str) or not pointer.startswith("/"):
            raise AgentRuntimeContractError("agent_runtime_hash_pointer_invalid")
        current: Any = value
        for raw in pointer[1:].split("/"):
            key = raw.replace("~1", "/").replace("~0", "~")
            if not isinstance(current, dict) or key not in current:
                raise AgentRuntimeContractError("agent_runtime_hash_pointer_missing")
            current = current[key]
        return current
    raise AgentRuntimeContractError("agent_runtime_hash_projection_invalid")


def canonical_domain_hash(domain: str, value: Any) -> str:
    return canonical_sha256(project_hash_preimage(domain, value))


@lru_cache(maxsize=1)
def resume_namespace() -> uuid.UUID:
    constants = _read_json(CONTRACT_ROOT / "runtime-constants.json")
    return uuid.UUID(str(constants["AGENT_RUNTIME_RESUME_NAMESPACE"]))


def resume_request_id(run_id: str, attempt_id: str, parent_grant_id: str) -> str:
    return str(uuid.uuid5(resume_namespace(), f"{run_id}:{attempt_id}:{parent_grant_id}"))


@lru_cache(maxsize=1)
def synthetic_model_ids_by_runtime_profile() -> dict[str, str]:
    constants = _read_json(CONTRACT_ROOT / "runtime-constants.json")
    values = constants.get("AGENT_RUNTIME_SYNTHETIC_MODEL_IDS_BY_RUNTIME_PROFILE")
    expected = {
        "effect_probe_v1": "general_capability_authoring_v1",
        "authoring_revision_v1": "general_capability_authoring_v1",
        "default_agent_v1": "default_agent_turn_v1",
    }
    if values != expected:
        raise AgentRuntimeContractError("agent_runtime_synthetic_model_map_invalid")
    return dict(expected)


def synthetic_model_id_for_runtime_profile(runtime_profile: str) -> str:
    try:
        return synthetic_model_ids_by_runtime_profile()[runtime_profile]
    except KeyError as exc:
        raise AgentRuntimeContractError("agent_runtime_profile_invalid") from exc


@lru_cache(maxsize=1)
def default_agent_system_prompt() -> str:
    path = CONTRACT_ROOT / "default-agent-assets" / "system-prompt.md"
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise AgentRuntimeContractError("agent_default_system_prompt_missing") from exc
    constants = _read_json(CONTRACT_ROOT / "runtime-constants.json")
    expected = str(constants.get("DEFAULT_AGENT_SYSTEM_PROMPT_SHA256") or "")
    actual = hashlib.sha256(content).hexdigest()
    if len(expected) != 64 or actual != expected:
        raise AgentRuntimeContractError("agent_default_system_prompt_hash_mismatch")
    return content.decode("utf-8")


def default_agent_system_prompt_sha256() -> str:
    # Force the content check before exposing the shared fingerprint.
    default_agent_system_prompt()
    constants = _read_json(CONTRACT_ROOT / "runtime-constants.json")
    return str(constants["DEFAULT_AGENT_SYSTEM_PROMPT_SHA256"])
