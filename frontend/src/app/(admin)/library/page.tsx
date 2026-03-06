"use client";

import { useEffect, useState } from "react";
import { Drawer } from "antd";
import FolderTree from "@/components/library/FolderTree";
import FileTable from "@/components/library/FileTable";
import FileDetailPanel from "@/components/library/FileDetailPanel";
import type { LibraryFile } from "@/lib/api";
import "./library.css";

export default function LibraryPage() {
  const [selectedFolderId, setSelectedFolderId] = useState<string | null>(null);
  const [selectedScope, setSelectedScope] = useState<string | null>(null);
  const [selectedFile, setSelectedFile] = useState<LibraryFile | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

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

  function handleFolderSelect(folderId: string | null, scope: string | null) {
    setSelectedFolderId(folderId);
    setSelectedScope(scope);
    setSelectedFile(null);
  }

  function handleFileSelect(file: LibraryFile) {
    setSelectedFile(file);
  }

  function handleFileChanged() {
    setRefreshKey((k) => k + 1);
    // Re-select the same file to refresh its data
    // The file will be refreshed from the table
    setSelectedFile(null);
  }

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
    </div>
  );
}
