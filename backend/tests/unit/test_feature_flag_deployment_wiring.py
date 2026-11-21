"""Keep released and reserved capability defaults aligned across deployments."""

from __future__ import annotations

import os
import re
import unittest
from pathlib import Path
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[3]

DEPLOYMENT_FLAG_DEFAULTS = {
    "FEATURE_PRODUCT_SHELL_V1": True,
    "FEATURE_AGENT_CATALOG_V1": True,
    "FEATURE_DEFAULT_AGENT_CHAT": True,
    "FEATURE_GENERAL_WORKFLOW_V2": True,
}

SETTINGS_ATTRIBUTES = {
    "FEATURE_PRODUCT_SHELL_V1": "feature_product_shell_v1",
    "FEATURE_AGENT_CATALOG_V1": "feature_agent_catalog_v1",
    "FEATURE_DEFAULT_AGENT_CHAT": "feature_default_agent_chat",
    "FEATURE_GENERAL_WORKFLOW_V2": "feature_general_workflow_v2",
}

KB_FAST_DEPLOYMENT_DEFAULTS = {
    "KB_FAST_ANSWER_ENABLED": "false",
    "KB_FAST_RERANK_MODE": "on",
    "KB_FAST_MAX_OUTPUT_TOKENS": "2048",
    "KB_FAST_VALIDATED_REPLAY_CACHE_ENABLED": "false",
    "KB_FAST_VALIDATED_REPLAY_CACHE_TTL_SECONDS": "86400",
    "KB_FAST_MODEL_CONFIG_VERSION": "",
}


def _read(path: str) -> str:
    return (REPO_ROOT / path).read_text(encoding="utf-8")


class FeatureFlagDeploymentWiringTests(unittest.TestCase):
    def test_backend_defaults_match_release_status(self) -> None:
        from app.core.config import get_settings

        saved = {
            flag: os.environ.pop(flag)
            for flag in DEPLOYMENT_FLAG_DEFAULTS
            if flag in os.environ
        }
        try:
            with patch("app.core.config._load_env_file"):
                get_settings.cache_clear()
                settings = get_settings()
                for flag, default in DEPLOYMENT_FLAG_DEFAULTS.items():
                    with self.subTest(flag=flag):
                        self.assertEqual(getattr(settings, SETTINGS_ATTRIBUTES[flag]), default)
        finally:
            os.environ.update(saved)
            get_settings.cache_clear()

    def test_prod_compose_forwards_opt_in_flags(self) -> None:
        compose = _read("docker-compose.prod.yml")

        for flag, default in DEPLOYMENT_FLAG_DEFAULTS.items():
            with self.subTest(flag=flag):
                value = str(default).lower()
                self.assertIn(f"  {flag}: ${{{flag}:-{value}}}", compose)

    def test_example_env_files_document_opt_in_flags(self) -> None:
        for path in (".env.example", "backend/.env.example"):
            content = _read(path)
            for flag, default in DEPLOYMENT_FLAG_DEFAULTS.items():
                with self.subTest(path=path, flag=flag):
                    value = str(default).lower()
                    self.assertRegex(content, rf"(?m)^{re.escape(flag)}={value}(?:\s|$)")

    def test_prod_deployment_forwards_and_documents_kb_fast_settings(self) -> None:
        compose = _read("docker-compose.prod.yml")
        template = _read(".env.production.template")

        for name, default in KB_FAST_DEPLOYMENT_DEFAULTS.items():
            with self.subTest(name=name):
                self.assertIn(f"  {name}: ${{{name}:-{default}}}", compose)
                self.assertRegex(template, rf"(?m)^{re.escape(name)}={re.escape(default)}$")

    def test_hospital_template_enables_source_qa_for_all_signed_in_users(self) -> None:
        compose = _read("docker-compose.prod.yml")
        template = _read(".env.production.template")
        for name, value, fallback in (
            ("SOURCE_QA_ENABLED", "true", "false"),
            ("SOURCE_QA_ALLOWED_USER_IDS", "*", ""),
            ("SOURCE_QA_DEFAULT_ENABLED", "true", "true"),
            ("SOURCE_QA_FIELD_IDENTITY_ENABLED", "false", "false"),
        ):
            with self.subTest(name=name):
                self.assertEqual(re.findall(rf"(?m)^{name}=(.*)$", template), [value])
                self.assertIn(f"  {name}: ${{{name}:-{fallback}}}", compose)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
