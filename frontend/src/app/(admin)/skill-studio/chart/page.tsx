"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { FileText, Loader2, Plus } from "lucide-react";
import {
  chartStudioCreateSkill,
  chartStudioListPresets,
  listSkills,
  type ChartStudioPresets,
  type SkillItem,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { ChartRulePreviewButton } from "@/components/chart-skill/ChartRulePreviewButton";

export default function ChartSkillListPage() {
  const router = useRouter();
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [presets, setPresets] = useState<ChartStudioPresets | null>(null);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [newCode, setNewCode] = useState("");
  const [clinicalMode, setClinicalMode] = useState<"clinical_case" | "clinical_event">("clinical_case");

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [skillData, presetData] = await Promise.all([
        listSkills({}),
        chartStudioListPresets(),
      ]);
      setSkills(
        (skillData || []).filter(
          (s: SkillItem) =>
            s.skill_scope === "case" ||
            (s.execution_profile === "medical_strict" &&
              (s.runtime_adapter === "clinical_case" ||
                s.runtime_adapter === "clinical_event" ||
                s.capability_type === "chart_qc" ||
                s.capability_type === "clinical_event")) ||
            s.capability_type === "chart_qc" ||
            s.capability_type === "clinical_event" ||
            s.skill_category === "record" ||
            s.skill_category === "药学点评" ||
            s.skill_category === "医疗质控",
        ),
      );
      setPresets(presetData);
    } catch {
      toast.error("加载失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleCreate = useCallback(async () => {
    if (!newName.trim() || !newCode.trim()) {
      toast.error("请填写技能名称和编码");
      return;
    }
    setCreating(true);
    try {
      const result = await chartStudioCreateSkill({
        skill_name: newName.trim(),
        skill_code: newCode.trim(),
        preset_bundle_id: clinicalMode === "clinical_case" ? "chart_qc_inpatient_v1" : undefined,
        clinical_mode: clinicalMode,
      });
      toast.success("技能已创建");
      setDialogOpen(false);
      setNewName("");
      setNewCode("");
      setClinicalMode("clinical_case");
      router.push(`/skill-studio/chart/${result.skill_id}`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "创建失败");
    } finally {
      setCreating(false);
    }
  }, [newName, newCode, router]);

  return (
    <>
      <Header
        breadcrumbs={[
          { label: "创作中心", href: "/skill-studio" },
          { label: "病历工作台" },
        ]}
      />
      <Main>
        <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="text-xl font-bold">病历工作台</h2>
            <p className="text-caption-light text-muted-foreground mt-0.5">
              维护已生成的病历质控、事件触发和病例型临床方法
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" asChild>
              <Link href="/skills/nl-author">
                新建临床方法
              </Link>
            </Button>
            <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
              <DialogTrigger asChild>
                <Button size="sm" variant="outline">
                  <Plus className="mr-1 h-4 w-4" />
                  高级创建
                </Button>
              </DialogTrigger>
              <DialogContent>
                <DialogHeader>
                  <DialogTitle>高级创建：病历质控 / 事件触发技能</DialogTitle>
                  <DialogDescription>
                    普通用药点评或新的临床方法建议从“新建临床方法”开始；这里适合高级用户手工创建病历质控或事件触发技能。
                  </DialogDescription>
                </DialogHeader>
                <div className="space-y-3 py-2">
                  <div className="space-y-1.5">
                    <Label>技能模式</Label>
                    <div className="grid grid-cols-2 gap-2">
                      <Button
                        type="button"
                        variant={clinicalMode === "clinical_case" ? "default" : "outline"}
                        onClick={() => setClinicalMode("clinical_case")}
                      >
                        病例型
                      </Button>
                      <Button
                        type="button"
                        variant={clinicalMode === "clinical_event" ? "default" : "outline"}
                        onClick={() => setClinicalMode("clinical_event")}
                      >
                        事件触发型
                      </Button>
                    </div>
                    <p className="text-badge text-muted-foreground">
                      {clinicalMode === "clinical_event"
                        ? "用于实验室结果、医嘱、出院等事件触发的临床技能。"
                        : "用于住院病历质控、病例点评等病例型临床技能。"}
                    </p>
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="new-name">技能名称</Label>
                    <Input
                      id="new-name"
                      placeholder="例：消化内科病历质控"
                      value={newName}
                      onChange={(e) => setNewName(e.target.value)}
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="new-code">技能编码</Label>
                    <Input
                      id="new-code"
                      placeholder={clinicalMode === "clinical_event" ? "例：lab-alert-review" : "例：gastro-chart-qc"}
                      value={newCode}
                      onChange={(e) => setNewCode(e.target.value)}
                    />
                  </div>
                </div>
                <DialogFooter>
                  <Button
                    variant="outline"
                    onClick={() => setDialogOpen(false)}
                    disabled={creating}
                  >
                    取消
                  </Button>
                  <Button onClick={handleCreate} disabled={creating}>
                    {creating && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
                    创建
                  </Button>
                </DialogFooter>
              </DialogContent>
            </Dialog>
          </div>
        </div>

        {loading ? (
          <div className="flex h-64 items-center justify-center">
            <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
          </div>
        ) : skills.length === 0 ? (
          <div className="flex h-64 flex-col items-center justify-center text-center">
            <FileText className="h-10 w-10 text-muted-foreground/50 mb-3" />
            <p className="text-caption-light text-muted-foreground">
              还没有可维护的病历类技能；普通用药点评请从“新建临床方法”开始
            </p>
          </div>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {skills.map((skill) => (
              <Card key={skill.skill_id} className="transition-shadow hover:shadow-md">
                <CardHeader className="pb-2">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0 flex-1">
                      <CardTitle
                        className="truncate text-sm"
                        title={skill.skill_name}
                      >
                        {skill.skill_name}
                      </CardTitle>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      <Badge variant={skill.runtime_adapter === "clinical_event" ? "secondary" : "outline"}>
                        {skill.runtime_adapter === "clinical_event" ? "事件" : "病例"}
                      </Badge>
                      <Badge
                        variant={
                          skill.status === "published"
                            ? "default"
                            : skill.status === "draft"
                              ? "secondary"
                              : "outline"
                        }
                      >
                        {skill.status === "published"
                          ? "已发布"
                          : skill.status === "draft"
                            ? "草稿"
                            : skill.status}
                      </Badge>
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="min-w-0 space-y-1 pb-3 text-badge text-muted-foreground">
                  <div className="truncate" title={skill.skill_code}>
                    {skill.skill_code}
                  </div>
                  <div className="truncate" title={skill.published_version
                    ? `已发布: ${skill.published_version}`
                    : `最新: ${skill.current_version || "-"}`}>
                    {skill.published_version
                      ? `已发布: ${skill.published_version}`
                      : `最新: ${skill.current_version || "-"}`}
                  </div>
                </CardContent>
                <CardFooter className="gap-2 pt-0">
                  <ChartRulePreviewButton skillId={skill.skill_id} skillName={skill.skill_name} />
                  <Button size="sm" asChild className="ml-auto">
                    <Link href={`/skill-studio/chart/${skill.skill_id}?returnTo=/skill-studio/chart`}>
                      进入工作台
                    </Link>
                  </Button>
                </CardFooter>
              </Card>
            ))}
          </div>
        )}
      </Main>
    </>
  );
}
