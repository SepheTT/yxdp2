"use client";

import { useEffect, useState } from "react";
import { listPatientRecordEncounterVersions, type PatientRecordVersion } from "@/lib/api";
import { patientRecordRunReady, versionStatusLabel } from "@/lib/patient-records";
import { formatVersionDisplay } from "@/lib/version-label";
import { RecordVisitSummary, visitEvidenceHref } from "./RecordVisitSummary";

const uploadClock = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit" });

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
    {versions.map(version => {
      const instant = Date.parse(version.created_at);
      const clock = /[T ](\d{2}:\d{2})/.exec(version.created_at)?.[1];
      const hasOffset = /(?:Z|[+-]\d{2}:?\d{2})$/.test(version.created_at);
      const time = clock && Number.isFinite(instant) ? (hasOffset ? uploadClock.format(instant) : clock) : null;
      return <div key={version.version_id} className="rounded border p-3">
        <p>{formatVersionDisplay({ versionNumber: version.upload_sequence, createdAt: version.created_at }) ?? "上传版本"} · {versionStatusLabel(version)}{time ? ` · ${time} 上传` : ""}</p>
        <RecordVisitSummary summary={version.visit_summary}
          evidenceHref={field => visitEvidenceHref(encounterId, version.version_id, field)} />
        <button type="button" className="underline" disabled={disabled || version.status !== "active" || requireReady && !patientRecordRunReady(version)}
          onClick={() => onChoose(version)}>{actionLabel}</button>
      </div>;
    })}
  </div>;
}
