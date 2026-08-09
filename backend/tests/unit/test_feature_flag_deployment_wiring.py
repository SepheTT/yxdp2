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
    "FEATURE_AGENT_WORKSPACE_V1": False,
    "FEATURE_EXECUTION_VIEW_V1": False,
    "FEATURE_WORK_CONTEXT_V1": False,
    "FEATURE_DEFAULT_AGENT_CHAT": True,
    "FEATURE_DEFAULT_AGENT_PREFLIGHT": True,
    "FEATURE_DEFAULT_AGENT_KB_GROUNDING_V2": True,
    "FEATURE_GENERAL_WORKFLOW_V2": True,
}

SETTINGS_ATTRIBUTES = {
    "FEATURE_PRODUCT_SHELL_V1": "feature_product_shell_v1",
    "FEATURE_AGENT_CATALOG_V1": "feature_agent_catalog_v1",
    "FEATURE_AGENT_WORKSPACE_V1": "feature_agent_workspace_v1",
    "FEATURE_EXECUTION_VIEW_V1": "feature_execution_view_v1",
    "FEATURE_WORK_CONTEXT_V1": "feature_work_context_v1",
    "FEATURE_DEFAULT_AGENT_CHAT": "feature_default_agent_chat",
    "FEATURE_DEFAULT_AGENT_PREFLIGHT": "feature_default_agent_preflight",
    "FEATURE_DEFAULT_AGENT_KB_GROUNDING_V2": "feature_default_agent_kb_grounding_v2",
    "FEATURE_GENERAL_WORKFLOW_V2": "feature_general_workflow_v2",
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


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
