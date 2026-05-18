"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Loader2, Orbit, Sparkles } from "lucide-react";
import { toast } from "sonner";
import {
  GeneralTaskDetail,
  SkillInstall,
  createGeneralTask,
  getFeatureFlags,
  getGeneralTask,
  listMyInstalls,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { DebugInfoPanel } from "@/components/shared/DebugInfoPanel";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { WorkflowTracePanel } from "@/components/workflow/WorkflowTracePanel";
import { getStatusLabelMeta } from "@/lib/i18n/status-map";

function formatDateTime(value?: string | null): string {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", { hour12: false });
}

function formatDuration(ms?: number | null): string {
  if (typeof ms !== "number") return "进行中";
  return `${(ms / 1000).toFixed(1)}s`;
}

function MetricCard({
  label,
  value,
  hint,
  tone = "default",
}: {
  label: string;
  value: string;
  hint: string;
  tone?: "default" | "success";
}) {
  return (
    <div
      className={[
        "rounded-2xl border px-4 py-4 shadow-sm backdrop-blur",
        tone === "success"
          ? "border-success-border/60 bg-success-bg/60"
          : "border-border-faint bg-background/80",
      ].join(" ")}
    >
      <div className="text-badge tracking-wide text-muted-foreground">{label}</div>
      <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{value}</div>
      <div className="mt-1 text-badge leading-relaxed text-muted-foreground">{hint}</div>
    </div>
  );
}

export default function GeneralTasksPage(): JSX.Element {
  const [installs, setInstalls] = useState<SkillInstall[]>([]);
  const [selectedSkillId, setSelectedSkillId] = useState<string | undefined>();
  const [inputText, setInputText] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [taskDetail, setTaskDetail] = useState<GeneralTaskDetail | null>(null);
  const [generalEngineEnabled, setGeneralEngineEnabled] = useState<boolean | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const taskStatusMeta = getStatusLabelMeta(taskDetail?.status);

  useEffect(() => {
    let cancelled = false;
    void getFeatureFlags()
      .then((flags) => {
        if (cancelled) return;
        setGeneralEngineEnabled(Boolean(flags.general_engine));
        if (flags.general_engine) void loadInstalls();
      })
      .catch(() => {
        if (!cancelled) setGeneralEngineEnabled(false);
      });
    return () => {
      cancelled = true;
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, []);

  async function loadInstalls(): Promise<void> {
    try {
      const all = await listMyInstalls();
      const general = all.filter(
        (i) => i.execution_profile === "general_flexible"
      );
      setInstalls(general);
    } catch {
      // ignore — feature may be off
    }
  }

  async function copyOutput(): Promise<void> {
    const output = String(taskDetail?.output || "").trim();
    if (!output) {
      toast.warning("当前没有可复制的结果");
      return;
    }
    try {
      await navigator.clipboard.writeText(output);
      toast.success("结果已复制");
    } catch {
      toast.error("复制失败");
    }
  }

  async function handleSubmit(): Promise<void> {
    if (!selectedSkillId) {
      toast.warning("请选择一个技能");
      return;
    }
    if (!inputText.trim()) {
      toast.warning("请输入文本");
      return;
    }

    setSubmitting(true);
    setTaskDetail(null);

    try {
      const result = await createGeneralTask({
        skill_id: selectedSkillId,
        input_text: inputText.trim(),
      });

      setTaskDetail({
        run_id: result.run_id,
        skill_id: selectedSkillId,
        user_id: "",
        status: result.status,
        engine_profile: result.engine_profile,
        runtime_mode: result.runtime_mode,
        artifacts: [],
        warnings: [],
        created_at: new Date().toISOString(),
      });

      toast.success("任务已提交");
      startPolling(result.run_id);
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : "提交失败"
      );
    } finally {
      setSubmitting(false);
    }
  }

  function startPolling(runId: string): void {
    if (pollRef.current) clearInterval(pollRef.current);

    pollRef.current = setInterval(async () => {
      try {
        const detail = await getGeneralTask(runId);
        setTaskDetail(detail);

        if (detail.status === "success" || detail.status === "failed") {
          if (pollRef.current) {
            clearInterval(pollRef.current);
            pollRef.current = null;
          }
        }
      } catch {
        // ignore poll errors
      }
    }, 3000);
  }

  if (generalEngineEnabled === null) {
    return (
      <>
        <Header breadcrumbs={[{ label: "通用任务" }]} />
        <Main>
          <EmptyState
            icon={<Loader2 className="animate-spin" />}
            title="正在检查通用任务能力"
            description="正在读取后端功能开关，确认该入口是否可用。"
          />
        </Main>
      </>
    );
  }

  if (!generalEngineEnabled) {
    return (
      <>
        <Header breadcrumbs={[{ label: "通用任务" }]} />
        <Main>
          <EmptyState
            icon={<Orbit />}
            title="通用任务暂未开放"
            description="该入口暂未开放，请联系管理员开启或选择其他技能入口。"
          />
        </Main>
      </>
    );
  }

  return (
    <>
      <Header breadcrumbs={[{ label: "通用任务" }]} />
      <Main className="space-y-6">
        <section className="rounded-2xl border border-border-faint bg-[radial-gradient(circle_at_top_left,rgba(8,145,178,0.08),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="grid gap-5 lg:grid-cols-[1.15fr_0.85fr] lg:items-end">
            <div className="space-y-4">
              <Badge variant="outline" className="bg-background/70">通用任务</Badge>
              <div className="space-y-2">
                <h1 className="text-section-heading text-foreground">通用任务面板</h1>
                <p className="max-w-2xl text-caption-light leading-6 text-muted-foreground">
                  适合发起轻量技能任务，并在同一页面查看执行进度、产出文件和运行轨迹。
                </p>
              </div>
              <div className="flex flex-wrap gap-2 text-badge text-muted-foreground">
                  <Badge variant="secondary" className="bg-background/80">可用通用技能 {installs.length} 个</Badge>
                {taskDetail ? (
                  <Badge variant={taskStatusMeta.badge} className="bg-background/80">
                    当前任务 {taskStatusMeta.label}
                  </Badge>
                ) : null}
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <MetricCard label="可运行技能" value={String(installs.length)} hint="仅显示适合通用任务的已安装技能。" />
              <MetricCard label="当前输入字数" value={String(inputText.trim().length)} hint="写得越清楚，任务输出越稳定。" />
              <MetricCard label="运行状态" value={taskDetail ? taskStatusMeta.label : "待提交"} hint={taskDetail ? "提交后会自动刷新最新状态。" : "提交后会自动轮询最新状态。"} tone={taskDetail?.status === "success" ? "success" : "default"} />
            </div>
          </div>
        </section>

        <PageSectionCard
          title="创建任务"
          description="先选一个通用技能，再输入要处理的文本内容。"
        >
          <div className="space-y-5 px-6 py-5">
            <div className="space-y-2">
              <div className="text-caption font-medium text-foreground">选择技能</div>
              <Select value={selectedSkillId} onValueChange={setSelectedSkillId}>
                <SelectTrigger className="w-full">
                  <SelectValue placeholder="选择一个已安装的通用技能" />
                </SelectTrigger>
                <SelectContent>
                  {installs.length === 0 ? (
                    <SelectItem value="__empty" disabled>
                      暂无可用的通用技能，请先在技能市场安装
                    </SelectItem>
                  ) : (
                    installs.map((install) => (
                      <SelectItem key={install.installed_skill_id} value={install.installed_skill_id}>
                        {install.display_name || install.skill_name || install.installed_skill_id}
                      </SelectItem>
                    ))
                  )}
                </SelectContent>
              </Select>
            </div>

            <div className="space-y-2">
              <div className="text-caption font-medium text-foreground">输入文本</div>
              <Textarea
                rows={8}
                value={inputText}
                onChange={(e) => setInputText(e.target.value)}
                placeholder="请输入要处理的文本内容..."
              />
            </div>

            <Button
              onClick={handleSubmit}
              disabled={submitting || !selectedSkillId || !inputText.trim()}
            >
              {submitting ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Sparkles className="mr-2 h-4 w-4" />}
              提交任务
            </Button>
          </div>
        </PageSectionCard>

        {taskDetail ? (
          <PageSectionCard
            title="执行结果"
            description="任务提交后会自动刷新，结果和产出文件会在这里汇总展示。"
          >
            <div className="space-y-4 px-6 py-5">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={taskStatusMeta.badge}>{taskStatusMeta.label}</Badge>
                {(taskDetail.status === "queued" || taskDetail.status === "running") ? (
                  <span className="text-badge text-muted-foreground">自动刷新中...</span>
                ) : null}
              </div>

              <div className="grid gap-4 md:grid-cols-4">
                <div className="rounded-2xl border border-border-faint bg-secondary px-4 py-4 text-caption-light">
                  <div className="text-badge text-muted-foreground">状态</div>
                  <div className="mt-2 font-medium text-foreground">{taskStatusMeta.label}</div>
                </div>
                <div className="rounded-2xl border border-border-faint bg-secondary px-4 py-4 text-caption-light">
                  <div className="text-badge text-muted-foreground">耗时</div>
                  <div className="mt-2 font-medium text-foreground">
                    {formatDuration(taskDetail.duration_ms)}
                  </div>
                </div>
                <div className="rounded-2xl border border-border-faint bg-secondary px-4 py-4 text-caption-light">
                  <div className="text-badge text-muted-foreground">完成时间</div>
                  <div className="mt-2 font-medium text-foreground">
                    {formatDateTime(taskDetail.ended_at)}
                  </div>
                </div>
                <div className="rounded-2xl border border-border-faint bg-secondary px-4 py-4 text-caption-light">
                  <div className="text-badge text-muted-foreground">产物数</div>
                  <div className="mt-2 font-medium text-foreground">
                    {taskDetail.artifacts.length}
                  </div>
                </div>
              </div>

              {taskDetail.warnings.length > 0 ? (
                <div>
                  <div className="text-caption font-medium text-foreground">警告</div>
                  <ul className="mt-2 space-y-2 rounded-2xl border border-warning-border/60 bg-warning-bg/50 px-4 py-4 text-caption-light text-warning-fg">
                    {taskDetail.warnings.map((warning, index) => (
                      <li key={index}>{warning}</li>
                    ))}
                  </ul>
                </div>
              ) : null}

              {taskDetail.output ? (
                <div>
                  <div className="text-caption font-medium text-foreground">输出</div>
                  <pre className="mt-2 max-h-[420px] overflow-auto whitespace-pre-wrap rounded-2xl bg-secondary px-4 py-4 text-caption-light leading-6">
                    {taskDetail.output}
                  </pre>
                </div>
              ) : null}

              {taskDetail.artifacts.length > 0 ? (
                <div>
                  <div className="text-caption font-medium text-foreground">产出文件</div>
                  <ul className="mt-2 space-y-2 rounded-2xl border border-border-faint bg-secondary px-4 py-4 text-caption-light text-foreground">
                    {taskDetail.artifacts.map((artifact, index) => (
                      <li key={index}>
                        {artifact.name}{" "}
                        <span className="text-badge text-muted-foreground">
                          ({(artifact.size_bytes / 1024).toFixed(1)} KB)
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}

              {taskDetail.error ? (
                <div>
                  <div className="text-caption font-medium text-foreground">
                    错误{taskDetail.error_stage ? ` (${taskDetail.error_stage})` : ""}
                  </div>
                  <pre className="mt-2 whitespace-pre-wrap rounded-2xl bg-destructive/10 px-4 py-4 text-caption-light text-danger-fg">
                    {taskDetail.error}
                  </pre>
                </div>
              ) : null}

              {taskDetail.workflow_trace && taskDetail.workflow_trace.length > 0 ? (
                <WorkflowTracePanel trace={taskDetail.workflow_trace} mode="detail" defaultOpen={false} />
              ) : null}

              {taskDetail.status === "success" ? (
                <div className="flex flex-wrap gap-2">
                  <Button asChild variant="outline" size="sm">
                    <Link href={`/skill-runs/${taskDetail.run_id}`}>查看运行详情</Link>
                  </Button>
                  <Button variant="outline" size="sm" onClick={copyOutput} disabled={!taskDetail.output}>
                    复制结果
                  </Button>
                  <Button asChild variant="outline" size="sm">
                    <Link href="/skill-runs">返回任务看板</Link>
                  </Button>
                </div>
              ) : null}

              <DebugInfoPanel
                title="运行信息"
                items={[
                  { label: "Run ID", value: taskDetail.run_id, copyable: true },
                  { label: "Skill ID", value: taskDetail.skill_id, copyable: true },
                  { label: "Runtime mode", value: taskDetail.runtime_mode },
                  { label: "Execution protocol", value: taskDetail.execution_protocol },
                  { label: "Trace version", value: taskDetail.trace_version },
                ]}
                rawItems={[
                  { label: "trace", value: taskDetail.trace },
                  { label: "workflow_trace", value: taskDetail.workflow_trace },
                  { label: "events", value: taskDetail.events },
                ]}
              />
            </div>
          </PageSectionCard>
        ) : (
          <PageSectionCard
            title="执行结果"
            description="提交任务后，运行状态、输出文本和执行过程会显示在这里。"
          >
            <div className="px-6 py-6">
              <EmptyState
                icon={<Orbit className="h-10 w-10" />}
                title="还没有运行结果"
                description="先选择一个通用技能并提交文本任务，这里会自动开始轮询并展示结果。"
              />
            </div>
          </PageSectionCard>
        )}
      </Main>
    </>
  );
}
