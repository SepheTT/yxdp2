import * as React from "react";
import { cn } from "@/lib/utils";

type ListToolbarProps = {
  children: React.ReactNode;
  actions?: React.ReactNode;
  className?: string;
};

export function ListToolbar({
  children,
  actions,
  className,
}: ListToolbarProps) {
  return (
    <div
      className={cn(
        "flex flex-col gap-3 border-b border-border-faint bg-surface-raised px-[20px] py-[16px] lg:flex-row lg:items-end lg:justify-between",
        className,
      )}
    >
      <div className="flex flex-1 flex-wrap gap-3">{children}</div>
      {actions ? (
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {actions}
        </div>
      ) : null}
    </div>
  );
}
