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
  const {AgentActivityCard,sourceQaElapsed} = await import("./AgentActivityCard");
  const {mergeRunProgressState, normalizeRunProgressByToolCall} = await import("@/lib/run-progress");
  const {buildAgentActivityView} = await import("./agentActivity");
  const events = ["开始检索资料","检索完成","检索排序服务降级","读取资料中","资料读取完成","生成回答中","生成调用结束","开始补充检索与读取","资料读取完成","生成回答中"].map((label,index)=>({
    seq:index+1,event_type:"source_qa_progress",status:"running",label,detail:"设备制度 · 第2页",
    payload:{mode:"source_qa",elapsed_ms:1250}}));
  const displayCases = [
    ["开始检索资料", "仅展示实际执行记录；本模式无独立模型核查。", "开始检索资料", undefined],
    ["读取已认准的资料", "第 2 页", "读取选中的原文", "第 2 页"],
    ["生成调用结束", "完整接收", "已收到回答内容", undefined],
    ["生成调用结束", "响应未完整接收", "回答内容未收全", undefined],
    ["生成调用结束", "其他详情", "生成调用结束", "其他详情"],
  ] as const;
  const translated = buildAgentActivityView({
    runId: "old-result", status: "running",
    events: displayCases.map(([label, detail], index) => ({ ...events[0], seq: index + 1, label, detail })),
  });
  assert.deepEqual(translated.steps.map((step) => [step.title, step.summary]), displayCases.map(([, , title, summary]) => [title, summary]));
  const initial={runId:"r",status:"running",events:events.slice(0,6)};
  const merged=mergeRunProgressState(initial,{runId:"r",events:events.slice(4)});
  assert.equal(merged.events.length,10);
  assert.equal(merged.events[9].label,"生成回答中");
  const mounted=render(<AgentActivityCard mode="source_qa" runProgress={merged} />);
  const summary=screen.getByRole("button",{name:"进行中 · 正在查资料"});
  assert.equal(summary.getAttribute("aria-expanded"),"false");
  assert.equal(screen.queryByRole("list",{name:"执行步骤"}),null);
  fireEvent.click(summary);
  assert.equal(screen.getByRole("list",{name:"执行步骤"}).querySelectorAll("li").length,10);
  assert.equal(document.querySelectorAll('[data-step-status="running"]').length,1);
  assert.equal(screen.queryByText("设备制度 · 第2页"),null);
  const terminal={...merged,status:"success",events:[
    {...events[0],created_at:"2026-11-24T01:00:00Z"},
    {seq:11,event_type:"source_qa_progress",status:"success",label:"回答已生成",created_at:"2026-11-24T01:00:03Z"},
  ]};
  mounted.rerender(<AgentActivityCard mode="source_qa" sourceQaHasSources runProgress={terminal} isComplete />);
  assert.equal(screen.getByRole("button",{name:/查过资料.*3.00 秒/}).getAttribute("aria-expanded"),"true");
  assert.ok(screen.getByText("回答已生成"));
  assert.equal(sourceQaElapsed(terminal.events),3000);
  assert.equal(sourceQaElapsed([terminal.events[1]]),undefined);
  assert.equal(sourceQaElapsed([{...terminal.events[0],payload:{mode:"source_qa",elapsed_ms:1250,historical_summary:true}},terminal.events[1]]),undefined);
  cleanup();
  const history=normalizeRunProgressByToolCall({t:terminal});
  render(<AgentActivityCard mode="source_qa" sourceQaHasSources runProgress={history.t} isComplete />);
  assert.equal(screen.getByRole("button",{name:/查过资料/}).getAttribute("aria-expanded"),"false");
  fireEvent.click(screen.getByRole("button",{name:/查过资料/}));
  assert.ok(screen.getByText("回答已生成"));
  cleanup();
  for (const status of ["failed","cancelled"]) {
    render(<AgentActivityCard mode="source_qa" runProgress={{...merged,status}} isComplete />);
    assert.equal(screen.queryByText("没跑完"),null);
    fireEvent.click(screen.getByRole("button",{name:"查看处理过程"}));
    assert.ok(screen.getByText("开始检索资料"));cleanup();
  }
  render(<AgentActivityCard mode="source_qa" runProgress={{...merged,status:"unknown"}} />);
  assert.ok(screen.getByRole("button",{name:"查看处理过程"}));
  assert.equal(screen.queryByText("没跑完"),null);
  cleanup();
  // Enhanced path retains its existing view and no source-QA label.
  render(<AgentActivityCard runProgress={{runId:"r",events:[{seq:1,event_type:"tool_started",status:"running",label:"读取原文"}]}} />);
  assert.ok(screen.getByText("执行过程"));
  assert.ok(screen.getByText("回答与核对"));
  assert.equal(screen.queryByText("未独立模型核查"),null);
  assert.ok(screen.getAllByText("读取原文").length > 0);
  cleanup();
  const deepEvents = Array.from({length:9},(_,i)=>({seq:i+1,event_type:"tool_call_finished",status:"done",label:`实际动作${i}`,detail:"已保存回执"}));
  render(<AgentActivityCard runProgress={{runId:"d",status:"success",events:deepEvents}} isComplete />);
  assert.equal(screen.getByRole("list",{name:"执行步骤"}).querySelectorAll("li").length,9);
  assert.ok(screen.getByText("实际动作0"));
  assert.equal(screen.queryByText(/秒/),null,"missing timings must not be invented");
  cleanup();console.log("source QA shared card, replay, inline timeline, failure/cancel and enhanced compatibility passed");
}
main().catch(error=>{console.error(error);process.exitCode=1;});
