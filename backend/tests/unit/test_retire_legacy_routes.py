"""Retired endpoints stay absent while shared product routes remain registered."""
from __future__ import annotations

import importlib.util
import unittest


class TestRetiredLegacyRoutes(unittest.TestCase):
    def test_main_does_not_register_retired_routes(self):
        from app.main import app

        paths = {route.path for route in app.routes}
        for path in ("/api/v1/writing/draft", "/api/v1/writing/ai-compose", "/api/v1/skills/packages"):
            self.assertNotIn(path, paths)
        self.assertFalse(any("/eval/" in path or path.endswith("/eval") for path in paths))
        for path in ("/api/v1/features", "/api/v1/sandbox/runs", "/api/v1/skills/packages/{package_id}"):
            self.assertIn(path, paths)

    def test_retired_modules_are_unavailable(self):
        for name in ("app.api.v1.writing", "app.api.v1.skill_eval", "app.services.skill_eval_service"):
            self.assertIsNone(importlib.util.find_spec(name))

    def test_features_do_not_expose_retired_flags(self):
        from app.api.v1.features import AUDITED_FEATURE_FLAG_KEYS

        self.assertNotIn("agent_workspace_v1", AUDITED_FEATURE_FLAG_KEYS)
        self.assertNotIn("work_context_v1", AUDITED_FEATURE_FLAG_KEYS)

    def test_schema_bootstrap_does_not_recreate_retired_tables(self):
        from app.core.database_pg import metadata

        self.assertFalse(any(name.startswith("skill_eval_") for name in metadata.tables))
