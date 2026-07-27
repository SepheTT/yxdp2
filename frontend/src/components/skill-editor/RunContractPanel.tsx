"use client";

import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import type { RunContract } from "./types";
import { getRunContractUiConfig } from "./runContractUiConfig";

const FIELD_LABELS: Record<keyof RunContract, string> = {
  needs_case: "需要病例",
  supports_case_upload: "支持上传病例",
  needs_kb_selector: "需要知识库",
  needs_rule_selector: "需要规则集",
  needs_data_source: "需要数据表",
};

interface Props {
  value: RunContract;
  skillScope: string;
  onChange: (updated: RunContract) => void;
  saving?: boolean;
}

export function RunContractPanel({ value, skillScope, onChange, saving }: Props) {
  const uiConfig = getRunContractUiConfig(skillScope);

  function set(key: keyof RunContract, v: boolean) {
    onChange({ ...value, [key]: v });
  }

  const editableFields: Array<keyof RunContract> = [
    "supports_case_upload",
    "needs_kb_selector",
    "needs_rule_selector",
    "needs_data_source",
  ];

  return (
    <div className="space-y-1">
      <p className="text-xs text-muted-foreground mb-3">
        控制 Skill 运行页面展示哪些输入区域
      </p>
      <div className="divide-y divide-border rounded-md border px-3 border-faint">
        {/* needs_case: 只读展示（由 scope 锁定） */}
        {uiConfig.needs_case.visible && (
          <div className="flex items-center justify-between py-2">
            <span className="text-sm">{FIELD_LABELS.needs_case}</span>
            <Badge variant={value.needs_case ? "secondary" : "outline"}>
              {value.needs_case ? "是（由 scope 锁定）" : "否（由 scope 锁定）"}
            </Badge>
          </div>
        )}

        {/* 可编辑字段：由 uiConfig 控制显隐 */}
        {editableFields.map((key) => {
          const cfg = uiConfig[key];
          if (!cfg.visible) return null;
          const id = `run-contract-${key}`;
          return (
            <div key={key} className="flex items-center justify-between py-2">
              <Label htmlFor={id} className={saving ? "text-muted-foreground" : ""}>
                {FIELD_LABELS[key]}
              </Label>
              <Switch
                id={id}
                aria-label={FIELD_LABELS[key]}
                checked={value[key]}
                disabled={saving || cfg.readonly}
                onCheckedChange={(v) => set(key, v)}
              />
            </div>
          );
        })}
      </div>
    </div>
  );
}
