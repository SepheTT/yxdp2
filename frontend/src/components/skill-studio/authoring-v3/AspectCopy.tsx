"use client";
import {useState} from 'react';
import {Button} from '@/components/ui/button';
import type {Aspect} from '@/lib/authoring-light';

export function AspectCopy({
  aspects,sources,description,help,sourcePlaceholder='请选择已填写的方面',disabled=false,onApply,
}:{
  aspects:Aspect[];
  sources:Aspect[];
  description:string;
  help:string;
  sourcePlaceholder?:string;
  disabled?:boolean;
  onApply:(sourceId:string,targets:Aspect[])=>string[];
}) {
  const [sourceId,setSourceId]=useState('');
  const [targetIds,setTargetIds]=useState<string[]>([]);
  const [notices,setNotices]=useState<string[]>([]);
  const availableSource=sources.find(aspect=>aspect.id===sourceId);

  function apply() {
    const targets=aspects.filter(aspect=>aspect.id!==sourceId&&targetIds.includes(aspect.id));
    if(!availableSource||!targets.length){
      setNotices(['请选择已填写的依据，并勾选要应用到的方面。']);
      return;
    }
    setNotices(onApply(sourceId,targets));
  }

  return <details className="bl-help">
    <summary>让几个方面使用相同依据</summary>
    <div className="bl-stack">
      <p>{description}</p>
      <label className="bl-field">
        <span>复制哪一个方面的依据？</span>
        <select value={availableSource?.id||''} disabled={disabled} onChange={event=>{
          setSourceId(event.target.value);
          setNotices([]);
        }}>
          <option value="">{sourcePlaceholder}</option>
          {sources.map(aspect=><option key={aspect.id} value={aspect.id}>{aspect.label}</option>)}
        </select>
      </label>
      <fieldset className="bl-choices" disabled={disabled}>
        <legend>逐个勾选目标</legend>
        <div className="bl-choice-grid">
          {aspects.filter(aspect=>aspect.id!==availableSource?.id).map(aspect=><label className="bl-choice" key={aspect.id}>
            <input type="checkbox" checked={targetIds.includes(aspect.id)} onChange={event=>{
              setTargetIds(event.target.checked?[...targetIds,aspect.id]:targetIds.filter(id=>id!==aspect.id));
              setNotices([]);
            }}/>
            {aspect.label||'尚未填写'}
          </label>)}
        </div>
      </fieldset>
      <Button type="button" variant="outline" disabled={disabled} onClick={apply}>应用到所选方面</Button>
      <p className="bl-help-text">{help}</p>
      <div role="status">{notices.map(notice=><p key={notice}>{notice}</p>)}</div>
    </div>
  </details>;
}
