import React from "react";
import { Badge } from "@/components/ui/badge";
import { getRunResultStatus, type RunResultStatusInput } from "@/lib/run-result-status";

export type RunResultStatusBadgeProps = {
  run: RunResultStatusInput;
  className?: string;
};

export function RunResultStatusBadge({ run, className }: RunResultStatusBadgeProps) {
  const { label, variant } = getRunResultStatus(run);
  return <Badge variant={variant} className={className}>{label}</Badge>;
}
