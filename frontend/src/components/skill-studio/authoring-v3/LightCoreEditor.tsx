"use client";
import {Plus, Trash2} from 'lucide-react';
import {Button} from '@/components/ui/button';
import {blankBasis, blankGap, coreCopy, joinAspectNamesForDisplay, naMeanings, renderGap, type Aspect, type Basis, type CoreAnswer, type CoreKey, type GapRule, type MethodReference, type ReferencePackage} from '@/lib/authoring-light';
import {AspectCopy} from './AspectCopy';

export function LightText({label,value,onChange,optional=false,help,area=true,id,invalid=false,errorId,placeholder,autoFocus=false}: {
  label:string;value:string;onChange:(v:string)=>void;optional?:boolean;help?:string;area?:boolean;id?:string;invalid?:boolean;errorId?:string;placeholder?:string;autoFocus?:boolean;
}) {
  return <label className="bl-field" htmlFor={id}><span>{label}{optional&&<small>选填</small>}</span>
    {area?<textarea id={id} value={value} onChange={e=>onChange(e.target.value)} aria-required={!optional} aria-invalid={invalid||undefined} aria-describedby={invalid?errorId:undefined} placeholder={placeholder} autoFocus={autoFocus}/>
      :<input type="text" id={id} value={value} onChange={e=>onChange(e.target.value)} aria-required={!optional} aria-invalid={invalid||undefined} aria-describedby={invalid?errorId:undefined} placeholder={placeholder} autoFocus={autoFocus}/>}
    {help&&<span className="bl-help-text">{help}</span>}</label>;
}
function Choices({title,value,options,onChange,id}: {title:string;value:string;options:[string,string,string?][];onChange:(v:string)=>void;id?:string}) {
  return <fieldset className="bl-choices" id={id}><legend>{title}</legend><div>{options.map(([v,label,note])=><label className="bl-choice" key={v}>
    <input type="radio" name={id||title} value={v} checked={value===v} onChange={()=>onChange(v)}/><span>{label}{note&&<small>{note}</small>}</span></label>)}</div></fieldset>;
}
function Checks({title,aspects,values,onChange}: {title:string;aspects:Aspect[];values:string[];onChange:(v:string[])=>void}) {
  return <fieldset className="bl-choices"><legend>{title}</legend><div className="bl-choice-grid">{aspects.map(x=><label key={x.id} className="bl-choice"><input type="checkbox" checked={values.includes(x.id)} onChange={e=>onChange(e.target.checked?[...values,x.id]:values.filter(id=>id!==x.id))}/>{x.label||'尚未填写'}</label>)}</div></fieldset>;
}
function Pick({label,value,options,onChange,empty='请选择',id}: {label:string;value:string;options:[string,string][];onChange:(v:string)=>void;empty?:string;id?:string}) {
  return <label className="bl-field" htmlFor={id}><span>{label}</span><select id={id} value={value} onChange={e=>onChange(e.target.value)}><option value="">{empty}</option>{options.map(([v,t])=><option key={v} value={v}>{t}</option>)}</select></label>;
}
function GapEditor({value,onChange,labels,confirmedScopes,onGo,prefix}: {value:GapRule;onChange:(r:GapRule)=>void;labels:{id:string;word:string}[];confirmedScopes:CoreKey[];onGo:(key:CoreKey)=>void;prefix:string}) {
  const update=(v:Partial<GapRule>)=>onChange({...value,...v});
  return <div className="bl-stack"><Pick id={prefix+'-mode'} label="怎么处理？" value={value.mode} empty="请选择处理方式" onChange={mode=>update({mode:mode as GapRule['mode']})}
    options={[["continue","仍可继续判断"],["uncertain","暂不作确定结论"],["conditional","符合条件时使用某个结论"],["excluded","按已说明的范围处理"],["other","另写处理办法"]]}/>
    {value.mode==='continue'&&<><p className="bl-callout">继续核对，结论仍按既定标准判断，不代表正常。</p><LightText label="为什么仍能继续判断？" value={value.condition} onChange={condition=>update({condition})}/></>}
    {(value.mode==='uncertain'||value.mode==='conditional')&&<>{labels.length?<Pick label="使用哪个结论词？" value={value.label_id} empty="请选择你已定义的结论词" options={labels.map(x=>[x.id,x.word])} onChange={label_id=>update({label_id})}/>
      :<p className="bl-callout">还没有定义结论词。<Button variant="link" onClick={()=>onGo('C10')}>先填写结果用词</Button></p>}
      <LightText label={value.mode==='conditional'?'在什么条件下使用这个结论？':'补充说明'} optional={value.mode==='uncertain'} value={value.condition} onChange={condition=>update({condition})}
        help={value.mode==='conditional'?'必须有明确的条件或依据，不能只选择一个结论。':undefined}/></>}
    {value.mode==='excluded'&&<><Pick label="依据前面哪项范围约定？" value={value.ref} empty="请选择已确认的范围约定" options={(['C2','C5','C6','C8'] as CoreKey[]).filter(k=>confirmedScopes.includes(k)).map(k=>[k,coreCopy[k].title])} onChange={ref=>update({ref:ref as GapRule['ref']})}/>
      <LightText label="适用哪条范围规定？" value={value.condition} onChange={condition=>update({condition})}/></>}
    {value.mode==='other'&&<LightText label="写下具体处理办法" value={value.condition} onChange={condition=>update({condition})}/>}</div>;
}

export function LightCoreEditor({answer,onChange,aspects,labels,files,confirmedScopes,onGo,onSources,onAdded,invalidFields=[],errorId,plainRecordSources=false,packages=[],packageWarnings}: {
  answer:CoreAnswer;onChange:(a:CoreAnswer)=>void;aspects:Aspect[];labels:{id:string;word:string}[];files:MethodReference[];
  confirmedScopes:CoreKey[];onGo:(key:CoreKey)=>void;onSources:()=>void;onAdded:(id:string)=>void;invalidFields?:string[];errorId:string;plainRecordSources?:boolean;
  packages?:ReferencePackage[];
  packageWarnings?:Record<string,string>;
}) {
  const a=answer;
  function field(field:string){return {id:'light-'+a.key+'-'+field,invalid:invalidFields.includes(field),errorId};}
  const remove=(label:string,fn:()=>void)=><Button type="button" variant="ghost" size="icon" aria-label={label} onClick={()=>{fn();onAdded('light-question-title');}}><Trash2 size={16}/></Button>;
  if(a.key==='C1')return <><p className="bl-field-label">本次检查的方面</p><p className="bl-help-text">每行一件事，可以按实际需要增减。</p>
    {!a.aspects.length&&<p className="bl-empty">还没有检查方面。<br/>先添加一项，再写一个简短名称。</p>}
    {a.aspects.map((x,i)=><div key={x.id} className="bl-row"><LightText area={false} label={'检查方面 '+(i+1)} id={'aspect-'+x.id} placeholder="填写一个检查方面" value={x.label} invalid={invalidFields.includes('aspects')} errorId={errorId} onChange={label=>onChange({...a,aspects:a.aspects.map(v=>v.id===x.id?{...v,label}:v)})}/>
      {remove('删除检查方面 '+(i+1),()=>onChange({...a,aspects:a.aspects.filter(v=>v.id!==x.id)}))}</div>)}
    <Button variant="outline" onClick={()=>{const id=crypto.randomUUID();onChange({...a,aspects:[...a.aspects,{id,label:''}]});onAdded('aspect-'+id);}}><Plus size={16}/>添加一个方面</Button></>;
  if(a.key==='C2')return <><LightText {...field('range')} label="哪些记录在这次检查范围内？" value={a.range} onChange={range=>onChange({...a,range})}/>
    <LightText {...field('unit')} label="什么算一个独立的判断对象？" value={a.unit} onChange={unit=>onChange({...a,unit})}/>
    <LightText label="特殊情况再补一句" optional value={a.note} onChange={note=>onChange({...a,note})}/></>;
  if(a.key==='C3'){
    const set=(id:string,value:Basis)=>onChange({...a,standards:a.standards.some(s=>s.aspect_id===id)?a.standards.map(s=>s.aspect_id===id?value:s):[...a.standards,value]});
    const usable=(s:Basis)=>s.mode==='reference'?!!s.file_ids.length&&s.file_ids.every(id=>files.some(f=>f.file_id===id)):!!s.mode&&!!s.method.trim();
    const packageMode:[string,string][]=packages.length?[["package",packages.length===1?packages[0].mode_label:'按名称查参考数据包']]:[];
    return <><p className="bl-callout">选定资料即可，不需要逐条核对资料内容。</p>
      {!aspects.length&&<p className="bl-empty">先确定要检查的方面，才能逐个选择标准。<Button variant="link" onClick={()=>onGo('C1')}>去填写检查方面</Button></p>}
      {aspects.map(x=>{const s=a.standards.find(s=>s.aspect_id===x.id)||blankBasis(x.id);const selected=files.filter(f=>s.file_ids.includes(f.file_id));
        const update=(v:Partial<Basis>)=>set(x.id,{...s,...v});
        const choice=s.package||{adapter:packages.length===1?packages[0].key:'',sections:[]};
        const chosen=packages.find(p=>p.key===choice.adapter);
        const warning=chosen && packageWarnings?.[chosen.key];
        const lookup=()=><div className="bl-stack">
          {packages.length>1&&<Pick id={'basis-package-'+x.id} label="查哪个数据包？" value={choice.adapter} empty="请选择数据包" options={packages.map(p=>[p.key,p.label])} onChange={adapter=>update({package:{adapter,sections:[]}})}/>}
          {chosen&&<fieldset className="bl-choices"><legend>取哪些章节？</legend>{chosen.sections.map(section=><label key={section} className="bl-check"><input type="checkbox" checked={choice.sections.includes(section)} onChange={e=>update({package:{...choice,sections:e.target.checked?[...choice.sections,section]:choice.sections.filter(v=>v!==section)}})}/>{section}</label>)}</fieldset>}
          {warning ? <p role="status" className="bl-callout">{warning}</p>
            : <p className="bl-help-text">每条记录按名称各查一次，查到的章节原文作为判断标准。查不到或需要先确认的记录会单独说明，不会当成没有规定。</p>}</div>;
        function docs(){
          const combined=s.mode==='combined';
          const rows=s.file_ids.length?s.file_ids:[''];
          const rowId=(i:number)=>'basis-file-'+x.id+'-'+i;
          const summary=combined?'更换':'更换或添加资料';
          function addFile(){
            const ids=combined?s.file_ids:rows;
            update({file_ids:[...ids,'']});
            if(combined)onAdded(rowId(ids.length));
            else window.requestAnimationFrame(()=>onAdded(rowId(ids.length)));
          }
          return <div className="bl-stack">{selected.map(f=><div className="bl-reference" key={f.file_id}><div><strong>将使用：《{f.name}》</strong><p>{f.version_label} · {f.category}</p></div></div>)}
            {!files.length?<p className="bl-callout">还没有选择资料。<Button variant="link" onClick={onSources}>去选择资料</Button></p>:<details className="bl-help" open={!selected.length||undefined}>
              <summary>{selected.length?summary:'选择资料'}</summary><div className="bl-stack">
                {combined&&<p>更换或添加资料</p>}
                {rows.map((id,i)=><div key={i} className="bl-row">
                  <Pick id={rowId(i)} label={i?'另一份资料':'选择资料'} value={id} empty={i?'选择不同的资料':'请选择资料及版本'}
                    options={files.filter(f=>combined||f.file_id===id||!s.file_ids.includes(f.file_id)).map(f=>[f.file_id,`${f.name}（${f.version_label}）`])}
                    onChange={fid=>update({file_ids:rows.map((value,j)=>j===i?fid:value)})}/>
                  {(combined||rows.length>1)&&remove('删除资料 '+(i+1),()=>update({file_ids:s.file_ids.filter((_,j)=>j!==i)}))}
                </div>)}
                <Button type="button" variant="outline" disabled={!combined&&rows.length>=files.length} onClick={addFile}>再用一份资料</Button>
                <p className="bl-help-text">{combined?'可以组合两份资料，在下方说明各自怎么用。':'可以选多份资料，都作为这一方面的标准；有特别要求时再补充。'}</p>
              </div></details>}</div>;
        }
        return <section className="bl-subcard" key={x.id}><div className="bl-between"><h3>{x.label||'尚未填写'}</h3><span className="bl-chip">{s.mode?'已选标准来源':'请选择标准来源'}</span></div>
          <Choices id={'basis-'+x.id} title="标准从哪来？" value={s.mode} options={[["reference",plainRecordSources?"看所选资料（如药品说明书）":"使用所选资料"],["input",plainRecordSources?"看病历里有没有写":"使用记录中的标准"],["own","我来写判断标准"],...packageMode,["combined","几种办法一起用"]]} onChange={mode=>update({mode:mode as Basis['mode'],...(mode==='reference'&&!s.file_ids.length&&files.length===1?{file_ids:[files[0].file_id]}:{}),...(mode==='package'&&!s.package?{package:choice}:{})})}/>
          {!s.mode&&!!s.method&&<LightText label="已整理的判断标准（来源待确认）" value={s.method} onChange={method=>update({method})} help="先保留原话里的标准；请在上面确认标准从哪来。"/>}
          {s.mode==='reference'&&<>{docs()}<details className="bl-help"><summary>补充说明或例外（选填）{s.method||s.note?' · 已补充':''}</summary><div><LightText label="需要特别说明的核对办法" optional help="例如：哪些情况算、哪些不算" value={s.method} onChange={method=>update({method})}/><LightText label="补充说明" optional value={s.note} onChange={note=>update({note})}/></div></details></>}
          {s.mode==='input'&&<LightText label={plainRecordSources?"看哪部分病历，核对什么？":"采用记录里的哪种标准，怎样对应？"} value={s.method} onChange={method=>update({method})} help={plainRecordSources?"例如，到病程里找有没有说明理由。":"说明用哪条记录的标准；每份记录可以不同。"}/>}
          {s.mode==='own'&&<LightText id={'basis-method-'+x.id} label="写下主要判断标准" value={s.method} onChange={method=>update({method})} help="主要要求说清即可，不必抄完每一条细则。"/>}
          {s.mode==='package'&&<>{lookup()}<LightText label="按查到的原文怎样判断？" value={s.method} onChange={method=>update({method})} help="例如：记录里写的内容不在查到的原文范围内算问题。"/></>}
          {s.mode==='combined'&&<><fieldset className="bl-choices"><legend>一起使用哪些办法？</legend>{([['reference','所选资料'],['input',plainRecordSources?'看病历里有没有写':'记录中的标准'],['own','自己填写的标准'],...(packages.length?[['package','按名称查参考数据包']]:[])] as [Basis['parts'][number],string][]).map(([v,t])=><label key={v} className="bl-check"><input type="checkbox" checked={s.parts.includes(v)} onChange={e=>update({parts:e.target.checked?[...s.parts,v]:s.parts.filter(x=>x!==v),...(v==='package'&&e.target.checked&&!s.package?{package:choice}:{})})}/>{t}</label>)}</fieldset>
            {s.parts.includes('reference')&&docs()}{s.parts.includes('package')&&lookup()}<LightText label="各自怎么用？" value={s.method} onChange={method=>update({method})} help="在这里说明以什么为主要标准，其他资料或办法怎样补充。"/></>}
        </section>;})}
      {aspects.length>1&&<AspectCopy
        aspects={aspects}
        sources={aspects.filter(x=>{const source=a.standards.find(s=>s.aspect_id===x.id);return source&&usable(source);})}
        description="先完成一个方面的依据，再明确选择要应用到哪些方面。"
        help="只改这里勾选的方面，应用后仍需确认这一题。"
        onApply={(sourceId,targets)=>{
          const source=a.standards.find(s=>s.aspect_id===sourceId);
          if(!source||!usable(source))return [];
          onChange({...a,standards:aspects.map(x=>targets.some(t=>t.id===x.id)?{...structuredClone(source),aspect_id:x.id}:a.standards.find(s=>s.aspect_id===x.id)||blankBasis(x.id))});
          return ['已应用到：'+joinAspectNamesForDisplay(targets.map(x=>x.label))+'。请核对后确认这一题。'];
        }}
      />}</>;
  }
  if(a.key==='C4')return <><LightText {...field('facts')} label="哪些材料或记录，分别能证明什么？" value={a.facts} onChange={facts=>onChange({...a,facts})}/>
    <Choices id="overview" title="只有概括性说明时，怎么使用？" value={a.overview} options={[["limited","只能支持一部分判断"],["insufficient","不足以支持这项判断"],["unused","本任务不采用此类说明"]]} onChange={overview=>onChange({...a,overview:overview as typeof a.overview})}/>
    {(a.overview==='limited'||a.overview==='insufficient')&&<LightText {...field('limit')} label="具体能判断到哪一步？" value={a.limit} onChange={limit=>onChange({...a,limit})}/>}</>;
  if(a.key==='C5')return <><Choices id="single-record" title="一次性记录怎么处理？" value={a.mode} options={[["all","不涉及：单次记录照常检查。",naMeanings.C5],["partial","只检查其中几个方面"],["none","本任务范围内没有一次性记录"],["other","另写处理办法"]]} onChange={mode=>onChange({...a,mode:mode as typeof a.mode})}/>
    {a.mode==='partial'&&<><Checks title="一次性记录需要检查哪些方面？" aspects={aspects} values={a.aspect_ids} onChange={aspect_ids=>onChange({...a,aspect_ids})}/><p className="bl-callout">其余方面在一次性记录中不评：{joinAspectNamesForDisplay(aspects.filter(x=>!a.aspect_ids.includes(x.id)).map(x=>x.label))||'无'}。其他对象仍按各自适用方面检查。</p></>}
    {a.mode&&a.mode!=='all'&&<LightText {...field('note')} label={a.mode==='other'?'写下处理办法':'补充说明'} optional={a.mode!=='other'} value={a.note} onChange={note=>onChange({...a,note})}/>}</>;
  if(a.key==='C6'){
    const options:[string,string,string?][]=[["exclude","不涉及：范围外记录和计划不参与判断。",naMeanings.C6],["include","纳入判断"],["background","仅作背景参考"],["conditional","有条件参与"],["partial","只让部分情况参与（在下方说明例外，其余均不参与）"]];
    return <><Choices id="outside-record" title="范围外记录和计划怎么处理？" value={a.mode} options={options} onChange={mode=>onChange({...a,mode:mode as typeof a.mode})}/>
      {a.mode&&a.mode!=='exclude'&&<><LightText {...field('note')} label={a.mode==='conditional'?'在什么条件下参与？':'补充说明'} optional={a.mode!=='conditional'} value={a.note} onChange={note=>onChange({...a,note})}/>
        <label className="bl-check"><input type="checkbox" checked={a.separate} onChange={e=>onChange({...a,separate:e.target.checked})}/>需要单独列出来说明</label><p className="bl-help-text">单独展示不等于纳入判断；计划仍需与实际发生的记录分开。</p>
        {a.diffs.map((d,i)=><section className="bl-subcard" key={d.id}><div className="bl-between"><h3>有不同处理的情况</h3>{remove('删除不同处理 '+(i+1),()=>onChange({...a,diffs:a.diffs.filter(x=>x.id!==d.id)}))}</div>
          <Pick id={'boundary-'+d.id} label="是哪种情况？" value={d.kind} options={[["outside","范围外已发生的记录"],["plan","尚未实施的计划"],["crossing","跨越范围的部分"]]} onChange={kind=>onChange({...a,diffs:a.diffs.map(x=>x.id===d.id?{...x,kind:kind as typeof d.kind}:x)})}/>
          <Pick label="怎样参与判断？" value={d.mode} options={[["exclude","不参与判断"],["include","纳入判断"],["background","仅作背景参考"],["conditional","有条件参与"]]} onChange={mode=>onChange({...a,diffs:a.diffs.map(x=>x.id===d.id?{...x,mode:mode as typeof d.mode}:x)})}/>
          <LightText label="条件或补充说明" optional={d.mode!=='conditional'} value={d.note} onChange={note=>onChange({...a,diffs:a.diffs.map(x=>x.id===d.id?{...x,note}:x)})}/>
          <label className="bl-check"><input type="checkbox" checked={d.separate} onChange={e=>onChange({...a,diffs:a.diffs.map(x=>x.id===d.id?{...x,separate:e.target.checked}:x)})}/>需要单独列出来说明</label></section>)}
        <Button variant="outline" onClick={()=>{const id=crypto.randomUUID();onChange({...a,diffs:[...a.diffs,{id,kind:'',mode:'',note:'',separate:false}]});onAdded('boundary-'+id);}}>添加不同处理</Button></>}</>;
  }
  if(a.key==='C7')return <><Choices id="time-use" title="这项任务需要时间判断吗？" value={a.mode} options={[["no","不涉及：不判断先后、持续时间或阶段",naMeanings.C7],["yes","需要判断先后、持续时间或阶段"]]} onChange={mode=>onChange({...a,mode:mode as typeof a.mode})}/>
    {(a.mode==='yes'||!a.mode&&!!(a.evidence||a.enough))&&<>{!a.mode&&<p className="bl-help-text">已保留原话中的时间要求，请先在上面确认是否需要时间判断。</p>}<LightText {...field('evidence')} label="用哪些时间记载，分别证明什么？" value={a.evidence} onChange={evidence=>onChange({...a,evidence})}/><LightText {...field('enough')} label="时间记到什么程度才够判断？" value={a.enough} onChange={enough=>onChange({...a,enough})}/><p className="bl-help-text">时间不足时怎么处理，在“信息不足时”一起说明，这里不用重复填写。</p></>}</>;
  if(a.key==='C8')return <><Choices id="record-organization" title="同一范围内的多条记录怎么查？" value={a.mode} options={[["independent","不涉及：按既定对象各自检查",naMeanings.C8],["combined","相关记录合在一起判断"],["summary","各自判断后，再作汇总"],["vary","不同方面分别处理"]]} onChange={mode=>onChange({...a,mode:mode as typeof a.mode})}/>
    {a.mode&&a.mode!=='independent'&&<LightText {...field('rule')} label="哪些记录放一起，怎样判断？" value={a.rule} onChange={rule=>onChange({...a,rule})}/>}
    <p className="bl-callout">沿用前面确定的判断对象；如果对象单位要改变，请回“对象与范围”修改。<Button variant="link" onClick={()=>onGo('C2')}>修改对象与范围</Button></p></>;
  if(a.key==='C10')return <><div className="bl-two bl-table-head"><span>结论用词</span><span>这句话具体表示什么</span></div>
    {!a.labels.length&&<p className="bl-empty">还没有结论用词。请添加你希望在结果中使用的词，并说明含义。</p>}
    {a.labels.map((x,i)=><div className="bl-row" key={x.id}><div className="bl-two bl-grow"><LightText area={false} id={'conclusion-'+x.id} label={'结论用词 '+(i+1)} placeholder="填写结论词" value={x.word} onChange={word=>onChange({...a,labels:a.labels.map(v=>v.id===x.id?{...v,word}:v)})}/>
      <LightText area={false} label={'结论含义 '+(i+1)} placeholder="填写这个词的含义" value={x.meaning} onChange={meaning=>onChange({...a,labels:a.labels.map(v=>v.id===x.id?{...v,meaning}:v)})}/></div>{remove('删除结论词 '+(i+1),()=>onChange({...a,labels:a.labels.filter(v=>v.id!==x.id)}))}</div>)}
    <Button variant="outline" onClick={()=>{const id=crypto.randomUUID();onChange({...a,labels:[...a.labels,{id,word:'',meaning:''}]});onAdded('conclusion-'+id);}}>添加一个结论词</Button>
    <LightText {...field('limit')} label="这个结果不能说明什么？" help="写清结论的适用边界，避免把局部检查理解成整体结论。" value={a.limit} onChange={limit=>onChange({...a,limit})}/><p className="bl-callout">下一题会直接使用这里的结论词，不需要再写一遍。</p></>;
  return <><h3>先写一份共同办法</h3><p className="bl-help-text">适用于以下全部方面；有不同处理时，再加少量差异。</p><div className="bl-row bl-wrap">{aspects.length?aspects.map(x=><span className="bl-chip" key={x.id}>{x.label}</span>):'尚未确定检查方面'}</div>
    <GapEditor value={a.common} onChange={common=>onChange({...a,common,aspect_ids:aspects.map(x=>x.id)})} labels={labels} confirmedScopes={confirmedScopes} onGo={onGo} prefix="common"/>
    <div className="bl-divider"/><h3>需要不同处理的情况 <small>可选</small></h3><p className="bl-help-text">没有差异的方面，沿用上面的共同办法。</p>
    {a.diffs.map((d,i)=><section className="bl-subcard" key={d.id}><div className="bl-between"><h3>差异 {i+1}</h3>{remove('删除这条差异 '+(i+1),()=>onChange({...a,diffs:a.diffs.filter(x=>x.id!==d.id)}))}</div>
      <LightText id={'gap-'+d.id} label="缺少什么，或有什么矛盾？" value={d.gap} onChange={gap=>onChange({...a,diffs:a.diffs.map(x=>x.id===d.id?{...x,gap}:x)})}/>
      <Checks title="这条差异用于哪些方面？" aspects={aspects} values={d.aspect_ids} onChange={aspect_ids=>onChange({...a,diffs:a.diffs.map(x=>x.id===d.id?{...x,aspect_ids}:x)})}/>
      <GapEditor value={d.handling} onChange={handling=>onChange({...a,diffs:a.diffs.map(x=>x.id===d.id?{...x,handling}:x)})} labels={labels} confirmedScopes={confirmedScopes} onGo={onGo} prefix={d.id}/></section>)}
    <Button variant="outline" onClick={()=>{const id=crypto.randomUUID();onChange({...a,diffs:[...a.diffs,{id,gap:'',aspect_ids:[],handling:blankGap()}]});onAdded('gap-'+id);}}>添加差异</Button>
    <details className="bl-help"><summary>按方面核对全部处理办法</summary><table className="bl-table"><thead><tr><th>检查方面</th><th>共同办法</th><th>不同处理</th></tr></thead><tbody>{aspects.map(x=><tr key={x.id}><td>{x.label}</td><td>{renderGap(a.common,labels)}</td><td>{a.diffs.filter(d=>d.aspect_ids.includes(x.id)).map(d=>d.gap+'：'+renderGap(d.handling,labels)).join('\n')||'无差异，沿用共同办法'}</td></tr>)}</tbody></table></details></>;
}
