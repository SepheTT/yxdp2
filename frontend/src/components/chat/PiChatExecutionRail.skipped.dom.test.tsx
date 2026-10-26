/**
 * A step the host refused before it ran reads "未执行" with its reason, not as a failure.
 * Run with: npx tsx src/components/chat/PiChatExecutionRail.skipped.dom.test.tsx
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window, document: dom.window.document, navigator: dom.window.navigator,
  localStorage: dom.window.localStorage, HTMLElement: dom.window.HTMLElement, Element: dom.window.Element,
  Node: dom.window.Node, NodeFilter: dom.window.NodeFilter, Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent, MutationObserver: dom.window.MutationObserver, DOMRect: dom.window.DOMRect,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) Object.defineProperty(globalThis, key, { value, configurable: true });
Object.assign(globalThis, {
  React, IS_REACT_ACT_ENVIRONMENT: true,
  ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
  requestAnimationFrame: (fn: FrameRequestCallback) => setTimeout(() => fn(Date.now()), 0),
  cancelAnimationFrame: clearTimeout,
});

async function main() {
  const { render, cleanup } = await import("@testing-library/react");
  const { PiChatExecutionRail } = await import("./PiChatExecutionRail");
  const { parsePiChatActivity } = await import("../../lib/pi-chat-activity");
  const reason = "需先确定使用哪个能力，确定前平台不执行这一步";
  const snapshot = (overrides: Record<string, unknown> = {}) => ({
    contract_version: "pi_chat_activity/v1", snapshot_seq: 3, revision: "b".repeat(64), run_status: "success",
    actions: [
      { action_id: "tool:1", kind: "file_work", title: "查看文件", summary: reason, status: "skipped" },
      { action_id: "tool:2", kind: "skill_call", title: "查找可用能力", status: "success" },
      { action_id: "tool:3", kind: "skill_call", title: "等待选择能力", status: "success" },
    ],
    summary: { tool_calls: 3, adopted_documents: 0, verification: "passed" },
    ...overrides,
  });

  const activity = parsePiChatActivity(snapshot());
  assert.ok(activity, "a refused-before-running step is a valid activity snapshot");
  assert.equal(activity!.actions[0].status, "skipped");
  assert.equal(parsePiChatActivity(snapshot({ run_status: "skipped" })), null, "a run itself is never skipped");

  const view = render(<PiChatExecutionRail activity={activity!} onSelectRef={() => undefined} />);
  const rows = Array.from(view.container.querySelectorAll('[data-testid="pi-activity-action"]'));
  assert.equal(rows.length, 3);
  assert.equal(rows[0].getAttribute("data-step-status"), "skipped");
  assert.match(rows[0].textContent || "", /查看文件/);
  assert.match(rows[0].textContent || "", /未执行/);
  assert.ok((rows[0].textContent || "").includes(reason), "the reason stays visible");
  assert.doesNotMatch(rows[0].textContent || "", /未完成/);
  assert.equal(rows[0].querySelector(".text-danger-fg"), null, "no failure styling for a refused step");
  cleanup();
  console.log("Pi rail skipped step: visible reason, not a failure, run status unaffected — PASS");
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
