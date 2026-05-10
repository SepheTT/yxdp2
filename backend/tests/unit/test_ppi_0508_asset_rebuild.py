from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from app.services.ppi_0508_asset_rebuild import (
    CANONICAL_SKILL_CODE,
    PRODUCT_ID,
    REVIEW_TYPE,
    RUNTIME_ADAPTER,
    build_ppi_0508_replacement_plan,
    classify_ppi_0508_candidate,
    execute_ppi_0508_replacement,
    find_ppi_0508_candidates,
)
from app.core.database import dumps_json


def _canonical_row(**overrides):
    row = {
        "skill_id": "canonical-skill",
        "skill_name": "PPI 表格批量筛查（平台版 V1）",
        "skill_code": CANONICAL_SKILL_CODE,
        "status": "published",
        "applicable_review_type": REVIEW_TYPE,
        "replaced_by_skill_id": None,
        "skill_version_id": "canonical-version",
        "is_published": 1,
        "runtime_adapter": RUNTIME_ADAPTER,
        "authoring_bundle_json": dumps_json({"product_id": PRODUCT_ID}),
        "authoring_meta_json": None,
        "clinical_intent": "面向 Excel/CSV 处方表的 PPI 五维规则筛查 Pilot。",
    }
    row.update(overrides)
    return row


def _legacy_row(**overrides):
    row = {
        "skill_id": "legacy-ppi-0508",
        "skill_name": "PPI 0508",
        "skill_code": "ppi-0508",
        "status": "published",
        "applicable_review_type": "chart_qc_case_review",
        "replaced_by_skill_id": None,
        "skill_version_id": "legacy-version",
        "is_published": 1,
        "runtime_adapter": "clinical_case",
        "authoring_bundle_json": dumps_json({"product_id": "chart_qc_case_review"}),
        "authoring_meta_json": None,
        "clinical_intent": "批量点评 PPI 处方，输入 Excel",
    }
    row.update(overrides)
    return row


class Ppi0508AssetRebuildTests(unittest.TestCase):
    def test_classify_canonical_table_batch_skill(self):
        result = classify_ppi_0508_candidate(_canonical_row())

        self.assertEqual(result["classification"], "canonical")
        self.assertFalse(result["rebuild_required"])
        self.assertEqual(result["axes"]["product_id"], PRODUCT_ID)
        self.assertEqual(result["axes"]["review_type"], REVIEW_TYPE)
        self.assertEqual(result["axes"]["runtime_adapter"], RUNTIME_ADAPTER)

    def test_classify_legacy_chart_qc_ppi_0508_requires_rebuild(self):
        result = classify_ppi_0508_candidate(_legacy_row())

        self.assertEqual(result["classification"], "rebuild_required")
        self.assertTrue(result["rebuild_required"])
        self.assertEqual(
            set(result["mismatched_axes"]),
            {"product_id", "review_type", "runtime_adapter"},
        )

    @patch("app.services.ppi_0508_asset_rebuild.fetch_all")
    def test_find_candidates_uses_ppi_and_0508_filters(self, mock_fetch_all):
        mock_fetch_all.return_value = [_legacy_row()]

        result = find_ppi_0508_candidates(MagicMock())

        sql = mock_fetch_all.call_args.args[1]
        params = mock_fetch_all.call_args.args[2]
        self.assertIn("ILIKE %s", sql)
        self.assertIn("s.applicable_review_type = %s", sql)
        self.assertIn("%0508%", params)
        self.assertIn(REVIEW_TYPE, params)
        self.assertEqual(result[0]["classification"], "rebuild_required")

    @patch("app.services.ppi_0508_asset_rebuild.fetch_one")
    def test_build_replacement_plan_requires_canonical_published_target(self, mock_fetch_one):
        mock_fetch_one.side_effect = [
            _legacy_row(),
            _canonical_row(status="draft"),
        ]

        with self.assertRaisesRegex(ValueError, "canonical_ppi_table_batch_skill_not_published"):
            build_ppi_0508_replacement_plan(MagicMock(), old_skill_id="legacy-ppi-0508")

    @patch("app.services.ppi_0508_asset_rebuild.fetch_one")
    def test_build_replacement_plan_rejects_non_ppi_0508_old_skill(self, mock_fetch_one):
        mock_fetch_one.return_value = _legacy_row(
            skill_id="legacy-chart-qc",
            skill_name="病历质控旧模板",
            skill_code="legacy-chart-qc",
            clinical_intent="病历质控",
        )

        with self.assertRaisesRegex(ValueError, "ppi_0508_skill_identity_mismatch"):
            build_ppi_0508_replacement_plan(MagicMock(), old_skill_id="legacy-chart-qc")

    @patch("app.services.ppi_0508_asset_rebuild.fetch_one")
    def test_build_replacement_plan_links_legacy_to_canonical(self, mock_fetch_one):
        mock_fetch_one.side_effect = [
            _legacy_row(),
            _canonical_row(),
        ]

        result = build_ppi_0508_replacement_plan(MagicMock(), old_skill_id="legacy-ppi-0508")

        self.assertTrue(result["ready_to_execute"])
        self.assertEqual(result["old_skill"]["skill_id"], "legacy-ppi-0508")
        self.assertEqual(result["old_skill"]["classification"], "rebuild_required")
        self.assertEqual(result["replacement_skill"]["skill_id"], "canonical-skill")
        self.assertEqual(result["replacement_skill"]["classification"], "canonical")

    @patch("app.services.ppi_0508_asset_rebuild.archive_skill")
    @patch("app.services.ppi_0508_asset_rebuild.fetch_one")
    def test_execute_false_does_not_archive(self, mock_fetch_one, mock_archive):
        mock_fetch_one.side_effect = [
            _legacy_row(),
            _canonical_row(),
        ]

        result = execute_ppi_0508_replacement(
            MagicMock(),
            old_skill_id="legacy-ppi-0508",
            execute=False,
        )

        self.assertEqual(result["mode"], "dry_run")
        mock_archive.assert_not_called()

    @patch("app.services.ppi_0508_asset_rebuild.archive_skill")
    @patch("app.services.ppi_0508_asset_rebuild.fetch_one")
    def test_execute_requires_explicit_confirmation(self, mock_fetch_one, mock_archive):
        mock_fetch_one.side_effect = [
            _legacy_row(),
            _canonical_row(),
        ]

        with self.assertRaisesRegex(ValueError, "ppi_0508_replacement_confirmation_required"):
            execute_ppi_0508_replacement(
                MagicMock(),
                old_skill_id="legacy-ppi-0508",
                actor_user_id="admin-1",
                execute=True,
            )

        mock_archive.assert_not_called()

    @patch("app.services.ppi_0508_asset_rebuild.archive_skill")
    @patch("app.services.ppi_0508_asset_rebuild.fetch_one")
    def test_execute_archives_old_skill_with_replacement_marker(self, mock_fetch_one, mock_archive):
        mock_fetch_one.side_effect = [
            _legacy_row(),
            _canonical_row(),
        ]
        mock_archive.return_value = {"skill": {"skill_id": "legacy-ppi-0508", "status": "archived"}}
        conn = MagicMock()

        result = execute_ppi_0508_replacement(
            conn,
            old_skill_id="legacy-ppi-0508",
            actor_user_id="admin-1",
            execute=True,
            confirm_replacement=True,
        )

        self.assertEqual(result["mode"], "execute")
        mock_archive.assert_called_once()
        kwargs = mock_archive.call_args.kwargs
        self.assertEqual(mock_archive.call_args.args[:2], (conn, "legacy-ppi-0508"))
        self.assertEqual(kwargs["archived_by"], "admin-1")
        self.assertEqual(kwargs["replaced_by_skill_id"], "canonical-skill")
        self.assertIn("clinical_table_batch_review", kwargs["replacement_reason"])


if __name__ == "__main__":
    unittest.main()
