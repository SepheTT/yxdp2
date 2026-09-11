"""Regression test: external-facade worker must remain wired through deployment.

Background: 2026-05-18 chart_qc_0516 external run stuck at status='accepted'
because compose / build / deploy / healthcheck / docs all forgot to include the
`external-worker` service. This test guards against the same omission
happening again.
"""
from __future__ import annotations

import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def _read(path: str) -> str:
    return (REPO_ROOT / path).read_text(encoding="utf-8")


class ExternalWorkerDeploymentWiringTests(unittest.TestCase):
    def test_dev_compose_defines_external_worker_service(self) -> None:
        compose = _read("docker-compose.yml")
        self.assertIn("external-worker:", compose)
        self.assertIn('"python", "-m", "app.external.worker"', compose)

    def test_prod_compose_defines_external_worker_service(self) -> None:
        compose = _read("docker-compose.prod.yml")
        self.assertIn("external-worker:", compose)
        self.assertIn("medai-external-worker:${IMAGE_TAG:-latest}", compose)
        self.assertIn('"python", "-m", "app.external.worker"', compose)

    def test_build_script_retags_external_worker_from_shared_backend_runtime(self) -> None:
        build = _read("scripts/build.sh")
        self.assertIn('docker tag "medai-backend:$tag" "medai-external-worker:$tag"', build)
        self.assertIn("medai-external-worker medai-scheduled-worker", build)
        self.assertIn('"medai-external-worker": "medai-backend"', build)

    def test_deploy_script_includes_external_worker_in_all_service_lists(self) -> None:
        deploy = _read("scripts/deploy.sh")
        # runtime / application_layer / expected_services arrays
        self.assertIn("services=(frontend worker document-distillation-worker kb-worker external-worker)", deploy)
        self.assertIn(
            "services=(ocr-adapter backend frontend worker document-distillation-worker kb-worker external-worker nginx)", deploy
        )
        self.assertIn(
            "services=(postgres redis qdrant ocr-adapter backend frontend worker document-distillation-worker kb-worker external-worker nginx)",
            deploy,
        )
        # image_ref_for_service mapping
        self.assertIn(
            "external-worker) printf 'medai-external-worker:%s\\n' \"$tag\" ;;", deploy
        )
        # assert_service_ready treats it as running/healthy
        self.assertIn(
            "frontend|worker|document-distillation-worker|kb-worker|external-worker|scheduler|scheduled-worker",
            deploy,
        )
        # status dump includes it
        self.assertIn(
            "worker document-distillation-worker kb-worker external-worker scheduler scheduled-worker", deploy
        )

    def test_healthcheck_script_expects_external_worker(self) -> None:
        healthcheck = _read("scripts/healthcheck.sh")
        self.assertIn(
            "services=(postgres redis qdrant ocr-adapter backend frontend worker document-distillation-worker kb-worker external-worker nginx)",
            healthcheck,
        )

    def test_post_deploy_check_expects_external_worker_and_fails_on_stuck_accepted(self) -> None:
        post_deploy = _read("scripts/post-deploy-check.sh")
        self.assertIn(
            "services=(postgres redis qdrant ocr-adapter backend frontend worker document-distillation-worker kb-worker external-worker nginx)",
            post_deploy,
        )
        self.assertIn(
            "frontend|worker|document-distillation-worker|kb-worker|external-worker|scheduler|scheduled-worker",
            post_deploy,
        )
        self.assertIn("check_external_runs_not_stuck_accepted", post_deploy)
        self.assertIn(
            "WHERE status = 'accepted'\n          AND created_at < now() - interval '10 minutes'",
            post_deploy,
        )

    def test_smoke_test_expects_external_worker(self) -> None:
        smoke = _read("scripts/smoke-test.sh")
        self.assertIn(
            "services=(postgres redis qdrant ocr-adapter backend frontend worker document-distillation-worker kb-worker external-worker nginx)",
            smoke,
        )

    def test_deployment_doc_lists_external_worker(self) -> None:
        doc = _read("docs/DEPLOYMENT.md")
        # Count includes OCR, Agent Runtime and document-distillation worker.
        self.assertIn("共 17 个 service", doc)
        # service table row + runbook section
        self.assertIn("`external-worker`", doc)
        self.assertIn("medai-external-worker:${IMAGE_TAG}", doc)
        self.assertIn("外部 API 调用一直停留 `status=accepted`", doc)
        self.assertIn(
            "running' AND internal_run_ref_json IS NULL", doc,
            "DEPLOYMENT.md runbook must call out orphan running rows from "
            "interrupted claim, otherwise users only see stuck=accepted symptom.",
        )

    def test_external_worker_entry_point_module_exists(self) -> None:
        worker_module = REPO_ROOT / "backend/app/external/worker.py"
        self.assertTrue(worker_module.exists(), worker_module)
        source = worker_module.read_text(encoding="utf-8")
        self.assertIn("def run_forever()", source)
        self.assertIn('if __name__ == "__main__":', source)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
