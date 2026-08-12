"use client";

import { useRef } from "react";
import { FileArchive, FolderOpen, Link2, Upload } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

export type ImportSourceMode = "local" | "remote";

export function ImportSourcePicker({
  mode,
  onModeChange,
  files,
  onFilesChange,
  remoteUrl,
  onRemoteUrlChange,
  disabled,
}: {
  mode: ImportSourceMode;
  onModeChange: (mode: ImportSourceMode) => void;
  files: File[];
  onFilesChange: (files: File[]) => void;
  remoteUrl: string;
  onRemoteUrlChange: (value: string) => void;
  disabled: boolean;
}) {
  const fileRef = useRef<HTMLInputElement | null>(null);
  const directoryRef = useRef<HTMLInputElement | null>(null);

  return (
    <div className="space-y-5">
      <div className="grid gap-3 sm:grid-cols-2">
        <button
          type="button"
          onClick={() => onModeChange("local")}
          aria-pressed={mode === "local"}
          className={`rounded-md border p-4 text-left transition-colors ${mode === "local" ? "border-primary bg-accent" : "border-border bg-surface hover:bg-surface-raised"}`}
        >
          <span className="flex items-center gap-2 font-medium text-foreground">
            <FileArchive className="size-5 text-primary" />本地文件或目录
          </span>
          <span className="mt-2 block text-sm leading-6 text-muted-foreground">支持 SKILL.md、ZIP，或包含一个 SKILL.md 的目录。</span>
        </button>
        <button
          type="button"
          onClick={() => onModeChange("remote")}
          aria-pressed={mode === "remote"}
          className={`rounded-md border p-4 text-left transition-colors ${mode === "remote" ? "border-primary bg-accent" : "border-border bg-surface hover:bg-surface-raised"}`}
        >
          <span className="flex items-center gap-2 font-medium text-foreground">
            <Link2 className="size-5 text-primary" />网址或仓库
          </span>
          <span className="mt-2 block text-sm leading-6 text-muted-foreground">支持 GitHub 仓库、目录、SKILL.md 地址和 ClawHub 地址。</span>
        </button>
      </div>

      {mode === "local" ? (
        <div className="rounded-md border border-dashed border-loud bg-surface-subtle p-5">
          <input
            ref={fileRef}
            className="sr-only"
            type="file"
            multiple
            accept=".md,.zip"
            disabled={disabled}
            onChange={(event) => onFilesChange(Array.from(event.target.files ?? []))}
          />
          <input
            ref={directoryRef}
            className="sr-only"
            type="file"
            multiple
            disabled={disabled}
            {...({ webkitdirectory: "", directory: "" } as Record<string, string>)}
            onChange={(event) => onFilesChange(Array.from(event.target.files ?? []))}
          />
          <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <div className="font-medium text-foreground">选择要检测的能力包</div>
              <div className="mt-1 text-sm text-muted-foreground">
                {files.length > 0 ? `已选择 ${files.length} 个文件` : "检测完成前不会创建 Skill 或 Workflow。"}
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button type="button" variant="outline" disabled={disabled} onClick={() => fileRef.current?.click()}>
                <Upload className="size-4" />选择文件
              </Button>
              <Button type="button" variant="outline" disabled={disabled} onClick={() => directoryRef.current?.click()}>
                <FolderOpen className="size-4" />选择目录
              </Button>
            </div>
          </div>
          {files.length > 0 ? (
            <div className="mt-4 max-h-32 overflow-y-auto rounded-md border border-border bg-surface px-3 py-2 text-sm text-muted-foreground">
              {files.slice(0, 8).map((file) => (
                <div key={`${file.webkitRelativePath}-${file.name}`} className="truncate py-0.5">
                  {file.webkitRelativePath || file.name}
                </div>
              ))}
              {files.length > 8 ? <div className="pt-1">另有 {files.length - 8} 个文件</div> : null}
            </div>
          ) : null}
        </div>
      ) : (
        <div className="space-y-2">
          <label htmlFor="remote-capability-url" className="text-sm font-medium text-foreground">能力网址或仓库地址</label>
          <Input
            id="remote-capability-url"
            value={remoteUrl}
            disabled={disabled}
            onChange={(event) => onRemoteUrlChange(event.target.value)}
            placeholder="https://github.com/owner/repository/tree/main/path/to/skill"
          />
          <p className="text-xs leading-5 text-muted-foreground">为保护平台网络安全，仅接受受支持的 HTTPS 公共来源，不接受带凭据或查询参数的地址。</p>
        </div>
      )}
    </div>
  );
}
