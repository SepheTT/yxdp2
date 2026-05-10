from __future__ import annotations

import sys
import unittest
import os
import json
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi import HTTPException

from app.api.v1.skill_platform import (
    SkillPlatformCreateDraftRequest,
    SkillPlanDryRunRequest,
    create_skill_platform_draft,
    dry_run_skill_platform_plan,
    list_skill_platform_products,
)
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from app.services.bootstrap import PLATFORM_DEMO_SKILL_FILES
from app.services.launch_contract_service import infer_launch_contract
from app.services.skill_normalizer.create_skill_from_plan import create_skill_from_plan
from app.services.skill_normalizer.dry_run_planner import dry_run_skill_plan
from app.services.skill_normalizer.product_intent_resolver import ProductIntentResolution, resolve_product_intent
from app.services.skill_normalizer.product_registry import (
    PlannerHintInvalid,
    PlannerHintRequired,
)
from app.services.skill_normalizer.product_registry_v1 import (
    get_product_entry,
    list_product_entries,
)
from app.services.skill_service import resolve_preferred_entry_shell


class ProductRegistryV1Tests(unittest.TestCase):
    def _table_batch_confirmation_answers(self) -> dict[str, object]:
        return {
            "table_sheet_name": "PPI明细",
            "table_column_mapping": {
                "patient_id": "住院流水号",
                "medications.raw_name": "医嘱项目",
                "medications.dose": "单次用量",
                "medications.frequency": "给药频率",
                "diagnoses": "诊断名称",
            },
        }

    @contextmanager
    def _feature_product_registry(self, value: bool):
        original = os.environ.get("FEATURE_PRODUCT_REGISTRY_V1")
        os.environ["FEATURE_PRODUCT_REGISTRY_V1"] = "true" if value else "false"
        get_settings.cache_clear()
        try:
            yield
        finally:
            if original is None:
                os.environ.pop("FEATURE_PRODUCT_REGISTRY_V1", None)
            else:
                os.environ["FEATURE_PRODUCT_REGISTRY_V1"] = original
            get_settings.cache_clear()

    @contextmanager
    def _feature_product_registry_and_table_batch(self, *, product_registry: bool, table_batch: bool):
        original_registry = os.environ.get("FEATURE_PRODUCT_REGISTRY_V1")
        original_table_batch = os.environ.get("FEATURE_CLINICAL_TABLE_BATCH")
        os.environ["FEATURE_PRODUCT_REGISTRY_V1"] = "true" if product_registry else "false"
        os.environ["FEATURE_CLINICAL_TABLE_BATCH"] = "true" if table_batch else "false"
        get_settings.cache_clear()
        try:
            yield
        finally:
            if original_registry is None:
                os.environ.pop("FEATURE_PRODUCT_REGISTRY_V1", None)
            else:
                os.environ["FEATURE_PRODUCT_REGISTRY_V1"] = original_registry
            if original_table_batch is None:
                os.environ.pop("FEATURE_CLINICAL_TABLE_BATCH", None)
            else:
                os.environ["FEATURE_CLINICAL_TABLE_BATCH"] = original_table_batch
            get_settings.cache_clear()

    @contextmanager
    def _feature_product_registry_and_intent(self, *, product_registry: bool, llm_intent: bool):
        original_registry = os.environ.get("FEATURE_PRODUCT_REGISTRY_V1")
        original_intent = os.environ.get("FEATURE_PRODUCT_REGISTRY_LLM_INTENT")
        os.environ["FEATURE_PRODUCT_REGISTRY_V1"] = "true" if product_registry else "false"
        os.environ["FEATURE_PRODUCT_REGISTRY_LLM_INTENT"] = "true" if llm_intent else "false"
        get_settings.cache_clear()
        try:
            yield
        finally:
            if original_registry is None:
                os.environ.pop("FEATURE_PRODUCT_REGISTRY_V1", None)
            else:
                os.environ["FEATURE_PRODUCT_REGISTRY_V1"] = original_registry
            if original_intent is None:
                os.environ.pop("FEATURE_PRODUCT_REGISTRY_LLM_INTENT", None)
            else:
                os.environ["FEATURE_PRODUCT_REGISTRY_LLM_INTENT"] = original_intent
            get_settings.cache_clear()

    def test_registry_has_nine_three_axis_consistent_entries(self) -> None:
        entries = list_product_entries()

        self.assertEqual(len(entries), 9)
        for entry in entries:
            entry.assert_three_axis_consistent()

    def test_ppi_table_batch_entry_locks_termslock_axes(self) -> None:
        entry = get_product_entry("clinical_table_batch_review")

        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry.review_type, "ppi_medication_review")
        self.assertEqual(entry.method_type, "medication_analysis_case_review")
        self.assertEqual(entry.domain_variant, "ppi_medication_review")
        self.assertEqual(entry.runtime_adapter, "clinical_table_batch")
        self.assertEqual(entry.support_status, "pilot")
        self.assertIn("xlsx", entry.accepts_file_types)

    def test_payload_marks_unavailable_when_feature_flag_disabled(self) -> None:
        entry = get_product_entry("clinical_table_batch_review")

        self.assertIsNotNone(entry)
        assert entry is not None
        disabled = entry.payload(feature_flags={"FEATURE_CLINICAL_TABLE_BATCH": False})
        enabled = entry.payload(feature_flags={"FEATURE_CLINICAL_TABLE_BATCH": True})

        self.assertFalse(disabled["available"])
        self.assertTrue(disabled["coming_soon"])
        self.assertIn(
            "feature_flag_disabled:FEATURE_CLINICAL_TABLE_BATCH",
            disabled["missing_capabilities"],
        )
        self.assertEqual(disabled["missing_capabilities"], ["feature_flag_disabled:FEATURE_CLINICAL_TABLE_BATCH"])
        self.assertTrue(enabled["available"])
        self.assertFalse(enabled["coming_soon"])
        self.assertNotIn(
            "feature_flag_disabled:FEATURE_CLINICAL_TABLE_BATCH",
            enabled["missing_capabilities"],
        )
        self.assertEqual(enabled["missing_capabilities"], [])

    def test_products_endpoint_is_feature_gated(self) -> None:
        with self._feature_product_registry(False):
            with self.assertRaises(HTTPException) as ctx:
                list_skill_platform_products(current_user={})  # type: ignore[arg-type]
        self.assertEqual(ctx.exception.status_code, 404)

    def test_products_endpoint_returns_v1_entries_when_enabled(self) -> None:
        with self._feature_product_registry(True):
            response = list_skill_platform_products(current_user={})  # type: ignore[arg-type]

        data = response["data"]
        self.assertEqual(data["total"], 9)
        self.assertEqual(len(data["items"]), 9)
        self.assertEqual(data["items"][0]["product_id"], "chart_qc_case_review")
        self.assertNotIn("enabled_feature_flag", data["items"][0])
        self.assertNotIn("owner", data["items"][0])
        self.assertNotIn("canonical_maintenance_url_template", data["items"][0])

    def test_create_draft_endpoint_uses_server_side_plan_and_user_scope(self) -> None:
        request = SkillPlatformCreateDraftRequest(
            intent="PPI 表格批量点评",
            hint={"product_id": "clinical_table_batch_review"},
            confirmation_answers=self._table_batch_confirmation_answers(),
        )
        current_user = CurrentUser(
            user_id="creator-1",
            role="admin",
            display_name="Creator",
            auth_method="debug",
            department="dept-1",
        )

        with (
            self._feature_product_registry_and_table_batch(product_registry=True, table_batch=True),
            patch(
                "app.api.v1.skill_platform.create_skill_from_plan",
                return_value={"skill_id": "skill-ppi", "skill_version_id": "version-ppi"},
            ) as create_from_plan,
        ):
            response = create_skill_platform_draft(request, conn=object(), current_user=current_user)

        data = response["data"]
        self.assertEqual(data["skill_id"], "skill-ppi")
        self.assertEqual(data["skill_version_id"], "version-ppi")
        self.assertEqual(data["plan"]["recommendation"]["product_id"], "clinical_table_batch_review")
        self.assertEqual(data["plan"]["recommendation"]["runtime_adapter"], "clinical_table_batch")
        _, plan_payload = create_from_plan.call_args.args[:2]
        self.assertEqual(plan_payload["recommendation"]["product_id"], "clinical_table_batch_review")
        self.assertEqual(plan_payload["confirmation_answers"]["table_sheet_name"], "PPI明细")
        self.assertEqual(
            plan_payload["confirmation_answers"]["table_column_mapping"]["medications.raw_name"],
            "医嘱项目",
        )
        self.assertEqual(create_from_plan.call_args.kwargs["owner_user_id"], "creator-1")
        self.assertEqual(create_from_plan.call_args.kwargs["department_id"], "dept-1")

    def test_create_draft_endpoint_requires_table_batch_confirmation_answers(self) -> None:
        request = SkillPlatformCreateDraftRequest(
            intent="PPI 表格批量点评",
            hint={"product_id": "clinical_table_batch_review"},
            confirmation_answers={"table_sheet_name": "PPI明细"},
        )
        current_user = CurrentUser(
            user_id="creator-1",
            role="admin",
            display_name="Creator",
            auth_method="debug",
        )

        with (
            self._feature_product_registry_and_table_batch(product_registry=True, table_batch=True),
            patch("app.api.v1.skill_platform.create_skill_from_plan") as create_from_plan,
        ):
            with self.assertRaises(HTTPException) as ctx:
                create_skill_platform_draft(request, conn=object(), current_user=current_user)

        self.assertEqual(ctx.exception.status_code, 422)
        detail = ctx.exception.detail
        self.assertIsInstance(detail, dict)
        assert isinstance(detail, dict)
        self.assertEqual(detail["code"], "confirmation_answers_required")
        self.assertEqual(detail["missing_confirmation_answers"], ["table_column_mapping"])
        create_from_plan.assert_not_called()

    def test_create_draft_endpoint_rejects_product_disabled_by_feature_flag(self) -> None:
        request = SkillPlatformCreateDraftRequest(
            intent="PPI 表格批量点评",
            hint={"product_id": "clinical_table_batch_review"},
        )
        current_user = CurrentUser(
            user_id="creator-1",
            role="admin",
            display_name="Creator",
            auth_method="debug",
        )

        with (
            self._feature_product_registry_and_table_batch(product_registry=True, table_batch=False),
            patch("app.api.v1.skill_platform.create_skill_from_plan") as create_from_plan,
        ):
            with self.assertRaises(HTTPException) as ctx:
                create_skill_platform_draft(request, conn=object(), current_user=current_user)

        self.assertEqual(ctx.exception.status_code, 400)
        detail = ctx.exception.detail
        self.assertIsInstance(detail, dict)
        assert isinstance(detail, dict)
        self.assertEqual(detail["code"], "product_not_available")
        self.assertEqual(
            detail["missing_capabilities"],
            ["feature_flag_disabled:FEATURE_CLINICAL_TABLE_BATCH"],
        )
        create_from_plan.assert_not_called()

    def test_dry_run_endpoint_is_feature_gated(self) -> None:
        request = SkillPlanDryRunRequest(
            intent="PPI 表格批量点评",
            hint={"product_id": "clinical_table_batch_review"},
        )

        with self._feature_product_registry(False):
            with self.assertRaises(HTTPException) as ctx:
                dry_run_skill_platform_plan(request, current_user={})  # type: ignore[arg-type]
        self.assertEqual(ctx.exception.status_code, 404)

    def test_dry_run_requires_product_hint_and_does_not_guess_from_text(self) -> None:
        with self.assertRaises(PlannerHintRequired):
            dry_run_skill_plan("PPI 表格批量点评")

    def test_dry_run_endpoint_resolves_product_when_llm_intent_enabled(self) -> None:
        request = SkillPlanDryRunRequest(intent="我要做 PPI Excel 表格批量筛查")

        with (
            self._feature_product_registry_and_intent(product_registry=True, llm_intent=True),
            patch(
                "app.services.skill_normalizer.product_intent_resolver.resolve_product_intent",
                return_value=ProductIntentResolution(
                    product_id="clinical_table_batch_review",
                    confidence=0.91,
                    rationale="matched table-batch PPI product",
                ),
            ) as resolver,
        ):
            response = dry_run_skill_platform_plan(request, current_user={})  # type: ignore[arg-type]

        data = response["data"]["plan"]
        self.assertEqual(data["recommendation"]["product_id"], "clinical_table_batch_review")
        self.assertEqual(data["recommendation"]["confidence"], 0.91)
        self.assertEqual(data["recommendation"]["runtime_adapter"], "clinical_table_batch")
        resolver.assert_called_once()

    def test_dry_run_endpoint_keeps_free_text_disabled_by_default(self) -> None:
        request = SkillPlanDryRunRequest(intent="我要做 PPI Excel 表格批量筛查")

        with self._feature_product_registry_and_intent(product_registry=True, llm_intent=False):
            with self.assertRaises(HTTPException) as ctx:
                dry_run_skill_platform_plan(request, current_user={})  # type: ignore[arg-type]

        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(ctx.exception.detail["code"], "product_hint_required")  # type: ignore[index]

    def test_dry_run_endpoint_rejects_low_confidence_intent_resolution(self) -> None:
        request = SkillPlanDryRunRequest(intent="帮我做一个比较模糊的药学工具")

        with (
            self._feature_product_registry_and_intent(product_registry=True, llm_intent=True),
            patch(
                "app.services.skill_normalizer.product_intent_resolver.resolve_product_intent",
                return_value=ProductIntentResolution(
                    product_id="clinical_table_batch_review",
                    confidence=0.42,
                    rationale="low confidence",
                ),
            ),
        ):
            with self.assertRaises(HTTPException) as ctx:
                dry_run_skill_platform_plan(request, current_user={})  # type: ignore[arg-type]

        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(ctx.exception.detail["code"], "product_intent_unresolved")  # type: ignore[index]

    def test_dry_run_endpoint_rejects_llm_product_outside_registry(self) -> None:
        request = SkillPlanDryRunRequest(intent="我要做一个不存在的产物")

        class FakeClient:
            def call_structured(self, **_kwargs):
                return {
                    "product_id": "chart_qc_v99_review",
                    "confidence": 0.91,
                    "rationale": "hallucinated product",
                    "unsupported_segments": [],
                }, {}

        with (
            self._feature_product_registry_and_intent(product_registry=True, llm_intent=True),
            patch("app.services.skill_normalizer.product_intent_resolver.get_llm_client", return_value=FakeClient()),
        ):
            with self.assertRaises(HTTPException) as ctx:
                dry_run_skill_platform_plan(request, current_user={})  # type: ignore[arg-type]

        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(ctx.exception.detail["code"], "product_intent_unresolved")  # type: ignore[index]

    def test_product_intent_resolver_drops_unknown_product_id(self) -> None:
        with self._feature_product_registry_and_table_batch(product_registry=True, table_batch=True):
            result = resolve_product_intent(
                "我要做一个不存在的产物",
                llm_invoke=lambda **_: {
                    "product_id": "chart_qc_v99_review",
                    "confidence": 0.91,
                    "rationale": "hallucinated product",
                    "unsupported_segments": ["特殊药物X"],
                },
            )

        self.assertIsNone(result.product_id)
        self.assertEqual(result.confidence, 0.0)
        self.assertIn("outside the allowed catalog", result.rationale)
        self.assertEqual(result.unsupported_segments, ["特殊药物X"])

    def test_product_intent_resolver_drops_invalid_schema(self) -> None:
        with self._feature_product_registry_and_table_batch(product_registry=True, table_batch=True):
            result = resolve_product_intent(
                "我要做 PPI Excel 表格批量筛查",
                llm_invoke=lambda **_: {
                    "product_id": "clinical_table_batch_review",
                    "confidence": 0.91,
                    "rationale": "matched",
                    "unsupported_segments": [],
                    "extra_field": "junk",
                },
            )

        self.assertIsNone(result.product_id)
        self.assertEqual(result.confidence, 0.0)
        self.assertIn("invalid schema", result.rationale)
        self.assertEqual(result.unsupported_segments, [])

    def test_product_intent_resolver_catalog_excludes_disabled_products(self) -> None:
        captured_context: dict[str, object] = {}

        def fake_llm(**kwargs):
            captured_context.update(kwargs.get("context") or {})
            return {
                "product_id": "clinical_table_batch_review",
                "confidence": 0.91,
                "rationale": "matched disabled product",
                "unsupported_segments": ["院内专项配置"],
            }

        with self._feature_product_registry_and_table_batch(product_registry=True, table_batch=False):
            result = resolve_product_intent("我要做 PPI Excel 表格批量筛查", llm_invoke=fake_llm)

        allowed_products = captured_context["allowed_products"]
        assert isinstance(allowed_products, list)
        allowed_ids = {str(item.get("product_id")) for item in allowed_products if isinstance(item, dict)}
        self.assertNotIn("clinical_table_batch_review", allowed_ids)
        self.assertIsNone(result.product_id)
        self.assertEqual(result.confidence, 0.0)
        self.assertIn("outside the allowed catalog", result.rationale)
        self.assertEqual(result.unsupported_segments, ["院内专项配置"])

    def test_product_intent_resolver_mock_mode_is_unresolved(self) -> None:
        class FakeClient:
            def call_structured(self, **_kwargs):
                from app.llm.client import LLMClient

                client = object.__new__(LLMClient)
                return client._mock_response("skill_platform_product_intent_resolution", {}), {}

        with (
            self._feature_product_registry_and_table_batch(product_registry=True, table_batch=True),
            patch("app.services.skill_normalizer.product_intent_resolver.get_llm_client", return_value=FakeClient()),
        ):
            result = resolve_product_intent("我要做 PPI Excel 表格批量筛查")

        self.assertIsNone(result.product_id)
        self.assertEqual(result.confidence, 0.0)
        self.assertIn("mock mode", result.rationale)
        self.assertEqual(result.unsupported_segments, [])

    def test_create_draft_still_requires_explicit_product_hint_with_llm_intent_enabled(self) -> None:
        request = SkillPlatformCreateDraftRequest(intent="我要做 PPI Excel 表格批量筛查")
        current_user = CurrentUser(
            user_id="creator-1",
            role="admin",
            display_name="Creator",
            auth_method="debug",
        )

        with (
            self._feature_product_registry_and_intent(product_registry=True, llm_intent=True),
            patch("app.api.v1.skill_platform.create_skill_from_plan") as create_from_plan,
        ):
            with self.assertRaises(HTTPException) as ctx:
                create_skill_platform_draft(request, conn=object(), current_user=current_user)

        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(ctx.exception.detail["code"], "product_hint_required")  # type: ignore[index]
        create_from_plan.assert_not_called()

    def test_dry_run_rejects_unknown_product_id(self) -> None:
        with self.assertRaises(PlannerHintInvalid):
            dry_run_skill_plan("whatever", hint={"product_id": "not_a_product"})

    def test_dry_run_returns_hint_based_plan_for_ppi_table_batch(self) -> None:
        plan = dry_run_skill_plan(
            "PPI 表格批量点评",
            hint={"product_id": "clinical_table_batch_review"},
        )
        payload = plan.payload()

        self.assertEqual(payload["recommendation"]["product_id"], "clinical_table_batch_review")
        self.assertEqual(payload["recommendation"]["runtime_adapter"], "clinical_table_batch")
        self.assertEqual(payload["missing_capabilities"], [])
        self.assertFalse(payload["fallback_plan"])

    def test_clinical_table_batch_runtime_routes_as_case(self) -> None:
        skill = {"execution_profile": "medical_strict", "domain_engine": "general", "skill_scope": "general"}
        version = {"runtime_adapter": "clinical_table_batch", "runtime_mode": "default"}

        self.assertEqual(resolve_preferred_entry_shell(skill, version), "case_workspace")
        contract = infer_launch_contract(skill=skill, version=version)
        self.assertEqual(contract["mode"], "job")
        self.assertEqual(contract["result_surface"], "table_batch_report")
        self.assertEqual(contract["accepts_file_types"], ["xlsx", "xls", "csv"])
        self.assertTrue(contract["needs_kb_docs"])
        self.assertTrue(contract["needs_rule_assets"])

    def test_create_skill_from_plan_writes_unpublished_authoring_bundle(self) -> None:
        plan = dry_run_skill_plan(
            "通用用药点评",
            hint={"product_id": "medication_analysis_case_review"},
        ).payload()

        with (
            patch(
                "app.services.skill_normalizer.create_skill_from_plan.create_skill",
                return_value="skill-1",
            ) as create_skill,
            patch(
                "app.services.skill_normalizer.create_skill_from_plan.create_skill_version",
                return_value="version-1",
            ) as create_version,
        ):
            result = create_skill_from_plan(object(), plan, owner_user_id="user-1")

        self.assertEqual(result, {"skill_id": "skill-1", "skill_version_id": "version-1"})
        skill_payload = create_skill.call_args.args[1]
        version_payload = create_version.call_args.args[2]
        authoring_bundle = version_payload["authoring_bundle"]

        self.assertTrue(skill_payload["skill_code"].startswith("medication_analysis_case_review-draft-"))
        self.assertNotEqual(skill_payload["skill_code"], "medication_analysis_case_review")
        self.assertEqual(skill_payload["applicable_review_type"], "medication_analysis_case_review")
        self.assertEqual(skill_payload["capability_type"], "medication_analysis")
        self.assertEqual(version_payload["runtime_adapter"], "clinical_case")
        self.assertEqual(authoring_bundle["product_id"], "medication_analysis_case_review")
        self.assertEqual(authoring_bundle["method_type"], "medication_analysis_case_review")
        self.assertEqual(authoring_bundle["creator_plan_schema_version"], "v1")

    def test_create_skill_from_plan_writes_table_batch_authoring_assets(self) -> None:
        plan = dry_run_skill_plan(
            "PPI 表格批量点评",
            hint={"product_id": "clinical_table_batch_review"},
        ).payload()
        plan["confirmation_answers"] = self._table_batch_confirmation_answers()

        with (
            patch(
                "app.services.skill_normalizer.create_skill_from_plan.create_skill",
                return_value="skill-ppi-table",
            ),
            patch(
                "app.services.skill_normalizer.create_skill_from_plan.create_skill_version",
                return_value="version-ppi-table",
            ) as create_version,
        ):
            result = create_skill_from_plan(object(), plan, owner_user_id="user-1")

        self.assertEqual(result, {"skill_id": "skill-ppi-table", "skill_version_id": "version-ppi-table"})
        version_payload = create_version.call_args.args[2]
        authoring_bundle = version_payload["authoring_bundle"]

        self.assertEqual(version_payload["runtime_adapter"], "clinical_table_batch")
        self.assertEqual(version_payload["facts_contract"]["contract_id"], "ppi_prescription_facts_v1")
        self.assertEqual(version_payload["report_template"]["template_id"], "table_batch_report_v1")
        self.assertEqual(version_payload["launch_contract"]["result_surface"], "table_batch_report")
        self.assertEqual(authoring_bundle["product_id"], "clinical_table_batch_review")
        self.assertEqual(authoring_bundle["confirmation_answers"]["table_sheet_name"], "PPI明细")
        self.assertEqual(authoring_bundle["parser_preset"]["required_columns"], ["patient_id", "medications.raw_name"])
        self.assertEqual(authoring_bundle["parser_preset"]["sheet_name"], "PPI明细")
        self.assertIn("住院流水号", authoring_bundle["parser_preset"]["column_mapping"]["patient_id"])
        self.assertIn("医嘱项目", authoring_bundle["parser_preset"]["column_mapping"]["medications.raw_name"])
        self.assertIn("medications.raw_name", authoring_bundle["parser_preset"]["column_mapping"])

    def test_create_skill_from_plan_requires_table_batch_confirmation_answers(self) -> None:
        plan = dry_run_skill_plan(
            "PPI 表格批量点评",
            hint={"product_id": "clinical_table_batch_review"},
        ).payload()

        with self.assertRaisesRegex(ValueError, "clinical_table_batch_confirmation_answers_required"):
            create_skill_from_plan(object(), plan, owner_user_id="user-1")

    def test_ppi_table_batch_demo_skill_asset_is_registered(self) -> None:
        self.assertIn("ppi_table_batch_v1.json", PLATFORM_DEMO_SKILL_FILES)
        path = Path(__file__).resolve().parents[2] / "app" / "chart_platform" / "demo_skills" / "ppi_table_batch_v1.json"
        payload = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(payload["product_id"], "clinical_table_batch_review")
        self.assertEqual(payload["runtime_adapter"], "clinical_table_batch")
        self.assertEqual(payload["facts_contract_preset"], "ppi_prescription_facts_v1")
        self.assertEqual(payload["report_template_preset"], "table_batch_report_v1")
        self.assertEqual(payload["launch_contract"]["result_surface"], "table_batch_report")
        self.assertEqual(payload["authoring_bundle"]["parser_preset"]["required_columns"], ["patient_id", "medications.raw_name"])

    def test_create_skill_from_plan_rejects_publish_in_pr1(self) -> None:
        plan = dry_run_skill_plan(
            "通用用药点评",
            hint={"product_id": "medication_analysis_case_review"},
        ).payload()

        with self.assertRaises(ValueError):
            create_skill_from_plan(object(), plan, owner_user_id="user-1", publish=True)

    def test_create_skill_from_plan_rejects_planned_product(self) -> None:
        plan = dry_run_skill_plan(
            "随访计划",
            hint={"product_id": "followup_plan"},
        ).payload()

        with self.assertRaises(ValueError):
            create_skill_from_plan(object(), plan, owner_user_id="user-1")


if __name__ == "__main__":
    unittest.main()
