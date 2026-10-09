import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import type { SkillVersion } from "@/lib/api";

const dom = new JSDOM("<html><body></body></html>", { url: "http://127.0.0.1/", pretendToBeVisual: true });
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "MutationObserver", "getComputedStyle", "requestAnimationFrame", "cancelAnimationFrame"]) {
  Object.defineProperty(globalThis, name, { value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name], configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });
Object.defineProperty(globalThis, "self", { value: dom.window, configurable: true });
const calls: string[][] = []; const notices: string[] = []; let fail = false;
const apiPath = require.resolve("@/lib/api");
require.cache[apiPath] = { id: apiPath, filename: apiPath, loaded: true, exports: {
  listFileBindings: async () => [], listSkillDataTables: async () => ({ tables: [] }),
  listSkillScripts: async () => ({ scripts: [], total: 0 }), listSkillBundleFiles: async () => ({ files: [], total: 0 }),
  downloadSkillVersionBundle: async (s: string, v: string) => { calls.push([s, v]); if (fail) throw new Error("snapshot_missing"); },
} } as never;
const picker = require.resolve("./FileBindingPicker");
require.cache[picker] = { id: picker, filename: picker, loaded: true, exports: { __esModule: true, default: () => null } } as never;
const { render, fireEvent, waitFor, cleanup } = require("@testing-library/react");
const { default: Panel } = require("./SkillResourcePanel");
const version = { skill_version_id: "old", skill_id: "skill", version_label: "v1", is_published: false,
  snapshot_digest: "sha256:original", created_at: "now", input_schema: {}, output_schema: {},
  rule_templates: [], risk_mapping_rules: [], compiled_dsl: {}, validation_messages: [] } as SkillVersion;
const props = { skillId: "skill", executionProfile: "general_flexible", selectedVersion: version,
  showToast: (_: string, text: string) => notices.push(text) };

void (async () => {
  try {
    const view = render(<Panel {...props} />);
    assert.match(view.container.textContent || "", /所选版本：v1/);
    fireEvent.click(view.getByRole("button", { name: "下载目录包" }));
    await waitFor(() => assert.deepEqual(calls, [["skill", "old"]]));
    await waitFor(() => assert.ok(notices.includes("目录包已下载")));
    fail = true;
    view.rerender(<Panel {...props} selectedVersion={{ ...version, skill_version_id: "new", version_label: "v2" }} />);
    fireEvent.click(view.getByRole("button", { name: "下载目录包" }));
    await waitFor(() => assert.deepEqual(calls[1], ["skill", "new"]));
    await waitFor(() => assert.match(notices.at(-1) || "", /发布快照完整/));
    view.rerender(<Panel {...props} selectedVersion={{ ...version, snapshot_digest: null }} />);
    assert.ok(view.getByRole("button", { name: "下载目录包" }).disabled);
    view.rerender(<Panel {...props} selectedVersion={undefined} />);
    assert.ok(view.getByRole("button", { name: "下载目录包" }).disabled);
    view.rerender(<Panel {...props} executionProfile="medical_strict" />);
    assert.equal(view.queryByRole("button", { name: "下载目录包" }), null);
    console.log("PASS bundle resource DOM: historical selection, version switch, error, draft/missing disable, general-only");
  } finally { cleanup(); dom.window.close(); }
})();
