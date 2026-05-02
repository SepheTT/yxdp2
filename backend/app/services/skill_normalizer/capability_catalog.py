from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Optional

from app.skills_runtime.pipeline_contracts import get_pipeline_block_contract

_CHART_QC = "chart_qc_case_review"
_MEDICATION = "medication_analysis_case_review"
_FOLLOWUP_PLAN = "followup_plan"
_INSURANCE_APPEAL = "insurance_appeal"
_CASE_REVIEW_METHOD_TYPES = (_CHART_QC, _MEDICATION, _FOLLOWUP_PLAN, _INSURANCE_APPEAL)


@dataclass(frozen=True)
class CapabilityCatalogEntry:
    capability_id: str
    display_name: str
    runtime_step: str
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    uses_llm: bool
    evidence_behavior: str
    applicable_method_types: tuple[str, ...]
    weak_model_notes: str

    def to_payload(self) -> dict[str, Any]:
        return {
            "capability_id": self.capability_id,
            "display_name": self.display_name,
            "runtime_step": self.runtime_step,
            "inputs": list(self.inputs),
            "outputs": list(self.outputs),
            "uses_llm": self.uses_llm,
            "evidence_behavior": self.evidence_behavior,
            "applicable_method_types": list(self.applicable_method_types),
            "weak_model_notes": self.weak_model_notes,
        }


def _entry(
    capability_id: str,
    display_name: str,
    runtime_step: str,
    *,
    uses_llm: bool,
    evidence_behavior: str,
    applicable_method_types: tuple[str, ...] = _CASE_REVIEW_METHOD_TYPES,
    weak_model_notes: str = "无额外弱模型限制。",
) -> CapabilityCatalogEntry:
    contract = get_pipeline_block_contract(runtime_step)
    return CapabilityCatalogEntry(
        capability_id=capability_id,
        display_name=display_name,
        runtime_step=runtime_step,
        inputs=tuple(contract.inputs) if contract else (),
        outputs=tuple(contract.outputs) if contract else (),
        uses_llm=uses_llm,
        evidence_behavior=evidence_behavior,
        applicable_method_types=applicable_method_types,
        weak_model_notes=weak_model_notes,
    )


_CATALOG: tuple[CapabilityCatalogEntry, ...] = (
    _entry(
        "parse_pdf",
        "解析病例 PDF",
        "parse_pdf",
        uses_llm=False,
        evidence_behavior="prepares_case_text",
        weak_model_notes="扫描质量和分页结构会影响后续抽取。",
    ),
    _entry(
        "chunk_documents",
        "病例文本切块",
        "chunk_documents",
        uses_llm=False,
        evidence_behavior="prepares_source_chunks",
        weak_model_notes="长文档会增加事实抽取和检索负担。",
    ),
    _entry(
        "build_document_sections",
        "构建病例章节",
        "build_document_sections",
        uses_llm=False,
        evidence_behavior="prepares_section_context",
        weak_model_notes="章节缺失时会退化为通用文本上下文。",
    ),
    _entry(
        "extract_patient_facts",
        "抽取患者事实",
        "extract_patient_facts",
        uses_llm=True,
        evidence_behavior="produces_patient_source_refs",
        weak_model_notes="需要分段输入和结构化 schema；超长病例会增加漏抽风险。",
    ),
    _entry(
        "extract_clinical_facts_v1",
        "整理临床事实",
        "extract_clinical_facts_v1",
        uses_llm=False,
        evidence_behavior="normalizes_patient_facts",
        weak_model_notes="依赖患者事实抽取质量。",
    ),
    _entry(
        "extract_chart_sections",
        "抽取病历章节",
        "extract_chart_sections",
        uses_llm=False,
        evidence_behavior="produces_chart_section_refs",
        applicable_method_types=(_CHART_QC,),
        weak_model_notes="仅用于病历质控的章节定位。",
    ),
    _entry(
        "populate_chart_assets",
        "构建质控上下文",
        "populate_chart_assets",
        uses_llm=False,
        evidence_behavior="prepares_chart_qc_assets",
        applicable_method_types=(_CHART_QC,),
        weak_model_notes="仅用于病历质控工作台兼容。",
    ),
    _entry(
        "load_skill_version",
        "加载方法版本",
        "load_skill_version",
        uses_llm=False,
        evidence_behavior="loads_method_definition",
        weak_model_notes="只读取方法配置，不参与模型推理。",
    ),
    _entry(
        "build_extension_facts",
        "扩展事实视图",
        "build_extension_facts",
        uses_llm=False,
        evidence_behavior="derives_runtime_facts",
        weak_model_notes="依赖前序结构化事实。",
    ),
    _entry(
        "derive_skill_views",
        "生成方法视图",
        "derive_skill_views",
        uses_llm=False,
        evidence_behavior="derives_runtime_views",
        weak_model_notes="依赖前序扩展事实。",
    ),
    _entry(
        "pre_retrieve_kb",
        "准备知识检索",
        "pre_retrieve_kb",
        uses_llm=False,
        evidence_behavior="prepares_knowledge_scope",
        weak_model_notes="知识库绑定不完整会降低后续知识证据覆盖。",
    ),
    _entry(
        "run_reasoning_units",
        "执行判断单元",
        "run_reasoning_units",
        uses_llm=True,
        evidence_behavior="produces_candidate_findings",
        weak_model_notes="判断单元过多或逐项遍历会放大弱模型风险。",
    ),
    _entry(
        "retrieve_evidence",
        "检索证据候选",
        "retrieve_evidence",
        uses_llm=False,
        evidence_behavior="retrieves_knowledge_evidence",
        weak_model_notes="依赖病例切块和知识库索引质量。",
    ),
    _entry(
        "bind_evidence",
        "绑定病例与知识证据",
        "bind_evidence",
        uses_llm=False,
        evidence_behavior="binds_required_evidence",
        weak_model_notes="结论缺少证据时会被阻断或降级。",
    ),
    _entry(
        "catalog_evaluate",
        "复核结果分类",
        "catalog_evaluate",
        uses_llm=False,
        evidence_behavior="normalizes_finding_status",
        weak_model_notes="依赖判断单元输出的结构化程度。",
    ),
    _entry(
        "generate_report",
        "生成审计报告",
        "generate_report",
        uses_llm=False,
        evidence_behavior="renders_evidence_constrained_report",
        weak_model_notes="只消费已经完成证据约束的结果。",
    ),
    _entry(
        "build_report_inputs",
        "构建质控报告输入",
        "build_report_inputs",
        uses_llm=False,
        evidence_behavior="prepares_chart_qc_report_inputs",
        applicable_method_types=(_CHART_QC,),
        weak_model_notes="仅用于病历质控报告编译。",
    ),
    _entry(
        "compile_chart_qc_report",
        "编译病历质控报告",
        "compile_chart_qc_report",
        uses_llm=False,
        evidence_behavior="renders_chart_qc_report",
        applicable_method_types=(_CHART_QC,),
        weak_model_notes="仅用于病历质控报告编译。",
    ),
    _entry(
        "project_compiler_shadow",
        "同步质控投影",
        "project_compiler_shadow",
        uses_llm=False,
        evidence_behavior="persists_chart_qc_projection",
        applicable_method_types=(_CHART_QC,),
        weak_model_notes="仅用于病历质控工作台兼容。",
    ),
    _entry(
        "persist_finding",
        "保存结果和证据",
        "persist_finding",
        uses_llm=False,
        evidence_behavior="persists_findings_and_evidence_links",
        weak_model_notes="证据链接必须在保存前完成绑定。",
    ),
    _entry(
        "persist_artifact",
        "保存申诉材料",
        "persist_artifact",
        uses_llm=False,
        evidence_behavior="persists_hybrid_artifact_outputs",
        applicable_method_types=(_INSURANCE_APPEAL,),
        weak_model_notes="仅用于复合方法试跑产出的平台文档。",
    ),
    _entry(
        "audit_persist",
        "保存审计记录",
        "audit_persist",
        uses_llm=False,
        evidence_behavior="persists_audit_trace",
        weak_model_notes="用于追踪运行过程，不参与模型推理。",
    ),
    _entry(
        "finalize_run",
        "结束运行",
        "finalize_run",
        uses_llm=False,
        evidence_behavior="finalizes_review_run",
        weak_model_notes="汇总最终状态，不参与模型推理。",
    ),
)

_CATALOG_BY_ID = {entry.capability_id: entry for entry in _CATALOG}


def list_capability_catalog_entries() -> tuple[CapabilityCatalogEntry, ...]:
    return _CATALOG


def get_capability_catalog_entry(capability_id: Optional[str]) -> Optional[CapabilityCatalogEntry]:
    return _CATALOG_BY_ID.get(str(capability_id or "").strip())


def catalog_manifest_errors() -> list[str]:
    errors: list[str] = []
    for entry in _CATALOG:
        if get_pipeline_block_contract(entry.runtime_step) is None:
            errors.append(f"{entry.capability_id}: unknown runtime_step {entry.runtime_step}")
        if not entry.applicable_method_types:
            errors.append(f"{entry.capability_id}: applicable_method_types is empty")
    return errors


def _iter_group_capability_ids(capability_chain: Iterable[dict[str, Any]]) -> Iterable[tuple[str, str]]:
    for group in capability_chain:
        group_id = str((group or {}).get("group_id") or "").strip() or "unknown_group"
        for capability_id in (group or {}).get("capability_ids") or []:
            yield group_id, str(capability_id or "").strip()


def validate_capability_chain_for_method(
    method_type: Optional[str],
    capability_chain: list[dict[str, Any]],
) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    normalized_method = str(method_type or "").strip()
    for group_id, capability_id in _iter_group_capability_ids(capability_chain):
        entry = get_capability_catalog_entry(capability_id)
        if entry is None:
            issues.append(
                {
                    "group_id": group_id,
                    "capability_id": capability_id,
                    "reason": "capability_not_registered",
                }
            )
            continue
        if get_pipeline_block_contract(entry.runtime_step) is None:
            issues.append(
                {
                    "group_id": group_id,
                    "capability_id": capability_id,
                    "reason": "runtime_step_missing",
                }
            )
            continue
        if normalized_method and normalized_method not in entry.applicable_method_types:
            issues.append(
                {
                    "group_id": group_id,
                    "capability_id": capability_id,
                    "reason": "capability_not_suitable_for_method_type",
                }
            )
    return issues


def _group(
    *,
    group_id: str,
    group_label: str,
    capability_ids: list[str],
    status: str,
    reason: str,
) -> dict[str, Any]:
    return {
        "group_id": group_id,
        "group_label": group_label,
        "capability_ids": capability_ids,
        "status": status,
        "reason": reason,
    }


def recommended_capability_chain_for_method(
    method_type: Optional[str],
    *,
    capability_type: Optional[str] = None,
    support_status: Optional[str] = None,
) -> list[dict[str, Any]]:
    if method_type == _CHART_QC:
        return [
            _group(
                group_id="case_preprocessing",
                group_label="病例预处理",
                capability_ids=["parse_pdf", "chunk_documents", "build_document_sections"],
                status="ready",
                reason="先解析、切块并整理病例章节，保证后续质控结果能回到原始病历来源。",
            ),
            _group(
                group_id="chart_qc_assets",
                group_label="质控资产构建",
                capability_ids=["extract_chart_sections", "populate_chart_assets"],
                status="ready",
                reason="病历质控需要结构化章节和质控上下文，以保留既有工作台兼容能力。",
            ),
            _group(
                group_id="clinical_reasoning",
                group_label="质控推理",
                capability_ids=["run_reasoning_units"],
                status="ready",
                reason="按方法草稿中的判断单元执行质控推理。",
            ),
            _group(
                group_id="evidence_binding",
                group_label="证据绑定",
                capability_ids=["retrieve_evidence", "bind_evidence"],
                status="ready",
                reason="把每条质控结果绑定到病例或知识证据，避免无证据结论进入报告。",
            ),
            _group(
                group_id="report_generation",
                group_label="报告生成",
                capability_ids=["generate_report"],
                status="ready",
                reason="把已完成证据约束的结果生成可审计报告。",
            ),
        ]

    if method_type == _MEDICATION:
        return [
            _group(
                group_id="case_preprocessing",
                group_label="病例预处理",
                capability_ids=["parse_pdf", "chunk_documents"],
                status="ready",
                reason="先把病例文档转成可检索文本和切块，后续事实与证据才能引用来源。",
            ),
            _group(
                group_id="facts_extraction",
                group_label="病例事实抽取",
                capability_ids=["extract_patient_facts", "extract_clinical_facts_v1"],
                status="ready",
                reason="用药点评依赖患者事实和临床事实，避免直接从自由文本下结论。",
            ),
            _group(
                group_id="evidence_retrieval",
                group_label="知识检索",
                capability_ids=["pre_retrieve_kb", "retrieve_evidence"],
                status="ready",
                reason="先限定知识库范围并检索证据，为非缺信息结论提供知识依据。",
            ),
            _group(
                group_id="clinical_reasoning",
                group_label="临床推理",
                capability_ids=["run_reasoning_units"],
                status="ready",
                reason="按方法草稿中的判断单元执行用药点评推理。",
            ),
            _group(
                group_id="evidence_binding",
                group_label="证据绑定",
                capability_ids=["bind_evidence"],
                status="ready",
                reason="把病例与知识证据绑定到每条结果，满足证据约束。",
            ),
            _group(
                group_id="report_generation",
                group_label="报告生成",
                capability_ids=["generate_report"],
                status="ready",
                reason="把已绑定证据的结果生成可审计报告。",
            ),
        ]

    if method_type == _FOLLOWUP_PLAN:
        return [
            _group(
                group_id="case_preprocessing",
                group_label="病例预处理",
                capability_ids=["parse_pdf", "chunk_documents"],
                status="ready",
                reason="先把病例文档转成可检索文本和切块，后续随访节点才能引用来源。",
            ),
            _group(
                group_id="facts_extraction",
                group_label="病例事实抽取",
                capability_ids=["extract_patient_facts", "extract_clinical_facts_v1"],
                status="ready",
                reason="随访计划依赖诊断、治疗过程、出院状态和用药信息，避免脱离病例生成计划。",
            ),
            _group(
                group_id="evidence_retrieval",
                group_label="证据检索",
                capability_ids=["pre_retrieve_kb", "retrieve_evidence"],
                status="ready",
                reason="需要定位病例和参考资料中的随访依据，供后续证据绑定使用。",
            ),
            _group(
                group_id="clinical_reasoning",
                group_label="临床推理",
                capability_ids=["run_reasoning_units"],
                status="ready",
                reason="按方法草稿中的判断单元生成随访时点、关注事项和复核建议。",
            ),
            _group(
                group_id="evidence_binding",
                group_label="证据绑定",
                capability_ids=["bind_evidence"],
                status="ready",
                reason="把病例证据绑定到每条随访事项，满足证据约束。",
            ),
            _group(
                group_id="report_generation",
                group_label="报告生成",
                capability_ids=["generate_report"],
                status="ready",
                reason="把已绑定证据的随访事项生成可审计报告。",
            ),
        ]

    if method_type == _INSURANCE_APPEAL or capability_type == "hybrid_method":
        return [
            _group(
                group_id="type_registry",
                group_label="类型登记",
                capability_ids=[],
                status="ready",
                reason="医保申诉已经进入复合方法目录，可用于预览和方法选择。",
            ),
            _group(
                group_id="hybrid_bundle_contract",
                group_label="复合运行包契约",
                capability_ids=[],
                status="ready",
                reason="运行包需要同时约束脚本扫描、政策依据、证据附录和申诉正文输出。",
            ),
            _group(
                group_id="script_compatibility",
                group_label="脚本兼容扫描",
                capability_ids=[],
                status="ready",
                reason="试跑判定会检查复合运行包已声明脚本兼容扫描要求，避免脚本绕过证据和审计约束。",
            ),
            _group(
                group_id="policy_dependency",
                group_label="政策依据依赖",
                capability_ids=[],
                status="ready",
                reason="试跑判定会要求非缺信息申诉结果绑定可审计的医保政策依据。",
            ),
            _group(
                group_id="artifact_outputs",
                group_label="申诉材料输出",
                capability_ids=[],
                status="ready",
                reason="试跑判定会检查申诉正文、证据附录和结构化问题点是否按契约生成。",
            ),
            _group(
                group_id="publish_runtime",
                group_label="试跑与发布路径",
                capability_ids=[],
                status="planned",
                reason="复合方法试跑判定已开放；发布仍等待后续版本接入生产门禁。",
            ),
        ]

    if method_type:
        status = "missing" if support_status == "candidate" else "planned"
        return [
            _group(
                group_id="type_registry",
                group_label="类型登记",
                capability_ids=[],
                status="ready",
                reason="当前方法类型已经进入开放目录，可用于预览和选择。",
            ),
            _group(
                group_id="authoring_runtime",
                group_label="创作运行路径",
                capability_ids=[],
                status=status,
                reason="当前只开放预览层，试跑前还需要对应运行能力包。",
            ),
            _group(
                group_id="publish_runtime",
                group_label="试跑与发布路径",
                capability_ids=[],
                status=status,
                reason="试跑和发布尚未开放，避免把草稿类型误认为可上线方法。",
            ),
        ]

    return [
        _group(
            group_id="type_confirmation",
            group_label="方法类型确认",
            capability_ids=[],
            status="missing",
            reason="需要先确认方法类型，系统才能推荐对应能力链。",
        ),
    ]


__all__ = [
    "CapabilityCatalogEntry",
    "catalog_manifest_errors",
    "get_capability_catalog_entry",
    "list_capability_catalog_entries",
    "recommended_capability_chain_for_method",
    "validate_capability_chain_for_method",
]
