from __future__ import annotations

import base64
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from pydantic import BaseModel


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
