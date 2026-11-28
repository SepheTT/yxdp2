"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { PatientRecordPicker, type PendingRecordSelection } from "@/components/chat/PatientRecordPicker";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { AuthorResult } from "@/components/result-view/AuthorResult";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  cancelSavedVersionPreview, createAuthoringWorkspace, draftAuthoringFormFromText, getAuthoringForm,
  getSavedVersionPreview, startAuthoringWorkspaceRun, updateAuthoringWorkspace, uploadLibraryFiles,
  type AbilityAuthoringFormInput, type AuthoringFormDraft, type SavedVersionPreviewDetail,
  type WorkspaceMaterial, type WorkspaceSections,
} from "@/lib/api";
import { ResumeFormsDialog } from "./ResumeFormsDialog";

const ENTRY = "record-writing";
const RUNNING = new Set(["running", "pending", "queued"]);
const blank: AbilityAuthoringFormInput = { mode: "ability", processing: "encounter", name: "病历报告",
  purpose: "", input: "", checks: "", steps: "", output: "", basis: "", notes: "", assets: [], basis_file_ids: [] };

export function NewAuthoringWorkspace({ initial }: { initial?: AuthoringFormDraft }) {
  const [draft, setDraft] = useState(initial);
  const [form, setForm] = useState<AbilityAuthoringFormInput>((initial?.form as AbilityAuthoringFormInput) || blank);
  const [text, setText] = useState(initial?.form.authoring_entry?.original_text || "");
  const [sections, setSections] = useState<WorkspaceSections>(initial?.workspace?.shape?.sections || []);
  const [materials, setMaterials] = useState(initial?.workspace?.materials || {});
  const [labels, setLabels] = useState<Partial<Record<"primary" | "secondary", string>>>({});
  const [step, setStep] = useState(initial?.workspace?.attempts.length ? "result" : initial?.workspace?.shape?.sections.length ? "materials" : "request");
  const [picker, setPicker] = useState<"primary" | "secondary" | null>(null);
  const [resume, setResume] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState<SavedVersionPreviewDetail>();
  const [historyRun, setHistoryRun] = useState<string>();
  const createId = useRef<string>();
  const pending = useRef<{request_key: string; expected_workspace_revision: number; purpose: "initial"}>();
  const workspace = draft?.workspace;
  const active = workspace?.attempts.find(attempt => attempt.active) || workspace?.attempts[0];
  const shownRun = historyRun || workspace?.current?.run_id || active?.run_id;
  const returnTo = typeof window !== "undefined" && new URL(window.location.href).searchParams.get("returnTo") === "/my-skills"
    ? "/my-skills" : "/skill-studio";

  useEffect(() => {
    if (!shownRun || !draft?.form_draft_id) return;
    const id = draft.form_draft_id;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const result = await getSavedVersionPreview(shownRun!);
        if (disposed) return;
        setPreview(result);
        if (RUNNING.has(result.status)) { timer = setTimeout(read, 1600); return; }
        const saved = await getAuthoringForm(id);
        if (!disposed) setDraft(saved);
      } catch {
        if (!disposed) setPreview(undefined);
      }
    }
    void read();
    return () => { disposed = true; clearTimeout(timer); };
  }, [draft?.form_draft_id, shownRun]);

  async function action(task: () => Promise<void>) {
    setBusy(true); setError("");
    try { await task(); } catch { setError("这次操作未完成。请核对工作说明、试用材料和参考资料后重试。"); }
    finally { setBusy(false); }
  }

  async function save(sectionList: WorkspaceSections | undefined, saveMaterials = false) {
    const input = { ...form, authoring_entry: { original_text: text, route: "encounter" as const } };
    let saved = draft;
    if (!saved) {
      createId.current ||= crypto.randomUUID();
      saved = await createAuthoringWorkspace(createId.current, ENTRY, input);
      setDraft(saved);
      const url = new URL(window.location.href);
      url.searchParams.set("draft_id", saved.form_draft_id);
      window.history.replaceState(null, "", url);
    }
    const unchanged = JSON.stringify(saved.form.authoring_entry?.original_text) === JSON.stringify(text)
      && saved.form.name === form.name && JSON.stringify(saved.form.assets) === JSON.stringify(form.assets)
      && JSON.stringify(saved.form.basis_file_ids) === JSON.stringify(form.basis_file_ids);
    const sameSections = sectionList === undefined || JSON.stringify(sectionList) === JSON.stringify(saved.workspace?.shape?.sections);
    const sameMaterials = !saveMaterials || JSON.stringify(materials) === JSON.stringify(saved.workspace?.materials);
    if (!unchanged || !sameSections || !sameMaterials) {
      saved = await updateAuthoringWorkspace(saved.form_draft_id, {
        expected_workspace_revision: saved.workspace!.workspace_revision,
        form: input, ...(sectionList !== undefined && { shape: { sections: sectionList } }),
        ...(saveMaterials && { materials }),
      });
      setDraft(saved);
      setSections(saved.workspace!.shape?.sections || []);
      setMaterials(saved.workspace!.materials);
      pending.current = undefined;
    }
    return saved;
  }

  async function prepare() {
    await save(undefined);
    const proposed = await draftAuthoringFormFromText(text);
    if (proposed.task_intent?.kind === "checking" || proposed.multi_step) {
      setError("这项工作可以从通用创建入口继续。你的工作说明已保存。");
      return;
    }
    const suggested = (proposed.writing_sections || []).map(({ title, source_quotes }) => ({ title, source_quotes }));
    setSections(suggested.length ? suggested : [{ title: "", source_quotes: [""] }]);
    setStep("materials");
    if (!suggested.length) setError("这份报告要写哪些部分？可以从工作说明中选一句作为每部分的要求。");
  }

  function choose(record: PendingRecordSelection) {
    if (!picker) return;
    setLabels(current => ({ ...current, [picker]: record.label }));
    setMaterials(current => ({ ...current, [picker]: { adapter_key: ENTRY, material_id: record.encounterId,
      material_revision: record.versionId } satisfies WorkspaceMaterial }));
  }

  async function attach(files: FileList | null, role: "reference" | "output_sample") {
    if (!files?.length) return;
    const uploaded = await uploadLibraryFiles({ files: Array.from(files), library_category: "my_files",
      visibility_scope: "user", upload_origin: "authoring_form" });
    const ids = [...uploaded.files.map(file => file.file_id), ...uploaded.skipped.flatMap(file => file.existing_file_id || [])];
    setForm(current => role === "reference"
      ? { ...current, basis_file_ids: [...new Set([...current.basis_file_ids, ...ids])] }
      : { ...current, assets: [...current.assets.filter(asset => !ids.includes(asset.file_id)), ...ids.map(file_id => ({ file_id, role }))] });
    if (uploaded.failed.length) setError("部分文件未上传。可以重新选择文件。");
  }

  async function start() {
    const saved = await save(sections, true);
    const resumable = saved.workspace!.attempts.find(attempt => attempt.active && attempt.status === "pending");
    pending.current ||= { request_key: resumable?.request_key || crypto.randomUUID(),
      expected_workspace_revision: resumable?.expected_workspace_revision ?? saved.workspace!.workspace_revision,
      purpose: "initial" };
    const response = await startAuthoringWorkspaceRun(saved.form_draft_id, pending.current);
    if (!response.ok) throw new Error("trial");
    setHistoryRun(response.headers.get("X-Run-Id") || undefined);
    setDraft(await getAuthoringForm(saved.form_draft_id));
    setStep("result");
    await response.body?.pipeTo(new WritableStream());
    setDraft(await getAuthoringForm(saved.form_draft_id));
    pending.current = undefined;
  }

  async function cancel() {
    if (shownRun) {
      await cancelSavedVersionPreview(shownRun);
      setDraft(await getAuthoringForm(draft!.form_draft_id));
    }
  }

  return <>
    <Header breadcrumbs={[{ label: "创作中心", href: returnTo }, { label: "写病历报告" }]} />
    <Main className="max-w-[1060px] space-y-5">
      <div className="flex items-center justify-between">
        <h1 className="text-page-title">写病历报告</h1>
        <Button variant="outline" onClick={() => setResume(true)}>继续上次的创建</Button>
      </div>
      {error && <p role="alert" className="text-sm text-danger-fg">{error}</p>}
      {step === "request" && <Card className="space-y-4 p-5">
        <h2 className="text-lg font-semibold">工作说明</h2>
        <Textarea rows={12} aria-label="工作说明" placeholder="像交代同事一样，写下这份报告要做什么。" value={text}
          disabled={busy} onChange={event => setText(event.target.value)} />
        <div className="flex gap-4">
          <label>参考资料 <input type="file" multiple disabled={busy} onChange={event => void action(() => attach(event.target.files, "reference"))} /></label>
          <label>结果示例 <input type="file" multiple disabled={busy} onChange={event => void action(() => attach(event.target.files, "output_sample"))} /></label>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" disabled={busy || !text.trim()} onClick={() => void action(async () => { await save(undefined); })}>保存待试跑</Button>
          <Button disabled={busy || !text.trim()} onClick={() => void action(prepare)}>去试一试</Button>
        </div>
      </Card>}
      {step === "materials" && <Card className="space-y-4 p-5">
        <h2 className="text-lg font-semibold">这次拿什么试</h2>
        {(["primary", "secondary"] as const).map(slot => <div className="flex items-center gap-2" key={slot}>
          <Button variant="outline" disabled={busy} onClick={() => setPicker(slot)}>{materials[slot] ? "更换病历" : slot === "primary" ? "选择病历" : "选择第二份病历（选填）"}</Button>
          {materials[slot] && <span>{labels[slot] || (slot === "primary" ? "已选本次病历" : "已选第二份病历")}</span>}
        </div>)}
        <Link href="/patient-records" className="text-sm text-primary underline">去病历中心</Link>
        <h3 className="font-medium">报告会写哪些部分</h3>
        {sections.map((section, index) => <div key={section.key || index} className="grid grid-cols-[10rem_1fr] gap-2">
          <Input aria-label={`第 ${index + 1} 部分标题`} value={section.title} disabled={busy}
            onChange={event => setSections(old => old.map((item, i) => i === index ? { ...item, title: event.target.value } : item))} />
          <Textarea aria-label={`第 ${index + 1} 部分的工作说明原句`} rows={2} value={section.source_quotes.join("\n\n")} disabled={busy}
            onChange={event => setSections(old => old.map((item, i) => i === index ? { ...item, source_quotes: [event.target.value] } : item))} />
        </div>)}
        <Button variant="ghost" disabled={busy || sections.length >= 20} onClick={() => setSections(old => [...old, {title: "", source_quotes: [""]}])}>增加一部分</Button>
        <div className="flex gap-2">
          <Button variant="ghost" disabled={busy} onClick={() => setStep("request")}>返回工作说明</Button>
          <Button variant="outline" disabled={busy} onClick={() => void action(async () => { await save(sections.length && sections.every(section => section.title && section.source_quotes.every(quote => quote.trim())) ? sections : undefined, true); })}>保存待试跑</Button>
          <Button disabled={busy || !materials.primary || !sections.length || sections.some(section => !section.title || section.source_quotes.some(quote => !quote.trim()))}
            onClick={() => void action(start)}>开始试跑</Button>
        </div>
      </Card>}
      {shownRun && <Card className="space-y-3 p-5">
        <h2 className="text-lg font-semibold">试跑结果</h2>
        {preview?.run_id === shownRun && preview.result_view
          ? <AuthorResult runId={shownRun} view={{ ...preview.result_view, editable: false }} showExport={false} />
          : RUNNING.has(preview?.status || active?.status || "") ? <p role="status">正在处理病历并整理报告。</p>
          : <p>这次没有可查看的正文。可以更换材料或重试。</p>}
        {RUNNING.has(preview?.status || "") && <Button variant="outline" onClick={() => void action(cancel)}>停止试跑</Button>}
        {!busy && !RUNNING.has(preview?.status || "") && !workspace?.current && <Button variant="outline" onClick={() => setStep("materials")}>回到试用材料</Button>}
      </Card>}
      <PatientRecordPicker open={picker !== null} onClose={() => setPicker(null)} mode="select_material"
        onSelect={choose} numberType="medical_record_no" title="选择试用病历" />
      <ResumeFormsDialog open={resume} onClose={() => setResume(false)}
        onSelect={id => window.location.assign(`/skill-studio/create?draft_id=${encodeURIComponent(id)}&returnTo=${encodeURIComponent(returnTo)}`)} />
    </Main>
  </>;
}
