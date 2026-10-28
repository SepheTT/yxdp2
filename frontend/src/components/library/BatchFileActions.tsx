"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import {
  checkLibraryFileDelete, deleteLibraryFile, listLibraryFolders, patchLibraryFile,
  libraryFileDeleteFailure,
  type LibraryFile, type LibraryFileCategory, type LibraryFolder, type FileDeleteBlocker,
} from "@/lib/api";
import { FolderInput, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  AlertDialog, AlertDialogContent, AlertDialogHeader, AlertDialogTitle,
  AlertDialogDescription, AlertDialogFooter, AlertDialogCancel,
} from "@/components/ui/alert-dialog";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";

type FileResult = { file: LibraryFile; success: boolean; reason: string; referenced?: boolean; blockers?: FileDeleteBlocker[] };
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
  /** 2026-10-17 用户口径：进度/结果不要挤在筛选条那一行，改成弹窗。 */
  const [resultOpen, setResultOpen] = useState(false);
  function closeResult() {
    setResultOpen(false); setError(""); setResults(null);
  }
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
            checks.push({ file, success: check.can_delete, reason: check.can_delete ? "" : check.message || "后端不允许删除", referenced: check.code === "FILE_REFERENCED", blockers: check.delete_blockers });
          } catch (err) { checks.push({ file, success: false, reason: failureReason(err, "delete") }); }
        }
        setPlan(checks);
      }
      setDialog(action);
    } catch (err) { setError(failureReason(err)); setResultOpen(true); onBusyChange(false); }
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
        // 系统知识库 lists every system-scope document, whatever channel it came in by.
        const inCategory = category === "system_knowledge_base"
          ? file.visibility_scope === "system"
          : ["library_upload", "authoring_form_upload", "kb_submission", "document_distillation", "legacy", "kb_upload"].includes(file.source_channel);
        if (action === "move" && (file.visibility_scope !== targetScope || !inCategory)) {
          completed.push({ file, success: false, reason: "文件不在当前分类或范围，未移动" }); continue;
        }
        try {
          if (action === "move" && (file.folder_id || "__root__") === target) {
            completed.push({file,success:false,reason:"文件已在目标目录，无需移动"});continue;
          }
          if (action === "move") await patchLibraryFile(file.file_id, { folder_id: target === "__root__" ? null : target });
          else await deleteLibraryFile(file.file_id);
          completed.push({ file, success: true, reason: action === "move" ? "移动成功" : "删除成功" });
        } catch (err) { completed.push({ file, success: false, reason: failureReason(err, action) }); }
      }
      setActionLabel(action === "move" ? "移动" : "删除"); setResults(completed); setDialog(null);
      setResultOpen(true);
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
  const sameFolder = snapshot.length > 0 && snapshot.every(file => (file.folder_id || "__root__") === target);
  function linkedReason(item: FileResult) {
    let parts: React.ReactNode[] = [item.reason];
    for (const blocker of item.blockers || []) {
      if (!blocker.skill_id || !blocker.skill_name) continue;
      const name=blocker.skill_name;
      parts=parts.flatMap<React.ReactNode>(part=>typeof part !== 'string' ? [part] : part.split(name).flatMap((text,i)=>i ? [<Link key={`${blocker.skill_id}-${i}`} href={`/skills/${encodeURIComponent(blocker.skill_id!)}`} className="underline">{name}</Link>,text] : [text]));
    }
    return parts;
  }
  const allowedCount = plan.filter(item => item.success).length;
  return <>
    {/* 2026-10-18 用户口径：名称从「移动到目录」缩成「移动」，并在它后面恢复批量「删除」
        （10-17 去掉过；这次要和「修改类型 / 移动」并排放在「更多筛选」右边）。
        删除的确认/执行仍走下面同一套 AlertDialog + 结果弹窗。
        2026-10-19 用户口径（参考图）：改成"浅色胶囊"——移动=淡青底蓝字、删除=淡粉底红字，
        圆角 10、无描边；**不再区分选中/未选中外观**（原来选中时描边与文字变蓝的那套去掉）。 */}
    <Button size="sm" variant="ghost" className="h-[30px] gap-1.5 rounded-[10px] border-0 bg-[#E1F5FC] px-3 text-[12px] font-medium text-[#1D7EFF] shadow-none hover:bg-[#D5F0FA] hover:text-[#1D7EFF]" disabled={disabled || !files.length || !supportsMove} title={supportsMove ? undefined : "此分类没有目录，请在我的知识库或公共知识库中移动"} onClick={() => void prepare("move")}><FolderInput className="size-3.5 shrink-0" aria-hidden="true" />{working && !dialog ? "正在检查…" : "移动"}</Button>
    <Button size="sm" variant="ghost" className="h-[30px] gap-1.5 rounded-[10px] border-0 bg-[#FDEBEC] px-3 text-[12px] font-medium text-[#FE232A] shadow-none hover:bg-[#FBE0E2] hover:text-[#FE232A]" disabled={disabled || !files.length} onClick={() => void prepare("delete")}><Trash2 className="size-3.5 shrink-0" aria-hidden="true" />{working && !dialog ? "正在检查…" : "删除"}</Button>
    {/* 进度与结果改成弹窗（原来是一行内联文字，搬进筛选条后会挤） */}
    <Dialog open={resultOpen} onOpenChange={(open) => { if (!open) closeResult(); }}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>{error ? "操作未完成" : `${actionLabel}完成`}</DialogTitle>
          <DialogDescription>（结果每行一条，看完点「知道了」关闭。）</DialogDescription>
        </DialogHeader>
        {error ? <p role="alert" className="text-sm text-danger-fg">{error}</p> : results ? (
          <div role="status" className="max-h-60 space-y-1 overflow-y-auto text-sm">
            <p>{actionLabel}完成：成功 {results.filter(item => item.success).length} 个，失败 {results.filter(item => !item.success).length} 个</p>
            {results.map(item => <p key={item.file.file_id}>{item.file.original_name}：{item.reason}</p>)}
          </div>
        ) : null}
        <DialogFooter>
          <Button size="sm" onClick={closeResult}>知道了</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
    <AlertDialog open={dialog !== null} onOpenChange={open => { if (!open) close(); }}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{dialog === "move" ? "移动到目录" : allowedCount ? "确定删除所选文件？" : "所选文件不能删除"}</AlertDialogTitle>
          <AlertDialogDescription>
            {dialog === "move" ? `将所选 ${snapshot.length} 个文件移动到当前分类、范围内的目录。没有权限的文件不会移动。`
              : `所选 ${snapshot.length} 个文件：将删除 ${allowedCount} 个，不能删除 ${plan.length - allowedCount} 个；将被拦截 ${plan.filter(item => item.referenced).length} 个（被能力引用或内容发布受管）。删除后标记为已删除，不再出现在默认列表中。确认时会再次检查权限和引用。`}
          </AlertDialogDescription>
        </AlertDialogHeader>
        {dialog === "move" ? <label className="text-sm">目标目录
          <select aria-label="目标目录" className="ml-2 rounded border p-2" value={target} disabled={working} onChange={event => setTarget(event.target.value)}>
            <option value="__root__">不放进目录（未归类）</option>
            {writableFolders.map(folder => <option key={folder.folder_id} value={folder.folder_id}>{folderLabel(folder)}</option>)}
          </select>
        </label> : <div className="max-h-48 overflow-y-auto text-sm">
          {snapshot.some(file=>file.source_channel==='chat_upload') && <p>所选对话附件删除后还会清理其临时检索内容。</p>}
          {plan.filter(item => !item.success).map(item => <p key={item.file.file_id}>{item.file.original_name}：{linkedReason(item)}</p>)}
        </div>}
        {dialog === "move" && sameFolder && <p role="status" className="text-sm text-muted-foreground">所选文件已在目标目录，无需移动。</p>}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={working} onClick={close}>{dialog === "delete" && !allowedCount ? "知道了" : "取消"}</AlertDialogCancel>
          {(dialog !== "delete" || allowedCount > 0) && <Button variant={dialog === "delete" ? "destructive" : "default"} disabled={working || (dialog === "move" && sameFolder)} onClick={() => void execute()}>
            {working ? "正在处理…" : dialog === "move" ? "确认移动" : `确认删除 ${allowedCount} 个文件`}
          </Button>}
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  </>;
}
