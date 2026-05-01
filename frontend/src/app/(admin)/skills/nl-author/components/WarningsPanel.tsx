"use client";

import { AlertCircle, CircleOff, Info } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import type { SkillNormalizerWarning } from "../types";

type WarningsPanelProps = {
  warnings: SkillNormalizerWarning[];
  publishable: boolean;
};

const WARNING_COPY: Record<string, { title: string; body: string; variant: "warning" | "danger" | "info" }> = {
  insufficient_mapping_coverage: {
    title: "当前描述超出 v1 可映射范围",
    body: "部分内容无法稳定映射到现有病历章节或事实白名单，建议收窄范围、改写表述，或拆成更具体的方法。",
    variant: "danger",
  },
  numeric_threshold_downgraded: {
    title: "检测到数值阈值，当前仅做提醒",
    body: "这类表达会先保留成文本级提醒，不会变成严格结构化阈值，请人工确认是否还能接受。",
    variant: "warning",
  },
  iterate_required: {
    title: "存在逐项遍历诉求",
    body: "当前 v1 对“每个用药逐一判断”这类要求表达不稳定，建议先缩成单一临床判断点。",
    variant: "danger",
  },
  applicable_review_type_undetermined: {
    title: "还没有确定方法类型",
    body: "请先在上方选择适用的方法类型，再重新生成 preview。",
    variant: "danger",
  },
  applicable_review_type_confirmation_required: {
    title: "候选方法类型需要人工确认",
    body: "系统只给出候选项，请明确确认后重新生成，让后端按你的选择重跑。",
    variant: "warning",
  },
  draft_validation_failed: {
    title: "方法草稿结构还有缺口",
    body: "当前草稿还没满足后端的最小结构约束，需要继续修订后再发布。",
    variant: "danger",
  },
  method_source_doc_id_undetermined: {
    title: "来源文档主锚点还不够明确",
    body: "当前绑定了多份来源文档，系统只能先取首份作为主来源，建议适当收窄或确认主依据。",
    variant: "warning",
  },
  applicable_review_type_not_supported_by_nl_authoring: {
    title: "当前方法类型尚未接入 NL 编辑器",
    body: "当前方法类型缺少 NL 编辑器所需的章节 schema / facts contract 预设，无法稳定执行 dry-run。请确认方法类型或等待后续版本开放。",
    variant: "danger",
  },
};

export default function WarningsPanel({ warnings, publishable }: WarningsPanelProps) {
  if (!warnings.length) {
    return (
      <div className="px-6 py-6">
        <Alert className="border-emerald-200 bg-emerald-50">
          <CircleOff className="h-4 w-4" />
          <AlertTitle>没有额外 warning</AlertTitle>
          <AlertDescription>
            {publishable
              ? "当前 preview 没有阻断性提醒，可以继续去 dry-run。"
              : "当前 preview 虽然没有显示 warning，但发布条件仍以后端 publishable 判定为准。"}
          </AlertDescription>
        </Alert>
      </div>
    );
  }

  return (
    <div className="space-y-4 px-6 py-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1">
          <div className="text-sm font-medium text-foreground">医生可读提醒</div>
          <p className="text-sm text-muted-foreground">
            这里展示旧 preview warning 的兼容提示；方法就绪度相关提醒优先看 Method Readiness。
          </p>
        </div>
        <Badge variant={publishable ? "warning" : "danger"}>
          {publishable ? "有提醒但未阻断" : "存在阻断项"}
        </Badge>
      </div>

      <div className="grid gap-3">
        {warnings.map((warning) => {
          const copy = WARNING_COPY[warning.code] ?? {
            title: "需要人工关注的提醒",
            body: warning.detail || "后端返回了一条未预置的提醒，请结合 preview 与来源文档再判断。",
            variant: "info" as const,
          };

          return (
            <Alert
              key={[warning.code, warning.detail, (warning.missing_items || []).join(",")].join("-")}
              className={[
                copy.variant === "danger"
                  ? "border-rose-200 bg-rose-50"
                  : copy.variant === "warning"
                    ? "border-amber-200 bg-amber-50"
                    : "border-blue-200 bg-blue-50",
              ].join(" ")}
            >
              {copy.variant === "danger" ? (
                <AlertCircle className="h-4 w-4" />
              ) : copy.variant === "warning" ? (
                <Info className="h-4 w-4" />
              ) : (
                <Info className="h-4 w-4" />
              )}
              <AlertTitle>{copy.title}</AlertTitle>
              <AlertDescription>
                <p>{copy.body}</p>
                {warning.detail && warning.detail !== copy.body ? (
                  <p className="text-xs text-muted-foreground">系统原始说明：{warning.detail}</p>
                ) : null}
                {warning.missing_items?.length ? (
                  <div className="flex flex-wrap gap-2 pt-1">
                    {warning.missing_items.map((item) => (
                      <Badge key={item} variant="outline">
                        {item}
                      </Badge>
                    ))}
                  </div>
                ) : null}
              </AlertDescription>
            </Alert>
          );
        })}
      </div>
    </div>
  );
}
