"use client";
import type {QuestionCoverageRow} from '@/lib/api';
import {questionStatus} from './questionnaire-model';

/** Each listed tuple is exact. Joining two independent label sets would invent scope. */
export function QuestionCoverageTable({rows, decisionNames={}, templateNames={}}:{rows:QuestionCoverageRow[];decisionNames?:Record<string,string>;templateNames?:Record<string,string>}) {
  function scopes(row:QuestionCoverageRow) {
    const sets=new Map<string,QuestionCoverageRow['cells']>();
    for(const cell of row.cells){const key=JSON.stringify(cell.pairs.map(p=>({bindings:p.bindings,labels:p.labels})).sort((a,b)=>JSON.stringify(a).localeCompare(JSON.stringify(b))));sets.set(key,[...(sets.get(key)||[]),cell]);}
    return [...sets.values()];
  }
  return <div className="overflow-x-auto"><table className="w-full border-collapse text-sm" aria-label="本表完整采用及例外名单">
    <thead><tr><th className="border p-2 text-left">字段或对象</th><th className="border p-2 text-left">问题、回答与准确配对范围</th><th className="border p-2 text-left">本次去向</th></tr></thead>
    <tbody>{rows.map((row,index)=><tr key={index}>
      <th scope="row" className="border p-2 text-left align-top">{row.label}</th>
      <td className="border p-2 align-top">{scopes(row).map((cells,i)=><div key={i} className="mb-2">
        {cells.map(cell=><p key={cell.template_id+cell.decision_id}>{templateNames[cell.template_id]} · {decisionNames[cell.decision_id||''] || (cell.selected?'拟采用本表回答':'未纳入本次采用')} · {cell.pairs.length} 项</p>)}
        <p>上列各格的准确配对：{cells[0].pairs.map(pair=>pair.labels.join(' → ') || '整项任务／未展开占位').join('；')}</p>
      </div>)}</td>
      <td className="border p-2 align-top">{row.category==='proposed'?'拟采用，须本次确认':row.category==='separate'?'单独例外／留待定，不连带批准':'本次未纳入'}<br/>{questionStatus[row.status]||row.status}</td>
    </tr>)}</tbody>
  </table></div>;
}
