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
  // Page-level reason why the Dry-run button must stay disabled (e.g. no
  // persisted draft because the review_type isn't supported by NL authoring
  // v1). null when dry-run is allowed.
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

function FindingsPreview({ detail }: { detail: ReviewDetail | null }) {
  if (!detail) {
    return null;
  }

  const doctorItems = detail.doctor_report?.items ?? [];
  const findings = detail.findings ?? [];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        <Badge variant="info">run_id: {detail.run_id}</Badge>
        <Badge variant={detail.final_outcome === "blocked" ? "warning" : "success"}>
          {detail.final_outcome || detail.status}
        </Badge>
        <Badge variant="outline">{findings.length} 条 finding</Badge>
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
          body: item.reasoning_path || item.recommendation || "已生成 finding",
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

  return (
    <div className="rounded-2xl border border-border bg-white p-4">
      <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="text-sm font-medium text-foreground">Method Run Assertion</div>
          <p className="mt-1 text-sm leading-6 text-muted-foreground">
            聚合 dry-run 状态、证据覆盖、fallback 与 LLM 调用摘要，作为 medication_analysis approve gate 的依据。
          </p>
        </div>
        <Badge variant={passed ? "success" : waiting ? "info" : "warning"}>
          {passed ? "assertion passed" : waiting ? "等待完成" : "assertion blocked"}
        </Badge>
      </div>

      <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
        <Badge variant="outline">findings: {assertion.finding_count}</Badge>
        <Badge variant="outline">evidence: {assertion.evidence_link_count}</Badge>
        <Badge variant={assertion.findings_without_patient_evidence_count ? "warning" : "success"}>
          病例证据缺口: {assertion.findings_without_patient_evidence_count}
        </Badge>
        <Badge variant={assertion.findings_without_required_knowledge_evidence_count ? "warning" : "success"}>
          知识证据缺口: {assertion.findings_without_required_knowledge_evidence_count}
        </Badge>
        <Badge variant={assertion.fallback_only ? "warning" : "success"}>
          fallback_only: {assertion.fallback_only ? "yes" : "no"}
        </Badge>
        <Badge variant={assertion.budget_exceeded ? "warning" : "success"}>
          budget: {assertion.budget_exceeded ? "exceeded" : "ok"}
        </Badge>
        <Badge variant="outline">LLM calls: {assertion.llm_call_count_actual ?? "-"}</Badge>
        <Badge variant="outline">attempts: {assertion.llm_attempt_count_actual ?? "-"}</Badge>
      </div>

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
          <div className="text-sm font-medium text-foreground">Dry-run 与发布</div>
          <p className="text-sm text-muted-foreground">
            先拿 fixture 跑一遍 draft，再决定 approve、继续修订，或进入 publish。
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {approvedAt ? (
            <Badge variant="success">已 approve: {formatTime(approvedAt)}</Badge>
          ) : (
            <Badge variant="warning">尚未 approve</Badge>
          )}
          {isClinicalExperience ? <Badge variant="danger">发布后保留 draft_only</Badge> : null}
        </div>
      </div>

      {!readyFixtures.length ? (
        <Alert className="border-amber-200 bg-amber-50">
          <ShieldAlert className="h-4 w-4" />
          <AlertTitle>当前还没有可执行 fixture</AlertTitle>
          <AlertDescription>
            仓库里的 fixture 目前仍是占位状态。页面会照常展示试跑位，但真正的 dry-run 需要合规填充后的 ready fixture。
          </AlertDescription>
        </Alert>
      ) : null}

      <div className="grid gap-3 xl:grid-cols-2">
        {fixturesLoading ? (
          <div className="col-span-full rounded-2xl border border-border bg-[rgba(248,250,252,0.72)] px-4 py-12 text-center text-sm text-muted-foreground">
            <Loader2 className="mx-auto mb-3 h-4 w-4 animate-spin" />
            正在加载 fixtures...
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
                    {fixture.status === "ready" ? "ready" : "placeholder"}
                  </Badge>
                </div>
                <div className="mb-2 flex flex-wrap gap-2">
                  <Badge variant="outline">{fixture.scenario_kind}</Badge>
                  <Badge variant="secondary">{fixture.category}</Badge>
                </div>
                <p className="text-sm leading-6 text-muted-foreground">{fixture.compliance_notice}</p>
              </button>
            );
          })
        ) : (
          <div className="col-span-full rounded-2xl border border-dashed border-border px-4 py-10 text-center text-sm text-muted-foreground">
            还没有 fixture 元数据。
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
        {selectedFixtureId ? <Badge variant="info">fixture: {selectedFixtureId}</Badge> : null}
        {dryrunDisabledReason ? (
          <span className="text-sm text-muted-foreground">{dryrunDisabledReason}</span>
        ) : null}
      </div>

      {dryrunError ? (
        <Alert variant="destructive">
          <ShieldAlert className="h-4 w-4" />
          <AlertTitle>Dry-run 未完成</AlertTitle>
          <AlertDescription>{dryrunError}</AlertDescription>
        </Alert>
      ) : null}

      {dryrunResult ? (
        (() => {
          const effectiveStatus = dryrunDetail?.status ?? dryrunResult.status;
          const dryrunReady = dryrunDetail?.status === "success";
          const medicationAnalysisGate = methodType === "medication_analysis_case_review";
          const assertionPassed = methodRunAssertion?.status === "succeeded";
          const approveBlockedByAssertion = medicationAnalysisGate && dryrunReady && !assertionPassed;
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
                <Badge variant={statusBadgeVariant}>状态：{effectiveStatus}</Badge>
                <Badge variant="outline">{dryrunResult.findings_count} 条结果</Badge>
                <Badge variant="outline">{dryrunResult.run_purpose}</Badge>
              </div>

              {!dryrunTerminal ? (
                <div className="flex items-center gap-2 text-sm text-muted-foreground">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  <span>试跑执行中，请稍候...</span>
                </div>
              ) : null}

              <FindingsPreview detail={dryrunDetail} />
              {medicationAnalysisGate ? (
                <MethodRunAssertionPanel assertion={methodRunAssertion ?? dryrunResult.method_run_assertion} />
              ) : null}

              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  onClick={onApprove}
                  disabled={approveDisabled}
                >
                  {approving ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <ClipboardCheck className="mr-1 h-3.5 w-3.5" />}
                  Approve 试跑
                </Button>
                <Button type="button" variant="outline" onClick={onReject}>
                  返回修订
                </Button>
                {!dryrunReady && !approvedAt ? (
                  <span className="text-sm text-muted-foreground">
                    {dryrunTerminal ? "试跑未成功，无法 approve" : "试跑成功后才能 approve"}
                  </span>
                ) : approveBlockedByAssertion ? (
                  <span className="text-sm text-muted-foreground">
                    method_run_assertion 未通过，需先补证据或修订后重跑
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
              发布前会检查 dry-run approval。`clinical_experience` 即使点击发布，也会返回成功态 `draft_only`。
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
            <div className="mb-2 text-sm font-medium text-foreground">需要 approval token</div>
            <p className="mb-3 text-sm leading-6 text-muted-foreground">
              当前 skill 处于 restricted 状态。请在原页面粘贴 `approval_token_id` 后重试，不需要跳去单独告警页。
            </p>
            <Input
              value={approvalTokenId}
              onChange={(event) => onApprovalTokenIdChange(event.target.value)}
              placeholder="粘贴 approval_token_id"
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
              {publishOutcome.status === "published" ? "已发布到生产路径" : "已保留为 draft_only"}
            </AlertTitle>
            <AlertDescription>
              {publishOutcome.status === "published"
                ? "当前方法已经成为正式已发布版本。"
                : "当前方法已经成功完成发布动作，但仍保留为 draft，可继续试跑和修订，不会进入生产。"}
              {skillId ? (
                <div className="pt-2">
                  <Link
                    href={`/skill-studio/chart/${skillId}?returnTo=/admin/skills/nl-author`}
                    className="text-sm font-medium text-primary underline-offset-4 hover:underline"
                  >
                    打开对应 skill 工作台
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
