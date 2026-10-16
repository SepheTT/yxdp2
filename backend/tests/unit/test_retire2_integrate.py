"""Current application entrypoints and retired HTTP surfaces, fully offline."""
from tests.support import test_env  # noqa: F401
import importlib
import unittest
from unittest.mock import patch


class Retire2Entrypoints(unittest.TestCase):
    def test_application_and_worker_entrypoints_import(self):
        for name in ('app.main', 'app.worker', 'app.kb_worker', 'app.scheduled_worker',
                     'app.sandbox_build_worker', 'app.document_distillation_worker', 'app.patient_record_worker'):
            with self.subTest(entry=name):
                self.assertIsNotNone(importlib.import_module(name))

    def test_asgi_configuration_loads_without_lifespan_dependencies(self):
        import uvicorn
        config = uvicorn.Config('app.main:app', lifespan='off')
        config.load()
        self.assertTrue(config.loaded)
        self.assertIsNotNone(config.loaded_app)

    def test_current_routes_remain_and_retired_routes_are_absent(self):
        from app.main import app
        paths = {r.path for r in app.routes}
        # Feature-disabled routes still have live current owners; no lifespan,
        # authentication setup or database access is required to inspect them.
        for name in ('chat', 'general_authoring', 'scheduled_tasks'):
            router = importlib.import_module('app.api.v1.' + name).router
            paths.update('/api/v1' + route.path for route in router.routes)
        for prefix in ('/api/v1/chat', '/api/v1/skills', '/api/v1/skill-runs',
                       '/api/v1/general-authoring', '/api/v1/workflow-v2', '/api/v1/patient-records',
                       '/api/v1/library', '/api/v1/label-library', '/api/v1/scheduled-tasks',
                       '/api/v1/skill-assets/content-releases', '/api/v1/settings', '/api/v1/users'):
            with self.subTest(prefix=prefix):
                self.assertTrue(any(p == prefix or p.startswith(prefix + '/') for p in paths))
        for prefix in ('/api/v1/sandbox', '/api/v1/skill-normalize', '/api/v1/skill-platform',
                       '/api/v1/chart-studio', '/api/v1/reviews', '/api/v1/skill-assets/exports',
                       '/api/v1/skill-assets/imports'):
            with self.subTest(prefix=prefix):
                self.assertFalse(any(p == prefix or p.startswith(prefix + '/') for p in paths))

    def test_release_rejects_old_clinical_family_before_database_access(self):
        from app.services.content_release_service import _normalize_selection
        from app.services.content_release_contract import ContentReleaseError
        with self.assertRaises(ContentReleaseError):
            _normalize_selection({'family': 'clinical_method_bundle', 'skill_id': 's', 'skill_version_id': 'v'})


class RetiredPipeline(unittest.TestCase):
    def test_declarative_pipeline_is_rejected(self):
        from app.skills_runtime.skillmd_parser import parse_skill_md
        with self.assertRaisesRegex(ValueError, 'no longer supported'):
            parse_skill_md('---\nname: retired\npipeline:\n  - step: parse_pdf\n---\nbody')
