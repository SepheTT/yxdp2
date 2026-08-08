"use client";

import { useEffect, useRef, useState } from "react";
import { AlertTriangle, CheckCircle2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

import { EXTERNAL_WRITE_COPY } from "./workflow-v2-copy";

export type ExternalWriteTarget = {
  /** e.g. "院内工单系统" */
  systemName: string;
  /** e.g. "创建工单" */
  operationName: string;
  /** Business field names only. Never values. */
  fieldNames: string[];
};

/**
 * The confirmation in front of a real external write.
 *
 * Sample is preselected. Choosing 真实写入 requires a *second* explicit
 * confirmation in the same modal, and both steps say — in business language —
 * what will be created and that the platform cannot undo it.
 */
export function WorkflowV2ExternalWriteDialog({
  open,
  targets,
  onCancel,
  onConfirm,
}: {
  open: boolean;
  targets: ExternalWriteTarget[];
  onCancel: () => void;
  onConfirm: (mode: "sample" | "real") => void;
}) {
  const [mode, setMode] = useState<"sample" | "real">("sample");
  const [confirmedReal, setConfirmedReal] = useState(false);
  const firstRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) return;
    setMode("sample");
    setConfirmedReal(false);
    const frame = window.requestAnimationFrame(() => firstRef.current?.focus());
    return () => window.cancelAnimationFrame(frame);
  }, [open]);

  const headline = targets.length === 1
    ? `这一步可能${targets[0].operationName.includes("创建") ? "创建" : "改动"}真实数据`
    : "这个流程有会改动真实数据的步骤";

  return (
    <Dialog open={open} onOpenChange={(next) => { if (!next) onCancel(); }}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>{headline}</DialogTitle>
        </DialogHeader>

        <p className="flex items-start gap-2 rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-sm text-warning-fg">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span>
            如果选择真实执行，系统会在
            {targets.map((target) => target.systemName).join("、")}
            中真实{targets.map((target) => target.operationName).join("、")}。
          </span>
        </p>

        <fieldset className="space-y-2">
          <legend className="mb-1 text-sm font-medium">请选择测试方式</legend>
          <label className={`flex cursor-pointer gap-3 rounded-lg border p-3 ${mode === "sample" ? "border-primary bg-primary/5" : "border-border"}`}>
            <input
              ref={firstRef}
              type="radio"
              name="external-write-mode"
              className="mt-1"
              checked={mode === "sample"}
              onChange={() => { setMode("sample"); setConfirmedReal(false); }}
            />
            <span>
              <span className="block text-sm font-medium text-foreground">{EXTERNAL_WRITE_COPY.sampleLabel}</span>
              <span className="mt-0.5 block text-xs text-muted-foreground">{EXTERNAL_WRITE_COPY.sampleHint}</span>
            </span>
          </label>
          <label className={`flex cursor-pointer gap-3 rounded-lg border p-3 ${mode === "real" ? "border-primary bg-primary/5" : "border-border"}`}>
            <input
              type="radio"
              name="external-write-mode"
              className="mt-1"
              checked={mode === "real"}
              onChange={() => setMode("real")}
            />
            <span>
              <span className="block text-sm font-medium text-foreground">{EXTERNAL_WRITE_COPY.realLabel}</span>
              <span className="mt-0.5 block text-xs text-muted-foreground">{EXTERNAL_WRITE_COPY.realHint}</span>
            </span>
          </label>
        </fieldset>

        <section className="space-y-1.5">
          <h4 className="text-sm font-medium">真实执行时将发送</h4>
          {targets.map((target) => (
            <div key={`${target.systemName}-${target.operationName}`} className="rounded-md border border-border-faint px-3 py-2">
              <p className="text-sm text-foreground">{target.systemName} · {target.operationName}</p>
              <ul className="mt-1 list-inside list-disc text-xs text-muted-foreground">
                {target.fieldNames.length === 0 ? <li>不发送业务字段</li> : null}
                {target.fieldNames.map((field) => <li key={field}>{field}</li>)}
              </ul>
            </div>
          ))}
        </section>

        {mode === "real" ? (
          <label className="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm text-destructive">
            <input
              type="checkbox"
              className="mt-1"
              checked={confirmedReal}
              onChange={(event) => setConfirmedReal(event.target.checked)}
            />
            <span>
              我确认进行真实写入。{EXTERNAL_WRITE_COPY.irreversible}{EXTERNAL_WRITE_COPY.noRetry}
            </span>
          </label>
        ) : (
          <p className="flex items-start gap-2 text-xs text-success-fg">
            <CheckCircle2 className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            {/* Scoped to writes on purpose: a mixed read/write flow really does
                call the outside systems its read steps are bound to. */}
            {EXTERNAL_WRITE_COPY.sampleModeScope}
          </p>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={onCancel}>取消</Button>
          <Button
            disabled={mode === "real" && !confirmedReal}
            onClick={() => onConfirm(mode)}
          >
            {mode === "sample" ? "先模拟一次" : "确认真实写入"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export default WorkflowV2ExternalWriteDialog;
