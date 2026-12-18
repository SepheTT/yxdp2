import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import { patientRecordReportText } from "@/lib/patient-record-report";
import { runWarningPresentation } from "@/lib/run-warning-presentation";

const dom = new JSDOM("<html><body></body></html>", { url: "http://127.0.0.1/", pretendToBeVisual: true });
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "MutationObserver", "getComputedStyle", "localStorage", "sessionStorage", "requestAnimationFrame", "cancelAnimationFrame"]) {
  Object.defineProperty(globalThis, name, { value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name], configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });
Object.defineProperty(globalThis, "self", { value: dom.window, configurable: true });
let role: "admin" | "member" = "member";
const authId = require.resolve("@/lib/auth-context");
require.cache[authId] = {id: authId, filename: authId, loaded: true, exports: {
  useOptionalAuth: () => ({user: {role}, loading: false}),
}} as never;
const { render, cleanup } = require("@testing-library/react");
const { RunWarningContent } = require("./RunWarningContent");
const { RunResultRenderer } = require("./RunResultRenderer");
const warningProps = (warning: unknown) => { const { message, technical } = runWarningPresentation(warning); return { message, originals: technical && technical !== message ? [technical] : [] }; };
try {
  for (const [warning, expected] of [
    ["consistency_review_incomplete", "这份结果还有引用需要对照原文核对。"],
    ["tool_runtime_file_operations_unavailable", "本次运行无法使用文件操作工具。"],
    ["patient_record_items_repaired_or_omitted", "部分病历报告条目已修正或省略，请结合原文核对。"],
    ["future_unknown_code", null],
    ["completion_contract_failed:missing_file", "本次结果未满足完成要求。"],
    ["tool_runtime_document_report_assemble_failed", "文档报告没能整理完成，请查看保留的内容或重新运行。"],
    ["document_report_autofill_failed", "文档报告没能整理完成，请查看保留的内容或重新运行。"],
    [{ code: "patient_record_items_repaired_or_omitted", count: 2 }, "部分病历报告条目已修正或省略，请结合原文核对。"],
  ] as const) {
    role = "admin";
    const view = render(<RunWarningContent {...warningProps(warning)} technicalAccess />);
    if (expected) assert.ok(view.getByText(expected));
    else assert.equal(view.queryByText('本次还有内容需要核对。'),null);
    const details = view.container.querySelector("details")!;
    assert.equal(details.open, false);
    assert.equal(details.querySelector("summary")?.textContent, "技术详情");
    assert.equal(details.querySelector("pre"), null);
    details.open = true;
    require("@testing-library/react").fireEvent(details, new window.Event("toggle"));
    assert.equal(details.querySelector("pre")?.textContent, typeof warning === "string" ? warning : JSON.stringify(warning));
    cleanup();
    role = "member";
    const member = render(<RunWarningContent {...warningProps(warning)} technicalAccess />);
    if (expected) assert.ok(member.getByText(expected));
    assert.equal(member.container.querySelector('details'), null);
    cleanup();
  }
  const chinese = render(<RunWarningContent {...warningProps({ message: "已删除 2 个未核实条目", code: "unknown" })} />);
  assert.ok(chinese.getByText("已删除 2 个未核实条目")); cleanup();
  assert.equal(runWarningPresentation("文件缺失，请核对").message, "文件缺失，请核对");
  // Host-side citation repair is audit-only: readers see nothing, admins keep the code.
  assert.deepEqual(runWarningPresentation("source_ref_unwrapped"), { message: "", technical: "source_ref_unwrapped" });
  const original = "病历分析报告\n病历引用状态：not_found\n问题提示；病历引用状态：partial；依据状态：source_verified\n原文：病历引用状态：not_found";
  assert.equal(patientRecordReportText(original), "病历分析报告\n病历引用状态：未找到\n问题提示；病历引用状态：部分未核实；依据状态：来源已核实\n原文：病历引用状态：not_found");
  assert.equal(patientRecordReportText("普通模型输出 病历引用状态：not_found"), "普通模型输出 病历引用状态：not_found");
  role = "admin";
  const result = render(<RunResultRenderer detail={{ run_id: "run", status: "success", runner_scope: "general", events: [], technical_access:true,
    warnings: ["tool_runtime_file_operations_unavailable"], analysis_result: { output: original,
      warnings: [{ code: "patient_record_items_repaired_or_omitted", count: 2 }] } }} />);
  assert.ok(result.getByText("本次运行无法使用文件操作工具。"));
  assert.ok(result.getByText("部分病历报告条目已修正或省略，请结合原文核对。"));
  assert.match(result.container.textContent || "", /病历引用状态：未找到/);
  assert.equal(result.container.querySelectorAll("details:not([open])").length, 2);
  cleanup();
  console.log("PASS warning presentation DOM: codes/objects/unknown/prefix, closed technical details, Chinese and historical text retained");
} finally { cleanup(); dom.window.close(); }
