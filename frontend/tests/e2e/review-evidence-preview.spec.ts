import fs from "node:fs";
import path from "node:path";
import { expect, test, type Locator, type Page, type Route } from "@playwright/test";
import { loadE2EEnv } from "./test-env";

type ApiEnvelope<T> = {
  success: boolean;
  data: T;
  error: null;
};

type EvidenceItem = {
  evidence_id: string;
  doc_title: string;
  doc_version?: string | null;
  page_no?: number | null;
  paragraph_id?: string | null;
  quote_text: string;
  source_scope?: "kb" | "case" | string | null;
  source_kind?: "kb" | "case" | string | null;
  source_id?: string | null;
  source_chunk_id?: string | null;
  retrieval_score?: number | null;
};

type ReviewDetailFixture = {
  run_id: string;
  case_name: string;
  patient_id_masked: string;
  owner_user_id: string;
  visibility_scope: string;
  review_types: string[];
  status: "success";
  final_outcome: "normal";
  overall_risk_level: "medium";
  overall_summary: string;
  errors: Array<Record<string, unknown>>;
  warnings: Array<Record<string, unknown>>;
  model_info: string;
  skill_versions_used: string[];
  kb_snapshot_id: string;
  created_at: string;
  ended_at: string;
  duration_ms: number;
  skill_kb_citation_count: number;
  case_record_citation_count: number;
  citation_mix_ratio: number;
  clinical_outcome: string;
  findings: Array<Record<string, unknown>>;
  doctor_report: null;
  approval_status: string;
  approved_by?: string | null;
  approved_at?: string | null;
  can_export: boolean;
  can_approve: boolean;
  can_retry: boolean;
  can_share: boolean;
  platform_context: null;
  platform_document_outputs: null;
  trace: null;
  trace_version: null;
};

type ReviewKbChunkPreviewFixture = {
  evidence_id: string;
  source_kind: "kb";
  source_id: string;
  source_chunk_id: string;
  doc_title: string;
  doc_version?: string | null;
  page_no?: number | null;
  paragraph_id?: string | null;
  quote_text?: string | null;
  chunk_text: string;
  original_preview_available: boolean;
};

type ReviewDocumentSourceMetaFixture = {
  source_kind: "kb" | "case";
  source_id: string;
  original_name: string;
  content_type: string;
  preview_supported: "pdf" | "download";
  etag: string;
  content_length?: number | null;
};

const frontendDir = path.resolve(__dirname, "../..");
const env = loadE2EEnv(frontendDir);
const validPdfPath = path.resolve(frontendDir, "../docs/关于开展医疗质量安全核心制度相关指标信息化监测工作的通知-新.pdf");
const validPdfBuffer = fs.readFileSync(validPdfPath);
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

function buildFinding(evidence: EvidenceItem[]): Record<string, unknown> {
  return {
    finding_id: "finding-review-evidence",
    finding_type: "needs_plan",
    medication_name: "阿司匹林",
    conclusion_text: "需要结合病历与知识库证据进一步确认给药方案。",
    citation_summary: ["Playwright mock citation"],
    risk_level: "medium",
    trigger_conditions: {
      check: "review_evidence_preview",
      target_medications: ["阿司匹林"],
    },
    reasoning_path: "1. 命中病历证据\n2. 命中指南证据\n3. 需要 reviewer 回看原文",
    recommendation: "优先核对原文证据，再决定是否调整方案。",
    confidence_score: 0.87,
    blocked: false,
    evidence,
    source: "library",
    rule_ref: "RULE-REVIEW-PREVIEW",
    reference: "Playwright Fixture",
  };
}

function buildReviewDetail(runId: string, evidence: EvidenceItem[]): ReviewDetailFixture {
  return {
    run_id: runId,
    case_name: "Playwright Reviewer Preview Case",
    patient_id_masked: "CASE-E2E-REVIEW-001",
    owner_user_id: "admin",
    visibility_scope: "user",
    review_types: ["medication_analysis_case_review"],
    status: "success",
    final_outcome: "normal",
    overall_risk_level: "medium",
    overall_summary: "本次输出包含可回看的病历证据与知识库证据。",
    errors: [],
    warnings: [],
    model_info: "playwright-mock-model",
    skill_versions_used: ["sample-case-medication-analysis-v1@2026.04"],
    kb_snapshot_id: "kb-snapshot-playwright",
    created_at: "2026-04-14T10:00:00Z",
    ended_at: "2026-04-14T10:02:00Z",
    duration_ms: 120000,
    skill_kb_citation_count: evidence.filter((item) => item.source_kind === "kb").length,
    case_record_citation_count: evidence.filter((item) => item.source_kind === "case").length,
    citation_mix_ratio: 0.5,
    clinical_outcome: "needs_plan",
    findings: [buildFinding(evidence)],
    doctor_report: null,
    approval_status: "approved",
    approved_by: "review-manager",
    approved_at: "2026-04-14T10:05:00Z",
    can_export: true,
    can_approve: false,
    can_retry: true,
    can_share: true,
    platform_context: null,
    platform_document_outputs: null,
    trace: null,
    trace_version: null,
  };
}

async function fulfillJson(route: Route, status: number, payload: unknown): Promise<void> {
  await route.fulfill({
    status,
    contentType: "application/json",
    headers: corsHeaders,
    body: JSON.stringify(payload),
  });
}

async function expectFixedDialogFrame(
  dialog: Locator,
  viewport: { width: number; height: number },
  desktopExpected: { width: number; height: number },
): Promise<void> {
  await expect(dialog).toHaveAttribute("data-state", "open");
  await dialog.page().waitForTimeout(150);
  const box = await dialog.boundingBox();
  expect(box).not.toBeNull();
  if (viewport.width >= 640) {
    expect(Math.abs((box?.width ?? 0) - desktopExpected.width)).toBeLessThanOrEqual(4);
    expect(Math.abs((box?.height ?? 0) - desktopExpected.height)).toBeLessThanOrEqual(4);
    return;
  }
  expect(box?.width ?? 0).toBeGreaterThanOrEqual(viewport.width - 48);
  expect(box?.width ?? 0).toBeLessThanOrEqual(viewport.width - 16);
  expect(box?.height ?? 0).toBeGreaterThanOrEqual(viewport.height - 56);
  expect(box?.height ?? 0).toBeLessThanOrEqual(viewport.height - 16);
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

async function mockReviewDetail(page: Page, runId: string, detail: ReviewDetailFixture): Promise<void> {
  await page.route(`${env.apiBaseUrl}/skill-runs/${runId}`, async (route) => {
    await fulfillJson(route, 200, envelope({
      run_id: runId,
      runner_scope: "case",
      status: detail.status,
      skill_scope: "case",
      capability_type: "medication_analysis",
      created_at: detail.created_at,
      started_at: detail.created_at,
      ended_at: detail.ended_at,
      duration_ms: detail.duration_ms,
      warnings: [],
      events: [],
    }));
  });
  await page.route(`${env.apiBaseUrl}/skill-runs/${runId}/events*`, async (route) => {
    await fulfillJson(route, 200, envelope({
      runner_scope: "case",
      items: [],
    }));
  });
  await page.route(`${env.apiBaseUrl}/skill-runs/${runId}/case-detail`, async (route) => {
    await fulfillJson(route, 200, envelope(detail));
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

const evidencePreviewViewports = [
  { name: "desktop", width: 1280, height: 720 },
  { name: "mobile", width: 390, height: 844 },
] as const;

test.describe("review evidence preview", () => {
  for (const viewport of evidencePreviewViewports) {
    test(`opens KB chunk preview and nested original PDF preview on ${viewport.name}`, async ({ page }) => {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    const runId = `review-preview-kb-${viewport.name}`;
    const evidenceId = "ev-kb-1";
    const sourceId = "kb-doc-1";
    const chunkId = "kb-chunk-1";
    const detail = buildReviewDetail(runId, [
      {
        evidence_id: evidenceId,
        doc_title: "围手术期抗栓指南.pdf",
        doc_version: "2026.1",
        page_no: 1,
        paragraph_id: "p-1-1",
        quote_text: "推荐在术后 24 小时重新评估抗凝时机。",
        source_scope: "kb",
        source_kind: "kb",
        source_id: sourceId,
        source_chunk_id: chunkId,
        retrieval_score: 0.98,
      },
    ]);
    const chunkPreview: ReviewKbChunkPreviewFixture = {
      evidence_id: evidenceId,
      source_kind: "kb",
      source_id: sourceId,
      source_chunk_id: chunkId,
      doc_title: "围手术期抗栓指南.pdf",
      doc_version: "2026.1",
      page_no: 1,
      paragraph_id: "p-1-1",
      quote_text: "推荐在术后 24 小时重新评估抗凝时机。",
      chunk_text: "推荐在术后 24 小时重新评估抗凝时机，并结合出血风险与血栓风险决定是否恢复抗凝治疗。",
      original_preview_available: true,
    };
    const meta: ReviewDocumentSourceMetaFixture = {
      source_kind: "kb",
      source_id: sourceId,
      original_name: "围手术期抗栓指南.pdf",
      content_type: "application/pdf",
      preview_supported: "pdf",
      etag: "\"kb-doc-1-pdf\"",
      content_length: validPdfBuffer.byteLength,
    };

    await mockApiCors(page);
    await mockAuthMe(page);
    await mockReviewDetail(page, runId, detail);
    await page.route(`${env.apiBaseUrl}/skill-runs/${runId}/evidence-links/${evidenceId}/kb-chunk-preview`, async (route) => {
      await fulfillJson(route, 200, envelope(chunkPreview));
    });
    await page.route(`${env.apiBaseUrl}/skill-runs/${runId}/document-sources/kb/${sourceId}/meta*`, async (route) => {
      await fulfillJson(route, 200, envelope(meta));
    });
    await page.route(`${env.apiBaseUrl}/skill-runs/${runId}/document-sources/kb/${sourceId}/download*`, async (route) => {
      await route.fulfill({
        status: 200,
        headers: {
          ...corsHeaders,
          "Content-Type": "application/pdf",
          "Content-Disposition": "attachment; filename*=UTF-8''%E5%9B%B4%E6%89%8B%E6%9C%AF%E6%9C%9F%E6%8A%97%E6%A0%93%E6%8C%87%E5%8D%97.pdf",
          "Cache-Control": "private, no-cache",
          ETag: "\"kb-doc-1-pdf\"",
        },
        body: validPdfBuffer,
      });
    });

    await page.goto(`/skill-runs/${runId}`);
    await expect(page.getByRole("heading", { name: "Playwright Reviewer Preview Case" })).toBeVisible();
    await page.getByRole("button", { name: /展开结论 1/ }).click();

    await page.getByRole("button", { name: "查看证据片段" }).click();
    await expect(page.getByTestId("kb-evidence-preview-dialog")).toBeVisible();
    await expect(page.getByText("本条 evidence 的引用文本")).toBeVisible();
    await expect(
      page.getByTestId("kb-evidence-preview-dialog").getByText("推荐在术后 24 小时重新评估抗凝时机。").last(),
    ).toBeVisible();
    await expect(page.getByText("持久化 chunk 内容")).toBeVisible();
    await expect(page.getByText(/结合出血风险与血栓风险决定是否恢复抗凝治疗/)).toBeVisible();
    const kbDialog = page.getByTestId("kb-evidence-preview-dialog");
    const kbDialogBoxBeforeNestedOpen = await kbDialog.boundingBox();

    await page.getByTestId("kb-evidence-open-source-button").click();
    const sourceDialog = page.getByTestId("document-source-preview-dialog");
    await expect(sourceDialog).toBeVisible();
    await expect(kbDialog).toBeVisible();
    await expect(page.getByText("知识文档原文预览")).toBeVisible();
    await expect(page.getByText("PDF 在线预览")).toBeVisible();
    await expect(
      page.getByTestId("document-source-preview-dialog").getByText(/^第 1 页/),
    ).toBeVisible();
    await expect(page.getByTestId("document-source-pdf-frame")).toBeVisible({ timeout: 15_000 });
    await expectFixedDialogFrame(sourceDialog, viewport, {
      width: Math.min(1100, viewport.width * 0.96),
      height: Math.min(820, viewport.height * 0.88),
    });

    await page.keyboard.press("Escape");
    await expect(sourceDialog).not.toBeVisible();
    await expect(kbDialog).toBeVisible();
    const kbDialogBoxAfterNestedClose = await kbDialog.boundingBox();
    expect(Math.abs((kbDialogBoxBeforeNestedOpen?.height ?? 0) - (kbDialogBoxAfterNestedClose?.height ?? 0))).toBeLessThanOrEqual(4);
  });
  }

  test("opens case source preview from page 1 when page number is missing", async ({ page }) => {
    const runId = "review-preview-case-no-page";
    const evidenceId = "ev-case-1";
    const sourceId = "case-file-1";
    const detail = buildReviewDetail(runId, [
      {
        evidence_id: evidenceId,
        doc_title: "出院记录.pdf",
        doc_version: null,
        page_no: null,
        paragraph_id: "case-p-1",
        quote_text: "患者近三日出现头晕乏力，既往有消化道出血史。",
        source_scope: "case",
        source_kind: "case",
        source_id: sourceId,
        source_chunk_id: null,
        retrieval_score: 0.93,
      },
    ]);
    const meta: ReviewDocumentSourceMetaFixture = {
      source_kind: "case",
      source_id: sourceId,
      original_name: "出院记录.pdf",
      content_type: "application/pdf",
      preview_supported: "pdf",
      etag: "\"case-file-1-pdf\"",
      content_length: validPdfBuffer.byteLength,
    };

    await mockApiCors(page);
    await mockAuthMe(page);
    await mockReviewDetail(page, runId, detail);
    let metaCallCount = 0;
    await page.route(`${env.apiBaseUrl}/skill-runs/${runId}/document-sources/case/${sourceId}/meta*`, async (route) => {
      metaCallCount += 1;
      await fulfillJson(route, 200, envelope(meta));
    });
    await page.route(`${env.apiBaseUrl}/skill-runs/${runId}/document-sources/case/${sourceId}/download*`, async (route) => {
      await route.fulfill({
        status: 200,
        headers: {
          ...corsHeaders,
          "Content-Type": "application/pdf",
          "Content-Disposition": "attachment; filename*=UTF-8''%E5%87%BA%E9%99%A2%E8%AE%B0%E5%BD%95.pdf",
          "Cache-Control": "private, no-cache",
          ETag: "\"case-file-1-pdf\"",
        },
        body: validPdfBuffer,
      });
    });

    await page.goto(`/skill-runs/${runId}`);
    await expect(page.getByRole("heading", { name: "Playwright Reviewer Preview Case" })).toBeVisible();
    await page.getByRole("button", { name: /展开结论 1/ }).click();
    await expect(page.getByTestId(`review-evidence-action-${evidenceId}`).last()).toHaveText("从第 1 页打开");

    await page.getByTestId(`review-evidence-action-${evidenceId}`).last().click();
    await expect(page.getByTestId("document-source-preview-dialog")).toBeVisible();
    await expect(page.getByText("病例原文预览")).toBeVisible();
    await expect(page.getByText("缺少稳定页码，默认从第 1 页开始。")).toBeVisible();
    await expect(page.getByTestId("document-source-pdf-frame")).toBeVisible({ timeout: 15_000 });

    await page.keyboard.press("Escape");
    await expect(page.getByTestId("document-source-preview-dialog")).not.toBeVisible();

    await page.getByTestId(`review-evidence-action-${evidenceId}`).last().click();
    await expect(page.getByTestId("document-source-preview-dialog")).toBeVisible();
    await expect(page.getByTestId("document-source-pdf-frame")).toBeVisible({ timeout: 15_000 });
    expect(metaCallCount).toBeGreaterThanOrEqual(2);
  });

  test("reuses cached meta etag across different evidence for the same source file", async ({ page }) => {
    const runId = "review-preview-same-source";
    const sourceId = "case-file-shared";
    const firstEvidenceId = "ev-case-shared-1";
    const secondEvidenceId = "ev-case-shared-2";
    const detail = buildReviewDetail(runId, [
      {
        evidence_id: firstEvidenceId,
        doc_title: "共享病历原文.pdf",
        doc_version: null,
        page_no: 4,
        paragraph_id: "case-shared-4",
        quote_text: "第一条证据定位到第 4 页。",
        source_scope: "case",
        source_kind: "case",
        source_id: sourceId,
        source_chunk_id: null,
        retrieval_score: 0.88,
      },
      {
        evidence_id: secondEvidenceId,
        doc_title: "共享病历原文.pdf",
        doc_version: null,
        page_no: 9,
        paragraph_id: "case-shared-9",
        quote_text: "第二条证据定位到第 9 页。",
        source_scope: "case",
        source_kind: "case",
        source_id: sourceId,
        source_chunk_id: null,
        retrieval_score: 0.85,
      },
    ]);
    const etag = "\"case-shared-source-pdf\"";
    const meta: ReviewDocumentSourceMetaFixture = {
      source_kind: "case",
      source_id: sourceId,
      original_name: "共享病历原文.pdf",
      content_type: "application/pdf",
      preview_supported: "pdf",
      etag,
      content_length: validPdfBuffer.byteLength,
    };

    await mockApiCors(page);
    await mockAuthMe(page);
    await mockReviewDetail(page, runId, detail);

    let metaCallCount = 0;
    let secondRequestIfNoneMatch: string | null = null;
    await page.route(`${env.apiBaseUrl}/skill-runs/${runId}/document-sources/case/${sourceId}/meta*`, async (route) => {
      metaCallCount += 1;
      const requestHeaders = route.request().headers();
      const requestedPage = new URL(route.request().url()).searchParams.get("page_no");
      if (requestedPage === "4") {
        expect(new URL(route.request().url()).searchParams.get("page_no")).toBe("4");
        await fulfillJson(route, 200, envelope(meta));
        return;
      }

      secondRequestIfNoneMatch = requestHeaders["if-none-match"] ?? null;
      expect(requestedPage).toBe("9");
      await route.fulfill({
        status: 304,
        headers: {
          ...corsHeaders,
          ETag: etag,
          "Cache-Control": "private, no-cache",
        },
      });
    });
    await page.route(`${env.apiBaseUrl}/skill-runs/${runId}/document-sources/case/${sourceId}/download*`, async (route) => {
      await route.fulfill({
        status: 200,
        headers: {
          ...corsHeaders,
          "Content-Type": "application/pdf",
          "Content-Disposition": "attachment; filename*=UTF-8''%E5%85%B1%E4%BA%AB%E7%97%85%E5%8E%86%E5%8E%9F%E6%96%87.pdf",
          "Cache-Control": "private, no-cache",
          ETag: etag,
        },
        body: validPdfBuffer,
      });
    });

    await page.goto(`/skill-runs/${runId}`);
    await expect(page.getByRole("heading", { name: "Playwright Reviewer Preview Case" })).toBeVisible();
    await page.getByRole("button", { name: /展开结论 1/ }).click();

    await page.getByTestId(`review-evidence-action-${firstEvidenceId}`).last().click();
    await expect(page.getByTestId("document-source-preview-dialog")).toBeVisible();
    await expect(page.getByTestId("document-source-pdf-frame")).toBeVisible({ timeout: 15_000 });
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("document-source-preview-dialog")).not.toBeVisible();

    await page.getByTestId(`review-evidence-action-${secondEvidenceId}`).last().click();
    await expect(page.getByTestId("document-source-preview-dialog")).toBeVisible();
    await expect(page.getByTestId("document-source-pdf-frame")).toBeVisible({ timeout: 15_000 });

    expect(metaCallCount).toBeGreaterThanOrEqual(2);
    expect(secondRequestIfNoneMatch).toBe(etag);
  });

  test("shows disabled helper for historical evidence without stable source fields", async ({ page }) => {
    const runId = "review-preview-history";
    const evidenceId = "ev-history-1";
    const detail = buildReviewDetail(runId, [
      {
        evidence_id: evidenceId,
        doc_title: "旧版指南命中",
        doc_version: "legacy",
        page_no: 9,
        paragraph_id: "legacy-p-9",
        quote_text: "这是历史记录，没有稳定的 source_id。",
        source_scope: "kb",
        source_kind: "kb",
        source_id: null,
        source_chunk_id: null,
        retrieval_score: 0.81,
      },
    ]);

    await mockApiCors(page);
    await mockAuthMe(page);
    await mockReviewDetail(page, runId, detail);

    await page.goto(`/skill-runs/${runId}`);
    await expect(page.getByRole("heading", { name: "Playwright Reviewer Preview Case" })).toBeVisible();
    await page.getByRole("button", { name: /展开结论 1/ }).click();
    await expect(page.getByTestId(`review-evidence-action-disabled-${evidenceId}`)).toContainText("历史记录未保留可预览定位信息。");
  });

  test("falls back to original PDF for KB evidence without chunk id", async ({ page }) => {
    const runId = "review-preview-kb-fallback";
    const evidenceId = "ev-kb-fallback";
    const sourceId = "kb-doc-fallback";
    const detail = buildReviewDetail(runId, [
      {
        evidence_id: evidenceId,
        doc_title: "旧版围手术期指南.pdf",
        doc_version: "legacy",
        page_no: null,
        paragraph_id: "legacy-kb-6",
        quote_text: "历史数据缺少稳定 chunk_id，但仍保留了 doc_id。",
        source_scope: "kb",
        source_kind: "kb",
        source_id: sourceId,
        source_chunk_id: null,
        retrieval_score: 0.77,
      },
    ]);
    const meta: ReviewDocumentSourceMetaFixture = {
      source_kind: "kb",
      source_id: sourceId,
      original_name: "旧版围手术期指南.pdf",
      content_type: "application/pdf",
      preview_supported: "pdf",
      etag: "\"kb-doc-fallback-pdf\"",
      content_length: validPdfBuffer.byteLength,
    };

    await mockApiCors(page);
    await mockAuthMe(page);
    await mockReviewDetail(page, runId, detail);
    await page.route(`${env.apiBaseUrl}/skill-runs/${runId}/document-sources/kb/${sourceId}/meta*`, async (route) => {
      await fulfillJson(route, 200, envelope(meta));
    });
    await page.route(`${env.apiBaseUrl}/skill-runs/${runId}/document-sources/kb/${sourceId}/download*`, async (route) => {
      await route.fulfill({
        status: 200,
        headers: {
          ...corsHeaders,
          "Content-Type": "application/pdf",
          "Content-Disposition": "attachment; filename*=UTF-8''%E6%97%A7%E7%89%88%E5%9B%B4%E6%89%8B%E6%9C%AF%E6%9C%9F%E6%8C%87%E5%8D%97.pdf",
          "Cache-Control": "private, no-cache",
          ETag: "\"kb-doc-fallback-pdf\"",
        },
        body: validPdfBuffer,
      });
    });

    await page.goto(`/skill-runs/${runId}`);
    await expect(page.getByRole("heading", { name: "Playwright Reviewer Preview Case" })).toBeVisible();
    await page.getByRole("button", { name: /展开结论 1/ }).click();
    await expect(page.getByTestId(`review-evidence-action-${evidenceId}`).last()).toHaveText("打开原始 PDF");

    await page.getByTestId(`review-evidence-action-${evidenceId}`).last().click();
    await expect(page.getByTestId("document-source-preview-dialog")).toBeVisible();
    await expect(page.getByText("知识文档原文预览")).toBeVisible();
    await expect(page.getByText("缺少稳定页码，默认从第 1 页开始。")).toBeVisible();
    await expect(page.getByTestId("document-source-pdf-frame")).toBeVisible({ timeout: 15_000 });
  });

  test("shows not-found fallback when source file is unavailable", async ({ page }) => {
    const runId = "review-preview-missing";
    const evidenceId = "ev-case-missing";
    const sourceId = "case-file-missing";
    const detail = buildReviewDetail(runId, [
      {
        evidence_id: evidenceId,
        doc_title: "缺失的病历原文.pdf",
        doc_version: null,
        page_no: 2,
        paragraph_id: "case-p-2",
        quote_text: "需要回看原文，但源文件已被删除。",
        source_scope: "case",
        source_kind: "case",
        source_id: sourceId,
        source_chunk_id: null,
        retrieval_score: 0.9,
      },
    ]);

    await mockApiCors(page);
    await mockAuthMe(page);
    await mockReviewDetail(page, runId, detail);
    await page.route(`${env.apiBaseUrl}/skill-runs/${runId}/document-sources/case/${sourceId}/meta*`, async (route) => {
      await fulfillJson(route, 404, {
        detail: "原文已不可用",
      });
    });

    await page.goto(`/skill-runs/${runId}`);
    await expect(page.getByRole("heading", { name: "Playwright Reviewer Preview Case" })).toBeVisible();
    await page.getByRole("button", { name: /展开结论 1/ }).click();
    await page.getByTestId(`review-evidence-action-${evidenceId}`).last().click();

    await expect(page.getByTestId("document-source-preview-dialog")).toBeVisible();
    await expect(page.getByText("原文已不可用").first()).toBeVisible();
    await expect(page.getByTestId("document-source-download-button")).toBeVisible();
  });
});
