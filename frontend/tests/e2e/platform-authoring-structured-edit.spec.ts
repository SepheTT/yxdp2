import fs from "node:fs";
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
  throw new Error("Playwright storage state missing auth_token or user_id.");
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
  throw new Error("chart_qc sample skill not found.");
}

async function openSkillEditor(page: Page, skillId: string): Promise<void> {
  await page.addInitScript((userId: string) => {
    window.localStorage.setItem("user_id", userId);
    window.localStorage.removeItem("auth_token");
  }, env.adminUsername);
  await page.goto(`/skills/${skillId}/edit`);
  await expect(page.getByRole("button", { name: "测试运行" })).toBeVisible({ timeout: 20_000 });
}

test.describe("platform authoring structured edit", () => {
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

  test("structured item list editor add, verify, and delete round-trip", async ({ page }) => {
    test.setTimeout(120_000);

    await openSkillEditor(page, skillId);

    // Step 1: Switch to platform authoring tab
    await page.getByRole("tab", { name: "平台草稿" }).click();
    await expect(page.getByText("平台化真源编辑")).toBeVisible({ timeout: 10_000 });

    // Step 2: Locate the Section Schema - sections card
    const sectionSchemaCard = page.getByTestId("structured-list-schema-section");
    await expect(sectionSchemaCard).toBeVisible();

    // Count existing items before adding
    const existingItemsBefore = await sectionSchemaCard.locator('[data-testid^="structured-list-item-"]').count();

    // Step 3: Click add button to add a new section item
    await sectionSchemaCard.getByTestId("structured-list-add-button").click();

    // Verify new item card appears
    const newItemIndex = existingItemsBefore;
    const newItemCard = sectionSchemaCard.getByTestId(`structured-list-item-${newItemIndex}`);
    await expect(newItemCard).toBeVisible();

    // The new item should be expanded (auto-expand on add)
    // Fill in the code field
    const codeInput = newItemCard.getByLabel("code");
    await expect(codeInput).toBeVisible();
    await codeInput.fill("test_section");

    // Fill in the section_type field
    const sectionTypeInput = newItemCard.getByLabel("section_type");
    await expect(sectionTypeInput).toBeVisible();
    await sectionTypeInput.fill("测试文书");

    // Step 4: Verify the summary updates (the collapsed header shows field values)
    await expect(newItemCard).toContainText("test_section");

    // Step 5: Verify JSON sync - the section_schema JSON editor has a unique placeholder starting with {"schema_id"
    const sectionSchemaJsonTextarea = page.locator(
      'textarea[placeholder^=\'{"schema_id"\']',
    );
    await expect(sectionSchemaJsonTextarea).toBeVisible();
    const jsonText = await sectionSchemaJsonTextarea.inputValue();
    expect(jsonText).toContain("test_section");

    // Step 6: Delete the added section
    const deleteButton = sectionSchemaCard.getByTestId(`structured-list-delete-${newItemIndex}`);
    await deleteButton.click();

    // Verify item disappears from structured view
    // After deletion, the item count should be back to the original
    const itemsAfterDelete = await sectionSchemaCard.locator('[data-testid^="structured-list-item-"]').count();
    expect(itemsAfterDelete).toBe(existingItemsBefore);

    // Verify "test_section" no longer appears in the JSON editor
    const jsonTextAfterDelete = await sectionSchemaJsonTextarea.inputValue();
    expect(jsonTextAfterDelete).not.toContain("test_section");
  });
});
