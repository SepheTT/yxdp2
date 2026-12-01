import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "MutationObserver", "Event", "MouseEvent"]) {
  Object.defineProperty(globalThis, name, { value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name], configurable: true });
}
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });

let reads = 0;
const saves: string[] = [];
const apiPath = require.resolve("@/lib/hospital-api");
require.cache[apiPath] = { id: apiPath, filename: apiPath, loaded: true, exports: {
  getCapabilityTag: async () => { reads += 1; if (reads === 1) throw new Error("标签读取失败"); return { skill_id: "s", tag: "旧标签" }; },
  setCapabilityTag: async (_id: string, tag: string) => { saves.push(tag); return { skill_id: "s", tag }; },
} } as never;
const { CapabilityTagEditor } = require("./CapabilityTagEditor");

test("读取失败时不能保存（不会提交空串清标签），重新读取成功后才能保存", async () => {
  const { render, screen, fireEvent, waitFor, cleanup } = await import("@testing-library/react");
  let closed = 0;
  const savedTags: string[] = [];
  render(<CapabilityTagEditor skillId="s" name="合成能力" onClose={() => { closed += 1; }} onSaved={(tag: string) => savedTags.push(tag)} />);
  await waitFor(() => assert.ok(screen.getByRole("alert")));
  assert.equal((screen.getByRole("button", { name: "保存" }) as HTMLButtonElement).disabled, true);
  fireEvent.submit(screen.getByRole("form", { name: "编辑 合成能力 的标签" }));
  assert.deepEqual(saves, []);
  fireEvent.click(screen.getByRole("button", { name: "重新读取" }));
  await waitFor(() => assert.equal((screen.getByLabelText("标签") as HTMLInputElement).value, "旧标签"));
  fireEvent.change(screen.getByLabelText("标签"), { target: { value: "新标签" } });
  fireEvent.click(screen.getByRole("button", { name: "保存" }));
  await waitFor(() => assert.equal(closed, 1));
  assert.deepEqual(saves, ["新标签"]);
  assert.deepEqual(savedTags, ["新标签"], "保存后把新标签交回卡片显示");
  cleanup();
});
