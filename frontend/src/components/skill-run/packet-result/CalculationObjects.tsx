import { CalculationValues } from './ItemDetail';
import type { CalculationProjection } from '../CheckItemsReport';

const gapLabels: Record<string,string> = {
  unit_missing_or_mismatched:"原文没有可核对的单位，或单位与选择不同",
  number_missing_or_invalid:"原文没有可核对的数值",
  coefficient_missing_or_invalid:"这条频次没有确认每天的次数",
  end_date_missing:"缺少可核对的停止日期或允许替代的日期",
  start_date_invalid:"缺少可核对的起始日期",
  end_date_invalid:"停止日期无法核对",
  aggregate_dependency_incomplete:"依赖的原始记录还有缺项",
  calculation_output_unavailable:"当前分段缺少本项所需的计算结果",
};

export function CalculationObjects({objects, empty_scope}: CalculationProjection) {
  if (!objects.length) return <div className="space-y-2">
    <p>这份材料没有形成可检查的分段。</p>
    {empty_scope && <details open>
      <summary>范围规则与原文样例</summary>
      <p>纳入 {empty_scope.counts.include} 条 · 排除 {empty_scope.counts.exclude} 条 · 范围待核 {empty_scope.counts.pending} 条</p>
      {empty_scope.quotes.map(quote => <blockquote key={quote} className="my-2 border-l pl-3">{quote}</blockquote>)}
      <ul>{empty_scope.rules.map(rule => <li key={rule.number}>
        规则 {rule.number} · {rule.decision === "include" ? "纳入" : "排除"} · {rule.conditions.map(term =>
          `${term.field === "name" ? "名称" : term.field === "route" ? "给药途径" : "字段"}${term.op === "eq" ? "完全相同" : term.op === "contains" ? "包含" : "为以下之一"}「${Array.isArray(term.value) ? term.value.join("、") : term.value}」`
        ).join("，且")}
      </li>)}</ul>
      <p>未命中规则时{empty_scope.unmatched === "exclude" ? "排除" : "保留待核"}。</p>
      {!!empty_scope.examples.length && <ul className="my-2 list-disc pl-5">{empty_scope.examples.map((example, index) =>
        <li key={index}>原文「{example.name}」{example.route && ` · 「${example.route}」`} · {
          example.matched.length ? `命中规则 ${example.matched.join("、")}`
            : example.decision === "pending" ? "未能确认命中范围规则" : "未命中上述范围规则"} · {
          example.decision === "exclude" ? "已排除" : "待核"}</li>)}</ul>}
    </details>}
  </div>;
  return <div className="space-y-2">
    {objects.map(object => <details key={object.object_id} className="rounded border p-3">
      <summary className="cursor-pointer font-medium">{object.name} · {object.member_count} 条原始记录</summary>
      {object.outputs.map((output, index) => <div key={`${output.step_id}-${index}`} className="mt-2 text-sm">
        <CalculationValues value={output.value} memberUrls={object.member_urls}/>
        {!!output.gaps.length && <ul>{[...new Set(output.gaps.map(gap => gapLabels[gap] || "有原始记录需要人工核对"))].map(message =>
          <li key={message} className="text-warning-fg">{message}</li>)}</ul>}
      </div>)}
    </details>)}
  </div>;
}

