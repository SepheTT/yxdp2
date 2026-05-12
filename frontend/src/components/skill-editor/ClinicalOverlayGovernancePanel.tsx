"use client";

import { GitBranchPlus, LockKeyhole, ShieldCheck } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import { getClinicalOverlayPolicy } from "./clinicalOverlayPolicy";

type ClinicalOverlayGovernancePanelProps = {
  compact?: boolean;
  className?: string;
};

export function ClinicalOverlayGovernancePanel({
  compact = false,
  className,
}: ClinicalOverlayGovernancePanelProps): JSX.Element {
  const policy = getClinicalOverlayPolicy();
  const shownRequirements = compact ? policy.requirements.slice(0, 2) : policy.requirements;

  return (
    <section className={cn("rounded-md border border-border-faint bg-background px-4 py-4", className)}>
      <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
        <div className="min-w-0 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="warning" className="gap-1">
              <LockKeyhole className="h-3 w-3" />
              {policy.badgeLabel}
            </Badge>
            <Badge variant="outline">新版本路径</Badge>
          </div>
          <div>
            <h3 className="text-sm font-medium text-foreground">{policy.title}</h3>
            <p className="mt-1 max-w-3xl text-xs leading-5 text-muted-foreground">
              {policy.description}
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <ShieldCheck className="h-4 w-4 text-info-fg" />
          第二审批必需
        </div>
      </div>

      <div className={cn("mt-4 grid gap-3", compact ? "grid-cols-1" : "lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]")}>
        <div className="rounded-md border border-border-faint bg-secondary px-3 py-3">
          <div className="flex items-center gap-2 text-xs font-medium text-foreground">
            <GitBranchPlus className="h-4 w-4 text-info-fg" />
            允许路径
          </div>
          <p className="mt-2 text-xs leading-5 text-muted-foreground">{policy.allowedPath}</p>
          <ul className="mt-3 space-y-1.5 text-xs leading-5 text-muted-foreground">
            {shownRequirements.map((item) => (
              <li key={item}>- {item}</li>
            ))}
          </ul>
        </div>

        {!compact ? (
          <div className="rounded-md border border-border-faint bg-secondary px-3 py-3">
            <div className="flex items-center gap-2 text-xs font-medium text-foreground">
              <LockKeyhole className="h-4 w-4 text-warning-fg" />
              V0 禁止动作
            </div>
            <ul className="mt-2 space-y-1.5 text-xs leading-5 text-muted-foreground">
              {policy.forbiddenActions.map((item) => (
                <li key={item}>- {item}</li>
              ))}
            </ul>
          </div>
        ) : null}
      </div>
    </section>
  );
}

export default ClinicalOverlayGovernancePanel;
