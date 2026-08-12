"use client";

import { AlertCircle, CheckCircle2, FileText, PackageCheck, Workflow } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { SkillPackage } from "@/lib/api";

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function list(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((item) => {
      if (typeof item === "string") return item.trim();
      if (item && typeof item === "object") {
        const record = item as Record<string, unknown>;
        return text(record.message) || text(record.detail) || text(record.code);
      }
      return "";
    })
    .filter(Boolean);
}

export function ImportDetectionReport({
  packageData,
  abilityKind,
}: {
  packageData: SkillPackage;
  abilityKind: "skill" | "workflow";
}) {
  const manifest = packageData.manifest ?? {};
  const report = packageData.compatibility_report ?? {};
  const compatibility = text(packageData.compatibility_status) || "unknown";
  const incompatible = compatibility === "incompatible";
  const name = text(manifest.skill_name) || text(packageData.materialized_skill_name) || "未命名能力";
  const description = text(manifest.description);
  const warnings = list(report.warnings);
  const blocking = [...list(report.blocking), ...list(report.blockers), ...list(report.errors)];
  const fileCount = packageData.file_manifest?.length ?? 0;

  return (
    <div className="space-y-4" data-testid="import-detection-report">
      <div className={`rounded-md border px-4 py-4 ${incompatible ? "border-danger-border bg-danger-bg" : "border-success-border bg-success-bg"}`}>
        <div className="flex items-start gap-3">
          {incompatible ? (
            <AlertCircle className="mt-0.5 size-5 shrink-0 text-danger-fg" />
          ) : (
            <CheckCircle2 className="mt-0.5 size-5 shrink-0 text-success-fg" />
          )}
          <div>
            <div className={`font-medium ${incompatible ? "text-danger-fg" : "text-success-fg"}`}>
              {incompatible ? "检测到不兼容项，暂不能创建个人草稿" : "检测完成，可以创建个人草稿"}
            </div>
            <div className="mt-1 text-sm text-muted-foreground">
              这一步只暂存能力包；确认前不会创建 Skill、Workflow 或发布版本。
            </div>
          </div>
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div className="rounded-md border border-border bg-surface-raised p-4 sm:col-span-2">
          <div className="flex items-start gap-3">
            {abilityKind === "workflow" ? (
              <Workflow className="mt-0.5 size-5 text-primary" />
            ) : (
              <PackageCheck className="mt-0.5 size-5 text-primary" />
            )}
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium text-foreground">{name}</span>
                <Badge variant="outline">{abilityKind === "workflow" ? "Workflow" : "Skill"}</Badge>
                <Badge variant={incompatible ? "danger" : "success"}>{compatibility}</Badge>
              </div>
              {description ? <p className="mt-2 text-sm leading-6 text-muted-foreground">{description}</p> : null}
            </div>
          </div>
        </div>

        <div className="rounded-md border border-border bg-surface-subtle p-4">
          <div className="text-xs font-medium text-muted-foreground">能力包格式</div>
          <div className="mt-2 font-mono text-sm text-foreground">{packageData.pack_format || "未识别"}</div>
        </div>
        <div className="rounded-md border border-border bg-surface-subtle p-4">
          <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
            <FileText className="size-3.5" />文件数量
          </div>
          <div className="mt-2 text-sm text-foreground">{fileCount} 个文件</div>
        </div>
      </div>

      {blocking.length > 0 || warnings.length > 0 ? (
        <div className="space-y-3">
          {blocking.length > 0 ? (
            <div className="rounded-md border border-danger-border bg-danger-bg px-4 py-3">
              <div className="text-sm font-medium text-danger-fg">阻断项</div>
              <ul className="mt-2 list-disc space-y-1 pl-5 text-sm leading-6 text-danger-fg">
                {blocking.map((item, index) => <li key={`${item}-${index}`}>{item}</li>)}
              </ul>
            </div>
          ) : null}
          {warnings.length > 0 ? (
            <div className="rounded-md border border-warning-border bg-warning-bg px-4 py-3">
              <div className="text-sm font-medium text-warning-fg">需要留意</div>
              <ul className="mt-2 list-disc space-y-1 pl-5 text-sm leading-6 text-warning-fg">
                {warnings.map((item, index) => <li key={`${item}-${index}`}>{item}</li>)}
              </ul>
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="text-xs leading-5 text-muted-foreground">
        Package ID：<span className="font-mono">{packageData.package_id}</span>
      </div>
    </div>
  );
}
