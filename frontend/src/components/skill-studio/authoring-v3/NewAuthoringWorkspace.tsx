"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { PatientRecordPicker, type PendingRecordSelection } from "@/components/chat/PatientRecordPicker";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import EnhancedFilePicker from "@/components/skill-editor/EnhancedFilePicker";
import { AuthorResult } from "@/components/result-view/AuthorResult";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  ApiRequestError, cancelSavedVersionPreview, createAuthoringForm, createAuthoringWorkspace, diagnoseAuthoringWorkspace, draftAuthoringFormFromText, getAuthoringForm, getLibraryFile,
  getSavedVersionPreview, startAuthoringWorkspaceRun, updateAuthoringWorkspace, uploadLibraryFiles,
  type AbilityAuthoringFormInput, type AuthoringFormDraft, type SavedVersionPreviewDetail,
  type WorkspaceChange, type WorkspaceMark, type WorkspaceMaterial, type WorkspaceResultUnit,
  type WorkspaceRun, type WorkspaceSections, type WorkspaceUpdate,
} from "@/lib/api";
import { ResumeFormsDialog } from "./ResumeFormsDialog";
import { WorkspaceComparison } from "./WorkspaceComparison";

const ENTRY = "record-writing";
const RUNNING = new Set(["running", "pending", "queued"]);
const blank: AbilityAuthoringFormInput = { mode: "ability", processing: "encounter", name: "未命名技能",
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
  const [referencePicker, setReferencePicker] = useState(false);
  const [referenceNames, setReferenceNames] = useState<Record<string, string>>({});
  const [needsGeneralEntry, setNeedsGeneralEntry] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState<SavedVersionPreviewDetail>();
  const [historyRun, setHistoryRun] = useState<string>();
  const [materialBaseRun, setMaterialBaseRun] = useState<string>();
  const [unitId, setUnitId] = useState("");
  const [feedbackText, setFeedbackText] = useState("");
  const revisionKey = useRef<{stamp: string; request_key: string}>();
  const followUpKey = useRef<WorkspaceRun>();
  const selectedVersion = typeof window === "undefined" ? null : new URL(window.location.href).searchParams.get("version_id");
  const createId = useRef<string>();
  const pending = useRef<{request_key: string; expected_workspace_revision: number; purpose: "initial"}>();
  const workspace = draft?.workspace;
  const active = workspace?.attempts.find(attempt => attempt.active) || workspace?.attempts[0];
  const versionRun = selectedVersion && workspace?.attempts.find(attempt => attempt.version_id === selectedVersion)?.run_id;
  const currentRun = workspace?.current?.run_id;
  const currentVersion = workspace?.current?.version_id;
  const retryBase = active?.purpose === "material" && workspace?.attempts.find(
    attempt => attempt.can_revise && attempt.run_id === active.base_run_id);
  const partialBase = retryBase || workspace?.attempts.find(attempt => attempt.can_revise);
  const defaultRun = currentRun || (active && RUNNING.has(active.status) ? active.run_id : partialBase?.run_id || active?.run_id);
  const shownRun = historyRun || versionRun || defaultRun;
  const shownAttempt = workspace?.attempts.find(attempt => attempt.run_id === shownRun);
  const reservedInitial = shownAttempt?.active && shownAttempt.purpose === "initial" && shownAttempt.reserved
    ? shownAttempt : undefined;
  const revisionBaseVersion = currentRun ? (shownRun === currentRun ? currentVersion : undefined)
    : shownAttempt?.can_revise ? shownAttempt.version_id : undefined;
  const materialBase = !currentRun && workspace?.attempts.find(
    attempt => attempt.run_id === materialBaseRun && attempt.can_revise);
  const materialVersion = materialBaseRun === currentRun ? currentVersion : materialBase ? materialBase.version_id : undefined;
  const materialSections = (materialBase && materialBase.shape?.sections) || sections;
  const reviewSent = workspace?.review_target?.version_id === currentVersion && Boolean(currentVersion);
  const released = workspace?.current_published || workspace?.current_previously_published;
  const currentAttempt = workspace?.attempts.find(attempt => attempt.run_id === currentRun);
  const followUps = workspace?.attempts.filter(attempt => attempt.version_id === currentVersion && attempt.base_run_id === currentRun
    && (attempt.purpose === "secondary" || attempt.purpose === "repeat")) || [];
  const workingFeedback = currentRun ? workspace?.feedback[currentRun] : undefined;
  const unhandled = workingFeedback?.marks?.filter(mark => workingFeedback.changes?.find(change => change.mark_id === mark.mark_id)?.choice !== "skip").length || 0;
  const feedback = shownRun ? workspace?.feedback[shownRun] : undefined;
  const view = shownRun ? workspace?.views[shownRun] : undefined;
  const isWorkingResult = defaultRun === shownRun;
  const delta = feedback?.reference_delta || { add_file_ids: [], remove_file_ids: [] };
  const referenceIds = [...new Set([...(step === "result" && shownAttempt?.reference_file_ids
    ? shownAttempt.reference_file_ids : form.basis_file_ids), ...delta.add_file_ids])];
  const referenceListKey = referenceIds.join(',');
  const returnTo = typeof window !== "undefined" && new URL(window.location.href).searchParams.get("returnTo") === "/my-skills"
    ? "/my-skills" : "/skill-studio";

  useEffect(() => {
    if (!shownRun || !draft?.form_draft_id || shownAttempt?.reserved) return;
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
  }, [draft?.form_draft_id, shownRun, shownAttempt?.reserved, view?.result_digest]);

  useEffect(() => {
    if (!draft) return;
    setForm(draft.form as AbilityAuthoringFormInput);
    setText(draft.form.authoring_entry?.original_text || "");
    setSections(draft.workspace?.shape?.sections || []);
    // A new working version carries the saved wording and sections.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentVersion]);
  useEffect(() => { setUnitId(""); setFeedbackText(""); }, [shownRun]);

  useEffect(() => {
    if (!referenceListKey) return;
    let active = true;
    void Promise.all(referenceListKey.split(',').map(async id => {
      try { return [id, (await getLibraryFile(id)).original_name] as const; }
      catch { return [id, "当前无法查看的资料"] as const; }
    })).then(rows => { if (active) setReferenceNames(Object.fromEntries(rows)); });
    return () => { active = false; };
  }, [referenceListKey]);

  async function action(task: () => Promise<void>) {
    setBusy(true); setError("");
    try { await task(); } catch (reason) {
      const code = reason instanceof ApiRequestError ? reason.error_code : undefined;
      const messages: Record<string, string> = {
        workspace_diagnosis_unavailable: "暂时没能给出修改建议。标记已保存，可再次查看建议。",
        workspace_result_changed: "试跑结果有变化。请重新确认受影响的位置，其他已选改动仍然保留。",
        workspace_writes_disabled: "新建方式暂时暂停。已保存的试跑结果仍可查看。",
      };
      setError((code && messages[code]) || "这次操作未完成。请核对工作说明、试用材料和参考资料后重试。");
    }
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
    const saved = await save(undefined);
    if (saved.workspace?.writes_enabled === false) throw new ApiRequestError(503, "workspace_writes_disabled");
    setNeedsGeneralEntry(false);
    const proposed = await draftAuthoringFormFromText(text);
    if (proposed.task_intent?.kind !== "writing" || proposed.processing !== "encounter" || proposed.multi_step || proposed.batch_plan) {
      setNeedsGeneralEntry(true);
      setError(proposed.fallback_reason === "model_failed" ? "暂时无法确认怎么试跑。可以重试，或带着原话用原来的方式创建。"
        : "这类工作暂时请用原来的创建方式");
      return;
    }
    if (proposed.name?.trim()) setForm(current => ({ ...current, name: proposed.name }));
    const suggested = (proposed.writing_sections || []).map(({ title, source_quotes }) => ({ title, source_quotes }));
    setSections(suggested.length ? suggested : [{ title: "", source_quotes: [""] }]);
    setStep("materials");
    if (!suggested.length) setError("这份报告要写哪些部分？可以从工作说明中选一句作为每部分的要求。");
  }

  async function openGeneralEntry() {
    const generalDraft = await createAuthoringForm({ create_request_id: crypto.randomUUID(),
      form: { ...form, processing: "material", authoring_entry: { original_text: text, route: null } } });
    window.location.assign(`/skill-studio/create?entry=legacy&draft_id=${encodeURIComponent(generalDraft.form_draft_id)}&returnTo=${encodeURIComponent(returnTo)}`);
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

  async function refreshRun(saved: AuthoringFormDraft, payload: WorkspaceRun) {
    const followUp = payload.purpose === "secondary" || payload.purpose === "repeat";
    try {
      const response = await startAuthoringWorkspaceRun(saved.form_draft_id, payload);
      if (!followUp) setHistoryRun(response.headers.get("X-Run-Id") || undefined);
      setDraft(await getAuthoringForm(saved.form_draft_id));
      if (!followUp) setStep("result");
      await response.body?.pipeTo(new WritableStream());
      setDraft(await getAuthoringForm(saved.form_draft_id));
      setHistoryRun(undefined);
    } catch (reason) {
      const latest = await getAuthoringForm(saved.form_draft_id).catch(() => undefined);
      if (latest) {
        setDraft(latest);
        if (payload.purpose === "initial" && latest.workspace?.attempts.some(
          attempt => attempt.request_key === payload.request_key && attempt.active)) setStep("result");
      }
      throw reason;
    }
  }

  async function followUp(purpose: "secondary" | "repeat") {
    if (!draft || !workspace || !currentVersion || !currentRun) return;
    let saved = draft;
    const selecting = purpose === "secondary" && JSON.stringify(materials.secondary) !== JSON.stringify(workspace.materials.secondary);
    if (selecting) {
      saved = await updateAuthoringWorkspace(draft.form_draft_id, {
        expected_workspace_revision: workspace.workspace_revision,
        materials: { ...workspace.materials, secondary: materials.secondary },
      });
      setDraft(saved);
      setMaterials(saved.workspace!.materials);
      followUpKey.current = undefined;
    }
    if (!followUpKey.current || followUpKey.current.purpose !== purpose || followUpKey.current.base_run_id !== currentRun) {
      const pending = !selecting && followUps.find(attempt => attempt.purpose === purpose && attempt.reserved);
      followUpKey.current = { request_key: pending ? pending.request_key : crypto.randomUUID(),
        expected_workspace_revision: pending ? pending.expected_workspace_revision : saved.workspace!.workspace_revision,
        base_version_id: currentVersion, base_run_id: currentRun, purpose };
    }
    await refreshRun(saved, followUpKey.current);
    followUpKey.current = undefined;
  }

  async function start() {
    if (materialVersion && materialBaseRun && draft && workspace) {
      const selecting = JSON.stringify(materials) !== JSON.stringify(workspace.materials);
      let saved = draft;
      if (selecting) {
        saved = await updateAuthoringWorkspace(draft.form_draft_id, {
          expected_workspace_revision: workspace.workspace_revision, materials,
        });
        setDraft(saved);
        setMaterials(saved.workspace!.materials);
      }
      const resumable = !selecting && workspace.attempts.find(attempt => attempt.active && attempt.reserved
        && attempt.purpose === "material" && attempt.base_run_id === materialBaseRun);
      await refreshRun(saved, { request_key: resumable ? resumable.request_key : crypto.randomUUID(),
        expected_workspace_revision: resumable ? resumable.expected_workspace_revision : saved.workspace!.workspace_revision,
        base_version_id: materialVersion, base_run_id: materialBaseRun, purpose: "material" });
      return;
    }
    if (materialBaseRun) throw new Error("trial");
    const saved = await save(sections, true);
    const resumable = saved.workspace!.attempts.find(attempt => attempt.active && attempt.reserved
      && attempt.purpose === "initial");
    pending.current ||= { request_key: resumable?.request_key || crypto.randomUUID(),
      expected_workspace_revision: resumable?.expected_workspace_revision ?? saved.workspace!.workspace_revision,
      purpose: "initial" };
    await refreshRun(saved, pending.current);
    pending.current = undefined;
  }

  async function updateFeedback(fields: Omit<WorkspaceUpdate, "expected_workspace_revision">) {
    if (!draft || !workspace) return;
    setDraft(await updateAuthoringWorkspace(draft.form_draft_id, {
      expected_workspace_revision: workspace.workspace_revision, feedback_run_id: shownRun, ...fields,
    }));
  }

  async function addMark() {
    if (!shownRun || !view) return;
    const unit = view.units.find(item => item.unit_id === unitId);
    await updateFeedback({ marks: [{ mark_id: crypto.randomUUID(), run_id: shownRun, unit_id: unit?.unit_id || null,
      unit_digest: unit?.unit_digest || view.result_digest, text: feedbackText }] });
    setFeedbackText("");
  }

  async function diagnose() {
    if (!draft || !workspace || !shownRun || !feedback?.marks?.length) return;
    const existing = new Set(feedback.changes?.map(change => change.mark_id));
    const markIds = feedback.marks.filter(mark => !existing.has(mark.mark_id)).map(mark => mark.mark_id);
    if (!markIds.length) return;
    setDraft(await diagnoseAuthoringWorkspace(draft.form_draft_id, {
      expected_workspace_revision: workspace.workspace_revision, run_id: shownRun, mark_ids: markIds,
    }));
  }

  async function revise() {
    if (!draft || !workspace || !revisionBaseVersion || !shownRun) return;
    const resumable = workspace.attempts.find(attempt => attempt.active && attempt.reserved
      && attempt.purpose === "revision" && attempt.base_run_id === shownRun);
    const revision = resumable?.expected_workspace_revision ?? workspace.workspace_revision;
    const stamp = `${shownRun}:${revision}`;
    if (revisionKey.current?.stamp !== stamp) {
      revisionKey.current = { stamp, request_key: resumable?.request_key || crypto.randomUUID() };
    }
    await refreshRun(draft, { request_key: revisionKey.current.request_key, expected_workspace_revision: revision,
      base_version_id: revisionBaseVersion, base_run_id: shownRun, purpose: "revision" });
    revisionKey.current = undefined;
  }

  async function addReference(files: FileList | null) {
    if (!files?.length) return;
    const uploaded = await uploadLibraryFiles({ files: Array.from(files), library_category: "my_files",
      visibility_scope: "user", upload_origin: "authoring_form" });
    const ids = [...uploaded.files.map(file => file.file_id), ...uploaded.skipped.flatMap(file => file.existing_file_id || [])];
    await updateFeedback({ reference_delta: { ...delta, add_file_ids: [...new Set([...delta.add_file_ids, ...ids])] } });
    if (uploaded.failed.length) setError("部分参考资料未能上传。");
  }

  async function toggleReference(id: string) {
    if (step !== "result" || !revisionBaseVersion) {
      setForm(current => ({ ...current, basis_file_ids: current.basis_file_ids.filter(file => file !== id) }));
      return;
    }
    const added = delta.add_file_ids.includes(id);
    await updateFeedback({ reference_delta: {
      add_file_ids: delta.add_file_ids.filter(file => file !== id),
      remove_file_ids: added ? delta.remove_file_ids : delta.remove_file_ids.includes(id)
        ? delta.remove_file_ids.filter(file => file !== id) : [...delta.remove_file_ids, id],
    } });
  }
  const referenceList = referenceIds.length ? <ul className="space-y-1 text-sm">
    {referenceIds.map(id => <li key={id} className="flex items-center gap-2">
      <span>{referenceNames[id] || "参考资料"}</span>
      <Button variant="ghost" size="sm" disabled={busy} onClick={() => void action(() => toggleReference(id))}>
        {delta.remove_file_ids.includes(id) ? "撤销移除" : "移除"}
      </Button>
    </li>)}
  </ul> : null;

  async function cancel() {
    if (shownRun) {
      if (reservedInitial) {
        await updateAuthoringWorkspace(draft!.form_draft_id, {
          expected_workspace_revision: workspace!.workspace_revision, cancel_reserved_key: reservedInitial.request_key,
        });
        pending.current = undefined;
      } else {
        await cancelSavedVersionPreview(shownRun);
      }
      setDraft(await getAuthoringForm(draft!.form_draft_id));
    }
  }

  return <>
    <Header breadcrumbs={[{ label: "创作中心", href: returnTo }, { label: "新建技能" }]} />
    <Main className="max-w-[1060px] space-y-5">
      <div className="flex items-center justify-between">
        <h1 className="text-page-title">新建技能</h1>
        <Button variant="outline" onClick={() => setResume(true)}>继续上次的创建</Button>
      </div>
      {error && <p role="alert" className="text-sm text-danger-fg">{error}</p>}
      {step === "request" && <Card className="space-y-4 p-5">
        <h2 className="text-lg font-semibold">工作说明</h2>
        <Textarea rows={12} aria-label="工作说明" placeholder="像交代同事一样，写下要做什么、希望得到什么结果。" value={text}
          disabled={busy} onChange={event => { setText(event.target.value); setNeedsGeneralEntry(false); setError(""); }} />
        <div className="flex gap-4">
          <label>参考资料 <input type="file" multiple disabled={busy} onChange={event => void action(() => attach(event.target.files, "reference"))} /></label>
          <label>结果示例 <input type="file" multiple disabled={busy} onChange={event => void action(() => attach(event.target.files, "output_sample"))} /></label>
        </div>
        {referenceList}
        <div className="flex gap-2">
          <Button variant="outline" disabled={busy} onClick={() => setReferencePicker(true)}>从资料库选择</Button>
          {needsGeneralEntry && <Button variant="outline" disabled={busy} onClick={() => void action(openGeneralEntry)}>带上原话去创建</Button>}
          <Button variant="outline" disabled={busy || !text.trim()} onClick={() => void action(async () => { await save(undefined); })}>保存待试跑</Button>
          <Button disabled={busy || !text.trim()} onClick={() => void action(prepare)}>去试一试</Button>
        </div>
        <Link className="inline-block text-sm text-muted-foreground underline" href={`/skill-studio/create?entry=legacy&returnTo=${encodeURIComponent(returnTo)}`}>用原来的方式创建</Link>
      </Card>}
      {step === "materials" && <Card className="space-y-4 p-5">
        <h2 className="text-lg font-semibold">这次拿什么试</h2>
        <div className="flex items-center gap-2">
          <Button variant="outline" disabled={busy} onClick={() => setPicker("primary")}>{materials.primary ? "更换病历" : "选择病历"}</Button>
          {materials.primary && <span>{labels.primary || "已选本次病历"}</span>}
        </div>
        <Link href="/patient-records" className="text-sm text-primary underline">去病历中心</Link>
        <h3 className="font-medium">报告会写哪些部分</h3>
        {materialSections.map((section, index) => <div key={section.key || index} className="grid grid-cols-[10rem_1fr] gap-2">
          <Input aria-label={`第 ${index + 1} 部分标题`} value={section.title} disabled={busy || Boolean(materialVersion)}
            onChange={event => setSections(old => old.map((item, i) => i === index ? { ...item, title: event.target.value } : item))} />
          <Textarea aria-label={`第 ${index + 1} 部分的工作说明原句`} rows={2} value={section.source_quotes.join("\n\n")} disabled={busy || Boolean(materialVersion)}
            onChange={event => setSections(old => old.map((item, i) => i === index ? { ...item, source_quotes: [event.target.value] } : item))} />
        </div>)}
        <Button variant="ghost" disabled={busy || Boolean(materialVersion) || sections.length >= 20} onClick={() => setSections(old => [...old, {title: "", source_quotes: [""]}])}>增加一部分</Button>
        <div className="flex gap-2">
          <Button variant="ghost" disabled={busy} onClick={() => setStep(materialBaseRun || currentVersion ? "result" : "request")}>{materialBaseRun || currentVersion ? "返回结果" : "返回工作说明"}</Button>
          {!materialVersion && !materialBaseRun && <Button variant="outline" disabled={busy} onClick={() => void action(async () => { await save(sections.length && sections.every(section => section.title && section.source_quotes.every(quote => quote.trim())) ? sections : undefined, true); })}>保存待试跑</Button>}
          <Button disabled={busy || !materials.primary || Boolean(materialBaseRun && !materialVersion)
            || (!materialVersion && (!sections.length || sections.some(section => !section.title || section.source_quotes.some(quote => !quote.trim()))))}
            onClick={() => void action(start)}>开始试跑</Button>
        </div>
      </Card>}
      {step === "result" && workspace && workspace.attempts.length > 1 && <div className="flex flex-wrap items-center gap-2">
        <Button variant="outline" onClick={() => setHistoryRun(defaultRun)}>继续上次结果</Button>
        {workspace.attempts.map((attempt, index) => <Button key={attempt.request_key} variant="ghost"
          onClick={() => setHistoryRun(attempt.run_id)}>试跑 {workspace.attempts.length - index}{attempt.status === "unavailable" ? "（无法查看）" : ""}</Button>)}
      </div>}
      {shownRun && step === "result" && <Card className="space-y-3 p-5">
        <h2 className="text-lg font-semibold">{isWorkingResult ? "试跑结果" : "之前的试跑结果"}</h2>
        {reservedInitial ? <p role="status">上次试跑还没开始，可以继续或回去换材料。</p>
          : preview?.run_id === shownRun && preview.result_view
          ? <AuthorResult runId={shownRun} view={{ ...preview.result_view, editable: false }} showExport={false} />
          : !shownAttempt?.reserved && RUNNING.has(shownAttempt?.status || "") ? <p role="status">正在处理病历并整理报告。</p>
          : <p>这次没有可查看的正文。可以更换材料或重试。</p>}
        {reservedInitial && <Button disabled={busy || workspace?.writes_enabled === false} onClick={() => void action(async () => {
          await refreshRun(draft!, { request_key: reservedInitial.request_key,
            expected_workspace_revision: reservedInitial.expected_workspace_revision, purpose: "initial" });
          pending.current = undefined;
        })}>继续这次试跑</Button>}
        {(reservedInitial || !shownAttempt?.reserved && RUNNING.has(
          (preview?.run_id === shownRun ? preview.status : shownAttempt?.status) || "")) &&
          <Button variant="outline" disabled={!!reservedInitial && busy} onClick={() => void action(cancel)}>停止试跑</Button>}
        {currentRun && !busy && <Button variant="outline" onClick={() => setStep("check")}>最后检查</Button>}
        {shownRun === currentRun && workspace?.comparison && <WorkspaceComparison
          key={`${workspace.comparison.before_run_id}:${workspace.comparison.after_run_id}`}
          comparison={workspace.comparison} views={workspace.views} />}
        {!busy && (shownAttempt?.reserved || !RUNNING.has(shownAttempt?.status || "")) && <Button variant="outline" onClick={() => {
          setMaterialBaseRun(currentRun || (revisionBaseVersion ? shownRun : undefined));
          setStep("materials");
        }}>{currentRun || revisionBaseVersion ? "换一份病历" : "回到试用材料"}</Button>}
        {feedback?.unavailable && <p>这份材料当前无法查看，之前的修改意见暂不可用。</p>}
        {view && !RUNNING.has(preview?.status || "") && <div className="space-y-3 border-t pt-4">
          <h3 className="font-semibold">哪里需要改</h3>
          <label className="block text-sm">指出位置
            <select className="ml-2 max-w-md rounded border bg-background p-1" value={unitId}
              onChange={event => setUnitId(event.target.value)} disabled={busy}>
              <option value="">整份报告或漏写内容</option>
              {view.units.map(unit => <option key={unit.unit_id} value={unit.unit_id}>{unit.text.slice(0, 85)}</option>)}
            </select>
          </label>
          <Textarea aria-label="修改意见" placeholder="例：这段少写了出院后的复诊时间。" value={feedbackText}
            disabled={busy} onChange={event => setFeedbackText(event.target.value)} />
          <Button variant="outline" disabled={busy || !feedbackText.trim()} onClick={() => void action(addMark)}>记下这处</Button>
          {feedback?.marks?.length ? <div className="space-y-3">
            <h3 className="font-semibold">改动清单</h3>
            {feedback.marks.map(mark => {
              const change = feedback.changes?.find(item => item.mark_id === mark.mark_id);
              return feedback.stale_mark_ids?.includes(mark.mark_id)
                ? <StaleFeedbackItem key={mark.mark_id} mark={mark} units={view.units} resultDigest={view.result_digest}
                    skipped={change?.choice === "skip"} disabled={busy}
                    onConfirm={mark => void action(() => updateFeedback({ marks: [mark] }))}
                    onSkip={() => void action(() => updateFeedback({ choices: [{ mark_id: mark.mark_id, choice: "skip" }] }))} />
                : <FeedbackItem key={mark.mark_id} text={mark.text} disabled={busy} change={change}
                    onChoice={change => void action(() => updateFeedback({ choices: [change] }))} />;
            })}
            <Button variant="outline" disabled={busy || feedback.marks.length === feedback.changes?.length}
              onClick={() => void action(diagnose)}>看修改建议</Button>
          </div> : null}
          {revisionBaseVersion && <>
            <label className="block text-sm">补参考资料 <input aria-label="补参考资料" type="file" multiple disabled={busy}
              onChange={event => void action(() => addReference(event.target.files))} /></label>
            <Button variant="outline" disabled={busy} onClick={() => setReferencePicker(true)}>从资料库补充</Button>
            {referenceList}
            {!!(feedback?.reference_delta?.add_file_ids.length || feedback?.reference_delta?.remove_file_ids.length) &&
              <p className="text-sm">本次参考资料改动已保存。</p>}
            <Button disabled={busy || (!feedback?.reference_delta && !feedback?.changes?.some(change => change.choice && change.choice !== "skip"))
              || Boolean(feedback?.marks?.some(mark => !feedback.changes?.find(change => change.mark_id === mark.mark_id)?.choice))}
              onClick={() => void action(revise)}>确认这批改动，再试一次</Button>
          </>}
        </div>}
      </Card>}
      {step === "check" && currentRun && currentVersion && <>
        <Card className="space-y-4 p-5">
          <h2 className="text-lg font-semibold">最后检查</h2>
          <p className="text-sm text-muted-foreground">可以选第二份病历试一下，再用原病历跑一次，看看这一版的结果是否一致。</p>
          <div className="space-y-2 border-t pt-3">
            <h3 className="font-medium">换第二份病历试一次</h3>
            <div className="flex items-center gap-2">
              <Button variant="outline" disabled={busy} onClick={() => setPicker("secondary")}>{materials.secondary ? "更换第二份" : "选择第二份"}</Button>
              <Button variant="outline" disabled={busy || !materials.secondary} onClick={() => void action(() => followUp("secondary"))}>试跑第二份</Button>
              {materials.secondary && <span>{labels.secondary || "已选第二份病历"}</span>}
            </div>
          </div>
          <div className="space-y-2 border-t pt-3">
            <h3 className="font-medium">用原病历再跑一次</h3>
            <Button variant="outline" disabled={busy} onClick={() => void action(() => followUp("repeat"))}>同一份再跑一次</Button>
          </div>
          {busy && <p role="status">正在处理，请稍候。</p>}
          {followUps.map(attempt => <div key={attempt.run_id} className="flex items-center gap-2 text-sm">
            <span>{attempt.purpose === "secondary" ? "第二份病历" : "同份复跑"} · {attempt.complete ? "已完成" : RUNNING.has(attempt.status) ? "进行中" : "此次未完成"}</span>
            <Button variant="ghost" disabled={busy} onClick={() => { setHistoryRun(attempt.run_id); setStep("result"); }}>查看结果</Button>
          </div>)}
        </Card>
        <Card className="space-y-3 p-5">
          <h2 className="text-lg font-semibold">发布</h2>
          <p role="status">{workspace?.current_published ? "这一版已发布。" : workspace?.current_previously_published
            ? "这一版曾发布，可在版本记录查看当前使用的版本。" : reviewSent ? "这一版已试跑，等管理员核对后发布。"
              : "请选择这一版的试跑结果，交给管理员核对。"}</p>
          {unhandled > 0 && <p className="text-sm text-warning-fg">当前版还有 {unhandled} 处标记未处理，可以返回改动清单。</p>}
          <div className="flex flex-wrap gap-2">
            <Button variant="ghost" disabled={busy} onClick={() => { setHistoryRun(currentRun); setStep("result"); }}>返回当前版试跑结果</Button>
            {workspace?.review_eligible && !released && <Button variant="outline" disabled={busy || workspace.review_target?.run_id === currentRun}
              onClick={() => void action(() => updateFeedback({ review_run_id: currentRun }))}>用当前结果交给管理员</Button>}
            {!released && followUps.filter(attempt => attempt.review_eligible).map(attempt => <Button key={attempt.run_id} variant="outline"
              disabled={busy || workspace?.review_target?.run_id === attempt.run_id}
              onClick={() => void action(() => updateFeedback({ review_run_id: attempt.run_id }))}>
              {attempt.purpose === "secondary" ? "用第二份结果交给管理员" : "用同份复跑结果交给管理员"}
            </Button>)}
            {currentAttempt?.skill_id && <Link href={`/skills/${encodeURIComponent(currentAttempt.skill_id)}?tab=versions`}
              className="self-center text-sm text-primary underline">查看版本记录</Link>}
          </div>
        </Card>
      </>}
      {referencePicker && <EnhancedFilePicker open referenceDocumentsOnly authoringBindableOnly maxFiles={100}
        excludeFileIds={new Set(referenceIds)} onClose={() => setReferencePicker(false)}
        onConfirm={selection => {
          const added = selection.map(item => item.file.file_id);
          setReferencePicker(false);
          if (step !== "result" || !revisionBaseVersion) setForm(current => ({ ...current, basis_file_ids: [...new Set([...current.basis_file_ids, ...added])] }));
          else void action(() => updateFeedback({ reference_delta: { ...delta, add_file_ids: [...new Set([...delta.add_file_ids, ...added])] } }));
        }} />}
      <PatientRecordPicker open={picker !== null} onClose={() => setPicker(null)} mode="select_material"
        onSelect={choose} numberType="medical_record_no" title="选择试用病历" />
      <ResumeFormsDialog open={resume} onClose={() => setResume(false)}
        onSelect={id => window.location.assign(`/skill-studio/create?draft_id=${encodeURIComponent(id)}&returnTo=${encodeURIComponent(returnTo)}`)} />
    </Main>
  </>;
}


function FeedbackItem({ text, change, disabled, onChoice }: {
  text: string; change?: WorkspaceChange; disabled: boolean;
  onChoice: (change: Pick<WorkspaceChange, "mark_id" | "choice" | "before" | "self_text" | "answer">) => void;
}) {
  const [before, setBefore] = useState(change?.self_before || change?.before || "");
  const [after, setAfter] = useState(change?.self_text || change?.after || "");
  const [answer, setAnswer] = useState(change?.answer || "");
  useEffect(() => {
    setBefore(change?.self_before || change?.before || ""); setAfter(change?.self_text || change?.after || ""); setAnswer(change?.answer || "");
  }, [change?.self_before, change?.before, change?.self_text, change?.after, change?.answer]);
  const own = change?.choice === "self";
  return <Card className="space-y-2 p-3">
    <p className="font-medium">{text}</p>
    {change && <>
      {change.evidence && <p className="text-sm">{change.evidence}</p>}
      {change.disposition === "reference" && <p>可以补充参考资料，再试一次。</p>}
      {change.disposition === "material" && <p>可以换一份病历试试。</p>}
      {change.question && <label className="block text-sm">{change.question}
        <Input value={answer} disabled={disabled} onChange={event => setAnswer(event.target.value)} />
        <Button variant="outline" disabled={disabled || !answer.trim()} onClick={() => onChoice({ mark_id: change.mark_id, answer })}>保存答复</Button>
      </label>}
      {change.choice !== "skip" && (own || change.before && change.after) && <dl className="grid grid-cols-2 gap-2 text-sm">
        <div><dt>{change.choice ? "已确认的原句" : "建议改的原句"}</dt><dd className="whitespace-pre-wrap">{own ? change.self_before : change.before}</dd></div>
        <div><dt>{change.choice ? "已确认的改句" : "建议改句"}</dt><dd className="whitespace-pre-wrap">{own ? change.self_text : change.after}</dd></div>
      </dl>}
      <details className="space-y-2">
        <summary className="cursor-pointer text-sm">填写自己的改法</summary>
        <div className="grid grid-cols-2 gap-2">
          <label className="text-sm">我想改的原句 <Textarea value={before} disabled={disabled} onChange={event => setBefore(event.target.value)} /></label>
          <label className="text-sm">我想改成 <Textarea value={after} disabled={disabled} onChange={event => setAfter(event.target.value)} /></label>
        </div>
        <Button variant={own ? "default" : "outline"} disabled={disabled || !before.trim() || !after.trim()}
          onClick={() => onChoice({ mark_id: change.mark_id, choice: "self", before, self_text: after })}>按我写的改</Button>
      </details>
      <div className="flex gap-2">
        <Button variant={change.choice === "apply" ? "default" : "outline"} disabled={disabled || !change.before || !change.after}
          onClick={() => onChoice({ mark_id: change.mark_id, choice: "apply" })}>采用</Button>
        <Button variant={change.choice === "skip" ? "default" : "outline"} disabled={disabled}
          onClick={() => onChoice({ mark_id: change.mark_id, choice: "skip" })}>不采用</Button>
      </div>
    </>}
  </Card>;
}

function StaleFeedbackItem({ mark, units, resultDigest, skipped, disabled, onConfirm, onSkip }: {
  mark: WorkspaceMark; units: WorkspaceResultUnit[]; resultDigest: string; skipped: boolean; disabled: boolean;
  onConfirm: (mark: WorkspaceMark) => void; onSkip: () => void;
}) {
  const [unitId, setUnitId] = useState(mark.unit_id ?? "");
  const unit = units.find(item => item.unit_id === unitId);
  return <Card className="space-y-2 p-3">
    <p className="font-medium">{mark.text}</p>
    <p className="text-sm">{skipped ? "已选不采用。" : "这处对应的结果或改动记录有变化，请确认现在的位置。"}</p>
    <label className="block text-sm">重新选择位置
      <select className="ml-2 max-w-md rounded border bg-background p-1" value={unitId} disabled={disabled}
        onChange={event => setUnitId(event.target.value)}>
        {unitId && !unit && <option value={unitId}>原位置已变化，请重新选择</option>}
        <option value="">整份报告或漏写内容</option>
        {units.map(item => <option key={item.unit_id} value={item.unit_id}>{item.text.slice(0, 85)}</option>)}
      </select>
    </label>
    <div className="flex gap-2">
      <Button variant="outline" disabled={disabled || Boolean(unitId && !unit)}
        onClick={() => onConfirm({ ...mark, unit_id: unit?.unit_id || null, unit_digest: unit?.unit_digest || resultDigest })}>重新确认位置</Button>
      {!skipped && <Button variant="outline" disabled={disabled} onClick={onSkip}>不采用</Button>}
    </div>
  </Card>;
}
