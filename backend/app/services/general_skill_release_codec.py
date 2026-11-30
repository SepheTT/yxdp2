"""Versioned, deterministic release content (stdlib only; never creates assets).

Use decoded API field names, not database ``*_json`` strings. Host fields are
an explicit inventory; unknown populated fields fail closed, including False/0.
Only named reference slots are mapped. Text containing IDs stays literal.
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import PurePosixPath
import re
from typing import Any, Mapping

from app.core.forbidden_models import is_forbidden_api_base, is_forbidden_model
from app.services.content_release_contract import (
    ContentReleaseError, canonical_json_bytes, normalize_asset_key, sha256_uri,
)

GENERAL_SKILL_SCHEMA_VERSION = "yxdp2_general_skill_asset/v1"
GENERAL_SKILL_PROJECTION_VERSION = "general_skill_content/v1"
GENERAL_SKILL_CAPABILITY = "content_release_general_skills_v1"

# Shared by single and batch upgrades. Descriptions live on versions, not skills.
GENERAL_SKILL_DISPLAY_FIELDS = frozenset({"skill_name"})


def check_general_skill_metadata_upgrade(old: Mapping[str, Any], new: Mapping[str, Any]) -> None:
    changed = sorted(key for key in old.keys() | new.keys()
                     if key not in GENERAL_SKILL_DISPLAY_FIELDS
                     and (key not in old or key not in new or old[key] != new[key]))
    if changed:
        raise ContentReleaseError("general_skill_upgrade_skill_configuration_changed", detail=",".join(changed))

_SKILL_CONTENT = frozenset("""
    skill_name skill_code skill_category applicable_review_type skill_scope
    capability_type execution_profile skill_kind domain_engine capability_family
    domain_profile default_launch_contract agent_product_profile
""".split())
_SKILL_HOST = frozenset("""
    skill_id status owner_user_id updated_by created_at updated_at publish_restricted
    replaced_by_skill_id replaced_at replacement_reason
    visibility_scope require_approval_before_export department_id archived_at
    archived_by archived_reason archived_from_status lifecycle_history
    seq tag
""".split())  # seq/tag: hospital-branch local ordering and card label, never transported
_VERSION_CONTENT = frozenset("""
    clinical_intent logic_notes contraindication_notes input_schema output_schema
    skill_config authoring_meta authoring_source reasoning_schema runtime_mode
    execution_protocol agent_policy runtime_adapter runtime_bundle authoring_bundle
    launch_contract entry_shell_policy output_object_types asset_source_mode
    evidence_convergence tool_runtime_tools default_agent_auto_select_enabled pack_format
""".split())
_VERSION_HOST = frozenset("""
    skill_version_id skill_id package_id version_label source_type source_ref
    created_at updated_at release_note is_published runtime_status runtime_error_text
    bundle_root_path skill_md_path skill_md_file_id snapshot_path snapshot_digest
    compatibility_status compatibility_report origin_listing_id bundle_status
    validation_result validation_messages preview mapping_coverage last_dryrun_run_id
    dryrun_approved_at
""".split())
_META_CONTENT = frozenset("""
    schema_version brief coverage environment_requirements evidence_required
    table_review_contract form_source target_label_matching_policy
""".split())
_META_HOST = frozenset("""
    general_authoring_draft_id general_authoring_session_id request_id confirmation_id
    model_id model_alias provider_id config_version prompt_hash created_at generated_at
    content_release bundle_assets encounter_trial_approval
    reference_basis published_reference_basis
""".split())
# Explicit v1 inventory: these are target-local platform derivatives, never
# author content/dependencies. Adding/removing a backlink must not change hashes.
GENERAL_SKILL_DERIVED_META = frozenset({"record_batch_entry"})
RECORD_BATCH_DERIVATION = {
    "classification": "platform_derived",
    "transport": "excluded",
    "rebuild": "target_after_single_publish",
    "template": "fixed_batch_definition",
}
_SKILL_META_CONTENT = frozenset({"declared_patterns"})
_SKILL_META_HOST = frozenset({"detected_patterns", "pattern_source", "detected_at"})
_PAYLOAD_FIELDS = frozenset({
    "schema_version", "projection_version", "content_hash", "skill", "version",
    "bundle_files", "dependencies", "bindings", "host_generated_header", "reference_texts",
})


def _fail(code: str, field: str = "") -> None:
    raise ContentReleaseError("general_skill_" + code, detail=field or None)


def _object(value: Any, field: str) -> dict:
    if not isinstance(value, dict):
        _fail("object_required", field)
    return value


def _inventory(value: dict, content: frozenset, host: frozenset, field: str) -> dict:
    for key, item in value.items():
        if key not in content | host and item is not None:
            _fail("unknown_field", field + "." + key)
    return {key: deepcopy(item) for key, item in value.items() if key in content}


def _hash(value: Any) -> str:
    if not isinstance(value, str) or len(value) != 71 or not value.startswith("sha256:"):
        _fail("hash_invalid")
    if any(char not in "0123456789abcdef" for char in value[7:]):
        _fail("hash_invalid")
    return value


def _path(value: Any) -> str:
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        _fail("bundle_path_unsafe")
    if value.startswith("/") or any(part in {"", ".", ".."} for part in value.split("/")):
        _fail("bundle_path_unsafe")
    if any(part == ".env" or part.startswith(".env.") for part in value.split("/")):
        _fail("environment_file_forbidden")
    if PurePosixPath(value).as_posix() != value:
        _fail("bundle_path_unsafe")
    return value


def _check_declarations(value: Any, field: str = "payload") -> None:
    """Reject forbidden declarations before dropping provenance, never substitute."""
    if isinstance(value, dict):
        for key, item in value.items():
            lower = key.casefold()
            location = field + "." + key
            if lower in {"api_key", "access_token", "secret", "password", "authorization"} and item:
                _fail("credential_forbidden", location)
            if item and lower in {"external_operations", "data_source_scope", "rule_scope", "frozen_dependencies"}:
                _fail("dependency_unsupported", location)
            _check_declarations(item, location)
    elif isinstance(value, list):
        for item in value:
            _check_declarations(item, field)
    elif isinstance(value, str):
        if is_forbidden_model(value):
            _fail("forbidden_model", field)
        if "://" in value and is_forbidden_api_base(value):
            _fail("forbidden_provider", field)
        if re.search(r"(?im)^\s*(?:[a-z_]*api_key|access_token|secret|password)\s*[:=]\s*[\"']([^\"'\r\n]+)[\"']", value):
            _fail("credential_forbidden", field)


def _dependencies(raw: Any) -> tuple[list[dict], dict[tuple[str, str], dict]]:
    if not isinstance(raw, list):
        _fail("dependencies_required")
    result, refs, keys = [], {}, set()
    for item in raw:
        item = _object(item, "dependency")
        if set(item) - {"asset_key", "family", "content_hash", "source_refs"}:
            _fail("unknown_field", "dependency")
        key = normalize_asset_key(item.get("asset_key"))
        if key in keys:
            _fail("dependency_duplicate")
        keys.add(key)
        family = item.get("family")
        if family not in {"uploaded_knowledge", "general_workflow_v2"}:
            _fail("dependency_unsupported", key)
        dependency = {"asset_key": key, "family": family, "content_hash": _hash(item.get("content_hash"))}
        result.append(dependency)
        source = _object(item.get("source_refs", {}), "dependency.source_refs")
        allowed_refs = {"doc_id", "file_id"} if family == "uploaded_knowledge" else {"skill_id", "skill_version_id"}
        if set(source) - allowed_refs:
            _fail("dependency_reference_unsupported", key)
        for kind, identity in source.items():
            if not isinstance(identity, str) or not identity or (kind, identity) in refs:
                _fail("dependency_reference_ambiguous", key)
            refs[kind, identity] = dependency
    return sorted(result, key=lambda item: item["asset_key"]), refs


def _reference(refs: dict, kind: str, identity: Any) -> dict:
    if not isinstance(identity, str) or (kind, identity) not in refs:
        _fail("dependency_reference_missing", kind)
    return deepcopy(refs[kind, identity])


def _bundle_asset_facts(raw: Any) -> list[dict]:
    """Narrow provenance inventory; bytes facts enter content via bundle_files."""
    value = _object(raw, 'bundle_assets')
    _inventory(value, frozenset(), frozenset({'schema_version', 'asset_revision', 'baseline',
        'operations', 'prepared_asset_digest', 'result_files', 'result_digest'}), 'bundle_assets')
    if value.get('schema_version') != 'authoring_bundle_assets/v1':
        _fail('bundle_assets_invalid')
    _inventory(_object(value.get('baseline'), 'bundle_assets.baseline'), frozenset(),
               frozenset({'skill_id', 'version_id', 'source_kind', 'manifest_digest'}), 'bundle_assets.baseline')
    if not isinstance(value.get('operations'), list) or not isinstance(value.get('result_files'), list):
        _fail('bundle_assets_invalid')
    for op in value['operations']:
        _inventory(_object(op, 'bundle_assets.operation'), frozenset(), frozenset({
            'operation_id', 'action', 'target_ref', 'path', 'file_id', 'role', 'before_sha256',
            'after_sha256', 'actor', 'revision'}), 'bundle_assets.operation')
    facts = []
    for entry in value['result_files']:
        _inventory(_object(entry, 'bundle_assets.file'), frozenset(), frozenset({
            'asset_ref', 'path', 'size_bytes', 'sha256', 'editable', 'source_kind', 'source_file_id'}), 'bundle_assets.file')
        path = _path(entry.get('path'))
        digest = entry.get('sha256')
        if not isinstance(digest, str) or len(digest) != 64:
            _fail('bundle_assets_invalid')
        _hash('sha256:' + digest)
        if type(entry.get('size_bytes')) is not int or entry['size_bytes'] < 0 or type(entry.get('editable')) is not bool:
            _fail('bundle_assets_invalid')
        facts.append(dict(path=path, size_bytes=entry['size_bytes'], sha256=digest))
    facts.sort(key=lambda f: f['path'])
    if (len({f['path'] for f in facts}) != len(facts)
            or sha256_uri(canonical_json_bytes(facts))[7:] != value.get('result_digest')):
        _fail('bundle_assets_invalid')
    return facts


def project_form_source(raw: Any) -> dict:
    # Form text/choices/checks are content; source confirmation and IDs are audit.
    value = _object(raw, 'form_source')
    result = _inventory(value, frozenset({
        'assembler_version', 'processing', 'choices', 'source_text', 'table_checks', 'decision_authoring'}), frozenset({
        'form_draft_id', 'session_id', 'source_revision', 'source_hash', 'candidate_hash', 'checks_source',
        'checks_review_hash', 'external_assets', 'route', 'prepared_asset_digest', 'confirmed', 'preserved_runtime',
        'runtime_bridge', 'workspace_root_id'}), 'form_source')
    if 'runtime_bridge' in value:
        # Presence selects bridge approval/routing. Only the schema is portable;
        # generation/checkpoint identities belong to source-local provenance.
        bridge = _inventory(_object(value['runtime_bridge'], 'form_source.runtime_bridge'),
                            frozenset({'schema_version'}),
                            frozenset({'generation_key', 'checkpoint_id', 'checkpoint_hash'}),
                            'form_source.runtime_bridge')
        if not isinstance(bridge.get('schema_version'), str) or not bridge['schema_version']:
            _fail('bridge_schema_invalid', 'form_source.runtime_bridge.schema_version')
        result['runtime_bridge'] = bridge
    if value.get('preserved_runtime') is not None:
        # The kept version's authoring schema decides run/publish behaviour (behavior_meta),
        # so it travels as content; its local skill/version anchor is audit only.
        kept = _inventory(_object(value['preserved_runtime'], 'form_source.preserved_runtime'), frozenset({'schema_version'}),
                          frozenset({'skill_id', 'version_id', 'runtime_mode'}), 'form_source.preserved_runtime')
        if kept.get('schema_version') is not None and not isinstance(kept['schema_version'], str):
            _fail('unknown_field', 'form_source.preserved_runtime.schema_version')
        result['preserved_runtime'] = {'schema_version': kept.get('schema_version')}
    return result


def _project_meta(meta: dict, refs: dict) -> dict:
    if 'bundle_assets' in meta:
        _bundle_asset_facts(meta['bundle_assets'])
    result = _inventory(meta, _META_CONTENT, _META_HOST | GENERAL_SKILL_DERIVED_META | {"table_batch_intent", "table_batch_entry"}, "authoring_meta")
    if 'form_source' in meta:
        result['form_source'] = project_form_source(meta['form_source'])
    if "table_batch_intent" in meta:
        intent = _object(meta["table_batch_intent"], "table_batch_intent")
        if (set(intent) - {"draft_id", "base_version_id"}
                or not isinstance(intent.get("draft_id"), str) or not intent["draft_id"]
                or ("base_version_id" in intent and (not isinstance(intent["base_version_id"], str) or not intent["base_version_id"]))):
            _fail("batch_intent_invalid")
        result["table_batch_required"] = True
    if "table_batch_entry" in meta:
        entry = _object(meta["table_batch_entry"], "table_batch_entry")
        if set(entry) - {"skill_id", "skill_version_id", "single_version_id", "editor_url", "editor_kind"}:
            _fail("unknown_field", "table_batch_entry")
        if 'single_version_id' in entry and (not isinstance(entry['single_version_id'], str) or not entry['single_version_id']):
            _fail("batch_reference_mismatch")
        if "editor_kind" in entry and entry["editor_kind"] != "workflow_v2":
            _fail("batch_reference_mismatch")
        skill = _reference(refs, "skill_id", entry.get("skill_id"))
        version = _reference(refs, "skill_version_id", entry.get("skill_version_id"))
        if skill != version or skill["family"] != "general_workflow_v2":
            _fail("batch_reference_mismatch")
        result["table_batch_entry"] = version
    if bool(meta.get("table_batch_intent")) != bool(meta.get("table_batch_entry")):
        _fail("batch_dependency_incomplete")
    return result


def packet_reference_selectors(version: Mapping[str, Any]) -> list[dict]:
    """Only the declared packet slots, never IDs embedded in author text."""
    if ((version.get('skill_config') or {}).get('packet_execution') or {}).get('mode') != 'per_check_packet/v2':
        return []
    return [ref for check in (version.get('output_schema') or {}).get('result_contract', {}).get('checks', [])
            for ref in check.get('references') or []]


def validate_reference_texts(version: Mapping[str, Any], texts: Any) -> None:
    """Redundant raw originals, bound to the existing content hashes, not new content."""
    scopes = {s['confirmed_scope']['scope_hash']: s['confirmed_scope']
              for s in packet_reference_selectors(version) if s.get('confirmed_scope') is not None}
    if not isinstance(texts, dict) or set(texts) != set(scopes):
        _fail('reference_source_text_invalid')
    for key, scope in scopes.items():
        originals = texts[key]
        if not isinstance(originals, dict) or set(originals) != {r['chunk_id'] for r in scope['ranges']}:
            _fail('reference_source_text_invalid')
        for span in scope['ranges']:
            text = originals[span['chunk_id']]
            if (not isinstance(text, str) or span['start'] != 0 or span['end'] != len(text)
                    or sha256_uri(text.encode())[7:] != span['text_hash']):
                _fail('reference_source_text_invalid')


def _project_packet_references(version: dict, refs: dict) -> None:
    for selector in packet_reference_selectors(version):
        selector['doc_id'] = _reference(refs, 'doc_id', selector.get('doc_id'))
        scope = selector.get('confirmed_scope')
        if scope is None:
            continue
        scope = _object(scope, 'confirmed_scope')
        portable = _inventory(scope, frozenset({'schema_version', 'title'}),
            frozenset({'identity', 'ranges', 'clauses', 'scope_hash'}), 'confirmed_scope')
        ranges = scope.get('ranges')
        if not isinstance(ranges, list) or not ranges:
            _fail('reference_scope_invalid')
        portable['ranges'] = [_inventory(_object(r, 'reference_range'),
            frozenset({'start', 'end', 'text_hash'}), frozenset({'chunk_id', 'unit_id', 'page_no', 'order'}),
            'reference_range') for r in ranges]
        indices = {r['chunk_id']: i for i, r in enumerate(ranges)}
        if len(indices) != len(ranges):
            _fail('reference_scope_invalid')
        portable['clauses'] = None
        if scope.get('clauses') is not None:
            portable['clauses'] = []
            for clause in scope['clauses']:
                value = _inventory(_object(clause, 'reference_clause'), frozenset({'title'}),
                    frozenset({'pages', 'chunk_ids'}), 'reference_clause')
                if any(c not in indices for c in clause.get('chunk_ids', [])):
                    _fail('reference_scope_invalid')
                value['range_indices'] = [indices[c] for c in clause['chunk_ids']]
                portable['clauses'].append(value)
        selector['confirmed_scope'] = portable
    config = version['skill_config']
    if (config.get('packet_execution') or {}).get('mode') == 'per_check_packet/v2':
        policy = config.get('judgement_policy') or {}
        for check in policy.get('checks', {}).values():
            check['reference_refs'] = [_reference(refs, 'doc_id', doc) for doc in check.get('reference_refs', [])]
        if 'authoring_checkpoint_ref' in policy:
            policy['authoring_checkpoint_ref'] = _inventory(_object(policy['authoring_checkpoint_ref'], 'authoring_checkpoint_ref'),
                frozenset({'general_policy_version', 'platform_policy_version'}),
                frozenset({'id', 'hash', 'source_description_ref'}), 'authoring_checkpoint_ref')


def project_general_skill_content(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Return content only. Transport bytes always retain their original hashes."""
    value = deepcopy(dict(payload))
    if set(value) - _PAYLOAD_FIELDS:
        _fail("unknown_field", "payload")
    if value.get("schema_version") != GENERAL_SKILL_SCHEMA_VERSION:
        _fail("schema_unsupported")
    if value.get("projection_version") != GENERAL_SKILL_PROJECTION_VERSION:
        _fail("projection_unsupported")
    _check_declarations(value)
    if 'reference_texts' in value:
        validate_reference_texts(value['version'], value['reference_texts'])
    skill_raw = _object(value.get("skill"), "skill")
    version_raw = _object(value.get("version"), "version")
    skill = _inventory(skill_raw, _SKILL_CONTENT, _SKILL_HOST, "skill")
    version = _inventory(version_raw, _VERSION_CONTENT, _VERSION_HOST, "version")
    if (skill.get("execution_profile") != "general_flexible" or skill.get("skill_kind") not in {"prompt", "package"}
            or skill.get("domain_engine") != "general"):
        _fail("profile_unsupported")
    if not all(isinstance(skill.get(key), str) and skill[key] for key in ("skill_name", "skill_code")):
        _fail("identity_required")
    if version.get("runtime_mode") not in {"default", "deep_agent"}:
        _fail("runtime_unsupported")
    adapters = {None, "deep_agent"} if version["runtime_mode"] == "deep_agent" else {None, "prompt", "tool_runtime"}
    if version.get("runtime_adapter") not in adapters:
        _fail("runtime_unsupported")
    # Do not inherit missing configuration from a target version or latest row.
    for key in ("logic_notes", "input_schema", "output_schema", "skill_config", "authoring_meta",
                "tool_runtime_tools", "agent_policy", "execution_protocol", "runtime_adapter",
                "launch_contract", "output_object_types", "entry_shell_policy", "evidence_convergence"):
        if key not in version:
            _fail("field_required", "version." + key)
    if not isinstance(version["logic_notes"], str):
        _fail("prompt_invalid")
    for key in ("input_schema", "output_schema", "skill_config", "authoring_meta"):
        _object(version[key], key)
    if not isinstance(version["tool_runtime_tools"], list) or not isinstance(version["output_object_types"], list):
        _fail("list_required")
    if version["execution_protocol"] not in {"code_block_v1", "tool_runtime_v1"}:
        _fail("protocol_required")
    dependencies, refs = _dependencies(value.get("dependencies"))
    _project_packet_references(version, refs)
    version["authoring_meta"] = _project_meta(version["authoring_meta"], refs)
    if isinstance(version.get("authoring_bundle"), dict) and isinstance(version["authoring_bundle"].get("authoring_meta"), dict):
        version["authoring_bundle"]["authoring_meta"] = _project_meta(version["authoring_bundle"]["authoring_meta"], refs)
    batches = [item for item in dependencies if item["family"] == "general_workflow_v2"]
    entry = version["authoring_meta"].get("table_batch_entry")
    if batches != ([entry] if entry else []):
        _fail("batch_dependency_incomplete")
    output = version["output_schema"]
    if "skill_meta" in output:
        output["skill_meta"] = _inventory(_object(output["skill_meta"], "skill_meta"),
            _SKILL_META_CONTENT, _SKILL_META_HOST, "output_schema.skill_meta")
    # The one supported persisted KB scope; no global collections or opaque scopes.
    config = version["skill_config"]
    if "kb_scope" in config:
        scope = _object(config["kb_scope"], "skill_config.kb_scope")
        if set(scope) - {"doc_ids", "collection_ids"} or scope.get("collection_ids"):
            _fail("dependency_unsupported", "kb_scope")
        if not isinstance(scope.get("doc_ids"), list):
            _fail("dependency_reference_missing", "kb_scope.doc_ids")
        config["kb_scope"] = {"documents": [_reference(refs, "doc_id", item) for item in scope["doc_ids"]]}
    prompt = version["logic_notes"]
    proof = value.get("host_generated_header")
    if proof is not None:
        if proof != {"generator": "general_authoring_service._apply_deep_agent_skill/v1"}:
            _fail("header_proof_invalid")
        if version["runtime_mode"] != "deep_agent" or version["authoring_meta"].get("schema_version") != "general_authoring_apply_v1":
            _fail("header_proof_invalid")
        header = "\n".join(["---", f"name: {skill['skill_name']}", "execution_profile: general_flexible",
            "runtime_mode: deep_agent", f"execution_protocol: {version['execution_protocol']}", "---", "", ""])
        if not prompt.startswith(header):
            _fail("header_mismatch")
        prompt = prompt[len(header):]  # exactly once, no strip/frontmatter parsing
    version["logic_notes"] = prompt.rstrip("\n")
    bundle = value.get("bundle_files")
    if not isinstance(bundle, list):
        _fail("bundle_inventory_required")
    paths, files = set(), []
    for entry in bundle:
        entry = _object(entry, "bundle_file")
        if set(entry) != {"path", "size_bytes", "sha256"}:
            _fail("bundle_entry_invalid")
        path = _path(entry["path"])
        size = entry["size_bytes"]
        if path in paths or type(size) is not int or size < 0 or size > 50 * 1024 * 1024:
            _fail("bundle_entry_invalid")
        paths.add(path)
        files.append({"path": path, "size_bytes": size, "sha256": _hash(entry["sha256"])})
    if version["runtime_mode"] == "deep_agent" and "SKILL.md" not in paths:
        _fail("bundle_required")
    bindings = value.get("bindings")
    if not isinstance(bindings, list):
        _fail("bindings_required")
    binding_keys, projected_bindings = set(), []
    dependency_keys = {item["asset_key"] for item in dependencies if item["family"] == "uploaded_knowledge"}
    for binding in bindings:
        binding = _object(binding, "binding")
        if set(binding) != {"asset_key", "role", "scope", "enabled", "priority"}:
            _fail("binding_invalid")
        key = normalize_asset_key(binding["asset_key"])
        if (key not in dependency_keys or key in binding_keys or binding["role"] != "reference"
                or binding["scope"] != "specific_skill" or type(binding["enabled"]) is not bool
                or type(binding["priority"]) is not int):
            _fail("binding_unsupported")
        binding_keys.add(key)
        projected_bindings.append({**binding, "asset_key": key})
    if binding_keys != dependency_keys:
        _fail("dependency_bindings_incomplete")
    nested = version_raw.get('authoring_bundle')
    for meta in (version_raw['authoring_meta'], nested.get('authoring_meta', {}) if isinstance(nested, dict) else {}):
        if not isinstance(meta, dict):
            continue
        if 'bundle_assets' in meta:
            expected = [dict(f, sha256='sha256:' + f['sha256']) for f in _bundle_asset_facts(meta['bundle_assets'])]
            if expected != sorted(files, key=lambda f: f['path']):
                _fail('bundle_assets_mismatch')
    return {"projection_version": GENERAL_SKILL_PROJECTION_VERSION, "skill": skill, "version": version,
        "bundle_files": sorted(files, key=lambda item: item["path"]), "dependencies": dependencies,
        "bindings": sorted(projected_bindings, key=lambda item: item["asset_key"])}


def general_skill_content_hash(payload: Mapping[str, Any]) -> str:
    return sha256_uri(canonical_json_bytes(project_general_skill_content(payload)))


def general_skill_judge_content_hash(payload: Mapping[str, Any]) -> str:
    """Hash the executable child without its automatic batch backlink.

    The full general hash still includes the batch. This bounded projection
    breaks the reciprocal hash reference without dropping executable content.
    """
    value = deepcopy(dict(payload))
    value["dependencies"] = [dep for dep in value["dependencies"] if dep["family"] != "general_workflow_v2"]
    nested = value["version"].get("authoring_bundle")
    for meta in (value["version"]["authoring_meta"],
                 nested.get("authoring_meta") if isinstance(nested, dict) else None):
        if isinstance(meta, dict):
            for key in ("table_batch_intent", "table_batch_entry"):
                meta.pop(key, None)
    return general_skill_content_hash(value)


def project_general_batch_content(payload: Mapping[str, Any]) -> dict:
    if payload.get("projection_version") != "general_batch_content/v1":
        _fail("batch_projection_unsupported")
    graph = deepcopy(_object(payload.get("editable_definition"), "editable_definition"))
    if graph.get("format") != "general_workflow_v2" or graph.get("frozen_dependencies") is not None:
        _fail("batch_definition_invalid")
    def nodes(value):
        for node in value.get("nodes") or []:
            node = _object(node, "node")
            yield node
            body = node.get("config", {}).get("body")
            if body is not None:
                yield from nodes(_object(body, "body"))
    all_nodes = list(nodes(graph))
    children = [node for node in all_nodes if node.get("type") == "skill"]
    if (len(children) != 1 or children[0].get("id") != "judge"
            or any(node.get("type") not in {"start_input", "table_prepare", "iteration", "output",
                                           "template_transform", "skill", "table_review_result"} for node in all_nodes)):
        _fail("batch_judge_mismatch")
    dependency = _object(payload.get("judge_dependency"), "judge_dependency")
    if set(dependency) != {"asset_key", "content_hash"}:
        _fail("batch_judge_mismatch")
    key = normalize_asset_key(dependency["asset_key"])
    digest = _hash(dependency["content_hash"])
    config = children[0]["config"]
    if not config.get("skill_id") or not config.get("skill_version_id"):
        _fail("batch_judge_mismatch")
    config.pop("skill_id")
    config.pop("skill_version_id")
    config["release_dependency"] = {"asset_key": key, "judge_content_hash": digest}
    skill = _inventory(_object(payload.get("skill"), "skill"), _SKILL_CONTENT, _SKILL_HOST, "skill")
    version = _inventory(_object(payload.get("version"), "version"), _VERSION_CONTENT, _VERSION_HOST, "version")
    if (skill.get("execution_profile") != "general_flexible" or skill.get("skill_kind") != "workflow"
            or skill.get("domain_engine") != "general" or version.get("runtime_mode") != "workflow"):
        _fail("batch_profile_unsupported")
    version["authoring_meta"] = _project_meta(_object(version.get("authoring_meta"), "authoring_meta"), {})
    if isinstance(version.get("authoring_bundle"), dict) and isinstance(version["authoring_bundle"].get("authoring_meta"), dict):
        version["authoring_bundle"]["authoring_meta"] = _project_meta(version["authoring_bundle"]["authoring_meta"], {})
    output = _object(version.get("output_schema"), "output_schema")
    if "skill_meta" in output:
        output["skill_meta"] = _inventory(_object(output["skill_meta"], "skill_meta"), _SKILL_META_CONTENT,
                                         _SKILL_META_HOST, "output_schema.skill_meta")
    if isinstance(version.get("logic_notes"), str):
        version["logic_notes"] = version["logic_notes"].rstrip("\n")
    result = dict(projection_version="general_batch_content/v1", skill=skill,
                  version=version, editable_definition=graph)
    validate_source_provenance(result)
    return result


def validate_general_skill_payload(payload: Mapping[str, Any], *, asset: Mapping[str, Any],
        manifest_assets: list[dict], bundle_bytes: Mapping[str, bytes]) -> dict:
    projection = project_general_skill_content(payload)
    for section in ("skill", "version"):
        for key, value in payload[section].items():
            if key in {"bundle_root_path", "skill_md_path", "snapshot_path", "source_ref"} and isinstance(value, str) and value.startswith(("/", "~")):
                _fail("source_path_forbidden", section + "." + key)
    calculated = sha256_uri(canonical_json_bytes(projection))
    if payload.get("content_hash") != calculated or asset.get("content_hash") != calculated:
        _fail("content_hash_mismatch")
    if asset.get("asset_type") != "skill" or asset.get("family") != "general_skill":
        _fail("asset_identity_invalid")
    if asset.get("asset_key") != "skill:" + projection["skill"]["skill_code"]:
        _fail("asset_identity_invalid")
    dependencies = projection["dependencies"]
    if sorted(asset.get("dependencies") or []) != sorted(item["asset_key"] for item in dependencies):
        _fail("dependency_inventory_mismatch")
    for dependency in dependencies:
        matches = [item for item in manifest_assets if item.get("asset_key") == dependency["asset_key"]]
        if len(matches) != 1 or any(matches[0].get(key) != dependency[key] for key in ("family", "content_hash")):
            _fail("dependency_content_mismatch", dependency["asset_key"])
    files = projection["bundle_files"]
    if set(bundle_bytes) != {item["path"] for item in files}:
        _fail("bundle_inventory_mismatch")
    for item in files:
        data = bundle_bytes[item["path"]]
        if len(data) != item["size_bytes"] or sha256_uri(data) != item["sha256"]:
            _fail("bundle_bytes_mismatch", item["path"])
        # Binary bytes are transported unchanged. Textual declarations still obey
        # the ban and credential boundary; JSON config gets structured inspection.
        if PurePosixPath(item["path"]).suffix.lower() in {".md", ".json", ".yaml", ".yml", ".py", ".txt"}:
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                # Frozen non-editable assets are raw bytes even with a text suffix.
                assets = payload['version']['authoring_meta'].get('bundle_assets', {})
                readonly = {f['path'] for f in assets.get('result_files', []) if f.get('editable') is False}
                if item['path'] in readonly and item['path'] not in {'SKILL.md', 'skill.pkg.json', 'checksums.json'}:
                    continue
                _fail("bundle_text_invalid", item["path"])
            _check_declarations(text, item["path"])
            if item["path"].endswith(".json"):
                import json
                try:
                    _check_declarations(json.loads(text), item["path"])
                except json.JSONDecodeError:
                    _fail("bundle_json_invalid", item["path"])
    # This codec is also shipped as a stdlib-only offline validator. The host
    # revalidates the complete PR1 schema and semantics on import/publication.
    rule = (payload['version'].get('output_schema') or {}).get('decision_rules')
    config_rule = (payload['version'].get('skill_config') or {}).get('decision_rules')
    rule = rule if rule is not None else config_rule
    raw_rule = bundle_bytes.get('rules/decision.json')
    if rule is not None or raw_rule is not None:
        import json
        if (not isinstance(rule, dict) or set(rule) != {'schema_version', 'path', 'sha256', 'executor_version'}
                or rule.get('path') != 'rules/decision.json' or raw_rule is None):
            _fail('decision_rules_declaration_invalid')
        try:
            parsed_rule = json.loads(raw_rule)
        except (ValueError, TypeError):
            _fail('decision_rules_json_invalid')
        if (parsed_rule.get('schema_version') != rule['schema_version']
                or sha256_uri(raw_rule) != 'sha256:' + rule['sha256']
                or raw_rule != canonical_json_bytes(parsed_rule)):
            _fail('decision_rules_hash_mismatch')
    if payload.get("host_generated_header") is not None:
        # A generator claim alone cannot normalize an unrelated source prompt.
        if bundle_bytes.get("SKILL.md") != payload["version"]["logic_notes"].encode("utf-8"):
            _fail("header_bundle_mismatch")
    return projection


def validate_source_provenance(value: Any) -> None:
    """Audit-only; never import source authorization or filesystem locations."""
    _object(value, "source_provenance")
    _check_declarations(value, "source_provenance")
    def visit(item: Any) -> None:
        if isinstance(item, dict):
            for key, child in item.items():
                if isinstance(child, str) and (key.endswith("path") or key.endswith("_root")):
                    if child.startswith(("/", "~")) or (len(child) > 2 and child[1:3] == ":\\"):
                        _fail("source_path_forbidden", key)
                if key in {"proof", "proof_refs", "approval", "run_output", "patient_data"} and child:
                    _fail("source_authorization_forbidden", key)
                visit(child)
        elif isinstance(item, list):
            for child in item:
                visit(child)
    visit(value)
