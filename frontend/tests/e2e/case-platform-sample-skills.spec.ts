import fs from "node:fs";
import path from "node:path";
import {
  expect,
  request,
  test,
  type APIRequestContext,
  type APIResponse,
  type Page,
} from "@playwright/test";
import { loadE2EEnv } from "./test-env";

type StorageState = {
  origins?: Array<{
    localStorage?: Array<{
      name: string;
      value: string;
    }>;
  }>;
};

type ApiEnvelope<T> = {
  success?: boolean;
  data?: T;
  error?: {
    message?: string;
  } | null;
  detail?: string;
};

type SampleSkillRow = {
  skill_id: string;
  skill_code: string;
  skill_name: string;
  skill_scope?: string | null;
  capability_type?: string | null;
};

type SkillRunDetailApi = {
  run_id: string;
  runner_scope: "case" | "general" | string;
  status: "queued" | "running" | "success" | "failed" | "blocked" | string;
  analysis_result?: Record<string, unknown> | null;
  derived_views?: Record<string, unknown> | null;
};

type SampleSkillsFixture = {
  directory: SampleSkillRow;
  medication: SampleSkillRow;
  chartQc: SampleSkillRow;
};

const SAMPLE_CODES = {
  directory: "sample-general-directory-query-v1",
  medication: "sample-case-medication-analysis-v1",
  chartQc: "sample-case-chart-qc-v1",
} as const;

const TERMINAL_STATUSES = new Set(["success", "failed", "blocked"]);
const frontendDir = path.resolve(__dirname, "../..");
const env = loadE2EEnv(frontendDir);
// Tiny one-page PDF with extractable text. Case runner accepts clinical PDFs;
// the scenario-specific text below is also copied into manual notes.
const SAMPLE_CASE_PDF_BASE64 =
  "JVBERi0xLjcKJcK1wrYKJSBXcml0dGVuIGJ5IE11UERGIDEuMjcuMgoKMSAwIG9iago8PC9UeXBlL0NhdGFsb2cvUGFnZXMgMiAwIFIvSW5mbzw8L1Byb2R1Y2VyKE11UERGIDEuMjcuMik+Pj4+CmVuZG9iagoKMiAwIG9iago8PC9UeXBlL1BhZ2VzL0NvdW50IDEvS2lkc1s0IDAgUl0+PgplbmRvYmoKCjMgMCBvYmoKPDwvRm9udDw8L2hlbHYgNSAwIFI+Pj4+CmVuZG9iagoKNCAwIG9iago8PC9UeXBlL1BhZ2UvTWVkaWFCb3hbMCAwIDU5NSA4NDJdL1JvdGF0ZSAwL1Jlc291cmNlcyAzIDAgUi9QYXJlbnQgMiAwIFIvQ29udGVudHNbNiAwIFJdPj4KZW5kb2JqCgo1IDAgb2JqCjw8L1R5cGUvRm9udC9TdWJ0eXBlL1R5cGUxL0Jhc2VGb250L0hlbHZldGljYS9FbmNvZGluZy9XaW5BbnNpRW5jb2Rpbmc+PgplbmRvYmoKCjYgMCBvYmoKPDwvTGVuZ3RoIDIyOS9GaWx0ZXIvRmxhdGVEZWNvZGU+PgpzdHJlYW0KeNotT7FORCEQ7PkKahMVlmUWkouF0cbOhO5iYe5BrtDCxu93Fi8bArs7M8yEn/A8Qo6JlaNJNEUc3+HxOr9+Y5Y4VjyftCBbQZVUEy58K4BlgkOS1iLqG2JwmO83TlXx9DHeQor3GQ/aWhwv4XyigvM7KqapJBzkbQ5v87ugNJlUzgpOm3WqVhOynFPIXfC9aedenM1yzQlzBroVounQusztYtx5juOGKzcPW8ez8YfOPH33hYrLJ8QuGOcVF84XvVZL7LN9snPX7qNB6LrTNbkb/a8+9/FEzRNtH68jvIc/EaJUdQplbmRzdHJlYW0KZW5kb2JqCgp4cmVmCjAgNwowMDAwMDAwMDAwIDY1NTM1IGYgCjAwMDAwMDAwNDIgMDAwMDAgbiAKMDAwMDAwMDEyMCAwMDAwMCBuIAowMDAwMDAwMTcyIDAwMDAwIG4gCjAwMDAwMDAyMTMgMDAwMDAgbiAKMDAwMDAwMDMyMCAwMDAwMCBuIAowMDAwMDAwNDA5IDAwMDAwIG4gCgp0cmFpbGVyCjw8L1NpemUgNy9Sb290IDEgMCBSL0lEWzw2MDAxQzI4MTA1NkJDMkJCQzM4OEMzQUI3REMyODQwRT48MTZFMURGQTk4Q0EyMjhEQTlENkVDMTc5NkRBMkQ5OEI+XT4+CnN0YXJ0eHJlZgo3MDcKJSVFT0YK";

let api: APIRequestContext;
let sampleSkills: SampleSkillsFixture;

function getE2EAuthHeaders(): Record<string, string> {
  const raw = fs.readFileSync(env.storageStatePath, "utf8");
  const parsed = JSON.parse(raw) as StorageState;
  const storageEntries = (parsed.origins ?? []).flatMap((origin) => origin.localStorage ?? []);
  const authToken = storageEntries.find((entry) => entry.name === "auth_token")?.value ?? "";
  const userId = storageEntries.find((entry) => entry.name === "user_id")?.value ?? "";

  if (authToken) {
    return { Authorization: `Bearer ${authToken}` };
  }
  if (userId) {
    return { "X-User-Id": userId };
  }
  throw new Error("Playwright storage state 缺少 auth_token 或 user_id，无法请求样板 Skill API。");
}

async function readApiData<T>(response: APIResponse): Promise<T> {
  const text = await response.text();
  let payload: ApiEnvelope<T> | null = null;

  try {
    payload = text ? JSON.parse(text) as ApiEnvelope<T> : null;
  } catch {
    payload = null;
  }

  if (!response.ok()) {
    const message = payload?.error?.message || payload?.detail || text || response.statusText();
    throw new Error(`E2E API request failed (${response.status()}): ${message}`);
  }

  if (payload && payload.success === false) {
    throw new Error(payload.error?.message || payload.detail || "E2E API request returned success=false");
  }

  if (payload && payload.data !== undefined) {
    return payload.data;
  }

  return text ? JSON.parse(text) as T : {} as T;
}

async function createApiContext(): Promise<APIRequestContext> {
  return request.newContext({
    baseURL: `${env.apiBaseUrl.replace(/\/$/, "")}/`,
    extraHTTPHeaders: {
      "Content-Type": "application/json",
      ...getE2EAuthHeaders(),
    },
  });
}

function mapSampleSkills(items: SampleSkillRow[]): SampleSkillsFixture | null {
  const byCode = new Map(items.map((item) => [item.skill_code, item]));
  const directory = byCode.get(SAMPLE_CODES.directory);
  const medication = byCode.get(SAMPLE_CODES.medication);
  const chartQc = byCode.get(SAMPLE_CODES.chartQc);
  if (!directory || !medication || !chartQc) {
    return null;
  }
  return {
    directory,
    medication,
    chartQc,
  };
}

async function waitForSampleSkills(apiContext: APIRequestContext, timeoutMs = 30_000): Promise<SampleSkillsFixture> {
  const startedAt = Date.now();
  let lastItems: SampleSkillRow[] = [];

  while (Date.now() - startedAt < timeoutMs) {
    const items = await readApiData<SampleSkillRow[]>(
      await apiContext.get("skills?status=published"),
    );
    lastItems = items;
    const mapped = mapSampleSkills(items);
    if (mapped) {
      return mapped;
    }
    await new Promise((resolve) => setTimeout(resolve, 1_000));
  }

  const seenCodes = lastItems.map((item) => item.skill_code).slice(0, 20).join(", ");
  throw new Error(`在 /skills 中未找到全部样板 Skill。当前看到的 skill_code: ${seenCodes}`);
}

async function extractRunId(page: Page): Promise<string> {
  const statusCard = page.getByTestId("skill-run-status-card");
  await expect(statusCard).toContainText(
    /run_id:\s*[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i,
    { timeout: 15_000 },
  );
  const text = await statusCard.textContent();
  const matched = text?.match(/run_id:\s*([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/i);
  if (!matched) {
    throw new Error(`无法从状态卡里提取 run_id。原始文本: ${text || "<empty>"}`);
  }
  return matched[1];
}

async function waitForRunTerminal(
  apiContext: APIRequestContext,
  runId: string,
  timeoutMs = 120_000,
): Promise<SkillRunDetailApi> {
  const startedAt = Date.now();
  let lastDetail: SkillRunDetailApi | null = null;

  while (Date.now() - startedAt < timeoutMs) {
    const detail = await readApiData<SkillRunDetailApi>(
      await apiContext.get(`skill-runs/${runId}`),
    );
    lastDetail = detail;
    if (TERMINAL_STATUSES.has(String(detail.status))) {
      return detail;
    }
    await new Promise((resolve) => setTimeout(resolve, 2_000));
  }

  throw new Error(
    `等待 run 进入终态超时: ${runId}, 最后状态=${lastDetail?.status || "<unknown>"}`,
  );
}

async function openUnifiedRunPage(page: Page, skillId: string): Promise<void> {
  await page.goto(`/skills/${skillId}/run`);
  await expect(page.getByTestId("unified-skill-run-page")).toBeVisible();
}

async function submitCaseRun(page: Page, fileName: string, content: string): Promise<string> {
  await page.getByTestId("case-file-input").setInputFiles({
    name: fileName,
    mimeType: "application/pdf",
    buffer: Buffer.from(SAMPLE_CASE_PDF_BASE64, "base64"),
  });
  await page.locator("#patient-id-masked").fill("CASE-E2E-001");
  await page.locator("#chief-complaint").fill("头晕伴乏力 3 天");
  await page.locator("#known-allergies").fill("青霉素");
  await page.locator("#comorbidities").fill("房颤\n高血压\n消化道出血史");
  await page.locator("#manual-notes").fill(
    `Playwright 验收病例，用于验证统一 /skill-runs case runner。\n${content}`,
  );
  await page.getByTestId("create-run-button").click();
  await expect(page.getByTestId("skill-run-status-card")).toBeVisible();
  return extractRunId(page);
}

test.describe("case platform sample skills acceptance", () => {
  test.describe.configure({ mode: "serial" });
  test.setTimeout(300_000);

  test.beforeAll(async () => {
    api = await createApiContext();
    sampleSkills = await waitForSampleSkills(api);
  });

  test.afterAll(async () => {
    await api.dispose();
  });

  test("general sample skill runs through unified page", async ({ page }) => {
    await openUnifiedRunPage(page, sampleSkills.directory.skill_id);

    await expect(page.getByTestId("skill-scope-badge")).toHaveText("General Runner");
    await expect(page.getByText("data_source")).toBeVisible();
    await expect(page.locator("#query")).toBeVisible();

    await page.locator("#query").fill("帮我查神经内科护士站电话");
    await page.getByTestId("create-run-button").click();

    await expect(page.getByTestId("skill-run-status-card")).toBeVisible();
    const runId = await extractRunId(page);
    const detail = await waitForRunTerminal(api, runId);

    expect(detail.runner_scope).toBe("general");
    expect(detail.status).toBe("success");

    await expect(page.getByTestId("skill-run-status-badge")).toHaveText(/^(success|成功)$/, { timeout: 15_000 });
    await expect(page.getByTestId("skill-run-status-card")).toContainText(/神经内科|护士站|021-10086|\[mock\]/);
  });

  test("legacy /skill-run route now renders the unified runner shell", async ({ page }) => {
    await page.goto(`/skill-run/${sampleSkills.chartQc.skill_id}`);
    await expect(page.getByTestId("unified-skill-run-page")).toBeVisible();
    await expect(page.getByTestId("skill-scope-badge")).toHaveText("Case Runner");
  });

  test("medication sample skill creates a case run and opens review detail", async ({ page }) => {
    await openUnifiedRunPage(page, sampleSkills.medication.skill_id);

    await expect(page.getByTestId("skill-scope-badge")).toHaveText("Case Runner");
    await expect(page.getByText("patient_facts", { exact: true })).toBeVisible();
    await expect(page.getByText("clinical_typing", { exact: true })).toBeVisible();
    await expect(page.getByText("missing_critical_info", { exact: true })).toBeVisible();
    await expect(page.getByText("reference_kb", { exact: true })).toBeVisible();

    const runId = await submitCaseRun(
      page,
      "medication-case.pdf",
      [
        "患者，男，68岁。",
        "主诉：头晕伴乏力3天。",
        "既往史：房颤、高血压、上消化道出血史。",
        "现病史：入院后持续头晕，近期口服阿司匹林100mg qd、氯吡格雷75mg qd、奥美拉唑40mg qd。",
        "辅助检查：Hb 98g/L，肌酐 88umol/L。",
      ].join("\n"),
    );
    const detail = await waitForRunTerminal(api, runId, 210_000);

    expect(detail.runner_scope).toBe("case");
    expect(detail.status).toBe("success");
    expect(detail.analysis_result).toBeTruthy();

    await expect(page.getByTestId("skill-run-status-badge")).toHaveText(/^(success|成功)$/, { timeout: 15_000 });
    await expect(page.getByTestId("open-review-detail-link")).toBeVisible({ timeout: 15_000 });

    await page.getByTestId("open-review-detail-link").click();
    await expect(page).toHaveURL(new RegExp(`/skill-runs/${runId}$`));
    await expect(page.getByText("任务概览")).toBeVisible();
    await expect(page.getByText("结构化 Findings", { exact: true }).first()).toBeVisible();
  });

  test("chart qc sample skill loads required assets and completes a case run", async ({ page }) => {
    await openUnifiedRunPage(page, sampleSkills.chartQc.skill_id);

    await expect(page.getByTestId("skill-scope-badge")).toHaveText("Case Runner");
    await expect(page.getByText("rule_assets")).toBeVisible();
    await expect(page.getByText("reference_kb")).toBeVisible();
    await expect(page.getByText("clinical_phase_draft")).toBeVisible();

    const runId = await submitCaseRun(
      page,
      "chart-qc-case.pdf",
      [
        "患者，女，57岁。",
        "现病史：因胸闷不适入院。",
        "既往史：高血压。",
        "入院记录中未见完整过敏史描述，病程记录较简略。",
        "当前医嘱：阿托伐他汀20mg qn。",
      ].join("\n"),
    );
    const detail = await waitForRunTerminal(api, runId, 210_000);

    expect(detail.runner_scope).toBe("case");
    expect(detail.status).toBe("success");
    expect(detail.analysis_result).toBeTruthy();

    await expect(page.getByTestId("skill-run-status-badge")).toHaveText(/^(success|成功)$/, { timeout: 15_000 });
    await expect(page.getByTestId("open-review-detail-link")).toBeVisible({ timeout: 15_000 });

    await page.getByTestId("open-review-detail-link").click();
    await expect(page).toHaveURL(new RegExp(`/skill-runs/${runId}$`));
    await expect(page.getByText("任务概览")).toBeVisible();
    await expect(page.getByText("结构化 Findings", { exact: true }).first()).toBeVisible();
  });
});
