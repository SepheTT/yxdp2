import { randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import {
  expect,
  request,
  test,
  type APIRequestContext,
  type APIResponse,
} from "@playwright/test";
import {
  buildLinearWorkflowDefinition,
  createWorkflowStep,
} from "../../src/components/skill-editor/workflow-mode/workflow-definition";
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

type CreatedSkill = {
  skillId: string;
  skillName: string;
  skillCode: string;
};

type WorkflowEditFixture = {
  childSkill: CreatedSkill;
  workflowSkill: CreatedSkill;
};

const frontendDir = path.resolve(__dirname, "../..");
const env = loadE2EEnv(frontendDir);
const createdSkillIds: string[] = [];
let editFixture: WorkflowEditFixture | null = null;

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
  throw new Error("Playwright storage state 缺少 auth_token 或 user_id，无法创建 edit-mode smoke fixture。");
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

async function createSmokeSkill(
  api: APIRequestContext,
  prefix: string,
): Promise<CreatedSkill> {
  const slug = `${prefix}-${randomUUID().slice(0, 8)}`;
  const skillName = `Workflow E2E ${slug}`;
  const skillCode = slug.replace(/[^a-z0-9_-]/gi, "_");
  const created = await readApiData<{ skill_id: string }>(
    await api.post("skills", {
      data: {
        skill_name: skillName,
        skill_code: skillCode,
        skill_category: "general",
        applicable_review_type: "general_task",
        execution_profile: "general_flexible",
      },
    }),
  );
  createdSkillIds.push(created.skill_id);
  return {
    skillId: created.skill_id,
    skillName,
    skillCode,
  };
}

async function createVersion(
  api: APIRequestContext,
  skillId: string,
  payload: Record<string, unknown>,
): Promise<string> {
  const created = await readApiData<{ version_id: string }>(
    await api.post(`skills/${skillId}/versions`, {
      data: payload,
    }),
  );
  return created.version_id;
}

async function publishVersion(
  api: APIRequestContext,
  skillId: string,
  versionId: string,
): Promise<void> {
  await readApiData(
    await api.post(`skills/${skillId}/publish`, {
      data: {
        version_id: versionId,
        release_note: "Playwright smoke publish",
      },
    }),
  );
}

async function cleanupSkill(api: APIRequestContext, skillId: string): Promise<void> {
  const deleteResponse = await api.delete(`skills/${skillId}`);
  if (deleteResponse.ok() || deleteResponse.status() === 404) {
    return;
  }

  const archiveResponse = await api.patch(`skills/${skillId}/archive`, {
    data: {
      reason: "Playwright e2e cleanup",
    },
  });

  if (!archiveResponse.ok() && archiveResponse.status() !== 404) {
    const archiveText = await archiveResponse.text();
    if (!archiveText.includes("only published skills can be archived")) {
      throw new Error(`cleanup archive failed for ${skillId}: ${archiveResponse.status()} ${archiveText}`);
    }
  }

  const archivedDeleteResponse = await api.delete(`skills/${skillId}`);
  if (!archivedDeleteResponse.ok() && archivedDeleteResponse.status() !== 404) {
    const deleteText = await archivedDeleteResponse.text();
    throw new Error(`cleanup delete failed for ${skillId}: ${archivedDeleteResponse.status()} ${deleteText}`);
  }
}

test("workflow editor smoke loads canvas region", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("/skill-studio/flow");

  await expect(page.getByRole("textbox", { name: "输入 workflow 名称" })).toBeVisible();
  await expect(page.getByText("Flow Beta")).toBeVisible();
  await expect(page.getByTestId("workflow-canvas-region")).toBeVisible();
  await expect(page.getByTestId("workflow-settings-button")).toHaveCount(0);
  await expect(page.getByTestId("workflow-runtime-button")).toHaveCount(0);
  await expect(page.getByTestId("workflow-property-panel-collapse")).toHaveCount(0);

  await page.getByTestId("workflow-node-panel-collapse").click();
  await expect(page.getByTestId("workflow-node-panel-expand")).toBeVisible();
  await expect(page.getByTestId("workflow-canvas-region")).toBeVisible();

  await page.getByTestId("workflow-node-panel-expand").click();
  await expect(page.getByTestId("workflow-node-panel-collapse")).toBeVisible();

  await page.getByRole("button", { name: "添加主流程步骤" }).click();
  await page.getByTestId("workflow-property-panel-collapse").click();
  await expect(page.getByTestId("workflow-property-panel-expand")).toBeVisible();
  await expect(page.getByTestId("workflow-canvas-region")).toBeVisible();

  await page.getByTestId("workflow-property-panel-expand").click();
  await expect(page.getByTestId("workflow-property-panel-collapse")).toBeVisible();
});

test.describe("workflow editor smoke edit mode", () => {
  test.describe.configure({ mode: "serial" });

  test.beforeAll(async () => {
    const api = await createApiContext();

    try {
      const childSkill = await createSmokeSkill(api, "workflow-child");
      const childVersionId = await createVersion(api, childSkill.skillId, {
        version_label: "v1",
        clinical_intent: "Playwright smoke child skill",
        logic_notes: "This child skill exists only for workflow editor edit-mode smoke coverage.",
      });
      await publishVersion(api, childSkill.skillId, childVersionId);

      const workflowSkill = await createSmokeSkill(api, "workflow-parent");
      const workflowVersionId = await createVersion(api, workflowSkill.skillId, {
        version_label: "v1",
        clinical_intent: "Playwright smoke workflow",
        runtime_mode: "workflow",
        workflow_definition: buildLinearWorkflowDefinition([
          createWorkflowStep({
            nodeId: "skill_1",
            skillId: childSkill.skillId,
            skillName: childSkill.skillName,
            outputKey: "child_output",
          }),
        ]),
      });
      await publishVersion(api, workflowSkill.skillId, workflowVersionId);

      editFixture = {
        childSkill,
        workflowSkill,
      };
    } finally {
      await api.dispose();
    }
  });

  test.afterAll(async () => {
    if (createdSkillIds.length === 0) {
      return;
    }

    const api = await createApiContext();
    const cleanupErrors: string[] = [];

    try {
      for (const skillId of [...createdSkillIds].reverse()) {
        try {
          await cleanupSkill(api, skillId);
        } catch (error) {
          cleanupErrors.push(error instanceof Error ? error.message : String(error));
        }
      }
    } finally {
      await api.dispose();
    }

    if (cleanupErrors.length > 0) {
      throw new Error(`edit-mode smoke cleanup failed:\n${cleanupErrors.join("\n")}`);
    }
  });

  test("workflow editor smoke loads existing workflow workspace", async ({ page }) => {
    test.setTimeout(120_000);

    if (!editFixture) {
      throw new Error("edit-mode smoke fixture was not created");
    }

    await page.setViewportSize({ width: 1440, height: 960 });
    await page.goto(`/skill-studio/flow/${editFixture.workflowSkill.skillId}`);

    await expect(page.getByRole("textbox", { name: "输入 workflow 名称" })).toHaveValue(editFixture.workflowSkill.skillName);
    await expect(page.getByText("Flow Beta")).toBeVisible();
    await expect(page.getByTestId("workflow-canvas-region")).toBeVisible();
    await expect(page.getByTestId("workflow-property-panel-collapse")).toBeVisible();
    await expect(page.getByTestId("workflow-settings-button")).toBeVisible();
    await expect(page.getByTestId("workflow-runtime-button")).toBeVisible();
    await expect(page.getByText("v1").first()).toBeVisible();

    await page.getByTestId("workflow-settings-button").click();
    await expect(page.getByTestId("workflow-settings-dialog")).toBeVisible();
    await expect(page.getByTestId("workflow-settings-dialog")).toContainText("Workflow 设置");
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("workflow-settings-dialog")).toBeHidden();

    await page.getByTestId("workflow-runtime-button").click();
    await expect(page.getByTestId("workflow-runtime-sheet")).toBeVisible();
    await expect(page.getByTestId("workflow-runtime-sheet")).toContainText("这个 workflow 还没有历史运行");
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("workflow-runtime-sheet")).toBeHidden();

    await page.getByRole("button", { name: /主流程 Step 1/ }).click();
    await page.getByRole("button", { name: "展开完整编辑" }).first().click();
    await expect(page.getByTestId("workflow-full-detail-drawer")).toBeVisible();
    await expect(page.getByTestId("workflow-full-detail-drawer")).toContainText("完整编辑");
  });
});
