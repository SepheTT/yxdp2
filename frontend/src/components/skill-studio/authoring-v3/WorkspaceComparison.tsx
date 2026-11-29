import type { ComponentType } from "react";
import type { AuthoringWorkspace } from "@/lib/api";

export type WorkspaceComparisonProps = {
  comparison: NonNullable<AuthoringWorkspace["comparison"]>;
  views: AuthoringWorkspace["views"];
};

export function WorkspaceComparison({ View, ...props }: WorkspaceComparisonProps & {
  View: ComponentType<WorkspaceComparisonProps>;
}) {
  return <View {...props} />;
}
