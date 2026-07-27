"use client";

import { AlertCircle, CheckCircle2, CircleDot, Info, Route, ShieldCheck } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import type {
  SkillNormalizerCapabilityCatalogEntry,
  SkillNormalizerMethodReadiness,
  SkillNormalizerReadinessWarning,
} from "../types";

type MethodReadinessPanelProps = {
  readiness: SkillNormalizerMethodReadiness;
  draftId: string | null;
  capabilities: SkillNormalizerCapabilityCatalogEntry[];
};

const SUPPORT_STATUS_COPY: Record<string, { label: string; variant: "success" | "info" | "warning" | "secondary" }> = {
  existing_supported: { label: "沿用既有稳定路径", variant: "success" },
  v2_mvp_supported: { label: "当前类型已支持", variant: "info" },
  draft_only: { label: "仅草稿", variant: "secondary" },
  planned: { label: "已规划，暂未开放", variant: "warning" },
  planned_hybrid: { label: "复合方法已规划", variant: "warning" },
  candidate: { label: "候选类型，需确认", variant: "warning" },
};

const PUBLISH_GATE_COPY: Record<string, string> = {
  existing_gate: "沿用既有发布门禁",
  after_dryrun: "试跑判定通过后才可发布",
  never: "当前类型不开放发布",
};

const PUBLISH_GATE_BADGE_COPY: Record<string, string> = {
  existing_gate: "既有门禁",
  after_dryrun: "需试跑验证",
  never: "暂不开放",
};

const BLOCK_REASON_COPY: Record<string, string> = {
  awaiting_dryrun: "等待试跑判定",
  method_type_not_confirmed: "方法类型尚未确认",
  type_not_publishable: "当前类型不可发布",
  assertion_failed: "试跑判定未通过",
};

const WARNING_COPY: Record<string, { title: string; fallback: string; variant: "danger" | "warning" | "info" }> = {
  method_type_not_publishable: {
    title: "方法类型暂不可发布",
    fallback: "当前方法类型尚未确认，可以继续生成预览，但不能进入试跑或发布。",
    variant: "danger",
  },
  domain_variant_not_optimized: {
    title: "领域变体先走通用用药点评路径",
    fallback: "当前专病变体尚未接入专病优化包，请重点查看证据覆盖和缺信息提示。",
    variant: "info",
  },
  domain_variant_registry_pilot: {
    title: "领域变体已作为注册表试点开放",
    fallback: "已复用用药点评通路与现有专病分支；请重点核验事实抽取与证据绑定。",
    variant: "info",
  },
  facts_contract_missing: {
    title: "事实契约缺失",
    fallback: "当前方法缺少事实契约，无法稳定抽取病历事实。",
    variant: "danger",
  },
  weak_model_risk: {
    title: "弱模型风险较高",
    fallback: "当前方法对模型负担较高，建议收窄判断点或拆分方法。",
    variant: "warning",
  },
  capability_catalog_mismatch: {
    title: "能力目录需要补齐",
    fallback: "当前能力链引用了未登记或不适用于该方法类型的能力，请先补齐能力目录。",
    variant: "danger",
  },
  hybrid_contract_mismatch: {
    title: "复合运行包契约需要补齐",
    fallback: "当前复合运行包缺少脚本扫描、医保政策依据或输出物约束，请先补齐后再进入试跑。",
    variant: "danger",
  },
};

function formatMaybeNumber(value: number | null): string {
  return value === null ? "待估算" : String(value);
}

function statusLabel(value: string): string {
  if (value === "ready" || value === "pass") {
    return "已就绪";
  }
  if (value === "planned") {
    return "已规划";
  }
  if (value === "missing") {
    return "缺少配置";
  }
  if (value === "blocked") {
    return "已阻断";
  }
  if (value === "warning") {
    return "需关注";
  }
  return value;
}

function publishStateBadge(readiness: SkillNormalizerMethodReadiness): { label: string; variant: "success" | "warning" } {
  if (readiness.publish_gate === "existing_gate") {
    return { label: "沿用既有发布门禁", variant: "success" };
  }
  return readiness.publish_allowed_now
    ? { label: "当前可发布", variant: "success" }
    : { label: "当前不可直接发布", variant: "warning" };
}

function blockedReasonLabel(readiness: SkillNormalizerMethodReadiness): string {
  if (readiness.publish_gate === "existing_gate" && !readiness.publish_blocked_reason) {
    return "交由既有门禁判断";
  }
  return readiness.publish_blocked_reason
    ? BLOCK_REASON_COPY[readiness.publish_blocked_reason] ?? readiness.publish_blocked_reason
    : "无";
}

function nextActionLabel(readiness: SkillNormalizerMethodReadiness, draftId: string | null): string {
  if (readiness.publish_gate === "after_dryrun" && !draftId) {
    return "等待试跑判定接入；当前先核对预览结果与就绪度";
  }
  return readiness.next_action?.label ?? "—";
}

function ReadinessWarningItem({ warning }: { warning: SkillNormalizerReadinessWarning }) {
  const copy = WARNING_COPY[warning.code] ?? {
    title: "需要关注的就绪提醒",
    fallback: warning.message,
    variant: warning.severity === "blocking" ? "danger" as const : warning.severity === "warning" ? "warning" as const : "info" as const,
  };

  return (
    <Alert
      className={[
        copy.variant === "danger"
          ? "border-danger-border bg-danger-bg"
          : copy.variant === "warning"
            ? "border-warning-border bg-warning-bg"
            : "border-info-border bg-info-bg",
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
      <AlertDescription>{warning.message || copy.fallback}</AlertDescription>
    </Alert>
  );
}

function capabilityLabels(
  capabilityIds: string[],
  catalog: Map<string, SkillNormalizerCapabilityCatalogEntry>,
): string[] {
  return capabilityIds
    .map((capabilityId) => catalog.get(capabilityId)?.display_name)
    .filter((value): value is string => Boolean(value));
}

export default function MethodReadinessPanel({ readiness, draftId, capabilities }: MethodReadinessPanelProps) {
  const support = SUPPORT_STATUS_COPY[readiness.support_status] ?? {
    label: readiness.support_status,
    variant: "secondary" as const,
  };
  const publishBadge = publishStateBadge(readiness);
  const blockedReason = blockedReasonLabel(readiness);
  const effectiveNextActionLabel = nextActionLabel(readiness, draftId);
  const capabilityCatalog = new Map(capabilities.map((entry) => [entry.capability_id, entry]));
  const hybridGateChecks = readiness.hybrid_gate_readiness?.checks ?? [];

  return (
    <div className="space-y-5 px-6 py-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="text-sm font-medium text-foreground">方法就绪度</div>
          <p className="text-sm leading-6 text-muted-foreground">
            展示当前方法的支持等级、发布门禁与下一步建议。
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Badge variant={support.variant}>{support.label}</Badge>
          <Badge variant={publishBadge.variant}>
            {publishBadge.label}
          </Badge>
        </div>
      </div>

      <div className="grid gap-3 lg:grid-cols-2">
        <div className="rounded-2xl border border-border bg-card p-4">
          <div className="mb-2 flex items-center gap-2 text-xs font-medium uppercase text-muted-foreground">
            <CircleDot className="h-3.5 w-3.5 text-primary" />
            方法类型
          </div>
          <div className="text-base font-medium text-foreground">
            {readiness.method_type_label || readiness.method_type || "待确认"}
          </div>
          <p className="mt-2 text-sm text-muted-foreground">
            {readiness.method_type ? "系统会据此选择后续试跑和发布流程。" : "请先确认方法类型。"}
          </p>
        </div>

        <div className="rounded-2xl border border-border bg-card p-4">
          <div className="mb-2 flex items-center gap-2 text-xs font-medium uppercase text-muted-foreground">
            <Route className="h-3.5 w-3.5 text-primary" />
            领域路径
          </div>
          <div className="text-base font-medium text-foreground">
            {readiness.domain_variant_label || "通用路径"}
          </div>
          <p className="mt-2 text-sm text-muted-foreground">
            {readiness.domain_variant ? "当前按已识别的专病方向进入通用用药点评流程。" : "未指定专病方向，按通用路径执行。"}
          </p>
        </div>
      </div>

      <div className="rounded-2xl border border-border bg-surface-raised p-4">
        <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="text-sm font-medium text-foreground">发布门禁</div>
            <p className="mt-1 text-sm leading-6 text-muted-foreground">
              {PUBLISH_GATE_COPY[readiness.publish_gate] ?? readiness.publish_gate}
            </p>
          </div>
          <Badge variant={readiness.publish_gate === "never" ? "danger" : readiness.publish_gate === "after_dryrun" ? "warning" : "success"}>
            {PUBLISH_GATE_BADGE_COPY[readiness.publish_gate] ?? "发布门禁"}
          </Badge>
        </div>
        <div className="grid gap-3 sm:grid-cols-3">
          <div className="rounded-xl border border-border bg-card px-3 py-3">
            <div className="text-xs text-muted-foreground">当前阻断原因</div>
            <div className="mt-1 text-sm font-medium text-foreground">{blockedReason}</div>
          </div>
          <div className="rounded-xl border border-border bg-card px-3 py-3">
            <div className="text-xs text-muted-foreground">下一步</div>
            <div className="mt-1 text-sm font-medium text-foreground">{effectiveNextActionLabel}</div>
          </div>
          <div className="rounded-xl border border-border bg-card px-3 py-3">
            <div className="text-xs text-muted-foreground">事实契约</div>
            <div className="mt-1 text-sm font-medium text-foreground">{readiness.facts_contract_label || "未配置"}</div>
          </div>
        </div>
      </div>

      {readiness.hybrid_contract ? (
        <div className="rounded-2xl border border-warning-border bg-warning-bg p-4">
          <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="text-sm font-medium text-foreground">复合运行包</div>
              <p className="mt-1 text-sm leading-6 text-muted-foreground">
                {readiness.hybrid_contract.label} 已定义契约；脚本扫描、医保政策依据校验与输出物检查开放后才能试跑。
              </p>
            </div>
            <Badge variant="warning">契约已定义</Badge>
          </div>
          {readiness.hybrid_gate_readiness ? (
            <div className="mb-3 rounded-xl border border-warning-border bg-card px-3 py-3">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="text-xs font-medium text-muted-foreground">门禁准备度</div>
                  <p className="mt-1 text-xs leading-5 text-muted-foreground">
                    {readiness.hybrid_gate_readiness.summary}
                  </p>
                </div>
                <Badge variant="outline">{readiness.hybrid_gate_readiness.status_label}</Badge>
              </div>
              {hybridGateChecks.length ? (
                <div className="mt-3 grid gap-2 md:grid-cols-3">
                  {hybridGateChecks.map((check) => (
                    <div key={check.label} className="rounded-lg bg-surface-raised px-3 py-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="text-xs font-medium text-foreground">{check.label}</div>
                        <Badge variant={check.status === "contract_defined" ? "success" : "warning"}>
                          {check.status_label}
                        </Badge>
                      </div>
                      <p className="mt-1 text-xs leading-5 text-muted-foreground">{check.summary}</p>
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            <div className="rounded-xl border border-warning-border bg-card px-3 py-3">
              <div className="text-xs font-medium text-muted-foreground">脚本扫描</div>
              <div className="mt-2 space-y-2">
                {readiness.hybrid_contract.scripts.map((script) => (
                  <div key={script.label}>
                    <div className="text-sm font-medium text-foreground">{script.label}</div>
                    <p className="mt-1 text-xs leading-5 text-muted-foreground">{script.purpose}</p>
                    {script.compatibility_scan_required ? (
                      <Badge className="mt-2" variant="outline">需兼容扫描</Badge>
                    ) : null}
                  </div>
                ))}
              </div>
            </div>
            <div className="rounded-xl border border-warning-border bg-card px-3 py-3">
              <div className="text-xs font-medium text-muted-foreground">依据依赖</div>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {readiness.hybrid_contract.references.map((reference) => (
                  <Badge key={reference.label} variant={reference.required ? "warning" : "outline"}>
                    {reference.label} · {reference.dependency_label || "参考资料"}
                  </Badge>
                ))}
              </div>
            </div>
            <div className="rounded-xl border border-warning-border bg-card px-3 py-3">
              <div className="text-xs font-medium text-muted-foreground">输出物</div>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {readiness.hybrid_contract.artifact_schema.outputs.map((output) => (
                  <Badge key={output.label} variant="outline">{output.label}</Badge>
                ))}
              </div>
              <p className="mt-2 text-xs leading-5 text-muted-foreground">
                必含：{readiness.hybrid_contract.artifact_schema.required_sections.join("、")}
              </p>
            </div>
          </div>
        </div>
      ) : null}

      <div className="grid gap-3 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,0.9fr)]">
        <div className="rounded-2xl border border-border bg-card p-4">
          <div className="mb-3 flex items-center gap-2 text-sm font-medium text-foreground">
            <ShieldCheck className="h-4 w-4 text-primary" />
            能力链
          </div>
          <div className="grid gap-2">
            {readiness.capability_chain.map((group) => {
              const labels = capabilityLabels(group.capability_ids, capabilityCatalog);
              return (
                <div key={group.group_id} className="rounded-xl bg-surface-raised px-3 py-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="text-sm font-medium text-foreground">{group.group_label}</div>
                      <div className="text-xs text-muted-foreground">
                        {labels.length ? `${labels.length} 项能力已登记` : "能力待开放"}
                      </div>
                    </div>
                    <Badge variant={group.status === "ready" ? "success" : "warning"}>{statusLabel(group.status)}</Badge>
                  </div>
                  {group.reason ? (
                    <p className="mt-2 text-xs leading-5 text-muted-foreground">{group.reason}</p>
                  ) : null}
                  {labels.length ? (
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {labels.map((label) => (
                        <Badge key={label} variant="outline">{label}</Badge>
                      ))}
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        </div>

        <div className="space-y-3 rounded-2xl border border-border bg-card p-4">
          <div>
            <div className="text-sm font-medium text-foreground">证据策略</div>
            <p className="mt-1 text-sm leading-6 text-muted-foreground">{readiness.evidence_policy_summary}</p>
          </div>
          <div className="border-t border-border pt-3">
            <div className="text-sm font-medium text-foreground">弱模型状态</div>
            <div className="mt-2 flex flex-wrap gap-2">
              <Badge variant={readiness.weak_model.status === "pass" ? "success" : readiness.weak_model.status === "blocked" ? "danger" : "warning"}>
                {statusLabel(readiness.weak_model.status)}
              </Badge>
              {(readiness.weak_model.suggested_actions ?? []).map((action) => (
                <Badge key={action} variant="outline">{action}</Badge>
              ))}
            </div>
          </div>
          <div className="border-t border-border pt-3">
            <div className="text-sm font-medium text-foreground">LLM 预算估算</div>
            <div className="mt-2 grid gap-2 text-sm text-muted-foreground">
              <div>预处理：{formatMaybeNumber(readiness.llm_budget_estimate.preprocessing_calls)}</div>
              <div>推理：{formatMaybeNumber(readiness.llm_budget_estimate.reasoning_calls)}</div>
              <div>报告：{formatMaybeNumber(readiness.llm_budget_estimate.reporting_calls)}</div>
            </div>
          </div>
        </div>
      </div>

      {readiness.warnings.length ? (
        <div className="grid gap-3">
          {readiness.warnings.map((warning) => (
            <ReadinessWarningItem key={[warning.code, warning.message].join("-")} warning={warning} />
          ))}
        </div>
      ) : (
        <Alert className="border-success-border bg-success-bg">
          <CheckCircle2 className="h-4 w-4" />
          <AlertTitle>就绪度没有额外提醒</AlertTitle>
          <AlertDescription>当前方法类型、事实契约和能力链已经能进入对应门禁流程。</AlertDescription>
        </Alert>
      )}
    </div>
  );
}
