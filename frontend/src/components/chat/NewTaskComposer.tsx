"use client";

import { isChatSubmitKey } from "@/lib/chat-submit-key";

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { BookOpen, Files, Paperclip, Loader2 } from "lucide-react";
import { toast } from "sonner";

import { PatientRecordPicker, PatientRecordDraftTag, type PendingRecordSelection } from "./PatientRecordPicker";
import { useAuth } from "@/lib/auth-context";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { useCanViewTechnicalDetails } from "@/lib/technical-details-access";
import { ComposerVerificationControl } from "./ComposerVerificationControl";
import { useChatSkillLaunch } from './useChatSkillLaunch';
import { isDedicatedSkillRunEntry } from '@/lib/skill-launch';
import { MaterialPreparationError, prepareSkillLaunch, validateSkillMaterials } from '@/components/skill-run/skill-run-launch';
import { SkillMaterialChecklist, PendingComposerMaterials, useComposerMaterials } from "./SkillMaterialChecklist";
import { composerSourceQaMode, menuComposerSkill } from "./composer-state";
import { DocumentSetPickerDialog } from "@/components/document-distillation/DocumentSetPickerDialog";
import { ChatInputArea, type AttachedFile } from "@/components/chat/ChatInputArea";
import { ReferencedFilePicker } from "@/components/chat/ReferencedFilePicker";
import type { ReferencedFile } from "@/components/chat/ReferencedFileChips";
import {
  beginFirstTurnHandoff,
  deriveFirstTurnTitle,
  newTaskFirstTurnAnswerMode,
  PENDING_FIRST_TURN_CONTRACT_VERSION,
  stableUniqueScopeIds,
  writePendingFirstTurn,
  type FirstTurnHandoff,
  type PendingFirstTurn,
} from "@/components/chat/first-turn";
import { Button } from "@/components/ui/button";
import { TooltipProvider } from "@/components/ui/tooltip";
import {
  createChatSession,
  createDocumentSetChatSession,
  listDistilledDocuments,
  type DistilledDocument,
  chatRuntimeErrorMessage,
  getChatFileParseStatus,
  listChatModels,
  listSkills,
  uploadChatFiles,
  type ChatModel,
  type LibraryFile,
  type SkillItem,
} from "@/lib/api";
import { filterActivePublishedSkills } from "@/lib/skills";
import { consumeEvidenceSearchDraft } from "@/lib/evidence-search-draft";

type SubmissionPhase = "idle" | "creating" | "handoff_ready" | "navigating";

let batchCounter = 0;

function nextBatchId(): string {
  batchCounter += 1;
  return `new-task-${batchCounter}-${Date.now()}`;
}

function newSubmissionId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `submission-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export function NewTaskComposer() {
  const router = useRouter();
  const { user } = useAuth();
  const canChooseModel = useCanViewTechnicalDetails();
  const [patientPicker, setPatientPicker] = useState(false);
  const [pendingRecord, setPendingRecord] = useState<PendingRecordSelection | null>(null);
  const [documentPickerOpen, setDocumentPickerOpen] = useState(false);
  const [documents, setDocuments] = useState<DistilledDocument[]>([]);
  const [documentsError, setDocumentsError] = useState<string | null>(null);
  const openDocumentPicker = async () => {
    if (phase !== 'idle') return;
    setDocumentsError(null);
    try { const result = await listDistilledDocuments(true); setDocuments(result.documents); setDocumentPickerOpen(true); }
    catch { setDocumentsError('无法读取资料列表，请重试'); }
  };
  // 「在对话中使用」 on the publish success page hands over one exact published
  // version. The capability is pre-selected but not auto-run: the user still
  // writes and sends the first turn, which carries the pin to the host.
  const searchParams = useSearchParams();
  const handoffSkillId = searchParams.get("skill_id")?.trim() || undefined;
  const handoffSkillVersionId = searchParams.get("skill_version_id")?.trim() || undefined;
  const fileInputRef = useRef<HTMLInputElement>(null);
  const submissionLockRef = useRef(false);
  const handoffRef = useRef<FirstTurnHandoff | null>(null);
  const [phase, setPhase] = useState<SubmissionPhase>("idle");
  const [handoff, setHandoff] = useState<FirstTurnHandoff | null>(null);
  const [handoffError, setHandoffError] = useState<string | null>(null);
  const [creationError, setCreationError] = useState<string | null>(null);
  const [input, setInput] = useState("");
  useEffect(() => {
    try {
      const draft = consumeEvidenceSearchDraft(window.sessionStorage, searchParams.get("evidence_draft"));
      if (draft) setInput((current) => current || draft);
    } catch {
      // A blocked browser store must not initiate a request or erase user text.
    }
  }, [searchParams]);
  const [chatLaunchSupported, setChatLaunchSupported] = useState(false);
  const [sourceQaEnabled, setSourceQaEnabled] = useState(false);
  const [sourceQaMode, setSourceQaMode] = useState<"source_qa" | "enhanced">("enhanced");
  const [models, setModels] = useState<ChatModel[]>([]);
  const [runtimeUnavailable, setRuntimeUnavailable] = useState<string | null>(null);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [skillsLoading, setSkillsLoading] = useState(true);
  const [skillsError, setSkillsError] = useState<string | null>(null);
  const [skillsReload, setSkillsReload] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setSkillsLoading(true);
    setSkillsError(null);
    listSkills({ active_published: true, exclude_batch_wrappers: true, include_material_requirements: true })
      .then((items) => {
        if (!cancelled) setSkills(filterActivePublishedSkills(items));
      })
      .catch(() => {
        if (!cancelled) setSkillsError("加载能力列表失败，请重试");
      })
      .finally(() => {
        if (!cancelled) setSkillsLoading(false);
      });
    return () => { cancelled = true; };
  }, [skillsReload]);
  const [selectedModelId, setSelectedModelId] = useState("");
  const [requestedSkillId, setRequestedSkillId] = useState<string | undefined>(handoffSkillId);
  // The pin only survives while the pre-selected capability is still the chosen
  // one; switching capability drops it rather than sending it against another.
  const requestedSkillVersionId = requestedSkillId && requestedSkillId === handoffSkillId
    ? handoffSkillVersionId
    : undefined;
  const [attachedFiles, setAttachedFiles] = useState<AttachedFile[]>([]);
  const [referencedFiles, setReferencedFiles] = useState<ReferencedFile[]>([]);
  const [referencePickerOpen, setReferencePickerOpen] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void Promise.all([
      listChatModels()
        .then((catalog) => ({ catalog, error: null as string | null }))
        .catch((error) => ({ catalog: null, error: chatRuntimeErrorMessage(error) })),
    ]).then(([modelResult]) => {
      if (cancelled) return;
      setRuntimeUnavailable(modelResult.error);
      setChatLaunchSupported(modelResult.catalog?.chat_skill_launch_supported === true);
      setSourceQaEnabled(Boolean(modelResult.catalog?.source_qa_enabled));
      setSourceQaMode(modelResult.catalog?.source_qa_default_enabled ? "source_qa" : "enhanced");
      const modelList = modelResult.catalog?.models ?? [];
      setModels(modelList);
      setSelectedModelId(
        modelList.find((model) => model.default)?.id || modelList[0]?.id || "",
      );
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const hasUploadingFiles = attachedFiles.some((file) => file.uploading);
  const hasParsingFiles = attachedFiles.some(
    (file) => file.fileId && !file.parseReady && !file.error,
  );
  const hasMissingReference = referencedFiles.some(
    (file) => file.storage_status === "missing",
  );
  const readyFiles = attachedFiles.filter((file) => file.fileId && !file.error);
  const composerSkill = requestedSkillId ? { ...menuComposerSkill(requestedSkillId, skills), ...(requestedSkillVersionId ? { versionId: requestedSkillVersionId } : {}) } : null;
  const materials = useComposerMaterials(composerSkill, attachedFiles, referencedFiles, pendingRecord, () => setPendingRecord(null));
  const skillLaunch = useChatSkillLaunch(user?.user_id || '', 'new', sessionId => { router.push(`/chat/${sessionId}`); });
  const skillReady = chatLaunchSupported && Boolean(materials.config && !isDedicatedSkillRunEntry(materials.config)
    && validateSkillMaterials(materials.config, materials.draft).ready);
  const composerBusy = phase === 'creating' || phase === 'navigating' || skillLaunch.busy;
  const canSubmit = !composerBusy && !handoff && !skillLaunch.pending && (requestedSkillId ? skillReady && !materials.pendingRecords.length : !requestedSkillId && !materials.pendingRecords.length && !materials.extraFiles.length && phase === "idle"
    && !runtimeUnavailable
    && !hasUploadingFiles
    && !hasParsingFiles
    && Boolean(input.trim() || readyFiles.length > 0 || referencedFiles.length > 0));

  useEffect(() => {
    const pending = attachedFiles.filter(
      (file) => file.fileId && !file.parseReady && !file.error,
    );
    if (pending.length === 0) return;

    const timer = window.setInterval(() => {
      for (const file of pending) {
        if (!file.fileId) continue;
        void getChatFileParseStatus(file.fileId)
          .then((status) => {
            const isTerminal =
              status.is_ready ||
              status.parse_status === "failed" ||
              status.parse_status === "fast_text_unavailable";
            setAttachedFiles((current) => current.map((item) => (
              item.fileId === file.fileId
                ? {
                    ...item,
                    parseProgress: status.progress,
                    parseReady: isTerminal,
                    sourceKind: status.source_kind ?? item.sourceKind,
                    parseQuality: status.parse_quality ?? item.parseQuality,
                    readinessReason: status.readiness_reason ?? item.readinessReason,
                  }
                : item
            )));
          })
          .catch(() => {
            // Keep polling; transient parse-status failures should not discard the upload.
          });
      }
    }, 2000);
    return () => window.clearInterval(timer);
  }, [attachedFiles]);

  const enterCreatedTask = useCallback((nextHandoff?: FirstTurnHandoff | null) => {
    const current = nextHandoff || handoffRef.current;
    if (!current) return;
    setHandoffError(null);
    setPhase("handoff_ready");
    try {
      writePendingFirstTurn(window.sessionStorage, current.sessionId, current.pending);
      setPhase("navigating");
      router.push(`/chat/${current.sessionId}`);
    } catch {
      setPhase("handoff_ready");
      setHandoffError("请重试进入已创建对话。");
    }
  }, [router]);

  const submit = useCallback(async (event?: FormEvent) => {
    event?.preventDefault();
    if (skillLaunch.busy || submissionLockRef.current || handoffRef.current || (!canSubmit && !skillLaunch.pending)) return;
    setCreationError(null);

    if (requestedSkillId || skillLaunch.pending) {
      try {
        await skillLaunch.submit(async () => {
          if (!materials.config || !skillReady) throw Error('请先补齐并核对所需材料');
          return prepareSkillLaunch(materials.config, materials.draft);
        }, input, { title: materials.config?.skill_name || composerSkill?.name || '能力任务', modelName: canChooseModel ? selectedModelId : undefined });
      } catch (reason) {
        if (reason instanceof MaterialPreparationError) materials.setDraft(d => ({ ...(reason.materialDraft || d), refreshResults: reason.refreshResults }));
        toast.error(reason instanceof Error ? reason.message : '启动未确认，请重试原请求');
      }
      return;
    }
    const answerMode = newTaskFirstTurnAnswerMode({
      question: input,
      fastEnabled: false,
      requestedSkillId,
    });
    if (hasMissingReference) {
      toast.error("所选资料当前不可用，请移除或重新上传。");
      return;
    }

    const selectedDocumentIds = stableUniqueScopeIds(
      referencedFiles.map((file) => file.doc_id || "").filter(Boolean),
    );
    const pending: PendingFirstTurn = {
      contractVersion: PENDING_FIRST_TURN_CONTRACT_VERSION,
      composerSkillMode: "prepare",
      ...(pendingRecord ? { composerIntent: "material_task" as const, materialRecord: pendingRecord } : {}),
      submissionId: newSubmissionId(),
      content: input,
      answerMode,
      ...(sourceQaEnabled ? { sourceQaMode: composerSourceQaMode(sourceQaMode, Boolean(requestedSkillId || readyFiles.length || pendingRecord)) } : {}),
      selectedDocumentIds,
      selectedCollectionIds: [],
      requestedSkillId,
      requestedSkillVersionId,
      files: readyFiles.map((file) => ({
        fileId: file.fileId!,
        displayName: file.file.name,
      })),
      referencedFiles: referencedFiles.map((file) => ({
        fileId: file.file_id,
        displayName: file.original_name,
        ...(file.doc_id ? { documentId: file.doc_id } : {}),
      })),
    };
    const title = deriveFirstTurnTitle(
      pending.content,
      pending.files,
      pending.referencedFiles,
    );
    if (!title) return;

    setPhase("creating");
    setHandoffError(null);
    try {
      const next = await beginFirstTurnHandoff({
        lock: submissionLockRef,
        existingHandoff: handoffRef.current,
        pending,
        title,
        modelName: canChooseModel ? selectedModelId : undefined,
        createSession: createChatSession,
      });
      if (!next) return;
      handoffRef.current = next;
      setHandoff(next);
      setPhase("handoff_ready");
      enterCreatedTask(next);
    } catch (error) {
      setPhase("idle");
      setCreationError(error instanceof Error ? error.message : "创建对话失败");
    }
  }, [
    canSubmit,
    enterCreatedTask,
    hasMissingReference,
    input,
    readyFiles,
    referencedFiles,
    requestedSkillId,
    requestedSkillVersionId,
    canChooseModel, selectedModelId, sourceQaEnabled, sourceQaMode, skillLaunch, skillReady, materials, composerSkill, pendingRecord,
  ]);

  const handleFileSelect = useCallback(async (event: ChangeEvent<HTMLInputElement>) => {
    if (phase !== "idle") return;
    const files = Array.from(event.target.files || []);
    if (files.length === 0) return;
    if (requestedSkillId) { materials.addLocalFiles(files); event.target.value = ''; return; }

    const batchId = nextBatchId();
    setAttachedFiles((current) => [
      ...current,
      ...files.map((file) => ({ file, batchId, uploading: true })),
    ]);
    try {
      const results = await uploadChatFiles(files);
      setAttachedFiles((current) => current.map((item) => {
        if (item.batchId !== batchId) return item;
        const index = files.indexOf(item.file);
        const result = index >= 0 ? results[index] : undefined;
        return result?.file_id
          ? {
              ...item,
              fileId: result.file_id,
              uploading: false,
              parseReady: result.is_ready ?? false,
              parseProgress: result.progress,
              sourceKind: result.source_kind ?? undefined,
              parseQuality: result.parse_quality ?? undefined,
              readinessReason: result.readiness_reason ?? undefined,
            }
          : { ...item, uploading: false, error: result?.error || "上传失败" };
      }));
    } catch {
      setAttachedFiles((current) => current.map((item) => (
        item.batchId === batchId
          ? { ...item, uploading: false, error: "上传失败" }
          : item
      )));
    } finally {
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }, [phase, requestedSkillId, materials.addLocalFiles]);

  const addReferences = useCallback((files: LibraryFile[]) => {
    if (phase !== "idle") return;
    setReferencePickerOpen(false);
    setReferencedFiles((current) => {
      const seen = new Set(current.map((file) => file.file_id));
      return [
        ...current,
        ...files.filter((file) => !seen.has(file.file_id)).map((file) => ({
          file_id: file.file_id,
          doc_id: file.doc_id,
          original_name: file.original_name,
          is_searchable: file.is_searchable,
          visibility_scope: file.visibility_scope,
          storage_status: file.storage_status,
        })),
      ];
    });
  }, [phase]);

  const referencedFileIds = useMemo(
    () => new Set(referencedFiles.map((file) => file.file_id)),
    [referencedFiles],
  );

  const handleKeyDown = useCallback((event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (isChatSubmitKey(event) && canSubmit) {
      event.preventDefault();
      void submit(event as unknown as FormEvent);
    }
  }, [canSubmit, submit]);

  return (
    <TooltipProvider delayDuration={300}>
      <div className="flex h-full min-h-0 flex-col bg-background">
        <div className="flex min-h-0 flex-1 flex-col overflow-auto px-1 py-8">
          <div className="my-auto w-full shrink-0">
          <div className="mx-auto w-full max-w-[760px] text-center">
            <h1 className="text-2xl font-semibold tracking-tight text-foreground">今天要做什么？</h1>
            <p className="mx-auto mb-5 mt-2 px-4 text-sm leading-7 text-muted-foreground">例如：比较两份指南的建议；检查一份病历；整理上传文件的要点</p>
            {runtimeUnavailable ? (
              <div className="mx-auto mt-4 max-w-md rounded-md border border-warning-border bg-warning-bg px-4 py-3 text-sm text-warning-fg">
                {runtimeUnavailable}。请稍后重试。
              </div>
            ) : null}
          </div>
        {patientPicker && phase === 'idle' ? <PatientRecordPicker open mode="select_material" onSelect={record => {
          setPendingRecord(record); setInput(current => current || '请推荐能处理所选病历的能力');
        }} onClose={() => setPatientPicker(false)} /> : null}
        <ChatInputArea
          onOpenPatientRecordPicker={user?.access_profile !== "chat_first" ? () => setPatientPicker(true) : undefined}
          input={input}
          onInputChange={(event) => {
            if (!composerBusy) setInput(event.target.value);
          }}
          onSubmit={(event) => void submit(event)}
          onKeyDown={handleKeyDown}
          onStop={() => undefined}
          status="ready"
          disabled={composerBusy}
          recoveryNotice={<>
            {creationError || handoffError || skillLaunch.error ? <div role="alert" data-testid="new-task-recovery" className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-md border border-danger-border bg-danger-bg p-3 text-left text-sm text-danger-fg">
              <p>{creationError ? `创建对话失败：${creationError}。草稿和材料已保留，可修改后重试。`
                : handoffError ? `对话已创建，但进入失败。${handoffError}草稿和材料已保留。`
                : `任务启动或进入未完成：${skillLaunch.error}。草稿和材料已保留。`}
                {handoff || skillLaunch.pending ? '将重试已保留的原请求。' : ''}</p>
              <Button type="button" variant="outline" size="sm" disabled={composerBusy} onClick={() => handoff ? enterCreatedTask(handoff) : void submit()}>{handoff ? '进入已创建对话' : skillLaunch.pending ? '重试原任务' : '重试新对话'}</Button>
            </div> : null}
            {composerBusy ? <div role="status" className="mt-2 flex items-center gap-2 px-1 text-sm text-muted-foreground"><Loader2 className="size-4 animate-spin" aria-hidden="true" />{phase === 'creating' ? '正在创建对话…' : phase === 'navigating' ? '对话已创建，正在进入…' : '正在启动任务…'}</div> : null}
            {phase === 'navigating' && handoff ? <Button type="button" variant="ghost" size="sm" className="mt-2" onClick={() => enterCreatedTask(handoff)}>仍未跳转？进入已创建对话</Button> : null}
            {skillLaunch.pending && !skillLaunch.error && !skillLaunch.busy ? <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-muted-foreground"><p>有一个启动结果未确认的任务。草稿已保留，请重试原请求确认结果。</p><Button type="button" variant="outline" size="sm" onClick={() => void submit()}>重试原任务</Button></div> : null}
          </>}
          verificationControl={sourceQaEnabled ? <ComposerVerificationControl mode={sourceQaMode} onChange={setSourceQaMode} disabled={phase !== 'idle'} taskReason={requestedSkillId ? 'skill' : attachedFiles.length || pendingRecord || materials.pendingRecords.length || materials.extraFiles.length ? 'material' : undefined} /> : null}
          materialChecklist={composerSkill ? <SkillMaterialChecklist key={requestedSkillId} skill={composerSkill} {...materials} onChange={materials.setDraft} onRetry={materials.retry} onCancel={() => setRequestedSkillId(undefined)} disabled={phase !== 'idle' || skillLaunch.busy || Boolean(skillLaunch.pending)} text={input} onRemovePending={() => materials.setPendingRecords([])} /> : null}
          scopeTags={!requestedSkillId ? <><PendingComposerMaterials records={materials.pendingRecords} files={materials.extraFiles} disabled={phase !== 'idle'} onClearRecords={() => materials.setPendingRecords([])} onRemoveFile={file => materials.setDraft(d => ({ ...d, files: d.files.filter(f => f !== file) }))} />{pendingRecord ? <PatientRecordDraftTag record={pendingRecord} disabled={phase !== 'idle'} onRemove={() => setPendingRecord(null)} skillId={requestedSkillId} /> : null}</> : null}
          selectedSkill={requestedSkillId ? { ...menuComposerSkill(requestedSkillId, skills), versionId: requestedSkillVersionId, source: requestedSkillVersionId ? 'publish_handoff' : 'menu' } : null}
          onClearSkill={() => setRequestedSkillId(undefined)}
          allowDocumentPicker
          onOpenDocumentPicker={() => void openDocumentPicker()}
          skills={skills}
          skillsLoading={skillsLoading}
          skillsError={skillsError}
          onRetrySkills={() => setSkillsReload((value) => value + 1)}
          onSkillSelect={(skillId) => {
            if (phase !== "idle") return;
            setRequestedSkillId(skillId);
          }}
          attachedFiles={attachedFiles}
          onFileSelect={handleFileSelect}
          onRemoveFile={(index) => {
            if (phase === "idle") {
              setAttachedFiles((current) => current.filter((_, itemIndex) => itemIndex !== index));
            }
          }}
          fileInputRef={fileInputRef}
          referencedFiles={referencedFiles}
          onOpenReferencePicker={() => {
            if (phase === "idle") setReferencePickerOpen(true);
          }}
          onRemoveReference={(fileId) => {
            if (phase === "idle") {
              setReferencedFiles((current) => current.filter((file) => file.file_id !== fileId));
            }
          }}
          canSubmit={canSubmit}
          hasUploadingFiles={hasUploadingFiles || hasParsingFiles}
          inputPlaceholder="例如：比较两份指南的建议，列出差异与出处"
        />

        {models.length ? <AdminTechnicalDetails className="mx-auto w-full max-w-[760px] px-6">
          {() => <label className="flex items-center gap-2">对话模型
            <select aria-label="对话模型" className="rounded border bg-surface px-2 py-1" value={selectedModelId} disabled={phase !== 'idle' || models.length === 1} onChange={event => setSelectedModelId(event.target.value)}>
              {models.map(model => <option key={model.id} value={model.id}>{model.name}</option>)}
            </select>
          </label>}
        </AdminTechnicalDetails> : null}
        <div className="mx-auto mt-5 flex flex-wrap justify-center gap-2 px-4">
          <Button type="button" variant="ghost" disabled={phase !== 'idle'} onClick={() => { setReferencePickerOpen(true); setInput(current => current || '比较所选资料的建议，并列出出处'); }}><BookOpen className="mr-2 size-4" />问资料</Button>
          {user?.access_profile !== 'chat_first' && <Button type="button" variant="ghost" disabled={phase !== 'idle'} onClick={() => setPatientPicker(true)}><Files className="mr-2 size-4" />处理一份病历</Button>}
          <Button type="button" variant="ghost" disabled={phase !== 'idle'} onClick={() => fileInputRef.current?.click()}><Paperclip className="mr-2 size-4" />处理上传的文件</Button>
        </div>
        {documentsError && <p role="alert" className="text-center text-xs text-danger-fg">{documentsError}</p>}
          </div>
        </div>
        <DocumentSetPickerDialog open={documentPickerOpen} documents={documents} onOpenChange={setDocumentPickerOpen} controlledEvidence={process.env.NEXT_PUBLIC_DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED === 'true'} onCreate={async ids => {
          if (phase !== 'idle' || submissionLockRef.current) return;
          submissionLockRef.current = true; setPhase('creating');
          try {
            const next = await createDocumentSetChatSession(ids, {controlledExcerptExperiment: process.env.NEXT_PUBLIC_DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED === 'true'});
            setPhase('navigating'); router.push(`/chat/${next.session_id}`);
          } catch (error) { submissionLockRef.current = false; setPhase('idle'); throw error; }
        }} />
        <ReferencedFilePicker
          open={referencePickerOpen && phase === 'idle'}
          onClose={() => setReferencePickerOpen(false)}
          onConfirm={addReferences}
          alreadyReferencedIds={referencedFileIds}
        />
      </div>
    </TooltipProvider>
  );
}
