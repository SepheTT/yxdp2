"use client";

import { useEffect, useMemo, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { toast } from "sonner";
import { type SkillRunConfig, getSkillRunConfig } from "@/lib/api";
import type { FieldSchema } from "@/components/skill-editor/types";
import FormPreview from "@/components/skill-editor/FormPreview";
import SkillRunPanel from "@/components/skill-run/SkillRunPanel";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { AlertTriangle, FileText } from "lucide-react";

// ─── Helpers ─────────────────────────────────────────────────────────

function parseInputFields(config: SkillRunConfig): FieldSchema[] {
  const schema = config.input_schema;
  if (!schema) return [];
  if (Array.isArray(schema)) return schema as FieldSchema[];
  if (Array.isArray(schema.fields)) return schema.fields as FieldSchema[];
  return [];
}

const BLOCK_REASON_LABELS: Record<string, string> = {
  install_required: "请先安装该技能后再运行",
  no_published_version: "该技能没有已发布的版本",
  runtime_not_ready: "Deep Agent 运行时未就绪，请联系管理员",
  no_bound_files: "该技能未绑定任何文件，无法执行",
  not_published: "该技能尚未发布",
};

// ─── Page ────────────────────────────────────────────────────────────

export default function SkillRunPage(): JSX.Element {
  const params = useParams<{ skillId: string }>();
  const skillId = params.skillId;

  const [config, setConfig] = useState<SkillRunConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [accessDenied, setAccessDenied] = useState(false);
  const [formValues, setFormValues] = useState<Record<string, string>>({});

  useEffect(() => {
    if (!skillId) return;
    setLoading(true);
    setNotFound(false);
    setAccessDenied(false);
    setConfig(null);
    getSkillRunConfig(skillId)
      .then((c) => {
        setConfig(c);
        // Initialize form with default values
        const fields = parseInputFields(c);
        const defaults: Record<string, string> = {};
        for (const f of fields) {
          defaults[f.key] = (f.defaultValue as string) || "";
        }
        setFormValues(defaults);
      })
      .catch((err) => {
        if (err?.status === 404) {
          setNotFound(true);
        } else if (err?.status === 403) {
          setAccessDenied(true);
        } else {
          toast.error(err?.message || "加载运行配置失败");
        }
      })
      .finally(() => setLoading(false));
  }, [skillId]);

  const fields = useMemo(() => (config ? parseInputFields(config) : []), [config]);

  // Check if required fields are filled
  const hasRequiredMissing = useMemo(() => {
    return fields.some((f) => f.required && !formValues[f.key]?.trim());
  }, [fields, formValues]);

  if (loading) {
    return (
      <>
        <Header breadcrumbs={[{ label: "我的技能", href: "/my-skills" }, { label: "运行" }]} />
        <Main>
          <div className="grid grid-cols-1 lg:grid-cols-[400px_1fr] gap-6">
            <Skeleton className="h-64" />
            <Skeleton className="h-96" />
          </div>
        </Main>
      </>
    );
  }

  if (accessDenied) {
    return (
      <>
        <Header breadcrumbs={[{ label: "我的技能", href: "/my-skills" }, { label: "运行" }]} />
        <Main>
          <div className="text-center py-20 text-muted-foreground">
            需要 member 权限才能运行技能
          </div>
        </Main>
      </>
    );
  }

  if (notFound || !config) {
    return (
      <>
        <Header breadcrumbs={[{ label: "我的技能", href: "/my-skills" }, { label: "运行" }]} />
        <Main>
          <div className="text-center py-20 text-muted-foreground">
            技能不存在或无权限访问
          </div>
        </Main>
      </>
    );
  }

  // ── Medical strict → 说明态 ──
  if (config.execution_profile === "medical_strict" || config.block_reason === "medical_strict") {
    return (
      <>
        <Header breadcrumbs={[{ label: "我的技能", href: "/my-skills" }, { label: config.skill_name || "技能", href: "#" }, { label: "运行" }]} />
        <Main>
          <Card className="max-w-lg mx-auto">
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <FileText className="h-5 w-5" />
                {config.skill_name}
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              <p className="text-sm text-muted-foreground">
                该技能属于循证医学点评，需要上传病历文档并进入点评流程执行，不在本页直接运行。
              </p>
              <Link href="/reviews/new">
                <Button>进入点评流程</Button>
              </Link>
            </CardContent>
          </Card>
        </Main>
      </>
    );
  }

  // ── 不可运行态 ──
  if (!config.can_run) {
    const reason = config.block_reason || "unknown";
    const message = config.block_message || BLOCK_REASON_LABELS[reason] || "无法运行";
    return (
      <>
        <Header breadcrumbs={[{ label: "我的技能", href: "/my-skills" }, { label: config.skill_name || "技能", href: "#" }, { label: "运行" }]} />
        <Main>
          <Card className="max-w-lg mx-auto">
            <CardHeader>
              <CardTitle>{config.skill_name}</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="flex items-start gap-3 p-4 rounded-md border border-warning-border bg-warning-bg text-warning-fg">
                <AlertTriangle className="h-5 w-5 flex-shrink-0 mt-0.5" />
                <div className="text-sm">{message}</div>
              </div>
            </CardContent>
          </Card>
        </Main>
      </>
    );
  }

  // ── 可运行态 ──
  return (
    <>
      <Header
        breadcrumbs={[
          { label: "我的技能", href: "/my-skills" },
          { label: config.skill_name || "技能" },
          { label: "运行" },
        ]}
      />
      <Main>
        <div className="grid grid-cols-1 lg:grid-cols-[400px_1fr] gap-6">
          {/* Left column: skill info + form */}
          <div className="space-y-4">
            {/* Skill info card */}
            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="text-base">{config.skill_name}</CardTitle>
                <p className="text-xs text-muted-foreground">{config.skill_code}</p>
              </CardHeader>
              <CardContent className="text-sm text-muted-foreground space-y-1">
                <div className="flex items-center gap-2">
                  <span className="font-medium">版本:</span>
                  <span>{config.selected_version_label || "-"}</span>
                  {config.runtime_mode === "deep_agent" && (
                    <Badge variant="info">Deep Agent</Badge>
                  )}
                </div>
                {config.clinical_intent && (
                  <p className="text-xs pt-1">{config.clinical_intent}</p>
                )}
              </CardContent>
            </Card>

            {/* Dynamic form */}
            {fields.length > 0 && (
              <Card>
                <CardHeader className="pb-3">
                  <CardTitle className="text-sm font-medium">输入参数</CardTitle>
                </CardHeader>
                <CardContent>
                  <FormPreview
                    fields={fields}
                    values={formValues}
                    onChange={setFormValues}
                  />
                </CardContent>
              </Card>
            )}
          </div>

          {/* Right column: run panel */}
          <SkillRunPanel
            skillId={skillId}
            inputs={formValues}
            disabled={hasRequiredMissing}
          />
        </div>
      </Main>
    </>
  );
}
