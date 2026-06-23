"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { ChevronDown, Sparkles } from "lucide-react";
import {
  ApiRequestError,
  dryRunSkillPlatformPlan,
  listSkillPlatformProducts,
  type SkillCreationPlan,
  type SkillPlanConfirmationAnswers,
  type SkillPlanConfirmationQuestion,
  type SkillPlatformProduct,
} from "@/lib/api";
import { cn } from "@/lib/utils";

export type ProductTypeOption = {
  artifactKind: string;
  productId?: string;
  archetype?: "linear_artifact" | "decision_tree" | "weighted_scoring";
  templateId?: string;
  title: string;
  description: string;
  enabled?: boolean;
  source?: "legacy" | "product_registry";
  supportStatus?: string;
  runtimeAdapter?: string;
  acceptsFileTypes?: string[];
  missingCapabilities?: string[];
  comingSoon?: boolean;
  confirmationAnswers?: SkillPlanConfirmationAnswers;
  templateParameters?: {
    specialty_focus?: string;
    attention_points?: string[];
    allow_section_toggle?: boolean;
  };
};

export type ProductTypeSelectorDisplayMode = "full" | "admin_declutter";

export type ProductTypeOptionGroup = {
  key: "registry" | "legacy";
  title: string;
  description: string;
  options: ProductTypeOption[];
};

export type ProductTypeSelectorSections = {
  primaryGroups: ProductTypeOptionGroup[];
  legacyGroups: ProductTypeOptionGroup[];
  showLegacyParametersInPrimary: boolean;
  collapseLegacyGroups: boolean;
  headingTitle: string;
  headingDescription: string;
  statusLabel: string;
};

export const PHASE1_INPATIENT_PRODUCT_OPTION: ProductTypeOption = {
  artifactKind: "inpatient_medication_record",
  archetype: "linear_artifact",
  title: "住院药历",
  description: "从病历生成结构化住院药历初稿。",
  enabled: true,
};

const OPTIONS: ProductTypeOption[] = [
  PHASE1_INPATIENT_PRODUCT_OPTION,
  {
    artifactKind: "clinical_decision_tree_report",
    archetype: "decision_tree",
    templateId: "ppi_sup_decision_tree_v1",
    title: "PPI/SUP 决策树",
    description: "按 SUP 高危因素判断是否建议 PPI 预防，并输出复评动作。",
    enabled: true,
  },
  {
    artifactKind: "drug_procurement_evaluation_report",
    archetype: "weighted_scoring",
    templateId: "centralized_procurement_weighted_scoring_v1",
    title: "集采药品综合评分",
    description: "按临床价值、安全性、供应与经济性计算药品综合评分。",
    enabled: true,
  },
  {
    artifactKind: "medication_review_report",
    title: "用药点评审查报告",
    description: "生成问题、依据和建议清单。Phase 1 后续开放。",
    enabled: false,
  },
  {
    artifactKind: "treatment_plan_assessment",
    title: "治疗方案综合评估",
    description: "评估疗效、安全性和优化方向。Phase 1 后续开放。",
    enabled: false,
  },
  {
    artifactKind: "medication_reconciliation",
    title: "用药重整",
    description: "比对入院前、住院中和出院用药差异。Phase 1 后续开放。",
    enabled: false,
  },
];

const SPECIALTY_OPTIONS = [
  { value: "general_inpatient_pharmacy", label: "住院药学（通用）" },
  { value: "neurology", label: "神经内科/卒中" },
  { value: "cardiology", label: "心血管" },
  { value: "gastroenterology", label: "消化/肝胆" },
  { value: "icu", label: "重症医学" },
];

const TABLE_COLUMN_MAPPING_FIELDS = [
  { key: "patient_id", label: "患者 ID", required: true },
  { key: "medications.raw_name", label: "药品名称", required: true },
  { key: "medications.dose", label: "剂量", required: false },
  { key: "medications.frequency", label: "频次", required: false },
  { key: "diagnoses", label: "诊断", required: false },
];

function productStatusBadge(option: ProductTypeOption): { label: string; variant: "success" | "info" | "secondary" | "warning" | "outline" } {
  if (option.enabled === false && option.missingCapabilities && option.missingCapabilities.length > 0) {
    return { label: "未就绪", variant: "warning" };
  }
  if (option.comingSoon || option.supportStatus === "planned") {
    return { label: "规划中", variant: "secondary" };
  }
  if (option.supportStatus === "pilot") {
    return { label: "Pilot", variant: "info" };
  }
  if (option.supportStatus === "supported") {
    return { label: "可用", variant: "success" };
  }
  return { label: option.enabled === false ? "未就绪" : "可用", variant: option.enabled === false ? "warning" : "success" };
}

function disabledActionLabel(option: ProductTypeOption): string {
  if (option.missingCapabilities && option.missingCapabilities.length > 0) return "未就绪";
  if (option.comingSoon || option.supportStatus === "planned") return "规划中";
  return "未就绪";
}

function productToOption(item: SkillPlatformProduct): ProductTypeOption {
  return {
    artifactKind: `product:${item.product_id}`,
    productId: item.product_id,
    title: item.title,
    description: item.description,
    enabled: item.available,
    source: "product_registry",
    supportStatus: item.support_status,
    runtimeAdapter: item.runtime_adapter,
    acceptsFileTypes: item.accepts_file_types,
    missingCapabilities: item.missing_capabilities,
    comingSoon: item.coming_soon,
  };
}

function isPrimaryRegistryOption(option: ProductTypeOption): boolean {
  return option.enabled !== false && !option.comingSoon && option.supportStatus !== "planned";
}

export function buildProductTypeSelectorSections({
  registryActive,
  registryOptions,
  legacyOptions = OPTIONS,
  displayMode = "full",
}: {
  registryActive: boolean;
  registryOptions: ProductTypeOption[];
  legacyOptions?: ProductTypeOption[];
  displayMode?: ProductTypeSelectorDisplayMode;
}): ProductTypeSelectorSections {
  const primaryRegistryOptions = displayMode === "admin_declutter"
    ? registryOptions.filter(isPrimaryRegistryOption)
    : registryOptions;
  const registryGroup: ProductTypeOptionGroup = {
    key: "registry",
    title: displayMode === "admin_declutter" ? "结构化方法类型" : "ProductRegistry",
    description: displayMode === "admin_declutter"
      ? "用于病历质控、用药点评、医保申诉等需要创建前确认的方法。"
      : "按产品能力矩阵创建，生成三轴与运行时契约草稿。",
    options: primaryRegistryOptions,
  };
  const legacyGroup: ProductTypeOptionGroup = {
    key: "legacy",
    title: displayMode === "admin_declutter" ? "遗留创建入口" : "Legacy 模板",
    description: displayMode === "admin_declutter"
      ? "保留住院药历和旧版 artifact-first 模板，用于兼容既有工作流。"
      : registryActive
      ? "保留旧版 artifact-first 模板入口，便于兼容现有工作流。"
      : "ProductRegistry 不可用时使用旧版 artifact-first 模板。",
    options: legacyOptions,
  };

  if (displayMode === "admin_declutter") {
    if (!registryActive) {
      return {
        primaryGroups: [legacyGroup],
        legacyGroups: [],
        showLegacyParametersInPrimary: true,
        collapseLegacyGroups: false,
        headingTitle: "遗留创建入口",
        headingDescription: "ProductRegistry 暂不可用，保留旧版创建能力作为 fallback。",
        statusLabel: "Legacy",
      };
    }
    return {
      primaryGroups: [registryGroup],
      legacyGroups: [legacyGroup],
      showLegacyParametersInPrimary: false,
      collapseLegacyGroups: true,
      headingTitle: "选择结构化方法",
      headingDescription: "优先从已支持的方法类型开始；通用 Skill 可直接在下方对话描述。",
      statusLabel: "结构化方法",
    };
  }

  return {
    primaryGroups: registryActive ? [registryGroup, legacyGroup] : [legacyGroup],
    legacyGroups: [],
    showLegacyParametersInPrimary: true,
    collapseLegacyGroups: false,
    headingTitle: "选择产物类型",
    headingDescription: registryActive
      ? "从 ProductRegistry 选择产物类型，平台会按三轴生成 creator draft。"
      : "快速创建 artifact-first 临床方法，ProductRegistry 不可用时保留 legacy 入口。",
    statusLabel: registryActive ? "ProductRegistry V1" : "Legacy",
  };
}

function registryErrorMessage(error: unknown): string {
  if (error instanceof ApiRequestError) {
    if (error.status === 404) return "ProductRegistry 未启用，显示 legacy 创建入口。";
    if (error.status === 401 || error.status === 403) return "当前账号无权读取 ProductRegistry，显示 legacy 创建入口。";
    return typeof error.detail === "string" ? error.detail : error.message;
  }
  return "加载 ProductRegistry 失败，显示 legacy 创建入口。";
}

function planPreviewErrorMessage(error: unknown): string {
  if (error instanceof ApiRequestError) {
    if (error.status === 404) return "ProductRegistry 未启用，无法预览。";
    if (error.status === 401 || error.status === 403) return "当前账号无权预览。";
    return typeof error.detail === "string" ? error.detail : error.message;
  }
  return "创建计划预览失败。";
}

function unsupportedSegmentText(item: Record<string, unknown>): string {
  const value = item.text ?? item.reason ?? item.description;
  return typeof value === "string" ? value.trim() : "";
}

function unsupportedSegmentsFromDetail(detail: unknown): string[] {
  if (!detail || typeof detail !== "object" || !("unsupported_segments" in detail)) return [];
  const rawItems = (detail as { unsupported_segments?: unknown }).unsupported_segments;
  if (!Array.isArray(rawItems)) return [];
  return rawItems
    .map((item) => (item && typeof item === "object" ? unsupportedSegmentText(item as Record<string, unknown>) : String(item || "").trim()))
    .filter(Boolean);
}

function confirmationAnswerTypeLabel(answerType: string): string {
  if (answerType === "column_mapping") return "列映射";
  if (answerType === "text") return "文本";
  return answerType || "确认";
}

function confirmationQuestionText(item: SkillPlanConfirmationQuestion): string {
  const question = item.question.trim() || item.id;
  const required = item.required ? "必填" : "可选";
  return `${required} · ${confirmationAnswerTypeLabel(item.answer_type)} · ${question}`;
}

function asAnswerRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function textAnswer(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function requiredConfirmationMissing(
  questions: SkillPlanConfirmationQuestion[],
  answers: SkillPlanConfirmationAnswers,
): boolean {
  return questions.some((item) => {
    if (!item.required) return false;
    const answer = answers[item.id];
    if (item.answer_type === "column_mapping") {
      const mapping = asAnswerRecord(answer);
      return TABLE_COLUMN_MAPPING_FIELDS
        .filter((field) => field.required)
        .some((field) => !textAnswer(mapping[field.key]).trim());
    }
    return !textAnswer(answer).trim();
  });
}

function domId(value: string): string {
  return value.replace(/[^a-zA-Z0-9_-]/g, "-");
}

export default function ProductTypeSelector({
  creating,
  draftText,
  displayMode = "full",
  onCreateFromDraft,
  onSelect,
  preferredProductId,
  intentResolutionEnabled,
}: {
  creating?: boolean;
  draftText?: string;
  displayMode?: ProductTypeSelectorDisplayMode;
  onCreateFromDraft?: (option: ProductTypeOption) => void;
  onSelect: (option: ProductTypeOption) => void;
  preferredProductId?: string | null;
  intentResolutionEnabled?: boolean;
}) {
  const [specialtyFocus, setSpecialtyFocus] = useState("general_inpatient_pharmacy");
  const [attentionText, setAttentionText] = useState("用药时间轴, 治疗目标与疗效");
  const [registryOptions, setRegistryOptions] = useState<ProductTypeOption[]>([]);
  const [loadingRegistry, setLoadingRegistry] = useState(true);
  const [registryError, setRegistryError] = useState<string | null>(null);
  const [resolvedProductId, setResolvedProductId] = useState<string | null>(null);
  const [resolvingIntent, setResolvingIntent] = useState(false);
  const [resolveMessage, setResolveMessage] = useState<string | null>(null);
  const [previewingProductId, setPreviewingProductId] = useState<string | null>(null);
  const [planPreviewProductId, setPlanPreviewProductId] = useState<string | null>(null);
  const [planPreview, setPlanPreview] = useState<SkillCreationPlan | null>(null);
  const [planPreviewError, setPlanPreviewError] = useState<string | null>(null);
  const [confirmationAnswersByProductId, setConfirmationAnswersByProductId] = useState<Record<string, SkillPlanConfirmationAnswers>>({});
  const [legacyOpen, setLegacyOpen] = useState(false);
  const previewRequestSeqRef = useRef(0);
  const templateParameters = useMemo(() => {
    const attention_points = attentionText
      .split(/[,，]/)
      .map((item) => item.trim())
      .filter(Boolean);
    return {
      specialty_focus: specialtyFocus.trim() || "general_inpatient_pharmacy",
      attention_points,
      allow_section_toggle: false,
    };
  }, [attentionText, specialtyFocus]);
  const hasDraftText = Boolean(draftText?.trim());
  useEffect(() => {
    setResolvedProductId(null);
    setResolveMessage(null);
    setPlanPreview(null);
    setPlanPreviewProductId(null);
    setPlanPreviewError(null);
    setConfirmationAnswersByProductId({});
  }, [draftText]);
  useEffect(() => {
    let cancelled = false;
    async function loadRegistry() {
      setLoadingRegistry(true);
      setRegistryError(null);
      try {
        const response = await listSkillPlatformProducts();
        if (!cancelled) {
          setRegistryOptions(response.items.map(productToOption));
        }
      } catch (err) {
        if (!cancelled) {
          setRegistryOptions([]);
          setRegistryError(registryErrorMessage(err));
        }
      } finally {
        if (!cancelled) {
          setLoadingRegistry(false);
        }
      }
    }
    void loadRegistry();
    return () => {
      cancelled = true;
    };
  }, []);
  const activePreferredProductId = resolvedProductId || preferredProductId;
  const sortedRegistryOptions = useMemo(() => {
    if (!activePreferredProductId) return registryOptions;
    return [...registryOptions].sort((a, b) => {
      const aMatch = a.productId === activePreferredProductId ? 0 : 1;
      const bMatch = b.productId === activePreferredProductId ? 0 : 1;
      return aMatch - bMatch;
    });
  }, [activePreferredProductId, registryOptions]);
  const registryActive = registryOptions.length > 0;
  const canResolveIntent = registryActive && Boolean(intentResolutionEnabled);
  const selectorSections = useMemo(() => buildProductTypeSelectorSections({
    registryActive,
    registryOptions: sortedRegistryOptions,
    displayMode,
  }), [displayMode, registryActive, sortedRegistryOptions]);

  async function handleResolveIntent() {
    const text = draftText?.trim();
    if (!text) return;
    setResolvingIntent(true);
    setResolveMessage(null);
    try {
      const response = await dryRunSkillPlatformPlan({ intent: text });
      const productId = response.plan.recommendation.product_id;
      setResolvedProductId(productId);
      const matched = registryOptions.find((option) => option.productId === productId);
      const unavailable = matched?.enabled === false ? "（当前未就绪，暂不可创建）" : "";
      const unsupported = response.plan.unsupported_segments
        .map(unsupportedSegmentText)
        .filter(Boolean);
      const suffix = unsupported.length > 0 ? `；未覆盖：${unsupported.join("、")}` : "";
      setResolveMessage(`已匹配：${matched?.title || productId}${unavailable}${suffix}`);
    } catch (err) {
      if (err instanceof ApiRequestError) {
        const detail = err.detail;
        const code = typeof detail === "object" && detail && "code" in detail ? String((detail as { code?: unknown }).code || "") : "";
        if (code === "product_intent_unresolved") {
          const unsupported = unsupportedSegmentsFromDetail(detail);
          const suffix = unsupported.length > 0 ? `；未覆盖：${unsupported.join("、")}` : "";
          setResolveMessage(`当前描述还不能稳定匹配到唯一产物${suffix}。`);
        } else {
          setResolveMessage(registryErrorMessage(err));
        }
      } else {
        setResolveMessage("当前描述还不能稳定匹配到唯一产物。");
      }
    } finally {
      setResolvingIntent(false);
    }
  }

  async function handlePreviewPlan(option: ProductTypeOption) {
    const productId = option.productId;
    if (!productId) return;
    const requestSeq = previewRequestSeqRef.current + 1;
    previewRequestSeqRef.current = requestSeq;
    setPreviewingProductId(productId);
    setPlanPreviewError(null);
    try {
      const response = await dryRunSkillPlatformPlan({
        intent: draftText?.trim() || option.title,
        hint: { product_id: productId },
      });
      if (previewRequestSeqRef.current !== requestSeq) return;
      setPlanPreviewProductId(productId);
      setPlanPreview(response.plan);
    } catch (err) {
      if (previewRequestSeqRef.current !== requestSeq) return;
      setPlanPreviewProductId(productId);
      setPlanPreview(null);
      setPlanPreviewError(planPreviewErrorMessage(err));
    } finally {
      if (previewRequestSeqRef.current === requestSeq) {
        setPreviewingProductId(null);
      }
    }
  }

  function updateConfirmationAnswer(productId: string, questionId: string, value: unknown) {
    setConfirmationAnswersByProductId((prev) => ({
      ...prev,
      [productId]: {
        ...(prev[productId] || {}),
        [questionId]: value,
      },
    }));
  }

  function updateColumnMappingAnswer(productId: string, questionId: string, fieldKey: string, value: string) {
    setConfirmationAnswersByProductId((prev) => {
      const answers = prev[productId] || {};
      const mapping = asAnswerRecord(answers[questionId]);
      return {
        ...prev,
        [productId]: {
          ...answers,
          [questionId]: {
            ...mapping,
            [fieldKey]: value,
          },
        },
      };
    });
  }

  const legacyParameterControls = (
    <div className="grid gap-3 rounded-md border border-border-faint bg-secondary/40 p-3 sm:grid-cols-2">
      <div className="space-y-1.5">
        <Label htmlFor="artifact-specialty-focus" className="text-xs">遗留专科/场景侧重</Label>
        <Select value={specialtyFocus} onValueChange={setSpecialtyFocus}>
          <SelectTrigger id="artifact-specialty-focus" className="h-8 text-xs">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {SPECIALTY_OPTIONS.map((option) => (
              <SelectItem key={option.value} value={option.value}>
                {option.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="artifact-attention-points" className="text-xs">遗留生成关注点</Label>
        <Input
          id="artifact-attention-points"
          value={attentionText}
          onChange={(event) => setAttentionText(event.target.value)}
          className="h-8 text-xs"
          placeholder="用逗号分隔，例如 用药时间轴, 肝肾功能"
        />
      </div>
      <p className="text-[11px] leading-5 text-muted-foreground sm:col-span-2">
        这些参数仅用于遗留模板，不影响结构化方法类型。
      </p>
    </div>
  );

  function renderProductMetadata(option: ProductTypeOption) {
    if (!option.productId) return null;
    if (displayMode === "admin_declutter") {
      return (
        <div className="space-y-1 rounded-md border border-border-faint bg-secondary/40 px-2.5 py-2 text-[11px] leading-5 text-muted-foreground">
          <div>输入：{(option.acceptsFileTypes || []).join(", ") || "按方法配置"}</div>
          <div>创建前会先预览结构和需要确认的字段。</div>
        </div>
      );
    }
    return (
      <div className="space-y-1 rounded-md border border-border-faint bg-secondary/40 px-2.5 py-2 text-[11px] leading-5 text-muted-foreground">
        <div>product: {option.productId}</div>
        <div>runtime: {option.runtimeAdapter || "-"}</div>
        <div>input: {(option.acceptsFileTypes || []).join(", ") || "-"}</div>
      </div>
    );
  }

  function renderOptionGroup(group: ProductTypeOptionGroup) {
    return (
      <div key={group.key} className="space-y-2">
        <div>
          <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{group.title}</h3>
          <p className="text-[11px] leading-5 text-muted-foreground">{group.description}</p>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          {group.options.map((option) => {
            const status = productStatusBadge(option);
            const isPreferred = Boolean(activePreferredProductId && option.productId === activePreferredProductId);
            const previewVisible = planPreviewProductId === option.productId;
            const hasPlanPreview = previewVisible && Boolean(planPreview);
            const isPreviewing = previewingProductId === option.productId;
            const previewConfirmationQuestions = planPreview?.confirmation_questions ?? [];
            const productConfirmationAnswers = option.productId
              ? confirmationAnswersByProductId[option.productId] || {}
              : {};
            const missingRequiredConfirmation = previewVisible
              && requiredConfirmationMissing(previewConfirmationQuestions, productConfirmationAnswers);
            const requiresRegistryPreview = Boolean(option.productId && !hasPlanPreview);
            const createDisabled = creating || option.enabled === false || missingRequiredConfirmation || isPreviewing;
            const createLabel = creating
              ? "创建中..."
              : isPreviewing
              ? "预览中..."
              : option.enabled === false
              ? disabledActionLabel(option)
              : requiresRegistryPreview
              ? previewVisible ? "重新预览三轴" : "先预览三轴"
              : missingRequiredConfirmation
                ? "补全确认"
                : "创建这个 skill";
            return (
              <Card
                key={option.artifactKind}
                data-testid={
                  option.productId
                    ? `product-option-${option.productId}`
                    : `legacy-option-${domId(option.artifactKind)}`
                }
                className={cn(
                  "gap-0",
                  isPreferred ? "border-info-border bg-info-bg/40" : "",
                )}
              >
                <CardHeader className="pb-2">
                  <div className="flex items-start justify-between gap-2">
                    <CardTitle className="text-sm">{option.title}</CardTitle>
                    <Badge variant={status.variant}>{status.label}</Badge>
                  </div>
                </CardHeader>
                <CardContent className="space-y-3">
                  <p className="min-h-[40px] text-xs leading-5 text-muted-foreground">{option.description}</p>
                  {renderProductMetadata(option)}
                  {previewVisible ? (
                    <div
                      role="status"
                      aria-live="polite"
                      className="rounded-md border border-info-border bg-info-bg px-2.5 py-2 text-[11px] leading-5 text-info-fg"
                    >
                      {planPreview ? (
                        <>
                          <div>review: {planPreview.recommendation.review_type}</div>
                          <div>method: {planPreview.recommendation.method_type}</div>
                          <div>runtime: {planPreview.recommendation.runtime_adapter}</div>
                          <div>risk: {planPreview.risk_level}</div>
                          {planPreview.missing_capabilities.length > 0 ? (
                            <div>missing: {planPreview.missing_capabilities.join(" / ")}</div>
                          ) : null}
                          {previewConfirmationQuestions.length > 0 ? (
                            <div className="mt-1 border-t border-info-border/70 pt-1">
                              <div className="font-medium">创建前确认</div>
                              <div className="mt-1 space-y-2">
                                {previewConfirmationQuestions.map((item) => {
                                  const questionId = item.id;
                                  const answer = productConfirmationAnswers[questionId];
                                  if (item.answer_type === "column_mapping") {
                                    const mapping = asAnswerRecord(answer);
                                    return (
                                      <div key={questionId} className="space-y-1">
                                        <div>{confirmationQuestionText(item)}</div>
                                        <div className="grid gap-1.5 sm:grid-cols-2">
                                          {TABLE_COLUMN_MAPPING_FIELDS.map((field) => {
                                            const inputId = domId(`${option.productId}-${questionId}-${field.key}`);
                                            return (
                                              <div key={field.key} className="space-y-1">
                                                <Label htmlFor={inputId} className="text-[11px] font-normal">
                                                  {field.label}{field.required ? " *" : ""}
                                                </Label>
                                                <Input
                                                  id={inputId}
                                                  value={textAnswer(mapping[field.key])}
                                                  onChange={(event) => updateColumnMappingAnswer(
                                                    option.productId || "",
                                                    questionId,
                                                    field.key,
                                                    event.target.value,
                                                  )}
                                                  className="h-7 bg-background text-[11px]"
                                                />
                                              </div>
                                            );
                                          })}
                                        </div>
                                      </div>
                                    );
                                  }
                                  const inputId = domId(`${option.productId}-${questionId}`);
                                  return (
                                    <div key={questionId} className="space-y-1">
                                      <Label htmlFor={inputId} className="text-[11px] font-normal">
                                        {confirmationQuestionText(item)}
                                      </Label>
                                      <Input
                                        id={inputId}
                                        value={textAnswer(answer)}
                                        onChange={(event) => updateConfirmationAnswer(
                                          option.productId || "",
                                          questionId,
                                          event.target.value,
                                        )}
                                        className="h-7 bg-background text-[11px]"
                                      />
                                    </div>
                                  );
                                })}
                              </div>
                            </div>
                          ) : null}
                        </>
                      ) : (
                        planPreviewError || "创建计划预览失败。"
                      )}
                    </div>
                  ) : null}
                  {option.archetype === "decision_tree" ? (
                    <div className="rounded-md border border-border-faint bg-secondary/40 px-2.5 py-2 text-[11px] leading-5 text-muted-foreground">
                      条件：机械通气、凝血异常、出血史、休克/ICU、激素；输出：命中明细、风险聚合、建议动作。
                    </div>
                  ) : null}
                  {option.archetype === "weighted_scoring" ? (
                    <div className="rounded-md border border-border-faint bg-secondary/40 px-2.5 py-2 text-[11px] leading-5 text-muted-foreground">
                      指标：一致性评价、指南推荐、安全性、供应稳定性、降价幅度；输出：总分、等级、明细依据。
                    </div>
                  ) : null}
                  {option.missingCapabilities && option.missingCapabilities.length > 0 ? (
                    <div className="rounded-md border border-warning-border bg-warning-bg px-2.5 py-2 text-[11px] leading-5 text-warning-fg">
                      {option.missingCapabilities.join(" / ")}
                    </div>
                  ) : null}
                  <div className="grid gap-2">
                    {option.productId ? (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="w-full"
                        disabled={creating || isPreviewing || option.enabled === false}
                        onClick={() => void handlePreviewPlan(option)}
                      >
                        {isPreviewing ? "预览中..." : "预览三轴"}
                      </Button>
                    ) : null}
                    <Button
                      type="button"
                      size="sm"
                      className="w-full"
                      disabled={createDisabled}
                      onClick={() => {
                        if (option.productId && !hasPlanPreview) {
                          void handlePreviewPlan(option);
                          return;
                        }
                        onSelect(option.productId ? { ...option, confirmationAnswers: productConfirmationAnswers } : { ...option, templateParameters });
                      }}
                    >
                      {createLabel}
                    </Button>
                  </div>
                  {!option.productId && option.enabled !== false && option.archetype === "linear_artifact" && onCreateFromDraft ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="w-full"
                      disabled={creating || !hasDraftText}
                      onClick={() => onCreateFromDraft({ ...option, templateParameters })}
                    >
                      根据当前描述固化
                    </Button>
                  ) : null}
                </CardContent>
              </Card>
            );
          })}
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-foreground">{selectorSections.headingTitle}</h2>
          <p className="text-xs text-muted-foreground">{selectorSections.headingDescription}</p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {canResolveIntent ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={creating || resolvingIntent || !hasDraftText}
              onClick={() => void handleResolveIntent()}
            >
              <Sparkles className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
              {resolvingIntent ? "匹配中" : "按描述匹配"}
            </Button>
          ) : null}
          <Badge variant={registryActive ? "info" : "secondary"}>
            {loadingRegistry ? "加载中" : selectorSections.statusLabel}
          </Badge>
        </div>
      </div>
      {resolveMessage ? (
        <div className="rounded-md border border-info-border bg-info-bg px-3 py-2 text-xs text-info-fg">
          {resolveMessage}
        </div>
      ) : null}
      {registryError ? (
        <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
          {registryError}
        </div>
      ) : null}
      {selectorSections.showLegacyParametersInPrimary ? legacyParameterControls : null}
      {selectorSections.primaryGroups.map((group) => renderOptionGroup(group))}
      {selectorSections.legacyGroups.length > 0 ? (
        <Collapsible
          open={legacyOpen}
          onOpenChange={setLegacyOpen}
          className="rounded-md border border-dashed border-border-faint bg-secondary/20"
        >
          <CollapsibleTrigger className="flex w-full items-center justify-between gap-3 px-3 py-2.5 text-left">
            <div>
              <div className="text-xs font-semibold text-foreground">遗留/高级创建</div>
              <div className="text-[11px] leading-5 text-muted-foreground">
                旧版住院药历与 artifact-first 模板保留在这里，常规新方法优先走上方结构化类型。
              </div>
            </div>
            <ChevronDown
              className={cn("h-4 w-4 shrink-0 text-muted-foreground transition-transform", legacyOpen ? "rotate-180" : "")}
              aria-hidden="true"
            />
          </CollapsibleTrigger>
          <CollapsibleContent className="space-y-3 border-t border-border-faint px-3 py-3">
            {legacyParameterControls}
            {selectorSections.legacyGroups.map((group) => renderOptionGroup(group))}
          </CollapsibleContent>
        </Collapsible>
      ) : null}
    </div>
  );
}
