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
    if (route.request().method() === "OPTIONS") {
      await route.fulfill({ status: 204, headers: corsHeaders });
      return;
    }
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
    if (route.request().method() === "OPTIONS") {
      await route.fulfill({ status: 204, headers: corsHeaders });
      return;
    }
    await route.fulfill({
      status: 200,
      headers: {
        ...corsHeaders,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        chat: true,
        chat_artifacts: true,
        mcp: false,
        skill_studio: true,
        studio_max_files: 8,
        scheduler: false,
        system_kb_tab: true,
      }),
    });
  });
}

type StudioStreamMockMode = "slow-fallback" | "pending-tool" | "streaming-text" | "error-then-recover";

async function installStudioStreamMock(page: Page, mode: StudioStreamMockMode): Promise<void> {
  await page.addInitScript(({ streamMode }) => {
    const originalFetch = window.fetch.bind(window);
    const encoder = new TextEncoder();
    let studioRequestCount = 0;

    window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string"
        ? input
        : input instanceof Request
          ? input.url
          : input.toString();

      if (!url.endsWith("/skill-studio/ai-create/messages")) {
        return originalFetch(input, init);
      }

      studioRequestCount += 1;
      if (streamMode === "error-then-recover" && studioRequestCount === 1) {
        await new Promise((resolve) => window.setTimeout(resolve, 600));
        return new Response("studio stream failed", {
          status: 500,
          headers: {
            "content-type": "text/plain; charset=utf-8",
          },
        });
      }

      const stream = new ReadableStream<Uint8Array>({
        start(controller) {
          if (streamMode === "pending-tool") {
            window.setTimeout(() => {
              controller.enqueue(encoder.encode(
                'b:{"toolCallId":"tool-create-1","toolName":"create_skill_from_chat"}\n'
                + '9:{"toolCallId":"tool-create-1","toolName":"create_skill_from_chat","args":{"skill_name":"测试技能"}}\n',
              ));
            }, 300);
          } else if (streamMode === "streaming-text") {
            window.setTimeout(() => {
              controller.enqueue(encoder.encode('0:"正在生成回复"\n'));
            }, 800);
          }

          const finishDelay = streamMode === "streaming-text" ? 2500 : 1500;
          window.setTimeout(() => {
            controller.enqueue(encoder.encode(
              '0:""\n'
              + 'd:{"finishReason":"stop","usage":{"promptTokens":0,"completionTokens":0}}\n',
            ));
            controller.close();
          }, finishDelay);
        },
      });

      return new Response(stream, {
        status: 200,
        headers: {
          "content-type": "text/plain; charset=utf-8",
          "x-vercel-ai-data-stream": "v1",
        },
      });
    };
  }, { streamMode: mode });
}

async function setupAiCreatePage(page: Page, mode: StudioStreamMockMode): Promise<void> {
  await installStudioStreamMock(page, mode);
  await mockApiCors(page);
  await mockAuthMe(page);
  await mockFeatureFlags(page);
  await page.goto("/skill-studio/ai-create?from=studio-start&returnTo=%2Fskill-studio");
}

async function sendCreateRequest(page: Page): Promise<void> {
  await page.getByPlaceholder("描述你想创建的技能...").fill("帮我创建一个文本翻译技能");
  await page.getByRole("button", { name: "发送" }).click();
}

function getChatBusyStatus(page: Page) {
  return page.getByTestId("ai-create-message-list").getByTestId("ai-create-busy-status");
}

test.describe("AI Create busy feedback", () => {
  test("shows fallback busy status while the studio stream emits no chunks", async ({ page }) => {
    await setupAiCreatePage(page, "slow-fallback");

    await sendCreateRequest(page);

    const busyStatus = getChatBusyStatus(page);
    await expect(busyStatus).toBeVisible({ timeout: 500 });
    await expect(busyStatus).toContainText("AI 处理中...");
    await expect(page.getByRole("button", { name: "AI 处理中" })).toHaveAttribute("title", "AI 处理中");

    await expect(busyStatus).toBeHidden({ timeout: 2500 });
    await expect(page.getByRole("button", { name: "发送" })).toBeVisible();
  });

  test("shows current-turn tool status when a studio tool call is pending", async ({ page }) => {
    await setupAiCreatePage(page, "pending-tool");

    await sendCreateRequest(page);

    const busyStatus = getChatBusyStatus(page);
    await expect(busyStatus).toBeVisible({ timeout: 500 });
    await expect(busyStatus).toContainText("AI 处理中...");
    await expect(busyStatus).toContainText("正在执行：创建技能...", { timeout: 1000 });
    await expect(busyStatus).toBeHidden({ timeout: 2500 });
  });

  test("hides the chat busy bubble once assistant text starts streaming", async ({ page }) => {
    await setupAiCreatePage(page, "streaming-text");

    await sendCreateRequest(page);

    const messageList = page.getByTestId("ai-create-message-list");
    const busyStatus = getChatBusyStatus(page);
    await expect(busyStatus).toBeVisible({ timeout: 500 });
    await expect(busyStatus).toContainText("AI 处理中...");

    await expect(messageList.getByText("正在生成回复")).toBeVisible({ timeout: 1000 });
    await expect(busyStatus).toBeHidden({ timeout: 500 });
    await expect(page.getByRole("button", { name: "AI 处理中" })).toHaveAttribute("title", "AI 处理中");
    await expect(page.getByRole("button", { name: "发送" })).toBeVisible({ timeout: 3000 });
  });

  test("shows busy feedback again when retrying after a studio stream error", async ({ page }) => {
    await setupAiCreatePage(page, "error-then-recover");

    await sendCreateRequest(page);

    const busyStatus = getChatBusyStatus(page);
    await expect(busyStatus).toBeVisible({ timeout: 500 });
    await expect(busyStatus).toContainText("AI 处理中...");

    await expect(page.getByRole("button", { name: "重试" })).toBeVisible({ timeout: 2500 });
    await expect(busyStatus).toBeHidden({ timeout: 1000 });

    await page.getByRole("button", { name: "重试" }).click();

    await expect(busyStatus).toBeVisible({ timeout: 500 });
    await expect(busyStatus).toContainText("AI 处理中...");
    await expect(page.getByRole("button", { name: "AI 处理中" })).toHaveAttribute("title", "AI 处理中");
    await expect(busyStatus).toBeHidden({ timeout: 2500 });
  });
});
