from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.api.v1 import document_distillation as api
from app.schemas.auth import CurrentUser
from app.services import document_distillation_operator as operator_service
from app.services import document_distillation_workbench as workbench_service


def _admin_user() -> CurrentUser:
    return CurrentUser(
        user_id="admin-test",
        role="admin",
        display_name="Admin",
        auth_method="test",
        access_profile="standard",
        is_clinical_reviewer=True,
    )


def _unauthorized_user() -> CurrentUser:
    raise HTTPException(status_code=401, detail="unauthorized")


def _client(user_factory=_admin_user) -> TestClient:
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = user_factory
    return TestClient(app, raise_server_exceptions=False)


class DocumentDistillationApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.old_repo_root = api.ROOT
        self.old_root = api.WORKBENCH_ROOT
        self.old_operator_root = operator_service.ROOT
        self.old_workbench_root = workbench_service.ROOT
        api.ROOT = Path(self.tmp.name)
        api.WORKBENCH_ROOT = api.ROOT / "storage" / "document-distillation-workbench"
        operator_service.ROOT = api.ROOT
        workbench_service.ROOT = api.ROOT

    def tearDown(self) -> None:
        api.ROOT = self.old_repo_root
        api.WORKBENCH_ROOT = self.old_root
        operator_service.ROOT = self.old_operator_root
        workbench_service.ROOT = self.old_workbench_root
        self.tmp.cleanup()

    def test_unauthorized_request_rejected_before_run_id_resolution(self) -> None:
        client = _client(_unauthorized_user)
        response = client.get("/api/v1/document-distillation/runs/bad..id/status")
        self.assertEqual(response.status_code, 401)
        self.assertFalse(api.WORKBENCH_ROOT.exists())

    def test_invalid_run_ids_are_rejected(self) -> None:
        client = _client()
        for run_id in ["bad..id", "bad$id"]:
            response = client.get(f"/api/v1/document-distillation/runs/{run_id}/status")
            self.assertEqual(response.status_code, 400, run_id)
            payload = response.json()
            self.assertEqual(payload["detail"]["code"], "invalid_run_id")

        with self.assertRaises(HTTPException) as dotdot_exc:
            api._resolve_run_dir("..")  # noqa: SLF001 - security boundary unit test
        self.assertEqual(dotdot_exc.exception.status_code, 400)

        with self.assertRaises(HTTPException) as dot_exc:
            api._resolve_run_dir(".")  # noqa: SLF001 - security boundary unit test
        self.assertEqual(dot_exc.exception.status_code, 400)

        with self.assertRaises(HTTPException) as abs_exc:
            api._resolve_run_dir("/tmp/outside")  # noqa: SLF001 - security boundary unit test
        self.assertEqual(abs_exc.exception.status_code, 400)

        with self.assertRaises(HTTPException) as slash_exc:
            api._resolve_run_dir("nested/path")  # noqa: SLF001 - security boundary unit test
        self.assertEqual(slash_exc.exception.status_code, 400)

    def test_symlink_escape_is_rejected(self) -> None:
        root = api.WORKBENCH_ROOT
        root.mkdir(parents=True)
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        (root / "escape").symlink_to(outside, target_is_directory=True)

        with self.assertRaises(HTTPException) as ctx:
            api._resolve_run_dir("escape")  # noqa: SLF001 - security boundary unit test
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertEqual(ctx.exception.detail["code"], "run_path_forbidden")

    def test_prepare_materializes_manifest_packet_and_prompt_under_safe_root(self) -> None:
        client = _client()
        response = client.post(
            "/api/v1/document-distillation/runs/sample-guideline/prepare",
            json={
                "source_manifest": {
                    "source_id": "sample-guideline",
                    "source_doc_type": "guideline",
                    "source_title": "Sample Guideline",
                    "source_authority": "sample-guideline",
                },
                "source_packet_text": "- source_title: Sample Guideline\n\n## Section\n- paragraph_id: p1\n- locator: p1\n- page: 1\n- verbatim_from_pdf_except_whitespace_normalization: true\n\nA source sentence.",
                "prompt_text": "Extract evidence-grounded knowledge items.",
                "model_profile": {"distillation_model": {"model_or_agent": "codex-test"}},
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()["data"]
        self.assertEqual(payload["run_id"], "sample-guideline")
        run_dir = api.WORKBENCH_ROOT / "sample-guideline"
        self.assertTrue((run_dir / "source_manifest.json").exists())
        self.assertTrue((run_dir / "source_packet.md").exists())
        self.assertTrue((run_dir / "distillation_prompt.md").exists())
        encoded = response.text
        self.assertNotIn("quote_text", encoded)
        self.assertNotIn("claim_text", encoded)

    def test_prepare_rejects_manifest_paths_outside_workbench_root(self) -> None:
        client = _client()
        response = client.post(
            "/api/v1/document-distillation/runs/bad-manifest/prepare",
            json={
                "source_manifest": {
                    "source_id": "bad-manifest",
                    "source_doc_type": "guideline",
                    "source_packet_path": "/etc/passwd",
                    "prompt_path": "/etc/passwd",
                }
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "run_path_forbidden")

    def test_status_uses_stable_error_codes_without_internal_paths(self) -> None:
        client = _client()
        ghost_path = api.WORKBENCH_ROOT / "broken-manifest" / "ghost.md"
        response = client.post(
            "/api/v1/document-distillation/runs/broken-manifest/prepare",
            json={
                "source_manifest": {
                    "source_id": "broken-manifest",
                    "source_doc_type": "guideline",
                    "source_packet_path": ghost_path.as_posix(),
                    "prompt_path": ghost_path.as_posix(),
                }
            },
        )
        self.assertGreaterEqual(response.status_code, 400)

        status_response = client.get("/api/v1/document-distillation/runs/broken-manifest/status")
        self.assertEqual(status_response.status_code, 200, status_response.text)
        encoded = status_response.text
        self.assertNotIn(self.tmp.name, encoded)
        self.assertNotIn("ghost.md", encoded)
        reasons = status_response.json()["data"]["blocking_reasons"]
        self.assertIn("source_manifest_invalid:file_missing", reasons)

    def test_export_review_pack_requires_collection_id_query(self) -> None:
        client = _client()
        response = client.post("/api/v1/document-distillation/runs/sample/export-db-review-pack", json={})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"]["code"], "collection_id_required")

    def test_apply_review_missing_decision_pack_returns_stable_400(self) -> None:
        client = _client()
        response = client.post("/api/v1/document-distillation/runs/sample/apply-review", json={})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"]["code"], "decision_pack_required")
        self.assertEqual(response.json()["detail"]["message"], "decision_pack_required")

    def test_source_grounding_missing_collection_id_returns_stable_400(self) -> None:
        client = _client()
        response = client.get("/api/v1/document-distillation/runs/sample/source-grounding")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"]["code"], "collection_id_required")

    def test_workbench_storage_root_is_gitignored(self) -> None:
        repo_root = Path(__file__).resolve().parents[3]
        ignore_text = (repo_root / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("storage/document-distillation-workbench/", ignore_text.splitlines())


if __name__ == "__main__":
    unittest.main()
