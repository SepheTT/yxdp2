import * as React from "react";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

type SectionSkeletonProps = {
  rows?: number;
  label?: string;
  className?: string;
  variant?: "list" | "table";
};

export function SectionSkeleton({
  rows = 5,
  label,
  className,
  variant = "list",
}: SectionSkeletonProps) {
  return (
    <div className={cn("space-y-3 px-6 py-4", className)} role={label ? "status" : undefined} aria-label={label} aria-busy="true">
      {label ? <span className="sr-only">{label}</span> : null}
      {variant === "table" ? (
        <Skeleton className="h-10 w-[220px] rounded-sm" />
      ) : (
        <Skeleton className="h-6 w-[160px] rounded-sm" />
      )}
      {Array.from({ length: rows }).map((_, index) => (
        <Skeleton
          key={index}
          className={cn("h-12 w-full rounded-sm", variant === "table" && "h-14")}
        />
      ))}
    </div>
  );
}
