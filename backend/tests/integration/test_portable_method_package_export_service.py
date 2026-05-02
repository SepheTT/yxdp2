from __future__ import annotations

import json
import os
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import dumps_json, execute, get_conn, init_db, utc_now_iso
from app.services.portable_method_package_export_service import export_portable_method_package


class TestPortableMethodPackageExportServiceIntegration(unittest.TestCase):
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

    def test_export_reads_kb_document_schema_columns(self) -> None:
        skill_id = str(uuid.uuid4())
        version_id = str(uuid.uuid4())
        doc_id = str(uuid.uuid4())
        now = utc_now_iso()
        with get_conn() as conn:
            execute(
                conn,
                """
                INSERT INTO skills(
                  skill_id, skill_name, skill_code, skill_category, applicable_review_type,
                  skill_scope, capability_type, status, execution_profile, skill_kind,
                  domain_engine, updated_by, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    skill_id,
                    "Portable Export Integration",
                    f"portable_export_{uuid.uuid4().hex[:8]}",
                    "record",
                    "medication_analysis_case_review",
                    "case",
                    "medication_analysis",
                    "draft",
                    "medical_strict",
                    "package",
                    "clinical",
                    "tester",
                    now,
                    now,
                ),
            )
            execute(
                conn,
                """
                INSERT INTO kb_documents(
                  doc_id, doc_title, doc_type, upload_status, parse_status, index_status,
                  created_at, is_searchable, kb_tier, visibility_scope
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE, %s, %s)
                """,
                (doc_id, "真实字段指南", "guideline", "done", "success", "done", now, "system", "shared"),
            )
            execute(
                conn,
                """
                INSERT INTO skill_versions(
                  skill_version_id, skill_id, version_label, clinical_intent, logic_notes,
                  input_schema_json, output_schema_json, skill_config_json,
                  section_schema_json, facts_contract_json, report_template_json,
                  authoring_meta_json, reasoning_schema_json, compiled_dsl_json,
                  runtime_adapter, runtime_mode, execution_protocol, is_published,
                  method_version, method_compile_hash, source_doc_ids_json, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    version_id,
                    skill_id,
                    "v1",
                    "intent",
                    "logic",
                    dumps_json({"skill_scope": "case"}),
                    dumps_json({"result_type": "clinical_review_findings"}),
                    dumps_json({"pipeline": ["extract_patient_facts"]}),
                    dumps_json({"schema_id": "inpatient_cn_base_v1"}),
                    dumps_json({"contract_id": "generic_clinical_facts_contract_v1"}),
                    dumps_json({"template_id": "medication_analysis_v1"}),
                    dumps_json({"source": "integration"}),
                    dumps_json({"reasoning_units": [{"unit_id": "u1"}]}),
                    dumps_json({"source": "compiler"}),
                    "clinical_case",
                    "default",
                    "code_block_v1",
                    1,
                    "portable-v1",
                    "sha256:compile",
                    dumps_json([doc_id]),
                    now,
                ),
            )

            exported = export_portable_method_package(conn, skill_id=skill_id, version_id=version_id)
            kb_deps = json.loads(exported.files["dependencies/kb_dependencies.json"].decode("utf-8"))
            conn.rollback()

        self.assertEqual(kb_deps["dependencies"][0]["doc_title"], "真实字段指南")
        self.assertEqual(kb_deps["dependencies"][0]["source_scope"], "shared")


if __name__ == "__main__":
    unittest.main()
