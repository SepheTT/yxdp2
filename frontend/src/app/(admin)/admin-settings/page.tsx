"use client";

import { useEffect, useState, useCallback } from "react";
import {
  ApiRequestError,
  type LlmModelInfo,
  type Qwen36ThinkingMode,
  type LlmRegistryInfo,
  type LlmProviderRow,
  type LlmRegistryModelRow,
  type LlmProviderHealthResult,
  type KbUploadApprovalMode,
  type PdfParseEngineInfo,
  type PdfParseEngineHealthReport,
  type KnowledgeOcrPolicy,
  type LibraryMineruReadiness,
  type WebSearchSettings,
  type WebSearchTestResult,
  getLlmModelInfo,
  updateLlmModel,
  updateQwen36ThinkingMode,
  getWebSearchSettings,
  updateWebSearchSettings,
  testWebSearchSettings,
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
  getPdfParseEngine,
  updatePdfParseEngine,
  checkPdfParseEngineHealth,
  getKnowledgeOcrPolicy,
  updateKnowledgeOcrPolicy,
  getLibraryMineruReadiness,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { getStatusLabel } from "@/lib/i18n/status-map";
import { Activity, Archive, BrainCircuit, Check, Database, FileSearch, FileText, Globe2, KeyRound, Loader2, Power, PowerOff, Route, Search, ShieldCheck, SlidersHorizontal } from "lucide-react";
import { toast } from "sonner";
import { RunProcessRetentionPanel } from "./RunProcessRetentionPanel";
import { RerankerSettingsPanel } from "./RerankerSettingsPanel";
import { ModelConfigurationWorkspace } from "./ModelConfigurationWorkspace";

const PDF_STRATEGY_LABELS: Record<string, string> = {
  fast: "快速解析",
  vlm_ocr: "选择性 OCR",
  force_vlm_ocr: "强制全页 OCR",
};

const QWEN36_THINKING_LABELS: Record<Qwen36ThinkingMode, string> = {
  provider_default: "沿用上游默认",
  enabled: "开启",
  disabled: "关闭",
};

const QWEN36_THINKING_MODES: Qwen36ThinkingMode[] = ["provider_default", "enabled", "disabled"];

const QWEN36_THINKING_SOURCE_LABELS: Record<string, string> = {
  system_settings: "系统设置",
  env: "部署配置",
  legacy_env: "旧部署配置",
  default: "默认",
};

const HEALTH_BLOCKER_LABELS: Record<string, string> = {
  default_engine_not_force_vlm_ocr: "默认引擎不是强制全页 OCR",
  router_disabled: "PDF 解析路由未启用",
  vlm_ocr_disabled: "部署 OCR 服务未启用",
  internal_token_missing: "内部 OCR token 未配置",
  api_base_missing: "部署 OCR 服务地址未配置",
  adapter_not_ready: "部署 OCR 服务未就绪",
  live_probe_failed: "实时探测失败",
};

const LIBRARY_MINERU_BLOCKER_LABELS: Record<string, string> = {
  router_disabled: "PDF 解析路由未启用",
  provider_not_mineru: "当前 OCR 服务不是 MinerU",
  adapter_unreachable: "MinerU 服务不可连接",
  adapter_not_ready: "MinerU 服务未就绪",
  ocr_policy_not_local_trusted: "尚未确认院内 MinerU 的资料库处理授权",
  unified_ingest_mode_not_active: "统一文档入库尚未启用",
};

const WEB_SEARCH_STATUS_LABELS: Record<WebSearchSettings["status"], string> = {
  not_configured: "未配置",
  disabled: "已配置未启用",
  env_disabled: "系统总开关未打开",
  ready: "可用",
};

const KEY_MODE_LABELS: Record<string, string> = {
  encrypted: "密钥已加密保存",
  temporary_mock: "临时密钥",
  env: "部署密钥",
  none: "未配置密钥",
};

export default function AdminSettingsPage() {
  const [modelInfo, setModelInfo] = useState<LlmModelInfo | null>(null);
  const [registry, setRegistry] = useState<LlmRegistryInfo | null>(null);
  const [pdfEngineInfo, setPdfEngineInfo] = useState<PdfParseEngineInfo | null>(null);
  const [pdfEngineHealth, setPdfEngineHealth] = useState<PdfParseEngineHealthReport | null>(null);
  const [knowledgeOcrPolicy, setKnowledgeOcrPolicy] = useState<KnowledgeOcrPolicy | null>(null);
  const [libraryMineruReadiness, setLibraryMineruReadiness] = useState<LibraryMineruReadiness | null>(null);
  const [webSearchSettings, setWebSearchSettings] = useState<WebSearchSettings | null>(null);
  const [webSearchTest, setWebSearchTest] = useState<WebSearchTestResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [savingThinking, setSavingThinking] = useState(false);
  const [savingPdfEngine, setSavingPdfEngine] = useState(false);
  const [savingWebSearch, setSavingWebSearch] = useState(false);
  const [checkingPdfEngine, setCheckingPdfEngine] = useState(false);
  const [savingLibraryOcrPolicy, setSavingLibraryOcrPolicy] = useState(false);
  const [testingWebSearch, setTestingWebSearch] = useState(false);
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
    capability: "chat" as "chat" | "reasoning" | "vision",
  });
  const [webSearchForm, setWebSearchForm] = useState({
    enabled: false,
    api_key: "",
    max_results_default: "5",
    test_query: "PPI 药物不良反应 最新研究",
  });

  // KB upload approval mode
  const [kbApprovalMode, setKbApprovalMode] = useState<KbUploadApprovalMode>("disabled");
  const [savingKbMode, setSavingKbMode] = useState(false);
  const [activeSettingsTab, setActiveSettingsTab] = useState("models");
  const configuredRegistryMode = modelInfo?.model_registry_enabled ?? registry?.model_registry_enabled ?? "false";
  const modelRegistryMode = modelInfo?.effective_model_registry_mode ?? registry?.effective_model_registry_mode ?? configuredRegistryMode;
  const registryForcedDisabled = Boolean(modelInfo?.registry_forced_disabled ?? registry?.registry_forced_disabled);
  const enabledProviderCount = registry?.providers.filter((provider) => provider.status === "enabled").length ?? 0;
  const enabledProviderIds = new Set(registry?.providers.filter((provider) => provider.status === "enabled").map((provider) => provider.provider_id) ?? []);
  const enabledModelCount = registry?.models.filter((model) => model.status === "enabled" && enabledProviderIds.has(model.provider_id)).length ?? 0;
  const routingStatusLabel = modelRegistryMode === "true" ? "已接管" : modelRegistryMode === "shadow" ? "观察中" : "未接管";
  const internetStatusLabel = webSearchSettings ? WEB_SEARCH_STATUS_LABELS[webSearchSettings.status] : "加载中";
  const pdfStatusLabel = pdfEngineInfo
    ? PDF_STRATEGY_LABELS[pdfEngineInfo.default_engine] || pdfEngineInfo.default_engine
    : "加载中";
  const kbApprovalLabel =
    kbApprovalMode === "disabled"
      ? "关闭审批"
      : kbApprovalMode === "personal_direct"
        ? "仅允许个人"
        : kbApprovalMode === "admin_review"
          ? "管理员审批"
          : "部门主管审批";

  const loadModelInfo = useCallback(async () => {
    try {
      const [info, registryInfo, pdfInfo, webInfo, policy, mineruReadiness] = await Promise.all([
        getLlmModelInfo(),
        getLlmRegistry().catch(() => null),
        getPdfParseEngine().catch(() => null),
        getWebSearchSettings().catch(() => null),
        getKnowledgeOcrPolicy().catch(() => null),
        getLibraryMineruReadiness().catch(() => null),
      ]);
      setModelInfo(info);
      setRegistry(registryInfo);
      setPdfEngineInfo(pdfInfo);
      setWebSearchSettings(webInfo);
      setKnowledgeOcrPolicy(policy);
      setLibraryMineruReadiness(mineruReadiness);
      if (webInfo) {
        setWebSearchForm((prev) => ({
          ...prev,
          enabled: webInfo.enabled,
          max_results_default: String(webInfo.max_results_default || 5),
        }));
      }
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

  const handlePdfEngineChange = useCallback(async (engine: string) => {
    if (!pdfEngineInfo || engine === pdfEngineInfo.default_engine) return;
    const providerLabel = pdfEngineInfo.ocr_provider_label || "当前 OCR 服务";
    if (engine === "force_vlm_ocr") {
      const confirmed = confirm(
        `切换到强制全页 OCR\n\n系统会把 PDF 每一页发送给 ${providerLabel}，不再因为文本层存在而跳过 OCR；如果 OCR 未配置或页面失败，解析会失败闭环。\n\n此设置影响新建病例分析任务与沙箱运行；资料库 PDF 固定使用 MinerU 精确解析（表格优先），不受此设置影响。\n\n确认切换？`
      );
      if (!confirmed) return;
    } else if (engine === "vlm_ocr") {
      const confirmed = confirm(
        `切换到选择性 OCR\n\n系统会先读取 PDF 文本层，仅将低文本页发送给 ${providerLabel}。此设置影响新建病例分析任务与沙箱运行；资料库 PDF 固定使用 MinerU 精确解析（表格优先），不受此设置影响。\n\n确认切换？`
      );
      if (!confirmed) return;
    }
    setSavingPdfEngine(true);
    setPdfEngineHealth(null);
    try {
      const info = await updatePdfParseEngine(engine);
      setPdfEngineInfo(info);
      toast.success(`默认解析引擎已切换为 ${PDF_STRATEGY_LABELS[info.default_engine] || info.default_engine}`);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "切换 PDF 解析引擎失败");
    } finally {
      setSavingPdfEngine(false);
    }
  }, [pdfEngineInfo]);

  const handlePdfEngineHealthCheck = useCallback(async () => {
    setCheckingPdfEngine(true);
    try {
      const report = await checkPdfParseEngineHealth(true);
      setPdfEngineHealth(report);
      if (report.decision.ready_for_force_vlm_ocr) {
        toast.success("OCR 实时测试通过");
      } else {
        const firstReason = report.decision.blocking_reasons[0];
        toast.error(firstReason ? (HEALTH_BLOCKER_LABELS[firstReason] || firstReason) : "部署 OCR 服务尚未就绪");
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "OCR 探测失败");
    } finally {
      setCheckingPdfEngine(false);
    }
  }, []);

  const handleTrustLocalMineru = useCallback(async () => {
    const confirmed = confirm(
      "确认院内 MinerU 可处理资料库文档？\n\n这会保存资料库 OCR 授权为“院内受信任”，但不会启用统一入库模式，也不会重跑任何历史文档。"
    );
    if (!confirmed) return;
    setSavingLibraryOcrPolicy(true);
    try {
      const policy = await updateKnowledgeOcrPolicy("local_trusted");
      // The settings write commits before its response; fetching after it
      // gives the operator the actual activation state, including any
      // deployment-level blocker that this UI is not allowed to change.
      const readiness = await getLibraryMineruReadiness();
      setKnowledgeOcrPolicy(policy);
      setLibraryMineruReadiness(readiness);
      toast.success("已保存院内 MinerU 的资料库处理授权");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "保存资料库 OCR 授权失败");
    } finally {
      setSavingLibraryOcrPolicy(false);
    }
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

  const handleQwen36ThinkingChange = useCallback(
    async (mode: Qwen36ThinkingMode) => {
      if (!modelInfo || mode === (modelInfo.qwen36_thinking_mode ?? "provider_default")) return;
      setSavingThinking(true);
      try {
        const info = await updateQwen36ThinkingMode(mode);
        setModelInfo(info);
        toast.success(`Qwen 兼容模型思考模式已切换为 ${QWEN36_THINKING_LABELS[info.qwen36_thinking_mode ?? mode]}`);
      } catch (error) {
        toast.error(error instanceof Error ? error.message : "保存 Qwen 兼容模型思考模式失败");
      } finally {
        setSavingThinking(false);
      }
    },
    [modelInfo]
  );

  const handleSaveWebSearch = useCallback(async () => {
    const apiKey = webSearchForm.api_key.trim();
    if (webSearchForm.enabled && !apiKey && !webSearchSettings?.configured) {
      toast.error("启用前需要填写 Tavily 访问密钥");
      return;
    }
    setSavingWebSearch(true);
    try {
      const result = await updateWebSearchSettings({
        enabled: webSearchForm.enabled,
        api_key: apiKey || undefined,
        max_results_default: Number(webSearchForm.max_results_default) || 5,
      });
      setWebSearchSettings(result);
      setWebSearchForm((prev) => ({
        ...prev,
        api_key: "",
        enabled: result.enabled,
        max_results_default: String(result.max_results_default || 5),
      }));
      setWebSearchTest(null);
      if (result.temporary_key_data_volatile) {
        toast.warning("当前为临时密钥模式，本次保存的检索密钥重启后可能失效");
      }
      toast.success("互联网检索配置已保存");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "保存互联网检索配置失败");
    } finally {
      setSavingWebSearch(false);
    }
  }, [webSearchForm, webSearchSettings?.configured]);

  const handleTestWebSearch = useCallback(async () => {
    const query = webSearchForm.test_query.trim() || "PPI 药物不良反应";
    setTestingWebSearch(true);
    try {
      const result = await testWebSearchSettings(query, Number(webSearchForm.max_results_default) || 5);
      setWebSearchTest(result);
      if (result.ok) {
        toast.success(`检索成功，找到 ${result.result_count ?? result.results?.length ?? 0} 条公开资料`);
      } else {
        toast.error(result.error === "web_search_disabled" ? "互联网检索尚未启用" : "互联网检索暂时不可用");
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "测试互联网检索失败");
    } finally {
      setTestingWebSearch(false);
    }
  }, [webSearchForm.max_results_default, webSearchForm.test_query]);

  const showWarnings = useCallback((warnings?: string[]) => {
    if (warnings?.includes("temporary-key-data-volatile-after-restart")) {
      toast.warning("临时密钥模式：本次新增或修改的模型服务商密钥重启后失效");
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
      toast.error("请填写服务商标识、接口地址和访问密钥");
      return;
    }
    setSaving(true);
    try {
      const result = await createLlmProvider(providerForm, registry?.global_config_version);
      showWarnings(result.warnings);
      await reloadRegistry();
      setProviderForm({ provider_name: "", display_name: "", api_base: "", api_key: "" });
      toast.success("模型服务商已创建");
    } catch (error) {
      await handleRegistryError(error, "创建模型服务商失败");
    } finally {
      setSaving(false);
    }
  }, [providerForm, registry?.global_config_version, reloadRegistry, showWarnings, handleRegistryError]);

  const handleCreateModel = useCallback(async () => {
    if (!modelForm.provider_id || !modelForm.model_alias || !modelForm.model_name) {
      toast.error("请选择模型服务商，并填写模型别名和模型名称");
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
        toast.success("模型服务商连接测试通过");
      } else {
        toast.error("模型服务商连接测试未通过");
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "模型服务商连接测试失败");
    } finally {
      setTestingProviderId(null);
    }
  }, []);

  const handleUpsertRoute = useCallback(async () => {
    if (!routeForm.task_name || !routeForm.model_id) {
      toast.error("请选择任务和模型");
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
      toast.error("请先选择兜底默认模型");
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
      toast.success(action === "enable" ? "模型服务商已启用" : action === "disable" ? "模型服务商已禁用" : "模型服务商已归档");
    } catch (error) {
      await handleRegistryError(error, "模型服务商操作失败");
    } finally {
      setSaving(false);
    }
  }, [fallbackModelId, registry?.global_config_version, reloadRegistry, showWarnings, handleRegistryError]);

  const handleModelAction = useCallback(async (
    model: LlmRegistryModelRow,
    action: "enable" | "disable" | "archive"
  ) => {
    if (action !== "enable" && model.is_default_chat && !fallbackModelId) {
      toast.error("请先选择兜底默认模型");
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
        <div className="space-y-5">
          <section className="rounded-md border bg-surface px-5 py-4 border-faint">
            <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
              <div className="min-w-0">
                <h2 className="text-base font-semibold">配置中心</h2>
                <p className="mt-1 text-sm leading-6 text-muted-foreground">
                  集中管理模型、互联网检索、文档解析和知识库审批。常用状态在这里先看清楚，具体设置再进入对应标签。
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                <Badge variant={modelRegistryMode === "true" ? "success" : modelRegistryMode === "shadow" ? "warning" : "secondary"}>
                  模型路由 {routingStatusLabel}
                </Badge>
                <Badge variant={webSearchSettings?.status === "ready" ? "success" : webSearchSettings?.status === "env_disabled" ? "warning" : "secondary"}>
                  互联网 {internetStatusLabel}
                </Badge>
                <Badge variant={pdfEngineInfo?.ocr_adapter_ready ? "success" : "secondary"}>
                  文档解析 {pdfStatusLabel}
                </Badge>
              </div>
            </div>
            <div className="mt-4 grid gap-3 md:grid-cols-2 xl:grid-cols-4">
              <div className="rounded-md border bg-surface-subtle px-4 py-3 border-faint">
                <div className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
                  <BrainCircuit className="size-4" />
                  模型服务
                </div>
                <div className="mt-2 text-sm font-semibold">
                  {loading ? "加载中" : `${enabledModelCount} 个可用模型`}
                </div>
                <div className="mt-1 text-xs text-muted-foreground">
                  {loading ? "正在读取配置" : `${enabledProviderCount} 个服务商已启用`}
                </div>
              </div>
              <div className="rounded-md border bg-surface-subtle px-4 py-3 border-faint">
                <div className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
                  <Globe2 className="size-4" />
                  互联网检索
                </div>
                <div className="mt-2 text-sm font-semibold">{internetStatusLabel}</div>
                <div className="mt-1 text-xs text-muted-foreground">
                  每个能力仍需单独获准访问互联网
                </div>
              </div>
              <div className="rounded-md border bg-surface-subtle px-4 py-3 border-faint">
                <div className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
                  <FileText className="size-4" />
                  文档解析
                </div>
                <div className="mt-2 text-sm font-semibold">{pdfStatusLabel}</div>
                <div className="mt-1 text-xs text-muted-foreground">
                  {pdfEngineInfo?.ocr_adapter_ready ? "部署 OCR 服务可用" : "部署 OCR 服务未就绪"}
                </div>
              </div>
              <div className="rounded-md border bg-surface-subtle px-4 py-3 border-faint">
                <div className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
                  <Database className="size-4" />
                  知识库上传
                </div>
                <div className="mt-2 text-sm font-semibold">{kbApprovalLabel}</div>
                <div className="mt-1 text-xs text-muted-foreground">
                  控制非管理员上传是否需要审批
                </div>
              </div>
            </div>
          </section>

          <Tabs value={activeSettingsTab} onValueChange={setActiveSettingsTab} className="space-y-4">
            <div className="-mx-4 overflow-x-auto px-4 pb-1 sm:mx-0 sm:px-0">
              <TabsList className="min-w-max pr-4 sm:pr-0">
                <TabsTrigger value="models">
                  <BrainCircuit className="mr-2 size-4" />
                  模型设置
                </TabsTrigger>
                <TabsTrigger value="reranker">检索重排</TabsTrigger>
                <TabsTrigger value="retention">运行过程保留</TabsTrigger>
                <TabsTrigger value="internet">
                  <Globe2 className="mr-2 size-4" />
                  互联网
                </TabsTrigger>
                <TabsTrigger value="documents">
                  <FileText className="mr-2 size-4" />
                  文档解析
                </TabsTrigger>
                <TabsTrigger value="knowledge">
                  <Database className="mr-2 size-4" />
                  知识库审批
                </TabsTrigger>
              </TabsList>
            </div>
          </Tabs>

          <div className="space-y-4">
            {activeSettingsTab === "reranker" ? <RerankerSettingsPanel /> : null}
            {activeSettingsTab === "retention" ? <RunProcessRetentionPanel /> : null}
            {activeSettingsTab === "models" ? (
              <ModelConfigurationWorkspace
                registry={registry}
                modelInfo={modelInfo}
                loading={loading}
                registryMode={modelRegistryMode}
                registryForcedDisabled={registryForcedDisabled}
                onRefresh={reloadRegistry}
              />
            ) : null}

            {activeSettingsTab === "legacy-models" ? (
              <>
        <PageSectionCard
          title="全局运行模型"
          description="选择系统运行时默认使用的大语言模型；模型服务接管后会同步系统任务路由。"
          contentClassName="p-5"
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
              未配置可用模型。请先在模型服务中新增模型，或在部署配置中提供候选模型。
            </p>
          ) : (
            <div className="space-y-3">
              <div
                className={`rounded-md border px-3 py-2 text-xs ${
                  modelRegistryMode === "true"
                    ? "border-success-border bg-success-bg text-success-fg"
                    : "border-warning-border bg-warning-bg text-warning-fg"
                }`}
              >
                {modelRegistryMode === "true"
                  ? `运行路由已接管，当前真实运行模型：${modelInfo.current_model}`
                  : `运行路由未接管，当前真实运行仍按旧配置执行：${modelInfo.env_default}`}
              </div>
              <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
                {modelInfo.available_models.map((model) => {
                  const isSelected = model === modelInfo.current_model;
                  const isRuntimeActive = model === (modelRegistryMode === "true" ? modelInfo.current_model : modelInfo.env_default);
                  return (
                    <button
                      key={model}
                      type="button"
                      disabled={saving}
                      onClick={() => handleSelectModel(model)}
                      className={`min-h-[76px] rounded-md border px-4 py-3 text-left transition-colors ${
                        isRuntimeActive
                          ? "border-[rgba(14,165,183,0.28)] bg-[rgba(14,165,183,0.06)]"
                          : "border-border bg-surface hover:border-loud hover:bg-surface-subtle"
                      }`}
                    >
                      <div className="flex h-full items-start justify-between gap-3">
                        <div className="flex min-w-0 items-start gap-3">
                          <BrainCircuit
                            className={`mt-0.5 size-5 shrink-0 ${isRuntimeActive ? "text-primary" : "text-muted-foreground"}`}
                          />
                          <div className="min-w-0">
                            <div className="truncate text-sm font-medium">{model}</div>
                            <div className="mt-1 text-xs text-muted-foreground">
                              {isRuntimeActive
                                ? "真实运行"
                                : isSelected
                                  ? "模型服务已选"
                                  : model === modelInfo.env_default
                                    ? "部署默认"
                                    : "可选运行模型"}
                            </div>
                          </div>
                        </div>
                        {isRuntimeActive ? (
                          <div className="flex shrink-0 items-center gap-1.5 text-xs font-medium text-primary">
                            <Check className="size-4" />
                            当前
                          </div>
                        ) : isSelected ? (
                          <Badge variant="outline">已选</Badge>
                        ) : null}
                      </div>
                    </button>
                  );
                })}
              </div>

              <div className="rounded-md border border-border bg-surface px-4 py-3">
                <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
                  <div className="min-w-0">
                    <div className="text-sm font-medium">Qwen 兼容模型思考模式</div>
                    <div className="mt-1 text-xs text-muted-foreground">
                      控制支持此功能的模型是否先深度思考，再生成回答
                    </div>
                  </div>
                  <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                    <Badge variant="outline">
                      {QWEN36_THINKING_SOURCE_LABELS[modelInfo.qwen36_thinking_source ?? "default"] ?? "默认"}
                    </Badge>
                    <select
                      value={modelInfo.qwen36_thinking_mode ?? "provider_default"}
                      onChange={(event) => void handleQwen36ThinkingChange(event.target.value as Qwen36ThinkingMode)}
                      disabled={savingThinking}
                      className="h-9 min-w-40 rounded-sm border border-input bg-surface-raised px-3 text-sm shadow-sm outline-none transition-colors focus:border-ring focus:ring-2 focus:ring-[rgba(24,183,200,0.25)] disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      {(modelInfo.qwen36_thinking_allowed_modes ?? QWEN36_THINKING_MODES).map((mode) => (
                        <option key={mode} value={mode}>
                          {QWEN36_THINKING_LABELS[mode]}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
              </div>

              <p className="border-t pt-3 text-xs text-muted-foreground border-faint">
                切换后同进程生效，跨进程最多 30 秒生效。模型服务接管时，全局选择会覆盖系统任务路由；历史会话的单独模型选择不作为接管模式下的优先承诺。
              </p>
            </div>
          )}
        </PageSectionCard>
              </>
            ) : null}

            {activeSettingsTab === "internet" ? (
        <PageSectionCard
          title="互联网检索"
          description="配置 AI 助手和已授权能力搜索公开网页的能力；每个能力仍需要单独开启互联网访问。"
          contentClassName="p-5"
        >
          {loading ? (
            <div className="space-y-3">
              <Skeleton className="h-14 w-full" />
              <Skeleton className="h-24 w-full" />
            </div>
          ) : !webSearchSettings ? (
            <p className="text-sm text-muted-foreground">无法加载互联网检索配置</p>
          ) : (
            <div className="space-y-5">
              <div className="flex flex-wrap items-center gap-2">
                <Badge
                  variant={
                    webSearchSettings.status === "ready"
                      ? "success"
                      : webSearchSettings.status === "env_disabled"
                        ? "warning"
                        : "secondary"
                  }
                >
                  {WEB_SEARCH_STATUS_LABELS[webSearchSettings.status]}
                </Badge>
                <Badge variant="outline">{webSearchSettings.provider_label || "Tavily"}</Badge>
                {webSearchSettings.configured ? (
                  <Badge variant="success">密钥已保存</Badge>
                ) : (
                  <Badge variant="secondary">未保存密钥</Badge>
                )}
              </div>

              {webSearchSettings.status === "env_disabled" ? (
                <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs leading-5 text-warning-fg">
                  Tavily 已启用，但部署级互联网工具总开关尚未打开。保存配置不会绕过该总开关。
                </div>
              ) : (
                <div className="rounded-md bg-surface-subtle px-3 py-2 text-xs leading-5 text-muted-foreground">
                  搜索结果只是公开资料线索，不会自动成为医疗证据；需要读取网页内容时仍会经过安全检查。
                </div>
              )}

              <div className="grid gap-4 lg:grid-cols-[minmax(180px,0.8fr)_minmax(260px,1.2fr)_minmax(160px,0.7fr)]">
                <label className="space-y-1.5">
                  <span className="text-xs font-medium text-muted-foreground">检索服务</span>
                  <Input value="Tavily" disabled />
                </label>
                <label className="space-y-1.5">
                  <span className="text-xs font-medium text-muted-foreground">访问密钥</span>
                  <Input
                    type="password"
                    placeholder={webSearchSettings.configured ? "留空表示继续使用已保存密钥" : "粘贴 Tavily 访问密钥"}
                    value={webSearchForm.api_key}
                    onChange={(event) => setWebSearchForm((prev) => ({ ...prev, api_key: event.target.value }))}
                  />
                </label>
                <label className="space-y-1.5">
                  <span className="text-xs font-medium text-muted-foreground">默认返回条数</span>
                  <select
                    value={webSearchForm.max_results_default}
                    onChange={(event) => setWebSearchForm((prev) => ({ ...prev, max_results_default: event.target.value }))}
                    className="h-10 w-full rounded-sm border border-input bg-surface-raised px-3 text-sm shadow-sm outline-none transition-colors focus:border-ring focus:ring-2 focus:ring-[rgba(24,183,200,0.25)]"
                  >
                    {[3, 5, 8, 10].map((count) => (
                      <option key={count} value={String(count)}>
                        {count} 条
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <div className="flex flex-col gap-3 border-t pt-4 lg:flex-row lg:items-center lg:justify-between border-faint">
                <label className="flex items-start gap-3 text-sm">
                  <input
                    type="checkbox"
                    checked={webSearchForm.enabled}
                    onChange={(event) => setWebSearchForm((prev) => ({ ...prev, enabled: event.target.checked }))}
                    className="mt-1 size-4 rounded border-input text-primary focus:ring-primary"
                  />
                  <span>
                    <span className="font-medium">启用互联网检索</span>
                    <span className="mt-1 block text-xs leading-5 text-muted-foreground">
                      只有已获准访问互联网的能力才能使用；普通聊天不会因此获得无限制网络访问。
                    </span>
                  </span>
                </label>
                <Button type="button" onClick={() => void handleSaveWebSearch()} disabled={savingWebSearch}>
                  {savingWebSearch ? <Loader2 className="size-4 animate-spin" /> : <Globe2 className="size-4" />}
                  保存检索配置
                </Button>
              </div>

              <div className="grid gap-3 border-t border-faint pt-4 lg:grid-cols-[minmax(0,1fr)_auto]">
                <label className="space-y-1.5">
                  <span className="text-xs font-medium text-muted-foreground">测试查询</span>
                  <Input
                    value={webSearchForm.test_query}
                    onChange={(event) => setWebSearchForm((prev) => ({ ...prev, test_query: event.target.value }))}
                    placeholder="例如：PPI 药物不良反应 最新研究"
                  />
                </label>
                <div className="flex items-end">
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => void handleTestWebSearch()}
                    disabled={testingWebSearch || savingWebSearch}
                    className="w-full lg:w-auto"
                  >
                    {testingWebSearch ? <Loader2 className="size-4 animate-spin" /> : <Search className="size-4" />}
                    测试检索
                  </Button>
                </div>
              </div>

              {webSearchTest ? (
                <div className="rounded-md border bg-surface px-4 py-3 text-sm border-faint">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant={webSearchTest.ok ? "success" : "warning"}>
                      {webSearchTest.ok ? "测试通过" : "测试未通过"}
                    </Badge>
                    {webSearchTest.ok ? (
                      <span className="text-muted-foreground">
                        找到 {webSearchTest.result_count ?? webSearchTest.results?.length ?? 0} 条公开资料
                      </span>
                    ) : (
                      <span className="text-muted-foreground">
                        {webSearchTest.error === "web_search_not_configured"
                          ? "请先保存 Tavily 访问密钥"
                          : webSearchTest.error === "web_search_disabled"
                            ? "请先启用互联网检索"
                            : webSearchTest.error === "web_search_auth_failed"
                              ? "密钥校验失败"
                              : "检索暂时不可用"}
                      </span>
                    )}
                  </div>
                  {webSearchTest.results?.length ? (
                    <div className="mt-3 space-y-2">
                      {webSearchTest.results.slice(0, 3).map((item, index) => (
                        <div key={`${item.url}-${index}`} className="min-w-0">
                          <div className="truncate text-sm font-medium">{item.title}</div>
                          <div className="truncate text-xs text-muted-foreground">{item.url}</div>
                        </div>
                      ))}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>
          )}
        </PageSectionCard>
            ) : null}

            {activeSettingsTab === "documents" ? (
        <PageSectionCard
          title="PDF 解析引擎（病例分析 / 沙箱）"
          description="配置新建病例分析任务与沙箱运行的默认 PDF 解析策略；不影响资料库文档——资料库 PDF 固定使用 MinerU 精确解析（表格优先）。真实 OCR 服务来自部署配置。"
        >
          {loading ? (
            <div className="space-y-3 p-5">
              <Skeleton className="h-14 w-full" />
              <Skeleton className="h-20 w-full" />
            </div>
          ) : !pdfEngineInfo ? (
            <p className="px-5 py-4 text-sm text-muted-foreground">无法加载 PDF 解析配置</p>
          ) : (
            <div className="space-y-5 px-5 py-4">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={pdfEngineInfo.ocr_adapter_ready ? "success" : "secondary"}>
                  {pdfEngineInfo.ocr_provider_label || "未知 OCR 服务"}
                </Badge>
                <Badge variant={pdfEngineInfo.ocr_adapter_ready ? "success" : "warning"}>
                  {pdfEngineInfo.ocr_adapter_ready ? "服务可用" : "服务未就绪"}
                </Badge>
                <Badge variant={pdfEngineInfo.vlm_ocr_enabled ? "success" : "secondary"}>
                  OCR {pdfEngineInfo.vlm_ocr_enabled ? "已启用" : "未启用"}
                </Badge>
                <Badge variant="outline">默认 {PDF_STRATEGY_LABELS[pdfEngineInfo.default_engine] || pdfEngineInfo.default_engine}</Badge>
              </div>

              <div className="grid gap-2 md:grid-cols-3">
                {(pdfEngineInfo.available_engines || ["fast", "vlm_ocr", "force_vlm_ocr"]).map((engine) => {
                  const selected = engine === pdfEngineInfo.default_engine;
                  const needsOcr = engine !== "fast";
                  const disabled = savingPdfEngine || (needsOcr && (!pdfEngineInfo.vlm_ocr_enabled || pdfEngineInfo.vlm_ocr_internal_token_configured === false));
                  return (
                    <button
                      key={engine}
                      type="button"
                      disabled={disabled}
                      onClick={() => void handlePdfEngineChange(engine)}
                      className={`min-h-[72px] rounded-md border px-3 py-3 text-left transition-colors ${
                        selected
                          ? "border-[rgba(14,165,183,0.28)] bg-[rgba(14,165,183,0.06)]"
                          : "border-border bg-surface hover:border-loud hover:bg-surface-subtle"
                      } disabled:cursor-not-allowed disabled:opacity-55`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="text-sm font-medium">{PDF_STRATEGY_LABELS[engine] || engine}</div>
                          <div className="mt-1 text-xs leading-5 text-muted-foreground">
                            {engine === "fast"
                              ? "只读取文本层，不调用 OCR。"
                              : engine === "vlm_ocr"
                                ? "低文本页才发送给当前 OCR 服务。"
                                : "每一页都发送给当前 OCR 服务。"}
                          </div>
                        </div>
                        {selected ? <Check className="size-4 shrink-0 text-primary" /> : null}
                      </div>
                    </button>
                  );
                })}
              </div>

              <div className="flex flex-col gap-3 border-t pt-4 lg:flex-row lg:items-center lg:justify-between border-faint">
                <div className="min-w-0 text-xs leading-5 text-muted-foreground">
                  当前入口仍沿用 50MB 上传限制和业务解析批次限制；切换 OCR 服务需要调整部署配置，不在页面内运行时切换。
                </div>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => void handlePdfEngineHealthCheck()}
                  disabled={checkingPdfEngine || savingPdfEngine}
                >
                  {checkingPdfEngine ? <Loader2 className="size-4 animate-spin" /> : <FileSearch className="size-4" />}
                  测试 OCR
                </Button>
              </div>

              {pdfEngineHealth ? (
                <div className="space-y-3 border-t pt-4 border-faint">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant={pdfEngineHealth.decision.ready_for_force_vlm_ocr ? "success" : "danger"}>
                      {pdfEngineHealth.decision.ready_for_force_vlm_ocr ? "可用于强制 OCR" : "未就绪"}
                    </Badge>
                    <span className="text-xs text-muted-foreground">
                      实时测试 {pdfEngineHealth.live_probe.ran ? getStatusLabel(pdfEngineHealth.live_probe.parse_status || "unknown") : "未执行"}
                    </span>
                    <span className="text-xs text-muted-foreground">
                      OCR 页 {pdfEngineHealth.live_probe.ocr_pages}/{pdfEngineHealth.live_probe.total_pages}
                    </span>
                  </div>
                  {pdfEngineHealth.decision.blocking_reasons.length ? (
                    <div className="flex flex-wrap gap-2">
                      {pdfEngineHealth.decision.blocking_reasons.map((reason) => (
                        <Badge key={reason} variant="warning">
                          {HEALTH_BLOCKER_LABELS[reason] || reason}
                        </Badge>
                      ))}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>
          )}
        </PageSectionCard>
            ) : null}

            {activeSettingsTab === "documents" ? (
        <PageSectionCard
          title="资料库 MinerU 精确解析"
          description="资料库 PDF 固定使用 MinerU 精确解析（表格优先）。只有 MinerU、明确的院内授权和统一文档入库均就绪后，新版本才会成为可检索依据。"
        >
          {loading ? (
            <div className="space-y-3 p-5">
              <Skeleton className="h-12 w-full" />
              <Skeleton className="h-20 w-full" />
            </div>
          ) : !libraryMineruReadiness ? (
            <p className="px-5 py-4 text-sm text-muted-foreground">无法读取资料库 MinerU 就绪状态</p>
          ) : (
            <div className="space-y-4 px-5 py-4">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={libraryMineruReadiness.ready ? "success" : "warning"}>
                  {libraryMineruReadiness.ready ? "可激活资料库版本" : "尚不能激活资料库版本"}
                </Badge>
                <Badge variant={libraryMineruReadiness.ocr_adapter_ready ? "success" : "secondary"}>
                  {libraryMineruReadiness.ocr_provider_label || "未知 OCR 服务"}
                </Badge>
                <Badge variant={libraryMineruReadiness.ocr_policy_mode === "local_trusted" && libraryMineruReadiness.ocr_policy_configured ? "success" : "warning"}>
                  {libraryMineruReadiness.ocr_policy_mode === "local_trusted" && libraryMineruReadiness.ocr_policy_configured
                    ? "院内授权已保存"
                    : "院内授权未确认"}
                </Badge>
                <Badge variant={libraryMineruReadiness.unified_ingest_mode === "active" ? "success" : "warning"}>
                  统一入库：{libraryMineruReadiness.unified_ingest_mode === "active" ? "已启用" : "影子模式"}
                </Badge>
              </div>

              {libraryMineruReadiness.blocking_reasons.length ? (
                <div className="flex flex-wrap gap-2">
                  {libraryMineruReadiness.blocking_reasons.map((reason) => (
                    <Badge key={reason} variant="warning">
                      {LIBRARY_MINERU_BLOCKER_LABELS[reason] || reason}
                    </Badge>
                  ))}
                </div>
              ) : (
                <p className="text-sm text-muted-foreground">
                  后续上传的资料库 PDF 可以在结构化内容、页覆盖和投影校验全部通过后，成为可检索的当前版本。
                </p>
              )}

              <div className="flex flex-col gap-3 border-t border-faint pt-4 lg:flex-row lg:items-center lg:justify-between">
                <p className="text-xs leading-5 text-muted-foreground">
                  保存授权只记录“院内 MinerU 可处理资料库文档”的管理员决策；不会切换部署模式，也不会自动重跑历史文件。
                </p>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={savingLibraryOcrPolicy || (knowledgeOcrPolicy?.mode === "local_trusted" && knowledgeOcrPolicy.configured)}
                  onClick={() => void handleTrustLocalMineru()}
                >
                  {savingLibraryOcrPolicy ? <Loader2 className="size-4 animate-spin" /> : <ShieldCheck className="size-4" />}
                  {knowledgeOcrPolicy?.mode === "local_trusted" && knowledgeOcrPolicy.configured
                    ? "院内授权已保存"
                    : "确认院内 MinerU 授权"}
                </Button>
              </div>
            </div>
          )}
        </PageSectionCard>
            ) : null}

            {activeSettingsTab === "legacy-models" ? (
        <PageSectionCard
          title="模型服务"
          description="集中管理模型服务商和可用模型。"
        >
          {!registry ? (
            <p className="text-sm text-muted-foreground">模型服务尚未加载或尚未初始化。</p>
          ) : (
            <div className="divide-y divide-faint">
              <div className="space-y-4 px-5 py-4">
                <div className="flex flex-wrap items-center gap-2 text-sm">
                  <Badge variant={registry.phase0_runtime_check_passed ? "success" : "destructive"}>
                    基础检查 {registry.phase0_runtime_check_passed ? "通过" : "未通过"}
                  </Badge>
                  <Badge variant="outline">配置版本 {registry.global_config_version}</Badge>
                  <Badge variant={registry.key_mode === "temporary_mock" ? "warning" : "secondary"}>
                    {KEY_MODE_LABELS[registry.key_mode] || registry.key_mode}
                  </Badge>
                  <Badge variant={modelRegistryMode === "true" ? "success" : modelRegistryMode === "shadow" ? "warning" : "secondary"}>
                    运行路由 {modelRegistryMode === "true" ? "已接管" : modelRegistryMode === "shadow" ? "观察中" : "未接管"}
                  </Badge>
                  {registryForcedDisabled && (
                    <Badge variant="destructive">系统配置已关闭接管</Badge>
                  )}
                </div>
                <div className="grid gap-3 lg:grid-cols-[180px_minmax(0,1fr)] lg:items-center">
                  <div>
                    <div className="text-sm font-medium">兜底默认模型</div>
                    <div className="text-xs text-muted-foreground">禁用或归档默认模型时使用</div>
                  </div>
                  <select
                    className="h-[40px] w-full rounded-sm border border-input bg-surface-raised px-3 text-sm"
                    value={fallbackModelId}
                    onChange={(event) => setFallbackModelId(event.target.value)}
                  >
                    <option value="">选择兜底模型</option>
                    {registry.models.filter((model) => model.status === "enabled").map((model) => (
                      <option key={model.model_id} value={model.model_id}>
                        {model.model_alias}{model.is_default_chat ? "（当前默认）" : ""}
                      </option>
                    ))}
                  </select>
                </div>
                {registry.temporary_key_data_volatile || modelRegistryMode !== "true" ? (
                  <div className="rounded-md bg-surface-subtle px-3 py-2 text-xs text-muted-foreground">
                    {registry.temporary_key_data_volatile
                      ? "临时密钥已启用，本次新增或修改的服务商密钥重启后失效。"
                      : "模型服务当前不完全接管运行时路由；部分执行路径仍可能使用旧配置。"}
                  </div>
                ) : null}
              </div>

              <section className="space-y-3 px-5 py-5">
                <div>
                  <h3 className="text-sm font-semibold">模型服务商</h3>
                  <p className="text-xs text-muted-foreground">同一个模型服务商可以承载多个模型，接口地址和密钥在这里维护。</p>
                </div>
                <div className="grid gap-3 xl:grid-cols-[minmax(150px,1fr)_minmax(150px,1fr)_minmax(220px,1.5fr)_minmax(220px,1.4fr)_auto]">
                  <label className="space-y-1.5">
                    <span className="text-xs font-medium text-muted-foreground">供应商标识</span>
                    <Input
                      placeholder="openai_compatible"
                      value={providerForm.provider_name}
                      onChange={(event) => setProviderForm((prev) => ({ ...prev, provider_name: event.target.value }))}
                    />
                  </label>
                  <label className="space-y-1.5">
                    <span className="text-xs font-medium text-muted-foreground">显示名称</span>
                    <Input
                      placeholder="院内大模型代理"
                      value={providerForm.display_name}
                      onChange={(event) => setProviderForm((prev) => ({ ...prev, display_name: event.target.value }))}
                    />
                  </label>
                  <label className="space-y-1.5">
                    <span className="text-xs font-medium text-muted-foreground">接口地址</span>
                    <Input
                      placeholder="https://api.example.com/v1"
                      value={providerForm.api_base}
                      onChange={(event) => setProviderForm((prev) => ({ ...prev, api_base: event.target.value }))}
                    />
                  </label>
                  <label className="space-y-1.5">
                    <span className="text-xs font-medium text-muted-foreground">访问密钥</span>
                    <Input
                      type="password"
                      placeholder="访问密钥"
                      value={providerForm.api_key}
                      onChange={(event) => setProviderForm((prev) => ({ ...prev, api_key: event.target.value }))}
                    />
                  </label>
                  <div className="flex items-end">
                    <Button type="button" onClick={handleCreateProvider} disabled={saving} className="w-full xl:w-auto">
                      <KeyRound className="size-4" />
                      新增
                    </Button>
                  </div>
                </div>

                <div className="space-y-2">
                  {registry.providers.map((provider) => (
                    <div key={provider.provider_id} className="grid gap-3 rounded-md border border-faint bg-surface px-4 py-3 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-center">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="truncate text-sm font-medium">{provider.display_name || provider.provider_name}</span>
                          <Badge variant={provider.status === "enabled" ? "success" : "secondary"}>{getStatusLabel(provider.status)}</Badge>
                          {provider.is_bootstrap && <Badge variant="outline">内置</Badge>}
                        </div>
                        <div className="mt-1 truncate text-xs text-muted-foreground">{provider.provider_name} · {provider.api_base}</div>
                        {providerHealth[provider.provider_id] && (
                          <div className="mt-1 text-xs text-muted-foreground">
                            连接测试：{providerHealth[provider.provider_id].cases.map((item) => `${item.name}:${item.passed ? "通过" : "失败"}`).join(" / ")}
                          </div>
                        )}
                      </div>
                      <div className="flex flex-wrap items-center gap-2 lg:justify-end">
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => handleTestProvider(provider.provider_id)}
                          disabled={testingProviderId === provider.provider_id}
                        >
                          <Activity className="size-4" />
                          测试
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
                              <PowerOff className="size-4" />
                              禁用
                            </Button>
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              onClick={() => handleProviderAction(provider, "archive")}
                              disabled={saving}
                            >
                              <Archive className="size-4" />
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
                            <Power className="size-4" />
                            启用
                          </Button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </section>

              <section className="space-y-3 px-5 py-5">
                <div>
                  <h3 className="text-sm font-semibold">模型</h3>
                  <p className="text-xs text-muted-foreground">模型名称会传给上游接口，别名用于页面和路由展示。</p>
                </div>
                <div className="grid gap-3 xl:grid-cols-[minmax(180px,1.4fr)_minmax(130px,1fr)_minmax(150px,1fr)_minmax(160px,1fr)_auto]">
                  <select
                    className="h-[40px] w-full rounded-sm border border-input bg-surface-raised px-3 text-sm"
                    value={modelForm.provider_id}
                    onChange={(event) => setModelForm((prev) => ({ ...prev, provider_id: event.target.value }))}
                  >
                    <option value="">选择服务商</option>
                    {registry.providers.map((provider) => (
                      <option key={provider.provider_id} value={provider.provider_id}>{provider.display_name || provider.provider_name}</option>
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
                    placeholder="chat,reasoning,vision"
                    value={modelForm.capabilities}
                    onChange={(event) => setModelForm((prev) => ({ ...prev, capabilities: event.target.value }))}
                  />
                  <Button type="button" onClick={handleCreateModel} disabled={saving} className="w-full xl:w-auto">
                    <BrainCircuit className="size-4" />
                    新增模型
                  </Button>
                </div>

                <div className="space-y-2">
                  {registry.models.map((model) => (
                    <div key={model.model_id} className="grid gap-3 rounded-md border border-faint bg-surface px-4 py-3 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-center">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="truncate text-sm font-medium">{model.display_name || model.model_name}</span>
                          <Badge variant={model.status === "enabled" ? "success" : "secondary"}>{getStatusLabel(model.status)}</Badge>
                          {model.is_default_chat && <Badge variant="success">默认</Badge>}
                        </div>
                        <div className="mt-1 truncate text-xs text-muted-foreground">{model.model_alias} · {model.capabilities.join(", ")}</div>
                      </div>
                      <div className="flex flex-wrap items-center gap-2 lg:justify-end">
                        {!model.is_default_chat && (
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
                              <PowerOff className="size-4" />
                              禁用
                            </Button>
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => handleModelAction(model, "archive")}
                              disabled={saving}
                            >
                              <Archive className="size-4" />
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
                            <Power className="size-4" />
                            启用
                          </Button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </section>

            </div>
          )}
        </PageSectionCard>
            ) : null}

            {activeSettingsTab === "legacy-routing" ? (
        <PageSectionCard
          title="高级路由"
          description="为特定系统任务指定模型。大多数情况下保持默认即可，只有需要稳定分配模型时再调整。"
          contentClassName="p-5"
        >
          {!registry ? (
            <p className="text-sm text-muted-foreground">模型路由尚未加载。</p>
          ) : (
            <div className="space-y-5">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={modelRegistryMode === "true" ? "success" : modelRegistryMode === "shadow" ? "warning" : "secondary"}>
                  路由状态 {routingStatusLabel}
                </Badge>
                <Badge variant="outline">配置版本 {registry.global_config_version}</Badge>
                {registryForcedDisabled ? <Badge variant="destructive">已强制关闭接管</Badge> : null}
              </div>

              {modelRegistryMode !== "true" ? (
                <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs leading-5 text-warning-fg">
                  当前运行并未完全交给模型服务接管。这里保存的任务路由会保留配置，但真实运行可能仍由旧的默认模型负责。
                </div>
              ) : (
                <div className="rounded-md bg-surface-subtle px-3 py-2 text-xs leading-5 text-muted-foreground">
                  任务路由适合少量关键任务的稳定分配；普通任务会继续使用默认模型。
                </div>
              )}

              <div className="grid gap-3 lg:grid-cols-[minmax(180px,1fr)_minmax(130px,0.7fr)_minmax(220px,1.4fr)_auto]">
                <label className="space-y-1.5">
                  <span className="text-xs font-medium text-muted-foreground">任务名称</span>
                  <Input
                    placeholder="extract_patient_facts"
                    value={routeForm.task_name}
                    onChange={(event) => setRouteForm((prev) => ({ ...prev, task_name: event.target.value }))}
                  />
                </label>
                <label className="space-y-1.5">
                  <span className="text-xs font-medium text-muted-foreground">能力类型</span>
                  <select
                    className="h-[40px] w-full rounded-sm border border-input bg-surface-raised px-3 text-sm"
                    value={routeForm.capability}
                    onChange={(event) => setRouteForm((prev) => ({
                      ...prev,
                      capability: event.target.value as "chat" | "reasoning" | "vision",
                    }))}
                  >
                    <option value="chat">对话</option>
                    <option value="reasoning">推理</option>
                    <option value="vision">视觉</option>
                  </select>
                </label>
                <label className="space-y-1.5">
                  <span className="text-xs font-medium text-muted-foreground">指定模型</span>
                  <select
                    className="h-[40px] w-full rounded-sm border border-input bg-surface-raised px-3 text-sm"
                    value={routeForm.model_id}
                    onChange={(event) => setRouteForm((prev) => ({ ...prev, model_id: event.target.value }))}
                  >
                    <option value="">选择模型</option>
                    {registry.models.map((model) => (
                      <option key={model.model_id} value={model.model_id}>{model.model_alias}</option>
                    ))}
                  </select>
                </label>
                <div className="flex items-end">
                  <Button type="button" onClick={handleUpsertRoute} disabled={saving} className="w-full lg:w-auto">
                    <Route className="size-4" />
                    保存路由
                  </Button>
                </div>
              </div>

              {registry.task_routing.length ? (
                <div className="space-y-2 border-t pt-4 border-faint">
                  <div className="text-xs font-medium text-muted-foreground">已保存的任务路由</div>
                  <div className="grid gap-2">
                    {registry.task_routing.map((route) => {
                      const model = registry.models.find((item) => item.model_id === route.model_id);
                      return (
                        <div
                          key={`${route.task_name}-${route.capability}`}
                          className="grid gap-2 rounded-md border border-faint bg-surface px-4 py-3 text-sm md:grid-cols-[minmax(0,1fr)_minmax(160px,0.6fr)] md:items-center"
                        >
                          <div className="min-w-0">
                            <div className="truncate font-medium">{route.task_name}</div>
                            <div className="mt-1 text-xs text-muted-foreground">
                              {route.capability === "reasoning" ? "推理任务" : route.capability === "vision" ? "视觉任务" : "对话任务"}
                              {route.is_bootstrap ? " · 内置" : ""}
                            </div>
                          </div>
                          <div className="truncate text-xs text-muted-foreground md:text-right">
                            {model?.model_alias || route.model_id}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              ) : (
                <div className="rounded-md border border-dashed px-4 py-6 text-center text-sm text-muted-foreground border-faint">
                  暂无单独任务路由，系统会使用默认模型。
                </div>
              )}
            </div>
          )}
        </PageSectionCard>
            ) : null}

            {activeSettingsTab === "knowledge" ? (
        <PageSectionCard
          title="KB 上传审批模式"
          description="控制非管理员用户上传知识库文档时是否需要审批。此为全局设置，不按部门区分。"
          contentClassName="p-5"
        >
          <div className="space-y-3">
            <div className="grid gap-3 md:grid-cols-2">
              {(
                [
                  { value: "disabled" as const, label: "关闭审批", desc: "非管理员可直接上传个人和本部门知识库文档" },
                  { value: "personal_direct" as const, label: "仅允许个人", desc: "非管理员仅可直接上传个人知识库文档，不允许提交部门或全系统文档" },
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
                    className={`min-h-[82px] rounded-md border px-4 py-3 text-left transition-colors ${
                      isActive
                        ? "border-[rgba(14,165,183,0.28)] bg-[rgba(14,165,183,0.06)]"
                        : "border-border bg-surface hover:border-loud hover:bg-surface-subtle"
                    }`}
                  >
                    <div className="flex h-full items-start justify-between gap-3">
                      <div className="flex min-w-0 items-start gap-3">
                        <ShieldCheck
                          className={`mt-0.5 size-5 shrink-0 ${isActive ? "text-primary" : "text-muted-foreground"}`}
                        />
                        <div className="min-w-0">
                          <div className="text-sm font-medium">{opt.label}</div>
                          <div className="mt-1 text-xs leading-5 text-muted-foreground">{opt.desc}</div>
                        </div>
                      </div>
                      {isActive && (
                        <div className="flex shrink-0 items-center gap-1.5 text-xs font-medium text-primary">
                          <Check className="size-4" />
                          当前
                        </div>
                      )}
                    </div>
                  </button>
                );
              })}
            </div>
            <p className="border-t pt-3 text-xs text-muted-foreground border-faint">
              切换后仅影响新提交的上传申请。已有待审批申请按提交时的模式继续处理。
            </p>
          </div>
        </PageSectionCard>
            ) : null}
          </div>
        </div>
      </Main>
    </>
  );
}
