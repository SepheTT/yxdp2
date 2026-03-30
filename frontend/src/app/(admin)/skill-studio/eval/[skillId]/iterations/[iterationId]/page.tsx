"use client";

import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { statusBadgeVariant } from "@/lib/badge-styles";
import { Textarea } from "@/components/ui/textarea";
import { Separator } from "@/components/ui/separator";
import {
  EvalIteration,
  EvalRun,
  fetchIterationDetail,
  submitEvalFeedback,
  improveSkill,
  completeIteration,
} from "@/lib/api";
import {
  ArrowLeft,
  ChevronLeft,
  ChevronRight,
  CheckCircle2,
  XCircle,
  Loader2,
  Sparkles,
  CheckCheck,
} from "lucide-react";
import {
  buildEvalWorkbenchHref,
  normalizeStudioEditorHref,
  normalizeStudioReturnHref,
} from "@/lib/skill-studio-navigation";

function IterationStatCard({
  label,
  value,
  hint,
  tone = "default",
}: {
  label: string;
  value: string;
  hint: string;
  tone?: "default" | "success" | "danger";
}) {
  return (
    <div
      className={[
        "rounded-2xl border px-4 py-4 shadow-sm backdrop-blur",
        tone === "success"
          ? "border-success-border/60 bg-success-bg/60"
          : tone === "danger"
            ? "border-danger-border/60 bg-danger-bg/60"
            : "border-border/70 bg-background/80",
      ].join(" ")}
    >
      <div className="text-xs font-medium tracking-wide text-muted-foreground">
        {label}
      </div>
      <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">
        {value}
      </div>
      <div className="mt-1 text-xs leading-relaxed text-muted-foreground">
        {hint}
      </div>
    </div>
  );
}

export default function IterationDetailPage() {
  const params = useParams();
  const router = useRouter();
  const searchParams = useSearchParams();
  const skillId = params.skillId as string;
  const iterationId = params.iterationId as string;
  const studioReturnHref = normalizeStudioReturnHref(searchParams.get("returnTo"));
  const editorHref = normalizeStudioEditorHref(skillId, searchParams.get("editorHref"));
  const evalWorkbenchHref = buildEvalWorkbenchHref(skillId, studioReturnHref, editorHref);

  const [iteration, setIteration] = useState<EvalIteration | null>(null);
  const [loading, setLoading] = useState(true);
  const [caseIndex, setCaseIndex] = useState(0);
  const [feedbackMap, setFeedbackMap] = useState<Record<string, string>>({});
  const [submitting, setSubmitting] = useState(false);
  const [improving, setImproving] = useState(false);

  const loadDetail = useCallback(async () => {
    try {
      const detail = await fetchIterationDetail(skillId, iterationId);
      setIteration(detail);
      // Initialize feedback map from existing feedbacks
      if (detail.feedbacks) {
        const fm: Record<string, string> = {};
        for (const fb of detail.feedbacks) {
          fm[fb.case_id] = fb.feedback_text;
        }
        setFeedbackMap(fm);
      }
    } catch {
      toast.error("加载迭代详情失败");
    } finally {
      setLoading(false);
    }
  }, [skillId, iterationId]);

  useEffect(() => {
    void loadDetail();
  }, [loadDetail]);

  // Poll while running/grading
  useEffect(() => {
    if (
      !iteration ||
      !["pending", "running", "grading"].includes(iteration.status)
    )
      return;
    const timer = setInterval(async () => {
      const detail = await fetchIterationDetail(skillId, iterationId);
      setIteration(detail);
    }, 3000);
    return () => clearInterval(timer);
  }, [iteration?.status, skillId, iterationId]);

  // Group runs by case_id
  const caseIds = iteration?.runs
    ? [...new Set(iteration.runs.map((r) => r.case_id))]
    : [];
  const currentCaseId = caseIds[caseIndex];

  const withRun = iteration?.runs?.find(
    (r) => r.case_id === currentCaseId && r.run_type === "with_skill"
  );
  const withoutRun = iteration?.runs?.find(
    (r) => r.case_id === currentCaseId && r.run_type === "without_skill"
  );

  const caseName =
    withRun?.case_snapshot?.case_name ?? withoutRun?.case_snapshot?.case_name ?? "";

  const handleSubmitFeedback = async () => {
    const feedbacks = Object.entries(feedbackMap).map(([case_id, feedback_text]) => ({
      case_id,
      feedback_text,
    }));
    if (feedbacks.length === 0) {
      toast.error("请至少为一个用例填写反馈");
      return;
    }
    setSubmitting(true);
    try {
      await submitEvalFeedback(skillId, iterationId, feedbacks);
      toast.success("反馈已提交");
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : "提交失败");
    } finally {
      setSubmitting(false);
    }
  };

  const handleImprove = async () => {
    setImproving(true);
    try {
      const result = await improveSkill(skillId, iterationId);
      toast.success(`改进完成，新版本: ${result.version_label}`);
      await loadDetail();
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : "改进失败");
    } finally {
      setImproving(false);
    }
  };

  const handleComplete = async () => {
    try {
      await completeIteration(skillId, iterationId);
      toast.success("迭代已结束");
      await loadDetail();
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : "操作失败");
    }
  };

  if (loading) {
    return (
      <>
        <Header
          breadcrumbs={[
            { label: "Skill Studio", href: studioReturnHref },
            { label: "评测工作台", href: evalWorkbenchHref },
            { label: "迭代详情" },
          ]}
        />
        <Main className="flex min-h-[40vh] items-center justify-center">
          <Loader2 className="h-6 w-6 animate-spin" />
        </Main>
      </>
    );
  }

  if (!iteration) {
    return (
      <>
        <Header
          breadcrumbs={[
            { label: "Skill Studio", href: studioReturnHref },
            { label: "评测工作台", href: evalWorkbenchHref },
            { label: "迭代详情" },
          ]}
        />
        <Main className="space-y-6">
          <PageSectionCard
            title="迭代详情"
            description="没有找到对应的评测轮次，可能已被删除或链接已失效。"
          >
            <div className="px-6 py-5">
              <EmptyState
                title="迭代不存在"
                description="返回评测工作台重新选择一轮历史记录，或重新发起一次评测。"
                action={
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => router.push(evalWorkbenchHref)}
                  >
                    返回评测工作台
                  </Button>
                }
              />
            </div>
          </PageSectionCard>
        </Main>
      </>
    );
  }

  // Progress bar for running state
  const isActive = ["pending", "running", "grading"].includes(iteration.status);
  const progress = iteration.progress;
  const summary = iteration.summary;
  const delta = summary?.delta ?? 0;

  return (
    <>
      <Header
        breadcrumbs={[
          { label: "Skill Studio", href: studioReturnHref },
          { label: "评测工作台", href: evalWorkbenchHref },
          { label: `迭代 #${iteration.iteration_number}` },
        ]}
      />
      <Main className="space-y-6">
        <section className="rounded-[28px] border border-border/70 bg-[radial-gradient(circle_at_top_left,rgba(59,130,246,0.12),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="grid gap-5 xl:grid-cols-[1.1fr_0.9fr] xl:items-end">
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-9 w-9 rounded-full border border-border/70 bg-background/80"
                  onClick={() => router.push(evalWorkbenchHref)}
                >
                  <ArrowLeft className="h-4 w-4" />
                </Button>
                <Badge variant="outline" className="bg-background/70">
                  Iteration Review
                </Badge>
                <Badge variant={statusBadgeVariant(iteration.status)}>
                  {iteration.status}
                </Badge>
              </div>

              <div className="space-y-2">
                <h1 className="text-3xl font-semibold tracking-tight text-foreground">
                  迭代 #{iteration.iteration_number}
                </h1>
                <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
                  对比 with_skill 与 baseline 的输出质量，补充 case 反馈，并在 review 状态下决定是否继续让 LLM 改进当前技能。
                </p>
              </div>
            </div>

            <div className="rounded-3xl border border-border/70 bg-background/85 p-4 shadow-sm">
              <div className="space-y-3">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">
                  评审动作
                </div>
                {iteration.status === "review" ? (
                  <div className="flex flex-wrap gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={handleSubmitFeedback}
                      disabled={submitting}
                    >
                      {submitting ? (
                        <Loader2 className="mr-1 h-4 w-4 animate-spin" />
                      ) : null}
                      提交反馈
                    </Button>
                    <Button size="sm" onClick={handleImprove} disabled={improving}>
                      {improving ? (
                        <Loader2 className="mr-1 h-4 w-4 animate-spin" />
                      ) : (
                        <Sparkles className="mr-1 h-4 w-4" />
                      )}
                      LLM 改进
                    </Button>
                    <Button variant="outline" size="sm" onClick={handleComplete}>
                      <CheckCheck className="mr-1 h-4 w-4" />
                      结束评审
                    </Button>
                  </div>
                ) : (
                  <p className="text-sm text-muted-foreground">
                    当前轮次不处于 review 状态，暂时无需人工操作。
                  </p>
                )}
              </div>
            </div>
          </div>

          <div className="mt-5 grid gap-3 md:grid-cols-3">
            <IterationStatCard
              label="通过率"
              value={summary ? `${(summary.with_pass_rate * 100).toFixed(0)}%` : "—"}
              hint="以 with_skill 的自动评分结果为准。"
              tone="success"
            />
            <IterationStatCard
              label="相对基线"
              value={summary ? `${delta >= 0 ? "+" : ""}${(delta * 100).toFixed(0)}%` : "—"}
              hint={
                summary?.skipped_case_count
                  ? `${summary.skipped_case_count} 个用例未纳入最终对比。`
                  : "展示 with_skill 对 baseline 的增减幅。"
              }
              tone={delta >= 0 ? "success" : "danger"}
            />
            <IterationStatCard
              label="用例数"
              value={String(caseIds.length)}
              hint={
                caseIds.length > 0
                  ? `当前正在查看第 ${Math.min(caseIndex + 1, caseIds.length)} 个用例。`
                  : "该轮还没有可用的 case 对比。"
              }
            />
          </div>
        </section>

        {isActive && progress ? (
          <PageSectionCard
            title="评测进度"
            description="显示当前轮次的整体进度与已完成数量。"
          >
            <div className="px-6 py-5">
              <div className="flex items-center gap-3">
                <Loader2 className="h-4 w-4 animate-spin text-info-fg" />
                <span className="text-sm text-foreground">
                  进度: {progress.completed}/{progress.total}
                </span>
                <div
                  className="h-2 flex-1 overflow-hidden rounded-full bg-muted"
                  role="progressbar"
                  aria-valuenow={
                    progress.total > 0
                      ? Math.round((progress.completed / progress.total) * 100)
                      : 0
                  }
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-label="评测进度"
                >
                  <div
                    className="h-full rounded-full bg-primary transition-all"
                    style={{
                      width: `${progress.total > 0 ? (progress.completed / progress.total) * 100 : 0}%`,
                    }}
                  />
                </div>
              </div>
            </div>
          </PageSectionCard>
        ) : null}

        {caseIds.length > 0 ? (
          <>
            <PageSectionCard
              title="用例对比"
              description="在同一条用例下对照 with_skill 和 baseline 输出。"
              action={
                <div className="flex items-center gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={caseIndex === 0}
                    onClick={() => setCaseIndex((i) => i - 1)}
                  >
                    <ChevronLeft className="mr-1 h-4 w-4" />
                    上一个
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={caseIndex >= caseIds.length - 1}
                    onClick={() => setCaseIndex((i) => i + 1)}
                  >
                    下一个
                    <ChevronRight className="ml-1 h-4 w-4" />
                  </Button>
                </div>
              }
            >
              <div className="px-6 py-5">
                <div className="mb-4 flex flex-wrap items-center gap-2">
                  <Badge variant="secondary">{caseName || "未命名用例"}</Badge>
                  <span className="text-sm text-muted-foreground">
                    {caseIndex + 1}/{caseIds.length}
                  </span>
                </div>
                <div className="grid gap-4 xl:grid-cols-2">
                  <RunCard title="With Skill" run={withRun} />
                  <RunCard title="Baseline" run={withoutRun} />
                </div>
              </div>
            </PageSectionCard>

            {(withRun?.grading || withoutRun?.grading) ? (
              <PageSectionCard
                title="评分对比"
                description="先查看本轮评分差值，再展开具体断言项和原因。"
                action={
                  withRun?.grading && withoutRun?.grading ? (
                    <span
                      className={
                        (withRun.grading.pass_rate ?? 0) >=
                        (withoutRun.grading.pass_rate ?? 0)
                          ? "text-sm font-medium text-success-fg"
                          : "text-sm font-medium text-danger-fg"
                      }
                    >
                      Delta{" "}
                      {(
                        ((withRun.grading.pass_rate ?? 0) -
                          (withoutRun.grading.pass_rate ?? 0)) *
                        100
                      ).toFixed(0)}
                      %
                    </span>
                  ) : null
                }
              >
                <div className="px-6 py-5">
                  <GradingComparison withRun={withRun} withoutRun={withoutRun} />
                </div>
              </PageSectionCard>
            ) : null}

            {iteration.status === "review" && currentCaseId ? (
              <PageSectionCard
                title="当前用例反馈"
                description="支持逐 case 记录评审意见，提交后进入 LLM 改进环节。"
              >
                <div className="px-6 py-5">
                  <Textarea
                    value={feedbackMap[currentCaseId] ?? ""}
                    onChange={(e) =>
                      setFeedbackMap((m) => ({ ...m, [currentCaseId]: e.target.value }))
                    }
                    placeholder="对这个用例的反馈... (留空表示满意)"
                    rows={4}
                  />
                </div>
              </PageSectionCard>
            ) : null}
          </>
        ) : (
          <PageSectionCard
            title="用例对比"
            description="当前轮次还没有任何 case 对比数据。"
          >
            <div className="px-6 py-5">
              <EmptyState
                title="暂无可浏览的用例"
                description="等待评测写入结果，或者回到评测工作台确认测试集是否为空。"
              />
            </div>
          </PageSectionCard>
        )}
      </Main>
    </>
  );
}

function RunCard({ title, run }: { title: string; run?: EvalRun }) {
  if (!run) {
    return (
      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm">{title}</CardTitle>
        </CardHeader>
        <CardContent>
          <p className="text-sm text-muted-foreground">无数据</p>
        </CardContent>
      </Card>
    );
  }

  const passRate = run.grading?.pass_rate;
  const totalAssertions = run.grading?.assertions?.length ?? 0;
  const passedAssertions =
    run.grading?.assertions?.filter((a) => a.passed).length ?? 0;

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-sm flex items-center justify-between">
          <span>{title}</span>
          {passRate != null && (
            <Badge variant={passRate >= 0.8 ? "default" : "secondary"}>
              {passedAssertions}/{totalAssertions}
            </Badge>
          )}
        </CardTitle>
      </CardHeader>
      <CardContent>
        {run.error_text ? (
          <p className="text-sm text-danger-fg">{run.error_text}</p>
        ) : (
          <div className="text-sm whitespace-pre-wrap max-h-64 overflow-y-auto bg-muted/30 rounded p-3">
            {run.output_text || "无输出"}
          </div>
        )}
        {run.duration_ms != null && (
          <p className="text-xs text-muted-foreground mt-2">
            耗时: {(run.duration_ms / 1000).toFixed(1)}s
          </p>
        )}
      </CardContent>
    </Card>
  );
}

function GradingComparison({
  withRun,
  withoutRun,
}: {
  withRun?: EvalRun;
  withoutRun?: EvalRun;
}) {
  const withAssertions = withRun?.grading?.assertions ?? [];
  const withoutAssertions = withoutRun?.grading?.assertions ?? [];

  // Merge by assertion text
  const allTexts = [
    ...new Set([
      ...withAssertions.map((a) => a.text),
      ...withoutAssertions.map((a) => a.text),
    ]),
  ];

  return (
    <div className="space-y-2">
      <div className="grid grid-cols-[1fr_80px_80px] gap-2 text-xs font-medium text-muted-foreground">
        <span>断言</span>
        <span className="text-center">With Skill</span>
        <span className="text-center">Baseline</span>
      </div>
      <Separator />
      {allTexts.map((text) => {
        const ws = withAssertions.find((a) => a.text === text);
        const wos = withoutAssertions.find((a) => a.text === text);
        return (
          <div
            key={text}
            className="grid grid-cols-[1fr_80px_80px] gap-2 text-sm items-center"
          >
            <span className="truncate">{text}</span>
            <span className="text-center">
              {ws ? (
                ws.passed ? (
                  <CheckCircle2 className="h-4 w-4 text-success-fg inline" />
                ) : (
                  <XCircle className="h-4 w-4 text-destructive inline" />
                )
              ) : (
                "—"
              )}
            </span>
            <span className="text-center">
              {wos ? (
                wos.passed ? (
                  <CheckCircle2 className="h-4 w-4 text-success-fg inline" />
                ) : (
                  <XCircle className="h-4 w-4 text-destructive inline" />
                )
              ) : (
                "—"
              )}
            </span>
          </div>
        );
      })}
    </div>
  );
}
