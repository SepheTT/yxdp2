"use client";

import { isChatSubmitKey } from "@/lib/chat-submit-key";

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { ChevronRight } from "lucide-react";
import { toast } from "sonner";

import { PatientRecordPicker } from "./PatientRecordPicker";
import { SourceQaModeControl } from "@/components/chat/SourceQaModeControl";
import { ChatInputArea, type AttachedFile } from "@/components/chat/ChatInputArea";
import { UiGlyph, type UiGlyphName } from "@/components/icons/ui-glyphs";
import { ReferencedFilePicker } from "@/components/chat/ReferencedFilePicker";
import type { ReferencedFile } from "@/components/chat/ReferencedFileChips";
import {
  beginFirstTurnHandoff,
  deriveFirstTurnTitle,
  newTaskFirstTurnAnswerMode,
  PENDING_FIRST_TURN_CONTRACT_VERSION,
  stableUniqueScopeIds,
  writePendingFirstTurn,
  type FirstTurnHandoff,
  type PendingFirstTurn,
} from "@/components/chat/first-turn";
import { Button } from "@/components/ui/button";
import { TooltipProvider } from "@/components/ui/tooltip";
import {
  createChatSession,
  chatRuntimeErrorMessage,
  getChatFileParseStatus,
  getFeatureFlagsResult,
  listChatModels,
  listLibraryFiles,
  listSkills,
  uploadChatFiles,
  type ChatModel,
  type LibraryFile,
  type SkillItem,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { useBranding } from "@/lib/branding-context";
import { DEFAULT_PRODUCT_LOGO_SRC } from "@/lib/product-logo";
import { filterActivePublishedSkills } from "@/lib/skills";
import { consumeEvidenceSearchDraft } from "@/lib/evidence-search-draft";
import { withStudioReturnTo } from "@/lib/skill-studio-navigation";

type SubmissionPhase = "idle" | "creating" | "handoff_ready" | "navigating";

let batchCounter = 0;

function nextBatchId(): string {
  batchCounter += 1;
  return `new-task-${batchCounter}-${Date.now()}`;
}

function newSubmissionId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `submission-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

/* ── 首屏 hero 的数据（与 /portal 参考页一致）────────────────────────────
   快捷标签：用户口径（2026-09-28）："关键会话对话框下面的标签儿重新调整：
   定时任务、查看任务、能力广场、创建能力" —— 顺序按这个来，并且**去掉了原来的「知识库」**
   （侧栏里仍有「知识库」入口，没有丢功能）。逐项仍按各自开关显示：
   定时任务跟 scheduler、创建能力跟 skill_studio（与侧栏同一套开关），运行记录不跟开关。
   2026-10-13 用户口径："新建对话页，把查看任务改成运行记录" —— 标签逐字换成「运行记录」
   （href 不变，仍是 /skill-runs；那一页自己的页签与移动端底部栏都叫「运行记录」）。
   同日："新建对话页创建能力链接改到能力库—新的创建能力按钮链接" —— 目标从创作中心首页
   改成新建表单，链接与能力库那颗「创建能力」按钮完全一致
   （withStudioReturnTo("/skill-studio/create", "/my-skills")，即
   /skill-studio/create?returnTo=%2Fmy-skills；能力库页面自己也是这么拼的）。
   2026-10-13 用户口径："能力广场删了，点开没东西" —— 这排标签里的「能力广场」整颗删除
   （与同日"能力广场入口暂不补"同一个决定），空出的图标位不留白：把「创建能力」的图标
   从星芒换成原「能力广场」那颗闪电（glyph "skills"）。 */
const QUICK_CHIPS: {
  label: string;
  href: string;
  glyph: UiGlyphName;
  adminOnly?: boolean;
  flag?: "skill_market" | "skill_studio" | "scheduler";
}[] = [
  { label: "定时任务", href: "/scheduled-tasks", glyph: "schedule", flag: "scheduler" },
  { label: "运行记录", href: "/skill-runs", glyph: "runs" },
  { label: "创建能力", href: withStudioReturnTo("/skill-studio/create", "/my-skills"), glyph: "skills", flag: "skill_studio" },
  // 2026-10-13 用户口径："新建对话那里，再加个标签吧，太少了，加个病例，中心在后面"
  // —— 新增「病例中心」放在这一排**最后**；文案取工作台那张卡片的用户口径（"病例管理改成病例中心"，
  // 见 workbench/page.tsx:67-68），图标与侧栏/工作台那条入口同一枚（records）。它不跟开关
  // （registry 里 patient_records.list 没有 featureFlag），无权限时那一页自己会给可读提示。
  { label: "病例中心", href: "/patient-records", glyph: "records" },
];

/**
 * 四张卡：搜指南 / 搜药品 / 搜法规 / 搜专家共识。
 *
 * 用户口径（2026-10-13）："新建对话页面底部的四个卡片，依次换成搜指南、搜药品、搜法规、搜专家共识，
 * 点击后转跳知识库页面，筛选栏文件类型也应同步选中对应类型" ——
 * 所以每张卡带一个 `docType`（知识库列表接口与「文件类型」筛选栏的同一个取值，见 lib/document-types），
 * 落地 URL 就是 `?doc_type=<docType>`（知识库页面把它作为「文件类型」初值，见 FileTable 的 initialDocType）。
 * 标签里的「法规」对应知识库的类型取值为 `policy`（筛选栏里的叫法是「制度」，同一份枚举，逐字没法改）。
 * 图标：指南 guideline / 药品 drug / 法规 records / 共识 knowledge（展开的书）。
 * 2026-10-13 用户口径："新建对话页搜专家共识图标换一下" —— 原来用的是 literature（带折角的文稿），
 * 与「法规」那枚 records（同样是文稿）几乎分不出来，所以换成 knowledge 那本展开的书。
 * 同一天配色口径："搜药品图标换成绿色，搜专家共识图标换成原来的药品图标颜色" ——
 * 药品 橙 → 绿（ch-tone-green），共识 深蓝 → 橙（就是药品原来那支 ch-tone-orange）。
 */
const HERO_STATS: {
  key: string;
  label: string;
  docType: string;
  href: string;
  tone: string;
  glyph: UiGlyphName;
}[] = [
  { key: "guideline", label: "搜指南", docType: "guideline", href: "/library?doc_type=guideline", tone: "ch-tone-red", glyph: "guideline" },
  { key: "drug", label: "搜药品", docType: "drug_label", href: "/library?doc_type=drug_label", tone: "ch-tone-green", glyph: "drug" },
  { key: "policy", label: "搜法规", docType: "policy", href: "/library?doc_type=policy", tone: "ch-tone-blue", glyph: "records" },
  { key: "consensus", label: "搜专家共识", docType: "consensus", href: "/library?doc_type=consensus", tone: "ch-tone-orange", glyph: "knowledge" },
];

export function NewTaskComposer() {
  const router = useRouter();
  const { user } = useAuth();
  const [patientPicker, setPatientPicker] = useState(false);
  // 「在对话中使用」 on the publish success page hands over one exact published
  // version. The capability is pre-selected but not auto-run: the user still
  // writes and sends the first turn, which carries the pin to the host.
  const searchParams = useSearchParams();
  const handoffSkillId = searchParams.get("skill_id")?.trim() || undefined;
  const handoffSkillVersionId = searchParams.get("skill_version_id")?.trim() || undefined;

  const { branding } = useBranding();
  const [flags, setFlags] = useState<{ skill_market?: boolean; skill_studio?: boolean; scheduler?: boolean } | null>(null);

  // 快捷标签里"创建能力/定时任务"跟随功能开关（与侧栏同一套开关）
  useEffect(() => {
    void getFeatureFlagsResult()
      .then((result) =>
        setFlags({
          skill_market: result.flags.skill_market,
          skill_studio: result.flags.skill_studio,
          scheduler: result.flags.scheduler,
        }),
      )
      .catch(() => setFlags(null));
  }, []);

  /**
   * 四张卡下面的统计数：真实数据（用户口径 2026-10-13："四个卡片统计数能不能同步成真实数据"）。
   *
   * 取数口径 = 落地页的口径：卡片点进去落在知识库默认的「我的文件」标签，
   * 所以这里也用 `category=my_files` + 该 `doc_type` 问列表接口要 `total` ——
   * 卡上的数字与点进去列表左上角的条数永远一致，不会出现"卡说 12 条、进去 0 条"。
   * `page_size=1` 只借它的计数，不取行。
   *
   * 没有为此新增后端聚合接口：四个并发请求各自跑一次列表的可见性过滤即可，
   * 新增一个"按类型计数"的端点属于范围扩张，等这里真的成为瓶颈再说。
   * 失败就留 null（卡上显示 "—"）：统计拿不到不该把整个首屏拖垮，也不该弹错。
   */
  const [heroCounts, setHeroCounts] = useState<Record<string, number | null>>({});
  useEffect(() => {
    let cancelled = false;
    void Promise.all(
      HERO_STATS.map(async (stat) => {
        try {
          const result = await listLibraryFiles({
            category: "my_files",
            doc_type: stat.docType,
            page: 1,
            page_size: 1,
          });
          return [stat.key, result.total ?? 0] as const;
        } catch {
          return [stat.key, null] as const;
        }
      }),
    ).then((entries) => {
      if (!cancelled) setHeroCounts(Object.fromEntries(entries));
    });
    return () => {
      cancelled = true;
    };
  }, []);

  // hero：副标题取 branding（去掉换行），标识跟随后台配置（自定义 logo 优先）
  const heroDescription = (branding.login_hero_description || "")
    .replace(/\s*[\r\n]+\s*/g, " ")
    .trim();
  // 参考页只在"用默认标识图"时给它加投影（.pp-logo-art），自定义 logo 不加：
  // 自定义图通常自带底色/圆角，再加投影会在外围多出一圈不干净的光晕。
  const heroLogoIsCustom =
    branding.product_logo_mode === "custom" && Boolean(branding.product_logo_url);
  const heroLogoSrc = heroLogoIsCustom
    ? (branding.product_logo_url as string)
    : DEFAULT_PRODUCT_LOGO_SRC;
  const visibleChips = QUICK_CHIPS.filter((chip) => {
    if (chip.adminOnly) return user?.role === "admin";
    if (chip.flag && flags && flags[chip.flag] === false) return false;
    return true;
  });
  const fileInputRef = useRef<HTMLInputElement>(null);
  const submissionLockRef = useRef(false);
  const handoffRef = useRef<FirstTurnHandoff | null>(null);
  const [phase, setPhase] = useState<SubmissionPhase>("idle");
  const [handoff, setHandoff] = useState<FirstTurnHandoff | null>(null);
  const [handoffError, setHandoffError] = useState<string | null>(null);
  const [input, setInput] = useState("");
  useEffect(() => {
    try {
      const draft = consumeEvidenceSearchDraft(window.sessionStorage, searchParams.get("evidence_draft"));
      if (draft) setInput((current) => current || draft);
    } catch {
      // A blocked browser store must not initiate a request or erase user text.
    }
  }, [searchParams]);
  const [sourceQaEnabled, setSourceQaEnabled] = useState(false);
  const [sourceQaMode, setSourceQaMode] = useState<"source_qa" | "enhanced">("enhanced");
  const [labelLibraryAvailable, setLabelLibraryAvailable] = useState(false);
  const [includeLabelLibrary, setIncludeLabelLibrary] = useState<boolean | undefined>();
  const [models, setModels] = useState<ChatModel[]>([]);
  const [runtimeUnavailable, setRuntimeUnavailable] = useState<string | null>(null);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [skillsLoading, setSkillsLoading] = useState(true);
  const [skillsError, setSkillsError] = useState<string | null>(null);
  const [skillsReload, setSkillsReload] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setSkillsLoading(true);
    setSkillsError(null);
    listSkills({ active_published: true })
      .then((items) => {
        if (!cancelled) setSkills(filterActivePublishedSkills(items));
      })
      .catch(() => {
        if (!cancelled) setSkillsError("加载能力列表失败，请重试");
      })
      .finally(() => {
        if (!cancelled) setSkillsLoading(false);
      });
    return () => { cancelled = true; };
  }, [skillsReload]);
  const [selectedModelId, setSelectedModelId] = useState("");
  const [requestedSkillId, setRequestedSkillId] = useState<string | undefined>(handoffSkillId);
  // The pin only survives while the pre-selected capability is still the chosen
  // one; switching capability drops it rather than sending it against another.
  const requestedSkillVersionId = requestedSkillId && requestedSkillId === handoffSkillId
    ? handoffSkillVersionId
    : undefined;
  const [attachedFiles, setAttachedFiles] = useState<AttachedFile[]>([]);
  const [referencedFiles, setReferencedFiles] = useState<ReferencedFile[]>([]);
  const [referencePickerOpen, setReferencePickerOpen] = useState(false);
  const includeLibrary = includeLabelLibrary ?? !(referencedFiles.length || attachedFiles.length);

  useEffect(() => {
    let cancelled = false;
    void Promise.all([
      listChatModels()
        .then((catalog) => ({ catalog, error: null as string | null }))
        .catch((error) => ({ catalog: null, error: chatRuntimeErrorMessage(error) })),
    ]).then(([modelResult]) => {
      if (cancelled) return;
      setRuntimeUnavailable(modelResult.error);
      setSourceQaEnabled(Boolean(modelResult.catalog?.source_qa_enabled));
      setSourceQaMode(modelResult.catalog?.source_qa_default_enabled ? "source_qa" : "enhanced");
      setLabelLibraryAvailable(Boolean(modelResult.catalog?.label_library_qa_available));
      const modelList = modelResult.catalog?.models ?? [];
      setModels(modelList);
      setSelectedModelId(
        modelList.find((model) => model.default)?.id || modelList[0]?.id || "",
      );
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const hasUploadingFiles = attachedFiles.some((file) => file.uploading);
  const hasParsingFiles = attachedFiles.some(
    (file) => file.fileId && !file.parseReady && !file.error,
  );
  const hasMissingReference = referencedFiles.some(
    (file) => file.storage_status === "missing",
  );
  const readyFiles = attachedFiles.filter((file) => file.fileId && !file.error);
  const canSubmit = phase === "idle"
    && !runtimeUnavailable
    && !hasUploadingFiles
    && !hasParsingFiles
    && Boolean(input.trim() || readyFiles.length > 0 || referencedFiles.length > 0);

  useEffect(() => {
    const pending = attachedFiles.filter(
      (file) => file.fileId && !file.parseReady && !file.error,
    );
    if (pending.length === 0) return;

    const timer = window.setInterval(() => {
      for (const file of pending) {
        if (!file.fileId) continue;
        void getChatFileParseStatus(file.fileId)
          .then((status) => {
            const isTerminal =
              status.is_ready ||
              status.parse_status === "failed" ||
              status.parse_status === "fast_text_unavailable";
            setAttachedFiles((current) => current.map((item) => (
              item.fileId === file.fileId
                ? {
                    ...item,
                    parseProgress: status.progress,
                    parseReady: isTerminal,
                    sourceKind: status.source_kind ?? item.sourceKind,
                    parseQuality: status.parse_quality ?? item.parseQuality,
                    readinessReason: status.readiness_reason ?? item.readinessReason,
                  }
                : item
            )));
          })
          .catch(() => {
            // Keep polling; transient parse-status failures should not discard the upload.
          });
      }
    }, 2000);
    return () => window.clearInterval(timer);
  }, [attachedFiles]);

  const enterCreatedTask = useCallback((nextHandoff?: FirstTurnHandoff | null) => {
    const current = nextHandoff || handoffRef.current;
    if (!current) return;
    setHandoffError(null);
    setPhase("handoff_ready");
    try {
      writePendingFirstTurn(window.sessionStorage, current.sessionId, current.pending);
      setPhase("navigating");
      router.push(`/chat/${current.sessionId}`);
    } catch {
      setPhase("handoff_ready");
      setHandoffError("无法保存任务交接信息，请重试进入。");
    }
  }, [router]);

  const submit = useCallback(async (event?: FormEvent) => {
    event?.preventDefault();
    if (!canSubmit || submissionLockRef.current || handoffRef.current) return;

    const answerMode = newTaskFirstTurnAnswerMode({
      question: input,
      fastEnabled: false,
      requestedSkillId,
    });
    if (hasMissingReference) {
      toast.error("所选资料当前不可用，请移除或重新上传。");
      return;
    }

    const selectedDocumentIds = stableUniqueScopeIds(
      referencedFiles.map((file) => file.doc_id || "").filter(Boolean),
    );
    const pending: PendingFirstTurn = {
      contractVersion: PENDING_FIRST_TURN_CONTRACT_VERSION,
      submissionId: newSubmissionId(),
      content: input,
      answerMode,
      ...(sourceQaEnabled ? {sourceQaMode: requestedSkillId || readyFiles.length ? "enhanced" as const : sourceQaMode} : {}),
      ...(sourceQaEnabled && !requestedSkillId && !readyFiles.length
        ? {includeLabelLibrary: includeLibrary} : {}),
      selectedDocumentIds,
      selectedCollectionIds: [],
      requestedSkillId,
      requestedSkillVersionId,
      files: readyFiles.map((file) => ({
        fileId: file.fileId!,
        displayName: file.file.name,
      })),
      referencedFiles: referencedFiles.map((file) => ({
        fileId: file.file_id,
        displayName: file.original_name,
        ...(file.doc_id ? { documentId: file.doc_id } : {}),
      })),
    };
    const title = deriveFirstTurnTitle(
      pending.content,
      pending.files,
      pending.referencedFiles,
    );
    if (!title) return;

    setPhase("creating");
    setHandoffError(null);
    try {
      const next = await beginFirstTurnHandoff({
        lock: submissionLockRef,
        existingHandoff: handoffRef.current,
        pending,
        title,
        modelName: selectedModelId,
        createSession: createChatSession,
      });
      if (!next) return;
      handoffRef.current = next;
      setHandoff(next);
      setPhase("handoff_ready");
      enterCreatedTask(next);
    } catch (error) {
      setPhase("idle");
      toast.error(error instanceof Error ? error.message : "创建任务失败");
    }
  }, [
    canSubmit,
    enterCreatedTask,
    hasMissingReference,
    input,
    readyFiles,
    referencedFiles,
    requestedSkillId,
    requestedSkillVersionId,
    selectedModelId, sourceQaEnabled, sourceQaMode, includeLibrary,
  ]);

  const handleFileSelect = useCallback(async (event: ChangeEvent<HTMLInputElement>) => {
    if (phase !== "idle") return;
    const files = Array.from(event.target.files || []);
    if (files.length === 0) return;

    const batchId = nextBatchId();
    setAttachedFiles((current) => [
      ...current,
      ...files.map((file) => ({ file, batchId, uploading: true })),
    ]);
    try {
      const results = await uploadChatFiles(files);
      setAttachedFiles((current) => current.map((item) => {
        if (item.batchId !== batchId) return item;
        const index = files.indexOf(item.file);
        const result = index >= 0 ? results[index] : undefined;
        return result?.file_id
          ? {
              ...item,
              fileId: result.file_id,
              uploading: false,
              parseReady: result.is_ready ?? false,
              parseProgress: result.progress,
              sourceKind: result.source_kind ?? undefined,
              parseQuality: result.parse_quality ?? undefined,
              readinessReason: result.readiness_reason ?? undefined,
            }
          : { ...item, uploading: false, error: result?.error || "上传失败" };
      }));
    } catch {
      setAttachedFiles((current) => current.map((item) => (
        item.batchId === batchId
          ? { ...item, uploading: false, error: "上传失败" }
          : item
      )));
    } finally {
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }, [phase]);

  const addReferences = useCallback((files: LibraryFile[]) => {
    if (phase !== "idle") return;
    setReferencePickerOpen(false);
    setReferencedFiles((current) => {
      const seen = new Set(current.map((file) => file.file_id));
      return [
        ...current,
        ...files.filter((file) => !seen.has(file.file_id)).map((file) => ({
          file_id: file.file_id,
          doc_id: file.doc_id,
          original_name: file.original_name,
          is_searchable: file.is_searchable,
          visibility_scope: file.visibility_scope,
          storage_status: file.storage_status,
        })),
      ];
    });
  }, [phase]);

  const referencedFileIds = useMemo(
    () => new Set(referencedFiles.map((file) => file.file_id)),
    [referencedFiles],
  );

  // 键盘规则（本地口径 + 上游 chat-submit-key 合并）：
  //   带修饰键的 Enter（Shift / Ctrl / Cmd / Alt）＝ **手动插入换行**
  //     —— 用户报过"Ctrl+回车换不了行"：部分浏览器/输入法下 Ctrl+Enter 不插换行，所以自己插并把光标移到换行后。
  //   只按 Enter ＝ 发送（判据用上游的 `isChatSubmitKey`：输入法组合中的 Enter 不算，交给输入法自己处理）。
  const handleKeyDown = useCallback((event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter") return;

    if (event.shiftKey || event.ctrlKey || event.metaKey || event.altKey) {
      event.preventDefault();
      if (phase !== "idle") return;
      const el = event.currentTarget;
      const start = el.selectionStart ?? input.length;
      const end = el.selectionEnd ?? start;
      const atEnd = end >= input.length;
      setInput(`${input.slice(0, start)}\n${input.slice(end)}`);
      requestAnimationFrame(() => {
        el.selectionStart = start + 1;
        el.selectionEnd = start + 1;
        // 值是我们用 JS 改的，浏览器不会像原生输入那样自动滚光标，这里手动滚到底
        if (atEnd) el.scrollTop = el.scrollHeight;
      });
      return;
    }

    if (isChatSubmitKey(event) && canSubmit) {
      event.preventDefault();
      void submit(event as unknown as FormEvent);
    }
  }, [canSubmit, input, phase, submit]);

  return (
    <TooltipProvider delayDuration={300}>
      <div className="ch-main">
        <div className="ch-inner">
          {/* hero：1:1 照 /portal 参考页（logo + 标语 + 副标题）*/}
          <section className="ch-hero">
            <h1 className="ch-hero-title">
              <img
                src={heroLogoSrc}
                alt=""
                className={heroLogoIsCustom ? "ch-hero-logo" : "ch-hero-logo ch-logo-art"}
              />
              <span>知识有据，行动有章。</span>
            </h1>
            {heroDescription ? <p>{heroDescription}</p> : null}
          </section>
            {runtimeUnavailable ? (
              <div className="mx-auto mt-4 max-w-md rounded-xl border border-warning-border bg-warning-bg px-4 py-3 text-sm text-warning-fg">
                {runtimeUnavailable}。当前不会创建旧运行模式的会话。
              </div>
            ) : null}
            {/* 首轮交接期间**不给任何提示块、也不给"仍未跳转"兜底按钮**（按需求）：
                创建中 send 按钮本身是 disabled 的（canSubmit=phase==="idle"），已经有反馈，
                交接成功就直接 replace 到会话页。只保留真正的失败提示（下面那条）。 */}
            {handoffError && handoff ? (
              <div className="mx-auto mt-3 flex max-w-md flex-wrap items-center justify-between gap-3 rounded-xl border border-danger-border bg-danger-bg px-4 py-3 text-left text-sm text-danger-fg">
                <span>{handoffError}</span>
                <Button variant="outline" size="sm" onClick={() => enterCreatedTask(handoff)}>
                  进入已创建任务
                </Button>
              </div>
            ) : null}
        {/* 模式控件（资料问答 / 增强核验）只有一个：本地 UI v2 把它放在**输入框内**
            （通过 ChatInputArea 的 `modeControl` 传进去，见下面）。上游把它放在输入框上方，
            解冲突时两边都留会导致页面上出现两个「增强核验」，所以这里不再单独渲染；
            上游新加的「药品说明书库」开关并进了同一个控件（props 见下面的 modeControl）。
            上游那版在这里补的「仍未跳转？进入已创建任务」按钮也不再保留 ——
            本页按需求只保留真正的失败提示（见上面 handoffError 那段）。 */}
        {patientPicker ? <PatientRecordPicker open onClose={() => setPatientPicker(false)} /> : null}
        <div className="ch-composer-slot">
          <ChatInputArea
            onOpenPatientRecordPicker={user?.access_profile !== "chat_first" && !attachedFiles.length && !referencedFiles.length && !requestedSkillId ? () => setPatientPicker(true) : undefined}
          input={input}
          onInputChange={(event) => {
            if (phase === "idle") setInput(event.target.value);
          }}
          onSubmit={(event) => void submit(event)}
          onKeyDown={handleKeyDown}
          onStop={() => undefined}
          status="ready"
          models={models}
          currentModel={selectedModelId}
          onModelChange={async (modelId) => {
            if (phase === "idle") setSelectedModelId(modelId);
          }}
          skills={skills}
          skillsLoading={skillsLoading}
          skillsError={skillsError}
          onRetrySkills={() => setSkillsReload((value) => value + 1)}
          currentUserId={user?.user_id}
          onSkillSelect={(prompt, skillId) => {
            if (phase !== "idle") return;
            setInput(prompt);
            setRequestedSkillId(skillId);
          }}
          attachedFiles={attachedFiles}
          onFileSelect={handleFileSelect}
          onRemoveFile={(index) => {
            if (phase === "idle") {
              setAttachedFiles((current) => current.filter((_, itemIndex) => itemIndex !== index));
            }
          }}
          fileInputRef={fileInputRef}
          referencedFiles={referencedFiles}
          onOpenReferencePicker={() => {
            if (phase === "idle") setReferencePickerOpen(true);
          }}
          onRemoveReference={(fileId) => {
            if (phase === "idle") {
              setReferencedFiles((current) => current.filter((file) => file.file_id !== fileId));
            }
          }}
          onClearContext={() => {
            if (phase !== "idle") return;
            setInput("");
            setRequestedSkillId(undefined);
            setAttachedFiles([]);
            setReferencedFiles([]);
          }}
          messagesLength={0}
          canSubmit={canSubmit}
          hasUploadingFiles={hasUploadingFiles || hasParsingFiles}
          inputPlaceholder="请输入您的问题或任务需求"
          modeControl={sourceQaEnabled ? (            <SourceQaModeControl
              mode={sourceQaMode}
              onChange={setSourceQaMode}
              disabled={phase !== "idle"}
              libraryAvailable={labelLibraryAvailable}
              includeLibrary={includeLibrary}
              onLibraryChange={setIncludeLabelLibrary}
              taskReason={requestedSkillId || attachedFiles.length ? "已选择专用能力或附加文件，需要任务处理" : undefined}
            />
          ) : null}
        />
        </div>

        {/* 快捷标签：定时任务 / 运行记录 / 创建能力（2026-09-28 的顺序 + 2026-10-13 改名与删项，
            见 QUICK_CHIPS）。创建能力跟 skill_studio、定时任务跟 scheduler
            （与侧栏同一个开关），运行记录不跟开关。 */}
        <section className="ch-quick-actions">
          {visibleChips.map((chip) => (
            <Link key={chip.href} href={chip.href} className="ch-quick">
              {/* 用户口径（2026-10-13）："新建对话四个小标签图标换下" —— 原来四颗都是同一枚
                  空心小圆点（.ch-quick-dot），现在各用自家图标：定时任务=时钟、运行记录=柱状、
                  创建能力=闪电（原「能力广场」那颗，广场标签已于同日删除）；
                  都是本套自绘 glyph（同一线宽、跟随文字色，
                  hover 时一起变蓝）。尺寸/线宽由 .ch-quick-icon svg 覆写（与卡片图标同一手法）。 */}
              <span className="ch-quick-icon" aria-hidden="true">
                <UiGlyph name={chip.glyph} />
              </span>
              {chip.label}
            </Link>
          ))}
        </section>

        {/* 四张卡：搜指南 / 搜药品 / 搜法规 / 搜专家共识（用户口径 2026-10-13，见 HERO_STATS）。
            结构/配色/图标 1:1 照参考页。
            2026-09-27 时它们还是"暂未开放"的 button（点击弹 toast），2026-10-13 用户改成真入口：
            点进去就是知识库页 + 文件类型筛选选中对应类型，所以现在渲染成 Link（不再是 button）。
            下面的数值是真实数据（取数口径见上面的 heroCounts effect）：还没回来时显示"统计中…"，
            拿不到时显示"—"，都不阻塞点击。
            text-left 保留：Link 里的文字块要靠它左对齐。 */}
        <section className="ch-cards">
          {HERO_STATS.map((stat) => {
            const count = heroCounts[stat.key];
            const sub =
              count === undefined ? "统计中…" : count === null ? "—" : `总计 ${count.toLocaleString("zh-CN")} 条`;
            return (
              <Link
                key={stat.key}
                href={stat.href}
                className="ch-card text-left"
                aria-label={`${stat.label}（共 ${count === undefined || count === null ? "未知" : count} 条）`}
                data-testid={`chat-hero-card-${stat.key}`}
              >
                <span className={`ch-card-icon ${stat.tone}`}>
                  <UiGlyph name={stat.glyph} />
                </span>
                <span style={{ minWidth: 0 }}>
                  <span className="ch-card-title" style={{ display: "block" }}>{stat.label}</span>
                  <span className="ch-card-sub" style={{ display: "block" }}>{sub}</span>
                </span>
                {/* 右侧箭头：表示这张卡可以点进去 */}
                <ChevronRight className="ch-card-arrow" aria-hidden="true" />
              </Link>
            );
          })}
        </section>
        </div>

        <ReferencedFilePicker
          open={referencePickerOpen}
          onClose={() => setReferencePickerOpen(false)}
          onConfirm={addReferences}
          alreadyReferencedIds={referencedFileIds}
        />
      </div>
    </TooltipProvider>
  );
}
