import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<html><body></body></html>", { url: "http://localhost/skill-studio/create?entry=record-writing" });
for (const key of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "MutationObserver", "Event"] as const) {
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
}
Object.assign(globalThis, { React, self: dom.window, IS_REACT_ACT_ENVIRONMENT: true });
function mock(path: string, exports: unknown) {
  const id = require.resolve(path);
  require.cache[id] = { id, filename: id, loaded: true, exports } as never;
}

const material = { adapter_key: "record-writing", material_id: "encounter", material_revision: "record",
  source_revision: "parse" };
const original = "  合成要求。\n  ";
const sections = [{ key: "section_1", title: "第一部分", source_quotes: ["合成要求。"] }];
const base = () => ({
  form_draft_id: "draft", form: { mode: "ability", name: "病历报告", assets: [], basis_file_ids: [],
    authoring_entry: { original_text: original } },
  workspace: { workspace_revision: 2, shape: { sections }, materials: { primary: material }, attempts: [],
    current: null, review_target: null, review_eligible: false, views: {}, feedback: {} },
});
let saved: any;
const requests: any[] = [];
mock("@/components/layout/header", { Header: () => null });
mock("@/components/layout/main", { Main: ({ children }: React.PropsWithChildren) => <main>{children}</main> });
mock("@/components/result-view/AuthorResult", { AuthorResult: ({ runId }: { runId: string }) => <div>报告正文 {runId}</div> });
mock("@/components/chat/PatientRecordPicker", {
  PatientRecordPicker: ({ open, onClose, onSelect }: any) => open
    ? <button onClick={() => { onSelect({ encounterId: "encounter", versionId: "record", label: "合成病案" }); onClose(); }}>选病历</button>
    : null,
});
mock("@/lib/api", {
  listAuthoringForms: async () => ({ items: [], total: 0 }),
  getAuthoringForm: async () => saved,
  createAuthoringWorkspace: async (_: string, key: string, form: any) => {
    requests.push({ key, form }); saved = { ...base(), form, workspace: { ...base().workspace, shape: null, materials: {} } };
    return saved;
  },
  draftAuthoringFormFromText: async () => ({ task_intent: { kind: "writing" }, writing_sections: sections }),
  updateAuthoringWorkspace: async (_: string, request: any) => {
    requests.push(request);
    saved = { ...saved, workspace: { ...saved.workspace, ...request,
      workspace_revision: request.expected_workspace_revision + 1 } };
    return saved;
  },
  getSavedVersionPreview: async (runId: string) => ({ run_id: runId, status: runId === "failed-run" ? "failed" : "success",
    result_view: runId === "failed-run" ? null : {} }),
  startAuthoringWorkspaceRun: async (_: string, request: any) => {
    requests.push(request);
    const prior = saved.workspace.current;
    const runId = prior ? "failed-run" : "run-v1";
    const version = prior ? "v2" : "v1";
    saved = { ...saved, workspace: { ...saved.workspace,
      current: prior || { run_id: runId, version_id: version },
      attempts: [{ request_key: request.request_key, run_id: runId, version_id: version,
        status: prior ? "failed" : "success" }, ...saved.workspace.attempts] } };
    return new Response(null, { headers: { "X-Run-Id": runId } });
  },
});

const { NewAuthoringWorkspace } = require("./NewAuthoringWorkspace");
const { render, screen, fireEvent, cleanup, waitFor } = require("@testing-library/react");
const button = (name: string) => screen.getByRole("button", { name });
afterEach(() => { cleanup(); saved = undefined; requests.length = 0; });

test("保存原话后确认部分和病历，首次试跑只启动一次", async () => {
  render(<NewAuthoringWorkspace />);
  fireEvent.change(screen.getByLabelText("工作说明"), { target: { value: original } });
  fireEvent.click(button("保存待试跑"));
  await waitFor(() => assert.equal(requests.length, 1));
  assert.equal(requests[0].form.authoring_entry.original_text, original);
  await waitFor(() => assert.equal(button("去试一试").disabled, false));
  fireEvent.click(button("去试一试"));
  await waitFor(() => button("选择病历"));
  fireEvent.click(button("选择病历"));
  fireEvent.click(button("选病历"));
  fireEvent.click(button("开始试跑"));
  await waitFor(() => screen.getByText("报告正文 run-v1"));
  assert.equal(requests.filter(request => request.purpose === "initial").length, 1);
  assert.equal(requests.find(request => request.materials).materials.primary.material_revision, "record");
});

test("修订失败仍打开上一次报告，历史试改单独可读", async () => {
  saved = base();
  const current = { run_id: "run-v1", version_id: "v1" };
  Object.assign(saved.workspace, { current, attempts: [{ ...current, request_key: "first", status: "success" }],
    views: { "run-v1": { units: [], result_digest: "digest" } },
    feedback: { "run-v1": { marks: [{ mark_id: "m1", text: "修改一处" }, { mark_id: "m2", text: "保留另一处" }],
      changes: [{ mark_id: "m1", choice: "apply", before: "合成要求。", after: "合成改句。" },
        { mark_id: "m2", choice: "skip" }] } } });
  render(<NewAuthoringWorkspace initial={saved} />);
  await waitFor(() => screen.getByText("报告正文 run-v1"));
  fireEvent.click(button("确认这批改动，再试一次"));
  await waitFor(() => button("试跑 2"));
  assert.equal(requests.filter(request => request.purpose === "revision").length, 1);
  assert.equal(requests[0].base_version_id, "v1");
  assert.equal(requests[0].base_run_id, "run-v1");
  assert.ok(screen.getByText("报告正文 run-v1"));
  fireEvent.click(button("试跑 2"));
  await waitFor(() => screen.getByText("之前的试跑结果"));
});
