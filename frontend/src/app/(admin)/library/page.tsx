"use client";

import Link from "next/link";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { FolderKanban, Loader2, Search, Upload as UploadIcon } from "lucide-react";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import FolderTree from "@/components/library/FolderTree";
import DuplicateFileManagerDialog from "@/components/library/DuplicateFileManagerDialog";
import FileTable from "@/components/library/FileTable";
import FileDetailPanel from "@/components/library/FileDetailPanel";
import LabelLibraryBrowser, { LabelLibraryTab, useLabelLibraryPackage } from "@/components/library/LabelLibraryBrowser";
import { StorageIntegrityManagerDialog } from "@/components/library/StorageIntegrityManagerDialog";
import UploadDialog from "@/components/library/UploadDialog";
import { LibraryDocumentOrganizationDialog } from "@/components/document-distillation/LibraryDocumentOrganizationDialog";
import { LibraryManagementMenu } from "./LibraryManagementMenu";
import type { LibraryDocumentProjection, LibraryFile, LibraryFileCategory } from "@/lib/api";
import {
  ApiRequestError,
  chatRuntimeErrorMessage,
  createChatSession,
  createControlledEvidenceChatSession,
  createLibraryDocumentChatSession,
  getFeatureFlags,
  getLibraryFile,
  getUserId,
  recoverDocumentKnowledgeFromLibraryFile,
  type DocumentTargetActivitySummary,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { toast } from "sonner";
import {
  buildDocumentWorkbenchDocumentUrl,
  resolveDocumentKnowledgeNavigation,
  type DocumentKnowledgeFileAction,
} from "@/lib/document-distillation-workbench";
import type { FileReferences } from "@/lib/api";
import { UNFILED_FOLDER_ID, getFileCategory } from "@/lib/library-file-navigation";
import "./library.css";

export default function LibraryPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const searchParamString = searchParams.toString();
  const { user } = useAuth();
  const canManage = user?.role === "admin" || user?.role === "member";
  const isAdmin = user?.role === "admin";
  const labelPackage = useLabelLibraryPackage(canManage);
  const [isLabelTab, setIsLabelTab] = useState(false);
  const [systemKbEnabled, setSystemKbEnabled] = useState(false);
  const [featureFlagsLoaded, setFeatureFlagsLoaded] = useState(false);
  const initialCategory = searchParams.get("category");
  const initialScope = searchParams.get("scope");
  const initialQuery = searchParams.get("q") ?? "";
  // 文档知识任务's empty state links here with `?document_knowledge=available`.
  // Without reading it the user would land on the full file list and see none
  // of the completed documents they were sent to find.
  const initialDocumentKnowledge = searchParams.get("document_knowledge");
  const [activeCategory, setActiveCategory] = useState<LibraryFileCategory>(
    initialCategory === "chat_attachments" || initialCategory === "ai_generated" || initialCategory === "system_knowledge_base"
      ? initialCategory
      : "my_files",
  );
  const [selectedFolderId, setSelectedFolderId] = useState<string | null>(searchParams.get("folder_id"));
  const [selectedScope, setSelectedScope] = useState<string | null>(
    initialScope === "system" ? "system" : "user",
  );
  const [selectedFolderOwner, setSelectedFolderOwner] = useState<string | undefined>(undefined);
  // Name of the selected directory node, reported by FolderTree.
  const [folderLabel, setFolderLabel] = useState("");
  const [selectedFile, setSelectedFileState] = useState<LibraryFile | null>(null);
  const selectedDetailRequest = useRef(0);
  const [selectedDocumentProjection, setSelectedDocumentProjection] = useState<LibraryDocumentProjection | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [duplicateManagerOpen, setDuplicateManagerOpen] = useState(false);
  const [storageManagerOpen, setStorageManagerOpen] = useState(false);
  const [directoryOpen, setDirectoryOpen] = useState(false);
  // First-time creation only: the compact 开始文档整理 form. Recovery of an
  // existing document never opens it.
  const [organizeFileId, setOrganizeFileId] = useState<string | null>(null);
  // 原文 recoveries in flight, and their failures, both keyed by file_id. A
  // single "is something recovering" flag would either block a second file's
  // recovery outright or show the wrong file as busy; a response that lands
  // after the user moved on may update neither the current file nor the route.
  const [recoveringFileIds, setRecoveringFileIds] = useState<string[]>([]);
  const [recoveryErrors, setRecoveryErrors] = useState<Record<string, string>>({});
  // Synchronous guard, also per file: a second click lands before React
  // re-renders the disabled action, and two POSTs for one intent is exactly what
  // the files-row lock exists to make expensive.
  const recoveryInFlight = useRef<Set<string>>(new Set());
  // The *current* selection, readable from an async continuation. The handler's
  // own closure holds the file the click started on, which is the other half of
  // the comparison.
  const selectedFileIdRef = useRef<string | null>(null);
  /**
   * The one way the selection changes.
   *
   * The ref is updated in the same synchronous call, not from an effect: an
   * effect-synced ref is a commit behind, and a response that lands in that gap
   * still believes the user is on the file they just left — which is how a
   * finished recovery drags the page away from the list the user went back to.
   * `setSelectedFileState` is used directly only where the *same* file's detail
   * is refreshed, which does not change the selected id.
   */
  const selectFile = useCallback((next: LibraryFile | null) => {
    selectedDetailRequest.current += 1;
    selectedFileIdRef.current = next?.file_id ?? null;
    setSelectedFileState(next);
    setSelectedDocumentProjection(null);
  }, []);
  // Unfinished-task counts, delivered by the *same* projection response the file
  // table already requested. A second workbench scan per page load was the price
  // of the old standalone activity request.
  const [taskActivity, setTaskActivity] = useState<DocumentTargetActivitySummary | null>(null);
  const [fileEntryNotice, setFileEntryNotice] = useState("");
  const [fileEntryFailed, setFileEntryFailed] = useState(false);
  const [fileEntryRetry, setFileEntryRetry] = useState(0);
  const fileEntryRequest = useRef(0);
  const [openingChat, setOpeningChat] = useState(false);
  const [openingKnowledgeQuery, setOpeningKnowledgeQuery] = useState(false);

  useEffect(() => {
    const params = new URLSearchParams(searchParamString);
    const nextCategory = params.get("category");
    setIsLabelTab(false);
    const nextScope = params.get("scope");
    setActiveCategory(
      nextCategory === "chat_attachments" || nextCategory === "ai_generated" || nextCategory === "system_knowledge_base"
        ? nextCategory
        : "my_files",
    );
    setSelectedScope(nextScope === "system" ? "system" : "user");
    setSelectedFolderId(params.get("folder_id"));
    setSelectedFolderOwner(undefined);
    selectFile(null);
    setFileEntryNotice("");
    setFileEntryFailed(false);
  }, [searchParamString]);

  // Resolve the exact readable search/return target via the detail ACL, even
  // when the personal list excludes its owner or a legacy shared KB source.
  useEffect(() => {
    const params = new URLSearchParams(searchParamString);
    const fileId = (params.get("file_id") || "").trim();
    if (!fileId) return;
    let cancelled = false;
    const request = ++fileEntryRequest.current;
    void getLibraryFile(fileId, { includeTextSupplementSummary: isAdmin })
      .then((detail) => {
        if (cancelled || request !== fileEntryRequest.current) return;
        setFileEntryNotice("");
        setFileEntryFailed(false);
        const category = getFileCategory(detail);
        setActiveCategory(category);
        setSelectedFolderId(null);
        setSelectedFolderOwner(undefined);
        setSelectedScope(
          category === "system_knowledge_base" ? "system" : category === "my_files" ? "user" : null,
        );
        selectFile(detail);
        if (detail.owner_user_id !== getUserId() && category !== "system_knowledge_base") {
          setFileEntryNotice(
            "已打开搜索命中的可读文件。该文件由他人上传，不在你的个人文件列表中。",
          );
        }
      })
      .catch(() => {
        if (!cancelled && request === fileEntryRequest.current) {
          setFileEntryFailed(true);
          setFileEntryNotice(
            "打开目标文件失败，文件可能已删除、权限已变化或网络异常。请重新搜索或重试。",
          );
        }
      });
    return () => {
      cancelled = true;
    };
  }, [searchParamString, fileEntryRetry, isAdmin]);

  useEffect(() => {
    let cancelled = false;
    void getFeatureFlags()
      .then((flags) => {
        if (!cancelled) {
          setSystemKbEnabled(Boolean(flags.system_kb_tab));
          setFeatureFlagsLoaded(true);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setSystemKbEnabled(false);
          setFeatureFlagsLoaded(true);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!featureFlagsLoaded || systemKbEnabled || activeCategory !== "system_knowledge_base") {
      return;
    }
    if (new URLSearchParams(searchParamString).get("file_id")) {
      setFileEntryFailed(false);
      setFileEntryNotice("系统知识库入口未启用，当前无法打开此分类的文件。请联系管理员。");
    }
    setActiveCategory("my_files");
    setSelectedScope("user");
    setSelectedFolderId(null);
    setSelectedFolderOwner(undefined);
    selectFile(null);
  }, [activeCategory, featureFlagsLoaded, systemKbEnabled]);

  // Breakpoint detection via proper effect + listener.
  //
  // 1100px, not 1280: the reference layout keeps all three panes at 1280, and
  // collapsing the detail there would drop half the page's meaning. Below 1100
  // the directory and the detail become sheets so nothing becomes unreachable.
  const [isCompact, setIsCompact] = useState(false);
  const [isNarrow, setIsNarrow] = useState(false);
  useEffect(() => {
    const narrowQuery = window.matchMedia("(max-width: 767px)");
    const compactQuery = window.matchMedia("(max-width: 1099px)");
    function sync() {
      setIsNarrow(narrowQuery.matches);
      setIsCompact(compactQuery.matches);
    }
    sync();
    narrowQuery.addEventListener("change", sync);
    compactQuery.addEventListener("change", sync);
    return () => {
      narrowQuery.removeEventListener("change", sync);
      compactQuery.removeEventListener("change", sync);
    };
  }, []);

  useEffect(() => {
    if (!isAdmin) setTaskActivity(null);
  }, [isAdmin]);

  function handleFolderSelect(folderId: string | null, scope: string | null, ownerUserId?: string) {
    fileEntryRequest.current += 1;
    setSelectedFolderId(folderId);
    setSelectedScope(scope);
    setSelectedFolderOwner(ownerUserId);
    selectFile(null);
  }

  const refreshSelectedFile = useCallback((next: LibraryFile) => {
    setSelectedFileState(current => {
      if (current?.file_id !== next.file_id) return current;
      if (current.active_parse_run_id !== next.active_parse_run_id
          || current.active_retrieval_projection_id !== next.active_retrieval_projection_id) {
        return { ...current, document_structure_summary: undefined, text_supplement_summary: undefined, ...next };
      }
      return { ...current, ...next };
    });
  }, []);

  function handleFileSelect(file: LibraryFile) {
    fileEntryRequest.current += 1;
    selectFile(file);
  }

  useEffect(() => {
    const fileId = selectedFile?.file_id;
    if (!fileId) return;
    const requestedParse = selectedFile?.active_parse_run_id;
    const requestedProjection = selectedFile?.active_retrieval_projection_id;
    const request = ++selectedDetailRequest.current;
    let cancelled = false;
    void getLibraryFile(fileId, { includeTextSupplementSummary: isAdmin })
      .then((detail) => {
        if (cancelled || selectedDetailRequest.current !== request) return;
        // Same file, fuller record: the selected id does not change.
        setSelectedFileState(current => current?.file_id === fileId
          && current.active_parse_run_id === requestedParse
          && current.active_retrieval_projection_id === requestedProjection ? detail : current);
      })
      .catch(() => {
        // Keep the lightweight row if detail hydration fails; download/preview
        // endpoints still perform backend-side checks.
      });
    return () => {
      cancelled = true;
    };
  }, [selectedFile?.file_id, selectedFile?.active_parse_run_id, selectedFile?.active_retrieval_projection_id, isAdmin]);

  function handleOpenDocumentKnowledge(
    action: DocumentKnowledgeFileAction,
    refs: FileReferences | null,
  ) {
    if (!selectedFile) return;
    const source = {
      entry: "library" as const,
      libraryFileId: selectedFile.file_id,
    };
    const nav = resolveDocumentKnowledgeNavigation(action, {
      status: refs?.document_knowledge_relationship_status ?? null,
      documentId: refs?.document_knowledge_document_id ?? null,
      runId: refs?.document_knowledge_run_id ?? null,
      runState: refs?.document_knowledge_run_state ?? null,
    });
    if (nav.kind === "inspect") {
      router.push(nav.href);
      return;
    }
    if (nav.kind === "open") {
      router.push(buildDocumentWorkbenchDocumentUrl(nav.documentId, source));
      return;
    }
    if (nav.kind === "retry_run") {
      // Owned by the file detail panel, which holds the pending window and the
      // references refresh. Reaching here means the panel already handled it.
      return;
    }
    if (nav.kind === "recover_file_source") {
      // The document already exists; asking for a title and an authority again
      // would describe creating a second one.
      void handleRecoverFileSource(selectedFile.file_id, selectedFile.original_name, nav.documentId);
      return;
    }
    // First-time creation is the only case that may ask the user for anything.
    setOrganizeFileId(selectedFile.file_id);
  }

  /**
   * 恢复文档知识处理 for a document whose run left nothing to retry: the
   * file-scoped idempotent intake, verified to have landed on the *original*
   * document before anything navigates.
   */
  async function handleRecoverFileSource(
    fileId: string,
    originalName: string,
    expectedDocumentId: string,
  ) {
    if (recoveryInFlight.current.has(fileId)) return;
    recoveryInFlight.current.add(fileId);
    setRecoveringFileIds((current) => (current.includes(fileId) ? current : [...current, fileId]));
    setRecoveryErrors((current) => {
      if (!(fileId in current)) return current;
      const next = { ...current };
      delete next[fileId];
      return next;
    });
    try {
      const result = await recoverDocumentKnowledgeFromLibraryFile(fileId, {
        original_name: originalName,
        expected_document_id: expectedDocumentId,
      });
      // The recovery may finish after the user opened another file or closed the
      // detail: it is allowed to finish, but it may not drag the current view
      // somewhere the user did not ask to go.
      if (selectedFileIdRef.current !== fileId) return;
      router.push(
        buildDocumentWorkbenchDocumentUrl(result.document_id, {
          entry: "library",
          libraryFileId: fileId,
        }),
      );
    } catch (error) {
      const status = error instanceof ApiRequestError ? error.status : 0;
      const detail = error instanceof Error && error.message ? error.message : "";
      const message =
        status === 409
          ? detail || "当前状态不能直接恢复，请刷新后在文档知识任务中核对。"
          : status === 503
            ? detail || "暂时无法提交原文恢复，请稍后再试。"
            : detail || "恢复文档知识处理失败。";
      // The failure belongs to the file it was submitted for, and stays on the
      // page rather than in a toast that disappears.
      setRecoveryErrors((current) => ({ ...current, [fileId]: message }));
    } finally {
      recoveryInFlight.current.delete(fileId);
      setRecoveringFileIds((current) => current.filter((id) => id !== fileId));
    }
  }

  /** 问答: the existing single-document chat session, opened in place. */
  const handleAskDocument = useCallback(
    async (fileId: string) => {
      setOpeningChat(true);
      try {
        const session = await createLibraryDocumentChatSession(fileId);
        router.push(`/chat/${session.session_id}`);
      } catch (error) {
        const status = error instanceof ApiRequestError ? error.status : 0;
        const message = status === 403
          ? "文档权限或状态已经变化，请重新从资料库打开。"
          : status === 404
            ? "文件已不存在或已移出当前资料库，请刷新后重试。"
            : status === 409
              ? "文档状态刚刚发生变化，请刷新后重试。"
              : "暂时无法打开原文问答，请稍后再试。";
        toast.error(message);
      } finally {
        setOpeningChat(false);
      }
    },
    [router],
  );

  const handleOpenKnowledgeQuery = useCallback(async () => {
    if (openingKnowledgeQuery) return;
    setOpeningKnowledgeQuery(true);
    try {
      const controlled =
        process.env.NEXT_PUBLIC_DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED === "true";
      const session = controlled
        ? await createControlledEvidenceChatSession({
            scopeKind: "knowledge_base",
            collectionIds: selectedFolderId && selectedFolderId !== UNFILED_FOLDER_ID ? [selectedFolderId] : [],
          })
        : await createChatSession({
            title: "知识库快速查证",
            session_type: "knowledge_query",
          });
      const selectedDocumentId = selectedFile?.is_searchable
        ? String(selectedFile.doc_id || "").trim()
        : "";
      const query = !controlled && selectedDocumentId
        ? `?document_id=${encodeURIComponent(selectedDocumentId)}`
        : "";
      router.push(`/chat/${session.session_id}${query}`);
    } catch (error) {
      toast.error(chatRuntimeErrorMessage(error, "暂时无法创建知识库快速查证"));
    } finally {
      setOpeningKnowledgeQuery(false);
    }
  }, [openingKnowledgeQuery, router, selectedFile, selectedFolderId]);

  /**
   * 按目标整理: the same single-document workbench deep link, plus a one-shot
   * `intent=new-target`. The workbench opens its existing TargetedDerivationDialog
   * and clears the intent — there is exactly one target-creation component.
   */
  const handleOrganizeByTarget = useCallback(
    (documentId: string) => {
      if (!selectedFile) return;
      router.push(
        buildDocumentWorkbenchDocumentUrl(
          documentId,
          { entry: "library", libraryFileId: selectedFile.file_id },
          { intent: "new-target" },
        ),
      );
    },
    [router, selectedFile],
  );

  function handleFileChanged() {
    setRefreshKey((k) => k + 1);
    selectFile(null);
  }

  /**
   * The selected file changed but still exists (renamed, moved, archived,
   * identity or version edited, reprocessed): refresh the list and re-read this
   * file's detail, keeping it selected. Only a delete closes the detail.
   */
  const handleSelectedFileUpdated = useCallback(() => {
    const request = ++selectedDetailRequest.current;
    setRefreshKey((k) => k + 1);
    const fileId = selectedFileIdRef.current;
    if (!fileId) return;
    void getLibraryFile(fileId, { includeTextSupplementSummary: isAdmin })
      .then((detail) => {
        if (selectedFileIdRef.current !== fileId || selectedDetailRequest.current !== request) return;
        setSelectedFileState((current) => (current?.file_id === fileId ? detail : current));
      })
      .catch(() => {
        // Keep the current record; the list refresh still shows the change.
      });
  }, [isAdmin]);

  // Upload is enabled when a scope or folder is selected,
  // but not for foreign personal folders (user scope where owner != current user)
  const currentUserId = getUserId();
  const isMyFilesTab = activeCategory === "my_files";
  const isSystemKbTab = activeCategory === "system_knowledge_base";
  const isForeignUserFolder = !!selectedFolderId
    && selectedScope === "user"
    && selectedFolderOwner !== undefined
    && selectedFolderOwner !== currentUserId;
  const canUpload = isSystemKbTab
    ? isAdmin
    : canManage && isMyFilesTab && (selectedScope === "user" || !!selectedFolderId) && !isForeignUserFolder;
  const uploadScope: "system" | "user" = isSystemKbTab ? "system" : "user";
  // 未归类 is a list filter, not a folder: uploading there means "no folder".
  const uploadFolderId = selectedFolderId === UNFILED_FOLDER_ID ? null : selectedFolderId;
  const uploadLabel = isSystemKbTab ? "上传到系统知识库" : "上传文件";
  // Only said when it changes what the user can do here.
  const scopeHint = canUpload || !(isMyFilesTab || isSystemKbTab)
    ? ""
    : isSystemKbTab
      ? "系统知识库对所有用户只读开放。"
      : isForeignUserFolder
        ? "这是他人的个人目录，只能浏览，不能上传。"
        : canManage
          ? "先在左侧选择目录，再开始上传。"
          : "当前账号为只读模式，可浏览但不能上传或修改。";
  const locationTitle = isMyFilesTab || isSystemKbTab
    ? !selectedFolderId
      ? isSystemKbTab ? "全部系统资料" : "全部文件"
      : selectedFolderId === UNFILED_FOLDER_ID ? "未归类" : folderLabel || "目录"
    : activeCategory === "chat_attachments"
      ? "对话附件"
      : "AI 生成";

  const detailPanel = selectedFile ? (
    <FileDetailPanel
      file={selectedFile}
      category={activeCategory}
      onClose={() => selectFile(null)}
      onFileChanged={handleFileChanged}
      onFileUpdated={handleSelectedFileUpdated}
      onOpenDocumentKnowledge={handleOpenDocumentKnowledge}
      documentKnowledgeRecoveryBusy={recoveringFileIds.includes(selectedFile.file_id)}
      documentKnowledgeRecoveryError={recoveryErrors[selectedFile.file_id] ?? null}
      onAskDocument={handleAskDocument}
      onOrganizeByTarget={handleOrganizeByTarget}
      askDocumentBusy={openingChat}
      documentKnowledgeProjection={selectedDocumentProjection}
    />
  ) : (
    <div className="file-detail-empty">
      <span>选择一个文件查看详情</span>
    </div>
  );

  return (
    <>
      <Header breadcrumbs={[{ label: "资料库" }]} />
      <Main fixed className="max-w-none gap-4 px-5 py-4 xl:px-6 [&>*+*]:mt-4">
        <section className="library-topbar" data-testid="library-topbar">
          <div className="library-topbar-lead">
            <h1 className="library-topbar-title">资料库</h1>
            <Tabs
              value={isLabelTab ? "label_library" : activeCategory}
              onValueChange={(value) => {
                setIsLabelTab(value === "label_library");
                if (value === "label_library") { selectFile(null); return; }
                fileEntryRequest.current += 1;
                setFileEntryNotice(""); setFileEntryFailed(false);
                setSelectedFolderId(null);
                setSelectedFolderOwner(undefined);
                setActiveCategory(value as LibraryFileCategory);
                selectFile(null);
                if (value === "my_files") {
                  setSelectedScope("user");
                } else if (value === "system_knowledge_base") {
                  setSelectedScope("system");
                } else {
                  setSelectedScope(null);
                }
              }}
            >
              <TabsList className="h-9">
                <TabsTrigger value="my_files">我的文件</TabsTrigger>
                <TabsTrigger value="chat_attachments">对话附件</TabsTrigger>
                <TabsTrigger value="ai_generated">AI 生成</TabsTrigger>
                {systemKbEnabled ? (
                  <TabsTrigger value="system_knowledge_base">系统知识库</TabsTrigger>
                ) : null}
                <LabelLibraryTab info={labelPackage} />
              </TabsList>
            </Tabs>
          </div>
          {!isLabelTab ? <div className="library-topbar-actions">
            <Button
              variant="outline"
              className="h-9 px-4"
              disabled={openingKnowledgeQuery}
              onClick={() => void handleOpenKnowledgeQuery()}
              data-testid="library-knowledge-query-action"
              title="快速查询当前知识库，并显示可核验来源。"
            >
              {openingKnowledgeQuery ? (
                <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <Search className="mr-2 h-4 w-4" aria-hidden="true" />
              )}
              {process.env.NEXT_PUBLIC_MEDICAL_KB_DOCTOR_TEST_ENABLED === "true"
                ? "医学资料问答"
                : "知识库快速查证"}
            </Button>
            {canManage ? <Button asChild variant="outline" size="sm">
              <Link href="/kb-submissions">资料提交与审批</Link>
            </Button> : null}
            {canManage && isMyFilesTab ? <Button variant="ghost" size="sm" onClick={() => setDuplicateManagerOpen(true)}>
              整理相同文件
            </Button> : null}
            <LibraryManagementMenu
              role={user?.role}
              accessProfile={user?.access_profile}
              isClinicalReviewer={user?.is_clinical_reviewer}
              taskActivity={taskActivity}
              onOpenStorageIntegrity={() => setStorageManagerOpen(true)}
              onOpenDocumentTasks={(tab) => router.push(`/document-distillation?tab=${tab}`)}
            />
            {canManage ? (
              <Button
                className="h-9 px-4"
                disabled={!canUpload}
                onClick={() => setUploadOpen(true)}
                data-testid="library-upload-action"
                aria-describedby={isSystemKbTab && !isAdmin ? "system-upload-permission" : undefined}
                title={canUpload ? uploadLabel : undefined}
              >
                <UploadIcon className="mr-2 h-4 w-4" />
                {uploadLabel}
              </Button>
            ) : null}
            {canManage && isSystemKbTab && !isAdmin ? <p id="system-upload-permission" className="text-xs text-muted-foreground">
              仅管理员可以上传系统资料
            </p> : null}
          </div> : null}
        </section>

        {fileEntryNotice ? <p role="status" className="text-sm text-muted-foreground">{fileEntryNotice}{fileEntryFailed ? <Button variant="link" size="sm" onClick={() => setFileEntryRetry((value) => value + 1)}>重试打开文件</Button> : null}</p> : null}

        {isLabelTab && labelPackage?.available ? <LabelLibraryBrowser info={labelPackage} /> : <div className={`library-page ${isMyFilesTab || isSystemKbTab ? "" : "library-page--flat"}`.trim()}>
          {(isMyFilesTab || isSystemKbTab) && !isCompact ? (
            <aside className="library-sidebar">
              <FolderTree onLifecycleChange={() => setRefreshKey(k => k + 1)}
                selectedFolderId={selectedFolderId}
                selectedScope={selectedScope}
                onSelect={handleFolderSelect}
                onSelectedLabelChange={setFolderLabel}
                refreshKey={refreshKey}
                mode={isSystemKbTab ? "system_kb" : "user_only"}
              />
            </aside>
          ) : null}

          <main className="library-main">
            {scopeHint || isCompact ? <div className="library-pane-header library-main-header">
              <p className="library-pane-description mt-0" data-testid="library-scope-hint">{scopeHint}</p>
              {isCompact ? (
                <div className="flex items-center gap-2">
                  {isMyFilesTab || isSystemKbTab ? (
                    <Button variant="outline" size="sm" onClick={() => setDirectoryOpen(true)}>
                      <FolderKanban className="mr-2 size-4" />
                      目录
                    </Button>
                  ) : null}
                  {canManage ? (
                    <Button
                      size="sm"
                      disabled={!canUpload}
                      onClick={() => setUploadOpen(true)}
                      title={canUpload ? uploadLabel : "请先选择目录"}
                    >
                      <UploadIcon className="mr-2 h-4 w-4" />
                      上传
                    </Button>
                  ) : null}
                </div>
              ) : null}
            </div> : null}
            <FileTable
              currentUserId={canManage ? user?.user_id : undefined}
              isAdmin={isAdmin}
              category={activeCategory}
              folderId={selectedFolderId}
              scope={isMyFilesTab || isSystemKbTab ? selectedScope : null}
              selectedFileId={selectedFile?.file_id ?? null}
              onSelectFile={handleFileSelect}
              onRefreshSelectedFile={refreshSelectedFile}
              onFilesChanged={handleFileChanged}
              initialSearchText={initialQuery}
              initialDocumentKnowledge={
                initialDocumentKnowledge === "available" || initialDocumentKnowledge === "none"
                  ? initialDocumentKnowledge
                  : undefined
              }
              refreshKey={refreshKey}
              locationTitle={locationTitle}
              enableDocumentKnowledgeProjection={!!isAdmin}
              onDocumentTaskActivity={setTaskActivity}
              onSelectedDocumentProjection={(projection) => setSelectedDocumentProjection(projection)}
            />
          </main>

          {isCompact ? (
            <Sheet open={!!selectedFile} onOpenChange={(open) => { if (!open) selectFile(null); }}>
              <SheetContent side="right">
                <SheetHeader>
                  <SheetTitle>{selectedFile?.original_name}</SheetTitle>
                </SheetHeader>
                {selectedFile ? detailPanel : null}
              </SheetContent>
            </Sheet>
          ) : (
            <aside className="library-detail">
              <div className="library-pane-header">
                <div>
                  <div className="library-pane-title">文件详情</div>
                  <p className="library-pane-description">
                    {selectedFile ? "查看元数据、检索状态和后续操作。" : "从中间列表选中文件后，这里会展示详细信息。"}
                  </p>
                </div>
              </div>
              {detailPanel}
            </aside>
          )}
        </div>}

        {!isLabelTab && isCompact && (isMyFilesTab || isSystemKbTab) ? (
          <Sheet open={directoryOpen} onOpenChange={setDirectoryOpen}>
            <SheetContent side="left">
              <SheetHeader><SheetTitle>目录</SheetTitle></SheetHeader>
              <div className="min-h-0 flex-1 overflow-auto">
                <FolderTree onLifecycleChange={() => setRefreshKey(k => k + 1)}
                  selectedFolderId={selectedFolderId}
                  selectedScope={selectedScope}
                  onSelect={(folderId, scope, ownerUserId) => {
                    handleFolderSelect(folderId, scope, ownerUserId);
                    setDirectoryOpen(false);
                  }}
                  onSelectedLabelChange={setFolderLabel}
                  refreshKey={refreshKey}
                  mode={isSystemKbTab ? "system_kb" : "user_only"}
                />
              </div>
            </SheetContent>
          </Sheet>
        ) : null}

        {canManage && !isLabelTab ? (
          <>
            {organizeFileId && selectedFile ? (
              <LibraryDocumentOrganizationDialog
                open
                fileId={selectedFile.file_id}
                originalName={selectedFile.original_name}
                onOpenChange={(next) => {
                  if (!next) setOrganizeFileId(null);
                }}
                onCreated={(result) => {
                  setOrganizeFileId(null);
                  router.push(
                    buildDocumentWorkbenchDocumentUrl(result.document_id, {
                      entry: "library",
                      libraryFileId: selectedFile.file_id,
                    }),
                  );
                }}
              />
            ) : null}
            <UploadDialog
              open={uploadOpen}
              onClose={() => setUploadOpen(false)}
              onUploadComplete={() => {
                setRefreshKey((k) => k + 1);
              }}
              targetScope={uploadScope}
              targetFolderId={uploadFolderId}
              libraryCategory={isSystemKbTab ? "system_knowledge_base" : undefined}
              canReviewIdentity={isAdmin}
            />
            <DuplicateFileManagerDialog
              open={duplicateManagerOpen}
              onOpenChange={setDuplicateManagerOpen}
              onFilesArchived={handleFileChanged}
            />
            {isAdmin ? (
              <StorageIntegrityManagerDialog
                open={storageManagerOpen}
                onOpenChange={setStorageManagerOpen}
                onScanComplete={() => {
                  setRefreshKey((k) => k + 1);
                  selectFile(null);
                }}
              />
            ) : null}
          </>
        ) : null}
      </Main>
    </>
  );
}
