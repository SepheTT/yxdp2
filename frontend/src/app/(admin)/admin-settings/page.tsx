"use client";

import { useEffect, useState, useCallback } from "react";
import {
  ApiRequestError,
  type LlmModelInfo,
  type LlmRegistryInfo,
  type LlmProviderRow,
  type LlmRegistryModelRow,
  type LlmProviderHealthResult,
  type KbUploadApprovalMode,
  getLlmModelInfo,
  updateLlmModel,
  getLlmRegistry,
  createLlmProvider,
  testLlmProvider,
  createRegistryModel,
  promoteRegistryModel,
  setLlmProviderAction,
  setLlmModelAction,
  upsertLlmTaskRoute,
  getKbUploadApprovalMode,
  setKbUploadApprovalMode,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { getStatusLabel } from "@/lib/i18n/status-map";
import { Activity, Archive, BrainCircuit, Check, KeyRound, Power, PowerOff, Route, ShieldCheck } from "lucide-react";
import { toast } from "sonner";

export default function AdminSettingsPage() {
  const [modelInfo, setModelInfo] = useState<LlmModelInfo | null>(null);
  const [registry, setRegistry] = useState<LlmRegistryInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [testingProviderId, setTestingProviderId] = useState<string | null>(null);
  const [providerHealth, setProviderHealth] = useState<Record<string, LlmProviderHealthResult>>({});
  const [fallbackModelId, setFallbackModelId] = useState("");
  const [providerForm, setProviderForm] = useState({
    provider_name: "",
    display_name: "",
    api_base: "",
    api_key: "",
  });
  const [modelForm, setModelForm] = useState({
    provider_id: "",
    model_alias: "",
    model_name: "",
    display_name: "",
    capabilities: "chat,reasoning",
    is_default_chat: false,
  });
  const [routeForm, setRouteForm] = useState({
    task_name: "extract_patient_facts",
    model_id: "",
    capability: "chat" as "chat" | "reasoning",
  });

  // KB upload approval mode
  const [kbApprovalMode, setKbApprovalMode] = useState<KbUploadApprovalMode>("disabled");
  const [savingKbMode, setSavingKbMode] = useState(false);
  const configuredRegistryMode = modelInfo?.model_registry_enabled ?? registry?.model_registry_enabled ?? "false";
  const modelRegistryMode = modelInfo?.effective_model_registry_mode ?? registry?.effective_model_registry_mode ?? configuredRegistryMode;
  const registryForcedDisabled = Boolean(modelInfo?.registry_forced_disabled ?? registry?.registry_forced_disabled);

  const loadModelInfo = useCallback(async () => {
    try {
      const [info, registryInfo] = await Promise.all([
        getLlmModelInfo(),
        getLlmRegistry().catch(() => null),
      ]);
      setModelInfo(info);
      setRegistry(registryInfo);
      setModelForm((prev) => ({
        ...prev,
        provider_id: prev.provider_id || registryInfo?.providers[0]?.provider_id || "",
      }));
      setRouteForm((prev) => ({
        ...prev,
        model_id: prev.model_id || registryInfo?.models.find((m) => m.is_default_chat)?.model_id || registryInfo?.models[0]?.model_id || "",
      }));
      setFallbackModelId((prev) => prev || registryInfo?.models.find((m) => m.status === "enabled" && !m.is_default_chat)?.model_id || "");
    } catch {
      toast.error("加载模型配置失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadModelInfo();
    void getKbUploadApprovalMode().then((r) => setKbApprovalMode(r.mode)).catch(() => {});
  }, [loadModelInfo]);

  const reloadRegistry = useCallback(async () => {
    const [info, registryInfo] = await Promise.all([getLlmModelInfo(), getLlmRegistry()]);
    setModelInfo(info);
    setRegistry(registryInfo);
    setFallbackModelId((prev) => prev || registryInfo.models.find((m) => m.status === "enabled" && !m.is_default_chat)?.model_id || "");
    return registryInfo;
  }, []);

  const handleSelectModel = useCallback(
    async (modelName: string) => {
      if (!modelInfo || modelName === modelInfo.current_model) return;
      setSaving(true);
      try {
        const result = await updateLlmModel(modelName);
        await reloadRegistry();
        const routeText =
          result.source === "registry"
            ? `，已同步 ${result.bootstrap_task_routes_synced ?? 0} 个系统任务路由`
            : "";
        toast.success(`全局运行模型已切换为 ${result.current_model}${routeText}`);
      } catch {
        toast.error("切换模型失败");
      } finally {
        setSaving(false);
      }
    },
    [modelInfo, reloadRegistry]
  );

  const showWarnings = useCallback((warnings?: string[]) => {
    if (warnings?.includes("temporary-key-data-volatile-after-restart")) {
      toast.warning("临时密钥模式：本次新增或修改的 provider 密钥重启后失效");
    }
  }, []);

  const handleRegistryError = useCallback(async (error: unknown, fallbackMessage: string) => {
    if (error instanceof ApiRequestError && error.status === 412) {
      toast.warning("配置已被其他人修改，已自动刷新，请确认后重试");
      await reloadRegistry();
      return;
    }
    toast.error(error instanceof Error ? error.message : fallbackMessage);
  }, [reloadRegistry]);

  const handleCreateProvider = useCallback(async () => {
    if (!providerForm.provider_name || !providerForm.api_base || !providerForm.api_key) {
      toast.error("请填写 provider 名称、API Base 和 API Key");
      return;
    }
    setSaving(true);
    try {
      const result = await createLlmProvider(providerForm, registry?.global_config_version);
      showWarnings(result.warnings);
      await reloadRegistry();
      setProviderForm({ provider_name: "", display_name: "", api_base: "", api_key: "" });
      toast.success("Provider 已创建");
    } catch (error) {
      await handleRegistryError(error, "创建 Provider 失败");
    } finally {
      setSaving(false);
    }
  }, [providerForm, registry?.global_config_version, reloadRegistry, showWarnings, handleRegistryError]);

  const handleCreateModel = useCallback(async () => {
    if (!modelForm.provider_id || !modelForm.model_alias || !modelForm.model_name) {
      toast.error("请填写 provider、alias 和 model name");
      return;
    }
    setSaving(true);
    try {
      const result = await createRegistryModel(
        {
          provider_id: modelForm.provider_id,
          model_alias: modelForm.model_alias,
          model_name: modelForm.model_name,
          display_name: modelForm.display_name || modelForm.model_name,
          capabilities: modelForm.capabilities.split(",").map((item) => item.trim()).filter(Boolean),
          is_default_chat: modelForm.is_default_chat,
        },
        registry?.global_config_version
      );
      showWarnings(result.warnings);
      const next = await reloadRegistry();
      setModelForm((prev) => ({
        ...prev,
        model_alias: "",
        model_name: "",
        display_name: "",
        is_default_chat: false,
        provider_id: prev.provider_id || next.providers[0]?.provider_id || "",
      }));
      toast.success("模型已创建");
    } catch (error) {
      await handleRegistryError(error, "创建模型失败");
    } finally {
      setSaving(false);
    }
  }, [modelForm, registry?.global_config_version, reloadRegistry, showWarnings, handleRegistryError]);

  const handlePromoteModel = useCallback(async (modelId: string) => {
    setSaving(true);
    try {
      const result = await promoteRegistryModel(modelId, registry?.global_config_version);
      await reloadRegistry();
      toast.success(`默认模型已切换，已同步 ${result.bootstrap_task_routes_synced ?? 0} 个系统任务路由`);
    } catch (error) {
      await handleRegistryError(error, "切换默认模型失败");
    } finally {
      setSaving(false);
    }
  }, [registry?.global_config_version, reloadRegistry, handleRegistryError]);

  const handleTestProvider = useCallback(async (providerId: string) => {
    setTestingProviderId(providerId);
    try {
      const result = await testLlmProvider(providerId);
      setProviderHealth((prev) => ({ ...prev, [providerId]: result }));
      if (result.passed) {
        toast.success("Provider capability health 通过");
      } else {
        toast.error("Provider capability health 未通过");
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Provider health 测试失败");
    } finally {
      setTestingProviderId(null);
    }
  }, []);

  const handleUpsertRoute = useCallback(async () => {
    if (!routeForm.task_name || !routeForm.model_id) {
      toast.error("请选择 task 和模型");
      return;
    }
    setSaving(true);
    try {
      await upsertLlmTaskRoute(routeForm, registry?.global_config_version);
      await reloadRegistry();
      toast.success("任务路由已保存");
    } catch (error) {
      await handleRegistryError(error, "保存任务路由失败");
    } finally {
      setSaving(false);
    }
  }, [routeForm, registry?.global_config_version, reloadRegistry, handleRegistryError]);

  const handleProviderAction = useCallback(async (
    provider: LlmProviderRow,
    action: "enable" | "disable" | "archive"
  ) => {
    if (action !== "enable" && !fallbackModelId) {
      toast.error("请先选择 fallback default model");
      return;
    }
    setSaving(true);
    try {
      const result = await setLlmProviderAction(provider.provider_id, action, {
        fallback_default_model_id: action === "enable" ? undefined : fallbackModelId,
        configVersion: registry?.global_config_version,
      });
      showWarnings(result.warnings);
      await reloadRegistry();
      toast.success(action === "enable" ? "Provider 已启用" : action === "disable" ? "Provider 已禁用" : "Provider 已归档");
    } catch (error) {
      await handleRegistryError(error, "Provider 操作失败");
    } finally {
      setSaving(false);
    }
  }, [fallbackModelId, registry?.global_config_version, reloadRegistry, showWarnings, handleRegistryError]);

  const handleModelAction = useCallback(async (
    model: LlmRegistryModelRow,
    action: "enable" | "disable" | "archive"
  ) => {
    if (action !== "enable" && model.is_default_chat && !fallbackModelId) {
      toast.error("请先选择 fallback default model");
      return;
    }
    setSaving(true);
    try {
      const result = await setLlmModelAction(model.model_id, action, {
        fallback_default_model_id: action === "enable" ? undefined : fallbackModelId || undefined,
        configVersion: registry?.global_config_version,
      });
      showWarnings(result.warnings);
      await reloadRegistry();
      toast.success(action === "enable" ? "模型已启用" : action === "disable" ? "模型已禁用" : "模型已归档");
    } catch (error) {
      await handleRegistryError(error, "模型操作失败");
    } finally {
      setSaving(false);
    }
  }, [fallbackModelId, registry?.global_config_version, reloadRegistry, showWarnings, handleRegistryError]);

  return (
    <>
      <Header fixed>
        <div className="flex items-center gap-3">
          <h1 className="text-lg font-semibold">系统设置</h1>
        </div>
      </Header>

      <Main>
        <PageSectionCard
          title="全局运行模型"
          description="选择系统运行时默认使用的大语言模型；模型服务接管后会同步系统任务路由。"
        >
          {loading ? (
            <div className="space-y-3">
              <Skeleton className="h-16 w-full" />
              <Skeleton className="h-16 w-full" />
            </div>
          ) : !modelInfo ? (
            <p className="text-sm text-muted-foreground">无法加载模型配置</p>
          ) : modelInfo.available_models.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              未配置可用模型。请先在模型服务中新增模型，或配置环境变量候选模型。
            </p>
          ) : (
            <div className="space-y-3">
              {modelInfo.available_models.map((model) => {
                const isActive = model === modelInfo.current_model;
                return (
                  <button
                    key={model}
                    type="button"
                    disabled={saving}
                    onClick={() => handleSelectModel(model)}
                    className={`flex w-full items-center justify-between rounded-xl border px-5 py-4 text-left transition-all ${
                      isActive
                        ? "border-primary/50 bg-primary/5 shadow-sm"
                        : "border-border-faint bg-card hover:border-primary/30 hover:bg-secondary"
                    }`}
                  >
                    <div className="flex items-center gap-3">
                      <BrainCircuit
                        className={`size-5 ${isActive ? "text-primary" : "text-muted-foreground"}`}
                      />
                      <div>
                        <div className="text-sm font-medium">{model}</div>
                        {model === modelInfo.env_default && (
                          <span className="text-xs text-muted-foreground">
                            环境变量默认
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      {isActive && (
                        <>
                          <Badge variant="success">当前使用</Badge>
                          <Check className="size-4 text-primary" />
                        </>
                      )}
                    </div>
                  </button>
                );
              })}

              <p className="text-xs text-muted-foreground pt-2">
                切换后同进程生效，跨进程最多 30 秒生效。模型服务接管时，全局选择会覆盖系统任务路由；历史会话的单独模型选择不作为接管模式下的优先承诺。
              </p>
            </div>
          )}
        </PageSectionCard>

        <PageSectionCard
          title="模型服务"
          description="集中管理模型供应商、模型和任务路由。"
        >
          {!registry ? (
            <p className="text-sm text-muted-foreground">Registry 未加载或尚未初始化。</p>
          ) : (
            <div className="space-y-6">
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <Badge variant={registry.phase0_runtime_check_passed ? "success" : "destructive"}>
                  基础检查 {registry.phase0_runtime_check_passed ? "通过" : "未通过"}
                </Badge>
                <Badge variant="outline">配置版本 {registry.global_config_version}</Badge>
                <Badge variant={registry.key_mode === "temporary_mock" ? "warning" : "secondary"}>
                  {registry.key_mode}
                </Badge>
                <Badge variant={modelRegistryMode === "true" ? "success" : modelRegistryMode === "shadow" ? "warning" : "secondary"}>
                  运行路由 {modelRegistryMode === "true" ? "已接管" : modelRegistryMode === "shadow" ? "观察中" : "未接管"}
                </Badge>
                {registryForcedDisabled && (
                  <Badge variant="destructive">DB 已强制关闭接管</Badge>
                )}
                {registry.temporary_key_data_volatile && (
                  <span className="text-xs text-amber-700">
                    临时密钥已启用，本次新增或修改的 provider 密钥重启后失效。
                  </span>
                )}
                {modelRegistryMode !== "true" ? (
                  <span className="text-xs text-muted-foreground">
                  模型服务当前不完全接管运行时路由；部分执行路径仍可能使用 legacy 或环境默认配置。
                  </span>
                ) : null}
              </div>

              <div className="grid gap-2 md:grid-cols-[180px_minmax(0,1fr)]">
                <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                  兜底默认模型
                </div>
                <select
                  className="rounded-md border bg-background px-3 py-2 text-sm"
                  value={fallbackModelId}
                  onChange={(event) => setFallbackModelId(event.target.value)}
                >
                  <option value="">选择禁用或归档默认模型时的兜底模型</option>
                  {registry.models.filter((model) => model.status === "enabled").map((model) => (
                    <option key={model.model_id} value={model.model_id}>
                      {model.model_alias}{model.is_default_chat ? "（当前默认）" : ""}
                    </option>
                  ))}
                </select>
              </div>

              <div className="grid gap-3 md:grid-cols-4">
                <label className="space-y-1.5">
                  <span className="text-xs font-medium text-muted-foreground">供应商标识</span>
                  <Input
                    placeholder="例如 openai_compatible"
                    value={providerForm.provider_name}
                    onChange={(event) => setProviderForm((prev) => ({ ...prev, provider_name: event.target.value }))}
                  />
                </label>
                <label className="space-y-1.5">
                  <span className="text-xs font-medium text-muted-foreground">显示名称</span>
                  <Input
                    placeholder="例如 院内大模型代理"
                    value={providerForm.display_name}
                    onChange={(event) => setProviderForm((prev) => ({ ...prev, display_name: event.target.value }))}
                  />
                </label>
                <label className="space-y-1.5">
                  <span className="text-xs font-medium text-muted-foreground">接口地址</span>
                  <Input
                    placeholder="例如 https://api.example.com/v1"
                    value={providerForm.api_base}
                    onChange={(event) => setProviderForm((prev) => ({ ...prev, api_base: event.target.value }))}
                  />
                </label>
                <label className="space-y-1.5">
                  <span className="text-xs font-medium text-muted-foreground">访问密钥</span>
                  <div className="flex gap-2">
                  <Input
                    type="password"
                    placeholder="输入 API Key"
                    value={providerForm.api_key}
                    onChange={(event) => setProviderForm((prev) => ({ ...prev, api_key: event.target.value }))}
                  />
                  <Button type="button" onClick={handleCreateProvider} disabled={saving}>
                    <KeyRound className="mr-2 size-4" />
                    新增
                  </Button>
                  </div>
                </label>
              </div>

              <div className="space-y-2">
                {registry.providers.map((provider) => (
                  <div key={provider.provider_id} className="flex items-center justify-between rounded-lg border px-4 py-3">
                    <div>
                      <div className="text-sm font-medium">{provider.display_name}</div>
                      <div className="text-xs text-muted-foreground">{provider.provider_name} · {provider.api_base}</div>
                      {providerHealth[provider.provider_id] && (
                        <div className="mt-1 text-xs text-muted-foreground">
                          连接测试：{providerHealth[provider.provider_id].cases.map((item) => `${item.name}:${item.passed ? "通过" : "失败"}`).join(" / ")}
                        </div>
                      )}
                    </div>
                    <div className="flex items-center gap-2">
                      <Badge variant={provider.status === "enabled" ? "success" : "secondary"}>{getStatusLabel(provider.status)}</Badge>
                      {provider.is_bootstrap && <Badge variant="outline">内置</Badge>}
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => handleTestProvider(provider.provider_id)}
                        disabled={testingProviderId === provider.provider_id}
                      >
                        <Activity className="mr-2 size-4" />
                        测试连接
                      </Button>
                      {provider.status === "enabled" ? (
                        <>
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            onClick={() => handleProviderAction(provider, "disable")}
                            disabled={saving}
                          >
                            <PowerOff className="mr-2 size-4" />
                            禁用
                          </Button>
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            onClick={() => handleProviderAction(provider, "archive")}
                            disabled={saving}
                          >
                            <Archive className="mr-2 size-4" />
                            归档
                          </Button>
                        </>
                      ) : (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => handleProviderAction(provider, "enable")}
                          disabled={saving}
                        >
                          <Power className="mr-2 size-4" />
                          启用
                        </Button>
                      )}
                    </div>
                  </div>
                ))}
              </div>

              <div className="grid gap-3 md:grid-cols-6">
                <select
                  className="rounded-md border bg-background px-3 py-2 text-sm md:col-span-2"
                  value={modelForm.provider_id}
                  onChange={(event) => setModelForm((prev) => ({ ...prev, provider_id: event.target.value }))}
                >
                  <option value="">选择 provider</option>
                  {registry.providers.map((provider) => (
                    <option key={provider.provider_id} value={provider.provider_id}>{provider.display_name}</option>
                  ))}
                </select>
                <Input
                  placeholder="模型别名"
                  value={modelForm.model_alias}
                  onChange={(event) => setModelForm((prev) => ({ ...prev, model_alias: event.target.value }))}
                />
                <Input
                  placeholder="模型名称"
                  value={modelForm.model_name}
                  onChange={(event) => setModelForm((prev) => ({ ...prev, model_name: event.target.value }))}
                />
                <Input
                  placeholder="能力，例如 chat,reasoning"
                  value={modelForm.capabilities}
                  onChange={(event) => setModelForm((prev) => ({ ...prev, capabilities: event.target.value }))}
                />
                <Button type="button" onClick={handleCreateModel} disabled={saving}>
                  <BrainCircuit className="mr-2 size-4" />
                  新增模型
                </Button>
              </div>

              <div className="space-y-2">
                {registry.models.map((model) => (
                  <div key={model.model_id} className="flex items-center justify-between rounded-lg border px-4 py-3">
                    <div>
                      <div className="text-sm font-medium">{model.display_name || model.model_name}</div>
                      <div className="text-xs text-muted-foreground">{model.model_alias} · {model.capabilities.join(", ")}</div>
                    </div>
                    <div className="flex items-center gap-2">
                      <Badge variant={model.status === "enabled" ? "success" : "secondary"}>{getStatusLabel(model.status)}</Badge>
                      {model.is_default_chat ? (
                        <Badge variant="success">默认</Badge>
                      ) : (
                        <Button size="sm" variant="outline" onClick={() => handlePromoteModel(model.model_id)} disabled={saving || model.status !== "enabled"}>
                          设为默认
                        </Button>
                      )}
                      {model.status === "enabled" ? (
                        <>
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => handleModelAction(model, "disable")}
                            disabled={saving}
                          >
                            <PowerOff className="mr-2 size-4" />
                            禁用
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => handleModelAction(model, "archive")}
                            disabled={saving}
                          >
                            <Archive className="mr-2 size-4" />
                            归档
                          </Button>
                        </>
                      ) : (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => handleModelAction(model, "enable")}
                          disabled={saving}
                        >
                          <Power className="mr-2 size-4" />
                          启用
                        </Button>
                      )}
                    </div>
                  </div>
                ))}
              </div>

              <div className="grid gap-3 md:grid-cols-4">
                <Input
                  placeholder="任务名称"
                  value={routeForm.task_name}
                  onChange={(event) => setRouteForm((prev) => ({ ...prev, task_name: event.target.value }))}
                />
                <select
                  className="rounded-md border bg-background px-3 py-2 text-sm md:col-span-2"
                  value={routeForm.model_id}
                  onChange={(event) => setRouteForm((prev) => ({ ...prev, model_id: event.target.value }))}
                >
                  <option value="">选择模型</option>
                  {registry.models.map((model) => (
                    <option key={model.model_id} value={model.model_id}>{model.model_alias}</option>
                  ))}
                </select>
                <Button type="button" onClick={handleUpsertRoute} disabled={saving}>
                  <Route className="mr-2 size-4" />
                  保存路由
                </Button>
              </div>
            </div>
          )}
        </PageSectionCard>

        {/* KB Upload Approval Mode */}
        <PageSectionCard
          title="KB 上传审批模式"
          description="控制非管理员用户上传知识库文档时是否需要审批。此为全局设置，不按部门区分。"
        >
          <div className="space-y-3">
            {(
              [
                { value: "disabled" as const, label: "关闭审批", desc: "非管理员可直传 personal 和本部门 department 级 KB" },
                { value: "personal_direct" as const, label: "仅允许个人", desc: "非管理员仅可直传 personal 级 KB，不允许提交 department/system" },
                { value: "admin_review" as const, label: "管理员审批", desc: "非管理员上传需管理员审批后才能入库" },
                { value: "department_head_review" as const, label: "部门主管审批", desc: "非管理员上传需同部门主管审批后入库（管理员可兜底审批）" },
              ] as const
            ).map((opt) => {
              const isActive = opt.value === kbApprovalMode;
              return (
                <button
                  key={opt.value}
                  type="button"
                  disabled={savingKbMode}
                  onClick={async () => {
                    if (isActive) return;
                    setSavingKbMode(true);
                    try {
                      const result = await setKbUploadApprovalMode(opt.value);
                      setKbApprovalMode(result.mode);
                      toast.success(`审批模式已切换为「${opt.label}」`);
                    } catch {
                      toast.error("切换失败");
                    } finally {
                      setSavingKbMode(false);
                    }
                  }}
                  className={`flex w-full items-center justify-between rounded-xl border px-5 py-4 text-left transition-all ${
                    isActive
                      ? "border-primary/50 bg-primary/5 shadow-sm"
                      : "border-border-faint bg-card hover:border-primary/30 hover:bg-secondary"
                  }`}
                >
                  <div className="flex items-center gap-3">
                    <ShieldCheck
                      className={`size-5 ${isActive ? "text-primary" : "text-muted-foreground"}`}
                    />
                    <div>
                      <div className="text-sm font-medium">{opt.label}</div>
                      <span className="text-xs text-muted-foreground">{opt.desc}</span>
                    </div>
                  </div>
                  {isActive && (
                    <div className="flex items-center gap-2">
                      <Badge variant="success">当前模式</Badge>
                      <Check className="size-4 text-primary" />
                    </div>
                  )}
                </button>
              );
            })}
            <p className="text-xs text-muted-foreground pt-2">
              切换后仅影响新提交的上传申请。已有待审批申请按提交时的模式继续处理。
            </p>
          </div>
        </PageSectionCard>
      </Main>
    </>
  );
}
