"use client";

export function AuthoringTableBatchNotice({ metadata }: { metadata?: Record<string, unknown> | null }) {
  if (!metadata?.table_batch_intent) return null;
  const entry = metadata.table_batch_entry as { editor_url?: string } | undefined;
  return <div role="status" data-testid="authoring-table-batch-notice" className="rounded-md border border-border bg-card p-3 text-sm">
    {entry?.editor_url ? <>已自动生成关联的表格批量草稿。<a className="ml-2 underline" href={entry.editor_url}>核对、试跑并发布批量入口</a><p className="mt-1 text-xs text-muted-foreground">运行时上传表格、确认列对应和分组键；每个对象调用这个已发布的单对象版本。</p></>
      : <>单对象审核与表格批量入口共用这些要求和绑定资料。请先试跑、核对并发布当前版本，平台随后自动生成关联的批量草稿，无需再次填写需求。</>}
  </div>;
}
