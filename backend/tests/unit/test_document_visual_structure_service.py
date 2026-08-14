from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


def _settings(*, policy: str = "local_trusted", mode: str = "shadow") -> SimpleNamespace:
    return SimpleNamespace(
        knowledge_document_visual_policy=policy,
        knowledge_document_visual_mode=mode,
    )


def _resolved(*, api_base: str = "http://127.0.0.1:9000/v1"):
    from app.services.llm_registry_service import ResolvedProvider

    return ResolvedProvider(
        provider_id="provider-vision",
        provider_name="Vision",
        api_base=api_base,
        api_key="sk-test",
        api_base_fingerprint="fp",
        model_id="model-vision",
        model_alias="vision",
        model_name="vision-model",
        capability="vision",
        task_name="document_visual_structure_extract_v1",
        config_version=7,
    )


def _figure() -> dict:
    return {
        "figure_id": "figure-1",
        "page_no": 9,
        "bbox": [100, 100, 900, 900],
        "bbox_space": "mineru_normalized_1000",
        "crop_transform": {
            "kind": "normalized_1000_to_pdf_page_rect_padded_v1",
            "source_extent": [1000, 1000],
            "source_bbox": [100, 100, 900, 900],
            "effective_bbox": [84, 100, 916, 932],
            "padding_normalized": {"left": 16, "top": 0, "right": 16, "bottom": 32},
            "node_bbox_space": "crop_normalized_1000",
        },
        "figure_kind": "image",
        "graph_extraction_status": "unsupported",
        "graph_review_status": "unreviewed",
        "graph_hash": "",
        "qa_eligible": False,
    }


def _candidate(*, kind: str = "flowchart", ambiguous: bool = False) -> dict:
    return {
        "contract_version": "document_visual_structure/v1",
        "figure_kind": kind,
        "nodes": [
            {"node_key": "start", "node_kind": "start", "text": "开始", "bbox": [10, 10, 200, 100]},
            {"node_key": "decision", "node_kind": "decision", "text": "是否异常", "bbox": [300, 200, 600, 350]},
            {"node_key": "yes", "node_kind": "terminal", "text": "处理", "bbox": [50, 600, 250, 750]},
            {"node_key": "no", "node_kind": "terminal", "text": "观察", "bbox": [700, 600, 900, 750]},
        ],
        "edges": [
            {"from_node_key": "start", "to_node_key": "decision", "condition_label": "", "source_bbox": None},
            {
                "from_node_key": "decision",
                "to_node_key": "yes",
                "condition_label": "" if ambiguous else "是",
                "source_bbox": [100, 400, 300, 500],
            },
            {
                "from_node_key": "decision",
                "to_node_key": "no",
                "condition_label": "否",
                "source_bbox": [600, 400, 850, 500],
            },
        ],
        "needs_human_review": False,
        "ambiguities": [],
    }


class _FakeVisionClient:
    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.calls: list[dict] = []

    def call_structured_multimodal_exact(self, **kwargs):
        self.calls.append(kwargs)
        import hashlib

        asset_hash = "sha256:" + hashlib.sha256(kwargs["image_bytes"]).hexdigest()
        return self.payload, {
            "asset_hash": asset_hash,
            "model_id": kwargs["resolved"].model_id,
            "model_name": kwargs["resolved"].model_name,
            "provider_id": kwargs["resolved"].provider_id,
            "config_version": kwargs["resolved"].config_version,
            "prompt_hash": "prompt-hash",
            "llm_mode": "remote_exact_multimodal",
        }


class TestDocumentVisualStructureService(unittest.TestCase):
    def test_coordinate_bounds_are_in_model_schema_and_runtime_validation(self) -> None:
        from pydantic import ValidationError

        from app.services.document_visual_structure_service import VisualStructureCandidate

        schema = VisualStructureCandidate.model_json_schema()
        coordinate_items = schema["$defs"]["VisualNodeCandidate"]["properties"]["bbox"]["items"]
        self.assertEqual(0, coordinate_items["minimum"])
        self.assertEqual(1000, coordinate_items["maximum"])
        invalid = _candidate()
        invalid["nodes"][0]["bbox"] = [10, 10, 200, 1001]
        with self.assertRaises(ValidationError):
            VisualStructureCandidate.model_validate(invalid)

    def test_local_trusted_policy_rejects_external_route(self) -> None:
        from app.services.document_visual_structure_service import VisualStructureError, extract_figure_graph

        with patch(
            "app.services.document_visual_structure_service.resolve_provider_for_exact_task_route",
            return_value=_resolved(api_base="https://external.example/v1"),
        ):
            with self.assertRaisesRegex(VisualStructureError, "visual_external_transmission_not_authorized"):
                extract_figure_graph(
                    object(),
                    figure=_figure(),
                    image_bytes=b"png",
                    source_document_id="doc-1",
                    parse_run_id="run-1",
                    settings=_settings(),
                    client=_FakeVisionClient(_candidate()),
                )

    def test_missing_exact_route_fails_closed(self) -> None:
        from app.services.document_visual_structure_service import VisualStructureError, extract_figure_graph
        from app.services.llm_registry_service import ProviderNotConfigured

        with patch(
            "app.services.document_visual_structure_service.resolve_provider_for_exact_task_route",
            side_effect=ProviderNotConfigured("missing"),
        ):
            with self.assertRaisesRegex(VisualStructureError, "visual_exact_route_unavailable"):
                extract_figure_graph(
                    object(),
                    figure=_figure(),
                    image_bytes=b"png",
                    source_document_id="doc-1",
                    parse_run_id="run-1",
                    settings=_settings(),
                    client=_FakeVisionClient(_candidate()),
                )

    def test_valid_graph_has_stable_ids_but_is_not_qa_eligible_before_review(self) -> None:
        from app.services.document_visual_structure_service import extract_figure_graph

        client = _FakeVisionClient(_candidate())
        with patch(
            "app.services.document_visual_structure_service.resolve_provider_for_exact_task_route",
            return_value=_resolved(),
        ):
            first = extract_figure_graph(
                object(),
                figure=_figure(),
                image_bytes=b"png",
                source_document_id="doc-1",
                parse_run_id="run-1",
                settings=_settings(),
                client=client,
            )
            second = extract_figure_graph(
                object(),
                figure=_figure(),
                image_bytes=b"png",
                source_document_id="doc-1",
                parse_run_id="run-1",
                settings=_settings(),
                client=client,
            )

        first_patch, first_nodes, first_edges = first
        self.assertEqual(first_patch["graph_extraction_status"], "structured")
        self.assertEqual(first_patch["graph_review_status"], "unreviewed")
        self.assertFalse(first_patch["qa_eligible"])
        self.assertEqual(first_patch["extractor_receipt"]["route"], "document_visual_structure_extract_v1")
        self.assertEqual([node["node_id"] for node in first_nodes], [node["node_id"] for node in second[1]])
        self.assertEqual([edge["edge_id"] for edge in first_edges], [edge["edge_id"] for edge in second[2]])
        self.assertEqual(client.calls[0]["resolved"].capability, "vision")

    def test_missing_decision_branch_label_requires_review(self) -> None:
        from app.services.document_visual_structure_service import extract_figure_graph

        with patch(
            "app.services.document_visual_structure_service.resolve_provider_for_exact_task_route",
            return_value=_resolved(),
        ):
            graph, _, _ = extract_figure_graph(
                object(),
                figure=_figure(),
                image_bytes=b"png",
                source_document_id="doc-1",
                parse_run_id="run-1",
                settings=_settings(),
                client=_FakeVisionClient(_candidate(ambiguous=True)),
            )
        self.assertEqual(graph["graph_extraction_status"], "needs_human_review")
        self.assertIn("decision_branch_label_missing", graph["ambiguities"])
        self.assertFalse(graph["qa_eligible"])

    def test_crop_edge_contact_preserves_graph_but_requires_review(self) -> None:
        from app.services.document_visual_structure_service import extract_figure_graph

        candidate = _candidate()
        candidate["nodes"][0]["bbox"] = [5, 10, 200, 100]
        candidate["edges"][1]["source_bbox"] = [100, 400, 995, 500]
        with patch(
            "app.services.document_visual_structure_service.resolve_provider_for_exact_task_route",
            return_value=_resolved(),
        ):
            graph, nodes, edges = extract_figure_graph(
                object(),
                figure=_figure(),
                image_bytes=b"png",
                source_document_id="doc-1",
                parse_run_id="run-1",
                settings=_settings(),
                client=_FakeVisionClient(candidate),
            )

        self.assertEqual("needs_human_review", graph["graph_extraction_status"])
        self.assertIn("node_touches_crop_edge", graph["ambiguities"])
        self.assertIn("edge_touches_crop_edge", graph["ambiguities"])
        self.assertTrue(nodes)
        self.assertTrue(edges)

    def test_model_context_uses_effective_crop_coordinate_space(self) -> None:
        from app.services.document_visual_structure_service import extract_figure_graph

        client = _FakeVisionClient(_candidate())
        with patch(
            "app.services.document_visual_structure_service.resolve_provider_for_exact_task_route",
            return_value=_resolved(),
        ):
            graph, _nodes, _edges = extract_figure_graph(
                object(),
                figure=_figure(),
                image_bytes=b"png",
                source_document_id="doc-1",
                parse_run_id="run-1",
                settings=_settings(),
                client=client,
            )

        context = client.calls[0]["context"]
        self.assertNotIn("bbox", context)
        self.assertEqual([84, 100, 916, 932], context["effective_bbox"])
        self.assertEqual("crop_normalized_1000", context["image_coordinate_space"])
        self.assertEqual(
            _figure()["crop_transform"],
            graph["extractor_receipt"]["crop_transform"],
        )

    def test_disabled_mode_does_not_render_or_call_model(self) -> None:
        from app.services.document_visual_structure_service import enrich_document_ir_visual_structures

        document_ir = {"parse_run_id": "run-1", "figures": [_figure()], "ir_hash": "base"}
        with patch("app.services.document_visual_structure_service.render_pdf_figure_crop") as render:
            result = enrich_document_ir_visual_structures(
                object(),
                source_path=Path("source.pdf"),
                source_document_id="doc-1",
                document_ir=document_ir,
                settings=_settings(policy="disabled", mode="off"),
                client=MagicMock(),
            )
        self.assertIs(result, document_ir)
        render.assert_not_called()

    def test_non_flowchart_is_recorded_as_unsupported_without_aborting_ir(self) -> None:
        from app.services.document_visual_structure_service import enrich_document_ir_visual_structures

        document_ir = {
            "parse_run_id": "run-1",
            "figures": [_figure()],
            "figure_nodes": [],
            "figure_edges": [],
            "metrics": {},
            "ir_hash": "base",
        }
        with (
            patch(
                "app.services.document_visual_structure_service.render_pdf_figure_crop",
                return_value=(b"png", "sha256:fdcbc807d80a0ea4d5e4e9a3eac119920c802c567b8ec5e8c0163de9b1a2cf55"),
            ),
            patch(
                "app.services.document_visual_structure_service.resolve_provider_for_exact_task_route",
                return_value=_resolved(),
            ),
        ):
            result = enrich_document_ir_visual_structures(
                object(),
                source_path=Path("source.pdf"),
                source_document_id="doc-1",
                document_ir=document_ir,
                settings=_settings(mode="active"),
                client=_FakeVisionClient(_candidate(kind="image")),
            )

        figure = result["figures"][0]
        self.assertEqual(figure["graph_extraction_status"], "unsupported")
        self.assertEqual(figure["extractor_receipt"]["reason"], "visual_not_flowchart")
        self.assertFalse(figure["qa_eligible"])

    def test_shadow_mode_keeps_serving_ir_and_hash_unchanged(self) -> None:
        from app.services.document_visual_structure_service import prepare_document_ir_visual_structures

        document_ir = {
            "parse_run_id": "run-1",
            "figures": [_figure()],
            "figure_nodes": [],
            "figure_edges": [],
            "metrics": {},
            "ir_hash": "base",
        }
        with (
            patch(
                "app.services.document_visual_structure_service.render_pdf_figure_crop",
                return_value=(b"png", "sha256:8f8cbb7dcf46e0bc7d53265749a6c17d116093a6ba95e442764060c76fd4a86c"),
            ),
            patch(
                "app.services.document_visual_structure_service.resolve_provider_for_exact_task_route",
                return_value=_resolved(),
            ),
        ):
            active_ir, shadow = prepare_document_ir_visual_structures(
                object(),
                source_path=Path("source.pdf"),
                source_document_id="doc-1",
                document_ir=document_ir,
                settings=_settings(mode="shadow"),
                client=_FakeVisionClient(_candidate()),
            )

        self.assertIs(active_ir, document_ir)
        self.assertEqual(active_ir["ir_hash"], "base")
        self.assertEqual(active_ir["figures"][0]["graph_extraction_status"], "unsupported")
        self.assertIsNotNone(shadow)
        assert shadow is not None
        self.assertEqual(shadow["base_document_ir_hash"], "base")
        self.assertEqual(shadow["figures"][0]["graph_extraction_status"], "structured")
        self.assertTrue(str(shadow["artifact_hash"]))


if __name__ == "__main__":
    unittest.main()
