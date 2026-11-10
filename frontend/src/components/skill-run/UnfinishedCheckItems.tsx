import type {ReactNode} from 'react';
import type {CheckItem} from './CheckItemsReport';
import {unfinishedExplanation,unfinishedGroups} from './packet-result-presentation';

/** One explanation per cause; every affected pair and saved answer stays inspectable. */
export function UnfinishedCheckItems({items,hasColumns=true,renderSources}:{items:CheckItem[];hasColumns?:boolean;renderSources?:(item:CheckItem)=>ReactNode}) {
  return <>{unfinishedGroups(items,hasColumns).map(({explanation,items:affected})=>{const hasDetails=affected.some(item=>item.basis.length>0||item.origin!=='host_missing'&&!!(item.raw_answer?.reason||item.reason));return <article key={JSON.stringify(explanation)} className="b2-result-item space-y-3 rounded-lg border border-warning-border bg-warning-bg p-5" data-category="not_checked">
    <h3 className="font-semibold">{affected.length} 项未完成：{explanation.title}</h3>
    <p>{explanation.next}这不是“需人工”的判断结论，也不计为正常。</p>
    <details><summary className="cursor-pointer">查看受影响的对象与方面（{affected.length} 项）</summary>
      <div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr><th className="py-2">对象</th><th>检查方面</th>{hasDetails&&<th>原回答与出处</th>}</tr></thead><tbody>{affected.map(item=><tr className="border-t border-faint align-top" key={`${item.object_id}:${item.check_id}`}>
        <td className="py-2 pr-4">{item.object_name}</td><td className="py-2 pr-4">{item.check_label}</td>{hasDetails&&<td className="py-2">{item.origin!=='host_missing'&&(item.raw_answer?.reason||item.reason)&&<p className="whitespace-pre-wrap">{item.raw_answer?.reason||item.reason}</p>}{item.origin!=='host_missing'&&unfinishedExplanation(item,hasColumns).reason!==unfinishedExplanation(item,hasColumns).title&&<p>{unfinishedExplanation(item,hasColumns).reason}</p>}{renderSources?.(item)}</td>}
      </tr>)}</tbody></table></div>
    </details>
  </article>;})}</>;
}
