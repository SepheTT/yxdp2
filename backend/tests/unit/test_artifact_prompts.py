"""Prompt regression tests for artifact generation instructions.

Ensures both chat direct and sandbox paths contain required
self-containment rules and slide protocol.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


@unittest.skip("retired Python Default Agent chat path removed by 7866359a6; current Pi chat has separate Host/adapter tests")
class TestChatArtifactInstruction(unittest.TestCase):
    """Verify _ARTIFACT_INSTRUCTION in chat.py contains required rules."""

    def setUp(self):
        from app.api.v1.chat import _ARTIFACT_INSTRUCTION
        self.instruction = _ARTIFACT_INSTRUCTION

    def test_contains_no_external_url_rule(self):
        self.assertIn("禁止引用任何外部 URL", self.instruction)

    def test_contains_inline_css_rule(self):
        self.assertIn("CSS", self.instruction)
        self.assertIn("内联", self.instruction)

    def test_contains_slide_protocol(self):
        self.assertIn("data-artifact-mode", self.instruction)
        self.assertIn("slides", self.instruction)
        self.assertIn("section", self.instruction)


class TestSandboxHtmlInstruction(unittest.TestCase):
    """Verify sandbox system instructions contain HTML self-containment rules."""

    def test_sandbox_instructions_contain_html_rules(self):
        """Read the source file to verify the HTML rules are present."""
        src_path = Path(__file__).resolve().parents[2] / "app" / "services" / "general_agent_runtime_service.py"
        source = src_path.read_text(encoding="utf-8")

        # HTML self-containment rules
        self.assertIn("HTML 输出规则", source)
        self.assertIn("禁止引用外部 URL", source)
        self.assertIn("CSS 必须用 <style> 内联", source)
        self.assertIn("JS 必须用 <script> 内联", source)

    def test_sandbox_instructions_contain_slide_protocol(self):
        src_path = Path(__file__).resolve().parents[2] / "app" / "services" / "general_agent_runtime_service.py"
        source = src_path.read_text(encoding="utf-8")

        self.assertIn("data-artifact-mode", source)
        self.assertIn("slides", source)
        self.assertIn("section", source)


if __name__ == "__main__":
    unittest.main()
