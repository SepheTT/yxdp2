"use client";

import { useRef, useState } from "react";
import {
  checkLibraryFileDelete, deleteLibraryFile, listLibraryFolders, patchLibraryFile,
  libraryFileDeleteFailure,
  type LibraryFile, type LibraryFileCategory, type LibraryFolder,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import {
  AlertDialog, AlertDialogContent, AlertDialogHeader, AlertDialogTitle,
  AlertDialogDescription, AlertDialogFooter, AlertDialogCancel,
} from "@/components/ui/alert-dialog";

type FileResult = { file: LibraryFile; success: boolean; reason: string; referenced?: boolean };
type Props = {
  files: LibraryFile[];
  currentUserId?: string;
  isAdmin: boolean;
  category?: LibraryFileCategory;
  scope: string | null;
  disabled: boolean;
  onBusyChange: (busy: boolean) => void;
  onComplete: (successfulIds: string[]) => Promise<void>;
};

function failureReason(error: unknown, action?: "move" | "delete"): string {
  const failure = error as { error_code?: string; raw_detail?: { code?: string } };
  if (failure?.error_code === "FILE_REFERENCED" || failure?.raw_detail?.code === "FILE_REFERENCED") return libraryFileDeleteFailure(error);
  const permission = action === "delete" ? "没有删除权限" : action === "move" ? "没有移动权限" : "没有操作权限";
  const labels: Record<string, string> = {
    PERMISSION_DENIED: permission, FILE_NOT_FOUND: "文件不存在或你无权查看",
    ALREADY_DELETED: "文件已删除", FOLDER_NOT_FOUND: "目标目录已不存在",
    FOLDER_SCOPE_MISMATCH: "文件和目标目录不在同一范围", FEATURE_DISABLED: "系统知识库未启用",
  };
  const message = error instanceof Error ? error.message : "";
  const known = Object.keys(labels).find(code => message.includes(code));
  if (known) return labels[known];
  if ((error as { status?: number })?.status === 403) return permission;
  if ((error as { status?: number })?.status === 404) return labels.FILE_NOT_FOUND;
  return "操作未完成，请刷新后重试";
}

export default function BatchFileActions({ files, currentUserId, isAdmin, category, scope, disabled, onBusyChange, onComplete }: Props) {
  const [dialog, setDialog] = useState<"move" | "delete" | null>(null);
  const [working, setWorking] = useState(false);
  const inFlight = useRef(false);
  const [snapshot, setSnapshot] = useState<LibraryFile[]>([]);
  const [folders, setFolders] = useState<LibraryFolder[]>([]);
  const [target, setTarget] = useState("__root__");
  const [plan, setPlan] = useState<FileResult[]>([]);
  const [results, setResults] = useState<FileResult[] | null>(null);
  const [actionLabel, setActionLabel] = useState("");
  const [error, setError] = useState("");
  const targetScope = category === "system_knowledge_base" ? "system" : scope ?? "user";
  const supportsMove = category === "my_files" || category === "system_knowledge_base";

  function close() {
    if (inFlight.current) return;
    setDialog(null); onBusyChange(false);
  }

  async function prepare(action: "move" | "delete") {
    if (inFlight.current || disabled || !files.length) return;
    inFlight.current = true; setWorking(true); onBusyChange(true);
    setError(""); setResults(null); setSnapshot([...files]);
    try {
      if (action === "move") {
        const response = await listLibraryFolders(category === "system_knowledge_base" ? "system_kb" : "user");
        setFolders(response.folders);
        setTarget("__root__");
      } else {
        const checks: FileResult[] = [];
        for (const file of files) {
          try {
            const check = await checkLibraryFileDelete(file.file_id);
            checks.push({ file, success: check.can_delete, reason: check.can_delete ? "" : check.message || "后端不允许删除", referenced: check.code === "FILE_REFERENCED" });
          } catch (err) { checks.push({ file, success: false, reason: failureReason(err, "delete") }); }
        }
        setPlan(checks);
      }
      setDialog(action);
    } catch (err) { setError(failureReason(err)); onBusyChange(false); }
    finally { inFlight.current = false; setWorking(false); }
  }

  async function execute() {
    if (inFlight.current || !dialog) return;
    inFlight.current = true; setWorking(true);
    const action = dialog;
    const completed: FileResult[] = [];
    try {
      for (const file of snapshot) {
        const blocked = action === "delete" ? plan.find(item => item.file.file_id === file.file_id && !item.success) : null;
        if (blocked) { completed.push(blocked); continue; }
        const inCategory = category === "system_knowledge_base"
          ? file.source_channel === "system_kb_upload"
          : ["library_upload", "authoring_form_upload", "kb_submission", "document_distillation", "legacy", "kb_upload"].includes(file.source_channel);
        if (action === "move" && (file.visibility_scope !== targetScope || !inCategory)) {
          completed.push({ file, success: false, reason: "文件不在当前分类或范围，未移动" }); continue;
        }
        try {
          if (action === "move") await patchLibraryFile(file.file_id, { folder_id: target === "__root__" ? null : target });
          else await deleteLibraryFile(file.file_id);
          completed.push({ file, success: true, reason: action === "move" ? "移动成功" : "删除成功" });
        } catch (err) { completed.push({ file, success: false, reason: failureReason(err, action) }); }
      }
      setActionLabel(action === "move" ? "移动" : "删除"); setResults(completed); setDialog(null);
      await onComplete(completed.filter(item => item.success).map(item => item.file.file_id));
    } finally { inFlight.current = false; setWorking(false); onBusyChange(false); }
  }

  const writableFolders = folders.filter(folder => folder.visibility_scope === targetScope
    && (isAdmin || (folder.visibility_scope !== "system" && folder.owner_user_id === currentUserId)));
  function folderLabel(folder: LibraryFolder) {
    const parts = [folder.folder_name];
    const seen = new Set([folder.folder_id]);
    let parentId = folder.parent_folder_id;
    while (parentId && !seen.has(parentId)) {
      seen.add(parentId);
      const parent = folders.find(item => item.folder_id === parentId);
      if (!parent) break;
      parts.unshift(parent.folder_name); parentId = parent.parent_folder_id;
    }
    return parts.join(" / ");
  }
  const allowedCount = plan.filter(item => item.success).length;
  return <>
    <Button size="sm" variant="outline" disabled={disabled || !files.length || !supportsMove} title={supportsMove ? undefined : "此分类没有目录，请在我的文件或系统知识库中移动"} onClick={() => void prepare("move")}>移动到目录</Button>
    <Button size="sm" variant="destructive" disabled={disabled || !files.length} onClick={() => void prepare("delete")}>删除</Button>
    {working && !dialog && <span role="status">正在检查所选文件…</span>}
    {error && <p role="alert">{error}</p>}
    {results && <div role="status" className="w-full max-h-40 overflow-y-auto text-sm">
      <p>{actionLabel}完成：成功 {results.filter(item => item.success).length} 个，失败 {results.filter(item => !item.success).length} 个</p>
      {results.map(item => <p key={item.file.file_id}>{item.file.original_name}：{item.reason}</p>)}
    </div>}
    <AlertDialog open={dialog !== null} onOpenChange={open => { if (!open) close(); }}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{dialog === "move" ? "移动到目录" : "确定删除所选文件？"}</AlertDialogTitle>
          <AlertDialogDescription>
            {dialog === "move" ? `将所选 ${snapshot.length} 个文件移动到当前分类、范围内的目录。没有权限的文件不会移动。`
              : `所选 ${snapshot.length} 个文件：将删除 ${allowedCount} 个，不能删除 ${plan.length - allowedCount} 个；将被拦截 ${plan.filter(item => item.referenced).length} 个（被能力引用或内容发布受管）。删除后标记为已删除，不再出现在默认列表中。确认时会再次检查权限和引用。`}
          </AlertDialogDescription>
        </AlertDialogHeader>
        {dialog === "move" ? <label className="text-sm">目标目录
          <select aria-label="目标目录" className="ml-2 rounded border p-2" value={target} disabled={working} onChange={event => setTarget(event.target.value)}>
            <option value="__root__">根目录</option>
            {writableFolders.map(folder => <option key={folder.folder_id} value={folder.folder_id}>{folderLabel(folder)}</option>)}
          </select>
        </label> : <div className="max-h-48 overflow-y-auto text-sm">
          <p>被能力引用的文件请先到能力中更换依据或解除绑定，再删除；受管资产请通过内容发布管理。普通资料删除不会停用已有文档知识；对话附件还会清理其临时检索内容。</p>
          {plan.filter(item => !item.success).map(item => <p key={item.file.file_id}>{item.file.original_name}：{item.reason}</p>)}
        </div>}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={working} onClick={close}>取消</AlertDialogCancel>
          <Button variant={dialog === "delete" ? "destructive" : "default"} disabled={working || (dialog === "delete" && !allowedCount)} onClick={() => void execute()}>
            {working ? "正在处理…" : dialog === "move" ? "确认移动" : `确认删除 ${allowedCount} 个文件`}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  </>;
}
