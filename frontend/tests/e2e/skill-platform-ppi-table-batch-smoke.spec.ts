import { expect, test, type Page, type Route } from "@playwright/test";
import { loadE2EEnv } from "./test-env";

const frontendDir = process.cwd();
const env = loadE2EEnv(frontendDir);
const corsHeaders = {
  "Access-Control-Allow-Origin": env.baseUrl,
  "Access-Control-Allow-Headers": "Authorization, Content-Type, X-User-Id, If-None-Match",
  "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
  "Access-Control-Expose-Headers": "ETag, Content-Disposition, Cache-Control, Content-Type, Content-Length",
};

function envelope<T>(data: T) {
  return {
    success: true,
    data,
    error: null,
  };
}

async function fulfillJson(route: Route, status: number, payload: unknown): Promise<void> {
  await route.fulfill({
    status,
    headers: {
      ...corsHeaders,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
}

async function fulfillOptions(route: Route): Promise<boolean> {
  if (route.request().method() !== "OPTIONS") return false;
  await route.fulfill({ status: 204, headers: corsHeaders });
  return true;
}

async function mockApiCors(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/**`, async (route) => {
    if (await fulfillOptions(route)) return;
    await route.fallback();
  });
}

async function mockAuthMe(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/auth/me`, async (route) => {
    if (await fulfillOptions(route)) return;
    await fulfillJson(route, 200, envelope({
      user_id: env.adminUsername,
      username: env.adminUsername,
      display_name: "Playwright Admin",
      role: "admin",
      access_profile: "standard",
    }));
  });
}

async function mockFeatureFlags(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/features`, async (route) => {
    if (await fulfillOptions(route)) return;
    await fulfillJson(route, 200, {
      chat: true,
      chat_artifacts: true,
      mcp: false,
      skill_studio: true,
      studio_max_files: 8,
      scheduler: false,
      system_kb_tab: true,
      product_registry_v1: true,
      product_registry_llm_intent: false,
      clinical_table_batch: true,
      launch_input_validator: false,
      launch_contract_v2_infer: false,
      selected_skill_snapshot_v1: false,
      retry_inherit_snapshot: false,
    });
  });
}

function ppiTableBatchProduct() {
  return {
    product_id: "clinical_table_batch_review",
    title: "PPI 表格批量点评",
    description: "面向 Excel/CSV 处方表的 PPI 五维规则筛查 Pilot。",
    review_type: "ppi_medication_review",
    method_type: "medication_analysis_case_review",
    domain_variant: "ppi_medication_review",
    runtime_adapter: "clinical_table_batch",
    skill_scope: "case",
    execution_profile: "medical_strict",
    facts_contract_preset: "ppi_prescription_facts_v1",
    section_schema_preset: null,
    report_template_preset: "table_batch_report_v1",
    accepts_file_types: ["xlsx", "xls", "csv"],
    needs_kb_docs: true,
    needs_rule_assets: true,
    generates_rule_assets: false,
    uses_legacy_rule_reasoner: false,
    needs_case_pdf: false,
    support_status: "pilot",
    pilot_signoff_required: true,
    canonical_creation_url: "/skill-studio/ai-create?product_id=clinical_table_batch_review",
    missing_capabilities: [],
    available: true,
    coming_soon: false,
    capability_bundle: {
      product_id: "clinical_table_batch_review",
      runtime_adapter: "clinical_table_batch",
    },
  };
}

function ppiTableBatchPlan() {
  return {
    user_intent: "PPI 表格批量点评",
    recommendation: {
      product_id: "clinical_table_batch_review",
      review_type: "ppi_medication_review",
      method_type: "medication_analysis_case_review",
      domain_variant: "ppi_medication_review",
      runtime_adapter: "clinical_table_batch",
      confidence: 1,
      rationale: "hint-based draft; LLM-based intent resolution is not enabled yet",
      suggested_capability_bundle: {
        product_id: "clinical_table_batch_review",
        runtime_adapter: "clinical_table_batch",
      },
    },
    confirmation_questions: [
      {
        id: "table_sheet_name",
        required: true,
        answer_type: "text",
        question: "请确认处方表所在 sheet 名称。",
      },
      {
        id: "table_column_mapping",
        required: true,
        answer_type: "column_mapping",
        question: "请确认患者 ID、药品名称、剂量、频次和诊断列映射。",
      },
    ],
    unsupported_segments: [],
    risk_level: "low",
    missing_capabilities: [],
    fallback_plan: null,
    plan_schema_version: "skill_creation_plan/v1",
  };
}

async function mockSkillPlatform(page: Page, captures: { dryRuns: unknown[]; drafts: unknown[] }): Promise<void> {
  await page.route(`${env.apiBaseUrl}/skill-platform/products`, async (route) => {
    if (await fulfillOptions(route)) return;
    await fulfillJson(route, 200, envelope({
      items: [ppiTableBatchProduct()],
      total: 1,
    }));
  });

  await page.route(`${env.apiBaseUrl}/skill-platform/dry-run`, async (route) => {
    if (await fulfillOptions(route)) return;
    captures.dryRuns.push(route.request().postDataJSON());
    await fulfillJson(route, 200, envelope({ plan: ppiTableBatchPlan() }));
  });

  await page.route(`${env.apiBaseUrl}/skill-platform/drafts`, async (route) => {
    if (await fulfillOptions(route)) return;
    captures.drafts.push(route.request().postDataJSON());
    await fulfillJson(route, 200, envelope({
      skill_id: "skill-ppi-table-draft",
      skill_version_id: "version-ppi-table-draft",
      plan: ppiTableBatchPlan(),
    }));
  });
}

async function mockCreatedSkillEditor(page: Page): Promise<void> {
  const skill = {
    skill_id: "skill-ppi-table-draft",
    skill_name: "PPI 表格批量点评",
    skill_code: "clinical_table_batch_review-draft-playwright",
    skill_category: "medication_analysis",
    applicable_review_type: "ppi_medication_review",
    status: "draft",
    execution_profile: "medical_strict",
    runtime_adapter: "clinical_table_batch",
    skill_scope: "case",
    capability_type: "medication_analysis",
    created_at: "2026-05-10T00:00:00Z",
    updated_at: "2026-05-10T00:00:00Z",
    current_version: "draft",
    package_id: "canonical-ppi-table-batch-package",
  };
  const version = {
    skill_version_id: "version-ppi-table-draft",
    skill_id: "skill-ppi-table-draft",
    package_id: "canonical-ppi-table-batch-package",
    version_label: "draft",
    skill_scope: "case",
    capability_type: "medication_analysis",
    skill_kind: "package",
    domain_engine: "clinical",
    capability_family: "medication_analysis",
    clinical_intent: "PPI 表格批量点评",
    logic_notes: "package-backed clinical_table_batch draft",
    contraindication_notes: "",
    input_schema: {},
    output_schema: {},
    section_schema: null,
    facts_contract: { contract_id: "ppi_prescription_facts_v1" },
    report_template: { template_id: "table_batch_report_v1" },
    authoring_meta: { pilot_status: "pilot" },
    rule_templates: [],
    risk_mapping_rules: [],
    compiled_dsl: { dsl_schema_version: "clinical_table_batch_compiled_dsl/v1", rules: [] },
    validation_messages: [],
    is_published: false,
    created_at: "2026-05-10T00:00:00Z",
    runtime_mode: "default",
    runtime_adapter: "clinical_table_batch",
    runtime_status: "draft",
    skill_config: {
      run_contract: {
        needs_case: true,
        supports_case_upload: true,
        needs_data_source: false,
        needs_kb_selector: true,
        needs_rule_selector: true,
      },
    },
    launch_contract: {
      mode: "job",
      result_surface: "table_batch_report",
      accepts_file_types: ["xlsx", "xls", "csv"],
      needs_kb_docs: true,
      needs_rule_assets: true,
    },
    entry_shell_policy: "case_workspace",
    preferred_entry_shell: "case_workspace",
  };
  const pkg = {
    package_id: "canonical-ppi-table-batch-package",
    owner_user_id: "system",
    source_type: "repo_canonical_method_package",
    source_ref: "chart_platform/method_packages/ppi_table_batch_v1",
    pack_format: "clinical_method_bundle",
    import_status: "staged",
    compatibility_status: "compatible",
    manifest_json: {
      package_hash: "sha256:playwright",
      portable_schema_version: "portable-skill-package/v2",
    },
    created_at: "2026-05-10T00:00:00Z",
    updated_at: "2026-05-10T00:00:00Z",
  };

  await page.route(`${env.apiBaseUrl}/skills/skill-ppi-table-draft`, async (route) => {
    if (await fulfillOptions(route)) return;
    await fulfillJson(route, 200, envelope(skill));
  });
  await page.route(`${env.apiBaseUrl}/skills/skill-ppi-table-draft/versions`, async (route) => {
    if (await fulfillOptions(route)) return;
    await fulfillJson(route, 200, envelope([version]));
  });
  await page.route(`${env.apiBaseUrl}/skills/packages/canonical-ppi-table-batch-package`, async (route) => {
    if (await fulfillOptions(route)) return;
    await fulfillJson(route, 200, envelope(pkg));
  });
}

test.describe("PPI table-batch ProductRegistry UI smoke", () => {
  test("previews and creates a package-backed clinical_table_batch draft without LLM intent routing", async ({ page }) => {
    const captures: { dryRuns: unknown[]; drafts: unknown[] } = { dryRuns: [], drafts: [] };
    await mockApiCors(page);
    await mockAuthMe(page);
    await mockFeatureFlags(page);
    await mockSkillPlatform(page, captures);
    await mockCreatedSkillEditor(page);

    await page.goto("/skill-studio/ai-create?from=studio-start&product_id=clinical_table_batch_review");

    await expect(page.getByText("ProductRegistry 未启用")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "按描述匹配" })).toHaveCount(0);
    await expect(page.getByText("ProductRegistry V1")).toBeVisible();
    await expect(page.getByText("PPI 表格批量点评")).toBeVisible();
    await expect(page.getByText("product: clinical_table_batch_review")).toBeVisible();
    await expect(page.getByText("runtime: clinical_table_batch")).toBeVisible();
    await expect(page.getByText("input: xlsx, xls, csv")).toBeVisible();

    const ppiCard = page.getByTestId("product-option-clinical_table_batch_review");

    await ppiCard.getByRole("button", { name: "预览三轴", exact: true }).click();
    await expect(ppiCard).toContainText("review: ppi_medication_review");
    await expect(ppiCard).toContainText("method: medication_analysis_case_review");
    await expect(ppiCard).toContainText("runtime: clinical_table_batch");
    await expect(ppiCard.getByRole("button", { name: "补全确认" })).toBeDisabled();

    await ppiCard.getByLabel(/请确认处方表所在 sheet 名称/).fill("处方点评工作表");
    await ppiCard.getByLabel("患者 ID *").fill("序号");
    await ppiCard.getByLabel("药品名称 *").fill("通用名称");
    await ppiCard.getByLabel("剂量").fill("单次剂量");
    await ppiCard.getByLabel("频次").fill("频次");
    await ppiCard.getByLabel("诊断").fill("诊断");
    await ppiCard.getByRole("button", { name: "创建这个 skill" }).click();

    await expect.poll(() => captures.dryRuns.length).toBe(1);
    await expect.poll(() => captures.drafts.length).toBe(1);
    expect(captures.dryRuns[0]).toEqual({
      intent: "PPI 表格批量点评",
      hint: { product_id: "clinical_table_batch_review" },
    });
    expect(captures.drafts[0]).toEqual({
      intent: "PPI 表格批量点评",
      hint: { product_id: "clinical_table_batch_review" },
      confirmation_answers: {
        table_sheet_name: "处方点评工作表",
        table_column_mapping: {
          patient_id: "序号",
          "medications.raw_name": "通用名称",
          "medications.dose": "单次剂量",
          "medications.frequency": "频次",
          diagnoses: "诊断",
        },
      },
    });
    await expect(page.getByText(/已根据 ProductRegistry 创建 PPI 表格批量点评 draft/)).toBeVisible();
    await expect(page).toHaveURL(/skill=skill-ppi-table-draft/);
  });
});
