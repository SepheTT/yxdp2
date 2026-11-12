import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { afterEach, test } from "node:test";
import { fileURLToPath } from "node:url";
import React from "react";
import { JSDOM } from "jsdom";
import type { AuthoringAnnotation } from "@/lib/api";
import type { AuthoringAnalysisState } from "./use-authoring-analysis";

// The Python owner builds a real host projection from its public synthetic
// fixture, then invokes this file with ANNOTATION_TEST_PROJECTION. Reuse that
// entry point for direct runs instead of inventing an already-projected fixture.
if (process.env.ANNOTATION_TEST_PROJECTION === undefined) {
  const root = fileURLToPath(new URL("../../../../../", import.meta.url));
  const localPython = join(root, "backend/.venv/bin/python");
  const commonDir = execFileSync("git", ["rev-parse", "--path-format=absolute", "--git-common-dir"], { cwd: root, encoding: "utf8" }).trim();
  const python = existsSync(localPython) ? localPython : join(dirname(commonDir), "backend/.venv/bin/python");
  execFileSync(python, ["-B", "-m", "unittest", "tests.unit.test_authoring_annotation_user_facing.UserFacingAnnotationDOMTests"], {
    cwd: join(root, "backend"),
    env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" },
    stdio: "inherit",
    timeout: 90_000,
  });
  process.exit(0);
}

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost" });
for (const key of ["window", "document", "navigator", "HTMLElement", "Node", "MutationObserver"] as const) {
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
}
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
globalThis.fetch = async () => { throw new Error("Unexpected network in annotation DOM test"); };
const { render, screen, fireEvent, cleanup } = require("@testing-library/react") as typeof import("@testing-library/react");
const { AnnotationList } = require("./AnnotationList") as typeof import("./AnnotationList");
const projection = JSON.parse(process.env.ANNOTATION_TEST_PROJECTION!) as { annotations: AuthoringAnnotation[] };
afterEach(cleanup);

function show(items: AuthoringAnnotation[]) {
  const state = {
    analysis: { analysis_id: "offline", targets: [{ target_id: "purpose", status: "completed", model_analyzed: true,
      envelope: { projection, dependencies: { comparisons: [] } } }], platform_issues: [] },
    annotations: items, failures: {}, ignored: new Set(), stale: false, running: false, current: true,
    retry: async () => undefined, ignore: () => undefined,
  } as unknown as AuthoringAnalysisState;
  return render(<AnnotationList field="purpose" value="purpose 原文" state={state} selected={null} onSelect={() => undefined} />);
}

test("host-projected walkthrough shows Chinese advice and exact legal original only", () => {
  show(projection.annotations);
  assert.ok(screen.getByText("上下文 随附文件 又登记了 PNG 样例图"));
  assert.ok(screen.getByText("建议在 用途 中明确输入来源"));
  assert.equal(document.querySelector("blockquote")?.textContent, "purpose 原文");
  const link = screen.getByRole("button", { name: "另见原文：input 为普通文字字段" });
  const input = document.createElement("textarea"); input.id = "form-input"; document.body.append(input);
  input.scrollIntoView = () => undefined;
  fireEvent.click(link);
  assert.equal(document.activeElement, input);
  input.remove();
  assert.doesNotMatch(document.body.textContent!, /file_id|file_hash|4be69e38|097b13cd|input_sample/);
});

test("restored non-column references never render as another original", () => {
  const item = projection.annotations[0];
  show([{ ...item, related_locations: [...item.related_locations,
    { section: "input", step_id: null, field_key: "assets", quote: '{"assets":[{"file_id":"4be69e38","role":"input_sample"}],"files":[{"file_hash":"097b13cd"}]}' },
    { section: "purpose", step_id: null, field_key: "name", quote: "走查-文件继承" },
    { section: "input", step_id: null, field_key: "processing", quote: '{"processing":"material"}' },
  ] }]);
  assert.equal(screen.getAllByRole("button", { name: /^另见原文：/ }).length, 1);
  assert.doesNotMatch(document.body.textContent!, /file_id|file_hash|4be69e38|097b13cd|input_sample|material|走查-文件继承/);
});
