import { expect, test, type Page, type Route } from "@playwright/test";
import { loadE2EEnv } from "./test-env";

type ApiEnvelope<T> = {
  success: boolean;
  data: T;
  error: null;
};

const frontendDir = process.cwd();
const env = loadE2EEnv(frontendDir);
const corsHeaders = {
  "Access-Control-Allow-Origin": env.baseUrl,
  "Access-Control-Allow-Headers": "Authorization, Content-Type, X-User-Id, If-None-Match",
  "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
  "Access-Control-Expose-Headers": "ETag, Content-Disposition, Cache-Control, Content-Type, Content-Length",
};

function envelope<T>(data: T): ApiEnvelope<T> {
  return {
    success: true,
    data,
    error: null,
  };
}

async function fulfillJson(route: Route, status: number, data: unknown): Promise<void> {
  await route.fulfill({
    status,
    headers: {
      ...corsHeaders,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(data),
  });
}

async function mockApiCors(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/**`, async (route) => {
    if (route.request().method() !== "OPTIONS") {
      await route.fallback();
      return;
    }
    await route.fulfill({
      status: 204,
      headers: corsHeaders,
    });
  });
}

async function mockAuthMe(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/auth/me`, async (route) => {
    await fulfillJson(route, 200, envelope({
      user_id: env.adminUsername,
      username: env.adminUsername,
      display_name: "Playwright Admin",
      role: "admin",
    }));
  });
}

async function mockSkills(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/skills*`, async (route) => {
    await fulfillJson(route, 200, envelope([
      {
        skill_id: "chart-qc-skill",
        skill_name: "住院病历质控",
        skill_code: "chart_qc_demo",
        skill_category: "医疗质控",
        skill_scope: "case",
        capability_type: "chart_qc",
        runtime_adapter: "clinical_case",
        execution_profile: "medical_strict",
        status: "published",
        current_version: "v1.0",
        published_version: "v1.0",
        visibility_scope: "user",
        can_run: true,
        updated_at: "2026-05-01T10:00:00Z",
      },
    ]));
  });
}

async function mockKbDocuments(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/kb/documents*`, async (route) => {
    await fulfillJson(route, 200, envelope([]));
  });
}

async function mockChartPresets(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/chart-studio/presets`, async (route) => {
    await fulfillJson(route, 200, envelope({
      section_presets: [],
      facts_presets: [],
      report_presets: [],
    }));
  });
}

async function mockNormalizerFixtures(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/skill-normalize/fixtures`, async (route) => {
    await fulfillJson(route, 200, envelope([
      {
        fixture_id: "fixture-medication",
        title: "用药点评样例",
        scenario_kind: "canonical_case",
        category: "用药点评",
        status: "ready",
        compliance_notice: "合成样例",
      },
    ]));
  });
}

async function mockNormalizerPreview(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/skill-normalize/preview`, async (route) => {
    await fulfillJson(route, 200, envelope({
      draft_id: "draft-medication",
      skill_id: "skill-medication",
      preview: {
        trigger_conditions: ["住院患者存在用药医嘱"],
        judgment_points: ["检查用药是否有明确适应证"],
        required_sections: ["入院记录", "医嘱", "病程记录"],
        output_format: "列出问题点、触发条件、证据段落和建议动作。",
        evidence_requirement: "每条非缺信息结论必须关联病例证据和知识证据。",
        degraded_markers: [],
      },
      warnings: [],
      method_readiness: {
        method_type: "medication_analysis_case_review",
        method_type_label: "用药点评",
        domain_variant: null,
        domain_variant_label: null,
        legacy_review_type: "medication_analysis_case_review",
        support_status: "v2_mvp_supported",
        publish_gate: "after_dryrun",
        publish_allowed_now: false,
        publish_blocked_reason: "awaiting_dryrun",
        facts_contract_id: "generic_clinical_facts_contract_v1",
        facts_contract_label: "通用临床事实契约",
        capability_chain: [
          {
            group_id: "facts",
            group_label: "病例事实抽取",
            capability_ids: ["病例事实"],
            status: "ready",
          },
        ],
        evidence_policy_summary: "用药点评结论需要同时覆盖病例证据和知识证据。",
        weak_model: {
          status: "pass",
          reasons: [],
          suggested_actions: [],
        },
        llm_budget_estimate: {
          preprocessing_calls: 1,
          reasoning_calls: 1,
          reporting_calls: 1,
        },
        next_action: {
          code: "run_dryrun",
          label: "完成试跑验证",
        },
        warnings: [],
      },
      mapping_coverage: {
        section_roles_mapped: [],
        fact_paths_mapped: [],
        section_roles_missing: [],
        fact_paths_missing: [],
      },
      publishable: true,
      applicable_review_type: "medication_analysis_case_review",
      review_type_source: "auto_inferred",
      candidate_review_types: [],
      needs_review_type_confirmation: false,
    }));
  });
}

function methodRunAssertion(status: "succeeded" | "failed", blockingReasons: string[]) {
  return {
    assertion_version: 1,
    run_id: "run-medication",
    skill_id: "skill-medication",
    skill_version_id: "version-medication",
    task_archetype: "medication_analysis_case_review",
    run_status: status === "succeeded" ? "success" : "queued",
    status,
    final_outcome: status === "succeeded" ? "normal" : "blocked",
    finding_count: status === "succeeded" ? 1 : 0,
    non_insufficient_finding_count: status === "succeeded" ? 1 : 0,
    evidence_link_count: status === "succeeded" ? 2 : 0,
    findings_without_patient_evidence_count: 0,
    findings_without_required_knowledge_evidence_count: 0,
    fallback_only: false,
    llm_call_count_estimated: null,
    llm_call_count_actual: 1,
    llm_attempt_count_actual: 1,
    budget_exceeded: false,
    derived_status_breakdown: {
      pass: status === "succeeded" ? 1 : 0,
      warning: 0,
      failed: 0,
      insufficient_info: 0,
      blocked: status === "succeeded" ? 0 : 1,
    },
    blocking_reasons: blockingReasons,
    next_action: {
      code: status === "succeeded" ? "approve" : "rerun",
      label: status === "succeeded" ? "确认试跑通过" : "等待试跑完成",
    },
  };
}

async function mockNormalizerDryrun(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/skill-normalize/dryrun`, async (route) => {
    await fulfillJson(route, 200, envelope({
      run_id: "run-medication",
      run_purpose: "authoring_dryrun",
      status: "queued",
      findings_count: 1,
      method_run_assertion: methodRunAssertion("failed", ["run_not_completed"]),
    }));
  });

  await page.route(`${env.apiBaseUrl}/skill-normalize/dryrun-assertion`, async (route) => {
    await fulfillJson(route, 200, envelope(methodRunAssertion("succeeded", [])));
  });
}

async function mockReviewDetail(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/skill-runs/run-medication/case-detail`, async (route) => {
    await fulfillJson(route, 200, envelope({
      run_id: "run-medication",
      case_name: "用药点评样例",
      patient_id_masked: "P-001",
      review_types: ["medication_analysis_case_review"],
      status: "success",
      final_outcome: "normal",
      overall_summary: "已完成样例试跑。",
      model_info: "mock",
      skill_versions_used: ["version-medication"],
      findings: [
        {
          finding_id: "finding-1",
          finding_type: "medication_issue",
          conclusion_text: "存在需要关注的用药问题",
          risk_level: "medium",
          reasoning_path: "基于医嘱与指南证据完成判断。",
          recommendation: "建议药师复核。",
        },
      ],
      doctor_report: {
        summary: {
          critical: 0,
          issue: 1,
          needs_plan: 0,
          ok: 0,
          insufficient: 0,
        },
        items: [
          {
            finding_id: "finding-1",
            problem: "存在需要关注的用药问题",
            risk_level: "medium",
            reason: "基于医嘱与指南证据完成判断。",
            recommendation: "建议药师复核。",
          },
        ],
        markdown: "",
      },
    }));
  });
}

async function mockCommonApi(page: Page): Promise<void> {
  await mockApiCors(page);
  await mockAuthMe(page);
  await mockSkills(page);
  await mockKbDocuments(page);
  await mockChartPresets(page);
  await mockNormalizerFixtures(page);
  await mockNormalizerPreview(page);
  await mockNormalizerDryrun(page);
  await mockReviewDetail(page);
}

async function expectNoDeveloperTerminology(page: Page): Promise<void> {
  for (const term of [
    "Phase 1",
    "Phase 1 主作者路径",
    "旧 review type",
    "旧接口",
    "applicable_review_type",
    "method_type",
    "domain_variant",
    "review_type",
    "legacy alias",
    "dry-run assertion",
    "method_run_assertion",
    "draft_only",
    "publishable",
    "Readiness",
    "run_id",
    "authoring_dryrun",
    "queued",
  ]) {
    await expect(page.getByText(term)).toHaveCount(0);
  }
}

test.describe("medical method creator phase 1 UX closeout", () => {
  test("skill studio routes clinical creation to the method creator", async ({ page }) => {
    await mockCommonApi(page);
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.goto("/skill-studio", { waitUntil: "networkidle" });

    await expect(page.getByRole("heading", { name: "创作中心" })).toBeVisible();
    await expect(page.getByRole("link", { name: "新建临床方法" }).first()).toHaveAttribute("href", "/skills/nl-author");
    await expect(page.getByRole("link", { name: "自然语言创建" })).toHaveAttribute("href", "/skills/nl-author");
    await expect(page.getByText("用自然语言创建用药点评等证据审计方法")).toBeVisible();
    await expect(page.getByText("创建和管理病例、病历、质控、用药点评等临床技能")).toHaveCount(0);
  });

  test("chart workbench presents itself as maintenance, not the default creator", async ({ page }) => {
    await mockCommonApi(page);
    await page.setViewportSize({ width: 1024, height: 768 });

    await page.goto("/skill-studio/chart", { waitUntil: "networkidle" });

    await expect(page.getByRole("heading", { name: "病历工作台" })).toBeVisible();
    await expect(page.getByText("维护已生成的病历质控、事件触发和病例型临床方法")).toBeVisible();
    await expect(page.getByRole("link", { name: "新建临床方法" })).toHaveAttribute("href", "/skills/nl-author");
    await page.getByRole("button", { name: "高级创建" }).click();
    await expect(page.getByRole("heading", { name: "高级创建：病历质控 / 事件触发技能" })).toBeVisible();
    await expect(page.getByText("普通用药点评或新的临床方法建议从“新建临床方法”开始")).toBeVisible();
    await expect(page.getByText("新建病历类技能")).toHaveCount(0);
  });

  for (const viewport of [
    { name: "desktop", width: 1440, height: 900 },
    { name: "narrow", width: 1024, height: 768 },
    { name: "mobile", width: 390, height: 844 },
  ]) {
    test(`nl authoring page uses user-facing method creator terminology on ${viewport.name}`, async ({ page }) => {
      await mockCommonApi(page);
      await page.setViewportSize({ width: viewport.width, height: viewport.height });

      await page.goto("/skills/nl-author", { waitUntil: "networkidle" });

      await expect(page.getByRole("heading", { name: "新建临床方法" })).toBeVisible();
      await expect(page.getByText("Medical Method Creator")).toBeVisible();
      await expect(page.getByText("系统会识别方法类型和领域路径")).toBeVisible();
      await expectNoDeveloperTerminology(page);

      await page.locator("textarea").first().fill("创建一个用药点评方法，检查住院患者是否存在不合理用药。");
      await page.getByRole("button", { name: "经验性草稿" }).click();
      await page.getByRole("button", { name: "生成预览" }).click();

      await expect(page.getByText("方法就绪度").first()).toBeVisible();
      await expect(page.getByText("展示当前方法的支持等级、发布门禁与下一步建议。")).toBeVisible();
      await expectNoDeveloperTerminology(page);

      await page.getByRole("button", { name: "开始试跑" }).click();
      await expect(page.getByText("状态：已完成")).toBeVisible();
      await expect(page.getByText("创作试跑")).toBeVisible();
      await expect(page.getByText("判定通过", { exact: true })).toBeVisible();
      await expectNoDeveloperTerminology(page);
    });
  }
});
