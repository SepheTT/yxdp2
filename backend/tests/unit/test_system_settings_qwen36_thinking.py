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

    def test_task_override_does_not_leak_into_chat_or_global_cache(self):
        task = "document_distillation_extract"
        raw = {"mode": "disabled", "task_modes": {task: "enabled"}}
        with patch.object(svc, "_read_setting", return_value=raw):
            for name, expected in [(task, "enabled"), (None, "disabled"),
                                   ("default_agent_turn_v1", "disabled"), (task, "enabled")]:
                with self.subTest(task=name):
                    mode, source = svc.get_effective_qwen36_thinking_mode(object(), task_name=name)
                    self.assertEqual(mode, expected)
                    self.assertEqual(source, "system_settings_task" if name == task else "system_settings")

    def test_task_provider_default_is_an_explicit_override(self):
        with patch.object(svc, "_read_setting", return_value={
            "mode": "enabled", "task_modes": {"extract_patient_facts": "provider_default"},
        }):
            self.assertEqual(svc.get_effective_qwen36_thinking_mode(
                object(), task_name="extract_patient_facts",
            ), ("provider_default", "system_settings_task"))

    def test_updating_task_preserves_global_and_other_overrides_and_clears_cache(self):
        raw = {"mode": "disabled", "task_modes": {"extract_patient_facts": "enabled"}}
        def write(_conn, _key, value, **_kwargs):
            raw.clear()
            raw.update(value)
        with patch.object(svc, "_read_setting", side_effect=lambda *_: dict(raw)), patch.object(
            svc, "fetch_one", return_value={"task_name": "document_distillation_extract"},
        ), patch.object(svc, "_write_setting", side_effect=write):
            conn = object()
            self.assertEqual(svc.get_effective_qwen36_thinking_mode(
                conn, task_name="document_distillation_extract",
            )[0], "disabled")
            svc.set_qwen36_thinking_mode(conn, mode="enabled", updated_by="test",
                                        task_name="document_distillation_extract")
            self.assertEqual(raw, {"mode": "disabled", "task_modes": {
                "extract_patient_facts": "enabled", "document_distillation_extract": "enabled",
            }})
            self.assertEqual(svc.get_effective_qwen36_thinking_mode(
                conn, task_name="document_distillation_extract",
            )[0], "enabled")
            svc.set_qwen36_thinking_mode(conn, mode="provider_default", updated_by="test")
            self.assertEqual(raw["task_modes"]["extract_patient_facts"], "enabled")
            self.assertEqual(raw["mode"], "provider_default")

    def test_unknown_task_cannot_create_an_ineffective_override(self):
        with patch.object(svc, "fetch_one", return_value=None), patch.object(svc, "_write_setting") as write:
            with self.assertRaisesRegex(ValueError, "Unknown chat task route"):
                svc.set_qwen36_thinking_mode(object(), mode="enabled", task_name="typo", updated_by="test")
            write.assert_not_called()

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
