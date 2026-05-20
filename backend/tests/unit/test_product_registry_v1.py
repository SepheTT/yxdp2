from __future__ import annotations

from dataclasses import replace
import importlib
import json
import sys
import unittest
import os
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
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
from app.blueprint.validator import validate_compiled_schema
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


creator_module = importlib.import_module("app.services.skill_normalizer.create_skill_from_plan")


class ProductRegistryV1Tests(unittest.TestCase):
    def _ppi_package_context(self) -> SimpleNamespace:
        root = Path(__file__).resolve().parents[2] / "app" / "chart_platform" / "method_packages" / "ppi_table_batch_v1"
        files = {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(root.rglob("*"))
            if path.is_file()
        }
        manifest = json.loads((root / "skill.pkg.json").read_text(encoding="utf-8"))
        return SimpleNamespace(
            package_id="canonical-ppi-table-batch-package",
            bundle_root=root,
            manifest=manifest,
            files=files,
            method_version=manifest["source_version"]["method_version"],
            method_compile_hash=manifest["source_version"]["method_compile_hash"],
        )

    def _medication_order_safety_package_context(self) -> SimpleNamespace:
        root = Path(__file__).resolve().parents[2] / "app" / "chart_platform" / "method_packages" / "medication_order_safety_v0"
        files = {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(root.rglob("*"))
            if path.is_file()
        }
        manifest = json.loads((root / "skill.pkg.json").read_text(encoding="utf-8"))
        return SimpleNamespace(
            package_id="canonical-medication-order-safety-v0-package",
            bundle_root=root,
            manifest=manifest,
            files=files,
            method_version=manifest["source_version"]["method_version"],
            method_compile_hash=manifest["source_version"]["method_compile_hash"],
        )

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

    @contextmanager
    def _default_product_feature_flags(self):
        keys = (
            "FEATURE_PRODUCT_REGISTRY_V1",
            "FEATURE_PRODUCT_REGISTRY_LLM_INTENT",
            "FEATURE_CLINICAL_TABLE_BATCH",
        )
        saved = {key: os.environ.pop(key) for key in keys if key in os.environ}
        with patch("app.core.config._load_env_file"):
            get_settings.cache_clear()
            try:
                yield
            finally:
                for key in keys:
                    os.environ.pop(key, None)
                os.environ.update(saved)
                get_settings.cache_clear()

    def test_registry_has_ten_three_axis_consistent_entries(self) -> None:
        entries = list_product_entries()

        self.assertEqual(len(entries), 10)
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
        self.assertEqual(entry.canonical_package_id, "canonical-ppi-table-batch-package")
        self.assertEqual(entry.canonical_package_path, "chart_platform/method_packages/ppi_table_batch_v1")

    def test_medication_order_safety_entry_locks_pharmacy_l1_contract(self) -> None:
        entry = get_product_entry("medication_order_safety_case_review")

        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry.review_type, "medication_order_safety_review")
        self.assertEqual(entry.method_type, "medication_analysis_case_review")
        self.assertEqual(entry.domain_variant, "medication_order_safety_review")
        self.assertEqual(entry.runtime_adapter, "clinical_case")
        self.assertEqual(entry.support_status, "pilot")
        self.assertEqual(entry.facts_contract_preset, "pharmacy_l1_core_v0_contract")
        self.assertEqual(entry.report_template_preset, "medication_analysis_case_review_v1")
        self.assertIn("pdf", entry.accepts_file_types)
        self.assertTrue(entry.needs_kb_docs)
        self.assertTrue(entry.needs_rule_assets)
        self.assertFalse(entry.uses_legacy_rule_reasoner)
        self.assertEqual(entry.canonical_package_id, "canonical-medication-order-safety-v0-package")
        self.assertEqual(entry.canonical_package_path, "chart_platform/method_packages/medication_order_safety_v0")

    def test_medication_order_safety_reasoning_schema_requires_pharmacy_contract(self) -> None:
        root = Path(__file__).resolve().parents[2] / "app" / "chart_platform" / "method_packages" / "medication_order_safety_v0"
        reasoning_schema = json.loads((root / "source" / "reasoning_schema.json").read_text(encoding="utf-8"))

        errors_without_contract = validate_compiled_schema(reasoning_schema)
        self.assertTrue(
            any("pharmacy_core" in error for error in errors_without_contract),
            f"pharmacy_core paths must fail closed without active pharmacy contract, got {errors_without_contract}",
        )

        errors_with_contract = validate_compiled_schema(
            reasoning_schema,
            active_contract_ids=["pharmacy_l1_core_v0_contract"],
        )
        self.assertEqual(errors_with_contract, [])

    def test_medication_order_safety_pending_signoff_requires_pilot_status(self) -> None:
        entry = get_product_entry("medication_order_safety_case_review")
        self.assertIsNotNone(entry)
        assert entry is not None
        root = Path(__file__).resolve().parents[2] / "app" / "chart_platform" / "method_packages" / "medication_order_safety_v0"
        signoff = json.loads((root / "signoff" / "clinical_signoff.json").read_text(encoding="utf-8"))

        self.assertEqual(
            signoff.get("clinical_decision_status") == "pending",
            entry.support_status == "pilot",
            "signoff pending status and product pilot status must stay aligned",
        )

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

    def test_default_flags_expose_ppi_table_batch_product(self) -> None:
        with self._default_product_feature_flags():
            settings = get_settings()
            self.assertTrue(settings.feature_product_registry_v1)
            self.assertFalse(settings.feature_product_registry_llm_intent)
            self.assertTrue(settings.feature_clinical_table_batch)
            response = list_skill_platform_products(current_user={})  # type: ignore[arg-type]

        data = response["data"]
        item = next(entry for entry in data["items"] if entry["product_id"] == "clinical_table_batch_review")
        self.assertTrue(item["available"])
        self.assertFalse(item["coming_soon"])
        self.assertEqual(item["missing_capabilities"], [])

    def test_products_endpoint_returns_v1_entries_when_enabled(self) -> None:
        with self._feature_product_registry(True):
            response = list_skill_platform_products(current_user={})  # type: ignore[arg-type]

        data = response["data"]
        self.assertEqual(data["total"], 10)
        self.assertEqual(len(data["items"]), 10)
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
            patch(
                "app.services.skill_normalizer.create_skill_from_plan._ensure_canonical_product_package",
                return_value=self._ppi_package_context(),
            ) as ensure_package,
        ):
            result = create_skill_from_plan(object(), plan, owner_user_id="user-1")

        self.assertEqual(result, {"skill_id": "skill-ppi-table", "skill_version_id": "version-ppi-table"})
        ensure_package.assert_called_once()
        version_payload = create_version.call_args.args[2]
        authoring_bundle = version_payload["authoring_bundle"]

        self.assertEqual(version_payload["runtime_adapter"], "clinical_table_batch")
        self.assertEqual(version_payload["package_id"], "canonical-ppi-table-batch-package")
        self.assertEqual(version_payload["method_version"], "ppi-table-batch-method/v1.0.0")
        self.assertTrue(str(version_payload["method_compile_hash"]).startswith("sha256:"))
        self.assertEqual(version_payload["runtime_bundle"]["parser_preset"]["sheet_name"], "PPI明细")
        self.assertIn("drug_classes", version_payload["runtime_bundle"]["clinical_dictionaries"])
        self.assertEqual(version_payload["facts_contract"]["contract_id"], "ppi_prescription_facts_v1")
        self.assertEqual(version_payload["report_template"]["template_id"], "table_batch_report_v1")
        self.assertEqual(version_payload["launch_contract"]["result_surface"], "table_batch_report")
        self.assertEqual(authoring_bundle["package_id"], "canonical-ppi-table-batch-package")
        self.assertTrue(str(authoring_bundle["package_hash"]).startswith("sha256:"))
        self.assertEqual(authoring_bundle["method_version"], version_payload["method_version"])
        self.assertEqual(authoring_bundle["method_compile_hash"], version_payload["method_compile_hash"])
        self.assertEqual(authoring_bundle["product_id"], "clinical_table_batch_review")
        self.assertEqual(authoring_bundle["confirmation_answers"]["table_sheet_name"], "PPI明细")
        self.assertEqual(authoring_bundle["parser_preset"]["required_columns"], ["patient_id", "medications.raw_name"])
        self.assertEqual(authoring_bundle["parser_preset"]["sheet_name"], "PPI明细")
        self.assertIn("ddi_catalog", authoring_bundle["clinical_dictionaries"])
        self.assertIn("住院流水号", authoring_bundle["parser_preset"]["column_mapping"]["patient_id"])
        self.assertIn("医嘱项目", authoring_bundle["parser_preset"]["column_mapping"]["medications.raw_name"])
        self.assertIn("medications.raw_name", authoring_bundle["parser_preset"]["column_mapping"])

    def test_create_skill_from_plan_writes_clinical_case_canonical_package_assets(self) -> None:
        plan = dry_run_skill_plan(
            "用药医嘱安全检查",
            hint={"product_id": "medication_order_safety_case_review"},
        ).payload()

        with (
            patch(
                "app.services.skill_normalizer.create_skill_from_plan.create_skill",
                return_value="skill-order-safety",
            ),
            patch(
                "app.services.skill_normalizer.create_skill_from_plan.create_skill_version",
                return_value="version-order-safety",
            ) as create_version,
            patch(
                "app.services.skill_normalizer.create_skill_from_plan._ensure_canonical_product_package",
                return_value=self._medication_order_safety_package_context(),
            ) as ensure_package,
        ):
            result = create_skill_from_plan(object(), plan, owner_user_id="user-1")

        self.assertEqual(result, {"skill_id": "skill-order-safety", "skill_version_id": "version-order-safety"})
        ensure_package.assert_called_once()
        version_payload = create_version.call_args.args[2]
        authoring_bundle = version_payload["authoring_bundle"]

        self.assertEqual(version_payload["runtime_adapter"], "clinical_case")
        self.assertEqual(version_payload["package_id"], "canonical-medication-order-safety-v0-package")
        self.assertEqual(version_payload["facts_contract"]["contract_id"], "pharmacy_l1_core_v0_contract")
        self.assertEqual(version_payload["report_template"]["template_id"], "medication_order_safety_case_report_v0")
        self.assertEqual(version_payload["launch_contract"]["mode"], "job")
        self.assertEqual(version_payload["launch_contract"]["result_surface"], "review_detail")
        self.assertEqual(version_payload["reasoning_schema"]["runtime_adapter"], "clinical_case")
        self.assertGreater(len(version_payload["reasoning_schema"]["reasoning_units"]), 0)
        self.assertEqual(version_payload["runtime_bundle"]["runtime_adapter"], "clinical_case")
        self.assertEqual(version_payload["authoring_meta"]["product_id"], "medication_order_safety_case_review")
        self.assertEqual(version_payload["compiled_dsl"]["dsl_schema_version"], "clinical_case_compiled_dsl/v1")
        self.assertEqual(authoring_bundle["package_id"], "canonical-medication-order-safety-v0-package")
        self.assertEqual(authoring_bundle["product_id"], "medication_order_safety_case_review")
        self.assertNotIn("parser_preset", authoring_bundle)
        self.assertNotIn("clinical_dictionaries", authoring_bundle)

    def test_create_skill_from_plan_does_not_package_plain_clinical_case_products(self) -> None:
        plan = dry_run_skill_plan(
            "通用用药点评",
            hint={"product_id": "medication_analysis_case_review"},
        ).payload()

        with (
            patch(
                "app.services.skill_normalizer.create_skill_from_plan.create_skill",
                return_value="skill-plain",
            ),
            patch(
                "app.services.skill_normalizer.create_skill_from_plan.create_skill_version",
                return_value="version-plain",
            ) as create_version,
            patch(
                "app.services.skill_normalizer.create_skill_from_plan._ensure_canonical_product_package",
            ) as ensure_package,
        ):
            result = create_skill_from_plan(object(), plan, owner_user_id="user-1")

        self.assertEqual(result, {"skill_id": "skill-plain", "skill_version_id": "version-plain"})
        ensure_package.assert_not_called()
        version_payload = create_version.call_args.args[2]
        self.assertEqual(version_payload["runtime_adapter"], "clinical_case")
        self.assertNotIn("facts_contract", version_payload)
        self.assertNotIn("report_template", version_payload)
        self.assertNotIn("launch_contract", version_payload)
        self.assertNotIn("package_id", version_payload)

    def test_create_skill_from_plan_requires_table_batch_confirmation_answers(self) -> None:
        plan = dry_run_skill_plan(
            "PPI 表格批量点评",
            hint={"product_id": "clinical_table_batch_review"},
        ).payload()

        with self.assertRaisesRegex(ValueError, "clinical_table_batch_confirmation_answers_required"):
            create_skill_from_plan(object(), plan, owner_user_id="user-1")

    def test_canonical_product_package_can_be_created_from_repo_asset(self) -> None:
        entry = get_product_entry("clinical_table_batch_review")
        self.assertIsNotNone(entry)
        assert entry is not None

        with (
            patch("app.services.skill_normalizer.create_skill_from_plan.fetch_one", return_value=None),
            patch("app.services.skill_normalizer.create_skill_from_plan.create_skill_package", return_value="canonical-ppi-table-batch-package") as create_package,
        ):
            context = creator_module._ensure_canonical_product_package(object(), entry)

        self.assertIsNotNone(context)
        assert context is not None
        self.assertEqual(context.package_id, "canonical-ppi-table-batch-package")
        self.assertEqual(context.method_version, "ppi-table-batch-method/v1.0.0")
        self.assertTrue(context.method_compile_hash.startswith("sha256:"))
        kwargs = create_package.call_args.kwargs
        self.assertEqual(kwargs["package_id"], "canonical-ppi-table-batch-package")
        self.assertEqual(kwargs["owner_user_id"], "system")
        self.assertEqual(kwargs["source_type"], "repo_canonical_method_package")
        self.assertEqual(kwargs["compatibility_status"], "compatible")
        self.assertEqual(kwargs["manifest"]["package_hash"], context.manifest["package_hash"])

    def test_medication_order_safety_package_can_be_created_from_repo_asset(self) -> None:
        entry = get_product_entry("medication_order_safety_case_review")
        self.assertIsNotNone(entry)
        assert entry is not None

        with (
            patch("app.services.skill_normalizer.create_skill_from_plan.fetch_one", return_value=None),
            patch(
                "app.services.skill_normalizer.create_skill_from_plan.create_skill_package",
                return_value="canonical-medication-order-safety-v0-package",
            ) as create_package,
        ):
            context = creator_module._ensure_canonical_product_package(object(), entry)

        self.assertIsNotNone(context)
        assert context is not None
        self.assertEqual(context.package_id, "canonical-medication-order-safety-v0-package")
        self.assertEqual(context.method_version, "medication-order-safety-method/v0.1.0")
        self.assertTrue(context.method_compile_hash.startswith("sha256:"))
        facts_contract = json.loads(context.files["source/facts_contract.json"].decode("utf-8"))
        self.assertEqual(facts_contract["contract_id"], "pharmacy_l1_core_v0_contract")
        kwargs = create_package.call_args.kwargs
        self.assertEqual(kwargs["package_id"], "canonical-medication-order-safety-v0-package")
        self.assertEqual(kwargs["source_type"], "repo_canonical_method_package")
        self.assertEqual(kwargs["compatibility_status"], "compatible")

    def test_canonical_product_package_missing_fails_closed(self) -> None:
        entry = get_product_entry("clinical_table_batch_review")
        self.assertIsNotNone(entry)
        assert entry is not None
        broken = replace(entry, canonical_package_path="chart_platform/method_packages/not-found")

        with self.assertRaisesRegex(ValueError, "canonical_package_missing"):
            creator_module._ensure_canonical_product_package(object(), broken)

    def test_canonical_product_package_outside_app_root_fails_closed(self) -> None:
        entry = get_product_entry("clinical_table_batch_review")
        self.assertIsNotNone(entry)
        assert entry is not None
        broken = replace(entry, canonical_package_path="../../../../tmp/ppi-package")

        with self.assertRaisesRegex(ValueError, "canonical_package_outside_app_root"):
            creator_module._ensure_canonical_product_package(object(), broken)

    def test_canonical_product_package_unavailable_fails_closed(self) -> None:
        entry = get_product_entry("clinical_table_batch_review")
        self.assertIsNotNone(entry)
        assert entry is not None

        cases = (
            {"import_status": "failed", "compatibility_status": "compatible"},
            {"import_status": "staged", "compatibility_status": "warn"},
            {"import_status": "detected", "compatibility_status": "compatible"},
            {"import_status": "", "compatibility_status": "compatible"},
        )
        for row in cases:
            with self.subTest(row=row):
                with patch(
                    "app.services.skill_normalizer.create_skill_from_plan.fetch_one",
                    return_value={"package_id": "canonical-ppi-table-batch-package", **row},
                ):
                    with self.assertRaisesRegex(ValueError, "canonical_package_unavailable"):
                        creator_module._ensure_canonical_product_package(object(), entry)

    def test_create_skill_version_persists_package_method_provenance(self) -> None:
        from app.services.skill_service import create_skill_version

        with (
            patch(
                "app.services.skill_service.fetch_one",
                side_effect=[
                    {
                        "skill_id": "skill-1",
                        "execution_profile": "medical_strict",
                        "skill_scope": "case",
                        "capability_type": "medication_analysis",
                        "applicable_review_type": "ppi_medication_review",
                    },
                    None,
                    None,
                    None,
                ],
            ),
            patch("app.services.skill_service.execute") as execute,
            patch(
                "app.services.skill_service.resolve_skill_authoring_bundle",
                return_value={
                    "section_schema": None,
                    "facts_contract": None,
                    "report_template": None,
                    "authoring_meta": None,
                    "reasoning_schema": None,
                },
            ),
        ):
            version_id = create_skill_version(
                object(),
                "skill-1",
                {
                    "version_label": "draft-v1",
                    "clinical_intent": "PPI 表格批量点评",
                    "logic_notes": "package-backed draft",
                    "skill_config": {},
                    "runtime_adapter": "clinical_table_batch",
                    "package_id": "canonical-ppi-table-batch-package",
                    "method_version": "ppi-table-batch-method/v1.0.0",
                    "method_compile_hash": "sha256:compile",
                    "compiled_dsl": {"dsl_schema_version": "clinical_table_batch_compiled_dsl/v1"},
                },
            )

        self.assertTrue(version_id)
        params = execute.call_args.args[2]
        self.assertIn("canonical-ppi-table-batch-package", params)
        self.assertIn("ppi-table-batch-method/v1.0.0", params)
        self.assertIn("sha256:compile", params)
        self.assertIn('{"dsl_schema_version": "clinical_table_batch_compiled_dsl/v1"}', params)

    def test_ppi_table_batch_demo_json_is_retired(self) -> None:
        self.assertNotIn("ppi_table_batch_v1.json", PLATFORM_DEMO_SKILL_FILES)
        path = Path(__file__).resolve().parents[2] / "app" / "chart_platform" / "demo_skills" / "ppi_table_batch_v1.json"
        self.assertFalse(path.exists())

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
