/**
 * Run with: npx tsx src/components/chat/ChatInputArea.test.tsx
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import type { ChatModel, SkillItem } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
  url: "http://127.0.0.1/",
});

Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "HTMLElement", { value: dom.window.HTMLElement, configurable: true });
Object.defineProperty(globalThis, "HTMLInputElement", { value: dom.window.HTMLInputElement, configurable: true });
Object.defineProperty(globalThis, "HTMLTextAreaElement", { value: dom.window.HTMLTextAreaElement, configurable: true });
Object.defineProperty(globalThis, "Element", { value: dom.window.Element, configurable: true });
Object.defineProperty(globalThis, "Node", { value: dom.window.Node, configurable: true });
Object.defineProperty(globalThis, "NodeFilter", { value: dom.window.NodeFilter, configurable: true });
Object.defineProperty(globalThis, "DocumentFragment", { value: dom.window.DocumentFragment, configurable: true });
Object.defineProperty(globalThis, "MutationObserver", { value: dom.window.MutationObserver, configurable: true });
Object.defineProperty(globalThis, "getComputedStyle", {
  value: dom.window.getComputedStyle.bind(dom.window),
  configurable: true,
});
Object.defineProperty(globalThis, "Event", { value: dom.window.Event, configurable: true });
Object.defineProperty(globalThis, "CustomEvent", { value: dom.window.CustomEvent, configurable: true });
Object.defineProperty(globalThis, "FocusEvent", { value: dom.window.FocusEvent, configurable: true });
Object.defineProperty(globalThis, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
  configurable: true,
});
Object.defineProperty(dom.window.HTMLElement.prototype, "scrollIntoView", {
  value() {},
  configurable: true,
});
Object.defineProperty(dom.window.HTMLElement.prototype, "hasPointerCapture", {
  value() {
    return false;
  },
  configurable: true,
});
Object.defineProperty(dom.window.HTMLElement.prototype, "setPointerCapture", {
  value() {},
  configurable: true,
});
Object.defineProperty(dom.window.HTMLElement.prototype, "releasePointerCapture", {
  value() {},
  configurable: true,
});
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({
    matches: false,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
  }),
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

const models: ChatModel[] = [
  { id: "model-default", name: "默认模型", default: true },
  { id: "model-fast", name: "快速模型", default: false },
];

const skills: SkillItem[] = [{
  skill_id: "skill-report",
  skill_name: "报告生成",
  skill_code: "report_generator",
  skill_category: "办公",
  applicable_review_type: "prescription" as SkillItem["applicable_review_type"],
  status: "published",
  execution_profile: "general_flexible",
  created_at: "2026-07-24T00:00:00Z",
  updated_at: "2026-07-24T00:00:00Z",
}];

async function main() {
  const { cleanup, fireEvent, render, waitFor } = await import("@testing-library/react");
  const { ChatInputArea } = await import("./ChatInputArea");

  const calls = {
    model: [] as string[],
    prompt: [] as string[],
    references: 0,
    documents: 0,
    clear: 0,
    keydown: [] as Array<{ key: string; shiftKey: boolean }>,
  };

  function renderComposer(overrides: Record<string, unknown> = {}) {
    const fileInputRef = React.createRef<HTMLInputElement>();
    return render(
      <ChatInputArea
        input=""
        onInputChange={() => {}}
        onSubmit={(event) => event.preventDefault()}
        onKeyDown={(event) => calls.keydown.push({ key: event.key, shiftKey: event.shiftKey })}
        onStop={() => {}}
        status="ready"
        models={models}
        currentModel="model-default"
        onModelChange={async (modelId) => {
          calls.model.push(modelId);
        }}
        skills={skills}
        onSkillSelect={(prompt) => calls.prompt.push(prompt)}
        attachedFiles={[]}
        onFileSelect={() => {}}
        onRemoveFile={() => {}}
        fileInputRef={fileInputRef}
        referencedFiles={[]}
        onOpenReferencePicker={() => {
          calls.references += 1;
        }}
        onRemoveReference={() => {}}
        onClearContext={() => {
          calls.clear += 1;
        }}
        messagesLength={2}
        canSubmit
        hasUploadingFiles={false}
        allowDocumentPicker
        onOpenDocumentPicker={() => {
          calls.documents += 1;
        }}
        {...overrides}
      />,
    );
  }

  const view = renderComposer();
  assert.ok(view.getByTestId("chat-composer"));
  assert.ok(view.getByRole("textbox", { name: "消息" }));
  assert.ok(view.getByRole("button", { name: "添加内容" }));
  assert.ok(view.getByRole("button", { name: "工具" }));
  // UI v2：按需求删掉了「更多输入选项 / 清空上下文」入口，这里不再断言它存在
  assert.equal(view.queryByRole("button", { name: "更多输入选项" }), null);
  assert.ok(view.getByRole("button", { name: "发送消息" }));
  assert.equal(view.queryByText("引用资料库文件"), null);

  fireEvent.click(view.getByRole("button", { name: "添加内容" }));
  assert.ok(view.getByRole("button", { name: "上传附件" }));
  fireEvent.click(view.getByRole("button", { name: "引用资料库文件" }));
  assert.equal(calls.references, 1);

  fireEvent.click(view.getByRole("button", { name: "添加内容" }));
  fireEvent.click(view.getByRole("button", { name: "选择问答文档" }));
  assert.equal(calls.documents, 1);

  fireEvent.click(view.getByRole("button", { name: "工具" }));
  fireEvent.click(view.getByRole("button", { name: "快速模型" }));
  await waitFor(() => assert.deepEqual(calls.model, ["model-fast"]));
  cleanup();

  const knowledge = renderComposer({
    allowTemporaryAttachments: false,
    models: [],
    skills: [],
  });
  fireEvent.click(knowledge.getByRole("button", { name: "添加内容" }));
  assert.equal(knowledge.queryByRole("button", { name: "上传附件" }), null);
  assert.ok(knowledge.getByRole("button", { name: "引用资料库文件" }));
  cleanup();

  const skillView = renderComposer();
  fireEvent.click(skillView.getByRole("button", { name: "工具" }));
  fireEvent.click(skillView.getByRole("button", { name: /^报告生成/ }));
  assert.deepEqual(calls.prompt, ["使用【报告生成】能力，请输入指令："]);
  await waitFor(() => assert.equal(skillView.queryByText("报告生成"), null));

  const textbox = skillView.getByRole("textbox", { name: "消息" });
  fireEvent.keyDown(textbox, { key: "Enter", shiftKey: false });
  fireEvent.keyDown(textbox, { key: "Enter", shiftKey: true });
  assert.deepEqual(calls.keydown, [
    { key: "Enter", shiftKey: false },
    { key: "Enter", shiftKey: true },
  ]);
  cleanup();

  const uploading = renderComposer({ hasUploadingFiles: true });
  assert.equal(
    (uploading.getByRole("button", { name: "发送消息" }) as HTMLButtonElement).disabled,
    true,
  );
  cleanup();

  const busy = renderComposer({ status: "streaming" });
  assert.ok(busy.getByRole("button", { name: "停止生成" }));
  assert.equal((busy.getByRole("button", { name: "添加内容" }) as HTMLButtonElement).disabled, true);
  cleanup();

  const fastPdf = renderComposer({
    attachedFiles: [{
      file: new dom.window.File(["pdf"], "临床指南.pdf", { type: "application/pdf" }),
      batchId: "fast-pdf",
      uploading: false,
      fileId: "file-fast",
      parseReady: true,
      sourceKind: "temporary_chat_pdf",
      parseQuality: "text_layer_fast",
    }],
  });
  assert.ok(fastPdf.getByText("临时附件 · 快速文本提取"));
  assert.equal(
    (fastPdf.getByRole("button", { name: "发送消息" }) as HTMLButtonElement).disabled,
    false,
  );
  cleanup();

  const scannedPdf = renderComposer({
    attachedFiles: [{
      file: new dom.window.File(["scan"], "扫描件.pdf", { type: "application/pdf" }),
      batchId: "scan-pdf",
      uploading: false,
      fileId: "file-scan",
      parseReady: true,
      sourceKind: "temporary_chat_pdf",
      readinessReason: "fast_text_unavailable",
    }],
  });
  assert.ok(scannedPdf.getByText("快速读取不足，请上传资料库精确解析"));
  cleanup();

  const groundedSkill: SkillItem = {
    ...skills[0],
    skill_id: "skill-grounded",
    skill_name: "结构化事实抽取",
    capability_family: "grounded_structure_extract",
    output_object_types: ["grounded_fact_set/v1"],
  };
  const grounded = renderComposer({
    groundedExtractionSkill: groundedSkill,
    referencedFiles: [{ file_id: "file-1", original_name: "临床资料.docx" }],
  });
  const groundedAction = grounded.getByTestId("grounded-extraction-quick-action");
  assert.ok(grounded.getByRole("button", { name: "抽取结构化事实" }));
  assert.doesNotMatch(groundedAction.textContent || "", /LangExtract|AnyDoc|\bLEX\b|\bADX\b/i);
  fireEvent.click(grounded.getByRole("button", { name: "抽取结构化事实" }));
  assert.match(calls.prompt.at(-1) || "", /标注可核验的原文位置/);
  cleanup();

  console.log("ChatInputArea tests passed");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
