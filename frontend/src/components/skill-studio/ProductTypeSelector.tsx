"use client";

import { useEffect, useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sparkles } from "lucide-react";
import {
  ApiRequestError,
  dryRunSkillPlatformPlan,
  listSkillPlatformProducts,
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
  templateParameters?: {
    specialty_focus?: string;
    attention_points?: string[];
    allow_section_toggle?: boolean;
  };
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

function productStatusBadge(option: ProductTypeOption): { label: string; variant: "success" | "info" | "secondary" | "warning" | "outline" } {
  if (option.enabled === false && option.missingCapabilities && option.missingCapabilities.length > 0) {
    return { label: "未就绪", variant: "warning" };
  }
  if (option.supportStatus === "pilot") {
    return { label: "Pilot", variant: "info" };
  }
  if (option.supportStatus === "supported") {
    return { label: "可用", variant: "success" };
  }
  if (option.supportStatus === "planned") {
    return { label: "规划中", variant: "secondary" };
  }
  return { label: option.enabled === false ? "实测中" : "可用", variant: option.enabled === false ? "secondary" : "success" };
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

function unsupportedSegmentText(item: Record<string, unknown>): string {
  const value = item.text ?? item.reason ?? item.description;
  return typeof value === "string" ? value.trim() : "";
}

export default function ProductTypeSelector({
  creating,
  draftText,
  onCreateFromDraft,
  onSelect,
  preferredProductId,
  intentResolutionEnabled,
}: {
  creating?: boolean;
  draftText?: string;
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
  const options = useMemo(() => {
    const source = registryOptions.length > 0 ? registryOptions : OPTIONS;
    if (!activePreferredProductId) return source;
    return [...source].sort((a, b) => {
      const aMatch = a.productId === activePreferredProductId ? 0 : 1;
      const bMatch = b.productId === activePreferredProductId ? 0 : 1;
      return aMatch - bMatch;
    });
  }, [activePreferredProductId, registryOptions]);
  const registryActive = registryOptions.length > 0;
  const canResolveIntent = registryActive && Boolean(intentResolutionEnabled);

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
        setResolveMessage(code === "product_intent_unresolved" ? "当前描述还不能稳定匹配到唯一产物。" : registryErrorMessage(err));
      } else {
        setResolveMessage("当前描述还不能稳定匹配到唯一产物。");
      }
    } finally {
      setResolvingIntent(false);
    }
  }

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-foreground">选择产物类型</h2>
          <p className="text-xs text-muted-foreground">
            {registryActive
              ? "从 ProductRegistry 选择产物类型，平台会按三轴生成 creator draft。"
              : "快速创建 artifact-first 临床方法，ProductRegistry 不可用时保留 legacy 入口。"}
          </p>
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
            {loadingRegistry ? "加载中" : registryActive ? "ProductRegistry V1" : "Legacy"}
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
      {!registryActive ? (
        <div className="grid gap-3 rounded-md border border-border-faint bg-secondary/40 p-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <Label htmlFor="artifact-specialty-focus" className="text-xs">专科/场景侧重</Label>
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
            <Label htmlFor="artifact-attention-points" className="text-xs">生成关注点</Label>
            <Input
              id="artifact-attention-points"
              value={attentionText}
              onChange={(event) => setAttentionText(event.target.value)}
              className="h-8 text-xs"
              placeholder="用逗号分隔，例如 用药时间轴, 肝肾功能"
            />
          </div>
          <p className="text-[11px] leading-5 text-muted-foreground sm:col-span-2">
            模板参数会作为各章节生成提示，不会改变固定章节结构。
          </p>
        </div>
      ) : null}
      <div className="grid gap-3 sm:grid-cols-2">
        {options.map((option) => {
          const status = productStatusBadge(option);
          const isPreferred = Boolean(activePreferredProductId && option.productId === activePreferredProductId);
          return (
          <Card
            key={option.artifactKind}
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
              {option.productId ? (
                <div className="space-y-1 rounded-md border border-border-faint bg-secondary/40 px-2.5 py-2 text-[11px] leading-5 text-muted-foreground">
                  <div>product: {option.productId}</div>
                  <div>runtime: {option.runtimeAdapter || "-"}</div>
                  <div>input: {(option.acceptsFileTypes || []).join(", ") || "-"}</div>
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
              <Button
                type="button"
                size="sm"
                className="w-full"
                disabled={creating || option.enabled === false}
                onClick={() => onSelect({ ...option, templateParameters })}
              >
                {creating ? "创建中..." : option.enabled === false ? "未就绪" : "创建这个 skill"}
              </Button>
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
