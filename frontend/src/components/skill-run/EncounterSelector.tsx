"use client";

import { useState } from "react";
import { RecordPicker, RecordSelectionSummary, type SelectedRecord } from "./RecordPicker";
import { patientRecordDisplay } from "@/lib/patient-records";

export type EncounterInput = { encounter_id: string; version_id: string };

export function EncounterSelector({ skillId, disabled = false, onChange, onLabel }: {
  skillId: string; disabled?: boolean;
  onChange: (value: EncounterInput | null) => void; onLabel?: (label: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState<SelectedRecord[]>([]);

  function confirm(records: SelectedRecord[]) {
    const current = selected[0], record = records[0];
    if (current?.encounter_id === record?.encounter_id && current?.version_id === record?.version_id) return;
    setSelected(records);
    onChange(record ? { encounter_id: record.encounter_id, version_id: record.version_id } : null);
    onLabel?.(record ? patientRecordDisplay(record.record).title : "");
  }

  return <>
    <RecordSelectionSummary records={selected} onEdit={() => setOpen(true)} onClear={() => confirm([])}
      max={1} disabled={disabled} compact showLimit={false} />
    {open && !disabled && <RecordPicker open skillId={skillId} max={1} value={selected}
      onOpenChange={setOpen} onConfirm={confirm} />}
  </>;
}
