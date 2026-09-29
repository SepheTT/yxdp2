"use client";

import React from "react";
import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { getPatientRecordEncounter, getPatientRecordMergeCandidates, mergePatientRecordEncounters,
  listPatientRecordEncounterVersions, type PatientRecordEncounter, type PatientRecordMergeCandidate,
  type PatientRecordVersion } from "@/lib/api";
import { encounterLocationDisplay, encounterLocationValues, FIELD_LABEL, patientRecordError } from "@/lib/patient-records";

type Choice = "same" | "different" | "later" | "";
type CandidateDetail = {
  candidate: PatientRecordMergeCandidate; record: PatientRecordEncounter; versions: PatientRecordVersion[];
};

function versionList(versions: PatientRecordVersion[], recordId: string): string {
  const origins = [...new Set(versions.map((item) => item.encounter_id))];
  const priorOrigins = origins.filter((id) => id !== recordId);
  return versions.map((item) => {
    const origin = origins.length <= 1 ? ""
      : item.encounter_id === recordId ? "这条记录原有的" : `合并前记录 ${priorOrigins.indexOf(item.encounter_id) + 1} 的`;
    return `${origin}第 ${item.upload_sequence} 版${item.status === "voided" ? "（已作废）" : ""}`;
  }).join("、") || "暂无上传版本";
}

function fieldValues(record: PatientRecordEncounter, type: string): string[] {
  return [...new Set(record.identifier_summary.filter((item) => item.identifier_type === type)
    .map((item) => item.raw_value.trim()).filter(Boolean))];
}

function field(record: PatientRecordEncounter, type: string): string {
  return fieldValues(record, type).join("、") || "未填写";
}

function candidateLabel(record: PatientRecordEncounter): string {
  const chart = fieldValues(record, "medical_record_no");
  const admissions = fieldValues(record, "admission_count");
  const dates = fieldValues(record, "admission_date");
  return [
    encounterLocationDisplay(record),
    chart.length ? `病案号 ${chart.join("、")}` : null,
    admissions.length === 1 ? `第 ${admissions[0]} 次住院`
      : admissions.length ? `住院次数 ${admissions.join("、")}` : null,
    dates.length === 1 ? `${dates[0]} 入院`
      : dates.length ? `入院日期 ${dates.join("、")}` : null,
    `${record.version_count} 个版本`,
  ].filter(Boolean).join(" · ");
}

function Comparison({ record }: { record: PatientRecordEncounter }) {
  return (
    <dl className="grid grid-cols-[6rem_1fr] gap-x-2 gap-y-2 text-sm">
      <dt className="text-muted-foreground">医院 / 来源</dt>
      <dd className="break-words">{encounterLocationDisplay(record) || "未填写"}</dd>
      {(["medical_record_no", "inpatient_no", "admission_count", "admission_date"] as const).map((key) => (
        <div key={key} className="contents">
          <dt className="text-muted-foreground">{FIELD_LABEL[key]}</dt>
          <dd className="break-words">{field(record, key)}</dd>
        </div>
      ))}
    </dl>
  );
}

function matchText(source: PatientRecordEncounter, target: PatientRecordEncounter): string {
  const common = [
    ...(["hospital", "source"] as const).filter((key) =>
      encounterLocationValues(source, key).some((value) => encounterLocationValues(target, key).includes(value))),
    ...(["medical_record_no", "inpatient_no", "admission_count", "admission_date"] as const)
      .filter((key) => {
        const left = fieldValues(source, key);
        const right = fieldValues(target, key);
        return left.length > 0 && left.length === right.length
          && left.every((value) => right.includes(value));
      }),
  ].map((key) => FIELD_LABEL[key]);
  if (!common.length) return "两侧没有可确认的相同字段，请对照原件核对";
  return `${common.length > 1 ? `${common.slice(0, -1).join("、")}和${common.at(-1)}` : common[0]}相符`;
}

function conflictText(candidate: PatientRecordMergeCandidate,
  source: PatientRecordEncounter, target: PatientRecordEncounter): string {
  const warnings = (candidate.warnings ?? []).map((warning) => {
    if (warning === "admission_count_missing") return "没有住院次数，按入院日期匹配，请核对";
    if (warning !== "hospital_unconfirmed") return `${warning}：请对照原件核对该提示`;
    const missing = !encounterLocationValues(source, "hospital").length
      && !encounterLocationValues(target, "hospital").length ? "两条记录都没有记录医院"
      : !encounterLocationValues(target, "hospital").length ? "已有记录没有记录医院"
        : !encounterLocationValues(source, "hospital").length ? "当前记录没有记录医院" : "两条记录的医院尚未确认一致";
    return `医院未确认：${missing}，请对照原件核对`;
  });
  const conflicts = candidate.conflicts.map((key) => {
    if (key === "admission_not_established")
      return "尚不能确认是同一次住院：请对照原件核对住院次数和住院号";
    const label = FIELD_LABEL[key as keyof typeof FIELD_LABEL] ?? key;
    return `${label}不同：请对照原件核对${label}`;
  });
  return [...warnings, ...conflicts].join("；") || "请对照两份原件确认是否为同一次就诊";
}

export function RecordMergeDialog({ open, onOpenChange, source, onMerged, onResolved, returnFocus }: {
  open: boolean; onOpenChange: (open: boolean) => void; source: PatientRecordEncounter;
  onMerged: (targetId: string) => void; onResolved: (message: string) => void;
  returnFocus?: HTMLElement | null;
}) {
  const [currentSource, setCurrentSource] = useState(source);
  const [sourceVersions, setSourceVersions] = useState<PatientRecordVersion[]>([]);
  const [items, setItems] = useState<CandidateDetail[]>([]);
  const [hints, setHints] = useState<CandidateDetail[]>([]);
  const [targetId, setTargetId] = useState<string | null>(null);
  const [choice, setChoice] = useState<Choice>("");
  const [reason, setReason] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [changed, setChanged] = useState(false);
  const [refreshFailed, setRefreshFailed] = useState(false);
  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [updatedSource, matches, ownVersions] = await Promise.all([
        getPatientRecordEncounter(source.encounter_id),
        getPatientRecordMergeCandidates(source.encounter_id),
        listPatientRecordEncounterVersions(source.encounter_id),
      ]);
      const details = await Promise.all([...matches.items, ...matches.hints].map(async (candidate) => {
        const [record, versions] = await Promise.all([
          getPatientRecordEncounter(candidate.encounter_id),
          listPatientRecordEncounterVersions(candidate.encounter_id),
        ]);
        return { candidate, record, versions: versions.items };
      }));
      setCurrentSource(updatedSource);
      setSourceVersions(ownVersions.items);
      setItems(details.slice(0, matches.items.length));
      setHints(details.slice(matches.items.length));
      setTargetId((previous) => matches.items.some((item) => item.encounter_id === previous)
        ? previous : null);
      setError("");
      setRefreshFailed(false);
      return true;
    } catch (reason) {
      setError(patientRecordError(reason));
      setRefreshFailed(true);
      return false;
    } finally {
      setLoading(false);
    }
  }, [source.encounter_id]);
  useEffect(() => {
    if (!open) return;
    setCurrentSource(source);
    setTargetId(null);
    setChoice("");
    setReason("");
    setChanged(false);
    setRefreshFailed(false);
    void load();
  }, [open, source.encounter_id, load]);
  const selected = items.find((item) => item.candidate.encounter_id === targetId) ?? null;
  async function confirm() {
    if (!choice) return;
    if (choice !== "same") {
      onResolved(choice === "different"
        ? "两条记录继续分别保留。"
        : "暂不处理，记录仍分别保留。下次可从操作菜单重新核对。");
      onOpenChange(false);
      return;
    }
    if (!selected || !reason.trim()) return;
    setBusy(true);
    setError("");
    try {
      const result = await mergePatientRecordEncounters(source.encounter_id,
        selected.candidate.encounter_id, currentSource.revision, selected.candidate.revision, reason.trim());
      onOpenChange(false);
      onMerged(result.target_encounter_id);
    } catch (failure) {
      const status = typeof failure === "object" && failure !== null && "status" in failure
        ? Number(failure.status) : 0;
      if (status === 409) {
        const refreshed = await load();
        if (refreshed) {
          setChanged(true);
          setError("内容已被更新。请重新核对两条记录后，再确认合并。您的选择已保留。");
        } else setError("内容已被更新，但未能重新读取。请重试刷新后再确认合并。");
      } else setError(patientRecordError(failure));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open={open} onOpenChange={(value) => { if (!busy) onOpenChange(value); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-4xl"
        onCloseAutoFocus={(event) => {
          if (returnFocus?.isConnected) { event.preventDefault(); returnFocus.focus(); }
        }}>
        <DialogHeader>
          <DialogTitle>可能是同一次就诊，请核对</DialogTitle>
          <DialogDescription>选择一条已有记录，对照号码与入院信息，再决定是否合并。</DialogDescription>
        </DialogHeader>
        {loading ? <p role="status">正在读取可核对的记录…</p> : null}
        {changed ? <p role="status">已重新读取最新内容；请核对下方变化。</p> : null}
        {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
        {refreshFailed ? <Button variant="outline" onClick={() => void load()}>重试刷新</Button> : null}
        {!loading && items.length === 0 ? (
          <p>没有找到可能是同一次就诊的其他记录</p>
        ) : null}
        {changed && targetId && !selected ? (
          <p role="status" className="text-sm">
            之前选择的记录现在不能合并；您选的核对结果仍保留。请重新选择一条可核对的记录。
          </p>
        ) : null}
        {items.length > 0 ? (
          <div className="space-y-2">
            <p className="text-sm font-medium">可核对的记录</p>
            {items.map(({ candidate, record }) => (
              <Button key={candidate.encounter_id} variant={targetId === candidate.encounter_id ? "default" : "outline"}
                className="h-auto whitespace-normal text-left"
                aria-pressed={targetId === candidate.encounter_id}
                onClick={() => setTargetId(candidate.encounter_id)}>
                {candidateLabel(record)}
                {candidate.warnings?.includes("hospital_unconfirmed") ? " · 医院未确认，请核对" : ""}
                {candidate.warnings?.includes("admission_count_missing")
                  ? " · 没有住院次数，按入院日期匹配，请核对" : ""}
              </Button>
            ))}
          </div>
        ) : null}
        {selected ? (
          <>
            <div className="grid gap-4 rounded-md border border-border p-4 md:grid-cols-2">
              <section aria-label="当前记录" className="space-y-3">
                <h3 className="font-semibold">当前记录</h3>
                <Comparison record={currentSource} />
              </section>
              <section aria-label="已有记录" className="space-y-3 md:border-l md:border-border md:pl-4">
                <h3 className="font-semibold">已有记录</h3>
                <Comparison record={selected.record} />
              </section>
            </div>
            <div className="space-y-1 text-sm">
              <p><strong>相似之处：</strong>{matchText(currentSource, selected.record)}</p>
              <p><strong>需要核对：</strong>{conflictText(selected.candidate, currentSource, selected.record)}</p>
              <p>合并后归到右侧已有记录。当前记录的 {currentSource.version_count} 个上传版本和右侧的
                {selected.record.version_count} 个上传版本都会保留，原件与处理结果不会混在一起。</p>
              <p>当前记录保留：{versionList(sourceVersions, currentSource.encounter_id)}</p>
              <p>已有记录保留：{versionList(selected.versions, selected.record.encounter_id)}</p>
            </div>
            <fieldset className="space-y-2 border-t border-border pt-3">
              <legend className="font-medium">核对结果</legend>
              {([
                ["same", "是同一次，合并到已有记录"],
                ["different", "不是同一次，分别保留"],
                ["later", "暂时不确定，稍后处理"],
              ] as const).map(([value, label]) => (
                <label key={value} className="flex cursor-pointer items-center gap-2 text-sm">
                  <input type="radio" name="merge-decision" value={value} checked={choice === value}
                    onChange={() => setChoice(value)} />
                  {label}
                </label>
              ))}
            </fieldset>
            {choice === "same" ? (
              <label className="text-sm">核对依据
                <textarea className="mt-1 block min-h-20 w-full rounded-md border border-input bg-background p-2"
                  maxLength={2000} value={reason} onChange={(event) => setReason(event.target.value)}
                  placeholder="写下核对了哪些号码或原件内容" />
              </label>
            ) : null}
          </>
        ) : null}
        {hints.length > 0 ? (
          <section aria-label="需要核对但不能合并" className="border-t border-border pt-3 text-sm">
            <h3 className="font-medium">以下记录的信息有冲突，当前不能合并</h3>
            <ul className="mt-2 space-y-1">
              {hints.map(({ candidate, record }) => (
                <li key={candidate.encounter_id}>
                  {candidateLabel(record)}：{conflictText(candidate, currentSource, record)}
                </li>
              ))}
            </ul>
          </section>
        ) : null}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>取消</Button>
          <Button onClick={() => void confirm()}
            disabled={busy || loading || refreshFailed || !selected || !choice || (choice === "same" && !reason.trim())}>
            {busy ? "正在保存…" : "确认选择"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
