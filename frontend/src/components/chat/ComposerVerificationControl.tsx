"use client";
import React from "react";

const ANSWER_METHODS = {
  source_qa: { label: "查资料回答", description: "可点击出处查看原文。" },
  enhanced: { label: "尝试核对后回答", description: "会尝试用模型核对回答，通常更慢。核对结果以回答下方的说明为准。" },
} as const;
const METHODS = ["source_qa", "enhanced"] as const;
type Method = typeof METHODS[number];

export function ComposerVerificationControl({ mode, onChange, disabled = false, taskReason, expanded = false }: {
  mode: Method;
  onChange: (mode: Method) => void;
  disabled?: boolean;
  taskReason?: string;
  expanded?: boolean;
}) {
  const descriptionId = React.useId();
  if (taskReason) {
    return <span className="text-xs text-muted-foreground" role="status">这次按技能要求处理材料</span>;
  }

  const options = (
    <div className="space-y-1 text-xs text-muted-foreground">
      <div role="group" aria-label="回答方式" aria-describedby={descriptionId} className="inline-flex rounded-sm border border-faint bg-surface-raised p-0.5">
        {METHODS.map((value) => (
          <button key={value} type="button" disabled={disabled} aria-pressed={mode === value}
            title={ANSWER_METHODS[value].description}
            className={`rounded-sm px-2 py-1 disabled:opacity-50 ${mode === value ? "bg-surface text-foreground shadow-sm" : "hover:bg-surface-hover"}`}
            onClick={() => onChange(value)}>{ANSWER_METHODS[value].label}</button>
        ))}
      </div>
      <p id={descriptionId}>{ANSWER_METHODS[mode].description}</p>
    </div>
  );

  return expanded ? options : (
    <details className="text-xs text-muted-foreground">
      <summary className="cursor-pointer">回答方式 <span>· {ANSWER_METHODS[mode].label}</span></summary>
      <div className="mt-1">{options}</div>
    </details>
  );
}
