"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { createBatchCheck, getBatchCheckReadiness, getSkillRunConfigV2, type PatientRecordRefresh } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { prepareRecordInputs } from "@/lib/patient-record-refresh";
import { Button } from "@/components/ui/button";
import { RecordRefreshNotice } from "@/components/patient-records/RecordRefreshNotice";
import { RecordPicker, RecordSelectionSummary, type SelectedRecord } from "@/components/skill-run/RecordPicker";

import { GeneralInputFields, decisionUserFields, type GeneralValues } from "@/components/skill-run/GeneralInputFields";

/** The admin proof action belongs to the draft's authoring surface, never the formal run page. */
export function RecordBatchTrialPanel({ childHref, wrapperVersionId }: { childHref: string; wrapperVersionId: string }) {
  const { user } = useAuth();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [picker, setPicker] = useState(false);
  const [records, setRecords] = useState<SelectedRecord[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState<PatientRecordRefresh[]>([]);
  const [fields, setFields] = useState<Record<string, unknown>[]>([]);
  const [values, setValues] = useState<GeneralValues>({});
  const url = new URL(childHref, "http://localhost");
  const skillId = decodeURIComponent(url.pathname.split("/")[2]);
  const versionId = url.searchParams.get("skill_version_id") || "";
  useEffect(() => {
    if (!open) return;
    let live = true;
    void getSkillRunConfigV2(skillId, versionId).then(config => { if (live) setFields(decisionUserFields(config.input_schema?.fields)); })
      .catch(() => { if (live) setError('无法读取运行字段，请重新打开试跑。'); });
    return () => { live = false; };
  }, [open, skillId, versionId]);
  if (user?.role !== "admin") return null;
  async function start() {
    if (busy || !records.length) return;
    setBusy(true); setError("");
    try {
      const readiness = await getBatchCheckReadiness(skillId, versionId, true);
      if (!readiness.ready) throw new Error(readiness.reason || "当前草稿不能试跑。");
      if (readiness.wrapper_version_id !== wrapperVersionId) throw new Error("当前可试跑版本已变化，请打开最新的病历批量草稿。");
      const encounters = records.map(({ encounter_id, version_id }) => ({ encounter_id, version_id }));
      const checked = await prepareRecordInputs(encounters); setRefresh(checked);
      if (checked.some(row => row.status === "updated")) return;
      const result = await createBatchCheck({ skill_id: skillId, skill_version_id: versionId, encounters, focus: "", trial: true, general_input: Object.fromEntries(Object.entries(values).filter(([, value]) => String(value).trim())) });
      router.push(`/skill-runs/${result.run_id}`);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "试跑未创建，请重试。"); }
    finally { setBusy(false); }
  }
  return <section className="space-y-3 rounded-md border p-4" aria-label="病历批量流程试跑">
    <Button variant="outline" onClick={() => setOpen(value => !value)}>管理员试跑病历批量流程</Button>
    {open ? <><p className="text-sm text-muted-foreground">仅用于验证当前草稿并取得发布证明，不计入正式运行。</p>
      <RecordSelectionSummary records={records} onEdit={() => setPicker(true)} onClear={() => { setRecords([]); setRefresh([]); }} />
      <GeneralInputFields fields={fields} values={values} onChange={(key, value) => setValues(previous => ({ ...previous, [key]: value }))} disabled={busy} />
      <RecordRefreshNotice results={refresh} />{error ? <p role="alert">{error}</p> : null}
      <Button disabled={busy || !records.length || refresh.some(row => row.status === "updated")} onClick={() => void start()}>{busy ? "正在创建试跑…" : "开始试跑"}</Button>
      <RecordPicker open={picker} onOpenChange={setPicker} skillId={skillId} value={records} onConfirm={value => { setRecords(value); setRefresh([]); }} />
    </> : null}
  </section>;
}
