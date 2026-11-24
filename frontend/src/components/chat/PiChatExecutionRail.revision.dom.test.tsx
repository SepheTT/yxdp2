import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import { mock } from "./entry-audit-test-support";


const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "localStorage", { value: dom.window.localStorage, configurable: true });
for (const name of [
  "HTMLElement", "Element", "Node", "NodeFilter", "Event", "CustomEvent", "MutationObserver",
  "DOMRect", "HTMLTextAreaElement", "HTMLInputElement",
]) {
  Object.defineProperty(globalThis, name, {
    value: (dom.window as unknown as Record<string, unknown>)[name],
    configurable: true,
  });
}
Object.defineProperty(globalThis, "getComputedStyle", {
  value: dom.window.getComputedStyle.bind(dom.window),
  configurable: true,
});
Object.defineProperty(globalThis, "requestAnimationFrame", {
  value: (callback: FrameRequestCallback) => window.setTimeout(() => callback(Date.now()), 0),
  configurable: true,
});
Object.defineProperty(globalThis, "cancelAnimationFrame", {
  value: (handle: number) => window.clearTimeout(handle),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });


mock("../../lib/auth-context",{useOptionalAuth:()=>({user:{role:"admin"},loading:false})});

async function main() {
  const { render, fireEvent, screen, cleanup } = await import("@testing-library/react");
  const { PiChatExecutionRail } = await import("./PiChatExecutionRail");
  const { parsePiChatActivity } = await import("../../lib/pi-chat-activity");
  const summary = "回答未通过来源支持核验，后续修订未形成有效的新候选，本轮未发布答案。";
  const activity = parsePiChatActivity({contract_version:"pi_chat_activity/v1",snapshot_seq:2,revision:"a".repeat(64),run_status:"failed",
    actions:[{action_id:"finalization",kind:"finalization",title:"整理依据并生成答案",summary,status:"failed"}],
    summary:{tool_calls:2,adopted_documents:0,verification:"passed"},
    admin:{run_id:"constructed-run",model_calls:0,verification:"passed"}})!;
  render(<PiChatExecutionRail activity={activity} onSelectRef={() => undefined} />);
  assert.ok(screen.getAllByText(summary).length > 0);
  const diagnostics=screen.getByText("技术详情").closest("details")!;
  diagnostics.open=true;fireEvent(diagnostics,new window.Event("toggle"));
  assert.ok(screen.getByText("流程收尾检查通过，不代表回答或内容审核通过"));
  assert.ok(screen.getAllByText(/未完成/).length > 0);
  cleanup();
  console.log("revision failure UI and Completion distinction: PASS");
}
main().catch(error => {console.error(error);process.exitCode=1;});
