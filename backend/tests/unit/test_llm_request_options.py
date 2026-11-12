import unittest

from app.llm.request_options import (
    apply_llm_request_options,
    is_qwen36_model,
    is_qwen38_model,
    qwen36_thinking_metadata,
)


class TestQwen36ModelMatch(unittest.TestCase):
    def test_matches_qwen36_27b_case_insensitive(self):
        self.assertTrue(is_qwen36_model("qwen3.6-27b"))
        self.assertTrue(is_qwen36_model("Qwen3.6-27B"))
        self.assertTrue(is_qwen36_model("Qwen/Qwen3.6-27B"))

    def test_matches_qwen36_35b_alias_and_provider_name(self):
        self.assertTrue(is_qwen36_model("qwen3.6-35b"))
        self.assertTrue(is_qwen36_model("QWEN3.6-35B"))
        self.assertTrue(is_qwen36_model("qwen3.6-35b-a3b"))
        self.assertTrue(is_qwen36_model("Qwen3.6-35B-A3B"))
        self.assertTrue(is_qwen36_model("Qwen/Qwen3.6-35B-A3B"))

    def test_matches_qwen36_model_prefix_with_suffix(self):
        for model_name in (
            "Qwen/Qwen3.6-35B-A3B-FP8",
            "Qwen3.6-35B-A3B-NoThinking",
            "Qwen/Qwen3.6-27B-FP8",
            "  provider/QWEN3.6-27B-NoThinking  ",
        ):
            with self.subTest(model_name=model_name):
                self.assertTrue(is_qwen36_model(model_name))

    def test_matches_qwen38_27b_case_insensitive(self):
        self.assertTrue(is_qwen38_model("qwen3.8-27b"))
        self.assertTrue(is_qwen38_model("Qwen3.8-27B"))
        self.assertTrue(is_qwen38_model("Qwen/Qwen3.8-27B"))
        self.assertFalse(is_qwen38_model("Qwen3.8-27B-FP8"))

    def test_does_not_match_other_models(self):
        for model_name in (
            "qwen3.8-27b",
            "Qwen3.8-27B-FP8",
            "qwen3.5-35b-a3b",
            "qwen3.5-27b",
            "qwen3-32b",
            "legacy-model-x",
            "deepseek-v4-flash",
            "",
            None,
        ):
            with self.subTest(model_name=model_name):
                self.assertFalse(is_qwen36_model(model_name))
        self.assertFalse(is_qwen38_model("qwen3.6-27b"))


class TestApplyLlmRequestOptions(unittest.TestCase):
    def test_provider_default_does_not_write_thinking_for_qwen36(self):
        payload = {"model": "qwen3.6-27b", "messages": []}
        apply_llm_request_options(
            payload,
            model_name="qwen3.6-27b",
            qwen36_thinking_mode="provider_default",
            reasoning_split=False,
        )
        self.assertNotIn("enable_thinking", payload)
        self.assertNotIn("chat_template_kwargs", payload)
        self.assertNotIn("extra_body", payload)

    def test_disabled_writes_both_transports_for_qwen36(self):
        payload = {"model": "Qwen3.6-27B", "messages": []}
        apply_llm_request_options(
            payload,
            model_name="Qwen3.6-27B",
            qwen36_thinking_mode="disabled",
            reasoning_split=False,
        )
        self.assertFalse(payload["chat_template_kwargs"]["enable_thinking"])
        self.assertIs(payload["enable_thinking"], False)
        self.assertNotIn("extra_body", payload)

    def test_qwen36_35b_names_and_modes_match_payload_and_metadata(self):
        for model_name in (
            "qwen3.6-35b-a3b",
            "Qwen/Qwen3.6-35B-A3B-FP8",
            "Qwen3.6-35B-A3B-NoThinking",
        ):
            for mode in ("enabled", "disabled", "provider_default"):
                with self.subTest(model_name=model_name, mode=mode):
                    payload = {"model": model_name, "messages": []}
                    apply_llm_request_options(
                        payload,
                        model_name=model_name,
                        qwen36_thinking_mode=mode,
                        reasoning_split=False,
                        legacy_enable_thinking=True,
                    )
                    meta = qwen36_thinking_metadata(
                        model_name=model_name,
                        qwen36_thinking_mode=mode,
                        qwen36_thinking_source="system_settings",
                    )
                    if mode == "provider_default":
                        self.assertNotIn("enable_thinking", payload)
                        self.assertNotIn("chat_template_kwargs", payload)
                        self.assertFalse(meta["qwen36_thinking_injected"])
                        self.assertIsNone(meta["qwen36_thinking_transport"])
                    else:
                        self.assertIs(payload["enable_thinking"], mode == "enabled")
                        self.assertIs(payload["chat_template_kwargs"]["enable_thinking"], mode == "enabled")
                        self.assertTrue(meta["qwen36_thinking_injected"])
                        self.assertEqual(meta["qwen36_thinking_transport"],
                                         "top_level_enable_thinking+chat_template_kwargs")
                    self.assertNotIn("extra_body", payload)

    def test_disabled_writes_top_level_enable_thinking_for_qwen38(self):
        payload = {"model": "qwen3.8-27b", "messages": []}
        apply_llm_request_options(
            payload,
            model_name="qwen3.8-27b",
            qwen36_thinking_mode="disabled",
            reasoning_split=False,
        )
        self.assertFalse(payload["enable_thinking"])
        self.assertNotIn("chat_template_kwargs", payload)

    def test_existing_chat_template_kwargs_sibling_keys_preserved(self):
        payload = {
            "model": "Qwen3.6-27B",
            "messages": [],
            "enable_thinking": True,
            "chat_template_kwargs": {"existing": "keep", "enable_thinking": True},
        }
        apply_llm_request_options(
            payload,
            model_name="Qwen3.6-27B",
            qwen36_thinking_mode="disabled",
            reasoning_split=False,
        )

        self.assertEqual(payload["chat_template_kwargs"]["existing"], "keep")
        self.assertFalse(payload["chat_template_kwargs"]["enable_thinking"])
        self.assertIs(payload["enable_thinking"], False)

    def test_enabled_writes_both_transports_for_qwen36(self):
        payload = {"model": "Qwen/Qwen3.6-27B", "messages": []}
        apply_llm_request_options(
            payload,
            model_name="Qwen/Qwen3.6-27B",
            qwen36_thinking_mode="enabled",
            reasoning_split=False,
        )
        self.assertTrue(payload["chat_template_kwargs"]["enable_thinking"])
        self.assertIs(payload["enable_thinking"], True)
        self.assertNotIn("extra_body", payload)

    def test_reasoning_split_preserves_extra_body_and_writes_chat_template_kwargs(self):
        payload = {"extra_body": {"existing": {"keep": True}}}
        apply_llm_request_options(
            payload,
            model_name="qwen3.6-27b",
            qwen36_thinking_mode="disabled",
            reasoning_split=True,
        )
        self.assertEqual(payload["extra_body"]["existing"], {"keep": True})
        self.assertTrue(payload["extra_body"]["reasoning_split"])
        self.assertFalse(payload["chat_template_kwargs"]["enable_thinking"])
        self.assertIs(payload["enable_thinking"], False)

    def test_non_qwen36_does_not_write_qwen36_disable(self):
        payload = {"model": "legacy-model-x", "messages": []}
        apply_llm_request_options(
            payload,
            model_name="legacy-model-x",
            qwen36_thinking_mode="disabled",
            reasoning_split=False,
        )
        self.assertNotIn("enable_thinking", payload)
        self.assertNotIn("extra_body", payload)

    def test_legacy_enable_thinking_true_is_kept_for_non_qwen36(self):
        payload = {"model": "legacy-model-x", "messages": []}
        apply_llm_request_options(
            payload,
            model_name="legacy-model-x",
            qwen36_thinking_mode="provider_default",
            reasoning_split=False,
            legacy_enable_thinking=True,
        )
        self.assertTrue(payload["enable_thinking"])

    def test_helper_is_idempotent(self):
        payload = {"model": "qwen3.6-27b", "messages": []}
        kwargs = {
            "model_name": "qwen3.6-27b",
            "qwen36_thinking_mode": "disabled",
            "reasoning_split": True,
        }
        apply_llm_request_options(payload, **kwargs)
        once = dict(payload)
        apply_llm_request_options(payload, **kwargs)
        self.assertEqual(payload, once)


if __name__ == "__main__":
    unittest.main()
