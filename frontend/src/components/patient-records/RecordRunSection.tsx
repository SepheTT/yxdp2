"use client";
import { localTime } from "@/lib/local-time";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { RunResultStatusBadge } from "@/components/shared/RunResultStatusBadge";
import { getRunResultStatus, getRunResultSummary } from "@/lib/run-result-status";
import { formatVersionDisplay } from "@/lib/version-label";
import { listSkills, listPatientRecordRuns, type SkillItem, type PatientRecordRun } from "@/lib/api";
import { patientRecordError } from "@/lib/patient-records";


export function RecordRunEntry({ encounterId, versionId, disabled, unavailableReason }: {
  encounterId: string; versionId: string; disabled: boolean; unavailableReason?: string;
}) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!open) return;
    let live = true;
    setLoading(true); setError(""); setSkills([]);
    void listSkills({ active_published: true, encounter_input: true, record_version_ids: [versionId] }).then((items) => {
      if (live) setSkills(items);
    }).catch((reason) => { if (live) setError(patientRecordError(reason)); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [open, versionId]);
  return <div className="space-y-2">
    <Button variant="outline" disabled={disabled || Boolean(unavailableReason)} onClick={() => setOpen((value) => !value)}>运行能力</Button>
    {unavailableReason ? <p role="status" className="text-sm">{unavailableReason}</p> : null}
    {open ? <div className="space-y-2 rounded-md border border-border bg-card p-3">
      <select aria-label="选择病历能力" className="h-10 w-full rounded-md border border-border bg-background px-3 text-sm"
        value="" disabled={disabled || Boolean(unavailableReason) || loading} onChange={(event) => {
          const skill = skills.find((item) => item.skill_id === event.target.value);
          if (!skill?.runnable_version_id || skill.run_available === false) return;
          const query = new URLSearchParams({ skill_version_id: skill.runnable_version_id,
            encounter_id: encounterId, record_version_id: versionId });
          router.push(`/skills/${encodeURIComponent(skill.skill_id)}/run?${query}`);
        }}>
        <option value="">请选择能力</option>
        {skills.map((skill) => <option key={skill.skill_id} value={skill.skill_id} disabled={skill.run_available === false}>
          {skill.skill_name}{skill.run_available === false ? "（暂不可用）" : ""} · {formatVersionDisplay({ versionNumber: skill.runnable_version_number }) ?? "已发布"}
        </option>)}
      </select>
      {loading ? <p role="status">正在读取可运行能力…</p> : !skills.length && !error ? <p>暂无可运行的病历能力。</p> : null}
      {skills.filter(s => s.run_available === false).map(s => <p key={s.skill_id} role="status" className="text-sm">{s.skill_name}：{s.run_block_message}</p>)}
    {error ? <p role="alert">{error}</p> : null}
    </div> : null}
  </div>;
}

function RunLine({ run, details = false }: { run: PatientRecordRun; details?: boolean }) {
  const status = getRunResultStatus(run);
  const facts = run.result_status_facts;
  const notes = [
    getRunResultSummary(run) || (details ? status?.detailNote : undefined),
    facts?.kind === "check" && facts.state === "incomplete" && "有部分内容没查全。",
    run.record_evidence_status === "partial" ? "已有部分结果，仍有出处需要核对。"
      : facts?.kind === "check" && (facts.needs_manual || facts.state === "coverage_unknown") && "有部分内容需要人工核对。",
  ].filter((note): note is string => typeof note === "string" && !!note);
  return <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
    <RunResultStatusBadge run={run} />
    <time className="text-muted-foreground" dateTime={run.created_at}>{localTime(run.created_at)}</time>
    <a className="text-primary hover:underline" href={`/skill-runs/${encodeURIComponent(run.run_id)}`}>查看结果</a>
    {details ? <AdminTechnicalDetails>
      能力{formatVersionDisplay({ versionNumber: run.published_version_number }) ?? "历史版本"} · 病历{formatVersionDisplay({ versionNumber: run.upload_sequence }) ?? "历史版本"}
    </AdminTechnicalDetails> : null}
    {run.record_version_status === "voided" ? <span className="text-warning-fg">引用的病历版本已作废</span> : null}
    {notes.map(note => <p key={note} className="basis-full text-xs text-muted-foreground">{note}</p>)}
  </div>;
}

function SkillHistory({ encounterId, skillId, currentRunId }: { encounterId: string; skillId: string; currentRunId: string }) {
  const [runs, setRuns] = useState<PatientRecordRun[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    void listPatientRecordRuns(encounterId, 100, 0, { skillId }).then(result => { if (live) setRuns(result.items.filter(run => run.run_id !== currentRunId)); })
      .catch(reason => { if (live) setError(patientRecordError(reason)); });
    return () => { live = false; };
  }, [encounterId, skillId, currentRunId]);
  if (error) return <p role="alert">{error}</p>;
  if (!runs) return <p role="status">正在读取历史…</p>;
  return <ol className="space-y-2 border-l border-border pl-3">{runs.map(run => <li key={run.run_id}><RunLine run={run} details /></li>)}</ol>;
}

// One line per skill: its newest result; earlier runs of that skill stay folded.
export function RecordRunResults({ encounterId }: { encounterId: string }) {
  const [runs, setRuns] = useState<PatientRecordRun[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  useEffect(() => {
    let live = true;
    setLoading(true); setError(""); setRuns([]);
    void listPatientRecordRuns(encounterId, 20, offset, { latest: true }).then((result) => {
      if (live) { setRuns(result.items); setTotal(result.total); }
    }).catch((reason) => { if (live) setError(patientRecordError(reason)); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [encounterId, offset, refresh]);
  const checks = runs.filter(run => run.result_status_facts?.kind === "check").slice(0, 2);
  return <section className="space-y-2 rounded-lg border border-border bg-card p-3" aria-label="这份病历的检查结果">
    <h2 className="font-semibold">这份病历的检查结果</h2>
    {loading ? <p role="status" className="text-sm">正在读取运行记录…</p> : error ? <p role="alert" className="text-sm">{error}</p>
      : !total ? <p className="text-sm text-muted-foreground">这份病历暂无运行记录。</p>
      : !showAll && checks.length ? <ul className="divide-y divide-border">
        {checks.map(run => <li key={run.run_id} className="flex flex-wrap items-start justify-between gap-x-3 py-1.5 text-sm">
          <strong>{run.skill_name}</strong><RunLine run={run} />
        </li>)}
      </ul> : null}
    <details className="text-sm" onToggle={event => setShowAll(event.currentTarget.open)}>
      <summary className="cursor-pointer text-primary">查看全部运行{!loading && !error ? `（${total}）` : ""}</summary>
      <div className="mt-2 space-y-2">
        <Button size="sm" variant="outline" disabled={loading} onClick={() => setRefresh(value => value + 1)}>刷新结果</Button>
        {!loading && !error && runs.length ? <ol className="divide-y divide-border">
          {runs.map(run => <li key={run.run_id} className="space-y-1 py-2">
            <div className="flex flex-wrap items-center gap-3"><span className="font-medium">{run.skill_name}</span>
              {(run.history_count ?? 1) > 1 ? <button type="button" className="text-xs text-primary hover:underline" aria-expanded={open === run.skill_id}
                onClick={() => setOpen(open === run.skill_id ? null : run.skill_id)}>历史 {(run.history_count ?? 1) - 1} 次</button> : null}</div>
            <RunLine run={run} details />
            {open === run.skill_id ? <SkillHistory key={run.run_id} encounterId={encounterId} skillId={run.skill_id} currentRunId={run.run_id} /> : null}
          </li>)}
        </ol> : null}
        {total > 20 ? <div className="flex items-center gap-3">
          <Button variant="outline" disabled={loading || offset === 0} onClick={() => setOffset(value => Math.max(0, value - 20))}>上一页</Button>
          <span>共 {total} 个能力</span>
          <Button variant="outline" disabled={loading || offset + 20 >= total} onClick={() => setOffset(value => value + 20)}>下一页</Button>
        </div> : null}
      </div>
    </details>
  </section>;
}
