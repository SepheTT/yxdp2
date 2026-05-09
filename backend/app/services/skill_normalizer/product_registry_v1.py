from __future__ import annotations

from functools import lru_cache

from app.services.skill_normalizer.product_registry import ProductEntry


@lru_cache(maxsize=1)
def get_product_registry_v1() -> dict[str, ProductEntry]:
    entries = (
        ProductEntry(
            product_id="chart_qc_case_review",
            title="病历质控",
            description="按病历文书与质控规则生成可追溯质控结果。",
            review_type="chart_qc_case_review",
            method_type="chart_qc_case_review",
            domain_variant=None,
            runtime_adapter="clinical_case",
            skill_scope="case",
            execution_profile="medical_strict",
            facts_contract_preset="chart_qc_inpatient_v1",
            report_template_preset="chart_qc_report_v1",
            accepts_file_types=("pdf",),
            needs_kb_docs=True,
            needs_rule_assets=True,
            uses_legacy_rule_reasoner=False,
            support_status="supported",
            canonical_creation_url="/skill-studio/ai-create?product_id=chart_qc_case_review",
            owner="clinical-platform",
        ),
        ProductEntry(
            product_id="medication_analysis_case_review",
            title="用药点评",
            description="基于单病例 PDF 的通用用药点评。",
            review_type="medication_analysis_case_review",
            method_type="medication_analysis_case_review",
            domain_variant=None,
            runtime_adapter="clinical_case",
            skill_scope="case",
            execution_profile="medical_strict",
            facts_contract_preset="generic_clinical_facts_contract_v1",
            report_template_preset="medication_review_report_v1",
            accepts_file_types=("pdf",),
            needs_kb_docs=True,
            needs_rule_assets=False,
            support_status="supported",
            canonical_creation_url="/skill-studio/ai-create?product_id=medication_analysis_case_review",
            owner="clinical-platform",
        ),
        ProductEntry(
            product_id="clinical_table_batch_review",
            title="PPI 表格批量点评",
            description="面向 Excel/CSV 处方表的 PPI 五维规则筛查 Pilot。",
            review_type="ppi_medication_review",
            method_type="medication_analysis_case_review",
            domain_variant="ppi_medication_review",
            runtime_adapter="clinical_table_batch",
            skill_scope="case",
            execution_profile="medical_strict",
            facts_contract_preset="ppi_prescription_facts_v1",
            report_template_preset="table_batch_report_v1",
            accepts_file_types=("xlsx", "xls", "csv"),
            needs_kb_docs=True,
            needs_rule_assets=True,
            generates_rule_assets=False,
            uses_legacy_rule_reasoner=False,
            needs_case_pdf=False,
            support_status="pilot",
            pilot_signoff_required=True,
            enabled_feature_flag="FEATURE_CLINICAL_TABLE_BATCH",
            canonical_creation_url="/skill-studio/ai-create?product_id=clinical_table_batch_review",
            # TODO Step 4: remove after clinical_table_batch graph e2e is runnable.
            missing_capabilities=("clinical_table_batch_runtime_not_enabled",),
            owner="clinical-platform",
        ),
        ProductEntry(
            product_id="insurance_appeal",
            title="医保申诉",
            description="围绕医保拒付场景生成申诉材料。",
            review_type="insurance_appeal",
            method_type="insurance_appeal",
            domain_variant=None,
            runtime_adapter="clinical_case",
            skill_scope="case",
            execution_profile="medical_strict",
            accepts_file_types=("pdf",),
            needs_kb_docs=True,
            support_status="pilot",
            pilot_signoff_required=True,
            canonical_creation_url="/skill-studio/ai-create?product_id=insurance_appeal",
            owner="clinical-platform",
        ),
        ProductEntry(
            product_id="followup_plan",
            title="随访计划",
            description="根据病例信息生成随访安排草案。",
            review_type="followup_plan",
            method_type="followup_plan",
            domain_variant=None,
            runtime_adapter="clinical_case",
            skill_scope="case",
            execution_profile="medical_strict",
            accepts_file_types=("pdf",),
            support_status="planned",
            missing_capabilities=("runtime_not_productized",),
        ),
        ProductEntry(
            product_id="insurance_audit",
            title="医保审核",
            description="医保规则核查与审核要点整理。",
            review_type="insurance_audit",
            method_type="insurance_audit",
            domain_variant=None,
            runtime_adapter="clinical_case",
            skill_scope="case",
            execution_profile="medical_strict",
            accepts_file_types=("pdf",),
            support_status="planned",
            missing_capabilities=("runtime_not_productized",),
        ),
        ProductEntry(
            product_id="clinical_pathway_review",
            title="临床路径审核",
            description="临床路径符合性审核。",
            review_type="clinical_pathway_review",
            method_type="clinical_pathway_review",
            domain_variant=None,
            runtime_adapter="clinical_case",
            skill_scope="case",
            execution_profile="medical_strict",
            accepts_file_types=("pdf",),
            support_status="planned",
            missing_capabilities=("runtime_not_productized",),
        ),
        ProductEntry(
            product_id="custom_clinical_method",
            title="自定义临床方法",
            description="面向自定义临床审核方法的创建入口。",
            review_type="custom_clinical_method",
            method_type="custom_clinical_method",
            domain_variant=None,
            runtime_adapter="clinical_case",
            skill_scope="case",
            execution_profile="medical_strict",
            accepts_file_types=("pdf",),
            support_status="planned",
            missing_capabilities=("creator_template_missing",),
        ),
        ProductEntry(
            product_id="personalized_medication_plan",
            title="个体化用药方案",
            description="个体化用药方案生成与复核。",
            review_type="personalized_medication_plan",
            method_type="personalized_medication_plan",
            domain_variant=None,
            runtime_adapter="clinical_case",
            skill_scope="case",
            execution_profile="medical_strict",
            accepts_file_types=("pdf",),
            support_status="planned",
            missing_capabilities=("runtime_not_productized",),
        ),
    )
    registry = {entry.product_id: entry for entry in entries}
    for entry in registry.values():
        entry.assert_three_axis_consistent()
    return registry


def list_product_entries() -> list[ProductEntry]:
    return list(get_product_registry_v1().values())


def get_product_entry(product_id: str) -> ProductEntry | None:
    return get_product_registry_v1().get(str(product_id or "").strip())


__all__ = ["get_product_entry", "get_product_registry_v1", "list_product_entries"]
