from __future__ import annotations

import base64
import copy
import hashlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from pydantic import BaseModel, ValidationError


_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


class _Output(BaseModel):
    ok: bool


def _resolved(*, capability: str = "vision", task_name: str = "document_visual_structure_extract_v1"):
    from app.services.llm_registry_service import ResolvedProvider

    return ResolvedProvider(
        provider_id="provider-1",
        provider_name="Provider",
        api_base="http://127.0.0.1:9000/v1",
        api_key="sk-test",
        api_base_fingerprint="fp",
        model_id="model-1",
        model_alias="vision",
        model_name="vision-model",
        capability=capability,
        task_name=task_name,
        config_version=2,
    )


class TestLlmClientVisualExact(unittest.TestCase):
    def _visual_cases(self):
        from app.services.document_visual_qa_service import VisualPageQaCandidate
        from app.services.document_visual_structure_service import VisualStructureCandidate
        from app.services.document_visual_table_service import VisualTableCandidate

        return (
            (
                "document_visual_page_qa_v1", VisualPageQaCandidate,
                "document_visual_page_qa/v1",
                # The three-key shape recorded in the 35B smoke/visual.json:
                # no contract_version or uncertainty_reason. Text is generic.
                {"answer_text": "分为四级。", "answerability": "direct",
                 "evidence_texts": ["A级", "B级", "C级", "D级"]},
            ),
            (
                "document_visual_structure_extract_v1", VisualStructureCandidate,
                "document_visual_structure/v1",
                {"figure_kind": "flowchart", "nodes": [
                    {"node_key": "n1", "node_kind": "start", "text": "开始",
                     "bbox": [10, 10, 100, 100]},
                ], "edges": []},
            ),
            (
                "document_visual_table_extract_v1", VisualTableCandidate,
                "document_visual_table/v1",
                {"structure_kind": "table", "row_count": 1, "column_count": 1,
                 "cells": [{"row_index": 1, "column_index": 1, "text": "项目"}]},
            ),
        )

    def _parse_visual(self, task, model, raw):
        from app.llm.client import LLMClient

        client = LLMClient.__new__(LLMClient)
        client.settings = SimpleNamespace(llm_temperature=0.7, llm_top_p=0.8, llm_max_tokens=500)
        client._remote_response = MagicMock(return_value=(raw, [], []))
        parsed, receipt = client.call_structured_multimodal_exact(
            task_name=task, context={}, image_bytes=b"image", image_mime_type="image/png",
            output_model=model, resolved=_resolved(task_name=task),
            source_context={"source_kind": "document_distillation"},
        )
        return parsed, client._remote_response.call_args.kwargs

    def test_visual_contract_is_host_default_through_existing_structured_path(self) -> None:
        for task, model, version, raw in self._visual_cases():
            with self.subTest(task=task):
                before = copy.deepcopy(raw)
                parsed, kwargs = self._parse_visual(task, model, raw)
                self.assertEqual(parsed["contract_version"], version)
                self.assertEqual(raw, before)
                self.assertNotIn("contract_version", kwargs["response_json_schema"].get("required", []))
                self.assertEqual(parsed, model.model_validate({**raw, "contract_version": version}).model_dump())

    def test_visual_explicit_correct_contract_remains_accepted(self) -> None:
        for task, model, version, raw in self._visual_cases():
            with self.subTest(task=task):
                parsed, _ = self._parse_visual(task, model, {**raw, "contract_version": version})
                self.assertEqual(parsed["contract_version"], version)

    def test_visual_wrong_or_null_contract_is_still_rejected(self) -> None:
        for task, model, version, raw in self._visual_cases():
            for value in ("wrong/v1", None, ""):
                with self.subTest(task=task, value=value):
                    with self.assertRaises(ValidationError) as caught:
                        self._parse_visual(task, model, {**raw, "contract_version": value})
                    self.assertIn(("contract_version",), [error["loc"] for error in caught.exception.errors()])

    def test_visual_missing_content_discriminator_is_still_rejected(self) -> None:
        for (task, model, version, raw), field in zip(
            self._visual_cases(), ("answerability", "figure_kind", "structure_kind")
        ):
            with self.subTest(task=task):
                del raw[field]
                with self.assertRaises(ValidationError) as caught:
                    self._parse_visual(task, model, raw)
                self.assertIn((field,), [error["loc"] for error in caught.exception.errors()])

    def test_visual_invalid_content_is_still_rejected_without_contract(self) -> None:
        qa, graph, table = self._visual_cases()
        invalid = []
        task, model, version, raw = qa
        invalid.extend((task, model, {**raw, **change}) for change in (
            {"answerability": "guessed"}, {"evidence_texts": [None]}, {"answer_text": "x" * 8001},
        ))
        task, model, version, raw = graph
        for change in ({"bbox": [0, 0, 1001, 100]}, {"text": None}, {"node_kind": "guessed"}):
            invalid.append((task, model, {**raw, "nodes": [{**raw["nodes"][0], **change}]}))
        task, model, version, raw = table
        invalid.extend((task, model, {**raw, **change}) for change in (
            {"cells": []}, {"cells": [{"row_index": 0, "column_index": 1}]},
            {"structure_kind": "not_table"},
        ))
        for task, model, raw in invalid:
            with self.subTest(task=task, raw=raw):
                with self.assertRaises(ValidationError):
                    self._parse_visual(task, model, raw)

    def test_visual_extra_content_is_still_rejected(self) -> None:
        for task, model, version, raw in self._visual_cases():
            with self.subTest(task=task):
                with self.assertRaises(ValidationError):
                    self._parse_visual(task, model, {**raw, "unsupported_content": True})

    def test_page_service_requires_answer_and_evidence_after_host_default(self) -> None:
        from app.llm.client import LLMClient
        from app.services.document_visual_qa_service import resolve_visual_page_question

        task, model, version, raw = self._visual_cases()[0]
        image = b"page-image"
        ir = {"source_id": "doc-1", "parse_run_id": "run-1", "ir_hash": "sha256:ir"}
        cases = (
            (raw, "answered", ""),
            ({**raw, "answer_text": ""}, "needs_clarification", "visual_evidence_insufficient"),
            ({**raw, "evidence_texts": []}, "needs_clarification", "visual_evidence_insufficient"),
            ({**raw, "answerability": "insufficient"}, "needs_clarification", "visual_evidence_insufficient"),
            ({**raw, "answerability": "guessed"}, "needs_clarification", "visual_page_unavailable"),
        )
        with (
            patch("app.services.document_visual_qa_service.load_document_ir", return_value={
                "source_document_id": "doc-1", "document_ir": ir}),
            patch("app.services.document_visual_qa_service.select_structural_visual_page", return_value={
                "page_no": 2, "source_unit_id": "table-1", "kind": "table"}),
            patch("app.services.document_visual_qa_service._resolve_visual_route", return_value=_resolved(task_name=task)),
            patch("app.services.document_visual_qa_service._source_file_row", return_value={}),
            patch("app.services.document_visual_qa_service.require_local_path", return_value=Path("/tmp/source.pdf")),
            patch("app.services.document_visual_qa_service.render_pdf_page", return_value=(
                image, "sha256:" + hashlib.sha256(image).hexdigest())),
        ):
            for payload, status, missing in cases:
                with self.subTest(payload=payload):
                    client = LLMClient.__new__(LLMClient)
                    client.settings = SimpleNamespace(llm_temperature=0.7, llm_top_p=0.8, llm_max_tokens=500)
                    client._remote_response = MagicMock(return_value=(payload, [], []))
                    result = resolve_visual_page_question(
                        object(), {"source_document_id": "doc-1", "parse_run_id": "run-1"},
                        "第2页表1的分级？", kind="table", settings=SimpleNamespace(), client=client,
                    )
                    self.assertEqual(result["answer_status"], status)
                    self.assertEqual(result["missing_information"], missing)
                    self.assertEqual(result["contract_version"], version)
                    self.assertEqual(bool(result["raw_block_matches"]), status == "answered")

    def test_exact_multimodal_call_sends_hashed_image_content_and_forces_audit(self) -> None:
        from app.llm.client import LLMClient

        client = LLMClient.__new__(LLMClient)
        client.settings = SimpleNamespace(
            llm_temperature=0.7,
            llm_top_p=0.8,
            llm_max_tokens=500,
        )
        client._remote_response = MagicMock(return_value=({"ok": True}, [], []))
        image_bytes = b"image-bytes"

        parsed, receipt = client.call_structured_multimodal_exact(
            task_name="document_visual_structure_extract_v1",
            context={"figure_id": "figure-1"},
            image_bytes=image_bytes,
            image_mime_type="image/png",
            output_model=_Output,
            resolved=_resolved(),
            source_context={
                "source_kind": "document_distillation",
                "source_document_id": "doc-1",
                "parse_run_id": "run-1",
                "figure_id": "figure-1",
            },
        )

        self.assertEqual(parsed, {"ok": True})
        self.assertEqual(receipt["llm_mode"], "remote_exact_multimodal")
        kwargs = client._remote_response.call_args.kwargs
        self.assertTrue(kwargs["force_audit"])
        self.assertEqual(kwargs["resolved"].capability, "vision")
        self.assertEqual(kwargs["structured_tool_name_override"], "submit_document_visual_structure_v1")
        content = kwargs["user_content_override"]
        self.assertEqual(content[0]["type"], "text")
        self.assertEqual(content[1]["type"], "image_url")
        self.assertEqual(
            content[1]["image_url"]["url"],
            "data:image/png;base64," + base64.b64encode(image_bytes).decode("ascii"),
        )

    def test_graph_format_correction_reuses_image_route_and_reports_exact_path(self) -> None:
        from app.llm.client import LLMClient
        task, model, _, raw = self._visual_cases()[1]
        invalid = copy.deepcopy(raw)
        invalid["nodes"][0]["bbox"][2] = 1200
        client = LLMClient.__new__(LLMClient)
        client.settings = SimpleNamespace(llm_temperature=0.7, llm_top_p=0.8, llm_max_tokens=500)
        client._remote_response = MagicMock(side_effect=[(invalid, [], []), (raw, [], [])])
        resolved = _resolved(task_name=task)
        source = {"source_kind": "document_distillation", "source_id": "run:figure"}
        parsed, receipt = client.call_structured_multimodal_exact(
            task_name=task, context={"image_coordinate_space": "crop_normalized_1000"},
            image_bytes=b"same-image", image_mime_type="image/png", output_model=model,
            resolved=resolved, source_context=source, allow_format_correction=True,
        )
        self.assertEqual(parsed["nodes"][0]["bbox"], [10, 10, 100, 100])
        self.assertEqual(invalid["nodes"][0]["bbox"][2], 1200)
        self.assertTrue(receipt["format_correction_attempted"])
        first, second = [call.kwargs for call in client._remote_response.call_args_list]
        self.assertEqual(first["user_content_override"][1], second["user_content_override"][1])
        self.assertIs(second["resolved"], resolved)
        self.assertEqual(second["source_context"], source)
        self.assertTrue(second["force_audit"])
        self.assertEqual(first["response_json_schema"], second["response_json_schema"])
        feedback = second["context"]["format_correction"]
        self.assertEqual(feedback["previous_candidate"], invalid)
        self.assertEqual(feedback["errors"][0]["path"], "nodes.0.bbox.2")
        self.assertEqual(feedback["errors"][0]["constraint"], {"le": 1000.0})

    def test_graph_format_correction_is_bounded_and_never_retries_transport(self) -> None:
        from app.llm.client import LLMClient
        task, model, _, raw = self._visual_cases()[1]
        raw["nodes"][0]["bbox"][2] = 1200
        for responses, error, count in (
            ([(raw, [], []), (raw, [], [])], ValidationError, 2),
            ([RuntimeError("provider_quota_circuit_open")], RuntimeError, 1),
        ):
            with self.subTest(error=error):
                client = LLMClient.__new__(LLMClient)
                client.settings = SimpleNamespace(llm_temperature=0.7, llm_top_p=0.8, llm_max_tokens=500)
                client._remote_response = MagicMock(side_effect=responses)
                with self.assertRaises(error):
                    client.call_structured_multimodal_exact(
                        task_name=task, context={}, image_bytes=b"image", image_mime_type="image/png",
                        output_model=model, resolved=_resolved(task_name=task),
                        source_context={"source_kind": "document_distillation"}, allow_format_correction=True,
                    )
                self.assertEqual(client._remote_response.call_count, count)

    def test_exact_multimodal_call_rejects_non_vision_or_wrong_task_route(self) -> None:
        from app.llm.client import LLMClient
        from app.services.llm_registry_service import ProviderNotConfigured

        client = LLMClient.__new__(LLMClient)
        client.settings = SimpleNamespace()
        client._remote_response = MagicMock()
        for resolved in (
            _resolved(capability="chat"),
            _resolved(task_name="different_task"),
        ):
            with self.assertRaisesRegex(ProviderNotConfigured, "exact_vision_route_required"):
                client.call_structured_multimodal_exact(
                    task_name="document_visual_structure_extract_v1",
                    context={},
                    image_bytes=b"image",
                    image_mime_type="image/png",
                    output_model=_Output,
                    resolved=resolved,
                    source_context={"source_kind": "document_distillation"},
                )
        client._remote_response.assert_not_called()


if __name__ == "__main__":
    unittest.main()
