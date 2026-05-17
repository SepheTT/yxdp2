"use client";

import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import type { LaunchContract } from "@/lib/api";
import {
  getAllowedLaunchModes,
  getAllowedLaunchSurfaces,
  normalizeLaunchContractForDraft,
  type LaunchMode,
  type LaunchSurface,
} from "./types";

const MODE_LABELS: Record<LaunchMode, string> = {
  job: "Job",
  chat: "Chat",
  workspace: "Workspace",
};

const SURFACE_LABELS: Record<LaunchSurface, string> = {
  review_detail: "Review Detail",
  artifact_preview: "Artifact Preview",
  table_batch_report: "Table Batch Report",
  chat_session: "Chat Session",
  workspace_editor: "Workspace Editor",
};

interface Props {
  value: LaunchContract;
  skillScope: string;
  runtimeMode?: string | null;
  runtimeAdapter?: string | null;
  onChange: (updated: LaunchContract) => void;
  saving?: boolean;
}

export function LaunchContractPanel({
  value,
  skillScope,
  runtimeMode,
  runtimeAdapter,
  onChange,
  saving,
}: Props) {
  const allowedModes = getAllowedLaunchModes(runtimeMode, skillScope);
  const allowedSurfaces = getAllowedLaunchSurfaces(value.mode, { runtimeMode, skillScope, runtimeAdapter });

  function updateMode(nextMode: LaunchMode) {
    const normalized = normalizeLaunchContractForDraft(
      {
        ...value,
        mode: nextMode,
        result_surface: getAllowedLaunchSurfaces(nextMode, { runtimeMode, skillScope, runtimeAdapter })[0],
      },
      { skillScope, runtimeMode, runtimeAdapter },
    );
    onChange(normalized);
  }

  function updateSurface(nextSurface: LaunchSurface) {
    onChange(
      normalizeLaunchContractForDraft(
        { ...value, result_surface: nextSurface },
        { skillScope, runtimeMode, runtimeAdapter },
      ),
    );
  }

  function updateEntryLabel(nextLabel: string) {
    onChange(
      normalizeLaunchContractForDraft(
        { ...value, entry_label: nextLabel },
        { skillScope, runtimeMode, runtimeAdapter },
      ),
    );
  }

  return (
    <div className="space-y-4">
      <p className="text-xs text-muted-foreground">
        正式配置 Skill 的运行入口。Phase 3 之后，发布时的 launch contract 以这里的显式配置为准。
      </p>

      <div className="grid gap-4 md:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="launch-contract-mode" className="text-xs font-medium text-muted-foreground">
            Launch Mode
          </Label>
          <Select
            value={value.mode}
            onValueChange={(mode) => updateMode(mode as LaunchMode)}
            disabled={saving}
          >
            <SelectTrigger id="launch-contract-mode" className="text-sm">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {allowedModes.map((mode) => (
                <SelectItem key={mode} value={mode}>
                  {MODE_LABELS[mode]}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="launch-contract-surface" className="text-xs font-medium text-muted-foreground">
            Result Surface
          </Label>
          <Select
            value={value.result_surface}
            onValueChange={(surface) => updateSurface(surface as LaunchSurface)}
            disabled={saving}
          >
            <SelectTrigger id="launch-contract-surface" className="text-sm">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {allowedSurfaces.map((surface) => (
                <SelectItem key={surface} value={surface}>
                  {SURFACE_LABELS[surface]}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      <div className="space-y-1.5">
        <Label htmlFor="launch-contract-entry-label" className="text-xs font-medium text-muted-foreground">
          Entry Label
        </Label>
        <Input
          id="launch-contract-entry-label"
          value={value.entry_label}
          onChange={(event) => updateEntryLabel(event.target.value)}
          disabled={saving}
          placeholder="例如：开始分析 / 开始对话 / 打开工作台"
        />
      </div>

      <div className="flex flex-wrap gap-2">
        <Badge variant="outline">history:{value.history_mode}</Badge>
        <Badge variant={value.supports_inline_edit ? "secondary" : "outline"}>
          {value.supports_inline_edit ? "supports inline edit" : "read-only result"}
        </Badge>
        <Badge variant="outline">runtime:{runtimeMode || "default"}</Badge>
      </div>
    </div>
  );
}
