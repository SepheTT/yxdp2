from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


def _settings(
    *,
    policy: str = "local_trusted",
    mode: str = "shadow",
    isolation_mode: str = "shadow",
) -> SimpleNamespace:
    return SimpleNamespace(
        knowledge_document_visual_policy=policy,
        knowledge_document_visual_mode=mode,
        knowledge_document_table_candidate_isolation_mode=isolation_mode,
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
    def test_recorded_graph_with_empty_node_text_preserves_structure_for_review(self) -> None:
        from app.services.document_structure_contract import graph_qa_eligible, validate_figure_graph
        from app.services.document_visual_structure_service import VisualStructureCandidate, extract_figure_graph
        from backend.tests.fixtures.visual_graph_35b_generic import CANDIDATE

        # Geometry and topology from the recorded 35B output; labels are generic.
        candidate = copy.deepcopy(CANDIDATE)
        blank_indices = (3, 9, 19, 30)
        for index in blank_indices:
            candidate["nodes"][index]["text"] = ""
        payload = VisualStructureCandidate.model_validate(candidate).model_dump()

        with patch(
            "app.services.document_visual_structure_service.resolve_provider_for_exact_task_route",
            return_value=_resolved(),
        ):
            graph, nodes, edges = extract_figure_graph(
                object(), figure=_figure(), image_bytes=b"png",
                source_document_id="doc-1", parse_run_id="run-1",
                settings=_settings(), client=_FakeVisionClient(payload),
            )

        self.assertEqual(len(nodes), 31)
        self.assertEqual(len(edges), 32)
        self.assertEqual([index for index, node in enumerate(nodes) if not node["text"]], list(blank_indices))
        self.assertEqual(graph["graph_extraction_status"], "needs_human_review")
        self.assertEqual(graph["graph_review_status"], "unreviewed")
        self.assertIn("node_text_missing", graph["ambiguities"])
        self.assertFalse(graph["qa_eligible"])
        self.assertFalse(graph_qa_eligible(graph))
        validation = validate_figure_graph({**_figure(), **graph}, nodes, edges)
        self.assertTrue(validation["valid"], validation["errors"])
        self.assertEqual(graph["graph_hash"], validation["graph_hash"])
        self.assertEqual(graph["structure_mermaid"].count("（文字缺失）"), len(blank_indices))
        self.assertEqual(len(graph["natural_language_paths"]), len(edges))

    def test_one_blank_node_alone_requires_review_after_text_normalization(self) -> None:
        from app.services.document_visual_structure_service import VisualStructureCandidate, _normalize_graph

        for text in ("", " \t\n", "\u3000"):
            with self.subTest(text=text):
                candidate = _candidate()
                candidate["nodes"][2]["text"] = text
                payload = VisualStructureCandidate.model_validate(candidate).model_dump()
                graph, nodes, edges = _normalize_graph(figure=_figure(), candidate=payload)

                self.assertEqual(nodes[2]["text"], "")
                self.assertEqual(len(nodes), 4)
                self.assertEqual(len(edges), 3)
                self.assertEqual(graph["ambiguities"], ["node_text_missing"])
                self.assertEqual(graph["graph_extraction_status"], "needs_human_review")
                self.assertFalse(graph["qa_eligible"])

    def test_node_text_still_requires_a_string_with_at_most_1000_characters(self) -> None:
        from pydantic import ValidationError

        from app.services.document_visual_structure_service import VisualNodeCandidate

        node = _candidate()["nodes"][0]
        self.assertEqual(VisualNodeCandidate.model_validate({**node, "text": "x" * 1000}).text, "x" * 1000)
        for text in (None, "x" * 1001):
            with self.subTest(text_length=len(text) if isinstance(text, str) else None):
                with self.assertRaises(ValidationError):
                    VisualNodeCandidate.model_validate({**node, "text": text})
        with self.assertRaises(ValidationError):
            VisualNodeCandidate.model_validate({key: value for key, value in node.items() if key != "text"})

    def test_edge_segment_endpoints_are_canonicalized_to_bbox(self) -> None:
        from app.services.document_visual_structure_service import VisualEdgeCandidate

        vertical = VisualEdgeCandidate.model_validate(
            {"from_node_key": "n1", "to_node_key": "n2", "source_bbox": [550, 68, 550, 74]}
        )
        reversed_x = VisualEdgeCandidate.model_validate(
            {"from_node_key": "n1", "to_node_key": "n2", "source_bbox": [400, 146, 350, 206]}
        )
        self.assertEqual(vertical.source_bbox, [550.0, 68.0, 551.0, 74.0])
        self.assertEqual(reversed_x.source_bbox, [350.0, 146.0, 400.0, 206.0])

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
        from app.services.document_structure_contract import validate_figure_graph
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
        self.assertEqual(
            first_patch["graph_hash"],
            validate_figure_graph({**_figure(), **first_patch}, first_nodes, first_edges)["graph_hash"],
        )

    def test_duplicate_model_edges_fail_before_projection_identity_collision(self) -> None:
        from app.services.document_visual_structure_service import VisualStructureError, extract_figure_graph

        candidate = _candidate()
        candidate["edges"].append(dict(candidate["edges"][1]))
        with patch(
            "app.services.document_visual_structure_service.resolve_provider_for_exact_task_route",
            return_value=_resolved(),
        ):
            with self.assertRaisesRegex(VisualStructureError, "visual_graph_validation_failed"):
                extract_figure_graph(
                    object(),
                    figure=_figure(),
                    image_bytes=b"png",
                    source_document_id="doc-1",
                    parse_run_id="run-1",
                    settings=_settings(),
                    client=_FakeVisionClient(candidate),
                )

    def test_branching_node_promotion_is_in_persisted_graph_hash(self) -> None:
        from app.services.document_structure_contract import validate_figure_graph
        from app.services.document_visual_structure_service import extract_figure_graph

        candidate = _candidate()
        candidate["nodes"][1]["node_kind"] = "process"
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

        promoted = next(node for node in nodes if node["text"] == "是否异常")
        self.assertEqual("decision", promoted["node_kind"])
        self.assertEqual(
            graph["graph_hash"],
            validate_figure_graph({**_figure(), **graph}, nodes, edges)["graph_hash"],
        )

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

    def test_auto_promoted_decision_with_missing_label_requires_review(self) -> None:
        from app.services.document_visual_structure_service import extract_figure_graph

        candidate = _candidate(ambiguous=True)
        candidate["nodes"][1]["node_kind"] = "process"
        with patch(
            "app.services.document_visual_structure_service.resolve_provider_for_exact_task_route",
            return_value=_resolved(),
        ):
            graph, nodes, _ = extract_figure_graph(
                object(),
                figure=_figure(),
                image_bytes=b"png",
                source_document_id="doc-1",
                parse_run_id="run-1",
                settings=_settings(),
                client=_FakeVisionClient(candidate),
            )
        self.assertEqual("decision", nodes[1]["node_kind"])
        self.assertEqual("needs_human_review", graph["graph_extraction_status"])
        self.assertIn("decision_branch_label_missing", graph["ambiguities"])

    def test_active_table_candidate_identity_uses_final_ir_hash(self) -> None:
        from app.services.document_visual_structure_service import prepare_document_ir_visual_structures

        document_ir = {
            "parse_run_id": "run-1",
            "figures": [],
            "figure_nodes": [],
            "figure_edges": [],
            "metrics": {},
            "ir_hash": "base",
        }

        def promote(_conn, **kwargs):
            kwargs["document_ir"]["ir_hash"] = "final"
            return kwargs["document_ir"]

        with (
            patch(
                "app.services.document_visual_structure_service._extract_visual_structures_into_ir",
                side_effect=promote,
            ),
            patch(
                "app.services.document_visual_structure_service._table_shadow_candidates",
                return_value=[{"source_item_id": "item-1", "candidate_hash": "final-candidate"}],
            ) as table_candidates,
        ):
            active_ir, artifact = prepare_document_ir_visual_structures(
                object(),
                source_path=Path("source.pdf"),
                source_document_id="doc-1",
                document_ir=document_ir,
                settings=_settings(mode="active"),
            )

        self.assertEqual("final", active_ir["ir_hash"])
        self.assertEqual("final", table_candidates.call_args.kwargs["document_ir"]["ir_hash"])
        self.assertEqual("final-candidate", artifact["table_candidates"][0]["candidate_hash"])

    def test_table_candidate_extraction_can_be_turned_off_independently(self) -> None:
        from app.services.document_visual_structure_service import prepare_document_ir_visual_structures

        document_ir = {
            "parse_run_id": "run-1",
            "figures": [],
            "figure_nodes": [],
            "figure_edges": [],
            "metrics": {},
            "ir_hash": "base",
        }
        with (
            patch("app.services.document_visual_structure_service._table_shadow_candidates") as table_candidates,
            patch(
                "app.services.document_visual_structure_service._extract_visual_structures_into_ir",
                return_value={**document_ir},
            ),
        ):
            _, artifact = prepare_document_ir_visual_structures(
                object(),
                source_path=Path("source.pdf"),
                source_document_id="doc-1",
                document_ir=document_ir,
                settings=_settings(mode="shadow", isolation_mode="off"),
            )
        table_candidates.assert_not_called()
        self.assertEqual([], artifact["table_candidates"])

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

    def test_table_candidate_is_transcribed_only_into_shadow_artifact(self) -> None:
        from app.services.document_visual_structure_service import prepare_document_ir_visual_structures

        document_ir = {
            "parse_run_id": "run-1",
            "figures": [],
            "figure_nodes": [],
            "figure_edges": [],
            "metrics": {},
            "ir_hash": "base",
        }
        detected = {
            "source_item_id": "item-1",
            "candidate_hash": "candidate-hash",
            "page_no": 2,
            "bbox": [100, 200, 900, 700],
            "bbox_space": "mineru_normalized_1000",
            "text": "指标\n≥11.1 mmol/L",
        }
        visual = {
            "contract_version": "document_visual_table/v1",
            "structure_kind": "table",
            "caption": [],
            "row_count": 2,
            "column_count": 2,
            "cells": [],
            "footnotes": [],
            "key_tokens": [],
            "needs_human_review": True,
            "ambiguities": [],
        }
        with (
            patch(
                "app.services.document_visual_structure_service.detect_suspected_table_candidates",
                return_value=[detected],
            ),
            patch(
                "app.services.document_visual_structure_service.resolve_provider_for_exact_task_route",
                return_value=_resolved(),
            ),
            patch(
                "app.services.document_visual_structure_service.render_pdf_bbox_crop",
                return_value=(b"png", "sha256:asset"),
            ),
            patch(
                "app.services.document_visual_structure_service.extract_visual_table",
                return_value=(visual, {"validation": {"valid": True, "key_tokens": [">=", "11.1", "mmol/l"]}}),
            ),
        ):
            active_ir, shadow = prepare_document_ir_visual_structures(
                object(),
                source_path=Path("source.pdf"),
                source_document_id="doc-1",
                document_ir=document_ir,
                raw_ocr_payload={"schema_version": "mineru_structured/v1"},
                settings=_settings(mode="shadow"),
            )

        self.assertIs(active_ir, document_ir)
        self.assertNotIn("tables", active_ir)
        assert shadow is not None
        suggestion = shadow["table_candidates"][0]
        self.assertEqual(suggestion["status"], "review_required")
        self.assertEqual(suggestion["visual_crop_bbox"], [84.0, 120.0, 916.0, 820.0])
        self.assertEqual(suggestion["candidate"], visual)

    def test_unavailable_candidate_reports_its_own_reason_without_model_call(self) -> None:
        from app.services.document_visual_structure_service import prepare_document_ir_visual_structures

        document_ir = {"parse_run_id": "run-1", "figures": [], "figure_nodes": [],
                       "figure_edges": [], "metrics": {}, "ir_hash": "base"}
        detected = {
            "source_item_id": "item-1",
            "candidate_hash": "candidate-hash",
            "page_no": 1,
            "bbox": [95, 745, 900, 888],
            "bbox_space": "mineru_normalized_1000",
            "repair_unavailable_reason": "failed_table_identity_ambiguous",
        }
        with (
            patch(
                "app.services.document_visual_structure_service.detect_suspected_table_candidates",
                return_value=[detected],
            ),
            patch(
                "app.services.document_visual_structure_service.resolve_provider_for_exact_task_route",
                return_value=_resolved(),
            ),
            patch("app.services.document_visual_structure_service.render_pdf_bbox_crop") as render,
            patch("app.services.document_visual_structure_service.extract_visual_table") as extract,
        ):
            _active_ir, shadow = prepare_document_ir_visual_structures(
                object(),
                source_path=Path("source.pdf"),
                source_document_id="doc-1",
                document_ir=document_ir,
                raw_ocr_payload={"schema_version": "mineru_structured/v1"},
                settings=_settings(mode="shadow"),
            )

        assert shadow is not None
        suggestion = shadow["table_candidates"][0]
        self.assertEqual(suggestion["status"], "failed")
        self.assertEqual(suggestion["reason"], "failed_table_identity_ambiguous")
        render.assert_not_called()
        extract.assert_not_called()

    def test_source_text_omission_forces_table_review(self) -> None:
        from app.services.document_visual_structure_service import _table_source_alignment

        alignment = _table_source_alignment(
            "或服用抗凝或抗血小板药物",
            {
                "caption": [],
                "cells": [{"text": "或服用抗凝或"}],
                "footnotes": [],
            },
            {"key_tokens": []},
        )

        self.assertEqual(alignment["text_status"], "review_required")
        self.assertIn("抗", alignment["missing_source_text_tokens"])


if __name__ == "__main__":
    unittest.main()
