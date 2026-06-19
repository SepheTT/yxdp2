from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.tool_runtime.tool_authority import SUPPORTED_TOOL_RUNTIME_HOST_TOOLS


ROOT = Path(__file__).resolve().parents[3]
DOC_DIR = ROOT / "docs" / "skill-authoring"


def _load_capabilities() -> dict:
    text = (DOC_DIR / "CAPABILITIES.md").read_text(encoding="utf-8")
    marker = "<!-- skill-authoring-capabilities-json -->"
    start = text.index(marker)
    match = re.search(r"```json\n(.*?)\n```", text[start:], flags=re.DOTALL)
    if not match:
        raise AssertionError("CAPABILITIES.md is missing its machine-readable JSON block")
    return json.loads(match.group(1))


class TestSkillAuthoringDocs(unittest.TestCase):
    def test_ledger_is_parseable_and_ids_are_unique(self):
        ledger = json.loads((DOC_DIR / "ledger.yaml").read_text(encoding="utf-8"))

        self.assertEqual(ledger["schema_version"], "skill_authoring_ledger_v1")
        ids = [item["id"] for item in ledger["items"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_capability_catalog_uses_only_declared_status_and_recommendation_values(self):
        catalog = _load_capabilities()
        statuses = set(catalog["status_values"])
        recommendations = set(catalog["recommendation_values"])

        for capability in catalog["capabilities"]:
            self.assertIn(capability["status"], statuses, capability["id"])
            self.assertIn(capability["recommendation"], recommendations, capability["id"])

    def test_capability_code_anchors_resolve_by_symbol_not_line_number(self):
        catalog = _load_capabilities()

        for capability in catalog["capabilities"]:
            for anchor in capability.get("anchors", []):
                self.assertIn("file", anchor, capability["id"])
                self.assertIn("symbol", anchor, capability["id"])
                self.assertNotRegex(anchor["file"], r":\d+$")
                path = ROOT / anchor["file"]
                self.assertTrue(path.exists(), f"{capability['id']} anchor file missing: {path}")
                content = path.read_text(encoding="utf-8", errors="ignore")
                self.assertIn(
                    anchor["symbol"],
                    content,
                    f"{capability['id']} anchor symbol missing: {anchor['symbol']} in {anchor['file']}",
                )

    def test_documented_host_tools_do_not_exceed_runtime_authority(self):
        catalog = _load_capabilities()
        documented = {
            capability["host_tool"]
            for capability in catalog["capabilities"]
            if "host_tool" in capability
        }

        self.assertTrue(documented)
        self.assertLessEqual(documented, set(SUPPORTED_TOOL_RUNTIME_HOST_TOOLS))


if __name__ == "__main__":
    unittest.main()
