"use client";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import type { AuthoringFormPrepared, PrepareAuthoringFormRequest, ReferenceDataTool } from "@/lib/api";

export function ChecksReview({ prepared, raw, table, busy, disabled, reviewed, onReview, onPrepare }: {
  prepared: AuthoringFormPrepared | null; raw: string; table: boolean; busy: boolean; disabled: boolean;
  reviewed: boolean; onReview: (value: boolean) => void;
  onPrepare: (options?: Omit<PrepareAuthoringFormRequest, "expected_revision">) => void;
}) {
  const organized = prepared?.checks_status === "organized" && prepared.checks.length > 0;
  const updateScope = (check: AuthoringFormPrepared["checks"][number], patch: Partial<NonNullable<PrepareAuthoringFormRequest["scope_overrides"]>[string]>) => {
    onReview(false);
    const shared = ("requires" in patch || "scope_mode" in patch) && check.scope_id;
    const affected = shared ? prepared?.checks.filter(item => item.scope_id === check.scope_id) || [check] : [check];
    onPrepare({ scope_overrides: Object.fromEntries(affected.map(item => [item.check_id, {
      scope_text: item.scope_text || "每组", scope_mode: item.scope_mode || "group",
      requires: item.requires || null, tools: item.tools || [], ...patch,
    }])) });
  };
  const eachScopes = Array.from(new Map((prepared?.checks || []).filter(check => check.scope_mode === "each" && check.scope_id)
    .map(check => [check.scope_id!, check])).values());
  return <div className="min-w-0 space-y-3 rounded-md border p-3" data-testid="checks-review">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <p className="text-sm font-medium">{table ? "逐项清单核对" : "检查项核对"}</p>
      <Button size="sm" variant="outline" disabled={busy || disabled || !raw.trim()}
        onClick={() => onPrepare({ retry_checks: true })}>{busy ? "正在整理…" : organized ? "重新整理" : "整理检查项"}</Button>
    </div>
    <p className="text-xs leading-5 text-muted-foreground">只整理你写的检查项，原文保持不变。请核对是否遗漏或改变了意思。</p>
    {!prepared && <p className="text-sm text-muted-foreground">{raw.trim() ? "整理后在这里逐项核对。" : "还没有填写检查项。"}</p>}
    {prepared?.checks_status === "failed" && <p role="status" className="text-sm text-danger-fg">{prepared.checks_error || "检查项整理失败，原文已保留；可重试或只核对原文。"}{table ? "表格检查需要逐项清单。" : "也可以只核对原文。"}</p>}
    {organized && <ol className="space-y-3 text-sm">{prepared.checks.map((check, index) => <li key={check.check_id} className="space-y-2 border-t pt-3">
      <p className="font-medium">{index + 1}. {check.label}</p><p className="whitespace-pre-wrap break-words">{check.instruction}</p>
      <blockquote className="whitespace-pre-wrap break-words border-l-2 pl-2 text-xs text-muted-foreground">原文：{check.source_quote}</blockquote>
      {table && !!prepared.platform_modules?.length && <div className="space-y-2 text-xs">
        <p>范围：{check.scope_text || "每组"}（{check.scope_mode === "each" ? "逐个" : check.requires
          ? `只查含‘${eachScopes.find(scope => scope.scope_id === check.requires)?.scope_text || check.requires}’的组` : "整组"}）</p>
        <label className="flex flex-wrap items-center gap-2">范围原话
          <input key={prepared.prepared_hash} aria-label={`${check.label}范围原话`} className="rounded border p-1" defaultValue={check.scope_text || "每组"}
            disabled={busy || disabled} onChange={() => onReview(false)} onBlur={event => {
              if (event.target.value.trim() && event.target.value !== (check.scope_text || "每组")) updateScope(check, { scope_text: event.target.value });
            }} />
        </label>
        <label className="flex items-center gap-2">检查方式
          <select aria-label={`${check.label}检查方式`} value={check.scope_mode || "group"} disabled={busy || disabled}
            onChange={event => updateScope(check, { scope_mode: event.target.value as "each" | "group", requires: null })}>
            <option value="each">逐个</option><option value="group">整组</option>
          </select>
        </label>
        {check.scope_mode !== "each" && <label className="flex items-center gap-2">依附范围
          <select aria-label={`${check.label}依附范围`} value={check.requires || ""} disabled={busy || disabled}
            onChange={event => updateScope(check, { requires: event.target.value || null })}>
            <option value="">所有组</option>{eachScopes.map(scope => <option key={scope.scope_id} value={scope.scope_id}>{scope.scope_text}</option>)}
          </select>
        </label>}
        <p>使用平台能力：{(prepared.platform_modules || []).filter(module => check.tools?.includes(module.name)).map(module => module.label).join("、") || "无"}</p>
        {(prepared.platform_modules || []).map(module => <label key={module.name} className="flex items-center gap-2">
          <Checkbox aria-label={`${check.label}使用${module.label}`} checked={check.tools?.includes(module.name) || false} disabled={busy || disabled}
            onCheckedChange={value => updateScope(check, { tools: value === true ? [...(check.tools || []), module.name]
              : (check.tools || []).filter(name => name !== module.name) })} />{module.label}
        </label>)}
      </div>}
      {table && <label className="flex items-start gap-2 text-xs leading-5">
        <Checkbox aria-label={`${check.label}未见问题须引资料`} disabled={busy || disabled}
          checked={check.no_concern_basis_roles?.includes("reference_original") || false}
          onCheckedChange={value => {
            const ids = prepared.checks.filter(item => item.check_id === check.check_id
              ? value === true : item.no_concern_basis_roles?.includes("reference_original")).map(item => item.check_id);
            onPrepare({ no_concern_reference_check_ids: ids });
          }} />未见问题也须引用依据资料
      </label>}
      {table && <div className="space-y-1 text-xs leading-5">
        <p>未见问题需先查过：</p>
        {([["check_drug_interactions", "相互作用库"], ["read_drug_label", "说明书库"]] as const).map(([tool, label]) => <label key={tool} className="flex items-start gap-2">
          <Checkbox aria-label={`${check.label}未见问题需先查过${label}`} disabled={busy || disabled}
            checked={check.no_concern_requires_tools?.includes(tool) || false}
            onCheckedChange={value => {
              const tools: ReferenceDataTool[] = check.no_concern_requires_tools || [];
              onReview(false);
              onPrepare({ no_concern_requires_tools: { [check.check_id]: value === true
                ? [...tools, tool] : tools.filter(name => name !== tool) } });
            }} />{label}
        </label>)}
      </div>}
    </li>)}</ol>}
    {prepared && prepared.checks_status !== "empty" && <label className="flex items-start gap-2 border-t pt-3 text-sm">
      <Checkbox checked={reviewed} disabled={busy || disabled} onCheckedChange={value => onReview(value === true)} aria-label="我已核对检查项" />
      {organized ? "我已逐项核对清单与原文" : "本次未整理出清单，我已核对原文"}
    </label>}
    {reviewed && <p role="status" className="text-xs text-muted-foreground">本次核对已确认；修改填写内容后需要重新核对。</p>}
  </div>;
}
