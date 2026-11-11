import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import type { RuntimeCapabilityCatalog, CatalogEntry } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({ window: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, Node: dom.window.Node,
  IS_REACT_ACT_ENVIRONMENT: true, React })) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
const categories = ["input", "material", "knowledge", "computation", "judgement", "output", "guarantee"] as const;
const entries: CatalogEntry[] = categories.map((category, index) => ({
  id: `fixture.${category}`, version: index + 1, variant: category === "judgement" ? "general_record_check" : undefined,
  category, kind: category === "judgement" ? "template" : "node", label: `能力 ${category}`,
  explanation: { what: `能做 ${category}`, when: `何时用 ${category}`, when_not: `何时不用 ${category}`, example: `例子 ${category}` },
  inputs: {}, outputs: {}, parameters: {}, dependencies: [], composition: {}, evidence_boundary: `证据边界 ${category}`,
  bindings: [{ id: `fixture.${category}:v1`, effect: "read", required_context: [], selectable_as: ["workflow_v2.nodes"],
    gate_refs: [], inputs: {}, parameters: {}, outputs: {}, budgets: {}, evidence_boundary: `证据边界 ${category}`,
    availability: { available: category !== "output", reasons: [], prerequisites: [] }, acceptance_refs: [], consistency_refs: [] }],
  status: category === "output" ? "unavailable" : category === "input" || category === "material" ? "accepted" : "trial",
  acceptance_stale: category === "material",
  audience: ["admin"], visibility: "admin_dev", selectable: category !== "output", availability: { available: category !== "output", reasons: [], prerequisites: [] },
  acceptance_refs: [], consistency_refs: [], metadata_gaps: [],
}));
entries[1].bindings[0].implementation_hash = "current-code-fingerprint";
entries[1].bindings[0].acceptance_refs = [{ record_id: "historical-approval", kind: "real_data",
  entry_ref: { id: entries[1].id, version: entries[1].version }, binding_ref: entries[1].bindings[0].id,
  status: "stale", implementation_hash: "approved-code-fingerprint", dependencies: { "source.py": "old-hash" },
  result_ref: "tasks/synthetic-acceptance.md", approved_by: "test-reviewer", approved_at: "2026-11-01",
  metrics: {}, limitations: [] }];
const fixture = { schema_version: "runtime_capability_catalog_v2", catalog_revision: "fixture-revision",
  availability_scope: "资源权限仍由宿主检查", categories, entries } as unknown as RuntimeCapabilityCatalog;
let load = async () => fixture;
const apiPath = require.resolve("@/lib/api");
let role = 'admin';
const authPath = require.resolve('@/lib/auth-context');
require.cache[authPath] = {id: authPath, filename: authPath, loaded: true, exports: {useAuth: () => ({user: {role}})}} as never;
const api = require("@/lib/api");
require.cache[apiPath] = { id: apiPath, filename: apiPath, loaded: true,
  exports: { ...api, getRuntimeCapabilityCatalog: () => load() } } as never;
const { RuntimeCapabilityCatalogSection } = require("./RuntimeCapabilityCatalogSection") as typeof import("./RuntimeCapabilityCatalogSection");
const { RuntimeCapabilityAcceptanceNotice } = require("./RuntimeCapabilityAcceptanceNotice") as typeof import("./RuntimeCapabilityAcceptanceNotice");
const { createRoot } = require("react-dom/client") as { createRoot(container: Element): { render(node: React.ReactNode): void; unmount(): void } };

async function run() {
  const container = document.createElement("div"); document.body.appendChild(container);
  const root = createRoot(container);
  await React.act(async () => { root.render(<RuntimeCapabilityCatalogSection />); });
  assert.equal(container.querySelectorAll("section[aria-label]").length, 7);
  assert.equal(container.querySelectorAll("article").length, entries.length);
  for (const entry of entries) {
    for (const text of [entry.label, ...Object.values(entry.explanation), entry.evidence_boundary, entry.id, String(entry.version)]) {
      assert.ok(container.textContent?.includes(text), text);
    }
  }
  assert.ok(container.textContent?.includes("general_record_check"));
  assert.ok(container.textContent?.includes("真实业务待验收"));
  assert.ok(container.textContent?.includes("当前不可用 · 不可选择"));
  assert.ok(container.textContent?.includes("已验收"));
  assert.ok(container.textContent?.includes("已批准·更新后待测试 · 满足前提可选择"));
  assert.ok(container.textContent?.includes("程序更新后，这项能力还没有重新测试，请管理员安排验证。"));
  for (const detail of ["test-reviewer", "2026-11-01", "approved-code-fingerprint", "current-code-fingerprint", "tasks/synthetic-acceptance.md"]) {
    assert.ok(container.textContent?.includes(detail), detail);
  }
  await React.act(async () => root.unmount());
  const template = { ...entries[4], id: "template.check_one_record", variant: "general_record_check", status: "accepted" as const,
    acceptance_stale: true, dependencies: [] };
  load = async () => ({ ...fixture, entries: [template] });
  const noticeRoot = createRoot(container);
  await React.act(async () => noticeRoot.render(<RuntimeCapabilityAcceptanceNotice templateVariant="general_record_check" />));
  assert.equal(container.querySelector('[role="status"]')?.textContent, "程序更新后，这项能力还没有重新测试，请管理员安排验证。");
  assert.equal(container.querySelectorAll('button, [role="alert"]').length, 0);
  await React.act(async () => noticeRoot.render(<RuntimeCapabilityAcceptanceNotice templateVariant="medication_review" />));
  assert.equal(container.textContent, ""); // Unrelated variants must not warn.
  load = async () => ({ ...fixture, entries: [{ ...template, acceptance_stale: false }] });
  await React.act(async () => noticeRoot.render(<RuntimeCapabilityAcceptanceNotice templateVariant="general_record_check" />));
  assert.equal(container.textContent, "");
  await React.act(async () => noticeRoot.unmount());
  role = 'member';
  load = async () => ({...fixture, entries: [template]});
  const memberRoot = createRoot(container);
  await React.act(async () => memberRoot.render(<><RuntimeCapabilityAcceptanceNotice templateVariant="general_record_check" /><RuntimeCapabilityCatalogSection /></>));
  assert.ok(!container.textContent?.includes('程序更新后'));
  assert.ok(!container.textContent?.includes('更新后待测试'));
  await React.act(async () => memberRoot.unmount());
  role = 'admin';
  load = async () => { throw new Error("offline"); };
  const errorRoot = createRoot(container);
  await React.act(async () => { errorRoot.render(<RuntimeCapabilityCatalogSection />); });
  assert.equal(container.querySelector('[role="alert"]')?.textContent, "平台能力清单暂不可用");
  assert.equal(container.querySelectorAll("article").length, 0);
  await React.act(async () => errorRoot.unmount());
  console.log("RuntimeCapabilityCatalogSection: 7-category identity, copy, status and failure DOM checks passed");
}
run().catch((error) => { console.error(error); process.exitCode = 1; });
