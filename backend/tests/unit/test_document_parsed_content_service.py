from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services.document_parsed_content_service import (
    ParsedContentError,
    get_table_content,
    render_figure_asset,
    review_figure_structure,
)


class DocumentParsedContentServiceTests(unittest.TestCase):
    def test_table_content_reuses_the_already_verified_ir_for_hydration(self) -> None:
        document_ir = {
            "ir_hash": "sha256:ir",
            "tables": [{"table_id": "table-1", "row_count": 2, "column_count": 2}],
        }
        with patch(
            "app.services.document_parsed_content_service.load_document_ir",
            return_value={"document_ir": document_ir, "source_document_id": "doc-1"},
        ), patch(
            "app.services.document_parsed_content_service.load_document_table_preview",
            return_value={"table_id": "table-1"},
        ) as preview:
            result = get_table_content(
                MagicMock(),
                {"active_parse_run_id": "parse-1", "doc_id": "doc-1"},
                "table-1",
            )

        self.assertEqual("sha256:ir", result["document_ir_hash"])
        self.assertIs(document_ir, preview.call_args.kwargs["document_ir"])

    def test_normalized_mineru_bbox_renders_pdf_crop(self) -> None:
        import fitz

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.pdf"
            document = fitz.open()
            page = document.new_page(width=200, height=100)
            page.draw_rect(fitz.Rect(20, 20, 120, 80), color=(0, 0, 0), fill=(1, 1, 1))
            document.save(path)
            document.close()
            figure = {
                "page_no": 1,
                "bbox": [100, 200, 600, 800],
                "bbox_space": "mineru_normalized_1000",
                "crop_transform": {
                    "kind": "normalized_1000_to_pdf_page_rect",
                    "source_extent": [1000, 1000],
                },
            }
            with patch("app.services.document_parsed_content_service.require_local_path", return_value=path):
                payload, asset_hash = render_figure_asset({}, figure)

        self.assertTrue(payload.startswith(b"\x89PNG"))
        self.assertTrue(asset_hash.startswith("sha256:"))

    def test_padded_transform_renders_persisted_effective_bbox(self) -> None:
        import fitz

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.pdf"
            document = fitz.open()
            document.new_page(width=200, height=100)
            document.save(path)
            document.close()
            base = {
                "page_no": 1,
                "bbox": [100, 200, 600, 800],
                "bbox_space": "mineru_normalized_1000",
            }
            v1 = {
                **base,
                "crop_transform": {
                    "kind": "normalized_1000_to_pdf_page_rect",
                    "source_extent": [1000, 1000],
                },
            }
            v2 = {
                **base,
                "crop_transform": {
                    "kind": "normalized_1000_to_pdf_page_rect_padded_v1",
                    "source_extent": [1000, 1000],
                    "source_bbox": [100, 200, 600, 800],
                    "effective_bbox": [84, 200, 616, 832],
                    "padding_normalized": {"left": 16, "top": 0, "right": 16, "bottom": 32},
                    "node_bbox_space": "crop_normalized_1000",
                },
            }
            with patch("app.services.document_parsed_content_service.require_local_path", return_value=path):
                v1_payload, v1_hash = render_figure_asset({}, v1)
                v2_payload, v2_hash = render_figure_asset({}, v2)
                repeated_payload, repeated_hash = render_figure_asset({}, v2)

        v1_pixmap = fitz.Pixmap(v1_payload)
        v2_pixmap = fitz.Pixmap(v2_payload)
        self.assertGreater(v2_pixmap.width, v1_pixmap.width)
        self.assertGreater(v2_pixmap.height, v1_pixmap.height)
        self.assertNotEqual(v1_hash, v2_hash)
        self.assertEqual(v2_payload, repeated_payload)
        self.assertEqual(v2_hash, repeated_hash)

    def test_unknown_bbox_space_fails_closed(self) -> None:
        with self.assertRaisesRegex(ParsedContentError, "figure_asset_unavailable"):
            render_figure_asset(
                {},
                {
                    "page_no": 1,
                    "bbox": [10, 20, 30, 40],
                    "bbox_space": "unknown",
                    "crop_transform": None,
                },
            )

    def test_unknown_crop_transform_fails_closed(self) -> None:
        with self.assertRaisesRegex(ParsedContentError, "figure_asset_unavailable"):
            render_figure_asset(
                {},
                {
                    "page_no": 1,
                    "bbox": [10, 20, 30, 40],
                    "bbox_space": "mineru_normalized_1000",
                    "crop_transform": {"kind": "future_transform", "source_extent": [1000, 1000]},
                },
            )

    def test_normalized_bbox_renders_on_rotated_pdf_page(self) -> None:
        import fitz

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rotated.pdf"
            document = fitz.open()
            page = document.new_page(width=200, height=100)
            page.draw_rect(fitz.Rect(20, 10, 100, 80), color=(0, 0, 0), fill=(1, 1, 1))
            page.set_rotation(90)
            document.save(path)
            document.close()
            figure = {
                "page_no": 1,
                "bbox": [100, 100, 900, 900],
                "bbox_space": "mineru_normalized_1000",
                "crop_transform": {
                    "kind": "normalized_1000_to_pdf_page_rect",
                    "source_extent": [1000, 1000],
                },
            }
            with patch("app.services.document_parsed_content_service.require_local_path", return_value=path):
                payload, _asset_hash = render_figure_asset({}, figure)

        self.assertTrue(payload.startswith(b"\x89PNG"))

    def test_inverted_bbox_fails_closed(self) -> None:
        import fitz

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.pdf"
            document = fitz.open()
            document.new_page(width=200, height=100)
            document.save(path)
            document.close()
            with patch("app.services.document_parsed_content_service.require_local_path", return_value=path):
                with self.assertRaisesRegex(ParsedContentError, "figure_asset_unavailable"):
                    render_figure_asset(
                        {},
                        {
                            "page_no": 1,
                            "bbox": [900, 100, 100, 900],
                            "bbox_space": "mineru_normalized_1000",
                            "crop_transform": {
                                "kind": "normalized_1000_to_pdf_page_rect",
                                "source_extent": [1000, 1000],
                            },
                        },
                    )

    def test_accepted_review_is_append_only_and_eligibility_is_derived(self) -> None:
        conn = MagicMock()
        document_ir = {
            "figures": [{
                "figure_id": "figure-1",
                "graph_hash": "sha256:graph",
                "graph_extraction_status": "structured",
            }]
        }
        with patch(
            "app.services.document_parsed_content_service.load_document_ir",
            return_value={"document_ir": document_ir},
        ), patch(
            "app.services.document_parsed_content_service._figure_reviews",
            return_value={},
        ), patch(
            "app.services.document_parsed_content_service.execute",
        ) as mock_execute, patch(
            "app.services.document_parsed_content_service.get_figure_content",
            return_value={"figure_id": "figure-1", "qa_eligible": True},
        ):
            result = review_figure_structure(
                conn,
                {"active_parse_run_id": "parse-1"},
                figure_id="figure-1",
                expected_parse_run_id="parse-1",
                expected_graph_hash="sha256:graph",
                decision="accepted",
                reason="matches source",
                reviewer_user_id="admin-1",
            )

        self.assertTrue(result["qa_eligible"])
        self.assertEqual(1, mock_execute.call_count)
        self.assertIn("INSERT INTO document_figure_structure_reviews", mock_execute.call_args.args[1])
        self.assertNotIn("UPDATE document_figures", mock_execute.call_args.args[1])

    def test_idempotent_rejection_does_not_write_a_second_state(self) -> None:
        conn = MagicMock()
        document_ir = {
            "figures": [{
                "figure_id": "figure-1",
                "graph_hash": "sha256:graph",
                "graph_extraction_status": "structured",
            }]
        }
        existing = {"graph_hash": "sha256:graph", "decision": "rejected", "reason": "wrong edge"}
        with patch(
            "app.services.document_parsed_content_service.load_document_ir",
            return_value={"document_ir": document_ir},
        ), patch(
            "app.services.document_parsed_content_service._figure_reviews",
            return_value={"figure-1": existing},
        ), patch(
            "app.services.document_parsed_content_service.execute",
        ) as mock_execute, patch(
            "app.services.document_parsed_content_service.get_figure_content",
            return_value={"figure_id": "figure-1", "qa_eligible": False},
        ):
            result = review_figure_structure(
                conn,
                {"active_parse_run_id": "parse-1"},
                figure_id="figure-1",
                expected_parse_run_id="parse-1",
                expected_graph_hash="sha256:graph",
                decision="rejected",
                reason="wrong edge",
                reviewer_user_id="admin-1",
            )

        self.assertFalse(result["qa_eligible"])
        self.assertEqual(0, mock_execute.call_count)

    def test_needs_human_review_graph_is_reviewable_by_exact_hash(self) -> None:
        document_ir = {
            "figures": [{
                "figure_id": "figure-1",
                "graph_hash": "sha256:graph",
                "graph_extraction_status": "needs_human_review",
            }]
        }
        with patch(
            "app.services.document_parsed_content_service.load_document_ir",
            return_value={"document_ir": document_ir},
        ), patch(
            "app.services.document_parsed_content_service._figure_reviews",
            return_value={},
        ), patch(
            "app.services.document_parsed_content_service.execute",
        ) as mock_execute, patch(
            "app.services.document_parsed_content_service.get_figure_content",
            return_value={"figure_id": "figure-1", "qa_eligible": True},
        ):
            result = review_figure_structure(
                MagicMock(),
                {"active_parse_run_id": "parse-1"},
                figure_id="figure-1",
                expected_parse_run_id="parse-1",
                expected_graph_hash="sha256:graph",
                decision="accepted",
                reason="verified source",
                reviewer_user_id="admin-1",
            )

        self.assertTrue(result["qa_eligible"])
        self.assertEqual(1, mock_execute.call_count)


if __name__ == "__main__":
    unittest.main()
