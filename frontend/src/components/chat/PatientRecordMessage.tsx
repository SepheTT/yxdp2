import type { PatientRecordMessage as Message, PatientRecordResult, PatientRecordSource } from '@/lib/patient-record-chat';
import { PatientRecordAnswer } from './PatientRecordAnswer';
import { PatientRecordResultCard } from './PatientRecordResultCard';

export function PatientRecordMessage({message,onPage,onRead,onNext}:{
  message:Message;onPage:(source:PatientRecordSource)=>void;
  onRead:(source:PatientRecordSource)=>void;onNext:(result:PatientRecordResult)=>void;
}) {
  const answer=message.result?.kind==='patient_record_qa';
  const showContent=!answer||(!message.result?.answer_body&&!message.result?.facts?.length);
  return <div>
    {showContent?<p>{message.role==='user'?'你：':''}{message.content}</p>:null}
    {answer?<PatientRecordAnswer result={message.result!} onPage={onPage}/>:null}
    {message.result?.tool?<PatientRecordResultCard result={message.result}
      onPage={onPage} onRead={onRead} onNext={()=>onNext(message.result!)}/>:null}
  </div>;
}
