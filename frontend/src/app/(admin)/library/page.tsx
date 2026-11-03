"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { FolderKanban, RotateCw, Upload as UploadIcon } from "lucide-react";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { ProductMobileNavTrigger } from "@/components/layout/product-mobile-nav-trigger";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import FolderTree from "@/components/library/FolderTree";
import { LibraryFileRowActions } from "@/components/library/LibraryFileRowActions";
import DuplicateFileManagerDialog from "@/components/library/DuplicateFileManagerDialog";
import FileTable from "@/components/library/FileTable";
import { LibrarySlicePreviewPanel } from "@/components/library/LibrarySlicePreviewPanel";
import FileDetailPanel from "@/components/library/FileDetailPanel";
import LabelLibraryBrowser, { LabelLibraryTab, useLabelLibraryPackage } from "@/components/library/LabelLibraryBrowser";
import { StorageIntegrityManagerDialog } from "@/components/library/StorageIntegrityManagerDialog";
import UploadDialog from "@/components/library/UploadDialog";
import { LibraryDocumentOrganizationDialog } from "@/components/document-distillation/LibraryDocumentOrganizationDialog";
import { LibraryManagementMenu } from "./LibraryManagementMenu";
import { DOCUMENT_TYPES } from "@/lib/document-types";
import type { LibraryDocumentProjection, LibraryFile, LibraryFileCategory } from "@/lib/api";
import {
  ApiRequestError,
  createLibraryDocumentChatSession,
  getFeatureFlags,
  getLibraryFile,
  getUserId,
  patchLibraryFile,
  recoverDocumentKnowledgeFromLibraryFile,
  type DocumentTargetActivitySummary,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { toast } from "sonner";
import {
  buildDocumentWorkbenchDocumentUrl,
  resolveDocumentKnowledgeNavigation,
  type DocumentKnowledgeFileAction,
} from "@/lib/document-distillation-workbench";
import type { FileReferences } from "@/lib/api";
import type { LibraryDocumentKnowledgeCell } from "@/lib/library-document-knowledge-column";
import { getFileCategory } from "@/lib/library-file-navigation";
import "./library.css";

/** 普通个人目录下的常规说明文案（用户口径 2026-09-29：这句副标题不显示；异常提示仍显示）。 */
const LIBRARY_UPLOAD_HINT = "可以直接上传文件到当前目录，支持多种格式文档的管理与检索。";

export default function LibraryPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const searchParamString = searchParams.toString();
  const { user } = useAuth();
  const canManage = user?.role === "admin" || user?.role === "member";
  const isAdmin = user?.role === "admin";
  const labelPackage = useLabelLibraryPackage(canManage);
  const [isLabelTab, setIsLabelTab] = useState(false);
  const [systemKbEnabled, setSystemKbEnabled] = useState(false);
  const [featureFlagsLoaded, setFeatureFlagsLoaded] = useState(false);
  const initialQuery = searchParams.get("q") ?? "";  // 文档知识任务's empty state links here with `?document_knowledge=available`.
  // Without reading it the user would land on the full file list and see none
  // of the completed documents they were sent to find.
  const initialDocumentKnowledge = searchParams.get("document_knowledge");
  /**
   * 文件类型深链（新建对话页四张卡：搜指南/搜药品/搜法规/搜专家共识 → `?doc_type=…`）。
   * 只认白名单里的值：URL 是用户可改的，把任意串塞进筛选栏会让后端收到非法 doc_type
   * （列表接口对 doc_type 不做校验，会安静地返回空列表，看起来像"库是空的"）。
   */
  const docTypeParam = searchParams.get("doc_type");
  const initialDocType = DOCUMENT_TYPES.some(t => t.value === docTypeParam) ? docTypeParam! : undefined;
  const [activeCategory, setActiveCategory] = useState<LibraryFileCategory>(
    // 2026-10-17 用户口径：知识库页面只展示"知识库的东西"（系统知识库 / 药品说明书库）。
    // 个人草稿区（我的文件 / 对话附件 / AI 生成）不再是入口 —— 深链也不再接受。
    "system_knowledge_base",
  );
  const [selectedFolderId, setSelectedFolderId] = useState<string | null>(searchParams.get("folder_id"));
  const [selectedScope, setSelectedScope] = useState<string | null>("system");
  const [selectedFolderOwner, setSelectedFolderOwner] = useState<string | undefined>(undefined);
  const [selectedFile, setSelectedFileState] = useState<LibraryFile | null>(null);
  const [selectedDocumentProjection, setSelectedDocumentProjection] = useState<LibraryDocumentProjection | null>(null);
  const [selectedProjectionState, setSelectedProjectionState] = useState({ loading: false, failed: false });
  const [refreshKey, setRefreshKey] = useState(0);
  /** 文件列表总数（FileTable 回调上来，显示在面板标题旁）。 */
  const [libraryTotal, setLibraryTotal] = useState(0);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [duplicateManagerOpen, setDuplicateManagerOpen] = useState(false);
  const [storageManagerOpen, setStorageManagerOpen] = useState(false);
  const [directoryOpen, setDirectoryOpen] = useState(false);
  // First-time creation only: the compact 开始文档整理 form. Recovery of an
  // existing document never opens it.
  const [organizeFileId, setOrganizeFileId] = useState<string | null>(null);
  // 原文 recoveries in flight, and their failures, both keyed by file_id. A
  // single "is something recovering" flag would either block a second file's
  // recovery outright or show the wrong file as busy; a response that lands
  // after the user moved on may update neither the current file nor the route.
  const [recoveringFileIds, setRecoveringFileIds] = useState<string[]>([]);
  const [recoveryErrors, setRecoveryErrors] = useState<Record<string, string>>({});
  // Synchronous guard, also per file: a second click lands before React
  // re-renders the disabled action, and two POSTs for one intent is exactly what
  // the files-row lock exists to make expensive.
  const recoveryInFlight = useRef<Set<string>>(new Set());
  // The *current* selection, readable from an async continuation. The handler's
  // own closure holds the file the click started on, which is the other half of
  // the comparison.
  const selectedFileIdRef = useRef<string | null>(null);
  /**
   * The one way the selection changes.
   *
   * The ref is updated in the same synchronous call, not from an effect: an
   * effect-synced ref is a commit behind, and a response that lands in that gap
   * still believes the user is on the file they just left — which is how a
   * finished recovery drags the page away from the list the user went back to.
   * `setSelectedFileState` is used directly only where the *same* file's detail
   * is refreshed, which does not change the selected id.
   */
  const selectFile = useCallback((next: LibraryFile | null) => {
    const nextId = next?.file_id ?? null;
    const changedFile = selectedFileIdRef.current !== nextId;
    selectedFileIdRef.current = nextId;
    setSelectedFileState(next);
    setSelectedDocumentProjection(null);
    setSelectedProjectionState({ loading: false, failed: false });
    /**
     * 换了一份文件就把「文件详情」面板关掉：那个面板渲染的是**上一份文件**的内容，
     * 而它是模态的 —— 用户没法在它开着时点别的行，但「改筛选 / 改 URL / 深链切换文件」
     * 都会走到这里，于是面板会继续显示旧文件（实测：切到 file-2 后面板里还是 file-1，
     * 连按钮的 pending 状态也是 file-1 的）。
     * 只置 `detailOpen=false`、**不清 detailFile**：退场动画还要靠它渲染那 220ms
     * （与 previewFile 同一套策略）。
     */
    if (changedFile) setDetailOpen(false);
  }, []);
  // Unfinished-task counts, delivered by the *same* projection response the file
  // table already requested. A second workbench scan per page load was the price
  // of the old standalone activity request.
  const [taskActivity, setTaskActivity] = useState<DocumentTargetActivitySummary | null>(null);
  const [fileEntryNotice, setFileEntryNotice] = useState("");
  const [fileEntryFailed, setFileEntryFailed] = useState(false);
  const [fileEntryRetry, setFileEntryRetry] = useState(0);
  const fileEntryRequest = useRef(0);
  const [openingChat, setOpeningChat] = useState(false);
  /**
   * 用户口径（2026-09-30）："平板模式下，点击文件列表，左侧会弹出面板（这个弹窗不是禁用了吗），
   * 点击文件列表，应该弹一个新的窗，参考曜智云切片预览"。
   *
   * 所以窄屏点文件行改成右滑出「文档内容（原文/切片）」预览，详情面板不再自动弹；
   * 详情面板（归档 / 索引诊断 / 开始文档整理 / 文档知识）改为行尾 ⋮ 里显式打开 ——
   * 否则这几个动作在窄屏和桌面端就一个入口都没有了。
   */
  const [detailFile, setDetailFile] = useState<LibraryFile | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  /**
   * 切片预览面板：**必须保持挂载**（只切 open），否则"退场动画"根本播不出来 ——
   * 用户口径（2026-09-30）："点击遮罩层，弹窗要有收回去的动作，关闭也一样"。
   * 之前写的是 `{selectedFile ? <面板/> : null}`：点遮罩那一刻父组件就把面板卸载了，
   * Radix 的 Presence 压根没机会进入 data-state="closed" 那一帧（实测：data-state 属性
   * 从未变成 closed，节点 61ms 就被移除）。
   * 现在用 previewFile 记住"最近一次打开的是哪份文件"给面板渲染用，open 由
   * "当前选中是否就是这份文件"决定，关闭时面板留在树上播完 220ms 滑出再消失。
   */
  const [previewFile, setPreviewFile] = useState<LibraryFile | null>(null);
  useEffect(() => {
    if (selectedFile) setPreviewFile(selectedFile);
  }, [selectedFile]);

  useEffect(() => {
    const params = new URLSearchParams(searchParamString);
    const nextCategory = params.get("category");
    setIsLabelTab(false);
    const nextScope = params.get("scope");
    setActiveCategory(
      nextCategory === "chat_attachments" || nextCategory === "ai_generated" || nextCategory === "system_knowledge_base"
        ? nextCategory
        : "my_files",
    );
    setSelectedScope(nextScope === "system" ? "system" : "user");
    setSelectedFolderId(params.get("folder_id"));
    setSelectedFolderOwner(undefined);
    selectFile(null);
    setFileEntryNotice("");
    setFileEntryFailed(false);
  }, [searchParamString]);

  // Resolve the exact readable search/return target via the detail ACL, even
  // when the personal list excludes its owner or a legacy shared KB source.
  useEffect(() => {
    const params = new URLSearchParams(searchParamString);
    const fileId = (params.get("file_id") || "").trim();
    if (!fileId) return;
    let cancelled = false;
    const request = ++fileEntryRequest.current;
    void getLibraryFile(fileId)
      .then((detail) => {
        if (cancelled || request !== fileEntryRequest.current) return;
        setFileEntryNotice(""); setFileEntryFailed(false);
        const category = getFileCategory(detail);
        setActiveCategory(category);
        setSelectedFolderId(null);
        setSelectedFolderOwner(undefined);
        setSelectedScope(category === "system_knowledge_base" ? "system" : category === "my_files" ? "user" : null);
        selectFile(detail);
        if (detail.owner_user_id !== getUserId() && category !== "system_knowledge_base") {
          setFileEntryNotice("已打开搜索命中的可读文件。该文件由他人上传，不在你的个人文件列表中。");
        }
      })
      .catch(() => {
        if (!cancelled && request === fileEntryRequest.current) {
          setFileEntryFailed(true);
          setFileEntryNotice("打开目标文件失败，文件可能已删除、权限已变化或网络异常。请重新搜索或重试。");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [searchParamString, fileEntryRetry]);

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
    // 系统知识库没开时不再回落到「我的文件」—— 那几个个人草稿区页签已经不在页面上了
    // （2026-10-17 用户口径：知识库页面只展示知识库内容）。
    if (new URLSearchParams(searchParamString).get("file_id")) {
      setFileEntryFailed(false);
      setFileEntryNotice("系统知识库入口未启用，当前无法打开此分类的文件。请联系管理员。");
    }
  }, [activeCategory, featureFlagsLoaded, systemKbEnabled, searchParamString]);

  /**
   * 2026-10-17 用户口径："关用户什么事" —— 「我的文件 / 对话附件 / AI 生成」是个人草稿区，
   * 只有能管理文件的人（管理员 / 可管理角色）需要看；业务用户上来只该看到共享知识
   * （系统知识库 / 药品说明书库）。所以这里把非管理角色强制落到系统知识库，
   * 页签行也只给管理角色渲染（见下方 TabsList）。
   */
  useEffect(() => {
    if (!user || canManage) return;
    if (activeCategory === "my_files" || activeCategory === "chat_attachments" || activeCategory === "ai_generated") {
      setActiveCategory("system_knowledge_base");
      setSelectedScope("system");
      setSelectedFolderId(null);
      setSelectedFolderOwner(undefined);
      selectFile(null);
    }
  }, [user, canManage, activeCategory]);

  // Breakpoint detection via proper effect + listener.
  //
  // 1100px, not 1280: the reference layout keeps all three panes at 1280, and
  // collapsing the detail there would drop half the page's meaning. Below 1100
  // the directory and the detail become sheets so nothing becomes unreachable.
  const [isCompact, setIsCompact] = useState(false);
  const [isNarrow, setIsNarrow] = useState(false);
  useEffect(() => {
    const narrowQuery = window.matchMedia("(max-width: 767px)");
    const compactQuery = window.matchMedia("(max-width: 1099px)");
    function sync() {
      setIsNarrow(narrowQuery.matches);
      setIsCompact(compactQuery.matches);
    }
    sync();
    narrowQuery.addEventListener("change", sync);
    compactQuery.addEventListener("change", sync);
    return () => {
      narrowQuery.removeEventListener("change", sync);
      compactQuery.removeEventListener("change", sync);
    };
  }, []);

  useEffect(() => {
    if (!isAdmin) setTaskActivity(null);
  }, [isAdmin]);

  function handleFolderSelect(folderId: string | null, scope: string | null, ownerUserId?: string) {
    fileEntryRequest.current += 1;
    setSelectedFolderId(folderId);
    setSelectedScope(scope);
    setSelectedFolderOwner(ownerUserId);
    // 2026-10-17：页签导航去掉后，「我的知识库 / 公共知识库」由左栏选中的根决定，
    // 这里把 scope 同步到分类（上传范围、空态文案都跟着它走）。
    if (scope === "system") setActiveCategory("system_knowledge_base");
    else if (scope === "user") setActiveCategory("my_files");
    setIsLabelTab(false);
    selectFile(null);
  }

  const refreshSelectedFile = useCallback((next: LibraryFile) => {
    setSelectedFileState((current) => current?.file_id === next.file_id
      ? { ...current, ...next } : current);
  }, []);

  /**
   * 用户口径（2026-10-12）："文档知识的标签可不可以放到点开后的切片预览的对比原文的左边"。
   * 那枚标签（「可问答，需核对」这类胶囊）是 FileTable 按行算出来的，页面这边没有这份数据，
   * 所以让 FileTable 在选中行时把它一起交出来；带上 file_id，避免深链选中别的文件时显示上一枚。
   */
  const [previewKnowledgeCell, setPreviewKnowledgeCell] = useState<{ fileId: string; cell: LibraryDocumentKnowledgeCell } | null>(null);

  function handleFileSelect(file: LibraryFile, knowledgeCell?: LibraryDocumentKnowledgeCell) {
    setPreviewKnowledgeCell(knowledgeCell ? { fileId: file.file_id, cell: knowledgeCell } : null);
    /* 上游 2026-10-13（入口审计）：每次换文件都推进这张票，迟到的旧文件请求据此作废。 */
    fileEntryRequest.current += 1;
    selectFile(file);
  }

  useEffect(() => {
    const fileId = selectedFile?.file_id;
    if (!fileId) return;
    let cancelled = false;
    void getLibraryFile(fileId)
      .then((detail) => {
        if (cancelled) return;
        // Same file, fuller record: the selected id does not change.
        setSelectedFileState((current) => (current?.file_id === fileId ? detail : current));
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
    if (nav.kind === "recover_file_source") {
      // The document already exists; asking for a title and an authority again
      // would describe creating a second one.
      void handleRecoverFileSource(selectedFile.file_id, selectedFile.original_name, nav.documentId);
      return;
    }
    // First-time creation is the only case that may ask the user for anything.
    setOrganizeFileId(selectedFile.file_id);
  }

  /**
   * 恢复文档知识处理 for a document whose run left nothing to retry: the
   * file-scoped idempotent intake, verified to have landed on the *original*
   * document before anything navigates.
   */
  async function handleRecoverFileSource(
    fileId: string,
    originalName: string,
    expectedDocumentId: string,
  ) {
    if (recoveryInFlight.current.has(fileId)) return;
    recoveryInFlight.current.add(fileId);
    setRecoveringFileIds((current) => (current.includes(fileId) ? current : [...current, fileId]));
    setRecoveryErrors((current) => {
      if (!(fileId in current)) return current;
      const next = { ...current };
      delete next[fileId];
      return next;
    });
    try {
      const result = await recoverDocumentKnowledgeFromLibraryFile(fileId, {
        original_name: originalName,
        expected_document_id: expectedDocumentId,
      });
      // The recovery may finish after the user opened another file or closed the
      // detail: it is allowed to finish, but it may not drag the current view
      // somewhere the user did not ask to go.
      if (selectedFileIdRef.current !== fileId) return;
      router.push(
        buildDocumentWorkbenchDocumentUrl(result.document_id, {
          entry: "library",
          libraryFileId: fileId,
        }),
      );
    } catch (error) {
      const status = error instanceof ApiRequestError ? error.status : 0;
      const detail = error instanceof Error && error.message ? error.message : "";
      const message =
        status === 409
          ? detail || "当前状态不能直接恢复，请刷新后在文档知识任务中核对。"
          : status === 503
            ? detail || "暂时无法提交原文恢复，请稍后再试。"
            : detail || "恢复文档知识处理失败。";
      // The failure belongs to the file it was submitted for, and stays on the
      // page rather than in a toast that disappears.
      setRecoveryErrors((current) => ({ ...current, [fileId]: message }));
    } finally {
      recoveryInFlight.current.delete(fileId);
      setRecoveringFileIds((current) => current.filter((id) => id !== fileId));
    }
  }

  /** 问答: the existing single-document chat session, opened in place. */
  const handleAskDocument = useCallback(
    async (fileId: string) => {
      setOpeningChat(true);
      try {
        const session = await createLibraryDocumentChatSession(fileId);
        router.push(`/chat/${session.session_id}`);
      } catch (error) {
        const status = error instanceof ApiRequestError ? error.status : 0;
        const message = status === 403
          ? "文档权限或状态已经变化，请重新从资料库打开。"
          : status === 404
            ? "文件已不存在或已移出当前资料库，请刷新后重试。"
            : status === 409
              ? "文档状态刚刚发生变化，请刷新后重试。"
              : "暂时无法打开原文问答，请稍后再试。";
        toast.error(message);
      } finally {
        setOpeningChat(false);
      }
    },
    [router],
  );

  /* 用户口径（2026-09-29）："把知识库快速查证去掉" —— 原来这里是 handleOpenKnowledgeQuery，
     也是全仓库唯一写 session_type="knowledge_query" 的地方。用户已确认按"删按钮 + 同步改护栏口径"
     执行，所以按钮、状态与创建逻辑一起删除（护栏见 components/chat/unified-kb-entry.test.ts）。
     ChatView 与后端 fast_answer 那一整套契约原样保留，将来要重新开口时接回来即可。 */

  /**
   * 按目标整理: the same single-document workbench deep link, plus a one-shot
   * `intent=new-target`. The workbench opens its existing TargetedDerivationDialog
   * and clears the intent — there is exactly one target-creation component.
   */
  const handleOrganizeByTarget = useCallback(
    (documentId: string) => {
      if (!selectedFile) return;
      router.push(
        buildDocumentWorkbenchDocumentUrl(
          documentId,
          { entry: "library", libraryFileId: selectedFile.file_id },
          { intent: "new-target" },
        ),
      );
    },
    [router, selectedFile],
  );

  function handleFileChanged() {
    setRefreshKey((k) => k + 1);
    selectFile(null);
  }

  /**
   * 左树上的写操作（新建/改名/删除/拖拽移动）之后。
   * 这里直接清掉右侧选中的文件再整表刷新：级联删除或移动会让"当前选中文件"可能已经不在本范围，
   * 保留选中会出现"详情面板指着一份已不在列表里的文件"。
   */
  function handleFolderTreeChanged() {
    handleFileChanged();
  }

  /** 文件行被拖到左树的文件夹 / 范围根：改归属并刷新列表 */
  async function handleFileDropToFolder(
    fileId: string,
    target: { folderId: string | null; scope: string | null },
  ) {
    try {
      await patchLibraryFile(fileId, { folder_id: target.folderId });
      toast.success(target.folderId ? "文件已移动" : "文件已移出到根目录");
      if (selectedFile?.file_id === fileId) selectFile(null);
      setRefreshKey((k) => k + 1);
    } catch (e) {
      // 与曜智云一致：失败要抛回给树，让树知道这次 drop 没成功
      toast.error(e instanceof Error ? e.message : "移动失败");
      throw e;
    }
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
  const scopeHint = isSystemKbTab
    ? isAdmin
      ? "系统知识库对所有用户可见，你可以维护全局共享资料。"
      : "系统知识库对所有用户只读开放。"
    : !isMyFilesTab
    ? "当前为扁平列表视图，不使用文件夹目录。"
    : isForeignUserFolder
      ? "当前选中的是他人个人目录，只读浏览，不允许上传。"
      : canUpload
        /* 用户口径（2026-09-29）："可以直接上传文件到当前目录，支持多种格式文档的管理与检索。这句副标题删掉"
           —— 这句在普通个人目录下不再显示；但同一个 <p> 还承载"他人目录只读""只读账号"等**异常提示**，
           那些仍然要显示，所以只隐藏这一句（见下面渲染处的判断）。 */
        ? LIBRARY_UPLOAD_HINT
        : canManage
          ? "先在左侧选择个人目录，再开始上传。"
          : "当前账号为只读模式，可浏览但不能上传或修改。";

  const renderDetailPanel = (file: LibraryFile) => (
    <FileDetailPanel
      file={file}
      category={activeCategory}
      onClose={() => {
        setDetailOpen(false);
        selectFile(null);
      }}
      onFileChanged={handleFileChanged}
      /* 2026-10-28：文件详情面板回归上游实现（用户口径："文件详情面板是原生自带的面板，
         我们没动，所以这个面板可以跟随上游改动"）。上游面板新增了必填的 onFileUpdated
         （文件仍在、内容变了：刷新列表并保持选中），这里复用既有的刷新回调；
         同时上游不接受 documentKnowledgeProjectionLoading/Failed 两个属性，已移除。 */
      onFileUpdated={handleFileChanged}
      onOpenDocumentKnowledge={handleOpenDocumentKnowledge}
      documentKnowledgeRecoveryBusy={recoveringFileIds.includes(file.file_id)}
      documentKnowledgeRecoveryError={recoveryErrors[file.file_id] ?? null}
      onAskDocument={handleAskDocument}
      onOrganizeByTarget={handleOrganizeByTarget}
      askDocumentBusy={openingChat}
      documentKnowledgeProjection={selectedDocumentProjection}
    />
  );

  /**
   * 2026-10-17 用户口径：页签导航（我的知识库 / 公共知识库）整条去掉，
   * 改成左栏文件树里的两个根节点 ——「我的知识库」和「公共知识库」。
   * 选中哪个根就决定列表范围（见 handleFolderSelect）。
   */

  return (
    <>
      <Header breadcrumbs={[{ label: "资料库" }]} />
      <Main fixed className="library-workspace max-w-none gap-2 px-5 py-4 xl:px-6 [&>*+*]:mt-0">
        <section className="library-topbar" data-testid="library-topbar">
          <div className="library-topbar-lead">
            <h1 className="library-topbar-title">资料库</h1>
            <div className="library-source-control"><span className="library-source-label" aria-hidden="true">来源</span>
            <Tabs
              value={isLabelTab ? "label_library" : activeCategory}
              onValueChange={(value) => {
                setIsLabelTab(value === "label_library");
                if (value === "label_library") { selectFile(null); return; }
                fileEntryRequest.current += 1;
                setFileEntryNotice(""); setFileEntryFailed(false);
                setSelectedFolderId(null);
                setSelectedFolderOwner(undefined);
                setActiveCategory(value as LibraryFileCategory);
                selectFile(null);
                if (value === "my_files") {
                  setSelectedScope("user");
                } else if (value === "system_knowledge_base") {
                  setSelectedScope("system");
                } else {
                  setSelectedScope(null);
                }
              }}
            >
              <TabsList className="library-source-tabs" aria-label="资料来源">
                <TabsTrigger value="my_files">我的文件</TabsTrigger>
                <TabsTrigger value="chat_attachments">对话附件</TabsTrigger>
                <TabsTrigger value="ai_generated">AI 生成</TabsTrigger>
                {systemKbEnabled ? (
                  <TabsTrigger value="system_knowledge_base">系统知识库</TabsTrigger>
                ) : null}
                <LabelLibraryTab info={labelPackage} />
              </TabsList>
            </Tabs>
            </div>
          </div>
          {!isLabelTab ? <div className="library-topbar-actions">
            <LibraryManagementMenu
              role={user?.role}
              isClinicalReviewer={Boolean(user?.is_clinical_reviewer)}
              taskActivity={taskActivity}
              onOpenStorageIntegrity={() => setStorageManagerOpen(true)}
              onOpenDuplicateManager={() => setDuplicateManagerOpen(true)}
              onOpenDocumentTasks={(tab) => router.push(`/document-distillation?tab=${tab}`)}
            />
            {canManage && (isMyFilesTab || (isSystemKbTab && isAdmin)) ? (
              <Button
                size="sm"
                className="h-8 px-3 text-[13px]"
                disabled={!canUpload}
                onClick={() => setUploadOpen(true)}
                data-testid="library-upload-action"
                title={canUpload ? "上传文件" : isSystemKbTab ? "只有系统管理员可以上传系统知识库文件" : "请先选择个人文件夹"}
              >
                <UploadIcon className="size-[19px]" />
                上传文件
              </Button>
            ) : null}
          </div> : null}
        </section>

        {/* relative z-10 是必须的：topbar 里那层背景装饰是定位元素，按绘制顺序会盖在静态内容之上
            （管理中心那边实测把整组卡片压成灰字，同一条更正在 platform-config/page.tsx:92-93）。 */}
        {/* 上游 2026-10-13（入口审计）新增：深链打开目标文件失败时的可读提示 + 重试。
            本地原来只在 FileTable 里提示，这里补上页面级的一行（与上游同一份文案/同一颗重试按钮）。 */}
        {fileEntryNotice ? <p role="status" className="text-sm text-muted-foreground">{fileEntryNotice}{fileEntryFailed ? <Button variant="link" size="sm" onClick={() => setFileEntryRetry((value) => value + 1)}>重试打开文件</Button> : null}</p> : null}

        {isLabelTab && labelPackage?.available ? <LabelLibraryBrowser info={labelPackage} /> : <div className={`library-page ${isMyFilesTab || isSystemKbTab ? "" : "library-page--flat"} ${selectedFile ? "" : "clinical-library-no-selection"}`.trim()}>
          {(isMyFilesTab || isSystemKbTab) && !isCompact ? (
            <aside className="library-sidebar">
              {/* 2026-10-17 用户口径：页签导航去掉，改成文件树里的两个根
                  ——「我的知识库」（scope=user）和「公共知识库」（scope=system）。
                  选中哪个根，列表就切到哪个范围（见 handleFolderSelect）。 */}
              <FolderTree
                selectedFolderId={selectedFolderId}
                selectedScope={selectedScope}
                onSelect={handleFolderSelect}
                refreshKey={refreshKey}
                mode="all"
                onChanged={handleFolderTreeChanged}
                onFileDrop={handleFileDropToFolder}
              />
            </aside>
          ) : null}

          <main className="library-main">
            <div className="library-pane-header library-main-header">
              <p className="library-pane-description mt-0" data-testid="library-scope-hint">{scopeHint}</p>
              <div className="flex items-center gap-2">
                {isCompact && (isMyFilesTab || isSystemKbTab) ? (
                  <Button variant="outline" size="sm" onClick={() => setDirectoryOpen(true)}>
                    <FolderKanban className="mr-2 size-4" />
                    目录
                  </Button>
                ) : null}
                {/* 用户口径（2026-09-29）："文件列表共多少条，放到头部文件列表标题后面" */}
                <span className="text-[12px] text-[#7C8A9E] tabular-nums" data-testid="library-total-count">
                  共 {libraryTotal} 条
                </span>
                {/* 用户口径（2026-09-29）："刷新图标小一点"（18 → 14px），随后"刷新按钮缩小"
                    —— 按钮 36×36 → 30×30，图标仍 14px。 */}
                <Button
                  variant="outline"
                  className="h-[30px] w-[30px] shrink-0 rounded-[10px] p-0"
                  title="刷新"
                  aria-label="刷新"
                  data-testid="library-refresh-action"
                  onClick={() => setRefreshKey((k) => k + 1)}
                >
                  <RotateCw className="size-4" />
                </Button>
              </div>
            </div>
            {isLabelTab ? (labelPackage?.available
              ? <LabelLibraryBrowser info={labelPackage} />
              : <p className="px-4 py-6 text-[13px] text-muted-foreground">药品说明书库的数据包还没装：把说明书数据包导入后，这里会显示说明书列表。</p>
            ) : <FileTable
              currentUserId={canManage ? user?.user_id : undefined}
              isAdmin={isAdmin}
              category={activeCategory}
              folderId={selectedFolderId}
              scope={isMyFilesTab || isSystemKbTab ? selectedScope : null}
              selectedFileId={selectedFile?.file_id ?? null}
              onSelectFile={handleFileSelect}
              onRefreshSelectedFile={refreshSelectedFile}
              onFilesChanged={handleFileChanged}
              initialSearchText={initialQuery}
              initialDocumentKnowledge={
                initialDocumentKnowledge === "available" || initialDocumentKnowledge === "none"
                  ? initialDocumentKnowledge
                  : undefined
              }
              /* 新建对话页四张卡深链进来的文件类型筛选（见 initialDocType 的注释） */
              initialDocType={initialDocType}
              refreshKey={refreshKey}
              /* 总数回调上来，渲染在面板标题「文件列表」后面 */
              onTotalChange={setLibraryTotal}
              enableDocumentKnowledgeProjection={!!isAdmin}
              onDocumentTaskActivity={setTaskActivity}
              /* 文件行可拖到左树换文件夹（admin/member）——与左树 canManage 同一口径 */
              canDragFiles={canManage}
              /* 行尾「操作」列（用户口径 2026-09-29："复刻这个 UI 的目录和文件板块…只复刻有的功能"
                 → 选"加「操作」列 + 行内 ⋮ 菜单"）。回收状态、文档知识流程、角色都在这一层，
                 所以用 render prop 把整格交给页面拼。 */
              renderRowActions={(file) => (
                <LibraryFileRowActions
                  file={file}
                  isAdmin={!!isAdmin}
                  canManage={canManage}
                  onChanged={handleFileChanged}
                  /* 详情面板现在只在 ⋮ 里显式打开（点行不再自动弹，见 detailFile 的注释）。 */
                  onOpenDetail={(target) => {
                    selectFile(target);
                    setDetailFile(target);
                    setDetailOpen(true);
                  }}
                />
              )}
              onSelectedDocumentProjection={(projection, state) => {
                setSelectedDocumentProjection(projection);
                setSelectedProjectionState(state);
              }}
            />}
          </main>

          {/* 用户口径（2026-09-29）："文件详情模块儿隐藏掉" → 桌面端那栏
              `<aside className="library-detail">`（标题 + 说明 + FileDetailPanel）整块删除，
              列表占满右侧剩余宽度（`.library-page` 的栅格同步从三列改成两列，见 library.css）。
              2026-09-30 起详情面板在窄屏也不再自动弹（见下），只由行尾 ⋮ →「文件详情」显式打开：
              它还是归档 / 索引诊断 / 开始文档整理 / 文档知识恢复这些动作的唯一去处。
              （重建资料库索引已按用户要求删除，只留 MinerU 精确重建，两个入口都有。） */}
          {/* 用户口径（2026-09-30）："点击文件列表，应该弹一个新的窗，参考曜智云切片预览"、
              "切片要按照曜智云的样式来"，随后"点击文件还是不弹窗" ——
              所以**任何宽度**点文件行都弹出右滑的「切片预览」面板（头部 格式图标 + 文件名 +
              `N 分段 · 大小 · 时间` + 原文/详情，正文是连续原文，见 LibrarySlicePreviewPanel）。
              旧的「文件详情」面板不再自动弹，如实说明代价：归档 / 索引诊断 / 开始文档整理 /
              文档知识恢复只在详情面板里，现在只能从行尾 ⋮ →「文件详情」打开
              （桌面端右栏早先已按用户要求删除，同理）。
              挂载策略见 previewFile 的注释：只切 open，卸载了就播不出退场动画。

              判据用 detailOpen 而不是 detailFile（2026-10-12 用户报的 bug）：
              "文件列表→⋮→文件详情→查看解析内容，关闭弹窗后，点击文件列表不弹出切片预览"。
              detailFile 按下面那段注释是**故意不清空**的（留着给退场那 220ms 渲染），
              所以它一旦被置上就永远是真值 —— 用过一次「文件详情」之后，
              这里恒为 false，切片预览面板从此再也不挂载，点行毫无反应（实测复现）。
              detailOpen 关闭时会被置回 false，用它做判据既挡住"详情开着时别叠预览"，
              又能在详情关掉后恢复点行弹预览。 */}
          {previewFile && !detailOpen ? (
            <LibrarySlicePreviewPanel
              file={previewFile}
              /* 用户口径（2026-10-12）：面板里「原文对比」左边要显示这一行的「文档知识」标签。 */
              knowledgeCell={
                previewKnowledgeCell?.fileId === previewFile.file_id ? previewKnowledgeCell.cell : null
              }
              open={!!selectedFile && selectedFile.file_id === previewFile.file_id}
              onOpenChange={(open) => {
                if (!open) selectFile(null);
              }}
            />
          ) : null}

          {/* 「文件详情」面板：由行尾 ⋮ 里的「文件详情」显式打开（桌面上现在也走这一条）。
              同样只切 open（detailOpen），关闭时连选中一起清掉，免得刚关掉详情又冒出切片预览；
              detailFile 留着给退场那 220ms 渲染用。 */}
          {detailFile ? (
            <Sheet
              open={detailOpen}
              onOpenChange={(open) => {
                setDetailOpen(open);
                if (!open) selectFile(null);
              }}
            >
              <SheetContent side="right">
                <SheetHeader>
                  <SheetTitle>{detailFile.original_name}</SheetTitle>
                </SheetHeader>
                {renderDetailPanel(detailFile)}
              </SheetContent>
            </Sheet>
          ) : null}
        </div>}

        {/* 手机档的目录抽屉：本地口径是「只有手机档才收起目录」，上游用的是 isCompact（≤1099）；
            另加 `!isLabelTab`（说明书库视图里不需要目录抽屉）。桌面右栏「文件详情」本地已按口径删除
            （详情走 Sheet），所以上游那支 <aside className="library-detail"> 不采纳。 */}
        {!isLabelTab && isNarrow && (isMyFilesTab || isSystemKbTab) ? (
          <Sheet open={directoryOpen} onOpenChange={setDirectoryOpen}>
            {/* 用户口径（2026-09-30）："展开的时候也要和侧边栏一样，有个右边距明白吗？
                不要直接宽度拉满" —— 产品侧边栏手机档是 240px（`SIDEBAR_WIDTH_MOBILE`），
                会话列表抽屉用的是 `max-w-[86vw]` 兜底，这里两个都取：宽 280px + 最多 86vw，
                右侧留出遮罩（点它即可收起）。
                随后两条："把那个关闭按钮去了" → `closeClassName="hidden"`（遮罩/Esc 仍可关）；
                "目录的宽度再宽一点" → 240 → 280px。 */}
            <SheetContent side="left" className="w-[280px] max-w-[86vw]" closeClassName="hidden">
              {/* 头由 FolderTree 模块自带（图标 + 「目录」 + 「新建」），这里不再叠一层「目录导航」 */}
              <div className="min-h-0 flex-1 overflow-auto pt-2">
                <FolderTree
                  selectedFolderId={selectedFolderId}
                  selectedScope={selectedScope}
                  onSelect={(folderId, scope, ownerUserId) => {
                    handleFolderSelect(folderId, scope, ownerUserId);
                    setDirectoryOpen(false);
                  }}
                  refreshKey={refreshKey}
                  mode="all"
                  onChanged={handleFolderTreeChanged}
                  onFileDrop={handleFileDropToFolder}
                />
              </div>
            </SheetContent>
          </Sheet>
        ) : null}

        {canManage && !isLabelTab ? (
          <>
            {organizeFileId && selectedFile ? (
              <LibraryDocumentOrganizationDialog
                open
                fileId={selectedFile.file_id}
                originalName={selectedFile.original_name}
                onOpenChange={(next) => {
                  if (!next) setOrganizeFileId(null);
                }}
                onCreated={(result) => {
                  setOrganizeFileId(null);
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
                  selectFile(null);
                }}
              />
            ) : null}
          </>
        ) : null}
      </Main>
    </>
  );
}
