import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import type { RunProgressState } from "@/lib/run-progress";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window, document: dom.window.document, navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement, Event: dom.window.Event, React,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window), IS_REACT_ACT_ENVIRONMENT: true,
  requestAnimationFrame: (callback: FrameRequestCallback) => window.setTimeout(() => callback(Date.now()), 0),
  cancelAnimationFrame: (handle: number) => window.clearTimeout(handle),
})) Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });

async function run() {
  const { cleanup, fireEvent, render } = await import("@testing-library/react");
  const { AgentActivityCard } = await import("./AgentActivityCard");
  let passed = 0;
  let failed = 0;
  function test(name: string, fn: () => void) {
    try {
      fn();
      passed++;
      console.log(`  ✓ ${name}`);
    } catch (error) {
      failed++;
      console.error(`  ✗ ${name}: ${error}`);
    } finally {
      cleanup();
    }
  }

  function progress(status: string): RunProgressState {
    return {
      runId: "partial-run", status,
      events: ["in_progress", "pending", "completed"].map((taskStatus, index) => ({
        seq: index + 1, event_type: "agent_task_created", status: "done", label: "任务更新",
        payload: { task: { task_id: String(index), subject: `检索任务${index}`, status: taskStatus } },
      })),
    };
  }

  for (const status of ["success", "failed", "cancelled", "running"]) {
    test(`terminal tasks stop spinning (${status === "running" ? "isComplete" : status})`, () => {
      const view = render(<AgentActivityCard runProgress={progress(status)} isComplete={status === "running"} />);
      // 用户口径（2026-09-26）：思考一进入**终态**就自动收起 —— 终态卡片默认是「查看过程（N）」，
      // 任务行要**点开才可见**（与 SourceQaProgress.dom.test.tsx、PiChatExperience.dom.test.tsx 同一处理）。
      // 进行中仍保持展开，此时按钮文案是「收起过程」，不需要也不应该点。
      const expand = view.queryByRole("button", { name: /查看过程/ });
      if (expand) fireEvent.click(expand);
      for (const index of [0, 1]) {
        const row = view.getByText(`检索任务${index}`).parentElement!;
        assert.ok(row.textContent?.includes("未完成"));
        assert.equal(row.querySelector(".animate-spin, .lucide-loader-circle, .lucide-circle-check"), null);
        assert.ok(row.querySelector("svg.text-muted-foreground, svg.text-warning-fg"));
      }
      const completed = view.getByText("检索任务2").parentElement!;
      assert.ok(completed.textContent?.includes("已完成"));
      assert.ok(completed.querySelector("svg.text-success-fg"));
      assert.ok(view.getByText("1/3 已完成 · 2 未完成"));
    });
  }

  test("running tasks keep their spinner and pending label", () => {
    const view = render(<AgentActivityCard runProgress={progress("running")} />);
    const active = view.getByText("检索任务0").parentElement!;
    assert.ok(active.querySelector("svg.animate-spin"));
    assert.ok(active.textContent?.includes("进行中"));
    const pending = view.getByText("检索任务1").parentElement!;
    assert.ok(pending.textContent?.includes("待处理"));
    assert.equal(pending.querySelector(".animate-spin"), null);
  });

  test("rerendering a finished run stops existing task spinners", () => {
    const view = render(<AgentActivityCard runProgress={progress("running")} />);
    assert.ok(view.getByText("检索任务0").parentElement!.querySelector(".animate-spin"));
    view.rerender(<AgentActivityCard runProgress={progress("success")} />);
    // 翻到终态会自动收起一次（用户口径 2026-09-26：正文出来了就把思考过程收起来），
    // 收起后任务行不在 DOM 里 —— 再点开「查看过程」才看得到，断言的是**重渲染后不再转圈**。
    fireEvent.click(view.getByRole("button", { name: /查看过程/ }));
    const row = view.getByText("检索任务0").parentElement!;
    assert.equal(row.querySelector(".animate-spin"), null);
    assert.ok(row.textContent?.includes("未完成"));
  });
  console.log(`${passed} passed, ${failed} failed`);
  dom.window.close();
  if (failed) process.exitCode = 1;
}

void run();
