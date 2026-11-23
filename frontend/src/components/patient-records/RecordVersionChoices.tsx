"use client";

import { useEffect, useState } from "react";
import { listPatientRecordEncounterVersions, type PatientRecordVersion } from "@/lib/api";
import { patientRecordRunReady, patientRecordUploadTime, versionStatusLabel } from "@/lib/patient-records";
import { RecordVisitSummary, visitEvidenceHref } from "./RecordVisitSummary";

export function RecordVersionChoices({ encounterId, requireReady, disabled = false, actionLabel, onChoose }: {
  encounterId: string; requireReady: boolean; disabled?: boolean; actionLabel: string;
  onChoose: (version: PatientRecordVersion) => void;
}) {
  const [versions, setVersions] = useState<PatientRecordVersion[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    let stale = false;
    setVersions([]); setError(""); setLoading(true);
    void listPatientRecordEncounterVersions(encounterId).then(result => { if (!stale) setVersions(result.items); })
      .catch(reason => { if (!stale) setError(reason instanceof Error ? reason.message : "版本加载失败"); })
      .finally(() => { if (!stale) setLoading(false); });
    return () => { stale = true; };
  }, [encounterId]);
  return <div className="space-y-2">
    {loading && <p role="status">正在读取…</p>}
    {error && <p role="alert">{error}</p>}
    {!loading && !error && !versions.length && <p>没有可选择的版本。</p>}
    {versions.map(version => <div key={version.version_id} className="rounded border p-3">
      <p>第 {version.upload_sequence} 版 · {versionStatusLabel(version)} · {patientRecordUploadTime(version.created_at)} 上传</p>
      <RecordVisitSummary summary={version.visit_summary}
        evidenceHref={field => visitEvidenceHref(encounterId, version.version_id, field)} />
      <button type="button" className="underline" disabled={disabled || version.status !== "active" || requireReady && !patientRecordRunReady(version)}
        onClick={() => onChoose(version)}>{actionLabel}</button>
    </div>)}
  </div>;
}
