"use client";

import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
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

export default function IterationDetailPage() {
  const params = useParams();
  const router = useRouter();
  const skillId = params.skillId as string;
  const iterationId = params.iterationId as string;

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
      <div className="flex items-center justify-center h-64">
        <Loader2 className="h-6 w-6 animate-spin" />
      </div>
    );
  }

  if (!iteration) {
    return <p className="text-center py-8 text-muted-foreground">迭代不存在</p>;
  }

  // Progress bar for running state
  const isActive = ["pending", "running", "grading"].includes(iteration.status);
  const progress = iteration.progress;

  return (
    <div className="flex flex-col h-full max-w-6xl mx-auto px-6 py-6 space-y-4 overflow-y-auto">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <Button
            variant="ghost"
            size="icon"
            onClick={() => router.push(`/skill-studio/eval/${skillId}`)}
          >
            <ArrowLeft className="h-4 w-4" />
          </Button>
          <div>
            <h1 className="text-lg font-semibold">
              迭代 #{iteration.iteration_number}
            </h1>
            <div className="flex items-center gap-2 text-sm text-muted-foreground">
              <Badge
                className={
                  iteration.status === "completed"
                    ? "bg-green-100 text-green-700"
                    : iteration.status === "failed"
                      ? "bg-red-100 text-red-700"
                      : iteration.status === "review"
                        ? "bg-purple-100 text-purple-700"
                        : "bg-blue-100 text-blue-700"
                }
              >
                {iteration.status}
              </Badge>
              {iteration.summary && (
                <>
                  <span>
                    通过率: {(iteration.summary.with_pass_rate * 100).toFixed(0)}%
                  </span>
                  <span className={iteration.summary.delta >= 0 ? "text-green-600" : "text-red-600"}>
                    Delta: {iteration.summary.delta >= 0 ? "+" : ""}
                    {(iteration.summary.delta * 100).toFixed(0)}%
                  </span>
                  {iteration.summary.skipped_case_count > 0 && (
                    <span className="text-xs">
                      ({iteration.summary.skipped_case_count} 个用例未纳入对比)
                    </span>
                  )}
                </>
              )}
            </div>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {iteration.status === "review" && (
            <>
              <Button
                variant="outline"
                size="sm"
                onClick={handleSubmitFeedback}
                disabled={submitting}
              >
                {submitting && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
                提交反馈
              </Button>
              <Button
                size="sm"
                onClick={handleImprove}
                disabled={improving}
              >
                {improving ? (
                  <Loader2 className="h-4 w-4 mr-1 animate-spin" />
                ) : (
                  <Sparkles className="h-4 w-4 mr-1" />
                )}
                LLM 改进
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={handleComplete}
              >
                <CheckCheck className="h-4 w-4 mr-1" />
                结束评审
              </Button>
            </>
          )}
        </div>
      </div>

      {/* Progress indicator */}
      {isActive && progress && (
        <Card>
          <CardContent className="py-4">
            <div className="flex items-center gap-3">
              <Loader2 className="h-4 w-4 animate-spin text-blue-500" />
              <span className="text-sm">
                进度: {progress.completed}/{progress.total}
              </span>
              <div className="flex-1 h-2 bg-gray-100 rounded-full overflow-hidden">
                <div
                  className="h-full bg-blue-500 rounded-full transition-all"
                  style={{
                    width: `${progress.total > 0 ? (progress.completed / progress.total) * 100 : 0}%`,
                  }}
                />
              </div>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Case navigation */}
      {caseIds.length > 0 && (
        <>
          <div className="flex items-center justify-between">
            <Button
              variant="outline"
              size="sm"
              disabled={caseIndex === 0}
              onClick={() => setCaseIndex((i) => i - 1)}
            >
              <ChevronLeft className="h-4 w-4 mr-1" />
              上一个
            </Button>
            <span className="text-sm font-medium">
              {caseName} ({caseIndex + 1}/{caseIds.length})
            </span>
            <Button
              variant="outline"
              size="sm"
              disabled={caseIndex >= caseIds.length - 1}
              onClick={() => setCaseIndex((i) => i + 1)}
            >
              下一个
              <ChevronRight className="h-4 w-4 ml-1" />
            </Button>
          </div>

          {/* Side-by-side comparison */}
          <div className="grid grid-cols-2 gap-4">
            <RunCard title="With Skill" run={withRun} />
            <RunCard title="Baseline" run={withoutRun} />
          </div>

          {/* Grading comparison */}
          {(withRun?.grading || withoutRun?.grading) && (
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-base flex items-center justify-between">
                  <span>评分对比</span>
                  {withRun?.grading && withoutRun?.grading && (
                    <span
                      className={
                        (withRun.grading.pass_rate ?? 0) >=
                        (withoutRun.grading.pass_rate ?? 0)
                          ? "text-green-600 text-sm"
                          : "text-red-600 text-sm"
                      }
                    >
                      Delta:{" "}
                      {(
                        ((withRun.grading.pass_rate ?? 0) -
                          (withoutRun.grading.pass_rate ?? 0)) *
                        100
                      ).toFixed(0)}
                      %
                    </span>
                  )}
                </CardTitle>
              </CardHeader>
              <CardContent>
                <GradingComparison withRun={withRun} withoutRun={withoutRun} />
              </CardContent>
            </Card>
          )}

          {/* Feedback for current case */}
          {iteration.status === "review" && currentCaseId && (
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-base">反馈</CardTitle>
              </CardHeader>
              <CardContent>
                <Textarea
                  value={feedbackMap[currentCaseId] ?? ""}
                  onChange={(e) =>
                    setFeedbackMap((m) => ({ ...m, [currentCaseId]: e.target.value }))
                  }
                  placeholder="对这个用例的反馈... (留空表示满意)"
                  rows={3}
                />
              </CardContent>
            </Card>
          )}
        </>
      )}
    </div>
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
          <p className="text-sm text-red-500">{run.error_text}</p>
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
                  <CheckCircle2 className="h-4 w-4 text-green-500 inline" />
                ) : (
                  <XCircle className="h-4 w-4 text-red-500 inline" />
                )
              ) : (
                "—"
              )}
            </span>
            <span className="text-center">
              {wos ? (
                wos.passed ? (
                  <CheckCircle2 className="h-4 w-4 text-green-500 inline" />
                ) : (
                  <XCircle className="h-4 w-4 text-red-500 inline" />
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
