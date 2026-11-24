/**
 * Model configuration product contract on a real DOM.
 * Run with: npx tsx "src/app/(admin)/admin-settings/ModelConfigurationWorkspace.dom.test.tsx"
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
Object.defineProperty(dom.window, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
for (const [key, value] of Object.entries({
  window: dom.window,
  self: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  localStorage: dom.window.localStorage,
  HTMLElement: dom.window.HTMLElement,
  HTMLInputElement: dom.window.HTMLInputElement,
  HTMLSelectElement: dom.window.HTMLSelectElement,
  HTMLButtonElement: dom.window.HTMLButtonElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter,
  DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver,
  PointerEvent: dom.window.MouseEvent,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

const requests: Array<{ url: string; method: string; body: unknown }> = [];
Object.defineProperty(globalThis, "fetch", {
  configurable: true,
  value: async (input: string | URL | Request, init?: RequestInit) => {
    requests.push({
      url: String(input),
      method: init?.method || "GET",
      body: init?.body ? JSON.parse(String(init.body)) : null,
    });
    return new Response(JSON.stringify({
      success: true,
      data: { global_config_version: 13, updated_count: 1, task_names: ["document_distillation_extract"] },
      error: null,
    }), { status: 200, headers: { "Content-Type": "application/json" } });
  },
});

const REGISTRY = {
  global_config_version: 12,
  model_registry_enabled: "true" as const,
  effective_model_registry_mode: "true" as const,
  registry_forced_disabled: false,
  providers: [{
    provider_id: "provider-1",
    provider_name: "internal-technical-name",
    display_name: "院内模型服务",
    provider_type: "openai_compatible" as const,
    api_base: "https://models.example.com/v1",
    api_key_kid: "kid-1",
    status: "enabled" as const,
    is_bootstrap: false,
  }],
  models: [
    {
      model_id: "model-fast",
      provider_id: "provider-1",
      model_alias: "deepseek-v4-flash",
      model_name: "deepseek-v4-flash",
      display_name: "deepseek-v4-flash",
      capabilities: ["chat", "reasoning"],
      status: "enabled" as const,
      is_default_chat: true,
      is_bootstrap: false,
      sort_order: 0,
    },
    {
      model_id: "model-balanced",
      provider_id: "provider-1",
      model_alias: "qwen3.6-27b",
      model_name: "qwen3.6-27b",
      display_name: "qwen3.6-27b",
      capabilities: ["chat"],
      status: "enabled" as const,
      is_default_chat: false,
      is_bootstrap: false,
      sort_order: 1,
    },
    {
      model_id: "model-quality",
      provider_id: "provider-1",
      model_alias: "qwen3.6-35b-a3b",
      model_name: "qwen3.6-35b-a3b",
      display_name: "qwen3.6-35b-a3b",
      capabilities: ["chat", "reasoning"],
      status: "enabled" as const,
      is_default_chat: false,
      is_bootstrap: false,
      sort_order: 2,
    },
  ],
  task_routing: [
    { task_name: "document_distillation_extract", capability: "chat" as const, model_id: "model-quality", description: "文档整理与提取", is_bootstrap: false },
    { task_name: "document_rag_answerability", capability: "chat" as const, model_id: "model-balanced", description: "文档问答生成", is_bootstrap: false },
    { task_name: "general_capability_authoring_v1", capability: "chat" as const, model_id: "model-quality", description: "智能能力制作", is_bootstrap: false },
  ],
  authoring_model_checks: [{ model_id: "model-quality", total_cases: 6, passed_cases: 5, matches_current_config: true, checked_at: "2026-11-12T09:00:00Z" }],
  model_health: [
    { model_id: "model-fast", provider_id: "provider-1", passed: false, gate_phase: "daily" as const, case_results: [{ name: "basic_chat", passed: false }], created_at: "2026-08-09T08:00:00Z" },
    { model_id: "model-quality", provider_id: "provider-1", passed: true, gate_phase: "manual" as const, case_results: [{ name: "document_distillation_extract", passed: true }], created_at: "2026-08-09T09:00:00Z" },
  ],
  phase0_startup_check_passed: true,
  phase0_runtime_check_passed: true,
  settings_encryption_key_present: true,
  key_mode: "persistent_v2" as const,
  temporary_key_data_volatile: false,
};

async function run() {
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { ModelConfigurationWorkspace, MODEL_SETTINGS_TABS } = await import("./ModelConfigurationWorkspace");
  function ModelWorkspaceHarness(props: Omit<React.ComponentProps<typeof ModelConfigurationWorkspace>, "activeTab" | "onTabChange">) {
    const [activeTab, setActiveTab] = React.useState<(typeof MODEL_SETTINGS_TABS)[number][0]>("usage");
    return <>
      <div role="tablist">
        {MODEL_SETTINGS_TABS.map(([value, label]) => <button key={value} role="tab" aria-selected={value === activeTab} onClick={() => setActiveTab(value)}>{label}</button>)}
      </div>
      <ModelConfigurationWorkspace {...props} activeTab={activeTab} onTabChange={setActiveTab} />
    </>;
  }

  render(
    <ModelWorkspaceHarness
      registry={REGISTRY}
      modelInfo={null}
      loading={false}
      registryMode="true"
      registryForcedDisabled={false}
      onRefresh={async () => REGISTRY}
    />
  );

  for (const label of ["用途设置", "模型服务", "可用模型", "模型高级设置"]) {
    assert.ok(screen.getByRole("tab", { name: label }), `${label} tab exists`);
  }
  const chooseTab = (label: string) => {
    const tab = screen.getByRole("tab", { name: label });
    fireEvent.pointerDown(tab, { button: 0, ctrlKey: false });
    fireEvent.click(tab);
  };
  assert.ok(screen.getByRole("combobox", { name: "日常对话模型" }));
  assert.match(document.body.textContent || "", /上次制作检测：5\/6 题通过/);
  assert.doesNotMatch(document.body.textContent || "", /制作验证通过|尚未通过制作验证|资格|收据|指纹/);
  const authoringSelect = screen.getByRole("combobox", { name: "智能能力制作模型" }) as HTMLSelectElement;
  assert.equal(Array.from(authoringSelect.options).find((option) => option.value === "model-quality")?.disabled, false);
  assert.match(document.body.textContent || "", /其他未单独设置的工作，将使用日常对话模型/);

  chooseTab("模型服务");
  assert.match(document.body.textContent || "", /院内模型服务/);
  fireEvent.click(screen.getByRole("button", { name: "连接模型服务" }));
  assert.ok(screen.getByLabelText("服务名称"));
  assert.ok(screen.getByLabelText("服务地址"));
  assert.ok(screen.getByLabelText("访问密钥（API Key）"));
  assert.equal(screen.queryByLabelText("服务商标识"), null, "internal provider name is never requested");
  assert.equal(screen.queryByLabelText("端口"), null, "port is part of the pasted service URL");
  fireEvent.click(screen.getByRole("button", { name: "取消" }));

  chooseTab("可用模型");
  assert.match(document.body.textContent || "", /deepseek-v4-flash/);
  assert.match(document.body.textContent || "", /qwen3\.6-35b-a3b/);
  assert.match(document.body.textContent || "", /验证结果/);
  assert.match(document.body.textContent || "", /验证未通过/);

  chooseTab("模型高级设置");
  assert.match(document.body.textContent || "", /仅平台管理员可见/);
  assert.ok(screen.getByRole("combobox", { name: "文档整理与提取使用模型" }));
  assert.match(document.body.textContent || "", /修改后只影响尚未开始的新任务/);
  const documentRoute = screen.getByRole("combobox", { name: "文档整理与提取使用模型" });
  assert.match(documentRoute.textContent || "", /deepseek-v4-flash/);
  const documentRagRoute = screen.getByRole("combobox", { name: "文档问答生成使用模型" }) as HTMLSelectElement;
  assert.equal(documentRagRoute.value, "model-balanced");
  assert.equal(Array.from(documentRagRoute.options).find((option) => option.value === "model-fast")?.disabled, false);
  fireEvent.change(documentRoute, { target: { value: "model-fast" } });
  await waitFor(() => assert.equal((documentRoute as HTMLSelectElement).value, "model-fast"));
  await waitFor(() => assert.match(document.body.textContent || "", /1 项待保存/));
  fireEvent.click(screen.getByRole("button", { name: "保存高级设置" }));
  await waitFor(() => assert.equal(requests.length, 1));
  assert.match(requests[0].url, /\/admin\/llm\/task-routing\/batch$/);
  assert.equal(requests[0].method, "PUT");
  assert.deepEqual(requests[0].body, {
    routes: [{
      task_name: "document_distillation_extract",
      model_id: "model-fast",
      capability: "chat",
      description: "文档整理与提取",
    }],
  });

  cleanup();

  requests.length = 0;
  const zeroQualificationRegistry = { ...REGISTRY, authoring_model_checks: [], models: [...REGISTRY.models,
    { ...REGISTRY.models[1], model_id: "embedding-only", capabilities: ["embedding"] },
    { ...REGISTRY.models[1], model_id: "disabled-chat", status: "disabled" as const },
  ] };
  render(
    <ModelWorkspaceHarness
      registry={zeroQualificationRegistry}
      modelInfo={null}
      loading={false}
      registryMode="true"
      registryForcedDisabled={false}
      onRefresh={async () => zeroQualificationRegistry}
    />
  );
  assert.match(document.body.textContent || "", /尚未检测/);
  const authoringModel = screen.getByRole("combobox", { name: "智能能力制作模型" }) as HTMLSelectElement;
  for (const id of ["model-fast", "model-balanced", "model-quality"]) {
    assert.equal(Array.from(authoringModel.options).find((option) => option.value === id)?.disabled, false);
  }
  assert.equal(Array.from(authoringModel.options).some((option) => option.value === "embedding-only"), false);
  assert.equal(Array.from(authoringModel.options).some((option) => option.value === "disabled-chat"), false);
  fireEvent.change(authoringModel, { target: { value: "model-balanced" } });
  fireEvent.click(screen.getByRole("button", { name: "保存设置" }));
  await waitFor(() => assert.equal(requests.length, 1));
  assert.match(requests[0].url, /\/admin\/llm\/scenario-assignments$/);
  assert.equal((requests[0].body as unknown as { authoring_model_id: string }).authoring_model_id, "model-balanced");
  requests.length = 0;
  chooseTab("模型高级设置");
  const authoringRoute = screen.getByRole("combobox", { name: "能力制作使用模型" }) as HTMLSelectElement;
  assert.equal(Array.from(authoringRoute.options).find((option) => option.value === "model-fast")?.disabled, false);
  fireEvent.change(authoringRoute, { target: { value: "model-fast" } });
  fireEvent.click(screen.getByRole("button", { name: "保存高级设置" }));
  await waitFor(() => assert.equal(requests.length, 1));
  assert.match(requests[0].url, /\/admin\/llm\/task-routing\/batch$/);
  cleanup();

  const disabledProviderRegistry = {
    ...REGISTRY,
    providers: REGISTRY.providers.map((provider) => ({ ...provider, status: "disabled" as const })),
  };
  render(
    <ModelWorkspaceHarness
      registry={disabledProviderRegistry}
      modelInfo={null}
      loading={false}
      registryMode="true"
      registryForcedDisabled={false}
      onRefresh={async () => disabledProviderRegistry}
    />
  );
  assert.match(document.body.textContent || "", /模型服务已停用/);
  cleanup();
  const changedIdentityRegistry = {
    ...REGISTRY,
    models: REGISTRY.models.map((model) => ({ ...model, display_name: "相同显示名" })),
    authoring_model_checks: REGISTRY.authoring_model_checks.map((check) => ({ ...check, matches_current_config: false })),
    task_routing: REGISTRY.task_routing.map((route, index) => index === 0 ? { ...route, model_id: "unavailable-model" } : route),
  };
  render(<ModelWorkspaceHarness registry={changedIdentityRegistry} modelInfo={null} loading={false}
    registryMode="true" registryForcedDisabled={false} onRefresh={async () => changedIdentityRegistry} />);
  assert.ok(screen.getByText("历史检测，当前配置未确认"));
  assert.doesNotMatch(document.body.textContent || "", /5\/6 题通过/);
  const distinctLabels = Array.from((screen.getByRole("combobox", { name: "智能能力制作模型" }) as HTMLSelectElement).options)
    .filter(option => option.value && !option.disabled).map(option => option.text);
  assert.equal(new Set(distinctLabels).size, distinctLabels.length);
  chooseTab("模型高级设置");
  const previewSection = screen.getByText("影响预览").closest("[data-slot=card]");
  assert.match(previewSection?.textContent || "", /所选模型不可用/);
  assert.doesNotMatch(previewSection?.textContent || "", /相同显示名/);
  cleanup();
  const visionOnlyRegistry = {
    ...REGISTRY,
    models: REGISTRY.models.map((model) => model.model_id === "model-quality" ? { ...model, capabilities: ["vision"] } : model),
    task_routing: [REGISTRY.task_routing[2], ...REGISTRY.task_routing.slice(0, 2)],
  };
  render(<ModelWorkspaceHarness registry={visionOnlyRegistry} modelInfo={null} loading={false}
    registryMode="true" registryForcedDisabled={false} onRefresh={async () => visionOnlyRegistry} />);
  const assertUnavailableSelection = (name: string) => {
    const select = screen.getByRole("combobox", { name }) as HTMLSelectElement;
    assert.equal(select.value, "model-quality");
    assert.equal(select.selectedOptions[0].disabled, true);
    assert.match(select.selectedOptions[0].text, /不支持对话/);
  };
  assertUnavailableSelection("智能能力制作模型");
  chooseTab("模型高级设置");
  assertUnavailableSelection("能力制作使用模型");
  const unavailablePreview = screen.getByText("影响预览").closest("[data-slot=card]");
  assert.match(unavailablePreview?.textContent || "", /不支持对话/);
  fireEvent.change(screen.getByRole("combobox", { name: "能力制作使用模型" }), { target: { value: "model-fast" } });
  assert.match(unavailablePreview?.textContent || "", /deepseek-v4-flash/);
  assert.doesNotMatch(unavailablePreview?.textContent || "", /不支持对话/);
  cleanup();
  console.log("ModelConfigurationWorkspace DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
