"use client";

import { RunResultRenderer } from "@/components/skill-run/RunResultRenderer";
import { previewRunResultDetail } from "@/components/skill-run/runResultDetail";
import { generalRunKnowledgeSourceOwner } from "@/lib/knowledge-source-preview";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { TableReviewPrepare } from "@/components/skill-run/TableReviewPrepare";
import { ApiRequestError, cancelSavedVersionPreview, downloadContentAsset, getSavedVersionPreview, runContentGeneralValidation,
  uploadFiles, validateContentDeploymentAsset, type ContentDeployment, type ContentDeploymentItem, type SavedVersionPreviewDetail } from "@/lib/api";
import type { TableMapping } from "@/components/skill-run/table-review-types";

export function ContentGeneralValidation({ deploymentId, item, disabled, onChange }: {
  deploymentId: string; item: ContentDeploymentItem; disabled: boolean; onChange: (value: ContentDeployment) => void;
}) {
  const skillId = String(item.target_refs.skill_id || "");
  const versionId = String(item.target_refs.skill_version_id || "");
  const batch = item.family === "general_workflow_v2";
  const storageKey = `yxdp2:content-proof:${deploymentId}:${item.asset_key}:${versionId}`;
  const [runId, setRunId] = useState(() => typeof window === "undefined" ? "" : localStorage.getItem(storageKey) || "");
  const [startPending, setStartPending] = useState(() => typeof window !== "undefined" && localStorage.getItem(storageKey + ":pending") === "true");
  const [recoveryId, setRecoveryId] = useState("");
  const [inputs, setInputs] = useState<Record<string, string>>({});
  const [files, setFiles] = useState<File[]>([]);
  const [prepared, setPrepared] = useState<{ fileId: string; mapping: TableMapping; materialHash: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [repeatConfirmed, setRepeatConfirmed] = useState(false);
  const [review, setReview] = useState<{runId: string; versionId: string; basisHash?: string; detail: SavedVersionPreviewDetail} | null>(null);
  const [resultCorrect, setResultCorrect] = useState(false);
  const payload = item.target_refs.source_payload as { version?: { input_schema?: { fields?: Array<{ key: string; label?: string; type?: string; required?: boolean }> } } } | undefined;
  const fields = payload?.version?.input_schema?.fields || [];
  const terminalFailed = ["failed", "blocked", "cancelled"].includes(status);
  const pendingBatch = item.target_refs.install_stage === "awaiting_single_publish";
  async function validate(repeat = false) {
    if (pendingBatch || !skillId || !versionId) return;
    if ((!runId || repeat) && batch && !prepared) return setError("请先上传表格，预览并确认列对应和审核对象。");
    if ((!runId || repeat) && !batch && !Object.values(inputs).some(v => v.trim()) && !files.length) return setError("请填写单对象材料或选择脱敏文件。");
    setBusy(true); setError("");
    let activeId = repeat ? "" : runId;
    if (repeat) {
      localStorage.setItem(storageKey + ":previous", runId);
      localStorage.removeItem(storageKey); setRunId(""); setStatus("");
    }
    try {
      const inputFiles = activeId ? [] : batch ? [prepared!.fileId] : files.length ? await uploadFiles(files) : [];
      const values = batch && prepared ? { file: prepared.fileId, mapping: JSON.stringify(prepared.mapping) } : inputs;
      if (!activeId) { setStartPending(true); localStorage.setItem(storageKey + ":pending", "true"); }
      const proof = await runContentGeneralValidation(skillId, versionId, values, {
        inputFiles, runId: activeId || undefined, onRunId: id => {
          activeId = id; setStartPending(false); localStorage.removeItem(storageKey + ":pending"); setRunId(id); setStatus("running"); localStorage.setItem(storageKey, id);
        },
      });
      setStatus("success");
      const detail = await getSavedVersionPreview(proof);
      if (detail.run_id !== proof || detail.skill_id !== skillId || detail.skill_version_id !== versionId || detail.status !== 'success') throw new Error('试跑结果与当前候选不一致。');
      setReview({runId: proof, versionId, basisHash: detail.skill_version_snapshot?.reference_basis_hash,
        detail});
      setResultCorrect(false);
    } catch (caught) {
      if (!activeId && caught instanceof ApiRequestError && caught.status >= 400 && caught.status < 500) {
        setStartPending(false); localStorage.removeItem(storageKey + ":pending");
      }
      setError(caught instanceof Error ? caught.message : "验证未完成，请继续查询运行记录。");
      if (activeId) try { setStatus((await getSavedVersionPreview(activeId)).status); } catch { /* Keep the ID for recovery. */ }
    } finally { setBusy(false); setRepeatConfirmed(false); }
  }
  async function recover() {
    try {
      const detail = await getSavedVersionPreview(recoveryId.trim());
      if (detail.skill_id !== skillId || detail.skill_version_id !== versionId) throw new Error("运行编号与本次目标版本不一致。");
      setRunId(detail.run_id); setStatus(detail.status); localStorage.setItem(storageKey, detail.run_id);
      setStartPending(false); localStorage.removeItem(storageKey + ":pending"); setError("");
    } catch (caught) { setError(caught instanceof Error ? caught.message : "运行记录未核对成功。"); }
  }
  async function cancel() {
    try {
      const result = await cancelSavedVersionPreview(runId);
      setError(result.cancelled ? "运行已停止，可查询最终记录。" : "已请求停止，等待后台确认；运行编号已保留。");
    } catch (caught) { setError(caught instanceof Error ? caught.message : "停止请求未完成。"); }
  }
  if (["validated", "activated"].includes(item.status)) return null;
  return <section className="space-y-3 rounded-md border border-border p-4">
    <h3 className="text-sm font-medium">{batch ? "批量验证" : "单对象验证"}</h3>
    {pendingBatch ? <p className="text-sm text-muted-foreground">先完成单对象验证，再发布单对象并准备批量。</p> : <>
      <p className="text-xs text-muted-foreground">使用本次目标版本和脱敏材料。资料核对通过后才能正式启用。</p>
      {batch ? <TableReviewPrepare key={versionId} generic skillId={skillId} versionId={versionId} canRun={!busy && !disabled} onPrepared={setPrepared} /> : <>
        {fields.map(field => <label key={field.key} className="block text-sm">{field.label || "审核材料"}{field.required ? "（必填）" : ""}
          <textarea aria-label={field.label || "审核材料"} className="mt-1 min-h-24 w-full rounded-md border bg-background p-2" disabled={busy || disabled}
            value={inputs[field.key] || ""} onChange={e => setInputs(previous => ({ ...previous, [field.key]: e.target.value }))} />
        </label>)}
        <label className="block text-sm">单对象脱敏文件（可选）<Input aria-label="单对象脱敏文件" type="file" multiple disabled={busy || disabled}
          onChange={e => setFiles(Array.from(e.target.files || []))} /></label>
      </>}
      {runId ? <div className="text-xs"><p>运行编号：{runId}</p><a className="text-primary underline" href={`/skill-runs/${encodeURIComponent(runId)}`} target="_blank" rel="noreferrer">查看运行详情</a>{batch ? <Button variant="outline" onClick={() => void downloadContentAsset(`/skill-runs/${encodeURIComponent(runId)}/table-review/export`, `${runId}.xlsx`).catch(caught => setError(caught.message))}>下载结果表</Button> : null}</div> : null}
      {startPending && !runId ? <div className="space-y-2"><p className="text-sm">上次启动结果不明，请先核对运行记录，填回原运行编号。核对前不能重新试跑。</p><Input aria-label="恢复运行编号" value={recoveryId} onChange={e => setRecoveryId(e.target.value)} /><Button variant="outline" disabled={!recoveryId.trim() || busy} onClick={() => void recover()}>核对原运行</Button></div> : null}
      <div className="flex flex-wrap gap-2"><Button disabled={busy || disabled || (startPending && !runId) || (!runId && batch && !prepared)} onClick={() => void validate()}>
        {busy ? "正在验证…" : runId ? "继续查询并核对" : batch ? "开始批量验证" : "开始单对象验证"}</Button>
        {runId && !["success", "failed", "blocked", "cancelled"].includes(status) ? <Button variant="outline" onClick={() => void cancel()}>请求停止试跑</Button> : null}
      </div>
      {terminalFailed ? <div className="space-y-2"><label className="flex gap-2 text-sm"><input type="checkbox" checked={repeatConfirmed} onChange={e => setRepeatConfirmed(e.target.checked)} />原运行已结束，我确认用当前材料重新试跑</label>
        <Button variant="outline" disabled={!repeatConfirmed || busy || disabled} onClick={() => void validate(true)}>重新试跑</Button></div> : null}
      {review && review.versionId === versionId && review.runId === runId && <div className="space-y-2">
        <RunResultRenderer detail={previewRunResultDetail(review.detail)} runPurpose="studio_eval" sourceOwner={generalRunKnowledgeSourceOwner(review.runId)} />
        <label className="flex gap-2 text-sm"><input type="checkbox" checked={resultCorrect} onChange={e => setResultCorrect(e.target.checked)} />我已核对本次试跑结果，结果正确</label>
        <Button disabled={!resultCorrect || busy || disabled} onClick={async () => {
          setBusy(true); setError('');
          try { onChange(await validateContentDeploymentAsset(deploymentId, item.asset_key, review.runId,
            {result_correct: true, reviewed_version_id: review.versionId, reviewed_basis_hash: review.basisHash})); }
          catch (caught) { setError(caught instanceof Error ? caught.message : '结果核对未保存。'); }
          finally { setBusy(false); }
        }}>确认结果并提交验证</Button>
      </div>}
    </>}
    {error ? <p role="alert" className="break-words text-sm text-destructive">{error}</p> : null}
  </section>;
}
