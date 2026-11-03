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
        "clinical-empty flex flex-col items-center justify-center gap-3 px-6 py-10",
        className,
      )}
    >
      {icon ? <div className="clinical-empty-icon">{icon}</div> : null}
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
