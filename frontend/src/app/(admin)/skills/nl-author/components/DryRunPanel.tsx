"use client";

import Link from "next/link";
import { ClipboardCheck, FlaskConical, Loader2, ShieldAlert, Sparkles } from "lucide-react";
import type { ReviewDetail } from "@/lib/api";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  ASSERTION_BLOCK_REASON_COPY,
  FINAL_OUTCOME_COPY,
  RUN_PURPOSE_COPY,
  RUN_STATUS_COPY,
  requiresMethodRunAssertion,
  type SkillNormalizerDryRunResponse,
  type SkillNormalizerFixtureMeta,
  type SkillNormalizerMethodRunAssertion,
  type SkillNormalizerPublishResponse,
  type NlMethodType,
} from "../types";

type DryRunPanelProps = {
  fixtures: SkillNormalizerFixtureMeta[];
  fixturesLoading: boolean;
  selectedFixtureId: string;
  onSelectFixture: (fixtureId: string) => void;
  onRunDryrun: () => void;
  dryrunRunning: boolean;
  dryrunError: string | null;
  dryrunResult: SkillNormalizerDryRunResponse | null;
  dryrunDetail: ReviewDetail | null;
  methodRunAssertion: SkillNormalizerMethodRunAssertion | null;
  methodType: NlMethodType | null;
  approvedAt: string | null;
  approving: boolean;
  onApprove: () => void;
  onReject: () => void;
  methodVersion: string;
  onMethodVersionChange: (value: string) => void;
  releaseNote: string;
  onReleaseNoteChange: (value: string) => void;
  onPublish: () => void;
  publishing: boolean;
  publishDisabledReason: string | null;
  publishError: string | null;
  publishOutcome: SkillNormalizerPublishResponse | null;
  approvalTokenId: string;
  onApprovalTokenIdChange: (value: string) => void;
  showApprovalTokenInput: boolean;
  isClinicalExperience: boolean;
  skillId: string | null;
  // Page-level reason why the trial run button must stay disabled.
  dryrunDisabledReason: string | null;
};

function formatTime(value: string | null): string {
  if (!value) {
    return "-";
  }
  try {
    return new Date(value).toLocaleString("zh-CN", { hour12: false });
  } catch {
    return value;
  }
}

function runStatusLabel(value: string | null | undefined): string {
  if (!value) {
    return "未执行";
  }
  return RUN_STATUS_COPY[value] ?? value;
}

function runPurposeLabel(value: string | null | undefined): string {
  if (!value) {
    return "试跑";
  }
  return RUN_PURPOSE_COPY[value] ?? value;
}

function finalOutcomeLabel(value: string | null | undefined): string {
  if (!value) {
    return "未生成";
  }
  return FINAL_OUTCOME_COPY[value] ?? value;
}

function budgetMetricLabel(metric: string): string {
  if (metric === "logical_call_count") {
    return "调用次数";
  }
  if (metric === "attempt_count") {
    return "尝试次数";
  }
  return "预算指标";
}

function FindingsPreview({ detail }: { detail: ReviewDetail | null }) {
  if (!detail) {
    return null;
  }

  const doctorItems = detail.doctor_report?.items ?? [];
  const findings = detail.findings ?? [];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        <Badge variant="info">运行编号：{detail.run_id.slice(0, 8)}</Badge>
        <Badge variant={detail.final_outcome === "blocked" ? "warning" : "success"}>
          {detail.final_outcome ? finalOutcomeLabel(detail.final_outcome) : runStatusLabel(detail.status)}
        </Badge>
        <Badge variant="outline">{findings.length} 条结果</Badge>
      </div>

      <div className="grid gap-3">
        {(doctorItems.length ? doctorItems.slice(0, 4).map((item) => ({
          key: item.finding_id,
          title: item.problem,
          body: item.reason || item.plain_reason || item.recommendation,
          risk: item.risk_level,
        })) : findings.slice(0, 4).map((item) => ({
          key: item.finding_id,
          title: item.conclusion_text || item.finding_type,
          body: item.reasoning_path || item.recommendation || "已生成结果",
          risk: item.risk_level,
        }))).map((item) => (
          <div key={item.key} className="rounded-2xl border border-border bg-white p-4">
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <div className="text-sm font-medium text-foreground">{item.title}</div>
              {item.risk ? (
                <Badge variant={item.risk === "high" ? "danger" : item.risk === "medium" ? "warning" : "secondary"}>
                  {item.risk}
                </Badge>
              ) : null}
            </div>
            <p className="text-sm leading-6 text-muted-foreground">{item.body}</p>
          </div>
        ))}
      </div>
    </div>
  );
}

function MethodRunAssertionPanel({ assertion }: { assertion: SkillNormalizerMethodRunAssertion | null }) {
  if (!assertion) {
    return null;
  }

  const waiting = assertion.blocking_reasons.includes("run_not_completed");
  const passed = assertion.status === "succeeded";
  const reasons = assertion.blocking_reasons.map((reason) => ASSERTION_BLOCK_REASON_COPY[reason] ?? reason);
  const budget = assertion.llm_budget_actual;
  const categories = budget?.categories ?? [];

  return (
    <div className="rounded-2xl border border-border bg-white p-4">
      <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="text-sm font-medium text-foreground">试跑判定</div>
          <p className="mt-1 text-sm leading-6 text-muted-foreground">
            聚合试跑状态、证据覆盖和模型调用摘要，作为是否可以确认通过的依据。
          </p>
        </div>
        <Badge variant={passed ? "success" : waiting ? "info" : "warning"}>
          {passed ? "判定通过" : waiting ? "等待完成" : "判定未通过"}
        </Badge>
      </div>

      <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
        <Badge variant="outline">结果：{assertion.finding_count}</Badge>
        <Badge variant="outline">证据：{assertion.evidence_link_count}</Badge>
        <Badge variant={assertion.findings_without_patient_evidence_count ? "warning" : "success"}>
          病例证据缺口: {assertion.findings_without_patient_evidence_count}
        </Badge>
        <Badge variant={assertion.findings_without_required_knowledge_evidence_count ? "warning" : "success"}>
          知识证据缺口: {assertion.findings_without_required_knowledge_evidence_count}
        </Badge>
        {assertion.hybrid_gate_assertion ? (
          <Badge variant={assertion.findings_without_policy_evidence_count ? "warning" : "success"}>
            医保政策依据缺口: {assertion.findings_without_policy_evidence_count ?? 0}
          </Badge>
        ) : null}
        <Badge variant={assertion.fallback_only ? "warning" : "success"}>
          仅系统兜底：{assertion.fallback_only ? "是" : "否"}
        </Badge>
        <Badge variant={assertion.budget_exceeded ? "warning" : "success"}>
          预算：{assertion.budget_exceeded ? "已超出" : "正常"}
        </Badge>
        <Badge variant="outline">模型调用：{assertion.llm_call_count_actual ?? "-"}</Badge>
        <Badge variant="outline">尝试次数：{assertion.llm_attempt_count_actual ?? "-"}</Badge>
      </div>

      {budget ? (
        <div className="mt-4 rounded-xl border border-border bg-[rgba(248,250,252,0.8)] p-3">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <div className="text-sm font-medium text-foreground">模型调用预算观察</div>
            <Badge variant="outline">重试放大：{budget.retry_inflation}</Badge>
          </div>
          <div className="grid gap-2 sm:grid-cols-3">
            {categories
              .filter((category) => category.category !== "uncategorized" || category.attempt_count > 0)
              .map((category) => (
                <div
                  key={category.category}
                  className={`rounded-lg border px-3 py-2 ${
                    category.budget_exceeded ? "border-amber-300 bg-amber-50" : "border-border bg-white"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="text-xs text-muted-foreground">{category.label}</div>
                    {category.budget_exceeded ? <Badge variant="warning">超过当前门禁</Badge> : null}
                  </div>
                  <div className="mt-1 text-sm font-medium text-foreground">
                    {category.logical_call_count} 次调用 / {category.attempt_count} 次尝试
                  </div>
                  <div className="mt-1 text-xs text-muted-foreground">
                    Token：{category.total_tokens}，重试：{category.retry_inflation}
                  </div>
                  {category.exceeded_limits.length ? (
                    <div className="mt-1 space-y-1 text-xs text-amber-700">
                      {category.exceeded_limits.map((limit) => (
                        <div key={limit.code}>
                          已超过：{budgetMetricLabel(limit.metric)} {limit.actual} / 门禁 {limit.limit}
                        </div>
                      ))}
                    </div>
                  ) : null}
                  {category.max_attempts !== null ? (
                    <div className="mt-1 text-xs text-muted-foreground">
                      门禁：
                      {category.max_logical_calls !== null ? `最多 ${category.max_logical_calls} 次调用；` : ""}
                      最多 {category.max_attempts} 次尝试
                    </div>
                  ) : null}
                </div>
              ))}
          </div>
        </div>
      ) : null}

      {assertion.hybrid_gate_assertion ? (
        <div className="mt-4 rounded-xl border border-border bg-[rgba(248,250,252,0.8)] p-3">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <div className="text-sm font-medium text-foreground">复合方法试跑检查</div>
            <Badge variant={assertion.hybrid_gate_assertion.status === "succeeded" ? "success" : "warning"}>
              {assertion.hybrid_gate_assertion.status === "succeeded" ? "检查通过" : "需要补齐"}
            </Badge>
          </div>
          <div className="grid gap-2 md:grid-cols-3">
            {assertion.hybrid_gate_assertion.checks.map((check) => (
              <div
                key={check.code}
                className={`rounded-lg border px-3 py-2 ${
                  check.status === "succeeded" ? "border-border bg-white" : "border-amber-300 bg-amber-50"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="text-xs text-muted-foreground">{check.label}</div>
                  <Badge variant={check.status === "succeeded" ? "success" : "warning"}>
                    {check.status === "succeeded" ? "已通过" : "未通过"}
                  </Badge>
                </div>
                <div className="mt-1 text-sm leading-6 text-foreground">{check.message}</div>
              </div>
            ))}
          </div>
          {assertion.hybrid_gate_assertion.missing_artifact_labels.length ? (
            <div className="mt-2 text-sm text-amber-700">
              缺少输出物：{assertion.hybrid_gate_assertion.missing_artifact_labels.join("、")}
            </div>
          ) : null}
        </div>
      ) : null}

      {reasons.length ? (
        <div className="mt-3 flex flex-wrap gap-2">
          {reasons.map((reason) => (
            <Badge key={reason} variant="warning">
              {reason}
            </Badge>
          ))}
        </div>
      ) : null}

      <div className="mt-3 text-sm text-muted-foreground">
        下一步：{assertion.next_action.label}
      </div>
    </div>
  );
}

export default function DryRunPanel({
  fixtures,
  fixturesLoading,
  selectedFixtureId,
  onSelectFixture,
  onRunDryrun,
  dryrunRunning,
  dryrunError,
  dryrunResult,
  dryrunDetail,
  methodRunAssertion,
  methodType,
  approvedAt,
  approving,
  onApprove,
  onReject,
  methodVersion,
  onMethodVersionChange,
  releaseNote,
  onReleaseNoteChange,
  onPublish,
  publishing,
  publishDisabledReason,
  publishError,
  publishOutcome,
  approvalTokenId,
  onApprovalTokenIdChange,
  showApprovalTokenInput,
  isClinicalExperience,
  skillId,
  dryrunDisabledReason,
}: DryRunPanelProps) {
  const readyFixtures = fixtures.filter((item) => item.status === "ready");

  return (
    <div className="space-y-6 px-6 py-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="text-sm font-medium text-foreground">试跑与发布</div>
          <p className="text-sm text-muted-foreground">
            先拿样例病例跑一遍草稿，再决定确认通过、继续修订，或进入发布。
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {approvedAt ? (
            <Badge variant="success">已确认：{formatTime(approvedAt)}</Badge>
          ) : (
            <Badge variant="warning">尚未确认</Badge>
          )}
          {isClinicalExperience ? <Badge variant="danger">发布后仍保留草稿</Badge> : null}
        </div>
      </div>

      {!readyFixtures.length ? (
        <Alert className="border-amber-200 bg-amber-50">
          <ShieldAlert className="h-4 w-4" />
          <AlertTitle>当前还没有可执行样例病例</AlertTitle>
          <AlertDescription>
            仓库里的样例病例目前仍是占位状态。页面会照常展示试跑位，但真正的试跑需要合规填充后的可用样例病例。
          </AlertDescription>
        </Alert>
      ) : null}

      <div className="grid gap-3 xl:grid-cols-2">
        {fixturesLoading ? (
          <div className="col-span-full rounded-2xl border border-border bg-[rgba(248,250,252,0.72)] px-4 py-12 text-center text-sm text-muted-foreground">
            <Loader2 className="mx-auto mb-3 h-4 w-4 animate-spin" />
            正在加载样例病例...
          </div>
        ) : fixtures.length ? (
          fixtures.map((fixture) => {
            const disabled = fixture.status !== "ready";
            const selected = selectedFixtureId === fixture.fixture_id;
            return (
              <button
                key={fixture.fixture_id}
                type="button"
                disabled={disabled}
                onClick={() => onSelectFixture(fixture.fixture_id)}
                className={[
                  "rounded-2xl border px-4 py-4 text-left transition-colors",
                  selected
                    ? "border-[rgba(8,145,178,0.3)] bg-[rgba(8,145,178,0.05)]"
                    : "border-border bg-white",
                  disabled && "cursor-not-allowed opacity-70",
                ].join(" ")}
              >
                <div className="mb-2 flex items-start justify-between gap-2">
                  <div>
                    <div className="text-sm font-medium text-foreground">{fixture.title}</div>
                    <div className="text-xs text-muted-foreground">{fixture.fixture_id}</div>
                  </div>
                  <Badge variant={fixture.status === "ready" ? "success" : "warning"}>
                    {fixture.status === "ready" ? "可用" : "占位"}
                  </Badge>
                </div>
                <div className="mb-2 flex flex-wrap gap-2">
                  <Badge variant="outline">{fixture.scenario_kind === "canonical_case" ? "标准样例" : "对抗样例"}</Badge>
                  <Badge variant="secondary">{fixture.category}</Badge>
                </div>
                <p className="text-sm leading-6 text-muted-foreground">{fixture.compliance_notice}</p>
              </button>
            );
          })
        ) : (
          <div className="col-span-full rounded-2xl border border-dashed border-border px-4 py-10 text-center text-sm text-muted-foreground">
            还没有样例病例元数据。
          </div>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <Button
          type="button"
          onClick={onRunDryrun}
          disabled={dryrunRunning || !selectedFixtureId || Boolean(dryrunDisabledReason)}
        >
          {dryrunRunning ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <FlaskConical className="mr-1 h-3.5 w-3.5" />}
          开始试跑
        </Button>
        {selectedFixtureId ? <Badge variant="info">样例病例：{selectedFixtureId}</Badge> : null}
        {dryrunDisabledReason ? (
          <span className="text-sm text-muted-foreground">{dryrunDisabledReason}</span>
        ) : null}
      </div>

      {dryrunError ? (
        <Alert variant="destructive">
          <ShieldAlert className="h-4 w-4" />
          <AlertTitle>试跑未完成</AlertTitle>
          <AlertDescription>{dryrunError}</AlertDescription>
        </Alert>
      ) : null}

      {dryrunResult ? (
        (() => {
          const effectiveStatus = dryrunDetail?.status ?? dryrunResult.status;
          const dryrunReady = dryrunDetail?.status === "success";
          const assertionGate = requiresMethodRunAssertion(methodType);
          const assertionPassed = methodRunAssertion?.status === "succeeded";
          const approveBlockedByAssertion = assertionGate && dryrunReady && !assertionPassed;
          const approveDisabled = approving
            || !dryrunResult.run_id
            || Boolean(approvedAt)
            || !dryrunReady
            || approveBlockedByAssertion;
          const dryrunTerminal = Boolean(
            dryrunDetail
            && (dryrunDetail.status === "success"
              || dryrunDetail.status === "failed"
              || dryrunDetail.status === "blocked"
              || dryrunDetail.status === "partial_failed"
              || dryrunDetail.status === "cancelled"),
          );
          const statusBadgeVariant = dryrunReady
            ? "success"
            : dryrunTerminal
              ? "warning"
              : "info";
          return (
            <div className="space-y-3 rounded-2xl border border-border bg-[rgba(248,250,252,0.72)] p-4">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={statusBadgeVariant}>状态：{runStatusLabel(effectiveStatus)}</Badge>
                <Badge variant="outline">{dryrunResult.findings_count} 条结果</Badge>
                <Badge variant="outline">{runPurposeLabel(dryrunResult.run_purpose)}</Badge>
              </div>

              {!dryrunTerminal ? (
                <div className="flex items-center gap-2 text-sm text-muted-foreground">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  <span>试跑执行中，请稍候...</span>
                </div>
              ) : null}

              <FindingsPreview detail={dryrunDetail} />
              {assertionGate ? (
                <MethodRunAssertionPanel assertion={methodRunAssertion ?? dryrunResult.method_run_assertion} />
              ) : null}

              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  onClick={onApprove}
                  disabled={approveDisabled}
                >
                  {approving ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <ClipboardCheck className="mr-1 h-3.5 w-3.5" />}
                  确认试跑通过
                </Button>
                <Button type="button" variant="outline" onClick={onReject}>
                  返回修订
                </Button>
                {!dryrunReady && !approvedAt ? (
                  <span className="text-sm text-muted-foreground">
                    {dryrunTerminal ? "试跑未成功，无法确认通过" : "试跑成功后才能确认通过"}
                  </span>
                ) : approveBlockedByAssertion ? (
                  <span className="text-sm text-muted-foreground">
                    试跑判定未通过，需先补证据或修订后重跑
                  </span>
                ) : null}
              </div>
            </div>
          );
        })()
      ) : null}

      <div className="rounded-2xl border border-border bg-white p-5">
        <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="text-sm font-medium text-foreground">发布设置</div>
            <p className="text-sm text-muted-foreground">
              发布前会检查试跑是否已确认通过。经验性草稿即使点击发布，也只会保留在草稿路径。
            </p>
          </div>
          {publishDisabledReason ? <Badge variant="warning">暂不可发布</Badge> : <Badge variant="success">可尝试发布</Badge>}
        </div>

        <div className="grid gap-4 xl:grid-cols-[220px_minmax(0,1fr)]">
          <div className="space-y-2">
            <label className="text-sm font-medium text-foreground">方法版本</label>
            <Input
              value={methodVersion}
              onChange={(event) => onMethodVersionChange(event.target.value)}
              placeholder="1.0.0"
            />
          </div>
          <div className="space-y-2">
            <label className="text-sm font-medium text-foreground">发布备注</label>
            <Textarea
              value={releaseNote}
              onChange={(event) => onReleaseNoteChange(event.target.value)}
              className="min-h-[92px] rounded-2xl bg-[rgba(248,250,252,0.72)]"
              placeholder="本次方法版本的说明，可选"
            />
          </div>
        </div>

        {showApprovalTokenInput ? (
          <div className="mt-4 rounded-2xl border border-amber-200 bg-amber-50 p-4">
            <div className="mb-2 text-sm font-medium text-foreground">需要发布授权令牌</div>
            <p className="mb-3 text-sm leading-6 text-muted-foreground">
              当前方法处于受限状态。请在原页面粘贴授权令牌后重试，不需要跳去单独告警页。
            </p>
            <Input
              value={approvalTokenId}
              onChange={(event) => onApprovalTokenIdChange(event.target.value)}
              placeholder="粘贴发布授权令牌"
            />
          </div>
        ) : null}

        <div className="mt-4 flex flex-wrap items-center gap-3">
          <Button type="button" onClick={onPublish} disabled={publishing || Boolean(publishDisabledReason)}>
            {publishing ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <Sparkles className="mr-1 h-3.5 w-3.5" />}
            发布
          </Button>
          {publishDisabledReason ? (
            <span className="text-sm text-muted-foreground">{publishDisabledReason}</span>
          ) : null}
        </div>

        {publishError ? (
          <Alert variant="destructive" className="mt-4">
            <ShieldAlert className="h-4 w-4" />
            <AlertTitle>发布未完成</AlertTitle>
            <AlertDescription>{publishError}</AlertDescription>
          </Alert>
        ) : null}

        {publishOutcome ? (
          <Alert className="mt-4 border-emerald-200 bg-emerald-50">
            <Sparkles className="h-4 w-4" />
            <AlertTitle>
              {publishOutcome.status === "published" ? "已发布到生产路径" : "已保留为草稿"}
            </AlertTitle>
            <AlertDescription>
              {publishOutcome.status === "published"
                ? "当前方法已经成为正式已发布版本。"
                : "当前方法已经成功完成发布动作，但仍保留为草稿，可继续试跑和修订，不会进入生产。"}
              {skillId ? (
                <div className="pt-2">
                  <Link
                    href={`/skill-studio/chart/${skillId}?returnTo=/admin/skills/nl-author`}
                    className="text-sm font-medium text-primary underline-offset-4 hover:underline"
                  >
                    打开对应方法工作台
                  </Link>
                </div>
              ) : null}
            </AlertDescription>
          </Alert>
        ) : null}
      </div>
    </div>
  );
}
