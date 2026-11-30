import {coreCopy,lightSignature,type CoreKey} from '@/lib/authoring-light';
import {ApiRequestError,type AuthoringBridge,type BridgeConfirmation,type AuthoringFormApplyResult,type BridgeMaterialAuthorSpan,type BridgeMaterialDefinitionBasis,type BridgeMaterialItem} from '@/lib/api';
import type {BridgeMaterialCardProps,BridgeMaterialOriginal} from './BridgeMaterialCard';
import {bridgeColumnDocumentTypeError} from './BridgeColumnDocumentTypes';
export type BridgeStep='draft'|'generate'|'version'|'trial'|'result'|'publish';
export type BridgeSection='target'|'background'|'material'|'columns'|'labels'|'references'|'refscope';
export const bridgeSections:Record<BridgeSection,string>={target:'检查哪些记录',background:'背景记录',material:'要识别的类别',columns:'病程先整理这些要点',labels:'结果用词放在哪一类',references:'这份资料怎样用',refscope:'参考资料范围'};
export const bridgeCategoryLabels={no_concern:'正常',issue:'有问题',manual_required:'需人工'} as const;
export function bridgeRecoveryNotice(detail:{status:string;output?:unknown;output_object?:unknown;warnings?:string[]}|null) {
  if(!detail||!['failed','cancelled'].includes(detail.status)||detail.output||detail.output_object)return null;
  return detail.warnings?.find(w=>w==='正在保存已完成的部分结果，请稍后刷新。'||w==='部分结果尚未保存，请联系管理员处理。')||null;
}
export function bridgeBackgroundSources(data:AuthoringBridge) {return data.sources.filter(source=>source.background_supported!==false);}
export function bridgeTargetQuoteLines({range,unit,note}:AuthoringBridge['object_requirement']) {
  return [...new Set([range,unit,note].filter(line=>line?.trim()))];
}
export function bridgeCanUseDrugLabel(data:AuthoringBridge,sourceId:string|null|undefined) {
  return data.material_has_reference_bindings===false&&!!sourceId&&!!data.material_manual_source_ids?.includes(sourceId);
}
function bridgeUsesTargetCategory(data: AuthoringBridge,value: BridgeConfirmation) {
  const scope=data.target_scope_proposal;
  return !!scope?.target_class&&value.target.mode==='author_scope'&&value.target.scope_proposal_hash===scope.proposal_hash;
}
export function bridgeTargetCategoryPending(data: AuthoringBridge,value: BridgeConfirmation) {
  if(!bridgeUsesTargetCategory(data,value))return false;
  const choice=value.material_selection,material=data.material_proposal;
  return !choice||material?.status!=='suggested'||material.proposal_hash!==choice.proposal_hash
    ||!material.items.some(item=>item.purpose==='target'&&choice.selected_ids.includes(item.id));
}
export function bridgeTargetSamplePending(data: AuthoringBridge,value: BridgeConfirmation) {
  return bridgeUsesTargetCategory(data,value)&&value.target.sample_version_ids.some(id=>!value.target.scope_receipt_refs?.[id]);
}
export function bridgeMissing(data:AuthoringBridge,value:BridgeConfirmation,needsSampleReview=false):{section:BridgeSection;message:string}[] {
  const errors:{section:BridgeSection;message:string}[]=[];
  if(value.material_selection?.selected_ids.length){
    const proposal=data.material_proposal;
    if(!proposal||proposal.status!=='suggested'||proposal.proposal_hash!==value.material_selection.proposal_hash)errors.push({section:'material',message:'原要求、资料或记录范围已更新，请重新整理类别建议，或移除本次建议。'});
    else if(value.material_selection.selected_ids.some(id=>!proposal.items.some(item=>item.id===id)))errors.push({section:'material',message:'已选建议无法完整读回，请重新整理或移除本次建议。'});
  }
  if(bridgeTargetCategoryPending(data,value)&&!errors.some(issue=>issue.section==='material')){
    errors.push({section:'material',message:data.material_has_reference_bindings===false
      ?'请核对并采用用于检查范围的类别。':'请确认用于检查范围的类别，并为它选择资料原文。'});
  }
  if(data.reference_scope_proposal?.status&&data.reference_scope_proposal.status!=='suggested'&&!value.reference_scope)errors.push({section:'refscope',message:'请勾选需要参考的原文内容，也可以请助手建议。'});
  if(value.reference_scope){
    const proposal=data.reference_scope_proposal;
    if(!proposal||proposal.proposal_hash!==value.reference_scope.proposal_hash)errors.push({section:'refscope',message:'资料或判断方法已更新，请查看原文后重新确认参考范围。'});
    else if(value.reference_scope.by_aspect?Object.entries(proposal.aspect_files||{}).some(([aid,files])=>files.some(fid=>!proposal.entries.some(e=>e.file_id===fid&&value.reference_scope!.by_aspect?.[aid]?.includes(e.id)))):proposal.entries.some(e=>!proposal.entries.some(row=>row.file_id===e.file_id&&value.reference_scope!.selected_ids.includes(row.id))))errors.push({section:'refscope',message:'每个方面使用的资料请至少选择一处内容。'});
  }
  const scope=data.target_scope_proposal;
  if(scope?.status==='unsupported')errors.push({section:'target',message:'请手动选择与你的原话一致的范围，或修改检查范围。'});
  else if(value.target.mode!=='author_scope'||!value.target.source_id||!value.target.scope_proposal_hash)errors.push({section:'target',message:data.target_manual_options?.length?'请采用与你要求一致的检查范围，也可以按原话手动选择。':'请先理解检查范围，再采用与你要求一致的范围。'});
  else if(!scope||scope.proposal_hash!==value.target.scope_proposal_hash||scope.source_id!==value.target.source_id)errors.push({section:'target',message:'检查范围或材料已变化，请重新理解并采用范围。'});
  else if(value.object_unit!=='source_row')errors.push({section:'target',message:'请点“采用这个范围”，确认每条记录分别判断。'});
  else if(!value.target.sample_version_ids.length)errors.push({section:'target',message:'请选择一份真实样例，看看会检查哪些记录。'});
  else if((needsSampleReview||bridgeTargetSamplePending(data,value))&&!bridgeTargetCategoryPending(data,value))errors.push({section:'target',message:'请打开样例，看看这次会检查哪些记录。'});
  if(value.background_source_ids===null||value.background_source_ids.some(id=>!bridgeBackgroundSources(data).some(source=>source.id===id)))errors.push({section:'background',message:'请选择记录类别，或明确选择“不额外参考其他记录”。'});
  if(value.columns===null)errors.push({section:'columns',message:'请核对病程栏目；也可以删除全部栏目。'});
  else{
    const invalid=value.columns.map(column=>bridgeColumnDocumentTypeError(data,value.target.source_id,column.document_types)).find(Boolean);
    if(invalid)errors.push({section:'columns',message:invalid});
  }
  const missing=data.labels.filter(l=>!value.label_categories[l.id]);
  if(missing.length)errors.push({section:'labels',message:`还有 ${missing.length} 个结论词没归类。`});
  for(const q of data.reference_questions)if(!value.reference_roles.some(r=>r.file_id===q.file_id&&r.aspect_id===q.aspect_id)){
    if(!errors.some(e=>e.section==='references'))errors.push({section:'references',message:`请说明《${q.name}》在“${q.aspect_label}”中怎样使用。`});
  }
  return errors;
}
export function bridgeBackgroundPending(data:AuthoringBridge,value:BridgeConfirmation) {
  const previous=data.confirmation;
  return value.background_source_ids===null&&!!previous&&previous.background_source_ids!==null
    &&(previous.checkpoint_id!==value.checkpoint_id
      ||previous.background_source_ids.some(id=>!bridgeBackgroundSources(data).some(source=>source.id===id)));
}
export function bridgeBackground(data:AuthoringBridge,value:BridgeConfirmation) {
  if(value.background_source_ids===null||value.background_source_ids.some(id=>!bridgeBackgroundSources(data).some(source=>source.id===id)))return '参考记录待确认，请对照材料要求核对。';
  const labels=value.background_source_ids?.map(id=>data.sources.find(s=>s.id===id)?.label||'所选记录').join('、');
  return labels?(value.background_mode==='author_relevant'?`按你的要求挑相关的：${labels}。`:`同一病历的全部${labels}作为参考背景。`):'不额外参考其他记录。';
}
function previewColumnText(value:BridgeConfirmation) {
  return value.columns?.map(({id,title,purpose})=>({id,title,purpose}));
}
export function bridgeScopeReceiptBinding(value:BridgeConfirmation) {
  return lightSignature({checkpoint_id:value.checkpoint_id,capabilities_hash:value.capabilities_hash,
    target:{source_id:value.target.source_id,mode:value.target.mode,scope_proposal_hash:value.target.scope_proposal_hash},
    material_selection:value.material_selection,reference_scope:value.reference_scope,reference_roles:value.reference_roles,
    background_source_ids:value.background_source_ids,background_mode:value.background_mode,
    column_text:previewColumnText(value),label_categories:value.label_categories});
}
export function bridgePreviewIdentity(data:AuthoringBridge,value:BridgeConfirmation) {
  return lightSignature({source_revision:data.source_revision,checkpoint_id:data.checkpoint_id,
    choices:bridgeScopeReceiptBinding(value),samples:value.target.sample_version_ids,
    target_proposal:data.target_scope_proposal?.proposal_hash,material_proposal:data.material_proposal,
    reference_proposal:data.reference_scope_proposal?.proposal_hash});
}
export function bridgeRetainScopeReceipts(previous:BridgeConfirmation|null,next:BridgeConfirmation):BridgeConfirmation {
  if(!next.target.scope_receipt_refs)return next;
  const refs=previous&&bridgeScopeReceiptBinding(previous)===bridgeScopeReceiptBinding(next)
    ?Object.fromEntries(Object.entries(next.target.scope_receipt_refs).filter(([id])=>next.target.sample_version_ids.includes(id))):{};
  const target={...next.target};if(Object.keys(refs).length)target.scope_receipt_refs=refs;else delete target.scope_receipt_refs;
  return {...next,target};
}
export function bridgeSampleRecheckReason(before:BridgeConfirmation,next:BridgeConfirmation) {
  if(lightSignature(before.background_source_ids)!==lightSignature(next.background_source_ids)||before.background_mode!==next.background_mode)
    return '参考背景已更新，已采用的范围保持。请用样例核对更新后的背景。';
  if(lightSignature(previewColumnText(before))!==lightSignature(previewColumnText(next)))
    return '栏目已更新。已采用的范围保持，请再查看样例。';
  if(lightSignature(before.label_categories)!==lightSignature(next.label_categories))
    return '结果用词归类已更新。已采用的范围保持，请再查看样例。';
  return '所选类别或资料已更新。已采用的范围保持，请再查看样例。';
}
export function bridgeMaterialChange(before:BridgeConfirmation|null,next:BridgeConfirmation,items:BridgeMaterialItem[]|undefined) {
  if(!before)return null;
  if(before.checkpoint_id!==next.checkpoint_id||before.capabilities_hash!==next.capabilities_hash)
    return '检查要求或可用记录已更新';
  const scope=({source_id,mode,scope_proposal_hash,exact_names}:BridgeConfirmation['target'])=>({source_id,mode,scope_proposal_hash,exact_names});
  if(lightSignature(scope(before.target))!==lightSignature(scope(next.target)))return '已采用的检查范围有变化';
  if(lightSignature(before.reference_scope)!==lightSignature(next.reference_scope))return '勾选的参考资料原文有变化';
  if(lightSignature(before.background_source_ids)!==lightSignature(next.background_source_ids)
    &&items?.some(item=>item.purpose!=='target'&&item.source_ids.some(id=>!next.background_source_ids?.includes(id)
    &&!(item.definition_basis==='author_definition'&&next.target.mode&&id===next.target.source_id))))
    return '已取消类别使用的参考记录';
  return null;
}
export function bridgeTargetProgress(data:AuthoringBridge,value:BridgeConfirmation) {
  const scope=data.target_scope_proposal,target=value.target;
  if(scope?.status!=='suggested'||target.mode!=='author_scope'||scope.proposal_hash!==target.scope_proposal_hash||scope.source_id!==target.source_id||value.object_unit!=='source_row')
    return '待选择';
  if(bridgeTargetCategoryPending(data,value))return '范围已采用 · 待核对类别';
  if(!target.sample_version_ids.length)return '范围已采用 · 待选样例';
  if(bridgeTargetSamplePending(data,value))return '范围已采用 · 待看样例';
  return '已备好';
}
export function bridgeMaterialOriginal(span:BridgeMaterialAuthorSpan):BridgeMaterialOriginal {
  const key=Object.keys(coreCopy).find(key=>span.key===key||span.key.startsWith(`${key}:`)||span.key.startsWith(`${key}.`)) as CoreKey|undefined;
  return {text:span.quote,label:key?coreCopy[key].title:'已确认的补充原文',...(key?{editKey:key}:{})};
}
const materialAspectBindingIssue='适用检查方面未与作者原句正确对应，请重新整理。';
const materialAspectBindingAction='请在相关检查方面的判断方法中写明这个类别，再重新整理建议。';

export function bridgeMaterialView(data:AuthoringBridge,value:BridgeConfirmation):Pick<BridgeMaterialCardProps,'status'|'entries'|'originals'|'gaps'|'selectedIds'|'hasChoice'>|null {
  const proposal=data.material_proposal;if(!proposal&&!value.material_selection)return null;
  const choice=value.material_selection;
  const stale=proposal?.status==='outdated'||!proposal&&!!choice;
  const currentChoice=!!choice&&proposal?.status==='suggested'&&choice.proposal_hash===proposal.proposal_hash;
  const originals=(proposal?.items||[]).flatMap(item=>item.author_spans).concat((proposal?.gaps||[]).flatMap(gap=>gap.author_spans));
  const unique=new Map(originals.map(span=>[`${span.key}:${span.text_hash}`,span]));
  const spanKey=(span:BridgeMaterialAuthorSpan)=>JSON.stringify([span.key,span.text_hash,span.quote]);
  const sharedCounts=new Map<string,number>();
  for(const item of proposal?.items||[])for(const key of new Set(item.author_spans.map(spanKey)))sharedCounts.set(key,(sharedCounts.get(key)||0)+1);
  return {status:stale?'outdated':proposal?.status||'not_suggested',hasChoice:currentChoice,
    selectedIds:currentChoice?choice!.selected_ids:[],originals:[...unique.values()].map(bridgeMaterialOriginal),
    gaps:(proposal?.gaps||[]).map(gap=>{
      const bindingIssue=gap.message===materialAspectBindingIssue;
      const hasRelatedSuggestion=bindingIssue&&proposal?.status==='suggested'&&gap.author_spans.length===1
        &&proposal.items.some(item=>item.purpose==='target'&&item.author_spans.some(span=>spanKey(span)===spanKey(gap.author_spans[0])));
      const message=hasRelatedSuggestion
        ?'这段原话已有可采用的类别。还需要其他类别时，可以手动填写。'
        :bindingIssue?materialAspectBindingAction:gap.message;
      return {id:gap.id,message,hasRelatedSuggestion,originals:gap.author_spans.map(bridgeMaterialOriginal)};
    }),
    entries:(proposal?.items||[]).map(item=>({id:item.id,kind:item.kind,...(item.purpose?{purpose:item.purpose}:{}),title:item.class_name||item.title,definition:item.definition,definitionBasis:item.definition_basis,
      sources:item.source_labels,aspects:item.aspect_ids.flatMap(id=>{const aspect=data.aspects.find(a=>a.id===id);return aspect?[aspect.label]:[];}),
      originals:item.author_spans.map(span=>({...bridgeMaterialOriginal(span),...((sharedCounts.get(spanKey(span))||0)>1?{shared:true}:{})})),references:item.guidelines.map(guideline=>({title:guideline.document_name,location:`${guideline.title}${guideline.pages.length?` · 第 ${guideline.pages.join('、')} 页`:''}`,text:data.reference_scope_proposal?.entries.find(entry=>entry.id===guideline.id)?.text||''})),
    }))};
}
export const BRIDGE_ADMIN_TRIAL_ONLY='capability_admin_trial_only';

export function bridgeError(error:unknown,materialBasis?:BridgeMaterialDefinitionBasis,
  fallback='操作未完成，草稿和选择已保留，请稍后重试。') {
  if(error instanceof ApiRequestError){
    if(error.status===410)return '生成准备已过期，请重新查看后生成。你的选择已保留。';
    if(error.status===403)return '你目前没有执行这项操作的权限。草稿和选择已保留，请重新核对所选材料。';
    const code=error.error_code||error.detail||error.message;
    if(code==='bridge_manual_material_invalid'&&materialBasis){
      const issues=(error.raw_detail as {issues?:{reason_code?:string}[]}|null)?.issues;
      const messages=new Map([
        ['class_not_in_quote','类别名称要出现在引用的原句中。'],
        ['author_key_invalid','请重新选择类别原话来自哪里。'],
        ['author_quote_invalid','请逐字引用一段能唯一找到的原句。'],
        ['aspect_binding_invalid','请核对类别适用的检查方面。'],
        ['source_not_available',materialBasis==='drug_label'?'请选择可以按说明书核实类别的记录。':'请从已采用的检查范围或参考记录中选择。'],
        ['source_binding_mismatch','所选记录的说明书核实方式不同，请只选一种记录类别。'],
        ['target_binding_invalid','检查范围已变化，请核对用于检查范围的类别。'],
        ['definition_basis_not_available','参考资料已变化，请重新查看本页后确认。'],
      ]);
      const message=Array.isArray(issues)?issues.map(issue=>messages.get(issue?.reason_code??'')).find(Boolean):undefined;
      return message??'请核对类别原话、检查方面、记录和识别方式。';
    }
    if(code==='bridge_material_suggestion_failed'){
      const detail=error.raw_detail as {issues?:unknown;model_calls_used?:unknown}|null;
      const guide=detail?.model_calls_used===0?'这次没能整理类别，请按原要求手动填写类别':'助手这次没能给出建议，请按原要求手动填写类别';
      // Match ISSUE_MESSAGES and SAFE_FIELDS in authoring_material_preparation.py.
      const messages=new Set([
        '类别名称未与引用的作者原句正确对应，请重新整理。',
        '参考记录未从本次可选范围中完整选择，请重新整理。',
        '资料出处未从已确认的原文条目中完整选择，请重新整理。',
        '有参考资料时，请选择已确认的资料原文。仅在没有参考资料时可单独使用药品说明书或作者定义。',
        materialAspectBindingIssue,
        '作者原文的位置未正确对应，请重新整理。',
        '引用的作者原句无法逐字唯一对应，请重新整理。',
        '当前检查范围需要确认一个有原文出处的类别，请手动填写或重新整理。',
        '类别建议内容不完整或包含不支持的内容，请按原要求重新整理。',
      ]);
      const fields=new Set(['items','gaps','kind','definition_quote','author_quote','key','quote','purpose',
        'aspect_ids','source_ids','guideline_ids','definition_basis','class_name','message','content']);
      const issues=detail?.issues;
      if((detail?.model_calls_used===0||detail?.model_calls_used===1||detail?.model_calls_used===2)&&Array.isArray(issues)&&issues.length>0&&issues.length<=2000&&issues.every(value=>{
        if(!value||typeof value!=='object'||Array.isArray(value))return false;
        const item=value as Record<string,unknown>;
        return Object.keys(item).sort().join(',')==='field,item,message,reason_code'
          &&(item.item===null||Number.isInteger(item.item)&&Number(item.item)>=1&&Number(item.item)<=200)
          &&Array.isArray(item.field)&&item.field.length>0&&item.field.length<=6&&item.field.every(part=>typeof part==='string'?fields.has(part):Number.isInteger(part)&&Number(part)>=0&&Number(part)<1000)
          &&typeof item.reason_code==='string'&&/^(schema_[a-z_]+|author_key_invalid|author_quote_invalid|aspect_binding_invalid|class_not_in_quote|source_not_available|guideline_not_confirmed|source_binding_mismatch|duplicate_item|target_binding_required|target_binding_invalid|definition_basis_not_available|guideline_basis_conflict)$/.test(item.reason_code)
          &&typeof item.message==='string'&&messages.has(item.message);
      })){
        const reasons=issues.map(value=>{
          const label=value.item===null?'整理结果':`第 ${value.item} 项`;
          const message=value.message===materialAspectBindingIssue?materialAspectBindingAction:value.message;
          return `${label}：${message.replace(/。+$/u,'')}`;
        }).join('；');
        return `${guide}：${reasons}。`;
      }
      return `${guide}。`;
    }
    const blocking=(error.raw_detail as {blocking?:unknown}|null)?.blocking;
    if(Array.isArray(blocking)&&blocking.includes('material_block_unavailable:record.original_pages'))return '这类检查需要的病历读取能力还没有对普通成员开放，请联系管理员。草稿和选择已保留。';
    if(Array.isArray(blocking)&&blocking.some(b=>typeof b==='string'&&/^(material_block_unavailable|packet_v2_capability_unavailable):[a-z0-9_./]+$/.test(b)))return '这类检查需要的能力暂未开放，请联系管理员。草稿和选择已保留。';
    const messages:Record<string,string>={
      [BRIDGE_ADMIN_TRIAL_ONLY]:'这类病历检查能力目前只开放给管理员试用，你可以先保存草稿，请管理员生成版本。',
      bridge_source_descriptor_unavailable:'当前来源还没有可核准的逐条记录描述，草稿已保留。',
      bridge_runtime_unavailable:'当前还不能生成试跑版本，草稿和选择已保留。请联系管理员处理。',
      bridge_runtime_profile_unavailable:'当前还不能生成试跑版本，草稿和选择已保留。请联系管理员处理。',
      bridge_source_unsupported:'这类材料还不能按你要求的单位逐条检查。草稿已保留。',
      bridge_narrative_scope_unavailable:'暂时无法确认哪些病程文字能用于整理。草稿已保留，请联系管理员处理。',
      bridge_checkpoint_required:'检查要求已修改。请先保存完整草稿，再生成新版本。',
      bridge_source_changed:'选用的材料已经变化，请重新查看后再生成。你的选择已保留。',
      bridge_target_scope_required:'请先理解检查范围，再采用与你要求一致的范围。',
      bridge_target_required:'请选择检查哪些记录，并确认每条记录分别判断。',
      bridge_target_scope_changed:'检查范围或材料已变化，请重新理解并采用范围。',
      bridge_target_scope_unsupported:'暂时无法按这段要求选择记录，请修改检查范围后重新理解。',
      bridge_target_suggestion_failed:'助手这次没能给出建议。请按原话手动选择检查范围。',
      bridge_reference_scope_changed:'参考资料或判断方法已更新，请查看原文后重新确认参考范围。',
      bridge_reference_scope_required:'每份使用的资料请至少选择一处内容。',
      bridge_reference_suggestion_failed:'助手这次没能给出建议，请按需勾选',
      bridge_sample_changed:'选用的样例已经变化，请重新查看后再生成。你的选择已保留。',
      bridge_revision_conflict:'这些选择已在其他页面修改，请重新查看。本页选择仍保留。',
      form_revision_conflict:'草稿已在其他页面修改，请重新查看。本页选择仍保留。',
      bridge_prepare_required:'检查要求或选择已修改，请重新查看后生成。',
      form_source_changed:'检查要求或选择已修改，请重新查看后生成。',
      questionnaire_runtime_not_open:'当前还不能保存这次试跑的关联，结果仍保留。请联系管理员处理。',
    };
    if(messages[code])return messages[code];
    const detail=error.raw_detail as {message?:unknown}|null;
    const text=detail?.message;
    if(code==='workspace_calculation_frequency_invalid'&&typeof text==='string'
      && /^(?:第 [0-9]+ 行(?:应填写“频次=非负次数”|与第 [0-9]+ 行频次重复，请保留有效的一行)。)+$/.test(text))return text;
    if(typeof text==='string'&&text.length<=240&&/[\u3400-\u9fff]/.test(text)&&!/[\r\n]|[a-z][a-z0-9]+_[a-z0-9_]+|Traceback|https?:\/\//i.test(text))return text;
  }
  return fallback;
}
export function bridgeRequiresRefresh(error:unknown) {
  return error instanceof ApiRequestError&&(error.status===410||error.status===409||['bridge_source_changed','bridge_target_scope_changed','bridge_sample_changed','bridge_reference_changed','bridge_reference_scope_changed'].includes(error.error_code||''));
}
export function bridgeStepFromUrl():BridgeStep {
  if(typeof window==='undefined')return 'draft';
  const value=new URL(window.location.href).searchParams.get('bridge_step');
  return ['draft','generate','version','trial','result','publish'].includes(value||'')?value as BridgeStep:'draft';
}
export function setBridgeUrl(step:BridgeStep,version?:AuthoringFormApplyResult|null,runId?:string|null) {
  const url=new URL(window.location.href);url.searchParams.set('bridge_step',step);
  if(version)url.searchParams.set('bridge_version',version.version_id);else url.searchParams.delete('bridge_version');
  if(runId)url.searchParams.set('bridge_run',runId);else url.searchParams.delete('bridge_run');
  window.history.replaceState(window.history.state,'',url);
}
export function focusBridgeSection(section:BridgeSection) {
  const target=document.getElementById(`bridge-${section}`);target?.focus();target?.scrollIntoView?.({block:'start',behavior:window.matchMedia?.('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});
}

/** Reuse unchanged author edits when a new complete checkpoint replaces the old one.
 * This only proposes UI choices; the server validates their anchors, ACL and content on save/generate.
 * Comparisons are exact author fields, never clinical text interpretation or runtime inference.
 */
export function rebaseBridgeChoices(data:AuthoringBridge,draft:import('@/lib/api').AuthoringFormDraft):BridgeConfirmation {
  const previous=data.confirmation,next=structuredClone(data.suggestions);
  // A server proposal is only a suggestion. Adoption is an explicit author action.
  next.target={...next.target,mode:null,exact_names:[],sample_version_ids:[...(previous?.target.sample_version_ids||next.target.sample_version_ids)]};
  delete next.target.scope_proposal_hash;delete next.target.scope_receipt_refs;next.object_unit=null;
  // A new proposal is not permission to remap a saved range. Keep its anchor
  // until the author explicitly reviews and adopts the new originals.
  delete next.reference_scope;
  if(previous?.reference_scope)next.reference_scope=structuredClone(previous.reference_scope);
  if(previous?.material_selection?.selected_ids.length)next.material_selection=structuredClone(previous.material_selection);
  if(!previous)return next;
  if(previous.background_source_ids?.some(id=>!bridgeBackgroundSources(data).some(source=>source.id===id)))next.background_source_ids=null;
  const old=draft.authoring_checkpoints?.find(c=>c.checkpoint_id===previous.checkpoint_id);
  const current=draft.authoring_checkpoints?.find(c=>c.checkpoint_id===next.checkpoint_id)||draft.authoring_checkpoint;
  if(!old?.core_rules||!current?.core_rules)return next;
  const answer=(checkpoint:NonNullable<typeof current>,key:import('@/lib/authoring-light').CoreKey)=>checkpoint.core_rules?.find(r=>r.key===key)?.effective_answer||checkpoint.core_rules?.find(r=>r.key===key)?.core_answer;
  const same=(a:unknown,b:unknown)=>lightSignature(a)===lightSignature(b);
  const sameMaterials=same(answer(old,'C4'),answer(current,'C4'));
  if(!sameMaterials)next.background_source_ids=null;
  if(previous.capabilities_hash!==next.capabilities_hash)return next;
  if(answer(old,'C2')?.key==='C2'&&answer(current,'C2')?.key==='C2'&&same(answer(old,'C2'),answer(current,'C2'))&&data.sources.some(s=>s.id===previous.target.source_id&&s.target_supported)){
    const scope=data.target_scope_proposal;
    if(previous.target.mode==='author_scope'&&scope?.status==='suggested'&&scope.proposal_hash===previous.target.scope_proposal_hash&&scope.source_id===previous.target.source_id){next.target=structuredClone(previous.target);next.object_unit=previous.object_unit;}
    if(sameMaterials)next.background_source_ids=previous.background_source_ids?.every(id=>bridgeBackgroundSources(data).some(s=>s.id===id))?structuredClone(previous.background_source_ids):null;
  }
  const oldLabels=answer(old,'C10'),newLabels=answer(current,'C10');
  if(oldLabels?.key==='C10'&&newLabels?.key==='C10')for(const label of newLabels.labels){
    if(same(oldLabels.labels.find(l=>l.id===label.id),label)&&previous.label_categories[label.id])next.label_categories[label.id]=previous.label_categories[label.id];
  }
  const oldAspects=answer(old,'C1'),newAspects=answer(current,'C1'),oldStandards=answer(old,'C3'),newStandards=answer(current,'C3');
  const referenced=(checkpoint:NonNullable<typeof current>,aspectId:string)=>{
    const standards=answer(checkpoint,'C3');const ids=standards?.key==='C3'?standards.standards.find(s=>s.aspect_id===aspectId)?.file_ids||[]:[];
    return (checkpoint.reference_bindings||[]).filter(r=>ids.includes(String(r.file_id))).sort((a,b)=>String(a.file_id).localeCompare(String(b.file_id)));
  };
  const sameJudgement=new Set(data.aspects.filter(a=>oldAspects?.key==='C1'&&newAspects?.key==='C1'&&oldStandards?.key==='C3'&&newStandards?.key==='C3'
    &&oldAspects.aspects.some(x=>x.id===a.id)&&newAspects.aspects.some(x=>x.id===a.id)
    &&same(oldAspects.aspects.find(x=>x.id===a.id),newAspects.aspects.find(x=>x.id===a.id))
    &&same(oldStandards.standards.find(x=>x.aspect_id===a.id),newStandards.standards.find(x=>x.aspect_id===a.id))
    &&same(referenced(old,a.id),referenced(current,a.id))).map(a=>a.id));
  const unchanged=new Set([...sameJudgement].filter(()=>sameMaterials));
  if(sameMaterials){
    if(previous.background_mode)next.background_mode=previous.background_mode;else delete next.background_mode;
  }
  if(previous.columns?.length===0)next.columns=[];
  else if(previous.columns){
    const retained=previous.columns.flatMap(c=>{const ids=c.aspect_ids.filter(id=>unchanged.has(id));return ids.length?[{...structuredClone(c),aspect_ids:ids}]:[];});
    const used=new Set(retained.map(c=>c.id));
    const proposed=(next.columns||[]).filter(c=>c.aspect_ids.some(id=>!unchanged.has(id))).map(c=>{let id=c.id;let suffix=0;while(used.has(id))id=`${c.id}-${++suffix}`;used.add(id);return {...c,id};});
    next.columns=[...retained,...proposed];
  }
  next.reference_roles=previous.reference_roles.filter(r=>sameJudgement.has(r.aspect_id)&&data.reference_questions.some(q=>q.aspect_id===r.aspect_id&&q.file_id===r.file_id));
  return bridgeRetainScopeReceipts(previous,next);
}

/** Historical versions always describe their own frozen range. */
export function bridgeTargetSummary(confirmation:BridgeConfirmation,summary:{target_description?:string}) {
  if(confirmation.target.mode==='author_scope')return summary.target_description||'按本版已确认的检查范围';
  return confirmation.target.mode==='all'?'这一类记录全部检查':confirmation.target.exact_names.join('、')||'未保存检查范围';
}
