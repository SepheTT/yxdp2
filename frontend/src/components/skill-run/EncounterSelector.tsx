"use client";
import { localTime } from "@/lib/local-time";

import React, { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { getPatientRecordEncounter, listPatientRecordEncounters, listPatientRecordEncounterVersions,
  type PatientRecordEncounter, type PatientRecordVersion } from "@/lib/api";
import { patientRecordDisplay, patientRecordError } from "@/lib/patient-records";

export type EncounterInput = { encounter_id: string; version_id: string };
const selectClass = "h-10 w-full rounded-md border border-border bg-background px-3 text-sm";

export function EncounterSelector({ id, value, onChange, fixed }: {
  id: string; value: EncounterInput | null; onChange: (value: EncounterInput | null) => void;
  fixed?: EncounterInput | null;
}) {
  const [encounters, setEncounters] = useState<PatientRecordEncounter[]>([]);
  const [versions, setVersions] = useState<PatientRecordVersion[]>([]);
  const [encounterId, setEncounterId] = useState(fixed?.encounter_id || value?.encounter_id || "");
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const changed = useRef(onChange);
  changed.current = onChange;
  const fixedEncounter = fixed?.encounter_id;
  const fixedVersion = fixed?.version_id;

  useEffect(() => {
    let live = true;
    setLoading(true);
    setError("");
    const read = fixedEncounter ? getPatientRecordEncounter(fixedEncounter).then((item) => ({ items: [item], total: 1 }))
      : listPatientRecordEncounters("active", undefined, 50, 0);
    void read.then((result) => {
      if (!live) return;
      setEncounters(result.items); setTotal(result.total);
      setEncounterId(fixedEncounter || "");
    }).catch((reason) => { if (live) { setError(patientRecordError(reason)); changed.current(null); } })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [fixedEncounter]);

  useEffect(() => {
    let live = true;
    setVersions([]);
    changed.current(null);
    if (!encounterId) return;
    setLoading(true); setError("");
    void listPatientRecordEncounterVersions(encounterId).then((result) => {
      if (!live) return;
      const active = result.items.filter((v) => v.status === "active");
      setVersions(active);
      if (fixedVersion) {
        if (active.some((v) => v.version_id === fixedVersion)) {
          changed.current({ encounter_id: encounterId, version_id: fixedVersion });
        } else setError("当前病历版本不可运行，请返回病历详情核对。");
      }
    }).catch((reason) => { if (live) setError(patientRecordError(reason)); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [encounterId, fixedVersion]);

  return <div className="space-y-2" data-testid="encounter-selector">
    <label htmlFor={`${id}-encounter`} className="text-sm font-medium">选择一次就诊</label>
    <select id={`${id}-encounter`} aria-label="选择一次就诊" className={selectClass}
      value={encounterId} disabled={Boolean(fixed) || loading}
      onChange={(event) => { changed.current(null); setEncounterId(event.target.value); }}>
      <option value="">请选择病历</option>
      {encounters.map((item) => <option key={item.encounter_id} value={item.encounter_id}>
        {patientRecordDisplay(item).title}
      </option>)}
    </select>
    {!fixed && encounters.length < total ? <Button type="button" variant="outline" disabled={loading}
      onClick={async () => {
        setLoading(true); setError("");
        try {
          const result = await listPatientRecordEncounters("active", undefined, 50, encounters.length);
          setEncounters((previous) => [...previous, ...result.items]); setTotal(result.total);
        } catch (reason) { setError(patientRecordError(reason)); }
        finally { setLoading(false); }
      }}>加载更多病历</Button> : null}
    <label htmlFor={`${id}-version`} className="block text-sm font-medium">病历版本</label>
    <select id={`${id}-version`} aria-label="病历版本" className={selectClass}
      value={value?.version_id || ""} disabled={Boolean(fixed) || !encounterId || loading}
      onChange={(event) => changed.current(event.target.value
        ? { encounter_id: encounterId, version_id: event.target.value } : null)}>
      <option value="">请选择一个固定版本</option>
      {versions.map((v) => <option key={v.version_id} value={v.version_id}>第 {v.upload_sequence} 版 · {localTime(v.created_at)}</option>)}
    </select>
    {fixed ? <p className="text-xs text-muted-foreground">已固定病历详情页的版本，后续上传不会改变本次输入。</p> : null}
    {loading ? <p role="status" className="text-sm">正在读取可选病历…</p> : null}
    {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
  </div>;
}
