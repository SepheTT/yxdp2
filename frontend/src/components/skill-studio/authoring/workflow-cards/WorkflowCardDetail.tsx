"use client";
import { readCardsDisplaySnapshot } from './workflow-card-run-projection';
export function WorkflowCardDetail({ snapshot, definition }: { snapshot?: unknown; definition?: Record<string, unknown> }) {
  const display = readCardsDisplaySnapshot(snapshot);
  if (!display) {
    if (definition?.format !== 'general_workflow_v2' || !Array.isArray(definition.nodes)) return null;
    const rows: Array<{ id: string; label: string; body: boolean }> = [];
    function visit(nodes: Array<Record<string, unknown>>, body = false) {
      for (const n of nodes) {
        const labels: Record<string, string> = { start_input:'开始输入', table_prepare:'读取表格', iteration:'逐对象审核', template_transform:'整理对象输入', skill:'调用审核能力', table_review_result:'核对审核结果', output:'汇总结果', llm:'生成审核结论', knowledge_retrieval:'检索依据' };
        rows.push({ id: String(n.id), label: String(n.label || labels[String(n.type)] || '流程步骤'), body });
        const config = n.config as { body?: { nodes?: Array<Record<string, unknown>> } } | undefined;
        if (n.type === 'iteration' && Array.isArray(config?.body?.nodes)) visit(config.body.nodes, true);
      }
    }
    visit(definition.nodes);
    return <section aria-label="历史流程结构" className="space-y-2"><p className="text-sm">此版本没有有效卡片映射，按已保存图只读展示；可进入专业画布查看。</p>
      <ol className="space-y-2 text-sm">{rows.map((n, i) => <li key={n.id}>{i + 1}. {n.label}{n.body ? ' · 步骤内处理' : ''}</li>)}</ol></section>;
  }
  return <section aria-label="固定依赖版本" className="space-y-2">
    <h3 className="text-sm font-semibold">流程步骤与固定依赖版本</h3>
    <ol className="space-y-2 text-sm">{display.steps.map((s, i) => <li key={s.step_id} className="rounded-md border p-3">
      <p>{i + 1}. {s.label}</p><p className="mt-1 text-muted-foreground">{s.skill_name} · {s.version_label || '版本名称未记录'} · {s.skill_version_id}</p>
    </li>)}</ol>
  </section>;
}
