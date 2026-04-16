from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch


class TestStorageIntegrityService(unittest.TestCase):
    @patch("app.services.storage_integrity_service.purge_storage_integrity_scan_runs", return_value=0)
    @patch("app.services.storage_integrity_service.executemany")
    @patch("app.services.storage_integrity_service.execute")
    @patch("app.services.storage_integrity_service.fetch_one", return_value={"locked": True})
    @patch("app.services.storage_integrity_service.fetch_all")
    @patch("app.services.storage_integrity_service.get_storage")
    def test_scan_storage_integrity_updates_files_and_records_run(
        self,
        mock_get_storage,
        mock_fetch_all,
        mock_fetch_one,
        mock_execute,
        mock_executemany,
        mock_purge,
    ):
        from app.services.storage_integrity_service import scan_storage_integrity

        storage = MagicMock()
        storage.exists.side_effect = lambda key: key == "uploads/ok.pdf"
        mock_get_storage.return_value = storage
        mock_fetch_all.return_value = [
            {
                "file_id": "f-ok",
                "storage_backend": "local",
                "storage_key": "uploads/ok.pdf",
                "storage_status": "unknown",
                "storage_missing_detected_at": None,
                "created_at": "2026-04-15T00:00:00+00:00",
            },
            {
                "file_id": "f-missing",
                "storage_backend": "local",
                "storage_key": "uploads/missing.pdf",
                "storage_status": "available",
                "storage_missing_detected_at": None,
                "created_at": "2026-04-15T00:01:00+00:00",
            },
            {
                "file_id": "f-recent",
                "storage_backend": "local",
                "storage_key": "uploads/recent.pdf",
                "storage_status": "unknown",
                "storage_missing_detected_at": None,
                "created_at": "2026-04-15T00:09:00+00:00",
            },
        ]

        result = scan_storage_integrity(
            MagicMock(),
            scan_mode="manual",
            now_iso="2026-04-15T00:10:00+00:00",
        )

        self.assertEqual(result["total_files"], 2)
        self.assertEqual(result["missing_count"], 1)
        self.assertEqual(result["newly_missing_count"], 1)
        self.assertEqual(result["notes"]["skipped_recent_files"], 1)
        self.assertEqual(result["notes"]["purged_old_scan_runs"], 0)
        self.assertTrue(result["scan_run_recorded"])
        mock_executemany.assert_called_once()
        self.assertIn("UPDATE files", mock_executemany.call_args[0][1])
        self.assertEqual(len(mock_executemany.call_args[0][2]), 2)
        self.assertTrue(any("INSERT INTO storage_integrity_scan_runs" in call.args[1] for call in mock_execute.call_args_list))

    @patch("app.services.storage_integrity_service.purge_storage_integrity_scan_runs", return_value=0)
    @patch("app.services.storage_integrity_service.executemany")
    @patch("app.services.storage_integrity_service.fetch_all")
    @patch("app.services.storage_integrity_service.get_storage")
    @patch("app.services.storage_integrity_service.execute")
    @patch("app.services.storage_integrity_service.fetch_one", return_value={"locked": True})
    @patch("app.services.storage_integrity_service._legacy_path_exists", return_value=True)
    def test_scan_storage_integrity_legacy_row_without_storage_key_stays_available(
        self,
        mock_legacy_exists,
        mock_fetch_one,
        mock_execute,
        mock_get_storage,
        mock_fetch_all,
        mock_executemany,
        mock_purge,
    ):
        from app.services.storage_integrity_service import scan_storage_integrity

        mock_get_storage.return_value = MagicMock()
        mock_fetch_all.return_value = [
            {
                "file_id": "f-no-key",
                "storage_backend": "local",
                "storage_key": None,
                "stored_path": "/old/storage/uploads/legacy.pdf",
                "storage_status": "unknown",
                "storage_missing_detected_at": None,
                "created_at": "2026-04-15T00:00:00+00:00",
            },
        ]

        result = scan_storage_integrity(
            MagicMock(),
            scan_mode="manual",
            now_iso="2026-04-15T00:10:00+00:00",
        )

        self.assertEqual(result["missing_count"], 0)
        self.assertEqual(result["notes"]["missing_storage_key_count"], 1)
        self.assertEqual(result["notes"]["legacy_available_without_key_count"], 1)
        self.assertEqual(result["notes"]["unknown_without_key_count"], 0)
        mock_executemany.assert_called_once()

    @patch("app.services.storage_integrity_service.purge_storage_integrity_scan_runs", return_value=0)
    @patch("app.services.storage_integrity_service.executemany")
    @patch("app.services.storage_integrity_service.fetch_all")
    @patch("app.services.storage_integrity_service.get_storage")
    @patch("app.services.storage_integrity_service.execute")
    @patch("app.services.storage_integrity_service.fetch_one", return_value={"locked": True})
    @patch("app.services.storage_integrity_service._legacy_path_exists", return_value=False)
    def test_scan_storage_integrity_row_without_storage_key_becomes_unknown_not_missing(
        self,
        mock_legacy_exists,
        mock_fetch_one,
        mock_execute,
        mock_get_storage,
        mock_fetch_all,
        mock_executemany,
        mock_purge,
    ):
        from app.services.storage_integrity_service import scan_storage_integrity

        mock_get_storage.return_value = MagicMock()
        mock_fetch_all.return_value = [
            {
                "file_id": "f-no-key",
                "storage_backend": "local",
                "storage_key": None,
                "stored_path": "/old/storage/uploads/missing.pdf",
                "storage_status": "available",
                "storage_missing_detected_at": None,
                "created_at": "2026-04-15T00:00:00+00:00",
            },
        ]

        result = scan_storage_integrity(
            MagicMock(),
            scan_mode="manual",
            now_iso="2026-04-15T00:10:00+00:00",
        )

        self.assertEqual(result["missing_count"], 0)
        self.assertEqual(result["newly_missing_count"], 0)
        self.assertEqual(result["notes"]["missing_storage_key_count"], 1)
        self.assertEqual(result["notes"]["unknown_without_key_count"], 1)
        mock_executemany.assert_called_once()

    @patch("app.services.storage_integrity_service.purge_storage_integrity_scan_runs", return_value=0)
    @patch("app.services.storage_integrity_service.executemany")
    @patch("app.services.storage_integrity_service.fetch_all")
    @patch("app.services.storage_integrity_service.get_storage")
    @patch("app.services.storage_integrity_service.execute")
    @patch("app.services.storage_integrity_service.fetch_one", return_value={"locked": True})
    @patch("app.services.storage_integrity_service._legacy_path_exists", return_value=True)
    @patch("app.services.storage_integrity_service.derive_storage_key_from_stored_path", return_value="uploads/healed.pdf")
    def test_scan_storage_integrity_stale_storage_key_is_healed_when_legacy_path_maps_to_storage_root(
        self,
        mock_derive_key,
        mock_legacy_exists,
        mock_fetch_one,
        mock_execute,
        mock_get_storage,
        mock_fetch_all,
        mock_executemany,
        mock_purge,
    ):
        from app.services.storage_integrity_service import scan_storage_integrity

        storage = MagicMock()
        storage.exists.side_effect = lambda key: key == "uploads/healed.pdf"
        mock_get_storage.return_value = storage
        mock_fetch_all.return_value = [
            {
                "file_id": "f-stale-key",
                "storage_backend": "local",
                "storage_key": "uploads/stale.pdf",
                "stored_path": "/old/storage/uploads/stale.pdf",
                "storage_status": "unknown",
                "storage_missing_detected_at": None,
                "created_at": "2026-04-15T00:00:00+00:00",
            },
        ]

        with patch(
            "app.services.storage_integrity_service.get_settings",
            return_value=MagicMock(file_resolver_mode="legacy"),
        ):
            result = scan_storage_integrity(
                MagicMock(),
                scan_mode="manual",
                now_iso="2026-04-15T00:10:00+00:00",
            )

        self.assertEqual(result["missing_count"], 0)
        self.assertEqual(result["notes"]["missing_on_disk_count"], 0)
        self.assertEqual(result["notes"]["legacy_available_with_stale_key_count"], 0)
        self.assertEqual(result["notes"]["healed_storage_key_count"], 1)
        self.assertEqual(result["notes"]["strict_incompatible_rows"], 0)
        self.assertEqual(mock_executemany.call_count, 1)
        heal_sql = mock_executemany.call_args[0][1]
        self.assertIn("SET storage_key = %s", heal_sql)
        heal_params = mock_executemany.call_args[0][2]
        self.assertEqual(heal_params[0][-1], "local")

    @patch("app.services.storage_integrity_service.purge_storage_integrity_scan_runs", return_value=0)
    @patch("app.services.storage_integrity_service.executemany")
    @patch("app.services.storage_integrity_service.fetch_all")
    @patch("app.services.storage_integrity_service.get_storage")
    @patch("app.services.storage_integrity_service.execute")
    @patch("app.services.storage_integrity_service.fetch_one", return_value={"locked": True})
    @patch("app.services.storage_integrity_service._legacy_path_exists", return_value=True)
    @patch("app.services.storage_integrity_service.derive_storage_key_from_stored_path", return_value="uploads/healed-strict.pdf")
    def test_scan_storage_integrity_strict_mode_heals_stale_storage_key_when_derivable(
        self,
        _mock_derive_key,
        _mock_legacy_exists,
        _mock_fetch_one,
        mock_execute,
        mock_get_storage,
        mock_fetch_all,
        mock_executemany,
        _mock_purge,
    ):
        from app.services.storage_integrity_service import scan_storage_integrity

        storage = MagicMock()
        storage.exists.side_effect = lambda key: key == "uploads/healed-strict.pdf"
        mock_get_storage.return_value = storage
        mock_fetch_all.return_value = [
            {
                "file_id": "f-stale-key",
                "storage_backend": "local",
                "storage_key": "uploads/stale.pdf",
                "stored_path": "/old/storage/uploads/stale.pdf",
                "storage_status": "unknown",
                "storage_missing_detected_at": None,
                "created_at": "2026-04-15T00:00:00+00:00",
            },
        ]

        with patch(
            "app.services.storage_integrity_service.get_settings",
            return_value=MagicMock(file_resolver_mode="strict"),
        ):
            result = scan_storage_integrity(
                MagicMock(),
                scan_mode="manual",
                now_iso="2026-04-15T00:10:00+00:00",
            )

        self.assertEqual(result["missing_count"], 0)
        self.assertEqual(result["notes"]["missing_on_disk_count"], 0)
        self.assertEqual(result["notes"]["healed_storage_key_count"], 1)
        self.assertEqual(result["notes"]["legacy_available_with_stale_key_count"], 0)
        self.assertEqual(result["notes"]["strict_incompatible_rows"], 0)
        mock_executemany.assert_called_once()

    @patch("app.services.storage_integrity_service.purge_storage_integrity_scan_runs", return_value=0)
    @patch("app.services.storage_integrity_service.executemany")
    @patch("app.services.storage_integrity_service.fetch_all")
    @patch("app.services.storage_integrity_service.get_storage")
    @patch("app.services.storage_integrity_service.execute")
    @patch("app.services.storage_integrity_service.fetch_one", return_value={"locked": True})
    @patch("app.services.storage_integrity_service._legacy_path_exists", return_value=True)
    @patch("app.services.storage_integrity_service.derive_storage_key_from_stored_path", return_value="uploads/healed-strict.pdf")
    def test_scan_storage_integrity_does_not_heal_unreadable_derived_key(
        self,
        _mock_derive_key,
        _mock_legacy_exists,
        _mock_fetch_one,
        _mock_execute,
        mock_get_storage,
        mock_fetch_all,
        mock_executemany,
        _mock_purge,
    ):
        from app.services.storage_integrity_service import scan_storage_integrity

        storage = MagicMock()
        storage.exists.return_value = False
        mock_get_storage.return_value = storage
        mock_fetch_all.return_value = [
            {
                "file_id": "f-stale-key",
                "storage_backend": "local",
                "storage_key": "uploads/stale.pdf",
                "stored_path": "/old/storage/uploads/stale.pdf",
                "storage_status": "unknown",
                "storage_missing_detected_at": None,
                "created_at": "2026-04-15T00:00:00+00:00",
            },
        ]

        with patch(
            "app.services.storage_integrity_service.get_settings",
            return_value=MagicMock(file_resolver_mode="strict"),
        ):
            result = scan_storage_integrity(
                MagicMock(),
                scan_mode="manual",
                now_iso="2026-04-15T00:10:00+00:00",
            )

        self.assertEqual(result["missing_count"], 1)
        self.assertEqual(result["notes"]["healed_storage_key_count"], 0)
        mock_executemany.assert_called_once()

    @patch("app.services.storage_integrity_service.purge_storage_integrity_scan_runs", return_value=0)
    @patch("app.services.storage_integrity_service.executemany")
    @patch("app.services.storage_integrity_service.fetch_all")
    @patch("app.services.storage_integrity_service.get_storage")
    @patch("app.services.storage_integrity_service.execute")
    @patch("app.services.storage_integrity_service.fetch_one", return_value={"locked": True})
    @patch("app.services.storage_integrity_service.derive_storage_key_from_stored_path", return_value="uploads/healed-no-key.pdf")
    def test_scan_storage_integrity_does_not_heal_missing_key_when_derived_key_is_unreadable(
        self,
        _mock_derive_key,
        _mock_fetch_one,
        _mock_execute,
        mock_get_storage,
        mock_fetch_all,
        mock_executemany,
        _mock_purge,
    ):
        from app.services.storage_integrity_service import scan_storage_integrity

        storage = MagicMock()
        storage.exists.return_value = False
        mock_get_storage.return_value = storage
        mock_fetch_all.return_value = [
            {
                "file_id": "f-no-key",
                "storage_backend": "local",
                "storage_key": None,
                "stored_path": "/old/storage/uploads/legacy.pdf",
                "storage_status": "unknown",
                "storage_missing_detected_at": None,
                "created_at": "2026-04-15T00:00:00+00:00",
            },
        ]

        with patch(
            "app.services.storage_integrity_service.get_settings",
            return_value=MagicMock(file_resolver_mode="strict"),
        ):
            result = scan_storage_integrity(
                MagicMock(),
                scan_mode="manual",
                now_iso="2026-04-15T00:10:00+00:00",
            )

        self.assertEqual(result["missing_count"], 0)
        self.assertEqual(result["notes"]["healed_storage_key_count"], 0)
        self.assertEqual(result["notes"]["unknown_without_key_count"], 1)
        mock_executemany.assert_called_once()

    @patch("app.services.storage_integrity_service.purge_storage_integrity_scan_runs", return_value=0)
    @patch("app.services.storage_integrity_service.executemany")
    @patch("app.services.storage_integrity_service.fetch_all")
    @patch("app.services.storage_integrity_service.get_storage")
    @patch("app.services.storage_integrity_service.execute")
    @patch("app.services.storage_integrity_service.fetch_one", return_value={"locked": True})
    @patch("app.services.storage_integrity_service.derive_storage_key_from_stored_path", return_value="uploads/healed-no-key.pdf")
    def test_scan_storage_integrity_healed_missing_key_is_not_counted_as_unresolved_missing(
        self,
        _mock_derive_key,
        _mock_fetch_one,
        _mock_execute,
        mock_get_storage,
        mock_fetch_all,
        mock_executemany,
        _mock_purge,
    ):
        from app.services.storage_integrity_service import scan_storage_integrity

        storage = MagicMock()
        storage.exists.side_effect = lambda key: key == "uploads/healed-no-key.pdf"
        mock_get_storage.return_value = storage
        mock_fetch_all.return_value = [
            {
                "file_id": "f-no-key",
                "storage_backend": "local",
                "storage_key": None,
                "stored_path": "/old/storage/uploads/legacy.pdf",
                "storage_status": "unknown",
                "storage_missing_detected_at": None,
                "created_at": "2026-04-15T00:00:00+00:00",
            },
        ]

        with patch(
            "app.services.storage_integrity_service.get_settings",
            return_value=MagicMock(file_resolver_mode="strict"),
        ):
            result = scan_storage_integrity(
                MagicMock(),
                scan_mode="manual",
                now_iso="2026-04-15T00:10:00+00:00",
            )

        self.assertEqual(result["missing_count"], 0)
        self.assertEqual(result["notes"]["missing_storage_key_count"], 0)
        self.assertEqual(result["notes"]["healed_storage_key_count"], 1)
        mock_executemany.assert_called_once()

    @patch("app.services.storage_integrity_service.fetch_one", return_value={"locked": True})
    @patch("app.services.storage_integrity_service.executemany")
    @patch("app.services.storage_integrity_service.fetch_all")
    @patch("app.services.storage_integrity_service._legacy_path_exists", return_value=True)
    @patch("app.services.storage_integrity_service.derive_storage_key_from_stored_path", return_value=None)
    def test_archive_strict_incompatible_files_archives_missing_and_stale_key_rows(
        self,
        _mock_derive,
        _mock_legacy_exists,
        mock_fetch_all,
        mock_executemany,
        _mock_fetch_one,
    ):
        from app.services.storage_integrity_service import archive_strict_incompatible_files

        mock_fetch_all.return_value = [
            {
                "file_id": "f-missing-key",
                "original_name": "legacy-a.pdf",
                "source_channel": "legacy",
                "storage_key": None,
                "stored_path": "/old/storage/uploads/legacy-a.pdf",
            },
            {
                "file_id": "f-stale-key",
                "original_name": "legacy-b.pdf",
                "source_channel": "chat_upload",
                "storage_key": "uploads/legacy-b.pdf",
                "stored_path": "/old/storage/uploads/legacy-b.pdf",
            },
        ]

        result = archive_strict_incompatible_files(MagicMock(), now_iso="2026-04-15T00:10:00+00:00")

        self.assertEqual(result["archived_count"], 2)
        self.assertEqual(result["reason_counts"]["missing_storage_key"], 1)
        self.assertEqual(result["reason_counts"]["stale_storage_key"], 1)
        self.assertEqual(len(result["archived_files_sample"]), 2)
        mock_executemany.assert_called_once()
        archive_sql = mock_executemany.call_args[0][1]
        self.assertIn("SET lifecycle_status = 'archived'", archive_sql)

    @patch("app.services.storage_integrity_service.fetch_one", return_value={"locked": True})
    @patch("app.services.storage_integrity_service.executemany")
    @patch("app.services.storage_integrity_service.fetch_all")
    @patch("app.services.storage_integrity_service.get_storage")
    @patch("app.services.storage_integrity_service.derive_storage_key_from_stored_path", return_value="uploads/healed.pdf")
    def test_archive_strict_incompatible_heals_missing_storage_key_rows_when_possible(
        self,
        _mock_derive,
        mock_get_storage,
        mock_fetch_all,
        mock_executemany,
        _mock_fetch_one,
    ):
        from app.services.storage_integrity_service import archive_strict_incompatible_files

        storage = MagicMock()
        storage.exists.side_effect = lambda key: key == "uploads/healed.pdf"
        mock_get_storage.return_value = storage
        mock_fetch_all.return_value = [
            {
                "file_id": "f-heal",
                "original_name": "legacy-a.pdf",
                "source_channel": "legacy",
                "storage_key": None,
                "stored_path": "/old/storage/uploads/legacy-a.pdf",
            },
        ]

        result = archive_strict_incompatible_files(MagicMock(), now_iso="2026-04-15T00:10:00+00:00")

        self.assertEqual(result["archived_count"], 0)
        self.assertEqual(result["healed_count"], 1)
        self.assertEqual(result["healed_files_sample"][0]["healed_storage_key"], "uploads/healed.pdf")
        heal_sql = mock_executemany.call_args[0][1]
        self.assertIn("SET storage_key = %s", heal_sql)
        heal_params = mock_executemany.call_args[0][2]
        self.assertEqual(heal_params[0][-1], "local")

    @patch("app.services.storage_integrity_service.fetch_one", return_value={"locked": True})
    @patch("app.services.storage_integrity_service.executemany")
    @patch("app.services.storage_integrity_service.fetch_all")
    @patch("app.services.storage_integrity_service.get_storage")
    @patch("app.services.storage_integrity_service.derive_storage_key_from_stored_path", return_value="uploads/healed.pdf")
    def test_archive_strict_incompatible_does_not_overwrite_existing_readable_storage_key(
        self,
        _mock_derive,
        mock_get_storage,
        mock_fetch_all,
        mock_executemany,
        _mock_fetch_one,
    ):
        from app.services.storage_integrity_service import archive_strict_incompatible_files

        storage = MagicMock()
        storage.exists.return_value = True
        mock_get_storage.return_value = storage
        mock_fetch_all.return_value = [
            {
                "file_id": "f-keep-key",
                "original_name": "legacy-a.pdf",
                "source_channel": "legacy",
                "storage_key": "uploads/current.pdf",
                "stored_path": "/old/storage/uploads/legacy-a.pdf",
            },
        ]

        result = archive_strict_incompatible_files(MagicMock(), now_iso="2026-04-15T00:10:00+00:00")

        self.assertEqual(result["archived_count"], 0)
        self.assertEqual(result["healed_count"], 0)
        mock_executemany.assert_not_called()

    @patch("app.services.storage_integrity_service.fetch_one", return_value={"locked": False})
    def test_archive_strict_incompatible_requires_maintenance_lock(self, mock_fetch_one):
        from app.services.storage_integrity_service import archive_strict_incompatible_files

        with self.assertRaises(ValueError):
            archive_strict_incompatible_files(MagicMock(), now_iso="2026-04-15T00:10:00+00:00")

    @patch("app.services.storage_integrity_service.fetch_one", return_value={"locked": False})
    def test_scan_storage_integrity_requires_maintenance_lock(self, mock_fetch_one):
        from app.core.advisory_locks import StorageMaintenanceLocked
        from app.services.storage_integrity_service import scan_storage_integrity

        with self.assertRaises(StorageMaintenanceLocked):
            scan_storage_integrity(
                MagicMock(),
                scan_mode="manual",
                now_iso="2026-04-15T00:10:00+00:00",
            )

    @patch(
        "app.services.storage_integrity_service.fetch_all",
        return_value=[
            {
                "scan_run_id": "scan-baseline",
                "started_at": "2026-04-15T00:00:00+00:00",
                "missing_count": 0,
                "notes_json": "{\"phase\":\"baseline\",\"allowed_residual_missing\":0}",
            }
        ],
    )
    def test_pre_cutover_gate_fails_when_strict_incompatible_rows_remain(self, mock_fetch_all):
        from app.services.storage_integrity_service import evaluate_pre_cutover_gate

        gate = evaluate_pre_cutover_gate(
            MagicMock(),
            missing_count=0,
            strict_incompatible_rows=2,
        )

        self.assertFalse(gate["passes"])
        self.assertIn("strict_incompatible_rows=2", gate["reason"])

    @patch("app.services.storage_integrity_service.fetch_all", return_value=[])
    def test_pre_cutover_gate_without_baseline_requires_zero_missing(self, mock_fetch_all):
        from app.services.storage_integrity_service import evaluate_pre_cutover_gate

        gate = evaluate_pre_cutover_gate(MagicMock(), missing_count=1)

        self.assertFalse(gate["passes"])
        self.assertEqual(gate["expected_missing"], 0)

    @patch(
        "app.services.storage_integrity_service.fetch_all",
        return_value=[
            {
                "scan_run_id": "scan-1",
                "started_at": "2026-04-15T00:00:00+00:00",
                "missing_count": 11,
                "notes_json": "{\"phase\":\"baseline\",\"allowed_residual_missing\":10}",
            }
        ],
    )
    def test_pre_cutover_gate_uses_baseline_allowance(self, mock_fetch_all):
        from app.services.storage_integrity_service import evaluate_pre_cutover_gate

        gate = evaluate_pre_cutover_gate(MagicMock(), missing_count=11)
        self.assertTrue(gate["passes"])
        self.assertEqual(gate["baseline_scan_run_id"], "scan-1")
        self.assertEqual(gate["tolerance"], 1)
        self.assertIn("expected_missing=10", gate["reason"])

    @patch(
        "app.services.storage_integrity_service.fetch_all",
        return_value=[
            {
                "scan_run_id": "scan-cutover",
                "started_at": "2026-04-15T00:05:00+00:00",
                "missing_count": 0,
                "notes_json": "{\"phase\":\"cutover\"}",
            },
            {
                "scan_run_id": "scan-baseline",
                "started_at": "2026-04-15T00:00:00+00:00",
                "missing_count": 2,
                "notes_json": "{\"phase\":\"baseline\",\"allowed_residual_missing\":2}",
            },
        ],
    )
    def test_pre_cutover_gate_skips_non_baseline_runs_when_loading_latest_baseline(self, mock_fetch_all):
        from app.services.storage_integrity_service import evaluate_pre_cutover_gate

        gate = evaluate_pre_cutover_gate(MagicMock(), missing_count=2)

        self.assertTrue(gate["passes"])
        self.assertEqual(gate["baseline_scan_run_id"], "scan-baseline")

    @patch(
        "app.services.storage_integrity_service.fetch_all",
        return_value=[
            {
                "scan_run_id": "scan-small",
                "started_at": "2026-04-15T00:00:00+00:00",
                "missing_count": 5,
                "notes_json": "{\"phase\":\"baseline\",\"allowed_residual_missing\":5}",
            }
        ],
    )
    def test_pre_cutover_gate_small_baseline_allows_plus_one(self, mock_fetch_all):
        from app.services.storage_integrity_service import evaluate_pre_cutover_gate

        gate = evaluate_pre_cutover_gate(MagicMock(), missing_count=6)
        self.assertTrue(gate["passes"])
        self.assertEqual(gate["tolerance"], 1)

    @patch("app.services.storage_integrity_service.purge_storage_integrity_scan_runs", return_value=2)
    @patch("app.services.storage_integrity_service.executemany")
    @patch("app.services.storage_integrity_service.execute")
    @patch("app.services.storage_integrity_service.fetch_one", return_value={"locked": True})
    @patch("app.services.storage_integrity_service.fetch_all", return_value=[])
    @patch("app.services.storage_integrity_service.get_storage")
    def test_baseline_scan_auto_records_current_missing_count(
        self,
        mock_get_storage,
        mock_fetch_all,
        mock_fetch_one,
        mock_execute,
        mock_executemany,
        mock_purge,
    ):
        from app.services.storage_integrity_service import scan_storage_integrity

        mock_get_storage.return_value = MagicMock()

        result = scan_storage_integrity(
            MagicMock(),
            scan_mode="pre_cutover",
            notes={"phase": "baseline"},
            now_iso="2026-04-15T00:10:00+00:00",
        )

        self.assertNotIn("gate", result)
        self.assertEqual(result["notes"]["allowed_residual_missing"], 0)
        self.assertEqual(result["notes"]["purged_old_scan_runs"], 2)
        mock_executemany.assert_not_called()

    @patch("app.services.storage_integrity_service.execute")
    @patch("app.services.storage_integrity_service.fetch_all")
    def test_purge_storage_integrity_scan_runs_deletes_old_rows(self, mock_fetch_all, mock_execute):
        from app.services.storage_integrity_service import purge_storage_integrity_scan_runs

        mock_fetch_all.return_value = [
            {"scan_run_id": "scan-old-1"},
            {"scan_run_id": "scan-old-2"},
        ]

        deleted = purge_storage_integrity_scan_runs(
            MagicMock(),
            now_iso="2026-04-15T00:00:00+00:00",
            keep_recent=100,
            max_age_days=90,
        )

        self.assertEqual(deleted, 2)
        purge_sql = mock_fetch_all.call_args[0][1]
        self.assertIn("scan_mode <> 'pre_cutover'", purge_sql)
        self.assertIn("WHERE scan_mode <> 'pre_cutover'", purge_sql)
        self.assertIn("DELETE FROM storage_integrity_scan_runs", mock_execute.call_args[0][1])

    @patch("app.services.storage_integrity_service.purge_storage_integrity_scan_runs", side_effect=RuntimeError("purge busy"))
    @patch("app.services.storage_integrity_service.executemany")
    @patch("app.services.storage_integrity_service.execute")
    @patch("app.services.storage_integrity_service.fetch_one", return_value={"locked": True})
    @patch("app.services.storage_integrity_service.fetch_all", return_value=[])
    @patch("app.services.storage_integrity_service.get_storage")
    def test_scan_storage_integrity_survives_purge_failure(
        self,
        mock_get_storage,
        mock_fetch_all,
        mock_fetch_one,
        mock_execute,
        mock_executemany,
        mock_purge,
    ):
        from app.services.storage_integrity_service import scan_storage_integrity

        mock_get_storage.return_value = MagicMock()

        result = scan_storage_integrity(
            MagicMock(),
            scan_mode="manual",
            now_iso="2026-04-15T00:10:00+00:00",
        )

        self.assertEqual(result["notes"]["purged_old_scan_runs"], 0)
        self.assertEqual(result["notes"]["purge_error"], "RuntimeError")
        self.assertTrue(result["scan_run_recorded"])
        self.assertTrue(any("INSERT INTO storage_integrity_scan_runs" in call.args[1] for call in mock_execute.call_args_list))

    @patch("app.services.storage_integrity_service.purge_storage_integrity_scan_runs", return_value=0)
    @patch("app.services.storage_integrity_service.executemany")
    @patch("app.services.storage_integrity_service.fetch_one", return_value={"locked": True})
    @patch("app.services.storage_integrity_service.fetch_all", return_value=[])
    @patch("app.services.storage_integrity_service.get_storage")
    def test_scan_storage_integrity_survives_scan_run_insert_failure(
        self,
        mock_get_storage,
        _mock_fetch_all,
        _mock_fetch_one,
        mock_executemany,
        _mock_purge,
    ):
        from app.services.storage_integrity_service import scan_storage_integrity

        sql_calls: list[str] = []

        def _execute_side_effect(_conn, sql, params=()):
            sql_calls.append(sql)
            if "INSERT INTO storage_integrity_scan_runs" in sql:
                raise RuntimeError("insert failed")

        mock_get_storage.return_value = MagicMock()

        with patch("app.services.storage_integrity_service.execute", side_effect=_execute_side_effect):
            result = scan_storage_integrity(
                MagicMock(),
                scan_mode="manual",
                now_iso="2026-04-15T00:10:00+00:00",
            )

        self.assertFalse(result["scan_run_recorded"])
        self.assertEqual(result["scan_run_record_error"], "RuntimeError")
        self.assertTrue(any("SAVEPOINT storage_integrity_record_" in sql for sql in sql_calls))
        self.assertTrue(any("ROLLBACK TO SAVEPOINT storage_integrity_record_" in sql for sql in sql_calls))
        self.assertTrue(any("RELEASE SAVEPOINT storage_integrity_record_" in sql for sql in sql_calls))
        mock_executemany.assert_not_called()

    @patch("app.services.storage_integrity_service.purge_storage_integrity_scan_runs", return_value=0)
    @patch("app.services.storage_integrity_service.executemany")
    @patch("app.services.storage_integrity_service.execute")
    @patch("app.services.storage_integrity_service.fetch_one", return_value={"locked": True})
    @patch("app.services.storage_integrity_service.fetch_all")
    @patch("app.services.storage_integrity_service.get_storage")
    def test_scan_storage_integrity_reads_active_local_files_in_batches(
        self,
        mock_get_storage,
        mock_fetch_all,
        _mock_fetch_one,
        mock_execute,
        mock_executemany,
        _mock_purge,
    ):
        from app.services.storage_integrity_service import scan_storage_integrity

        storage = MagicMock()
        storage.exists.side_effect = lambda key: key in {"uploads/a.pdf", "uploads/b.pdf", "uploads/c.pdf"}
        mock_get_storage.return_value = storage
        mock_fetch_all.side_effect = [
            [
                {
                    "file_id": "f-a",
                    "storage_backend": "local",
                    "storage_key": "uploads/a.pdf",
                    "storage_status": "unknown",
                    "storage_missing_detected_at": None,
                    "created_at": "2026-04-15T00:00:00+00:00",
                },
                {
                    "file_id": "f-b",
                    "storage_backend": "local",
                    "storage_key": "uploads/b.pdf",
                    "storage_status": "unknown",
                    "storage_missing_detected_at": None,
                    "created_at": "2026-04-15T00:01:00+00:00",
                },
            ],
            [
                {
                    "file_id": "f-c",
                    "storage_backend": "local",
                    "storage_key": "uploads/c.pdf",
                    "storage_status": "unknown",
                    "storage_missing_detected_at": None,
                    "created_at": "2026-04-15T00:02:00+00:00",
                },
            ],
        ]

        with patch("app.services.storage_integrity_service._READ_BATCH_SIZE", 2):
            result = scan_storage_integrity(
                MagicMock(),
                scan_mode="manual",
                now_iso="2026-04-15T00:10:00+00:00",
            )

        self.assertEqual(result["total_files"], 3)
        self.assertEqual(result["missing_count"], 0)
        self.assertGreaterEqual(mock_fetch_all.call_count, 2)
        first_query = mock_fetch_all.call_args_list[0].args[1]
        second_query = mock_fetch_all.call_args_list[1].args[1]
        self.assertIn("ORDER BY file_id", first_query)
        self.assertIn("LIMIT %s", first_query)
        self.assertIn("file_id > %s", second_query)
        self.assertTrue(any("INSERT INTO storage_integrity_scan_runs" in call.args[1] for call in mock_execute.call_args_list))

    @patch("app.services.storage_integrity_service.execute")
    @patch("app.services.storage_integrity_service.fetch_one")
    @patch("app.services.storage_integrity_service.fetch_all")
    def test_get_storage_integrity_overview_returns_summary_and_recent_runs(
        self,
        mock_fetch_all,
        mock_fetch_one,
        mock_execute,
    ):
        from app.services.storage_integrity_service import get_storage_integrity_overview

        mock_fetch_one.side_effect = [
            {
                "active_local_files": 6,
                "available_files": 4,
                "missing_files": 1,
                "unknown_files": 1,
                "virtual_files": 2,
            },
            {"in_progress": False},
        ]
        mock_fetch_all.side_effect = [
            [
                {
                    "scan_run_id": "scan-2",
                    "scan_mode": "manual",
                    "started_at": "2026-04-15T08:00:00+00:00",
                    "ended_at": "2026-04-15T08:01:00+00:00",
                    "total_files": 6,
                    "missing_count": 1,
                    "newly_missing_count": 0,
                    "notes_json": "{\"operator\":\"codex\"}",
                }
            ],
            [
                {
                    "scan_run_id": "scan-1",
                    "started_at": "2026-04-15T07:00:00+00:00",
                    "missing_count": 0,
                    "notes_json": "{\"phase\":\"baseline\",\"allowed_residual_missing\":0}",
                }
            ],
        ]

        result = get_storage_integrity_overview(MagicMock(), recent_limit=3)

        self.assertEqual(result["summary"]["active_local_files"], 6)
        self.assertEqual(result["summary"]["virtual_files"], 2)
        self.assertEqual(result["latest_scan"]["scan_run_id"], "scan-2")
        self.assertEqual(result["latest_scan"]["notes"]["operator"], "codex")
        self.assertEqual(result["baseline_scan"]["scan_run_id"], "scan-1")
        self.assertFalse(result["maintenance_in_progress"])
        mock_execute.assert_not_called()
        self.assertEqual(result["baseline_scan"]["notes"]["phase"], "baseline")
        overview_sql = mock_fetch_one.call_args_list[1].args[1]
        self.assertIn("database = (SELECT oid FROM pg_database WHERE datname = current_database())", overview_sql)
