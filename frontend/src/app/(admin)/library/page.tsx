"use client";

import { useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { FileStack, Files, FolderKanban, LockKeyhole, Upload as UploadIcon } from "lucide-react";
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
import UploadDialog from "@/components/library/UploadDialog";
import type { LibraryFile, LibraryFileCategory } from "@/lib/api";
import { getUserId } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import "./library.css";

export default function LibraryPage() {
  const searchParams = useSearchParams();
  const searchParamString = searchParams.toString();
  const { user } = useAuth();
  const canManage = user?.role === "admin" || user?.role === "member";
  const initialCategory = searchParams.get("category");
  const initialScope = searchParams.get("scope");
  const initialQuery = searchParams.get("q") ?? "";
  const [activeCategory, setActiveCategory] = useState<LibraryFileCategory>(
    initialCategory === "chat_attachments" || initialCategory === "ai_generated"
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

  useEffect(() => {
    const params = new URLSearchParams(searchParamString);
    const nextCategory = params.get("category");
    const nextScope = params.get("scope");
    setActiveCategory(
      nextCategory === "chat_attachments" || nextCategory === "ai_generated"
        ? nextCategory
        : "my_files",
    );
    setSelectedScope(nextScope === "system" ? "system" : "user");
    setSelectedFolderId(null);
    setSelectedFolderOwner(undefined);
    setSelectedFile(null);
  }, [searchParamString]);

  // Mobile breakpoint detection via proper effect + listener
  const [isMobile, setIsMobile] = useState(false);
  useEffect(() => {
    const mql = window.matchMedia("(max-width: 768px)");
    setIsMobile(mql.matches);
    function onChange(e: MediaQueryListEvent) {
      setIsMobile(e.matches);
    }
    mql.addEventListener("change", onChange);
    return () => mql.removeEventListener("change", onChange);
  }, []);

  function handleFolderSelect(folderId: string | null, scope: string | null, ownerUserId?: string) {
    setSelectedFolderId(folderId);
    setSelectedScope(scope);
    setSelectedFolderOwner(ownerUserId);
    setSelectedFile(null);
  }

  function handleFileSelect(file: LibraryFile) {
    setSelectedFile(file);
  }

  function handleFileChanged() {
    setRefreshKey((k) => k + 1);
    setSelectedFile(null);
  }

  // Upload is enabled when a scope or folder is selected,
  // but not for foreign personal folders (user scope where owner != current user)
  const currentUserId = getUserId();
  const isMyFilesTab = activeCategory === "my_files";
  const isForeignUserFolder = !!selectedFolderId
    && selectedScope === "user"
    && selectedFolderOwner !== undefined
    && selectedFolderOwner !== currentUserId;
  const canUpload = canManage && isMyFilesTab && (selectedScope === "user" || !!selectedFolderId) && !isForeignUserFolder;
  const uploadScope: "system" | "user" = "user";
  const scopeLabel = activeCategory === "my_files"
    ? "我的文件"
    : activeCategory === "chat_attachments"
      ? "对话附件"
      : "AI 生成";
  const scopeHint = !isMyFilesTab
    ? "当前为扁平列表视图，不使用文件夹目录。"
    : isForeignUserFolder
      ? "当前选中的是他人个人目录，只读浏览，不允许上传。"
      : canUpload
        ? "可以直接上传文件到当前个人目录。"
        : canManage
          ? "先在左侧选择个人目录，再开始上传。"
          : "当前账号为只读模式，可浏览但不能上传或修改。";

  const detailPanel = selectedFile ? (
    <FileDetailPanel
      file={selectedFile}
      onClose={() => setSelectedFile(null)}
      onFileChanged={handleFileChanged}
    />
  ) : (
    <div className="file-detail-empty">
      <span>选择一个文件查看详情</span>
    </div>
  );

  return (
    <>
      <Header breadcrumbs={[{ label: '管理', href: '/skills' }, { label: '文件库' }]} />
      <Main fixed className="max-w-none gap-5 px-6 py-5 xl:px-8 [&>*+*]:mt-5">
        <section className="library-hero">
          <div className="library-hero-copy">
            <Badge variant="outline" className="library-hero-badge">Library Workspace</Badge>
            <div className="space-y-1">
              <h1 className="library-hero-title">文件库</h1>
              <p className="library-hero-description">
                以个人文件工作区的方式管理资料库上传、对话附件和 AI 生成产物。
              </p>
            </div>
            <Tabs
              value={activeCategory}
              onValueChange={(value) => {
                setActiveCategory(value as LibraryFileCategory);
                setSelectedFile(null);
                if (value === "my_files") {
                  setSelectedScope("user");
                }
              }}
              className="w-full"
            >
              <TabsList className="h-9 w-full justify-start">
                <TabsTrigger value="my_files">我的文件</TabsTrigger>
                <TabsTrigger value="chat_attachments">对话附件</TabsTrigger>
                <TabsTrigger value="ai_generated">AI 生成</TabsTrigger>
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
            </div>
          </div>
          <div className="library-hero-actions">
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
                title={canUpload ? "上传文件" : "请先选择个人文件夹"}
              >
                <UploadIcon className="mr-2 h-4 w-4" />
                上传文件
              </Button>
            ) : null}
          </div>
        </section>

        <div className={`library-page ${isMyFilesTab ? "" : "library-page--flat"}`.trim()}>
          {isMyFilesTab ? (
            <aside className="library-sidebar">
              <div className="library-pane-header">
                <div>
                  <div className="library-pane-title">目录导航</div>
                  <p className="library-pane-description">管理你自己的资料库目录结构。</p>
                </div>
              </div>
              <FolderTree
                selectedFolderId={selectedFolderId}
                selectedScope={selectedScope}
                onSelect={handleFolderSelect}
                refreshKey={refreshKey}
                mode="user_only"
              />
            </aside>
          ) : null}

          <main className="library-main">
            <div className="library-pane-header library-main-header">
              <div>
                <div className="library-pane-title">文件列表</div>
                <p className="library-pane-description">{scopeHint}</p>
              </div>
              {canManage && isMyFilesTab ? (
                <Button
                  disabled={!canUpload}
                  onClick={() => setUploadOpen(true)}
                  title={canUpload ? "上传文件" : "请先选择个人文件夹"}
                >
                  <UploadIcon className="mr-2 h-4 w-4" />
                  上传
                </Button>
              ) : null}
            </div>
            <FileTable
              category={activeCategory}
              folderId={selectedFolderId}
              scope={isMyFilesTab ? selectedScope : null}
              selectedFileId={selectedFile?.file_id ?? null}
              onSelectFile={handleFileSelect}
              initialSearchText={initialQuery}
              refreshKey={refreshKey}
            />
          </main>

          {isMobile ? (
            <Sheet open={!!selectedFile} onOpenChange={(open) => { if (!open) setSelectedFile(null); }}>
              <SheetContent side="bottom" className="h-[70vh]">
                <SheetHeader>
                  <SheetTitle>{selectedFile?.original_name}</SheetTitle>
                </SheetHeader>
                {selectedFile ? (
                  <FileDetailPanel
                    file={selectedFile}
                    onClose={() => setSelectedFile(null)}
                    onFileChanged={handleFileChanged}
                  />
                ) : null}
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

        {canManage ? (
          <>
            <UploadDialog
              open={uploadOpen}
              onClose={() => setUploadOpen(false)}
              onUploadComplete={() => {
                setRefreshKey((k) => k + 1);
              }}
              targetScope={uploadScope}
              targetFolderId={selectedFolderId}
            />
            <DuplicateFileManagerDialog
              open={duplicateManagerOpen}
              onOpenChange={setDuplicateManagerOpen}
              onFilesArchived={handleFileChanged}
            />
          </>
        ) : null}
      </Main>
    </>
  );
}
