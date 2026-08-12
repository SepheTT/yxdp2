/**
 * 资料库已有文件的「开始文档整理」表单：只问必须问的两个值.
 * Run with: npx tsx src/components/document-distillation/LibraryDocumentOrganizationDialog.dom.test.tsx
 *
 * The defect this pins down: 资料库 reused the *upload* intake dialog for a file
 * it had already stored, parsed and indexed. That form showed a file "input"
 * that could not be changed, silently required 标题 and 来源机构 without marking
 * either, and offered 文档类型 / 许可范围 / 高级设置 / 解析方式 / OCR 授权 — five
 * controls that this path either never consumes or cannot honour. The user was
 * asked to make decisions that do not exist.
 *
 * So what is asserted here is as much what is *absent* as what is present: the
 * two required fields with real required semantics and field-level errors, and
 * none of the five phantom choices.
 */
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
  HTMLInputElement: dom.window.HTMLInputElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter,
  DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  FocusEvent: dom.window.FocusEvent,
  KeyboardEvent: dom.window.KeyboardEvent,
  PointerEvent: dom.window.MouseEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.defineProperty(globalThis, "localStorage", {
  value: { getItem: () => "owner-1", setItem() {}, removeItem() {}, clear() {} },
  configurable: true,
});
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, { value() { return false; }, configurable: true });
}
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

process.env.NEXT_PUBLIC_API_BASE_URL = "http://localhost/api/v1";

type IntakeCall = { url: string; body: Record<string, unknown> };
const intakeCalls: IntakeCall[] = [];
/** Resolves the pending intake POST, so the busy state can be observed. */
let releaseIntake: (() => void) | null = null;
let intakeFails = false;

Object.defineProperty(globalThis, "fetch", {
  value: async (input: unknown, init?: RequestInit) => {
    const url = String(input);
    if (url.includes("/library-files/")) {
      intakeCalls.push({ url, body: JSON.parse(String(init?.body || "{}")) });
      await new Promise<void>((resolve) => {
        releaseIntake = resolve;
      });
      if (intakeFails) {
        return {
          ok: false,
          status: 409,
          json: async () => ({ detail: { code: "source_file_unavailable", message: "原始文件当前不可读取。" } }),
        } as unknown as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          success: true,
          data: {
            document_id: "doc-new",
            run_id: null,
            stage: "queued",
            next_action: "open_document",
            reused_existing_document: false,
          },
          error: null,
        }),
      } as unknown as Response;
    }
    return { ok: true, status: 200, json: async () => ({ success: true, data: {}, error: null }) } as unknown as Response;
  },
  configurable: true,
});

const FILE_NAME = "口服抗栓药物相关消化道损伤防治专家共识.pdf";

async function run() {
  const { act, cleanup, fireEvent, render, waitFor } = await import("@testing-library/react");
  const { LibraryDocumentOrganizationDialog } = await import("./LibraryDocumentOrganizationDialog");

  const created: string[] = [];
  let openState = true;

  function mount(originalName = FILE_NAME) {
    openState = true;
    return render(
      <LibraryDocumentOrganizationDialog
        open
        fileId="file-1"
        originalName={originalName}
        onOpenChange={(next) => { openState = next; }}
        onCreated={(result) => { created.push(result.document_id); }}
      />,
    );
  }

  // ── 1. 只出现当前动作真正需要的东西 ──────────────────────────────────
  {
    intakeCalls.length = 0;
    const view = mount();
    const dialog = await waitFor(() => {
      const found = dom.window.document.querySelector('[data-testid="library-document-organization-dialog"]');
      assert.ok(found, "the library-specific form must open");
      return found as HTMLElement;
    });
    const text = dialog.textContent || "";
    assert.match(text, /开始文档整理/);
    assert.match(text, /确认文档名称和来源后进入整理工作区。/);
    assert.match(text, /文档标题/);
    assert.match(text, /来源机构/);

    // The five phantom choices. Each one asked the user to decide something this
    // path does not consume or cannot honour.
    for (const gone of ["文档类型", "许可范围", "高级设置", "解析方式", "完整识别", "仅本机", "已获授权"]) {
      assert.doesNotMatch(text, new RegExp(gone), `${gone} must not be offered on an already-stored file`);
    }
    assert.equal(dialog.querySelector('input[type="file"]'), null, "the file is fixed; it must not look changeable");
    assert.equal(dialog.querySelector('[role="checkbox"]'), null, "no OCR authorisation on this path");
    assert.equal(dialog.querySelector('[role="combobox"]'), null, "no select of any kind belongs here");
    assert.doesNotMatch(text, /上传/, "nothing is uploaded: the file is already in 资料库");

    // The file is a read-only summary whose full name stays reachable.
    const summary = view.getByTestId("library-document-organization-file");
    assert.match(summary.textContent || "", /口服抗栓药物相关消化道损伤防治专家共识\.pdf/);
    const truncated = summary.querySelector("span.truncate") as HTMLElement | null;
    assert.ok(truncated, "a long file name must be truncated rather than break the layout");
    assert.equal(truncated?.getAttribute("title"), FILE_NAME, "the full name must stay readable");

    // Single column at any width: the two-column grid is what produced the
    // misaligned fields and the empty cell in the original form, and a narrow
    // sheet has nothing left to reflow.
    assert.equal(
      dialog.querySelector('[class*="grid-cols-2"]'),
      null,
      "the compact form is one top-to-bottom reading order, not a grid",
    );

    // Width contract, both ends of it. Overriding only the unprefixed `max-w`
    // dropped the shared narrow-screen gutter, and leaving the `sm:` variant to
    // the shared default capped the form at 448px — narrower than the layout it
    // was designed for.
    assert.match(dialog.className, /(^|\s)max-w-\[calc\(100%-2rem\)\](\s|$)/, "narrow screens keep their gutter");
    assert.match(dialog.className, /(^|\s)sm:max-w-\[520px\](\s|$)/, "the compact form is 520px from sm up");
    assert.doesNotMatch(dialog.className, /sm:max-w-lg/, "the shared 448px cap must not survive the merge");

    // Height contract. A centred dialog taller than the viewport grows past both
    // edges and gets clipped with nothing to scroll, so the height is capped to
    // the same gutter the width uses and the dialog scrolls inside it.
    assert.match(
      dialog.className,
      /(^|\s)max-h-\[calc\(100vh-2rem\)\](\s|$)/,
      "the dialog may never grow past the viewport",
    );
    assert.match(
      dialog.className,
      /(^|\s)overflow-y-auto(\s|$)/,
      "a capped dialog without internal scrolling just hides its own bottom",
    );

    // Dialog naming: the header is what names the dialog, not an undefined
    // aria-describedby.
    assert.ok(dialog.getAttribute("aria-labelledby"), "the dialog must be named by its title");
    assert.ok(dialog.getAttribute("aria-describedby"), "the dialog must be described by its lead sentence");
    cleanup();
  }

  // ── 2. 必填是可见的、程序化的，且错误落在字段上 ──────────────────────
  {
    intakeCalls.length = 0;
    const view = mount();
    const titleInput = await waitFor(() => {
      const label = dom.window.document.querySelector("label[for]") as HTMLLabelElement;
      assert.ok(label);
      return dom.window.document.getElementById(label.htmlFor) as HTMLInputElement;
    });
    const labels = Array.from(dom.window.document.querySelectorAll("label[for]")) as HTMLLabelElement[];
    assert.equal(labels.length, 2, "exactly two fields, each with a real label");
    for (const label of labels) {
      assert.match(label.textContent || "", /\*/, "a required field must be marked as one");
      const input = dom.window.document.getElementById(label.htmlFor) as HTMLInputElement;
      assert.ok(input, `label ${label.htmlFor} must point at its input`);
      assert.equal(input.getAttribute("aria-required"), "true");
      assert.ok(input.hasAttribute("required"));
    }
    const authorityInput = dom.window.document.getElementById(labels[1].htmlFor) as HTMLInputElement;

    // Title defaults to the file name without its extension; the authority has no
    // fake default and its placeholder is not a submittable value.
    assert.equal(titleInput.value, FILE_NAME.replace(/\.pdf$/, ""));
    assert.equal(authorityInput.value, "");
    assert.equal(authorityInput.getAttribute("placeholder"), "例如：中华医学会");

    // 来源机构 empty: a field-level error, focus on the offending field, and no
    // request at all.
    fireEvent.click(view.getByTestId("library-document-organization-submit"));
    await waitFor(() => assert.ok(view.getByTestId("library-document-organization-authority-error")));
    assert.equal(intakeCalls.length, 0, "an invalid form must not POST");
    assert.equal(authorityInput.getAttribute("aria-invalid"), "true");
    assert.equal(dom.window.document.activeElement, authorityInput);
    assert.match(
      authorityInput.getAttribute("aria-describedby") || "",
      new RegExp(`${labels[1].htmlFor}-error`),
      "the error must be programmatically attached to the field",
    );

    // Both empty: the *first* error is the one focused.
    fireEvent.change(titleInput, { target: { value: "  " } });
    fireEvent.click(view.getByTestId("library-document-organization-submit"));
    await waitFor(() => assert.ok(view.getByTestId("library-document-organization-title-error")));
    assert.equal(dom.window.document.activeElement, titleInput, "focus goes to the first error, not the last");
    assert.equal(intakeCalls.length, 0);

    // The state that actually overflowed at 200% zoom is this one: two field
    // errors on top of the compact form. The cap and the internal scrolling have
    // to survive it, not just the default state.
    const erroredDialog = dom.window.document.querySelector(
      '[data-testid="library-document-organization-dialog"]',
    ) as HTMLElement;
    assert.match(erroredDialog.className, /(^|\s)max-h-\[calc\(100vh-2rem\)\](\s|$)/);
    assert.match(erroredDialog.className, /(^|\s)overflow-y-auto(\s|$)/);
    assert.match(erroredDialog.className, /(^|\s)sm:max-w-\[520px\](\s|$)/, "and the approved width is unchanged");

    // 来源机构 is explained honestly: what it is for, and what cannot be changed
    // afterwards from here.
    const help = view.container.ownerDocument.body.textContent || "";
    assert.match(help, /不是访问权限/);
    assert.match(help, /创建后暂不能在资料库修改/);
    cleanup();
  }

  // ── 3. 一次提交只发一个请求，提交期间不能重复点击或关闭 ──────────────
  {
    intakeCalls.length = 0;
    created.length = 0;
    releaseIntake = null;
    intakeFails = false;
    const view = mount();
    const labels = await waitFor(() => {
      const found = Array.from(dom.window.document.querySelectorAll("label[for]")) as HTMLLabelElement[];
      assert.equal(found.length, 2);
      return found;
    });
    fireEvent.change(dom.window.document.getElementById(labels[1].htmlFor)!, { target: { value: "中华医学会" } });

    const submit = view.getByTestId("library-document-organization-submit");
    await act(async () => {
      fireEvent.click(submit);
      fireEvent.click(submit);
      await Promise.resolve();
    });
    assert.equal(intakeCalls.length, 1, "a fast double click must produce exactly one intake");
    assert.match(intakeCalls[0].url, /\/document-distillation\/library-files\/file-1\/intake$/);
    // The compat values live in the API wrapper, and the user's two answers are
    // the only ones that came from the form.
    assert.deepEqual(intakeCalls[0].body, {
      source_title: FILE_NAME.replace(/\.pdf$/, ""),
      source_authority: "中华医学会",
      source_doc_type: "other",
      source_clearance: "local_only",
      parse_strategy: "fast",
      ocr_transmission_authorized: false,
    });

    assert.equal((submit as HTMLButtonElement).disabled, true, "in-flight submit must be disabled");
    assert.match(submit.textContent || "", /正在准备…/);
    assert.equal(
      (view.getByText("取消") as HTMLButtonElement).disabled,
      true,
      "cancelling mid-request would abandon a committed document",
    );
    assert.equal(
      dom.window.document.querySelector('[data-slot="dialog-close"]'),
      null,
      "the close affordance is withdrawn while the request is in flight",
    );
    openState = true;
    fireEvent.keyDown(dom.window.document.querySelector('[data-testid="library-document-organization-dialog"]')!, {
      key: "Escape",
      code: "Escape",
    });
    assert.equal(openState, true, "Escape must not close a dialog with a request in flight");

    await act(async () => {
      releaseIntake?.();
      await Promise.resolve();
      await Promise.resolve();
    });
    await waitFor(() => assert.deepEqual(created, ["doc-new"]));
    assert.equal(openState, false, "a successful creation closes the form");
    cleanup();
  }

  // ── 4. 失败时表单不关闭，用户填的内容不丢 ────────────────────────────
  {
    intakeCalls.length = 0;
    created.length = 0;
    intakeFails = true;
    const view = mount();
    const labels = await waitFor(() => {
      const found = Array.from(dom.window.document.querySelectorAll("label[for]")) as HTMLLabelElement[];
      assert.equal(found.length, 2);
      return found;
    });
    fireEvent.change(dom.window.document.getElementById(labels[1].htmlFor)!, { target: { value: "中华医学会" } });
    await act(async () => {
      fireEvent.click(view.getByTestId("library-document-organization-submit"));
      await Promise.resolve();
    });
    await act(async () => {
      releaseIntake?.();
      await Promise.resolve();
      await Promise.resolve();
    });
    await waitFor(() => assert.ok(view.getByTestId("library-document-organization-error")));
    assert.match(view.getByTestId("library-document-organization-error").textContent || "", /原始文件当前不可读取/);
    assert.equal(created.length, 0);
    assert.equal(openState, true, "a failed creation keeps the form and its values");
    assert.equal(
      (dom.window.document.getElementById(labels[1].htmlFor) as HTMLInputElement).value,
      "中华医学会",
      "the user must not have to retype what they just supplied",
    );
    intakeFails = false;
    cleanup();
  }

  console.log("LibraryDocumentOrganizationDialog DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
