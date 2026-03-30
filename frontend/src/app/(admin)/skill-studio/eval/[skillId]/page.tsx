"use client";

import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { statusBadgeVariant } from "@/lib/badge-styles";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  EvalCase,
  EvalIteration,
  SkillItem,
  SkillVersion,
  fetchEvalCases,
  createEvalCase,
  updateEvalCase,
  deactivateEvalCase,
  runEval,
  fetchIterations,
  getSkillDetail,
  listSkillVersions,
} from "@/lib/api";
import {
  ArrowLeft,
  BarChart3,
  FlaskConical,
  Loader2,
  Pencil,
  Play,
  Plus,
  Trash2,
} from "lucide-react";
import {
  buildEvalWorkbenchHref,
  normalizeStudioEditorHref,
  normalizeStudioReturnHref,
  withStudioEvalContext,
} from "@/lib/skill-studio-navigation";

type AssertionDraft = { text: string; weight: number };

function EvalStatCard({
  label,
  value,
  hint,
  tone = "default",
}: {
  label: string;
  value: string;
  hint: string;
  tone?: "default" | "success" | "info";
}) {
  return (
    <div
      className={[
        "rounded-2xl border px-4 py-4 shadow-sm backdrop-blur",
        tone === "success"
          ? "border-success-border/60 bg-success-bg/60"
          : tone === "info"
            ? "border-info/30 bg-info/5"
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

export default function EvalConfigPage() {
  const params = useParams();
  const router = useRouter();
  const searchParams = useSearchParams();
  const skillId = params.skillId as string;
  const studioReturnHref = normalizeStudioReturnHref(searchParams.get("returnTo"));
  const editorHref = normalizeStudioEditorHref(skillId, searchParams.get("editorHref"));

  function buildEvalHref(path: string): string {
    return withStudioEvalContext(path, skillId, studioReturnHref, editorHref);
  }

  const [skill, setSkill] = useState<SkillItem | null>(null);
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [cases, setCases] = useState<EvalCase[]>([]);
  const [iterations, setIterations] = useState<EvalIteration[]>([]);
  const [loading, setLoading] = useState(true);

  // Case editor dialog
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingCase, setEditingCase] = useState<EvalCase | null>(null);
  const [caseName, setCaseName] = useState("");
  const [inputText, setInputText] = useState("");
  const [expectedOutput, setExpectedOutput] = useState("");
  const [assertions, setAssertions] = useState<AssertionDraft[]>([]);
  const [saving, setSaving] = useState(false);

  // Run eval
  const [selectedVersionId, setSelectedVersionId] = useState("");
  const [running, setRunning] = useState(false);

  const loadData = useCallback(async () => {
    try {
      const [sk, cs, its, vs] = await Promise.all([
        getSkillDetail(skillId),
        fetchEvalCases(skillId),
        fetchIterations(skillId),
        listSkillVersions(skillId),
      ]);
      setSkill(sk);
      setCases(cs);
      setIterations(its);
      setVersions(vs);
      setSelectedVersionId((previous) => {
        if (previous || vs.length === 0) {
          return previous;
        }
        const published = vs.find((v) => v.is_published);
        return published?.skill_version_id ?? vs[0].skill_version_id;
      });
    } catch {
      toast.error("加载数据失败");
    } finally {
      setLoading(false);
    }
  }, [skillId]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  // Polling for running iterations
  useEffect(() => {
    const hasActive = iterations.some((it) =>
      ["pending", "running", "grading"].includes(it.status)
    );
    if (!hasActive) return;
    const timer = setInterval(async () => {
      const its = await fetchIterations(skillId);
      setIterations(its);
    }, 3000);
    return () => clearInterval(timer);
  }, [iterations, skillId]);

  const openCreateDialog = () => {
    setEditingCase(null);
    setCaseName("");
    setInputText("");
    setExpectedOutput("");
    setAssertions([{ text: "", weight: 1.0 }]);
    setDialogOpen(true);
  };

  const openEditDialog = (c: EvalCase) => {
    setEditingCase(c);
    setCaseName(c.case_name);
    setInputText(c.input_text);
    setExpectedOutput(c.expected_output ?? "");
    setAssertions(
      c.assertions?.length
        ? c.assertions.map((a) => ({ text: a.text, weight: a.weight }))
        : [{ text: "", weight: 1.0 }]
    );
    setDialogOpen(true);
  };

  const handleSaveCase = async () => {
    if (!caseName.trim() || !inputText.trim()) {
      toast.error("用例名称和输入不能为空");
      return;
    }
    const validAssertions = assertions.filter((a) => a.text.trim());
    setSaving(true);
    try {
      if (editingCase) {
        await updateEvalCase(skillId, editingCase.case_id, {
          case_name: caseName,
          input_text: inputText,
          expected_output: expectedOutput || undefined,
          assertions: validAssertions,
        });
        toast.success("用例已更新");
      } else {
        await createEvalCase(skillId, {
          case_name: caseName,
          input_text: inputText,
          expected_output: expectedOutput || undefined,
          assertions: validAssertions,
        });
        toast.success("用例已创建");
      }
      setDialogOpen(false);
      const cs = await fetchEvalCases(skillId);
      setCases(cs);
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  const handleDeactivate = async (caseId: string) => {
    try {
      await deactivateEvalCase(skillId, caseId);
      toast.success("用例已删除");
      const cs = await fetchEvalCases(skillId);
      setCases(cs);
    } catch {
      toast.error("删除失败");
    }
  };

  const handleRunEval = async () => {
    if (!selectedVersionId) {
      toast.error("请选择版本");
      return;
    }
    if (cases.length === 0) {
      toast.error("请先添加测试用例");
      return;
    }
    setRunning(true);
    try {
      const result = await runEval(skillId, { version_id: selectedVersionId });
      toast.success("评测已启动");
      const its = await fetchIterations(skillId);
      setIterations(its);
      // Navigate to the iteration detail
      router.push(
        buildEvalHref(`/skill-studio/eval/${skillId}/iterations/${result.iteration_id}`)
      );
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : "启动评测失败");
    } finally {
      setRunning(false);
    }
  };

  if (loading) {
    return (
      <>
        <Header
          breadcrumbs={[
            { label: "Skill Studio", href: studioReturnHref },
            { label: "评测工作台" },
          ]}
        />
        <Main className="flex min-h-[40vh] items-center justify-center">
          <Loader2 className="h-6 w-6 animate-spin" />
        </Main>
      </>
    );
  }

  const publishedVersion = versions.find((v) => v.is_published);
  const latestIteration = [...iterations].sort(
    (a, b) => b.iteration_number - a.iteration_number,
  )[0];
  const latestCompleted = [...iterations]
    .filter((it) => it.summary)
    .sort((a, b) => b.iteration_number - a.iteration_number)[0];

  return (
    <>
      <Header
        breadcrumbs={[
          { label: "Skill Studio", href: studioReturnHref },
          { label: "评测工作台" },
        ]}
      />
      <Main className="space-y-6">
        <section className="rounded-[28px] border border-border/70 bg-[radial-gradient(circle_at_top_left,rgba(14,165,233,0.12),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="grid gap-5 xl:grid-cols-[1.15fr_0.85fr] xl:items-end">
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-9 w-9 rounded-full border border-border/70 bg-background/80"
                  onClick={() => router.push(editorHref)}
                >
                  <ArrowLeft className="h-4 w-4" />
                </Button>
                <Badge variant="outline" className="bg-background/70">
                  Eval Studio
                </Badge>
                {publishedVersion ? (
                  <Badge variant="secondary" className="bg-background/80">
                    已发布 {publishedVersion.version_label}
                  </Badge>
                ) : null}
                {latestIteration ? (
                  <Badge variant="secondary" className="bg-background/80">
                    最近迭代 #{latestIteration.iteration_number}
                  </Badge>
                ) : null}
              </div>

              <div className="space-y-2">
                <h1 className="text-3xl font-semibold tracking-tight text-foreground">
                  {skill?.skill_name ?? skillId} 评测工作台
                </h1>
                <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
                  管理测试用例、选择待评测版本、发起自动评分并跟踪迭代效果，方便快速比较不同版本的表现。
                </p>
              </div>
            </div>

            <div className="rounded-3xl border border-border/70 bg-background/85 p-4 shadow-sm">
              <div className="space-y-3">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">
                  当前评测版本
                </div>
                <Select value={selectedVersionId} onValueChange={setSelectedVersionId}>
                  <SelectTrigger className="w-full bg-background">
                    <SelectValue placeholder="选择版本" />
                  </SelectTrigger>
                  <SelectContent>
                    {versions.map((v) => (
                      <SelectItem key={v.skill_version_id} value={v.skill_version_id}>
                        {v.version_label}
                        {v.is_published ? " (published)" : ""}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <div className="flex flex-wrap gap-2">
                  <Button
                    variant="outline"
                    onClick={() =>
                      router.push(buildEvalHref(`/skill-studio/eval/${skillId}/benchmark`))
                    }
                  >
                    <BarChart3 className="mr-1.5 h-4 w-4" />
                    Benchmark
                  </Button>
                  <Button onClick={handleRunEval} disabled={running || cases.length === 0}>
                    {running ? (
                      <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />
                    ) : (
                      <Play className="mr-1.5 h-4 w-4" />
                    )}
                    开始评测
                  </Button>
                </div>
              </div>
            </div>
          </div>

          <div className="mt-5 grid gap-3 md:grid-cols-3">
            <EvalStatCard
              label="测试集覆盖"
              value={`${cases.length}/20`}
              hint="最多维护 20 个主测试用例，用于版本间对比。"
              tone="info"
            />
            <EvalStatCard
              label="历史迭代"
              value={String(iterations.length)}
              hint={
                latestIteration
                  ? `最近一次为 #${latestIteration.iteration_number}，状态 ${latestIteration.status}`
                  : "还没有发起过评测。"
              }
            />
            <EvalStatCard
              label="最新通过率"
              value={
                latestCompleted?.summary
                  ? `${(latestCompleted.summary.with_pass_rate * 100).toFixed(0)}%`
                  : "—"
              }
              hint={
                latestCompleted?.summary
                  ? `相对 baseline ${latestCompleted.summary.delta >= 0 ? "+" : ""}${(latestCompleted.summary.delta * 100).toFixed(0)}%`
                  : "完成一次评测后会显示 with_skill 表现。"
              }
              tone={
                latestCompleted?.summary?.delta != null &&
                latestCompleted.summary.delta >= 0
                  ? "success"
                  : "default"
              }
            />
          </div>
        </section>

        <PageSectionCard
          title={`测试用例 (${cases.length}/20)`}
          description="用例保持轻量，但需要覆盖主要任务形态和边界输入。"
          action={
            <Button variant="outline" size="sm" onClick={openCreateDialog}>
              <Plus className="mr-1 h-4 w-4" />
              添加用例
            </Button>
          }
        >
          <div className="px-6 py-5">
            {cases.length === 0 ? (
              <EmptyState
                icon={<FlaskConical className="h-10 w-10" />}
                title="还没有测试用例"
                description="先补几条代表性输入，再启动第一轮评测，后面的 benchmark 才有对比价值。"
                action={
                  <Button variant="outline" size="sm" onClick={openCreateDialog}>
                    <Plus className="mr-1 h-4 w-4" />
                    新建第一个用例
                  </Button>
                }
              />
            ) : (
              <div className="grid gap-3 lg:grid-cols-2">
                {cases.map((c, idx) => (
                  <div
                    key={c.case_id}
                    className="rounded-2xl border border-border/70 bg-background/90 p-4 shadow-sm"
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="space-y-1">
                        <div className="text-sm font-semibold text-foreground">
                          #{idx + 1} {c.case_name}
                        </div>
                        <p className="line-clamp-3 text-xs leading-5 text-muted-foreground">
                          输入: {c.input_text}
                        </p>
                      </div>
                      <div className="flex gap-1">
                        <Button
                          variant="ghost"
                          size="icon"
                          className="h-8 w-8"
                          aria-label="编辑"
                          onClick={() => openEditDialog(c)}
                        >
                          <Pencil className="h-3.5 w-3.5" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="icon"
                          className="h-8 w-8 text-destructive"
                          aria-label="删除"
                          onClick={() => handleDeactivate(c.case_id)}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    </div>
                    {c.assertions?.length > 0 ? (
                      <div className="mt-3 flex flex-wrap gap-1.5">
                        {c.assertions.map((a, i) => (
                          <Badge key={i} variant="outline" className="text-xs">
                            {a.text}
                          </Badge>
                        ))}
                      </div>
                    ) : null}
                  </div>
                ))}
              </div>
            )}
          </div>
        </PageSectionCard>

        <PageSectionCard
          title="迭代历史"
          description="查看各版本的评测记录，并进入单轮详情做 case-by-case 对比。"
        >
          <div className="px-6 py-5">
            {iterations.length === 0 ? (
              <EmptyState
                icon={<BarChart3 className="h-10 w-10" />}
                title="还没有评测记录"
                description="选择一个技能版本并运行评测，系统会自动把你带到该轮详情页。"
              />
            ) : (
              <div className="space-y-3">
                <div className="hidden grid-cols-[72px_1fr_110px_110px_88px] gap-3 px-3 text-xs font-medium text-muted-foreground md:grid">
                  <span>轮次</span>
                  <span>版本</span>
                  <span>通过率</span>
                  <span>状态</span>
                  <span>操作</span>
                </div>
                {iterations.map((it) => {
                  const summary = it.summary;
                  const passRate = summary?.with_pass_rate;
                  const versionLabel =
                    versions.find((v) => v.skill_version_id === it.version_id)
                      ?.version_label ?? it.version_id.slice(0, 8);
                  return (
                    <div
                      key={it.iteration_id}
                      className="grid gap-3 rounded-2xl border border-border/70 bg-background/90 px-4 py-3 shadow-sm md:grid-cols-[72px_1fr_110px_110px_88px] md:items-center"
                    >
                      <div className="text-sm font-mono text-foreground">
                        #{it.iteration_number}
                      </div>
                      <div className="space-y-1">
                        <div className="truncate text-sm font-medium text-foreground">
                          {versionLabel}
                        </div>
                        <div className="text-xs text-muted-foreground md:hidden">
                          {passRate != null
                            ? `通过率 ${(passRate * 100).toFixed(0)}%`
                            : "尚未生成通过率"}
                        </div>
                      </div>
                      <div className="hidden text-sm text-foreground md:block">
                        {passRate != null ? `${(passRate * 100).toFixed(0)}%` : "—"}
                      </div>
                      <div>
                        <Badge variant={statusBadgeVariant(it.status)}>
                          {it.status}
                        </Badge>
                      </div>
                      <div>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-8"
                          onClick={() =>
                            router.push(
                              buildEvalHref(`/skill-studio/eval/${skillId}/iterations/${it.iteration_id}`),
                            )
                          }
                        >
                          查看
                        </Button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </PageSectionCard>
      </Main>

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="max-h-[80vh] max-w-lg overflow-y-auto">
          <DialogHeader>
            <DialogTitle>{editingCase ? "编辑测试用例" : "新建测试用例"}</DialogTitle>
          </DialogHeader>
          <div className="mt-2 space-y-4">
            <div>
              <label className="text-sm font-medium">用例名称</label>
              <Input
                value={caseName}
                onChange={(e) => setCaseName(e.target.value)}
                placeholder="如：查询感染防控联系人"
              />
            </div>
            <div>
              <label className="text-sm font-medium">输入文本</label>
              <Textarea
                value={inputText}
                onChange={(e) => setInputText(e.target.value)}
                placeholder="模拟用户输入..."
                rows={3}
              />
            </div>
            <div>
              <label className="text-sm font-medium">期望输出（可选）</label>
              <Textarea
                value={expectedOutput}
                onChange={(e) => setExpectedOutput(e.target.value)}
                placeholder="期望输出的自然语言描述..."
                rows={2}
              />
            </div>
            <div>
              <label className="text-sm font-medium">断言</label>
              <div className="mt-1 space-y-2">
                {assertions.map((a, i) => (
                  <div key={i} className="flex items-center gap-2">
                    <Input
                      value={a.text}
                      onChange={(e) => {
                        const next = [...assertions];
                        next[i] = { ...next[i], text: e.target.value };
                        setAssertions(next);
                      }}
                      placeholder="如：包含联系人姓名"
                      className="flex-1"
                    />
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-8 w-8 shrink-0 text-destructive"
                      onClick={() =>
                        setAssertions(assertions.filter((_, j) => j !== i))
                      }
                      disabled={assertions.length <= 1}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                ))}
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() =>
                    setAssertions([...assertions, { text: "", weight: 1.0 }])
                  }
                >
                  <Plus className="mr-1 h-3.5 w-3.5" />
                  添加断言
                </Button>
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <Button variant="outline" onClick={() => setDialogOpen(false)}>
                取消
              </Button>
              <Button onClick={() => void handleSaveCase()} disabled={saving}>
                {saving ? <Loader2 className="mr-1 h-4 w-4 animate-spin" /> : null}
                保存
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
