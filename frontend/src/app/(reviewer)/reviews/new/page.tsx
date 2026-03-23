"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod/v4";
import {
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  Clock,
  FileStack,
  Info,
  ListChecks,
  Loader2,
  Settings2,
  Upload,
  XCircle,
} from "lucide-react";
import {
  CreateReviewPayload,
  PHASE_GROUPS,
  type PhaseGroup,
  type ProgressEvent,
  type SkillItem,
  createReview,
  listAnalysisSkills,
  subscribeReviewProgress,
  uploadFiles,
} from "@/lib/api";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { MultiSelect } from "@/components/ui/multi-select";
import { Switch } from "@/components/ui/switch";
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  Form,
  FormField,
  FormItem,
  FormLabel,
  FormControl,
  FormMessage,
} from "@/components/ui/form";
import { toast } from "sonner";
import { cn } from "@/lib/utils";

const newReviewSchema = z.object({
  case_name: z.string(),
  patient_id_masked: z.string(),
  source_type: z.enum(["outpatient", "inpatient", "other"]),
  visit_date: z.string(),
  skill_ids: z.array(z.string()).min(1, "请至少选择一个分析 Skill"),
  chief_complaint: z.string(),
  known_allergies: z.string(),
  comorbidities: z.array(z.string()),
  manual_notes: z.string(),
  strict_mode: z.boolean(),
  evidence_detail_level: z.enum(["brief", "full"]),
  allow_insufficient_judgement: z.boolean(),
});

type NewReviewValues = z.infer<typeof newReviewSchema>;

const REVIEW_DRAFT_KEY = "phase1_review_draft_v1";

const REVIEW_STEPS = [
  {
    id: 1,
    title: "上传文档",
    description: "准备病例基础信息与原始资料",
    icon: Upload,
  },
  {
    id: 2,
    title: "补充背景",
    description: "选择 Skill，并补充临床上下文",
    icon: ListChecks,
  },
  {
    id: 3,
    title: "运行设置",
    description: "确认证据策略并发起分析",
    icon: Settings2,
  },
] as const;

function stripExtension(name: string): string {
  const trimmed = (name || "").trim();
  const dot = trimmed.lastIndexOf(".");
  if (dot <= 0) {
    return trimmed;
  }
  return trimmed.slice(0, dot);
}

function buildAutoCaseName(files: File[]): string {
  if (!files.length) {
    return "未命名案例";
  }
  const first = stripExtension(files[0]?.name || "") || "案例";
  if (files.length === 1) {
    return first;
  }
  return `${first} 等${files.length}份文档`;
}

function buildAutoPatientId(): string {
  const stamp = new Date().toISOString().replace(/[-:TZ.]/g, "").slice(0, 14);
  return `AUTO-${stamp}`;
}

// ─── Progress tracking types ─────────────────────────────────────────

type PhaseStatus = "waiting" | "running" | "done" | "error";

type PhaseState = {
  status: PhaseStatus;
  currentNodeLabel?: string;
  elapsed_s?: number;
};

function getPhaseIcon(status: PhaseStatus) {
  switch (status) {
    case "running":
      return <Loader2 className="w-4 h-4 animate-spin text-primary" />;
    case "done":
      return <CheckCircle2 className="w-4 h-4 text-green-600" />;
    case "error":
      return <XCircle className="w-4 h-4 text-destructive" />;
    default:
      return <Clock className="w-4 h-4 text-muted-foreground" />;
  }
}

// ─── Progress Panel Component ────────────────────────────────────────

function ProgressPanel({
  runId,
  phases,
  doneNodes,
  totalNodes,
  errorMessage,
  onRetry,
}: {
  runId: string;
  phases: PhaseState[];
  doneNodes: number;
  totalNodes: number;
  errorMessage?: string | null;
  onRetry: () => void;
}) {
  return (
    <Card className="max-w-[920px]">
      <CardHeader>
        <CardTitle>分析进行中</CardTitle>
        <CardAction>
          <span className="text-sm text-muted-foreground">
            {doneNodes}/{totalNodes} 节点完成
          </span>
        </CardAction>
      </CardHeader>
      <CardContent>
        <div className="mb-2">
          <span className="text-xs text-muted-foreground">
            任务 ID: {runId}
          </span>
        </div>

        <div className="flex flex-col gap-1">
          {PHASE_GROUPS.map((group: PhaseGroup, idx: number) => {
            const ps = phases[idx] || { status: "waiting" as PhaseStatus };
            return (
              <div key={idx} className="flex items-start gap-3 py-2">
                <div className="flex-shrink-0 mt-0.5">{getPhaseIcon(ps.status)}</div>
                <div>
                  <div
                    className={cn(
                      "text-sm font-medium",
                      ps.status === "running" && "text-primary",
                      ps.status === "done" && "text-green-600",
                      ps.status === "error" && "text-danger-fg",
                      ps.status === "waiting" && "text-muted-foreground",
                    )}
                  >
                    {group.label}
                  </div>
                  {ps.status === "running" && ps.currentNodeLabel && (
                    <div className="text-xs text-muted-foreground mt-0.5">
                      正在{ps.currentNodeLabel}...
                    </div>
                  )}
                  {ps.status === "done" && ps.elapsed_s != null && (
                    <div className="text-xs text-muted-foreground mt-0.5">
                      已完成 ({ps.elapsed_s.toFixed(1)}s)
                    </div>
                  )}
                  {ps.status === "error" && (
                    <div className="text-xs text-danger-fg mt-0.5">执行出错</div>
                  )}
                </div>
              </div>
            );
          })}
        </div>

        {errorMessage && (
          <div className="mt-4">
            <Alert variant="destructive">
              <XCircle className="h-4 w-4" />
              <AlertDescription className="flex items-center justify-between">
                <span>{errorMessage}</span>
                <Button size="sm" variant="outline" onClick={onRetry}>
                  重试
                </Button>
              </AlertDescription>
            </Alert>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

// ─── Main Page Component ─────────────────────────────────────────────

export default function NewReviewPage(): JSX.Element {
  const form = useForm<NewReviewValues>({
    resolver: zodResolver(newReviewSchema),
    defaultValues: {
      case_name: "",
      patient_id_masked: "",
      source_type: "inpatient",
      visit_date: "",
      skill_ids: [],
      chief_complaint: "",
      known_allergies: "",
      comorbidities: [],
      manual_notes: "",
      strict_mode: true,
      evidence_detail_level: "full",
      allow_insufficient_judgement: true,
    },
  });

  const [uploadFilesState, setUploadFilesState] = useState<File[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [skillsLoading, setSkillsLoading] = useState(false);
  const [currentStep, setCurrentStep] = useState<1 | 2 | 3>(1);
  const router = useRouter();

  // Progress tracking state
  const [trackingRunId, setTrackingRunId] = useState<string | null>(null);
  const [phaseStates, setPhaseStates] = useState<PhaseState[]>(
    PHASE_GROUPS.map(() => ({ status: "waiting" as PhaseStatus })),
  );
  const [doneNodeCount, setDoneNodeCount] = useState(0);
  const [progressError, setProgressError] = useState<string | null>(null);
  const totalNodes = 12;
  const cleanupRef = useRef<(() => void) | null>(null);
  // Track per-phase elapsed time accumulation
  const phaseElapsedRef = useRef<number[]>(PHASE_GROUPS.map(() => 0));

  const selectedFileNames = useMemo(() => uploadFilesState.map((file) => file.name), [uploadFilesState]);
  const skillOptions = useMemo(() => {
    return skills.map((skill) => ({
      label: `${skill.skill_name} (${skill.skill_code})`,
      value: skill.skill_id,
    }));
  }, [skills]);
  const selectedSkillIds = form.watch("skill_ids");
  const selectedSourceType = form.watch("source_type");
  const selectedVisitDate = form.watch("visit_date");
  const selectedEvidenceDetailLevel = form.watch("evidence_detail_level");
  const strictModeEnabled = form.watch("strict_mode");
  const insufficientJudgementEnabled = form.watch("allow_insufficient_judgement");
  const caseNameValue = form.watch("case_name");
  const patientIdValue = form.watch("patient_id_masked");
  const selectedSkillLabels = useMemo(() => {
    const labelMap = new Map(skillOptions.map((option) => [option.value, option.label]));
    return selectedSkillIds.map((skillId) => labelMap.get(skillId) || skillId);
  }, [selectedSkillIds, skillOptions]);

  // Cleanup SSE on unmount
  useEffect(() => {
    return () => {
      cleanupRef.current?.();
    };
  }, []);

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(REVIEW_DRAFT_KEY);
      if (!raw) {
        return;
      }
      const parsed = JSON.parse(raw) as { values?: Partial<NewReviewValues>; saved_at?: string };
      if (!parsed?.values) {
        return;
      }
      Object.entries(parsed.values).forEach(([key, value]) => {
        form.setValue(key as keyof NewReviewValues, value as never);
      });
      if (parsed.saved_at) {
        toast.info(`已恢复草稿（${new Date(parsed.saved_at).toLocaleString()}）`);
      } else {
        toast.info("已恢复草稿");
      }
    } catch {
      // Ignore malformed drafts.
    }
  }, [form]);

  useEffect(() => {
    let active = true;
    async function loadAnalysisSkills(): Promise<void> {
      setSkillsLoading(true);
      try {
        const items = await listAnalysisSkills();
        if (!active) {
          return;
        }
        setSkills(items);
      } catch (error) {
        if (!active) {
          return;
        }
        toast.error(error instanceof Error ? error.message : "加载可用分析 Skill 失败");
      } finally {
        if (active) {
          setSkillsLoading(false);
        }
      }
    }
    void loadAnalysisSkills();
    return () => {
      active = false;
    };
  }, []);

  const handleFilesSelected = useCallback((event: React.ChangeEvent<HTMLInputElement>) => {
    const files = event.target.files ? Array.from(event.target.files) : [];
    setUploadFilesState(files);

    const existingCaseName = String(form.getValues("case_name") || "").trim();
    if (!existingCaseName && files.length) {
      form.setValue("case_name", buildAutoCaseName(files));
    }

    const existingPatientId = String(form.getValues("patient_id_masked") || "").trim();
    if (!existingPatientId && files.length) {
      form.setValue("patient_id_masked", buildAutoPatientId());
    }
  }, [form]);

  const handleNextStep = useCallback(async () => {
    if (currentStep === 1) {
      if (!uploadFilesState.length) {
        toast.error("请先上传至少一个医疗文档后再进入下一步");
        return;
      }
      setCurrentStep(2);
      return;
    }

    if (currentStep === 2) {
      const valid = await form.trigger(["skill_ids"]);
      if (!valid) {
        toast.error("请至少选择一个分析 Skill");
        return;
      }
      setCurrentStep(3);
    }
  }, [currentStep, form, uploadFilesState.length]);

  const handlePrevStep = useCallback(() => {
    setCurrentStep((prev) => Math.max(1, prev - 1) as 1 | 2 | 3);
  }, []);

  const handleFormKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLFormElement>) => {
      if (event.key !== "Enter" || currentStep === 3) {
        return;
      }
      if (!(event.target instanceof HTMLElement)) {
        return;
      }
      if (event.target instanceof HTMLTextAreaElement) {
        return;
      }
      if (event.target.closest("[role='combobox'], [data-slot='command'], button")) {
        return;
      }
      event.preventDefault();
    },
    [currentStep],
  );

  const startProgressTracking = useCallback(
    (runId: string) => {
      setTrackingRunId(runId);
      setProgressError(null);
      setDoneNodeCount(0);
      const freshPhases = PHASE_GROUPS.map(() => ({ status: "waiting" as PhaseStatus }));
      setPhaseStates(freshPhases);
      phaseElapsedRef.current = PHASE_GROUPS.map(() => 0);

      const cleanup = subscribeReviewProgress(
        runId,
        // onEvent
        (event: ProgressEvent) => {
          const phaseIdx = event.phase ? event.phase - 1 : -1;

          setPhaseStates((prev) => {
            const next = [...prev];
            if (phaseIdx >= 0 && phaseIdx < next.length) {
              if (event.status === "start") {
                next[phaseIdx] = {
                  status: "running",
                  currentNodeLabel: event.label,
                };
              } else if (event.status === "done") {
                // Accumulate elapsed time for this phase
                phaseElapsedRef.current[phaseIdx] += event.elapsed_s ?? 0;

                // Check if this is the last node in the phase
                const phaseNodes = PHASE_GROUPS[phaseIdx].nodes;
                const isLastNode = event.node === phaseNodes[phaseNodes.length - 1];
                if (isLastNode) {
                  next[phaseIdx] = {
                    status: "done",
                    elapsed_s: phaseElapsedRef.current[phaseIdx],
                  };
                } else {
                  next[phaseIdx] = {
                    status: "running",
                    currentNodeLabel: event.label,
                  };
                }
              } else if (event.status === "error") {
                next[phaseIdx] = { status: "error" };
              }
            }
            return next;
          });

          if (event.status === "done") {
            setDoneNodeCount((c) => c + 1);
          }
        },
        // onComplete
        (status: string) => {
          // Mark all remaining phases as done
          setPhaseStates((prev) =>
            prev.map((ps) => (ps.status === "waiting" || ps.status === "running" ? { ...ps, status: "done" } : ps)),
          );
          // Navigate to result after a short delay
          setTimeout(() => {
            router.push(`/reviews/${runId}`);
          }, 1000);
        },
        // onError
        (errorMsg: string) => {
          setProgressError(errorMsg);
        },
      );

      cleanupRef.current = cleanup;
    },
    [router],
  );

  function onSaveDraft(): void {
    try {
      const values = form.getValues();
      window.localStorage.setItem(
        REVIEW_DRAFT_KEY,
        JSON.stringify({
          saved_at: new Date().toISOString(),
          values,
        }),
      );
      if (!uploadFilesState.length) {
        toast.success("草稿已保存");
      } else {
        toast.success("草稿已保存（文件需再次选择）");
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "草稿保存失败");
    }
  }

  async function onFinish(values: NewReviewValues): Promise<void> {
    const caseName = (values?.case_name ?? "").trim() || buildAutoCaseName(uploadFilesState);
    const patientIdMasked = (values?.patient_id_masked ?? "").trim() || buildAutoPatientId();
    const skillIds = Array.isArray(values?.skill_ids) ? values.skill_ids : [];
    const sourceType = values?.source_type ?? "other";

    if (!skillIds.length) {
      toast.error("请至少选择一个分析 Skill");
      return;
    }
    if (!uploadFilesState.length) {
      toast.error("请先上传至少一个医疗文档（支持 PDF/Word/文本）");
      return;
    }

    setSubmitting(true);
    try {
      const fileIds = await uploadFiles(uploadFilesState);

      const payload: CreateReviewPayload = {
        case_name: caseName,
        patient_id_masked: patientIdMasked,
        file_ids: fileIds,
        source_type: sourceType,
        visit_date: values.visit_date || undefined,
        skill_ids: skillIds,
        patient_context: {
          chief_complaint: values.chief_complaint?.trim() || "",
          known_allergies: values.known_allergies?.trim() || "",
          comorbidities: values.comorbidities || [],
          manual_notes: values.manual_notes?.trim() || "",
        },
        runtime_options: {
          strict_mode: values.strict_mode,
          evidence_detail_level: values.evidence_detail_level,
          allow_insufficient_judgement: values.allow_insufficient_judgement,
        },
      };

      const run = await createReview(payload);
      window.localStorage.removeItem(REVIEW_DRAFT_KEY);
      toast.success(`分析任务已提交：${run.run_id}`);

      // Switch to progress tracking view
      startProgressTracking(run.run_id);
    } catch (error) {
      console.error("create review failed", error);
      const text = error instanceof Error ? error.message : "创建分析失败";
      toast.error(text);
    } finally {
      setSubmitting(false);
    }
  }

  function handleRetry(): void {
    setTrackingRunId(null);
    setProgressError(null);
    setDoneNodeCount(0);
    setPhaseStates(PHASE_GROUPS.map(() => ({ status: "waiting" as PhaseStatus })));
    cleanupRef.current?.();
    cleanupRef.current = null;
  }

  // ─── Render ──────────────────────────────────────────────────────────

  // Progress tracking view
  if (trackingRunId) {
    return (
      <>
        <Header breadcrumbs={[{ label: '任务看板', href: '/reviews' }, { label: '开始任务' }]} />
        <Main>
          <ProgressPanel
            runId={trackingRunId}
            phases={phaseStates}
            doneNodes={doneNodeCount}
            totalNodes={totalNodes}
            errorMessage={progressError}
            onRetry={handleRetry}
          />
        </Main>
      </>
    );
  }

  // Form view
  return (
    <>
      <Header breadcrumbs={[{ label: '任务看板', href: '/reviews' }, { label: '开始任务' }]} />
      <Main>
        <div className="mx-auto flex max-w-[1180px] flex-col gap-6">
          <section className="relative overflow-hidden rounded-[10px] border border-border bg-card">
            <div className="absolute inset-0 bg-[radial-gradient(circle_at_top_left,rgba(15,118,110,0.16),transparent_34%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))]" />
            <div className="relative flex flex-col gap-5 px-6 py-7 sm:px-8">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="info">三步向导</Badge>
                <Badge variant="secondary">自动草稿</Badge>
                <Badge variant="secondary">进度追踪</Badge>
              </div>
              <div className="space-y-2">
                <h1 className="text-2xl font-semibold tracking-tight text-foreground sm:text-3xl">
                  上传病例资料，按三步发起新的药学点评任务
                </h1>
                <p className="max-w-[68ch] text-sm leading-7 text-muted-foreground">
                  先整理病例文档，再选择分析 Skill，最后确认运行参数并提交。恢复草稿后，本地文件仍需重新选择。
                </p>
              </div>
            </div>
          </section>

          <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_320px]">
            <div className="space-y-6">
              <div className="grid gap-3 md:grid-cols-3">
                {REVIEW_STEPS.map((step) => {
                  const Icon = step.icon;
                  const isActive = currentStep === step.id;
                  const isCompleted = currentStep > step.id;
                  const isClickable = step.id < currentStep;

                  return (
                    <button
                      key={step.id}
                      type="button"
                      disabled={!isClickable}
                      onClick={() => {
                        if (isClickable) {
                          setCurrentStep(step.id);
                        }
                      }}
                      className={cn(
                        "rounded-[10px] border p-4 text-left transition-all",
                        isActive && "border-primary/30 bg-primary/5 shadow-sm",
                        isCompleted && "border-success-border bg-success-bg/70",
                        !isActive && !isCompleted && "border-border bg-card",
                        !isClickable && !isActive && "cursor-not-allowed opacity-60",
                      )}
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="space-y-3">
                          <div
                            className={cn(
                              "flex size-10 items-center justify-center rounded-2xl border",
                              isActive && "border-primary/20 bg-primary/10 text-primary",
                              isCompleted && "border-success-border bg-success-bg text-success-fg",
                              !isActive && !isCompleted && "border-border bg-muted/40 text-muted-foreground",
                            )}
                          >
                            <Icon className="size-4.5" />
                          </div>
                          <div className="space-y-1">
                            <div className="text-sm font-medium text-foreground">
                              {step.id}. {step.title}
                            </div>
                            <div className="text-xs leading-5 text-muted-foreground">
                              {step.description}
                            </div>
                          </div>
                        </div>
                        <Badge variant={isCompleted ? "success" : isActive ? "info" : "secondary"}>
                          {isCompleted ? "已完成" : isActive ? "进行中" : "等待中"}
                        </Badge>
                      </div>
                    </button>
                  );
                })}
              </div>

              <Form {...form}>
                <PageSectionCard
                  title={REVIEW_STEPS[currentStep - 1].title}
                  description={REVIEW_STEPS[currentStep - 1].description}
                  action={
                    <Button type="button" variant="outline" size="sm" onClick={onSaveDraft}>
                      保存草稿
                    </Button>
                  }
                  contentClassName="px-0"
                >
                  <form
                    onSubmit={form.handleSubmit(onFinish)}
                    onKeyDown={handleFormKeyDown}
                    className="space-y-6 px-6 py-6"
                  >
                    {currentStep === 1 ? (
                      <>
                        <Alert>
                          <Info className="h-4 w-4" />
                          <AlertDescription>
                            系统会自动保存当前表单状态。浏览器不会恢复已选择的本地文件，所以从草稿恢复后仍需重新选择文档。
                          </AlertDescription>
                        </Alert>

                        <div className="grid gap-4 md:grid-cols-2">
                          <FormField
                            control={form.control}
                            name="case_name"
                            render={({ field }) => (
                              <FormItem>
                                <FormLabel>案例名称（可选，留空自动生成）</FormLabel>
                                <FormControl>
                                  <Input placeholder="例如：案例001（不填则按文件名生成）" {...field} />
                                </FormControl>
                                <FormMessage />
                              </FormItem>
                            )}
                          />

                          <FormField
                            control={form.control}
                            name="patient_id_masked"
                            render={({ field }) => (
                              <FormItem>
                                <FormLabel>案例标识（可选，留空自动生成）</FormLabel>
                                <FormControl>
                                  <Input placeholder="P-2026-001（不填则自动生成）" {...field} />
                                </FormControl>
                                <FormMessage />
                              </FormItem>
                            )}
                          />

                          <FormField
                            control={form.control}
                            name="source_type"
                            render={({ field }) => (
                              <FormItem>
                                <FormLabel>文档来源</FormLabel>
                                <Select onValueChange={field.onChange} value={field.value}>
                                  <FormControl>
                                    <SelectTrigger className="w-full">
                                      <SelectValue placeholder="请选择文档来源" />
                                    </SelectTrigger>
                                  </FormControl>
                                  <SelectContent>
                                    <SelectItem value="inpatient">住院</SelectItem>
                                    <SelectItem value="outpatient">门诊</SelectItem>
                                    <SelectItem value="other">其他</SelectItem>
                                  </SelectContent>
                                </Select>
                                <FormMessage />
                              </FormItem>
                            )}
                          />

                          <FormField
                            control={form.control}
                            name="visit_date"
                            render={({ field }) => (
                              <FormItem>
                                <FormLabel>就诊日期</FormLabel>
                                <FormControl>
                                  <Input type="date" {...field} />
                                </FormControl>
                                <FormMessage />
                              </FormItem>
                            )}
                          />
                        </div>

                        <div className="space-y-3">
                          <FormLabel>医疗文档（支持 PDF/Word/文本）</FormLabel>
                          <label className="block cursor-pointer">
                            <input
                              type="file"
                              accept=".pdf,.doc,.docx,.txt,.md,.rtf"
                              multiple
                              className="sr-only"
                              onChange={handleFilesSelected}
                            />
                            <div className="flex min-h-[164px] flex-col items-center justify-center gap-3 rounded-[12px] border border-dashed border-border bg-muted/20 px-6 py-8 text-center transition-colors hover:border-primary/30 hover:bg-primary/5">
                              <div className="flex size-12 items-center justify-center rounded-2xl bg-primary/10 text-primary">
                                <Upload className="size-5" />
                              </div>
                              <div className="space-y-1">
                                <div className="text-sm font-medium text-foreground">点击选择病例文档</div>
                                <div className="text-sm leading-6 text-muted-foreground">
                                  支持一次上传多份文件；若案例名称和标识留空，会按文件信息自动生成。
                                </div>
                              </div>
                            </div>
                          </label>

                          <div className="flex min-h-12 flex-wrap gap-2 rounded-[10px] border border-border/70 bg-card/70 px-4 py-3">
                            {selectedFileNames.length ? (
                              selectedFileNames.map((name) => (
                                <Badge key={name} variant="secondary" className="max-w-full truncate">
                                  {name}
                                </Badge>
                              ))
                            ) : (
                              <span className="text-sm text-muted-foreground">尚未选择文件</span>
                            )}
                          </div>
                        </div>
                      </>
                    ) : null}

                    {currentStep === 2 ? (
                      <>
                        <Alert>
                          <FileStack className="h-4 w-4" />
                          <AlertDescription>
                            在这里补充病例背景并选择分析 Skill，系统会继续自动保存这些字段，方便你随时返回调整。
                          </AlertDescription>
                        </Alert>

                        <FormField
                          control={form.control}
                          name="skill_ids"
                          render={({ field }) => (
                            <FormItem>
                              <FormLabel>分析 Skill</FormLabel>
                              <FormControl>
                                <MultiSelect
                                  options={skillOptions}
                                  value={field.value}
                                  onChange={field.onChange}
                                  disabled={skillsLoading}
                                  placeholder={
                                    skillsLoading
                                      ? "正在加载可用 Skill..."
                                      : skillOptions.length
                                        ? "选择要使用的分析 Skill"
                                        : "暂无可用 Skill，请先在 Skill 管理中发布"
                                  }
                                />
                              </FormControl>
                              <FormMessage />
                            </FormItem>
                          )}
                        />

                        <div className="grid gap-4">
                          <FormField
                            control={form.control}
                            name="chief_complaint"
                            render={({ field }) => (
                              <FormItem>
                                <FormLabel>主诉</FormLabel>
                                <FormControl>
                                  <Textarea rows={4} placeholder="可选，补充本次病例的主要问题或审查重点" {...field} />
                                </FormControl>
                                <FormMessage />
                              </FormItem>
                            )}
                          />

                          <div className="grid gap-4 md:grid-cols-2">
                            <FormField
                              control={form.control}
                              name="known_allergies"
                              render={({ field }) => (
                                <FormItem>
                                  <FormLabel>已知过敏史</FormLabel>
                                  <FormControl>
                                    <Input placeholder="可选" {...field} />
                                  </FormControl>
                                  <FormMessage />
                                </FormItem>
                              )}
                            />

                            <FormField
                              control={form.control}
                              name="comorbidities"
                              render={({ field }) => (
                                <FormItem>
                                  <FormLabel>合并症</FormLabel>
                                  <FormControl>
                                    <MultiSelect
                                      options={[]}
                                      value={field.value}
                                      onChange={field.onChange}
                                      placeholder="输入后回车"
                                      allowCreate
                                    />
                                  </FormControl>
                                  <FormMessage />
                                </FormItem>
                              )}
                            />
                          </div>

                          <FormField
                            control={form.control}
                            name="manual_notes"
                            render={({ field }) => (
                              <FormItem>
                                <FormLabel>补充备注</FormLabel>
                                <FormControl>
                                  <Textarea rows={5} placeholder="可选，补充人工判断、重点药物或特殊提醒" {...field} />
                                </FormControl>
                                <FormMessage />
                              </FormItem>
                            )}
                          />
                        </div>
                      </>
                    ) : null}

                    {currentStep === 3 ? (
                      <>
                        <Alert>
                          <Info className="h-4 w-4" />
                          <AlertDescription>
                            提交后会自动切换到进度视图，任务完成后会为你打开结果页。
                          </AlertDescription>
                        </Alert>

                        <div className="grid gap-4 md:grid-cols-2">
                          <FormField
                            control={form.control}
                            name="evidence_detail_level"
                            render={({ field }) => (
                              <FormItem>
                                <FormLabel>证据详情级别</FormLabel>
                                <Select onValueChange={field.onChange} value={field.value}>
                                  <FormControl>
                                    <SelectTrigger className="w-full">
                                      <SelectValue placeholder="请选择证据详情级别" />
                                    </SelectTrigger>
                                  </FormControl>
                                  <SelectContent>
                                    <SelectItem value="brief">简略</SelectItem>
                                    <SelectItem value="full">完整</SelectItem>
                                  </SelectContent>
                                </Select>
                                <FormMessage />
                              </FormItem>
                            )}
                          />

                          <div className="rounded-[10px] border border-border/70 bg-muted/20 px-4 py-3 text-sm leading-6 text-muted-foreground">
                            严格模式会强化审查门禁；允许信息不足结论则会保留 `insufficient_info` 结果，而不是强行给出结论。
                          </div>
                        </div>

                        <div className="grid gap-4 md:grid-cols-2">
                          <FormField
                            control={form.control}
                            name="strict_mode"
                            render={({ field }) => (
                              <FormItem className="flex items-start justify-between gap-4 rounded-[10px] border border-border/70 bg-card/70 px-4 py-4">
                                <div className="space-y-1">
                                  <FormLabel>严格模式</FormLabel>
                                  <p className="text-sm leading-6 text-muted-foreground">
                                    开启后更严格地执行门禁和风险判断。
                                  </p>
                                </div>
                                <FormControl>
                                  <Switch checked={field.value} onCheckedChange={field.onChange} />
                                </FormControl>
                              </FormItem>
                            )}
                          />

                          <FormField
                            control={form.control}
                            name="allow_insufficient_judgement"
                            render={({ field }) => (
                              <FormItem className="flex items-start justify-between gap-4 rounded-[10px] border border-border/70 bg-card/70 px-4 py-4">
                                <div className="space-y-1">
                                  <FormLabel>允许信息不足结论</FormLabel>
                                  <p className="text-sm leading-6 text-muted-foreground">
                                    打开后，证据不足时允许输出信息不足结论而非直接阻断。
                                  </p>
                                </div>
                                <FormControl>
                                  <Switch checked={field.value} onCheckedChange={field.onChange} />
                                </FormControl>
                              </FormItem>
                            )}
                          />
                        </div>

                        <div className="rounded-[12px] border border-border/70 bg-muted/20 p-4">
                          <div className="flex items-center gap-2 text-sm font-medium text-foreground">
                            <CheckCircle2 className="size-4 text-primary" />
                            提交前摘要
                          </div>
                          <div className="mt-3 grid gap-3 sm:grid-cols-2">
                            <div className="rounded-[8px] border border-border/70 bg-background/80 px-3 py-2.5">
                              <div className="text-[11px] text-muted-foreground">文档数量</div>
                              <div className="mt-1 text-sm font-medium text-foreground">{selectedFileNames.length} 份</div>
                            </div>
                            <div className="rounded-[8px] border border-border/70 bg-background/80 px-3 py-2.5">
                              <div className="text-[11px] text-muted-foreground">已选 Skill</div>
                              <div className="mt-1 text-sm font-medium text-foreground">
                                {selectedSkillLabels.length > 0
                                  ? selectedSkillLabels.join("、")
                                  : "未选择"}
                              </div>
                            </div>
                            <div className="rounded-[8px] border border-border/70 bg-background/80 px-3 py-2.5">
                              <div className="text-[11px] text-muted-foreground">案例名称</div>
                              <div className="mt-1 text-sm font-medium text-foreground">
                                {caseNameValue?.trim() || "提交时自动生成"}
                              </div>
                            </div>
                            <div className="rounded-[8px] border border-border/70 bg-background/80 px-3 py-2.5">
                              <div className="text-[11px] text-muted-foreground">案例标识</div>
                              <div className="mt-1 text-sm font-medium text-foreground">
                                {patientIdValue?.trim() || "提交时自动生成"}
                              </div>
                            </div>
                          </div>
                        </div>
                      </>
                    ) : null}

                    <div className="flex flex-col gap-3 border-t border-border/80 pt-5 sm:flex-row sm:items-center sm:justify-between">
                      <div className="text-sm leading-6 text-muted-foreground">
                        当前步骤完成后即可继续；如需暂存，草稿只保存表单值，不保存本地文件句柄。
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {currentStep > 1 ? (
                          <Button type="button" variant="outline" onClick={handlePrevStep}>
                            <ArrowLeft className="size-4" />
                            上一步
                          </Button>
                        ) : null}
                        {currentStep < 3 ? (
                          <Button type="button" onClick={() => void handleNextStep()}>
                            下一步
                            <ArrowRight className="size-4" />
                          </Button>
                        ) : (
                          <Button type="submit" disabled={submitting}>
                            {submitting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                            开始分析
                          </Button>
                        )}
                      </div>
                    </div>
                  </form>
                </PageSectionCard>
              </Form>
            </div>

            <div className="space-y-4">
              <Card className="gap-0">
                <CardHeader className="border-b border-border/80">
                  <CardTitle>当前进度</CardTitle>
                  <CardDescription>随时查看当前所处步骤，以及已选择的文档和 Skill 数量。</CardDescription>
                </CardHeader>
                <CardContent className="space-y-3 px-6 py-4">
                  <div className="flex items-center justify-between text-sm">
                    <span className="text-muted-foreground">当前步骤</span>
                    <Badge variant="info">{REVIEW_STEPS[currentStep - 1].title}</Badge>
                  </div>
                  <div className="flex items-center justify-between text-sm">
                    <span className="text-muted-foreground">已选文档</span>
                    <span className="font-medium text-foreground">{selectedFileNames.length} 份</span>
                  </div>
                  <div className="flex items-center justify-between text-sm">
                    <span className="text-muted-foreground">已选 Skill</span>
                    <span className="font-medium text-foreground">{selectedSkillLabels.length} 个</span>
                  </div>
                  <div className="flex items-center justify-between text-sm">
                    <span className="text-muted-foreground">提交后状态</span>
                    <span className="font-medium text-foreground">自动跟踪进度</span>
                  </div>
                </CardContent>
              </Card>

              <Card className="gap-0">
                <CardHeader className="border-b border-border/80">
                  <CardTitle>配置摘要</CardTitle>
                  <CardDescription>这里显示当前表单值，方便在提交前再核对一遍。</CardDescription>
                </CardHeader>
                <CardContent className="space-y-4 px-6 py-4">
                  <div className="space-y-2">
                    <div className="text-xs text-muted-foreground">基础信息</div>
                    <div className="flex flex-wrap gap-2">
                      <Badge variant="outline">{caseNameValue?.trim() || "案例名自动生成"}</Badge>
                      <Badge variant="outline">{patientIdValue?.trim() || "案例标识自动生成"}</Badge>
                      <Badge variant="outline">
                        {{
                          inpatient: "住院",
                          outpatient: "门诊",
                          other: "其他",
                        }[selectedSourceType]}
                      </Badge>
                      {selectedVisitDate ? <Badge variant="outline">{selectedVisitDate}</Badge> : null}
                    </div>
                  </div>

                  <div className="space-y-2">
                    <div className="text-xs text-muted-foreground">Skill 与运行策略</div>
                    <div className="flex flex-wrap gap-2">
                      {selectedSkillLabels.length ? (
                        selectedSkillLabels.map((label) => (
                          <Badge key={label} variant="secondary" className="max-w-full truncate">
                            {label}
                          </Badge>
                        ))
                      ) : (
                        <Badge variant="secondary">尚未选择 Skill</Badge>
                      )}
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <Badge variant="outline">
                        证据详情: {selectedEvidenceDetailLevel === "full" ? "完整" : "简略"}
                      </Badge>
                      <Badge variant={strictModeEnabled ? "info" : "secondary"}>
                        严格模式: {strictModeEnabled ? "开启" : "关闭"}
                      </Badge>
                      <Badge variant={insufficientJudgementEnabled ? "info" : "secondary"}>
                        信息不足结论: {insufficientJudgementEnabled ? "允许" : "关闭"}
                      </Badge>
                    </div>
                  </div>
                </CardContent>
              </Card>

              <Alert>
                <Info className="h-4 w-4" />
                <AlertDescription>
                  提交成功后会清空草稿并切换到实时进度面板；执行完成后自动跳转到结果详情页。
                </AlertDescription>
              </Alert>
            </div>
          </div>
        </div>
      </Main>
    </>
  );
}
