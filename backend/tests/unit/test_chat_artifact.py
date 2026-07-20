"""Tests for chat artifact extraction, restoration, and summarization."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.chat_artifact_service import (
    extract_artifact,
    restore_artifact_in_content,
    artifact_to_summary,
    _sanitize_title,
)


class TestExtractArtifact(unittest.TestCase):
    def test_normal_extraction(self):
        raw = 'Hello\n<artifact type="html" title="Demo">\n<button>Click</button>\n</artifact>\nBye'
        content, art = extract_artifact(raw)
        self.assertIsNotNone(art)
        self.assertEqual(art["type"], "html")
        self.assertEqual(art["title"], "Demo")
        self.assertIn("<button>Click</button>", art["content"])
        self.assertIn("[__artifact__", content)  # unique placeholder
        self.assertNotIn("<artifact", content)
        self.assertIn("placeholder", art)  # placeholder stored in artifact dict

    def test_no_artifact(self):
        raw = "Just normal text without any artifact."
        content, art = extract_artifact(raw)
        self.assertIsNone(art)
        self.assertEqual(content, raw)

    def test_multiple_artifacts_skip(self):
        raw = '<artifact type="html" title="A">x</artifact> <artifact type="html" title="B">y</artifact>'
        content, art = extract_artifact(raw)
        self.assertIsNone(art)  # open_count > 1
        self.assertEqual(content, raw)

    def test_too_large_skip(self):
        large = "x" * 60000
        raw = f'<artifact type="html" title="Big">{large}</artifact>'
        content, art = extract_artifact(raw)
        self.assertIsNone(art)
        self.assertEqual(content, raw)

    def test_literal_close_tag_skip(self):
        # Content contains literal </artifact> → close_count > 1
        raw = '<artifact type="html" title="Bad"><script>const s="</artifact>"</script></artifact>'
        content, art = extract_artifact(raw)
        self.assertIsNone(art)  # close_count = 2, open_count = 1

    def test_title_sanitization(self):
        raw = '<artifact type="html" title="He&lt;lo&gt; &quot;world&quot; ]:\n">\n<p>Hi</p>\n</artifact>'
        content, art = extract_artifact(raw)
        # Title should have forbidden chars removed
        if art:
            self.assertNotIn('"', art["title"])
            self.assertNotIn("\n", art["title"])

    def test_single_quote_attributes_skip(self):
        raw = "<artifact type='html' title='Demo'><p>Hi</p></artifact>"
        content, art = extract_artifact(raw)
        self.assertIsNone(art)  # regex doesn't match single quotes

    def test_extra_attributes_remain_supported(self):
        raw = '<artifact type="html" title="Demo" foo="bar"><p>Hi</p></artifact>'
        content, art = extract_artifact(raw)
        self.assertIsNotNone(art)
        self.assertEqual(art["type"], "html")
        self.assertEqual(art["content"], "<p>Hi</p>")
        self.assertNotIn("<artifact", content)

    def test_no_type_skip(self):
        raw = '<artifact title="Demo"><p>Hi</p></artifact>'
        content, art = extract_artifact(raw)
        self.assertIsNone(art)  # regex requires type

    def test_unknown_type_normalized_to_code(self):
        raw = '<artifact type="svg" title="Chart"><circle/></artifact>'
        content, art = extract_artifact(raw)
        self.assertIsNotNone(art)
        self.assertEqual(art["type"], "code")  # svg → code

    def test_open2_close2_skip(self):
        raw = '<artifact type="html" title="A">x</artifact> text <artifact type="html" title="B">y</artifact>'
        content, art = extract_artifact(raw)
        self.assertIsNone(art)

    def test_no_title(self):
        raw = '<artifact type="html"><button>Click</button></artifact>'
        content, art = extract_artifact(raw)
        self.assertIsNotNone(art)
        self.assertEqual(art["title"], "")

    def test_syntax_invalid_skip(self):
        # open_count=1, close_count=1 but regex won't match (reversed attributes)
        raw = '<artifact title="Demo" type="html"><p>Hi</p></artifact>'
        content, art = extract_artifact(raw)
        self.assertIsNone(art)


class TestRestoreArtifact(unittest.TestCase):
    def test_restore(self):
        placeholder = "[__artifact__abcd1234:html:Demo]"
        content = f"Hello {placeholder} Bye"
        art_json = json.dumps({"type": "html", "title": "Demo", "content": "<button>Click</button>", "placeholder": placeholder})
        restored = restore_artifact_in_content(content, art_json)
        self.assertIn('<artifact type="html" title="Demo">', restored)
        self.assertIn("<button>Click</button>", restored)
        self.assertNotIn("[__artifact__", restored)

    def test_no_artifact_json(self):
        content = "Hello world"
        self.assertEqual(restore_artifact_in_content(content, None), content)

    def test_invalid_json(self):
        self.assertEqual(restore_artifact_in_content("text", "not json"), "text")


class TestArtifactSummary(unittest.TestCase):
    def test_summary(self):
        placeholder = "[__artifact__abcd1234:html:Demo]"
        content = f"Hello {placeholder} Bye"
        art_json = json.dumps({"type": "html", "title": "Demo", "content": "<button/>", "placeholder": placeholder})
        result = artifact_to_summary(content, art_json)
        self.assertIn("[之前生成的 html artifact: Demo]", result)
        self.assertIn("<button/>", result)  # truncated source included
        self.assertNotIn("[__artifact__", result)

    def test_no_artifact(self):
        self.assertEqual(artifact_to_summary("text", None), "text")


class TestSanitizeTitle(unittest.TestCase):
    def test_removes_forbidden(self):
        self.assertEqual(_sanitize_title('He"llo<>]:'), "Hello")

    def test_truncates(self):
        self.assertEqual(len(_sanitize_title("a" * 200)), 100)

    def test_strips(self):
        self.assertEqual(_sanitize_title("  hello  "), "hello")


if __name__ == "__main__":
    unittest.main()
