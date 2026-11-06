"use client";
import { localTime } from "@/lib/local-time";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { listSkills, listPatientRecordRuns, type SkillItem, type PatientRecordRun } from "@/lib/api";
import { patientRecordError } from "@/lib/patient-records";
import { getSkillRunStatusMeta } from "@/components/skill-run/skillRunStatus";

export function RecordRunEntry({ encounterId, versionId, disabled, unavailableReason }: {
  encounterId: string; versionId: string; disabled: boolean; unavailableReason?: string;
}) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [selection, setSelection] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!open) return;
    let live = true;
    setLoading(true); setError(""); setSkills([]); setSelection("");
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
      <p className="text-sm">病历输入已固定为当前页面版本。</p>
      <select aria-label="选择病历能力" className="h-10 w-full rounded-md border border-border bg-background px-3 text-sm"
        value={selection} onChange={(event) => setSelection(event.target.value)}>
        <option value="">请选择能力</option>
        {skills.map((skill) => <option key={skill.skill_id} value={skill.skill_id} disabled={skill.run_available === false}>
          {skill.skill_name}{skill.run_available === false ? "（暂不可用）" : ""} · {skill.runnable_version_number ? `第 ${skill.runnable_version_number} 版` : "已发布"}
        </option>)}
      </select>
      <Button disabled={disabled || Boolean(unavailableReason) || loading || !selection} onClick={() => {
        const skill = skills.find((item) => item.skill_id === selection);
        if (!skill?.runnable_version_id || skill.run_available === false) return;
        const query = new URLSearchParams({ skill_version_id: skill.runnable_version_id,
          encounter_id: encounterId, record_version_id: versionId });
        router.push(`/skills/${encodeURIComponent(skill.skill_id)}/run?${query}`);
      }}>填写运行输入</Button>
      {loading ? <p role="status">正在读取可运行能力…</p> : !skills.length && !error ? <p>暂无可运行的病历能力。</p> : null}
      {skills.filter(s => s.run_available === false).map(s => <p key={s.skill_id} role="status" className="text-sm">{s.skill_name}：{s.run_block_message} <a href={`/skills/${encodeURIComponent(s.skill_id)}`} className="underline">选择其他版本</a></p>)}
    {error ? <p role="alert">{error}</p> : null}
    </div> : null}
  </div>;
}

function RunLine({ run }: { run: PatientRecordRun }) {
  return <div className="flex flex-wrap items-center gap-3">
    <span>{run.result_completion ? <Badge variant="outline">{run.result_completion.label}</Badge> : run.conclusion ? <Badge variant="outline">{run.conclusion}</Badge> : <span>{getSkillRunStatusMeta(run.status).label}{run.report_status === "partial" ? " · 部分结果" : ""}</span>}</span>
    <span className="text-muted-foreground">{run.version_label} · 病历第 {run.upload_sequence} 版</span>
    {run.record_version_status === "voided" ? <span className="text-warning-fg">引用的病历版本已作废</span> : null}
    <time dateTime={run.created_at}>{localTime(run.created_at)}</time>
    <a className="text-primary underline" href={`/skill-runs/${encodeURIComponent(run.run_id)}`}>查看结果</a>
    {run.conclusion ? null : <span className="text-muted-foreground">问题：{run.issue_count == null ? "尚未形成结果" : `${run.issue_count} 项`}</span>}
  </div>;
}

function SkillHistory({ encounterId, skillId }: { encounterId: string; skillId: string }) {
  const [runs, setRuns] = useState<PatientRecordRun[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    void listPatientRecordRuns(encounterId, 100, 0, { skillId }).then(result => { if (live) setRuns(result.items.slice(1)); })
      .catch(reason => { if (live) setError(patientRecordError(reason)); });
    return () => { live = false; };
  }, [encounterId, skillId]);
  if (error) return <p role="alert">{error}</p>;
  if (!runs) return <p role="status">正在读取历史…</p>;
  return <ol className="space-y-2 border-l border-border pl-3">{runs.map(run => <li key={run.run_id}><RunLine run={run} /></li>)}</ol>;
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
  useEffect(() => {
    let live = true;
    setLoading(true); setError(""); setRuns([]);
    void listPatientRecordRuns(encounterId, 20, offset, { latest: true }).then((result) => {
      if (live) { setRuns(result.items); setTotal(result.total); }
    }).catch((reason) => { if (live) setError(patientRecordError(reason)); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [encounterId, offset, refresh]);
  return <section className="space-y-3 rounded-lg border border-border bg-card p-4" aria-label="分析结果">
    <div className="flex items-center justify-between"><h2 className="font-semibold">分析结果</h2>
      <Button variant="outline" disabled={loading} onClick={() => setRefresh((value) => value + 1)}>刷新结果</Button></div>
    <p className="text-xs text-muted-foreground">每个能力只显示最近一次，历史收起。</p>
    {loading ? <p role="status">正在读取分析结果…</p> : error ? <p role="alert">{error}</p>
      : !runs.length ? <p className="text-sm text-muted-foreground">暂无分析结果。</p> : <ol className="divide-y divide-border">
        {runs.map((run) => <li key={run.run_id} className="space-y-2 py-3 text-sm">
          <div className="flex flex-wrap items-center gap-3"><span className="font-medium">{run.skill_name}</span>
            {(run.history_count ?? 1) > 1 ? <button type="button" className="text-xs text-primary underline" aria-expanded={open === run.skill_id}
              onClick={() => setOpen(open === run.skill_id ? null : run.skill_id)}>历史 {(run.history_count ?? 1) - 1} 次</button> : null}</div>
          <RunLine run={run} />
          {open === run.skill_id ? <SkillHistory encounterId={encounterId} skillId={run.skill_id} /> : null}
        </li>)}
      </ol>}
    <div className="flex items-center gap-3">
      <Button variant="outline" disabled={loading || offset === 0} onClick={() => setOffset((value) => Math.max(0, value - 20))}>上一页</Button>
      <span className="text-sm">共 {total} 个能力</span>
      <Button variant="outline" disabled={loading || offset + 20 >= total} onClick={() => setOffset((value) => value + 20)}>下一页</Button>
    </div>
  </section>;
}
