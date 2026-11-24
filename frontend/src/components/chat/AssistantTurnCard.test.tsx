/**
 * Run with: npx tsx src/components/chat/AssistantTurnCard.test.tsx
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import type { AssistantTurnView } from "@/lib/assistantTurnView";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });

Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "HTMLElement", { value: dom.window.HTMLElement, configurable: true });
Object.defineProperty(globalThis, "Event", { value: dom.window.Event, configurable: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });
Object.defineProperty(globalThis, "getComputedStyle", { value: dom.window.getComputedStyle.bind(dom.window), configurable: true });
Object.defineProperty(globalThis, "requestAnimationFrame", {
  value: (callback: FrameRequestCallback) => window.setTimeout(() => callback(Date.now()), 0),
  configurable: true,
});
Object.defineProperty(globalThis, "cancelAnimationFrame", {
  value: (handle: number) => window.clearTimeout(handle),
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let role = "member";
const authPath = require.resolve("@/lib/auth-context");
require.cache[authPath] = { id: authPath, filename: authPath, loaded: true,
  exports: { useOptionalAuth: () => ({user:{role}}), useAuth: () => ({user:{role}}) } } as NodeModule;

let passed = 0;
let failed = 0;

async function run() {
  const { cleanup, fireEvent, render } = await import("@testing-library/react");
  const { AssistantTurnCard } = await import("./AssistantTurnCard");

  async function test(name: string, fn: () => void | Promise<void>) {
    cleanup();
    try {
      await fn();
      console.log(`  ✓ ${name}`);
      passed++;
    } catch (error) {
      console.error(`  ✗ ${name}`);
      console.error(`    ${error}`);
      failed++;
    }
  }

  function baseView(overrides: Partial<AssistantTurnView> = {}): AssistantTurnView {
    return {
      kind: "artifact_result",
      status: "success",
      primaryContent: {
        kind: "result_group",
        sourceBlockIds: ["m-1:tool:0"],
      },
      displayTitle: "济南天气预报",
      summary: "已生成结果，可在右侧查看。",
      bodies: [],
      primaryPanel: {
        id: "artifact-1",
        type: "markdown",
        code: "# 济南天气预报",
        language: "markdown",
        title: "济南天气预报",
        artifactId: "art-1",
      },
      actions: [{
        kind: "open_panel",
        key: "open:artifact:art-1",
        label: "查看结果",
        panelKey: "artifact:art-1",
        primary: true,
        artifactId: "art-1",
        panelData: {
          id: "artifact-1",
          type: "markdown",
          code: "# 济南天气预报",
          language: "markdown",
          title: "济南天气预报",
          artifactId: "art-1",
        },
      }],
      activitySummary: undefined,
      activityDetails: [],
      warnings: [],
      warningDetails: [],
      diagnostics: {
        warnings: [],
        activity: [],
      },
      resultUnits: [{
        key: "artifact:art-1",
        kind: "panel",
        panelKey: "artifact:art-1",
        artifactId: "art-1",
        label: "济南天气预报",
        primary: true,
        sourceBlockIds: ["m-1:tool:0"],
      }],
      hiddenDownloads: [],
      consumedBlockIds: [],
      consumedToolCallIds: [],
      consumedHiddenDownloadKeys: [],
      ...overrides,
    };
  }

  console.log("AssistantTurnCard tests:");

  await test("success chrome stays quiet and keeps primary result entry", () => {
    const view = render(
      <AssistantTurnCard
        view={baseView({ displayTitle: undefined })}
        artifactPanelState={{ isOpen: false }}
        onOpenArtifact={() => {}}
      />,
    );
    const chrome = view.getByTestId("assistant-turn-chrome");
    const text = chrome.textContent || "";
    assert.equal(text.includes("助手结果"), false);
    assert.equal(text.includes("完成"), false);
    assert.equal(text.includes("Default Agent 输出"), false);
    assert.equal(text.includes("Artifact"), false);
    assert.equal(text.includes("约 36 行"), false);
    assert.ok(view.getByRole("button", { name: /查看结果/ }));
  });

  await test("generic result titles and terminal activity summaries stay hidden", () => {
    const genericPanel = {
      id: "artifact-generic",
      type: "markdown" as const,
      code: "# 结果",
      language: "markdown",
      title: "Default Agent 输出",
      artifactId: "art-generic",
    };
    const view = render(
      <AssistantTurnCard
        view={baseView({
          displayTitle: undefined,
          primaryPanel: genericPanel,
          actions: [{
            kind: "open_panel",
            key: "open:artifact:art-generic",
            label: "查看结果",
            panelKey: "artifact:art-generic",
            primary: true,
            artifactId: "art-generic",
            panelData: genericPanel,
          }],
          resultUnits: [{
            key: "artifact:art-generic",
            kind: "panel",
            panelKey: "artifact:art-generic",
            artifactId: "art-generic",
            label: "Default Agent 输出",
            primary: true,
            sourceBlockIds: ["m-1:tool:0"],
          }],
          activitySummary: "执行完成",
          activityDetails: [{ key: "a-1", title: "执行完成", status: "success", tone: "info" }],
        })}
        artifactPanelState={{ isOpen: false }}
        onOpenArtifact={() => {}}
        timestamp="7/4 18:14"
      />,
    );
    const chromeText = view.getByTestId("assistant-turn-chrome").textContent || "";
    assert.equal(chromeText.includes("Default Agent 输出"), false);
    assert.equal(chromeText.includes("执行完成"), false);
    assert.ok(chromeText.includes("结果"));
    assert.equal(chromeText.includes("7/4 18:14"), false);
    assert.equal(view.queryByText("技术详情"), null);
    role = "admin";
    const detailsView = render(<AssistantTurnCard view={baseView({activityDetails:[{key:"a",title:"内部步骤",tone:"info"}]})}
      artifactPanelState={{isOpen:false}} timestamp="7/4 18:14"/>);
    const detail = detailsView.getByText("技术详情").closest("details")!;
    detail.open=true;
    fireEvent(detail,new window.Event("toggle"));
    assert.ok(detailsView.container.textContent?.includes("7/4 18:14"));
    role = "member";
  });

  await test("warning summary stays compact while details remain behind process entry", () => {
    const fixture = (
      <AssistantTurnCard
        view={baseView({
          status: "partial_success",
          warningSummary: {
            text: "网页详情受限，另有 1 项限制",
            count: 2,
            severity: "warning",
            affectsResult: true,
            category: "network_restricted",
            reasonCode: "private_ip",
          },
          warningDetails: [{
            key: "w-1",
            text: "DNS 解析到非公网地址：https://www.weather.com.cn/weather15d/101120101.shtml",
            tone: "error",
            category: "network_restricted",
            reasonCode: "private_ip",
            title: "网页详情受限",
            rawUrl: "https://www.weather.com.cn/weather15d/101120101.shtml",
            source: "web_fetch",
            severity: "warning",
            affectsResult: true,
          }],
          warnings: [{
            key: "w-1",
            text: "DNS 解析到非公网地址：https://www.weather.com.cn/weather15d/101120101.shtml",
            tone: "error",
            category: "network_restricted",
            reasonCode: "private_ip",
            title: "网页详情受限",
            severity: "warning",
            affectsResult: true,
          }],
          activityDetails: [{ key: "a-1", title: "读取网页", summary: "受限", status: "failed", tone: "warning" }],
        })}
        artifactPanelState={{ isOpen: false }}
        onOpenArtifact={() => {}}
      />
    );
    const view = render(fixture);
    const chrome = view.getByTestId("assistant-turn-chrome");
    const text = chrome.textContent || "";
    assert.ok(text.includes("有些网页没能打开，结果可能缺少相关内容。"));
    assert.equal(text.includes("weather.com.cn/weather15d"), false);

    assert.equal(view.queryByText("技术详情"), null);
    role = "admin";
    view.rerender(React.cloneElement(fixture,{key:"admin"}));
    const details = view.getByText("技术详情").closest("details")!;
    assert.equal(view.queryByText(/weather\.com\.cn/), null);
    details.open=true;
    fireEvent(details,new window.Event("toggle"));
    assert.ok(view.container.textContent?.includes("weather.com.cn/weather15d"));
    assert.ok(view.container.textContent?.includes("web_fetch"));
    assert.ok(view.container.textContent?.includes("有些网页没能打开，结果可能缺少相关内容。"));
    role = "member";
  });

  await test("capability selection is the single primary surface and asks once", () => {
    const view = render(
      <AssistantTurnCard
        view={baseView({
          kind: "activity",
          status: "partial_success",
          primaryContent: { kind: "progress", sourceBlockIds: ["m-1:tool:0"] },
          displayTitle: "需要处理",
          summary: "请选择一个能力继续。",
          primaryPanel: undefined,
          actions: [],
          resultUnits: [],
        })}
        artifactPanelState={{ isOpen: false }}
        selection={{
          reason: "ambiguous",
          seq: 1,
          candidates: [
            {
              skillId: "skill-1",
              skillVersionId: "version-1",
              name: "能力一",
              action: "inline",
              validatedTarget: { kind: "current_task", transport: "messages" },
              launchSummary: "在当前任务中使用",
              executionRoute: "child_run",
            },
            {
              skillId: "skill-2",
              skillVersionId: "version-2",
              name: "能力二",
              action: "dedicated",
              validatedTarget: { kind: "pinned_skill_chat" },
              launchSummary: "在新的专用任务中继续",
              executionRoute: "child_run",
            },
          ],
        }}
        onSelectCapability={() => {}}
      />,
    );
    assert.equal(view.container.querySelectorAll("[data-assistant-primary-surface]").length, 1);
    const text = view.container.textContent || "";
    assert.equal((text.match(/请选择一个能力继续/g) || []).length, 1);
    assert.equal(text.includes("请选择最合适的能力"), false);
    assert.equal(text.includes("部分完成"), false);
    assert.equal(view.getAllByRole("button", { name: /用这个：/ }).length, 2);
  });

  await test("native opt-out button shares selection status and submission guards", () => {
    for (const [chatStatus, submitting, hasOrigin] of [
      ["ready", false, true], ["streaming", false, true], ["submitted", false, true],
      ["ready", true, true], ["ready", false, false],
    ] as const) {
      cleanup();
      const selected: string[] = [];
      const view = render(<AssistantTurnCard
        view={baseView({ kind: "activity", primaryContent: { kind: "progress", sourceBlockIds: [] } })}
        artifactPanelState={{ isOpen: false }}
        chatStatus={chatStatus}
        selectionSubmitting={submitting}
        selection={{ reason: "ambiguous", seq: 1, candidates: [{
          skillId: "skill-1", skillVersionId: "v1", name: "能力一", action: "inline",
          validatedTarget: { kind: "current_task", transport: "messages" }, launchSummary: "在当前任务中使用",
          executionRoute: "child_run", selectionSourceTurnId: hasOrigin ? "origin-1" : undefined,
        }] }}
        onSelectCapability={() => undefined}
        onDeclineCapability={(origin) => selected.push(origin)}
      />);
      const button = view.getByRole("button", { name: "都不用，直接处理" }) as HTMLButtonElement;
      const disabled = chatStatus !== "ready" || submitting || !hasOrigin;
      assert.equal(button.disabled, disabled);
      fireEvent.click(button);
      assert.deepEqual(selected, disabled ? [] : ["origin-1"]);
      assert.ok(view.container.textContent?.includes("点击“用这个”后核对材料，再发送。"));
    }
  });

  await test("one result surface keeps multiple distinct files", () => {
    const view = render(
      <AssistantTurnCard
        view={baseView({
          kind: "artifact_group",
          primaryContent: { kind: "result_group", sourceBlockIds: ["m-1:tool:0"] },
          displayTitle: "已生成 2 个结果",
          summary: undefined,
          actions: [],
          resultUnits: [
            {
              key: "run:run-1:slides.pptx",
              kind: "run_file",
              runId: "run-1",
              path: "slides.pptx",
              label: "slides.pptx",
              primary: true,
              sourceBlockIds: ["m-1:tool:0"],
            },
            {
              key: "run:run-1:notes.md",
              kind: "run_file",
              runId: "run-1",
              path: "notes.md",
              label: "notes.md",
              sourceBlockIds: ["m-1:tool:0"],
            },
          ],
        })}
        artifactPanelState={{ isOpen: false }}
      />,
    );
    assert.equal(view.container.querySelectorAll("[data-assistant-primary-surface]").length, 1);
    assert.ok(view.container.textContent?.includes("slides.pptx"));
    assert.ok(view.container.textContent?.includes("notes.md"));
  });

  await test("file rows show each filename once while keeping an accessible download action", () => {
    const view = render(
      <AssistantTurnCard
        view={baseView({
          kind: "artifact_group",
          primaryContent: { kind: "result_group", sourceBlockIds: ["m-1:tool:0"] },
          displayTitle: "已生成 2 个结果",
          summary: "已生成 2 个结果，可在右侧查看。",
          actions: [{
            kind: "download",
            key: "download:run-1:slides.pptx",
            label: "slides.pptx",
            runId: "run-1",
            path: "slides.pptx",
            filename: "slides.pptx",
            sizeBytes: 2048,
          }],
          resultUnits: [{
            key: "run:run-1:slides.pptx",
            kind: "run_file",
            runId: "run-1",
            path: "slides.pptx",
            label: "slides.pptx",
            primary: true,
            sourceBlockIds: ["m-1:tool:0"],
          }],
        })}
        artifactPanelState={{ isOpen: false }}
      />,
    );
    assert.equal((view.container.textContent?.match(/slides\.pptx/g) || []).length, 1);
    assert.equal(view.container.textContent?.includes("可在右侧查看"), false);
    assert.ok(view.getByRole("button", { name: "下载 slides.pptx" }));
  });

  await test("session files action is visible in Chat and opens the file panel", () => {
    let opened = 0;
    const view = render(
      <AssistantTurnCard
        view={baseView({
          kind: "text_result",
          primaryContent: { kind: "text", sourceBlockIds: ["m-1:tool:0"] },
          displayTitle: undefined,
          summary: "文件已生成。",
          primaryPanel: undefined,
          actions: [{
            kind: "open_session_files",
            key: "session-files:art-pptx-1",
            label: "会话文件",
            artifactIds: ["art-pptx-1"],
          }],
          resultUnits: [],
        })}
        artifactPanelState={{ isOpen: false }}
        onOpenSessionFiles={() => { opened += 1; }}
      />,
    );
    fireEvent.click(view.getByRole("button", { name: "会话文件" }));
    assert.equal(opened, 1);
  });

  console.log(`\n${passed} passed, ${failed} failed`);
  cleanup();
  process.exit(failed > 0 ? 1 : 0);
}

void run();
