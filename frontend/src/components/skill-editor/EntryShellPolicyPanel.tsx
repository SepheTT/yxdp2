"use client";

import { Badge } from "@/components/ui/badge";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import type { EntryShellPolicy } from "@/lib/api";
import { resolveCanonicalPreferredEntryShell } from "./canonicalFields";
import { getAllowedEntryShellPolicies } from "./types";
import type { LaunchContract } from "@/lib/api";

type Props = {
  value: EntryShellPolicy;
  skillScope: string;
  runtimeMode?: string | null;
  launchContract?: LaunchContract | null;
  onChange: (value: EntryShellPolicy) => void;
  saving?: boolean;
};

const POLICY_LABELS: Record<EntryShellPolicy, string> = {
  auto: "自动",
  chat: "Chat",
  general_run: "General Run",
  case_workspace: "Case Workspace",
};

const RESOLVED_LABELS = {
  chat: "对话壳",
  general_run: "分析页",
  case_workspace: "病例工作台",
} as const;

export function EntryShellPolicyPanel({
  value,
  skillScope,
  runtimeMode,
  launchContract,
  onChange,
  saving,
}: Props) {
  const allowedPolicies = getAllowedEntryShellPolicies(skillScope);
  const resolvedShell = resolveCanonicalPreferredEntryShell({
    executionProfile: skillScope === "general" ? "general_flexible" : "medical_strict",
    runtimeMode,
    launchContract,
    entryShellPolicy: value,
  });

  return (
    <div className="space-y-4">
      <p className="text-xs text-muted-foreground">
        决定这个 Skill 的正式入口壳。`auto` 会按当前 scope、runtime mode 和 launch contract 自动解析；显式策略会覆盖默认分流。
      </p>

      <div className="space-y-1.5">
        <Label htmlFor="entry-shell-policy" className="text-xs font-medium text-muted-foreground">
          Entry Shell Policy
        </Label>
        <Select value={value} onValueChange={(next) => onChange(next as EntryShellPolicy)} disabled={saving}>
          <SelectTrigger id="entry-shell-policy" className="text-sm">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {allowedPolicies.map((policy) => (
              <SelectItem key={policy} value={policy}>
                {POLICY_LABELS[policy]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div className="flex flex-wrap gap-2">
        <Badge variant="outline">stored:{POLICY_LABELS[value]}</Badge>
        <Badge variant="secondary">resolved:{RESOLVED_LABELS[resolvedShell]}</Badge>
        <Badge variant="outline">scope:{skillScope === "general" ? "general" : "case"}</Badge>
      </div>
    </div>
  );
}

export default EntryShellPolicyPanel;
