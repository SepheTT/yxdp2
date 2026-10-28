"use client";

/**
 * 资料库左侧「目录导航」文件树。
 *
 * 用户口径（2026-09-29）："曜智云那套（知识库详情页左栏分组树）的 UI 和交互都抄过来"。
 * 对照实现：`E:/A_Work/chocwell-yaozhiyun-platform/src/features/kb2-v1/components/Kb2V1FolderTree.tsx`。
 * 抄过来的点：
 *   1. GitHub octicons **实心双态**文件夹图标（只有"有子文件夹且已展开"才张开，空/折叠一律闭合）
 *   2. **文件数徽标 = 直属 + 子树递归**（空文件夹显示 0，等宽数字、淡色右对齐）
 *   3. 只有真有子节点才画折叠箭头（空文件夹连箭头都不占位）
 *   4. **行 hover 才出现**的重命名/删除；"新建"收在面板头部一个入口，**跟随当前选中节点**
 *   5. **行内**新建/重命名输入框：Enter 保存、Esc 取消、**失焦保存**（空名 = 取消，不留残框）
 *   6. **展开态持久化**（localStorage，按 mode 分区）
 *   7. **拖拽移动**：文件夹行可拖到别的文件夹/范围根；列表里的文件行也能拖进来
 *   8. 删除**级联**（后端 `?cascade=true`，软删除可恢复），确认弹窗如实写明
 *   9. 只读（canManage=false）纯浏览，没有任何写入口
 *
 * 本地有意差异（避免为了"像"而给出错信息或更差的默认）：
 *   - 我们的树有两类**虚拟根**（我的文件夹/系统知识库/全部文件），它们不是 `library_folders`
 *     的行，拿不到"根下直属文件数"，所以**虚拟根不显示数字徽标**（硬拼子树数会和文件列表口径不符）。
 *   - 展开态存的是**折叠集合**（默认全部展开）。曜智云存展开集合（默认折叠），第一次进来会看不到
 *     子文件夹；我们这里保留"默认展开"的旧行为，避免看起来像空的。
 *   - 模块自带的头部只有「目录 + 新建」（与曜智云一致，文案按用户口径 2026-09-29 从"分组"改成"目录"），
 *     原来树里那个「↻ 刷新」已去掉：
 *     任何写操作后都会静默刷新，页面上另有整表刷新入口。
 */

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ChevronRight, Loader2, Pencil, Plus, Trash2 } from "lucide-react";
import { cn } from "@/lib/utils";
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
import { toast } from "sonner";
import { useAuth } from "@/lib/auth-context";
import {
  LibraryFolder,
  createLibraryFolder,
  deleteLibraryFolder,
  getUserId,
  listLibraryFiles,
  listLibraryFolders,
  moveLibraryFolder,
  renameLibraryFolder,
} from "@/lib/api";

type Scope = "user" | "system";

type FolderTreeProps = {
  selectedFolderId: string | null;
  selectedScope: string | null;
  onSelect: (folderId: string | null, scope: string | null, ownerUserId?: string) => void;
  refreshKey?: number;
  mode?: "all" | "user_only" | "system_kb";
  /** 数据变更（新建/改名/删除/移动）后通知页面，页面据此刷新文件列表等 */
  onChanged?: () => void | Promise<void>;
  /** 列表里的文件被拖到某个文件夹或范围根：由页面负责移动文件并刷新列表 */
  onFileDrop?: (
    fileId: string,
    target: { folderId: string | null; scope: string | null },
  ) => void | Promise<void>;
  /** 2026-10-17：放在「目录」标题行下方、文件树上方的插槽（页面用它放知识库范围页签） */
  belowHeader?: ReactNode;
  /**
   * 2026-10-17：额外的"伪根"节点（如「药品说明书库」）—— 不是文件夹、不含子节点，
   * 只作为切换入口排在两个真实根下面。selected 由页面给。
   */
  extraRoot?: { key: string; label: string; selected?: boolean } | null;
  onSelectExtraRoot?: (key: string) => void;
};

/** 拖拽载荷 MIME（与文件列表行共用；带自己的前缀，避免接到外部任意拖拽） */
export const LIBRARY_DND_MIME = "application/x-yxdp2-library-dnd";

type DragPayload =
  | { kind: "folder"; folderId: string }
  | { kind: "file"; fileId: string; scope?: "system" | "user" };

type VirtualRoot = {
  key: string;
  label: string;
  scope: Scope | null;
  /** 能不能把东西拖到它上面（"全部文件"是叶子，不是放置目标） */
  droppable: boolean;
};

/** 正在新建：`parentId=null` 表示建在该 scope 的根下 */
type CreatingState = { parentId: string | null; scope: Scope } | null;

const STORAGE_KEY = "yxdp2-library-folder-tree-collapsed";

// GitHub octicons 实心文件夹（16 viewBox，fill currentColor）
const FOLDER_CLOSED_PATH =
  "M1.75 1A1.75 1.75 0 0 0 0 2.75v10.5C0 14.216.784 15 1.75 15h12.5A1.75 1.75 0 0 0 16 13.25v-8.5A1.75 1.75 0 0 0 14.25 3H7.5a.25.25 0 0 1-.2-.1l-.9-1.2C6.07 1.26 5.55 1 5 1H1.75Z";
const FOLDER_OPEN_PATH =
  "M.513 1.513A1.75 1.75 0 0 1 1.75 1h3.5c.55 0 1.07.26 1.4.7l.9 1.2a.25.25 0 0 0 .2.1H13a1 1 0 0 1 1 1v.5H2.75a.75.75 0 0 0 0 1.5h11.978a1 1 0 0 1 .994 1.117L15 13.25A1.75 1.75 0 0 1 13.25 15H1.75A1.75 1.75 0 0 1 0 13.25V2.75c0-.464.184-.91.513-1.237Z";

function FolderGlyph({ open }: { open: boolean }) {
  return (
    <svg
      viewBox="0 0 16 16"
      fill="currentColor"
      aria-hidden="true"
      /* 尺寸必须写 px：曜智云源里是 w-3.5/h-3.5（它 16px 根字号 = 14px），
         我们根字号 14px，同样的类名只有 12.25px —— 一律按它的实际像素给。
         用户口径（2026-09-29）："目录下，文件图标加大，字号减小" → 18 → 21px，
         随后"文件图标缩小" → 21 → 19px，"文件列表的文件夹图标小一点" → 19 → 17px
         （行文字仍是 13.5px、计数 11px、右侧箭头仍是 18px）。 */
      className="h-[17px] w-[17px] shrink-0 text-blue-500"
    >
      <path d={open ? FOLDER_OPEN_PATH : FOLDER_CLOSED_PATH} />
    </svg>
  );
}

/** 行的几何全部按曜智云源里的实际像素写死（它的类是 rem，我们根字号 14px 会整体缩水 12.5%）：
    rounded-lg→8px、px-1.5→6px、py-1→4px、gap-1→4px；选中/悬停配色也照它的 token 抄。
    特别注意：我们 tailwind.config 把 `rounded-lg` 重定义成 16px 了，直接抄类名会变成"圆胶囊"
    （行高 27px + 圆角 16px），这就是"看着是圆的"的根因。 */
const ROW_CLASS =
  "group flex items-center gap-[6px] rounded-[8px] px-[8px] py-[7px] text-[13.5px] cursor-pointer select-none transition-colors";
/* 选中/悬停底色不能写 `bg-primary/10`：我们 tailwind.config 里 primary 是 `var(--primary)`（十六进制），
   Tailwind 的 `/10` 透明度对 var() 颜色不生效（实测渲染成透明）。这里直接给"primary 10% 叠在白底上"
   的实际颜色（#1B5FE0 → #E8EFFC），观感与曜智云的 bg-primary/10 一致。 */
const ROW_SELECTED_CLASS = "bg-[#E8EFFC] font-medium text-foreground";
const ROW_IDLE_CLASS = "text-gray-700 hover:bg-gray-100/80";

/** 某文件夹的**子树**文件数（直属 + 全部后代；folders 是平铺全集） */
function subtreeFileCount(nodeId: string, folders: LibraryFolder[]): number {
  let total = 0;
  for (const child of folders) {
    if (child.parent_folder_id !== nodeId) continue;
    total += (child.file_count || 0) + subtreeFileCount(child.folder_id, folders);
  }
  return total;
}

export default function FolderTree({
  selectedFolderId,
  selectedScope,
  onSelect,
  refreshKey,
  mode = "all",
  onChanged,
  onFileDrop,
  belowHeader,
  extraRoot,
  onSelectExtraRoot,
}: FolderTreeProps) {
  const { user } = useAuth();
  const [folders, setFolders] = useState<LibraryFolder[]>([]);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [creating, setCreating] = useState<CreatingState>(null);
  const [newName, setNewName] = useState("");
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [dropTargetKey, setDropTargetKey] = useState<string | null>(null);
  const newInputRef = useRef<HTMLInputElement | null>(null);

  const currentUserId = getUserId();
  const canManage =
    mode === "system_kb" ? user?.role === "admin" : user?.role === "admin" || user?.role === "member";

  // ── 数据 ───────────────────────────────────────────────────────────
  /** silent=true：不置 loading（新建/改名/移动后的刷新，避免整树闪一下骨架） */
  const loadFolders = useCallback(
    async (options?: { silent?: boolean }) => {
      if (!options?.silent) setLoading(true);
      try {
        const res = await listLibraryFolders(
          mode === "user_only" ? "user" : mode === "system_kb" ? "system_kb" : undefined,
        );
        setFolders(res.folders);
      } catch (err) {
        const status = (err as { status?: number })?.status;
        toast.error(status === 403 ? "没有权限查看文件夹" : "加载文件夹失败");
      } finally {
        if (!options?.silent) setLoading(false);
      }
    },
    [mode],
  );

  useEffect(() => {
    void loadFolders();
  }, [loadFolders, refreshKey]);

  // ── 折叠态持久化（按 mode 分区；存"已折叠"，默认全展开）──────────
  // 2026-10-19 用户口径：知识库左栏的「公共知识库」**默认收起**（「我的知识库」仍默认展开）。
  // 只在第一次进这个 mode、本地没存过折叠态时套用默认值；用户自己折叠/展开过的照旧。
  useEffect(() => {
    const defaults: Record<string, boolean> =
      mode === "all" ? { "scope:system": true } : {};
    let init: Record<string, boolean> = { ...defaults };
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      const map = raw ? (JSON.parse(raw) as Record<string, string[]>) : {};
      if (Object.prototype.hasOwnProperty.call(map, mode)) {
        init = {};
        for (const id of map[mode] ?? []) init[id] = true;
      }
    } catch {
      init = { ...defaults };
    }
    setCollapsed(init);
  }, [mode]);

  const persistCollapsed = useCallback(
    (next: Record<string, boolean>) => {
      setCollapsed(next);
      try {
        const raw = localStorage.getItem(STORAGE_KEY);
        const map = raw ? (JSON.parse(raw) as Record<string, string[]>) : {};
        map[mode] = Object.keys(next).filter((id) => next[id]);
        localStorage.setItem(STORAGE_KEY, JSON.stringify(map));
      } catch {
        /* localStorage 不可用时静默 */
      }
    },
    [mode],
  );

  const toggleCollapsed = (key: string) => persistCollapsed({ ...collapsed, [key]: !collapsed[key] });

  const childrenOf = useCallback(
    (parentFolderId: string | null, scope: Scope) =>
      folders
        .filter((f) => f.parent_folder_id === parentFolderId && f.visibility_scope === scope)
        .sort(
          (a, b) => (a.sort_order || 0) - (b.sort_order || 0) || a.folder_name.localeCompare(b.folder_name),
        ),
    [folders],
  );

  const isWritableFolder = useCallback(
    (folder: LibraryFolder) =>
      !!canManage &&
      ((folder.visibility_scope === "system" && user?.role === "admin") ||
        (folder.visibility_scope === "user" && folder.owner_user_id === currentUserId)),
    [canManage, currentUserId, user?.role],
  );

  // ── 写操作 ─────────────────────────────────────────────────────────
  const refreshAfterMutation = useCallback(async () => {
    await loadFolders({ silent: true });
    await onChanged?.();
  }, [loadFolders, onChanged]);

  /** 新建：name 为空 = 取消（不留残框、不报错） */
  const doCreate = useCallback(
    async (state: NonNullable<CreatingState>) => {
      const name = newName.trim();
      if (busy) return;
      if (!name) {
        setCreating(null);
        setNewName("");
        return;
      }
      setBusy(true);
      try {
        await createLibraryFolder({
          folder_name: name,
          visibility_scope: state.scope,
          ...(state.parentId ? { parent_folder_id: state.parentId } : {}),
        });
        toast.success(`文件夹已创建：「${name}」`);
        setNewName("");
        setCreating(null);
        await refreshAfterMutation();
      } catch (e) {
        toast.error(e instanceof Error ? e.message : "创建失败");
      } finally {
        setBusy(false);
      }
    },
    [busy, newName, refreshAfterMutation],
  );

  const doRename = useCallback(
    async (folderId: string) => {
      const name = renameDraft.trim();
      if (busy) return;
      if (!name) {
        setRenamingId(null);
        return;
      }
      setBusy(true);
      try {
        await renameLibraryFolder(folderId, name);
        toast.success("已重命名");
        setRenamingId(null);
        await refreshAfterMutation();
      } catch (e) {
        toast.error(e instanceof Error ? e.message : "重命名失败");
      } finally {
        setBusy(false);
      }
    },
    [busy, refreshAfterMutation, renameDraft],
  );

  const doDeleteCascade = useCallback(
    async (folderId: string) => {
      if (busy) return;
      setBusy(true);
      try {
        const res = await deleteLibraryFolder(folderId, { cascade: true });
        toast.success(
          `已删除 ${res?.folders_deleted ?? 1} 个文件夹、${res?.files_deleted ?? 0} 个文件`,
        );
        setDeletingId(null);
        if (selectedFolderId === folderId) onSelect(null, null);
        await refreshAfterMutation();
      } catch (e) {
        toast.error(e instanceof Error ? e.message : "删除失败");
      } finally {
        setBusy(false);
      }
    },
    [busy, onSelect, refreshAfterMutation, selectedFolderId],
  );

  // ── 拖拽 ───────────────────────────────────────────────────────────
  const handleDrop = useCallback(
    async (e: React.DragEvent, target: { folderId: string | null; scope: Scope }) => {
      e.preventDefault();
      e.stopPropagation();
      setDropTargetKey(null);
      if (!canManage || busy) return;
      let payload: DragPayload | null = null;
      try {
        payload = JSON.parse(e.dataTransfer.getData(LIBRARY_DND_MIME) || "null");
      } catch {
        payload = null;
      }
      if (!payload?.kind) return;

      if (payload.kind === "folder") {
        if (payload.folderId === target.folderId) return;
        const dragged = folders.find((f) => f.folder_id === payload!.folderId);
        if (!dragged) return;
        if (dragged.visibility_scope !== target.scope) {
          toast.error("不能跨范围移动（个人文件夹 ↔ 系统知识库）");
          return;
        }
        setBusy(true);
        try {
          await moveLibraryFolder(payload.folderId, target.folderId);
          toast.success("已移动文件夹");
          if (target.folderId) persistCollapsed({ ...collapsed, [target.folderId]: false });
          await refreshAfterMutation();
        } catch (err) {
          const msg = err instanceof Error ? err.message : "移动失败";
          toast.error(
            msg.includes("FOLDER_MOVE_CYCLE") || msg.includes("FOLDER_MOVE_INTO_SELF")
              ? "不能把文件夹移到它自己或它的子文件夹里"
              : msg.includes("FOLDER_NAME_CONFLICT")
                ? "目标位置已有同名文件夹"
                : msg,
          );
        } finally {
          setBusy(false);
        }
        return;
      }

      if (payload.kind === "file" && onFileDrop) {
        // 文件也带 scope（由文件列表在 dragstart 时写入）：跨范围投放直接挡住，
        // 否则一个个人文件会被挂进系统知识库的文件夹里，两边口径就乱了。
        if (payload.scope && payload.scope !== target.scope) {
          toast.error("不能跨范围移动（个人文件 ↔ 系统知识库）");
          return;
        }
        try {
          await onFileDrop(payload.fileId, { folderId: target.folderId, scope: target.scope });
        } catch {
          /* 页面侧已 toast */
        }
      }
    },
    [busy, canManage, collapsed, folders, onFileDrop, persistCollapsed, refreshAfterMutation],
  );

  // ── 渲染 ───────────────────────────────────────────────────────────
  const virtualRoots: VirtualRoot[] = useMemo(() => {
    if (mode === "system_kb") {
      return [{ key: "scope:system", label: "系统知识库", scope: "system", droppable: true }];
    }
    if (mode === "user_only") {
      return [{ key: "scope:user", label: "我的文件夹", scope: "user", droppable: true }];
    }
    // 2026-10-17 用户口径：页签导航去掉，改成左栏两个根 ——「我的知识库」和「公共知识库」。
    // 2026-10-19 用户口径：把「公共知识库」挪到「我的知识库」上面。
    // 顺序同时决定默认选中：`isSelectedKey` 用 virtualRoots[0]，所以首屏默认落在公共知识库，
    // 与页面默认分类 system_knowledge_base 一致。
    return [
      { key: "scope:system", label: "公共知识库", scope: "system", droppable: true },
      { key: "scope:user", label: "我的知识库", scope: "user", droppable: true },
    ];
  }, [mode]);

  /**
   * 用户口径（2026-09-29）："根目录我的文件夹也要显示文件数量"。
   *
   * 虚拟根不是 `library_folders` 的行，拿不到"根下直属文件数"，所以这里向列表接口要一次
   * `page_size=1` 的 total。注意口径（实测 admin 账号，`_yxdp2-local/tmp/admin-root-probe.js`）：
   * **不带 folder_id = 该范围全部文件（含子文件夹）**（13），`folder_id=` 空串才是只根层（11），
   * 某个子文件夹 = 2 ⇒ 13 = 11 + 2。这跟文件列表在虚拟根下的行为完全一致（同一个请求形态），
   * 所以徽标直接用这个 total，不再叠加子树数。
   */
  const [rootFileTotals, setRootFileTotals] = useState<Record<string, number>>({});
  /**
   * 用户口径（2026-09-29）："目录 标题后面跟上共多少条，是全部的" —— 目录面板头部显示的
   * 是**整棵树当前范围的全部文件数**（含子文件夹；与根徽标的"只根层"口径不同，故意的）。
   * 同一批请求顺带取：每个虚拟根一次（只根层，给徽标）+ 当前模式整体一次（给头部）。
   */
  const [treeTotalAll, setTreeTotalAll] = useState(0);
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      const next: Record<string, number> = {};
      await Promise.all(
        virtualRoots.map(async (root) => {
          try {
            const res = await listLibraryFiles({
              category: "my_files",
              page: 1,
              page_size: 1,
              // 与列表同口径：虚拟根 = 只根层（folder_id="" 才是"仅 root"分支）
              folder_id: "",
              ...(root.scope ? { scope: root.scope } : {}),
            });
            next[root.key] = res.total;
          } catch {
            next[root.key] = 0;
          }
        }),
      );
      if (cancelled) return;
      setRootFileTotals(next);
      // 头部那条：不带 folder_id ⇒ 该模式整体（含子文件夹）
      const scopeForAll = mode === "system_kb" ? "system" : mode === "user_only" ? "user" : undefined;
      try {
        const all = await listLibraryFiles({
          category: "my_files",
          page: 1,
          page_size: 1,
          ...(scopeForAll ? { scope: scopeForAll } : {}),
        });
        if (!cancelled) setTreeTotalAll(all.total);
      } catch {
        if (!cancelled) setTreeTotalAll(0);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [virtualRoots, refreshKey, mode]);

  const isSelectedKey = (key: string) => {    if (selectedFolderId) return key === `folder:${selectedFolderId}`;
    if (selectedScope === "system") return key === "scope:system";
    if (selectedScope === "user") return key === "scope:user";
    return key === (virtualRoots[0]?.key ?? "all");
  };

  const handleKeySelect = (key: string) => {
    if (key === "all") {
      onSelect(null, null);
      return;
    }
    if (key === "scope:system") {
      onSelect(null, "system");
      return;
    }
    if (key === "scope:user") {
      onSelect(null, "user");
      return;
    }
    if (key.startsWith("folder:")) {
      const fid = key.slice("folder:".length);
      const folder = folders.find((f) => f.folder_id === fid);
      onSelect(fid, folder?.visibility_scope ?? null, folder?.owner_user_id);
    }
  };

  /**
   * 行内新建输入框（文件夹节点与虚拟根共用）。
   * 抽成函数是为了让 `scope` 在闭包里保持非空类型：直接在 JSX 里用 `root.scope` 时，
   * 外层的 `&& root.scope` 收窄进不了 onKeyDown/onBlur 这些回调（tsc 会报 Scope | null）。
   */
  const renderCreateInput = (state: NonNullable<CreatingState>, indent: number) => (
    <div className="py-[3px] pr-[4px]" style={{ paddingLeft: indent }}>
      <input
        ref={newInputRef}
        className="w-full min-w-0 rounded-[4px] border border-[#A4BFF3] px-[8px] py-[3px] text-[14px] outline-none"
        placeholder="新文件夹名称"
        value={newName}
        onChange={(e) => setNewName(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") void doCreate(state);
          if (e.key === "Escape") {
            setCreating(null);
            setNewName("");
          }
        }}
        onBlur={() => {
          // 有名字 = 创建；空名 = 取消新增（用户修正：不残留输入框）
          if (creating?.parentId === state.parentId && creating?.scope === state.scope) {
            if (newName.trim()) void doCreate(state);
            else {
              setCreating(null);
              setNewName("");
            }
          }
        }}
      />
    </div>
  );

  const renderNode = (folder: LibraryFolder, depth: number) => {
    const key = `folder:${folder.folder_id}`;
    const scope = folder.visibility_scope as Scope;
    const children = childrenOf(folder.folder_id, scope);
    const hasChildren = children.length > 0;
    const isOpen = !collapsed[key];
    const selected = isSelectedKey(key);
    const writable = isWritableFolder(folder);
    const isRenaming = renamingId === folder.folder_id;
    const isCreatingHere = creating?.parentId === folder.folder_id;
    const isDropTarget = dropTargetKey === key;
    const badge = (folder.file_count || 0) + subtreeFileCount(folder.folder_id, folders);

    return (
      <div key={key}>
        <div
          className={cn(
            ROW_CLASS,
            selected ? ROW_SELECTED_CLASS : ROW_IDLE_CLASS,
            isDropTarget && "bg-[#F2F6FE] ring-1 ring-[#769FEC]",
            writable && !busy && "cursor-grab active:cursor-grabbing",
          )}
          style={{ paddingLeft: 8 + depth * 18 }}
          onClick={() => handleKeySelect(key)}
          title={folder.folder_name}
          draggable={writable && !busy}
          onDragStart={(e) => {
            e.dataTransfer.setData(
              LIBRARY_DND_MIME,
              JSON.stringify({ kind: "folder", folderId: folder.folder_id }),
            );
            e.dataTransfer.effectAllowed = "move";
          }}
          onDragOver={(e) => {
            if (!canManage || busy) return;
            e.preventDefault();
            e.dataTransfer.dropEffect = "move";
            if (dropTargetKey !== key) setDropTargetKey(key);
          }}
          onDragLeave={(e) => {
            if (e.currentTarget === e.target && dropTargetKey === key) setDropTargetKey(null);
          }}
          onDrop={(e) => void handleDrop(e, { folderId: folder.folder_id, scope })}
        >
          {hasChildren ? (
            <button
              type="button"
              className="shrink-0 text-gray-400 hover:text-gray-600"
              onClick={(e) => {
                e.stopPropagation();
                toggleCollapsed(key);
              }}
              aria-label={isOpen ? "折叠" : "展开"}
            >
              <ChevronRight className={cn("h-[18px] w-[18px] transition-transform", isOpen && "rotate-90")} />
            </button>
          ) : (
            <span className="w-[18px] shrink-0" />
          )}
          <FolderGlyph open={hasChildren && isOpen} />
          <span className="min-w-0 flex-1 truncate">{folder.folder_name}</span>
          <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">{badge}</span>
          {writable && !busy ? (
            <span className="ml-1 hidden shrink-0 items-center group-hover:inline-flex">
              <button
                type="button"
                className="rounded-[4px] p-[2px] text-gray-400 hover:text-foreground"
                title="重命名"
                aria-label="重命名文件夹"
                onClick={(e) => {
                  e.stopPropagation();
                  setRenamingId(folder.folder_id);
                  setRenameDraft(folder.folder_name);
                  setCreating(null);
                }}
              >
                <Pencil className="h-[16px] w-[16px]" />
              </button>
              <button
                type="button"
                className="rounded-[4px] p-[2px] text-gray-400 hover:text-destructive"
                title="删除文件夹"
                aria-label="删除文件夹"
                onClick={(e) => {
                  e.stopPropagation();
                  setDeletingId(folder.folder_id);
                }}
              >
                <Trash2 className="h-[16px] w-[16px]" />
              </button>
            </span>
          ) : null}
        </div>

        {isRenaming ? (
          <div className="py-[3px] pr-[4px]" style={{ paddingLeft: 28 + depth * 18 }}>
            <input
              className="w-full min-w-0 rounded-[4px] border border-[#A4BFF3] px-[8px] py-[3px] text-[14px] outline-none"
              value={renameDraft}
              autoFocus
              onChange={(e) => setRenameDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") void doRename(folder.folder_id);
                if (e.key === "Escape") setRenamingId(null);
              }}
              onBlur={() => {
                if (renamingId === folder.folder_id) {
                  if (renameDraft.trim()) void doRename(folder.folder_id);
                  else setRenamingId(null);
                }
              }}
            />
          </div>
        ) : null}

        {isCreatingHere ? renderCreateInput({ parentId: folder.folder_id, scope }, 24 + depth * 14) : null}

        {hasChildren && isOpen ? children.map((child) => renderNode(child, depth + 1)) : null}
      </div>
    );
  };

  const deletingFolder = deletingId ? folders.find((f) => f.folder_id === deletingId) ?? null : null;

  return (
    <div className="folder-tree-container">
      <div className="flex shrink-0 items-center justify-between border-b border-gray-100 px-[12px] pb-[8px] pt-[12px]">
        {/* 用户口径（2026-09-29）："目录标题前面的图标删掉" —— 头部只剩「目录」+「＋新建」。
            随后"目录 标题后面跟上共多少条，是全部的" —— 标题右侧跟一条小字，数量是当前模式的**全部文件**
            （含子文件夹；与下面虚拟根徽标的"只根层"口径不同，这是用户明确要的）。 */}
        {/* items-baseline（用户口径 2026-09-29："目录后面的共多少条能不能居下"）：小字与「目录」
            按**基线**对齐，而不是居中对齐 —— 观感上就是"小字沉在大字右下角"。 */}
        <span className="flex items-baseline gap-[6px] text-[15px] font-bold text-foreground">
          {/* 用户口径（2026-09-29）："把分组两个字改成目录" —— 只改这两个字，图标/字号/位置不动。 */}
          目录
          <span className="text-[12px] font-normal text-[#7C8A9E]" data-testid="library-tree-total">
            共 {treeTotalAll} 条
          </span>
        </span>
        {canManage ? (
          // 用户口径（2026-09-29）："新建按钮字号和前面图标加大" —— 文字 12.5 → 14px、＋ 图标 16 → 19px。
          <button
            type="button"
            className="inline-flex items-center gap-[3px] text-[14px] text-primary hover:underline"
            title={selectedFolderId ? "在选中的文件夹下新建" : "在根目录新建文件夹"}
            onClick={() => {
              // 跟随当前选中节点：选了某个文件夹就在它下面建；没选（虚拟根）就建在该范围根下
              const parentFolder = selectedFolderId
                ? folders.find((f) => f.folder_id === selectedFolderId) ?? null
                : null;
              const scope: Scope =
                (parentFolder?.visibility_scope as Scope | undefined) ??
                (selectedScope === "system" || mode === "system_kb" ? "system" : "user");
              const rootKey = `scope:${scope}`;
              setCreating({ parentId: parentFolder?.folder_id ?? null, scope });
              setRenamingId(null);
              setNewName("");
              persistCollapsed({ ...collapsed, [rootKey]: false });
              if (parentFolder) persistCollapsed({ ...collapsed, [rootKey]: false, [`folder:${parentFolder.folder_id}`]: false });
              setTimeout(() => newInputRef.current?.focus(), 0);
            }}
          >
            <Plus className="h-[19px] w-[19px]" />新建
          </button>
        ) : null}
      </div>

      {/* 2026-10-17 用户口径：页面把「我的知识库 / 公共知识库」页签放在这里 ——
          目录标题（含"共 N 条"和「＋新建」）这一行的**下方**、文件树上方。 */}
      {belowHeader ? <div className="shrink-0 px-[12px] pb-[8px]">{belowHeader}</div> : null}

      {loading ? (
        <div className="flex flex-1 items-center justify-center py-[24px] text-muted-foreground">
          <Loader2 className="h-[16px] w-[16px] animate-spin" />
        </div>
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto p-[8px]">
          {virtualRoots.map((root) => {
            const rootKey = root.key;
            const selected = isSelectedKey(rootKey);
            const children = root.scope ? childrenOf(null, root.scope) : [];
            const hasChildren = children.length > 0;
            const isOpen = !collapsed[rootKey];
            const isCreatingHere =
              creating !== null && creating.parentId === null && root.scope !== null && creating.scope === root.scope;
            const isDropTarget = dropTargetKey === rootKey;
            return (
              <div key={rootKey}>
                <div
                  className={cn(
                    ROW_CLASS,
                    selected ? ROW_SELECTED_CLASS : ROW_IDLE_CLASS,
                    isDropTarget && "bg-[#F2F6FE] ring-1 ring-[#769FEC]",
                  )}
                  style={{ paddingLeft: 8 }}
                  onClick={() => handleKeySelect(rootKey)}
                  title={root.label}
                  onDragOver={(e) => {
                    if (!canManage || busy || !root.droppable) return;
                    e.preventDefault();
                    e.dataTransfer.dropEffect = "move";
                    if (dropTargetKey !== rootKey) setDropTargetKey(rootKey);
                  }}
                  onDragLeave={(e) => {
                    if (e.currentTarget === e.target && dropTargetKey === rootKey) setDropTargetKey(null);
                  }}
                  onDrop={(e) => {
                    if (!root.scope) return;
                    void handleDrop(e, { folderId: null, scope: root.scope });
                  }}
                >
                  {hasChildren ? (
                    <button
                      type="button"
                      className="shrink-0 text-gray-400 hover:text-gray-600"
                      onClick={(e) => {
                        e.stopPropagation();
                        toggleCollapsed(rootKey);
                      }}
                      aria-label={isOpen ? "折叠" : "展开"}
                    >
                      <ChevronRight className={cn("h-[18px] w-[18px] transition-transform", isOpen && "rotate-90")} />
                    </button>
                  ) : (
                    <span className="w-[18px] shrink-0" />
                  )}
                  <FolderGlyph open={hasChildren && isOpen} />
                  <span className="min-w-0 flex-1 truncate">{root.label}</span>
                  {/* 只取接口 total：列表接口在**不带 folder_id** 时返回的是"该范围全部文件（含子文件夹）"，
                      实测 admin 账号：不带 folder_id=13、folder_id 空=11、某个子文件夹=2 ⇒ 13 = 11 + 2。
                      所以这里不能再叠加子树数，否则会重复计数（第一版就是这么错的，已改）。 */}
                  <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">
                    {rootFileTotals[rootKey] ?? 0}
                  </span>
                </div>

                {isCreatingHere && root.scope ? renderCreateInput({ parentId: null, scope: root.scope }, 24) : null}

                {hasChildren && isOpen ? children.map((child) => renderNode(child, 1)) : null}
              </div>
            );
          })}
          {extraRoot ? (
            <div
              className={cn(ROW_CLASS, extraRoot.selected ? ROW_SELECTED_CLASS : ROW_IDLE_CLASS)}
              style={{ paddingLeft: 8 }}
              onClick={() => onSelectExtraRoot?.(extraRoot.key)}
              title={extraRoot.label}
              role="button"
              data-testid={`library-extra-root-${extraRoot.key}`}
            >
              <span className="w-[18px] shrink-0" />
              <FolderGlyph open={false} />
              <span className="min-w-0 flex-1 truncate">{extraRoot.label}</span>
            </div>
          ) : null}
        </div>
      )}

      <AlertDialog
        open={!!deletingId}
        onOpenChange={(open) => {
          if (!open) setDeletingId(null);
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>删除文件夹「{deletingFolder?.folder_name ?? ""}」？</AlertDialogTitle>
            <AlertDialogDescription>
              会级联删除该文件夹及其下所有子文件夹与文件（文件与文件夹都是软删除，可在库里恢复；含其中的切片/向量/原文件索引）。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busy}>取消</AlertDialogCancel>
            <AlertDialogAction
              disabled={busy}
              className="bg-destructive text-white hover:bg-destructive/90"
              onClick={() => {
                if (deletingId) void doDeleteCascade(deletingId);
              }}
            >
              {busy ? <Loader2 className="h-[14px] w-[14px] animate-spin" /> : null}确认删除
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
