from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class _FakeResponse:
    status_code = 200

    def __init__(self, text: str, payload: dict | None = None):
        self._text = text
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        if self._payload is not None:
            return self._payload
        return {"choices": [{"message": {"content": self._text}}]}


class _FakeClient:
    def __init__(self, response_text: str, payload: dict | None = None):
        self._response_text = response_text
        self._payload = payload
        self.calls: list[dict] = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def post(self, url: str, *, headers: dict, json: dict):
        self.calls.append({"url": url, "headers": headers, "json": json})
        return _FakeResponse(self._response_text, self._payload)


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


def _provider_payload(
    *,
    content,
    finish_reason: str = "stop",
    reasoning_key: str | None = None,
    reasoning_text: str = "",
    include_content_key: bool = True,
) -> dict:
    message: dict = {"role": "assistant"}
    if include_content_key:
        message["content"] = content
    if reasoning_key:
        message[reasoning_key] = reasoning_text
    return {
        "choices": [{"finish_reason": finish_reason, "message": message}],
        "usage": {"completion_tokens": 1024, "prompt_tokens": 12},
    }


class TestLLMRawMessageEnvelope(unittest.TestCase):
    """Envelope contract across mock / no-key / replay / live modes."""

    def setUp(self):
        self._tmpdir = Path(tempfile.mkdtemp(prefix="llm-envelope-"))

    def tearDown(self):
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def _settings(self, *, mode: str = "live", **overrides) -> SimpleNamespace:
        base = dict(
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
        base.update(overrides)
        return SimpleNamespace(**base)

    def _envelope(self, payload: dict, *, settings=None, max_tokens=1024):
        from app.services.general_task_service import _call_llm_raw_messages_envelope

        fake_client = _FakeClient("", payload)
        with (
            patch(
                "app.services.general_task_service.get_settings",
                return_value=settings or self._settings(),
            ),
            patch("app.services.general_task_service.httpx.Client", return_value=fake_client),
        ):
            return _call_llm_raw_messages_envelope(
                [{"role": "user", "content": "go"}],
                max_tokens=max_tokens,
            )

    def test_mock_mode_envelope_is_synthesized_from_final_text(self):
        from app.services.general_task_service import _call_llm_raw_messages_envelope

        with patch(
            "app.services.general_task_service.get_settings",
            return_value=self._settings(llm_mock_mode=True),
        ):
            envelope = _call_llm_raw_messages_envelope([{"role": "user", "content": "hi"}])

        self.assertTrue(envelope.sanitized_content.startswith("[mock]"))
        self.assertEqual(envelope.finish_reason, "stop")
        self.assertTrue(envelope.raw_content_present)
        self.assertEqual(envelope.raw_content_length, len(envelope.sanitized_content))
        self.assertEqual(envelope.sanitized_content_length, len(envelope.sanitized_content))
        self.assertFalse(envelope.reasoning_present)
        self.assertFalse(envelope.tool_calls_present)
        self.assertIsNone(envelope.empty_class)
        # The settings default is the budget this turn actually requested.
        self.assertEqual(envelope.requested_max_tokens, 512)

    def test_mock_mode_envelope_reports_the_explicit_requested_budget(self):
        from app.services.general_task_service import _call_llm_raw_messages_envelope

        with patch(
            "app.services.general_task_service.get_settings",
            return_value=self._settings(llm_mock_mode=True),
        ):
            envelope = _call_llm_raw_messages_envelope(
                [{"role": "user", "content": "hi"}],
                max_tokens=1024,
            )

        self.assertEqual(envelope.requested_max_tokens, 1024)

    def test_missing_api_key_envelope_is_synthesized(self):
        from app.services.general_task_service import _call_llm_raw_messages_envelope

        with patch(
            "app.services.general_task_service.get_settings",
            return_value=self._settings(llm_api_key=""),
        ):
            envelope = _call_llm_raw_messages_envelope([{"role": "user", "content": "hi"}])

        self.assertTrue(envelope.sanitized_content.startswith("[mock]"))
        self.assertIsNone(envelope.empty_class)
        self.assertIsNone(envelope.reasoning_field)
        self.assertEqual(envelope.requested_max_tokens, 512)

    def test_missing_api_key_envelope_reports_the_explicit_requested_budget(self):
        from app.services.general_task_service import _call_llm_raw_messages_envelope

        with patch(
            "app.services.general_task_service.get_settings",
            return_value=self._settings(llm_api_key=""),
        ):
            envelope = _call_llm_raw_messages_envelope(
                [{"role": "user", "content": "hi"}],
                max_tokens=4096,
            )

        self.assertEqual(envelope.requested_max_tokens, 4096)

    def test_replay_hit_envelope_is_synthesized_from_recorded_text(self):
        from app.qc_regression.llm_replay import ReplayLLMAdapter
        from app.services.general_task_service import _call_llm_raw_messages_envelope

        messages = [{"role": "user", "content": "replay me"}]
        settings = self._settings(mode="replay")
        ReplayLLMAdapter.from_settings(settings).record_response(
            messages=messages,
            model="qwen3-32b",
            temperature=0.1,
            max_tokens=512,
            response_text="recorded answer",
        )

        with patch("app.services.general_task_service.get_settings", return_value=settings):
            envelope = _call_llm_raw_messages_envelope(messages)

        self.assertEqual(envelope.sanitized_content, "recorded answer")
        self.assertEqual(envelope.finish_reason, "stop")
        self.assertIsNone(envelope.empty_class)
        self.assertFalse(envelope.reasoning_present)
        self.assertEqual(envelope.requested_max_tokens, 512)

    def test_live_envelope_carries_provider_metadata_without_raw_text(self):
        envelope = self._envelope(
            _provider_payload(
                content="live answer",
                reasoning_key="reasoning_content",
                reasoning_text="secret chain",
            )
        )

        self.assertEqual(envelope.sanitized_content, "live answer")
        self.assertEqual(envelope.finish_reason, "stop")
        self.assertEqual(envelope.requested_max_tokens, 1024)
        self.assertEqual(envelope.usage["completion_tokens"], 1024)
        self.assertTrue(envelope.reasoning_present)
        self.assertEqual(envelope.reasoning_length, len("secret chain"))
        self.assertEqual(envelope.reasoning_field, "reasoning_content")
        self.assertIsNone(envelope.empty_class)
        serialized = json.dumps(envelope.trace_metadata(), ensure_ascii=False)
        self.assertNotIn("secret chain", serialized)
        self.assertNotIn("live answer", serialized)

    def test_truncated_class_wins_over_reasoning_only(self):
        envelope = self._envelope(
            _provider_payload(
                content="",
                finish_reason="length",
                reasoning_key="reasoning_content",
                reasoning_text="x" * 59,
            )
        )

        self.assertEqual(envelope.empty_class, "truncated")
        self.assertEqual(envelope.sanitized_content, "")
        self.assertEqual(envelope.raw_content_length, 0)
        self.assertEqual(envelope.reasoning_length, 59)

    def test_reasoning_only_class_requires_a_confirmed_field(self):
        confirmed = self._envelope(
            _provider_payload(
                content="",
                reasoning_key="reasoning_content",
                reasoning_text="thought",
            )
        )
        self.assertEqual(confirmed.empty_class, "reasoning_only")

        unconfirmed = self._envelope(
            _provider_payload(content="", reasoning_key="thinking", reasoning_text="thought")
        )
        self.assertEqual(unconfirmed.empty_class, "true_empty")
        self.assertFalse(unconfirmed.reasoning_present)
        self.assertIsNone(unconfirmed.reasoning_field)

    def test_sanitized_away_class_keeps_raw_length_evidence(self):
        envelope = self._envelope(
            _provider_payload(content="<think>internal only</think>")
        )

        self.assertEqual(envelope.empty_class, "sanitized_away")
        self.assertTrue(envelope.raw_content_present)
        self.assertEqual(envelope.raw_content_length, len("<think>internal only</think>"))
        self.assertEqual(envelope.sanitized_content_length, 0)

    def test_true_empty_class_for_a_plain_empty_answer(self):
        envelope = self._envelope(_provider_payload(content=""))

        self.assertEqual(envelope.empty_class, "true_empty")
        self.assertFalse(envelope.raw_content_present)
        self.assertFalse(envelope.reasoning_present)

    def test_invalid_class_for_unparseable_message_schema(self):
        envelope = self._envelope(
            {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": 42}}]}
        )

        self.assertEqual(envelope.empty_class, "invalid")
        self.assertEqual(envelope.sanitized_content, "")

    def test_truncated_by_budget_is_derived_from_finish_reason_only(self):
        non_empty = self._envelope(
            _provider_payload(
                content="<<<PLAN>>>1. 收集素材，然后",
                finish_reason="length",
                reasoning_key="reasoning_content",
                reasoning_text="x" * 1594,
            )
        )
        empty = self._envelope(
            _provider_payload(content="", finish_reason="length")
        )
        complete = self._envelope(_provider_payload(content="done", finish_reason="stop"))

        self.assertTrue(non_empty.truncated_by_budget)
        self.assertTrue(empty.truncated_by_budget)
        self.assertFalse(complete.truncated_by_budget)
        # The empty taxonomy is deliberately untouched: a non-empty truncated
        # answer is still "not an empty response".
        self.assertIsNone(non_empty.empty_class)
        self.assertEqual(non_empty.sanitized_content, "<<<PLAN>>>1. 收集素材，然后")
        self.assertEqual(empty.empty_class, "truncated")
        self.assertIsNone(complete.empty_class)
        self.assertTrue(non_empty.trace_metadata()["truncated_by_budget"])

    def test_offline_synthesized_envelopes_are_never_truncated(self):
        from app.qc_regression.llm_replay import ReplayLLMAdapter
        from app.services.general_task_service import _call_llm_raw_messages_envelope

        with patch(
            "app.services.general_task_service.get_settings",
            return_value=self._settings(llm_mock_mode=True),
        ):
            mock_envelope = _call_llm_raw_messages_envelope([{"role": "user", "content": "hi"}])
        with patch(
            "app.services.general_task_service.get_settings",
            return_value=self._settings(llm_api_key=""),
        ):
            no_key_envelope = _call_llm_raw_messages_envelope([{"role": "user", "content": "hi"}])

        messages = [{"role": "user", "content": "replay truncation"}]
        replay_settings = self._settings(mode="replay")
        ReplayLLMAdapter.from_settings(replay_settings).record_response(
            messages=messages,
            model="qwen3-32b",
            temperature=0.1,
            max_tokens=512,
            response_text="recorded answer",
        )
        with patch("app.services.general_task_service.get_settings", return_value=replay_settings):
            replay_envelope = _call_llm_raw_messages_envelope(messages)

        for envelope in (mock_envelope, no_key_envelope, replay_envelope):
            self.assertFalse(envelope.truncated_by_budget)
            self.assertEqual(envelope.finish_reason, "stop")

    def test_registry_disabled_still_classifies_without_requiring_an_audit_row(self):
        from app.services.general_task_service import _call_llm_raw_messages_envelope

        fake_client = _FakeClient(
            "",
            _provider_payload(content="", finish_reason="length", reasoning_key="reasoning_content", reasoning_text="x" * 10),
        )
        with (
            patch("app.services.general_task_service.get_settings", return_value=self._settings()),
            patch("app.services.general_task_service.httpx.Client", return_value=fake_client),
            patch("app.llm.registry_runtime.record_llm_call_with_policy") as mock_audit,
        ):
            envelope = _call_llm_raw_messages_envelope(
                [{"role": "user", "content": "go"}],
                source_context={
                    "source_kind": "general_run",
                    "source_id": "run-1",
                    "general_run_id": "run-1",
                    "run_id": "run-1",
                },
                max_tokens=1024,
            )

        self.assertEqual(envelope.empty_class, "truncated")
        self.assertEqual(envelope.finish_reason, "length")
        mock_audit.assert_not_called()

    def test_legacy_string_caller_returns_envelope_sanitized_content(self):
        from app.services.general_task_service import _call_llm_raw_messages

        fake_client = _FakeClient("", _provider_payload(content="plain string result"))
        with (
            patch("app.services.general_task_service.get_settings", return_value=self._settings()),
            patch("app.services.general_task_service.httpx.Client", return_value=fake_client),
        ):
            result = _call_llm_raw_messages([{"role": "user", "content": "go"}])

        self.assertIsInstance(result, str)
        self.assertEqual(result, "plain string result")


if __name__ == "__main__":
    unittest.main()
