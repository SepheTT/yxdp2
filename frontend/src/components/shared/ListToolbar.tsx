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
        "flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between border-b border-[rgba(226,232,240,0.5)] px-[20px] py-[16px]",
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
