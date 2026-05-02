"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { FileText, Loader2, MoreHorizontal, Plus } from "lucide-react";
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

const SKILL_CODE_PATTERN = /^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/;

function formatCardDateTime(value?: string | null): string {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", { hour12: false });
}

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

  const trimmedNewCode = newCode.trim();
  const isNewCodeFormatInvalid = trimmedNewCode.length > 0 && !SKILL_CODE_PATTERN.test(trimmedNewCode);

  const resetCreateDialog = useCallback(() => {
    setNewName("");
    setNewCode("");
    setClinicalMode("clinical_case");
  }, []);

  const closeCreateDialog = useCallback(() => {
    setDialogOpen(false);
    resetCreateDialog();
  }, [resetCreateDialog]);

  const handleDialogOpenChange = useCallback((nextOpen: boolean) => {
    if (!nextOpen) {
      if (creating) return;
      closeCreateDialog();
      return;
    }
    setDialogOpen(true);
  }, [closeCreateDialog, creating]);

  const handleCreate = useCallback(async () => {
    const skillName = newName.trim();
    const skillCode = newCode.trim();
    if (!skillName || !skillCode) {
      toast.error("请填写技能名称和编码");
      return;
    }
    if (!SKILL_CODE_PATTERN.test(skillCode)) {
      toast.error("技能编码仅支持小写字母、数字和连字符");
      return;
    }
    setCreating(true);
    try {
      const result = await chartStudioCreateSkill({
        skill_name: skillName,
        skill_code: skillCode,
        preset_bundle_id: clinicalMode === "clinical_case" ? "chart_qc_inpatient_v1" : undefined,
        clinical_mode: clinicalMode,
      });
      toast.success("技能已创建");
      closeCreateDialog();
      router.push(`/skill-studio/chart/${result.skill_id}?returnTo=/skill-studio/chart`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "创建失败");
    } finally {
      setCreating(false);
    }
  }, [newName, newCode, clinicalMode, closeCreateDialog, router]);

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
              维护、精修、调试已生成的病历质控、事件触发和病例型临床方法
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" asChild>
              <Link href="/skills/nl-author">
                <Plus className="mr-1 h-4 w-4" />
                新建临床方法
              </Link>
            </Button>
            <Dialog open={dialogOpen} onOpenChange={handleDialogOpenChange}>
              <DialogTrigger asChild>
                <Button size="sm" variant="outline">
                  <MoreHorizontal className="mr-1 h-4 w-4" />
                  高级新建
                </Button>
              </DialogTrigger>
              <DialogContent
                onEscapeKeyDown={(event) => {
                  if (creating) event.preventDefault();
                }}
                onPointerDownOutside={(event) => {
                  if (creating) event.preventDefault();
                }}
              >
                <DialogHeader>
                  <DialogTitle>高级新建 chart_qc / 事件触发技能</DialogTitle>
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
                    {clinicalMode === "clinical_event" ? (
                      <p className="text-badge text-muted-foreground">
                        用于实验室结果、医嘱、出院等事件触发的临床技能；不加载 chart_qc 预设，使用事件触发默认配置作为起点。
                      </p>
                    ) : (
                      <p className="text-badge text-muted-foreground">
                        基于 <code>chart_qc_inpatient_v1</code> 高级模板创建，用于住院病历质控、病例点评等。这里不创建 V2 用药点评；用药点评请从“新建临床方法”开始。
                      </p>
                    )}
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
                      aria-invalid={isNewCodeFormatInvalid}
                    />
                    {isNewCodeFormatInvalid ? (
                      <p className="text-xs text-destructive">
                        仅支持小写字母、数字和连字符，且必须以小写字母或数字开头、结尾。
                      </p>
                    ) : (
                      <p className="text-xs text-muted-foreground">
                        建议使用 kebab-case，例如 gastro-chart-qc。
                      </p>
                    )}
                  </div>
                </div>
                <DialogFooter>
                  <Button
                    variant="outline"
                    onClick={() => handleDialogOpenChange(false)}
                    disabled={creating}
                  >
                    取消
                  </Button>
                  <Button onClick={handleCreate} disabled={creating || isNewCodeFormatInvalid}>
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
                  <div className="truncate" title={`更新于 ${formatCardDateTime(skill.updated_at)}`}>
                    更新于 {formatCardDateTime(skill.updated_at)}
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
