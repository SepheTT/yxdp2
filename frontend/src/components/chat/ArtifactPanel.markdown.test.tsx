/**
 * Run with: npx tsx src/components/chat/ArtifactPanel.markdown.test.tsx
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
Object.defineProperty(globalThis, "React", { value: React, configurable: true });
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let passed = 0;
let failed = 0;

async function run() {
  const { cleanup, render } = await import("@testing-library/react");
  const { ArtifactPanel } = await import("./ArtifactPanel");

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

  console.log("ArtifactPanel markdown tests:");

  await test("readonly markdown renders GFM tables as table DOM", () => {
    const view = render(
      <ArtifactPanel
        data={{
          id: "artifact-md",
          type: "markdown",
          code: [
            "# 天气预报",
            "",
            "| 日期 | 天气 |",
            "| --- | --- |",
            "| 7月9日 | 多云 |",
          ].join("\n"),
          language: "markdown",
          title: "天气预报",
          editable: true,
        }}
        onClose={() => {}}
      />,
    );

    assert.ok(view.container.querySelector("h1"));
    assert.ok(view.container.querySelector("table"));
    assert.ok(view.container.querySelector("th"));
    assert.ok(view.container.querySelector("td"));
    assert.equal(view.container.textContent?.includes("| 日期 | 天气 |"), false);
  });

  console.log(`\n${passed} passed, ${failed} failed`);
  cleanup();
  process.exit(failed > 0 ? 1 : 0);
}

void run();
