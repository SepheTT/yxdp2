from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class _FakeRedis:
    def __init__(self):
        self.values: dict[str, str] = {}
        self.expires: dict[str, int] = {}

    def incr(self, key):
        self.values[key] = str(int(self.values.get(key, "0")) + 1)
        return int(self.values[key])

    def expire(self, key, seconds):
        self.expires[key] = int(seconds)
        return True

    def delete(self, *keys):
        for key in keys:
            self.values.pop(key, None)
        return len(keys)

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value, ex=None):
        self.values[key] = str(value)
        if ex:
            self.expires[key] = int(ex)
        return True

    def append(self, key, value):
        self.values[key] = self.values.get(key, "") + str(value)
        return len(self.values[key])

    def strlen(self, key):
        return len(self.values.get(key, ""))

    def getrange(self, key, start, end):
        text = self.values.get(key, "")
        if end == -1:
            return text[start:]
        return text[start:end + 1]


class TestSkillRunDraft(unittest.TestCase):
    def setUp(self):
        from app.services import skill_run_draft

        self.module = skill_run_draft
        self.fake = _FakeRedis()
        self.module._client = self.fake
        self.module._pending.clear()
        self.module._last_flush.clear()

    def tearDown(self):
        self.module._client = None
        self.module._pending.clear()
        self.module._last_flush.clear()

    def test_round_replaces_older_draft_and_terminal_clear_removes_it(self):
        self.assertEqual(self.module.begin("run-1"), 1)
        self.module.append("run-1", "第一版草稿")
        self.module.end("run-1")
        self.assertEqual(self.module.read("run-1"), {"text": "第一版草稿", "round": 1})

        self.assertEqual(self.module.begin("run-1"), 2)
        self.assertIsNone(self.module.read("run-1"), "a new round starts empty")
        self.module.append("run-1", "第二版")
        self.module.end("run-1")
        self.assertEqual(self.module.read("run-1"), {"text": "第二版", "round": 2})

        self.module.clear("run-1")
        self.assertIsNone(self.module.read("run-1"))

    def test_draft_is_bounded_and_never_raises(self):
        self.module.begin("run-2")
        for _ in range(40):
            self.module.append("run-2", "x" * 200)
        self.module.end("run-2")
        draft = self.module.read("run-2")
        self.assertIsNotNone(draft)
        self.assertLessEqual(len(draft["text"]), self.module.MAX_DRAFT_CHARS)
        self.assertTrue(draft["text"].endswith("x"))

        class _Broken:
            def __getattr__(self, name):
                def fail(*args, **kwargs):
                    raise RuntimeError("redis down")
                return fail

        self.module._client = _Broken()
        self.module.begin("run-3")
        self.module.append("run-3", "x")
        self.module.end("run-3")
        self.assertIsNone(self.module.read("run-3"))


class TestModelTextTap(unittest.TestCase):
    def test_stream_parser_taps_content_deltas_without_changing_the_result(self):
        from app.services.general_task_service import _parse_stream_tool_response

        stream = (
            'data: {"choices":[{"delta":{"content":"草"}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"稿"}}]}\n\n'
            'data: [DONE]\n'
        )
        chunks: list[str] = []
        result = _parse_stream_tool_response(stream, strip_think=False, on_text_delta=chunks.append)

        self.assertEqual(chunks, ["草", "稿"])
        self.assertEqual(result["content"], "草稿")
        self.assertIsNone(result.get("tool_calls"))


if __name__ == "__main__":
    unittest.main()
