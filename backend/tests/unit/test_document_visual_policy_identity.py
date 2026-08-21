from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.services import document_distillation_ir_service as ir_service
from app.services import knowledge_ocr_policy_service as policy_service


class DocumentVisualPolicyIdentityTests(unittest.TestCase):
    def test_visual_modes_are_bound_into_parse_policy_snapshot(self):
        settings = SimpleNamespace(
            vlm_ocr_api_base="http://127.0.0.1:8090",
            vlm_ocr_model="mineru",
            vlm_ocr_enabled=True,
            knowledge_document_visual_policy="external_authorized",
            knowledge_document_visual_mode="shadow",
            knowledge_document_table_candidate_isolation_mode="shadow",
            knowledge_document_table_candidate_negative_benchmark_receipt="",
            knowledge_document_table_candidate_negative_benchmark_report="",
        )
        with (
            patch.object(policy_service, "get_ocr_policy", return_value={"mode": "local_trusted", "configured": True}),
            patch("app.core.config.get_settings", return_value=settings),
        ):
            resolved = policy_service.resolve_parse_policy(
                object(),
                requested_strategy="mineru_table_first",
                is_pdf=True,
            )

        self.assertEqual(
            resolved["snapshot"]["visual_structure"],
            {
                "policy": "external_authorized",
                "mode": "shadow",
                "table_candidate_isolation_mode": "shadow",
                "table_candidate_negative_benchmark_receipt": "",
                "table_candidate_negative_benchmark_verified": False,
                "table_candidate_negative_benchmark_report_hash": "",
            },
        )

    def test_strict_candidate_isolation_is_explicit_and_fail_closed(self):
        self.assertFalse(ir_service._strict_candidate_isolation_active({}))
        self.assertFalse(
            ir_service._strict_candidate_isolation_active(
                {"parse_policy_snapshot": {"visual_structure": {"table_candidate_isolation_mode": "shadow"}}}
            )
        )
        receipt = "sha256:" + "a" * 64
        self.assertFalse(
            ir_service._strict_candidate_isolation_active(
                {
                    "parse_policy_snapshot": {
                        "visual_structure": {
                            "policy": "external_authorized",
                            "mode": "off",
                            "table_candidate_isolation_mode": "active",
                            "table_candidate_negative_benchmark_receipt": receipt,
                            "table_candidate_negative_benchmark_verified": False,
                        }
                    }
                }
            )
        )
        self.assertFalse(
            ir_service._strict_candidate_isolation_active(
                {
                    "parse_policy_snapshot": {
                        "visual_structure": {
                            "policy": "external_authorized",
                            "mode": "active",
                            "table_candidate_isolation_mode": "active",
                            "table_candidate_negative_benchmark_receipt": "",
                            "table_candidate_negative_benchmark_verified": False,
                        }
                    }
                }
            )
        )
        self.assertFalse(
            ir_service._strict_candidate_isolation_active(
                {
                    "parse_policy_snapshot": {
                        "visual_structure": {
                            "policy": "external_authorized",
                            "mode": "active",
                            "table_candidate_isolation_mode": "active",
                            "table_candidate_negative_benchmark_receipt": receipt,
                            "table_candidate_negative_benchmark_verified": False,
                        }
                    }
                }
            )
        )
        self.assertTrue(
            ir_service._strict_candidate_isolation_active(
                {
                    "parse_policy_snapshot": {
                        "visual_structure": {
                            "policy": "external_authorized",
                            "mode": "active",
                            "table_candidate_isolation_mode": "active",
                            "table_candidate_negative_benchmark_receipt": receipt,
                            "table_candidate_negative_benchmark_verified": True,
                        }
                    }
                }
            )
        )

    def test_benchmark_receipt_must_reproduce_from_the_configured_report(self):
        evidence = {
            "schema_version": "document_visual_candidate_benchmark/v1",
            "detector_version": "suspected_table/v1",
            "minimum_negative_regions": 50,
            "negative_regions": [{"source_item_id": f"item-{index}"} for index in range(50)],
            "negative_type_counts": {"paragraph": 50},
            "strict_false_positive_count": 0,
            "strict_false_positive_item_ids": [],
            "review_hint_count": 0,
            "review_hint_item_ids": [],
            "positive_case": {"strict_recalled": True},
            "activation_eligible": True,
        }
        receipt = policy_service.canonical_hash(evidence)
        report = {
            **evidence,
            "generated_at": "2026-08-21T00:00:00Z",
            "read_only_guarantees": {"database_writes": False},
            "activation_receipt": receipt,
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            report_path = Path(temp_dir) / "benchmark.json"
            report_path.write_text(json.dumps(report), encoding="utf-8")
            settings = SimpleNamespace(
                knowledge_document_visual_policy="external_authorized",
                knowledge_document_visual_mode="active",
                knowledge_document_table_candidate_isolation_mode="active",
                knowledge_document_table_candidate_negative_benchmark_receipt=receipt,
                knowledge_document_table_candidate_negative_benchmark_report=str(report_path),
            )
            with patch("app.core.config.get_settings", return_value=settings):
                snapshot = policy_service._visual_structure_policy_snapshot()

            settings.knowledge_document_table_candidate_negative_benchmark_receipt = "sha256:" + "f" * 64
            with patch("app.core.config.get_settings", return_value=settings):
                mismatched = policy_service._visual_structure_policy_snapshot()

        self.assertTrue(snapshot["table_candidate_negative_benchmark_verified"])
        self.assertEqual(snapshot["table_candidate_negative_benchmark_receipt"], receipt)
        self.assertFalse(mismatched["table_candidate_negative_benchmark_verified"])


if __name__ == "__main__":
    unittest.main()
