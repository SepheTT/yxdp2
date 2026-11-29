"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { FileText, X } from "lucide-react";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import EnhancedFilePicker from "@/components/skill-editor/EnhancedFilePicker";
import { createAuthoringWorkspace, getCapabilityEditor, getLibraryFile, uploadLibraryFiles, type AbilityAuthoringFormInput, type AuthoringFormCommonInput, type AuthoringFormSectionKey, type AuthoringFormTextDraft, type AuthoringFormDraft, type LibraryFile, type AuthoringBundleAsset, type AuthoringFormAssetRole, type SkillTableColumn } from "@/lib/api";
import { availabilityBadge } from "@/lib/document-availability";
import { AssetRoleDialog, type UploadedAsset } from "./AssetRoleDialog";
import { AttachedMaterials } from "./AttachedMaterials";
import { DescribeFirst } from "./DescribeFirst";
import { ApiRequestError } from "@/lib/api";
import { BatchFlowCards, BatchSummaryHint } from "./BatchFlowCards";
import { BatchFlowTrialPanel } from "./BatchFlowTrialPanel";
import { emptyWorkflowForm } from "./workflow-cards/workflow-form-model";
import { DirectoryPreview } from "./DirectoryPreview";
import { NewAuthoringWorkspace } from "./NewAuthoringWorkspace";
import { WRITING_WORKSPACE_KEY } from "./writing-workspace-ui";
import { ResumeFormsDialog } from "./ResumeFormsDialog";
import { TrialPanel } from "./TrialPanel";
import { TrialCompare } from "./TrialCompare";
import type { TrialReadback } from "./TrialResult";
import { SectionFields } from "./SectionFields";
import { assetName, mainAssetRoles, materialCopy, processingOptions, referenceAssetRole, sections, emptyForm } from "./form-content";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { normalizeStudioReturnHref, workflowChildFormHref, workflowParentFormHref, workflowCardEditingHref } from "@/lib/skill-studio-navigation";
import { WorkflowCardForm } from "./workflow-cards/WorkflowCardForm";
import { WorkflowCardDraftPreview } from "./workflow-cards/WorkflowCardDraftPreview";
import { useWorkflowReturn } from "./workflow-cards/use-workflow-return";
import { formError, hasTableChecksIssue, useAuthoringForm } from "./use-authoring-form";
import { useAuthoringAnalysis } from "./use-authoring-analysis";
import { AnalysisPanel } from "./AnalysisPanel";
import { ShapeConfirm } from "./ShapeConfirm";
import { DecisionSource } from "./DecisionSource";
import { DecisionRules } from "./DecisionRules";
import { PreservedBodyFields } from "./PreservedBodyFields";
import { ExternalOperationSource } from "./ExternalOperationSource";
import { DescribeSettings, StepFooter, StepNav, type AbilityStep, type StepState } from "./AbilitySteps";
import { applyEdit, reviewItems, ReviewStep } from "./ReviewStep";
import { trialChecklist, TrialRounds } from "./TrialRounds";
import type { StartedTrial } from "./TrialCompare";
import type { AuthoringAssist, ReviewEdit } from "@/lib/api";

import { WorkflowSavedCardPage } from "./workflow-cards/WorkflowSavedCardPage";
import { QuestionnaireWorkspace } from "./QuestionnaireWorkspace";
import { LightQuestionnaireWorkspace } from "./LightQuestionnaireWorkspace";
import { CreationPlanCard } from "./CreationPlanCard";
import { entrySuggestion } from "./authoring-entry-model";
import { AuthoringResultPreview } from "./AuthoringResultPreview";
import { getAuthoringBridgeAvailability, listSkillVersions } from "@/lib/api";
import {WritingRequirementsWorkspace, writingKey, writingShape, writingSourcePriorities} from './WritingRequirementsWorkspace';

// Input kind and intended job are separate. Only a located, structured describe
// suggestion can select writing; unknown/failed suggestions ask about content.
function recordCreationIntent(result: AuthoringFormTextDraft, text: string) {
  const intent=result.task_intent;
  if(result.processing!=='encounter'&&result.batch_plan?.object_kind!=='encounter')return null;
  if (!intent && result.batch_plan?.object_kind === 'encounter') return null;
  if(intent?.kind==='clarify')return 'clarify';
  if(result.fallback||!intent||!intent.source_quotes.length||intent.source_quotes.some(q=>!q.trim()||!text.includes(q)))return 'clarify';
  if(intent.kind==='writing'&&result.processing!=='encounter')return 'clarify';
  return intent.kind;
}

export function FormPage({ savedVersion }: { savedVersion?: { skillId: string; versionId: string } }) {
  const params = useSearchParams();
  return savedVersion ? <WorkflowSavedCardPage key={`${savedVersion.skillId}:${savedVersion.versionId}`} {...savedVersion} /> : <FormEntryPage key={params.get('workflow_context') || 'root'} />;
}
function FormEntryPage() {
  const router = useRouter();
  const state = useAuthoringForm();
  const params = useSearchParams();
  const restoreSkillId = params.get("skill_id");
  const restoreVersionId = params.get("version_id");
  const restoreUnavailable = state.loadErrorCode === "form_version_source_unavailable";
  const [publishedEditor, setPublishedEditor] = useState<{ skillId: string; restoreVersionId: string | null; href: string } | null>(null);
  const publishedEditorHref = publishedEditor?.skillId === restoreSkillId && publishedEditor.restoreVersionId === restoreVersionId
    ? publishedEditor.href : null;

  useEffect(() => {
    setPublishedEditor(null);
    if (!restoreUnavailable || !restoreSkillId) return;
    let live = true;
    void listSkillVersions(restoreSkillId).then(versions => {
      const published = versions.find(version => version.is_published);
      if (!published || published.skill_version_id === restoreVersionId) return null;
      return getCapabilityEditor(restoreSkillId, published.skill_version_id);
    }).then(editor => {
      if (live && editor?.editor_kind === "form" && editor.editor_url) {
        setPublishedEditor({ skillId: restoreSkillId, restoreVersionId, href: editor.editor_url });
      }
    }).catch(() => {});
    return () => { live = false; };
  }, [restoreUnavailable, restoreSkillId, restoreVersionId]);
  const [returnTo, setReturnTo] = useState("/skill-studio");
  const [writingTransfer, setWritingTransfer] = useState<{ text: string; description: AuthoringFormTextDraft }>();
  const [transferError, setTransferError] = useState("");
  const [transferring, setTransferring] = useState(false);
  const transferRequest = useRef<{signature: string; id: string}>();
  const workspaceTransferId = useRef<{text: string; id: string}>();
  const workspaceTransferActive = useRef(false);
  const [recordEntry, setRecordEntry] = useState(false);
  const [recordChoice, setRecordChoice] = useState<{text: string; kind: 'clarify' | 'unavailable'; question?: string} | null>(null);
  const entryTransition = useRef(false);
  const entryAlive = useRef(true);
  useEffect(() => { entryAlive.current = true; return () => { entryAlive.current = false; }; }, []);
  // A brand-new ability opens on "describe first"; saved drafts, versions and workflow mode do not.
  const [describing, setDescribing] = useState(() => {
    if (typeof window === 'undefined') return true;
    const params = new URL(window.location.href).searchParams;
    return !params.get('draft_id') && !(params.get('skill_id') && params.get('version_id'));
  });
  const describeOpen = useRef(false);
  const [reorganization, setReorganization] = useState<{ draftId?: string; text: string; result: AuthoringFormTextDraft } | null>(null);
  const [filled, setFilled] = useState<{ empty: string[]; fallback: AuthoringFormTextDraft["fallback_reason"]; multiStep: boolean; text: string } | null>(null);
  const [publishedVersion, setPublishedVersion] = useState<string | null>(null);
  const childGenerated = state.generationStale || state.dirty ? null : state.generated;
  const childSkillId = childGenerated?.skill_id;
  const childVersionId = childGenerated?.version_id;
  const isWorkflowChild = !!params.get('workflow_context');
  const publicationRead = useRef(0);
  const updatePublication = useCallback((id: string, published: boolean) => {
    publicationRead.current++;
    setPublishedVersion(current => published ? id : current === id ? null : current);
  }, []);
  const [step, setStep] = useState<AbilityStep>(1);
  useEffect(() => {
    if (!isWorkflowChild || !childSkillId || !childVersionId) return;
    let live = true;
    const read = ++publicationRead.current;
    const report = (published: boolean) => {
      if (live && read === publicationRead.current) updatePublication(childVersionId, published);
    };
    void listSkillVersions(childSkillId).then(versions => {
      report(versions.some(v => v.skill_version_id === childVersionId && v.is_published));
    }).catch(() => report(false));
    return () => { live = false; };
  }, [isWorkflowChild, childSkillId, childVersionId, step, updatePublication]);
  const [shapeTab, setShapeTab] = useState('rules');
  const [assist, setAssist] = useState<AuthoringAssist>({});
  const [needRecheck, setNeedRecheck] = useState(false);
  const [retryChecksOnReview, setRetryChecksOnReview] = useState(false);
  const stepChosen = useRef<string | null>(null);
  // A page opened blank creates its draft on the first save; that save must not move the author.
  const startedBlank = useRef(false);
  const newEntrySession = useRef(false);
  const addTrial = useRef<((trial: StartedTrial) => void) | null>(null);
  const registerTrial = useCallback((add: (trial: StartedTrial) => void) => { addTrial.current = add; }, []);
  useEffect(() => {
    const params = new URL(window.location.href).searchParams;
    setReturnTo(normalizeStudioReturnHref(params.get("return_to") || params.get("returnTo")));
    setDescribing(!params.get("draft_id") && !(params.get("skill_id") && params.get("version_id")));
    startedBlank.current = !params.get("draft_id") && !(params.get("skill_id") && params.get("version_id"));
    newEntrySession.current = startedBlank.current;
  }, []);
  const returning = useWorkflowReturn(state.draft, state.save, href => router.push(href), updatePublication);
  const { form, prepared, busy, loading, dirty, conflict } = state;
  const analysis = useAuthoringAnalysis(form, state.draft, dirty);
  const [ruleFocus,setRuleFocus]=useState<{id:string;seq:number}|null>(null);
  const [publishing, setPublishing] = useState(false);
  const trialContract = useRef<{versionId: string; scoped: boolean} | null>(null);
  if (state.generated && trialContract.current?.versionId !== state.generated.version_id) {
    const generation = [state.draft?.generation, state.draft?.last_applied_generation].find(item => item?.apply_result?.version_id === state.generated?.version_id);
    const candidate = generation?.candidate || prepared?.candidate;
    const spec = candidate?.skill_spec as {check_runner?: {version?: number}; output_schema?: {result_contract?: {schema_version?: string}}} | undefined;
    trialContract.current = {versionId: state.generated.version_id, scoped: spec?.check_runner?.version === 1
      && spec.output_schema?.result_contract?.schema_version === "check_runner/v1"};
  }

  const [pickerOpen, setPickerOpen] = useState(false);
  const [shownTrial, setShownTrial] = useState<TrialReadback | null>(null);
  const [resumeOpen, setResumeOpen] = useState(false);
  const [files, setFiles] = useState<Record<string, LibraryFile>>({});
  const [names, setNames] = useState<Record<string, string>>({});
  const [pending, setPending] = useState<UploadedAsset[]>([]);
  const [uploadRole, setUploadRole] = useState<AuthoringFormAssetRole>("input_sample");
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [previewPath, setPreviewPath] = useState<string | null>(null);
  const trialRef = useRef<HTMLDivElement>(null);
  const uploadRef = useRef<HTMLInputElement>(null);
  const formRef = useRef(form); formRef.current = form;
  const disabled = loading || conflict || !!state.loadFailedId || publishing || returning.busy || state.recordAdopting;
  const workflow = form.mode === "workflow";
  const writing = !workflow && form.creation_intent?.kind === "writing";
  // A skill the form did not build (e.g. imported): one prose box, its runtime settings are kept.
  const preserved = workflow ? undefined : state.draft?.preserved_runtime;
  const body = "body" in form ? form.body || "" : "";
  const revising = !workflow && (!!preserved || !!state.draft?.last_applied_generation?.apply_result);
  // Adding the first file can autosave a draft; only leaving this screen closes the description.
  const entry = form.authoring_entry;
  const proposed = reorganization?.draftId === state.draft?.form_draft_id && reorganization?.text === entry?.original_text
    ? reorganization?.result : undefined;
  // A saved pure-original draft is still at the new entry after a refresh.
  // An old ordinary form that has already chosen its route is never migrated.
  const pendingOriginal = !!entry && entry.route === null && !entry.suggestion
    && !state.draft?.generation && !state.draft?.last_applied_generation && !preserved
    && !('authoring_questions' in form && form.authoring_questions);
  const showDescribe = !loading && (describing || form.mode!=='workflow'&&form.creation_intent?.kind==='clarify' || !!entry && (step === 1 || !entry.suggestion && entry.route === null));
  const workflowChild = typeof window !== 'undefined' && new URL(window.location.href).searchParams.has('workflow_context');
  // Independent single-file drafts moved to the new workspace. A rule package,
  // external operation or a draft waiting for a rule package keeps its material.
  const keepsMaterial = form.mode !== "workflow" && (!!form.decision || !!form.operation || !!state.draft?.assist?.decision_package_wait);
  const availableProcessingOptions = processingOptions.filter(option => workflowChild
    || !["table", "document", "material"].includes(option.key) || option.key === "material" && keepsMaterial);
  const questionnaireSourceId = state.draft?.creation_notices?.questionnaire_source_draft_id;
  const newCreation = !workflowChild && (newEntrySession.current || !questionnaireSourceId && pendingOriginal);
  describeOpen.current = showDescribe;
  useEffect(() => {
    if (state.generated && !workflow) {
      trialRef.current?.scrollIntoView?.({ behavior: "smooth", block: "start" });
      trialRef.current?.focus();
    }
  }, [state.generated?.version_id, state.generationAttempt, workflow]);
  const referenceIds = form.basis_file_ids.join("|");
  const assetIds = form.assets.map(item => item.file_id).join("|");

  useEffect(() => {
    let cancelled = false;
    const ids = [...new Set([...formRef.current.basis_file_ids, ...formRef.current.assets.map(item => item.file_id)])];
    void Promise.allSettled(ids.map(id => getLibraryFile(id))).then(results => {
      if (cancelled) return;
      const next: Record<string, LibraryFile> = {};
      const nextNames: Record<string, string> = {};
      results.forEach((result, index) => {
        if (result.status === "fulfilled" && result.value.lifecycle_status === "active") {
          next[ids[index]] = result.value;
          nextNames[ids[index]] = result.value.original_name;
        }
      });
      const requested = new Set(ids);
      setFiles(value => ({ ...Object.fromEntries(Object.entries(value).filter(([id]) => !requested.has(id))), ...next }));
      setNames(value => ({ ...Object.fromEntries(Object.entries(value).filter(([id]) => !requested.has(id))), ...nextNames }));
    });
    return () => { cancelled = true; };
  }, [referenceIds, assetIds, state.draft?.form_draft_id]);

  // A closed preview needs no update. Scheduling null -> null on every input
  // keeps React's passive-update chain alive throughout a fast typing burst.
  // Only form edits close a preview; opening it must not trigger this effect.
  useEffect(() => { if (previewPath !== null) setPreviewPath(null); }, [form]); // eslint-disable-line react-hooks/exhaustive-deps

  async function fillFromText(result: AuthoringFormTextDraft, text: string) {
    if (!describeOpen.current || formRef.current.authoring_entry?.original_text !== text) return;
    const current = formRef.current;
    const entry = current.authoring_entry;
    if (!workflowChild && current.mode !== "workflow" && !result.multi_step && !result.batch_plan
        && (result.processing === "document" || result.processing === "table" && result.task_intent?.kind === "checking"
          || result.processing === "material" && !current.decision && !current.operation && !state.draft?.assist?.decision_package_wait)) {
      await transferWorkspace(text, result.name || current.name, current);
      return;
    }
    if (!workflowChild && current.mode !== "workflow" && recordCreationIntent(result, text) === "writing") {
      setWritingTransfer({ text, description: result });
      setTransferError("");
      return;
    }
    if (current.mode !== "workflow" && current.creation_intent?.kind === "checking" && entry?.route === null &&
        entry.suggestion?.task_intent?.kind === "checking" && recordCreationIntent(result, text) === "checking" &&
        entry.suggestion.task_intent.source_quotes.every(quote => text.includes(quote))) {
      // Reuse the saved first organization when only opening the questionnaire failed.
      await openRecordEntry(text);
      return;
    }
    const resolvingClarification = current.mode !== "workflow" && current.creation_intent?.kind === "clarify";
    const firstTransfer = !!questionnaireSourceId && entry?.route === null && !entry.suggestion;
    if (entry?.route || (current.mode === "workflow" && current.batch_plan && !firstTransfer) ||
        (entry?.suggestion && !resolvingClarification)) {
      setReorganization({ draftId: state.draft?.form_draft_id, text, result });
      setRecordChoice(null); setFilled(null);
      // The chapter and workflow-card editors do not have the ordinary seven-field review.
      if (!writing && (current.mode !== "workflow" || current.batch_plan)) {
        setDescribing(false); setStep(2);
      }
      return;
    }
    const initialSections = { ...result.sections };
    if (!resolvingClarification) {
      for (const { key } of sections) {
        if (current[key]) initialSections[key] = current[key];
      }
    }
    const recognizedIntent = recordCreationIntent(result, text);
    const recordIntent = !workflow && (newCreation || workflowChild && recognizedIntent === 'writing'
      || current.mode!=='workflow'&&!!current.creation_intent) ? recognizedIntent : null;
    if (recordIntent) {
      if(recordIntent==='writing'){
        const used=new Set<string>();
        const parts=(result.writing_sections||[]).filter(s=>s.title.trim()&&!used.has(s.title.trim())&&s.source_quotes.length&&s.source_quotes.every(q=>q.trim()&&text.includes(q))&&!!used.add(s.title.trim()))
          .map(s=>({key:writingKey(),title:s.title,requirement:s.requirement,prioritySources:s.priority_sources||[]}));
        state.change({...emptyForm,...initialSections,processing:'encounter',
          name:current.name.trim()&&current.name!=='未命名能力'?current.name:result.name||'未命名能力',assets:current.assets,basis_file_ids:current.basis_file_ids,
          creation_intent:{kind:'writing'},writing_section_requirements:Object.fromEntries(parts.map(p=>[p.key,p.requirement])),
          writing_section_source_priorities:writingSourcePriorities(parts),
          ...(parts.length?{author_shape:writingShape(parts)}:{}),
          authoring_entry:{original_text:text,route:'encounter',suggestion:entrySuggestion(result)}});
        if(await state.save()){setRecordChoice(null);setDescribing(false);setStep(2);}
        return;
      }
      // Persist the route decision with the original before entering the questionnaire.
      state.change({...current as AbilityAuthoringFormInput, ...initialSections, ...(recordIntent === 'checking' ? {processing: 'encounter' as const} : {}), ...(current.name === '未命名能力' && result.name ? {name: result.name} : {}),
        creation_intent:{kind:recordIntent},authoring_entry: {original_text: text, route: null,suggestion:entrySuggestion(result)}});
      if (!await state.save() || !entryAlive.current || formRef.current.authoring_entry?.original_text !== text) return;
      if (recordIntent === 'checking') await openRecordEntry(text);
      else {setRecordChoice({text,kind:'clarify',question:result.task_intent?.clarification_question});setDescribing(true);}
      return;
    }
    setRecordChoice(null);
    const authoring_entry = {original_text: text, route: null, suggestion: entrySuggestion(result)};
    if (current.mode === 'workflow') {
      const plan = current.batch_plan;
      const suggestion = result.batch_plan?.object_kind === plan?.object_kind ? result.batch_plan : undefined;
      state.change({...current, ...initialSections,
        ...(result.name && (!current.name.trim() || current.name === "未命名流程") ? {name: result.name} : {}),
        ...(plan && {batch_plan: {...plan, ...suggestion, original_text: text,
          child_query: suggestion?.child_query || initialSections.purpose.slice(0, 4000)}}),
        authoring_entry: {...authoring_entry, route: plan ? 'batch' : 'workflow'}});
    } else {
      const processing = firstTransfer ? current.processing ?? 'material'
        : result.batch_plan?.object_kind === "encounter" ? "encounter" : result.processing;
      state.change({...current, ...initialSections, processing,
        ...(result.name && (!current.name.trim() || current.name === "未命名能力") ? {name: result.name} : {}),
        authoring_entry: {...authoring_entry, route: processing}});
    }
    setFilled({empty: sections.filter(item => result.empty_sections.includes(item.key)).map(item => item.title),
      fallback: result.fallback ? result.fallback_reason || 'quote_unlocated' : null, multiStep: result.multi_step, text});
    const saved = await state.save();
    if (saved) { setDescribing(false); setStep(2); }
  }

  // The new workspace lives on this same route. A same-route navigation keeps this
  // page mounted with its loaded draft, so show the created draft here directly:
  // the page renders NewAuthoringWorkspace for any draft that carries a workspace.
  function openWorkspaceDraft(next: AuthoringFormDraft) {
    const url = new URL(window.location.href);
    for (const key of ["entry", "skill_id", "version_id", "mode"]) url.searchParams.delete(key);
    url.searchParams.set("draft_id", next.form_draft_id);
    url.searchParams.set("returnTo", returnTo);
    window.history.replaceState(window.history.state, "", url);
    state.receiveSaved(next);
  }

  async function transferWorkspace(text: string, name: string, current: AbilityAuthoringFormInput) {
    if (workspaceTransferActive.current) return;
    workspaceTransferActive.current = true;
    setTransferring(true);
    setTransferError("");
    try {
      if (workspaceTransferId.current?.text !== text) workspaceTransferId.current = {text, id: crypto.randomUUID()};
      const next = await createAuthoringWorkspace(workspaceTransferId.current.id, null, { ...emptyForm, name,
        assets: current.assets, basis_file_ids: current.basis_file_ids, processing: "material",
        authoring_entry: {original_text: text, route: null} });
      openWorkspaceDraft(next);
    } catch {
      setTransferError("原话仍在，可以再次去新建技能。");
    } finally {
      workspaceTransferActive.current = false;
      setTransferring(false);
    }
  }

  async function transferWriting(description?: AuthoringFormTextDraft) {
    const current = formRef.current;
    if (current.mode === "workflow" || transferring || !current.authoring_entry?.original_text.trim()) return;
    const original = current.authoring_entry.original_text;
    const suggestion = description ? entrySuggestion(description) : current.authoring_entry.suggestion;
    const carried = !description && suggestion?.writing_sections ? {
      ...suggestion,
      writing_sections: suggestion.writing_sections.map(section => {
        const saved = current.author_shape?.sections.find(item => item.title === section.title);
        const order = saved && current.writing_section_source_priorities?.[saved.key];
        return order?.length ? { ...section, priority_sources: order } : section;
      }),
    } : suggestion;
    const form: AbilityAuthoringFormInput = {
      ...emptyForm,
      name: current.name === "未命名能力" ? description?.name || current.name : current.name,
      processing: "encounter",
      basis_file_ids: current.basis_file_ids,
      assets: current.assets,
      authoring_entry: { original_text: original, route: "encounter",
        suggestion: carried },
    };
    const signature = JSON.stringify(form);
    if (transferRequest.current?.signature !== signature) transferRequest.current = { signature, id: crypto.randomUUID() };
    setTransferring(true);
    setTransferError("");
    try {
      openWorkspaceDraft(await createAuthoringWorkspace(transferRequest.current.id, WRITING_WORKSPACE_KEY, form));
    } catch (reason) {
      setTransferError(formError(reason));
    } finally {
      setTransferring(false);
    }
  }
  async function changeCreationRoute(route: "single" | "batch") {
    if (await state.switchCreationRoute(route)) {
      newEntrySession.current=false;
      setRecordChoice(null); setFilled(null); setReorganization(null); setDescribing(false); setStep(2);
    }
  }
  function routeSwitch(route: "single" | "batch") {
    const label = route === "single" ? "单份" : "批量";
    return <div className="flex flex-wrap items-center gap-2">
      <Button variant="outline" size="sm" disabled={disabled || busy} onClick={() => void changeCreationRoute(route)}>改做{label}</Button>
      <p className="text-sm text-muted-foreground">会另建一份{label}稿，当前稿保留在草稿列表。</p>
    </div>;
  }
  function suggestionFor(key: AuthoringFormSectionKey | "name" | "child_query" | "summary_requirement") {
    if (!proposed) return null;
    const batch = form.mode === "workflow" ? form.batch_plan : null;
    const planField = key === "child_query" || key === "summary_requirement";
    const text = planField
      ? batch && proposed.batch_plan?.object_kind === batch.object_kind ? proposed.batch_plan[key] : undefined
      : key === "name" ? proposed.name : proposed.sections[key];
    if (!text?.trim() || text === (planField ? batch?.[key] : form[key])) return null;
    return <div className="space-y-2 rounded-md bg-secondary p-3 text-sm">
      <p>按新原话整理的建议</p><p className="whitespace-pre-wrap break-words">{text}</p>
      <Button type="button" size="sm" variant="outline" disabled={disabled || busy} onClick={() => {
        const latest = formRef.current;
        if (planField) {
          if (latest.mode === "workflow" && latest.batch_plan) {
            state.change({...latest, batch_plan: {...latest.batch_plan, [key]: text, confirmed: false}});
          }
        } else update({[key]: text});
      }}>采用建议</Button>
    </div>;
  }
  function switchToWorkflow() {
    void state.switchMode("workflow").then(changed => { if (changed) { setDescribing(false); setStep(2); } });
  }
  function update(next: Partial<AuthoringFormCommonInput> & Partial<Pick<AbilityAuthoringFormInput, "processing" | "record_variant" | "focus_scope_label" | "body" | "show_normal_items" | "batch_report" | "table_columns">>) {
    const merged = { ...formRef.current, ...next, ...(next.processing === "document" ? { operation: undefined } : {}),
      ...(next.processing && formRef.current.authoring_entry ? {authoring_entry: {...formRef.current.authoring_entry, route: next.processing}} : {}) };
    // A confirmed result shape belongs to the output text it was confirmed with.
    if (merged.mode !== "workflow" && (("output" in next && next.output !== formRef.current.output) || "batch_report" in next) && merged.author_shape_confirmation) {
      const { author_shape_confirmation: _stale, ...rest } = merged;
      state.change(rest);
      return;
    }
    state.change(merged);
  }
  function chooseProcessing(processing: AbilityAuthoringFormInput['processing']) {
    if (processing === 'encounter' && newCreation && !workflow) {
      const text = formRef.current.authoring_entry?.original_text || formRef.current.purpose;
      const suggestion=formRef.current.authoring_entry?.suggestion;
      const intent = text.trim() ? suggestion?.task_intent?.kind || 'clarify' : 'checking';
      if(intent!=='checking'){void holdRecordOriginal(text,'clarify');return;}
      void openRecordEntry(); return;
    }
    update({processing});
  }
  async function holdRecordOriginal(text: string, kind: 'clarify' | 'unavailable') {
    state.change({...formRef.current, ...(kind==='clarify'?{creation_intent:{kind:'clarify' as const}}:{}),authoring_entry: {original_text: text, route: null}});
    setDescribing(true); setRecordChoice({text, kind});
    await state.save();
  }
  async function upload(list: FileList | null) {
    if (!list?.length) return;
    setUploading(true); setUploadError(null);
    try {
      const result = await uploadLibraryFiles({ files: Array.from(list), library_category: "my_files", visibility_scope: "user", upload_origin: "authoring_form" });
      const additions = [...result.files, ...result.skipped.filter(item => item.existing_file_id)
        .map(item => ({ file_id: item.existing_file_id!, original_name: item.original_name }))];
      const unique = [...new Map(additions.map(item => [item.file_id, item])).values()];
      setPending(unique); setNames(value => ({ ...value, ...Object.fromEntries(unique.map(item => [item.file_id, item.original_name])) }));
      if (result.failed.length || result.skipped.some(item => !item.existing_file_id))
        setUploadError(result.failed.some(item => item.reason === "queue_unavailable")
          ? "部分文件已保存，但解析队列暂不可用。已成功的文件可继续归类；请联系管理员确认队列后重新选择其余文件。"
          : "部分文件上传未完成或类型不支持。已成功的文件可继续归类，请重新选择其余文件。");
    } catch (err) { setUploadError(formError(err)); }
    finally { setUploading(false); }
  }
  const appliedAssets = !workflow ? (state.draft?.last_applied_generation || (state.draft?.generation?.apply_result ? state.draft.generation : undefined))?.bundle_assets?.files
    || preserved?.files || [] : [];
  function removeAsset(fileId: string) {
    const target = appliedAssets.find(f => f.source_file_id === fileId);
    if (target && state.generated && !window.confirm(`从下一个版本删除 ${assetName(target.path)}？文件库原件和旧版本会保留。`)) return;
    const next = { ...formRef.current, assets: formRef.current.assets.filter(a => a.file_id !== fileId) };
    if (next.mode !== 'workflow' && target && state.generated) next.asset_operations = [...(next.asset_operations || []), {
      operation_id: crypto.randomUUID(), action: 'delete', target_ref: target.asset_ref, before_sha256: target.sha256, confirmed: true,
    }];
    state.change(next);
  }
  function replaceAsset(target: Pick<AuthoringBundleAsset, "asset_ref" | "path" | "sha256" | "source_file_id">, newFileId: string) {
    const current = formRef.current;
    if (current.mode === 'workflow' || !window.confirm(`用所选文件替换 ${assetName(target.path)}？新版本保留原来的文件位置。`)) return;
    state.change({ ...current, assets: current.assets.filter(a => a.file_id !== target.source_file_id || a.file_id === newFileId),
      asset_operations: [...(current.asset_operations || []), { operation_id: crypto.randomUUID(), action: 'replace',
        target_ref: target.asset_ref, before_sha256: target.sha256, file_id: newFileId, confirmed: true }] });
  }
  function confirmPendingDeletes() {
    const current = formRef.current;
    if (current.mode === 'workflow') return;
    // The server named these exact targets; deleting only affects the next version.
    state.change({ ...current, asset_operations: [...(current.asset_operations || []), ...state.pendingDeletes.map(f => ({
      operation_id: crypto.randomUUID(), action: 'delete' as const, target_ref: f.asset_ref, before_sha256: f.sha256, confirmed: true }))] });
    void state.prepare();
  }
  function openPreview(path: string) {
    setPreviewPath(path);
    if (!prepared?.preview) void state.prepare();
  }
  const preview = previewPath === "SKILL.md" ? prepared?.preview?.body
    : prepared?.preview?.bundle_files.find(item => item.path === previewPath)?.content;
  const missing = workflow ? [] : preserved ? body.trim() ? [] : [{ title: "正文" }]
    : sections.filter(item => item.required && !form[item.key].trim());
  // The one next step towards a fresh draft, shared by the bottom bar and an expired trial:
  // check first when nothing current is checked, otherwise generate from that check.
  const readyToGenerate = !!prepared?.prepared_hash && !dirty;
  // Generating is the next step only while there is no current draft; a generated, fresh draft
  // (also when reopened, where the tick is not restored) must not ask to tick and generate again.
  const generateNext = !state.generated || state.generationStale;
  // Step ③ is the one hard gate: a new skill needs a confirmed result shape; a version reopened
  // without one keeps its old result until it is migrated, unless a shape has been started.
  const ability = !workflow && !preserved;
  const tableChecksRequired = ability && form.processing === "table" &&
    (prepared?.checks_status === "failed" || hasTableChecksIssue(prepared?.issues) || state.tableChecksRequired);
  const shapeConfirmed = ability && !!form.author_shape && !!form.author_shape_confirmation;
  const shapeRequired = ability && (!revising || !!form.author_shape);
  const shapeMissing = shapeRequired && !shapeConfirmed;
  const hasRules = !workflow && !!form.decision;
  const decisionMissing = hasRules && !state.draft?.decision_confirmed;
  const draftStepBlocked = busy || disabled || uploading || pending.length > 0 || missing.length > 0 || shapeMissing || decisionMissing || (readyToGenerate
    && (!!prepared?.issues.length || (!workflow && (analysis.mustFix || prepared?.checks_status !== "empty" && !state.reviewed))));
  function runDraftStep() {
    return readyToGenerate ? state.generate().then(result => {
      if (result && workflow) router.push(workflowCardEditingHref(result.skill_id, result.version_id));
    }) : state.prepare();
  }

  const referenceScope = state.draft?.reference_scope;
  const draftBasis = new Set(form.basis_file_ids);
  const currentBasis = new Set(referenceScope?.current.flatMap(item => item.file_id ? [item.file_id] : []));
  const addedBasis = [...draftBasis].filter(id => !currentBasis.has(id)).length;
  const removedBasis = [...currentBasis].filter(id => !draftBasis.has(id)).length;
  const basisField = (includeAction = true) => <div className="space-y-3">
    {includeAction && <Button variant="outline" size="sm" disabled={disabled} onClick={() => setPickerOpen(true)}>{form.mode !== "workflow" && form.processing === "document" ? "选择要整理的文档（必选）" : "选择依据资料"}</Button>}
    {referenceScope && <div className="space-y-1 text-xs" role="status">
      {(referenceScope.current.length > 0 || draftBasis.size > 0) &&
        <p>当前正式依据 {referenceScope.current.length} 份；草稿依据 {draftBasis.size} 份。</p>}
      {addedBasis + removedBasis > 0 && <p>待发布：新增 {addedBasis} 份，移除 {removedBasis} 份。试跑先用草稿资料。</p>}
      {referenceScope.baseline_changed && <p>正式版本或资料已有变化，请保留草稿原文，从当前已发布版重新核对资料后生成。</p>}
      {referenceScope.current.filter(item => item.status !== '可用').map(item => <p key={item.doc_id}>{(item.file_id && names[item.file_id]) || "依据资料"}：{item.file_id ? item.status : "找不到原文件，暂时无法更改"}</p>)}
    </div>}
    {form.basis_file_ids.map(id => <div key={id} className="flex min-w-0 items-start gap-2 rounded-md bg-secondary p-3 text-xs">
      <FileText className="size-4 shrink-0" /><div className="min-w-0 flex-1"><p className="break-all">{names[id] || "文件信息暂不可用"}</p>
        <p className="mt-1 text-muted-foreground">{files[id] ? availabilityBadge(files[id]).label : "未能读取资料状态，准备时会重新检查"}</p></div>
      <Button size="icon" variant="ghost" className="size-6 shrink-0" disabled={disabled} aria-label={`移除依据 ${names[id] || id}`}
        onClick={() => update({ basis_file_ids: form.basis_file_ids.filter(value => value !== id) })}><X className="size-3" /></Button>
    </div>)}
  </div>;

  // ---- Ability mode: four screens over the same draft ----
  const abilityProcessing = form.mode === "workflow" ? undefined : form.processing;
  const reviewResult = assist.review?.result;
  const items = reviewResult?.status === "done" ? reviewItems(reviewResult.issues, reviewResult.questions) : [];
  const skippedItems = items.filter(item => assist.choices?.[item.key]?.choice === "skip");
  const understood = !!assist.understanding?.hash && (!prepared || prepared.source_revision !== state.draft?.revision || assist.understanding.hash === prepared.checks_review_hash);
  const reviewDone = !!reviewResult && understood && items.every(item => assist.choices?.[item.key]);
  const trialTarget = state.generated ? (abilityProcessing === "document" ? state.generated.document_batch_entry || state.generated : state.generated) : null;
  const trialVersionId = trialTarget?.version_id;
  const trialFresh = !!state.generated && !state.generationStale && !dirty;
  const stepStates: Record<AbilityStep, StepState> = {
    1: state.draft ? "done" : "todo",
    2: reviewDone ? "done" : "todo",
    3: shapeConfirmed && !decisionMissing ? "done" : ability && form.author_shape ? "stale" : "todo",
    4: state.generated && publishedVersion === state.generated.version_id && trialFresh ? "done" : state.generated && !trialFresh ? "stale" : "todo",
  };
  const stepNotes: Partial<Record<AbilityStep, string>> = {
    ...(skippedItems.length ? { 2: `${skippedItems.length} 条先不管` } : {}),
    ...(stepStates[3] === "stale" ? { 3: "要再看一眼" } : {}),
    ...(stepStates[4] === "stale" ? { 4: "试跑结果是旧的" } : {}),
  };
  useEffect(() => { if (state.draft) setAssist(state.draft.assist || {}); }, [state.draft?.form_draft_id, state.draft?.revision]); // eslint-disable-line react-hooks/exhaustive-deps
  // A saved draft opens where its work stands: a current trial on ④, otherwise on the assistant's look.
  useEffect(() => {
    if (!state.draft || stepChosen.current === state.draft.form_draft_id) return;
    stepChosen.current = state.draft.form_draft_id;
    if (startedBlank.current) { startedBlank.current = false; return; }
    const requested=new URL(window.location.href).searchParams.get('authoring_step');
    const waiting=!!state.draft.assist?.decision_package_wait;
    if(waiting) window.setTimeout(()=>document.getElementById('authoring-rule-package')?.focus(),0);
    setStep(waiting?2:requested==='1'?1:requested==='3'?3:requested==='4'?4:state.draft.form.authoring_entry && !state.draft.form.authoring_entry.suggestion && !state.draft.form.authoring_entry.route ? 1 : state.generated && !state.generationStale ? 4 : 2);
  }, [state.draft?.form_draft_id, workflow]); // eslint-disable-line react-hooks/exhaustive-deps
  // What the author confirmed in ② stands for the same organized checklist at generation time.
  useEffect(() => {
    if (ability && prepared?.checks_review_hash && assist.understanding?.hash === prepared.checks_review_hash && !state.reviewed) state.setReviewed(true);
  }, [ability, prepared?.checks_review_hash, assist.understanding?.hash, state.reviewed]); // eslint-disable-line react-hooks/exhaustive-deps
  function selectBasis(ids: string[]) {
    update({ basis_file_ids: [...new Set([...formRef.current.basis_file_ids, ...ids])] });
    void Promise.allSettled(ids.map(id => getLibraryFile(id))).then(results => results.forEach((r, i) => {
      if (r.status === "fulfilled") { setFiles(v => ({ ...v, [ids[i]]: r.value })); setNames(v => ({ ...v, [ids[i]]: r.value.original_name })); }
    }));
  }
  function takeEdit(edit: ReviewEdit) {
    const next = applyEdit(formRef.current[edit.section] || "", edit);
    if (next === null) return false;
    update({ [edit.section]: next });
    return true;
  }
  /** Check and generate in one go from the current text; the version a trial runs on, or null with the reason on screen. */
  async function generateTrialVersion(): Promise<string | null> {
    if (writing && (!shapeConfirmed || dirty)) return null;
    if (decisionMissing) { setStep(3);setShapeTab('rules');return null; }
    setNeedRecheck(false);
    const fresh = prepared && !dirty && prepared.source_revision === state.draft?.revision ? prepared : await state.prepare();
    if (!fresh || fresh.issues.length) return null;
    if (!writing && fresh.checks_status !== "empty" && assist.understanding?.hash !== fresh.checks_review_hash) { setNeedRecheck(true); return null; }
    const result = await state.generate({ prepared: fresh, reviewed: true });
    if (!result) return null;
    return (abilityProcessing === "document" ? result.document_batch_entry || result : result).version_id;
  }
  function renderAbilityFlow() {
    const nav = <StepNav step={showDescribe ? 1 : step} states={stepStates} notes={stepNotes} hasRules={hasRules}
      onOpen={target => { if (!state.recordAdopting && state.draft && (!showDescribe || entry?.suggestion || entry?.route)) { setDescribing(false); setStep(target); } }} />;
    if (showDescribe) return <>{nav}{describeCard()}</>;
    if (step === 1) return <>{nav}{childReturn}{saveFailed}<DescribeSettings mode={modeTabs} name={nameCard} processing={processingCard} basis={basisField()} materials={materialsCard()} onNext={() => setStep(2)} /></>;
    if (step === 2) return <>{nav}{childReturn}{saveFailed}{planCard}
      {form.mode !== "workflow" && !workflowChild && entry?.original_text && (form.processing === "encounter" || form.processing === "table") &&
        routeSwitch("batch")}
      {filled?.multiStep && !entry?.suggestion?.batch_plan && <p role="note" className="rounded-md border p-4 text-sm">你的描述像是要分几步做，可以改用流程模式（你写的描述会一起带过去）。
        <button type="button" className="ml-1 underline" onClick={switchToWorkflow}>改用流程模式</button></p>}
      <details className="rounded-md border p-3"><summary className="cursor-pointer text-sm">名称和材料类型</summary><div className="mt-3 space-y-4">{modeTabs}{nameCard}{processingCard}</div></details>
      {abilityProcessing === "document" && <Card role="region" aria-label="要整理的文档">
        <CardHeader><CardTitle className="text-base">要整理的文档（必选）</CardTitle></CardHeader>
        <CardContent className="space-y-3">
          <Button type="button" variant="outline" disabled={disabled || busy} onClick={() => setPickerOpen(true)}>选择要整理的文档</Button>
          {!form.basis_file_ids.length && <p className="text-sm text-warning-fg">请先选择要整理的文档。</p>}
          {basisField(false)}
        </CardContent>
      </Card>}
      {materialsCard({ note: materialCopy.review, buttons: mainAssetRoles.filter(role => role !== "reference"), choices: <div className="space-y-3 border-b pb-3">
        {abilityProcessing !== "document" && <h3 className="text-sm font-medium">这份资料要怎么用？</h3>}
        <div className="grid grid-cols-2 gap-3">
          {abilityProcessing !== "document" && <Button type="button" variant="outline" className="h-auto flex-col items-start whitespace-normal p-3 text-left" disabled={disabled || busy} onClick={() => setPickerOpen(true)}>
            查原文、标出处<span className="text-xs font-normal text-muted-foreground">从资料库选择。有页码时可显示页码。</span>
          </Button>}
          <Button type="button" variant="outline" className="h-auto flex-col items-start whitespace-normal p-3 text-left" disabled={disabled || busy || uploading} onClick={() => openAttachmentUpload("reference")}>
            {referenceAssetRole.title}<span className="text-xs font-normal text-muted-foreground">{referenceAssetRole.hint}</span>
          </Button>
        </div>
        {abilityProcessing !== "document" && basisField(false)}
      </div> })}
      <ReviewStep draft={state.draft} form={form as AbilityAuthoringFormInput} prepared={prepared} assist={assist} dirty={dirty} busy={busy}
        hasRules={hasRules}
        disabled={disabled} basisFiles={files} suggestionFor={suggestionFor} onAssist={setAssist} onAdopt={state.adoptAssistEdit} onChange={update} retryChecksOnOpen={retryChecksOnReview}
        onPrepare={options => { setRetryChecksOnReview(false); return state.prepare(options); }}
        onOpenPicker={() => setPickerOpen(true)} onSelectBasis={selectBasis} onBack={() => setStep(1)} onNext={() => setStep(3)} /></>;
    if (step === 3) return <>{nav}{childReturn}{saveFailed}
      {hasRules && <Tabs value={shapeTab} onValueChange={setShapeTab}><TabsList><TabsTrigger value="rules">评分规则</TabsTrigger><TabsTrigger value="shape">结果样子</TabsTrigger></TabsList></Tabs>}
      {hasRules && shapeTab==='rules' && state.draft && <div id="authoring-rules"><DecisionRules draft={state.draft} disabled={busy || disabled} dirty={dirty} shapeConfirmed={shapeConfirmed} focusRule={ruleFocus}
        onSaved={async value=>{state.receiveSaved(value);setAssist(value.assist || {});}} onNext={()=>setStep(4)}/></div>}
      <div hidden={hasRules && shapeTab!=='shape'} className="space-y-4">
      {materialsCard({ note: materialCopy.shape, buttons: ["output_sample", "template"], onlyButtons: true })}
      <ShapeConfirm key={state.draft?.form_draft_id || "new"} formDraftId={state.draft?.form_draft_id || null} revision={state.draft?.revision || 0}
        decision={"decision" in form ? form.decision : undefined}
        dirty={dirty} disabled={busy || disabled} saved={"author_shape" in form ? form.author_shape : undefined} confirmed={shapeConfirmed}
        batchCapable={abilityProcessing === "table" || abilityProcessing === "encounter"}
        reportRequirement={"batch_report" in form ? form.batch_report?.requirement || "" : ""}
        onReportRequirement={requirement => update({ batch_report: { requirement } })}
        document={abilityProcessing === "document"} onSave={() => state.save()} onProposal={setAssist}
        proposal={assist.shape_proposal && assist.shape_proposal.revision === state.draft?.revision ? assist.shape_proposal.result : null}
        onConfirmed={async draft => { await state.load(draft.form_draft_id); if(hasRules){setShapeTab('rules');}else setStep(4); }} />
      </div>
      <StepFooter back={{ label: "回到 ② 核对做法", onClick: () => setStep(2) }}>
        {shapeConfirmed && !hasRules && <Button onClick={() => setStep(4)}>下一步：试一试并发布</Button>}</StepFooter></>;
    return <>{nav}{childReturn}{saveFailed}
      {materialsCard({ note: form.assets.some(a => a.role === "output_sample" || a.role === "template") ? materialCopy.recheckShape : undefined, advanced: true })}
      {issuesCard}
      {tableChecksRequired && <div role="alert" className="space-y-2 rounded-md border p-4 text-sm">
        <p>表格检查项整理成功并确认后，才能试跑。请回到 ② 重新整理。</p>
        <Button variant="outline" disabled={busy || disabled || dirty} onClick={() => { setNeedRecheck(false); setRetryChecksOnReview(true); setStep(2); }}>回 ② 重新整理检查项</Button>
      </div>}
      {needRecheck && <p role="alert" className="rounded-md border p-4 text-sm">检查项整理得和你在 ② 确认的不一样了。<button type="button" className="ml-1 underline" onClick={() => setStep(2)}>回 ② 再确认一次</button></p>}
      {shapeMissing && <p role="alert" className="rounded-md border p-4 text-sm">结果样子还没确认。<button type="button" className="ml-1 underline" onClick={() => setStep(3)}>去 ③ 确认</button></p>}
      {decisionMissing && <p role="alert" className="rounded-md border p-4 text-sm">评分规则还没确认。<button type="button" className="ml-1 underline" onClick={()=>{setShapeTab('rules');setStep(3);}}>去 ③ 确认规则</button></p>}
      {(!state.generated || state.generationStale) && <Card><CardContent className="flex flex-wrap items-center justify-between gap-3 pt-6">
        <p className="text-sm">{state.generated ? "描述、文件或结果样子改过了，先按现在的内容生成一个试跑版本。" : "按现在的描述和结果样子生成一个试跑版本，然后挑几份材料试跑。"}</p>
        <Button disabled={busy || disabled || shapeMissing || decisionMissing || missing.length > 0} onClick={() => void generateTrialVersion()}>{busy ? "正在生成…" : "生成试跑版本"}</Button>
        {missing.length > 0 && <p className="w-full text-xs text-warning-fg">还缺：{missing.map(item => item.title).join("、")}，回 ② 补上。</p>}</CardContent></Card>}
      {state.generated && trialBlock}
      {state.generated && trialTarget && !trialContract.current?.scoped && state.draft && <TrialRounds formDraftId={state.draft.form_draft_id}
        versionId={trialTarget.version_id} skillId={trialTarget.skill_id} decision={hasRules?(form as AbilityAuthoringFormInput).decision:null} revision={state.draft.revision} rulesHash={state.draft.decision_hash}
        onGoRule={id=>{setRuleFocus(v=>({id,seq:(v?.seq || 0)+1}));setShapeTab('rules');setStep(3);}} shape={"author_shape" in form ? form.author_shape : null} assist={assist}
        stale={!trialFresh} disabled={busy || disabled} onAssist={setAssist} onApplyEdit={takeEdit} onRegenerate={generateTrialVersion}
        shownDetail={shownTrial} onGoReview={() => setStep(2)} onGoShape={() => setStep(3)} onOpenPicker={() => setPickerOpen(true)} register={registerTrial}
        onRunStarted={runId => void state.recordPreview(runId).catch(() => undefined)} />}
      <details className="rounded-md border p-4"><summary className="cursor-pointer text-sm">{materialCopy.generated}</summary>
        <div className="mt-4">{directoryCard}</div></details>
      <StepFooter back={{ label: "回到 ③ 看结果样子", onClick: () => setStep(3) }} /></>;
  }

  const modeTabs = !preserved && <Tabs value={workflow ? "workflow" : "ability"} onValueChange={mode => {
    void state.switchMode(mode as "ability" | "workflow").then(changed => { if (changed) setStep(mode === 'workflow' ? 2 : 1); });
  }}>
        <TabsList className="grid h-auto w-full grid-cols-2 sm:max-w-lg">
          <TabsTrigger value="ability" disabled={busy || disabled || uploading || pending.length > 0}>能力 · 做一件事</TabsTrigger>
          <TabsTrigger value="workflow" disabled={busy || disabled || uploading || pending.length > 0 || !!returning.childContext}>流程 · 串几个步骤</TabsTrigger>
        </TabsList>
      </Tabs>;
  const processingCard = !workflow && !preserved && <Card><CardHeader><CardTitle className="text-base">处理什么</CardTitle><p className="text-sm text-muted-foreground">先选这次工作面对的材料，原文由你填写。</p></CardHeader>
        <CardContent className="space-y-4">
          <div role="radiogroup" aria-label="处理什么" className="grid min-w-0 gap-3 md:grid-cols-4">
            {availableProcessingOptions.map((option, index) => <Button key={option.key} role="radio" aria-checked={(form.processing || "material") === option.key}
              disabled={disabled} variant="outline" className={`h-auto min-w-0 items-start justify-start whitespace-normal p-4 text-left ${form.processing === option.key ? "border-primary bg-secondary" : ""}`}
              tabIndex={(form.processing || "material") === option.key ? 0 : -1}
              onKeyDown={event => {
                if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"].includes(event.key)) return;
                event.preventDefault();
                const next = event.key === "Home" ? 0 : event.key === "End" ? availableProcessingOptions.length - 1
                  : (index + (event.key === "ArrowLeft" || event.key === "ArrowUp" ? availableProcessingOptions.length - 1 : 1)) % availableProcessingOptions.length;
                chooseProcessing(availableProcessingOptions[next].key);
                event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="radio"]')[next]?.focus();
              }}
              onClick={() => { if (form.processing !== option.key) chooseProcessing(option.key); }}>
              <span className="w-full min-w-0"><span className="block font-medium">{option.title}</span><span className="mt-2 block text-xs font-normal leading-5 text-muted-foreground">{option.hint}</span></span>
            </Button>)}
          </div>
          {!newCreation && !form.authoring_questions && form.processing === "encounter" && <div className="space-y-2"><label htmlFor="record-report" className="text-sm">病历检查侧重</label>
            <Select value={form.record_variant} disabled={disabled} onValueChange={value => update({ record_variant: value as AbilityAuthoringFormInput["record_variant"] })}>
              <SelectTrigger id="record-report" aria-describedby="record-report-help" className="w-full sm:w-64"><SelectValue /></SelectTrigger><SelectContent>
                <SelectItem value="general_record_check">病历逐项检查</SelectItem><SelectItem value="medication_review">用药点评报告</SelectItem>
              </SelectContent></Select>
            <p id="record-report-help" className="text-xs text-muted-foreground">逐条核对作者列出的要求，选“病历逐项检查”。需要一份围绕用药的点评，选“用药点评报告”。</p>
            <label htmlFor="focus-scope-label" className="block text-sm">运行时的补充说明怎么称呼（选填）</label>
            <Input id="focus-scope-label" aria-describedby="focus-scope-help" maxLength={100} value={form.focus_scope_label || ""} disabled={disabled}
              onChange={event => update({ focus_scope_label: event.target.value })} />
            <p id="focus-scope-help" className="text-xs text-muted-foreground">例如“本次重点关注的用药”。留空会显示“关注范围”。</p>
          </div>}
          {form.processing === "table" && <AuthorTableColumns columns={form.table_columns || []} disabled={disabled || busy}
            onChange={table_columns => update({table_columns: table_columns.length ? table_columns : undefined})} />}
          {form.authoring_questions ? <p className="text-sm">这里只登记材料形态；来源角色和字段由你在②确认，运行接线尚未开放。</p> : form.processing === "document" ? <p className="text-sm">资料从哪来：使用下方依据资料中选定的文档，运行时只补充说明。</p> : <ExternalOperationSource form={form} disabled={disabled || busy} onChange={operation => {
            const { operation: previous, ...rest } = form;
            state.change(operation ? { ...rest, operation } : rest);
          }} />}
        </CardContent>
      </Card>;
  function openAttachmentUpload(role: AuthoringFormAssetRole) {
    setUploadRole(role);
    uploadRef.current?.click();
  }
  function materialsCard({ note, buttons, choices, advanced = false, onlyButtons = false }: { note?: string; buttons?: AuthoringFormAssetRole[]; choices?: ReactNode; advanced?: boolean; onlyButtons?: boolean } = {}) {
    if (preserved && preserved.runtime_mode !== "deep_agent") return null;
    return <AttachedMaterials assets={form.assets} names={names} files={files} prepared={prepared} appliedAssets={appliedAssets}
      operations={form.mode !== "workflow" ? form.asset_operations || [] : []} inherited={!workflow && (!!state.generated || !!preserved)} workflow={workflow}
      disabled={disabled || busy} uploading={uploading} error={uploadError} note={note} choices={choices} buttons={buttons} advanced={advanced} onlyButtons={onlyButtons}
      onUpload={openAttachmentUpload} onRemove={removeAsset} onReplace={replaceAsset}
      onRoleChange={(fileId, role) => {
        if (state.generated && appliedAssets.some(f => f.source_file_id === fileId)) { setUploadError(materialCopy.roleChangeBlocked); return; }
        update({ assets: formRef.current.assets.map(item => item.file_id === fileId ? { ...item, role } : item) });
      }}
      onAdd={fileId => { const current = formRef.current; if (current.mode !== "workflow") state.change({ ...current,
        asset_operations: [...(current.asset_operations || []), { operation_id: crypto.randomUUID(), action: "add", file_id: fileId }] }); }}
      onOperations={asset_operations => { const current = formRef.current; if (current.mode !== "workflow") state.change({ ...current, asset_operations }); }} />;
  }
  const directoryCard = workflow ? <WorkflowCardDraftPreview form={form} prepared={prepared} onFocus={(stepId, field) => {
            setStep(2);
            const control = field?.startsWith("inputs.") ? `input-${field.slice(7)}` : field === "skill_ref" ? "skill" : field;
            const target = stepId ? document.getElementById(`step-${stepId}-${control || ""}`) || document.getElementById(`step-${stepId}`)?.querySelector<HTMLElement>("textarea,button") : document.getElementById(field === "output_fields" ? "workflow-output-primary" : field === "name" ? "ability-name" : `form-${field || "purpose"}`);
            window.setTimeout(() => { target?.scrollIntoView({ block: "center", behavior: "smooth" }); target?.focus(); }, 0);
          }} /> : <DirectoryPreview form={form} prepared={prepared} names={names} busy={busy} disabled={disabled} onPreview={openPreview} />;
  const issuesCard = !!prepared?.issues.length && <Card><CardHeader><CardTitle className="text-base">需要核对</CardTitle></CardHeader><CardContent className="space-y-3 text-sm">
            {prepared.issues.map((issue, index) => <p key={index} className="break-words">{"message_template" in issue ? issue.message_template : "流程卡片需要调整，请检查后重新核对。"}</p>)}</CardContent></Card>;
  const canChooseTrialBasis = !disabled && !busy && !uploading && (!preserved || preserved.reference_editable);
  const renderTrialBlock = (localStale = false, chooseWritingBasis?: () => void) => !workflow && state.generated && <div ref={trialRef} id="authoring-trial" tabIndex={-1} className="scroll-mt-20 outline-none">{!writing && trialContract.current?.scoped ? <TrialPanel key={`${state.draft?.form_draft_id}:${state.generated.version_id}:${state.generationAttempt}`} version={state.generated} form={form} files={files}
        revision={state.draft?.revision || 0} onNotesChange={notes => update({ notes })} stale={state.generationStale || dirty || pending.length > 0 || uploading} previewRunId={state.previewRunId} recordPreview={state.recordPreview} disabled={loading || conflict || !!state.loadFailedId || busy} onPublishingChange={setPublishing} onPublished={async id => { updatePublication(id, true); if (returning.childContext) await returning.finish("complete", id); }} /> : <TrialCompare formDraftId={state.draft?.form_draft_id} revision={state.draft?.revision} key={`${state.draft?.form_draft_id}:${state.generated.version_id}:${state.generationAttempt}`} version={state.generated} form={form} files={files}
        stale={state.generationStale || dirty || pending.length > 0 || uploading || localStale}
        regenerate={ability ? { ready: true, blocked: busy || disabled || writing && (!shapeConfirmed || dirty || localStale || uploading || pending.length > 0), run: generateTrialVersion } : { ready: readyToGenerate, blocked: draftStepBlocked, run: runDraftStep }}
        onTrialStarted={ability ? trial => addTrial.current?.(trial) : undefined}
        onShownRunChange={setShownTrial}
        draftBasisMissing={!writing && !form.basis_file_ids.length && (!preserved || !!preserved.reference_editable)}
        onChooseBasis={canChooseTrialBasis ? writing ? chooseWritingBasis : () => {
          if (!preserved) setStep(2);
          setPickerOpen(true);
        } : undefined}
        checklist={[...(shapeRequired ? [shapeConfirmed ? "✓ 结果样子已确认" : "! 请先到 ③ 确认结果样子"] : []), writing ? "✓ 本次病历事实保留原文出处" : form.basis_file_ids.length ? `✓ 依据资料已选 ${form.basis_file_ids.length} 份` : "",
          ...skippedItems.map(item => `! 第 ${item.no} 条建议你选了先不管：${item.skip || item.text}`),
          ...(ability && !writing ? trialChecklist(assist, trialVersionId) : [])]} previewRunId={state.previewRunId} recordPreview={state.recordPreview} disabled={loading || conflict || !!state.loadFailedId || busy} onPublishingChange={setPublishing} onPublished={returning.childContext ? async id => { updatePublication(id, true); await returning.finish("complete", id); } : undefined}
          onPublishedChange={isWorkflowChild ? undefined : value => updatePublication(state.generated!.version_id, value)} />}</div>;
  const trialBlock = renderTrialBlock();
  const childReturn = <>{returning.childContext && <Card><CardContent className="space-y-3 pt-6"><p className="text-sm">为原流程创建能力。生成后仍是未发布稿；发布成功后回填原来的那一步。</p>
        <div className="flex flex-wrap gap-2"><Button variant="outline" disabled={busy || disabled || uploading || pending.length > 0 || !returning.parent} onClick={() => void returning.finish("cancel")}>取消新建并返回流程</Button>
          {childGenerated && publishedVersion === childGenerated.version_id && <Button variant="outline" disabled={busy || disabled || uploading || pending.length > 0 || dirty || !returning.parent} onClick={() => void returning.finish("complete", state.generated!.version_id)}>已发布，返回流程</Button>}
          <Button variant="outline" asChild><a href={workflowParentFormHref(returning.childContext.parentId)}>回原流程查看</a></Button>
          {!returning.parent && <Button variant="outline" disabled={returning.busy} onClick={returning.retry}>重新读取原流程</Button>}
        </div></CardContent></Card>}
      {returning.error && <p role="alert" className="rounded-md border p-4 text-sm">{returning.error}</p>}</>;
  const nameCard = <Card><CardContent className="pt-6"><label htmlFor="ability-name" className="mb-2 block text-sm font-medium">{workflow ? "流程名称" : "能力名称"}</label>
            <Input id="ability-name" readOnly={disabled || !!preserved} value={form.name === (workflow ? "未命名流程" : "未命名能力") ? "" : form.name} onChange={event => { if (!disabled) update({ name: event.target.value }); }} placeholder={workflow ? "未命名流程" : "未命名能力"} />
            <p className="mt-2 text-xs text-muted-foreground">可以先保存原文，以后再补齐。</p>{suggestionFor("name")}</CardContent></Card>;
  // Autosave stops after a failed save; the four screens have no save button, so say so and offer one.
  const saveFailed = dirty && !busy && !!state.error && !conflict && <p role="status" className="flex flex-wrap items-center gap-2 rounded-md border p-3 text-sm">
    改动还没保存上，原因见页面顶部。<Button size="sm" variant="outline" disabled={disabled} onClick={() => void state.save()}>重新保存</Button></p>;
  const planCard = entry && <CreationPlanCard entry={entry} saved={!dirty && !!state.draft} onEdit={() => setStep(1)} />;
  function describeCard(onContinue?: () => void) {
    const clarification=recordChoice || (!workflow&&form.creation_intent?.kind==='clarify'&&entry?{text:entry.original_text,kind:'clarify' as const,question:entry.suggestion?.task_intent?.clarification_question}:null);
    return <><DescribeFirst text={formRef.current.authoring_entry?.original_text || ''}
      onText={text => {
        const current = formRef.current;
        const previous = current.mode !== "workflow" && current.creation_intent?.kind === "clarify" ? null : current.authoring_entry;
        setRecordChoice(null); setReorganization(null);
        state.change({...current, authoring_entry: {...previous, original_text: text, route: previous?.route ?? null}});
      }}
      disabled={disabled} materials={materialsCard()} saveStatus={busy ? '正在保存…' : dirty ? state.error ? '还没保存成功，请重试' : '有更改未保存，离开前请先保存' : state.draft ? '草稿已保存' : '填写后会自动保存'}
      onFill={async (result, text) => { await fillFromText(result, text); onContinue?.(); }}
      onSave={async () => !!await state.save()} onResume={() => setResumeOpen(true)}
      onSkip={text => {
        if (!workflow && newCreation && text.trim()&&!formRef.current.authoring_entry?.suggestion) {
          void holdRecordOriginal(text,'clarify');return;
        }
        const current = formRef.current;
        if (text.trim() && !current.authoring_entry?.route && !current.authoring_entry?.suggestion && !current.purpose) {
          const route = current.mode === 'workflow' ? current.batch_plan ? 'batch' : 'workflow'
            : questionnaireSourceId ? current.processing ?? 'material' : 'material';
          state.change({...current, purpose: text, authoring_entry: {original_text: text, route}});
        }
        setDescribing(false); setStep(text.trim() || workflow ? 2 : 1); onContinue?.();
      }}
      skipDisabled={!!clarification && clarification.text === (formRef.current.authoring_entry?.original_text || '')}
      guidance={<>{clarification && clarification.text === entry?.original_text && <div className="space-y-3 rounded-md border p-4 text-sm">
        {clarification.kind==='clarify'?<p>{clarification.question||'请说说这份结果要写哪些内容，或给一小段你想要的样子。'}</p>
          : <p role="alert">病历逐项检查暂时无法创建，原话已保留，请稍后重试。</p>}
      </div>}
      {writingTransfer && writingTransfer.text === entry?.original_text && <div className="space-y-2">
        <Button variant="outline" disabled={disabled || transferring} onClick={() => void transferWriting(writingTransfer.description)}>去新建报告</Button>
      </div>}
      {transferError && <p role="alert">{transferError}</p>}
      {proposed && (writing || workflow && !form.batch_plan) && [{key: "name" as const, title: "名称"}, ...sections].map(({key, title}) => {
        const suggestion = suggestionFor(key);
        return suggestion && <section key={key}><p className="mb-1 text-sm font-medium">{title}</p>{suggestion}</section>;
      })}</>} />
      {workflow && state.error && <p role="alert">{state.error}</p>}{uploadError && <p role="alert">{uploadError}</p>}</>;
  }
  async function openRecordEntry(text?: string) {
    if (entryTransition.current || disabled) return;
    const original = text ?? formRef.current.authoring_entry?.original_text ?? formRef.current.purpose;
    const capturedEpoch = state.getEditEpoch();
    entryTransition.current = true;
    try {
      const available = await getAuthoringBridgeAvailability().then(value => value.available).catch(() => false);
      if (!entryAlive.current || state.getEditEpoch() !== capturedEpoch) return;
      if (!available) {
        const latest = formRef.current;
        if (latest.mode !== "workflow" && latest.authoring_entry?.suggestion && latest.creation_intent?.kind === 'checking') {
          state.change({...latest, authoring_entry: {...latest.authoring_entry, route: 'encounter'}});
          if (await state.save()) { setRecordChoice(null); setDescribing(false); setStep(2); }
        } else {
          await holdRecordOriginal(original, 'unavailable');
        }
        return;
      }
      if (await state.startRecordForm()) {setRecordEntry(true);setRecordChoice(null);setDescribing(false);}
    } finally { entryTransition.current = false; }
  }
  async function reviseRequirement(){
    if(await state.startDescriptionForm()){
      newEntrySession.current=true;setRecordChoice(null);setDescribing(true);setStep(1);
    }
  }
  const commonPortals = <>
    <EnhancedFilePicker open={pickerOpen} referenceDocumentsOnly authoringBindableOnly maxFiles={100} excludeFileIds={new Set(form.basis_file_ids)} onClose={() => setPickerOpen(false)}
      onConfirm={selection => {
        if (state.recordAdopting) return;
        update({ basis_file_ids: [...new Set([...formRef.current.basis_file_ids, ...selection.map(item => item.file.file_id)])] });
        setFiles(value => ({ ...value, ...Object.fromEntries(selection.map(item => [item.file.file_id, item.file])) }));
        setNames(value => ({ ...value, ...Object.fromEntries(selection.map(item => [item.file.file_id, item.file.original_name])) })); setPickerOpen(false);
      }} />
    <input ref={uploadRef} aria-label="上传随附文件" hidden multiple type="file" onChange={event => { void upload(event.target.files); event.target.value = ""; }} />
    <AssetRoleDialog initialRole={uploadRole} key={pending.map(item => item.file_id).join("|")} files={pending} onClose={() => setPending([])} onConfirm={assets => {
      if (state.recordAdopting) return;
      update({ assets: [...formRef.current.assets.filter(item => !assets.some(asset => asset.file_id === item.file_id)), ...assets] }); setPending([]);
    }} />
    <ResumeFormsDialog open={resumeOpen} onClose={() => setResumeOpen(false)} onSelect={id => {
      if (state.recordAdopting) return;
      if (dirty && !window.confirm("载入另一份表单会替换未保存的内容。确定继续？")) return;
      // A draft picked here opens where its work stands, like one opened by link;
      // a new-workspace draft renders NewAuthoringWorkspace once loaded.
      setResumeOpen(false); setFilled(null); setDescribing(false); startedBlank.current = false; newEntrySession.current = false; void state.load(id);
    }} />
  </>;
  // Do not mount a legacy editor before the persisted opt-in marker is known.
  // Its catalog/review effects would otherwise run during the first paint.
  if (state.draft?.workspace) return <NewAuthoringWorkspace initial={state.draft} key={state.draft.form_draft_id} />;
  // An old draft written before the original-words entry keeps its seven columns.
  const legacyOriginal = entry?.original_text?.trim() ? entry.original_text : sections.filter(({ key }) => form[key].trim())
    .map(({ key, title }) => `${title}\n${form[key].trim()}`).join("\n\n");
  if (state.draft?.legacy_authoring_read_only && form.mode === "ability") return <>
    <Header breadcrumbs={[{ label: "能力", href: returnTo }, { label: "旧草稿" }]} />
    <Main className="space-y-4">
      <h1 className="text-page-title">{form.name}</h1>
      <p>此草稿用的是旧方式，复制原要求可新建。</p>
      <p className="whitespace-pre-wrap">{legacyOriginal}</p>
      <Button disabled={transferring || !legacyOriginal.trim()} onClick={() => void transferWorkspace(legacyOriginal, form.name, form)}>复制原要求去新建</Button>
      {transferError && <p role="alert">{transferError}</p>}
    </Main>
  </>;
  if (state.draft?.legacy_writing_read_only) return <>
    <Header breadcrumbs={[{ label: "能力", href: returnTo }, { label: "旧写作草稿" }]} />
    <Main className="space-y-4">
      <h1 className="text-page-title">{form.name}</h1>
      <p>旧写作草稿可查看。请复制原话去新建报告。</p>
      <p className="whitespace-pre-wrap">{entry?.original_text || form.purpose}</p>
      <Button disabled={transferring} onClick={() => void transferWriting()}>复制原话去新建报告</Button>
      {transferError && <p role="alert">{transferError}</p>}
    </Main>
  </>;
  const awaitingRestore = !state.draft && typeof window !== 'undefined'
    && (new URL(window.location.href).searchParams.has('draft_id')
      || new URL(window.location.href).searchParams.has('skill_id'));
  if (awaitingRestore) return <><Header breadcrumbs={[{label:'能力',href:returnTo},{label:'继续填写'}]}/><Main>
    {state.error ? <div role="alert" className="space-y-3">
      <p>{state.error}</p>
      {restoreUnavailable ? <div className="flex gap-2">
        <Button asChild variant="outline"><a href="/skill-studio/create">新建能力</a></Button>
        {publishedEditorHref && <Button asChild><a href={publishedEditorHref}>从当前发布版重新编辑</a></Button>}
      </div> : <Button variant="outline" onClick={() => void state.load(state.loadFailedId || params.get("draft_id") || "version")}>重新加载填写内容</Button>}
    </div>
      : <p role="status">正在加载保存的填写内容…</p>}
  </Main></>;
  if(!workflow&&form.creation_intent?.kind==='writing'&&!showDescribe)return <>
    <WritingRequirementsWorkspace key={state.draft?.form_draft_id||'new-writing'} state={state} returnTo={returnTo} names={names}
      materials={materialsCard()} trial={renderTrialBlock} published={publishedVersion===state.generated?.version_id} generationBlocked={disabled||uploading||pending.length>0} onGenerate={generateTrialVersion} onSelectReferences={()=>setPickerOpen(true)} onReviseRequirement={reviseRequirement}/>{commonPortals}
  </>;
  if (!workflow && form.authoring_questions?.schema_version === 'authoring_questions/v3'&&!showDescribe) return <>
    <LightQuestionnaireWorkspace key={state.draft?.form_draft_id} state={state} returnTo={returnTo} recordOnly={recordEntry || form.processing === 'encounter'}
      onReviseRequirement={reviseRequirement} onBatch={() => changeCreationRoute("batch")} onSingle={() => changeCreationRoute("single")}
      onLoad={id => {newEntrySession.current=false;setRecordEntry(false);setDescribing(false);void state.load(id);}} />
    {commonPortals}
  </>;
  if (!workflow && form.authoring_questions&&!showDescribe) return <>
    <QuestionnaireWorkspace key={state.draft?.form_draft_id || 'new-questionnaire'} state={state} names={names}
      name={nameCard} processing={processingCard} basis={basisField()} returnTo={returnTo} onLoad={id=>{newEntrySession.current=false;setDescribing(false);void state.load(id);}}/>
    <EnhancedFilePicker open={pickerOpen} referenceDocumentsOnly authoringBindableOnly maxFiles={100}
      excludeFileIds={new Set(form.basis_file_ids)} onClose={()=>setPickerOpen(false)} onConfirm={selection=>{
        selectBasis(selection.map(item=>item.file.file_id));setPickerOpen(false);
      }}/>
  </>;
  const abilityFlow = renderAbilityFlow();
  const notices = state.draft?.creation_notices;
  const creationNotices = notices && <div className="space-y-2 text-sm">
    {questionnaireSourceId && <div className="rounded-md border p-3">
      <p role="status">问卷里填写的内容没有带过来，原问卷保留在草稿列表。</p>
      <Link className="underline" href={workflowParentFormHref(questionnaireSourceId)} target="_blank" rel="noopener noreferrer">打开原问卷</Link>
    </div>}
    {notices.batch_summary_kept && <p role="status">整批汇总要求保留在原批量稿里。</p>}
    {!!notices.retained_author_text?.length && <details className="space-y-2 rounded-md border p-3">
      <summary className="cursor-pointer">以下内容没有带过来，仍保留在原稿</summary>
      {notices.retained_author_text.map(({label,text}, index) => <div key={index}>
        <p className="font-medium">{label}</p><p className="whitespace-pre-wrap break-words">{text}</p>
      </div>)}
    </details>}
    {notices.batch_summary_candidate && <BatchSummaryHint text={notices.batch_summary_candidate} />}
  </div>;
  if (showDescribe && workflow) return <><Header breadcrumbs={[{label: '能力', href: returnTo}, {label: '新建能力'}]} /><Main className="space-y-4">
    {creationNotices}<StepNav step={1} states={stepStates} notes={stepNotes} onOpen={setStep} />{describeCard()}{commonPortals}</Main></>;
  if (workflow && form.batch_plan) return <><Header breadcrumbs={[{label: '能力', href: returnTo}, {label: '新建能力'}]} /><Main className="space-y-4">
    <StepNav step={step} states={stepStates} notes={stepNotes} onOpen={setStep} />
    {state.error && <p role="alert">{state.error}</p>}{saveFailed}{creationNotices}
    {step === 1 ? describeCard() : step === 2 ? <>{planCard}{nameCard}{routeSwitch("single")}<BatchFlowCards form={form} disabled={disabled || busy} onChange={state.change}
      suggestionFor={proposed ? suggestionFor : undefined} onCreateSingle={() => void returning.create('batch_single')} />
      {returning.error && <p role="alert">{returning.error}</p>}<Button onClick={() => setStep(3)}>下一步：看结果样子</Button></>
      : step === 3 ? <><AuthoringResultPreview batch /><p className="whitespace-pre-wrap">{form.batch_plan.summary_requirement}</p><Button onClick={() => setStep(4)}>下一步：试一试并发布</Button></>
      : <>{prepared?.issues.map((issue, i) => <p role="alert" key={i}>{formError(new ApiRequestError(422, issue.code, issue.code))}</p>)}
        <Button disabled={disabled || busy || !form.batch_plan.confirmed || !!form.batch_plan.unsupported_reason} onClick={() => void (async () => {
          const fresh = await state.prepare(); if (fresh && !fresh.issues.length) await state.generate({prepared: fresh, reviewed: true});
        })()}>{busy ? '正在准备…' : state.generated ? '按当前要求生成新试用版本' : '准备试用版本'}</Button>
        {state.generated && !state.generationStale && <BatchFlowTrialPanel skillId={state.generated.skill_id} versionId={state.generated.version_id} plan={form.batch_plan} />}</>}
    <Button variant="outline" disabled={disabled || busy} onClick={() => void state.save()}>保存，稍后继续</Button>{commonPortals}
  </Main></>;

  return <>
    <Header breadcrumbs={[{ label: "能力", href: returnTo }, { label: revising ? '编辑能力' : "创建能力" }]} />
    <Main className="min-w-0">
      {creationNotices}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div><h1 className="text-xl font-semibold">{workflow ? "把几个能力串成流程" : revising ? '编辑能力' : "创建能力"}</h1><p className="mt-1 text-sm text-muted-foreground">{revising ? '修改后重新核对、生成、试跑与发布；生成会创建新版本，已发布版本保持不变。' : '把你的工作方法写下来，随时保存、回来继续。'}</p></div>
        <div className="flex flex-wrap gap-2"><Button asChild variant="ghost"><Link href={returnTo}>返回</Link></Button><Button variant="outline" disabled={busy || loading || uploading || pending.length > 0 || publishing} onClick={() => setResumeOpen(true)}>继续填写</Button></div>
      </div>
      {loading && <p role="status">正在加载保存的填写内容…</p>}
      {state.error && <div role="alert" className="space-y-3 rounded-md border p-4 text-sm">
        {state.loadFailedId && <Button variant="outline" disabled={loading} onClick={() => void state.load(state.loadFailedId!)}>重新加载填写内容</Button>}
        <p>{state.error}</p>
        {!workflow && state.pendingDeletes.length > 0 && <div className="space-y-2">
          <p className="font-medium">待确认从新版本删除的文件</p>
          <ul className="space-y-1">{state.pendingDeletes.map(f => <li key={f.asset_ref} className="break-all text-xs">
            <span className="font-medium">{assetName(f.path)}</span></li>)}</ul>
          <p className="text-xs text-muted-foreground">只从下一个版本删除；文件库原件和已生成的旧版本会保留。如要保留文件，请重新添加到随附文件。</p>
          <Button variant="outline" disabled={busy || disabled || uploading || pending.length > 0} onClick={confirmPendingDeletes}>确认删除并重新核对</Button>
        </div>}
        {conflict && <div className="flex flex-wrap gap-2">
          <Button variant="outline" disabled={busy || loading} onClick={() => {
            if (state.draft && window.confirm("重新加载会替换本页未保存的内容。请先复制需要保留的原文。确定重新加载？")) void state.load(state.draft.form_draft_id);
          }}>重新加载服务器内容</Button><p className="text-xs text-muted-foreground">不重新加载时，可以继续查看、复制本页原文。</p>
        </div>}
      </div>}
      {!workflow && !showDescribe && <DecisionSource draft={state.draft} dirty={dirty} disabled={disabled || busy}
        onSaved={async value=>{state.receiveSaved(value);setAssist(value.assist || {});}}
        onNext={()=>{setShapeTab('rules');setStep(3);window.setTimeout(()=>document.getElementById('authoring-rules')?.scrollIntoView?.({block:'start'}),0);}} />}
      {preserved && hasRules && state.draft && <div id="authoring-rules"><DecisionRules draft={state.draft} disabled={busy || disabled} dirty={dirty} shapeConfirmed={true}
        onSaved={async value=>{state.receiveSaved(value);setAssist(value.assist || {});}} onNext={()=>trialRef.current?.focus()} /></div>}
      {ability ? abilityFlow : <>
      <StepNav step={step} states={stepStates} notes={stepNotes} onOpen={setStep} />
      {step === 1 && entry ? describeCard() : null}
      {childReturn}
      {workflow && state.draft && Object.values(state.draft.workflow_return_contexts || {}).filter(c => c.state === "pending" && form.cards.steps.some(s => s.step_id === c.step_id)).map(c => <Card key={c.context_id}><CardContent className="flex flex-wrap items-center gap-3 pt-6">
        <p className="flex-1 text-sm">步骤 {form.cards.steps.findIndex(s => s.step_id === c.step_id) + 1} 的新能力尚未返回。</p>
        <Button variant="outline" disabled={busy || disabled || dirty} onClick={() => router.push(workflowChildFormHref(state.draft!.form_draft_id, c.context_id, c.child_form_draft_id))}>继续创建这个能力</Button>
      </CardContent></Card>)}
      {filled && !workflow && <div role="note" aria-label="整理结果" className="flex flex-wrap items-start justify-between gap-3 rounded-md border p-4 text-sm">
        <div className="min-w-0 flex-1 space-y-1">
          <p>{filled.fallback === "model_failed" ? "暂时没能自动整理，原文已放进“用途”，请手动分到各栏。"
            : filled.fallback ? "没能自动分栏，原文已放进“用途”，请手动调整。" : `已按你的原话分到各栏，没有替你补写内容。${filled.empty.length ? `还没写到的栏目：${filled.empty.join("、")}。` : ""}`}</p>
          {filled.multiStep && !entry?.suggestion?.batch_plan && <p>你的描述像是要分几步做，可以改用流程模式（你写的描述会一起带过去）。<button type="button" className="ml-1 underline" onClick={switchToWorkflow}>改用流程模式</button></p>}
        </div>
        <Button variant="ghost" size="sm" onClick={() => setFilled(null)}>知道了</Button>
      </div>}
      {workflow && step === 2 && modeTabs}
      <div style={workflow && step !== 2 ? {display:'none'} : undefined} className="grid min-w-0 items-start gap-5 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div className="min-w-0 space-y-4">
          {nameCard}
          {preserved ? <PreservedBodyFields body={body} disabled={disabled} hasDirectory={preserved.runtime_mode === "deep_agent"}
            basis={preserved.reference_editable ? basisField() : undefined}
            basisNames={form.basis_file_ids.map(id => names[id] || "文件信息暂不可用")}
            onChange={body => update({ body })} /> : <SectionFields form={form} disabled={disabled} analysis={analysis}
            stepsSlot={workflow ? <WorkflowCardForm analysis={analysis} cards={form.cards} disabled={disabled || busy || uploading || pending.length > 0} onChange={cards => state.change({ ...form, cards })} onCreateAbility={id => void returning.create(id)} /> : undefined} onChange={(key, value) => update({ [key]: value })}
            checks={null} basis={basisField()} />}
          {materialsCard({ note: workflow ? materialCopy.workflow : undefined, advanced: true })}
        </div>
        <aside className="min-w-0 space-y-4 lg:sticky lg:top-20">
          {workflow && <AnalysisPanel state={analysis} disabled={busy || disabled || uploading || pending.length > 0} dirty={dirty} saved={!!state.draft} />}
          {workflow ? step === 2 && directoryCard : <details className="rounded-md border p-4"><summary className="cursor-pointer text-sm">{materialCopy.generated}</summary><div className="mt-4">{directoryCard}</div></details>}
        </aside>
      </div>
      {workflow && step === 2 && <>{planCard}<Button onClick={() => setStep(3)}>下一步：看结果样子</Button></>}
      {workflow && step === 3 && <>{directoryCard}<Button onClick={() => setStep(4)}>下一步：试一试并发布</Button></>}
      {workflow && step === 4 && directoryCard}
      {!workflow && state.generated && trialBlock}
      <div className="sticky bottom-0 z-10 flex flex-wrap items-center justify-between gap-3 rounded-md border bg-card p-4 shadow-sm">
        <div role="status" className="min-w-0 flex-1 text-xs leading-5 text-muted-foreground">
          <p>{busy ? "正在处理…" : dirty ? "有未保存的修改" : state.draft ? "已保存" : "填写后会自动保存，也可以手动保存"}</p>
          {!busy && state.error && <p className="text-danger-fg">上一步没有完成，原因见页面顶部。<button type="button" className="ml-1 underline" onClick={() => window.scrollTo?.({ top: 0, behavior: "smooth" })}>查看原因</button></p>}
          {generateNext && readyToGenerate && !workflow && prepared?.checks_status !== "empty" && !state.reviewed && <p>请先勾选上方检查项下的核对确认，再生成草稿。</p>}
          {missing.length > 0 && <p>以后生成前需要填写：{missing.map(item => item.title).join("、")}。现在可以先保存。</p>}
          {shapeMissing && <p>生成前请先在“确认结果样子”里确认结果长什么样。</p>}
        </div>
        {!workflow && state.generated && !state.generationStale && <>
          <p role="status" className="text-sm">草稿已生成。下一步：试一试并发布。</p>
          <Button onClick={() => { trialRef.current?.scrollIntoView?.({ behavior: "smooth", block: "start" }); trialRef.current?.focus(); }}>去试跑</Button>
        </>}
        <Button variant="outline" disabled={busy || disabled || uploading || pending.length > 0 || (!dirty && !!state.draft)} onClick={() => void state.save()}>保存草稿</Button>
        {workflow && step === 4 && state.generated && !state.generationStale && <Button disabled={busy || disabled || dirty} onClick={() => router.push(workflowCardEditingHref(state.generated!.skill_id, state.generated!.version_id))}>打开已保存版本</Button>}
        {generateNext && (!workflow || step === 4) && <Button disabled={draftStepBlocked} onClick={() => void runDraftStep()}>{readyToGenerate ? "生成草稿" : "核对并准备草稿"}</Button>}
      </div>
      </>}
    </Main>
    {commonPortals}
    <Dialog open={previewPath !== null} onOpenChange={open => { if (!open) setPreviewPath(null); }}>
      <DialogContent className="max-h-[85vh] min-w-0 overflow-y-auto sm:max-w-3xl">
        <DialogHeader><DialogTitle className="break-all">{previewPath}</DialogTitle><DialogDescription>{previewPath === "SKILL.md" ? preserved ? "正文预览：开头的设置信息保持原样。" : "正文预览：服务器按固定顺序拼装七栏原文。" : "服务器确认的文件内容，只读预览。"}</DialogDescription></DialogHeader>
        {busy ? <p role="status">正在准备预览…</p> : preview !== undefined ? <pre className="min-w-0 whitespace-pre-wrap break-all rounded-md bg-secondary p-4 text-sm leading-6">{preview}</pre>
          : <p role="status" className="text-sm">{state.error || "暂时没有可显示的服务器预览，请核对填写内容后重试。"}</p>}
        <DialogFooter><Button variant="outline" disabled={busy || disabled} onClick={() => void state.prepare()}>重新准备预览</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  </>;
}

function AuthorTableColumns({ columns, onChange, disabled }: {
  columns: SkillTableColumn[]; onChange: (columns: SkillTableColumn[]) => void; disabled: boolean;
}) {
  const [name, setName] = useState("");
  const duplicate = columns.some(column => column.label.toLowerCase() === name.trim().toLowerCase());
  const add = () => {
    if (!name.trim() || duplicate || columns.length >= 100) return;
    onChange([...columns, { label: name.trim(), required: true }]);
    setName("");
  };
  return <fieldset className="space-y-2 text-sm" disabled={disabled}>
    <legend>表格列（选填）</legend>
    <p className="text-muted-foreground">按模板中出现的顺序添加列，并勾选必须提供的列。</p>
    {columns.length > 0 && <ol className="space-y-1">
      {columns.map((column, index) => <li key={column.label} className="flex flex-wrap items-center gap-3">
        <span>{column.label}</span>
        <label className="flex items-center gap-1"><input type="checkbox" checked={column.required}
          aria-label={column.label + "为必需列"}
          onChange={event => onChange(columns.map((item, i) => i === index ? {...item, required: event.target.checked} : item))} />必需</label>
        <Button type="button" size="sm" variant="ghost" aria-label={"移除列 " + column.label}
          onClick={() => onChange(columns.filter((_, i) => i !== index))}>移除</Button>
      </li>)}
    </ol>}
    <div className="flex max-w-md gap-2">
      <Input aria-label="表格列名" maxLength={80} value={name} onChange={event => setName(event.target.value)} />
      <Button type="button" variant="outline" disabled={!name.trim() || duplicate || columns.length >= 100} onClick={add}>添加列</Button>
    </div>
    {duplicate && <p role="status">已有同名的表格列。</p>}
  </fieldset>;
}
