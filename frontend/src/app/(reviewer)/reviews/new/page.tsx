"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod/v4";
import { CheckCircle2, Clock, XCircle, Loader2, Info } from "lucide-react";
import {
  CreateReviewPayload,
  PHASE_GROUPS,
  type PhaseGroup,
  type ProgressEvent,
  type ReviewType,
  REVIEW_TYPE_OPTIONS,
  type SkillItem,
  createReview,
  listSkills,
  subscribeReviewProgress,
  uploadFiles,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle, CardAction } from "@/components/ui/card";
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
  review_types: z.array(z.string()).min(1, "请至少选择一个点评类型"),
  chief_complaint: z.string(),
  known_allergies: z.string(),
  comorbidities: z.array(z.string()),
  manual_notes: z.string(),
  strict_mode: z.boolean(),
  evidence_detail_level: z.enum(["brief", "full"]),
  allow_insufficient_judgement: z.boolean(),
  selected_skill_ids: z.array(z.string()),
});

type NewReviewValues = z.infer<typeof newReviewSchema>;

const REVIEW_DRAFT_KEY = "phase1_review_draft_v1";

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
    return "未命名病历";
  }
  const first = stripExtension(files[0]?.name || "") || "病历";
  if (files.length === 1) {
    return first;
  }
  return `${first} 等${files.length}份病历`;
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
        <CardTitle>点评进行中</CardTitle>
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
                      ps.status === "error" && "text-destructive",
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
                    <div className="text-xs text-destructive mt-0.5">执行出错</div>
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
      review_types: [],
      chief_complaint: "",
      known_allergies: "",
      comorbidities: [],
      manual_notes: "",
      strict_mode: true,
      evidence_detail_level: "full",
      allow_insufficient_judgement: true,
      selected_skill_ids: [],
    },
  });

  const [uploadFilesState, setUploadFilesState] = useState<File[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [skillsLoading, setSkillsLoading] = useState(false);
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
  const selectedReviewTypes = form.watch("review_types") ?? [];
  const skillOptions = useMemo(() => {
    const reviewTypeSet = new Set(selectedReviewTypes);
    const scoped = reviewTypeSet.size
      ? skills.filter((skill) => reviewTypeSet.has(skill.applicable_review_type))
      : skills;
    return scoped.map((skill) => ({
      label: `${skill.skill_name} (${skill.skill_code})`,
      value: skill.skill_id,
    }));
  }, [selectedReviewTypes, skills]);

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
    async function loadPublishedSkills(): Promise<void> {
      setSkillsLoading(true);
      try {
        const items = await listSkills({ status: "published" });
        if (!active) {
          return;
        }
        setSkills(items);
      } catch (error) {
        if (!active) {
          return;
        }
        toast.error(error instanceof Error ? error.message : "加载已发布 Skill 失败");
      } finally {
        if (active) {
          setSkillsLoading(false);
        }
      }
    }
    void loadPublishedSkills();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    const reviewTypeSet = new Set(selectedReviewTypes);
    if (!reviewTypeSet.size) {
      return;
    }
    const allowedIds = new Set(
      skills.filter((item) => reviewTypeSet.has(item.applicable_review_type)).map((item) => item.skill_id),
    );
    const selectedIds: string[] = Array.isArray(form.getValues("selected_skill_ids"))
      ? form.getValues("selected_skill_ids")
      : [];
    const nextSelected = selectedIds.filter((id) => allowedIds.has(id));
    if (nextSelected.length !== selectedIds.length) {
      form.setValue("selected_skill_ids", nextSelected);
    }
  }, [form, selectedReviewTypes, skills]);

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
    const reviewTypes = (Array.isArray(values?.review_types) ? values.review_types : []) as ReviewType[];
    const sourceType = values?.source_type ?? "other";

    if (!reviewTypes.length) {
      toast.error("请至少选择一个点评类型");
      return;
    }
    if (!uploadFilesState.length) {
      toast.error("请先上传至少一个病历文件（支持 PDF/Word/文本）");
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
        review_types: reviewTypes,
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
          selected_skill_ids: values.selected_skill_ids || [],
        },
      };

      const run = await createReview(payload);
      window.localStorage.removeItem(REVIEW_DRAFT_KEY);
      toast.success(`点评任务已提交：${run.run_id}`);

      // Switch to progress tracking view
      startProgressTracking(run.run_id);
    } catch (error) {
      console.error("create review failed", error);
      const text = error instanceof Error ? error.message : "创建点评失败";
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
        <Card className="max-w-[920px]">
          <CardHeader>
            <CardTitle>开始任务</CardTitle>
          </CardHeader>
          <CardContent className="space-y-6">
            <Alert>
              <Info className="h-4 w-4" />
              <AlertDescription>
                先上传病历，再发起点评。系统会执行{"\u201c"}无证据不出结论{"\u201d"}的硬门禁。
              </AlertDescription>
            </Alert>

            <Form {...form}>
              <form onSubmit={form.handleSubmit(onFinish)} className="space-y-4">
                <FormField
                  control={form.control}
                  name="case_name"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>病例名称（可选，留空自动生成）</FormLabel>
                      <FormControl>
                        <Input placeholder="例如：张三住院病历（不填则按文件名生成）" {...field} />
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
                      <FormLabel>患者脱敏ID（可选，留空自动生成）</FormLabel>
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
                      <FormLabel>病历来源</FormLabel>
                      <Select onValueChange={field.onChange} value={field.value}>
                        <FormControl>
                          <SelectTrigger className="w-full">
                            <SelectValue placeholder="请选择病历来源" />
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

                <div className="space-y-2">
                  <FormLabel>病历文件（支持 PDF/Word/文本）</FormLabel>
                  <input
                    type="file"
                    accept=".pdf,.doc,.docx,.txt,.md,.rtf"
                    multiple
                    onChange={(event) => {
                      const files = event.target.files ? Array.from(event.target.files) : [];
                      setUploadFilesState(files);
                      const existingCaseName = String(form.getValues("case_name") || "").trim();
                      if (!existingCaseName && files.length) {
                        form.setValue("case_name", buildAutoCaseName(files));
                      }
                      const existingPatientId = String(form.getValues("patient_id_masked") || "").trim();
                      if (!existingPatientId) {
                        form.setValue("patient_id_masked", buildAutoPatientId());
                      }
                    }}
                  />
                  <div className="flex flex-wrap gap-1 mt-2">
                    {selectedFileNames.length ? (
                      selectedFileNames.map((name) => <Badge key={name} variant="secondary">{name}</Badge>)
                    ) : (
                      <span className="text-sm text-muted-foreground">尚未选择文件</span>
                    )}
                  </div>
                </div>

                <FormField
                  control={form.control}
                  name="review_types"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>点评类型</FormLabel>
                      <FormControl>
                        <MultiSelect
                          options={REVIEW_TYPE_OPTIONS}
                          value={field.value}
                          onChange={field.onChange}
                          placeholder="选择点评类型"
                        />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />

                <FormField
                  control={form.control}
                  name="selected_skill_ids"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>指定点评 Skill（可选）</FormLabel>
                      <FormControl>
                        <MultiSelect
                          options={skillOptions}
                          value={field.value}
                          onChange={field.onChange}
                          disabled={skillsLoading}
                          placeholder={
                            skillOptions.length
                              ? "选择要使用的已发布 Skill（不选则自动匹配）"
                              : "暂无可用 Skill，请先在 Skill 管理中发布"
                          }
                        />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />

                <FormField
                  control={form.control}
                  name="chief_complaint"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>主诉</FormLabel>
                      <FormControl>
                        <Textarea rows={3} placeholder="可选" {...field} />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />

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

                <FormField
                  control={form.control}
                  name="manual_notes"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>补充备注</FormLabel>
                      <FormControl>
                        <Textarea rows={4} placeholder="可选" {...field} />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />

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

                <FormField
                  control={form.control}
                  name="strict_mode"
                  render={({ field }) => (
                    <FormItem className="flex items-center gap-3">
                      <FormLabel>严格模式</FormLabel>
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
                    <FormItem className="flex items-center gap-3">
                      <FormLabel>允许信息不足结论</FormLabel>
                      <FormControl>
                        <Switch checked={field.value} onCheckedChange={field.onChange} />
                      </FormControl>
                    </FormItem>
                  )}
                />

                <div className="flex gap-2">
                  <Button type="submit" disabled={submitting}>
                    {submitting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                    开始点评
                  </Button>
                  <Button type="button" variant="outline" onClick={() => onSaveDraft()}>
                    保存草稿
                  </Button>
                </div>
              </form>
            </Form>
          </CardContent>
        </Card>
      </Main>
    </>
  );
}
