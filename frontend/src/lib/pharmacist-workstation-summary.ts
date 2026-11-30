import { listPatientRecordFacts, type PatientRecordFact } from "./api";
import type { PatientRecordEncounter } from "@/lib/hospital-api";

/** Presentation-only facts for the workstation cards and patient rail. */
export type PatientLabMetric = {
  name: string;
  value: string;
  unit: string;
  flag: "high" | "low" | "abnormal";
};

export type WardPatientSummary = {
  sex: string;
  age: string;
  allergy: string;
  diagnosis: string[];
  metrics: PatientLabMetric[];
};

export const EMPTY_PATIENT_SUMMARY: WardPatientSummary = {
  sex: "",
  age: "",
  allergy: "",
  diagnosis: [],
  metrics: [],
};

const SUMMARY_TTL_MS = 10 * 60 * 1000;
const MAX_CACHE_ENTRIES = 300;
const summaryCache = new Map<string, { at: number; value: Promise<WardPatientSummary> }>();

export function factText(fact: PatientRecordFact, ...keys: string[]): string {
  for (const key of keys) {
    const value = fact.fields[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return "";
}

/** "54" → "54 岁"; "6岁7月" is already a complete age phrase. */
export function formatPatientAge(age: string): string {
  const value = age.trim();
  if (!value) return "";
  return /^\d+$/.test(value) ? `${value} 岁` : value;
}

/** Calendar date in the hospital timezone (records store UTC instants). */
export function shanghaiDate(value?: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value.slice(0, 10);
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
  }).format(date);
}

export function labMetric(fact: PatientRecordFact): PatientLabMetric | null {
  const flag = factText(fact, "abnormal_flag").toLowerCase();
  if (flag !== "high" && flag !== "low" && flag !== "abnormal") return null;
  const name = factText(fact, "name", "item_name");
  const value = factText(fact, "result", "value");
  if (!name || !value) return null;
  return { name, value, unit: factText(fact, "unit"), flag };
}

export function summaryFromFacts(
  basic: PatientRecordFact[],
  diagnosis: PatientRecordFact[],
  labs: PatientRecordFact[],
  context: PatientRecordEncounter["clinical_context"],
): WardPatientSummary {
  const basicValue = (label: string) => {
    const hit = basic.find((item) => factText(item, "name") === label);
    return hit ? factText(hit, "value") : "";
  };
  const rows = diagnosis
    .map((item) => ({ category: factText(item, "category"), name: factText(item, "name") }))
    .filter((item) => item.name);
  const primary = rows.find((item) => item.category.includes("主要"))
    || rows.find((item) => item.category.includes("入院"))
    || rows[0];
  const names: string[] = [];
  [primary, ...rows].forEach((row) => {
    if (row && !names.includes(row.name)) names.push(row.name);
  });
  const seenMetric = new Set<string>();
  const metrics = labs.map(labMetric).filter((item): item is PatientLabMetric => {
    if (!item || seenMetric.has(item.name)) return false;
    seenMetric.add(item.name);
    return true;
  }).slice(0, 3);
  const age = basicValue("年龄").replace(/岁$/, "") || (context?.age != null ? String(context.age) : "");
  const allergy = basicValue("药物过敏");
  const missingAllergy = new Set(["缺", "缺失", "不详", "未记录", "未提及"]);
  return {
    sex: basicValue("性别") || context?.sex || "",
    age,
    allergy: missingAllergy.has(allergy) ? "" : allergy,
    diagnosis: names.slice(0, 5),
    metrics,
  };
}

/**
 * Cards and the patient rail read the same three dimensions. Cached per readable
 * version id so paging back and forth does not re-read the record.
 */
export function loadWardPatientSummary(patient: PatientRecordEncounter): Promise<WardPatientSummary> {
  const context = patient.clinical_context ?? null;
  const version = patient.default_readable_version_id || patient.latest_active_version_id || "";
  if (!version) {
    return Promise.resolve(summaryFromFacts([], [], [], context));
  }
  const now = Date.now();
  const cached = summaryCache.get(version);
  if (cached && now - cached.at < SUMMARY_TTL_MS) return cached.value;
  const value = (async () => {
    const [basic, diagnosis, labs] = await Promise.all([
      listPatientRecordFacts(version, "basic_info", 1, 200),
      listPatientRecordFacts(version, "diagnosis", 1, 50),
      listPatientRecordFacts(version, "lab_result", 1, 200),
    ]);
    return summaryFromFacts(basic.items, diagnosis.items, labs.items, context);
  })();
  summaryCache.set(version, { at: now, value });
  value.catch(() => { summaryCache.delete(version); });
  if (summaryCache.size > MAX_CACHE_ENTRIES) {
    const oldest = summaryCache.keys().next().value;
    if (oldest) summaryCache.delete(oldest);
  }
  return value;
}

/** Test hook: cache is process-wide and keyed by record version. */
export function clearWardPatientSummaryCache(): void {
  summaryCache.clear();
}
