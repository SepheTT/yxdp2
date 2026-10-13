import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";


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


async function main() {
  const {render, screen, fireEvent, cleanup} = await import("@testing-library/react");
  const {AgentActivityCard} = await import("./AgentActivityCard");
  const {mergeRunProgressState, normalizeRunProgressByToolCall} = await import("@/lib/run-progress");
  const {buildAgentActivityView} = await import("./agentActivity");
  const events = ["开始检索资料","检索完成","检索排序服务降级","读取资料中","资料读取完成","生成回答中","生成调用结束","开始补充检索与读取","资料读取完成","生成回答中"].map((label,index)=>({
    seq:index+1,event_type:"source_qa_progress",status:"running",label,detail:"设备制度 · 第2页",
    payload:{mode:"source_qa",elapsed_ms:1250}}));
  const initial={runId:"r",status:"running",events:events.slice(0,6)};
  const merged=mergeRunProgressState(initial,{runId:"r",events:events.slice(4)});
  assert.equal(merged.events.length,10);
  assert.equal(merged.events[9].label,"生成回答中");
  const mounted=render(<AgentActivityCard mode="source_qa" runProgress={merged} />);
  // 卡片首行的词已按用户口径从「执行过程」改成「思考过程」（ExecutionTimeline.tsx）。
  assert.ok(screen.getByText("思考过程"));
  assert.ok(screen.getByRole("button",{name:"收起过程（10）"}));
  assert.equal(document.querySelectorAll("details, summary").length,0);
  assert.equal(screen.getAllByText("设备制度 · 第2页").length,10);
  assert.equal(screen.getByRole("list",{name:"执行步骤"}).querySelectorAll("button").length,0);
  assert.equal(document.querySelectorAll('[data-step-status="running"]').length,1);
  assert.equal(document.querySelectorAll('[data-step-status="success"]').length,0);
  assert.ok(document.body.textContent?.includes("1.25 秒"));
  // Manual collapse is respected across new events and completion.
  fireEvent.click(screen.getByRole("button",{name:"收起过程（10）"}));
  const terminal={...merged,status:"success",events:[...events,{seq:11,event_type:"source_qa_progress",status:"success",label:"回答已生成",detail:"未独立模型核查"}]};
  mounted.rerender(<AgentActivityCard mode="source_qa" runProgress={terminal} isComplete />);
  fireEvent.click(screen.getByRole("button",{name:"查看过程（11）"}));
  assert.ok(screen.getByText("回答已生成"));
  assert.equal(buildAgentActivityView(terminal,{mode:"source_qa"}).steps.length,11);
  cleanup();
  const history=normalizeRunProgressByToolCall({t:terminal});
  render(<AgentActivityCard mode="source_qa" runProgress={history.t} isComplete />);
  // 2026-09-26 口径变更（用户："思考过程输出正文了，那个思考过程就可以收起来了"）：
  // 思考进入**终态**就自动收起 —— 所以终态卡片默认是「查看过程（N）」，内容要**点开才可见**。
  assert.ok(screen.getByRole("button",{name:"查看过程（11）"}));
  fireEvent.click(screen.getByRole("button",{name:"查看过程（11）"}));
  assert.ok(screen.getByText("回答已生成"));
  assert.equal(document.querySelectorAll('[data-step-status="running"]').length,0);
  cleanup();
  for (const status of ["failed","cancelled"]) {
    render(<AgentActivityCard mode="source_qa" runProgress={{...merged,status}} isComplete />);
    assert.equal(screen.queryByText("完成"),null);
    assert.ok(screen.getByText(status === "failed" ? "未完成" : "已停止"));
    // 终态（failed/cancelled）同样自动收起；点开后才看得到步骤内容。
    fireEvent.click(screen.getByRole("button",{name:"查看过程（10）"}));
    assert.ok(screen.getByText("开始检索资料"));cleanup();
  }
  // Enhanced path retains its existing view and no source-QA label.
  render(<AgentActivityCard runProgress={{runId:"r",events:[{seq:1,event_type:"tool_started",status:"running",label:"读取原文"}]}} />);
  assert.ok(screen.getByText("思考过程"));
  assert.ok(screen.getByText("增强核验"));
  assert.equal(screen.queryByText("未独立模型核查"),null);
  assert.ok(screen.getAllByText("读取原文").length > 0);
  cleanup();
  const deepEvents = Array.from({length:9},(_,i)=>({seq:i+1,event_type:"tool_call_finished",status:"done",label:`实际动作${i}`,detail:"已保存回执"}));
  render(<AgentActivityCard runProgress={{runId:"d",status:"success",events:deepEvents}} isComplete />);
  // 终态自动收起 → 先点开，再断言内容（步骤本身必须完整渲染 9 条）。
  fireEvent.click(screen.getByRole("button",{name:"查看过程（9）"}));
  assert.equal(screen.getByRole("list",{name:"执行步骤"}).querySelectorAll("li").length,9);
  assert.ok(screen.getByText("实际动作0"));
  assert.equal(screen.queryByText(/秒/),null,"missing timings must not be invented");
  cleanup();console.log("source QA shared card, replay, inline timeline, failure/cancel and enhanced compatibility passed");
}
main().catch(error=>{console.error(error);process.exitCode=1;});
