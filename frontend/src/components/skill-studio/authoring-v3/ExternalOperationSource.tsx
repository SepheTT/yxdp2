"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { getSkillBriefOptions, type AbilityAuthoringFormInput, type SkillBriefOptions } from "@/lib/api";

export function ExternalOperationSource({ form, disabled, onChange }: {
  form: AbilityAuthoringFormInput; disabled: boolean;
  onChange: (operation: AbilityAuthoringFormInput["operation"]) => void;
}) {
  const [operations, setOperations] = useState<SkillBriefOptions["operations"] | null>(null);
  const [failed, setFailed] = useState(false);
  const [recordNote, setRecordNote] = useState("");
  useEffect(() => {
    let cancelled = false;
    void getSkillBriefOptions().then(options => { if (!cancelled) {
      setOperations(options.operations);
      const record = options.objects?.find(item => item.id === "single");
      setRecordNote(record && !record.available ? record.note : "");
    } })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, []);
  const selected = operations?.findIndex(op => op.connection_id === form.operation?.connection_id && op.operation_id === form.operation?.operation_id) ?? -1;
  const providedLabel = form.processing === "encounter" ? "从病历中心选择" : "运行时提供材料";
  function choose(index: number) {
    const op = operations?.[index];
    if (op) onChange({ connection_id: op.connection_id, operation_id: op.operation_id });
  }
  return <div className="space-y-3">
    {form.processing === "encounter" && recordNote && <p role="status" className="text-sm">{recordNote}</p>}
    <p id="form-source-label" className="text-sm font-medium">资料从哪来</p>
    <div role="group" aria-labelledby="form-source-label" className="flex flex-wrap gap-2">
      <Button variant="outline" disabled={disabled} aria-pressed={!form.operation} onClick={() => onChange(undefined)}>{providedLabel}</Button>
      <Button variant="outline" disabled={disabled || !operations?.length} aria-pressed={!!form.operation}
        onClick={() => { if (!form.operation) choose(0); }}>运行时从外部系统取数</Button>
    </div>
    {operations === null && <p role="status" className="text-sm text-muted-foreground">{failed ? "暂时无法读取取数接口，请稍后重新打开表单。" : "正在读取可用取数接口…"}</p>}
    {operations?.length === 0 && <p className="text-sm text-muted-foreground">管理员还没有配置可用的取数接口。请联系管理员在<a className="underline" href="/platform-config/external-connections">外部系统连接配置页</a>配置并启用只读取数操作。</p>}
    {form.operation && <div className="space-y-2">
      <label htmlFor="form-external-operation" className="text-sm">取数接口</label>
      <Select value={selected < 0 ? "" : String(selected)} disabled={disabled || !operations?.length} onValueChange={value => choose(Number(value))}>
        <SelectTrigger id="form-external-operation"><SelectValue placeholder="所选接口已不可用，请重新选择" /></SelectTrigger>
        <SelectContent>{operations?.map((op, index) => <SelectItem key={JSON.stringify([op.connection_id, op.operation_id])} value={String(index)}>{op.label}</SelectItem>)}</SelectContent>
      </Select>
    </div>}
  </div>;
}
