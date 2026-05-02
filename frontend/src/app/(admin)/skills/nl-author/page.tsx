"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { ArrowRight, BookOpenCheck, FlaskConical, Sparkles, Wand2 } from "lucide-react";
import { toast } from "sonner";
import {
  ApiRequestError,
  getReviewDetail,
  type KbDocument,
  type RunStatus,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import NLInputPanel from "./components/NLInputPanel";
import SourceBinder from "./components/SourceBinder";
import PreviewPanel from "./components/PreviewPanel";
import MethodReadinessPanel from "./components/MethodReadinessPanel";
import WarningsPanel from "./components/WarningsPanel";
import RevisionPanel from "./components/RevisionPanel";
import ReviewTypeSelector from "./components/ReviewTypeSelector";
import DryRunPanel from "./components/DryRunPanel";
import {
  approveSkillNormalizerDryrun,
  dryrunSkillNormalization,
  getSkillNormalizerDryrunAssertion,
  listSkillNormalizerFixtures,
  previewSkillNormalization,
  publishSkillNormalization,
  reviseSkillNormalization,
} from "@/lib/api/skill_normalizer";
import {
  ASSERTION_BLOCK_REASON_COPY,
  type NlAllowedReviewType,
  type SkillNormalizerDryRunResponse,
  type SkillNormalizerFixtureMeta,
  type SkillNormalizerMethodRunAssertion,
  type SkillNormalizerPreviewResponse,
  type SkillNormalizerPublishResponse,
  type SkillNormalizerSourceSpec,
} from "./types";

const DEFAULT_SOURCE: SkillNormalizerSourceSpec = {
  type: "guideline_doc",
  doc_ids: [],
};

const TERMINAL_DRYRUN_STATUSES: ReadonlySet<RunStatus> = new Set<RunStatus>([
  "success",
  "failed",
  "blocked",
  "partial_failed",
  "cancelled",
]);

const DRYRUN_POLL_INTERVAL_MS = 2000;
const DRYRUN_POLL_TIMEOUT_MS = 10 * 60 * 1000; // hard cap so a stuck queued row eventually surfaces in the UI
const DRYRUN_POLL_TRANSIENT_MAX_ATTEMPTS = 5; // after this many consecutive transient errors we give up

function readApiErrorCode(error: unknown): string | null {
  if (!(error instanceof ApiRequestError)) {
    return null;
  }
  return error.error_code || error.detail || error.message || null;
}

function describePublishBlock(preview: SkillNormalizerPreviewResponse | null, reviewTypeDirty: boolean, reviewTypeValue: string, assertion: SkillNormalizerMethodRunAssertion | null, approvedAt: string | null, methodVersion: string, showApprovalTokenInput: boolean, approvalTokenId: string, publishOutcome: SkillNormalizerPublishResponse | null): string | null {
  if (publishOutcome?.status === "published") {
    return "当前版本已经发布完成";
  }
  if (!preview) {
    return "请先生成 preview";
  }
  if (!preview.draft_id) {
    return "当前 preview 尚未持久化为 draft";
  }
  if (reviewTypeDirty || ((preview.review_type_source === "candidate_pending_confirmation" || preview.review_type_source === "undetermined") && !reviewTypeValue)) {
    return "方法类型或领域变体变化后需先重新生成 preview";
  }
  if (!preview.publishable) {
    return "当前 preview 仍有阻断项，需先修订";
  }
  if (!approvedAt) {
    if (preview.method_readiness.method_type === "medication_analysis_case_review" && assertion?.status === "failed") {
      const primaryReason = assertion.blocking_reasons[0]
        ? (ASSERTION_BLOCK_REASON_COPY[assertion.blocking_reasons[0]] ?? assertion.blocking_reasons[0])
        : "未知阻断原因";
      return `method_run_assertion 未通过：${primaryReason}`;
    }
    return "请先完成 dry-run 并 approve";
  }
  if (!methodVersion.trim()) {
    return "请填写方法版本";
  }
  if (showApprovalTokenInput && !approvalTokenId.trim()) {
    return "当前发布受限，请先填写 approval token";
  }
  return null;
}

function getPrimaryReviewTypeValue(preview: SkillNormalizerPreviewResponse): NlAllowedReviewType | "" {
  return (
    preview.method_readiness.domain_variant
    ?? preview.method_readiness.method_type
    ?? preview.applicable_review_type
    ?? preview.candidate_review_types[0]
    ?? ""
  );
}

function describeDryrunBlock(preview: SkillNormalizerPreviewResponse | null, reviewTypeDirty: boolean): string | null {
  if (!preview) {
    return "请先生成 preview";
  }
  if (reviewTypeDirty) {
    return "方法类型或领域变体已改动，需先重新生成 preview";
  }
  if (preview.draft_id) {
    return null;
  }

  const readiness = preview.method_readiness;
  if (readiness.publish_gate === "after_dryrun") {
    return "当前方法类型需要先生成可试跑 draft";
  }
  if (readiness.publish_gate === "never") {
    return readiness.publish_blocked_reason === "method_type_not_confirmed"
      ? "请先确认方法类型并重新生成 preview"
      : "当前方法类型尚未开放 dry-run";
  }
  return "当前 preview 尚未持久化为 draft，暂不能试跑";
}

export default function NLAuthoringPage() {
  const [nlDescription, setNlDescription] = useState("");
  const [source, setSource] = useState<SkillNormalizerSourceSpec>(DEFAULT_SOURCE);
  const [selectedDocs, setSelectedDocs] = useState<KbDocument[]>([]);

  const [previewResponse, setPreviewResponse] = useState<SkillNormalizerPreviewResponse | null>(null);
  const [previousPreview, setPreviousPreview] = useState<SkillNormalizerPreviewResponse | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);

  const [reviewTypeValue, setReviewTypeValue] = useState<NlAllowedReviewType | "">("");
  const [reviewTypeDirty, setReviewTypeDirty] = useState(false);

  const [fixtures, setFixtures] = useState<SkillNormalizerFixtureMeta[]>([]);
  const [fixturesLoading, setFixturesLoading] = useState(false);
  const [selectedFixtureId, setSelectedFixtureId] = useState("");

  const [dryrunLoading, setDryrunLoading] = useState(false);
  const [dryrunError, setDryrunError] = useState<string | null>(null);
  const [dryrunResult, setDryrunResult] = useState<SkillNormalizerDryRunResponse | null>(null);
  const [dryrunDetail, setDryrunDetail] = useState<Awaited<ReturnType<typeof getReviewDetail>> | null>(null);
  const [methodRunAssertion, setMethodRunAssertion] = useState<SkillNormalizerMethodRunAssertion | null>(null);
  const [approveLoading, setApproveLoading] = useState(false);
  const [approvedAt, setApprovedAt] = useState<string | null>(null);

  const [methodVersion, setMethodVersion] = useState("1.0.0");
  const [releaseNote, setReleaseNote] = useState("");
  const [publishLoading, setPublishLoading] = useState(false);
  const [publishError, setPublishError] = useState<string | null>(null);
  const [publishOutcome, setPublishOutcome] = useState<SkillNormalizerPublishResponse | null>(null);
  const [showApprovalTokenInput, setShowApprovalTokenInput] = useState(false);
  const [approvalTokenId, setApprovalTokenId] = useState("");

  const pollAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      pollAbortRef.current?.abort();
      pollAbortRef.current = null;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function loadFixtures() {
      setFixturesLoading(true);
      try {
        const result = await listSkillNormalizerFixtures();
        if (!cancelled) {
          setFixtures(result);
          const firstReady = result.find((item) => item.status === "ready");
          if (firstReady) {
            setSelectedFixtureId(firstReady.fixture_id);
          }
        }
      } catch (error) {
        if (!cancelled) {
          toast.error(error instanceof Error ? error.message : "加载 fixtures 失败");
        }
      } finally {
        if (!cancelled) {
          setFixturesLoading(false);
        }
      }
    }

    void loadFixtures();
    return () => {
      cancelled = true;
    };
  }, []);

  function resetDownstreamState() {
    pollAbortRef.current?.abort();
    pollAbortRef.current = null;
    setDryrunError(null);
    setDryrunResult(null);
    setDryrunDetail(null);
    setMethodRunAssertion(null);
    setApprovedAt(null);
    setPublishError(null);
    setPublishOutcome(null);
    setShowApprovalTokenInput(false);
    setApprovalTokenId("");
  }

  function syncPreviewState(next: SkillNormalizerPreviewResponse, preservePrevious: boolean) {
    if (preservePrevious && previewResponse) {
      setPreviousPreview(previewResponse);
    }
    if (!preservePrevious) {
      setPreviousPreview(null);
    }
    setPreviewResponse(next);
    const nextReviewType = getPrimaryReviewTypeValue(next);
    setReviewTypeValue(nextReviewType);
    setReviewTypeDirty(false);
    resetDownstreamState();
  }

  async function handleGeneratePreview() {
    setPreviewLoading(true);
    setPreviewError(null);
    try {
      const result = await previewSkillNormalization({
        nl_description: nlDescription,
        source,
        applicable_review_type_hint: reviewTypeValue || undefined,
      });
      syncPreviewState(result, Boolean(previewResponse));
      toast.success("Preview 已生成");
    } catch (error) {
      const message = error instanceof Error ? error.message : "生成 preview 失败";
      setPreviewError(message);
      toast.error(message);
    } finally {
      setPreviewLoading(false);
    }
  }

  async function handleRevise() {
    if (!previewResponse?.draft_id) {
      return;
    }
    setPreviewLoading(true);
    setPreviewError(null);
    try {
      const result = await reviseSkillNormalization({
        draft_id: previewResponse.draft_id,
        revised_nl: nlDescription,
        applicable_review_type_hint: reviewTypeValue || undefined,
      });
      syncPreviewState(result, true);
      toast.success("Draft 已按新的描述重新生成");
    } catch (error) {
      const message = error instanceof Error ? error.message : "重新生成失败";
      setPreviewError(message);
      toast.error(message);
    } finally {
      setPreviewLoading(false);
    }
  }

  async function handleRunDryrun() {
    if (!previewResponse?.draft_id || !selectedFixtureId) {
      return;
    }
    const draftId = previewResponse.draft_id;
    pollAbortRef.current?.abort();
    const controller = new AbortController();
    pollAbortRef.current = controller;

    setDryrunLoading(true);
    setDryrunError(null);
    setDryrunResult(null);
    setDryrunDetail(null);
    setMethodRunAssertion(null);
    setApprovedAt(null);
    setPublishOutcome(null);
    try {
      const result = await dryrunSkillNormalization({
        draft_version_id: draftId,
        fixture_id: selectedFixtureId,
        stream: false,
      });
      if (controller.signal.aborted) {
        return;
      }
      setDryrunResult(result);
      setMethodRunAssertion(result.method_run_assertion);
      toast.info("Dry-run 已入队，正在等待执行...");

      let terminalDetail: Awaited<ReturnType<typeof getReviewDetail>> | null = null;
      let pollFailureMessage: string | null = null;
      let consecutiveTransientErrors = 0;
      const pollDeadline = Date.now() + DRYRUN_POLL_TIMEOUT_MS;
      while (!controller.signal.aborted) {
        if (Date.now() > pollDeadline) {
          pollFailureMessage = "试跑等待超时（>10 分钟），请到运行详情页排查 worker。";
          break;
        }
        try {
          const detail = await getReviewDetail(result.run_id);
          if (controller.signal.aborted) {
            return;
          }
          setDryrunDetail(detail);
          consecutiveTransientErrors = 0;
          if (TERMINAL_DRYRUN_STATUSES.has(detail.status)) {
            terminalDetail = detail;
            break;
          }
        } catch (error) {
          // 4xx (other than 408/429) is permanent — auth/route mismatch won't
          // recover by retrying. Surface immediately so the user isn't watching
          // a forever-spinning UI.
          if (error instanceof ApiRequestError) {
            const status = error.status;
            const transient = status === 408 || status === 429 || status >= 500;
            if (!transient) {
              pollFailureMessage = error.detail || error.message || `试跑状态查询失败 (HTTP ${status})`;
              break;
            }
          }
          consecutiveTransientErrors += 1;
          if (consecutiveTransientErrors >= DRYRUN_POLL_TRANSIENT_MAX_ATTEMPTS) {
            pollFailureMessage = error instanceof Error
              ? `试跑状态查询连续失败：${error.message}`
              : "试跑状态查询连续失败";
            break;
          }
        }
        await new Promise<void>((resolve) => {
          const timer = setTimeout(resolve, DRYRUN_POLL_INTERVAL_MS);
          controller.signal.addEventListener(
            "abort",
            () => {
              clearTimeout(timer);
              resolve();
            },
            { once: true },
          );
        });
      }

      if (controller.signal.aborted) {
        return;
      }
      if (pollFailureMessage) {
        setDryrunError(pollFailureMessage);
        toast.error(pollFailureMessage);
      } else if (terminalDetail) {
        if (terminalDetail.status === "success") {
          toast.success("Dry-run 已完成");
        } else {
          toast.error(`Dry-run 终止：${terminalDetail.status}`);
        }
        try {
          const assertion = await getSkillNormalizerDryrunAssertion({
            draft_version_id: draftId,
            run_id: result.run_id,
          });
          if (!controller.signal.aborted) {
            setMethodRunAssertion(assertion);
          }
        } catch (error) {
          const message = error instanceof Error ? error.message : "读取 dry-run assertion 失败";
          setDryrunError(message);
          toast.error(message);
        }
      }
    } catch (error) {
      if (controller.signal.aborted) {
        return;
      }
      const message = error instanceof Error ? error.message : "Dry-run 失败";
      setDryrunError(message);
      toast.error(message);
    } finally {
      if (!controller.signal.aborted) {
        setDryrunLoading(false);
      }
      if (pollAbortRef.current === controller) {
        pollAbortRef.current = null;
      }
    }
  }

  async function handleApproveDryrun() {
    if (!previewResponse?.draft_id || !dryrunResult?.run_id) {
      return;
    }
    setApproveLoading(true);
    setPublishOutcome(null);
    try {
      const result = await approveSkillNormalizerDryrun({
        draft_version_id: previewResponse.draft_id,
        run_id: dryrunResult.run_id,
      });
      setApprovedAt(result.approved_at);
      toast.success("Dry-run 已 approve");
    } catch (error) {
      const message = error instanceof Error ? error.message : "Approve 失败";
      setDryrunError(message);
      toast.error(message);
    } finally {
      setApproveLoading(false);
    }
  }

  async function handlePublish() {
    if (!previewResponse?.draft_id) {
      return;
    }
    setPublishLoading(true);
    setPublishError(null);
    setPublishOutcome(null);
    try {
      const result = await publishSkillNormalization({
        draft_id: previewResponse.draft_id,
        method_version: methodVersion.trim(),
        release_note: releaseNote.trim() || undefined,
        approval_token_id: approvalTokenId.trim() || undefined,
      });
      setPublishOutcome(result);
      setShowApprovalTokenInput(false);
      if (result.status === "published") {
        toast.success("方法已发布");
      } else {
        toast.success("方法保留为 draft，可继续试跑与修订");
      }
    } catch (error) {
      const code = readApiErrorCode(error);
      const message = error instanceof Error ? error.message : "发布失败";
      if (code === "publish_restricted_requires_approval_token") {
        setShowApprovalTokenInput(true);
        setPublishError("当前 skill 处于 restricted 状态，请粘贴 approval token 后在原页重试。");
        toast.error("需要 approval token 才能继续发布");
      } else {
        setPublishError(message);
        toast.error(message);
      }
    } finally {
      setPublishLoading(false);
    }
  }

  function handleReviewTypeChange(value: NlAllowedReviewType) {
    const baseValue = previewResponse ? getPrimaryReviewTypeValue(previewResponse) : "";
    setReviewTypeValue(value);
    setReviewTypeDirty(
      value !== baseValue
      || previewResponse?.review_type_source === "candidate_pending_confirmation"
      || previewResponse?.review_type_source === "undetermined",
    );
    setPublishOutcome(null);
  }

  const canGeneratePreview = nlDescription.trim().length > 0 && (
    source.type === "clinical_experience" || source.doc_ids.length > 0
  );

  const dryrunDisabledReason = describeDryrunBlock(previewResponse, reviewTypeDirty);
  // Defensive dedupe for the Phase 1 contract: method_readiness.warnings is
  // the primary source if a future backend response repeats the same code in
  // the legacy preview.warnings array.
  const readinessWarningCodes = new Set(
    previewResponse?.method_readiness.warnings.map((warning) => warning.code) ?? [],
  );
  const compatibilityWarnings = previewResponse
    ? previewResponse.warnings.filter((warning) => !readinessWarningCodes.has(warning.code))
    : [];

  const publishDisabledReason = describePublishBlock(
    previewResponse,
    reviewTypeDirty,
    reviewTypeValue,
    methodRunAssertion,
    approvedAt,
    methodVersion,
    showApprovalTokenInput,
    approvalTokenId,
    publishOutcome,
  );

  return (
    <>
      <Header
        fixed
        breadcrumbs={[
          { label: "创作中心", href: "/skill-studio" },
          { label: "NL 临床方法创作" },
        ]}
      >
        <Button variant="outline" size="sm" asChild>
          <Link href="/skill-studio">
            返回创作中心
          </Link>
        </Button>
      </Header>

      <Main className="space-y-6">
        <div className="overflow-hidden rounded-[28px] border border-[rgba(8,145,178,0.15)] bg-[linear-gradient(135deg,rgba(8,145,178,0.12),rgba(255,255,255,0.92)_42%,rgba(14,165,233,0.06))] p-6 shadow-sm">
          <div className="flex flex-col gap-5 xl:flex-row xl:items-end xl:justify-between">
            <div className="max-w-3xl space-y-3">
              <div className="flex flex-wrap gap-2">
                <Badge variant="info">Phase 1 主作者路径</Badge>
                <Badge variant="secondary">Preview / Revise / Dry-run / Publish</Badge>
              </div>
              <div>
                <h1 className="text-2xl font-semibold tracking-tight text-foreground">临床 Method 创建</h1>
                <p className="mt-2 text-sm leading-7 text-muted-foreground">
                  用自然语言生成可 dry-run、可证据审计的临床方法草稿。
                  Phase 1 以方法类型和领域变体为主语义，旧 review type 只作为兼容别名。
                </p>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-2xl border border-white/70 bg-white/80 px-4 py-3 backdrop-blur">
                <div className="mb-1 flex items-center gap-2 text-xs font-medium uppercase tracking-[0.12em] text-muted-foreground">
                  <Wand2 className="h-3.5 w-3.5 text-primary" />
                  Draft
                </div>
                <div className="text-sm font-medium text-foreground">{previewResponse?.draft_id ? "已生成" : "未开始"}</div>
              </div>
              <div className="rounded-2xl border border-white/70 bg-white/80 px-4 py-3 backdrop-blur">
                <div className="mb-1 flex items-center gap-2 text-xs font-medium uppercase tracking-[0.12em] text-muted-foreground">
                  <FlaskConical className="h-3.5 w-3.5 text-primary" />
                  Dry-run
                </div>
                <div className="text-sm font-medium text-foreground">{approvedAt ? "已 approve" : (dryrunDetail?.status ?? dryrunResult?.status ?? "未执行")}</div>
              </div>
              <div className="rounded-2xl border border-white/70 bg-white/80 px-4 py-3 backdrop-blur">
                <div className="mb-1 flex items-center gap-2 text-xs font-medium uppercase tracking-[0.12em] text-muted-foreground">
                  <Sparkles className="h-3.5 w-3.5 text-primary" />
                  Publish
                </div>
                <div className="text-sm font-medium text-foreground">{publishOutcome?.status ?? "待发布"}</div>
              </div>
            </div>
          </div>

          <div className="mt-5 flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
            <span className="rounded-full bg-white/80 px-3 py-1">写 NL</span>
            <ArrowRight className="h-3.5 w-3.5" />
            <span className="rounded-full bg-white/80 px-3 py-1">绑来源</span>
            <ArrowRight className="h-3.5 w-3.5" />
            <span className="rounded-full bg-white/80 px-3 py-1">看 preview</span>
            <ArrowRight className="h-3.5 w-3.5" />
            <span className="rounded-full bg-white/80 px-3 py-1">dry-run</span>
            <ArrowRight className="h-3.5 w-3.5" />
            <span className="rounded-full bg-white/80 px-3 py-1">approve / publish</span>
          </div>
        </div>

        {previewError ? (
          <Alert variant="destructive">
            <AlertTitle>当前操作没有完成</AlertTitle>
            <AlertDescription>{previewError}</AlertDescription>
          </Alert>
        ) : null}

        <div className="grid gap-6 xl:grid-cols-[minmax(0,1.05fr)_minmax(0,0.95fr)]">
          <div className="space-y-6">
            <PageSectionCard
              title="1. 输入 NL 方法描述"
              description="先写目标、适用人群、判断标准和输出要求。"
              action={
                <Button onClick={() => void handleGeneratePreview()} disabled={!canGeneratePreview || previewLoading}>
                  {previewLoading ? "生成中..." : "生成 Preview"}
                </Button>
              }
            >
              <NLInputPanel value={nlDescription} onChange={setNlDescription} disabled={previewLoading} />
            </PageSectionCard>

            <PageSectionCard
              title="2. 绑定来源"
              description="正式来源需要选择 KB 文档；经验性草稿则直接进入 draft-only 语义。"
            >
              <SourceBinder
                value={source}
                selectedDocs={selectedDocs}
                onChange={(nextValue, nextDocs) => {
                  setSource(nextValue);
                  setSelectedDocs(nextDocs);
                  setPreviewError(null);
                  setPublishOutcome(null);
                }}
                disabled={previewLoading}
              />
            </PageSectionCard>

            {previewResponse ? (
              <PageSectionCard
                title="3. 修订"
                description="改描述、改方法类型或领域变体后，都要重新生成才能继续发布。"
              >
                <RevisionPanel
                  value={nlDescription}
                  onChange={setNlDescription}
                  onRevise={() => void handleRevise()}
                  submitting={previewLoading}
                  reviewTypeDirty={reviewTypeDirty}
                  currentPreview={previewResponse.preview}
                  previousPreview={previousPreview?.preview ?? null}
                />
              </PageSectionCard>
            ) : null}
          </div>

          <div className="space-y-6">
            {previewResponse ? (
              <>
                <PageSectionCard
                  title="Preview"
                  description="从医生视角审阅触发条件、判断要点和证据要求。"
                  action={
                    <div className="flex flex-wrap gap-2">
                      <Badge variant={previewResponse.publishable ? "success" : "warning"}>
                        {previewResponse.publishable ? "publishable" : "需继续修订"}
                      </Badge>
                      {previewResponse.skill_id ? <Badge variant="outline">skill: {previewResponse.skill_id.slice(0, 8)}</Badge> : null}
                    </div>
                  }
                >
                  <PreviewPanel preview={previewResponse.preview} publishable={previewResponse.publishable} />
                </PageSectionCard>

                <PageSectionCard
                  title="Method Readiness"
                  description="展示方法类型、领域变体、发布门禁和 readiness warnings。"
                >
                  <MethodReadinessPanel
                    readiness={previewResponse.method_readiness}
                    draftId={previewResponse.draft_id}
                  />
                </PageSectionCard>

                <PageSectionCard
                  title="方法类型确认"
                  description="作者可以确认或覆盖自动推断出的 method_type / domain_variant。"
                >
                  <ReviewTypeSelector
                    preview={previewResponse}
                    selectedValue={reviewTypeValue}
                    dirty={reviewTypeDirty}
                    onChange={handleReviewTypeChange}
                  />
                </PageSectionCard>

                <PageSectionCard
                  title="兼容 Warnings"
                  description="保留旧 preview.warnings 的展示；readiness warnings 已在 Method Readiness 中优先渲染。"
                >
                  <WarningsPanel warnings={compatibilityWarnings} publishable={previewResponse.publishable} />
                </PageSectionCard>

                <PageSectionCard
                  title="Dry-run 与发布"
                  description="先跑 fixture，再决定 approve、修订或发布。"
                >
                  <DryRunPanel
                    fixtures={fixtures}
                    fixturesLoading={fixturesLoading}
                    selectedFixtureId={selectedFixtureId}
                    onSelectFixture={setSelectedFixtureId}
                    onRunDryrun={() => void handleRunDryrun()}
                    dryrunRunning={dryrunLoading}
                    dryrunError={dryrunError}
                    dryrunResult={dryrunResult}
                    dryrunDetail={dryrunDetail}
                    methodRunAssertion={methodRunAssertion}
                    methodType={previewResponse.method_readiness.method_type}
                    approvedAt={approvedAt}
                    approving={approveLoading}
                    onApprove={() => void handleApproveDryrun()}
                    onReject={() => {
                      window.scrollTo({ top: 0, behavior: "smooth" });
                      setPublishOutcome(null);
                    }}
                    methodVersion={methodVersion}
                    onMethodVersionChange={setMethodVersion}
                    releaseNote={releaseNote}
                    onReleaseNoteChange={setReleaseNote}
                    onPublish={() => void handlePublish()}
                    publishing={publishLoading}
                    publishDisabledReason={publishDisabledReason}
                    publishError={publishError}
                    publishOutcome={publishOutcome}
                    approvalTokenId={approvalTokenId}
                    onApprovalTokenIdChange={setApprovalTokenId}
                    showApprovalTokenInput={showApprovalTokenInput}
                    isClinicalExperience={source.type === "clinical_experience"}
                    skillId={previewResponse.skill_id}
                    dryrunDisabledReason={dryrunDisabledReason}
                  />
                </PageSectionCard>
              </>
            ) : (
              <PageSectionCard
                title="右侧工作区"
                description="生成 preview 后，这里会逐步展开方法类型确认、readiness、dry-run 和 publish。"
              >
                <div className="px-6 py-12">
                  <div className="rounded-[28px] border border-dashed border-[rgba(8,145,178,0.22)] bg-[linear-gradient(180deg,rgba(248,250,252,0.9),rgba(255,255,255,0.96))] px-6 py-10 text-center">
                    <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-2xl bg-[rgba(8,145,178,0.08)]">
                      <BookOpenCheck className="h-6 w-6 text-primary" />
                    </div>
                    <h2 className="text-lg font-medium text-foreground">等待第一次 preview</h2>
                    <p className="mx-auto mt-2 max-w-xl text-sm leading-7 text-muted-foreground">
                      左侧填好 NL 描述并绑定来源后，点击“生成 Preview”。系统会创建 draft，
                      给出医生可读的预览结果，并继续开放 revise、dry-run 和 publish。
                    </p>
                  </div>
                </div>
              </PageSectionCard>
            )}
          </div>
        </div>
      </Main>
    </>
  );
}
