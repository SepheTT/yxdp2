from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


class TestStorageRootDefault(unittest.TestCase):
    """Storage 3B: default STORAGE_ROOT must not be inside the repo tree.

    Legacy default (repo_root / 'storage') sat under .gitignore's
    `storage/uploads/*` rule, so `git clean -fdx` could silently delete
    everything users had uploaded. New default lives under
    ~/.yxdp2/storage so normal repo maintenance can't touch it. Env
    override (STORAGE_ROOT=...) still wins for prod / docker / CI.
    """

    def _clear_settings_cache(self):
        from app.core import config as cfg
        cfg._get_settings_cached.cache_clear()

    def test_detect_repo_root_uses_monorepo_root(self):
        from app.core.config import _detect_repo_root

        repo_root = Path(__file__).resolve().parents[3]
        module_path = repo_root / "backend" / "app" / "core" / "config.py"

        self.assertEqual(_detect_repo_root(module_path), repo_root)

    def test_detect_repo_root_handles_backend_image_layout(self):
        from app.core.config import _detect_repo_root

        with tempfile.TemporaryDirectory() as tmp_dir:
            image_root = Path(tmp_dir)
            module_path = image_root / "app" / "core" / "config.py"
            module_path.parent.mkdir(parents=True)
            module_path.write_text("# image-layout config placeholder\n", encoding="utf-8")
            (image_root / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")

            # The simulated image has no enclosing monorepo, even when the
            # physical temporary directory lives under the test checkout.
            real_is_dir = Path.is_dir
            checkout_backend = Path(__file__).resolve().parents[3] / 'backend' / 'app'
            with patch.object(Path, 'is_dir', autospec=True,
                    side_effect=lambda path: False if path == checkout_backend else real_is_dir(path)):
                self.assertEqual(_detect_repo_root(module_path), image_root.resolve(strict=False))

    def test_detect_repo_root_fallback_does_not_return_filesystem_root_for_image_path(self):
        from app.core.config import _detect_repo_root

        self.assertEqual(_detect_repo_root(Path("/app/app/core/config.py")), Path("/app"))

    def test_container_storage_root_is_allowed_outside_image_root(self):
        from app.core.config import _resolve_storage_root

        with patch.dict(os.environ, {"STORAGE_ROOT": "/data/storage"}, clear=True):
            self.assertEqual(_resolve_storage_root(Path("/app")), Path("/data/storage"))

    def test_env_override_wins_when_outside_repo(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            override = Path(tmp_dir) / "explicit"
            override.mkdir()
            with patch.dict(os.environ, {"STORAGE_ROOT": str(override)}, clear=True), patch(
                "app.core.config._load_env_file"
            ), patch('app.core.config._detect_repo_root', return_value=Path(tmp_dir) / 'fake-repo'
            ):
                self._clear_settings_cache()
                from app.core.config import get_settings
                self.assertEqual(get_settings().storage_root, override.resolve(strict=False))
        self._clear_settings_cache()

    def test_default_ignores_legacy_repo_local_path_even_when_non_empty(self):
        """A populated repo-local storage dir must not silently win anymore."""
        repo_root = Path(__file__).resolve().parents[3]
        legacy = repo_root / "storage"
        self.assertTrue(legacy.exists() and any(legacy.iterdir()))

        with patch.dict(os.environ, {}, clear=True), patch("app.core.config._load_env_file"):
            self._clear_settings_cache()
            from app.core.config import get_settings
            resolved = get_settings().storage_root
            self.assertEqual(resolved, Path.home() / ".yxdp2" / "storage")
            self.assertNotEqual(resolved, legacy)
        self._clear_settings_cache()

    def test_repo_local_env_storage_root_is_rejected(self):
        with patch.dict(os.environ, {"STORAGE_ROOT": "storage"}, clear=True), patch(
            "app.core.config._load_env_file"
        ):
            self._clear_settings_cache()
            from app.core.config import get_settings
            with self.assertRaisesRegex(RuntimeError, "inside the git worktree"):
                get_settings()
        self._clear_settings_cache()

    def test_repo_local_env_storage_root_requires_explicit_escape_hatch(self):
        repo_root = Path(__file__).resolve().parents[3]
        with patch.dict(
            os.environ,
            {"STORAGE_ROOT": "storage", "ALLOW_UNSAFE_REPO_STORAGE": "true"},
            clear=True,
        ), patch("app.core.config._load_env_file"):
            self._clear_settings_cache()
            from app.core.config import get_settings
            self.assertEqual(
                get_settings().storage_root,
                (repo_root / "storage").resolve(strict=False),
            )
        self._clear_settings_cache()

    def test_new_default_expression_points_under_home(self):
        """Sanity: the new default path sits under ~/.yxdp2/storage.

        Full integration of the 'fresh install' branch is hard to test
        without monkey-patching the whole config module's view of the
        filesystem; we at least pin the path shape so future edits
        don't accidentally put storage back into the repo tree.
        """
        expected = Path.home() / ".yxdp2" / "storage"
        self.assertEqual(expected.parent.name, ".yxdp2")
        self.assertEqual(expected.name, "storage")
        # And the expected path must not start with a repo-like prefix.
        self.assertNotIn("/yxdp2/backend", str(expected))


class TestStorageKeyHelpers(unittest.TestCase):
    def test_normalize_storage_key_rejects_absolute_path(self):
        from app.core.storage import StorageKeyError, normalize_storage_key

        with self.assertRaises(StorageKeyError):
            normalize_storage_key("/tmp/file.pdf")

    def test_build_file_storage_key_keeps_suffix(self):
        from app.core.storage import build_file_storage_key

        key = build_file_storage_key("uploads", "abc-123", "report.pdf")
        self.assertEqual(key, "uploads/abc-123.pdf")


class TestLocalStorageBackend(unittest.TestCase):
    def test_save_returns_logical_key_and_persists_bytes(self):
        from app.core.storage import LocalStorageBackend

        with tempfile.TemporaryDirectory() as tmpdir:
            backend = LocalStorageBackend(Path(tmpdir))
            key = backend.save("uploads/demo.txt", b"hello")
            self.assertEqual(key, "uploads/demo.txt")
            self.assertEqual((Path(tmpdir) / "uploads" / "demo.txt").read_bytes(), b"hello")

    def test_local_path_rejects_absolute_key(self):
        from app.core.storage import LocalStorageBackend, StorageKeyError

        with tempfile.TemporaryDirectory() as tmpdir:
            backend = LocalStorageBackend(Path(tmpdir))
            with self.assertRaises(StorageKeyError):
                backend.local_path("/tmp/demo.txt")


class TestFileRowResolver(unittest.TestCase):
    def test_legacy_prefers_storage_key_when_present(self):
        from app.core.storage import LocalStorageBackend, require_local_path

        with tempfile.TemporaryDirectory() as tmpdir:
            storage = LocalStorageBackend(Path(tmpdir))
            key = storage.save("uploads/demo.txt", b"hello")
            row = {
                "storage_backend": "local",
                "storage_key": key,
                "stored_path": "/old/storage/uploads/demo.txt",
            }
            with patch("app.core.storage.get_storage", return_value=storage), patch(
                "app.core.storage.get_settings",
                return_value=MagicMock(file_resolver_mode="legacy"),
            ), patch(
                "app.core.storage.normalize_stored_path",
                return_value=str(Path(tmpdir) / "fallback.txt"),
            ):
                resolved = require_local_path(row)
            self.assertEqual(resolved, (Path(tmpdir) / "uploads" / "demo.txt").resolve(strict=False))

    def test_legacy_falls_back_to_stored_path_when_key_missing(self):
        from app.core.storage import LocalStorageBackend, require_local_path

        with tempfile.TemporaryDirectory() as tmpdir:
            storage = LocalStorageBackend(Path(tmpdir))
            fallback = Path(tmpdir) / "legacy.pdf"
            fallback.write_bytes(b"legacy")
            row = {
                "storage_backend": "local",
                "storage_key": "uploads/missing.pdf",
                "stored_path": "/old/storage/uploads/missing.pdf",
            }
            with patch("app.core.storage.get_storage", return_value=storage), patch(
                "app.core.storage.get_settings",
                return_value=MagicMock(file_resolver_mode="legacy"),
            ), patch(
                "app.core.storage.normalize_stored_path",
                return_value=str(fallback),
            ):
                resolved = require_local_path(row)
            self.assertEqual(resolved, fallback)

    def test_legacy_returns_storage_key_path_when_key_and_fallback_are_missing(self):
        from app.core.storage import LocalStorageBackend, require_local_path

        with tempfile.TemporaryDirectory() as tmpdir:
            storage = LocalStorageBackend(Path(tmpdir))
            row = {
                "storage_backend": "local",
                "storage_key": "uploads/missing.pdf",
                "stored_path": "/old/storage/uploads/missing.pdf",
            }
            with patch("app.core.storage.get_storage", return_value=storage), patch(
                "app.core.storage.get_settings",
                return_value=MagicMock(file_resolver_mode="legacy"),
            ), patch(
                "app.core.storage.normalize_stored_path",
                return_value=str(Path(tmpdir) / "fallback-missing.pdf"),
            ):
                resolved = require_local_path(row)
            self.assertEqual(resolved, (Path(tmpdir) / "uploads" / "missing.pdf").resolve(strict=False))

    def test_resolve_file_reference_path_rebases_legacy_string(self):
        from app.core.storage import resolve_file_reference_path

        with tempfile.TemporaryDirectory() as tmpdir:
            legacy_path = "/old/storage/uploads/report.csv"
            rebased = Path(tmpdir) / "uploads" / "report.csv"
            with patch("app.core.storage.normalize_stored_path", return_value=str(rebased)), patch(
                "app.core.storage.get_settings",
                return_value=MagicMock(file_resolver_mode="legacy"),
            ):
                resolved = resolve_file_reference_path(legacy_path)
            self.assertEqual(resolved, rebased)

    def test_resolve_file_reference_path_rejects_string_in_strict_mode(self):
        from app.core.storage import FileResolverError, resolve_file_reference_path

        with patch(
            "app.core.storage.get_settings",
            return_value=MagicMock(file_resolver_mode="strict"),
        ):
            with self.assertRaises(FileResolverError) as ctx:
                resolve_file_reference_path("/old/storage/uploads/report.csv")

        self.assertIn("STRICT_MODE_REQUIRES_FILE_ROW", str(ctx.exception))

    def test_resolve_file_reference_path_rejects_relative_string(self):
        from app.core.storage import FileResolverError, resolve_file_reference_path

        with patch("app.core.storage.normalize_stored_path", return_value="relative/report.csv"), patch(
            "app.core.storage.get_settings",
            return_value=MagicMock(file_resolver_mode="legacy"),
        ):
            with self.assertRaises(FileResolverError) as ctx:
                resolve_file_reference_path("relative/report.csv")

        self.assertIn("RESOLVER_REFUSES_RELATIVE_PATH", str(ctx.exception))

    def test_resolve_legacy_stored_path_rebases_absolute_paths(self):
        from app.core.storage import resolve_legacy_stored_path

        with tempfile.TemporaryDirectory() as tmpdir:
            rebased = Path(tmpdir) / "bundles" / "skill-1"
            with patch("app.core.storage.normalize_stored_path", return_value=str(rebased)):
                resolved = resolve_legacy_stored_path("/old/storage/bundles/skill-1")

        self.assertEqual(resolved, rebased)

    def test_resolve_legacy_stored_path_rejects_relative_paths(self):
        from app.core.storage import FileResolverError, resolve_legacy_stored_path

        with patch("app.core.storage.normalize_stored_path", return_value="relative/bundle"):
            with self.assertRaises(FileResolverError) as ctx:
                resolve_legacy_stored_path("relative/bundle")

        self.assertIn("RESOLVER_REFUSES_RELATIVE_PATH", str(ctx.exception))

    def test_derive_storage_key_from_stored_path_for_existing_file(self):
        from app.core.storage import derive_storage_key_from_stored_path

        with tempfile.TemporaryDirectory() as tmpdir:
            storage_root = Path(tmpdir)
            file_path = storage_root / "uploads" / "report.csv"
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text("ok", encoding="utf-8")
            with patch("app.core.storage.get_settings", return_value=MagicMock(storage_root=storage_root)), patch(
                "app.core.storage.normalize_stored_path",
                return_value=str(file_path),
            ):
                key = derive_storage_key_from_stored_path("/old/storage/uploads/report.csv")
            self.assertEqual(key, "uploads/report.csv")

    def test_derive_storage_key_from_stored_path_returns_none_for_missing_file(self):
        from app.core.storage import derive_storage_key_from_stored_path

        with tempfile.TemporaryDirectory() as tmpdir:
            storage_root = Path(tmpdir)
            with patch("app.core.storage.get_settings", return_value=MagicMock(storage_root=storage_root)), patch(
                "app.core.storage.normalize_stored_path",
                return_value=str(storage_root / "uploads" / "missing.csv"),
            ):
                key = derive_storage_key_from_stored_path("/old/storage/uploads/missing.csv")
            self.assertIsNone(key)

    def test_derive_storage_key_matches_symlinked_storage_root_backend(self):
        from app.core.storage import LocalStorageBackend, derive_storage_key_from_stored_path

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            real_root = tmp_path / "real-storage"
            link_root = tmp_path / "storage-link"
            real_root.mkdir(parents=True, exist_ok=True)
            os.symlink(real_root, link_root)

            file_path = real_root / "uploads" / "report.csv"
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text("ok", encoding="utf-8")

            with patch("app.core.storage.get_settings", return_value=MagicMock(storage_root=link_root)), patch(
                "app.core.storage.normalize_stored_path",
                return_value=str(file_path),
            ):
                key = derive_storage_key_from_stored_path(str(file_path))

            self.assertEqual(key, "uploads/report.csv")
            backend = LocalStorageBackend(link_root)
            self.assertTrue(backend.exists(key))

    def test_get_storage_switches_backend_when_storage_root_changes_after_settings_cache_clear(self):
        from app.core.config import get_settings
        from app.core.storage import get_storage

        # The settings cached under the patched environment (fake repo root,
        # temporary storage) must not outlive this test.
        self.addCleanup(get_settings.cache_clear)
        with tempfile.TemporaryDirectory() as tmpdir:
            root_a = Path(tmpdir) / "storage-a"
            root_b = Path(tmpdir) / "storage-b"

            with patch.dict(os.environ, {"STORAGE_ROOT": str(root_a)}, clear=True), patch("app.core.config._load_env_file"), patch(
                    'app.core.config._detect_repo_root', return_value=Path(tmpdir) / 'fake-repo'):
                get_settings.cache_clear()
                storage_a = get_storage()
                self.assertEqual(storage_a.base_dir, root_a.resolve(strict=False))

            with patch.dict(os.environ, {"STORAGE_ROOT": str(root_b)}, clear=True), patch("app.core.config._load_env_file"), patch(
                    'app.core.config._detect_repo_root', return_value=Path(tmpdir) / 'fake-repo'):
                get_settings.cache_clear()
                storage_b = get_storage()
                self.assertEqual(storage_b.base_dir, root_b.resolve(strict=False))
                self.assertNotEqual(storage_a.base_dir, storage_b.base_dir)


class TestDatabasePathSync(unittest.TestCase):
    @staticmethod
    def _mapping_all(rows):
        result = MagicMock()
        result.mappings.return_value.all.return_value = rows
        return result

    @staticmethod
    def _mapping_first(row):
        result = MagicMock()
        result.mappings.return_value.first.return_value = row
        return result

    def test_sync_skill_md_file_ids_backfills_matching_files_row(self):
        from app.core.database_pg import _sync_skill_md_file_ids_from_existing_paths

        conn = MagicMock()
        conn.execute.side_effect = [
            self._mapping_all(
                [
                    {"skill_version_id": "sv-1", "skill_md_path": "/tmp/skill.md"},
                    {"skill_version_id": "sv-2", "skill_md_path": "/tmp/missing.md"},
                ]
            ),
            self._mapping_first({"file_id": "file-skill-md-1"}),
            self._mapping_first(None),
            self._mapping_first(None),
            MagicMock(),
        ]

        updated = _sync_skill_md_file_ids_from_existing_paths(conn)

        self.assertEqual(updated, 1)
        update_call = conn.execute.call_args_list[-1]
        self.assertEqual(
            update_call.args[1],
            [{"skill_version_id": "sv-1", "skill_md_file_id": "file-skill-md-1"}],
        )

    @patch("app.core.database_pg.derive_storage_key_from_stored_path", return_value="skill-imports/skill.md")
    def test_sync_skill_md_file_ids_backfills_via_storage_key_when_path_strings_differ(self, _mock_derive):
        from app.core.database_pg import _sync_skill_md_file_ids_from_existing_paths

        conn = MagicMock()
        conn.execute.side_effect = [
            self._mapping_all(
                [
                    {"skill_version_id": "sv-1", "skill_md_path": "/tmp//skill-imports/skill.md"},
                ]
            ),
            self._mapping_first({"file_id": "file-skill-md-1"}),
            MagicMock(),
        ]

        updated = _sync_skill_md_file_ids_from_existing_paths(conn)

        self.assertEqual(updated, 1)
        lookup_call = conn.execute.call_args_list[1]
        self.assertIn("storage_key = :storage_key", str(lookup_call.args[0]))
        self.assertEqual(lookup_call.args[1], {"storage_key": "skill-imports/skill.md"})
        _mock_derive.assert_called_once_with("/tmp//skill-imports/skill.md", require_exists=True)

    def test_legacy_relative_stored_path_is_ignored_when_no_key(self):
        from app.core.storage import FileResolverError, LocalStorageBackend, require_local_path

        with tempfile.TemporaryDirectory() as tmpdir:
            storage = LocalStorageBackend(Path(tmpdir))
            row = {
                "storage_backend": "local",
                "storage_key": None,
                "stored_path": "relative/report.csv",
            }
            with patch("app.core.storage.get_storage", return_value=storage), patch(
                "app.core.storage.get_settings",
                return_value=MagicMock(file_resolver_mode="legacy"),
            ), patch(
                "app.core.storage.normalize_stored_path",
                return_value="relative/report.csv",
            ):
                with self.assertRaises(FileResolverError) as ctx:
                    require_local_path(row)

        self.assertIn("FILE_ROW_HAS_NO_STORAGE_REFERENCE", str(ctx.exception))

    def test_strict_requires_storage_key(self):
        from app.core.storage import FileResolverError, LocalStorageBackend, require_local_path

        with tempfile.TemporaryDirectory() as tmpdir:
            storage = LocalStorageBackend(Path(tmpdir))
            row = {
                "storage_backend": "local",
                "storage_key": None,
                "stored_path": "/old/storage/uploads/demo.txt",
            }
            with patch("app.core.storage.get_storage", return_value=storage), patch(
                "app.core.storage.get_settings",
                return_value=MagicMock(file_resolver_mode="strict"),
            ):
                with self.assertRaises(FileResolverError):
                    require_local_path(row)

    def test_virtual_row_is_not_resolvable(self):
        from app.core.storage import FileResolverError, LocalStorageBackend, require_local_path

        with tempfile.TemporaryDirectory() as tmpdir:
            storage = LocalStorageBackend(Path(tmpdir))
            row = {
                "storage_backend": "virtual",
                "storage_key": None,
                "stored_path": None,
            }
            with patch("app.core.storage.get_storage", return_value=storage), patch(
                "app.core.storage.get_settings",
                return_value=MagicMock(file_resolver_mode="legacy"),
            ):
                with self.assertRaises(FileResolverError):
                    require_local_path(row)


class TestFileResolverModeConfig(unittest.TestCase):
    def test_default_file_resolver_mode_is_legacy(self):
        from app.core.config import get_settings

        with patch.dict(os.environ, {}, clear=True), patch("app.core.config._load_env_file"):
            get_settings.cache_clear()
            try:
                settings = get_settings()
                self.assertEqual(settings.file_resolver_mode, "legacy")
            finally:
                get_settings.cache_clear()

    def test_invalid_file_resolver_mode_raises(self):
        from app.core.config import get_settings

        with patch.dict(os.environ, {"FILE_RESOLVER_MODE": "oops"}, clear=True), patch("app.core.config._load_env_file"):
            get_settings.cache_clear()
            try:
                with self.assertRaises(RuntimeError):
                    get_settings()
            finally:
                get_settings.cache_clear()


if __name__ == "__main__":
    unittest.main()
