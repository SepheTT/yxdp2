import { expect, test, type Page } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";

import {
  mockChatConversation,
  type ChatAccessRole,
  type ChatConversationScenario,
  type ChatFixtureDiagnostics,
} from "./fixtures/chat-conversation-first";
import { loadE2EEnv } from "./test-env";

const env = loadE2EEnv(process.cwd());
const evidenceDir = resolve(
  process.cwd(),
  "../tasks/chat-ui-conversation-first-evidence",
);
mkdirSync(evidenceDir, { recursive: true });

type BrowserEvidence = {
  test: string;
  consoleErrors: string[];
  pageErrors: string[];
  failedRequests: string[];
  unexpectedApiRequests: string[];
};

const browserEvidence: BrowserEvidence[] = [];

function observeBrowser(page: Page, testName: string) {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  const failedRequests: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") consoleErrors.push(message.text());
  });
  page.on("pageerror", (error) => pageErrors.push(error.message));
  page.on("requestfailed", (request) => {
    failedRequests.push(`${request.method()} ${request.url()} ${request.failure()?.errorText || ""}`);
  });

  return (diagnostics: ChatFixtureDiagnostics) => {
    const record = {
      test: testName,
      consoleErrors,
      pageErrors,
      failedRequests,
      unexpectedApiRequests: diagnostics.unexpectedApiRequests,
    };
    browserEvidence.push(record);
    expect(record.consoleErrors, `${testName}: console.error`).toEqual([]);
    expect(record.pageErrors, `${testName}: pageerror`).toEqual([]);
    expect(record.failedRequests, `${testName}: requestfailed`).toEqual([]);
    expect(record.unexpectedApiRequests, `${testName}: unexpected API`).toEqual([]);
  };
}

async function openScenario(
  page: Page,
  scenario: ChatConversationScenario,
  options: {
    role?: ChatAccessRole;
    accessProfile?: "standard" | "chat_first";
    viewport?: { width: number; height: number };
  } = {},
) {
  if (options.viewport) await page.setViewportSize(options.viewport);
  const diagnostics = await mockChatConversation(page, scenario, {
    apiBaseUrl: env.apiBaseUrl,
    baseUrl: env.baseUrl,
    role: options.role,
    accessProfile: options.accessProfile,
  });
  await page.goto(`/chat/e2e-chat-${scenario}`);
  await expect(page.getByTestId("chat-composer")).toBeVisible();
  return diagnostics;
}

async function assertConversationContract(page: Page) {
  const turnCounts = await page.locator("[data-assistant-turn-root]").evaluateAll((turns) =>
    turns.map((turn) => ({
      primary: turn.querySelectorAll("[data-assistant-primary-surface]").length,
      diagnostics: turn.querySelectorAll("[data-assistant-diagnostics-trigger]").length,
    })),
  );
  expect(turnCounts.length).toBeGreaterThan(0);
  for (const count of turnCounts) {
    expect(count.primary).toBeLessThanOrEqual(1);
    expect(count.diagnostics).toBeLessThanOrEqual(1);
  }
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(1);
}

async function assertDuplicatePrimarySurfaceIsRejected(page: Page) {
  const firstTurn = page.locator("[data-assistant-turn-root]").first();
  await expect(firstTurn).toBeVisible();
  await firstTurn.evaluate((turn) => {
    const probe = document.createElement("div");
    probe.dataset.assistantPrimarySurface = "true";
    probe.dataset.contractProbe = "duplicate-primary";
    turn.appendChild(probe);
  });

  let rejected = false;
  try {
    await assertConversationContract(page);
  } catch {
    rejected = true;
  } finally {
    await page.locator("[data-contract-probe='duplicate-primary']").evaluateAll((probes) => {
      probes.forEach((probe) => probe.remove());
    });
  }

  expect(rejected).toBe(true);
  await assertConversationContract(page);
}

async function installRunningResultStream(page: Page) {
  await page.evaluate(() => {
    const originalFetch = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const url = typeof input === "string"
        ? input
        : input instanceof URL
          ? input.toString()
          : input.url;
      if (
        String(init?.method || "GET").toUpperCase() !== "POST"
        || !url.endsWith("/chat/sessions/e2e-chat-running-result/messages")
      ) {
        return originalFetch(input, init);
      }

      const encoder = new TextEncoder();
      const stream = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(encoder.encode(
            '9:{"toolCallId":"tool-active-e2e","toolName":"run_skill","args":{}}\n'
            + '2:[{"type":"run_progress","toolCallId":"tool-active-e2e","runId":"run-active-e2e","events":[{"seq":1,"event_type":"tool_call_started","status":"running","label":"正在整理"}]}]\n',
          ));
          window.setTimeout(() => {
            controller.enqueue(encoder.encode(
              'a:{"toolCallId":"tool-active-e2e","result":"{\\"run_id\\":\\"run-active-e2e\\",\\"skill_name\\":\\"摘要能力\\",\\"output\\":\\"实时生成的可用结果保持可见。\\",\\"output_format\\":\\"text\\"}"}\n',
            ));
          }, 100);
          window.setTimeout(() => {
            controller.enqueue(encoder.encode(
              '2:[{"type":"run_progress","toolCallId":"tool-active-e2e","runId":"run-active-e2e","events":[{"seq":2,"event_type":"tool_call_finished","status":"success","label":"整理完成"}]}]\n',
            ));
          }, 1_000);
          window.setTimeout(() => {
            controller.enqueue(encoder.encode(
              'd:{"finishReason":"stop","usage":{"promptTokens":0,"completionTokens":0}}\n',
            ));
            controller.close();
          }, 1_500);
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
  });
}

async function capture(
  page: Page,
  scenario: string,
  accessProfile: string,
  viewport: string,
) {
  await page.screenshot({
    path: resolve(evidenceDir, `${scenario}-${accessProfile}-${viewport}.png`),
    fullPage: false,
  });
}

test.describe.serial("conversation-first chat", () => {
  test.afterAll(() => {
    writeFileSync(
      resolve(evidenceDir, "console.json"),
      `${JSON.stringify(browserEvidence, null, 2)}\n`,
      "utf8",
    );
  });

  test("plain answer stays direct and composer menus remain keyboard reachable", async ({ page }) => {
    const finishObservation = observeBrowser(page, "plain");
    const diagnostics = await openScenario(page, "plain", {
      viewport: { width: 1440, height: 900 },
    });

    await expect(page.getByText("这是一条普通回答。", { exact: false })).toBeVisible();
    await expect(page.locator("[data-assistant-turn-card]")).toHaveCount(1);
    await expect(page.locator("[data-assistant-primary-kind='text']")).toHaveCount(1);
    await expect(page.getByText("查看结果", { exact: true })).toHaveCount(0);
    await expect(page.locator("[data-assistant-diagnostics-trigger]")).toHaveCount(0);

    const textbox = page.getByRole("textbox", { name: "消息" });
    const addButton = page.getByRole("button", { name: "添加内容" });
    const toolsButton = page.getByRole("button", { name: "工具" });
    await addButton.click();
    await expect(page.getByRole("button", { name: "上传附件" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(addButton).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(textbox).toBeFocused();

    await toolsButton.click();
    await expect(page.getByRole("button", { name: "快速模型" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(toolsButton).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(addButton).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(textbox).toBeFocused();

    await assertConversationContract(page);
    await assertDuplicatePrimarySurfaceIsRejected(page);
    await capture(page, "plain", "standard-member", "1440x900");

    await textbox.fill("第一行");
    await textbox.press("Enter");
    await expect(textbox).toHaveValue("第一行\n");
    expect(diagnostics.submittedMessages).toHaveLength(0);
    const responsePromise = page.waitForResponse((response) =>
      response.request().method() === "POST"
      && response.url().endsWith("/chat/sessions/e2e-chat-plain/messages"),
    );
    await textbox.press("Shift+Enter");
    await responsePromise;
    await expect.poll(() => diagnostics.submittedMessages.length).toBe(1);
    finishObservation(diagnostics);
  });

  test("one capability prompt submits the exact selected capability once", async ({ page }) => {
    const finishObservation = observeBrowser(page, "selection");
    const diagnostics = await openScenario(page, "selection", {
      viewport: { width: 1280, height: 800 },
    });

    for (const ordinal of [1, 6, 10, 20]) {
      await expect(page.getByText("请选择一个能力继续", { exact: true })).toHaveCount(1);
      await expect(page.getByRole("button", { name: /选择能力/ })).toHaveCount(20);
      const responsePromise = page.waitForResponse((response) =>
        response.request().method() === "POST"
        && response.url().endsWith("/chat/sessions/e2e-chat-selection/messages"),
      );
      await page.getByRole("button", {
        name: `选择能力 ${ordinal}：能力 ${ordinal}`,
      }).click();
      await responsePromise;
      await expect.poll(() => diagnostics.submittedMessages.length).toBe(
        [1, 6, 10, 20].indexOf(ordinal) + 1,
      );
      expect(diagnostics.submittedMessages.at(-1)?.requested_skill_id).toBe(`skill-${ordinal}`);
      await expect(page.getByRole("button", { name: "停止生成" })).toHaveCount(0);
      if (ordinal !== 20) {
        await page.reload();
        await expect(page.getByRole("button", {
          name: `选择能力 ${ordinal + 1}：能力 ${ordinal + 1}`,
        })).toBeVisible();
      }
    }

    await assertConversationContract(page);
    await capture(page, "selection", "standard-member", "1280x800");
    finishObservation(diagnostics);
  });

  test("running and cancelled turns keep usable results visible", async ({ page }) => {
    const finishObservation = observeBrowser(page, "running-result");
    const diagnostics = await openScenario(page, "running-result", {
      viewport: { width: 1280, height: 800 },
    });

    await expect(page.getByText(/可用结果已经生成/)).toBeVisible();
    await expect(page.getByText(/取消前已经生成/)).toBeVisible();
    await installRunningResultStream(page);
    const textbox = page.getByRole("textbox", { name: "消息" });
    await textbox.fill("继续生成");
    await textbox.press("Shift+Enter");
    const activeResult = page.getByText("实时生成的可用结果保持可见。", { exact: true });
    await expect(activeResult).toBeVisible();
    const activeTurn = page.locator("[data-assistant-turn-root]", { has: activeResult });
    await expect(activeTurn.locator("[data-assistant-turn-status='running']")).toHaveCount(1);
    await expect(activeTurn.locator("[data-assistant-turn-status='success']")).toHaveCount(1);
    await expect(activeResult).toBeVisible();
    await expect(page.getByRole("button", { name: "停止生成" })).toHaveCount(0);
    await assertConversationContract(page);
    await capture(page, "running-result", "standard-member", "1280x800");
    finishObservation(diagnostics);
  });

  test("multi-file result keeps both distinct artifacts and download works", async ({ page }) => {
    const finishObservation = observeBrowser(page, "multi-artifact");
    const diagnostics = await openScenario(page, "multi-artifact", {
      viewport: { width: 1440, height: 900 },
    });

    await expect(page.getByText("slides.pptx", { exact: true })).toHaveCount(1);
    await expect(page.getByText("notes.md", { exact: true })).toHaveCount(1);
    const downloadPromise = page.waitForEvent("download");
    await page.getByRole("button", { name: /slides\.pptx/ }).click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toBe("slides.pptx");

    await assertConversationContract(page);
    await capture(page, "multi-artifact", "standard-member", "1440x900");
    finishObservation(diagnostics);
  });

  test("grounded answer keeps evidence in the same primary surface", async ({ page }) => {
    const finishObservation = observeBrowser(page, "grounded");
    const diagnostics = await openScenario(page, "grounded", {
      role: "admin",
      viewport: { width: 1440, height: 900 },
    });

    await expect(page.getByText("基于已审核知识")).toBeVisible();
    await expect(page.getByTestId("approved-source-evidence")).toBeVisible();
    await expect(page.locator("[data-assistant-primary-kind='grounded_answer']")).toHaveCount(1);
    await expect(page.getByText("grounded-evidence.md", { exact: true })).toHaveCount(1);
    const downloadPromise = page.waitForEvent("download");
    await page.getByRole("button", { name: /grounded-evidence\.md/ }).click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toBe("grounded-evidence.md");
    await assertConversationContract(page);
    await capture(page, "grounded", "standard-admin", "1440x900");
    finishObservation(diagnostics);
  });

  test("partial result leads with usable content and exposes one diagnostic entry", async ({ page }) => {
    const finishObservation = observeBrowser(page, "partial");
    const diagnostics = await openScenario(page, "partial", {
      viewport: { width: 1280, height: 800 },
    });

    await expect(page.getByText(/核心结论已经整理完成/)).toBeVisible();
    await expect(page.locator("[data-assistant-diagnostics-trigger]")).toHaveCount(1);
    await expect(page.locator("[data-assistant-primary-kind='failure']")).toHaveCount(0);
    await assertConversationContract(page);
    await capture(page, "partial", "standard-member", "1280x800");
    finishObservation(diagnostics);
  });

  test("terminal empty failure renders one honest failure surface", async ({ page }) => {
    const finishObservation = observeBrowser(page, "failure");
    const diagnostics = await openScenario(page, "failure", {
      viewport: { width: 1280, height: 800 },
    });

    await expect(page.locator("[data-assistant-primary-kind='failure']")).toHaveCount(1);
    await expect(page.getByText("未能完成")).toBeVisible();
    await expect(page.getByRole("button", { name: /重试/ })).toHaveCount(0);
    await assertConversationContract(page);
    await capture(page, "failure", "standard-member", "1280x800");
    finishObservation(diagnostics);
  });

  for (const role of ["admin", "member", "viewer"] as const) {
    test(`${role} keeps current Chat reachability`, async ({ page }) => {
      const finishObservation = observeBrowser(page, `role-${role}`);
      const diagnostics = await openScenario(page, "plain", {
        role,
        viewport: { width: 1280, height: 800 },
      });
      await expect(page.getByText("普通回答", { exact: true }).first()).toBeVisible();
      await assertConversationContract(page);
      finishObservation(diagnostics);
    });
  }

  for (const sidebarState of ["true", "false"] as const) {
    test(`chat does not overwrite global sidebar_state=${sidebarState}`, async ({ page, context }) => {
      await context.addCookies([{
        name: "sidebar_state",
        value: sidebarState,
        url: env.baseUrl,
      }]);
      const finishObservation = observeBrowser(page, `sidebar-${sidebarState}`);
      const diagnostics = await openScenario(page, "plain", {
        viewport: { width: 1280, height: 800 },
      });
      const cookie = (await context.cookies(env.baseUrl)).find((item) => item.name === "sidebar_state");
      expect(cookie?.value).toBe(sidebarState);
      finishObservation(diagnostics);
    });
  }

  test("chat_first mobile shell opens and closes the session Sheet", async ({ page }) => {
    const finishObservation = observeBrowser(page, "chat-first-mobile");
    const diagnostics = await openScenario(page, "plain", {
      accessProfile: "chat_first",
      viewport: { width: 390, height: 844 },
    });

    await page.getByRole("button", { name: "打开会话列表" }).click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await page.getByRole("link", { name: /普通回答/ }).click();
    await expect(page.getByRole("dialog")).toBeHidden();
    await assertConversationContract(page);
    await capture(page, "plain", "chat-first-member", "390x844");
    finishObservation(diagnostics);
  });
});
