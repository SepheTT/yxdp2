import { expect, test } from "@playwright/test";

import { mockChatConversation } from "./fixtures/chat-conversation-first";
import { loadE2EEnv } from "./test-env";


const env = loadE2EEnv(process.cwd());


test("Pi canary UI locks the model, sends a stable client id, and awaits durable reset", async ({ page }) => {
  const diagnostics = await mockChatConversation(page, "plain", {
    apiBaseUrl: env.apiBaseUrl,
    baseUrl: env.baseUrl,
    runtimeKind: "pi_v1",
  });
  await page.goto("/chat/e2e-chat-plain");
  await expect(page.getByTestId("chat-composer")).toBeVisible();

  await page.getByRole("button", { name: "工具" }).click();
  await expect(page.getByText("模型（本会话已锁定）")).toBeVisible();
  await expect(page.getByRole("button", { name: "默认模型" })).toBeDisabled();
  await page.keyboard.press("Escape");

  const textbox = page.getByRole("textbox", { name: "消息" });
  await textbox.fill("Pi canary turn");
  const response = page.waitForResponse((candidate) => (
    candidate.request().method() === "POST"
    && candidate.url().endsWith("/chat/sessions/e2e-chat-plain/messages")
  ));
  await textbox.press("Shift+Enter");
  await response;
  const submitted = diagnostics.submittedMessages.at(-1);
  expect(submitted?.content).toBe("Pi canary turn");
  expect(typeof submitted?.client_message_id).toBe("string");
  expect(String(submitted?.client_message_id || "").length).toBeGreaterThan(0);

  await page.getByRole("button", { name: "更多输入选项" }).click();
  await page.getByText("清空上下文", { exact: true }).click();
  await page.getByRole("button", { name: "工具" }).click();
  await expect(page.getByText("模型", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "默认模型" })).toBeEnabled();
  expect(diagnostics.unexpectedApiRequests).toEqual([]);
});
