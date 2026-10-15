from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from app.api.v1 import chat


class ChatModelCatalogLabelQaTests(unittest.TestCase):
    def test_library_availability_requires_source_qa_access(self):
        for allowed in (False, True):
            for available in (False, True):
                with self.subTest(allowed=allowed, available=available):
                    conn = MagicMock()
                    settings = SimpleNamespace(source_qa_default_enabled=True)
                    catalog = {"models": [], "selection_locked": False, "runtime_kind": "pi_v1"}
                    with patch.object(chat, "get_conn", return_value=conn), \
                         patch.object(chat, "get_settings", return_value=settings), \
                         patch.object(chat, "source_qa_enabled_for_user", return_value=allowed) as access, \
                         patch("app.services.agent_runtime_chat_adapter.model_catalog", return_value=catalog), \
                         patch("app.services.label_qa_source_service.availability", return_value={"available": available}) as package:
                        result = chat.api_list_models(
                            session_id=None, current_user=SimpleNamespace(user_id="synthetic-user"),
                        )
                    self.assertEqual(result["label_library_qa_available"], allowed and available)
                    self.assertEqual(result["source_qa_enabled"], allowed)
                    self.assertEqual(result["source_qa_default_enabled"], allowed)
                    self.assertEqual(result["models"], [])
                    access.assert_called_with(settings, "synthetic-user")
                    if allowed:
                        package.assert_called_once_with()
                    else:
                        package.assert_not_called()

    def test_library_availability_is_independent_of_default_mode(self):
        with patch.object(chat, "get_conn"), \
             patch.object(chat, "get_settings", return_value=SimpleNamespace(source_qa_default_enabled=False)), \
             patch.object(chat, "source_qa_enabled_for_user", return_value=True), \
             patch("app.services.agent_runtime_chat_adapter.model_catalog", return_value={"models": []}), \
             patch("app.services.label_qa_source_service.availability", return_value={"available": True}):
            result = chat.api_list_models(session_id=None, current_user=SimpleNamespace(user_id="synthetic-user"))
        self.assertTrue(result["label_library_qa_available"])
        self.assertFalse(result["source_qa_default_enabled"])


if __name__ == "__main__":
    unittest.main()
