/**
 * Run with: npx tsx src/components/chat/DefaultAgentResultCard.test.tsx
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });

Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "HTMLElement", { value: dom.window.HTMLElement, configurable: true });
Object.defineProperty(globalThis, "Event", { value: dom.window.Event, configurable: true });
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let passed = 0;
let failed = 0;

async function run() {
  const { cleanup, fireEvent, render, within } = await import("@testing-library/react");
  const { DefaultAgentResultCard } = await import("./DefaultAgentResultCard");
  type Result = React.ComponentProps<typeof DefaultAgentResultCard>["result"];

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

  function baseResult(overrides: Partial<Result> = {}): Result {
    return {
      artifactType: "document",
      renderer: "document.v1",
      title: "用药结构化分析报告",
      description: "阅读型文档，完整内容已放在右侧面板。",
      metadata: ["73 行", "markdown"],
      primaryAction: "open",
      actionState: {
        canOpenPanel: true,
        canDownload: true,
        canSave: true,
        canCopy: true,
      },
      ...overrides,
    };
  }

  console.log("DefaultAgentResultCard tests:");

  await test("document/table/chart-style result uses open as primary action", () => {
    let opened = 0;
    let downloaded = 0;
    const view = render(
      <DefaultAgentResultCard
        result={baseResult({ artifactType: "chart", renderer: "chart.v1", title: "药品类别统计" })}
        onOpenPanel={() => { opened += 1; }}
        onDownload={() => { downloaded += 1; }}
      />,
    );

    const card = view.getByTestId("rich-artifact-action-chip");
    assert.equal(card.getAttribute("data-rich-artifact-result-card"), "true");
    assert.equal(card.getAttribute("data-rich-artifact-surface"), "chart");
    assert.equal(card.getAttribute("data-rich-artifact-target-renderer"), "chart.v1");

    fireEvent.click(view.getByTestId("rich-artifact-primary-open"));
    assert.equal(opened, 1);
    assert.equal(downloaded, 0);

    fireEvent.click(view.getByTestId("rich-artifact-secondary-download"));
    assert.equal(downloaded, 1);
  });

  await test("file result keeps download primary and panel details as a secondary path", () => {
    let opened = 0;
    let downloaded = 0;
    const view = render(
      <DefaultAgentResultCard
        result={baseResult({
          artifactType: "file",
          renderer: "file.v1",
          title: "药品明细 CSV",
          description: "下载型交付文件。",
          primaryAction: "download",
        })}
        onOpenPanel={() => { opened += 1; }}
        onDownload={() => { downloaded += 1; }}
      />,
    );

    fireEvent.click(view.getByTestId("rich-artifact-primary-download"));
    assert.equal(downloaded, 1);
    assert.equal(opened, 0);

    fireEvent.click(view.getByTestId("rich-artifact-secondary-open"));
    assert.equal(opened, 1);
  });

  await test("card body opens panel when panel access is available", () => {
    let opened = 0;
    const view = render(
      <DefaultAgentResultCard
        result={baseResult({ title: "医院常见药品清单" })}
        onOpenPanel={() => { opened += 1; }}
      />,
    );
    const bodyButton = within(view.getByTestId("rich-artifact-action-chip")).getByRole("button", {
      name: "打开医院常见药品清单",
    });
    fireEvent.click(bodyButton);
    assert.equal(opened, 1);
  });

  await test("save and copy remain secondary actions", () => {
    let saved = 0;
    let copied = 0;
    const view = render(
      <DefaultAgentResultCard
        result={baseResult()}
        onOpenPanel={() => {}}
        onSave={() => { saved += 1; }}
        onCopy={() => { copied += 1; }}
      />,
    );

    fireEvent.click(view.getByTestId("rich-artifact-secondary-save"));
    fireEvent.click(view.getByTestId("rich-artifact-secondary-copy"));
    assert.equal(saved, 1);
    assert.equal(copied, 1);
  });

  await test("does not show disabled actions without callbacks", () => {
    const view = render(
      <DefaultAgentResultCard
        result={baseResult({
          actionState: {
            canOpenPanel: true,
            canDownload: true,
            canSave: true,
            canCopy: true,
          },
        })}
      />,
    );

    assert.equal(view.queryByTestId("rich-artifact-primary-open"), null);
    assert.equal(view.queryByTestId("rich-artifact-secondary-download"), null);
    assert.equal(view.queryByTestId("rich-artifact-secondary-save"), null);
    assert.equal(view.queryByTestId("rich-artifact-secondary-copy"), null);
  });

  console.log(`\n${passed} passed, ${failed} failed`);
  cleanup();
  process.exit(failed > 0 ? 1 : 0);
}

void run();
