import { API_BASE, userHeaders, createChatSession, userFacingApiMessage } from './api';
export type PatientRecordTool = 'patient_record_overview'|'patient_record_list_records'|'patient_record_search'|'patient_record_read_original';
export type PatientRecordOperation = {
  tool:PatientRecordTool; binding_revision:number; qa_run_id?:string; category?:string;
  cursor?:number; page_size?:number; keywords?:string[]; include_other_text?:boolean;
  source_ref?:string; page_no?:number; unit_id?:string; continuation?:string;
};
export type PatientRecordSource = {
  source_ref:string; version_id:string; page_no:number|null; source_kind?:string; locator?:import("./api").SnapshotLocator|null;
  locators?:(import("./api").SnapshotLocator & {start?:number;end?:number;unit_start?:number;unit_end?:number;chunk_start?:number;chunk_end?:number})[];
  start?:number; end?:number; original_source_url?:string; original_source_urls?:string[]; excerpt:string;
  document_type?:string; document_title?:string;
  record_document_id?:string;
  unit_id?:string; representation?:string; original_page_url?:string; recognition?:'ocr'; scan_origin?:boolean;
  page_handwriting_signal?:boolean;
};
export type PatientRecordResult = {
  facts_availability?: { reason?: "stale_structure"; maintenance_status?: string; notice?: string };
  source_refresh?:import('./api').PatientRecordRefresh;
  kind?:'patient_record_qa'; source_kind?:string;source_metadata?:{read_at?:string;notice?:string}; upload_sequence?:number; uploaded_at?:string;
  model_name?:string; comparison?:boolean;
  engine?:'source_qa'; answer_body?:string;
  publication_outcome?:import('./publication-notice').PublicationOutcome|'unverified_with_notice';
  publication_issues?:import('./publication-notice').PublicationIssue[];
  handwriting_summary?:string;
  answer_segments?:Array<{segment_id:string;text:string;handwriting_notices?:string[]}>;
  semantic_review?:'not_performed'|'passed'|'revised'|'rejected'|'revision_failed'|'error'|'partial';
  revision_reason?:string;
  answerability_runtime_mode?:'legacy'; answerability_runtime_mode_source?:string;
  steps?:Array<{role:string;task_name?:string;model?:string;thinking?:string;thinking_source?:string;elapsed_seconds:number;status?:string;error?:string}>;
  reviews?:Array<{support_assessment:string;task_completeness:string;applicability_boundary:string}>;
  citations?:Array<PatientRecordSource & {citation:string;notice?:string}>;
  facts?:Array<{id:string;text:string;sources:PatientRecordSource[];notice:string;uncertainty?:string;
    excerpts?:string[];occurrences?:Array<{ids:string[];texts?:string[];sources:PatientRecordSource[]}>}>;
  background?:PatientRecordResult['facts'];other_related?:PatientRecordResult['facts'];
  gaps?:Array<{reason:string;item?:string;raw_gap_count?:number;term?:string;page_no?:number}>;
  checklist?:{counts:{classification:number;original:number;corrected:number};followup_rounds:number;
    terms:Array<{term:string;origins:string[];hits:number;read_refs:string[];reason?:string}>;
    skipped:Array<{key:Array<string|number>;page_no?:number;row_no?:number;reason:string}>};
  tool?:PatientRecordTool; qa_run_id:string; version_id:string; binding_revision:number;
  status?:string; items?:Array<{text?:string; source?:PatientRecordSource; sources?:PatientRecordSource[];
    fields?:Record<string,unknown>; quality?:string; notice?:string; recognition?:'ocr'; scan_origin?:boolean; table_header?:string; header_source?:PatientRecordSource; usage_restrictions?:string[]; keyword?:string; snippet?:{before:string;match:string;after:string}} >;
  total?:number|null; match_count?:number; next_cursor?:number|null; continuation?:string|null;
  unsearched_pages?:{page_no:number;error:string}[]; failed_pages?:number[]; unfinished_pages?:number[]; low_confidence_pages?:number[]; needs_review_pages?:number[];
  page_count?:number; dimensions?:Record<string,{count:number;needs_review:number}>;
  classification_status?:string; directory?:{total:number;document_structure?:{status:string}};
  notice?:string; request?:PatientRecordOperation;
};
export type PatientRecordBinding = {
  source_kind?:string;source_metadata?:{read_at?:string;notice?:string}; unbound?:boolean; binding_id:string; encounter_id:string; version_id:string; revision:number; upload_sequence:number; status:string;
  identifiers:{identifier_type:string;raw_value:string}[]; encounter_time?:string;
  hospital?:string|null; source?:string|null;
  medcase_id?: string | null;
  latest_version_id:string; latest_upload_sequence:number; latest_readable:boolean; latest_status:string;
};
export type PatientRecordMessage = {message_id:string;role:string;content:string;result?:PatientRecordResult|null};
async function api<T>(path:string, init?:RequestInit):Promise<T> {
  const response=await fetch(`${API_BASE}/chat/${path}`,{...init,headers:{'Content-Type':'application/json',...userHeaders()},cache:'no-store'});
  if (!response.ok) { const body=await response.json().catch(()=>({})); throw new Error(userFacingApiMessage(String(body.detail?.message||body.detail||'病历操作失败'), response.status)); }
  return response.json();
}
export const getPatientRecordSource=(session:string,source:string)=>api<PatientRecordSource>(`sessions/${session}/patient-record/sources/${encodeURIComponent(source)}`);
export const getPatientRecordBinding=(session:string)=>api<PatientRecordBinding>(`sessions/${session}/patient-record`);
export const getPatientRecordMessages=(session:string)=>api<{items:PatientRecordMessage[]}>(`sessions/${session}/patient-record/messages`);
export const bindPatientRecord=(session:string,encounter:string,version:string,revision=0,medcaseId?:string)=>api<PatientRecordBinding>(`sessions/${session}/patient-record`,{method:'PUT',body:JSON.stringify({encounter_id:encounter,version_id:version,revision,...(medcaseId?{medcase_id:medcaseId}:{})})});
export const unbindPatientRecord=(session:string,revision:number)=>api(`sessions/${session}/patient-record?revision=${revision}`,{method:'DELETE'});
export async function newPatientRecordChat(encounter:string,version:string,medcaseId?:string) {
  const session=await createChatSession({session_type:'patient_record'});
  await bindPatientRecord(session.session_id,encounter,version,0,medcaseId);
  return session.session_id;
}
export function parsePatientRecordStream(text:string):{message_id:string;content:string;result:PatientRecordResult} {
  for (const line of text.split('\n')) {
    if (!line.startsWith('2:')) continue;
    const parts:unknown=JSON.parse(line.slice(2));
    if (!Array.isArray(parts)) continue;
    const result=parts.find(p=>p?.type==='patient_record_result');
    if (result) return result;
  }
  throw new Error('未收到病历操作结果，请刷新查看历史记录');
}
export type PatientRecordProgress={qa_run_id:string;message_id:string;step:number;label:string;calls:number;read_count?:number;followup_rounds?:number};
export const getPatientRecordRun=(session:string,run:string)=>api<{status:string;message_id:string;progress:PatientRecordProgress;result?:PatientRecordResult}>(`sessions/${session}/patient-record/runs/${run}`);
export const cancelPatientRecordRun=(session:string,run:string)=>api(`sessions/${session}/patient-record/runs/${run}/cancel`,{method:'POST'});
export async function sendPatientRecordOperation(session:string,content:string,operation?:PatientRecordOperation,
  options?:{revision:number;focus:string[];clientMessageId:string;signal?:AbortSignal;onProgress:(p:PatientRecordProgress)=>void}) {
  const response=await fetch(`${API_BASE}/chat/sessions/${session}/messages`,{method:'POST',signal:options?.signal,
    headers:{'Content-Type':'application/json',...userHeaders()},
    body:JSON.stringify({content,client_message_id:options?.clientMessageId||crypto.randomUUID(),patient_record_operation:operation,
      patient_record_binding_revision:options?.revision,patient_record_focus:options?.focus})});
  if (!response.ok) {const body=await response.json().catch(()=>({}));throw new Error(String(body.detail?.message||body.detail||`服务器处理失败（HTTP ${response.status}）`));}
  const reader=response.body?.getReader();if(!reader)throw new Error('连接中断，请刷新读取原运行');
  const decoder=new TextDecoder();let pending='';let result:ReturnType<typeof parsePatientRecordStream>|null=null;
  while(true){const {done,value}=await reader.read();pending+=decoder.decode(value,{stream:!done});
    const lines=pending.split('\n');pending=lines.pop()||'';
    for(const line of lines){if(!line.startsWith('2:'))continue;
      const parts=JSON.parse(line.slice(2));for(const part of parts){
        if(part.type==='patient_record_progress')options?.onProgress(part);
        if(part.type==='patient_record_result'){
          result=part;
          void reader.cancel().catch(()=>{});
          return result!;
        }
      }}
    if(done)break;
  }
  if(!result)throw new Error('连接已中断，请刷新读取原运行，不要重新提问');
  return result;
}
export function nextPatientRecordOperation(result:PatientRecordResult, previous:PatientRecordOperation):PatientRecordOperation|null {
  if (result.continuation) return {...previous,qa_run_id:result.qa_run_id,continuation:result.continuation,source_ref:undefined,page_no:undefined,unit_id:undefined};
  if (result.next_cursor!=null) return {...previous,qa_run_id:result.qa_run_id,cursor:result.next_cursor};
  return null;
}
