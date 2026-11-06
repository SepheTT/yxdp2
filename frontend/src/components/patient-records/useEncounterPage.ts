"use client";

import { useEffect, useRef, useState } from "react";
import { listRunnableEncounters, type EncounterRunFilters, type EncounterSelectionResult, type PatientRecordEncounter } from "@/lib/api";

export const ENCOUNTER_PAGE_SIZE = 50;

/** Both pickers fetch one page; only an explicit paging action fetches another. */
export function useEncounterPage(open: boolean, filters: EncounterRunFilters, page: number, append = false) {
  const [items, setItems] = useState<PatientRecordEncounter[]>([]);
  const [result, setResult] = useState<EncounterSelectionResult<PatientRecordEncounter> | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const epoch = useRef(0);
  const previousQuery = useRef(filters.q);
  useEffect(() => {
    const request = ++epoch.current;
    if (!open) { setItems([]); setResult(null); return; }
    const delay = previousQuery.current !== filters.q ? 200 : 0;
    previousQuery.current = filters.q;
    setLoading(true); setError("");
    if (!append || page === 0) setItems([]);
    const timer = window.setTimeout(() => {
      void listRunnableEncounters(filters, { limit: ENCOUNTER_PAGE_SIZE, offset: page * ENCOUNTER_PAGE_SIZE }).then(response => {
        if (request !== epoch.current) return;
        // Only paging keeps prior rows; every response is unique by encounter ID.
        setItems(previous => [...new Map([
          ...(append && page > 0 ? previous : []), ...response.items,
        ].map(row => [row.encounter_id, row])).values()]);
        setResult(response);
      }).catch(reason => {
        if (request === epoch.current) setError(reason instanceof Error ? reason.message : "病历加载失败");
      }).finally(() => { if (request === epoch.current) setLoading(false); });
    }, delay);
    return () => { window.clearTimeout(timer); epoch.current++; };
  }, [open, filters, page, append, attempt]);
  return { items, result, loading, setLoading, error, setError, epoch, retry: () => setAttempt(n => n + 1) };
}
