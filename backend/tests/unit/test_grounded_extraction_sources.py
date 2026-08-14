from __future__ import annotations

import unittest

from app.services.grounded_extraction.sources import build_document_ir_source_units


def _ir(status: str) -> dict:
    return {
        "source_id": "doc-1",
        "parse_run_id": "parse-1",
        "ir_hash": "sha256:ir",
        "blocks": [],
        "tables": [],
        "figures": [{
            "figure_id": "figure-1",
            "page_no": 9,
            "graph_extraction_status": status,
            "graph_hash": "sha256:graph",
        }],
        "figure_nodes": [
            {"figure_id": "figure-1", "node_id": "n1", "text": "起点"},
            {"figure_id": "figure-1", "node_id": "n2", "text": "终点"},
        ],
        "figure_edges": [{
            "figure_id": "figure-1",
            "edge_id": "e1",
            "from_node_id": "n1",
            "to_node_id": "n2",
            "condition_label": "阳性",
        }],
    }


class GroundedExtractionFigureSourceTests(unittest.TestCase):
    def test_exact_accepted_needs_review_graph_can_become_grounded_source(self) -> None:
        review = {
            "figure-1": {
                "decision": "accepted",
                "graph_hash": "sha256:graph",
            }
        }
        units = build_document_ir_source_units(
            _ir("needs_human_review"),
            structure_reviews=review,
        )
        self.assertEqual(1, len(units))
        self.assertIn("起点 --[阳性]--> 终点", units[0].text)

    def test_unreviewable_or_unaccepted_graph_never_becomes_source(self) -> None:
        accepted = {
            "figure-1": {
                "decision": "accepted",
                "graph_hash": "sha256:graph",
            }
        }
        self.assertEqual([], build_document_ir_source_units(_ir("parse_failed"), structure_reviews=accepted))
        self.assertEqual([], build_document_ir_source_units(_ir("needs_human_review"), structure_reviews={}))


if __name__ == "__main__":
    unittest.main()
