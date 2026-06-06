import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services import system_settings_service as svc


class TestQwen36ThinkingModeSettings(unittest.TestCase):
    def setUp(self):
        svc.invalidate_qwen36_thinking_mode_cache()

    def tearDown(self):
        svc.invalidate_qwen36_thinking_mode_cache()

    def test_system_setting_wins_over_env(self):
        settings = SimpleNamespace(llm_enable_thinking=False)
        with patch.dict(os.environ, {"LLM_QWEN36_THINKING_MODE": "enabled"}, clear=False), patch(
            "app.services.system_settings_service.fetch_one",
            return_value={"setting_value_json": '{"mode":"disabled"}'},
        ):
            mode, source = svc.get_effective_qwen36_thinking_mode(
                object(),
                settings=settings,
                force_refresh=True,
            )
        self.assertEqual((mode, source), ("disabled", "system_settings"))

    def test_env_wins_over_legacy(self):
        settings = SimpleNamespace(llm_enable_thinking=True)
        with patch.dict(os.environ, {"LLM_QWEN36_THINKING_MODE": "disabled"}, clear=False), patch(
            "app.services.system_settings_service.fetch_one",
            return_value=None,
        ):
            mode, source = svc.get_effective_qwen36_thinking_mode(
                object(),
                settings=settings,
                force_refresh=True,
            )
        self.assertEqual((mode, source), ("disabled", "env"))

    def test_legacy_false_is_provider_default(self):
        settings = SimpleNamespace(llm_enable_thinking=False)
        with patch.dict(os.environ, {}, clear=True), patch(
            "app.services.system_settings_service.fetch_one",
            return_value=None,
        ):
            mode, source = svc.get_effective_qwen36_thinking_mode(
                object(),
                settings=settings,
                force_refresh=True,
            )
        self.assertEqual((mode, source), ("provider_default", "default"))

    def test_legacy_true_maps_to_enabled(self):
        settings = SimpleNamespace(llm_enable_thinking=True)
        with patch.dict(os.environ, {}, clear=True), patch(
            "app.services.system_settings_service.fetch_one",
            return_value=None,
        ):
            mode, source = svc.get_effective_qwen36_thinking_mode(
                object(),
                settings=settings,
                force_refresh=True,
            )
        self.assertEqual((mode, source), ("enabled", "legacy_env"))


if __name__ == "__main__":
    unittest.main()
