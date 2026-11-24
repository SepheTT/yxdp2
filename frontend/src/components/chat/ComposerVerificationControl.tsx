"use client";

import React, { useState } from "react";
import { ChevronDown } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

const answerMethods = {
  source_qa: { label: "直接给出处", description: "根据查到的资料回答，点出处能看原文。" },
  enhanced: { label: "尝试再核对", description: "回答前再试着对照资料，通常要等更久。未核对的内容会提示。" },
} as const;
type Method = keyof typeof answerMethods;

export function ComposerVerificationControl({ mode, onChange, disabled = false, taskReason }: {
  mode: Method;
  onChange: (mode: Method) => void;
  disabled?: boolean;
  taskReason?: string;
}) {
  const [open, setOpen] = useState(false);
  if (taskReason) {
    return <span className="text-xs text-muted-foreground" role="status">
      {taskReason === "skill" ? "这次按所选能力处理材料" : "这次按所选材料处理"}
    </span>;
  }
  return <Popover open={open && !disabled} onOpenChange={setOpen}>
    <PopoverTrigger asChild>
      <Button type="button" variant="ghost" size="sm" className="h-8 px-2 text-xs text-muted-foreground" disabled={disabled}>
        回答方式 · {answerMethods[mode].label}<ChevronDown className="ml-1 size-3" />
      </Button>
    </PopoverTrigger>
    <PopoverContent align="end" side="top" className="w-[340px] max-w-[calc(100vw-2rem)] space-y-1 p-2" aria-label="回答方式">
      {(Object.keys(answerMethods) as Method[]).map(value => <button key={value} type="button"
        aria-pressed={mode === value} disabled={disabled}
        className="block w-full rounded-sm px-2 py-2 text-left hover:bg-surface-hover aria-pressed:bg-surface-raised"
        onClick={() => { onChange(value); setOpen(false); }}>
        <span className="block text-sm font-medium">{answerMethods[value].label}</span>
        <span className="block text-xs leading-5 text-muted-foreground">{answerMethods[value].description}</span>
      </button>)}
    </PopoverContent>
  </Popover>;
}
