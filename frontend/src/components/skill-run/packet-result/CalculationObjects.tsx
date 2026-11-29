import { CalculationValues } from './ItemDetail';
import type { CalculationObject } from '../CheckItemsReport';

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

export function CalculationObjects({objects}: {objects:CalculationObject[]}) {
  if (!objects.length) return <p>这份材料没有形成可检查的分段。</p>;
  return <div className="space-y-2">
    {objects.map(object => <details key={object.object_id} className="rounded border p-3">
      <summary className="cursor-pointer font-medium">{object.name} · {object.member_count} 条原始记录</summary>
      {object.outputs.map(output => <div key={output.step_id} className="mt-2 text-sm">
        <CalculationValues value={output.value}/>
        {!!output.gaps.length && <ul>{[...new Set(output.gaps.map(gap => gapLabels[gap] || "有原始记录需要人工核对"))].map(message =>
          <li key={message} className="text-warning-fg">{message}</li>)}</ul>}
      </div>)}
    </details>)}
  </div>;
}

