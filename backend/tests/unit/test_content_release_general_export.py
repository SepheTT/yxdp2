"""Exact source export, with public synthetic content and no model calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch

from app.core.config import get_settings
from app.core.database import dumps_json, get_conn, init_db
from app.services import content_release_service as service
from app.services.content_release_contract import ContentReleaseError, canonical_json_bytes, sha256_uri, validate_content_archive
from app.services.user_table_review import definition
from tests.unit.test_general_skill_release_codec import bridge_form_source, fixture


def rows(mode="default"):
    payload = fixture()
    skill = dict(payload["skill"], skill_id="source-skill")
    skill.update(skill_category="general", applicable_review_type="general", skill_scope="general")
    version = {key + "_json" if isinstance(value, (dict, list)) or key in {
        "launch_contract", "evidence_convergence", "agent_policy"} else key:
        dumps_json(value) if isinstance(value, (dict, list)) else value
        for key, value in payload["version"].items()}
    version.update(skill_id=skill["skill_id"], skill_version_id="source-version", is_published=1,
                   runtime_mode=mode, runtime_adapter="deep_agent" if mode == "deep_agent" else None,
                   version_label="v1", authoring_source="manual", pack_format="native_json")
    if mode == "deep_agent":
        skill["skill_kind"] = "package"
    return skill, version


def snapshot(root, skill, version, bundle=None):
    directory = root / "skill-snapshots" / skill["skill_id"] / version["skill_version_id"]
    directory.mkdir(parents=True, exist_ok=True)
    manifest = dict(skill_id=skill["skill_id"], version_id=version["skill_version_id"], snapshot_version="1.0",
                    source_files=[], compiled_files=[], bundle_files=[], bundle_root_path=str(directory / "bundle"))
    for key in ("logic_notes", "input_schema", "output_schema", "skill_config", "authoring_meta", "compiled_dsl"):
        value = version.get(key + "_json", version.get(key))
        if value is None:
            continue
        data = value.encode() if isinstance(value, str) else canonical_json_bytes(value)
        name = key + (".txt" if key == "logic_notes" else ".json")
        folder = "compiled" if key == "compiled_dsl" else "source"
        (directory / folder).mkdir(exist_ok=True)
        (directory / folder / name).write_bytes(data)
        manifest[folder + "_files"].append(dict(name=name, size=len(data), sha256=sha256_uri(data)[7:]))
    for path, data in (bundle or {}).items():
        target = directory / "bundle" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        manifest["bundle_files"].append(dict(path=path, size=len(data), sha256=sha256_uri(data)[7:]))
    hashes = sorted(item["sha256"] for group in ("source_files", "compiled_files", "bundle_files") for item in manifest[group])
    version["snapshot_digest"] = manifest["content_digest"] = sha256_uri("|".join(hashes).encode())
    (directory / "manifest.json").write_bytes(canonical_json_bytes(manifest))
    return directory


class GeneralExportTests(unittest.TestCase):
    def test_bridge_source_export_preserves_both_transport_mirrors(self):
        meta = json.loads(self.version['authoring_meta_json'])
        meta['form_source'] = bridge_form_source()
        self.version['authoring_meta_json'] = dumps_json(meta)
        self.version['authoring_bundle_json'] = dumps_json({'authoring_meta': deepcopy(meta)})
        snapshot(self.root, self.skill, self.version)
        item = self.export()[0]
        payload = json.loads(item.files[item.manifest['payload_prefix'] + '/asset.json'])
        for value in (payload['version']['authoring_meta'], payload['version']['authoring_bundle']['authoring_meta']):
            self.assertEqual(value['form_source'], bridge_form_source())

    def test_reference_snapshots_are_host_only_in_both_transport_mirrors(self):
        meta = json.loads(self.version['authoring_meta_json'])
        meta.update(reference_basis={'doc_id':'local-only'}, published_reference_basis={'file_id':'local-only'})
        self.version['authoring_meta_json'] = dumps_json(meta)
        self.version['authoring_bundle_json'] = dumps_json({'authoring_meta':deepcopy(meta)})
        snapshot(self.root, self.skill, self.version)
        item = service._portable_general_skill(None,self.selection,knowledge=[],bindings=[],exported_at='test')
        payload=json.loads(item.files[item.manifest['payload_prefix']+'/asset.json'])
        for value in (payload['version']['authoring_meta'],payload['version']['authoring_bundle']['authoring_meta']):
            self.assertNotIn('reference_basis',value);self.assertNotIn('published_reference_basis',value)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        settings = replace(get_settings(), storage_root=self.root, skill_asset_repo_root=self.root / "releases")
        for owner in (service, __import__("app.services.skill_snapshot_service", fromlist=["get_settings"])):
            p = patch.object(owner, "get_settings", return_value=settings)
            p.start(); self.addCleanup(p.stop)
        self.skill, self.version = rows()
        self.directory = snapshot(self.root, self.skill, self.version)
        self.selection = dict(family="general_skill", skill_id="source-skill", skill_version_id="source-version")
        self.bindings = []
        self.batch_skill = self.batch_version = None
        p = patch.object(service, "_general_rows", side_effect=self.load)
        p.start(); self.addCleanup(p.stop)
        p = patch.object(service, "fetch_all", side_effect=lambda *args: self.bindings)
        p.start(); self.addCleanup(p.stop)
        p = patch.object(service, "fetch_one", side_effect=self.fetch)
        p.start(); self.addCleanup(p.stop)

    def load(self, conn, selection):
        if selection["skill_id"] == self.skill["skill_id"]:
            if not self.version["is_published"]:
                raise ContentReleaseError("skill_version_not_published")
            return deepcopy(self.skill), deepcopy(self.version)
        return deepcopy(self.batch_skill), deepcopy(self.batch_version)

    def fetch(self, conn, query, params):
        if "FROM skills s JOIN skill_versions sv" in query:
            return {**self.batch_skill, **self.batch_version}
        return None

    def export(self):
        return service._resolve_general_release_closure(None, self.selection, exported_at="2026-10-09")[0]

    def assert_error(self, code):
        with self.assertRaises(ContentReleaseError) as raised:
            self.export()
        self.assertEqual(raised.exception.code, code)

    def batch(self):
        self.batch_skill, self.batch_version = rows()
        self.batch_skill.update(skill_id="batch", skill_code="batch", skill_kind="workflow")
        self.batch_version.update(skill_id="batch", skill_version_id="batch-v1", runtime_mode="workflow", runtime_adapter="workflow_v2")
        graph = definition("原说明", reviewer={"skill_id": self.skill["skill_id"], "skill_version_id": self.version["skill_version_id"], "input_key": "input"})
        graph["frozen_dependencies"] = dict(skills={"judge": dict(skill_id=self.skill["skill_id"],
            skill_version_id=self.version["skill_version_id"], runtime_mode="default", external_write_capable=False)},
            knowledge_scopes={}, model_routes={}, external_operations={})
        self.batch_version["compiled_dsl_json"] = dumps_json(graph)
        snapshot(self.root, self.batch_skill, self.batch_version)
        meta = json.loads(self.version["authoring_meta_json"])
        meta.update(table_batch_intent={"draft_id": "draft"}, table_batch_entry={"skill_id": "batch", "skill_version_id": "batch-v1", "editor_kind": "workflow_v2"})
        # Backlink is a post-snapshot publish hook; the original snapshot stays.
        self.version["authoring_meta_json"] = dumps_json(meta)
        return graph

    def test_default_no_bundle_and_exact_selection(self):
        item = self.export()[0]
        payload = json.loads(item.files[item.manifest["payload_prefix"] + "/asset.json"])
        self.assertEqual(payload["bundle_files"], [])
        self.assertFalse(payload["version"]["authoring_meta"]["evidence_required"])
        self.assertEqual(service._normalize_selection(self.selection)["skill_version_id"], "source-version")
        with self.assertRaises(ContentReleaseError):
            service._normalize_selection(dict(family="general_skill", skill_id="s"))

    def test_binary_bundle_byte_exact(self):
        self.skill, self.version = rows("deep_agent")
        self.directory = snapshot(self.root, self.skill, self.version, {"SKILL.md": self.version["logic_notes"].encode(), "assets/fixture.bin": b"\x00\xff\x80binary"})
        item = self.export()[0]
        self.assertEqual(item.files[item.manifest["payload_prefix"] + "/bundle/assets/fixture.bin"], b"\x00\xff\x80binary")

    def test_missing_snapshot(self):
        (self.directory / "manifest.json").unlink()
        self.assert_error("general_skill_snapshot_required")

    def test_ppi_shaped_contract_retains_all_eight_declarations(self):
        checks = [{"id": f"check_{i}", "label": f"原检查{i}", "roles": ["indication", "dose"] if i == 8 else ["reference"]} for i in range(1, 9)]
        meta = json.loads(self.version["authoring_meta_json"])
        meta.update(table_review_contract={"check_items": checks}, coverage={"required": 8}, evidence_required=True)
        self.version["authoring_meta_json"] = dumps_json(meta)
        self.version["output_schema_json"] = dumps_json({"check_items": checks, "skill_meta": {"declared_patterns": ["review", "evidence"]}})
        snapshot(self.root, self.skill, self.version)
        item = self.export()[0]
        payload = json.loads(item.files[item.manifest["payload_prefix"] + "/asset.json"])
        self.assertEqual(payload["version"]["authoring_meta"]["table_review_contract"]["check_items"], checks)
        self.assertEqual(payload["version"]["output_schema"]["check_items"], checks)
        self.assertTrue(payload["version"]["authoring_meta"]["evidence_required"])

    def test_missing_file(self):
        (self.directory / "source/logic_notes.txt").unlink()
        self.assert_error("general_skill_snapshot_unavailable")

    def test_extra_file(self):
        (self.directory / "source/extra.txt").write_text("extra")
        self.assert_error("general_skill_snapshot_inventory_mismatch")

    def test_byte_hash_mismatch(self):
        (self.directory / "source/logic_notes.txt").write_text("drift")
        self.assert_error("general_skill_snapshot_hash_mismatch")

    def test_bundle_missing_extra_or_changed_bytes_block(self):
        self.skill, self.version = rows("deep_agent")
        for mode, code in (("missing", "general_skill_snapshot_unavailable"),
                           ("extra", "general_skill_snapshot_inventory_mismatch"),
                           ("changed", "general_skill_snapshot_hash_mismatch")):
            with self.subTest(mode=mode):
                import shutil
                shutil.rmtree(self.directory)
                self.directory = snapshot(self.root, self.skill, self.version,
                    {"SKILL.md": self.version["logic_notes"].encode(), "data.bin": b"\x00\xff"})
                path = self.directory / "bundle/data.bin"
                if mode == "missing": path.unlink()
                elif mode == "extra": (self.directory / "bundle/extra.bin").write_bytes(b"x")
                else: path.write_bytes(b"\x00\x00")
                self.assert_error(code)

    def test_deep_agent_requires_original_skill_md(self):
        self.skill, self.version = rows("deep_agent")
        snapshot(self.root, self.skill, self.version)
        self.assert_error("general_skill_bundle_required")

    def test_snapshot_relative_path_escape_is_rejected(self):
        manifest_path = self.directory / "manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        manifest["source_files"][0]["name"] = "../escape"
        manifest_path.write_bytes(canonical_json_bytes(manifest))
        self.assert_error("general_skill_bundle_path_unsafe")

    def test_symlink_rejected(self):
        path = self.directory / "source/logic_notes.txt"
        data = path.read_bytes(); path.unlink()
        target = self.root / "outside"; target.write_bytes(data); path.symlink_to(target)
        self.assert_error("general_skill_snapshot_path_unsafe")

    def test_row_prompt_drift(self):
        self.version["logic_notes"] += "字"
        self.assert_error("general_skill_snapshot_configuration_drift")

    def test_unpublished(self):
        self.version["is_published"] = 0
        self.assert_error("skill_version_not_published")

    def test_unknown_nonempty_field(self):
        self.version["new_behavior_json"] = dumps_json(False)
        self.assert_error("general_skill_unknown_field")

    def test_clinical_masquerade(self):
        self.skill["execution_profile"] = "medical_strict"
        self.assert_error("general_skill_profile_unsupported")

    def test_unsupported_binding(self):
        for role, scope in (("sample", "specific_skill"), ("reference", "global")):
            self.bindings = [dict(doc_id="d", binding_role=role, binding_scope=scope, enabled=True, priority=0)]
            self.assert_error("general_skill_binding_unsupported")

    def test_source_path_and_secret_rejected(self):
        for config in ({"asset_path": "/private/source"}, {"api_key": "private-value"}):
            self.version["agent_policy_json"] = dumps_json(config)
            self.assert_error("general_skill_source_path_forbidden" if "asset_path" in config else "general_skill_credential_forbidden")

    def test_batch_closed_and_source_authorization_removed(self):
        self.batch()
        items = self.export()
        self.assertEqual([item.manifest["family"] for item in items], ["general_skill", "general_workflow_v2"])
        payload = json.loads(next(iter(items[1].files.values())))
        self.assertIsNone(payload["editable_definition"]["frozen_dependencies"])
        self.assertNotIn("model_routes", json.dumps(payload))
        general = json.loads(items[0].files[items[0].manifest["payload_prefix"] + "/asset.json"])
        from app.services.general_skill_release_codec import general_skill_judge_content_hash
        self.assertEqual(payload["judge_dependency"]["content_hash"], general_skill_judge_content_hash(general))

    def test_batch_wrong_frozen_version(self):
        graph = self.batch()
        graph["frozen_dependencies"]["skills"]["judge"]["skill_version_id"] = "wrong"
        self.batch_version["compiled_dsl_json"] = dumps_json(graph)
        self.assert_error("general_skill_batch_judge_mismatch")

    def test_batch_wrong_editable_version(self):
        graph = self.batch()
        graph["nodes"][2]["config"]["body"]["nodes"][1]["config"]["skill_version_id"] = "wrong"
        self.batch_version["compiled_dsl_json"] = dumps_json(graph)
        self.assert_error("general_skill_batch_judge_mismatch")

    def test_batch_unpublished_and_wrong_profile(self):
        self.batch()
        self.batch_version["is_published"] = 0
        self.assert_error("skill_version_not_published")
        self.batch_version["is_published"] = 1
        self.batch_skill["execution_profile"] = "medical_strict"
        self.assert_error("general_skill_batch_profile_unsupported")

    def test_batch_model_route_or_external_authorization_blocks(self):
        for key in ("model_routes", "external_operations", "knowledge_scopes"):
            graph = self.batch()
            graph["frozen_dependencies"][key] = {"unexpected": {"id": "source"}}
            self.batch_version["compiled_dsl_json"] = dumps_json(graph)
            self.assert_error("general_skill_batch_judge_mismatch")

    def test_batch_extra_nested_child(self):
        graph = self.batch()
        graph["nodes"][2]["config"]["body"]["nodes"].append(dict(id="extra", type="skill", config={"skill_id": "other"}))
        self.batch_version["compiled_dsl_json"] = dumps_json(graph)
        self.assert_error("general_skill_batch_judge_mismatch")

    def test_nested_external_action_rejected(self):
        graph = self.batch()
        graph["nodes"][2]["config"]["body"]["nodes"].append(dict(id="write", type="external_action", config={}))
        self.batch_version["compiled_dsl_json"] = dumps_json(graph)
        self.assert_error("workflow_v2_external_operation_unsupported")

    def test_intent_without_published_batch_blocks(self):
        meta = json.loads(self.version["authoring_meta_json"]); meta["table_batch_intent"] = {"draft_id": "d"}
        self.version["authoring_meta_json"] = dumps_json(meta)
        self.assert_error("general_skill_batch_dependency_incomplete")

    def test_batch_pin_cannot_follow_new_entry(self):
        self.batch()
        with self.assertRaises(ContentReleaseError) as raised:
            service._resolve_general_release_closure(None, self.selection, exported_at="now", pinned_batches={"source-version": {"skill_id": "batch", "skill_version_id": "old"}})
        self.assertEqual(raised.exception.code, "general_skill_selected_batch_changed")

    def test_batch_report_requirement_export_roundtrip(self):
        expected = {'requirement': '按科室统计，零值保留'}
        output = json.loads(self.version['output_schema_json']); output['batch_report'] = expected
        self.version['output_schema_json'] = dumps_json(output)
        snapshot(self.root, self.skill, self.version)
        item = self.export()[0]
        payload = json.loads(item.files[item.manifest['payload_prefix'] + '/asset.json'])
        self.assertEqual(payload['version']['output_schema']['batch_report'], expected)

    def test_batch_archive_roundtrip(self):
        self.batch()
        row = dict(export_id="release", created_at="2026-10-09", source_env="source", target_env="target", git_commit_sha="8" * 40,
                   items_json=dumps_json([self.selection]), result_json=dumps_json({"target_schema_capabilities": ["content_release_v1", "content_release_general_skills_v1"]}))
        payload = service._serialize_release(None, row)
        from app.services.content_release_contract import build_checksums
        entries = dict(payload["files"], **{"manifest.json": canonical_json_bytes(payload["manifest"]),
            "CHECKSUMS.json": canonical_json_bytes(build_checksums(payload["file_entries"]))})
        archive = self.root / "release.zip"; service._write_deterministic_zip(archive, entries)
        self.assertEqual(len(validate_content_archive(archive).manifest["assets"]), 2)


class GeneralExportPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_env.validate_test_pg_dsn(os.environ["TEST_PG_DSN"])
        init_db()  # #805's unified startup migration owner, never ad-hoc DDL.

    def setUp(self):
        self.context = get_conn(); self.conn = self.context.__enter__()
        self.addCleanup(self.context.__exit__, None, None, None)
        self.conn.execute("SAVEPOINT general_export_fixture")
        self.addCleanup(self.conn.execute, "ROLLBACK TO SAVEPOINT general_export_fixture")
        self.skill, self.version = rows()
        unique = uuid.uuid4().hex
        self.skill.update(skill_id=unique, skill_code="export_" + unique, status="published", created_at="now", updated_at="now")
        self.version.update(skill_id=unique, skill_version_id=unique + "v1", created_at="now")
        self.insert("skills", self.skill)
        snapshot(get_settings().storage_root, self.skill, self.version)
        self.insert("skill_versions", self.version)
        self.selection = dict(family="general_skill", skill_id=unique, skill_version_id=unique + "v1")

    def insert(self, table, row):
        from psycopg import sql
        query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(sql.Identifier(table),
            sql.SQL(",").join(map(sql.Identifier, row)), sql.SQL(",").join(sql.Placeholder() for _ in row))
        self.conn.execute(query, tuple(row.values()))

    def release(self):
        return service.create_content_release(self.conn, source_environment_key="synthetic-source", target_environment_key="isolated-target",
            target_git_commit_sha="8" * 40, target_schema_capabilities=["content_release_v1", "content_release_general_skills_v1"],
            selections=[self.selection], created_by="test")

    def document(self, index):
        doc = self.skill["skill_id"] + str(index)
        path = get_settings().storage_root / "library" / (doc + ".pdf")
        path.parent.mkdir(parents=True, exist_ok=True)
        data = b"%PDF synthetic original " + str(index).encode(); path.write_bytes(data)
        self.insert("files", dict(file_id=doc, original_name="fixture.pdf", stored_path=str(path), storage_key=path.relative_to(get_settings().storage_root).as_posix(), file_sha256=hashlib.sha256(data).hexdigest(),
            file_size_bytes=len(data), created_at="now", storage_status="available", visibility_scope="user"))
        self.insert("documents", dict(document_id=doc, owner_kind="knowledge", created_at="now"))
        self.insert("kb_documents", dict(doc_id=doc, doc_title="synthetic reference", doc_type="guideline", source_file_id=doc,
            upload_status="success", parse_status="success", index_status="success", is_searchable=True, availability_state="ready", created_at="now", visibility_scope="user"))
        self.insert("skill_kb_bindings", dict(binding_id=doc, skill_id=self.skill["skill_id"], doc_id=doc,
            binding_scope="specific_skill", enabled=index != 0, priority=index, binding_role="reference", created_at="now"))
        return doc, path

    def test_published_exact_row_not_latest_and_zip_roundtrip(self):
        release = self.release(); rid = release["release_id"]
        newer = dict(self.version, skill_version_id=self.version["skill_version_id"] + "new", version_label="new", logic_notes="newest content", created_at="later")
        self.insert("skill_versions", newer)
        self.assertEqual(service.preflight_content_release(self.conn, rid)["status"], "preflight_passed")
        service.export_content_release(self.conn, rid)
        archive = service.content_release_download_path(self.conn, rid)
        import zipfile
        validated = validate_content_archive(archive)
        asset = validated.manifest["assets"][0]
        self.assertEqual(asset["source_identity"]["skill_version_id"], self.selection["skill_version_id"])
        with zipfile.ZipFile(archive) as package:
            payload = json.loads(package.read(asset["payload_prefix"] + "/asset.json"))
        self.assertEqual(payload["version"]["logic_notes"], self.version["logic_notes"])

    def test_kb_set_change_requires_new_preflight_and_freezes_eight_refs(self):
        for i in range(7): self.document(i)
        rid = self.release()["release_id"]
        self.assertEqual(service.preflight_content_release(self.conn, rid)["status"], "preflight_passed")
        self.document(7)
        with self.assertRaises(ContentReleaseError) as raised: service.export_content_release(self.conn, rid)
        self.assertEqual(raised.exception.code, "content_release_changed_after_preflight")
        preflight = service.preflight_content_release(self.conn, rid)
        self.assertEqual(preflight["summary"]["asset_count"], 9)
        service.export_content_release(self.conn, rid)
        import zipfile
        with zipfile.ZipFile(service.content_release_download_path(self.conn, rid)) as package:
            manifest = json.loads(package.read("manifest.json"))
            asset = next(item for item in manifest["assets"] if item["family"] == "general_skill")
            payload = json.loads(package.read(asset["payload_prefix"] + "/asset.json"))
            self.assertEqual(len(payload["bindings"]), 8)
            self.assertEqual([b["priority"] for b in payload["bindings"]], list(range(8)))
            self.assertFalse(payload["bindings"][0]["enabled"])

    def test_personal_library_original_unreadable_blocks(self):
        _, path = self.document(0)
        path.unlink()
        with self.assertRaises(ContentReleaseError) as raised: self.release()
        self.assertEqual(raised.exception.code, "uploaded_knowledge_source_unavailable")

    def test_unpublished_exact_row_rejected(self):
        self.conn.execute("UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s", (self.version["skill_version_id"],))
        with self.assertRaises(ContentReleaseError) as raised: self.release()
        self.assertEqual(raised.exception.code, "skill_version_not_published")

    def test_host_or_transport_drift_requires_new_preflight(self):
        rid = self.release()["release_id"]
        service.preflight_content_release(self.conn, rid)
        # Version label is provenance, so only complete transport sealing catches it.
        self.conn.execute("UPDATE skill_versions SET version_label='edited' WHERE skill_version_id=%s", (self.version["skill_version_id"],))
        with self.assertRaises(ContentReleaseError) as raised: service.export_content_release(self.conn, rid)
        self.assertEqual(raised.exception.code, "content_release_changed_after_preflight")

    def test_exported_archive_is_immutable_on_repeat_and_preflight(self):
        rid = self.release()["release_id"]
        service.preflight_content_release(self.conn, rid)
        before = service.export_content_release(self.conn, rid)
        self.conn.execute("UPDATE skill_versions SET logic_notes='changed after export' WHERE skill_version_id=%s", (self.version["skill_version_id"],))
        self.assertEqual(service.preflight_content_release(self.conn, rid), before)
        self.assertEqual(service.export_content_release(self.conn, rid), before)
        self.assertEqual(validate_content_archive(service.content_release_download_path(self.conn, rid)).archive_sha256, before["package_hash"])
