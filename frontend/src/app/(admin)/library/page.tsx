"use client";

import { useEffect, useState } from "react";
import { FileStack, FolderKanban, LockKeyhole, Upload as UploadIcon } from "lucide-react";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import FolderTree from "@/components/library/FolderTree";
import FileTable from "@/components/library/FileTable";
import FileDetailPanel from "@/components/library/FileDetailPanel";
import UploadDialog from "@/components/library/UploadDialog";
import type { LibraryFile } from "@/lib/api";
import { getUserId } from "@/lib/api";
import "./library.css";

export default function LibraryPage() {
  const [selectedFolderId, setSelectedFolderId] = useState<string | null>(null);
  const [selectedScope, setSelectedScope] = useState<string | null>(null);
  const [selectedFolderOwner, setSelectedFolderOwner] = useState<string | undefined>(undefined);
  const [selectedFile, setSelectedFile] = useState<LibraryFile | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [uploadOpen, setUploadOpen] = useState(false);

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
  const isForeignUserFolder = !!selectedFolderId
    && selectedScope === "user"
    && selectedFolderOwner !== undefined
    && selectedFolderOwner !== currentUserId;
  const canUpload = (selectedScope === "system" || selectedScope === "user" || !!selectedFolderId)
    && !isForeignUserFolder;
  const uploadScope: "system" | "user" =
    selectedScope === "system" ? "system" : "user";
  const scopeLabel = selectedScope === "system"
    ? "系统文件"
    : selectedScope === "user"
      ? "个人文件"
      : "请选择目录";
  const scopeHint = isForeignUserFolder
    ? "当前选中的是他人个人目录，只读浏览，不允许上传。"
    : canUpload
      ? "可以直接上传文件到当前目录或当前作用域。"
      : "先在左侧选择系统或个人目录，再开始上传。";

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
      <Main fixed className="gap-6">
        <section className="library-hero">
          <div className="library-hero-copy">
            <Badge variant="outline" className="library-hero-badge">Library Workspace</Badge>
            <div className="space-y-2">
              <h1 className="library-hero-title">文件库</h1>
              <p className="library-hero-description">
                统一浏览系统与个人资料目录，在三栏工作区里切换目录、文件列表和详情内容。
              </p>
            </div>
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
            <Button
              disabled={!canUpload}
              onClick={() => setUploadOpen(true)}
              title={canUpload ? "上传文件" : "请先选择系统文件或个人文件"}
            >
              <UploadIcon className="mr-2 h-4 w-4" />
              上传文件
            </Button>
          </div>
        </section>

        <div className="library-page">
          <aside className="library-sidebar">
            <div className="library-pane-header">
              <div>
                <div className="library-pane-title">目录导航</div>
                <p className="library-pane-description">从系统目录或个人目录进入具体文件夹。</p>
              </div>
            </div>
            <FolderTree
              selectedFolderId={selectedFolderId}
              selectedScope={selectedScope}
              onSelect={handleFolderSelect}
              refreshKey={refreshKey}
            />
          </aside>

          <main className="library-main">
            <div className="library-pane-header library-main-header">
              <div>
                <div className="library-pane-title">文件列表</div>
                <p className="library-pane-description">{scopeHint}</p>
              </div>
              <Button
                disabled={!canUpload}
                onClick={() => setUploadOpen(true)}
                title={canUpload ? "上传文件" : "请先选择系统文件或个人文件"}
              >
                <UploadIcon className="mr-2 h-4 w-4" />
                上传
              </Button>
            </div>
            <FileTable
              folderId={selectedFolderId}
              scope={selectedScope}
              selectedFileId={selectedFile?.file_id ?? null}
              onSelectFile={handleFileSelect}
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

        <UploadDialog
          open={uploadOpen}
          onClose={() => setUploadOpen(false)}
          onUploadComplete={() => {
            setRefreshKey((k) => k + 1);
          }}
          targetScope={uploadScope}
          targetFolderId={selectedFolderId}
        />
      </Main>
    </>
  );
}
