"use client";

import { useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { DatabaseZap, FileSearch, FileStack, Files, FolderKanban, LockKeyhole, Upload as UploadIcon } from "lucide-react";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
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
import { StorageIntegrityManagerDialog } from "@/components/library/StorageIntegrityManagerDialog";
import UploadDialog from "@/components/library/UploadDialog";
import { DocumentDistillationIntakeDialog } from "@/components/document-distillation/DocumentDistillationIntakeDialog";
import { LibraryGovernanceActions } from "./LibraryGovernanceActions";
import type {
  LibraryFile,
  LibraryFileCategory,
  LibraryStorageIntegrityOverview,
} from "@/lib/api";
import {
  getDocumentTargetActivitySummary,
  getFeatureFlags,
  getLibraryFile,
  getLibraryStorageIntegrityOverview,
  getUserId,
  type DocumentTargetActivitySummary,
} from "@/lib/api";
import { landingTabForCounts } from "@/lib/document-distillation-workbench";
import { useAuth } from "@/lib/auth-context";
import { toast } from "sonner";
import {
  buildDocumentWorkbenchDocumentUrl,
  resolveDocumentKnowledgeNavigation,
  type DocumentKnowledgeFileAction,
} from "@/lib/document-distillation-workbench";
import type { FileReferences } from "@/lib/api";
import "./library.css";

function formatStorageScanTime(value?: string | null): string {
  if (!value) return "未扫描";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export default function LibraryPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const searchParamString = searchParams.toString();
  const { user } = useAuth();
  const canManage = user?.role === "admin" || user?.role === "member";
  const isAdmin = user?.role === "admin";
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
  const [selectedFolderId, setSelectedFolderId] = useState<string | null>(null);
  const [selectedScope, setSelectedScope] = useState<string | null>(
    initialScope === "system" ? "system" : "user",
  );
  const [selectedFolderOwner, setSelectedFolderOwner] = useState<string | undefined>(undefined);
  const [selectedFile, setSelectedFile] = useState<LibraryFile | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [duplicateManagerOpen, setDuplicateManagerOpen] = useState(false);
  const [storageManagerOpen, setStorageManagerOpen] = useState(false);
  const [directoryOpen, setDirectoryOpen] = useState(false);
  const [intakeFileId, setIntakeFileId] = useState<string | null>(null);
  const [storageOverview, setStorageOverview] = useState<LibraryStorageIntegrityOverview | null>(null);
  const [targetActivity, setTargetActivity] = useState<DocumentTargetActivitySummary | null>(null);

  useEffect(() => {
    const params = new URLSearchParams(searchParamString);
    const nextCategory = params.get("category");
    const nextScope = params.get("scope");
    setActiveCategory(
      nextCategory === "chat_attachments" || nextCategory === "ai_generated" || nextCategory === "system_knowledge_base"
        ? nextCategory
        : "my_files",
    );
    setSelectedScope(nextScope === "system" ? "system" : "user");
    setSelectedFolderId(null);
    setSelectedFolderOwner(undefined);
    setSelectedFile(null);
  }, [searchParamString]);

  // Returning from a single-document page: re-select the file the user came
  // from. Read-only and best-effort — a deleted or forbidden file silently
  // falls back to the plain list rather than blocking the page.
  useEffect(() => {
    const params = new URLSearchParams(searchParamString);
    const fileId = (params.get("file_id") || "").trim();
    if (!fileId) return;
    if ((params.get("category") || "my_files") !== "my_files") return;
    let cancelled = false;
    void getLibraryFile(fileId)
      .then((detail) => {
        if (!cancelled) setSelectedFile(detail);
      })
      .catch(() => {
        if (!cancelled) toast.info("原来的文件已不可访问，已返回资料库列表。");
      });
    return () => {
      cancelled = true;
    };
  }, [searchParamString]);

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
    setActiveCategory("my_files");
    setSelectedScope("user");
    setSelectedFolderId(null);
    setSelectedFolderOwner(undefined);
    setSelectedFile(null);
  }, [activeCategory, featureFlagsLoaded, systemKbEnabled]);

  // Mobile breakpoint detection via proper effect + listener
  const [isMobile, setIsMobile] = useState(false);
  const [isDesktop, setIsDesktop] = useState(false);
  useEffect(() => {
    const mobileQuery = window.matchMedia("(max-width: 767px)");
    const desktopQuery = window.matchMedia("(min-width: 1280px)");
    function sync() {
      setIsMobile(mobileQuery.matches);
      setIsDesktop(desktopQuery.matches);
    }
    sync();
    mobileQuery.addEventListener("change", sync);
    desktopQuery.addEventListener("change", sync);
    return () => {
      mobileQuery.removeEventListener("change", sync);
      desktopQuery.removeEventListener("change", sync);
    };
  }, []);

  useEffect(() => {
    if (!isAdmin) {
      setStorageOverview(null);
      return;
    }
    let cancelled = false;
    void getLibraryStorageIntegrityOverview()
      .then((overview) => {
        if (!cancelled) setStorageOverview(overview);
      })
      .catch(() => {
        if (!cancelled) setStorageOverview(null);
      });
    return () => {
      cancelled = true;
    };
  }, [isAdmin, refreshKey]);

  // The compact "N 个目标整理中" count next to the 文档知识 entry.
  //
  // Its own effect, its own (silently dropped) failure, and exactly one attempt:
  // a decorative count must never break the file list, the error panel, or the
  // entry itself. Deliberately not keyed on `refreshKey` — reloading the library
  // is not a reason to re-poll an unrelated workbench.
  useEffect(() => {
    if (!isAdmin) {
      setTargetActivity(null);
      return;
    }
    let cancelled = false;
    void getDocumentTargetActivitySummary()
      .then((summary) => {
        if (!cancelled) setTargetActivity(summary);
      })
      .catch(() => {
        if (!cancelled) setTargetActivity(null);
      });
    return () => {
      cancelled = true;
    };
  }, [isAdmin]);

  function handleFolderSelect(folderId: string | null, scope: string | null, ownerUserId?: string) {
    setSelectedFolderId(folderId);
    setSelectedScope(scope);
    setSelectedFolderOwner(ownerUserId);
    setSelectedFile(null);
  }

  function handleFileSelect(file: LibraryFile) {
    setSelectedFile(file);
  }

  useEffect(() => {
    const fileId = selectedFile?.file_id;
    if (!fileId) return;
    let cancelled = false;
    void getLibraryFile(fileId)
      .then((detail) => {
        if (cancelled) return;
        setSelectedFile((current) => (current?.file_id === fileId ? detail : current));
      })
      .catch(() => {
        // Keep the lightweight row if detail hydration fails; download/preview
        // endpoints still perform backend-side checks.
      });
    return () => {
      cancelled = true;
    };
  }, [selectedFile?.file_id]);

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
    // Creation and the recovery cases with no run to retry (`no_run_artifact`,
    // identity-only orphan) go through intake: it owns the file-scoped
    // idempotent path and keeps the original document.
    setIntakeFileId(selectedFile.file_id);
  }

  function handleFileChanged() {
    setRefreshKey((k) => k + 1);
    setSelectedFile(null);
  }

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
  const scopeLabel = activeCategory === "my_files"
    ? "我的文件"
    : activeCategory === "chat_attachments"
      ? "对话附件"
      : activeCategory === "system_knowledge_base"
        ? "系统知识库"
        : "AI 生成";
  const scopeHint = isSystemKbTab
    ? isAdmin
      ? "系统知识库对所有用户可见，你可以维护全局共享资料。"
      : "系统知识库对所有用户只读开放。"
    : !isMyFilesTab
    ? "当前为扁平列表视图，不使用文件夹目录。"
    : isForeignUserFolder
      ? "当前选中的是他人个人目录，只读浏览，不允许上传。"
      : canUpload
        ? "可以直接上传文件到当前个人目录。"
        : canManage
          ? "先在左侧选择个人目录，再开始上传。"
          : "当前账号为只读模式，可浏览但不能上传或修改。";
  const libraryIntro = isAdmin
    ? "管理个人资料、系统知识库与存储健康。系统级写入和完整性扫描只对管理员开放。"
    : "管理个人资料与可访问资料。系统知识库可浏览使用，维护操作由管理员处理。";

  const detailPanel = selectedFile ? (
    <FileDetailPanel
      file={selectedFile}
      category={activeCategory}
      onClose={() => setSelectedFile(null)}
      onFileChanged={handleFileChanged}
      onOpenDocumentKnowledge={handleOpenDocumentKnowledge}
    />
  ) : (
    <div className="file-detail-empty">
      <span>选择一个文件查看详情</span>
    </div>
  );

  return (
    <>
      <Header breadcrumbs={[{ label: "资料库" }]} />
      <Main fixed className="max-w-none gap-5 px-6 py-5 xl:px-8 [&>*+*]:mt-5">
        <section className="library-hero">
          <div className="library-hero-copy">
            <div className="space-y-1">
              <h1 className="library-hero-title">资料库</h1>
              <p className="library-hero-description">{libraryIntro}</p>
            </div>
            <Tabs
              value={activeCategory}
              onValueChange={(value) => {
                setActiveCategory(value as LibraryFileCategory);
                setSelectedFile(null);
                if (value === "my_files") {
                  setSelectedScope("user");
                } else if (value === "system_knowledge_base") {
                  setSelectedScope("system");
                } else {
                  setSelectedScope(null);
                }
              }}
              className="w-full"
            >
              <TabsList className="h-9 w-full justify-start">
                <TabsTrigger value="my_files">我的文件</TabsTrigger>
                <TabsTrigger value="chat_attachments">对话附件</TabsTrigger>
                <TabsTrigger value="ai_generated">AI 生成</TabsTrigger>
                {systemKbEnabled ? (
                  <TabsTrigger value="system_knowledge_base">系统知识库</TabsTrigger>
                ) : null}
              </TabsList>
            </Tabs>
            <div className="library-chip-grid">
              <div className="library-chip">
                <FolderKanban className="h-4 w-4" />
                当前视图: {scopeLabel}
              </div>
              <div className="library-chip">
                <FileStack className="h-4 w-4" />
                {selectedFile ? `已选中文件: ${selectedFile.original_name}` : "尚未选中文件"}
              </div>
              <div className="library-chip">
                {isForeignUserFolder ? <LockKeyhole className="h-4 w-4" /> : <UploadIcon className="h-4 w-4" />}
                {scopeHint}
              </div>
              {isAdmin && storageOverview ? (
                <>
                  <div className="library-chip">
                    <DatabaseZap className="h-4 w-4" />
                    本地源文件 {storageOverview.summary.available_files}/{storageOverview.summary.active_local_files}
                  </div>
                  <div className="library-chip">
                    <Badge
                      variant={storageOverview.summary.missing_files > 0 ? "warning" : "success"}
                      className="h-5 px-1.5 py-0 text-[10px]"
                    >
                      缺失 {storageOverview.summary.missing_files}
                    </Badge>
                    <span>虚拟记录 {storageOverview.summary.virtual_files}</span>
                  </div>
                  {Number(storageOverview.latest_scan?.notes?.["strict_incompatible_rows"] ?? 0) > 0 ? (
                    <div className="library-chip">
                      需处理记录 {String(storageOverview.latest_scan?.notes?.["strict_incompatible_rows"] ?? 0)}
                    </div>
                  ) : null}
                  <div className="library-chip">
                    最近扫描: {formatStorageScanTime(storageOverview.latest_scan?.started_at)}
                  </div>
                </>
              ) : null}
            </div>
          </div>
          <div className="library-hero-actions">
            <LibraryGovernanceActions role={user?.role} />
            {isAdmin ? (
              // First-class entry into the cross-document 文档知识 workbench.
              // Deliberately not a category tab: categories classify files,
              // 文档知识 is a workbench over documents.
              //
              // The count beside it is *targets*, not documents, and it only
              // appears while something is actually running. It is a shortcut
              // into the filtered overview, not a second task centre here.
              <div className="flex items-center gap-1">
                <Button
                  variant="outline"
                  className="h-10 px-4"
                  onClick={() => router.push("/document-distillation")}
                >
                  <FileSearch className="mr-2 h-4 w-4" />
                  文档知识
                </Button>
                {targetActivity && targetActivity.total_count > 0 ? (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-10 px-2 text-xs"
                    data-testid="library-target-activity-count"
                    onClick={() => router.push(`/document-distillation?tab=${landingTabForCounts(targetActivity)}`)}
                  >
                    {targetActivity.total_count} 个未完成任务
                  </Button>
                ) : null}
              </div>
            ) : null}
            {isAdmin ? (
              <Button
                variant="outline"
                className="h-10 px-4"
                onClick={() => setStorageManagerOpen(true)}
              >
                <DatabaseZap className="mr-2 h-4 w-4" />
                存储完整性
              </Button>
            ) : null}
            {canManage ? (
              <Button
                variant="outline"
                className="h-10 px-4"
                onClick={() => setDuplicateManagerOpen(true)}
              >
                <Files className="mr-2 h-4 w-4" />
                重复文件管理
              </Button>
            ) : null}
            {canManage ? (
              <Button
                className="h-10 px-4"
                disabled={!canUpload}
                onClick={() => setUploadOpen(true)}
                title={canUpload ? "上传文件" : isSystemKbTab ? "只有系统管理员可以上传系统知识库文件" : "请先选择个人文件夹"}
              >
                <UploadIcon className="mr-2 h-4 w-4" />
                上传文件
              </Button>
            ) : null}
          </div>
        </section>

        <div className={`library-page ${isMyFilesTab || isSystemKbTab ? "" : "library-page--flat"}`.trim()}>
          {isMyFilesTab || isSystemKbTab ? (
            <aside className="library-sidebar">
              <div className="library-pane-header">
                <div>
                  <div className="library-pane-title">目录导航</div>
                  <p className="library-pane-description">
                    {isSystemKbTab ? "浏览系统知识库目录结构。" : "管理你自己的资料库目录结构。"}
                  </p>
                </div>
              </div>
              <FolderTree
                selectedFolderId={selectedFolderId}
                selectedScope={selectedScope}
                onSelect={handleFolderSelect}
                refreshKey={refreshKey}
                mode={isSystemKbTab ? "system_kb" : "user_only"}
              />
            </aside>
          ) : null}

          <main className="library-main">
            <div className="library-pane-header library-main-header">
              <div>
                <div className="library-pane-title">文件列表</div>
                <p className="library-pane-description">{scopeHint}</p>
              </div>
              <div className="flex items-center gap-2">
                {isMobile && (isMyFilesTab || isSystemKbTab) ? <Button variant="outline" onClick={() => setDirectoryOpen(true)}><FolderKanban className="mr-2 size-4" />目录</Button> : null}
                {(canManage && isMyFilesTab) || (isAdmin && isSystemKbTab) ? (
                  <Button
                    disabled={!canUpload}
                    onClick={() => setUploadOpen(true)}
                    title={canUpload ? "上传文件" : isSystemKbTab ? "只有系统管理员可以上传系统知识库文件" : "请先选择个人文件夹"}
                  >
                    <UploadIcon className="mr-2 h-4 w-4" />
                    上传
                  </Button>
                ) : null}
              </div>
            </div>
            <FileTable
              category={activeCategory}
              folderId={selectedFolderId}
              scope={isMyFilesTab || isSystemKbTab ? selectedScope : null}
              selectedFileId={selectedFile?.file_id ?? null}
              onSelectFile={handleFileSelect}
              initialSearchText={initialQuery}
              initialDocumentKnowledge={
                initialDocumentKnowledge === "available" || initialDocumentKnowledge === "none"
                  ? initialDocumentKnowledge
                  : undefined
              }
              refreshKey={refreshKey}
            />
          </main>

          {!isDesktop ? (
            <Sheet open={!!selectedFile} onOpenChange={(open) => { if (!open) setSelectedFile(null); }}>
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
        </div>

        {isMobile && (isMyFilesTab || isSystemKbTab) ? (
          <Sheet open={directoryOpen} onOpenChange={setDirectoryOpen}>
            <SheetContent side="left">
              <SheetHeader><SheetTitle>目录导航</SheetTitle></SheetHeader>
              <div className="min-h-0 flex-1 overflow-auto">
                <FolderTree
                  selectedFolderId={selectedFolderId}
                  selectedScope={selectedScope}
                  onSelect={(folderId, scope, ownerUserId) => {
                    handleFolderSelect(folderId, scope, ownerUserId);
                    setDirectoryOpen(false);
                  }}
                  refreshKey={refreshKey}
                  mode={isSystemKbTab ? "system_kb" : "user_only"}
                />
              </div>
            </SheetContent>
          </Sheet>
        ) : null}

        {canManage ? (
          <>
            {intakeFileId && selectedFile ? (
              <DocumentDistillationIntakeDialog
                documents={[]}
                mode="existing_file"
                existingFile={{
                  file_id: selectedFile.file_id,
                  original_name: selectedFile.original_name,
                }}
                open
                onOpenChange={(next) => {
                  if (!next) setIntakeFileId(null);
                }}
                onCreated={(result) => {
                  setIntakeFileId(null);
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
              targetFolderId={selectedFolderId}
              libraryCategory={isSystemKbTab ? "system_knowledge_base" : undefined}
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
                  setSelectedFile(null);
                }}
              />
            ) : null}
          </>
        ) : null}
      </Main>
    </>
  );
}
