# ProductRegistry + Creator Skeleton Contract

> 状态：**aligned-with-TermsLock-v1（第 21 轮 scope-map 收口，2026-05-09）**
> 日期：2026-05-09
> 来源：第 15 轮 codex review P0-3 — "Skill Creator / 产品能力矩阵仍被推后，会继续变成手工 PPI vertical"
> 依赖：runtime_adapter 注册（Step 0'）+ LaunchContract v2 + SelectedSkillSnapshot v1
>
> ⚠️ **第 16 轮 reviewer 锁定 + 第 17 轮 TermsLock-lint pass**：本文档**受 `_TermsLock-v1.md` 约束**。
> - **三轴语义**（TermsLock §1）：PPI table batch 三轴 = review_type=`ppi_medication_review` / **method_type=`medication_analysis_case_review`**（不是 `ppi_medication_review`，会撞 canonical_method_types() 语义）/ domain_variant=`ppi_medication_review` / runtime_adapter=`clinical_table_batch` / product_id=`clinical_table_batch_review`。**第 17 轮已修正正文 §2.1 / §2.2 PPI 行**。
> - **ProductTypeSelector 接管**（TermsLock §5）：v3 范围内 ProductTypeSelector hardcoded OPTIONS **保留不动**；新 ProductRegistry 仅供 Creator stub 消费；Phase E 才迁移
> - **dry-run planner stub**（TermsLock §9）：V1 stub **不**接受 free text intent；必须传 hint.product_id；正文 §3.2 hardcoded "PPI"/"处方" 关键词识别作废
> - **LaunchContract 字段名**（TermsLock §2）：正文 ProductEntry 用 `needs_kb_docs` / `needs_rule_assets` / `generates_rule_assets` / `uses_legacy_rule_reasoner` / `needs_case_pdf`；不再用历史名 `needs_kb` / `needs_rules` / `requires_rule_assets`

---

## §1 目的

**事实约束**：v3 plan 范围本来包括"Skill 平台用户面收束 + Creator 编译器化"（plan §1 北极星），且第 10 轮 P1-A 决策"Creator 骨架前置到 Phase C"，但 Implementation-Order MRS 又把 Creator 完善排除在外（Implementation-Order.md:167）。

→ 如果不写这份契约，PPI table batch 会沦为**手工实现的 vertical**，不解决用户原始诉求"下次创建 skill 仍搞不清平台能力"。

reviewer 关键判断：
> "PPI 可以作为 driving case，但不能让平台能力建在它之后。Creator skeleton（capability matrix + dry-run planner）必须前置到 PPI 实施前。"

本契约钉死：
- ProductRegistry schema 与运行时
- Creator skeleton 最小可用版本（capability matrix + dry-run planner stub）
- PPI 作为第一个 Creator consumer 的回归路径
- 三轴（review_type / runtime_adapter / product_id）在 Registry 中的独立性

---

## §2 ProductRegistry schema（v1）

### 2.1 ProductEntry dataclass

```python
@dataclass(frozen=True)
class ProductEntry:
    product_id: str                       # 用户产品 ID（如 "clinical_table_batch_review"；TermsLock §1）
    label_zh: str                         # UI 显示名（如 "PPI 表格规则筛查 Pilot"）
    label_en: str
    short_description: str

    # 三轴 + domain_variant（TermsLock §1.2 SSOT，与 registry.py canonical 字段一一对齐）
    review_type: str                      # 业务广义类型（如 "ppi_medication_review"）；前端选择/UI 分组
    method_type: str                      # canonical_method_types() 用的 method（如 "medication_analysis_case_review"）；
                                          # 必须 == registry.py 的 method_type 才会被 canonical_method_types() 识别（registry.py:436）
    domain_variant: Optional[str]         # 业务子类（如 "ppi_medication_review"）；canonical method 可为空
    runtime_adapter: str                  # 输入形态（如 "clinical_table_batch"）；route_input_kind 分流

    skill_scope: Literal["case", "general"]
    execution_profile: str

    # capability 声明（LaunchContract v2 派生口径，TermsLock §2.1）
    facts_contract_preset: Optional[str]
    section_schema_preset: Optional[str]
    report_template_preset: Optional[str]
    accepts_file_types: tuple[str, ...]
    needs_kb_docs: bool
    needs_rule_assets: bool
    generates_rule_assets: bool
    uses_legacy_rule_reasoner: bool
    needs_case_pdf: bool

    # 状态与门槛
    support_status: Literal["supported", "pilot", "planned", "missing"]
    pilot_signoff_required: bool          # Pilot → supported 的临床签核要求
    enabled_feature_flag: Optional[str]
    canonical_creation_url: str
    canonical_maintenance_url_template: str
    missing_capabilities: tuple[str, ...]

    # 审计
    registry_version: int = 1
    last_verified_at: Optional[date] = None
    owner: Optional[str] = None

    def assert_three_axis_consistent(self) -> None:
        """与 registry.py canonical_method_types() 对齐校验（TermsLock §1.2）。

        canonical_method_types() 要求 review_type == method_type；
        domain_variant 单独承载业务变体（PPI 等）。
        """
        from app.services.skill_normalizer.registry import get_registry_entry
        canon = get_registry_entry(self.review_type)
        assert canon is not None, f"review_type {self.review_type!r} not in registry.py"
        assert canon.method_type == self.method_type, (
            f"method_type drift: registry says {canon.method_type}, "
            f"product entry says {self.method_type}"
        )
        assert (canon.domain_variant or None) == (self.domain_variant or None), (
            f"domain_variant drift: registry says {canon.domain_variant}, "
            f"product entry says {self.domain_variant}"
        )
```

### 2.2 V1 Registry entries（PPI driving case + 8 个占位）

| product_id | review_type | method_type | domain_variant | runtime_adapter | status | flag |
|---|---|---|---|---|---|---|
| chart_qc_case_review | chart_qc_case_review | chart_qc_case_review | null | clinical_case | supported | - |
| medication_analysis_case_review | medication_analysis_case_review | medication_analysis_case_review | null | clinical_case | supported | - |
| **clinical_table_batch_review**（PPI）| **ppi_medication_review** | **medication_analysis_case_review** ⚠️ | **ppi_medication_review** | **clinical_table_batch** | **pilot** | FEATURE_CLINICAL_TABLE_BATCH |
| insurance_appeal | insurance_appeal | insurance_appeal | null | clinical_case | pilot | - |
| followup_plan | followup_plan | followup_plan | null | clinical_case | planned | - |
| insurance_audit | insurance_audit | insurance_audit | null | clinical_case | planned | - |
| clinical_pathway_review | clinical_pathway_review | clinical_pathway_review | null | clinical_case | planned | - |
| custom_clinical_method | custom_clinical_method | custom_clinical_method | null | clinical_case | planned | - |
| personalized_medication_plan | personalized_medication_plan | personalized_medication_plan | null | clinical_case | planned | - |

**⚠️ PPI 行三轴细节**（TermsLock §1.2 SSOT）：
- product_id=`clinical_table_batch_review`
- method_type=`medication_analysis_case_review`（canonical_method_types() registry semantic 必须 review_type==method_type，所以 PPI 的 method_type 用通用 `medication_analysis_case_review`）
- review_type=`ppi_medication_review`
- domain_variant=`ppi_medication_review`
- runtime_adapter=`clinical_table_batch`

**第 15 轮 P2-11 关键修正**：reviewer 指出"product_id=clinical_table_batch_review 太像 input shape"。本轮接受这个观察，但**保留命名**——理由：抗凝表格批量、检验表格批量都会有自己 product_id（如 `anticoagulation_table_batch_review`），各自 review_type / domain_variant 不同。三轴独立通过 (review_type / domain_variant / runtime_adapter / product_id) 区分，product_id 沿用现有命名约定。

### 2.3 fail-closed 规则

- `missing_capabilities` 非空 → 不允许 published runnable skill
- `support_status: planned` → UI 显示但不可创建
- `support_status: missing` → UI 隐藏（除非 admin 模式）
- `pilot_signoff_required=true` 且未签核 → UI 强制 Pilot banner + 报告水印
- feature_flag 关闭 → blocked

---

## §3 Creator Skeleton 最小可用版本

### 3.1 SkillCreationPlan dataclass（V1 stub）

```python
@dataclass
class SkillCreationPlan:
    plan_schema_version: str = "v1"
    user_intent: str                      # 用户描述（自然语言）

    # Creator 推荐（三轴）
    recommendation: ProductRecommendation

    # 决策协议
    confirmation_questions: list[ConfirmationQuestion]
    unsupported_segments: list[UnsupportedSegment]
    risk_level: Literal["low", "medium", "high"]
    missing_capabilities: list[str]
    fallback_plan: Optional[FallbackPlan]


@dataclass
class ProductRecommendation:
    # 三轴 + domain_variant（与 ProductEntry / TermsLock §1.2 对齐）
    product_id: str
    review_type: str
    method_type: str
    domain_variant: Optional[str]
    runtime_adapter: str
    confidence: float                     # 0.0-1.0
    rationale: str
    suggested_capability_bundle: dict     # facts_contract / report_template 等
```

### 3.2 dry-run planner stub（C.4/C.5）

V1 stub **不接 LLM**，仅做：
- capability matrix 查询（按 product_id 反查 registry）
- 字段完整性校验（missing_capabilities）
- 三轴一致性校验（method_type / runtime_adapter / product_id 互斥）

```python
def dry_run_skill_plan(intent: str, hint: Optional[dict] = None) -> SkillCreationPlan:
    """V1 stub：不接 LLM；TermsLock §9 锁定——必须传 hint.product_id，不接受 free text intent"""
    if not hint or not hint.get("product_id"):
        raise PlannerHintRequired(
            "V1 stub requires hint.product_id. "
            "Free-text intent resolution is V2/Phase E only (LLM-based)."
        )

    product = product_registry.get(hint["product_id"])
    if product is None:
        raise PlannerHintInvalid(f"unknown product_id: {hint['product_id']!r}")

    return SkillCreationPlan(
        user_intent=intent,                # 仅作为审计记录写入 plan，不参与决策
        recommendation=ProductRecommendation(
            product_id=product.product_id,
            review_type=product.review_type,
            method_type=product.method_type,
            domain_variant=product.domain_variant,
            runtime_adapter=product.runtime_adapter,
            confidence=1.0,                # hint 模式 confidence=1
            rationale="hint-based",
            suggested_capability_bundle=_derive_capability_bundle(product),
        ),
        confirmation_questions=[],
        unsupported_segments=[],
        risk_level="low",
        missing_capabilities=list(product.missing_capabilities),
        fallback_plan=None,
    )
```

V2 启用 LLM intent resolution（Phase E）；V1 决不能 hardcode 关键词识别（PPI / 处方等），那是 vertical 路径，会绕过 ProductRegistry。

### 3.3 PPI 作为 first consumer 的回归路径

Step 0' 只验证 Creator stub 能生成计划并写入测试 fixture / 未发布草稿；**不**发布真实 `ppi_table_batch_v1` demo skill。Step 4 进入 PPI vertical 实施时，真实 `ppi_table_batch_v1` 必须**走 Creator 路径**创建或升级（不是 hardcoded build）：

```python
# Step 4 PPI vertical 起步（不是手工 build）
plan = dry_run_skill_plan(
    intent="PPI 表格规则筛查 Pilot",
    hint={"product_id": "clinical_table_batch_review"},
)
skill = create_skill_from_plan(plan, publish=False)  # Creator 转换为 skill_versions / authoring_bundle_json
# Step 4 parser/engine/preset 就绪后再 publish / upgrade 为真实 pilot skill
```

**作用**：
- 验证 Registry V1 entries 完整（PPI 字段全在）
- 验证 Creator stub 能正确派生三轴
- 验证 SkillCreationPlan 写入 authoring_bundle_json 与 SelectedSkillSnapshot v1 §4.1 一致
- 暴露平台能力缺口（如 Creator 缺某字段而 PPI 需要）

---

## §4 触面清单

### 4.1 写入触面

| # | 文件 | 改动 |
|---|---|---|
| W1 | `backend/app/services/skill_normalizer/product_registry.py` | 新建 ProductRegistry + ProductEntry dataclass |
| W2 | `backend/app/services/skill_normalizer/product_registry_v1.py` | 注册 9 个 V1 entry |
| W3 | `backend/app/services/skill_normalizer/skill_creation_plan.py` | 新建 SkillCreationPlan + ProductRecommendation dataclass |
| W4 | `backend/app/services/skill_normalizer/dry_run_planner.py` | 新建 V1 stub planner（无 LLM）|
| W5 | `backend/app/services/skill_normalizer/create_skill_from_plan.py` | 新建：plan → skill_versions / authoring_bundle_json |
| W6 | `backend/app/api/v1/skill_platform.py` | GET /api/v1/skill-platform/products + POST /api/v1/skill-platform/dry-run |
| W7 | `frontend/src/lib/api.ts` | 加 ProductEntry / SkillCreationPlan types |
| W8 | `frontend/src/components/skill-creator/` | UI（V1 stub 仅展示 dry-run 结果）|

### 4.2 测试触面

| # | 文件 | 改动 |
|---|---|---|
| T1 | `tests/contracts/test_product_registry_v1.py` | 9 个 entry 字段完整性 |
| T2 | `tests/contracts/test_three_axis_independence.py` | 三轴正交：构造 (method_type, runtime_adapter, product_id) 全组合，registry 内一致 |
| T3 | `tests/integration/test_ppi_via_creator.py` | PPI 走 dry_run_skill_plan + create_skill_from_plan 写入测试 fixture / 未发布草稿；真实 pilot publish 留到 Step 4 |
| T4 | `tests/integration/test_second_vertical_dry_run.py` | 抗凝 / 检验 vertical 用 dry_run_skill_plan 测三轴可复用 |

---

## §5 land 前 reviewer 审查重点

1. **product_id 命名约定**：`{business}_{input_shape}_{review}` 模式（如 `clinical_table_batch_review` / `anticoagulation_table_batch_review`）是否会让用户困惑；是否换 `pharmacy_prescription_table_screening` 等业务化命名
2. **Creator V1 stub 是否够用**：无 LLM、仅 `hint.product_id` 是否能验证三轴；Phase E 启用 LLM 时是否需要 schema 演进
3. **PPI 走 Creator 路径的额外成本**：Step 4 不再 hardcoded build，先走 dry_run + create_skill_from_plan，再接真实 parser/engine/preset，估时 +0.5-1 天，但可暴露平台缺口；Step 0' 不得提前发布真实 PPI demo skill
4. **Registry vs capability_catalog 的关系**：Registry 是产品维度；capability_catalog 是 graph step 维度；两者职责分层是否清晰（v3 plan §4.3 已有）
5. **second vertical 测试**：抗凝 / 检验 vertical 仅在 T4 中 stub 验证三轴；真实抗凝 / 检验 product 实施在 v3 范围外

---

## §6 不在范围

- LLM intent resolution（Phase E）
- Creator UI 完整版（Phase E）
- 5 个真实需求 LLM 验收（Phase E）
- 抗凝 / 检验 / 营养评估 vertical 实施（Phase G）
- Registry 持久化（V1 hardcoded in Python；V2 considering DB）
