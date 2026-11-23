"use client";

import { useEffect, useMemo, useState, useCallback } from "react";
import {
  Activity,
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  CircleHelp,
  FileText,
  KeyRound,
  Loader2,
  LockKeyhole,
  MessageCircle,
  Plus,
  RefreshCw,
  Route,
  Server,
  Settings2,
  Sparkles,
  Workflow,
} from "lucide-react";
import { toast } from "sonner";

import {
  ApiRequestError,
  type LlmModelInfo,
  type LlmProviderRow,
  type LlmRegistryInfo,
  type LlmRegistryModelRow,
  type LlmTaskRouteRow,
  type Qwen36ThinkingMode,
  connectLlmProvider,
  createRegistryModel,
  setLlmProviderAction,
  setLlmScenarioAssignments,
  testLlmProvider,
  updateQwen36ThinkingMode,
  updateLlmProvider,
  setLlmTaskRoutes,
} from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { PageSectionCard } from "@/components/shared/PageSectionCard";

const DOCUMENT_TASK = "document_distillation_extract";
const AUTHORING_TASK = "general_capability_authoring_v1";

const UNSUPPORTED_CAPABILITY: Record<LlmTaskRouteRow["capability"], string> = {
  chat: "模型不支持对话",
  reasoning: "模型不支持推理",
  vision: "模型不支持图片识别",
};

const ERROR_MESSAGES: Record<string, string> = {
  provider_api_base_required: "请填写服务地址",
  provider_api_base_invalid: "服务地址格式不正确，请粘贴以 http:// 或 https:// 开头的完整地址",
  provider_credentials_rejected: "访问密钥未通过验证，请检查后重试",
  provider_discovery_timeout: "连接超时，请检查服务地址或网络",
  provider_discovery_unreachable: "无法连接到该服务，请检查地址",
  provider_discovery_failed: "服务返回异常，暂时无法获取模型",
  provider_discovery_invalid_response: "服务可以访问，但返回的模型列表格式不受支持",
  provider_discovery_response_too_large: "服务返回的模型列表过大，请联系服务管理员缩小列表",
  model_not_active: "所选模型当前不可用，请先检查模型服务",
  model_capability_not_supported: "所选项目不是可对话模型，请选择其他模型",
};

const TASK_LABELS: Record<string, string> = {
  assess_medication_finding: "用药发现评估",
  compile_skill: "能力编译",
  document_distillation_extract: "文档整理与提取",
  document_rag_answerability: "文档问答生成",
  document_model_general_answer: "文档模型知识补充",
  extract_segment_facts: "分段信息提取",
  general_capability_authoring_v1: "能力制作",
  extract_patient_facts: "提取患者信息",
  generate_chart_skill_draft: "病历质控草稿",
  generate_report: "生成报告",
  rerank_evidence: "证据排序",
  run_reasoning_units: "推理单元执行",
  run_skill_reasoning: "专业规则分析",
  skill_reasoning: "能力推理",
  strategy_review: "结果复核",
  hello: "基本对话",
  structured_json: "结构化输出",
  reasoning_split: "深度思考处理",
  long_context: "长文档处理",
  default_skill_tool_loop: "基础能力制作",
  deep_agent_skill_tool_loop: "复杂能力制作",
  skill_partial_revise: "局部修改能力",
  workflow_v2_build: "工作流程规划",
  workflow_v2_revise: "工作流程修改",
  illegal_request_rejected: "不合规请求拦截",
};

type WorkspaceTab = "usage" | "services" | "models" | "advanced";

type UsageDraft = {
  daily_chat_model_id: string;
  document_model_id: string;
  authoring_model_id: string;
};

type Props = {
  registry: LlmRegistryInfo | null;
  modelInfo: LlmModelInfo | null;
  loading: boolean;
  registryMode: "false" | "shadow" | "true";
  registryForcedDisabled: boolean;
  onRefresh: () => Promise<LlmRegistryInfo>;
};

function modelSelectClassName() {
  return "h-11 w-full rounded-md border border-input bg-surface-raised px-3 text-sm outline-none transition focus:border-primary focus:ring-2 focus:ring-primary/15";
}

function modelDisplayNames(models: LlmRegistryModelRow[], providers: LlmProviderRow[]) {
  const services = new Map(providers.map((provider) => [provider.provider_id, friendlyProviderName(provider)]));
  const baseNames = models.map((model) => model.display_name?.trim() || model.model_name || model.model_alias);
  const serviceNames = models.map((model, index) =>
    `${baseNames[index]} · ${services.get(model.provider_id) || "模型服务"}`);
  const duplicates = (values: string[]) =>
    new Set(values.filter((value, index) => values.lastIndexOf(value) !== index));
  const duplicateBase = duplicates(baseNames);
  const duplicateService = duplicates(serviceNames);
  return new Map(models.map((model, index) => [
    model.model_id,
    !duplicateBase.has(baseNames[index])
      ? baseNames[index]
      : duplicateService.has(serviceNames[index])
        ? `${serviceNames[index]} · ${model.model_alias}`
        : serviceNames[index],
  ]));
}

function friendlyProviderName(provider: LlmProviderRow | undefined) {
  if (!provider) return "模型服务";
  if (provider.is_bootstrap || provider.provider_name === "bootstrap" || provider.display_name === "Bootstrap Provider") {
    return "默认模型服务";
  }
  return provider.display_name || "模型服务";
}

function taskLabel(taskName: string) {
  return TASK_LABELS[taskName] || taskName.replace(/_/g, " ");
}

function scenarioFromRegistry(registry: LlmRegistryInfo | null): UsageDraft {
  const enabledProviderIds = new Set(registry?.providers.filter((provider) => provider.status === "enabled").map((provider) => provider.provider_id) ?? []);
  const enabledModels = registry?.models.filter((model) => model.status === "enabled" && enabledProviderIds.has(model.provider_id)) ?? [];
  const fallback = enabledModels[0]?.model_id || "";
  const daily = enabledModels.find((model) => model.is_default_chat)?.model_id || fallback;
  const document = registry?.task_routing.find((route) => route.task_name === DOCUMENT_TASK)?.model_id || daily;
  const authoring = registry?.task_routing.find((route) => route.task_name === AUTHORING_TASK)?.model_id || daily;
  return {
    daily_chat_model_id: daily,
    document_model_id: document,
    authoring_model_id: authoring,
  };
}

function formatCheckedAt(value?: string) {
  if (!value) return "尚未检查";
  const time = new Date(value);
  if (Number.isNaN(time.getTime())) return "已检查";
  return new Intl.DateTimeFormat("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(time);
}

export function ModelConfigurationWorkspace({
  registry,
  modelInfo,
  loading,
  registryMode,
  registryForcedDisabled,
  onRefresh,
}: Props) {
  const [activeTab, setActiveTab] = useState<WorkspaceTab>("usage");
  const [usageDraft, setUsageDraft] = useState<UsageDraft>(() => scenarioFromRegistry(registry));
  const [savingUsage, setSavingUsage] = useState(false);
  const [selectedModelId, setSelectedModelId] = useState("");
  const [testingModelId, setTestingModelId] = useState<string | null>(null);
  const [savingAdvanced, setSavingAdvanced] = useState(false);
  const [savingThinking, setSavingThinking] = useState(false);
  const [routeDrafts, setRouteDrafts] = useState<Record<string, string>>({});

  const [serviceSheetOpen, setServiceSheetOpen] = useState(false);
  const [editingProvider, setEditingProvider] = useState<LlmProviderRow | null>(null);
  const [serviceSource, setServiceSource] = useState<"cloud" | "private">("private");
  const [serviceForm, setServiceForm] = useState({ display_name: "", api_base: "", api_key: "" });
  const [savingService, setSavingService] = useState(false);
  const [showServiceDetails, setShowServiceDetails] = useState(false);

  const [manualModelOpen, setManualModelOpen] = useState(false);
  const [manualModelForm, setManualModelForm] = useState({ provider_id: "", model_name: "", display_name: "" });
  const [savingManualModel, setSavingManualModel] = useState(false);

  useEffect(() => {
    const nextUsage = scenarioFromRegistry(registry);
    setUsageDraft(nextUsage);
    setSelectedModelId((current) => current || nextUsage.document_model_id || registry?.models.find((model) => model.status !== "archived")?.model_id || "");
    setRouteDrafts(Object.fromEntries((registry?.task_routing ?? []).map((route) => [route.task_name, route.model_id])));
    setManualModelForm((current) => ({
      ...current,
      provider_id: current.provider_id || registry?.providers.find((provider) => provider.status === "enabled")?.provider_id || "",
    }));
  }, [registry?.global_config_version]);

  const enabledProviders = useMemo(
    () => new Set((registry?.providers ?? []).filter((provider) => provider.status === "enabled").map((provider) => provider.provider_id)),
    [registry?.providers]
  );
  const usableModels = useMemo(
    () => (registry?.models ?? []).filter((model) => model.status === "enabled" && enabledProviders.has(model.provider_id)),
    [enabledProviders, registry?.models]
  );
  const visibleModels = useMemo(
    () => (registry?.models ?? []).filter((model) => model.status !== "archived"),
    [registry?.models]
  );
  const displayNames = useMemo(
    () => modelDisplayNames(registry?.models ?? [], registry?.providers ?? []),
    [registry?.models, registry?.providers],
  );
  function modelUnavailableReason(model: LlmRegistryModelRow | undefined, capability: LlmTaskRouteRow["capability"]) {
    if (!model || model.status === "archived") return "所选模型不可用";
    if (model.status !== "enabled") return "模型已停用";
    if (!enabledProviders.has(model.provider_id)) return "模型服务已停用";
    return model.capabilities.includes(capability) ? "" : UNSUPPORTED_CAPABILITY[capability];
  }
  function modelChoiceLabel(id: string, reason: string) {
    const name = displayNames.get(id);
    return name && reason ? `${name}（${reason}）` : name || reason;
  }
  const selectedModel = visibleModels.find((model) => model.model_id === selectedModelId) || visibleModels[0];
  const providerById = useMemo(
    () => new Map((registry?.providers ?? []).map((provider) => [provider.provider_id, provider])),
    [registry?.providers]
  );
  const healthByModel = useMemo(
    () => new Map((registry?.model_health ?? []).map((health) => [health.model_id, health])),
    [registry?.model_health]
  );
  const authoringChecks = useMemo(
    () => new Map((registry?.authoring_model_checks ?? []).map((check) => [check.model_id, check])),
    [registry?.authoring_model_checks]
  );
  const savedUsage = useMemo(() => scenarioFromRegistry(registry), [registry]);
  const usageDirty = (Object.keys(savedUsage) as Array<keyof UsageDraft>).some((key) => savedUsage[key] !== usageDraft[key]);
  const changedRoutes = useMemo(
    () => (registry?.task_routing ?? []).filter((route) => routeDrafts[route.task_name] && routeDrafts[route.task_name] !== route.model_id),
    [registry?.task_routing, routeDrafts]
  );
  const previewRoute = changedRoutes[0] || registry?.task_routing[0];
  const previewModelId = previewRoute ? (routeDrafts[previewRoute.task_name] || previewRoute.model_id) : usageDraft.daily_chat_model_id;
  const previewModel = visibleModels.find((model) => model.model_id === previewModelId);
  const previewUnavailable = previewModelId ? modelUnavailableReason(previewModel, previewRoute?.capability ?? "chat") : "";
  const previewReady = registryMode === "true" && !registryForcedDisabled && !changedRoutes.length && !previewUnavailable;

  const handleError = useCallback(async (error: unknown, fallback: string) => {
    if (error instanceof ApiRequestError && error.status === 412) {
      toast.warning("配置已被更新，页面已刷新，请确认后重试");
      await onRefresh();
      return;
    }
    const code = error instanceof ApiRequestError ? error.error_code || error.message : "";
    toast.error(ERROR_MESSAGES[code] || (error instanceof Error ? error.message : fallback));
  }, [onRefresh]);

  const openNewService = () => {
    setEditingProvider(null);
    setServiceSource("private");
    setServiceForm({ display_name: "", api_base: "", api_key: "" });
    setShowServiceDetails(false);
    setServiceSheetOpen(true);
  };

  const openProviderManager = (provider: LlmProviderRow) => {
    setEditingProvider(provider);
    setServiceSource(provider.is_bootstrap ? "cloud" : "private");
    setServiceForm({ display_name: provider.display_name || "", api_base: provider.api_base, api_key: "" });
    setShowServiceDetails(false);
    setServiceSheetOpen(true);
  };

  const handleSaveService = async () => {
    if (!serviceForm.api_base.trim()) {
      toast.error("请填写服务地址");
      return;
    }
    setSavingService(true);
    try {
      if (editingProvider) {
        await updateLlmProvider(
          editingProvider.provider_id,
          {
            display_name: serviceForm.display_name.trim() || undefined,
            api_base: serviceForm.api_base.trim(),
            api_key: serviceForm.api_key.trim() || undefined,
          },
          registry?.global_config_version
        );
        toast.success("模型服务已更新");
      } else {
        const result = await connectLlmProvider(
          {
            display_name: serviceForm.display_name.trim() || undefined,
            api_base: serviceForm.api_base.trim(),
            api_key: serviceForm.api_key.trim() || undefined,
          },
          registry?.global_config_version
        );
        if (result.manual_model_required) {
          toast.warning(result.discovery_warning
            ? "服务已保存，但无法自动获取模型，请在“可用模型”中手动添加并验证"
            : "服务已连接，但未自动获取到模型，可在“可用模型”中手动添加");
        } else {
          toast.success(`连接成功，已获取 ${result.discovered_model_count} 个模型`);
        }
        if (result.forbidden_model_count > 0) {
          toast.warning("发现了项目禁止使用的模型，已拦截且未保存");
        }
        if (result.ignored_non_chat_model_count > 0) {
          toast.info(`已自动忽略 ${result.ignored_non_chat_model_count} 个非对话模型`);
        }
        if (result.truncated) {
          toast.warning("该服务返回的模型较多，本次仅导入前 200 个");
        }
      }
      await onRefresh();
      setServiceSheetOpen(false);
    } catch (error) {
      await handleError(error, "保存模型服务失败");
    } finally {
      setSavingService(false);
    }
  };

  const handleSaveUsage = async () => {
    if (!usageDraft.daily_chat_model_id || !usageDraft.document_model_id || !usageDraft.authoring_model_id) {
      toast.error("请为三个用途选择模型");
      return;
    }
    setSavingUsage(true);
    try {
      await setLlmScenarioAssignments(usageDraft, registry?.global_config_version);
      await onRefresh();
      toast.success("用途设置已保存并生效");
    } catch (error) {
      await handleError(error, "保存用途设置失败");
    } finally {
      setSavingUsage(false);
    }
  };

  const handleTestModel = async (model: LlmRegistryModelRow) => {
    setTestingModelId(model.model_id);
    try {
      const result = await testLlmProvider(model.provider_id, model.model_id);
      await onRefresh();
      if (result.passed) toast.success("验证通过，模型可以正常使用");
      else toast.error("验证未通过，请查看技术信息或检查模型服务");
    } catch (error) {
      await handleError(error, "验证模型失败");
    } finally {
      setTestingModelId(null);
    }
  };

  const fallbackModelFor = (providerId?: string, modelId?: string) =>
    usableModels.find((model) => model.provider_id !== providerId && model.model_id !== modelId)?.model_id ||
    usableModels.find((model) => model.model_id !== modelId)?.model_id;

  const handleProviderStatus = async (provider: LlmProviderRow) => {
    const action = provider.status === "enabled" ? "disable" : "enable";
    const fallback = action === "disable" ? fallbackModelFor(provider.provider_id) : undefined;
    if (action === "disable" && !fallback && registry?.models.some((model) => model.provider_id === provider.provider_id && model.is_default_chat)) {
      toast.error("请先连接另一个可用的模型服务，再停用当前服务");
      return;
    }
    setSavingService(true);
    try {
      await setLlmProviderAction(provider.provider_id, action, {
        fallback_default_model_id: fallback,
        configVersion: registry?.global_config_version,
      });
      await onRefresh();
      setServiceSheetOpen(false);
      toast.success(action === "enable" ? "模型服务已启用" : "模型服务已停用");
    } catch (error) {
      await handleError(error, "模型服务操作失败");
    } finally {
      setSavingService(false);
    }
  };

  const handleCreateManualModel = async () => {
    if (!manualModelForm.provider_id || !manualModelForm.model_name.trim()) {
      toast.error("请选择模型服务并填写模型 ID");
      return;
    }
    setSavingManualModel(true);
    try {
      const safeBase = manualModelForm.model_name.trim().replace(/[^A-Za-z0-9_.:-]+/g, "-").replace(/^[-._:]+|[-._:]+$/g, "") || "custom-model";
      const alias = `${safeBase.slice(0, 112)}-${Date.now().toString(36)}`;
      await createRegistryModel(
        {
          provider_id: manualModelForm.provider_id,
          model_alias: alias,
          model_name: manualModelForm.model_name.trim(),
          display_name: manualModelForm.display_name.trim() || manualModelForm.model_name.trim(),
          capabilities: ["chat"],
        },
        registry?.global_config_version
      );
      await onRefresh();
      setManualModelOpen(false);
      setManualModelForm((current) => ({ ...current, model_name: "", display_name: "" }));
      toast.success("模型已添加");
    } catch (error) {
      await handleError(error, "添加模型失败");
    } finally {
      setSavingManualModel(false);
    }
  };

  const handleSaveAdvanced = async () => {
    if (!registry) return;
    if (!changedRoutes.length) {
      toast.info("高级设置没有变化");
      return;
    }
    setSavingAdvanced(true);
    try {
      await setLlmTaskRoutes(
        changedRoutes.map((route) => ({
          task_name: route.task_name,
          model_id: routeDrafts[route.task_name],
          capability: route.capability,
          description: route.description || taskLabel(route.task_name),
        })),
        registry.global_config_version
      );
      await onRefresh();
      toast.success(`已保存 ${changedRoutes.length} 项高级设置`);
    } catch (error) {
      await handleError(error, "保存高级设置失败");
    } finally {
      setSavingAdvanced(false);
    }
  };

  const handleThinkingModeChange = async (mode: Qwen36ThinkingMode) => {
    setSavingThinking(true);
    try {
      await updateQwen36ThinkingMode(mode);
      await onRefresh();
      toast.success("深度思考方式已保存");
    } catch (error) {
      await handleError(error, "保存深度思考方式失败");
    } finally {
      setSavingThinking(false);
    }
  };

  const usageRows = [
    {
      key: "daily_chat_model_id" as const,
      title: "日常对话",
      description: "回答速度优先，使用者可以在对话中切换",
      icon: MessageCircle,
    },
    {
      key: "document_model_id" as const,
      title: "文档整理与提取",
      description: "用于提取和整理文档中的关键信息",
      icon: FileText,
    },
    {
      key: "authoring_model_id" as const,
      title: "智能能力制作",
      description: "用于创建和优化智能能力与工作流程",
      icon: Workflow,
    },
  ];

  if (loading && !registry) {
    return (
      <PageSectionCard title="模型设置" description="正在加载模型服务和用途配置。" contentClassName="p-5">
        <div className="space-y-3">
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-24 w-full" />
        </div>
      </PageSectionCard>
    );
  }

  return (
    <div className="space-y-5">
      <Tabs value={activeTab} onValueChange={(value) => setActiveTab(value as WorkspaceTab)}>
        <div className="overflow-x-auto border-b border-faint">
          <TabsList className="h-auto min-w-max rounded-none bg-transparent p-0">
            {[
              ["usage", "用途设置"],
              ["services", "模型服务"],
              ["models", "可用模型"],
              ["advanced", "高级设置"],
            ].map(([value, label]) => (
              <TabsTrigger
                key={value}
                value={value}
                onClick={() => setActiveTab(value as WorkspaceTab)}
                className="rounded-none border-b-2 border-transparent px-5 py-3 text-sm data-[state=active]:border-primary data-[state=active]:bg-transparent data-[state=active]:text-primary data-[state=active]:shadow-none"
              >
                {label}
              </TabsTrigger>
            ))}
          </TabsList>
        </div>
      </Tabs>

      {registryMode !== "true" || registryForcedDisabled ? (
        <div className="flex gap-3 rounded-md border border-warning-border bg-warning-bg px-4 py-3 text-sm text-warning-fg">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" />
          <div>
            <div className="font-medium">模型设置已保存，但当前运行环境尚未完全启用模型路由</div>
            <div className="mt-1 text-xs">页面配置不会丢失；启用运行接管后，新任务会按这里的设置执行。</div>
          </div>
        </div>
      ) : null}

      {activeTab === "usage" ? (
        <section className="space-y-5">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
            <div>
              <div className="flex flex-wrap items-center gap-3">
                <h2 className="text-2xl font-semibold tracking-tight">用途设置</h2>
                <Badge variant={registryMode === "true" && !registryForcedDisabled && !usageDirty ? "success" : "secondary"} className="gap-1.5">
                  {registryMode === "true" && !registryForcedDisabled && !usageDirty ? <CheckCircle2 className="size-3.5" /> : <AlertTriangle className="size-3.5" />}
                  {usageDirty ? "有未保存修改" : registryMode === "true" && !registryForcedDisabled ? "配置已生效" : "配置待启用"}
                </Badge>
              </div>
              <p className="mt-2 text-sm text-muted-foreground">为不同工作选择合适的模型，系统会显示最近一次验证结果。</p>
            </div>
            <Button onClick={handleSaveUsage} disabled={savingUsage || usableModels.length === 0} className="min-w-28">
              {savingUsage ? <Loader2 className="size-4 animate-spin" /> : <Check className="size-4" />}
              保存设置
            </Button>
          </div>

          <div className="divide-y divide-border overflow-hidden rounded-lg border bg-surface">
            {usageRows.map((row) => {
              const Icon = row.icon;
              const model = visibleModels.find((item) => item.model_id === usageDraft[row.key]);
              const unavailableLabel = usageDraft[row.key] ? modelUnavailableReason(model, "chat") : "";
              const health = model && !unavailableLabel ? healthByModel.get(model.model_id) : undefined;
              const authoringCheck = model ? authoringChecks.get(model.model_id) : undefined;
              const authoringLabel = !authoringCheck ? "尚未检测" : authoringCheck.matches_current_config
                ? `上次制作检测：${authoringCheck.passed_cases}/${authoringCheck.total_cases} 题通过`
                : "历史检测，当前配置未确认";
              return (
                <div key={row.key} className="grid gap-5 p-5 lg:grid-cols-[minmax(260px,1.15fr)_minmax(250px,0.9fr)_minmax(190px,0.65fr)] lg:items-center">
                  <div className="flex items-start gap-4">
                    <div className="flex size-11 shrink-0 items-center justify-center rounded-full bg-primary/8 text-primary">
                      <Icon className="size-5" />
                    </div>
                    <div>
                      <h3 className="font-semibold">{row.title}</h3>
                      <p className="mt-1 text-sm text-muted-foreground">{row.description}</p>
                    </div>
                  </div>
                  <label className="space-y-1.5">
                    <span className="text-xs font-medium text-muted-foreground">模型</span>
                    <select
                      aria-label={`${row.title}模型`}
                      className={modelSelectClassName()}
                      value={usageDraft[row.key]}
                      onChange={(event) => setUsageDraft((current) => ({ ...current, [row.key]: event.target.value }))}
                    >
                      <option value="">请选择模型</option>
                      {unavailableLabel ? (
                        <option value={usageDraft[row.key]} disabled>{modelChoiceLabel(usageDraft[row.key], unavailableLabel)}</option>
                      ) : null}
                      {visibleModels.filter((item) => !modelUnavailableReason(item, "chat")).map((item) => (
                        <option key={item.model_id} value={item.model_id}>{displayNames.get(item.model_id)}</option>
                      ))}
                    </select>
                  </label>
                  <div className="space-y-1.5">
                    <span className="text-xs font-medium text-muted-foreground">状态</span>
                    <div>
                      <Badge
                        variant={unavailableLabel ? "secondary" : row.key === "authoring_model_id" ? "outline" : health ? (health.passed ? "success" : "destructive") : "outline"}
                        className="gap-1.5"
                      >
                        {!unavailableLabel && (row.key === "authoring_model_id" ? authoringCheck?.matches_current_config && authoringCheck.passed_cases === authoringCheck.total_cases : health?.passed) ? <CheckCircle2 className="size-3.5" /> : <AlertTriangle className="size-3.5" />}
                        {unavailableLabel || (row.key === "authoring_model_id"
                          ? authoringLabel
                          : health ? health.passed ? (row.key === "daily_chat_model_id" ? "可正常使用" : "最近验证通过") : "验证未通过" : "尚未验证")}
                      </Badge>
                    </div>
                    <div className="text-xs text-muted-foreground">{unavailableLabel ? "请重新选择可用模型" : row.key === "authoring_model_id" ? authoringCheck ? formatCheckedAt(authoringCheck.checked_at ?? undefined) : "检测结果仅供参考，不影响选择和使用" : health ? formatCheckedAt(health.created_at) : "可在“可用模型”中验证"}</div>
                  </div>
                </div>
              );
            })}
          </div>

          <div className="flex items-start gap-3 rounded-md border border-primary/20 bg-primary/5 px-4 py-3 text-sm text-muted-foreground">
            <CircleHelp className="mt-0.5 size-4 shrink-0 text-primary" />
            其他未单独设置的工作，将使用日常对话模型。
          </div>
        </section>
      ) : null}

      {activeTab === "services" ? (
        <section className="space-y-5">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
            <div>
              <h2 className="text-2xl font-semibold tracking-tight">模型服务</h2>
              <p className="mt-2 text-sm text-muted-foreground">连接提供模型的云服务或院内服务。</p>
            </div>
            <Button onClick={openNewService}><Plus className="size-4" />连接模型服务</Button>
          </div>

          <PageSectionCard title="已连接的服务" description="系统会在连接时自动验证地址并获取可用模型。" contentClassName="p-0">
            {!registry?.providers.length ? (
              <div className="px-5 py-12 text-center text-sm text-muted-foreground">尚未连接模型服务</div>
            ) : (
              <div className="divide-y divide-border">
                <div className="hidden grid-cols-[minmax(180px,1.2fr)_110px_100px_130px_100px] gap-4 px-5 py-3 text-xs font-medium text-muted-foreground md:grid">
                  <span>服务名称</span><span>状态</span><span>可用模型</span><span>上次检查</span><span className="text-right">操作</span>
                </div>
                {registry.providers.filter((provider) => provider.status !== "archived").map((provider) => {
                  const providerModels = usableModels.filter((model) => model.provider_id === provider.provider_id);
                  const latestHealth = (registry.model_health ?? [])
                    .filter((health) => health.provider_id === provider.provider_id)
                    .sort((a, b) => String(b.created_at || "").localeCompare(String(a.created_at || "")))[0];
                  const providerStatusLabel = provider.status !== "enabled" ? "未启用" : latestHealth ? (latestHealth.passed ? "正常" : "验证未通过") : "待验证";
                  return (
                    <div key={provider.provider_id} className="grid gap-3 px-5 py-4 md:grid-cols-[minmax(180px,1.2fr)_110px_100px_130px_100px] md:items-center md:gap-4">
                      <div>
                        <div className="font-medium">{friendlyProviderName(provider)}</div>
                        <div className="mt-1 truncate text-xs text-muted-foreground">{provider.api_base}</div>
                      </div>
                      <div><Badge variant={provider.status !== "enabled" ? "secondary" : latestHealth ? (latestHealth.passed ? "success" : "destructive") : "outline"}>{providerStatusLabel}</Badge></div>
                      <div className="text-sm">{providerModels.length} 个模型</div>
                      <div className="text-sm text-muted-foreground">{formatCheckedAt(latestHealth?.created_at)}</div>
                      <Button variant="ghost" size="sm" onClick={() => openProviderManager(provider)} className="justify-self-start text-primary md:justify-self-end">管理</Button>
                    </div>
                  );
                })}
              </div>
            )}
          </PageSectionCard>
        </section>
      ) : null}

      {activeTab === "models" ? (
        <section className="space-y-5">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
            <div>
              <h2 className="text-2xl font-semibold tracking-tight">可用模型</h2>
              <p className="mt-2 text-sm text-muted-foreground">系统已从模型服务中发现这些模型，并保存最近的验证结果。</p>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" onClick={() => void onRefresh()}><RefreshCw className="size-4" />刷新列表</Button>
              <Button variant="ghost" onClick={() => setManualModelOpen(true)}>未找到模型？手动添加</Button>
            </div>
          </div>

          <div className="grid gap-4 xl:grid-cols-[minmax(0,1.25fr)_minmax(330px,0.9fr)]">
            <PageSectionCard title={`${usableModels.length} 个可用模型`} description={`${visibleModels.length - usableModels.length > 0 ? `另有 ${visibleModels.length - usableModels.length} 个模型未启用。 ` : ""}选择模型后可在技术信息中查看配置名称。`} contentClassName="p-0">
              {visibleModels.length === 0 ? (
                <div className="px-5 py-12 text-center text-sm text-muted-foreground">连接模型服务后，模型会自动显示在这里。</div>
              ) : (
                <div className="divide-y divide-border overflow-hidden">
                  <div className="hidden grid-cols-[minmax(150px,1.15fr)_minmax(100px,0.75fr)_minmax(130px,0.9fr)_90px] gap-2 px-4 py-3 text-xs font-medium text-muted-foreground md:grid">
                    <span>模型</span><span>来自</span><span>适合的工作</span><span>验证状态</span>
                  </div>
                  {visibleModels.map((model) => {
                    const health = healthByModel.get(model.model_id);
                    const work = [
                      model.model_id === usageDraft.daily_chat_model_id ? "日常对话" : "",
                      model.model_id === usageDraft.document_model_id ? "文档整理" : "",
                      model.model_id === usageDraft.authoring_model_id ? "能力制作" : "",
                    ].filter(Boolean).join(" · ") || "尚未分配";
                    const selected = model.model_id === selectedModel?.model_id;
                    return (
                      <button
                        type="button"
                        key={model.model_id}
                        onClick={() => setSelectedModelId(model.model_id)}
                        className={`grid w-full gap-3 px-4 py-4 text-left transition md:grid-cols-[minmax(150px,1.15fr)_minmax(100px,0.75fr)_minmax(130px,0.9fr)_90px] md:items-center md:gap-2 ${selected ? "bg-primary/5 ring-1 ring-inset ring-primary/25" : "hover:bg-surface-subtle"}`}
                      >
                        <div className="flex min-w-0 items-center gap-3">
                          <span className={`size-3 shrink-0 rounded-full border-2 ${selected ? "border-primary bg-primary ring-2 ring-primary/15" : "border-muted-foreground/35"}`} />
                          <span className="min-w-0">
                            <span className="block font-medium">{displayNames.get(model.model_id)}</span>
                          </span>
                        </div>
                        <span className="truncate text-sm text-muted-foreground">{friendlyProviderName(providerById.get(model.provider_id))}</span>
                        <span className="text-sm text-muted-foreground">{work}</span>
                        <span><Badge variant={model.status !== "enabled" || !enabledProviders.has(model.provider_id) ? "secondary" : health ? (health.passed ? "success" : "destructive") : "outline"}>{model.status !== "enabled" ? "未启用" : !enabledProviders.has(model.provider_id) ? "服务已停用" : health ? (health.passed ? "已验证" : "验证未通过") : "尚未验证"}</Badge></span>
                      </button>
                    );
                  })}
                </div>
              )}
            </PageSectionCard>

            <PageSectionCard title={(selectedModel && displayNames.get(selectedModel.model_id)) || "模型详情"} description={selectedModel ? undefined : "选择左侧模型查看详情"} contentClassName="p-5">
              {selectedModel ? (
                <div className="space-y-5">
                  <div>
                    <div className="text-sm text-muted-foreground">来自：{friendlyProviderName(providerById.get(selectedModel.provider_id))}</div>
                    <Badge variant={selectedModel.status === "enabled" && enabledProviders.has(selectedModel.provider_id) ? (healthByModel.get(selectedModel.model_id)?.passed === false ? "destructive" : "success") : "secondary"} className="mt-3 gap-1.5">
                      {selectedModel.status === "enabled" && enabledProviders.has(selectedModel.provider_id) && healthByModel.get(selectedModel.model_id)?.passed !== false ? <CheckCircle2 className="size-3.5" /> : <AlertTriangle className="size-3.5" />}
                      {selectedModel.status !== "enabled" ? "当前未启用" : !enabledProviders.has(selectedModel.provider_id) ? "模型服务已停用" : healthByModel.get(selectedModel.model_id)?.passed === false ? "验证未通过" : "当前可用"}
                    </Badge>
                  </div>
                  <div className="border-t border-faint pt-4">
                    <h3 className="text-sm font-semibold">适合的工作</h3>
                    <div className="mt-3 flex flex-wrap gap-2">
                      {selectedModel.model_id === usageDraft.daily_chat_model_id ? <Badge variant="outline">日常对话</Badge> : null}
                      {selectedModel.model_id === usageDraft.document_model_id ? <Badge variant="outline">文档整理与提取</Badge> : null}
                      {selectedModel.model_id === usageDraft.authoring_model_id ? <Badge variant="outline">智能能力制作</Badge> : null}
                      {!([usageDraft.daily_chat_model_id, usageDraft.document_model_id, usageDraft.authoring_model_id].includes(selectedModel.model_id)) ? <span className="text-sm text-muted-foreground">尚未分配用途</span> : null}
                    </div>
                  </div>
                  <div className="border-t border-faint pt-4">
                    <h3 className="text-sm font-semibold">验证结果</h3>
                    <div className="mt-3 space-y-2 rounded-md border border-faint bg-surface-subtle p-3">
                      {(healthByModel.get(selectedModel.model_id)?.case_results ?? []).length ? (
                        (healthByModel.get(selectedModel.model_id)?.case_results ?? []).slice(0, 4).map((item, index) => (
                          <div key={`${item.name || item.case || "case"}-${index}`} className="flex items-center justify-between gap-3 text-sm">
                            <span>{item.name || item.case ? taskLabel(item.name || item.case || "") : `基础验证 ${index + 1}`}</span>
                            <span className={item.passed ? "text-success-fg" : "text-destructive"}>{item.passed ? "通过" : "未通过"}</span>
                          </div>
                        ))
                      ) : (
                        <div className="text-sm text-muted-foreground">尚未验证，点击下方按钮即可开始。</div>
                      )}
                    </div>
                    <p className="mt-2 text-xs text-muted-foreground">验证结果由系统生成，无需手动填写。</p>
                  </div>
                  <details className="group border-t border-faint pt-4">
                    <summary className="flex cursor-pointer list-none items-center justify-between text-sm font-semibold">
                      技术信息<ChevronDown className="size-4 transition group-open:rotate-180" />
                    </summary>
                    <div className="mt-3 space-y-1 break-all text-xs text-muted-foreground">
                      <div>模型 ID：{selectedModel.model_name}</div>
                      <div>内部标识：{selectedModel.model_alias}</div>
                      <div>能力：{selectedModel.capabilities.join("、")}</div>
                    </div>
                  </details>
                  <div className="grid gap-2 sm:grid-cols-2">
                    <Button variant="outline" onClick={() => void handleTestModel(selectedModel)} disabled={testingModelId === selectedModel.model_id || selectedModel.status !== "enabled" || !enabledProviders.has(selectedModel.provider_id)}>
                      {testingModelId === selectedModel.model_id ? <Loader2 className="size-4 animate-spin" /> : <Activity className="size-4" />}
                      重新验证
                    </Button>
                    <Button onClick={() => setActiveTab("usage")}><Sparkles className="size-4" />用于用途设置</Button>
                  </div>
                </div>
              ) : null}
            </PageSectionCard>
          </div>
        </section>
      ) : null}

      {activeTab === "advanced" ? (
        <section className="space-y-5">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
            <div>
              <div className="flex flex-wrap items-center gap-3">
                <h2 className="text-2xl font-semibold tracking-tight">高级设置</h2>
                <Badge variant="warning" className="gap-1.5"><LockKeyhole className="size-3.5" />仅平台管理员可见</Badge>
              </div>
              <p className="mt-2 text-sm text-muted-foreground">只在需要固定系统任务所用模型时修改，普通情况下无需设置。</p>
            </div>
            <Button onClick={handleSaveAdvanced} disabled={savingAdvanced || !registry?.task_routing.length}>
              {savingAdvanced ? <Loader2 className="size-4 animate-spin" /> : <Check className="size-4" />}
              保存高级设置
            </Button>
          </div>

          <div className="grid gap-4 xl:grid-cols-[minmax(0,1.45fr)_minmax(300px,0.65fr)]">
            <PageSectionCard title="系统任务设置" description="未单独设置的任务会使用日常对话模型。" contentClassName="p-0">
              {!registry?.task_routing.length ? (
                <div className="px-5 py-12 text-center text-sm text-muted-foreground">暂无需要单独设置的系统任务。</div>
              ) : (
                <div className="divide-y divide-border">
                  {registry.task_routing.map((route) => {
                    const chosenId = routeDrafts[route.task_name] || route.model_id;
                    const chosenModel = visibleModels.find((model) => model.model_id === chosenId);
                    const unavailableLabel = chosenId ? modelUnavailableReason(chosenModel, route.capability) : "";
                    const followsUsage = route.is_bootstrap && chosenId === route.model_id;
                    return (
                      <div key={route.task_name} className="grid gap-4 px-5 py-4 lg:grid-cols-[minmax(210px,1fr)_minmax(230px,0.9fr)_150px] lg:items-center">
                        <div>
                          <div className="font-medium">{taskLabel(route.task_name)}</div>
                          <div className="mt-1 truncate text-xs text-muted-foreground">{route.task_name}</div>
                        </div>
                        <label className="space-y-1">
                          <span className="sr-only">{taskLabel(route.task_name)}使用模型</span>
                          <select
                            aria-label={`${taskLabel(route.task_name)}使用模型`}
                            className={modelSelectClassName()}
                            value={chosenId}
                            onChange={(event) => setRouteDrafts((current) => ({ ...current, [route.task_name]: event.target.value }))}
                          >
                            {unavailableLabel ? (
                              <option value={chosenId} disabled>{modelChoiceLabel(chosenId, unavailableLabel)}</option>
                            ) : null}
                            {visibleModels.filter((model) => !modelUnavailableReason(model, route.capability)).map((model) => (
                              <option key={model.model_id} value={model.model_id}>{displayNames.get(model.model_id)}</option>
                            ))}
                          </select>
                        </label>
                        <Badge variant={followsUsage ? "secondary" : "success"} className="w-fit">{followsUsage ? "跟随用途设置" : "固定使用此模型"}</Badge>
                      </div>
                    );
                  })}
                  <div className="flex items-start gap-2 px-5 py-4 text-xs text-muted-foreground">
                    <CircleHelp className="mt-0.5 size-4 shrink-0" />只有已启用的模型可以选择；修改后只影响尚未开始的新任务。
                  </div>
                </div>
              )}
            </PageSectionCard>

            <PageSectionCard title="影响预览" description="检查当前任务会使用哪个模型。" contentClassName="p-5">
              <div className="space-y-4">
                <div>
                  <div className="text-xs text-muted-foreground">系统任务</div>
                  <div className="mt-2 flex items-center gap-3">
                    <div className="flex size-10 items-center justify-center rounded-full bg-primary/8 text-primary"><Route className="size-5" /></div>
                    <div>
                      <div className="font-medium">{taskLabel(previewRoute?.task_name || DOCUMENT_TASK)}</div>
                      <div className="text-xs text-muted-foreground">配置将在新任务开始时读取</div>
                    </div>
                  </div>
                </div>
                <div className="rounded-md border border-faint bg-surface-subtle p-4">
                  <div className="text-xs text-muted-foreground">{changedRoutes.length ? "保存后使用" : "当前使用"}</div>
                  <div className="mt-2 font-medium">{previewModelId ? modelChoiceLabel(previewModelId, previewUnavailable) : "尚未设置"}</div>
                </div>
                <Badge variant={previewReady ? "success" : "secondary"} className="gap-1.5">
                  {previewReady ? <CheckCircle2 className="size-3.5" /> : <AlertTriangle className="size-3.5" />}
                  {changedRoutes.length ? `${changedRoutes.length} 项待保存` : previewUnavailable ? "请重新选择模型" : previewReady ? "设置有效" : "设置待启用"}
                </Badge>
                <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs leading-5 text-warning-fg">
                  更换模型后，未开始的任务会使用新设置；正在运行的任务不受影响。
                </div>
                <details className="group rounded-md border border-faint px-3 py-3">
                  <summary className="flex cursor-pointer list-none items-center justify-between text-sm font-medium">技术详情<ChevronDown className="size-4 transition group-open:rotate-180" /></summary>
                  <div className="mt-3 space-y-3 text-xs text-muted-foreground">
                    <div>配置版本：{registry?.global_config_version ?? "—"}</div>
                    <div>路由状态：{registryMode === "true" ? "已启用" : registryMode === "shadow" ? "观察模式" : "未启用"}</div>
                    {modelInfo ? (
                      <label className="block space-y-1.5 border-t border-faint pt-3">
                        <span className="font-medium text-foreground">Qwen 兼容模型的深度思考</span>
                        <select
                          aria-label="Qwen 兼容模型的深度思考方式"
                          className={modelSelectClassName()}
                          disabled={savingThinking}
                          value={modelInfo.qwen36_thinking_mode ?? "provider_default"}
                          onChange={(event) => void handleThinkingModeChange(event.target.value as Qwen36ThinkingMode)}
                        >
                          <option value="provider_default">沿用模型服务默认</option>
                          <option value="enabled">始终开启</option>
                          <option value="disabled">始终关闭</option>
                        </select>
                        <span className="block">控制支持此功能的模型是否先深度思考，再生成回答。</span>
                      </label>
                    ) : null}
                  </div>
                </details>
              </div>
            </PageSectionCard>
          </div>
        </section>
      ) : null}

      <Sheet open={serviceSheetOpen} onOpenChange={setServiceSheetOpen}>
        <SheetContent className="overflow-y-auto sm:max-w-[540px]">
          <SheetHeader className="border-b border-faint px-6 py-5">
            <SheetTitle>{editingProvider ? "管理模型服务" : "连接模型服务"}</SheetTitle>
            <SheetDescription>{editingProvider ? "更新服务信息，访问密钥留空表示保持不变。" : "填写连接信息，系统会自动验证并获取模型。"}</SheetDescription>
          </SheetHeader>
          <div className="space-y-5 px-6 py-2">
            {!editingProvider ? (
              <div className="space-y-2">
                <div className="text-sm font-medium">服务来源</div>
                <div className="grid grid-cols-2 gap-2">
                  <button type="button" onClick={() => setServiceSource("cloud")} className={`rounded-md border px-3 py-3 text-sm ${serviceSource === "cloud" ? "border-primary bg-primary/5 text-primary" : "border-input"}`}>常用云服务</button>
                  <button type="button" onClick={() => setServiceSource("private")} className={`rounded-md border px-3 py-3 text-sm ${serviceSource === "private" ? "border-primary bg-primary/5 text-primary" : "border-input"}`}>院内或自建服务</button>
                </div>
              </div>
            ) : null}
            <label className="block space-y-1.5">
              <span className="text-sm font-medium">服务名称</span>
              <Input autoFocus aria-label="服务名称" value={serviceForm.display_name} onChange={(event) => setServiceForm((current) => ({ ...current, display_name: event.target.value }))} placeholder={serviceSource === "private" ? "院内模型服务" : "云模型服务"} />
              <span className="text-xs text-muted-foreground">可选，未填写时系统会自动命名</span>
            </label>
            <label className="block space-y-1.5">
              <span className="text-sm font-medium">服务地址</span>
              <Input aria-label="服务地址" value={serviceForm.api_base} onChange={(event) => setServiceForm((current) => ({ ...current, api_base: event.target.value }))} placeholder="https://api.example.com/v1" />
              <span className="text-xs text-muted-foreground">粘贴完整地址，不需要单独填写端口</span>
            </label>
            <label className="block space-y-1.5">
              <span className="text-sm font-medium">访问密钥（API Key）</span>
              <Input aria-label="访问密钥（API Key）" type="password" value={serviceForm.api_key} onChange={(event) => setServiceForm((current) => ({ ...current, api_key: event.target.value }))} placeholder={editingProvider ? "留空则保持原密钥" : "没有访问密钥时可以留空"} />
              <span className="text-xs text-muted-foreground">密钥会加密保存，不会再次显示</span>
            </label>
            <button type="button" onClick={() => setShowServiceDetails((value) => !value)} className="flex w-full items-center justify-between rounded-md border border-faint px-3 py-3 text-left text-sm font-medium">
              技术详情<ChevronDown className={`size-4 transition ${showServiceDetails ? "rotate-180" : ""}`} />
            </button>
            {showServiceDetails ? (
              <div className="rounded-md bg-surface-subtle px-3 py-3 text-xs leading-5 text-muted-foreground">
                当前支持兼容 OpenAI 接口规范的服务。新建连接时，系统会访问服务的模型列表接口并自动保存可用模型；无法自动获取时仍可手动添加。
              </div>
            ) : null}
            {editingProvider ? (
              <div className="flex items-center justify-between rounded-md border border-faint px-3 py-3">
                <div>
                  <div className="text-sm font-medium">服务状态</div>
                  <div className="mt-1 text-xs text-muted-foreground">{editingProvider.status === "enabled" ? "当前正常提供模型" : "当前未启用"}</div>
                </div>
                <Button variant="outline" size="sm" onClick={() => void handleProviderStatus(editingProvider)} disabled={savingService}>{editingProvider.status === "enabled" ? "停用服务" : "启用服务"}</Button>
              </div>
            ) : null}
          </div>
          <SheetFooter className="border-t border-faint px-6 py-5 sm:flex-row sm:justify-end">
            <Button variant="outline" onClick={() => setServiceSheetOpen(false)} disabled={savingService}>取消</Button>
            <Button onClick={handleSaveService} disabled={savingService}>
              {savingService ? <Loader2 className="size-4 animate-spin" /> : editingProvider ? <Settings2 className="size-4" /> : <Server className="size-4" />}
              {editingProvider ? "保存修改" : "连接并获取模型"}
            </Button>
          </SheetFooter>
        </SheetContent>
      </Sheet>

      <Sheet open={manualModelOpen} onOpenChange={setManualModelOpen}>
        <SheetContent className="sm:max-w-[480px]">
          <SheetHeader className="border-b border-faint px-6 py-5">
            <SheetTitle>手动添加模型</SheetTitle>
            <SheetDescription>只有服务未提供模型列表时才需要填写。</SheetDescription>
          </SheetHeader>
          <div className="space-y-5 px-6 py-2">
            <label className="block space-y-1.5">
              <span className="text-sm font-medium">模型服务</span>
              <select className={modelSelectClassName()} value={manualModelForm.provider_id} onChange={(event) => setManualModelForm((current) => ({ ...current, provider_id: event.target.value }))}>
                <option value="">请选择模型服务</option>
                {(registry?.providers ?? []).filter((provider) => provider.status === "enabled").map((provider) => <option key={provider.provider_id} value={provider.provider_id}>{friendlyProviderName(provider)}</option>)}
              </select>
            </label>
            <label className="block space-y-1.5">
              <span className="text-sm font-medium">模型 ID</span>
              <Input value={manualModelForm.model_name} onChange={(event) => setManualModelForm((current) => ({ ...current, model_name: event.target.value }))} placeholder="例如：qwen3.6-27b" />
              <span className="text-xs text-muted-foreground">请从模型服务提供方复制，大小写需保持一致</span>
            </label>
            <label className="block space-y-1.5">
              <span className="text-sm font-medium">显示名称</span>
              <Input value={manualModelForm.display_name} onChange={(event) => setManualModelForm((current) => ({ ...current, display_name: event.target.value }))} placeholder="可选，例如：高质量模型" />
            </label>
            <div className="flex gap-3 rounded-md bg-surface-subtle px-3 py-3 text-xs text-muted-foreground"><KeyRound className="mt-0.5 size-4 shrink-0" />地址、端口和访问密钥沿用所选模型服务，不需要重复填写。</div>
          </div>
          <SheetFooter className="border-t border-faint px-6 py-5 sm:flex-row sm:justify-end">
            <Button variant="outline" onClick={() => setManualModelOpen(false)}>取消</Button>
            <Button onClick={handleCreateManualModel} disabled={savingManualModel}>{savingManualModel ? <Loader2 className="size-4 animate-spin" /> : <Plus className="size-4" />}添加模型</Button>
          </SheetFooter>
        </SheetContent>
      </Sheet>
    </div>
  );
}
