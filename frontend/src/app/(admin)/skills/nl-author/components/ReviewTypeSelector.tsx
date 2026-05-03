"use client";

import { AlertCircle, CheckCircle2, Wand2 } from "lucide-react";
import { reviewTypeLabel } from "@/lib/api";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  NL_ALLOWED_REVIEW_TYPES,
  type NlAllowedReviewType,
  type SkillNormalizerMethodTypeRegistryEntry,
  type SkillNormalizerPreviewResponse,
} from "../types";

type ReviewTypeSelectorProps = {
  preview: SkillNormalizerPreviewResponse;
  selectedValue: NlAllowedReviewType | "";
  dirty: boolean;
  registryEntries: SkillNormalizerMethodTypeRegistryEntry[];
  registryLoading: boolean;
  onChange: (value: NlAllowedReviewType) => void;
};

const SOURCE_COPY: Record<SkillNormalizerPreviewResponse["review_type_source"], { label: string; variant: "info" | "warning" | "secondary" }> = {
  auto_inferred: { label: "自动推断", variant: "info" },
  author_hint: { label: "作者指定", variant: "secondary" },
  candidate_pending_confirmation: { label: "待确认", variant: "warning" },
  undetermined: { label: "未确定", variant: "warning" },
};

const SUPPORT_STATUS_COPY: Record<string, { label: string; variant: "success" | "info" | "warning" | "secondary" }> = {
  existing_supported: { label: "既有稳定路径", variant: "success" },
  v2_mvp_supported: { label: "当前已支持", variant: "info" },
  draft_only: { label: "仅草稿预览", variant: "secondary" },
  planned: { label: "已规划", variant: "warning" },
  planned_hybrid: { label: "复合方法已规划", variant: "warning" },
  candidate: { label: "候选类型", variant: "warning" },
};

function supportMeta(status: string): { label: string; variant: "success" | "info" | "warning" | "secondary" } {
  return SUPPORT_STATUS_COPY[status] ?? { label: "待确认", variant: "secondary" };
}

export default function ReviewTypeSelector({
  preview,
  selectedValue,
  dirty,
  registryEntries,
  registryLoading,
  onChange,
}: ReviewTypeSelectorProps) {
  const sourceMeta = SOURCE_COPY[preview.review_type_source];
  const needsConfirmation = preview.review_type_source === "candidate_pending_confirmation";
  const undetermined = preview.review_type_source === "undetermined";
  const readiness = preview.method_readiness;
  const currentMethodLabel = readiness.domain_variant_label
    ? `${readiness.method_type_label} / ${readiness.domain_variant_label}`
    : readiness.method_type_label;
  const selectableEntries: SkillNormalizerMethodTypeRegistryEntry[] = registryEntries.length
    ? registryEntries.filter((entry) => entry.authoring_hint_allowed)
    : NL_ALLOWED_REVIEW_TYPES.map((reviewType) => ({
      review_type: reviewType,
      label: reviewTypeLabel(reviewType),
      method_type: reviewType,
      method_type_label: reviewTypeLabel(reviewType),
      domain_variant: null,
      domain_variant_label: null,
      support_status: "candidate",
      publish_gate: "never",
      publish_blocked_reason: "method_type_not_confirmed",
      next_action: { code: "confirm_type", label: "先确认方法类型" },
      capability_type: "clinical_method",
      facts_contract_id: null,
      facts_contract_label: null,
      authoring_hint_allowed: true,
      nl_authoring_persist_supported: false,
      phase: "fallback",
    }));

  return (
    <div className="space-y-4 px-6 py-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="text-sm font-medium text-foreground">方法类型与领域路径</div>
          <p className="text-sm text-muted-foreground">
            这里决定这条方法进入哪条创建路径。改动后需要重新生成预览，后续门禁才会按新值重算。
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Badge variant={sourceMeta.variant}>{sourceMeta.label}</Badge>
          {dirty ? <Badge variant="warning">待重新生成</Badge> : null}
        </div>
      </div>

      {(needsConfirmation || undetermined || dirty) ? (
        <Alert className={needsConfirmation || undetermined ? "border-amber-200 bg-amber-50" : "border-blue-200 bg-blue-50"}>
          {needsConfirmation || undetermined ? (
            <AlertCircle className="h-4 w-4" />
          ) : (
            <CheckCircle2 className="h-4 w-4" />
          )}
          <AlertTitle>
            {needsConfirmation
              ? "需要作者确认方法类型"
              : undetermined
                ? "请先选择方法类型"
                : "已修改方法类型"}
          </AlertTitle>
          <AlertDescription>
            {needsConfirmation
              ? "系统只给出了候选值，当前预填只是建议项。请明确选择后点击“修改 NL 重新生成”，让后端用作者确认值重跑。"
              : undetermined
                ? "当前尚未推断出可发布的方法类型。请选择一个允许值，再重新生成预览。"
                : "当前选择还没保存到草稿。重新生成后，就绪度与发布门禁才会按新的方法类型重新判断。"}
          </AlertDescription>
        </Alert>
      ) : null}

      {preview.candidate_review_types.length ? (
        <div className="flex flex-wrap gap-2">
          {preview.candidate_review_types.map((item) => (
            <Badge key={item} variant="outline">
              候选：{reviewTypeLabel(item)}
            </Badge>
          ))}
        </div>
      ) : null}

      <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_240px]">
        <div className="rounded-2xl border border-border bg-[rgba(248,250,252,0.72)] p-4">
          <div className="mb-2 flex items-center gap-2 text-xs font-medium uppercase tracking-[0.12em] text-muted-foreground">
            <Wand2 className="h-3.5 w-3.5 text-primary" />
            当前生效值
          </div>
          <div className="text-base font-medium text-foreground">
            {currentMethodLabel || "尚未确定"}
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            {readiness.method_type ? <Badge variant="outline">已识别方法类型</Badge> : null}
            {readiness.domain_variant ? <Badge variant="outline">已识别领域路径</Badge> : null}
            {preview.applicable_review_type ? <Badge variant="secondary">已兼容旧版本</Badge> : null}
          </div>
          <p className="mt-2 text-sm leading-6 text-muted-foreground">
            可选择不同的方法类型与领域；系统会自动维护与旧版本的兼容关系。
          </p>
        </div>

        <div className="space-y-2">
          <label className="text-sm font-medium text-foreground">作者确认 / 覆盖</label>
          <Select
            value={selectedValue || "__empty__"}
            onValueChange={(value) => {
              if (value === "__empty__") {
                return;
              }
              onChange(value as NlAllowedReviewType);
            }}
          >
            <SelectTrigger className="h-11 rounded-2xl bg-white">
              <SelectValue placeholder="请选择方法类型" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="__empty__">请选择</SelectItem>
              {selectableEntries.map((item) => (
                <SelectItem key={item.review_type} value={item.review_type}>
                  {item.label || reviewTypeLabel(item.review_type)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      <div className="rounded-2xl border border-border bg-white p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-sm font-medium text-foreground">类型开放视图</div>
            <p className="mt-1 text-sm leading-6 text-muted-foreground">
              不同类型处于不同开放阶段；仅标记为当前已支持或既有稳定路径的类型可以继续进入试跑和发布。
            </p>
          </div>
          {registryLoading ? <Badge variant="secondary">加载中</Badge> : null}
        </div>
        <div className="grid gap-2 sm:grid-cols-2">
          {selectableEntries.map((entry) => {
            const meta = supportMeta(entry.support_status);
            const selected = selectedValue === entry.review_type;
            return (
              <div
                key={entry.review_type}
                className={[
                  "rounded-xl border px-3 py-3",
                  selected ? "border-[rgba(8,145,178,0.35)] bg-[rgba(8,145,178,0.06)]" : "border-border bg-[rgba(248,250,252,0.72)]",
                ].join(" ")}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="text-sm font-medium text-foreground">{entry.label || reviewTypeLabel(entry.review_type)}</div>
                  <Badge variant={meta.variant}>{meta.label}</Badge>
                </div>
                <div className="mt-2 text-xs leading-5 text-muted-foreground">
                  {entry.nl_authoring_persist_supported
                    ? "可生成草稿并进入后续门禁流程。"
                    : entry.support_status === "draft_only"
                      ? "可生成预览，但暂不试跑或发布。"
                      : entry.support_status === "candidate"
                        ? "可作为候选方向预览，后续需补配置。"
                        : "已列入路线图，当前只展示预览状态。"}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
