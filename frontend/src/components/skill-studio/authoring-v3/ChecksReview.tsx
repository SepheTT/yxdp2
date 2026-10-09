"use client";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import type { AuthoringFormPrepared, PrepareAuthoringFormRequest } from "@/lib/api";

export function ChecksReview({ prepared, raw, table, busy, disabled, reviewed, onReview, onPrepare }: {
  prepared: AuthoringFormPrepared | null; raw: string; table: boolean; busy: boolean; disabled: boolean;
  reviewed: boolean; onReview: (value: boolean) => void;
  onPrepare: (options?: Omit<PrepareAuthoringFormRequest, "expected_revision">) => void;
}) {
  const organized = prepared?.checks_status === "organized" && prepared.checks.length > 0;
  return <div className="min-w-0 space-y-3 rounded-md border p-3" data-testid="checks-review">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <p className="text-sm font-medium">{table ? "逐项清单核对" : "检查项核对"}</p>
      <Button size="sm" variant="outline" disabled={busy || disabled || !raw.trim()}
        onClick={() => onPrepare({ retry_checks: true })}>{busy ? "正在整理…" : organized ? "重新整理" : "整理检查项"}</Button>
    </div>
    <p className="text-xs leading-5 text-muted-foreground">只整理你写的检查项，原文保持不变。请核对是否遗漏或改变了意思。</p>
    {!prepared && <p className="text-sm text-muted-foreground">{raw.trim() ? "整理后在这里逐项核对。" : "还没有填写检查项。"}</p>}
    {prepared?.checks_status === "failed" && <p role="status" className="text-sm text-danger-fg">检查项整理失败，原文已保留，请重试。{table ? "表格检查需要逐项清单。" : "也可以只核对原文。"}</p>}
    {organized && <ol className="space-y-3 text-sm">{prepared.checks.map((check, index) => <li key={check.check_id} className="space-y-2 border-t pt-3">
      <p className="font-medium">{index + 1}. {check.label}</p><p className="whitespace-pre-wrap break-words">{check.instruction}</p>
      <blockquote className="whitespace-pre-wrap break-words border-l-2 pl-2 text-xs text-muted-foreground">原文：{check.source_quote}</blockquote>
      {table && <label className="flex items-start gap-2 text-xs leading-5">
        <Checkbox aria-label={`${check.label}未见问题须引资料`} disabled={busy || disabled}
          checked={check.no_concern_basis_roles?.includes("reference_original") || false}
          onCheckedChange={value => {
            const ids = prepared.checks.filter(item => item.check_id === check.check_id
              ? value === true : item.no_concern_basis_roles?.includes("reference_original")).map(item => item.check_id);
            onPrepare({ no_concern_reference_check_ids: ids });
          }} />未见问题也须引用依据资料
      </label>}
    </li>)}</ol>}
    {prepared && (organized || (!table && prepared.checks_status === "failed")) && <label className="flex items-start gap-2 border-t pt-3 text-sm">
      <Checkbox checked={reviewed} disabled={busy || disabled} onCheckedChange={value => onReview(value === true)} aria-label="我已核对检查项" />
      {organized ? "我已逐项核对清单与原文" : "本次未整理出清单，我已核对原文"}
    </label>}
    {reviewed && <p role="status" className="text-xs text-muted-foreground">本次核对已确认；修改填写内容后需要重新核对。</p>}
  </div>;
}
