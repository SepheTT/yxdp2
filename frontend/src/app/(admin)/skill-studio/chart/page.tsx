"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { toast } from "sonner";
import { FileText, Loader2, MoreHorizontal, Plus } from "lucide-react";
import {
  listSkills,
  type SkillItem,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { ChartRulePreviewButton } from "@/components/chart-skill/ChartRulePreviewButton";

function formatCardDateTime(value?: string | null): string {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", { hour12: false });
}

function runtimeBadgeLabel(skill: SkillItem): string {
  if (skill.runtime_adapter === "clinical_table_batch") return "表格批量";
  if (skill.runtime_adapter === "clinical_event") return "事件";
  return "病例";
}

function runtimeBadgeVariant(skill: SkillItem): "secondary" | "outline" {
  return skill.runtime_adapter === "clinical_event" ? "secondary" : "outline";
}

export default function ChartSkillListPage() {
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(true);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const skillData = await listSkills({});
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
    } catch {
      toast.error("加载失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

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
            <Button size="sm" variant="outline" asChild title="已迁移到新建临床方法">
              <Link href="/skills/nl-author">
                <MoreHorizontal className="mr-1 h-4 w-4" />
                高级新建已迁移
              </Link>
            </Button>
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
                      <Badge variant={runtimeBadgeVariant(skill)}>
                        {runtimeBadgeLabel(skill)}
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
