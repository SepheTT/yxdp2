from __future__ import annotations

import ast
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile

from app.services.content_release_contract import (
    ContentReleaseError, build_checksums, build_manifest, canonical_json_bytes,
    desired_state_hash, extract_validated_content_archive, manifest_hash, sha256_uri,
    validate_content_archive,
)
from app.services.general_skill_release_codec import (
    GENERAL_SKILL_CAPABILITY, GENERAL_SKILL_PROJECTION_VERSION, GENERAL_SKILL_SCHEMA_VERSION,
    general_skill_content_hash, project_general_skill_content,
)

ROOT = Path(__file__).resolve().parents[3]


def fixture():
    payload = {
        "schema_version": GENERAL_SKILL_SCHEMA_VERSION,
        "projection_version": GENERAL_SKILL_PROJECTION_VERSION,
        "skill": {"skill_name": "普通审核", "skill_code": "general_fixture",
            "execution_profile": "general_flexible", "skill_kind": "prompt", "domain_engine": "general"},
        "version": {"logic_notes": "检查原文。\n保持  内部空白。\n", "runtime_mode": "default",
            "execution_protocol": "code_block_v1", "runtime_adapter": None,
            "input_schema": {"fields": []}, "output_schema": {"result_contract": {"checks": ["A", "B"]},
                "skill_meta": {"declared_patterns": ["review"], "detected_patterns": ["old"],
                    "pattern_source": "host", "detected_at": "yesterday"}},
            "skill_config": {}, "authoring_meta": {"schema_version": "general_authoring_apply_v1",
                "evidence_required": False, "brief": {"choices": {"object": "one"}}},
            "tool_runtime_tools": ["search_skill_kb"], "agent_policy": {}, "launch_contract": None,
            "output_object_types": ["text"], "entry_shell_policy": "auto", "evidence_convergence": None},
        "bundle_files": [], "dependencies": [], "bindings": [],
    }
    payload["content_hash"] = general_skill_content_hash(payload)
    return payload


def dependency(payload, *, family="uploaded_knowledge", key="kb:logical", content=b"original"):
    refs = {"doc_id": "source-doc", "file_id": "source-file"} if family == "uploaded_knowledge" else {
        "skill_id": "source-batch", "skill_version_id": "source-batch-version"}
    dep = {"asset_key": key, "family": family, "content_hash": sha256_uri(content), "source_refs": refs}
    payload["dependencies"].append(dep)
    if family == "uploaded_knowledge":
        payload["bindings"].append({"asset_key": key, "role": "reference", "scope": "specific_skill",
            "enabled": False, "priority": 0})
    return dep


def seal(payload):
    payload["content_hash"] = general_skill_content_hash(payload)
    return payload


def bridge_form_source():
    """Source shape produced by authoring_runtime_bridge.generate()."""
    return dict(form_draft_id='source-draft', session_id='source-session',
        source_revision=2, source_hash='source-hash', assembler_version='authoring_runtime_bridge/v1',
        candidate_hash='candidate-hash', checks_source='deterministic', checks_review_hash='review-hash',
        external_assets=[], prepared_asset_digest='asset-digest', confirmed=True, processing='encounter',
        runtime_bridge=dict(schema_version='authoring_runtime_bridge/v1', generation_key='source-generation',
                            checkpoint_id='source-checkpoint', checkpoint_hash='source-checkpoint-hash'))


def write_archive(root, payload=None, bundle=None, mutate_manifest=None, override=None):
    payload = deepcopy(payload or fixture())
    bundle = bundle or {}
    prefix = "payload/general/fixture"
    payload["bundle_files"] = [{"path": key, "size_bytes": len(data), "sha256": sha256_uri(data)}
        for key, data in bundle.items()]
    seal(payload)
    asset = {"asset_type": "skill", "asset_key": "skill:general_fixture", "family": "general_skill",
        "content_hash": payload["content_hash"], "dependencies": [dep["asset_key"] for dep in payload["dependencies"]],
        "payload_prefix": prefix}
    data = {prefix + "/asset.json": canonical_json_bytes(payload), prefix + "/source-provenance.json": b'{"source_skill_id":"source"}'}
    data.update({prefix + "/bundle/" + key: value for key, value in bundle.items()})
    assets = [asset]
    for index, dep in enumerate(payload["dependencies"]):
        assets.append({"asset_type": "knowledge" if dep["family"] == "uploaded_knowledge" else "skill",
            "asset_key": dep["asset_key"], "family": dep["family"], "content_hash": dep["content_hash"], "dependencies": []})
        data[f"payload/dependency/{index}/asset.json"] = b"{}"
    files = sorted([{"path": key, "size_bytes": len(value), "sha256": sha256_uri(value)} for key, value in data.items()], key=lambda item: item["path"])
    manifest = build_manifest(release_id="release-fixture", source_environment_key="source", target_environment_key="target",
        created_at="2026-10-09", target_git_commit_sha="8" * 40,
        target_schema_capabilities=["content_release_v1", GENERAL_SKILL_CAPABILITY], assets=assets, files=files)
    if mutate_manifest:
        mutate_manifest(manifest)
        manifest["manifest_hash"] = manifest_hash(manifest)
    if override:
        override(data)
    path = root / "release.zip"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as package:
        package.writestr("manifest.json", canonical_json_bytes(manifest))
        package.writestr("CHECKSUMS.json", canonical_json_bytes(build_checksums(manifest["files"])))
        for key, value in data.items():
            package.writestr(key, value)
    return path


class GeneralSkillProjectionTests(unittest.TestCase):
    def packet_payload(self):
        payload = fixture(); dependency(payload)
        scope = dict(schema_version='confirmed_reference_scope/v1', title='合成范围',
            identity=dict(file_id='source-file', exact=dict(doc_id='source-doc', active_parse_run_id='parse', active_projection_id='projection')),
            ranges=[dict(chunk_id='chunk', unit_id='unit', start=0, end=2, text_hash='a'*64, page_no=1, order=0)],
            clauses=[dict(title='合成条款', chunk_ids=['chunk'], pages=[1])], scope_hash='b'*64)
        payload['version']['output_schema']['result_contract']['checks'] = [dict(references=[dict(doc_id='source-doc', confirmed_scope=scope)])]
        payload['version']['skill_config'] = dict(packet_execution=dict(mode='per_check_packet/v2'),
            judgement_policy=dict(authoring_checkpoint_ref=dict(id='checkpoint', hash='old', source_description_ref={'hash':'source'},
                general_policy_version='1', platform_policy_version='1'), checks={'check':dict(reference_refs=['source-doc'])}))
        return payload

    def test_packet_local_identities_and_audit_do_not_change_content_hash(self):
        source=self.packet_payload(); target=deepcopy(source)
        target['dependencies'][0]['source_refs']['doc_id']='target-doc'
        selector=target['version']['output_schema']['result_contract']['checks'][0]['references'][0]
        selector['doc_id']='target-doc';scope=selector['confirmed_scope']
        scope['identity']=dict(file_id='target-file', exact=dict(doc_id='target-doc',active_parse_run_id='target-parse',active_projection_id='target-projection'),document_ir_hash='target-ir')
        scope['scope_hash']='c'*64;scope['ranges'][0].update(chunk_id='target-chunk',unit_id='target-unit',page_no=4,order=3)
        scope['clauses'][0].update(chunk_ids=['target-chunk'],pages=[4])
        policy=target['version']['skill_config']['judgement_policy']
        policy['checks']['check']['reference_refs']=['target-doc']
        policy['authoring_checkpoint_ref'].update(id='target-checkpoint',hash='target',source_description_ref={'hash':'target'})
        self.assertEqual(general_skill_content_hash(source),general_skill_content_hash(target))
        audit=deepcopy(source);audit['version']['skill_config']['judgement_policy']['authoring_checkpoint_ref']['id']='another'
        self.assertEqual(general_skill_content_hash(source),general_skill_content_hash(audit))

    def test_packet_originals_clause_membership_and_policy_versions_are_content(self):
        source=self.packet_payload()
        for mutation in ('text_hash','title','range_end','policy_version','dependency'):
            with self.subTest(mutation=mutation):
                changed=deepcopy(source)
                scope=changed['version']['output_schema']['result_contract']['checks'][0]['references'][0]['confirmed_scope']
                if mutation=='text_hash':scope['ranges'][0]['text_hash']='d'*64
                elif mutation=='title':scope['clauses'][0]['title']='另一条款'
                elif mutation=='range_end':scope['ranges'][0]['end']=3
                elif mutation=='dependency':changed['dependencies'][0]['content_hash']=sha256_uri(b'changed')
                else:changed['version']['skill_config']['judgement_policy']['authoring_checkpoint_ref']['platform_policy_version']='2'
                self.assertNotEqual(general_skill_content_hash(source),general_skill_content_hash(changed))

    def bridge_payload(self):
        payload = fixture()
        meta = payload['version']['authoring_meta']
        meta['form_source'] = bridge_form_source()
        payload['version']['authoring_bundle'] = {'authoring_meta': deepcopy(meta)}
        return payload

    def test_bridge_source_and_bundle_mirror_separate_content_from_audit(self):
        payload = self.bridge_payload()
        projected = project_general_skill_content(payload)['version']
        for meta in (projected['authoring_meta'], projected['authoring_bundle']['authoring_meta']):
            source = meta['form_source']
            self.assertEqual(source['runtime_bridge'], {'schema_version': 'authoring_runtime_bridge/v1'})
            self.assertNotIn('session_id', source)
        before = general_skill_content_hash(payload)
        for meta in (payload['version']['authoring_meta'], payload['version']['authoring_bundle']['authoring_meta']):
            meta['form_source']['session_id'] = 'another-session'
            for field in ('generation_key', 'checkpoint_id', 'checkpoint_hash'):
                meta['form_source']['runtime_bridge'][field] = 'another-' + field
                self.assertEqual(before, general_skill_content_hash(payload))

    def test_workspace_root_stays_local_in_saved_version_and_bundle_mirror(self):
        payload = self.bridge_payload()
        metas = (payload['version']['authoring_meta'], payload['version']['authoring_bundle']['authoring_meta'])
        for meta in metas:
            meta['form_source'].pop('runtime_bridge')
        before = general_skill_content_hash(payload)
        for meta in metas:
            meta['form_source']['workspace_root_id'] = 'source-instance-only'
        self.assertEqual(before, general_skill_content_hash(payload))
        projected = project_general_skill_content(payload)['version']
        for meta in (projected['authoring_meta'], projected['authoring_bundle']['authoring_meta']):
            self.assertNotIn('workspace_root_id', meta['form_source'])

    def test_bridge_presence_and_schema_change_content_in_each_mirror(self):
        original = self.bridge_payload()
        for mirror in (False, True):
            for action in ('remove', 'schema'):
                with self.subTest(mirror=mirror, action=action):
                    changed = deepcopy(original)
                    version = changed['version']
                    source = (version['authoring_bundle']['authoring_meta'] if mirror else version['authoring_meta'])['form_source']
                    if action == 'remove':
                        source.pop('runtime_bridge')
                    else:
                        source['runtime_bridge']['schema_version'] = 'authoring_runtime_bridge/v2'
                    self.assertNotEqual(general_skill_content_hash(original), general_skill_content_hash(changed))

    def test_bridge_unknown_fields_and_malformed_structure_fail_closed(self):
        for mirror in (False, True):
            for invalid in (None, [], 'bridge', {}, {'schema_version': 1}, {'schema_version': ''}):
                with self.subTest(mirror=mirror, invalid=invalid):
                    payload = self.bridge_payload()
                    version = payload['version']
                    meta = version['authoring_bundle']['authoring_meta'] if mirror else version['authoring_meta']
                    meta['form_source']['runtime_bridge'] = invalid
                    self.assert_rejected(payload, 'object_required' if not isinstance(invalid, dict) else 'bridge_schema_invalid')
            for unknown in ('future', False, 0, [], {}):
                with self.subTest(mirror=mirror, unknown=unknown):
                    payload = self.bridge_payload()
                    version = payload['version']
                    meta = version['authoring_bundle']['authoring_meta'] if mirror else version['authoring_meta']
                    meta['form_source']['runtime_bridge']['future_required'] = unknown
                    self.assert_rejected(payload, 'unknown_field')

    def test_archive_history_and_previous_status_are_host_metadata(self):
        before = fixture()
        after = deepcopy(before)
        after["skill"].update(archived_from_status="draft", lifecycle_history=[
            {"action": "archive", "actor": "owner", "at": "now", "from_status": "draft"}])
        self.assertEqual(general_skill_content_hash(before), general_skill_content_hash(after))
        projected = project_general_skill_content(after)["skill"]
        self.assertNotIn("archived_from_status", projected)
        self.assertNotIn("lifecycle_history", projected)

    def assert_rejected(self, payload, code):
        with self.assertRaises(ContentReleaseError) as raised:
            project_general_skill_content(payload)
        self.assertEqual(raised.exception.code, "general_skill_" + code)

    def test_host_ids_times_and_derived_patterns_do_not_drift(self):
        before = fixture()
        after = deepcopy(before)
        after["skill"].update(skill_id="target", created_at="now", owner_user_id="target")
        after["version"].update(skill_version_id="target-version", package_id="target-package",
            snapshot_path="/target/storage", generated_at=None, is_published=1, runtime_status="ready")
        after["version"]["authoring_meta"].update(general_authoring_draft_id="new", request_id="new",
            model_id="other", provider_id="other", config_version=3, generated_at="now")
        after["version"]["output_schema"]["skill_meta"].update(detected_patterns=["new"], detected_at="now", pattern_source="new")
        self.assertEqual(general_skill_content_hash(before), general_skill_content_hash(after))

    def test_behavior_changes_always_change_hash(self):
        original = fixture()
        def change(payload, field, value):
            payload["version"][field] = value
        mutations = [
            lambda p: change(p, "logic_notes", "检查原字。\n保持  内部空白。\n"),
            lambda p: change(p, "logic_notes", "检查原文。\n保持 内部空白。\n"),
            lambda p: p["version"]["output_schema"]["skill_meta"].update(declared_patterns=["summarize"]),
            lambda p: p["version"]["output_schema"]["result_contract"].update(checks=["B", "A"]),
            lambda p: p["version"]["authoring_meta"].update(evidence_required=True),
            lambda p: p["version"]["authoring_meta"].update(schema_version="manual"),
            lambda p: change(p, "tool_runtime_tools", ["read_file"]),
            lambda p: change(p, "agent_policy", {"required": True}),
            lambda p: change(p, "evidence_convergence", {"enabled": True}),
            lambda p: p["version"]["skill_config"].update(table_review_contract={"checks": ["new"]}),
            lambda p: p["version"]["skill_config"].update(flag=False),
            lambda p: p["version"]["skill_config"].update(flag=0),
            lambda p: p["version"]["skill_config"].update(flag=[]),
        ]
        for mutate in mutations:
            with self.subTest(mutation=mutations.index(mutate)):
                changed = deepcopy(original)
                mutate(changed)
                self.assertNotEqual(general_skill_content_hash(original), general_skill_content_hash(changed))

    def test_only_terminal_lf_is_normalized(self):
        original = fixture()
        after = deepcopy(original)
        after["version"]["logic_notes"] += "\n\n"
        self.assertEqual(general_skill_content_hash(original), general_skill_content_hash(after))
        for suffix in ("\r", "\r\n", " ", "\t"):
            with self.subTest(suffix=suffix):
                after["version"]["logic_notes"] = original["version"]["logic_notes"] + suffix
                self.assertNotEqual(general_skill_content_hash(original), general_skill_content_hash(after))

    def test_unknown_fields_including_false_and_skill_meta_are_not_erased(self):
        for item in ("new", False, 0, [], {}):
            for parent in ("skill", "version", "authoring_meta", "skill_meta"):
                with self.subTest(item=item, parent=parent):
                    payload = fixture()
                    target = payload[parent] if parent in {"skill", "version"} else payload["version"][parent] if parent == "authoring_meta" else payload["version"]["output_schema"][parent]
                    target["future_required"] = item
                    self.assert_rejected(payload, "unknown_field")

    def test_arbitrary_frontmatter_and_uuids_in_body_remain_content(self):
        payload = fixture()
        original = general_skill_content_hash(payload)
        payload["version"]["logic_notes"] = "---\nname: author\ncustom: true\n---\n" + payload["version"]["logic_notes"]
        self.assertNotEqual(original, general_skill_content_hash(payload))
        original = general_skill_content_hash(payload)
        payload["version"]["logic_notes"] += "\nsource-doc"
        self.assertNotEqual(original, general_skill_content_hash(payload))

    def test_exact_deep_agent_shell_is_removed_once_with_proof(self):
        payload = fixture()
        payload["version"]["runtime_mode"] = "deep_agent"
        header = "---\nname: 普通审核\nexecution_profile: general_flexible\nruntime_mode: deep_agent\nexecution_protocol: code_block_v1\n---\n\n"
        payload["bundle_files"] = [{"path": "SKILL.md", "size_bytes": 3, "sha256": sha256_uri(b"raw")}]
        original = general_skill_content_hash(payload)
        payload["version"]["logic_notes"] = header + payload["version"]["logic_notes"]
        payload["host_generated_header"] = {"generator": "general_authoring_service._apply_deep_agent_skill/v1"}
        self.assertEqual(original, general_skill_content_hash(payload))
        payload["version"]["logic_notes"] = header + payload["version"]["logic_notes"]
        self.assertNotEqual(original, general_skill_content_hash(payload))
        payload["version"]["logic_notes"] = payload["version"]["logic_notes"].replace("name: 普通审核", "name: wrong", 1)
        self.assert_rejected(payload, "header_mismatch")

    def test_default_shell_never_normalizes_and_missing_proof_preserves_it(self):
        payload = fixture()
        payload["host_generated_header"] = {"generator": "general_authoring_service._apply_deep_agent_skill/v1"}
        self.assert_rejected(payload, "header_proof_invalid")

    def test_known_kb_references_map_and_dependency_content_is_versioned(self):
        payload = fixture()
        dependency(payload)
        payload["version"]["skill_config"]["kb_scope"] = {"doc_ids": ["source-doc"], "collection_ids": []}
        original = general_skill_content_hash(payload)
        payload["dependencies"][0]["source_refs"] = {"doc_id": "target-doc", "file_id": "target-file"}
        payload["version"]["skill_config"]["kb_scope"]["doc_ids"] = ["target-doc"]
        self.assertEqual(original, general_skill_content_hash(payload))
        payload["dependencies"][0]["content_hash"] = sha256_uri(b"next exact version")
        self.assertNotEqual(original, general_skill_content_hash(payload))
        payload["version"]["skill_config"]["kb_scope"]["doc_ids"] = ["unmapped"]
        self.assert_rejected(payload, "dependency_reference_missing")

    def test_batch_intent_entry_map_without_erasing_dependency_version(self):
        payload = fixture()
        dependency(payload, family="general_workflow_v2", key="skill:batch")
        meta = payload["version"]["authoring_meta"]
        meta.update(table_batch_intent={"draft_id": "source-draft"},
            table_batch_entry={"skill_id": "source-batch", "skill_version_id": "source-batch-version", "editor_url": "old", "editor_kind": "workflow_v2"})
        original = general_skill_content_hash(payload)
        payload["dependencies"][0]["source_refs"] = {"skill_id": "target-batch", "skill_version_id": "target-version"}
        meta.update(table_batch_intent={"draft_id": "target-draft"},
            table_batch_entry={"skill_id": "target-batch", "skill_version_id": "target-version", "editor_url": "new", "editor_kind": "workflow_v2"})
        self.assertEqual(original, general_skill_content_hash(payload))
        payload["dependencies"][0]["content_hash"] = sha256_uri(b"new batch")
        self.assertNotEqual(original, general_skill_content_hash(payload))

    def test_incomplete_or_unrelated_batch_dependency_is_rejected(self):
        payload = fixture()
        payload["version"]["authoring_meta"]["table_batch_intent"] = {"draft_id": "source"}
        self.assert_rejected(payload, "batch_dependency_incomplete")
        payload = fixture()
        dependency(payload, family="general_workflow_v2", key="skill:unrelated")
        self.assert_rejected(payload, "batch_dependency_incomplete")

    def test_logical_reference_does_not_rewrite_body_or_unknown_config(self):
        payload = fixture()
        dependency(payload)
        payload["version"]["logic_notes"] += "source-doc"
        payload["version"]["skill_config"]["custom_business_text"] = "source-doc"
        original = general_skill_content_hash(payload)
        payload["dependencies"][0]["source_refs"]["doc_id"] = "target-doc"
        self.assertEqual(original, general_skill_content_hash(payload))
        payload["version"]["skill_config"]["custom_business_text"] = "target-doc"
        self.assertNotEqual(original, general_skill_content_hash(payload))

    def test_missing_fields_and_unsupported_profiles_fail(self):
        for key in ("tool_runtime_tools", "launch_contract", "evidence_convergence", "authoring_meta"):
            payload = fixture()
            del payload["version"][key]
            self.assert_rejected(payload, "field_required")
        payload = fixture()
        payload["skill"]["execution_profile"] = "medical_strict"
        self.assert_rejected(payload, "profile_unsupported")
        payload = fixture()
        payload["skill"]["domain_engine"] = "clinical"
        self.assert_rejected(payload, "profile_unsupported")
        payload = fixture()
        payload["version"]["runtime_adapter"] = "clinical_case"
        self.assert_rejected(payload, "runtime_unsupported")
        payload = fixture()
        payload["version"]["runtime_mode"] = "general_workflow_v2"
        self.assert_rejected(payload, "runtime_unsupported")

    def test_binding_semantics_and_order(self):
        payload = fixture()
        dependency(payload)
        dependency(payload, key="kb:second")
        # Source references may not ambiguously name two logical docs.
        payload["dependencies"][1]["source_refs"] = {"doc_id": "second"}
        original = general_skill_content_hash(payload)
        payload["bindings"].reverse()
        payload["dependencies"].reverse()
        self.assertEqual(original, general_skill_content_hash(payload))
        payload["bindings"][0]["enabled"] = True
        self.assertNotEqual(original, general_skill_content_hash(payload))
        for field, value in (("role", "sample"), ("scope", "global"), ("enabled", 1)):
            changed = deepcopy(payload)
            changed["bindings"][0][field] = value
            self.assert_rejected(changed, "binding_unsupported")
        payload["bindings"].pop()
        self.assert_rejected(payload, "dependency_bindings_incomplete")

    def test_forbidden_model_provider_credentials_and_external_dependencies(self):
        for field, value, code in (("model_id", "MiniMax-M2.7", "forbidden_model"),
            ("model_alias", "https://api.minimax.io/v1", "forbidden_provider"),
            ("api_key", "secret-fixture", "credential_forbidden")):
            payload = fixture()
            payload["version"]["authoring_meta"][field] = value
            self.assert_rejected(payload, code)
        for field in ("external_operations", "data_source_scope", "frozen_dependencies"):
            payload = fixture()
            payload["version"]["skill_config"][field] = [{"id": "source"}]
            self.assert_rejected(payload, "dependency_unsupported")


class GeneralSkillArchiveTests(unittest.TestCase):
    def assert_archive_error(self, archive, code):
        with self.assertRaises(ContentReleaseError) as raised:
            validate_content_archive(archive)
        self.assertEqual(raised.exception.code, code)

    def test_binary_pdf_xlsx_png_and_null_bytes_roundtrip(self):
        bundle = {"docs/source.pdf": b"%PDF-1.4\n\x00\xff", "forms/input.xlsx": b"PK\x03\x04\x00\xfe",
            "images/ref.png": b"\x89PNG\r\n\x1a\n\x00\xff", "raw/null.bin": bytes(range(256))}
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            archive = write_archive(root, bundle=bundle)
            validated = extract_validated_content_archive(archive, root / "out")
            for path, data in bundle.items():
                self.assertEqual((root / "out/payload/general/fixture/bundle" / path).read_bytes(), data)
            self.assertEqual(validated.manifest["assets"][0]["family"], "general_skill")

    def test_deep_header_requires_matching_original_bundle(self):
        payload = fixture()
        payload["version"]["runtime_mode"] = "deep_agent"
        payload["version"]["logic_notes"] = "---\nname: 普通审核\nexecution_profile: general_flexible\nruntime_mode: deep_agent\nexecution_protocol: code_block_v1\n---\n\ncheck\n"
        payload["host_generated_header"] = {"generator": "general_authoring_service._apply_deep_agent_skill/v1"}
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            archive = write_archive(root, payload, {"SKILL.md": payload["version"]["logic_notes"].encode()})
            validate_content_archive(archive)
            archive = write_archive(root, payload, {"SKILL.md": b"unrelated"})
            self.assert_archive_error(archive, "general_skill_header_bundle_mismatch")

    def test_capability_required_and_target_advertises_complete_pr4_owner(self):
        from app.services.content_deployment_service import CONTENT_RELEASE_SCHEMA_CAPABILITIES
        self.assertIn(GENERAL_SKILL_CAPABILITY, CONTENT_RELEASE_SCHEMA_CAPABILITIES)
        with tempfile.TemporaryDirectory() as raw:
            archive = write_archive(Path(raw), mutate_manifest=lambda m: m["target_requirements"].update(schema_capabilities=["content_release_v1"]))
            self.assert_archive_error(archive, "general_skill_target_capability_required")

    def test_inner_hash_checked_even_with_valid_outer_checksums(self):
        def override(data):
            key = "payload/general/fixture/asset.json"
            payload = json.loads(data[key])
            payload["version"]["logic_notes"] += "changed"
            data[key] = canonical_json_bytes(payload)
        with tempfile.TemporaryDirectory() as raw:
            archive = write_archive(Path(raw))
            self.rewrite(archive, override, recompute=True)
            self.assert_archive_error(archive, "general_skill_content_hash_mismatch")

    @staticmethod
    def rewrite(archive, mutate, recompute=False):
        with zipfile.ZipFile(archive) as package:
            data = {info.filename: package.read(info) for info in package.infolist()}
        mutate(data)
        if recompute:
            manifest = json.loads(data["manifest.json"])
            manifest["files"] = sorted([{"path": name, "size_bytes": len(value), "sha256": sha256_uri(value)}
                for name, value in data.items() if name.startswith("payload/")], key=lambda i: i["path"])
            manifest["manifest_hash"] = manifest_hash(manifest)
            data["manifest.json"] = canonical_json_bytes(manifest)
            data["CHECKSUMS.json"] = canonical_json_bytes(build_checksums(manifest["files"]))
        with zipfile.ZipFile(archive, "w") as package:
            for key, value in data.items():
                package.writestr(key, value)

    def test_extra_missing_or_changed_original_bundle_rejected(self):
        for mode, code in (("extra", "general_skill_bundle_inventory_mismatch"),
            ("missing", "general_skill_bundle_inventory_mismatch"), ("changed", "general_skill_bundle_bytes_mismatch")):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as raw:
                archive = write_archive(Path(raw), bundle={"original.bin": b"original"})
                def mutate(data):
                    key = "payload/general/fixture/bundle/original.bin"
                    if mode == "extra":
                        data["payload/general/fixture/bundle/extra.bin"] = b"extra"
                    elif mode == "missing":
                        del data[key]
                    else:
                        data[key] = b"changed!"
                self.rewrite(archive, mutate, recompute=True)
                self.assert_archive_error(archive, code)

    def test_dependency_version_mismatch_and_missing_packaged_dependency(self):
        payload = fixture()
        dependency(payload)
        with tempfile.TemporaryDirectory() as raw:
            archive = write_archive(Path(raw), payload, mutate_manifest=lambda m: m["assets"][1].update(content_hash=sha256_uri(b"drift")))
            # Recompute the state hash as an attacker with transport access could.
            def mutate(data):
                manifest = json.loads(data["manifest.json"])
                manifest["desired_state_hash"] = desired_state_hash(manifest["assets"])
                data["manifest.json"] = canonical_json_bytes(manifest)
            self.rewrite(archive, mutate, recompute=True)
            self.assert_archive_error(archive, "general_skill_dependency_content_mismatch")
            archive = write_archive(Path(raw), payload)
            def missing(data):
                manifest = json.loads(data["manifest.json"])
                manifest["assets"].pop()
                manifest["desired_state_hash"] = desired_state_hash(manifest["assets"])
                data["manifest.json"] = canonical_json_bytes(manifest)
            self.rewrite(archive, missing, recompute=True)
            self.assert_archive_error(archive, "manifest_dependency_asset_missing")

    def test_paths_symlink_duplicates_and_transport_tampering(self):
        for path in ("../escape", "/escape", "payload//alias", "payload/./alias", "payload/back\\slash"):
            with self.subTest(path=path), tempfile.TemporaryDirectory() as raw:
                archive = write_archive(Path(raw))
                with zipfile.ZipFile(archive, "a") as package:
                    package.writestr(path, b"x")
                self.assert_archive_error(archive, "archive_path_unsafe")
        for mode, code in (("duplicate", "archive_duplicate_path"), ("symlink", "archive_symlink_forbidden"),
            ("hash", "archive_payload_hash_mismatch"), ("checksums", "checksums_manifest_mismatch")):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as raw:
                archive = write_archive(Path(raw), bundle={"raw.bin": b"original"})
                if mode in {"hash", "checksums"}:
                    self.rewrite(archive, lambda data: data.update({"payload/general/fixture/bundle/raw.bin": b"tampered"})
                        if mode == "hash" else data.update({"CHECKSUMS.json": b'{"schema_version":"yxdp2_content_checksums/v1","files":[]}'}))
                else:
                    with zipfile.ZipFile(archive, "a") as package, warnings.catch_warnings():
                        warnings.simplefilter("ignore", UserWarning)
                        info = zipfile.ZipInfo("payload/link" if mode == "symlink" else "manifest.json")
                        if mode == "symlink":
                            info.create_system = 3
                            info.external_attr = (stat.S_IFLNK | 0o777) << 16
                        package.writestr(info, b"x")
                self.assert_archive_error(archive, code)

    def test_archive_quotas(self):
        with tempfile.TemporaryDirectory() as raw:
            archive = write_archive(Path(raw), bundle={"blob.bin": b"x" * 8000})
            for limits, code in (({"max_archive_bytes": 1}, "archive_too_large"),
                ({"max_file_count": 1}, "archive_file_count_exceeded"),
                ({"max_file_bytes": 1}, "archive_file_too_large"),
                ({"max_total_expanded_bytes": 1}, "archive_expanded_size_exceeded"),
                ({"max_compression_ratio": 2}, "archive_compression_ratio_exceeded")):
                with self.subTest(limits=limits), self.assertRaises(ContentReleaseError) as raised:
                    validate_content_archive(archive, **limits)
                self.assertEqual(raised.exception.code, code)

    def test_source_provenance_rejects_paths_credentials_and_old_proof(self):
        for value, code in (({"snapshot_path": "/source/private"}, "source_path_forbidden"),
            ({"api_key": "fixture"}, "credential_forbidden"), ({"proof": {"passed": True}}, "source_authorization_forbidden")):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as raw:
                archive = write_archive(Path(raw))
                self.rewrite(archive, lambda data: data.update({"payload/general/fixture/source-provenance.json": canonical_json_bytes(value)}), recompute=True)
                self.assert_archive_error(archive, "general_skill_" + code)

    def test_environment_file_and_literal_credential_are_rejected(self):
        payload = fixture()
        payload["bundle_files"] = [{"path": ".env", "size_bytes": 1, "sha256": sha256_uri(b"x")}]
        with self.assertRaises(ContentReleaseError) as raised:
            project_general_skill_content(payload)
        self.assertEqual(raised.exception.code, "general_skill_environment_file_forbidden")
        with tempfile.TemporaryDirectory() as raw:
            archive = write_archive(Path(raw), bundle={"config.py": b'API_KEY = "fixture-secret"'})
            self.assert_archive_error(archive, "general_skill_credential_forbidden")

    def test_bundle_forbidden_declaration_rejected(self):
        with tempfile.TemporaryDirectory() as raw:
            archive = write_archive(Path(raw), bundle={"skill.pkg.json": b'{"model":"MiniMax-M2.7"}'})
            self.assert_archive_error(archive, "general_skill_forbidden_model")

    def test_selection_schema_keeps_general_and_rejects_retired_family(self):
        from app.api.v1.skill_assets import ContentReleaseSelectionRequest
        self.assertEqual(ContentReleaseSelectionRequest(family="general_skill", skill_id="s", skill_version_id="v").family, "general_skill")
        with self.assertRaises(ValueError):
            ContentReleaseSelectionRequest(family="clinical_method_bundle", skill_id="s", skill_version_id="v")

    def test_missing_inner_files_bad_json_unknown_field_and_prefix_overlap(self):
        for mode, code in (("missing", "general_skill_payload_files_missing"),
            ("json", "general_skill_payload_json_invalid"), ("field", "general_skill_unknown_field")):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as raw:
                archive = write_archive(Path(raw))
                def mutate(data):
                    key = "payload/general/fixture/asset.json"
                    if mode == "missing":
                        del data[key]
                    elif mode == "json":
                        data[key] = b"invalid"
                    else:
                        payload = json.loads(data[key]); payload["necessary_future_field"] = True
                        data[key] = canonical_json_bytes(payload)
                self.rewrite(archive, mutate, recompute=True)
                self.assert_archive_error(archive, code)
        payload = fixture()
        dependency(payload)
        with tempfile.TemporaryDirectory() as raw:
            archive = write_archive(Path(raw), payload,
                mutate_manifest=lambda m: m["assets"][1].update(payload_prefix="payload/general/fixture/child"))
            self.assert_archive_error(archive, "general_skill_payload_prefix_overlap")

    def test_repo_validator_never_imports_code_from_supplied_delivery_data(self):
        from tests.unit.test_offline_delivery_acceptance_packaging import OfflineDeliveryAcceptancePackagingTests
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            OfflineDeliveryAcceptancePackagingTests()._write_minimal_delivery(root, missing_release_payload=set())
            shared = root / "scripts/lib/content-release-validator"
            for parent in ("app", "app/core", "app/services"):
                (shared / parent).mkdir(parents=True, exist_ok=True)
                (shared / parent / "__init__.py").write_text("raise AssertionError('imported supplied delivery data')")
            (shared / "app/services/general_skill_release_codec.py").touch()
            archive = write_archive(root)
            manifest = validate_content_archive(archive).manifest
            import hashlib
            checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
            sidecar = root / "release.zip.sha256"
            sidecar.write_text(checksum + "  release.zip\n")
            path = root / "DEPLOYMENT_MANIFEST.json"
            outer = json.loads(path.read_text())
            outer["content_release"] = {
                "package": archive.name, "package_sha256": checksum, "checksum_file": sidecar.name,
                "checksum_file_sha256": hashlib.sha256(sidecar.read_bytes()).hexdigest(),
                **{key: manifest[key] for key in ("release_id", "target_environment_key", "desired_state_hash", "manifest_hash")},
                "target_git_commit_sha": manifest["target_requirements"]["git_commit_sha"],
                "schema_capabilities": manifest["target_requirements"]["schema_capabilities"],
            }
            path.write_text(json.dumps(outer))
            result = subprocess.run(["bash", str(ROOT / "scripts/validate_offline_delivery_dir.sh"),
                "--delivery-dir", str(root), "--report-dir", str(root / "reports"), "--allow-unprovable-release"],
                capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(json.loads(result.stdout[result.stdout.index("{"):])["ok"])

    def test_offline_and_backend_use_identical_rules_in_standalone_delivery(self):
        # Execute the actual shell's Python function in a clean stdlib process,
        # with only the three files shipped by prepare_hospital_offline_delivery.
        script = (ROOT / "scripts/validate_offline_delivery_dir.sh").read_text()
        python = script.split("<<'PY' || status=$?\n", 1)[1].split("\nPY\n", 1)[0]
        tree = ast.parse(python)
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "validate_content_release_package")
        for mode in ("valid", "hash", "inner", "capability", "extra", "symlink", "duplicate"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as raw:
                root = Path(raw)
                shared = root / "scripts/lib/content-release-validator"
                for parent in ("app", "app/core", "app/services"):
                    (shared / parent).mkdir(parents=True, exist_ok=True)
                    (shared / parent / "__init__.py").touch()
                for rel in ("app/core/forbidden_models.py", "app/services/content_release_contract.py", "app/services/general_skill_release_codec.py"):
                    shutil.copyfile(ROOT / "backend" / rel, shared / rel)
                archive = write_archive(root)
                if mode == "hash":
                    self.rewrite(archive, lambda data: data.update({"payload/general/fixture/source-provenance.json": b"xxxxxxxx"}))
                elif mode == "inner":
                    def mutate(data):
                        key = "payload/general/fixture/asset.json"
                        payload = json.loads(data[key]); payload["version"]["output_schema"]["skill_meta"]["unknown"] = True
                        data[key] = canonical_json_bytes(payload)
                    self.rewrite(archive, mutate, recompute=True)
                elif mode == "capability":
                    archive = write_archive(root, mutate_manifest=lambda m: m["target_requirements"].update(schema_capabilities=["content_release_v1"]))
                elif mode == "extra":
                    self.rewrite(archive, lambda data: data.update({"payload/general/fixture/unknown": b"extra"}), recompute=True)
                elif mode in {"symlink", "duplicate"}:
                    with zipfile.ZipFile(archive, "a") as package, warnings.catch_warnings():
                        warnings.simplefilter("ignore", UserWarning)
                        info = zipfile.ZipInfo("payload/link" if mode == "symlink" else "manifest.json")
                        if mode == "symlink": info.external_attr = (stat.S_IFLNK | 0o777) << 16
                        package.writestr(info, b"x")
                try:
                    validate_content_archive(archive)
                    expected = "OK"
                except ContentReleaseError as exc:
                    expected = exc.code
                runner = root / "check.py"
                runner.write_text("import sys\nfrom pathlib import Path\nshared_validator_root = Path(sys.argv[1])\n" + ast.unparse(function) +
                    "\ntry:\n validate_content_release_package(Path(sys.argv[2]))\n print('OK')\nexcept ValueError as exc:\n print(str(exc))\n")
                env = {key: value for key, value in os.environ.items() if key not in {"PYTHONPATH", "PG_DSN", "TEST_PG_DSN"}}
                result = subprocess.run([sys.executable, "-I", str(runner), str(shared), str(archive)], env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), expected)
                self.assertIn('general_skill_release_codec', (ROOT / 'scripts/prepare_hospital_offline_delivery.sh').read_text())
