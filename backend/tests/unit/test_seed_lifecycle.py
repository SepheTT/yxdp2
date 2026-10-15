"""Seed acceptance without external services; SQL is executed, not mocked away.

SQLite only substitutes PostgreSQL storage. This does not prove PG locking.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import unittest
import uuid
from sqlalchemy import Boolean, Integer
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from unittest.mock import MagicMock

from app.core import database_pg
from app.services import bootstrap
from app.services import seed_skill_policy as policy
from app.services import skill_lifecycle_service as lifecycle


class SeedStore:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.statements = []
        for table in (database_pg.skills, database_pg.skill_versions, database_pg.skill_packages):
            columns = []
            for column in table.columns:
                definition = f'"{column.name}" ' + ("INTEGER" if isinstance(column.type, (Boolean, Integer)) else "TEXT")
                if column.primary_key:
                    definition += " PRIMARY KEY"
                if column.server_default is not None:
                    default = str(column.server_default.arg)
                    if isinstance(column.server_default.arg, str) and not isinstance(column.type, (Boolean, Integer)):
                        default = "'" + default.replace("'", "''") + "'"
                    definition += " DEFAULT " + default
                columns.append(definition)
            self.conn.execute(f'CREATE TABLE {table.name} ({", ".join(columns)})')
        # These lifecycle columns are added by migrations, outside table metadata.
        names = {row[1] for row in self.conn.execute("PRAGMA table_info(skills)")}
        for name in ("archived_at", "archived_by", "archived_reason", "owner_user_id", "visibility_scope"):
            if name not in names:
                default = {"owner_user_id": " DEFAULT 'system'", "visibility_scope": " DEFAULT 'user'"}.get(name, "")
                self.conn.execute(f"ALTER TABLE skills ADD COLUMN {name} TEXT{default}")

    def execute(self, conn, sql, params=()):
        self.statements.append((sql, params))
        if "INSERT INTO im_user_bindings" in sql:
            return None
        return self.conn.execute(sql.replace("%s", "?").replace(" FOR UPDATE", ""), params)

    def fetch_one(self, conn, sql, params=()):
        if "COUNT(*) AS cnt FROM users" in sql:
            return {"cnt": 1}
        row = self.execute(conn, sql, params).fetchone()
        return dict(row) if row else None

    def fetch_all(self, conn, sql, params=()):
        return [dict(row) for row in self.execute(conn, sql, params).fetchall()]

    def rows(self, table):
        return [dict(row) for row in self.conn.execute(f"SELECT * FROM {table}")]

    def install(self, stack):
        for module in (bootstrap, policy):
            stack.enter_context(patch.object(module, "execute", self.execute))
            stack.enter_context(patch.object(module, "fetch_one", self.fetch_one))
            if hasattr(module, "fetch_all"):
                stack.enter_context(patch.object(module, "fetch_all", self.fetch_all))
        for name in ("_ensure_seed_reference_kb", "_ensure_seed_ppi_reference_kb",
                     "_ensure_seed_chart_qc_rule_assets", "_ensure_seed_directory_table",
                     "bootstrap_ppi_rule_assets"):
            stack.enter_context(patch.object(bootstrap, name))

    def seed(self):
        bootstrap.ensure_seed_data(self.conn, ensure_retrieval_schema=False)

    def snapshot(self):
        """Modeled skill/version/package columns except generated identity/time.

        Include seed-owned migration columns. Unrelated migration-only columns
        are outside this snapshot; defaults of the modeled columns are included.
        JSON is canonicalized and checkout root is portable. The newly added seed
        JSON identity marker is checked separately from baseline content.
        """
        root = str(Path(__file__).resolve().parents[3])

        skill_codes = {s["skill_id"]: s["skill_code"] for s in self.rows("skills")}
        version_refs = {v["skill_version_id"]: [skill_codes[v["skill_id"]], v["version_label"]]
                        for v in self.rows("skill_versions")}

        def digest(row, table):
            values = {}
            columns = {col.name for col in table.columns}
            if "skill_code" in row:
                columns.update(("owner_user_id", "visibility_scope", "archived_at", "archived_by", "archived_reason"))
            for key, value in row.items():
                if key not in columns:
                    continue
                if key in {"skill_id", "skill_version_id", "created_at", "updated_at"}:
                    continue
                if key == "materialized_skill_id":
                    value = skill_codes.get(value, value)
                elif key == "materialized_version_id":
                    value = version_refs.get(value, value)
                if isinstance(value, str):
                    value = value.replace(root, "<REPO>")
                    if key.endswith("_json"):
                        value = json.loads(value) if value else value
                if key == "authoring_meta_json" and isinstance(value, dict):
                    value = {k: v for k, v in value.items() if k != policy.SEED_MARKER_KEY} or None
                if isinstance(value, bool):
                    value = int(value)  # PostgreSQL bool and SQLite integer storage.
                values[key] = value
            return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

        skills = {
            row["skill_code"]: {
                "skill": digest(row, database_pg.skills),
                "versions": sorted(digest(v, database_pg.skill_versions) for v in self.rows("skill_versions") if v["skill_id"] == row["skill_id"]),
            }
            for row in self.rows("skills")
        }
        packages = sorted(digest(p, database_pg.skill_packages) for p in self.rows("skill_packages"))
        return {"skills": skills, "skill_packages": packages}


class SeedLifecycleOfflineTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.store = SeedStore()
        self.addCleanup(self.store.conn.close)
        self.store.install(self.stack)

    def test_empty_database_matches_pre_f3_snapshot(self):
        self.store.seed()
        expected = json.loads((Path(__file__).parents[1] / "fixtures" / "seed_pre_f3_snapshot.json").read_text())
        self.assertEqual(self.store.snapshot(), {key: expected[key] for key in ("skills", "skill_packages")})
        self.assertTrue(all(policy.is_seed_version(v) for v in self.store.rows("skill_versions")))

    def test_every_seed_unchanged_after_two_restarts(self):
        self.store.seed()
        before = self.store.rows("skill_versions")
        for _ in range(2):
            self.store.seed()
            self.assertEqual(self.store.rows("skill_versions"), before)

    def test_every_optional_archive_is_untouched(self):
        self.store.seed()
        self.store.conn.execute("UPDATE skills SET status='archived', archived_by='admin-fixture'")
        before = self.store.rows("skills"), self.store.rows("skill_versions"), self.store.rows("skill_packages")
        for _ in range(2):
            self.store.seed()
            self.assertEqual((self.store.rows("skills"), self.store.rows("skill_versions"), self.store.rows("skill_packages")), before)

    def test_archived_seed_dependencies_are_not_reenabled(self):
        self.store.seed()
        self.store.conn.execute("UPDATE skills SET status='archived', archived_by='admin-fixture'")
        with patch.object(bootstrap, "_ensure_seed_directory_table") as directory, patch.object(bootstrap, "_ensure_seed_reference_kb") as kb, patch.object(bootstrap, "_ensure_seed_ppi_reference_kb") as ppi_kb:
            self.store.seed()
            directory.assert_not_called()
            self.assertEqual(kb.call_args.kwargs["skill_ids"], [])
            self.assertEqual(ppi_kb.call_args.kwargs["skill_ids"], [])

    def active(self, skill_id):
        return self.store.fetch_one(None, """SELECT * FROM skill_versions WHERE skill_id=%s
            ORDER BY CASE WHEN is_published=1 THEN 0 ELSE 1 END,
            created_at DESC, skill_version_id DESC LIMIT 1""", (skill_id,))

    def publish_custom(self, seed):
        # Same publication state transition as publish_version; new authoring
        # versions use manual provenance, even when based on a seed.
        custom = {**seed, "skill_version_id": str(uuid.uuid4()),
                  "authoring_source": "manual", "authoring_meta_json": None, "release_note": "admin publication",
                  "logic_notes": "administrator content", "created_at": "2026-10-16T12:00:00Z"}
        self.store.conn.execute("UPDATE skill_versions SET is_published=0 WHERE skill_id=?", (seed["skill_id"],))
        self.store.execute(None, f"INSERT INTO skill_versions({', '.join(custom)}) VALUES ({', '.join(['%s'] * len(custom))})", tuple(custom.values()))
        return custom

    def test_changed_latest_seed_content_appends_once_for_every_installer(self):
        self.store.seed()
        self.store.conn.execute("UPDATE skill_versions SET logic_notes='previous seed content'")
        old = self.store.rows("skill_versions")
        self.store.seed()
        self.assertEqual(len(self.store.rows("skill_versions")), 28)
        # Publication demotes old seed rows, but never rewrites their content/time.
        for before in old:
            after = next(v for v in self.store.rows("skill_versions") if v["skill_version_id"] == before["skill_version_id"])
            self.assertEqual(after, {**before, "is_published": 0})
            self.assertNotEqual(self.active(before["skill_id"])["skill_version_id"], before["skill_version_id"])
        after = self.store.rows("skill_versions")
        self.store.seed()
        self.assertEqual(self.store.rows("skill_versions"), after)

    def test_only_custom_content_differs_no_append_or_selection_change_all_four_paths(self):
        self.store.seed()
        customs = [self.publish_custom(v) for v in self.store.rows("skill_versions")]
        before = self.store.rows("skill_versions")
        for _ in range(2):
            self.store.seed()
            self.assertEqual(self.store.rows("skill_versions"), before)
            for custom in customs:
                self.assertEqual(self.active(custom["skill_id"]), custom)

    def test_seed_change_with_active_admin_appends_one_draft_all_four_paths(self):
        self.store.seed()
        seeds = self.store.rows("skill_versions")
        customs = [self.publish_custom(v) for v in seeds]
        self.store.conn.execute("UPDATE skill_versions SET logic_notes='previous seed content' WHERE authoring_meta_json LIKE '%_platform_seed_version_id%'")
        old = self.store.rows("skill_versions")
        for _ in range(2):
            self.store.seed()
            versions = self.store.rows("skill_versions")
            self.assertEqual(len(versions), 42)
            self.assertEqual(versions[:28], old)
            self.assertTrue(all(v["is_published"] == 0 for v in versions[28:]))
            for custom in customs:
                self.assertEqual(self.active(custom["skill_id"]), custom)

    def test_any_published_admin_preserves_both_publications_and_runtime_selection(self):
        self.store.seed()
        seeds = self.store.rows("skill_versions")
        for seed in seeds:
            self.publish_custom(seed)
        self.store.conn.execute("UPDATE skill_versions SET is_published=1, created_at='2099-01-01T00:00:00Z', logic_notes='old seed' WHERE authoring_meta_json LIKE '%_platform_seed_version_id%'")
        before = self.store.rows("skill_versions")
        selected = {v["skill_id"]: self.active(v["skill_id"])["skill_version_id"] for v in seeds}
        for _ in range(2):
            self.store.seed()
            versions = self.store.rows("skill_versions")
            self.assertEqual(versions[:28], before)
            self.assertEqual(len(versions), 42)
            self.assertTrue(all(v["is_published"] == 0 for v in versions[28:]))
            for skill_id, version_id in selected.items():
                self.assertEqual(self.active(skill_id)["skill_version_id"], version_id)

    def test_all_versions_unpublished_prevents_changed_or_missing_seed_append(self):
        self.store.seed()
        self.store.conn.execute("UPDATE skill_versions SET is_published=0, logic_notes='old seed'")
        before = self.store.rows("skill_versions")
        for _ in range(2):
            self.store.seed()
            self.assertEqual(self.store.rows("skill_versions"), before)
        self.clear_seed_markers()
        before = self.store.rows("skill_versions")
        self.store.seed()
        self.assertEqual(self.store.rows("skill_versions"), before)

    def test_matching_admin_clones_are_not_reclassified_after_first_mark(self):
        self.store.seed()
        originals = self.store.rows("skill_versions")
        clones = []
        for i, seed in enumerate(originals):
            # Includes both a plain content clone and inherited metadata as in
            # create_version. A copied marker is bound to the old version ID.
            clone = {**seed, "skill_version_id": str(uuid.uuid4()), "version_label": "evaluation-clone",
                     "authoring_meta_json": seed["authoring_meta_json"] if i % 2 else None}
            self.store.execute(None, f"INSERT INTO skill_versions({', '.join(clone)}) VALUES ({', '.join(['%s'] * len(clone))})", tuple(clone.values()))
            clones.append(clone)
        for _ in range(2):
            self.store.seed()
            for clone in clones:
                actual = next(v for v in self.store.rows("skill_versions") if v["skill_version_id"] == clone["skill_version_id"])
                self.assertEqual(actual, clone)
                self.assertFalse(policy.is_seed_version(actual))

    def test_declared_fields_only_ignore_inferred_contract_and_machine_file_id(self):
        values = {"version_label": "v1", "logic_notes": "seed", "release_note": "seed"}
        version_id = policy.ensure_seed_version(self.store.conn, skill_id="fixture", values=values, now="2026-10-16T00:00:00Z")
        self.store.conn.execute("UPDATE skill_versions SET launch_contract_json='{}', skill_md_file_id='machine-local', tool_runtime_tools_json='{}', runtime_adapter='inferred'")
        for _ in range(2):
            actual = policy.ensure_seed_version(self.store.conn, skill_id="fixture", values=values, now="2026-10-17T00:00:00Z")
            self.assertEqual(actual, version_id)
            self.assertEqual(len(self.store.rows("skill_versions")), 1)

    def test_nested_deployment_locators_do_not_change_content_and_refresh_in_place(self):
        values = {"version_label": "v1", "logic_notes": "seed", "release_note": "seed",
                  "runtime_bundle_json": json.dumps({"source_package": {"bundle_root_path": "/old", "source_ref": "/old/ref", "package_hash": "fixed"}})}
        version_id = policy.ensure_seed_version(self.store.conn, skill_id="fixture", values=values, now="2026-10-16T00:00:00Z")
        values["runtime_bundle_json"] = json.dumps({"source_package": {"bundle_root_path": "/new", "source_ref": "/new/ref", "package_hash": "fixed"}})
        again = policy.ensure_seed_version(self.store.conn, skill_id="fixture", values=values, now="2026-10-17T00:00:00Z")
        self.assertEqual(again, version_id)
        self.assertEqual(len(self.store.rows("skill_versions")), 1)
        self.assertEqual(json.loads(self.store.rows("skill_versions")[0]["runtime_bundle_json"]), json.loads(values["runtime_bundle_json"]))

    def test_bad_fingerprint_rows_are_skipped_including_nonfinite_json(self):
        values = {"version_label": "v1", "logic_notes": "seed", "skill_config_json": '{}', "release_note": "seed"}
        for invalid in ('{"bad": NaN}', '{"bad": Infinity}', '{"bad": -Infinity}'):
            with self.subTest(invalid=invalid):
                self.store.conn.execute("DELETE FROM skill_versions")
                policy.ensure_seed_version(self.store.conn, skill_id="fixture", values=values, now="2026-10-16T00:00:00Z")
                self.store.conn.execute("UPDATE skill_versions SET skill_config_json=?", (invalid,))
                with self.assertLogs(policy.logger, level="WARNING"):
                    added = policy.ensure_seed_version(self.store.conn, skill_id="fixture", values=values, now="2026-10-17T00:00:00Z")
                self.assertEqual(len(self.store.rows("skill_versions")), 2)
                again = policy.ensure_seed_version(self.store.conn, skill_id="fixture", values=values, now="2026-10-18T00:00:00Z")
                self.assertEqual(added, again)
        original_fingerprint = policy.seed_content_fingerprint
        def fail_historical_row(version, **kwargs):
            if version.get("skill_version_id"):
                raise RuntimeError("fixture fingerprint failure")
            return original_fingerprint(version, **kwargs)
        with patch.object(policy, "seed_content_fingerprint", side_effect=fail_historical_row), self.assertLogs(policy.logger, level="WARNING"):
            self.assertIsNotNone(policy.ensure_seed_version(self.store.conn, skill_id="fixture", values=values, now="2026-10-19T00:00:00Z"))
        with patch.object(policy, "seed_content_fingerprint", side_effect=RuntimeError("fixture failure")), self.assertLogs(policy.logger, level="WARNING"):
            self.assertIsNone(policy.ensure_seed_version(self.store.conn, skill_id="fixture", values=values, now="2026-10-20T00:00:00Z"))

    def test_appended_seed_labels_are_unique_even_when_content_returns(self):
        for revision in ('a', 'b', 'a', 'b'):
            policy.ensure_seed_version(self.store.conn, skill_id="fixture", values={"version_label": "v1", "logic_notes": revision, "release_note": "seed"}, now="2026-10-16T00:00:00Z")
        labels = [v["version_label"] for v in self.store.rows("skill_versions")]
        self.assertEqual(labels[0], "v1")
        self.assertEqual(len(labels), 4)
        self.assertEqual(len(set(labels)), 4)
        self.assertTrue(all(label.startswith('v1-seed-') for label in labels[1:]))

    def test_missing_and_corrupt_demo_policy_files_warn_and_skip_individually(self):
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            (directory / 'good.json').write_text('{"skill_code":"policy-fixture"}')
            (directory / 'bad.json').write_text('{bad json')
            policy.seed_policies.cache_clear()
            self.addCleanup(policy.seed_policies.cache_clear)
            with patch.object(bootstrap, '_DEMO_SKILLS_DIR', directory), patch.object(bootstrap, 'PLATFORM_DEMO_SKILL_FILES', ('missing.json', 'bad.json', 'good.json')), self.assertLogs(policy.logger, level='WARNING') as logs:
                codes = policy.seed_policies()
            self.assertIn('policy-fixture', codes)
            self.assertEqual(len(logs.output), 2)
            self.assertTrue(all(item[0] in codes for item in bootstrap.DEFAULT_SKILLS))

    def test_same_content_relocates_latest_seed_in_place(self):
        self.store.seed()
        before = self.store.rows("skill_versions")
        self.store.conn.execute("""UPDATE skill_versions SET bundle_root_path='/old/deploy',
            skill_md_path='/old/SKILL.md', source_ref='/old/source', snapshot_path='/old/snapshot'
            WHERE bundle_root_path IS NOT NULL""")
        self.store.seed()
        after = self.store.rows("skill_versions")
        self.assertEqual(len(after), len(before))
        for old, new in zip(before, after):
            if old["bundle_root_path"] is not None:
                self.assertEqual(new["bundle_root_path"], old["bundle_root_path"])
                self.assertEqual(new["source_ref"], old["source_ref"])
            self.assertEqual(new["created_at"], old["created_at"])
            self.assertEqual(new["skill_version_id"], old["skill_version_id"])
        # Explicit locator columns are refreshed; omitted snapshot paths remain
        # owned by the publishing snapshot service.
        values = {**after[-1], "skill_md_path": "/new/SKILL.md", "snapshot_path": "/new/snapshot"}
        policy.ensure_seed_version(self.store.conn, skill_id=values["skill_id"], values=values, now="2026-10-17T00:00:00Z")
        row = self.active(values["skill_id"])
        self.assertEqual(row["skill_md_path"], "/new/SKILL.md")
        self.assertEqual(row["snapshot_path"], "/new/snapshot")

    def test_relocation_never_updates_admin_version(self):
        self.store.seed()
        customs = [self.publish_custom(v) for v in self.store.rows("skill_versions")]
        self.store.conn.execute("UPDATE skill_versions SET bundle_root_path='/old/deploy', skill_md_path='/old/SKILL.md' WHERE authoring_meta_json LIKE '%_platform_seed_version_id%' AND bundle_root_path IS NOT NULL")
        self.store.seed()
        self.assertEqual(len(self.store.rows("skill_versions")), 28)
        for custom in customs:
            self.assertEqual(self.active(custom["skill_id"]), custom)

    def test_admin_only_history_receives_one_seed_draft(self):
        self.store.seed()
        customs = [self.publish_custom(v) for v in self.store.rows("skill_versions")]
        self.store.conn.execute("DELETE FROM skill_versions WHERE authoring_meta_json LIKE '%_platform_seed_version_id%'")
        for _ in range(2):
            self.store.seed()
            versions = self.store.rows("skill_versions")
            self.assertEqual(len(versions), 28)
            self.assertTrue(all(v["is_published"] == 0 for v in versions if policy.is_seed_version(v)))
            for custom in customs:
                self.assertEqual(self.active(custom["skill_id"]), custom)

    def test_samples_without_custom_keep_pipeline_plan(self):
        self.store.seed()
        for _ in range(2):
            self.store.seed()
            for sample in bootstrap.SAMPLE_SKILLS:
                skill = next(s for s in self.store.rows("skills") if s["skill_code"] == sample["skill_code"])
                selected = self.active(skill["skill_id"])
                self.assertTrue(policy.is_seed_version(selected))
                config = json.loads(selected["skill_config_json"])
                if sample["skill_config"].get("pipeline"):
                    self.assertIn("pipeline_plan", config)
                    self.assertEqual(config["pipeline_plan_status"], "valid")

    def clear_seed_markers(self):
        for version in self.store.rows("skill_versions"):
            meta = policy._seed_metadata(version)
            meta.pop(policy.SEED_MARKER_KEY, None)
            self.store.execute(None, "UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s",
                               (json.dumps(meta) if meta else None, version["skill_version_id"]))

    def test_legacy_matching_content_after_release_note_overwrite_backfills_marker(self):
        self.store.seed()
        self.clear_seed_markers()
        self.store.conn.execute("UPDATE skill_versions SET release_note='admin publication'")
        before = self.store.rows("skill_versions")
        for _ in range(2):
            self.store.seed()
            expected = [{**v, "authoring_meta_json": json.dumps({**policy._seed_metadata(v), policy.SEED_MARKER_KEY: v["skill_version_id"]}, ensure_ascii=False)} for v in before]
            self.assertEqual(self.store.rows("skill_versions"), expected)

    def test_legacy_release_notes_identify_changed_seed_and_backfill(self):
        self.store.seed()
        self.clear_seed_markers()
        self.store.conn.execute("UPDATE skill_versions SET logic_notes='previous seed'")
        self.store.seed()
        versions = self.store.rows("skill_versions")
        self.assertEqual(len(versions), 28)
        self.assertTrue(all(policy.is_seed_version(v) for v in versions))
        self.store.seed()
        self.assertEqual(self.store.rows("skill_versions"), versions)

    def test_invalid_or_naive_created_at_falls_back_to_now(self):
        for timestamp in ("bad timestamp", "2099-01-01T00:00:00", "9999-12-31T23:59:59Z"):
            with self.subTest(timestamp=timestamp):
                store = SeedStore()
                try:
                    with ExitStack() as stack:
                        store.install(stack)
                        values = {"version_label": "v1", "logic_notes": "old", "release_note": "seed", "is_published": 1}
                        version_id = policy.ensure_seed_version(store.conn, skill_id="fixture", values=values, now="2026-10-16T00:00:00Z")
                        store.conn.execute("UPDATE skill_versions SET created_at=?", (timestamp,))
                        new_id = policy.ensure_seed_version(store.conn, skill_id="fixture", values={**values, "logic_notes": "new"}, now="2026-10-17T00:00:00Z")
                        self.assertNotEqual(version_id, new_id)
                        self.assertEqual(store.rows("skill_versions")[-1]["created_at"], "2026-10-17T00:00:00Z")
                        again = policy.ensure_seed_version(store.conn, skill_id="fixture", values={**values, "logic_notes": "new"}, now="2026-10-18T00:00:00Z")
                        self.assertEqual(again, new_id)
                        self.assertEqual(len(store.rows("skill_versions")), 2)
                finally:
                    store.conn.close()

    def test_changed_seed_definition_appends_once(self):
        sample = dict(bootstrap.SAMPLE_SKILLS[0])
        skill_id = bootstrap._ensure_sample_skill(self.store.conn, now="2026-10-15T00:00:00Z", **sample)
        sample["logic_notes"] += " new seed revision"
        for _ in range(2):
            bootstrap._ensure_sample_skill(self.store.conn, now="2026-10-15T01:00:00Z", **sample)
        versions = self.store.rows("skill_versions")
        self.assertEqual(len(versions), 2)
        self.assertEqual(versions[1]["skill_id"], skill_id)
        self.assertEqual(versions[1]["logic_notes"], sample["logic_notes"])
        self.assertEqual(versions[0]["is_published"], 0)
        self.assertEqual(versions[1]["is_published"], 1)
        self.assertEqual(self.active(skill_id)["skill_version_id"], versions[1]["skill_version_id"])

    def test_missing_versions_are_rebuilt_once_for_all_installers(self):
        self.store.seed()
        ids = {row["skill_id"] for row in self.store.rows("skills")}
        self.store.conn.execute("DELETE FROM skill_versions")
        self.store.seed()
        versions = self.store.rows("skill_versions")
        self.assertEqual(len(versions), len(ids))
        self.assertEqual({row["skill_id"] for row in versions}, ids)
        self.store.seed()
        self.assertEqual(self.store.rows("skill_versions"), versions)

    def test_historical_future_time_does_not_cause_repeat_appends(self):
        self.store.seed()
        self.store.conn.execute("UPDATE skill_versions SET created_at='2099-01-01T00:00:00Z', logic_notes='legacy'")
        self.store.seed()
        after = self.store.rows("skill_versions")
        self.assertEqual(len(after), 28)
        self.store.seed()
        self.assertEqual(self.store.rows("skill_versions"), after)

    def test_matching_content_does_not_republish_or_retimestamp(self):
        self.store.seed()
        self.store.conn.execute("UPDATE skill_versions SET is_published=0, created_at='2099-01-01T00:00:00Z'")
        before = self.store.rows("skill_versions")
        for _ in range(2):
            self.store.seed()
        self.assertEqual(self.store.rows("skill_versions"), before)

    def test_publication_note_changes_do_not_create_identical_versions(self):
        self.store.seed()
        self.store.conn.execute("UPDATE skill_versions SET release_note='administrator publication note'")
        before = self.store.rows("skill_versions")
        for _ in range(2):
            self.store.seed()
            self.assertEqual(self.store.rows("skill_versions"), before)

    def test_system_archive_is_still_healed_and_null_actor_preserved(self):
        for actor in ("system", None):
            with self.subTest(actor=actor):
                sample = dict(bootstrap.SAMPLE_SKILLS[0])
                code = sample["skill_code"]
                skill_id = bootstrap._ensure_sample_skill(self.store.conn, now="2026-10-15T00:00:00Z", **sample)
                self.store.conn.execute("UPDATE skills SET status='archived', archived_by=? WHERE skill_code=?", (actor, code))
                bootstrap._ensure_sample_skill(self.store.conn, now="2026-10-15T01:00:00Z", **sample)
                row = self.store.fetch_one(None, "SELECT * FROM skills WHERE skill_id=%s", (skill_id,))
                self.assertEqual(row["status"], "published" if actor == "system" else "archived")

    def test_required_seed_recreated_without_republishing_matching_version(self):
        # No present database seed has a runtime identity dependency. Exercise
        # the A-policy with a fixture reference, not a production name exception.
        sample = dict(bootstrap.SAMPLE_SKILLS[0], skill_code="runtime-required-fixture")
        with patch.object(policy, "seed_policies", return_value={sample["skill_code"]: policy.SeedPolicy(("fixture/runtime.py:1",))}):
            skill_id = bootstrap._ensure_sample_skill(self.store.conn, now="2026-10-15T00:00:00Z", **sample)
            self.store.conn.execute("UPDATE skills SET status='archived', archived_by='admin'")
            self.store.conn.execute("UPDATE skill_versions SET is_published=0, validation_result='fail'")
            bootstrap._ensure_sample_skill(self.store.conn, now="2026-10-15T01:00:00Z", **sample)
            self.assertEqual(self.store.rows("skills")[0]["status"], "published")
            self.assertEqual(len(self.store.rows("skill_versions")), 1)
            self.assertEqual(self.store.rows("skill_versions")[0]["created_at"], "2026-10-15T00:00:00Z")
            self.assertEqual(self.store.rows("skill_versions")[0]["is_published"], 0)
            self.assertEqual(self.store.rows("skill_versions")[0]["validation_result"], "fail")
            self.store.conn.execute("DELETE FROM skill_versions")
            self.store.conn.execute("DELETE FROM skills")
            recreated = bootstrap._ensure_sample_skill(self.store.conn, now="2026-10-15T02:00:00Z", **sample)
            self.assertNotEqual(recreated, skill_id)
            self.assertEqual(len(self.store.rows("skill_versions")), 1)

    def test_all_seed_codes_reject_normal_and_force_deletion_before_cleanup(self):
        self.store.seed()
        for row in self.store.rows("skills"):
            for force in (False, True):
                with self.subTest(code=row["skill_code"], force=force), patch.object(lifecycle, "fetch_one", return_value=row), patch.object(lifecycle, "execute") as write, patch.object(lifecycle, "fetch_all") as read:
                    result = lifecycle.guarded_delete_skill(self.store.conn, row["skill_id"], force=force)
                    self.assertFalse(result["deleted"])
                    self.assertEqual(result["message"], "系统内置能力只能归档，不能删除")
                    write.assert_not_called()
                    read.assert_not_called()

    def test_required_seed_archive_and_force_delete_are_rejected(self):
        row = {"skill_id": "required-id", "skill_code": "required-fixture", "status": "published"}
        with patch.object(policy, "seed_policies", return_value={row["skill_code"]: policy.SeedPolicy(("fixture/runtime.py:1",))}), patch.object(lifecycle, "fetch_one", return_value=row) as read, patch.object(lifecycle, "execute") as write:
            with self.assertRaisesRegex(ValueError, "不能归档"):
                lifecycle.archive_skill(MagicMock(), row["skill_id"], archived_by="admin")
            self.assertIn("FOR UPDATE", read.call_args.args[1])
            for force in (False, True):
                self.assertFalse(lifecycle.guarded_delete_skill(MagicMock(), row["skill_id"], force=force)["deleted"])
            write.assert_not_called()

    def test_common_guard_is_used_with_a_row_lock_by_all_installers(self):
        self.store.seed()
        codes = {row["skill_code"] for row in self.store.rows("skills")}
        self.store.statements.clear()
        self.store.seed()
        locked = {params[0] for sql, params in self.store.statements if "FROM skills WHERE skill_code" in sql and "FOR UPDATE" in sql}
        self.assertEqual(locked, codes)

    def test_lifecycle_impact_reports_builtin_restrictions(self):
        for required in (False, True):
            row = {"skill_id": "fixture", "skill_code": "fixture", "status": "published"}
            chosen = policy.SeedPolicy(("fixture/runtime.py:1",) if required else ())
            with patch.object(policy, "seed_policies", return_value={"fixture": chosen}), patch.object(lifecycle, "fetch_one", return_value=row), patch.object(lifecycle, "compute_lifecycle_impact", return_value={}):
                result = lifecycle.get_lifecycle_impact(None, "fixture")
                self.assertFalse(result["can_delete"])
                self.assertEqual(result["can_archive"], not required)
                self.assertIn("系统内置能力只能归档，不能删除", result["delete_block_reasons"])


class SeedFingerprintTests(unittest.TestCase):
    def test_json_key_order_whitespace_and_representation_are_stable(self):
        a = {"skill_config_json": '{"b":2,"a":[1,2]}'}
        b = {"skill_config_json": {"a": [1, 2], "b": 2}}
        self.assertEqual(policy.seed_content_fingerprint(a), policy.seed_content_fingerprint(b))
        b["skill_config_json"]["a"].reverse()
        self.assertNotEqual(policy.seed_content_fingerprint(a), policy.seed_content_fingerprint(b))

    def test_lifecycle_metadata_excluded_and_declared_runtime_content_included(self):
        a = {"logic_notes": "same"}
        b = {**a, "created_at": "2099", "is_published": 0, "release_note": "custom", "validation_result": "fail", "snapshot_digest": "sha256:publication-snapshot"}
        self.assertEqual(policy.seed_content_fingerprint(a), policy.seed_content_fingerprint(b))
        b["tool_runtime_tools_json"] = {"enabled_tools": ["fixture"]}
        self.assertNotEqual(policy.seed_content_fingerprint(a), policy.seed_content_fingerprint(b))


if __name__ == "__main__":
    unittest.main()
