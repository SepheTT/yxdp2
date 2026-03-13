"use client";

import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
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
  EvalAssertion,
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
import { ArrowLeft, Plus, Pencil, Trash2, Play, BarChart3, Loader2 } from "lucide-react";

type AssertionDraft = { text: string; weight: number };

function statusBadge(status: string) {
  const map: Record<string, string> = {
    pending: "bg-gray-100 text-gray-700",
    running: "bg-blue-100 text-blue-700",
    grading: "bg-yellow-100 text-yellow-700",
    review: "bg-purple-100 text-purple-700",
    completed: "bg-green-100 text-green-700",
    failed: "bg-red-100 text-red-700",
  };
  return <Badge className={map[status] ?? ""}>{status}</Badge>;
}

export default function EvalConfigPage() {
  const params = useParams();
  const router = useRouter();
  const skillId = params.skillId as string;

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
      if (vs.length > 0 && !selectedVersionId) {
        const published = vs.find((v) => v.is_published);
        setSelectedVersionId(published?.skill_version_id ?? vs[0].skill_version_id);
      }
    } catch {
      toast.error("加载数据失败");
    } finally {
      setLoading(false);
    }
  }, [skillId, selectedVersionId]);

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
        `/skill-studio/eval/${skillId}/iterations/${result.iteration_id}`
      );
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : "启动评测失败");
    } finally {
      setRunning(false);
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <Loader2 className="h-6 w-6 animate-spin" />
      </div>
    );
  }

  return (
    <div className="flex flex-col h-full max-w-5xl mx-auto px-6 py-6 space-y-6 overflow-y-auto">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <Button
            variant="ghost"
            size="icon"
            onClick={() => router.push(`/skill-studio/prompt/${skillId}`)}
          >
            <ArrowLeft className="h-4 w-4" />
          </Button>
          <div>
            <h1 className="text-xl font-semibold">
              评测 — {skill?.skill_name ?? skillId}
            </h1>
            <p className="text-sm text-muted-foreground">
              配置测试用例，运行自动化评测，查看历史记录
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => router.push(`/skill-studio/eval/${skillId}/benchmark`)}
          >
            <BarChart3 className="h-4 w-4 mr-1" />
            Benchmark
          </Button>
          <Select value={selectedVersionId} onValueChange={setSelectedVersionId}>
            <SelectTrigger className="w-48">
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
          <Button onClick={handleRunEval} disabled={running || cases.length === 0}>
            {running ? (
              <Loader2 className="h-4 w-4 mr-1 animate-spin" />
            ) : (
              <Play className="h-4 w-4 mr-1" />
            )}
            开始评测
          </Button>
        </div>
      </div>

      {/* Test Cases */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between pb-3">
          <CardTitle className="text-base">测试用例 ({cases.length}/20)</CardTitle>
          <Button variant="outline" size="sm" onClick={openCreateDialog}>
            <Plus className="h-4 w-4 mr-1" />
            添加用例
          </Button>
        </CardHeader>
        <CardContent>
          {cases.length === 0 ? (
            <p className="text-sm text-muted-foreground text-center py-8">
              暂无测试用例，点击上方按钮添加
            </p>
          ) : (
            <div className="space-y-3">
              {cases.map((c, idx) => (
                <div
                  key={c.case_id}
                  className="border rounded-lg p-3 space-y-1"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-medium text-sm">
                      #{idx + 1} {c.case_name}
                    </span>
                    <div className="flex gap-1">
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-7 w-7"
                        onClick={() => openEditDialog(c)}
                      >
                        <Pencil className="h-3.5 w-3.5" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-7 w-7 text-red-500"
                        onClick={() => handleDeactivate(c.case_id)}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                  <p className="text-xs text-muted-foreground line-clamp-2">
                    输入: {c.input_text}
                  </p>
                  {c.assertions?.length > 0 && (
                    <div className="flex gap-1 flex-wrap mt-1">
                      {c.assertions.map((a, i) => (
                        <Badge key={i} variant="outline" className="text-xs">
                          {a.text}
                        </Badge>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Iteration History */}
      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-base">迭代历史</CardTitle>
        </CardHeader>
        <CardContent>
          {iterations.length === 0 ? (
            <p className="text-sm text-muted-foreground text-center py-4">
              暂无评测记录
            </p>
          ) : (
            <div className="space-y-2">
              <div className="grid grid-cols-[60px_1fr_100px_100px_80px] gap-2 text-xs font-medium text-muted-foreground px-2">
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
                    className="grid grid-cols-[60px_1fr_100px_100px_80px] gap-2 items-center text-sm border rounded-lg px-2 py-2"
                  >
                    <span className="font-mono">#{it.iteration_number}</span>
                    <span className="truncate">{versionLabel}</span>
                    <span>
                      {passRate != null ? `${(passRate * 100).toFixed(0)}%` : "—"}
                    </span>
                    <span>{statusBadge(it.status)}</span>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-7"
                      onClick={() =>
                        router.push(
                          `/skill-studio/eval/${skillId}/iterations/${it.iteration_id}`
                        )
                      }
                    >
                      查看
                    </Button>
                  </div>
                );
              })}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Case Editor Dialog */}
      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="max-w-lg max-h-[80vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>
              {editingCase ? "编辑测试用例" : "新建测试用例"}
            </DialogTitle>
          </DialogHeader>
          <div className="space-y-4 mt-2">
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
              <div className="space-y-2 mt-1">
                {assertions.map((a, i) => (
                  <div key={i} className="flex gap-2 items-center">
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
                      className="h-8 w-8 shrink-0 text-red-500"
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
                  <Plus className="h-3.5 w-3.5 mr-1" />
                  添加断言
                </Button>
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <Button variant="outline" onClick={() => setDialogOpen(false)}>
                取消
              </Button>
              <Button onClick={handleSaveCase} disabled={saving}>
                {saving && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
                保存
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
