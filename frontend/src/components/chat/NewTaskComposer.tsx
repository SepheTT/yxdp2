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
import { ClipboardList, Loader2 } from "lucide-react";
import { toast } from "sonner";

import { PatientRecordPicker } from "./PatientRecordPicker";
import { useAuth } from "@/lib/auth-context";
import { SourceQaModeControl } from "@/components/chat/SourceQaModeControl";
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
  const [patientPicker, setPatientPicker] = useState(false);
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
  const [input, setInput] = useState("");
  useEffect(() => {
    try {
      const draft = consumeEvidenceSearchDraft(window.sessionStorage, searchParams.get("evidence_draft"));
      if (draft) setInput((current) => current || draft);
    } catch {
      // A blocked browser store must not initiate a request or erase user text.
    }
  }, [searchParams]);
  const [sourceQaEnabled, setSourceQaEnabled] = useState(false);
  const [sourceQaMode, setSourceQaMode] = useState<"source_qa" | "enhanced">("enhanced");
  const [labelLibraryAvailable, setLabelLibraryAvailable] = useState(false);
  const [includeLabelLibrary, setIncludeLabelLibrary] = useState<boolean | undefined>();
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
    listSkills({ active_published: true })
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
  const includeLibrary = includeLabelLibrary ?? !(referencedFiles.length || attachedFiles.length);

  useEffect(() => {
    let cancelled = false;
    void Promise.all([
      listChatModels()
        .then((catalog) => ({ catalog, error: null as string | null }))
        .catch((error) => ({ catalog: null, error: chatRuntimeErrorMessage(error) })),
    ]).then(([modelResult]) => {
      if (cancelled) return;
      setRuntimeUnavailable(modelResult.error);
      setSourceQaEnabled(Boolean(modelResult.catalog?.source_qa_enabled));
      setSourceQaMode(modelResult.catalog?.source_qa_default_enabled ? "source_qa" : "enhanced");
      setLabelLibraryAvailable(Boolean(modelResult.catalog?.label_library_qa_available));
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
  const canSubmit = phase === "idle"
    && !runtimeUnavailable
    && !hasUploadingFiles
    && !hasParsingFiles
    && Boolean(input.trim() || readyFiles.length > 0 || referencedFiles.length > 0);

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
      setHandoffError("无法保存任务交接信息，请重试进入。");
    }
  }, [router]);

  const submit = useCallback(async (event?: FormEvent) => {
    event?.preventDefault();
    if (!canSubmit || submissionLockRef.current || handoffRef.current) return;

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
      submissionId: newSubmissionId(),
      content: input,
      answerMode,
      ...(sourceQaEnabled ? {sourceQaMode: requestedSkillId || readyFiles.length ? "enhanced" as const : sourceQaMode} : {}),
      ...(sourceQaEnabled && sourceQaMode === "source_qa" && !requestedSkillId && !readyFiles.length
        ? {includeLabelLibrary: includeLibrary} : {}),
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
        modelName: selectedModelId,
        createSession: createChatSession,
      });
      if (!next) return;
      handoffRef.current = next;
      setHandoff(next);
      setPhase("handoff_ready");
      enterCreatedTask(next);
    } catch (error) {
      setPhase("idle");
      toast.error(error instanceof Error ? error.message : "创建任务失败");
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
    selectedModelId, sourceQaEnabled, sourceQaMode, includeLibrary,
  ]);

  const handleFileSelect = useCallback(async (event: ChangeEvent<HTMLInputElement>) => {
    if (phase !== "idle") return;
    const files = Array.from(event.target.files || []);
    if (files.length === 0) return;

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
  }, [phase]);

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
        <div className="flex min-h-0 flex-1 items-center justify-center overflow-auto px-5 py-10">
          <div className="w-full max-w-2xl text-center">
            <div className="mx-auto flex size-14 items-center justify-center rounded-2xl border border-faint bg-surface-subtle text-primary shadow-sm">
              <ClipboardList className="size-7" aria-hidden="true" />
            </div>
            <h1 className="mt-5 text-2xl font-semibold tracking-tight text-foreground">
              开始一个新任务
            </h1>
            <p className="mx-auto mt-2 max-w-xl text-sm leading-7 text-muted-foreground">
              输入你要完成的事情，或先添加文件和参考资料。发送后任务才会出现在左侧列表。
            </p>
            {runtimeUnavailable ? (
              <div className="mx-auto mt-4 max-w-md rounded-xl border border-warning-border bg-warning-bg px-4 py-3 text-sm text-warning-fg">
                {runtimeUnavailable}。当前不会创建旧运行模式的会话。
              </div>
            ) : null}
            {phase !== "idle" ? (
              <div className="mx-auto mt-5 flex max-w-md items-center justify-center gap-2 rounded-xl border border-faint bg-surface px-4 py-3 text-sm text-muted-foreground">
                {phase === "creating" || phase === "navigating" ? (
                  <Loader2 className="size-4 animate-spin text-primary" aria-hidden="true" />
                ) : null}
                <span>
                  {phase === "creating" ? "正在创建任务…" : "任务已创建，正在进入…"}
                </span>
              </div>
            ) : null}
            {handoffError && handoff ? (
              <div className="mx-auto mt-3 flex max-w-md flex-wrap items-center justify-between gap-3 rounded-xl border border-danger-border bg-danger-bg px-4 py-3 text-left text-sm text-danger-fg">
                <span>{handoffError}</span>
                <Button variant="outline" size="sm" onClick={() => enterCreatedTask(handoff)}>
                  进入已创建任务
                </Button>
              </div>
            ) : null}
            {phase === "navigating" && handoff ? (
              <Button
                variant="ghost"
                size="sm"
                className="mt-3"
                onClick={() => enterCreatedTask(handoff)}
              >
                仍未跳转？进入已创建任务
              </Button>
            ) : null}
          </div>
        </div>

        {sourceQaEnabled && <SourceQaModeControl mode={sourceQaMode} onChange={setSourceQaMode} disabled={phase !== "idle"}
          libraryAvailable={labelLibraryAvailable} includeLibrary={includeLibrary} onLibraryChange={setIncludeLabelLibrary}
          taskReason={requestedSkillId || attachedFiles.length ? "已选择专用能力或附加文件，需要任务处理" : undefined} />}
        {patientPicker ? <PatientRecordPicker open onClose={() => setPatientPicker(false)} /> : null}
        <ChatInputArea
          onOpenPatientRecordPicker={user?.access_profile !== "chat_first" && !attachedFiles.length && !referencedFiles.length && !requestedSkillId ? () => setPatientPicker(true) : undefined}
          input={input}
          onInputChange={(event) => {
            if (phase === "idle") setInput(event.target.value);
          }}
          onSubmit={(event) => void submit(event)}
          onKeyDown={handleKeyDown}
          onStop={() => undefined}
          status="ready"
          models={models}
          currentModel={selectedModelId}
          onModelChange={async (modelId) => {
            if (phase === "idle") setSelectedModelId(modelId);
          }}
          skills={skills}
          skillsLoading={skillsLoading}
          skillsError={skillsError}
          onRetrySkills={() => setSkillsReload((value) => value + 1)}
          currentUserId={user?.user_id}
          onSkillSelect={(prompt, skillId) => {
            if (phase !== "idle") return;
            setInput(prompt);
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
          onClearContext={() => {
            if (phase !== "idle") return;
            setInput("");
            setRequestedSkillId(undefined);
            setAttachedFiles([]);
            setReferencedFiles([]);
          }}
          messagesLength={0}
          canSubmit={canSubmit}
          hasUploadingFiles={hasUploadingFiles || hasParsingFiles}
          inputPlaceholder="输入任务需求"
        />

        <ReferencedFilePicker
          open={referencePickerOpen}
          onClose={() => setReferencePickerOpen(false)}
          onConfirm={addReferences}
          alreadyReferencedIds={referencedFileIds}
        />
      </div>
    </TooltipProvider>
  );
}
