/** L6 role control and saved-version request, fake API only. */
import assert from "node:assert/strict";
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
  requestAnimationFrame: (cb: FrameRequestCallback) => dom.window.setTimeout(() => cb(0), 0),
  cancelAnimationFrame: (id: number) => dom.window.clearTimeout(id),
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  // jsdom in this runner exposes no storage, and `userHeaders()` reads it on
  // every request; without it the run fails before the request is built.
  localStorage: {
    getItem: () => null,
    setItem: () => undefined,
    removeItem: () => undefined,
  },
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

const { act } = React;
// `react-dom/client` ships no types in this build, so the two members this test
// uses are declared here rather than pulling in a dependency for one import.
type ReactRoot = { render(node: React.ReactNode): void; unmount(): void };
const { createRoot } = require("react-dom/client") as {
  createRoot(container: Element | DocumentFragment): ReactRoot;
};

type Request = { url: string; body: Record<string, unknown> };
const requests: Request[] = [];

Object.defineProperty(globalThis, "fetch", {
  configurable: true,
  value: async (url: string, init: { body: string }) => {
    requests.push({ url: String(url), body: JSON.parse(init.body) as Record<string, unknown> });
    // An empty terminal stream: the panel only has to finish, not to render.
    return {
      ok: true,
      headers: { get: () => null },
      body: { getReader: () => ({ read: async () => ({ done: true, value: undefined }) }) },
      text: async () => "",
    };
  },
});

const apiPath = require.resolve("@/lib/api");
const realApi = require("@/lib/api") as Record<string, unknown>;
require.cache[apiPath] = {id:apiPath,filename:apiPath,loaded:true,exports:{...realApi,
  listLibraryFilesForChat:async () => ({items:[{file_id:"supplement_1",original_name:"化验单.csv"}],total:1}),
  uploadSupplementaryFiles:async () => ([{file_id:"upload_1",original_name:"补充.pdf"}]),
}} as never;
const { default: TestRunner } = require("./TestRunner") as typeof import("./TestRunner");
const { supplementaryRequest } = require("../skill-run/SupplementaryFilesControl") as typeof import("../skill-run/SupplementaryFilesControl");
const { render, screen, fireEvent, waitFor, cleanup } = require("@testing-library/react");

async function scenario() {
  const props = {promptTemplate:"检查病历",inputs:{record:{encounter_id:"e1",version_id:"v1"}},modelConfig:{model:"fixture",temperature:0,max_tokens:128},skillId:"skill_1",skillVersionId:"sv1",savedVersionPreview:true} as Parameters<typeof TestRunner>[0];
  const view=render(React.createElement(TestRunner,props));
  fireEvent.click(screen.getByRole("button",{name:"从资料库选择"}));
  await waitFor(() => assert.ok(screen.getByRole("button",{name:"化验单.csv"})));
  fireEvent.click(screen.getByRole("button",{name:"化验单.csv"}));
  fireEvent.click(screen.getByRole("button",{name:"测试运行"}));
  await waitFor(() => assert.match(document.body.textContent || "",/请选择|选择资料用途/));
  assert.equal(requests.length,0);
  fireEvent.change(screen.getByLabelText("化验单.csv的资料用途"),{target:{value:"patient_data"}});
  fireEvent.click(screen.getByRole("button",{name:"测试运行"}));
  await waitFor(() => assert.match(document.body.textContent || "",/请确认/));
  assert.equal(requests.length,0);
  fireEvent.click(screen.getByLabelText("我确认这份资料属于当前这位病人"));
  fireEvent.click(screen.getByRole("button",{name:"测试运行"}));
  await waitFor(() => assert.equal(requests.length,1));
  const expected=supplementaryRequest([{file_id:"supplement_1",name:"化验单.csv",role:"patient_data",association_confirmed:true}]);
  assert.deepEqual(requests[0].body.supplementary_files,expected);
  assert.deepEqual(requests[0].body.inputs,props.inputs);
  assert.deepEqual(requests[0].body.input_files,[]);
  await waitFor(() => assert.ok(screen.getByRole("button",{name:"测试运行"})));
  view.rerender(React.createElement(TestRunner,{...props,inputs:{record:{encounter_id:"e2",version_id:"v2"}}}));
  assert.equal((screen.getByLabelText("我确认这份资料属于当前这位病人") as HTMLInputElement).checked,false);
  fireEvent.change(screen.getByLabelText("化验单.csv的资料用途"),{target:{value:"reference"}});
  assert.equal(screen.queryByLabelText("我确认这份资料属于当前这位病人"),null);
  fireEvent.click(screen.getByRole("button",{name:"测试运行"}));
  await waitFor(() => assert.equal(requests.length,2));
  assert.deepEqual(requests[1].body.supplementary_files,[{file_id:"supplement_1",role:"reference"}]);
  cleanup();
  assert.throws(() => supplementaryRequest([{file_id:"f",name:"病历",role:"patient_data",association_confirmed:false}]),/请确认/);
  console.log("L6 Studio DOM: roles, association, patient switch, reference separation and common request passed");
}
void scenario().catch((error) => {console.error(error);process.exitCode=1;});
