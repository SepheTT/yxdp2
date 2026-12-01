"""Hospital live view: the running model text reaches the reader as it is written.

Covers the whole display rail behind the patient workbench conversation:
only runs carrying ``hospital_live_view`` push drafts, a draft never carries
reasoning or structured JSON, and the terminal answer is the checked report
(the draft is cleared, never promoted).
"""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.unit.test_skill_run_draft import _FakeRedis  # noqa: E402


def _parts(body: str) -> list[dict]:
    parts: list[dict] = []
    for line in body.splitlines():
        if line.startswith("2:"):
            parts.extend(json.loads(line[2:]))
    return parts


class _User:
    user_id = "u1"
    role = "member"
    department = None
    is_department_head = False


class TestVisibleDraftText(unittest.TestCase):
    def setUp(self):
        from app.services import skill_run_draft

        self.module = skill_run_draft
        self.module._client = _FakeRedis()

    def tearDown(self):
        self.module._client = None

    def test_prose_is_shown_but_reasoning_and_structured_rounds_are_not(self):
        visible = self.module.visible_text
        self.assertEqual(visible("<think>先想想</think>出院带药：碳酸钙D3片"), "出院带药：碳酸钙D3片")
        # Record writing / per-item rounds answer in JSON the host renders later.
        for raw in ('{"sections":{}}', '  [{"item":1', '```json\n{"a":1}', '<think>x</think>\n{"sections"'):
            with self.subTest(raw=raw):
                self.assertEqual(visible(raw), "")
        draft = self.module.VisibleDraft("run-json")
        draft.feed('{"sections":{"出院带药":')
        draft.close()
        self.assertIsNone(self.module.read("run-json"))


class TestStreamPushesDraftOnlyForHospitalRuns(unittest.TestCase):
    def _stream(self, *, live_view: bool, draft_text: str = "正在写出院带药段", report: str = "核对后的报告"):
        from app.api.v1 import skill_runs

        snapshots = iter([
            {"status": "running", "events": [], "next_after_seq": 1, "event_count": 1,
             "report_text": "", "live_view": live_view},
            {"status": "running", "events": [], "next_after_seq": 1, "event_count": 1,
             "report_text": "", "live_view": live_view},
            {"status": "success", "events": [], "next_after_seq": 2, "event_count": 2,
             "report_text": report if live_view else "", "live_view": live_view},
        ])
        cleared: list[str] = []

        def snapshot(run_id, after_seq, user, include_report=False):
            return next(snapshots)

        async def collect():
            response = await skill_runs.stream_skill_run_progress_endpoint(
                "run-1", after_seq=0, report_chunk=0, current_user=_User())
            chunks = []
            async for chunk in response.body_iterator:
                chunks.append(chunk if isinstance(chunk, str) else chunk.decode())
            return "".join(chunks)

        with patch.object(skill_runs, "_read_skill_run_progress_snapshot", side_effect=snapshot), \
                patch.object(skill_runs, "SKILL_RUN_STREAM_INTERVAL_SECONDS", 0.02), \
                patch.object(skill_runs, "SKILL_RUN_DRAFT_POLL_SECONDS", 0.01), \
                patch.object(skill_runs, "SKILL_RUN_REPORT_CHUNK_DELAY_SECONDS", 0.001), \
                patch("app.services.skill_run_draft.read",
                      return_value={"text": draft_text, "round": 1}) as read, \
                patch("app.services.skill_run_draft.clear", side_effect=cleared.append):
            body = asyncio.run(collect())
        return _parts(body), read, cleared

    def test_hospital_run_pushes_draft_then_checked_report_replaces_it(self):
        parts, read, cleared = self._stream(live_view=True)
        drafts = [part for part in parts if part["type"] == "skill_run_draft"]
        self.assertEqual([part["text"] for part in drafts], ["正在写出院带药段"])  # same text pushed once
        read.assert_called()
        # Terminal: the draft is dropped and the body is the checked report, not the draft.
        self.assertEqual(cleared, ["run-1"])
        report = "".join(part["delta"] for part in parts if part["type"] == "skill_run_report_delta")
        self.assertEqual(report, "核对后的报告")
        last_draft = max(i for i, part in enumerate(parts) if part["type"] == "skill_run_draft")
        first_report = min(i for i, part in enumerate(parts) if part["type"] == "skill_run_report_delta")
        self.assertLess(last_draft, first_report)

    def test_ordinary_run_never_pushes_a_draft(self):
        parts, read, _ = self._stream(live_view=False)
        self.assertFalse([part for part in parts if part["type"] == "skill_run_draft"])
        self.assertFalse([part for part in parts if part["type"] == "skill_run_report_delta"])
        read.assert_not_called()


class TestReportReplayCadence(unittest.TestCase):
    def test_replay_reads_as_written_and_never_splits_a_citation(self):
        from app.api.v1.skill_runs import SKILL_RUN_REPORT_CHUNK_CHARS, _report_chunks

        text = ("出院带药段\n1. 碳酸钙D3片，规格600mg，用法口服，用量临时。【出处：R1】\n"
                "2. 左甲状腺素钠片，规格100ug，用法口服，用量临时。【出处：R2】\n\n本次未做语义复核。")
        chunks = _report_chunks(text)
        self.assertEqual("".join(chunks), text)
        self.assertGreater(len(chunks), 4)  # a short report no longer lands in one piece
        for chunk in chunks:
            self.assertLessEqual(len(chunk), SKILL_RUN_REPORT_CHUNK_CHARS + 40)
            self.assertEqual(chunk.count("【"), chunk.count("】"), chunk)
        self.assertEqual(_report_chunks(text), chunks)  # deterministic: reconnect resumes by index

    def test_long_source_mark_and_report_reference_are_never_split(self):
        from app.api.v1.skill_runs import _report_chunks

        long_mark = "【出处：" + "，".join(f"R{i}" for i in range(1, 40)) + "】"
        self.assertGreater(len(long_mark), 60)  # beyond the old look-ahead window
        texts = [
            "碳酸钙D3片口服" + long_mark + "，左甲状腺素钠片口服。",
            long_mark + "其后正文继续写一段说明。",
            "出院带药：碳酸钙D3片，规格600mg，口服[S1]；左甲状腺素钠片，规格100ug，口服[S12]。",
            "前文" * 9 + "x[S123]后文继续写一段说明，直到超过一块的长度。",
        ]
        for text in texts:
            with self.subTest(text=text[:20]):
                chunks = _report_chunks(text)
                self.assertEqual("".join(chunks), text)
                for chunk in chunks:
                    self.assertEqual(chunk.count("【"), chunk.count("】"), chunk)
                    self.assertEqual(chunk.count("[S"), chunk.count("]"), chunk)
                if long_mark in text:
                    self.assertIn(long_mark, chunks)  # the whole mark is one piece

    def test_long_report_stays_within_the_time_bound(self):
        from app.api.v1 import skill_runs

        chunks = skill_runs._report_chunks("药" * 50000)
        budget = int(skill_runs.SKILL_RUN_REPORT_MAX_SECONDS / skill_runs.SKILL_RUN_REPORT_CHUNK_DELAY_SECONDS)
        self.assertLessEqual(len(chunks), budget)
        self.assertEqual("".join(chunks), "药" * 50000)


if __name__ == "__main__":
    unittest.main()
