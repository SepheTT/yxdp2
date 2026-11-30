import type { AuthoringQuestion } from './api';

export type CoreKey = 'C1'|'C2'|'C3'|'C4'|'C5'|'C6'|'C7'|'C8'|'C9'|'C10';
export type Topic = 'T1'|'T2'|'T3'|'T4'|'T5'|'T6'|'T7'|'T8';
type Common = {advanced_question_ids: string[]};
export type Aspect = {id:string;label:string};
export type PackageChoice = {adapter:string;sections:string[]};
/** A reference package this environment can look objects up in; wording comes from its adapter. */
export type ReferencePackage = {key:string;label:string;mode_label:string;sections:string[]};
export type Basis = {aspect_id:string;mode:''|'reference'|'input'|'own'|'combined'|'package';parts:('reference'|'input'|'own'|'package')[];file_ids:string[];method:string;note:string;package?:PackageChoice};
export type BoundaryDifference = {id:string;kind:''|'outside'|'plan'|'crossing';mode:''|'exclude'|'include'|'background'|'conditional';note:string;separate:boolean};
export type GapRule = {mode:''|'continue'|'uncertain'|'conditional'|'excluded'|'other';label_id:string;condition:string;ref:''|'C2'|'C5'|'C6'|'C8'};
export type GapDifference = {id:string;gap:string;aspect_ids:string[];handling:GapRule};
export type CoreAnswer = Common & (
  {key:'C1';aspects:Aspect[]} | {key:'C2';range:string;unit:string;note:string} |
  {key:'C3';standards:Basis[]} | {key:'C4';facts:string;overview:''|'limited'|'insufficient'|'unused';limit:string} |
  {key:'C5';mode:''|'all'|'partial'|'none'|'other';aspect_ids:string[];note:string} |
  {key:'C6';mode:''|'exclude'|'include'|'background'|'conditional'|'partial';note:string;separate:boolean;diffs:BoundaryDifference[]} |
  {key:'C7';mode:''|'no'|'yes';evidence:string;enough:string} |
  {key:'C8';mode:''|'independent'|'combined'|'summary'|'vary';rule:string} |
  {key:'C9';aspect_ids:string[];common:GapRule;diffs:GapDifference[]} |
  {key:'C10';labels:{id:string;word:string;meaning:string}[];limit:string}
);
export type CoreQuestion = AuthoringQuestion & {key:CoreKey;title:string;core_answer:CoreAnswer;errors:{field:string;message:string}[];stale_reason:string;
  default_readback?:string;using_general_default?:boolean;suggested_basis_source?:string;
  confirmation?:NonNullable<AuthoringQuestion['confirmation']>&{core_answer?:CoreAnswer} | null};
export type SupplementQuestion = AuthoringQuestion & {topic:Topic;title:string;text:string};
export type MethodReference = {file_id:string;name:string;version:string;version_label:string;category:string};
export const coreOrder: CoreKey[] = ['C1','C2','C3','C4','C5','C6','C7','C8','C10','C9'];
export const coreCopy: Record<CoreKey,{title:string;question:string;why:string;hint:string}> = {
  C1:{title:'检查方面',question:'这次要检查什么？',why:'先说清要查的事，系统才不会漏查或多查。',hint:'本次检查【方面甲】、【方面乙】。每个名称只写一种要检查的事情。'},
  C2:{title:'对象与范围',question:'检查哪些记录，按什么单位判断？',why:'同一份材料里可能有多个对象，需要分清每个结论说的是谁。',hint:'在【范围】内，以【对象单位】分别判断；【特殊对象】按【办法】处理。'},
  C3:{title:'判断标准',question:'每个方面按什么标准判断？',why:'把主要标准说清楚，具体细节可以以后再补。',hint:'使用资料：按【选定资料】中与【当前对象】对应的规定核对【方面】。\n使用记录中的标准：把【待核内容】与【同条目对应的标准】比较。\n自己写标准：【条件】成立时采用【结论词】；其余情形按【办法】。'},
  C4:{title:'判断所用记录',question:'哪些记录能支持判断？',why:'“写了什么”和“实际发生了什么”可能不同，需要说明各类记录能证明什么。',hint:'【材料甲】用于确认【事实】；仅有【概括说明】时，只能支持【判断范围】。'},
  C5:{title:'一次性记录',question:'一次性记录要怎么查？',why:'有些方面单次也要查，有些只有多次或持续发生时才适用。',hint:'一次性记录检查【方面集合】；其他已选方面在此情形下【处理】。'},
  C6:{title:'范围外与计划',question:'范围外的记录和计划怎么算？',why:'先分清哪些参与本次判断，避免把未发生的计划当成已发生的事实。',hint:'【边界情形】在本任务中【怎样参与】；其中【部分】另按【办法】。'},
  C7:{title:'时间与先后',question:'需要判断先后或持续多久吗？',why:'不同日期可能代表不同事件，不能只看哪个时间更早。',hint:'用【时间记载】表示【事件或区间】；判断【关系】至少需要【证据程度】。'},
  C8:{title:'多条记录',question:'多条记录要放在一起看吗？',why:'分开看与合在一起看，可能会得出不同结论。',hint:'【这些记录】在【方面】合看；判断单位沿用【前面确定的对象】，其他方面【办法】。'},
  C10:{title:'结果用词',question:'结果用什么词，表示什么？',why:'说清每个结论的含义，读结果的人才不会理解过头。',hint:'【结论词甲】表示【含义】；本任务只回答【范围】，不能据此推出【其他判断】。'},
  C9:{title:'信息不足时',question:'信息不全或有矛盾时怎么办？',why:'缺少一项信息不一定影响所有检查；还能继续判断，也不代表结果正常。',hint:'【缺口】不影响【方面甲】需要的事实，该方面继续检查；【方面乙】的处理为【办法】。\n如果本任务检查的就是【记录要求】，核查后未满足要求时使用【作者的结论词】。'},
};
export const topics: Record<Topic,string> = {T1:'特殊对象与范围',T2:'判断条件与例外',T3:'材料与时间细节',T4:'记录合并与计算',T5:'不同说法与冲突',T6:'特定信息不足的情况',T7:'标准与用词说明',T8:'结果栏目与排序'};
export const naMeanings:Partial<Record<CoreKey,string>> = {
  C5:'单次记录不需要另外一套办法；范围内记录均按已选方面照常检查。',
  C6:'只检查前面选定范围内的记录；范围外记录、未实施计划和跨界部分不参与本次判断。',
  C7:'不判断先后、持续时间或阶段变化；日期仅用于识别和展示。',
  C8:'按前面确定的判断单位各自检查，不另作跨对象合并或汇总。',
};
export const platformCopy = [
  ['出处可以查到','保留原文、位置、版本与整理过程；换算或合并不覆盖原始记录。'],
  ['没读到与没记载分开','分别说明尚未读取、没有记载、看不清和记录矛盾，不相互替代。'],
  ['每项检查都有交代','列出已检查、未检查及不适用的部分；不适用需要有实际范围和记录支持。'],
  ['系统中断不当成检查结论','系统未完成的部分单独标明；已经完成的其他结果仍保留。'],
  ['核对提醒与检查结论分开','出处不足等核对提示单独显示，不自动把检查结论改成正常或需人工。'],
  ['只使用有权查看、对应正确的资料','核对资料权限、版本和所对应的记录；无权使用资料、认错记录或超出约定范围的内容不采纳。'],
  ['保留结果的适用限制','部分完成时会说明未完成部分，不能把局部结果说成全部检查完成。'],
];
export const generalNotice = '此项按通常的判断方法处理（尚未补充院内要求）';
export const blankBasis = (aspect_id:string):Basis => ({aspect_id,mode:'',parts:[],file_ids:[],method:'',note:''});
export const blankGap = ():GapRule => ({mode:'',label_id:'',condition:'',ref:''});
export function blankCore(key:CoreKey):CoreAnswer {
  const base={advanced_question_ids:[]};
  switch(key){
    case 'C1':return {...base,key,aspects:[]};case 'C2':return {...base,key,range:'',unit:'',note:''};
    case 'C3':return {...base,key,standards:[]};case 'C4':return {...base,key,facts:'',overview:'',limit:''};
    case 'C5':return {...base,key,mode:'',aspect_ids:[],note:''};case 'C6':return {...base,key,mode:'',note:'',separate:false,diffs:[]};
    case 'C7':return {...base,key,mode:'',evidence:'',enough:''};case 'C8':return {...base,key,mode:'',rule:''};
    case 'C9':return {...base,key,aspect_ids:[],common:blankGap(),diffs:[]};case 'C10':return {...base,key,labels:[],limit:''};
  }
}
export function lightSignature(value:unknown):string {
  const ordered=(v:any):any=>Array.isArray(v)?v.map(ordered):v&&typeof v==='object'?Object.fromEntries(Object.entries(v).sort(([a],[b])=>a.localeCompare(b)).map(([k,x])=>[k,ordered(x)])):v;
  return JSON.stringify(ordered(value));
}
export function lightStatus(status?:string,edited=false) {return edited?(status?.startsWith('confirmed')||status==='stale'?'需要重新确认':'待填写'):status==='confirmed_not_applicable'?'不涉及':status?.startsWith('confirmed')?'已确认':status==='stale'?'需要重新确认':'待填写';}
export function coreDependencies(a:CoreAnswer):CoreKey[] {
  const deps:CoreKey[]=a.key==='C3'?['C1','C2']:a.key==='C6'||a.key==='C8'?['C2']:[];
  if(a.key==='C5'&&a.mode==='partial'||a.key==='C8'&&a.mode==='vary')deps.push('C1');
  if(a.key==='C9'){deps.push('C1');for(const r of [a.common,...a.diffs.map(d=>d.handling)]){
    if(r.mode==='continue')deps.push('C3');if(r.mode==='uncertain'||r.mode==='conditional')deps.push('C10');if(r.mode==='excluded'&&r.ref)deps.push(r.ref);
  }}
  return [...new Set(deps)];
}
export function renderGap(r:GapRule,labels:{id:string;word:string}[]) {
  const label=labels.find(x=>x.id===r.label_id)?.word||'尚未选择结论词';
  switch(r.mode){case 'continue':return '继续按既定标准核对，不代表正常。'+r.condition;
    case 'uncertain':return `暂不作确定结论，使用“${label}”。${r.condition}`;
    case 'conditional':return `满足条件“${r.condition}”时，使用“${label}”`;
    case 'excluded':return `按“${r.ref?coreCopy[r.ref].title:'尚未选择范围约定'}”处理：${r.condition}`;
    case 'other':return r.condition||'尚未写明具体处理办法。';default:return '尚未选择处理方式';}
}
export function formatReadbackForDisplay(text='') {
  return text.replace(/。+、/gu,'、').replace(/。{2,}/gu,'。');
}
export function formatAspectNameForDisplay(name:string) {
  return name.replace(/[。、]+(?=\s*$)/u,'');
}
export function joinAspectNamesForDisplay(names:readonly string[]) {
  return names.map(formatAspectNameForDisplay).join('、');
}
export function renderCore(a:CoreAnswer,aspects:Aspect[],labels:{id:string;word:string}[],files:MethodReference[],plainRecordSources=false) {
  const listed=(ids:string[])=>joinAspectNamesForDisplay(ids.map(id=>aspects.find(x=>x.id===id)?.label||'已移除的方面'));
  const na={C5:'all',C6:'exclude',C7:'no',C8:'independent'};
  if('mode' in a&&a.mode===na[a.key as keyof typeof na])return naMeanings[a.key]!;
  switch(a.key){
    case 'C1':return a.aspects.length?'本次检查：'+joinAspectNamesForDisplay(a.aspects.map(x=>x.label))+'。':'添加检查方面后，这里会显示本次要查的事。';
    case 'C2':return `检查范围：${a.range||'尚未填写'}\n判断对象：${a.unit||'尚未填写'}${a.note?'\n补充：'+a.note:''}`;
    case 'C3':return aspects.map(x=>{const s=a.standards.find(s=>s.aspect_id===x.id);if(!s?.mode)return x.label+'：尚未选择标准来源。';const names={reference:plainRecordSources?'看所选资料':'使用所选资料',input:plainRecordSources?'看病历里有没有写':'使用记录中的标准',own:'我来写判断标准',combined:'几种办法一起用',package:'按名称查参考数据包'};
      let line=x.label+'：'+names[s.mode]+'。';if(s.mode==='reference'||s.mode==='combined'&&s.parts.includes('reference'))line+=s.file_ids.map(id=>{const f=files.find(f=>f.file_id===id);return f?`将使用：《${f.name}》（${f.version_label}）。`:'尚未选择可用资料。';}).join('');
      if(s.mode==='package'||s.mode==='combined'&&s.parts.includes('package'))line+='取：'+((s.package?.sections||[]).join('、')||'尚未选择章节')+'。';
      if(s.mode==='combined')line+='一起使用：'+s.parts.map(p=>names[p]).join('、')+'。';line+=s.method||(s.mode==='reference'?'按资料中适用于当前检查对象的规定核对。':'尚未写明判断方法。');return line+(s.note?'\n补充说明：'+s.note:'');}).join('\n\n')||'先确定要检查的方面，才能逐个选择标准。';
    case 'C4':return '判断所用记录：'+(a.facts||'尚未填写')+'\n概括性说明：'+({'':'尚未选择',limited:'只能支持一部分判断',insufficient:'不足以支持这项判断',unused:'本任务不采用此类说明'}[a.overview]||'尚未选择')+(a.overview!=='unused'?'。'+a.limit:'');
    case 'C5':return (a.mode==='partial'?'一次性记录检查：'+listed(a.aspect_ids)+'；其余已选方面在此情形下不评：'+(listed(aspects.filter(x=>!a.aspect_ids.includes(x.id)).map(x=>x.id))||'无')+'。其他对象仍按各自适用方面检查。':a.mode==='none'?'本任务范围内没有一次性记录。':a.mode==='other'?a.note:'尚未选择一次性记录的处理办法。')+(a.note&&a.mode!=='other'?'\n补充说明：'+a.note:'');
    case 'C6':{const modes:Record<string,string>={exclude:'不参与判断',include:'纳入判断',background:'仅作背景参考',conditional:'有条件参与',partial:'只让部分情况参与'};const kinds:Record<string,string>={outside:'范围外已发生的记录',plan:'尚未实施的计划',crossing:'跨越范围的部分'};return '共同办法：'+(modes[a.mode]||'尚未选择')+(a.note?'；'+a.note:'')+(a.separate?'；需要单独列出来说明。':'')+(a.mode?a.diffs.map(d=>'\n不同处理：'+(kinds[d.kind]||'尚未填写情况')+'：'+(modes[d.mode]||'尚未选择')+(d.note?'；'+d.note:'')+(d.separate?'；需要单独列出来说明。':'')).join(''):'');}
    case 'C7':return a.mode==='yes'?'需要时间判断。时间记录：'+a.evidence+'\n足够判断的条件：'+a.enough:'尚未选择是否需要时间判断。';
    case 'C8':return ({'':'尚未选择多条记录的处理办法。',independent:'按既定对象各自检查',combined:'相关记录合在一起判断',summary:'各自判断后，再作汇总',vary:'不同方面分别处理'}[a.mode]||'尚未选择多条记录的处理办法。')+(a.rule?'；'+a.rule:'');
    case 'C10':return a.labels.map(x=>`“${x.word||'尚未填写结论词'}”：${x.meaning||'尚未填写含义'}`).join('\n')+'\n结论边界：'+(a.limit||'尚未填写');
    case 'C9':return '共同办法用于：'+listed(a.aspect_ids)+'。\n'+renderGap(a.common,labels)+a.diffs.map(d=>'\n不同处理：'+(d.gap||'尚未填写情况')+' → '+(listed(d.aspect_ids)||'尚未选择方面')+'：'+renderGap(d.handling,labels)).join('')+(!a.diffs.length?'\n没有单独差异，全部沿用这份共同办法。':'');
  }
}
