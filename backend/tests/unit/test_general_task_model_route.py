import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


def _settings(tmp):
    return SimpleNamespace(
        repo_root=Path(tmp), qc_llm_mode="live", qc_llm_trace_dir=str(Path(tmp) / "traces"),
        llm_enabled=True, llm_mock_mode=False, llm_api_key="test-key", llm_api_base="http://llm.local/v1",
        llm_model_name="env-default-model", llm_temperature=0.1, llm_top_p=0.9, llm_max_tokens=512,
        llm_timeout_seconds=10, llm_retry_attempts=0, llm_retry_backoff_seconds=0.1,
        llm_enable_thinking=False, llm_reasoning_split=True, model_registry_enabled="true",
    )


class GeneralTaskModelRouteTests(unittest.TestCase):
    """A code-block turn without an explicit model must not pin the environment default model."""

    def _call(self, **kwargs):
        from app.services.general_task_service import _call_llm_raw_messages_envelope
        seen = {}

        def fake_post(**call):
            seen.update(call)
            return {"choices": [{"message": {"content": "好"}, "finish_reason": "stop"}]}

        with tempfile.TemporaryDirectory() as tmp, \
                patch("app.services.general_task_service.get_settings", return_value=_settings(tmp)), \
                patch("app.llm.registry_runtime.post_chat_completion", side_effect=fake_post):
            _call_llm_raw_messages_envelope([{"role": "user", "content": "go"}], **kwargs)
        return seen

    def test_no_explicit_model_leaves_the_choice_to_the_platform_route(self):
        self.assertIsNone(self._call()["model_override"])

    def test_an_explicit_model_is_still_passed_through(self):
        self.assertEqual(self._call(model="pinned-model")["model_override"], "pinned-model")


if __name__ == "__main__":
    unittest.main()
