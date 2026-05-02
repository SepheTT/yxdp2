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
  type SkillNormalizerPreviewResponse,
} from "../types";

type ReviewTypeSelectorProps = {
  preview: SkillNormalizerPreviewResponse;
  selectedValue: NlAllowedReviewType | "";
  dirty: boolean;
  onChange: (value: NlAllowedReviewType) => void;
};

const SOURCE_COPY: Record<SkillNormalizerPreviewResponse["review_type_source"], { label: string; variant: "info" | "warning" | "secondary" }> = {
  auto_inferred: { label: "自动推断", variant: "info" },
  author_hint: { label: "作者指定", variant: "secondary" },
  candidate_pending_confirmation: { label: "待确认", variant: "warning" },
  undetermined: { label: "未确定", variant: "warning" },
};

export default function ReviewTypeSelector({
  preview,
  selectedValue,
  dirty,
  onChange,
}: ReviewTypeSelectorProps) {
  const sourceMeta = SOURCE_COPY[preview.review_type_source];
  const needsConfirmation = preview.review_type_source === "candidate_pending_confirmation";
  const undetermined = preview.review_type_source === "undetermined";
  const readiness = preview.method_readiness;
  const currentMethodLabel = readiness.domain_variant_label
    ? `${readiness.method_type_label} / ${readiness.domain_variant_label}`
    : readiness.method_type_label;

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
              {NL_ALLOWED_REVIEW_TYPES.map((item) => (
                <SelectItem key={item} value={item}>
                  {reviewTypeLabel(item)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>
    </div>
  );
}
