"use client";

import { useEffect, useState } from "react";
import { Button, Drawer } from "antd";
import { Upload as UploadIcon } from "lucide-react";
import FolderTree from "@/components/library/FolderTree";
import FileTable from "@/components/library/FileTable";
import FileDetailPanel from "@/components/library/FileDetailPanel";
import UploadDialog from "@/components/library/UploadDialog";
import type { LibraryFile } from "@/lib/api";
import { getUserId } from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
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
      <div className="library-page">
      {/* Left: Folder tree */}
      <aside className="library-sidebar">
        <FolderTree
          selectedFolderId={selectedFolderId}
          selectedScope={selectedScope}
          onSelect={handleFolderSelect}
          refreshKey={refreshKey}
        />
      </aside>

      {/* Center: File table */}
      <main className="library-main">
        <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: 12 }}>
          <Button
            type="primary"
            icon={<UploadIcon className="w-4 h-4" />}
            disabled={!canUpload}
            onClick={() => setUploadOpen(true)}
            title={canUpload ? "上传文件" : "请先选择系统文件或个人文件"}
          >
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

      {/* Right: Detail panel (desktop) or Drawer (mobile) */}
      {isMobile ? (
        <Drawer
          open={!!selectedFile}
          onClose={() => setSelectedFile(null)}
          placement="bottom"
          height="70vh"
          title={selectedFile?.original_name}
          destroyOnClose
        >
          {selectedFile && (
            <FileDetailPanel
              file={selectedFile}
              onClose={() => setSelectedFile(null)}
              onFileChanged={handleFileChanged}
            />
          )}
        </Drawer>
      ) : (
        <aside className="library-detail">{detailPanel}</aside>
      )}

      {/* Upload dialog */}
      <UploadDialog
        open={uploadOpen}
        onClose={() => setUploadOpen(false)}
        onUploadComplete={() => {
          setRefreshKey((k) => k + 1);
        }}
        targetScope={uploadScope}
        targetFolderId={selectedFolderId}
      />
    </div>
    </>
  );
}
