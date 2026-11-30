"use client";
import {Button} from '@/components/ui/button';
import {joinAspectNamesForDisplay,type CoreKey} from '@/lib/authoring-light';
import type {BridgeMaterialDefinitionBasis} from '@/lib/api';

export const bridgeMaterialBasisLabels:Record<BridgeMaterialDefinitionBasis,string>={
  drug_label:'按药品说明书分类核实',author_definition:'按原话定义识别',
};

/** Display values projected from the server proposal; never infer author rules here. */
export type BridgeMaterialOriginal = {text:string;label:string;editKey?:CoreKey;shared?:boolean};
export type BridgeMaterialReference = {title:string;location:string;text:string};
export type BridgeMaterialEntry = {
  id:string;kind:'classification';title:string;definition:string;purpose?:'target';
  definitionBasis?:BridgeMaterialDefinitionBasis;
  aspects:string[];sources:string[];
  originals:BridgeMaterialOriginal[];references:BridgeMaterialReference[];
};
export type BridgeMaterialGap = {id:string;message:string;originals:BridgeMaterialOriginal[];hasRelatedSuggestion?:boolean};
export type BridgeMaterialCardProps = {
  status:'not_suggested'|'suggested'|'outdated'|'unavailable';
  entries:BridgeMaterialEntry[];originals:BridgeMaterialOriginal[];gaps:BridgeMaterialGap[];
  selectedIds:string[];hasChoice:boolean;disabled:boolean;suggesting:boolean;error?:string;suggestionError?:string;changeReason?:string;required?:boolean;
  drugLabelTarget?:boolean;optional?:boolean;
  onManual?:()=>void;
  onSuggest?:()=>Promise<void>;onUse:(use:boolean)=>void;onRemove:(id:string)=>void;onClear:()=>void;onEdit:(key?:CoreKey)=>void;
};

export function BridgeMaterialCard({status,entries,originals,gaps,selectedIds,hasChoice,disabled,suggesting,error,suggestionError,changeReason,required=false,drugLabelTarget=false,optional=false,onManual,onSuggest,onUse,onRemove,onClear,onEdit}:BridgeMaterialCardProps) {
  const stale=status==='outdated',ready=status==='suggested',selected=new Set(selectedIds);
  const visible=hasChoice?entries.filter(e=>selected.has(e.id)):entries;
  const categoryCount=visible.filter(e=>e.kind==='classification').length;
  const needsSupplement=gaps.some(gap=>!gap.hasRelatedSuggestion);
  const state=stale?'需要重新整理':status==='unavailable'?'暂时无法整理':needsSupplement?'有内容需要补充':ready?hasChoice?'已备好':'待核对':'未整理';
  const editOriginal=(original:BridgeMaterialOriginal,index:number)=><section key={index}>
    <h4>{original.label}</h4><blockquote className="b2-source-quote">{original.text}</blockquote>
    <Button variant="ghost" disabled={disabled} onClick={()=>onEdit(original.editKey)}>返回原要求修改</Button>
  </section>;
  function row(entry:BridgeMaterialEntry){return <article key={entry.id} className="bl-subcard b2-material-item">
    <div className="bl-between"><h3>{entry.title}</h3>{hasChoice&&<Button variant="ghost" disabled={disabled||stale} aria-label={`移除${entry.title}`} onClick={()=>onRemove(entry.id)}>移除</Button>}</div>
    {entry.purpose==='target'&&<p className="bl-help-text">用于检查范围</p>}
    {entry.definitionBasis&&<p className="bl-help-text">{bridgeMaterialBasisLabels[entry.definitionBasis]}</p>}
    {entry.originals.some(original=>original.shared)&&<p className="bl-help-text">共同出处原句</p>}
    {entry.definition&&<p className="whitespace-pre-wrap break-words">{entry.definition}</p>}
    <dl className="b2-material-details">
      <dt>{entry.purpose==='target'?'检查记录':'参考记录'}</dt><dd>{entry.sources.length?entry.sources.join('、'):'记录范围待核对'}</dd>
      <dt>评价方面</dt><dd>{entry.aspects.length?joinAspectNamesForDisplay(entry.aspects):'检查方面待核对'}</dd>
    </dl>
    <details><summary>展开原文与出处</summary><div className="b2-material-originals">
      {entry.originals.map(editOriginal)}
      {entry.references.map((reference,index)=><section key={index}><h4>《{reference.title}》</h4><p className="bl-help-text">{reference.location}</p>{reference.text?<blockquote className="b2-source-quote">{reference.text}</blockquote>:<p className="bl-help-text">当前无法展开这段原文，请核对已选资料。</p>}</section>)}
      {!entry.originals.length&&!entry.references.length&&<p className="bl-help-text">原文出处待核对，请返回原要求补充后重新整理。</p>}
    </div></details>
  </article>;}
  return <section id="bridge-material" tabIndex={-1} className="bl-card" aria-label="要识别的类别" aria-describedby={error?'bridge-material-error':undefined}>
    <div className="bl-card-head"><div className="bl-between"><h2>要识别的类别</h2><span className={`bl-status ${stale||needsSupplement?'stale':ready&&hasChoice?'confirmed':''}`}>{state}{optional?'（选填）':''}</span></div><p>根据你写的要求列出类别。核对定义、用途和出处后，明确选择是否采用，再在页底一并确认并生成。</p></div>
    <div className="bl-card-body">
      {originals.length>0&&<details className="bl-help"><summary>你写的原要求 · 展开核对</summary><div className="b2-material-originals">{originals.map(editOriginal)}</div></details>}
      {stale&&<p role="alert" className="bl-callout bl-warning">{changeReason||'原要求、资料或记录范围已更新'}，旧建议已失效。你可以重新整理类别建议，或移除本次建议。</p>}
      {status==='unavailable'&&<p role="alert" className="bl-callout bl-warning">暂时无法整理这些要求。草稿已保留，请核对原文和资料后重试。</p>}
      {suggestionError&&<p role="alert" className="bl-callout bl-warning">{suggestionError}</p>}
      <div className="bl-between b2-material-actions">
        <p className="bl-help-text">{ready?'已整理的类别会保留，待你核对采用。':required
          ?'请整理或手动填写用于检查范围的类别。'
          :'可以请助手建议，也可以按原要求手动填写。没有这类要求时可以直接生成。'}</p>
        <div className="bl-row bl-wrap">
          <Button variant="outline" disabled={disabled||suggesting||!onSuggest} onClick={()=>void onSuggest?.()}>{suggesting?'正在整理类别建议…':ready||stale?'重新整理类别建议':'整理类别建议'}</Button>
          {onManual&&<Button variant="outline" disabled={disabled} onClick={onManual}>手动填写类别</Button>}
        </div>
      </div>
      {ready&&entries.length>0&&<fieldset className="bl-choices" disabled={disabled}><legend>这一版是否使用这些建议？</legend><div className="bl-choice-grid">
        <label className="bl-choice"><input type="radio" name="bridge-material-use" checked={hasChoice&&selectedIds.length>0} onChange={()=>onUse(true)}/><span>本版使用下列建议<small>可移除个别建议，页底一并确认</small></span></label>
        <label className="bl-choice"><input type="radio" name="bridge-material-use" checked={hasChoice&&selectedIds.length===0} onChange={()=>onUse(false)}/><span>本次不使用，沿用原要求<small>不新增类别</small></span></label>
      </div></fieldset>}
      {ready&&!hasChoice&&entries.length>0&&<p className="bl-help-text">尚未选择使用，当前不会新增类别。</p>}
      {gaps.map(gap=>gap.hasRelatedSuggestion
        ?<details className="bl-help b2-material-gap" key={gap.id}><summary>查看同一原话中未采用的候选</summary><p>{gap.message}</p>{gap.originals.map(editOriginal)}</details>
        :<div className="bl-callout bl-warning b2-material-gap" key={gap.id}><h3>这条要求还不能准确整理</h3><p>{gap.message}</p>{gap.originals.map(editOriginal)}</div>)}
      {ready&&hasChoice&&!visible.length&&!gaps.length&&<p className="bl-callout">本版没有采用类别建议，继续沿用原要求。</p>}
      {(visible.length>0||stale)&&<div className={stale?'b2-material-stale':undefined}>
        {visible.some(e=>e.kind==='classification')&&<><h3 className="b2-material-heading">要识别的类别 <small>{categoryCount} 类</small></h3><div className="b2-material-grid">{visible.filter(e=>e.kind==='classification').map(row)}</div></>}

      </div>}
      {(hasChoice||stale||gaps.length>0)&&<Button variant="ghost" disabled={disabled} onClick={onClear}>移除本次类别建议</Button>}
      {drugLabelTarget&&<p className="bl-help-text b2-material-note">类别会按说明书分类核实。范围无法确认的记录会单列，请人工核对。</p>}
      {!drugLabelTarget&&<p className="bl-help-text b2-material-note">{entries.some(entry=>entry.purpose==='target')?'类别用于你确认的检查范围或参考记录；每条记录的检查结论仍按你写的要求判断。拿不准的记录会保留。':'类别只帮助识别参考记录；每条记录的检查结论仍按你写的要求判断。不能确定的内容保留无法确定及原因。'}</p>}
      {error&&<p role="alert" id="bridge-material-error" className="b2-required">{error}</p>}
    </div>
  </section>;
}
