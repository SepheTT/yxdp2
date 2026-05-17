from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_one, get_conn, init_db, utc_now_iso
from app.services.portable_method_package_contract import build_checksums_manifest, compute_package_hash
from app.services.skill_normalizer.publish_gate import validate_nl_authored_publish, validate_skill_publish


class TestSkillNormalizerPublishGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._orig_llm_mock_mode = os.environ.get("LLM_MOCK_MODE")
        os.environ["LLM_MOCK_MODE"] = "true"
        get_settings.cache_clear()
        init_db()

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._orig_llm_mock_mode is None:
            os.environ.pop("LLM_MOCK_MODE", None)
        else:
            os.environ["LLM_MOCK_MODE"] = cls._orig_llm_mock_mode
        get_settings.cache_clear()

    def _insert_case_and_dryrun(self, conn, *, run_id: str) -> None:
        case_id = str(uuid.uuid4())
        now = utc_now_iso()
        execute(
            conn,
            "INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at) VALUES (%s, %s, %s, %s)",
            (case_id, "case", "P001", now),
        )
        execute(
            conn,
            """
            INSERT INTO review_runs(run_id, case_id, review_types_json, status, created_at, run_purpose)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (run_id, case_id, '["chart_qc_case_review"]', "success", now, "authoring_dryrun"),
        )

    def _insert_assertion_run(
        self,
        conn,
        *,
        skill_id: str,
        version_id: str,
        run_id: str,
        review_type: str = "medication_analysis_case_review",
        include_kb_evidence: bool,
    ) -> None:
        capability_type = (
            "medication_analysis"
            if review_type in {"medication_analysis_case_review", "stroke_medication_review"}
            else "clinical_method"
            if review_type == "followup_plan"
            else "hybrid_method"
            if review_type == "insurance_appeal"
            else "chart_qc"
        )
        finding_type = (
            "followup_item"
            if review_type == "followup_plan"
            else "insurance_appeal_issue"
            if review_type == "insurance_appeal"
            else "medication_issue"
        )
        case_id = str(uuid.uuid4())
        qc_run_id = str(uuid.uuid4())
        finding_id = str(uuid.uuid4())
        now = utc_now_iso()
        execute(
            conn,
            "INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at) VALUES (%s, %s, %s, %s)",
            (case_id, "medication case", "P001", now),
        )
        execute(
            conn,
            """
            INSERT INTO review_runs(
              run_id, case_id, review_types_json, skill_ids_json, selected_skills_json,
              runner_scope, primary_skill_id, status, final_outcome, created_at, run_purpose
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                run_id,
                case_id,
                dumps_json([review_type]),
                dumps_json([skill_id]),
                dumps_json([
                    {
                        "skill_id": skill_id,
                        "skill_version_id": version_id,
                        "version_label": "draft-v1",
                        "capability_type": capability_type,
                        "review_type": review_type,
                        "sequence_no": 0,
                        "attempt_no": 1,
                    }
                ]),
                "case",
                skill_id,
                "success",
                "normal",
                now,
                "authoring_dryrun",
            ),
        )
        execute(
            conn,
            """
            INSERT INTO qc_run(
              qc_run_id, review_run_id, run_type, skill_id, capability_type,
              status, sequence_no, attempt_no, is_active, execution_path
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (qc_run_id, run_id, "full", skill_id, capability_type, "succeeded", 0, 1, True, "v2_declarative"),
        )
        execute(
            conn,
            """
            INSERT INTO findings(
              finding_id, run_id, case_skill_run_id, capability_type,
              finding_type, risk_level, trigger_conditions_json, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                finding_id,
                run_id,
                qc_run_id,
                capability_type,
                finding_type,
                "medium",
                dumps_json({}),
                now,
            ),
        )
        evidence_sources = [("case", "case")]
        if include_kb_evidence:
            evidence_sources.append(("kb", "kb"))
        for source_scope, source_kind in evidence_sources:
            execute(
                conn,
                """
                INSERT INTO evidence_links(
                  evidence_id, finding_id, quote_text, source_scope, source_kind, source_id,
                  anchor_owner_kind, anchor_owner_id, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    str(uuid.uuid4()),
                    finding_id,
                    "证据摘录",
                    source_scope,
                    source_kind,
                    str(uuid.uuid4()),
                    "finding",
                    finding_id,
                    now,
                ),
            )

    def _insert_reasoning_budget_attempts(self, conn, *, run_id: str, attempt_count: int) -> None:
        logical_call_id = str(uuid.uuid4())
        for retry_index in range(attempt_count):
            execute(
                conn,
                """
                INSERT INTO llm_call_audit(
                  audit_call_id, logical_call_id, retry_index, source_kind, source_id, run_id,
                  task_name, capability, provider_id, provider_name, api_base_fingerprint,
                  model_id, model_alias, model_name, config_version, status_code,
                  prompt_tokens, completion_tokens
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    str(uuid.uuid4()),
                    logical_call_id,
                    retry_index,
                    "review_run",
                    run_id,
                    run_id,
                    "run_reasoning_units",
                    "reasoning",
                    "test-provider",
                    "Test Provider",
                    "test-base",
                    "test-model",
                    "test-model",
                    "test-model",
                    1,
                    200,
                    1,
                    0,
                ),
            )

    def _insert_doc(self, conn, *, kb_tier: str = "system", visibility_scope: str = "system") -> str:
        doc_id = str(uuid.uuid4())
        now = utc_now_iso()
        execute(
            conn,
            """
            INSERT INTO kb_documents(
              doc_id, doc_title, doc_type, upload_status, parse_status, index_status,
              created_at, is_searchable, kb_tier, visibility_scope
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE, %s, %s)
            """,
            (doc_id, "doc", "guideline", "done", "success", "done", now, kb_tier, visibility_scope),
        )
        return doc_id

    def _insert_skill_and_version(
        self,
        conn,
        *,
        authoring_source: str = "nl_clinical_method_authoring_v1",
        source_type: str = "guideline_doc",
        applicable_review_type: str = "chart_qc_case_review",
        method_source_doc_id: str | None = None,
        source_doc_ids_json: str | None = None,
        method_version: str = "1.0.0",
        method_compile_hash: str = "abc123",
        last_dryrun_run_id: str = "run-1",
        dryrun_approved: bool = True,
    ) -> tuple[str, str]:
        skill_id = str(uuid.uuid4())
        version_id = str(uuid.uuid4())
        now = utc_now_iso()
        execute(
            conn,
            """
            INSERT INTO skills(
              skill_id, skill_name, skill_code, skill_category, applicable_review_type,
              status, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (skill_id, "nl skill", f"nl_{uuid.uuid4().hex[:8]}", "record", applicable_review_type, "draft", now, now),
        )
        execute(
            conn,
            """
            INSERT INTO skill_versions(
              skill_version_id, skill_id, version_label, authoring_source, source_type,
              method_source_doc_id, source_doc_ids_json, method_version, method_compile_hash,
              last_dryrun_run_id, dryrun_approved_at, runtime_adapter, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                version_id,
                skill_id,
                "draft-v1",
                authoring_source,
                source_type,
                method_source_doc_id,
                source_doc_ids_json,
                method_version,
                method_compile_hash,
                last_dryrun_run_id,
                now if dryrun_approved else None,
                "clinical_case",
                now,
            ),
        )
        return skill_id, version_id

    def _insert_table_batch_skill_and_version(
        self,
        conn,
        *,
        applicable_review_type: str = "ppi_medication_review",
        runtime_adapter: str = "clinical_table_batch",
        product_id: str = "clinical_table_batch_review",
        include_parser: bool = True,
        include_required_columns: bool = True,
        facts_contract_id: str = "ppi_prescription_facts_v1",
        report_template_id: str = "table_batch_report_v1",
        support_status: str | None = None,
        package_id: str | None = None,
        bundle_package_id: str | None = None,
        method_version: str | None = None,
        method_compile_hash: str | None = None,
        compiled_dsl: dict | None = None,
        last_dryrun_run_id: str | None = None,
    ) -> tuple[str, str]:
        skill_id = str(uuid.uuid4())
        version_id = str(uuid.uuid4())
        now = utc_now_iso()
        parser_preset = None
        if include_parser:
            column_mapping = {
                "patient_id": ["住院号"],
                "medications.raw_name": ["药品名称"],
                "medications.dose": ["剂量"],
            }
            if not include_required_columns:
                column_mapping.pop("medications.raw_name")
            parser_preset = {
                "parser_id": "ppi_table_parser_v1",
                "required_columns": ["patient_id", "medications.raw_name"],
                "column_mapping": column_mapping,
            }
        authoring_bundle = {
            "product_id": product_id,
            "review_type": "ppi_medication_review",
            "method_type": "medication_analysis_case_review",
            "domain_variant": "ppi_medication_review",
            "runtime_adapter": runtime_adapter,
            "facts_contract_preset": facts_contract_id,
            "report_template_preset": report_template_id,
            "capability_bundle": {
                "facts_contract_preset": facts_contract_id,
                "report_template_preset": report_template_id,
                "accepts_file_types": ["xlsx", "xls", "csv"],
                "needs_kb_docs": True,
                "needs_rule_assets": True,
                "uses_legacy_rule_reasoner": False,
                "needs_case_pdf": False,
            },
        }
        if support_status is not None:
            authoring_bundle["support_status"] = support_status
        bundle_package_id = package_id if bundle_package_id is None else bundle_package_id
        if bundle_package_id is not None:
            authoring_bundle["package_id"] = bundle_package_id
        if parser_preset is not None:
            authoring_bundle["parser_preset"] = parser_preset
        execute(
            conn,
            """
            INSERT INTO skills(
              skill_id, skill_name, skill_code, skill_category, applicable_review_type,
              capability_type, skill_scope, execution_profile, status, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                skill_id,
                "PPI table batch",
                f"ppi_table_{uuid.uuid4().hex[:8]}",
                "record",
                applicable_review_type,
                "medication_analysis",
                "case",
                "medical_strict",
                "draft",
                now,
                now,
            ),
        )
        execute(
            conn,
            """
            INSERT INTO skill_versions(
              skill_version_id, skill_id, package_id, version_label, authoring_source, runtime_adapter,
              facts_contract_json, report_template_json, authoring_bundle_json,
              launch_contract_json, validation_result, method_version, method_compile_hash,
              compiled_dsl_json, last_dryrun_run_id, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                version_id,
                skill_id,
                package_id,
                "table-batch-v1",
                "manual",
                runtime_adapter,
                dumps_json({"contract_id": facts_contract_id}),
                dumps_json({"template_id": report_template_id}),
                dumps_json(authoring_bundle),
                dumps_json(
                    {
                        "contract_schema_version": "v2",
                        "mode": "job",
                        "entry_label": "开始表格规则筛查",
                        "result_surface": "table_batch_report",
                        "supports_inline_edit": False,
                        "export_formats": ["markdown", "pdf"],
                        "history_mode": "runs",
                        "runner_scope": "case",
                        "requires_upload": True,
                        "accepts_file_types": ["xlsx", "xls", "csv"],
                        "max_files_per_run": 1,
                        "max_file_size_mb": 50,
                        "needs_case_pdf": False,
                        "needs_kb_docs": True,
                        "needs_rule_assets": True,
                        "generates_rule_assets": False,
                        "uses_legacy_rule_reasoner": False,
                    }
                ),
                "pass",
                method_version,
                method_compile_hash,
                dumps_json(compiled_dsl) if compiled_dsl is not None else None,
                last_dryrun_run_id,
                now,
            ),
        )
        return skill_id, version_id

    def _table_batch_package_root(self) -> Path:
        return Path(__file__).resolve().parents[2] / "app" / "chart_platform" / "method_packages" / "ppi_table_batch_v1"

    def _temporary_table_batch_package_dir(self):
        return tempfile.TemporaryDirectory(dir=str(self._table_batch_package_root().parent))

    def _read_package_files(self, root: Path) -> dict[str, bytes]:
        return {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(root.rglob("*"))
            if path.is_file()
        }

    def _write_json_file(self, path: Path, payload: dict) -> None:
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    def _refresh_package_hashes(self, package_root: Path) -> dict:
        files = self._read_package_files(package_root)
        checksums = build_checksums_manifest(files)
        self._write_json_file(package_root / "checksums.json", checksums)
        files = self._read_package_files(package_root)
        manifest = json.loads((package_root / "skill.pkg.json").read_text(encoding="utf-8"))
        manifest["package_hash"] = compute_package_hash(files)
        self._write_json_file(package_root / "skill.pkg.json", manifest)
        return manifest

    def _copy_table_batch_package(self, tmpdir: str, *, approve_signoff: bool = False) -> tuple[Path, dict]:
        package_root = Path(tmpdir) / "ppi_table_batch_v1"
        shutil.copytree(self._table_batch_package_root(), package_root)
        if approve_signoff:
            signoff_path = package_root / "signoff" / "clinical_signoff.json"
            signoff = json.loads(signoff_path.read_text(encoding="utf-8"))
            signoff.update({
                "product_validation_status": "approved",
                "clinical_decision_status": "approved",
                "signed_at": "2026-05-10T00:00:00Z",
                "signed_by": "test-clinical-reviewer",
            })
            self._write_json_file(signoff_path, signoff)
            manifest = self._refresh_package_hashes(package_root)
            return package_root, manifest

        manifest = json.loads((package_root / "skill.pkg.json").read_text(encoding="utf-8"))
        return package_root, manifest

    def _insert_table_batch_package(
        self,
        conn,
        *,
        package_root: Path,
        manifest: dict,
        package_id: str | None = None,
        import_status: str = "staged",
        compatibility_status: str = "compatible",
        bundle_root_path: Path | None = None,
    ) -> str:
        resolved_package_id = package_id or str(manifest.get("package_id") or f"pkg-{uuid.uuid4().hex}")
        now = utc_now_iso()
        checksums_path = package_root / "checksums.json"
        checksums = json.loads(checksums_path.read_text(encoding="utf-8")) if checksums_path.exists() else {}
        execute(
            conn,
            """
            INSERT INTO skill_packages(
              package_id, owner_user_id, source_type, source_ref, source_path, pack_format,
              bundle_root_path, manifest_json, file_manifest_json, compatibility_status,
              compatibility_report_json, import_status, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                resolved_package_id,
                "system",
                "repo_canonical_method_package",
                "clinical_table_batch_review",
                str(package_root),
                "clinical_method_bundle",
                str(bundle_root_path or package_root),
                dumps_json(manifest),
                dumps_json(checksums),
                compatibility_status,
                dumps_json({"portable_package": {"status": compatibility_status}}),
                import_status,
                now,
                now,
            ),
        )
        return resolved_package_id

    def _table_batch_method_source(self, manifest: dict) -> tuple[str, str]:
        source = manifest.get("source_version") if isinstance(manifest, dict) else {}
        return (
            str(source.get("method_version") or ""),
            str(source.get("method_compile_hash") or ""),
        )

    def _table_batch_compiled_dsl(self, package_root: Path) -> dict:
        return json.loads((package_root / "compiled" / "compiled_dsl.json").read_text(encoding="utf-8"))

    def _insert_table_batch_rule_sources(self, conn, *, rule_ids: list[str]) -> None:
        collection_id = str(uuid.uuid4())
        now = utc_now_iso()
        execute(
            conn,
            """
            INSERT INTO rule_collections(
              collection_id, collection_name, capability_type, scope, status, owner_user_id, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                collection_id,
                "PPI table-batch supported gate fixture",
                "medication_analysis",
                "case",
                "published",
                "system",
                now,
                now,
            ),
        )
        for rule_id in rule_ids:
            execute(
                conn,
                """
                INSERT INTO rule_assets(
                  rule_id, collection_id, rule_code, rule_name, capability_type, scope,
                  severity, rule_card_json, status, owner_user_id, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (rule_id) DO UPDATE
                   SET updated_at = EXCLUDED.updated_at
                """,
                (
                    rule_id,
                    collection_id,
                    rule_id,
                    rule_id,
                    "medication_analysis",
                    "case",
                    "medium",
                    dumps_json({"rule_id": rule_id}),
                    "published",
                    "system",
                    now,
                    now,
                ),
            )
            execute(
                conn,
                """
                INSERT INTO rule_asset_sources(
                  source_id, rule_id, source_text, source_trace_json, created_at
                ) VALUES (%s, %s, %s, %s, %s)
                """,
                (
                    str(uuid.uuid4()),
                    rule_id,
                    f"curated source for {rule_id}",
                    dumps_json({"source": "unit-test"}),
                    now,
                ),
            )

    def _table_batch_active_rule_ids(self, compiled_dsl: dict) -> list[str]:
        return sorted(
            str(rule.get("rule_id"))
            for rule in compiled_dsl.get("rules", [])
            if isinstance(rule, dict)
            and rule.get("runtime_enabled") is not False
            and rule.get("emits_finding") is not False
            and isinstance(rule.get("evaluation"), dict)
            and rule.get("rule_id")
        )

    def _insert_table_batch_method_dryrun(
        self,
        conn,
        *,
        run_id: str,
        version_id: str,
        method_compile_hash: str,
        fixture_set_hash: str = "ppi-table-batch-fixture-set",
    ) -> None:
        self._insert_case_and_dryrun(conn, run_id=run_id)
        now = datetime.now(timezone.utc)
        execute(
            conn,
            """
            INSERT INTO method_dryrun_runs(
              run_id, skill_version_id, method_compile_hash, fixture_set_hash,
              llm_seed_support, dryrun_status, approved_at, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                run_id,
                version_id,
                method_compile_hash,
                fixture_set_hash,
                "not_used",
                "approved",
                now,
                now,
                now,
            ),
        )

    def test_clinical_table_batch_publish_gate_allows_valid_v1_assets(self) -> None:
        with get_conn() as conn:
            skill_id, version_id = self._insert_table_batch_skill_and_version(conn)

            validate_skill_publish(
                conn,
                skill_id,
                version_id,
                user_id="admin",
                is_admin=True,
            )

            audit = fetch_one(
                conn,
                """
                SELECT decision, reject_reason
                  FROM publish_attempt_audit
                 WHERE skill_version_id = %s
                 ORDER BY ts DESC
                 LIMIT 1
                """,
                (version_id,),
            )
            self.assertEqual(audit["decision"], "allowed")
            self.assertIsNone(audit["reject_reason"])
            conn.rollback()

    def test_clinical_table_batch_publish_gate_rejects_missing_parser(self) -> None:
        with get_conn() as conn:
            skill_id, version_id = self._insert_table_batch_skill_and_version(conn, include_parser=False)

            with self.assertRaises(ValueError) as ctx:
                validate_skill_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )

            self.assertEqual(str(ctx.exception), "clinical_table_batch_parser_preset_missing")
            conn.rollback()

    def test_clinical_table_batch_publish_gate_rejects_missing_required_columns(self) -> None:
        with get_conn() as conn:
            skill_id, version_id = self._insert_table_batch_skill_and_version(
                conn,
                include_required_columns=False,
            )

            with self.assertRaises(ValueError) as ctx:
                validate_skill_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )

            self.assertEqual(str(ctx.exception), "clinical_table_batch_parser_required_columns_missing")
            conn.rollback()

    def test_clinical_table_batch_publish_gate_rejects_wrong_review_type(self) -> None:
        with get_conn() as conn:
            skill_id, version_id = self._insert_table_batch_skill_and_version(
                conn,
                applicable_review_type="medication_analysis_case_review",
            )

            with self.assertRaises(ValueError) as ctx:
                validate_skill_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )

            self.assertEqual(str(ctx.exception), "clinical_table_batch_review_type_invalid")
            conn.rollback()

    def test_clinical_table_batch_supported_requires_package_id(self) -> None:
        with get_conn() as conn:
            package_root = self._table_batch_package_root()
            manifest = json.loads((package_root / "skill.pkg.json").read_text(encoding="utf-8"))
            method_version, method_compile_hash = self._table_batch_method_source(manifest)
            compiled_dsl = self._table_batch_compiled_dsl(package_root)
            skill_id, version_id = self._insert_table_batch_skill_and_version(
                conn,
                support_status="supported",
                method_version=method_version,
                method_compile_hash=method_compile_hash,
                compiled_dsl=compiled_dsl,
            )

            with self.assertRaises(ValueError) as ctx:
                validate_skill_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )

            self.assertEqual(str(ctx.exception), "clinical_table_batch_supported_package_id_missing")
            conn.rollback()

    def test_clinical_table_batch_supported_status_is_case_insensitive(self) -> None:
        with get_conn() as conn:
            package_root = self._table_batch_package_root()
            manifest = json.loads((package_root / "skill.pkg.json").read_text(encoding="utf-8"))
            method_version, method_compile_hash = self._table_batch_method_source(manifest)
            compiled_dsl = self._table_batch_compiled_dsl(package_root)
            skill_id, version_id = self._insert_table_batch_skill_and_version(
                conn,
                support_status="SUPPORTED",
                method_version=method_version,
                method_compile_hash=method_compile_hash,
                compiled_dsl=compiled_dsl,
            )

            with self.assertRaises(ValueError) as ctx:
                validate_skill_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )

            self.assertEqual(str(ctx.exception), "clinical_table_batch_supported_package_id_missing")
            conn.rollback()

    def test_clinical_table_batch_supported_requires_package_id_column(self) -> None:
        with self._temporary_table_batch_package_dir() as tmpdir:
            package_root, manifest = self._copy_table_batch_package(tmpdir, approve_signoff=True)
            compiled_dsl = self._table_batch_compiled_dsl(package_root)
            method_version, method_compile_hash = self._table_batch_method_source(manifest)
            with get_conn() as conn:
                package_id = self._insert_table_batch_package(conn, package_root=package_root, manifest=manifest)
                skill_id, version_id = self._insert_table_batch_skill_and_version(
                    conn,
                    support_status="supported",
                    package_id=None,
                    bundle_package_id=package_id,
                    method_version=method_version,
                    method_compile_hash=method_compile_hash,
                    compiled_dsl=compiled_dsl,
                )

                with self.assertRaises(ValueError) as ctx:
                    validate_skill_publish(
                        conn,
                        skill_id,
                        version_id,
                        user_id="admin",
                        is_admin=True,
                    )

                self.assertEqual(str(ctx.exception), "clinical_table_batch_supported_package_id_missing")
                conn.rollback()

    def test_clinical_table_batch_supported_requires_method_version_and_compile_hash(self) -> None:
        with self._temporary_table_batch_package_dir() as tmpdir:
            package_root, manifest = self._copy_table_batch_package(tmpdir, approve_signoff=True)
            compiled_dsl = self._table_batch_compiled_dsl(package_root)
            method_version, method_compile_hash = self._table_batch_method_source(manifest)
            with get_conn() as conn:
                package_id = self._insert_table_batch_package(conn, package_root=package_root, manifest=manifest)
                skill_id, version_id = self._insert_table_batch_skill_and_version(
                    conn,
                    support_status="supported",
                    package_id=package_id,
                    method_version=None,
                    method_compile_hash=method_compile_hash,
                    compiled_dsl=compiled_dsl,
                )

                with self.assertRaises(ValueError) as ctx:
                    validate_skill_publish(
                        conn,
                        skill_id,
                        version_id,
                        user_id="admin",
                        is_admin=True,
                    )
                self.assertEqual(str(ctx.exception), "clinical_table_batch_supported_method_version_missing")

                skill_id_2, version_id_2 = self._insert_table_batch_skill_and_version(
                    conn,
                    support_status="supported",
                    package_id=package_id,
                    method_version=method_version,
                    method_compile_hash=None,
                    compiled_dsl=compiled_dsl,
                )

                with self.assertRaises(ValueError) as ctx:
                    validate_skill_publish(
                        conn,
                        skill_id_2,
                        version_id_2,
                        user_id="admin",
                        is_admin=True,
                    )
                self.assertEqual(str(ctx.exception), "clinical_table_batch_supported_method_compile_hash_missing")
                conn.rollback()

    def test_clinical_table_batch_supported_requires_package_manifest_hash(self) -> None:
        with self._temporary_table_batch_package_dir() as tmpdir:
            package_root, manifest = self._copy_table_batch_package(tmpdir, approve_signoff=True)
            compiled_dsl = self._table_batch_compiled_dsl(package_root)
            method_version, method_compile_hash = self._table_batch_method_source(manifest)
            bad_manifest = dict(manifest)
            bad_manifest.pop("package_hash", None)
            with get_conn() as conn:
                package_id = self._insert_table_batch_package(conn, package_root=package_root, manifest=bad_manifest)
                skill_id, version_id = self._insert_table_batch_skill_and_version(
                    conn,
                    support_status="supported",
                    package_id=package_id,
                    method_version=method_version,
                    method_compile_hash=method_compile_hash,
                    compiled_dsl=compiled_dsl,
                )

                with self.assertRaises(ValueError) as ctx:
                    validate_skill_publish(
                        conn,
                        skill_id,
                        version_id,
                        user_id="admin",
                        is_admin=True,
                    )

                self.assertEqual(str(ctx.exception), "clinical_table_batch_supported_package_hash_missing")
                conn.rollback()

    def test_clinical_table_batch_supported_rejects_unavailable_package(self) -> None:
        cases = (
            {"import_status": "failed", "compatibility_status": "compatible"},
            {"import_status": "staged", "compatibility_status": "warn"},
        )
        for case in cases:
            with self.subTest(**case), self._temporary_table_batch_package_dir() as tmpdir:
                package_root, manifest = self._copy_table_batch_package(tmpdir, approve_signoff=True)
                compiled_dsl = self._table_batch_compiled_dsl(package_root)
                method_version, method_compile_hash = self._table_batch_method_source(manifest)
                with get_conn() as conn:
                    package_id = self._insert_table_batch_package(
                        conn,
                        package_root=package_root,
                        manifest=manifest,
                        import_status=case["import_status"],
                        compatibility_status=case["compatibility_status"],
                    )
                    skill_id, version_id = self._insert_table_batch_skill_and_version(
                        conn,
                        support_status="supported",
                        package_id=package_id,
                        method_version=method_version,
                        method_compile_hash=method_compile_hash,
                        compiled_dsl=compiled_dsl,
                    )

                    with self.assertRaises(ValueError) as ctx:
                        validate_skill_publish(
                            conn,
                            skill_id,
                            version_id,
                            user_id="admin",
                            is_admin=True,
                        )

                    self.assertEqual(str(ctx.exception), "clinical_table_batch_supported_package_unavailable")
                    conn.rollback()

    def test_clinical_table_batch_supported_rejects_missing_package_bundle(self) -> None:
        with self._temporary_table_batch_package_dir() as tmpdir:
            package_root, manifest = self._copy_table_batch_package(tmpdir, approve_signoff=True)
            compiled_dsl = self._table_batch_compiled_dsl(package_root)
            method_version, method_compile_hash = self._table_batch_method_source(manifest)
            missing_root = self._table_batch_package_root().parent / f"missing-{uuid.uuid4().hex}"
            with get_conn() as conn:
                package_id = self._insert_table_batch_package(
                    conn,
                    package_root=package_root,
                    manifest=manifest,
                    bundle_root_path=missing_root,
                )
                skill_id, version_id = self._insert_table_batch_skill_and_version(
                    conn,
                    support_status="supported",
                    package_id=package_id,
                    method_version=method_version,
                    method_compile_hash=method_compile_hash,
                    compiled_dsl=compiled_dsl,
                )

                with self.assertRaises(ValueError) as ctx:
                    validate_skill_publish(
                        conn,
                        skill_id,
                        version_id,
                        user_id="admin",
                        is_admin=True,
                    )

                self.assertEqual(str(ctx.exception), "clinical_table_batch_supported_package_bundle_missing")
                conn.rollback()

    def test_clinical_table_batch_supported_rejects_package_outside_app_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            package_root, manifest = self._copy_table_batch_package(tmpdir, approve_signoff=True)
            compiled_dsl = self._table_batch_compiled_dsl(package_root)
            method_version, method_compile_hash = self._table_batch_method_source(manifest)
            with get_conn() as conn:
                package_id = self._insert_table_batch_package(conn, package_root=package_root, manifest=manifest)
                skill_id, version_id = self._insert_table_batch_skill_and_version(
                    conn,
                    support_status="supported",
                    package_id=package_id,
                    method_version=method_version,
                    method_compile_hash=method_compile_hash,
                    compiled_dsl=compiled_dsl,
                )

                with self.assertRaises(ValueError) as ctx:
                    validate_skill_publish(
                        conn,
                        skill_id,
                        version_id,
                        user_id="admin",
                        is_admin=True,
                    )

                self.assertEqual(str(ctx.exception), "clinical_table_batch_supported_package_outside_app_root")
                conn.rollback()

    def test_clinical_table_batch_supported_rejects_package_hash_mismatch(self) -> None:
        with self._temporary_table_batch_package_dir() as tmpdir:
            package_root, manifest = self._copy_table_batch_package(tmpdir, approve_signoff=True)
            compiled_dsl = self._table_batch_compiled_dsl(package_root)
            method_version, method_compile_hash = self._table_batch_method_source(manifest)
            bad_manifest = dict(manifest)
            bad_manifest["package_hash"] = "sha256:" + ("0" * 64)
            with get_conn() as conn:
                package_id = self._insert_table_batch_package(conn, package_root=package_root, manifest=bad_manifest)
                skill_id, version_id = self._insert_table_batch_skill_and_version(
                    conn,
                    support_status="supported",
                    package_id=package_id,
                    method_version=method_version,
                    method_compile_hash=method_compile_hash,
                    compiled_dsl=compiled_dsl,
                )

                with self.assertRaises(ValueError) as ctx:
                    validate_skill_publish(
                        conn,
                        skill_id,
                        version_id,
                        user_id="admin",
                        is_admin=True,
                    )

                self.assertEqual(str(ctx.exception), "clinical_table_batch_supported_package_hash_mismatch")
                conn.rollback()

    def test_clinical_table_batch_supported_requires_signoff(self) -> None:
        with self._temporary_table_batch_package_dir() as tmpdir:
            package_root, manifest = self._copy_table_batch_package(tmpdir, approve_signoff=False)
            compiled_dsl = self._table_batch_compiled_dsl(package_root)
            method_version, method_compile_hash = self._table_batch_method_source(manifest)
            with get_conn() as conn:
                package_id = self._insert_table_batch_package(conn, package_root=package_root, manifest=manifest)
                skill_id, version_id = self._insert_table_batch_skill_and_version(
                    conn,
                    support_status="supported",
                    package_id=package_id,
                    method_version=method_version,
                    method_compile_hash=method_compile_hash,
                    compiled_dsl=compiled_dsl,
                )

                with self.assertRaises(ValueError) as ctx:
                    validate_skill_publish(
                        conn,
                        skill_id,
                        version_id,
                        user_id="admin",
                        is_admin=True,
                    )

                self.assertEqual(str(ctx.exception), "clinical_table_batch_supported_product_signoff_required")
                conn.rollback()

    def test_clinical_table_batch_supported_requires_clinical_signoff(self) -> None:
        with self._temporary_table_batch_package_dir() as tmpdir:
            package_root, manifest = self._copy_table_batch_package(tmpdir, approve_signoff=True)
            signoff_path = package_root / "signoff" / "clinical_signoff.json"
            signoff = json.loads(signoff_path.read_text(encoding="utf-8"))
            signoff["clinical_decision_status"] = "pending"
            self._write_json_file(signoff_path, signoff)
            manifest = self._refresh_package_hashes(package_root)
            compiled_dsl = self._table_batch_compiled_dsl(package_root)
            method_version, method_compile_hash = self._table_batch_method_source(manifest)
            with get_conn() as conn:
                package_id = self._insert_table_batch_package(conn, package_root=package_root, manifest=manifest)
                skill_id, version_id = self._insert_table_batch_skill_and_version(
                    conn,
                    support_status="supported",
                    package_id=package_id,
                    method_version=method_version,
                    method_compile_hash=method_compile_hash,
                    compiled_dsl=compiled_dsl,
                )

                with self.assertRaises(ValueError) as ctx:
                    validate_skill_publish(
                        conn,
                        skill_id,
                        version_id,
                        user_id="admin",
                        is_admin=True,
                    )

                self.assertEqual(str(ctx.exception), "clinical_table_batch_supported_clinical_signoff_required")
                conn.rollback()

    def test_clinical_table_batch_supported_requires_kb_source_mapping(self) -> None:
        with self._temporary_table_batch_package_dir() as tmpdir:
            package_root, manifest = self._copy_table_batch_package(tmpdir, approve_signoff=True)
            compiled_dsl = self._table_batch_compiled_dsl(package_root)
            compiled_dsl = {
                **compiled_dsl,
                "rules": [
                    {
                        **compiled_dsl["rules"][0],
                        "rule_id": f"unmapped-rule-{uuid.uuid4().hex}",
                        "runtime_enabled": True,
                        "emits_finding": True,
                    }
                ],
            }
            method_version, method_compile_hash = self._table_batch_method_source(manifest)
            with get_conn() as conn:
                package_id = self._insert_table_batch_package(conn, package_root=package_root, manifest=manifest)
                skill_id, version_id = self._insert_table_batch_skill_and_version(
                    conn,
                    support_status="supported",
                    package_id=package_id,
                    method_version=method_version,
                    method_compile_hash=method_compile_hash,
                    compiled_dsl=compiled_dsl,
                )

                with self.assertRaises(ValueError) as ctx:
                    validate_skill_publish(
                        conn,
                        skill_id,
                        version_id,
                        user_id="admin",
                        is_admin=True,
                    )

                self.assertEqual(str(ctx.exception), "clinical_table_batch_supported_kb_source_mapping_missing")
                conn.rollback()

    def test_clinical_table_batch_supported_counts_engine_active_rule_truthiness(self) -> None:
        with self._temporary_table_batch_package_dir() as tmpdir:
            package_root, manifest = self._copy_table_batch_package(tmpdir, approve_signoff=True)
            compiled_dsl = self._table_batch_compiled_dsl(package_root)
            compiled_dsl = {
                **compiled_dsl,
                "rules": [
                    {
                        **compiled_dsl["rules"][0],
                        "rule_id": f"truthy-active-rule-{uuid.uuid4().hex}",
                        "runtime_enabled": 1,
                        "emits_finding": "true",
                    }
                ],
            }
            method_version, method_compile_hash = self._table_batch_method_source(manifest)
            with get_conn() as conn:
                package_id = self._insert_table_batch_package(conn, package_root=package_root, manifest=manifest)
                skill_id, version_id = self._insert_table_batch_skill_and_version(
                    conn,
                    support_status="supported",
                    package_id=package_id,
                    method_version=method_version,
                    method_compile_hash=method_compile_hash,
                    compiled_dsl=compiled_dsl,
                )

                with self.assertRaises(ValueError) as ctx:
                    validate_skill_publish(
                        conn,
                        skill_id,
                        version_id,
                        user_id="admin",
                        is_admin=True,
                    )

                self.assertEqual(str(ctx.exception), "clinical_table_batch_supported_kb_source_mapping_missing")
                conn.rollback()

    def test_clinical_table_batch_supported_requires_fixture_approval(self) -> None:
        with self._temporary_table_batch_package_dir() as tmpdir:
            package_root, manifest = self._copy_table_batch_package(tmpdir, approve_signoff=True)
            compiled_dsl = self._table_batch_compiled_dsl(package_root)
            method_version, method_compile_hash = self._table_batch_method_source(manifest)
            rule_ids = self._table_batch_active_rule_ids(compiled_dsl)
            with get_conn() as conn:
                package_id = self._insert_table_batch_package(conn, package_root=package_root, manifest=manifest)
                self._insert_table_batch_rule_sources(conn, rule_ids=rule_ids)
                skill_id, version_id = self._insert_table_batch_skill_and_version(
                    conn,
                    support_status="supported",
                    package_id=package_id,
                    method_version=method_version,
                    method_compile_hash=method_compile_hash,
                    compiled_dsl=compiled_dsl,
                )

                with self.assertRaises(ValueError) as ctx:
                    validate_skill_publish(
                        conn,
                        skill_id,
                        version_id,
                        user_id="admin",
                        is_admin=True,
                    )

                self.assertEqual(str(ctx.exception), "clinical_table_batch_supported_fixture_approval_missing")
                conn.rollback()

    def test_clinical_table_batch_supported_rejects_fixture_hash_mismatch(self) -> None:
        with self._temporary_table_batch_package_dir() as tmpdir:
            package_root, manifest = self._copy_table_batch_package(tmpdir, approve_signoff=True)
            compiled_dsl = self._table_batch_compiled_dsl(package_root)
            method_version, method_compile_hash = self._table_batch_method_source(manifest)
            rule_ids = self._table_batch_active_rule_ids(compiled_dsl)
            run_id = str(uuid.uuid4())
            with get_conn() as conn:
                package_id = self._insert_table_batch_package(conn, package_root=package_root, manifest=manifest)
                self._insert_table_batch_rule_sources(conn, rule_ids=rule_ids)
                skill_id, version_id = self._insert_table_batch_skill_and_version(
                    conn,
                    support_status="supported",
                    package_id=package_id,
                    method_version=method_version,
                    method_compile_hash=method_compile_hash,
                    compiled_dsl=compiled_dsl,
                    last_dryrun_run_id=run_id,
                )
                self._insert_table_batch_method_dryrun(
                    conn,
                    run_id=run_id,
                    version_id=version_id,
                    method_compile_hash="sha256:" + ("1" * 64),
                )

                with self.assertRaises(ValueError) as ctx:
                    validate_skill_publish(
                        conn,
                        skill_id,
                        version_id,
                        user_id="admin",
                        is_admin=True,
                    )

                self.assertEqual(str(ctx.exception), "clinical_table_batch_supported_fixture_hash_mismatch")
                conn.rollback()

    def test_clinical_table_batch_supported_rejects_empty_fixture_set_hash(self) -> None:
        with self._temporary_table_batch_package_dir() as tmpdir:
            package_root, manifest = self._copy_table_batch_package(tmpdir, approve_signoff=True)
            compiled_dsl = self._table_batch_compiled_dsl(package_root)
            method_version, method_compile_hash = self._table_batch_method_source(manifest)
            rule_ids = self._table_batch_active_rule_ids(compiled_dsl)
            run_id = str(uuid.uuid4())
            with get_conn() as conn:
                package_id = self._insert_table_batch_package(conn, package_root=package_root, manifest=manifest)
                self._insert_table_batch_rule_sources(conn, rule_ids=rule_ids)
                skill_id, version_id = self._insert_table_batch_skill_and_version(
                    conn,
                    support_status="supported",
                    package_id=package_id,
                    method_version=method_version,
                    method_compile_hash=method_compile_hash,
                    compiled_dsl=compiled_dsl,
                    last_dryrun_run_id=run_id,
                )
                self._insert_table_batch_method_dryrun(
                    conn,
                    run_id=run_id,
                    version_id=version_id,
                    method_compile_hash=method_compile_hash,
                    fixture_set_hash="",
                )

                with self.assertRaises(ValueError) as ctx:
                    validate_skill_publish(
                        conn,
                        skill_id,
                        version_id,
                        user_id="admin",
                        is_admin=True,
                    )

                self.assertEqual(str(ctx.exception), "clinical_table_batch_supported_fixture_approval_missing")
                conn.rollback()

    def test_clinical_table_batch_supported_allows_approved_package(self) -> None:
        with self._temporary_table_batch_package_dir() as tmpdir:
            package_root, manifest = self._copy_table_batch_package(tmpdir, approve_signoff=True)
            compiled_dsl = self._table_batch_compiled_dsl(package_root)
            method_version, method_compile_hash = self._table_batch_method_source(manifest)
            rule_ids = self._table_batch_active_rule_ids(compiled_dsl)
            run_id = str(uuid.uuid4())
            with get_conn() as conn:
                package_id = self._insert_table_batch_package(conn, package_root=package_root, manifest=manifest)
                self._insert_table_batch_rule_sources(conn, rule_ids=rule_ids)
                skill_id, version_id = self._insert_table_batch_skill_and_version(
                    conn,
                    support_status="supported",
                    package_id=package_id,
                    method_version=method_version,
                    method_compile_hash=method_compile_hash,
                    compiled_dsl=compiled_dsl,
                    last_dryrun_run_id=run_id,
                )
                self._insert_table_batch_method_dryrun(
                    conn,
                    run_id=run_id,
                    version_id=version_id,
                    method_compile_hash=method_compile_hash,
                )

                validate_skill_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )

                audit = fetch_one(
                    conn,
                    """
                    SELECT decision, reject_reason
                      FROM publish_attempt_audit
                     WHERE skill_version_id = %s
                     ORDER BY ts DESC
                     LIMIT 1
                    """,
                    (version_id,),
                )
                self.assertEqual(audit["decision"], "allowed")
                self.assertIsNone(audit["reject_reason"])
                conn.rollback()

    def test_guideline_doc_validates_successfully(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            self._insert_case_and_dryrun(conn, run_id=run_id)
            doc_id = self._insert_doc(conn)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                method_source_doc_id=doc_id,
                source_doc_ids_json='["%s"]' % doc_id,
                last_dryrun_run_id=run_id,
            )

            validate_nl_authored_publish(
                conn,
                skill_id,
                version_id,
                user_id="admin",
                is_admin=True,
            )
            conn.rollback()

    def test_chart_qc_publish_gate_ignores_budget_data(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            self._insert_case_and_dryrun(conn, run_id=run_id)
            self._insert_reasoning_budget_attempts(conn, run_id=run_id, attempt_count=31)
            doc_id = self._insert_doc(conn)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                method_source_doc_id=doc_id,
                source_doc_ids_json='["%s"]' % doc_id,
                last_dryrun_run_id=run_id,
            )

            validate_nl_authored_publish(
                conn,
                skill_id,
                version_id,
                user_id="admin",
                is_admin=True,
            )
            conn.rollback()

    def test_manual_chart_qc_publish_requires_legacy_allowlist_even_for_v1(self) -> None:
        with get_conn() as conn:
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                authoring_source="manual",
                method_source_doc_id=None,
                source_doc_ids_json=None,
                dryrun_approved=False,
            )
            execute(
                conn,
                """
                UPDATE skill_versions
                SET facts_contract_json = %s
                WHERE skill_version_id = %s
                """,
                (dumps_json({"contract_id": "chart_qc_inpatient_v1"}), version_id),
            )

            with self.assertRaises(ValueError) as ctx:
                validate_skill_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )

            self.assertEqual(str(ctx.exception), "rejected_chart_qc_manual_requires_legacy_allowlist")
            audit = fetch_one(
                conn,
                """
                SELECT decision, reject_reason
                  FROM publish_attempt_audit
                 WHERE skill_version_id = %s
                 ORDER BY ts DESC
                 LIMIT 1
                """,
                (version_id,),
            )
            self.assertEqual(audit["decision"], "rejected")
            self.assertEqual(audit["reject_reason"], "rejected_chart_qc_manual_requires_legacy_allowlist")
            conn.rollback()

    def test_chart_qc_publish_rejects_invalid_catalog_contract_template_tuple(self) -> None:
        with get_conn() as conn:
            doc_id = self._insert_doc(conn)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                method_source_doc_id=doc_id,
                source_doc_ids_json=dumps_json([doc_id]),
            )
            execute(
                conn,
                """
                UPDATE skill_versions
                   SET facts_contract_id = %s,
                       catalog_id = %s,
                       report_template_id = %s
                 WHERE skill_version_id = %s
                """,
                (
                    "chart_qc_inpatient_v2",
                    "unknown_chart_qc_catalog",
                    "chart_qc_inpatient_v1",
                    version_id,
                ),
            )

            with self.assertRaises(ValueError) as ctx:
                validate_skill_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )

            self.assertEqual(str(ctx.exception), "rejected_compatibility_matrix_violation")
            conn.rollback()

    def test_chart_qc_publish_rejects_catalog_without_clinical_signoff(self) -> None:
        with get_conn() as conn:
            doc_id = self._insert_doc(conn)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                method_source_doc_id=doc_id,
                source_doc_ids_json=dumps_json([doc_id]),
            )
            execute(
                conn,
                """
                UPDATE skill_versions
                   SET facts_contract_id = %s,
                       catalog_id = %s,
                       report_template_id = %s
                 WHERE skill_version_id = %s
                """,
                (
                    "chart_qc_inpatient_v2",
                    "chart_qc_shandong_inpatient_v1",
                    "chart_qc_inpatient_v1",
                    version_id,
                ),
            )

            with self.assertRaises(ValueError) as ctx:
                validate_skill_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )

            self.assertEqual(str(ctx.exception), "rejected_catalog_not_production_ready")
            conn.rollback()

    def test_chart_qc_v2_publish_requires_report_template_hash_binding(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            self._insert_case_and_dryrun(conn, run_id=run_id)
            doc_id = self._insert_doc(conn)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                method_source_doc_id=doc_id,
                source_doc_ids_json=dumps_json([doc_id]),
                last_dryrun_run_id=run_id,
            )
            execute(
                conn,
                """
                UPDATE skill_versions
                   SET facts_contract_id = %s,
                       catalog_id = %s,
                       catalog_version = %s,
                       catalog_hash = %s,
                       report_template_id = NULL,
                       method_compile_hash = %s
                 WHERE skill_version_id = %s
                """,
                (
                    "chart_qc_inpatient_v2",
                    "chart_qc_shandong_inpatient_v1",
                    "1.0.0-draft",
                    "catalog-hash-1",
                    "abc123",
                    version_id,
                ),
            )
            now = datetime.now(timezone.utc)
            execute(
                conn,
                """
                INSERT INTO method_dryrun_runs(
                  run_id, skill_version_id, catalog_id, catalog_version, catalog_hash,
                  facts_contract_id, report_template_id, method_compile_hash, fixture_set_hash,
                  llm_seed_support, dryrun_status, approved_at, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    run_id,
                    version_id,
                    "chart_qc_shandong_inpatient_v1",
                    "1.0.0-draft",
                    "catalog-hash-1",
                    "chart_qc_inpatient_v2",
                    "chart_qc_inpatient_v1",
                    "abc123",
                    "fixture-set-hash",
                    "supported",
                    "approved",
                    now,
                    now,
                    now,
                ),
            )

            with patch(
                "app.services.skill_normalizer.publish_gate.load_catalog_metadata",
                return_value=SimpleNamespace(summary={"production_status": "published", "clinical_signoff": "signed"}),
            ):
                with self.assertRaises(ValueError) as ctx:
                    validate_skill_publish(
                        conn,
                        skill_id,
                        version_id,
                        user_id="admin",
                        is_admin=True,
                    )

            self.assertEqual(str(ctx.exception), "rejected_v2_hash_field_missing")
            conn.rollback()

    def test_clinical_experience_direct_publish_is_forbidden(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            self._insert_case_and_dryrun(conn, run_id=run_id)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                source_type="clinical_experience",
                method_source_doc_id=None,
                source_doc_ids_json=None,
                last_dryrun_run_id=run_id,
            )

            with self.assertRaises(ValueError) as ctx:
                validate_nl_authored_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )
            self.assertIn("clinical_experience_production_forbidden", str(ctx.exception))
            conn.rollback()

    def test_source_doc_access_changed_raises_invariant_violation(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            self._insert_case_and_dryrun(conn, run_id=run_id)
            doc_id = self._insert_doc(conn, kb_tier="personal", visibility_scope="user")
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                method_source_doc_id=doc_id,
                source_doc_ids_json='["%s"]' % doc_id,
                last_dryrun_run_id=run_id,
            )

            with self.assertRaises(ValueError) as ctx:
                validate_nl_authored_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )
            self.assertIn("audit_invariant_violation: source_doc_access_changed", str(ctx.exception))
            conn.rollback()

    def test_non_whitelisted_review_type_is_rejected(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            self._insert_case_and_dryrun(conn, run_id=run_id)
            doc_id = self._insert_doc(conn)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                applicable_review_type="general_task",
                method_source_doc_id=doc_id,
                source_doc_ids_json='["%s"]' % doc_id,
                last_dryrun_run_id=run_id,
            )

            with self.assertRaises(ValueError) as ctx:
                validate_nl_authored_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )
            self.assertIn("applicable_review_type_not_allowed", str(ctx.exception))
            conn.rollback()

    def test_medication_analysis_publish_gate_requires_assertion_success(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            doc_id = self._insert_doc(conn)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                applicable_review_type="medication_analysis_case_review",
                method_source_doc_id=doc_id,
                source_doc_ids_json=dumps_json([doc_id]),
                last_dryrun_run_id=run_id,
            )
            self._insert_assertion_run(
                conn,
                skill_id=skill_id,
                version_id=version_id,
                run_id=run_id,
                include_kb_evidence=False,
            )

            with self.assertRaises(ValueError) as ctx:
                validate_nl_authored_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )

            self.assertIn("method_run_assertion_failed", str(ctx.exception))
            self.assertIn("knowledge_evidence_missing", str(ctx.exception))
            conn.rollback()

    def test_medication_analysis_publish_gate_accepts_passing_assertion(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            doc_id = self._insert_doc(conn)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                applicable_review_type="medication_analysis_case_review",
                method_source_doc_id=doc_id,
                source_doc_ids_json=dumps_json([doc_id]),
                last_dryrun_run_id=run_id,
            )
            self._insert_assertion_run(
                conn,
                skill_id=skill_id,
                version_id=version_id,
                run_id=run_id,
                include_kb_evidence=True,
            )

            validate_nl_authored_publish(
                conn,
                skill_id,
                version_id,
                user_id="admin",
                is_admin=True,
            )
            conn.rollback()

    def test_stroke_medication_review_publish_gate_accepts_required_evidence_assertion(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            doc_id = self._insert_doc(conn)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                applicable_review_type="stroke_medication_review",
                method_source_doc_id=doc_id,
                source_doc_ids_json=dumps_json([doc_id]),
                last_dryrun_run_id=run_id,
            )
            self._insert_assertion_run(
                conn,
                skill_id=skill_id,
                version_id=version_id,
                run_id=run_id,
                review_type="stroke_medication_review",
                include_kb_evidence=True,
            )

            validate_nl_authored_publish(
                conn,
                skill_id,
                version_id,
                user_id="admin",
                is_admin=True,
            )
            conn.rollback()

    def test_stroke_medication_review_publish_gate_rejects_missing_knowledge_evidence(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            doc_id = self._insert_doc(conn)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                applicable_review_type="stroke_medication_review",
                method_source_doc_id=doc_id,
                source_doc_ids_json=dumps_json([doc_id]),
                last_dryrun_run_id=run_id,
            )
            self._insert_assertion_run(
                conn,
                skill_id=skill_id,
                version_id=version_id,
                run_id=run_id,
                review_type="stroke_medication_review",
                include_kb_evidence=False,
            )

            with self.assertRaises(ValueError) as ctx:
                validate_nl_authored_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )

            self.assertIn("method_run_assertion_failed", str(ctx.exception))
            self.assertIn("knowledge_evidence_missing", str(ctx.exception))
            conn.rollback()

    def test_stroke_medication_review_publish_gate_rejects_budget_exceeded(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            doc_id = self._insert_doc(conn)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                applicable_review_type="stroke_medication_review",
                method_source_doc_id=doc_id,
                source_doc_ids_json=dumps_json([doc_id]),
                last_dryrun_run_id=run_id,
            )
            self._insert_assertion_run(
                conn,
                skill_id=skill_id,
                version_id=version_id,
                run_id=run_id,
                review_type="stroke_medication_review",
                include_kb_evidence=True,
            )
            self._insert_reasoning_budget_attempts(conn, run_id=run_id, attempt_count=31)

            with self.assertRaises(ValueError) as ctx:
                validate_nl_authored_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )

            self.assertIn("method_run_assertion_failed", str(ctx.exception))
            self.assertIn("budget_exceeded", str(ctx.exception))
            conn.rollback()

    def test_followup_plan_publish_gate_accepts_patient_evidence_assertion(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            doc_id = self._insert_doc(conn)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                applicable_review_type="followup_plan",
                method_source_doc_id=doc_id,
                source_doc_ids_json=dumps_json([doc_id]),
                last_dryrun_run_id=run_id,
            )
            self._insert_assertion_run(
                conn,
                skill_id=skill_id,
                version_id=version_id,
                run_id=run_id,
                review_type="followup_plan",
                include_kb_evidence=False,
            )

            validate_nl_authored_publish(
                conn,
                skill_id,
                version_id,
                user_id="admin",
                is_admin=True,
            )
            conn.rollback()

    def test_followup_plan_publish_gate_rejects_budget_exceeded(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            doc_id = self._insert_doc(conn)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                applicable_review_type="followup_plan",
                method_source_doc_id=doc_id,
                source_doc_ids_json=dumps_json([doc_id]),
                last_dryrun_run_id=run_id,
            )
            self._insert_assertion_run(
                conn,
                skill_id=skill_id,
                version_id=version_id,
                run_id=run_id,
                review_type="followup_plan",
                include_kb_evidence=False,
            )
            self._insert_reasoning_budget_attempts(conn, run_id=run_id, attempt_count=31)

            with self.assertRaises(ValueError) as ctx:
                validate_nl_authored_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )

            self.assertIn("method_run_assertion_failed", str(ctx.exception))
            self.assertIn("budget_exceeded", str(ctx.exception))
            conn.rollback()

    def test_insurance_appeal_publish_gate_stays_closed_after_dryrun_approval(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            doc_id = self._insert_doc(conn)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                applicable_review_type="insurance_appeal",
                method_source_doc_id=doc_id,
                source_doc_ids_json=dumps_json([doc_id]),
                last_dryrun_run_id=run_id,
            )

            with self.assertRaises(ValueError) as ctx:
                validate_nl_authored_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )

            self.assertIn("method_type_not_publishable", str(ctx.exception))
            conn.rollback()

    def test_medication_analysis_publish_gate_rejects_budget_exceeded(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            doc_id = self._insert_doc(conn)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                applicable_review_type="medication_analysis_case_review",
                method_source_doc_id=doc_id,
                source_doc_ids_json=dumps_json([doc_id]),
                last_dryrun_run_id=run_id,
            )
            self._insert_assertion_run(
                conn,
                skill_id=skill_id,
                version_id=version_id,
                run_id=run_id,
                include_kb_evidence=True,
            )
            self._insert_reasoning_budget_attempts(conn, run_id=run_id, attempt_count=31)

            with self.assertRaises(ValueError) as ctx:
                validate_nl_authored_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )

            self.assertIn("method_run_assertion_failed", str(ctx.exception))
            self.assertIn("budget_exceeded", str(ctx.exception))
            conn.rollback()


if __name__ == "__main__":
    unittest.main()
