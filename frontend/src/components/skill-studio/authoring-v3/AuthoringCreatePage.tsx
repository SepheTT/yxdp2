"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { DecisionRulesView } from "@/components/decision-rules/DecisionRulesView";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { WorkflowEditorPage } from "@/components/skill-editor/workflow-mode/WorkflowEditorPage";
import { Button } from "@/components/ui/button";
import {
  ApiRequestError, createAuthoringWorkspace, getAuthoringForm, reopenAuthoringForm,
  type AbilityAuthoringFormInput, type AuthoringFormDraft, type AuthoringFormInput,
} from "@/lib/api";
import { importedEditorHref, normalizeStudioReturnHref } from "@/lib/skill-studio-navigation";
import { NewAuthoringWorkspace } from "./NewAuthoringWorkspace";
import { WRITING_WORKSPACE_KEY } from "./writing-workspace-ui";

/** Bookmarks of entries that no longer exist; they all land in 新建技能 with one line of explanation. */
const RETIRED_ENTRY_NOTICE = "旧创建入口已下线，已为你打开新的技能创建工作台。";
const SECTIONS = [["purpose", "用途 · 什么时候用"], ["input", "输入说明"], ["checks", "检查项和判断规则"],
  ["steps", "处理步骤"], ["output", "输出要求"], ["basis", "依据资料说明"], ["notes", "注意事项和举例"]] as const;
const blank: AbilityAuthoringFormInput = { mode: "ability", processing: "material", name: "未命名技能",
  purpose: "", input: "", checks: "", steps: "", output: "", basis: "", notes: "", assets: [], basis_file_ids: [] };

type View = { kind: "loading" } | { kind: "new" } | { kind: "workspace"; draft: AuthoringFormDraft }
  | { kind: "legacy"; draft: AuthoringFormDraft } | { kind: "legacy-version"; imported: boolean } | { kind: "error"; message: string };

function loadError(error: unknown) {
  if (error instanceof ApiRequestError && error.status === 404) return "找不到这份草稿，可能已删除或不属于你。";
  if (error instanceof ApiRequestError && error.status === 403) return "你目前没有打开这份草稿的权限。";
  return "暂时没有打开这份草稿，请稍后重新加载。";
}

/** The skill-creation route: a new or saved 新建技能 draft, or a read-only page for anything made the old way. */
export function AuthoringCreatePage() {
  const params = useSearchParams();
  const draftId = params.get("draft_id"), skillId = params.get("skill_id"), versionId = params.get("version_id");
  const workflowBookmark = !draftId && params.get("mode") === "workflow" && Boolean(skillId && versionId);
  const retiredEntry = ["entry", "mode", "workflow_context", "retired", "skill_id"].some(key => params.has(key));
  const returnTo = normalizeStudioReturnHref(params.get("returnTo") || params.get("return_to"));
  const [view, setView] = useState<View>(() => draftId || (skillId && versionId) ? { kind: "loading" } : { kind: "new" });
  const [reload, setReload] = useState(0);
  const reopenId = useRef<string>();
  // A draft already on screen is not fetched again when its id first appears in the URL.
  const shownId = useRef<string>();

  useEffect(() => {
    if (draftId && draftId === shownId.current) return;
    shownId.current = undefined;
    if (workflowBookmark) return;
    let live = true;
    const show = (draft: AuthoringFormDraft) => {
      if (!live) return;
      shownId.current = draft.form_draft_id;
      setView(draft.workspace ? { kind: "workspace", draft } : { kind: "legacy", draft });
    };
    if (draftId) {
      setView({ kind: "loading" });
      getAuthoringForm(draftId).then(show).catch(error => { if (live) setView({ kind: "error", message: loadError(error) }); });
    } else if (skillId && versionId) {
      // Versions run as published; editing happens only in the 新建技能 draft a version came from.
      setView({ kind: "loading" });
      reopenAuthoringForm({ skill_id: skillId, version_id: versionId, create_request_id: reopenId.current ??= crypto.randomUUID() })
        .then(draft => {
          if (!live) return;
          // An old-way version opens its saved draft read-only; a 新建技能 version reopens its draft.
          if (!draft.workspace) { show(draft); return; }
          const url = new URL(window.location.href);
          url.searchParams.delete("skill_id");
          url.searchParams.set("draft_id", draft.form_draft_id);
          window.history.replaceState(window.history.state, "", url);
          show(draft);
        })
        .catch(error => {
          if (!live) return;
          const legacy = error instanceof ApiRequestError && error.status === 409;
          setView(legacy ? { kind: "legacy-version", imported: error.error_code === "imported_read_only" }
            : { kind: "error", message: loadError(error) });
        });
    } else {
      setView({ kind: "new" });
    }
    return () => { live = false; };
  }, [draftId, skillId, versionId, workflowBookmark, reload]);

  if (workflowBookmark && skillId) return <WorkflowEditorPage skillId={skillId} />;
  if (view.kind === "new") return <NewAuthoringWorkspace notice={retiredEntry ? RETIRED_ENTRY_NOTICE : undefined}
    onDraftCreated={id => { shownId.current = id; }} />;
  if (view.kind === "workspace") return <NewAuthoringWorkspace initial={view.draft} key={view.draft.form_draft_id} />;
  if (view.kind === "legacy") return <LegacyDraftView draft={view.draft} returnTo={returnTo}
    onOpened={draft => { shownId.current = draft.form_draft_id; setView({ kind: "workspace", draft }); }} />;
  return <>
    <Header breadcrumbs={[{ label: "创作中心", href: returnTo }, { label: view.kind === "legacy-version" ? "旧版本" : "草稿" }]} />
    <Main className="space-y-4">
      {view.kind === "loading" && <p role="status">正在打开…</p>}
      {view.kind === "error" && <div role="alert" className="space-y-3">
        <p>{view.message}</p>
        <Button variant="outline" onClick={() => setReload(value => value + 1)}>重新加载</Button>
      </div>}
      {view.kind === "legacy-version" && <div className="space-y-3">
        <p>{view.imported ? "导入的技能正文只读；要修改，请重新导入新包。未发布的版本可在技能详情试跑并发布。"
          : "这个版本是用旧方式创建的，已不能在这里修改；已发布的照常运行。要调整，请在新建技能里重新创建。"}</p>
        <div className="flex gap-2">
          {skillId && <Button asChild variant="outline"><Link href={view.imported && versionId
            ? importedEditorHref({ skill_id: skillId, version_id: versionId })
            : `/skills/${encodeURIComponent(skillId)}`}>{view.imported ? "前往技能详情试跑并发布" : "查看技能详情"}</Link></Button>}
          <Button asChild><Link href="/skill-studio/create">新建技能</Link></Button>
        </div>
      </div>}
    </Main>
  </>;
}

/** Old drafts are kept for reading; their words can start a 新建技能 draft. */
function legacyText(form: AuthoringFormInput) {
  if (form.authoring_entry?.original_text?.trim()) return form.authoring_entry.original_text;
  if (form.mode === "workflow" && form.batch_plan?.original_text?.trim()) return form.batch_plan.original_text;
  if (form.mode !== "workflow" && form.authoring_questions?.original_requirement?.trim()) return form.authoring_questions.original_requirement;
  const columns = SECTIONS.filter(([key]) => form[key]?.trim()).map(([key, title]) => `${title}\n${form[key].trim()}`);
  const steps = form.mode === "workflow" ? (form.cards?.steps || []).map(step => step.description.trim()).filter(Boolean) : [];
  return [...columns, ...(steps.length ? [`步骤\n${steps.map((text, index) => `${index + 1}. ${text}`).join("\n")}`] : [])].join("\n\n");
}

function LegacyDraftView({ draft, returnTo, onOpened }: {
  draft: AuthoringFormDraft; returnTo: string; onOpened: (draft: AuthoringFormDraft) => void;
}) {
  const form = draft.form as AbilityAuthoringFormInput;
  const writing = Boolean(draft.legacy_writing_read_only);
  const text = legacyText(draft.form);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const requestId = useRef<string>();

  async function openNew() {
    if (busy || !text.trim()) return;
    setBusy(true); setError("");
    try {
      const shared = { ...blank, name: form.name, assets: form.assets || [], basis_file_ids: form.basis_file_ids || [] };
      // An old writing draft keeps its section plan and source order when it moves to the writing workspace.
      const suggestion = form.authoring_entry?.suggestion;
      const carried = writing && suggestion?.writing_sections ? { ...suggestion, writing_sections: suggestion.writing_sections.map(section => {
        const saved = form.author_shape?.sections.find(item => item.title === section.title);
        const order = saved && form.writing_section_source_priorities?.[saved.key];
        return order?.length ? { ...section, priority_sources: order } : section;
      }) } : suggestion;
      const next = writing
        ? await createAuthoringWorkspace(requestId.current ??= crypto.randomUUID(), WRITING_WORKSPACE_KEY, { ...shared,
          processing: "encounter", authoring_entry: { original_text: text, route: "encounter", suggestion: carried } })
        : await createAuthoringWorkspace(requestId.current ??= crypto.randomUUID(), null, { ...shared,
          authoring_entry: { original_text: text, route: null } });
      const url = new URL(window.location.href);
      for (const key of ["entry", "skill_id", "version_id", "mode", "workflow_context"]) url.searchParams.delete(key);
      url.searchParams.set("draft_id", next.form_draft_id);
      window.history.replaceState(window.history.state, "", url);
      onOpened(next);
    } catch {
      setError("原话仍在，可以再次去新建技能。");
    } finally {
      setBusy(false);
    }
  }

  return <>
    <Header breadcrumbs={[{ label: "创作中心", href: returnTo }, { label: "旧草稿" }]} />
    <Main className="max-w-[1060px] space-y-4">
      <h1 className="text-page-title">{form.name}</h1>
      <p role="note">这是旧版创建的草稿，已不再支持继续编辑；以下为原有描述，可带上原话在新建技能中重新创建。</p>
      {text.trim() ? <p className="whitespace-pre-wrap rounded-md border p-4">{text}</p>
        : <p className="text-sm text-muted-foreground">这份草稿没有写下文字描述。</p>}
      {form.decision && <DecisionRulesView rules={form.decision} />}
      <div className="flex gap-2">
        <Button disabled={busy || !text.trim()} onClick={() => void openNew()}>{writing ? "复制原话去新建报告" : "带原话去新建"}</Button>
        <Button asChild variant="outline"><Link href={returnTo}>返回</Link></Button>
      </div>
      {error && <p role="alert">{error}</p>}
    </Main>
  </>;
}
