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
import { scrollPageTo } from "@/lib/page-scroll";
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
  listSkillNormalizerCapabilities,
  listSkillNormalizerFixtures,
  listSkillNormalizerMethodTypes,
  previewSkillNormalization,
  publishSkillNormalization,
  reviseSkillNormalization,
} from "@/lib/api/skill_normalizer";
import {
  ASSERTION_BLOCK_REASON_COPY,
  RUN_STATUS_COPY,
  requiresMethodRunAssertion,
  type NlAllowedReviewType,
  type SkillNormalizerCapabilityCatalogEntry,
  type SkillNormalizerDryRunResponse,
  type SkillNormalizerFixtureMeta,
  type SkillNormalizerMethodTypeRegistryEntry,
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

function describeNeverGateBlock(preview: SkillNormalizerPreviewResponse): string {
  const status = preview.method_readiness.support_status;
  if (status === "draft_only") {
    return "当前方法类型仅开放草稿预览，暂不能发布";
  }
  if (status === "planned") {
    return "当前方法类型已列入计划，当前版本暂未开放发布";
  }
  if (status === "planned_hybrid") {
    return "当前复合方法仍在规划中，暂未开放发布";
  }
  if (status === "candidate") {
    return "当前方法类型需要先确认或补充配置，暂不能发布";
  }
  return "当前方法类型暂未开放发布";
}

function describePublishBlock(preview: SkillNormalizerPreviewResponse | null, reviewTypeDirty: boolean, reviewTypeValue: string, assertion: SkillNormalizerMethodRunAssertion | null, approvedAt: string | null, methodVersion: string, showApprovalTokenInput: boolean, approvalTokenId: string, publishOutcome: SkillNormalizerPublishResponse | null): string | null {
  if (publishOutcome?.status === "published") {
    return "当前版本已经发布完成";
  }
  if (!preview) {
    return "请先生成预览";
  }
  if (reviewTypeDirty || ((preview.review_type_source === "candidate_pending_confirmation" || preview.review_type_source === "undetermined") && !reviewTypeValue)) {
    return "方法类型或领域路径变化后需先重新生成预览";
  }
  if (preview.method_readiness.publish_gate === "never") {
    return describeNeverGateBlock(preview);
  }
  if (!preview.draft_id) {
    return "当前预览尚未保存为草稿";
  }
  if (!preview.publishable) {
    return "当前预览仍有阻断项，需先修订";
  }
  if (!approvedAt) {
    if (requiresMethodRunAssertion(preview.method_readiness.method_type) && assertion?.status === "failed") {
      const primaryReason = assertion.blocking_reasons[0]
        ? (ASSERTION_BLOCK_REASON_COPY[assertion.blocking_reasons[0]] ?? assertion.blocking_reasons[0])
        : "未知阻断原因";
      return `试跑判定未通过：${primaryReason}`;
    }
    return "请先完成试跑并确认通过";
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

function previewHashEcho(preview: SkillNormalizerPreviewResponse | null) {
  const echo = preview?.hash_echo ?? {};
  return {
    catalog_hash_at_preview: echo.catalog_hash ?? null,
    facts_contract_id_at_preview: echo.facts_contract_id ?? null,
    report_template_id_at_preview: echo.report_template_id ?? null,
    method_compile_hash_at_preview: echo.method_compile_hash ?? null,
  };
}

function describeDryrunBlock(preview: SkillNormalizerPreviewResponse | null, reviewTypeDirty: boolean): string | null {
  if (!preview) {
    return "请先生成预览";
  }
  if (reviewTypeDirty) {
    return "方法类型或领域路径已改动，需先重新生成预览";
  }
  if (preview.draft_id) {
    return null;
  }

  const readiness = preview.method_readiness;
  if (readiness.support_status === "draft_only") {
    return "当前方法类型仍处于草稿模式，可以生成预览，但暂不支持试跑";
  }
  if (readiness.support_status === "planned") {
    return "当前方法类型已列入计划，当前版本尚未开放试跑和发布";
  }
  if (readiness.support_status === "planned_hybrid") {
    return "当前复合方法需要先生成可试跑草稿";
  }
  if (readiness.support_status === "candidate") {
    return "当前方法类型需要先确认或补充配置，暂不能试跑";
  }
  if (readiness.publish_gate === "after_dryrun") {
    return "当前方法类型需要先生成可试跑草稿";
  }
  if (readiness.publish_gate === "never") {
    return readiness.publish_blocked_reason === "method_type_not_confirmed"
      ? "请先确认方法类型并重新生成预览"
      : "当前方法类型尚未开放试跑";
  }
  return "当前预览尚未保存为草稿，暂不能试跑";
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
  const [methodTypes, setMethodTypes] = useState<SkillNormalizerMethodTypeRegistryEntry[]>([]);
  const [methodTypesLoading, setMethodTypesLoading] = useState(false);
  const [capabilities, setCapabilities] = useState<SkillNormalizerCapabilityCatalogEntry[]>([]);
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
    async function loadInitialData() {
      setFixturesLoading(true);
      setMethodTypesLoading(true);
      try {
        const [fixtureResult, methodTypeResult, capabilityResult] = await Promise.all([
          listSkillNormalizerFixtures(),
          listSkillNormalizerMethodTypes(),
          listSkillNormalizerCapabilities(),
        ]);
        if (!cancelled) {
          setFixtures(fixtureResult);
          setMethodTypes(methodTypeResult);
          setCapabilities(capabilityResult);
          const firstReady = fixtureResult.find((item) => item.status === "ready");
          if (firstReady) {
            setSelectedFixtureId(firstReady.fixture_id);
          }
        }
      } catch (error) {
        if (!cancelled) {
          toast.error(error instanceof Error ? error.message : "加载创作配置失败");
        }
      } finally {
        if (!cancelled) {
          setFixturesLoading(false);
          setMethodTypesLoading(false);
        }
      }
    }

    void loadInitialData();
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
      toast.success("预览已生成");
    } catch (error) {
      const message = error instanceof Error ? error.message : "生成预览失败";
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
      toast.success("草稿已按新的描述重新生成");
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
        ...previewHashEcho(previewResponse),
      });
      if (controller.signal.aborted) {
        return;
      }
      setDryrunResult(result);
      setMethodRunAssertion(result.method_run_assertion);
      toast.info("试跑已入队，正在等待执行...");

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
          toast.success("试跑已完成");
        } else {
          toast.error(`试跑终止：${terminalDetail.status}`);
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
          const message = error instanceof Error ? error.message : "读取试跑判定失败";
          setDryrunError(message);
          toast.error(message);
        }
      }
    } catch (error) {
      if (controller.signal.aborted) {
        return;
      }
      const message = error instanceof Error ? error.message : "试跑失败";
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
      toast.success("试跑已确认通过");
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
        ...previewHashEcho(previewResponse),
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
        setPublishError("当前方法处于受限状态，请粘贴发布授权令牌后在原页重试。");
        toast.error("需要发布授权令牌才能继续发布");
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
  // Defensive dedupe: the backend should avoid double-writing these warning
  // codes, but the UI still keeps method_readiness as the primary surface.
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
          { label: "新建临床方法" },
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
                <Badge variant="info">Medical Method Creator</Badge>
                <Badge variant="secondary">预览 / 修订 / 试跑 / 发布</Badge>
              </div>
              <div>
                <h1 className="text-2xl font-semibold tracking-tight text-foreground">新建临床方法</h1>
                <p className="mt-2 text-sm leading-7 text-muted-foreground">
                  用自然语言生成可试跑、可证据审计的临床方法草稿。系统会识别方法类型和领域路径，并在发布前展示就绪度与试跑判定。
                </p>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-2xl border border-white/70 bg-white/80 px-4 py-3 backdrop-blur">
                <div className="mb-1 flex items-center gap-2 text-xs font-medium uppercase tracking-[0.12em] text-muted-foreground">
                  <Wand2 className="h-3.5 w-3.5 text-primary" />
                  草稿
                </div>
                <div className="text-sm font-medium text-foreground">{previewResponse?.draft_id ? "已生成" : "未开始"}</div>
              </div>
              <div className="rounded-2xl border border-white/70 bg-white/80 px-4 py-3 backdrop-blur">
                <div className="mb-1 flex items-center gap-2 text-xs font-medium uppercase tracking-[0.12em] text-muted-foreground">
                  <FlaskConical className="h-3.5 w-3.5 text-primary" />
                  试跑
                </div>
                <div className="text-sm font-medium text-foreground">
                  {approvedAt ? "已确认通过" : (RUN_STATUS_COPY[dryrunDetail?.status ?? dryrunResult?.status ?? ""] ?? "未执行")}
                </div>
              </div>
              <div className="rounded-2xl border border-white/70 bg-white/80 px-4 py-3 backdrop-blur">
                <div className="mb-1 flex items-center gap-2 text-xs font-medium uppercase tracking-[0.12em] text-muted-foreground">
                  <Sparkles className="h-3.5 w-3.5 text-primary" />
                  发布
                </div>
                <div className="text-sm font-medium text-foreground">{publishOutcome?.status ?? "待发布"}</div>
              </div>
            </div>
          </div>

          <div className="mt-5 flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
            <span className="rounded-full bg-white/80 px-3 py-1">写描述</span>
            <ArrowRight className="h-3.5 w-3.5" />
            <span className="rounded-full bg-white/80 px-3 py-1">绑来源</span>
            <ArrowRight className="h-3.5 w-3.5" />
            <span className="rounded-full bg-white/80 px-3 py-1">看预览</span>
            <ArrowRight className="h-3.5 w-3.5" />
            <span className="rounded-full bg-white/80 px-3 py-1">试跑</span>
            <ArrowRight className="h-3.5 w-3.5" />
            <span className="rounded-full bg-white/80 px-3 py-1">确认 / 发布</span>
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
                  {previewLoading ? "生成中..." : "生成预览"}
                </Button>
              }
            >
              <NLInputPanel value={nlDescription} onChange={setNlDescription} disabled={previewLoading} />
            </PageSectionCard>

            <PageSectionCard
              title="2. 绑定来源"
              description="正式来源需要选择知识库文档；经验性草稿会保留在草稿路径。"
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
                description="改描述、改方法类型或领域路径后，都要重新生成才能继续发布。"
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
                  title="预览"
                  description="从医生视角审阅触发条件、判断要点和证据要求。"
                  action={
                    <div className="flex flex-wrap gap-2">
                      <Badge variant={previewResponse.publishable ? "success" : "warning"}>
                        {previewResponse.publishable ? "可进入发布准备" : "需继续修订"}
                      </Badge>
                      {previewResponse.skill_id ? <Badge variant="outline">方法编号：{previewResponse.skill_id.slice(0, 8)}</Badge> : null}
                    </div>
                  }
                >
                  <PreviewPanel preview={previewResponse.preview} publishable={previewResponse.publishable} />
                </PageSectionCard>

                <PageSectionCard
                  title="方法就绪度"
                  description="展示方法类型、领域路径、发布门禁和需要关注的提醒。"
                >
                  <MethodReadinessPanel
                    readiness={previewResponse.method_readiness}
                    draftId={previewResponse.draft_id}
                    capabilities={capabilities}
                  />
                </PageSectionCard>

                <PageSectionCard
                  title="方法类型确认"
                  description="作者可以确认或覆盖系统自动推断的方法类型与领域路径。"
                >
                  <ReviewTypeSelector
                    preview={previewResponse}
                    selectedValue={reviewTypeValue}
                    dirty={reviewTypeDirty}
                    registryEntries={methodTypes}
                    registryLoading={methodTypesLoading}
                    onChange={handleReviewTypeChange}
                  />
                </PageSectionCard>

                <PageSectionCard
                  title="兼容提醒"
                  description="保留旧版提醒的展示；就绪度相关提醒已在上方优先渲染。"
                >
                  <WarningsPanel warnings={compatibilityWarnings} publishable={previewResponse.publishable} />
                </PageSectionCard>

                <PageSectionCard
                  title="试跑与发布"
                  description="先用样例病例试跑，再决定确认通过、修订或发布。"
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
                      scrollPageTo({ top: 0, behavior: "smooth" });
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
                description="生成预览后，这里会逐步展开方法类型确认、就绪度、试跑和发布。"
              >
                <div className="px-6 py-12">
                  <div className="rounded-[28px] border border-dashed border-[rgba(8,145,178,0.22)] bg-[linear-gradient(180deg,rgba(248,250,252,0.9),rgba(255,255,255,0.96))] px-6 py-10 text-center">
                    <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-2xl bg-[rgba(8,145,178,0.08)]">
                      <BookOpenCheck className="h-6 w-6 text-primary" />
                    </div>
                    <h2 className="text-lg font-medium text-foreground">等待第一次预览</h2>
                    <p className="mx-auto mt-2 max-w-xl text-sm leading-7 text-muted-foreground">
                      左侧填好自然语言描述并绑定来源后，点击“生成预览”。系统会创建草稿，
                      给出医生可读的预览结果，并继续开放修订、试跑和发布。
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
