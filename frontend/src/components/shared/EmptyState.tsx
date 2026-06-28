import * as React from "react";
import { cn } from "@/lib/utils";

type EmptyStateProps = {
  icon?: React.ReactNode;
  title: string;
  description: string;
  action?: React.ReactNode;
  className?: string;
};

export function EmptyState({
  icon,
  title,
  description,
  action,
  className,
}: EmptyStateProps) {
  return (
    <div
      className={cn(
        "flex flex-col items-center justify-center gap-3 px-[24px] py-[40px]",
        className,
      )}
    >
      {icon ? <div className="rounded-md border border-border bg-surface-raised p-3 text-text-tertiary shadow-sm [&_svg]:size-7">{icon}</div> : null}
      <div className="space-y-1.5 text-center">
        <div className="text-card-title text-foreground">{title}</div>
        <p className="text-caption text-muted-foreground max-w-[36ch]">
          {description}
        </p>
      </div>
      {action ? <div className="pt-1">{action}</div> : null}
    </div>
  );
}
