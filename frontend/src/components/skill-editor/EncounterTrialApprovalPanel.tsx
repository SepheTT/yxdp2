"use client";
import React, { useEffect, useState } from "react";
import { approveEncounterTrial, getEncounterTrialReadiness, getSavedVersionPreview,
  type EncounterTrialReadiness, type SavedVersionPreviewDetail } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { PatientRecordReport } from "@/components/skill-run/PatientRecordReport";

export function EncounterTrialApprovalPanel({ skillId, versionId, runId, isAdmin }: {
  skillId: string; versionId: string; runId?: string | null; isAdmin: boolean;
}) {
  const [readiness, setReadiness] = useState<EncounterTrialReadiness | null>(null);
  const [detail, setDetail] = useState<SavedVersionPreviewDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  useEffect(() => {
    let live = true;
    setReadiness(null); setDetail(null); setError(""); setNote("");
    if (!versionId) return;
    void getEncounterTrialReadiness(skillId, versionId, runId).then(async (data) => {
      if (!live) return;
      setReadiness(data);
      if (data.run_id) {
        const report = await getSavedVersionPreview(data.run_id);
        if (live) setDetail(report);
      }
    }).catch((reason) => { if (live) setError(reason instanceof Error ? reason.message : "读取试跑失败"); });
    return () => { live = false; };
  }, [skillId, versionId, runId]);
  const canApprove = isAdmin && readiness?.can_approve && readiness.trial_valid && detail?.status === "success";
  return <section className="my-4 space-y-3 rounded-md border p-4" aria-label="发布前病历试跑">
    <h3 className="font-medium">发布前病历试跑与人工事实核对</h3>
    <p className="text-sm">先选择病历并运行已保存版本。管理员逐项核对事实和原文出处后批准；临床结论仍待药师审核。</p>
    {readiness?.run_id ? <a className="text-primary underline" href={`#encounter-trial-report-${versionId}`}>查看试跑报告（{readiness.run_id}）</a> : <p>尚无本版本的病历试跑。</p>}
    {readiness && !readiness.trial_valid ? <p role="status">试跑尚未满足发布条件：需真实模型、同版本、有效病历和报告引用校验通过。</p> : null}
    {readiness?.approved ? <p>已核对：{readiness.approval?.approved_by} · {readiness.approval?.approved_at} · 范围：事实及原文出处</p> : null}
    {readiness?.approved && readiness.approval?.note ? <p className="whitespace-pre-wrap break-words">核对备注：{readiness.approval.note}</p> : null}
    {isAdmin && !readiness?.approved ? <label className="block text-sm">核对备注（可选，最多 2000 字）
      <Textarea aria-label="核对备注" value={note} maxLength={2000} disabled={busy}
        onChange={(event) => setNote(event.target.value)} placeholder="代核说明或本次事实核对的补充说明" />
    </label> : null}
    {!isAdmin ? <p className="text-sm">人工事实核对批准仅限管理员。</p> : <Button disabled={!canApprove || busy || readiness?.approved}
      onClick={async () => {
        if (!canApprove || !readiness?.run_id) return;
        setBusy(true); setError("");
        try {
          await approveEncounterTrial(skillId, versionId, readiness.run_id, note.trim() || undefined);
          setReadiness(await getEncounterTrialReadiness(skillId, versionId, readiness.run_id));
        } catch (reason) { setError(reason instanceof Error ? reason.message : "批准失败"); }
        finally { setBusy(false); }
      }}>确认已人工核对事实</Button>}
    {error ? <p role="alert">{error}</p> : null}
    <div id={`encounter-trial-report-${versionId}`}>
      {detail?.output_object ? <PatientRecordReport report={detail.output_object} /> : detail?.output ? <pre className="whitespace-pre-wrap">{detail.output}</pre> : null}
    </div>
  </section>;
}
