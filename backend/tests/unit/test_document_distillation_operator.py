from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

from app.core.database import fetch_one, get_conn
from app.services import document_distillation_workbench as workbench
from app.services.document_distillation_operator import (
    inspect_distillation_run,
    run_operator_step,
)
from app.services.knowledge_item_service import (
    apply_knowledge_item_review_decisions,
    export_knowledge_item_reviewer_pack,
    import_workbench_run_to_knowledge_staging,
    load_collection_items,
)
from backend.tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema


ROOT = Path(__file__).resolve().parents[3]
OPERATOR_SCRIPT = ROOT / "scripts" / "document_distillation_operator.py"
SERVICE_PATH = ROOT / "backend" / "app" / "services" / "document_distillation_operator.py"
PPI_RUN_DIR = ROOT / "tasks" / "document-distillation-distillation0-real-run-local-only"
ANTI_SEIZURE_RUN_DIR = ROOT / "tasks" / "document-distillation-distillation0-anti-seizure-adr-real-run-local-only"



_fixture_root = None

def setUpModule():
    global _fixture_root, PPI_RUN_DIR, ANTI_SEIZURE_RUN_DIR
    from tests.support.workbench_fixture import build_run
    _fixture_root = tempfile.TemporaryDirectory(prefix="testdebt-workbench-")
    root = Path(_fixture_root.name)
    PPI_RUN_DIR = build_run(root / "ppi", doc_type="expert_consensus")
    ANTI_SEIZURE_RUN_DIR = build_run(root / "guideline", doc_type="guideline")

def tearDownModule():
    if _fixture_root is not None:
        _fixture_root.cleanup()

class DocumentDistillationOperatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        set_up_temp_pg_schema(cls, prefix="test_distillation_operator")

    @classmethod
    def tearDownClass(cls) -> None:
        tear_down_temp_pg_schema(cls)

    def tearDown(self) -> None:
        with get_conn() as conn:
            conn.execute("DELETE FROM knowledge_items")
            conn.execute("DELETE FROM evidence_capsules")
            conn.execute("DELETE FROM knowledge_item_collections")
            conn.commit()

    def test_operator_code_does_not_create_raw_or_review_answers(self) -> None:
        for path in [SERVICE_PATH, OPERATOR_SCRIPT]:
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("raw_model_outputs()", source)
            self.assertNotIn("reviewer_decision_for", source)
            self.assertNotIn("INSERT INTO rule_assets", source)
            self.assertNotIn("INSERT INTO rule_collections", source)

    def test_status_next_action_file_states_are_fail_closed(self) -> None:
        cases = [
            ("missing_raw", _remove_raw, "capture_raw_output"),
            ("missing_receipt", _remove_receipt, "seal_raw_output"),
            ("stale_receipt", _tamper_raw_after_seal, "seal_raw_output"),
            ("missing_reviewer_decisions", _remove_reviewer_decisions, "create_reviewer_decisions"),
            ("go_qualified_false", _force_support_only_hard_finding_violation, "remediate_validation"),
            ("valid_not_imported", lambda _path: None, "import_staging"),
        ]
        for name, mutate, expected_action in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                copied = Path(tmpdir) / "run"
                shutil.copytree(ANTI_SEIZURE_RUN_DIR, copied)
                mutate(copied)

                status = inspect_distillation_run(copied, include_db=False)

                self.assertEqual(status["next_action"], expected_action)
                if name == "go_qualified_false":
                    self.assertFalse(status["go_qualified"])
                    self.assertIn("support_only_hard_finding_violation", status["blocking_reasons"])
                    self.assertNotEqual(status["next_action"], "import_staging")

    def test_status_for_imported_pending_and_reviewed_source_ready_states(self) -> None:
        pending_collection = f"workbench-v3b1d-{uuid.uuid4().hex}"
        with get_conn() as conn:
            import_workbench_run_to_knowledge_staging(conn, ANTI_SEIZURE_RUN_DIR, collection_id=pending_collection)
            pending_status = inspect_distillation_run(ANTI_SEIZURE_RUN_DIR, collection_id=pending_collection, conn=conn)
            conn.commit()

        self.assertTrue(pending_status["collection_exists"])
        self.assertEqual(pending_status["items_by_review_status"], {"pending": 10})
        self.assertEqual(pending_status["next_action"], "export_db_reviewer_pack")

        # A source owns globally stable item ids; approve the same collection.
        approved_collection, _approved_ids = _import_and_approve(approve_count=2, collection_id=pending_collection)
        with get_conn() as conn:
            ready_status = inspect_distillation_run(ANTI_SEIZURE_RUN_DIR, collection_id=approved_collection, conn=conn)
            conn.rollback()

        self.assertTrue(ready_status["source_grounding_ready"])
        self.assertEqual(ready_status["next_action"], "query_source_grounding")

    def test_status_is_read_only(self) -> None:
        collection_id = f"workbench-v3b1d-{uuid.uuid4().hex}"
        with get_conn() as conn:
            import_workbench_run_to_knowledge_staging(conn, ANTI_SEIZURE_RUN_DIR, collection_id=collection_id)
            before_items = fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"]
            before_capsules = fetch_one(conn, "SELECT count(*) AS count FROM evidence_capsules")["count"]
            inspect_distillation_run(ANTI_SEIZURE_RUN_DIR, collection_id=collection_id, conn=conn)
            after_items = fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"]
            after_capsules = fetch_one(conn, "SELECT count(*) AS count FROM evidence_capsules")["count"]
            conn.rollback()

        self.assertEqual(after_items, before_items)
        self.assertEqual(after_capsules, before_capsules)

    def test_import_staging_dry_run_writes_no_rows_and_apply_uses_temp_schema(self) -> None:
        dry_report = run_operator_step("import-staging", ANTI_SEIZURE_RUN_DIR)
        self.assertFalse(dry_report["writes_db"])
        self.assertTrue(dry_report["rolled_back"])
        with get_conn() as conn:
            self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"], 0)

        collection_id = f"workbench-v3b1d-{uuid.uuid4().hex}"
        apply_report = run_operator_step("import-staging", ANTI_SEIZURE_RUN_DIR, collection_id=collection_id, apply=True)
        self.assertTrue(apply_report["committed"])
        self.assertEqual(apply_report["items_by_review_status"], {"pending": 10})
        with get_conn() as conn:
            self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"], 10)

    def test_apply_review_dry_run_writes_no_rows(self) -> None:
        collection_id = f"workbench-v3b1d-{uuid.uuid4().hex}"
        with get_conn() as conn:
            import_workbench_run_to_knowledge_staging(conn, ANTI_SEIZURE_RUN_DIR, collection_id=collection_id)
            pack = export_knowledge_item_reviewer_pack(conn, collection_id)
            items = load_collection_items(conn, collection_id)
            decision = {
                "item_id": items[0]["item_id"],
                "decision": "approved",
                "expected_item_hash": items[0]["item_hash"],
                "expected_source_refs_hash": items[0]["source_refs_hash"],
                "review_note": "operator dry-run test",
            }
            conn.commit()

        report = run_operator_step(
            "apply-review",
            ANTI_SEIZURE_RUN_DIR,
            decision_pack={
                "collection_id": collection_id,
                "source_manifest_id": pack["collection"]["source_manifest_id"],
                "reviewer_user_id": "codex-v3b1d-test",
                "decisions": [decision],
            },
        )

        self.assertFalse(report["writes_db"])
        self.assertEqual(report["would_apply_count"], 1)
        with get_conn() as conn:
            row = fetch_one(conn, "SELECT review_status FROM knowledge_items WHERE item_id = %s", (items[0]["item_id"],))
        self.assertEqual(row["review_status"], "pending")

    def test_query_source_grounding_and_reports_are_redacted(self) -> None:
        collection_id, _approved_ids = _import_and_approve(approve_count=2)

        review_pack = run_operator_step("export-db-review-pack", ANTI_SEIZURE_RUN_DIR, collection_id=collection_id)
        query_report = run_operator_step("query-source-grounding", ANTI_SEIZURE_RUN_DIR, collection_id=collection_id, query="")

        for payload in [review_pack, query_report]:
            encoded = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn("quote_text", encoded)
            self.assertNotIn("quote_excerpt", encoded)
            self.assertNotIn("claim_text", encoded)
            self.assertNotIn("claim_excerpt", encoded)
            self.assertNotIn("review_note", encoded)
            self.assertNotIn("reviewer_note", encoded)
            self.assertNotIn("妊娠期血药浓度监测", encoded)
        self.assertEqual(query_report["hard_findings_emitted"], 0)
        for result in query_report["results"]:
            self.assertEqual(result["max_execution_class"], "support_only")
            self.assertFalse(result["can_emit_hard_finding"])
            for ref in result["source_refs"]:
                self.assertIn("section_hash", ref)
                self.assertNotIn("section", ref)

    def test_cli_status_handles_ppi_and_non_ppi_without_ppi_specific_branch(self) -> None:
        source = OPERATOR_SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("ppi", source.lower())

        for run_dir in [PPI_RUN_DIR, ANTI_SEIZURE_RUN_DIR]:
            with self.subTest(run_dir=run_dir.name):
                result = subprocess.run(
                    [
                        sys.executable,
                        str(OPERATOR_SCRIPT),
                        "status",
                        "--run-dir",
                        str(run_dir),
                    ],
                    cwd=str(ROOT),
                    check=False,
                    text=True,
                    capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                status = json.loads(result.stdout)
                self.assertEqual(status["next_action"], "import_staging")
                self.assertTrue(status["go_qualified"])


def _remove_raw(run_dir: Path) -> None:
    manifest = workbench.load_manifest(run_dir)
    workbench.raw_output_path(run_dir, manifest["source_id"]).unlink()


def _remove_receipt(run_dir: Path) -> None:
    manifest = workbench.load_manifest(run_dir)
    workbench.raw_receipt_path(run_dir, manifest["source_id"]).unlink()


def _tamper_raw_after_seal(run_dir: Path) -> None:
    manifest = workbench.load_manifest(run_dir)
    raw_path = workbench.raw_output_path(run_dir, manifest["source_id"])
    raw_path.write_text(raw_path.read_text(encoding="utf-8") + "\npost-seal tamper\n", encoding="utf-8")


def _remove_reviewer_decisions(run_dir: Path) -> None:
    manifest = workbench.load_manifest(run_dir)
    workbench.reviewer_decisions_path(run_dir, manifest["source_id"]).unlink()


def _force_support_only_hard_finding_violation(run_dir: Path) -> None:
    routes_path = run_dir / "usage_routing_report.json"
    routes = _json(routes_path)
    routes["routes"][0]["hard_finding_allowed"] = True
    routes_path.write_text(json.dumps(routes, ensure_ascii=False, indent=2), encoding="utf-8")


def _import_and_approve(*, approve_count: int, collection_id: str | None = None) -> tuple[str, list[str]]:
    collection_id = collection_id or f"workbench-v3b1d-{uuid.uuid4().hex}"
    with get_conn() as conn:
        import_workbench_run_to_knowledge_staging(conn, ANTI_SEIZURE_RUN_DIR, collection_id=collection_id)
        pack = export_knowledge_item_reviewer_pack(conn, collection_id)
        items = load_collection_items(conn, collection_id)
        accepted_items = [
            item
            for item in items
            if json.loads(item["review_decision_json"]).get("action") == "accept"
        ][:approve_count]
        decisions = [
            {
                "item_id": item["item_id"],
                "decision": "approved",
                "expected_item_hash": item["item_hash"],
                "expected_source_refs_hash": item["source_refs_hash"],
                "review_note": "v3b-1d operator approval test",
            }
            for item in accepted_items
        ]
        report = apply_knowledge_item_review_decisions(
            conn,
            {
                "collection_id": collection_id,
                "source_manifest_id": pack["collection"]["source_manifest_id"],
                "reviewer_user_id": "codex-v3b1d-test",
                "decisions": decisions,
            },
            dry_run=False,
        )
        conn.commit()
    if report["blocked_count"]:
        raise AssertionError(f"unexpected review blocks: {report['blocked']}")
    return collection_id, [item["item_id"] for item in accepted_items]


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
