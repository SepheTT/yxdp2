"""Real PostgreSQL acceptance. Requires isolated test infrastructure.

Unlike the SQLite suite, this exercises archive_skill and PostgreSQL row locks.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psycopg

from app.core.database import execute, fetch_all, fetch_one, get_conn, init_db
from app.services import bootstrap, seed_skill_policy as policy
from app.services.skill_lifecycle_service import archive_skill, guarded_delete_skill
from tests.support.pg_temp_schema import clear_runtime_caches, set_up_temp_pg_schema, tear_down_temp_pg_schema
from tests.unit.test_seed_lifecycle import SeedStore


class SeedLifecyclePostgresTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        env = patch.dict(os.environ, {"STORAGE_ROOT": root.name, "LLM_MOCK_MODE": "true", "YXDP2_TEST_MODE": "1"})
        env.start()
        self.addCleanup(env.stop)
        clear_runtime_caches()
        set_up_temp_pg_schema(self, prefix="seed_lifecycle_f3")
        self.addCleanup(tear_down_temp_pg_schema, self)
        schema_env = patch.dict(os.environ, {"PG_SCHEMA": self.schema})
        schema_env.start()
        self.addCleanup(schema_env.stop)
        clear_runtime_caches()
        init_db()
        with get_conn() as conn:
            bootstrap.ensure_seed_data(conn, ensure_retrieval_schema=False)
            conn.commit()

    def rows(self, table):
        with get_conn() as conn:
            return fetch_all(conn, f"SELECT * FROM {table} ORDER BY 1")

    def seed(self):
        with get_conn() as conn:
            bootstrap.ensure_seed_data(conn, ensure_retrieval_schema=False)
            conn.commit()

    def test_empty_database_matches_pre_f3_snapshot(self):
        snapshot = SeedStore.snapshot(SimpleNamespace(rows=self.rows))
        expected = json.loads((Path(__file__).parents[1] / "fixtures" / "seed_pre_f3_snapshot.json").read_text())
        self.assertEqual(snapshot, {key: expected[key] for key in ("skills", "skill_packages")})

    def test_all_optional_admin_archives_survive_two_restarts(self):
        for row in self.rows("skills"):
            with get_conn() as conn:
                archive_skill(conn, row["skill_id"], archived_by="admin-fixture")
        before = [self.rows(table) for table in ("skills", "skill_versions", "skill_packages")]
        for _ in range(2):
            self.seed()
            self.assertEqual([self.rows(table) for table in ("skills", "skill_versions", "skill_packages")], before)

    def test_every_seed_unchanged_then_changed_exactly_once(self):
        before = self.rows("skill_versions")
        for _ in range(2):
            self.seed()
            self.assertEqual(self.rows("skill_versions"), before)
        with get_conn() as conn:
            execute(conn, "UPDATE skill_versions SET logic_notes = 'previous seed content', release_note = 'seed publication'")
            conn.commit()
        self.seed()
        changed = self.rows("skill_versions")
        self.assertEqual(len(changed), 2 * len(before))
        original_ids = {v["skill_version_id"] for v in before}
        for old in before:
            selected = self.active(old["skill_id"])
            self.assertNotIn(selected["skill_version_id"], original_ids)
            self.assertEqual(selected["is_published"], 1)
        self.seed()
        self.assertEqual(self.rows("skill_versions"), changed)

    def active(self, skill_id):
        from app.core.database import fetch_one
        from app.services.review_service import _resolve_selected_skill_snapshots
        with get_conn() as conn:
            selected = _resolve_selected_skill_snapshots(conn, [skill_id])[0]
            return fetch_one(conn, "SELECT * FROM skill_versions WHERE skill_version_id=%s", (selected["skill_version_id"],))

    def publish_customs(self):
        customs = []
        with get_conn() as conn:
            for seed in self.rows("skill_versions"):
                custom = {**seed, "skill_version_id": str(uuid.uuid4()),
                          "authoring_source": "manual", "authoring_meta_json": None, "logic_notes": "administrator content",
                          "release_note": "admin publication", "created_at": "2026-10-16T12:00:00Z"}
                execute(conn, "UPDATE skill_versions SET is_published=0 WHERE skill_id=%s", (seed["skill_id"],))
                execute(conn, f"INSERT INTO skill_versions({', '.join(custom)}) VALUES ({', '.join(['%s'] * len(custom))})", tuple(custom.values()))
                customs.append(custom)
            conn.commit()
        return customs

    def test_admin_publish_survives_two_restarts_all_four_paths(self):
        customs = self.publish_customs()
        before = self.rows("skill_versions")
        for _ in range(2):
            self.seed()
            self.assertEqual(self.rows("skill_versions"), before)
            for custom in customs:
                self.assertEqual(self.active(custom["skill_id"]), custom)

    def test_changed_seed_with_active_admin_adds_one_draft_all_four_paths(self):
        customs = self.publish_customs()
        with get_conn() as conn:
            execute(conn, "UPDATE skill_versions SET logic_notes='previous seed' WHERE authoring_meta_json LIKE %s", ('%_platform_seed_version_id%',))
            conn.commit()
        before = self.rows("skill_versions")
        ids = {v["skill_version_id"] for v in before}
        for _ in range(2):
            self.seed()
            versions = self.rows("skill_versions")
            added = [v for v in versions if v["skill_version_id"] not in ids]
            self.assertEqual(len(added), 14)
            self.assertTrue(all(v["is_published"] == 0 and policy.is_seed_version(v) for v in added))
            self.assertEqual([v for v in versions if v["skill_version_id"] in ids], before)
            for custom in customs:
                self.assertEqual(self.active(custom["skill_id"]), custom)

    def test_any_published_admin_keeps_both_publications_and_existing_selection(self):
        customs = self.publish_customs()
        with get_conn() as conn:
            execute(conn, "UPDATE skill_versions SET is_published=1, created_at='2099-01-01T00:00:00Z', logic_notes='old seed' WHERE authoring_meta_json LIKE %s", ('%_platform_seed_version_id%',))
            conn.commit()
        before = self.rows("skill_versions")
        old_ids = {v["skill_version_id"] for v in before}
        selected = {v["skill_id"]: self.active(v["skill_id"])["skill_version_id"] for v in customs}
        for _ in range(2):
            self.seed()
            versions = self.rows("skill_versions")
            self.assertEqual([v for v in versions if v["skill_version_id"] in old_ids], before)
            added = [v for v in versions if v["skill_version_id"] not in old_ids]
            self.assertEqual(len(added), 14)
            self.assertTrue(all(v["is_published"] == 0 for v in added))
            for skill_id, version_id in selected.items():
                self.assertEqual(self.active(skill_id)["skill_version_id"], version_id)

    def test_all_unpublished_changed_seed_is_not_appended(self):
        with get_conn() as conn:
            execute(conn, "UPDATE skill_versions SET is_published=0, logic_notes='old seed'")
            conn.commit()
        before = self.rows("skill_versions")
        for _ in range(2):
            self.seed()
            self.assertEqual(self.rows("skill_versions"), before)

    def _general_seed(self, conn):
        # Manual provenance and general readiness are unchanged baseline behavior.
        sample = next(s for s in bootstrap.SAMPLE_SKILLS if s['execution_profile'] == 'general_flexible')
        return fetch_one(conn, """SELECT v.* FROM skill_versions v JOIN skills s ON s.skill_id=v.skill_id
            WHERE s.skill_code=%s AND v.is_published=1""", (sample['skill_code'],))

    def test_admin_really_publishes_seed_upgrade_draft_then_rolls_back_by_unique_label(self):
        from app.services.skill_service import publish_version, rollback_skill
        with get_conn() as conn:
            original = self._general_seed(conn)
            custom = {**original, "skill_version_id": str(uuid.uuid4()), "version_label": "admin-custom",
                      "authoring_source": "manual", "authoring_meta_json": None,
                      "logic_notes": "administrator content", "is_published": 0}
            execute(conn, f"INSERT INTO skill_versions({', '.join(custom)}) VALUES ({', '.join(['%s'] * len(custom))})", tuple(custom.values()))
            publish_version(conn, original['skill_id'], custom['skill_version_id'], 'admin publication', user_id='admin-fixture', is_admin=True)
            execute(conn, "UPDATE skill_versions SET logic_notes='previous seed' WHERE skill_version_id=%s", (original['skill_version_id'],))
            bootstrap.ensure_seed_data(conn, ensure_retrieval_schema=False)
            versions = fetch_all(conn, "SELECT * FROM skill_versions WHERE skill_id=%s", (original['skill_id'],))
            upgrade = next(v for v in versions if v['skill_version_id'] not in {original['skill_version_id'], custom['skill_version_id']})
            self.assertEqual(upgrade['is_published'], 0)
            self.assertEqual(upgrade['authoring_source'], 'manual')
            self.assertTrue(policy.is_seed_version(upgrade))
            self.assertEqual(len({v['version_label'] for v in versions}), len(versions))
            publish_version(conn, original['skill_id'], upgrade['skill_version_id'], 'admin approves seed upgrade', user_id='admin-fixture', is_admin=True)
            after_publish = fetch_one(conn, "SELECT * FROM skill_versions WHERE skill_version_id=%s", (upgrade['skill_version_id'],))
            self.assertTrue(policy.is_seed_version(after_publish))
            self.assertEqual(after_publish['is_published'], 1)
            rollback_skill(conn, original['skill_id'], custom['version_label'])
            rollback_skill(conn, original['skill_id'], upgrade['version_label'])
            final = fetch_one(conn, "SELECT * FROM skill_versions WHERE skill_id=%s AND is_published=1", (original['skill_id'],))
            self.assertEqual(final['skill_version_id'], upgrade['skill_version_id'])
            self.assertTrue(policy.is_seed_version(final))
            conn.commit()

    def test_real_publish_inferred_launch_contract_then_two_restarts_do_not_append(self):
        from app.services.skill_service import publish_version
        with get_conn() as conn:
            original = self._general_seed(conn)
            self.assertIsNone(original['launch_contract_json'])
            publish_version(conn, original['skill_id'], original['skill_version_id'], 'admin republishes seed', user_id='admin-fixture', is_admin=True)
            published = fetch_one(conn, "SELECT * FROM skill_versions WHERE skill_version_id=%s", (original['skill_version_id'],))
            self.assertIsNotNone(published['launch_contract_json'])
            self.assertTrue(policy.is_seed_version(published))
            conn.commit()
        before = self.rows('skill_versions')
        for _ in range(2):
            self.seed()
            self.assertEqual(self.rows('skill_versions'), before)

    def test_legacy_note_overwritten_matching_content_is_backfilled_without_append(self):
        with get_conn() as conn:
            for version in fetch_all(conn, "SELECT * FROM skill_versions"):
                meta = policy._seed_metadata(version)
                meta.pop(policy.SEED_MARKER_KEY, None)
                execute(conn, "UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s",
                        (json.dumps(meta) if meta else None, version["skill_version_id"]))
            execute(conn, "UPDATE skill_versions SET release_note='admin publication'")
            conn.commit()
        before = self.rows("skill_versions")
        for _ in range(2):
            self.seed()
            expected = [{**v, "authoring_meta_json": json.dumps({**policy._seed_metadata(v), policy.SEED_MARKER_KEY: v["skill_version_id"]}, ensure_ascii=False)} for v in before]
            self.assertEqual(self.rows("skill_versions"), expected)

    def test_same_content_new_deployment_paths_update_in_place(self):
        before = self.rows("skill_versions")
        with get_conn() as conn:
            execute(conn, "UPDATE skill_versions SET bundle_root_path='/old/deploy', source_ref='/old/source' WHERE bundle_root_path IS NOT NULL")
            conn.commit()
        self.seed()
        self.assertEqual(self.rows("skill_versions"), before)

    def test_invalid_created_at_cannot_abort_seed_upgrade(self):
        with get_conn() as conn:
            execute(conn, "UPDATE skill_versions SET logic_notes='previous seed', created_at='invalid'")
            conn.commit()
        self.seed()
        self.assertEqual(len(self.rows("skill_versions")), 28)

    def test_all_builtin_deletes_including_force_are_rejected(self):
        for row in self.rows("skills"):
            for force in (False, True):
                with get_conn() as conn:
                    result = guarded_delete_skill(conn, row["skill_id"], force=force)
                    self.assertEqual(result["message"], "系统内置能力只能归档，不能删除")
                    self.assertFalse(result["deleted"])

    def test_archive_conflicts_with_seed_lock_then_survives_restart(self):
        row = self.rows("skills")[0]
        with get_conn() as seeder, get_conn() as admin:
            policy.lock_seed_skill(seeder, row["skill_code"])
            execute(admin, "SET LOCAL lock_timeout = '100ms'")
            with self.assertRaises(psycopg.errors.LockNotAvailable):
                archive_skill(admin, row["skill_id"], archived_by="admin-fixture")
            admin.rollback()
            seeder.rollback()
            archive_skill(admin, row["skill_id"], archived_by="admin-fixture")
        before = self.rows("skills"), self.rows("skill_versions")
        self.seed()
        # Other nonarchived skill updated_at fields can change; the archived
        # skill and all version rows must remain identical.
        self.assertEqual(next(s for s in self.rows("skills") if s["skill_id"] == row["skill_id"]),
                         next(s for s in before[0] if s["skill_id"] == row["skill_id"]))
        self.assertEqual(self.rows("skill_versions"), before[1])

    def test_required_fixture_rebuild_archive_and_delete_guards(self):
        sample = dict(bootstrap.SAMPLE_SKILLS[0], skill_code="runtime-required-fixture")
        with patch.object(policy, "seed_policies", return_value={sample["skill_code"]: policy.SeedPolicy(("fixture/runtime.py:1",))}):
            with get_conn() as conn:
                skill_id = bootstrap._ensure_sample_skill(conn, now="2026-10-15T00:00:00Z", **sample)
                conn.commit()
                with self.assertRaisesRegex(ValueError, "不能归档"):
                    archive_skill(conn, skill_id, archived_by="admin-fixture")
                for force in (False, True):
                    self.assertFalse(guarded_delete_skill(conn, skill_id, force=force)["deleted"])
                execute(conn, "DELETE FROM skill_versions WHERE skill_id = %s", (skill_id,))
                execute(conn, "DELETE FROM skills WHERE skill_id = %s", (skill_id,))
                rebuilt = bootstrap._ensure_sample_skill(conn, now="2026-10-15T01:00:00Z", **sample)
                self.assertNotEqual(rebuilt, skill_id)
                conn.commit()


if __name__ == "__main__":
    unittest.main()
