"use client";
import React from "react";

export function ComposerVerificationControl({ mode, onChange, disabled = false, taskReason }: {
  mode: "source_qa" | "enhanced";
  onChange: (mode: "source_qa" | "enhanced") => void;
  disabled?: boolean;
  taskReason?: string;
}) {
  if (taskReason) return <span className="text-xs text-muted-foreground" role="status">{taskReason === 'material' ? '材料任务按技能要求处理，核验开关不适用' : '本次按技能要求处理材料'}</span>;
  return <div className="flex items-center gap-2 text-xs text-muted-foreground" aria-label="核验">
    <span>核验</span>
    <div className="flex rounded-sm border border-faint bg-surface-raised p-0.5">
      {([['source_qa', '标准'], ['enhanced', '加强']] as const).map(([value, label]) =>
        <button key={value} type="button" disabled={disabled} aria-pressed={mode === value}
          title={value === 'source_qa' ? '基于资料回答，关键结论可点击引用核对' : '回答后增加模型核查，通常耗时更长；不等于人工审核'}
          className={`rounded-sm px-2 py-1 disabled:opacity-50 ${mode === value ? 'bg-surface text-foreground shadow-sm' : 'hover:bg-surface-hover'}`}
          onClick={() => onChange(value)}>{label}</button>)}
    </div>
  </div>;
}
