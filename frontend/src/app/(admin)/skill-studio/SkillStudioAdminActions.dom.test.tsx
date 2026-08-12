/**
 * 创作中心「流程与维护」管理员操作区：/skill-studio/prompt 的稳定入口.
 * Run with: npx tsx "src/app/(admin)/skill-studio/SkillStudioAdminActions.dom.test.tsx"
 *
 * /skill-studio/prompt had no proactive entry other than the management
 * directory listing that this change removes. Its owner is the studio admin
 * action row, so the link has to exist there, resolve to the prompt route, and
 * the pre-existing maintenance actions have to survive the extraction.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window,
  self: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter,
  DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

const linkPath = require.resolve("next/link");
require.cache[linkPath] = {
  id: linkPath,
  filename: linkPath,
  loaded: true,
  exports: {
    __esModule: true,
    default: React.forwardRef<HTMLAnchorElement, { href: string; children?: React.ReactNode }>(
      ({ href, children, ...rest }, ref) => <a ref={ref} href={href} {...rest}>{children}</a>,
    ),
  },
} as never;

async function run() {
  const { cleanup, render } = await import("@testing-library/react");
  const { SkillStudioAdminActions } = await import("./SkillStudioAdminActions");

  // Mirrors the production resolver: studio routes carry the return context.
  const resolveStudioHref = (href: string, source: string) => (
    href.startsWith("/skill-studio/") ? `${href}${href.includes("?") ? "&" : "?"}from=${source}&returnTo=/skill-studio` : href
  );

  const view = render(<SkillStudioAdminActions resolveStudioHref={resolveStudioHref} />);
  const links = [...view.container.querySelectorAll("a")] as HTMLAnchorElement[];
  const byLabel = new Map(links.map((link) => [link.textContent?.trim() ?? "", link.getAttribute("href") ?? ""]));

  const prompt = byLabel.get("手工新建 Prompt");
  assert.ok(prompt, "管理员操作区必须有手工新建 Prompt 入口");
  assert.equal(prompt.split("?")[0], "/skill-studio/prompt", "it must point at the bare prompt page");
  assert.match(prompt, /returnTo=/, "it must go through the studio return resolver");

  // The maintenance actions that already existed must not disappear.
  for (const [label, route] of [
    ["新建流程", "/skill-studio/flow"],
    ["遗留临床创建/诊断", "/skills/nl-author"],
    ["类型治理", "/skills/type-registry"],
    ["能力治理", "/skills/capability-catalog"],
    ["系统流程", "/skill-studio/flow"],
  ] as const) {
    const href = byLabel.get(label);
    assert.ok(href, `${label} must stay in the admin action row`);
    assert.equal(href.split("?")[0], route, `${label} route`);
  }
  cleanup();

  // Governance routes remain available as a standalone admin component, but
  // the creation landing page must not mix them into its three primary tasks.
  const page = readFileSync(resolve(process.cwd(), "src/app/(admin)/skill-studio/page.tsx"), "utf8");
  assert.doesNotMatch(page, /<SkillStudioAdminActions/);
  assert.doesNotMatch(page, /临床方法创建|遗留临床创建|系统流程|流程与维护/);
  assert.match(page, /新建 Skill/);
  assert.match(page, /新建 Workflow/);
  assert.match(page, /导入能力/);

  console.log("SkillStudioAdminActions DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
