import {
  AlertTriangle,
  CheckCircle2,
  CircleDashed,
  HelpCircle,
  XCircle,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type {
  SkillOverviewCapabilityState,
  SkillOverviewReadinessStatus,
  SkillOverviewRequirementStatus,
  SkillOverviewViewModel,
} from "./skillOverview";

type SkillOverviewPanelProps = {
  overview: SkillOverviewViewModel;
  className?: string;
};

type BadgeVariant =
  | "default"
  | "secondary"
  | "destructive"
  | "outline"
  | "success"
  | "warning"
  | "danger"
  | "info"
  | "accent";

function readinessMeta(status: SkillOverviewReadinessStatus): {
  label: string;
  variant: BadgeVariant;
  icon: typeof CheckCircle2;
} {
  if (status === "ready") {
    return { label: "就绪", variant: "success", icon: CheckCircle2 };
  }
  if (status === "failed") {
    return { label: "失败", variant: "danger", icon: XCircle };
  }
  if (status === "needs_setup") {
    return { label: "待配置", variant: "warning", icon: AlertTriangle };
  }
  if (status === "archived") {
    return { label: "归档", variant: "secondary", icon: CircleDashed };
  }
  if (status === "unknown") {
    return { label: "未知", variant: "warning", icon: HelpCircle };
  }
  return { label: "草稿", variant: "secondary", icon: CircleDashed };
}

function requirementMeta(status: SkillOverviewRequirementStatus): {
  label: string;
  variant: BadgeVariant;
} {
  if (status === "ready") return { label: "已具备", variant: "success" };
  if (status === "missing") return { label: "缺少", variant: "danger" };
  if (status === "unknown") return { label: "需确认", variant: "warning" };
  return { label: "可选", variant: "secondary" };
}

function capabilityMeta(state: SkillOverviewCapabilityState): {
  label: string;
  variant: BadgeVariant;
} {
  if (state === "enabled") return { label: "开启", variant: "success" };
  if (state === "disabled") return { label: "关闭", variant: "secondary" };
  if (state === "not_applicable") return { label: "不适用", variant: "outline" };
  return { label: "未知", variant: "warning" };
}

function StatusRow({
  label,
  value,
  variant,
  note,
}: {
  label: string;
  value: string;
  variant: BadgeVariant;
  note?: string;
}): JSX.Element {
  return (
    <div className="flex min-h-[44px] items-start justify-between gap-3 rounded-md border border-border-faint bg-background px-3 py-2">
      <div className="min-w-0">
        <div className="text-sm font-medium text-foreground">{label}</div>
        {note ? (
          <div className="mt-1 text-xs leading-5 text-muted-foreground">
            {note}
          </div>
        ) : null}
      </div>
      <Badge variant={variant} className="shrink-0 text-[10px]">
        {value}
      </Badge>
    </div>
  );
}

export function SkillOverviewPanel({
  overview,
  className,
}: SkillOverviewPanelProps): JSX.Element {
  const readiness = readinessMeta(overview.readiness.status);
  const ReadinessIcon = readiness.icon;

  return (
    <section
      data-testid="skill-overview-panel"
      className={cn(
        "rounded-lg border border-border-faint bg-secondary/30 p-4 shadow-sm",
        className,
      )}
    >
      <div className="flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-base font-semibold text-foreground">
              {overview.title}
            </h2>
            <Badge variant={readiness.variant} className="text-[10px]">
              <ReadinessIcon className="h-3 w-3" />
              {overview.readiness.label}
            </Badge>
          </div>
          <p className="text-sm leading-6 text-muted-foreground">
            {overview.description}
          </p>
          {overview.readiness.detail ? (
            <p className="text-xs leading-5 text-muted-foreground">
              {overview.readiness.detail}
            </p>
          ) : null}
        </div>
        <div className="rounded-md border border-border-faint bg-background px-3 py-2 md:max-w-[220px]">
          <div className="text-[11px] font-medium text-muted-foreground">
            结果展示
          </div>
          <div className="mt-1 text-sm font-medium text-foreground">
            {overview.output.label}
          </div>
          {overview.output.artifactHint ? (
            <div className="mt-1 text-xs leading-5 text-muted-foreground">
              {overview.output.artifactHint}
            </div>
          ) : null}
        </div>
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-2">
        <div className="space-y-2">
          <div className="text-xs font-medium text-muted-foreground">
            运行前需要确认
          </div>
          <div className="space-y-2">
            {overview.requirements.map((item) => {
              const meta = requirementMeta(item.status);
              return (
                <StatusRow
                  key={item.label}
                  label={item.label}
                  value={meta.label}
                  variant={meta.variant}
                  note={item.action}
                />
              );
            })}
          </div>
        </div>

        <div className="space-y-2">
          <div className="text-xs font-medium text-muted-foreground">
            当前能力
          </div>
          <div className="space-y-2">
            {overview.capabilities.map((item) => {
              const meta = capabilityMeta(item.state);
              return (
                <StatusRow
                  key={`${item.label}-${item.visibility}`}
                  label={item.label}
                  value={item.badgeLabel ?? meta.label}
                  variant={meta.variant}
                  note={item.note}
                />
              );
            })}
          </div>
        </div>
      </div>

      {overview.technicalSummary?.length ? (
        <details className="mt-4 rounded-md border border-border-faint bg-background px-3 py-2">
          <summary className="cursor-pointer text-xs font-medium text-muted-foreground">
            技术细节
          </summary>
          <div className="mt-3 grid gap-2 sm:grid-cols-2">
            {overview.technicalSummary.map((item) => (
              <div key={item.label} className="min-w-0">
                <div className="text-[11px] font-medium text-muted-foreground">
                  {item.label}
                </div>
                <div className="mt-1 break-all text-xs text-foreground">
                  {item.value}
                </div>
              </div>
            ))}
          </div>
        </details>
      ) : null}
    </section>
  );
}
