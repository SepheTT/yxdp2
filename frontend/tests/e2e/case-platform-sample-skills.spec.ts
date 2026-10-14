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
  const detailLink = page.getByTestId("open-review-detail-link");
  await expect(detailLink).toHaveAttribute("href", /\/skill-runs\/[0-9a-f-]{36}(?:\?returnTo=[^&#]+)?$/i, { timeout: 15_000 });
  const href = await detailLink.getAttribute("href");
  const matched = href?.match(/\/skill-runs\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:\?returnTo=[^&#]+)?$/i);
  if (!matched) {
    throw new Error(`无法从运行详情链接提取 run_id。href: ${href || "<empty>"}`);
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

async function expectCreateRunBlocked(page: Page, message: string): Promise<void> {
  const createButton = page.getByTestId("create-run-button");
  const blockedMessage = createButton.locator("xpath=../following-sibling::p");

  await expect(blockedMessage).toHaveText(message);
  await expect(createButton).toBeDisabled();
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

    await expect(page.getByTestId("skill-scope-badge")).toHaveText("通用运行");
    await expect(page.getByText("可选择数据表")).toBeVisible();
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
    await expect(page.getByTestId("skill-scope-badge")).toHaveText("病例运行");
  });

  test("medication sample skill shows case workflow gate on unified page", async ({ page }) => {
    await openUnifiedRunPage(page, sampleSkills.medication.skill_id);

    await expect(page.getByTestId("skill-scope-badge")).toHaveText("病例运行");
    await expect(page.getByTestId("case-run-alert")).toBeVisible();
    await expect(page.getByTestId("case-file-input")).toBeVisible();
    await expect(page.locator("#patient-id-masked")).toBeVisible();
    await expect(page.getByText("知识库范围", { exact: true })).toBeVisible();
    await expectCreateRunBlocked(page, "该技能属于循证医学点评，需要进入点评流程执行");
  });

  test("chart qc sample skill shows case workflow gate on unified page", async ({ page }) => {
    await openUnifiedRunPage(page, sampleSkills.chartQc.skill_id);

    await expect(page.getByTestId("skill-scope-badge")).toHaveText("病例运行");
    await expect(page.getByTestId("case-run-alert")).toBeVisible();
    await expect(page.getByTestId("case-file-input")).toBeVisible();
    await expect(page.getByText("规则范围选择", { exact: true })).toBeVisible();
    await expect(page.getByText("知识库范围", { exact: true })).toBeVisible();
    await expectCreateRunBlocked(page, "该技能属于循证医学点评，需要进入点评流程执行");
  });
});
