"use client";
import {useEffect,useRef,useState} from 'react';
import type {AuthoringFormDraft,QuestionnaireItem,RegistrationScope,QuestionnaireEdit} from '@/lib/api';
import {Button} from '@/components/ui/button';
import {itemKinds,answerSignature} from './questionnaire-model';
import {useAuthoringLeaveGuard} from './use-authoring-form';
import type {QuestionActions} from './QuestionChecklist';

type Row=QuestionnaireItem&{scope:RegistrationScope;changeReason?:string};
const cls='w-full min-w-32 rounded border bg-background p-2';
export function QuestionRegistrationMatrix({draft,busy,actions,onDirty,registerSave}:{
  draft:AuthoringFormDraft;busy:boolean;actions:QuestionActions;onDirty?:(v:boolean)=>void;registerSave?:(fn:()=>Promise<boolean>)=>void;
}) {
  const light=draft.questionnaire?.authoring_profile==='b1_light/v1';
  const [rows,setRows]=useState<Row[]>([]);
  const [selected,setSelected]=useState<string[]>([]);
  const [copyFrom,setCopyFrom]=useState('');
  const [custom,setCustom]=useState('');
  const [host,setHost]=useState('');
  const [trigger,setTrigger]=useState<'add_question'|'source_ambiguity'>('add_question');
  const [removeReasons,setRemoveReasons]=useState<Record<string,string>>({});
  const all=[...(draft.registered_items||[]),...rows];
  const pendingRemoval=Object.values(removeReasons).some(Boolean);
  const dirty=rows.length>0||!!custom||pendingRemoval;
  useAuthoringLeaveGuard(dirty);
  useEffect(()=>{onDirty?.(dirty);},[dirty,onDirty]);
  const serial=useRef(0);
  function update(id:string,value:Partial<Row>) {serial.current++;setRows(prev=>prev.map(row=>row.id===id?{...row,...value}:row));}
  async function save() {
    const captured=rows;
    const existing=new Set(draft.registered_items?.map(i=>i.id));
    if(rows.some(row=>!row.label.trim()||existing.has(row.id)&&!row.changeReason?.trim()))return false;
    const newRows=rows.filter(r=>!existing.has(r.id));
    const edits:QuestionnaireEdit[]=[];
    if(newRows.length)edits.push({action:'register_items',registration_rows:newRows.map(({changeReason,...row})=>row)});
    for(const {changeReason,...row} of rows.filter(r=>existing.has(r.id)))edits.push({action:'request_item_update',registration_row:row,reason:changeReason||''});
    if(custom.trim()&&host)edits.push({action:trigger,label:custom,related_ids:[host]});
    if(!edits.length)return true;
    const customText=custom;
    const result=await actions.editQuestions(edits);
    if(result){
      const ids=result.registration_id_map||{};
      setRows(prev=>prev.filter(row=>{const sent=captured.find(r=>r.id===row.id);return !sent||answerSignature(sent)!==answerSignature(row);}).map(row=>({...row,id:ids[row.id]||row.id,
        aspect_ids:row.aspect_ids.map(id=>ids[id]||id),scenario_ids:row.scenario_ids.map(id=>ids[id]||id),field_ids:row.field_ids.map(id=>ids[id]||id),related_ids:row.related_ids.map(id=>ids[id]||id)})));
      if(host)setCustom(v=>v===customText?'':v);setSelected([]);
    }
    return !!result;
  }
  const saveRef=useRef(save);saveRef.current=save;
  const saveForLeave=useRef(async()=>true);
  saveForLeave.current=async()=>await saveRef.current()&&!(pendingRemoval||custom&&(!custom.trim()||!host));
  useEffect(()=>{registerSave?.(()=>saveForLeave.current());},[registerSave]);
  function options(kind:QuestionnaireItem['kind'],row:Row,key:'aspect_ids'|'scenario_ids'|'field_ids'|'related_ids') {
    return <select multiple aria-label={`${row.label||'空白行'} ${key==='aspect_ids'?'关联方面':key==='scenario_ids'?'关联情形':key==='field_ids'?'关联字段':'关联登记项'}`} className={cls} value={row[key]}
      onChange={e=>update(row.id,{[key]:Array.from(e.target.selectedOptions).map(o=>o.value),scope:{state:'unresolved',reason:'',impact:''}})}>
      {all.filter(i=>i.kind===kind&&i.id!==row.id).map(i=><option key={i.id} value={i.id}>{i.label||'未命名行'}</option>)}</select>;
  }
  return <details open={!draft.registered_items?.length} className="space-y-3 rounded border p-4"><summary>表格式登记方面、字段与情形</summary>
    <p>空关联表示范围尚未明确。明确选中当前集合，或说明此关联不涉及；不自动解释为全部。保存登记不批准业务回答。</p>
    <div className="overflow-x-auto"><table className="w-full border-collapse" aria-label="批量登记表"><thead><tr>{['选择','类型与名称','角色','关联方面','关联情形或字段','其他关联','范围声明'].map(v=><th className="border p-2" key={v}>{v}</th>)}</tr></thead>
      <tbody>{rows.map(row=><tr key={row.id}><td className="border p-2"><input type="checkbox" aria-label={`选择登记行 ${row.label||'空白'}`} checked={selected.includes(row.id)} onChange={e=>setSelected(prev=>e.target.checked?[...prev,row.id]:prev.filter(id=>id!==row.id))}/>
        <Button variant="ghost" onClick={()=>{serial.current++;setRows(prev=>prev.filter(r=>r.id!==row.id));}}>移除候选行</Button></td>
        <td className="space-y-2 border p-2"><select className={cls} aria-label="登记类型" value={row.kind} disabled={draft.registered_items?.some(i=>i.id===row.id)} onChange={e=>update(row.id,{kind:e.target.value as Row['kind'],roles:[],aspect_ids:[],scenario_ids:[],field_ids:[],related_ids:[],scope:{state:'unresolved',reason:'',impact:''}})}>
          {Object.entries(itemKinds).filter(([key])=>!light||key!=='aspect').map(([key,title])=><option key={key} value={key}>{title}</option>)}</select><input className={cls} aria-label="登记项名称" value={row.label} onChange={e=>update(row.id,{label:e.target.value})}/></td>
        <td className="border p-2">{row.kind==='field'&&<label><input type="checkbox" checked={row.roles?.includes('time')||false} onChange={e=>update(row.id,{roles:e.target.checked?['time']:[]})}/>时间字段</label>}
          {row.kind==='expression'&&<label><input type="checkbox" checked={row.roles?.includes('summary')||false} onChange={e=>update(row.id,{roles:e.target.checked?['summary']:[]})}/>概括性说明</label>}</td>
        <td className="border p-2">{row.kind!=='aspect'&&options('aspect',row,'aspect_ids')}</td>
        <td className="border p-2">{row.kind==='field'?options('scenario',row,'scenario_ids'):['source','relationship'].includes(row.kind)?options('field',row,'field_ids'):null}</td>
        <td className="border p-2">{options(row.kind==='representation'?'calculation':'condition',row,'related_ids')}</td>
        <td className="space-y-2 border p-2"><select className={cls} aria-label={`${row.label||'空白行'} 范围声明`} value={row.scope.state} onChange={e=>update(row.id,{scope:{...row.scope,state:e.target.value as RegistrationScope['state']}})}>
          <option value="unresolved">范围尚未明确</option><option value="selected">明确选中当前关联集合</option><option value="not_applicable">此关联确实不涉及</option></select>
          {row.scope.state==='not_applicable'&&<><textarea aria-label="关联不涉及理由" className={cls} value={row.scope.reason} onChange={e=>update(row.id,{scope:{...row.scope,reason:e.target.value}})}/>
            <textarea aria-label="关联不涉及影响范围" className={cls} value={row.scope.impact} onChange={e=>update(row.id,{scope:{...row.scope,impact:e.target.value}})}/></>}
          {draft.registered_items?.some(i=>i.id===row.id)&&<label>修改现有范围的原因<textarea className={cls} value={row.changeReason||''} onChange={e=>update(row.id,{changeReason:e.target.value})}/></label>}</td>
      </tr>)}</tbody></table></div>
    <Button variant="outline" disabled={busy} onClick={()=>{serial.current++;setRows(prev=>[...prev,{id:crypto.randomUUID(),kind:light?'field':'aspect',label:'',roles:[],aspect_ids:[],scenario_ids:[],field_ids:[],related_ids:[],scope:{state:'unresolved',reason:'',impact:''}}]);}}>添加空白登记行</Button>
    <label>复制哪一行由作者已选的关联<select className={cls} value={copyFrom} onChange={e=>setCopyFrom(e.target.value)}><option value="">请选择来源行</option>{rows.map(row=><option value={row.id} key={row.id}>{row.label||'空白行'}</option>)}</select></label>
    <Button variant="outline" disabled={busy||!copyFrom||!selected.length} onClick={()=>{const source=rows.find(r=>r.id===copyFrom);if(!source)return;serial.current++;
      setRows(prev=>prev.map(r=>selected.includes(r.id)&&r.kind===source.kind?{...r,aspect_ids:source.aspect_ids,scenario_ids:source.scenario_ids,field_ids:source.field_ids,related_ids:source.related_ids,
        scope:{state:'unresolved',reason:'',impact:''}}:r));}}>复制关联到明确选中的同类型行（仍须声明范围）</Button>
    <Button disabled={busy||!rows.length||rows.some(r=>!r.label.trim()||draft.registered_items?.some(i=>i.id===r.id)&&!r.changeReason?.trim())} onClick={()=>void save()}>保存登记表候选并展开</Button>
    <table className="w-full text-sm" aria-label="已登记关联清单"><thead><tr><th>登记项</th><th>精确关联</th><th>范围声明</th></tr></thead><tbody>{draft.registered_items?.map(i=>{
      const scope=draft.questionnaire?.registration_scopes?.[i.id];return <tr key={i.id}><td>{itemKinds[i.kind]}：{i.label}</td>
        <td>{[...i.aspect_ids,...i.scenario_ids,...i.field_ids,...i.related_ids].map(id=>all.find(v=>v.id===id)?.label).join(' → ')||'当前空关联集合'}</td>
        <td>{scope?.state==='selected'?'已明确当前集合':scope?.state==='not_applicable'?`关联不涉及：${scope.reason}；影响：${scope.impact}`:'范围待明确'}
          {(!scope||scope.state==='unresolved')&&<Button variant="outline" disabled={busy||i.kind==='field'&&!i.scenario_ids.length} onClick={()=>void actions.editQuestions([{action:'set_item_scope',item_id:i.id,registration_scope:{state:'selected',reason:'',impact:''}}])}>声明采用上列当前关联</Button>}
          {light&&i.kind==='aspect'?<p>在“检查方面”修改</p>:<><Button variant="outline" disabled={busy||rows.some(r=>r.id===i.id)} onClick={()=>{serial.current++;setRows(prev=>[...prev,{...i,scope:{state:scope?.state||'unresolved',reason:scope?.reason||'',impact:scope?.impact||''}}]);}}>编辑本行并申请范围修订</Button>
          <details><summary>申请停止检查</summary><textarea aria-label={`${i.label} 停止检查原因`} className={cls} value={removeReasons[i.id]||''} onChange={e=>setRemoveReasons(prev=>({...prev,[i.id]:e.target.value}))}/>
            <Button variant="outline" disabled={busy||!removeReasons[i.id]?.trim()} onClick={async()=>{
              const reason=removeReasons[i.id];
              if(await actions.editQuestions([{action:'request_remove',item_id:i.id,reason}]))
                setRemoveReasons(prev=>prev[i.id]===reason?{...prev,[i.id]:''}:prev);
            }}>保留原分母，申请停止检查</Button></details></>}</td></tr>;
    })}</tbody></table>
    <p>登记名称或范围需修订时，保留旧分母直到显式范围确认。</p>
    <label>补充问题的来由<select className={cls} value={trigger} onChange={e=>setTrigger(e.target.value as typeof trigger)}><option value="add_question">作者补充</option><option value="source_ambiguity">资料疑问</option></select></label>
    <label>归属登记项<select className={cls} value={host} onChange={e=>setHost(e.target.value)}><option value="">请选择</option>{draft.registered_items?.map(i=><option key={i.id} value={i.id}>{i.label}</option>)}</select></label>
    <label>补充问题<textarea className={cls} value={custom} onChange={e=>setCustom(e.target.value)}/></label>
    <Button variant="outline" disabled={busy||!custom.trim()||!host} onClick={async()=>{const text=custom;const result=await actions.editQuestions([{action:trigger,label:custom,related_ids:[host]}]);if(result)setCustom(v=>v===text?'':v);}}>保存补充问题</Button>
  </details>;
}
