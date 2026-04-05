import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { expect, request, test, type APIRequestContext, type APIResponse, type Page } from "@playwright/test";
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
};

type SkillVersionRow = {
  skill_version_id: string;
  version_label?: string;
  is_published?: boolean;
};

const CHART_QC_SANDBOX_CASE_TEXT = `患者，女，57岁。
现病史：因胸闷不适入院。
既往史：高血压。
入院记录中未见完整过敏史描述，病程记录较简略。
当前医嘱：阿托伐他汀20mg qn。`;

const SAMPLE_CHART_QC_CODE = "sample-case-chart-qc-v1";
const frontendDir = process.cwd();
const env = loadE2EEnv(frontendDir);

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
  throw new Error("Playwright storage state 缺少 auth_token 或 user_id。");
}

async function readApiData<T>(response: APIResponse): Promise<T> {
  const text = await response.text();
  const payload = text ? JSON.parse(text) as ApiEnvelope<T> : null;
  if (!response.ok()) {
    throw new Error(payload?.error?.message || payload?.detail || response.statusText());
  }
  return (payload?.data ?? (text ? JSON.parse(text) : {})) as T;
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

async function waitForChartQcSkill(apiContext: APIRequestContext, timeoutMs = 30_000): Promise<string> {
  const startedAt = Date.now();
  while (Date.now() - startedAt < timeoutMs) {
    const items = await readApiData<SampleSkillRow[]>(
      await apiContext.get("skills?status=published"),
    );
    const target = items.find((item) => item.skill_code === SAMPLE_CHART_QC_CODE);
    if (target) {
      return target.skill_id;
    }
    await new Promise((resolve) => setTimeout(resolve, 1_000));
  }
  throw new Error("未找到 chart_qc 样板 Skill。");
}

async function openSkillEditor(page: Page, skillId: string): Promise<void> {
  await page.addInitScript((userId: string) => {
    window.localStorage.setItem("user_id", userId);
    window.localStorage.removeItem("auth_token");
  }, env.adminUsername);
  await page.goto(`/skills/${skillId}/edit`);
  await expect(page.getByRole("button", { name: "测试运行" })).toBeVisible({ timeout: 20_000 });
}

async function listSkillVersions(apiContext: APIRequestContext, skillId: string): Promise<SkillVersionRow[]> {
  return readApiData<SkillVersionRow[]>(
    await apiContext.get(`skills/${skillId}/versions`),
  );
}

async function waitForNewVersion(
  apiContext: APIRequestContext,
  skillId: string,
  previousIds: Set<string>,
  timeoutMs = 30_000,
): Promise<SkillVersionRow> {
  const startedAt = Date.now();
  while (Date.now() - startedAt < timeoutMs) {
    const versions = await listSkillVersions(apiContext, skillId);
    const created = versions.find((item) => !previousIds.has(item.skill_version_id));
    if (created) {
      return created;
    }
    await new Promise((resolve) => setTimeout(resolve, 1_000));
  }
  throw new Error("等待新版本创建超时。");
}

async function waitForVersionPublished(
  apiContext: APIRequestContext,
  skillId: string,
  versionId: string,
  timeoutMs = 30_000,
): Promise<void> {
  const startedAt = Date.now();
  while (Date.now() - startedAt < timeoutMs) {
    const versions = await listSkillVersions(apiContext, skillId);
    const target = versions.find((item) => item.skill_version_id === versionId);
    if (target?.is_published) {
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 1_000));
  }
  throw new Error(`等待版本发布超时: ${versionId}`);
}

async function writeTempTestFile(): Promise<string> {
  const tmpPath = path.join(os.tmpdir(), `chart-qc-case-${Date.now()}.txt`);
  fs.writeFileSync(tmpPath, CHART_QC_SANDBOX_CASE_TEXT, "utf8");
  return tmpPath;
}

test.describe("skill editor platform authoring smoke", () => {
  test.describe.configure({ mode: "serial" });

  let api: APIRequestContext;
  let skillId = "";

  test.beforeAll(async () => {
    api = await createApiContext();
    skillId = await waitForChartQcSkill(api);
  });

  test.afterAll(async () => {
    await api.dispose();
  });

test("chart qc editor supports platform authoring round-trip", async ({ page }) => {
    test.setTimeout(180_000);
    const versionsBefore = await listSkillVersions(api, skillId);
    const previousIds = new Set(versionsBefore.map((item) => item.skill_version_id));
    const nextCompatMode = `legacy_chart_qc_defaults_playwright_${Date.now()}`;
    const testFilePath = await writeTempTestFile();

    await openSkillEditor(page, skillId);
    await page.getByRole("tab", { name: "平台草稿" }).click();

    // ── Step 1: Verify authoring panel sections are visible ──
    await expect(page.getByText("平台快速操作")).toBeVisible();
    await expect(page.getByText("结构校验")).toBeVisible();
    await expect(page.getByText("Preset 引用编辑")).toBeVisible();
    await expect(page.getByText("保存语义 / Carry-forward")).toBeVisible();
    await expect(page.getByText("结果契约预览")).toBeVisible();
    await expect(page.getByText("报告模板预览")).toBeVisible();
    await expect(page.getByRole("button", { name: "写入 chart_qc 默认 preset refs" })).toBeVisible();
    await expect(page.getByLabel("Section Schema Preset")).toBeVisible();
    await expect(page.getByLabel("Facts Contract Preset")).toBeVisible();
    await expect(page.getByLabel("Report Template Preset")).toBeVisible();

    // ── Step 2: Apply preset refs and modify compat mode ──
    await page.getByRole("button", { name: "回填 chart_qc 默认 preset" }).click();
    await expect(page.getByLabel("Section Schema Preset")).toHaveValue("inpatient_cn_base_v1");
    await expect(page.getByLabel("Facts Contract Preset")).toHaveValue("chart_qc_inpatient_v1");
    await expect(page.getByLabel("Report Template Preset")).toHaveValue("chart_qc_inpatient_v1");

    await page.getByLabel("Compat Mode").fill(nextCompatMode);

    // ── Step 3: Save new version ──
    await page.getByRole("button", { name: "保存" }).click();

    const createdVersion = await waitForNewVersion(api, skillId, previousIds);
    expect(createdVersion.skill_version_id).toBeTruthy();
    if (createdVersion.version_label) {
      await expect(page.getByRole("combobox").first()).toContainText(createdVersion.version_label);
    }

    // ── Step 4: Run sandbox via SandboxGatePanel UI — MUST PASS ──
    const sandboxPanel = page.getByTestId("sandbox-gate-panel");
    await expect(sandboxPanel).toBeVisible({ timeout: 10_000 });

    // Trigger file chooser and upload test file through the UI button
    const fileChooserPromise = page.waitForEvent("filechooser");
    await page.getByTestId("sandbox-upload-run-button").click();
    const fileChooser = await fileChooserPromise;
    await fileChooser.setFiles(testFilePath);

    // Wait for sandbox run to complete — passed or failed badge must appear
    await expect(
      sandboxPanel.getByTestId("sandbox-gate-passed").or(sandboxPanel.getByTestId("sandbox-gate-failed")),
    ).toBeVisible({ timeout: 120_000 });

    // STRICT: sandbox MUST pass. If failed, dump diagnostics and fail the test.
    const failedBadge = sandboxPanel.getByTestId("sandbox-gate-failed");
    if (await failedBadge.isVisible()) {
      const blockers = await sandboxPanel.getByTestId("sandbox-blockers").textContent().catch(() => "(no blockers element)");
      const warnings = await sandboxPanel.getByTestId("sandbox-warnings").textContent().catch(() => "(no warnings element)");
      throw new Error(
        `Sandbox 验证未通过 — 测试直接失败。\n` +
        `  blockers: ${blockers}\n` +
        `  warnings: ${warnings}`,
      );
    }
    await expect(sandboxPanel.getByTestId("sandbox-gate-passed")).toBeVisible();

    // ── Step 5: Publish — MUST succeed ──
    await page.getByTestId("prompt-editor-publish-button").click();
    await waitForVersionPublished(api, skillId, createdVersion.skill_version_id);

    // ── Step 6: Verify final state ──
    await expect(page.getByLabel("Compat Mode")).toHaveValue(nextCompatMode);

    // Verify via API that the version is truly published
    const versionsAfter = await listSkillVersions(api, skillId);
    const publishedVersion = versionsAfter.find(
      (v) => v.skill_version_id === createdVersion.skill_version_id,
    );
    expect(publishedVersion?.is_published).toBe(true);

    // Cleanup temp file
    try { fs.unlinkSync(testFilePath); } catch { /* ok */ }
  });
});
