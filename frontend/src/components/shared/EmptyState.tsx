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
        "flex flex-col items-center justify-center gap-3 px-[24px] py-[48px]",
        className,
      )}
    >
      {icon ? <div className="text-[#a39e98] [&_svg]:size-10">{icon}</div> : null}
      <div className="space-y-1.5">
        <div className="text-body font-semibold text-foreground">{title}</div>
        <p className="text-caption-light text-muted-foreground max-w-[36ch] text-center">
          {description}
        </p>
      </div>
      {action ? <div className="pt-1">{action}</div> : null}
    </div>
  );
}
