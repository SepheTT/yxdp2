"use client";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { downloadPatientRecordOriginal, getPatientRecordIdentitySource } from "@/lib/api";
import { patientRecordError, type IdentityCandidate } from "@/lib/patient-records";

/** Batch 1 identity-field replay, not the batch 2 clinical document reader. */
export function SnapshotIdentityOriginal({versionId,candidate,canReadRaw=false}:{versionId:string;candidate?:IdentityCandidate|null;canReadRaw?:boolean}) {
  const [field,setField]=useState<{json_pointer:string;value:unknown}|null>(null);const [error,setError]=useState("");
  useEffect(()=>{
    setField(null);setError(""); if (!candidate) return;
    let active=true;
    void getPatientRecordIdentitySource(versionId,candidate.candidate_id).then(value=>{if(active)setField(value);})
      .catch(reason=>{if(active)setError(patientRecordError(reason));});
    return ()=>{active=false;};
  },[versionId,candidate?.candidate_id]);
  return <section className="rounded border p-4 space-y-3" aria-label="院内病案原件核对">
    <p>原件和版本已冻结。选择身份候选的“查看原始字段”核对来源。</p>
    {field ? <p className="whitespace-pre-wrap">{String(field.value ?? "")}</p> : null}
    <AdminTechnicalDetails authorized={canReadRaw}>
      {() => <Button variant="outline" onClick={()=>void downloadPatientRecordOriginal(versionId).catch(reason=>setError(patientRecordError(reason)))}>下载 JSON 原件</Button>}
    </AdminTechnicalDetails>
    {error ? <p role="alert">{error}</p> : null}
  </section>;
}
