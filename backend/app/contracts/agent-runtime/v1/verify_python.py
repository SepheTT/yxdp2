#!/usr/bin/env python3
"""Verify the Agent Runtime V1 corpus with the locked Python libraries."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
from pathlib import Path
import uuid

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
import rfc8785


CONTRACT_ROOT = Path(__file__).resolve().parent
SCHEMA_FILES = (
    "authoring-candidate-snapshot.schema.json",
    "authoring-draft-get-args.schema.json",
    "authoring-draft-revise-args.schema.json",
    "capability-grant.schema.json",
    "model-gateway-request.schema.json",
    "model-stream.schema.json",
    "model-receipt.schema.json",
    "tool-invocation.schema.json",
    "tool-receipt.schema.json",
    "completion-request.schema.json",
    "completion-receipt.schema.json",
    "tool-acceptance.schema.json",
    "tool-accepted-entry.schema.json",
    "tool-invocation-status.schema.json",
    "host-directive.schema.json",
    "assistant-finalization-request.schema.json",
    "assistant-finalization-receipt.schema.json",
    "run-skill-result.schema.json",
    "committed-messages.schema.json",
    "live-event.schema.json",
    "run-binding-entry.schema.json",
    "run-terminal-entry.schema.json",
    "agent-event.schema.json",
)
EXPECTED_DEPENDENCIES = {
    "jsonschema": "4.25.1",
    "rfc8785": "0.1.4",
}


def read_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def as_json_object(value: object, error_code: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise AssertionError(error_code)
    return value


def project_hash_preimage(
    manifest: dict[str, object], domain: str, input_value: object
) -> object:
    domains = as_json_object(manifest.get("domains"), "hash_preimage_domains_invalid")
    definition = as_json_object(domains.get(domain), f"hash_domain_unknown:{domain}")
    projection = as_json_object(definition.get("projection"), "hash_projection_invalid")
    kind = projection.get("kind")
    if kind == "json_pointer":
        pointer = projection.get("pointer")
        if not isinstance(pointer, str) or not pointer.startswith("/"):
            raise AssertionError("hash_pointer_invalid")
        current = input_value
        for raw_token in pointer[1:].split("/"):
            token = raw_token.replace("~1", "/").replace("~0", "~")
            record = as_json_object(current, "hash_pointer_parent_invalid")
            if token not in record:
                raise AssertionError(f"hash_pointer_missing:{pointer}")
            current = record[token]
        return current
    if kind == "omit_keys":
        record = as_json_object(input_value, "hash_omit_object_invalid")
        keys = projection.get("keys")
        if not isinstance(keys, list) or not all(isinstance(key, str) for key in keys):
            raise AssertionError("hash_omit_keys_invalid")
        for key in keys:
            if key not in record:
                raise AssertionError(f"hash_omit_key_missing:{key}")
        return {key: value for key, value in record.items() if key not in keys}
    if kind == "exact_object":
        record = as_json_object(input_value, "hash_exact_object_invalid")
        keys = projection.get("keys")
        if not isinstance(keys, list) or not all(isinstance(key, str) for key in keys):
            raise AssertionError("hash_exact_object_keys_invalid")
        if sorted(record) != sorted(keys):
            raise AssertionError("hash_exact_object_fields_invalid")
        return {key: record[key] for key in keys}
    raise AssertionError("hash_projection_kind_invalid")


def load_validators() -> dict[str, Draft202012Validator]:
    schemas = {name: read_json(CONTRACT_ROOT / name) for name in SCHEMA_FILES}
    resources = []
    for name, raw_schema in schemas.items():
        if not isinstance(raw_schema, dict) or not isinstance(raw_schema.get("$id"), str):
            raise AssertionError(f"schema_missing_id:{name}")
        Draft202012Validator.check_schema(raw_schema)
        resources.append((raw_schema["$id"], Resource.from_contents(raw_schema)))
    registry = Registry().with_resources(resources)
    return {
        name: Draft202012Validator(raw_schema, registry=registry)
        for name, raw_schema in schemas.items()
    }


def main() -> None:
    for package, expected in EXPECTED_DEPENDENCIES.items():
        actual = importlib.metadata.version(package)
        if actual != expected:
            raise AssertionError(f"dependency_version_mismatch:{package}:{actual}:{expected}")

    validators = load_validators()
    corpus = read_json(CONTRACT_ROOT / "golden" / "corpus.json")
    if not isinstance(corpus, dict) or corpus.get("schema_version") != "agent-runtime.v1":
        raise AssertionError("golden_corpus_version_invalid")

    schema_cases = corpus.get("schema_cases")
    if not isinstance(schema_cases, list):
        raise AssertionError("golden_schema_cases_invalid")
    for case in schema_cases:
        validator = validators[case["schema"]]
        errors = list(validator.iter_errors(case["instance"]))
        actual = not errors
        if actual != case["valid"]:
            details = "; ".join(error.message for error in errors)
            raise AssertionError(f"schema_case_mismatch:{case['name']}:{details}")

    canonical_cases = corpus.get("canonical_cases")
    if not isinstance(canonical_cases, list):
        raise AssertionError("golden_canonical_cases_invalid")
    for case in canonical_cases:
        encoded = rfc8785.dumps(case["value"])
        if encoded.decode("utf-8") != case["expected_utf8"]:
            raise AssertionError(f"canonical_bytes_mismatch:{case['name']}")
        digest = hashlib.sha256(encoded).hexdigest()
        if digest != case["expected_sha256"]:
            raise AssertionError(f"canonical_hash_mismatch:{case['name']}")

    hash_manifest = as_json_object(
        read_json(CONTRACT_ROOT / "hash-preimages.json"),
        "hash_preimage_manifest_invalid",
    )
    if hash_manifest.get("schema_version") != "agent-runtime.v1":
        raise AssertionError("hash_preimage_manifest_version_invalid")
    hash_cases = corpus.get("hash_cases")
    if not isinstance(hash_cases, list):
        raise AssertionError("golden_hash_cases_invalid")
    for case in hash_cases:
        preimage = project_hash_preimage(hash_manifest, case["domain"], case["input"])
        if preimage != case["expected_preimage"]:
            raise AssertionError(f"hash_preimage_mismatch:{case['name']}")
        encoded = rfc8785.dumps(preimage)
        if encoded.decode("utf-8") != case["expected_utf8"]:
            raise AssertionError(f"hash_canonical_bytes_mismatch:{case['name']}")
        digest = hashlib.sha256(encoded).hexdigest()
        if digest != case["expected_sha256"]:
            raise AssertionError(f"hash_digest_mismatch:{case['name']}")

    prepare_case = next(
        case for case in hash_cases if case["domain"] == "prepare_request_hash"
    )
    model_case = next(
        case for case in hash_cases if case["domain"] == "model_request_hash"
    )
    for case, extra_key in (
        (prepare_case, "service_token"),
        (model_case, "grant_token"),
    ):
        invalid_input = {**case["input"], extra_key: "transport-only"}
        try:
            project_hash_preimage(hash_manifest, case["domain"], invalid_input)
        except AssertionError as error:
            if str(error) != "hash_exact_object_fields_invalid":
                raise
        else:
            raise AssertionError(f"hash_transport_field_accepted:{case['name']}")

    constants = read_json(CONTRACT_ROOT / "runtime-constants.json")
    prompt = (CONTRACT_ROOT / "default-agent-assets" / "system-prompt.md").read_bytes()
    if hashlib.sha256(prompt).hexdigest() != constants["DEFAULT_AGENT_SYSTEM_PROMPT_SHA256"]:
        raise AssertionError("default_agent_system_prompt_hash_mismatch")
    resume = corpus["resume_request"]
    namespace = uuid.UUID(constants["AGENT_RUNTIME_RESUME_NAMESPACE"])
    name = f"{resume['run_id']}:{resume['attempt_id']}:{resume['parent_grant_id']}"
    actual_uuid = str(uuid.uuid5(namespace, name))
    if actual_uuid != resume["expected_uuid"]:
        raise AssertionError("resume_request_uuid_mismatch")

    print(
        "agent_runtime_python_contracts_ok "
        f"schema_cases={len(schema_cases)} canonical_cases={len(canonical_cases)} "
        f"hash_cases={len(hash_cases)}"
    )


if __name__ == "__main__":
    main()
