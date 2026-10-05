import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import type { SkillItem, SkillVersion } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({ window: dom.window, self: dom.window,
  document: dom.window.document, navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement,
  Element: dom.window.Element, Node: dom.window.Node, MutationObserver: dom.window.MutationObserver,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) Object.defineProperty(globalThis, key, { value, configurable: true });
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });

const apiPath = require.resolve("@/lib/api");
const api = require("@/lib/api");
require.cache[apiPath] = { id: apiPath, filename: apiPath, loaded: true, exports: { ...api,
  getSkillResources: async () => ({ skill_id: "medication", groups: [{ kind: "package_file", state: "ready",
    count: 1, actions: {}, items: [{ resource_id: "skill-md", title: "SKILL.md",
      path: "SKILL.md", package_id: "generated-medication-template", actions: {} }] }] }),
}} as never;
// The PDF preview is outside this resource-description regression.
const previewPath = require.resolve("../library/LibraryFilePreviewDialog");
require.cache[previewPath] = { id: previewPath, filename: previewPath, loaded: true,
  exports: { LibraryFilePreviewDialog: () => null } } as never;

const { createRoot } = require("react-dom/client") as {
  createRoot(el: HTMLElement): { render(node: React.ReactNode): void; unmount(): void };
};
const { SkillResourcesOverviewPanel } = require("./SkillResourcesOverviewPanel") as typeof import("./SkillResourcesOverviewPanel");
const { SkillOverviewPanel } = require("./SkillOverviewPanel") as typeof import("./SkillOverviewPanel");
const { skillVersionToOverview } = require("./skillOverview") as typeof import("./skillOverview");
const skill = { skill_id: "medication", skill_name: "检查一份病历：用药检查", status: "draft",
  skill_scope: "general", execution_profile: "general_flexible" } as SkillItem;
const version = { runtime_mode: "deep_agent", execution_protocol: "tool_runtime_v1", runtime_status: "ready",
  skill_version_id: "medication-v1", skill_id: "medication", version_label: "v1", skill_scope: "general",
  rule_templates: [], risk_mapping_rules: [], compiled_dsl: {}, validation_messages: [],
  is_published: false, created_at: "fixture",
  input_schema: { fields: [{ key: "encounter", type: "encounter", required: true }] },
  output_schema: { result_contract: { kind: "patient_record_report" } },
  skill_config: { material_plan: { limits: { max_run_seconds: 900 } } },
  material_runtime_limits: { max_run_seconds: 900, max_model_attempts_total: 12 },
  agent_policy_json: '{"max_steps":10,"timeout_seconds":120}', has_bundle: true,
} as SkillVersion;

void (async () => {
  const container = document.createElement("div");
  document.body.append(container);
  const root = createRoot(container);
  try {
    await React.act(async () => { root.render(<>
      <SkillResourcesOverviewPanel skillId="medication" />
      <SkillOverviewPanel overview={skillVersionToOverview(skill, version)} />
    </>); });
    const text = container.textContent ?? "";
    assert.match(text, /SKILL\.md/);
    assert.match(text, /技能运行说明，描述本技能的执行流程、输出要求和使用边界/);
    assert.doesNotMatch(text, /PPI 表格点评流程/);
    assert.match(text, /最长运行时间.*900 秒/);
    assert.match(text, /最大模型请求.*12 次/);
    assert.doesNotMatch(text, /120 秒|最大执行步骤|10 步/);
    console.log("PASS medication template resource description and effective runtime limits DOM");
  } finally {
    await React.act(async () => root.unmount());
    container.remove();
    dom.window.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
