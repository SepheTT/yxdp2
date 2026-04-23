from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class _FakeResponse:
    def __init__(self, text: str):
        self._text = text

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {"choices": [{"message": {"content": self._text}}]}


class _FakeClient:
    def __init__(self, response_text: str):
        self._response_text = response_text
        self.calls: list[dict] = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def post(self, url: str, *, headers: dict, json: dict):
        self.calls.append({"url": url, "headers": headers, "json": json})
        return _FakeResponse(self._response_text)


class TestQcLlmReplay(unittest.TestCase):
    def setUp(self):
        self._tmpdir = Path(tempfile.mkdtemp(prefix="qc-llm-replay-"))

    def tearDown(self):
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def _settings(self, *, mode: str) -> SimpleNamespace:
        return SimpleNamespace(
            repo_root=self._tmpdir,
            qc_llm_mode=mode,
            qc_llm_trace_dir=str(self._tmpdir / "llm_traces"),
            llm_enabled=True,
            llm_mock_mode=False,
            llm_api_key="test-key",
            llm_api_base="http://llm.local/v1",
            llm_model_name="qwen3-32b",
            llm_temperature=0.1,
            llm_top_p=0.9,
            llm_max_tokens=512,
            llm_timeout_seconds=10,
            llm_retry_attempts=0,
            llm_retry_backoff_seconds=0.1,
            llm_enable_thinking=False,
            llm_reasoning_split=True,
        )

    def test_trace_store_round_trip(self):
        from app.qc_regression.llm_replay import ReplayLLMAdapter

        adapter = ReplayLLMAdapter.from_settings(self._settings(mode="record"))
        messages = [{"role": "user", "content": "hello"}]

        path = adapter.record_response(
            messages=messages,
            model="qwen3-32b",
            temperature=0.2,
            max_tokens=128,
            response_text="world",
        )

        self.assertTrue(path.exists())
        replayed = adapter.replay_response(
            messages=messages,
            model="qwen3-32b",
            temperature=0.2,
            max_tokens=128,
        )
        self.assertEqual(replayed, "world")

    def test_call_llm_raw_messages_record_mode_writes_trace(self):
        from app.services.general_task_service import _call_llm_raw_messages

        fake_client = _FakeClient("ok")
        with (
            patch("app.services.general_task_service.get_settings", return_value=self._settings(mode="record")),
            patch("app.services.general_task_service.httpx.Client", return_value=fake_client),
        ):
            result = _call_llm_raw_messages([{"role": "user", "content": "record me"}])

        self.assertEqual(result, "ok")
        trace_files = list((self._tmpdir / "llm_traces").rglob("*.json"))
        self.assertEqual(len(trace_files), 1)

    def test_call_llm_raw_messages_replay_mode_missing_trace_raises(self):
        from app.qc_regression.llm_replay import ReplayMissError
        from app.services.general_task_service import _call_llm_raw_messages

        with patch("app.services.general_task_service.get_settings", return_value=self._settings(mode="replay")):
            with self.assertRaises(ReplayMissError):
                _call_llm_raw_messages([{"role": "user", "content": "missing"}])

    def test_call_llm_raw_messages_live_mode_uses_httpx(self):
        from app.services.general_task_service import _call_llm_raw_messages

        fake_client = _FakeClient("live response")
        with (
            patch("app.services.general_task_service.get_settings", return_value=self._settings(mode="live")),
            patch("app.services.general_task_service.httpx.Client", return_value=fake_client),
        ):
            result = _call_llm_raw_messages([{"role": "user", "content": "go live"}], model="model-x")

        self.assertEqual(result, "live response")
        self.assertEqual(fake_client.calls[0]["json"]["model"], "model-x")


if __name__ == "__main__":
    unittest.main()
