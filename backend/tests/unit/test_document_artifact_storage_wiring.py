"""Guard the durable path contract for canonical document artifacts.

The parser, structure annotator, projection builder, and parsed-content API
must share one mounted root in production.  Falling back to ``/storage``
creates container-local artifacts that the backend cannot read after a worker
restart.
"""
from __future__ import annotations

import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]


class DocumentArtifactStorageWiringTests(unittest.TestCase):
    def test_prod_compose_pins_all_canonical_artifact_roots_to_shared_storage(self) -> None:
        compose = (REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
        expected = {
            "DOCUMENT_IR_STORAGE_ROOT": "/data/storage/document-ir",
            "DOCUMENT_STRUCTURE_ANNOTATION_STORAGE_ROOT": "/data/storage/document-structure-annotations",
            "DOCUMENT_RETRIEVAL_PROJECTION_STORAGE_ROOT": "/data/storage/document-retrieval-projections",
        }
        for name, default in expected.items():
            with self.subTest(name=name):
                self.assertIn(f"{name}: ${{{name}:-{default}}}", compose)

    def test_all_document_artifact_consumers_inherit_backend_environment(self) -> None:
        compose = (REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
        self.assertIn("x-backend-env: &backend-env", compose)
        for service in ("backend:", "worker:", "kb-worker:"):
            with self.subTest(service=service):
                self.assertIn(service, compose)
        self.assertGreaterEqual(compose.count("<<: *backend-env"), 6)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
