import re
import unittest
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[2]
APP_ROOT = BACKEND_ROOT / "app"


def _source(relative_path: str) -> str:
    return (BACKEND_ROOT / relative_path).read_text(encoding="utf-8")


def _router_endpoints(relative_path: str) -> list[tuple[str, str]]:
    source = _source(relative_path)
    pattern = re.compile(r'@router\.(get|post|patch|put|delete)\("([^"]*)"')
    return [(method.upper(), route) for method, route in pattern.findall(source)]


class SkillRunsRoutingDiagnosticTests(unittest.TestCase):
    def test_run_router_mounts_remain_distinct(self):
        main_source = _source("app/main.py")
        legacy_run_source = _source("app/api/v1/skill_run.py")
        unified_runs_source = _source("app/api/v1/skill_runs.py")
        reviews_source = _source("app/api/v1/reviews.py")

        self.assertIn('APIRouter(prefix="/skills", tags=["skill-run"])', legacy_run_source)
        self.assertIn('APIRouter(prefix="/skill-runs", tags=["skill-runs"])', unified_runs_source)
        self.assertIn('APIRouter(prefix="/reviews", tags=["reviews"])', reviews_source)
        self.assertIn("from app.api.v1.skill_runs import router as skill_runs_router", main_source)
        self.assertIn("from app.api.v1.skill_run import router as skill_run_router", main_source)
        self.assertIn("app.include_router(skill_runs_router, prefix=settings.api_prefix)", main_source)
        self.assertIn("app.include_router(skill_run_router, prefix=settings.api_prefix)", main_source)

    def test_unified_skill_runs_endpoint_roster_matches_diagnostic(self):
        expected = [
            ("POST", ""),
            ("GET", "/maintenance-status"),
            ("GET", ""),
            ("GET", "/{run_id}"),
            ("GET", "/{run_id}/events"),
            ("GET", "/{run_id}/progress"),
            ("GET", "/{run_id}/chart-qc-0603/recognition"),
            ("POST", "/{run_id}/cancel"),
            ("GET", "/{run_id}/case-processing/summary"),
            ("GET", "/{run_id}/case-processing/pages"),
            ("GET", "/{run_id}/case-processing/document-sections"),
            ("GET", "/{run_id}/case-processing/structured-facts"),
            ("GET", "/{run_id}/case-processing/evidence"),
            ("GET", "/{run_id}/findings/{finding_id}/evidence-anchor"),
            ("GET", "/{run_id}/case-detail"),
            ("GET", "/{run_id}/case-skill-runs"),
            ("GET", "/{run_id}/evidence-links/{evidence_id}/kb-chunk-preview"),
            ("GET", "/{run_id}/document-sources/{source_kind}/{source_id}/meta"),
            ("GET", "/{run_id}/document-sources/{source_kind}/{source_id}/download"),
            ("GET", "/{run_id}/export"),
            ("POST", "/{run_id}/approve"),
            ("POST", "/{run_id}/retry"),
            ("POST", "/{run_id}/case-skill-runs/{case_skill_run_id}/retry"),
            ("PATCH", "/{run_id}/visibility"),
        ]

        self.assertEqual(expected, _router_endpoints("app/api/v1/skill_runs.py"))

    def test_production_skill_runs_view_consumer_roster_matches_diagnostic(self):
        expected_counts = {
            "api/v1/chat.py": 1,
            "services/audit_service.py": 2,
            "services/general_task_service.py": 1,
            "services/run_artifact_service.py": 1,
            "services/scheduled_task_service.py": 1,
            "services/session_artifact_service.py": 1,
            "services/skill_lifecycle_service.py": 1,
            "services/skill_normalizer/ops_scan.py": 1,
            "services/skill_run_router_service.py": 5,
        }
        actual_counts: dict[str, int] = {}
        for path in APP_ROOT.rglob("*.py"):
            rel = path.relative_to(APP_ROOT).as_posix()
            if rel == "core/database_pg.py":
                continue
            count = len(re.findall(r"\bproduction_skill_runs_view\b", path.read_text(encoding="utf-8")))
            if count:
                actual_counts[rel] = count

        self.assertEqual(expected_counts, actual_counts)

    def test_general_tasks_api_is_indirect_view_consumer(self):
        api_source = _source("app/api/v1/general_tasks.py")
        service_source = _source("app/services/general_task_service.py")

        self.assertNotIn("production_skill_runs_view", api_source)
        self.assertIn("from app.services.general_task_service import create_general_task, get_general_task", api_source)
        self.assertIn("APIRouter(prefix=\"/general-tasks\"", api_source)
        self.assertIn("FROM production_skill_runs_view srv", service_source)

    def test_skill_run_artifacts_source_boundary_is_explicit(self):
        database_source = _source("app/core/database_pg.py")
        run_artifact_source = _source("app/services/run_artifact_service.py")
        session_artifact_source = _source("app/services/session_artifact_service.py")
        external_source = _source("app/services/external_skill_facade_service.py")

        self.assertIn('review_artifact = Table(\n    "review_artifact"', database_source)
        self.assertIn("CREATE TABLE IF NOT EXISTS session_artifacts", database_source)
        self.assertIn("CREATE TABLE IF NOT EXISTS artifact_versions", database_source)
        self.assertIn('external_run_artifacts = Table(\n    "external_run_artifacts"', database_source)
        self.assertIn('Path(settings.storage_root) / "artifacts" / run_id', run_artifact_source)
        self.assertIn('Path(get_settings().storage_root) / "artifacts" / run_id', session_artifact_source)
        self.assertIn("INSERT INTO external_run_artifacts", external_source)
