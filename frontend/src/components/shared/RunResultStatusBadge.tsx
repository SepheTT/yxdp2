import React from "react";
import { Badge } from "@/components/ui/badge";
import { getRunResultStatus, type RunResultStatusInput } from "@/lib/run-result-status";

export type RunResultStatusBadgeProps = {
  run: RunResultStatusInput;
  className?: string;
};

export function RunResultStatusBadge({ run, className }: RunResultStatusBadgeProps) {
  const status = getRunResultStatus(run);
  if (!status) return null;
  return <Badge variant={status.variant} className={className}>{status.label}</Badge>;
}
