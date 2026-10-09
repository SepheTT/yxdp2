"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { operateAuthoringBundleAsset, submitGeneralAuthoringCandidate, uploadLibraryFiles,
  type AuthoringBundleAsset, type AuthoringFormAssetRole, type BundleAssetOperationRequest, type GeneralAuthoringSession } from "@/lib/api";

export function AuthoringBundleAssets({ session, disabled, onChange }: {
  session: GeneralAuthoringSession; disabled: boolean; onChange: (session: GeneralAuthoringSession) => void;
}) {
  const [role, setRole] = useState<AuthoringFormAssetRole>("template");
  const [target, setTarget] = useState<AuthoringBundleAsset | null>(null);
  const [file, setFile] = useState<{ id: string; name: string } | null>(null);
  const [request, setRequest] = useState<BundleAssetOperationRequest | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const spec = session.current?.skill_spec as { runtime_mode?: string } | undefined;
  if (session.object_type !== "skill" || spec?.runtime_mode !== "deep_agent") return null;
  const locked = disabled || busy || session.state !== "ready";
  async function upload(files: FileList | null) {
    if (!files?.[0]) return;
    setBusy(true); setError(null);
    try {
      const uploaded = await uploadLibraryFiles({ files: [files[0]], library_category: "my_files", visibility_scope: "user", upload_origin: "authoring_form" });
      const item = uploaded.files[0];
      const skipped = uploaded.skipped.find(f => f.existing_file_id);
      if (item) setFile({ id: item.file_id, name: item.original_name });
      else if (skipped) setFile({ id: skipped.existing_file_id!, name: skipped.original_name });
      else setError("文件上传未完成，请重新选择。");
      setRequest(null);
    } catch { setError("文件上传未完成，当前文件清单保留。"); }
    finally { setBusy(false); }
  }
  function confirm(action: "add" | "replace" | "delete", selected: AuthoringBundleAsset | null = target) {
    if (action !== "delete" && !file) return;
    setRequest({ operation_id: crypto.randomUUID(), expected_revision: session.revision, action,
      ...(action === "add" ? {file_id: file!.id, role} : { target_ref: selected!.asset_ref, before_sha256: selected!.sha256, confirmed: true,
        ...(action === "replace" ? {file_id: file!.id} : {}) }) });
    setTarget(selected); setError(null);
  }
  async function execute() {
    if (!request) return;
    setBusy(true); setError(null);
    try {
      onChange(await operateAuthoringBundleAsset(session.session_id, request));
      setRequest(null); setTarget(null); setFile(null);
    } catch { setError("操作未完成或目录已变化。所选文件和确认目标仍保留，请重新读取会话后核对；重试使用同一个操作编号。"); }
    finally { setBusy(false); }
  }
  async function review() {
    if (!session.current) return;
    setBusy(true); setError(null);
    try { onChange(await submitGeneralAuthoringCandidate(session.session_id, { expected_revision: session.revision, candidate: session.current })); }
    catch { setError("候选核对失败，当前文件清单保留。"); }
    finally { setBusy(false); }
  }
  return <section className="space-y-3 rounded-md border p-3" aria-label="能力目录文件">
    <h3 className="text-sm font-medium">能力目录文件</h3>
    <p className="text-xs text-muted-foreground">新增、替换和删除只在此确认。SHA-256 核对继承和上传源；正文修改见候选。文件改动后需重新核对候选并试跑。</p>
    <ul className="space-y-2 text-xs">{session.bundle_assets?.files.map(asset => <li key={asset.asset_ref} className="break-all">
      <p>{asset.path} · {asset.size_bytes} bytes{asset.source_kind === "candidate_text" ? " · 候选文字，尚未落版" : ""}</p><p>SHA-256：{asset.sha256}</p>
      {asset.source_kind !== 'candidate_text' && !['SKILL.md', 'skill.pkg.json', 'checksums.json'].includes(asset.path) && <div className="flex gap-2">
        <Button size="sm" variant="outline" disabled={locked || !!request} onClick={() => {setTarget(asset); setRequest(null); setFile(null);}}>选择替换目标</Button>
        <Button size="sm" variant="outline" disabled={locked || !!request} onClick={() => confirm("delete", asset)}>删除 {asset.path}</Button>
      </div>}
    </li>)}</ul>
    {target && <p className="break-all text-xs">选定目标：{target.path} · 旧 SHA-256：{target.sha256}</p>}
    <label className="block text-xs">新增文件用途 <select aria-label="新增文件用途" value={role} disabled={locked || !!target || !!request} onChange={e => { setRole(e.target.value as AuthoringFormAssetRole); setRequest(null); }}>
      {Object.entries({input_sample: "输入样例", output_sample: "输出样例", template: "模板", reference: "参考文件", script: "脚本", readme: "使用说明"}).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
    </select></label>
    <input type="file" aria-label="上传能力目录文件" disabled={locked || !!request} onChange={e => void upload(e.target.files)} />
    {file && <p className="text-xs">已选择：{file.name}</p>}
    <div className="flex gap-2"><Button size="sm" disabled={locked || !file || !!request} onClick={() => confirm(target ? "replace" : "add")}>{target ? "确认替换目标" : "添加到目录"}</Button>
      {target && <Button size="sm" variant="outline" disabled={busy} onClick={() => {setTarget(null); setRequest(null);}}>取消选择</Button>}</div>
    {request && <div role="dialog" aria-label="确认文件操作" className="space-y-2 border p-3 text-xs">
      <p className="break-all">{request.action === "delete" ? "删除" : request.action === "replace" ? "替换" : "新增"}：{target?.path || file?.name} · revision {request.expected_revision}</p>
      {request.before_sha256 && <p className="break-all">旧 SHA-256：{request.before_sha256}</p>}
      <p>操作仅影响新版本；文件库原件与旧版本保留。</p>
      <Button size="sm" disabled={locked} onClick={() => void execute()}>确认执行</Button>
      <Button size="sm" variant="outline" disabled={busy} onClick={() => setRequest(null)}>取消</Button>
    </div>}
    {session.validation?.blocking.includes("asset_review_required") && <Button size="sm" disabled={locked} onClick={() => void review()}>重新核对候选与目录</Button>}
    {error && <p role="alert" className="text-xs">{error}</p>}
  </section>;
}
