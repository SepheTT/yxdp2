"use client";

/**
 * 文件行「操作」列（用户口径 2026-09-29："能不能复刻这个 UI 的目录和文件板块，只复刻有的功能"）。
 *
 * 参考稿的表格最后一列是行内「⋮ 操作」。这里把**我们已经有的**文件操作接到这一列上：
 * 预览原文 / 下载原文件 / 重命名 / 移动到文件夹（改为"可拖拽至文件夹内移动"提示）/ 使用 MinerU 精确重建 /
 * 文档知识（动态标签，走页面已有的那条流程）/ 删除。
 *
 * 口径与 `FileDetailPanel` 完全一致 —— 用的是同一批 helper（availabilityBadge /
 * canRebuildWithMinerU）和同一批接口，
 * 所以行内菜单与详情面板不会对同一个文件给出不同结论。面板仍是完整详情视图（窄屏 Sheet），
 * 这里只是把最常用的动作放回列表行。
 *
 * 刻意不引入 `useAuth()`：角色由页面按 props 传进来 —— FileTable 是纯展示组件，现有 DOM 测试
 * 都不带 AuthProvider 直接渲染（与 `canDragFiles` 同一约定）。
 */

import { useEffect, useState } from "react";
import {
  Download,
  Eye,
  FolderInput,
  Info,
  Loader2,
  MoreVertical,
  Pencil,
  Sparkles,
  Trash2,
} from "lucide-react";

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { LibraryFilePreviewDialog } from "@/components/library/LibraryFilePreviewDialog";
import { canRebuildWithMinerU } from "@/lib/document-availability";
import {
  deleteLibraryFile,
  downloadLibraryFile,
  getFileReferences,
  getLibraryMineruReadiness,
  getUserId,
  patchLibraryFile,
  reprocessLibraryFile,
} from "@/lib/api";
import type {
  FileReferences,
  LibraryFile,
  LibraryMineruReadiness,
} from "@/lib/api";
import { toast } from "sonner";

/** Source formats the document pipeline can parse（与详情面板同一份口径）。 */

/**
 * 用户口径（2026-09-29）："点击重命名，关闭弹窗后，页面卡住"。
 *
 * 根因：从 `DropdownMenu` 的 item 里**同步**打开 Dialog/AlertDialog —— 菜单关闭时 Radix 会把
 * `pointer-events: none` 留在 `<body>` 上，跟弹窗自己的滚动/指针锁互相顶掉，
 * 结果关掉弹窗后整页点不动。实测（`_yxdp2-local/tmp/rename-freeze-probe.js`）：
 * 关闭重命名弹窗后 `document.body.style.pointerEvents === "none"`，再点 ⋮ 触发器毫无反应。
 *
 * 修法：把"打开弹窗"推到下一个 tick，等菜单那次 cleanup 跑完再开。预览、重命名、删除三处同病同治。
 */
function openAfterMenuCleanup(open: () => void) {
  window.setTimeout(open, 0);
}

type Props = {
  file: LibraryFile;
  /** admin 才能删、才能用 MinerU 精确重建。 */
  isAdmin: boolean;
  /** admin/member 才可能写文件（还要是自己名下 / 系统文件才轮得到 admin）。 */
  canManage: boolean;
  /** 任何写操作成功后让页面刷新列表。 */
  onChanged: () => void;
  /**
   * 打开完整的「文件详情」面板（用户口径 2026-09-30："平板模式下，点击文件列表，
   * 左侧会弹出面板（这个弹窗不是禁用了吗）……应该弹一个新的窗，参考曜智云切片预览"）。
   *
   * 窄屏点文件行不再自动弹详情面板（改为右滑出原文切片预览），于是归档 / 索引诊断 /
   * 开始文档整理这几个只在详情面板里的动作就只剩这一个入口了；桌面端同理（右栏早先已按
   * 用户要求删除）。不传就整条菜单项不渲染。
   */
  onOpenDetail?: (file: LibraryFile) => void;
};

export function LibraryFileRowActions({
  file,
  isAdmin,
  canManage,
  onChanged,
  onOpenDetail,
}: Props) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [refs, setRefs] = useState<FileReferences | null>(null);
  const [mineruReadiness, setMineruReadiness] = useState<LibraryMineruReadiness | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [renameOpen, setRenameOpen] = useState(false);
  const [newName, setNewName] = useState(file.original_name);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  // ── 判定（逐条照抄详情面板的口径） ────────────────────────────────────
  const canWriteFile = file.visibility_scope === "system"
    ? isAdmin
    : canManage && file.owner_user_id === getUserId();
  const sourceFileAvailable = !(file.stored_file_exists === false || !!file.stored_file_error);
  /** 用户口径（2026-09-29）："把重建索引库删了" —— 菜单里原来那条「重建资料库索引」
      （以及它专用的 supportsReprocess 判定）整条删除，只保留「使用 MinerU 精确重建」。 */
  const isLibraryPdf = file.original_name.toLowerCase().endsWith(".pdf")
    && ["library_upload", "system_kb_upload", "kb_upload", "kb_submission"].includes(file.source_channel || "");
  const supportsMineruRebuild =
    isAdmin
    && canWriteFile
    && canRebuildWithMinerU(file, {
      isLibraryPdf,
      readinessSatisfied: mineruReadiness?.ready === true,
    });
  const hasDocumentKnowledge = (refs?.document_knowledge_count ?? 0) > 0;
  const nonCascadeNotice = hasDocumentKnowledge
    ? "这里只影响资料库中的文件记录，不会删除或停用已经建立的文档知识、原文问答和历史问答。"
    : "";

  // 菜单打开时才拉引用 /（管理员的）MinerU 就绪度：每页 N 行不各发一轮请求。
  // （原来这里还拉目录列表给"移动到文件夹"弹窗用，改成拖拽提示后不再需要。）
  useEffect(() => {
    if (!menuOpen) return;
    let cancelled = false;
    void getFileReferences(file.file_id)
      .then((r) => { if (!cancelled) setRefs(r); })
      .catch(() => { if (!cancelled) setRefs(null); });
    if (isAdmin) {
      void getLibraryMineruReadiness()
        .then((r) => { if (!cancelled) setMineruReadiness(r); })
        .catch(() => { if (!cancelled) setMineruReadiness(null); });
    }
    return () => { cancelled = true; };
  }, [menuOpen, file.file_id, isAdmin]);

  // ── 动作（与详情面板同一批接口，只是入口挪到行内） ─────────────────────
  async function handleDownload() {
    setBusy("download");
    try {
      await downloadLibraryFile(file.file_id, file.original_name);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "下载失败");
    } finally {
      setBusy(null);
    }
  }

  async function handleRename() {
    const name = newName.trim();
    if (!name) return;
    setBusy("rename");
    try {
      await patchLibraryFile(file.file_id, { display_name: name });
      toast.success("已重命名");
      setRenameOpen(false);
      onChanged();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "重命名失败");
    } finally {
      setBusy(null);
    }
  }

  /** 只服务「使用 MinerU 精确重建」；原来"无策略=重建资料库索引"的分支已随那条菜单项删除。 */
  async function handleReprocess(strategy: "mineru_table_first") {
    setBusy("mineru");
    try {
      await reprocessLibraryFile(file.file_id, { targetParseStrategy: strategy });
      toast.success("已创建 MinerU 精确重建任务");
      onChanged();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "操作失败");
    } finally {
      setBusy(null);
    }
  }

  async function handleDelete() {
    setBusy("delete");
    try {
      await deleteLibraryFile(file.file_id);
      toast.success("已删除");
      setDeleteOpen(false);
      onChanged();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "删除失败");
    } finally {
      setBusy(null);
    }
  }

  const trigger = (
    <Button
      variant="ghost"
      size="icon"
      className="h-7 w-7 shrink-0 text-muted-foreground"
      aria-label={`操作 ${file.original_name}`}
      data-testid={`library-file-actions-${file.file_id}`}
      onClick={(e) => e.stopPropagation()}
    >
      <MoreVertical className="size-4" />
    </Button>
  );

  return (
    <>
      <DropdownMenu open={menuOpen} onOpenChange={setMenuOpen}>
        {/* 行本身可点（选中文件），菜单触发器不能再把点击冒泡上去。 */}
        <DropdownMenuTrigger asChild>
          <span onClick={(e) => e.stopPropagation()}>{trigger}</span>
        </DropdownMenuTrigger>
        {/* 这一层必须停掉 React 冒泡（2026-10-07 实测修）：菜单内容走 Radix 的 portal，**DOM 上
            已经不在行内**，但 React 的 portal 事件仍沿"React 组件树"冒泡 —— DropdownMenuContent
            在 React 树里还是这一行的子节点，于是点任何菜单项都会触发行的 `onClick={onSelectFile}`，
            把"删除 / 重命名 / 预览"误当成"点行选中"，一起弹出「分段预览」。
            实测（`_yxdp2-local/tmp/lib-event-probe.cjs`）：点「删除」时全部事件 target 都是
            div[library-file-action-delete]、row=-（DOM 从未碰到行），但结果 preview=1 且该行被选中
            —— 证明冒泡只发生在 React 层。这里 stopPropagation 掉的正是这条路。 */}
        <DropdownMenuContent
          align="end"
          className="w-48"
          aria-label="文件操作"
          onClick={(event) => event.stopPropagation()}
        >
          <DropdownMenuItem
            disabled={!sourceFileAvailable}
            onSelect={() => openAfterMenuCleanup(() => setPreviewOpen(true))}
            data-testid="library-file-action-preview"
          >
            <Eye className="mr-2 size-4" />
            预览原文
          </DropdownMenuItem>
          {onOpenDetail ? (
            <DropdownMenuItem
              onSelect={() => openAfterMenuCleanup(() => onOpenDetail(file))}
              data-testid="library-file-action-detail"
            >
              <Info className="mr-2 size-4" />
              文件详情
            </DropdownMenuItem>
          ) : null}
          <DropdownMenuItem
            disabled={!sourceFileAvailable || busy === "download"}
            onSelect={() => void handleDownload()}
            data-testid="library-file-action-download"
          >
            <Download className="mr-2 size-4" />
            下载原文件
          </DropdownMenuItem>

          {/* 用户口径（2026-09-29）："开始整理文档也删了" —— 原来那条「开始文档整理 / 打开文档知识 /
              恢复原文」（走页面 handleOpenDocumentKnowledge 的文档知识入口）整块删除。 */}

          {canWriteFile ? (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={() => openAfterMenuCleanup(() => { setNewName(file.original_name); setRenameOpen(true); })}>
                <Pencil className="mr-2 size-4" />
                重命名
              </DropdownMenuItem>
              {/* 用户口径（2026-09-29）："点击移动到文件夹的时候换成提示，可拖拽至文件夹内移动"
                  —— 原来的"选文件夹"弹窗整块删掉，改成一条提示；真正的移动是**把文件行拖到左侧目录树**
                  （FileTable 行 draggable + FolderTree 接收 drop，PATCH folder_id 由页面处理）。 */}
              <DropdownMenuItem
                onSelect={() => toast.info("请拖拽至文件夹内")}
                data-testid="library-file-action-move-hint"
              >
                <FolderInput className="mr-2 size-4" />
                移动到文件夹
              </DropdownMenuItem>
            </>
          ) : null}

          {canWriteFile && supportsMineruRebuild ? (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem
                disabled={busy === "mineru"}
                onSelect={() => void handleReprocess("mineru_table_first")}
                data-testid="library-file-action-mineru"
              >
                <Sparkles className="mr-2 size-4" />
                使用 MinerU 精确重建
              </DropdownMenuItem>
            </>
          ) : null}

          {canWriteFile && file.lifecycle_status !== "deleted" ? (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem
                className="text-danger-fg focus:text-danger-fg"
                onSelect={() => openAfterMenuCleanup(() => setDeleteOpen(true))}
                data-testid="library-file-action-delete"
              >
                <Trash2 className="mr-2 size-4" />
                删除
              </DropdownMenuItem>
            </>
          ) : null}
        </DropdownMenuContent>
      </DropdownMenu>

      {/* 预览/重命名/删除三个弹层都 portal 到 body，但 React 事件仍沿「组件树」冒泡回本行的 onClick，
          于是点确认框里的「取消」会重新选中该行、再把预览弹出来（_yxdp2-local/tmp/lib-delete-repro.cjs
          第 ④ 步实测）。这里在弹层外层统一拦住冒泡；以后新增弹层请放进这个 div 内。
          （内部缩进未随之改动，刻意保持最小 diff。） */}
      <div onClick={(event) => event.stopPropagation()}>
        <LibraryFilePreviewDialog open={previewOpen} onOpenChange={setPreviewOpen} file={file} />

      <Dialog open={renameOpen} onOpenChange={setRenameOpen}>
        <DialogContent className="max-w-[420px]">
          <DialogHeader>
            <DialogTitle>重命名</DialogTitle>
          </DialogHeader>
          <Input
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") void handleRename(); }}
            data-testid="library-file-rename-input"
          />
          <DialogFooter>
            <Button variant="outline" onClick={() => setRenameOpen(false)}>取消</Button>
            <Button disabled={busy === "rename" || !newName.trim()} onClick={() => void handleRename()}>
              {busy === "rename" ? <Loader2 className="mr-2 size-4 animate-spin" /> : null}
              保存
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <AlertDialog open={deleteOpen} onOpenChange={setDeleteOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>确定删除此文件？</AlertDialogTitle>
            <AlertDialogDescription>
              删除后文件将被标记为已删除。当前引用：技能 {refs?.skill_count ?? 0}、对话 {refs?.chat_count ?? 0}、
              分析 {refs?.review_count ?? 0}、文档知识 {refs?.document_knowledge_count ?? 0}。{nonCascadeNotice}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction
              className="bg-destructive text-destructive-foreground hover:bg-danger-fg"
              onClick={() => void handleDelete()}
            >
              删除
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      </div>
    </>
  );
}
