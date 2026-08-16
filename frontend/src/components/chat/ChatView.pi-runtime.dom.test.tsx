import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";


const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
for (const name of [
  "HTMLElement", "Element", "Node", "NodeFilter", "Event", "CustomEvent", "MutationObserver",
  "DOMRect", "HTMLTextAreaElement", "HTMLInputElement",
]) {
  Object.defineProperty(globalThis, name, {
    value: (dom.window as unknown as Record<string, unknown>)[name],
    configurable: true,
  });
}
Object.defineProperty(globalThis, "getComputedStyle", {
  value: dom.window.getComputedStyle.bind(dom.window),
  configurable: true,
});
Object.defineProperty(globalThis, "requestAnimationFrame", {
  value: (callback: FrameRequestCallback) => window.setTimeout(() => callback(Date.now()), 0),
  configurable: true,
});
Object.defineProperty(globalThis, "cancelAnimationFrame", {
  value: (handle: number) => window.clearTimeout(handle),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });


async function main() {
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { ChatInputArea } = await import("./ChatInputArea");
  let modelChanges = 0;
  render(
    <ChatInputArea
      input=""
      onInputChange={() => undefined}
      onSubmit={(event) => event.preventDefault()}
      onKeyDown={() => undefined}
      onStop={() => undefined}
      status="ready"
      models={[{ id: "agent-model", name: "Agent Model", default: true }]}
      modelSelectionLocked
      currentModel="agent-model"
      onModelChange={async () => { modelChanges += 1; }}
      skills={[]}
      onSkillSelect={() => undefined}
      attachedFiles={[]}
      onFileSelect={() => undefined}
      onRemoveFile={() => undefined}
      fileInputRef={React.createRef<HTMLInputElement>()}
      referencedFiles={[]}
      onOpenReferencePicker={() => undefined}
      onRemoveReference={() => undefined}
      onClearContext={() => undefined}
      messagesLength={1}
      canSubmit={false}
      hasUploadingFiles={false}
    />,
  );

  fireEvent.click(screen.getByRole("button", { name: "工具" }));
  await waitFor(() => assert.ok(screen.getByText("模型（本会话已锁定）")));
  const modelButton = screen.getByRole("button", { name: /Agent Model/ });
  assert.equal(modelButton.hasAttribute("disabled"), true);
  fireEvent.click(modelButton);
  assert.equal(modelChanges, 0);
  cleanup();
  console.log("Pi Chat runtime DOM tests passed");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
