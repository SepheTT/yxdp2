"use client";

import { Suspense, useEffect, useRef, useState, useMemo, useCallback } from "react";
import { useChat, type Message } from "@ai-sdk/react";
import { useRouter, useSearchParams } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import {
  Dialog,
  DialogContent,
} from "@/components/ui/dialog";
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
import { ArrowLeft, ChevronDown, Loader2, Send, Paperclip, X } from "lucide-react";
import { toast } from "sonner";
import {
  STUDIO_AI_CREATE_API,
  ApiRequestError,
  createSkillFromBlueprint,
  createSkillFromChatDraft,
  createSkillFromDecisionTreeTemplate,
  createSkillPlatformDraft,
  createSkillFromWeightedScoringTemplate,
  getUserId,
  getAuthToken,
  getFeatureFlags,
} from "@/lib/api";
import { userHeaders } from "@/lib/api";
import type { LibraryFile } from "@/lib/api";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { CodeArtifact } from "@/components/chat/CodeArtifact";
import { ArtifactPanel } from "@/components/chat/ArtifactPanel";
import { useArtifactPanel } from "@/components/chat/useArtifactPanel";
import InlineSkillEditor from "@/components/skill-editor/InlineSkillEditor";
import ProductTypeSelector, {
  PHASE1_INPATIENT_PRODUCT_OPTION,
  type ProductTypeOption,
} from "@/components/skill-studio/ProductTypeSelector";
import EnhancedFilePicker, { type SelectedFileWithRole, ROLE_LABELS } from "@/components/skill-editor/EnhancedFilePicker";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { useAuth } from "@/lib/auth-context";
import {
  normalizeStudioEditorHref,
  normalizeStudioReturnHref,
  withStudioReturnTo,
} from "@/lib/skill-studio-navigation";
import { CapabilityAuthoringShell } from "@/components/skill-studio/authoring/CapabilityAuthoringShell";
import { ReviseAuthoringEntry } from "@/components/skill-studio/authoring/ReviseAuthoringEntry";
import {
  buildClinicalChatDraftCreation,
  buildClinicalProductCreation,
} from "@/components/skill-studio/authoring/clinical-method-authoring-contract";

// ─── Constants ────────────────────────────────────────────────────

/** Fallback if /features hasn't loaded yet. Must match backend default. */
const DEFAULT_MAX_FILES = 8;

// ─── Session Storage helpers ───────────────────────────────────────

const SESSION_KEY_TOKEN = "ai_create_session";

type StoredCreateSession = {
  skillId: string;
  token: string;
};

function saveCreateSession(skillId: string, token: string) {
  try {
    sessionStorage.setItem(
      SESSION_KEY_TOKEN,
      JSON.stringify({ skillId, token } satisfies StoredCreateSession)
    );
  } catch { /* SSR / quota */ }
}

function clearCreateSession() {
  try {
    sessionStorage.removeItem(SESSION_KEY_TOKEN);
  } catch {
    // ignore
  }
}

function loadCreateSession(): StoredCreateSession | null {
  try {
    const raw = sessionStorage.getItem(SESSION_KEY_TOKEN);
    if (!raw) return null;

    const parsed = JSON.parse(raw) as Partial<StoredCreateSession>;
    if (
      typeof parsed.skillId === "string" &&
      parsed.skillId &&
      typeof parsed.token === "string" &&
      parsed.token
    ) {
      return {
        skillId: parsed.skillId,
        token: parsed.token,
      };
    }
  } catch {
    // ignore
  }
  clearCreateSession();
  return null;
}

function buildPromptEditorHrefWithReturn(studioReturnHref: string, skillIdValue: string, editorUrl?: string | null): string {
  const baseHref = normalizeStudioEditorHref(
    skillIdValue,
    editorUrl,
    `/skill-studio/prompt/${skillIdValue}`,
  );
  return withStudioReturnTo(baseHref, studioReturnHref);
}

function normalizeMemberAiCreateReturnHref(rawHref: string | null | undefined): string {
  if (!rawHref || !rawHref.startsWith("/")) {
    return "/my-skills";
  }

  try {
    const url = new URL(rawHref, "https://codex.local");
    const normalized = `${url.pathname}${url.search}${url.hash}`;
    if (
      url.pathname === "/"
      || url.pathname === "/my-skills"
      || url.pathname === "/chat"
      || url.pathname.startsWith("/chat/")
      || url.pathname === "/skill-studio/ai-create"
      || url.pathname.startsWith("/skill-studio/ai-create/")
      || /^\/skills\/[^/]+\/run(?:\/|$)/.test(url.pathname)
    ) {
      return normalized;
    }
  } catch {
    // Fall through to the member-safe fallback.
  }

  return "/my-skills";
}

function getStudioToolLabel(toolName: string): string {
  switch (toolName) {
    case "propose_plan": return "提交方案征求确认";
    case "confirm_requirements": return "确认需求";
    case "create_skill_from_chat": return "创建技能";
    case "preview_skill": return "预览技能";
    case "test_skill_prompt": return "测试提示词";
    case "update_skill_prompt": return "更新技能";
    case "eval_skill": return "评估技能";
    default: return toolName;
  }
}

// ─── Types ──────────────────────────────────────────────────────────

type StudioToolInvocationPayload = {
  toolCallId: string;
  toolName: string;
  args: Record<string, unknown>;
  state: string;
  result?: unknown;
};

type StudioRequestMessage = {
  role: "user" | "assistant";
  content: string;
  parts: Array<
    | { type: "text"; text: string }
    | { type: "tool-invocation"; toolInvocation: StudioToolInvocationPayload }
  >;
};

function getCurrentTurnMessages(messages: Message[]): Message[] {
  const latestUserIndex = messages.reduce(
    (acc, message, index) => (message.role === "user" ? index : acc),
    -1,
  );
  return latestUserIndex >= 0 ? messages.slice(latestUserIndex + 1) : messages;
}

function findLatestPendingStudioTool(messages: Message[]): { toolName: string; state: string } | null {
  const turnMessages = getCurrentTurnMessages(messages);
  for (let i = turnMessages.length - 1; i >= 0; i--) {
    const message = turnMessages[i];
    if (message.role !== "assistant" || !Array.isArray(message.parts)) continue;

    for (let j = message.parts.length - 1; j >= 0; j--) {
      const part = message.parts[j];
      if (part.type !== "tool-invocation" || !("toolInvocation" in part)) continue;
      const toolInvocation = part.toolInvocation;
      if (toolInvocation.state !== "result" && typeof toolInvocation.toolName === "string") {
        return { toolName: toolInvocation.toolName, state: toolInvocation.state };
      }
    }
  }
  return null;
}

function hasCurrentTurnAssistantText(messages: Message[]): boolean {
  return getCurrentTurnMessages(messages).some((message) => {
    if (message.role !== "assistant") return false;
    if (typeof message.content === "string" && message.content.trim().length > 0) {
      return true;
    }
    return Array.isArray(message.parts) && message.parts.some((part) => (
      part.type === "text" &&
      "text" in part &&
      typeof part.text === "string" &&
      part.text.trim().length > 0
    ));
  });
}

function isScrollNearBottom(el: HTMLElement, slack = 64): boolean {
  return el.scrollTop + el.clientHeight + slack >= el.scrollHeight;
}

function normalizeStudioMessages(messages: Message[]): StudioRequestMessage[] {
  return messages.flatMap((message) => {
    if (message.role !== "user" && message.role !== "assistant") {
      return [];
    }

    const parts: StudioRequestMessage["parts"] = [];
    if (Array.isArray(message.parts)) {
      for (const part of message.parts) {
        if (part.type === "text") {
          parts.push({ type: "text", text: part.text });
          continue;
        }
        if (part.type === "tool-invocation" && "toolInvocation" in part) {
          const inv = part.toolInvocation;
          const resultPayload =
            "result" in inv && inv.result !== undefined
              ? { result: inv.result }
              : {};
          parts.push({
            type: "tool-invocation",
            toolInvocation: {
              toolCallId: inv.toolCallId,
              toolName: inv.toolName,
              args: (inv.args ?? {}) as Record<string, unknown>,
              state: inv.state,
              ...resultPayload,
            },
          });
        }
      }
    }

    return [{
      role: message.role,
      content: message.content ?? "",
      parts,
    }];
  });
}

const SOLIDIFY_SPECIALTY_LABELS: Record<string, string> = {
  general_inpatient_pharmacy: "住院药学（通用）",
  neurology: "神经内科/卒中",
  cardiology: "心血管",
  gastroenterology: "消化/肝胆",
  icu: "重症医学",
};

function summarizeSolidifyDerivation(
  derived?: {
    name?: string;
    template_parameters?: {
      specialty_focus?: string;
      attention_points?: string[];
    };
  },
): string {
  const params = derived?.template_parameters ?? {};
  const specialty = params.specialty_focus || "general_inpatient_pharmacy";
  const specialtyLabel = SOLIDIFY_SPECIALTY_LABELS[specialty] || specialty;
  const points = Array.isArray(params.attention_points) && params.attention_points.length > 0
    ? params.attention_points.join("、")
    : "用药时间轴、治疗目标与疗效";
  const name = derived?.name ? `「${derived.name}」` : "这个 skill";
  return `${name} 已创建。系统按关键词推断为 ${specialtyLabel}，关注点：${points}。请在右侧编辑器确认后再使用。`;
}

// ─── Main Page ──────────────────────────────────────────────────────

export default function AICreatePage() {
  return (
    <>
      <Main fixed className="gap-6 overflow-y-auto">
        <Suspense
          fallback={
            <div className="flex min-h-[40vh] items-center justify-center text-caption-light text-muted-foreground">
              加载中...
            </div>
          }
        >
          <AICreateEntry />
        </Suspense>
      </Main>
    </>
  );
}

function AICreateEntry() {
  const searchParams = useSearchParams();
  const { user } = useAuth();
  const [clinicalMode, setClinicalMode] = useState(searchParams.get("mode") === "clinical");
  if (clinicalMode) {
    return (
      <div className="flex min-h-0 flex-1 flex-col gap-3">
        <div>
          <Button type="button" variant="ghost" size="sm" onClick={() => setClinicalMode(false)}>
            <ArrowLeft className="mr-2 h-4 w-4" />返回 Skill / Workflow 选择
          </Button>
        </div>
        <ClinicalMethodAuthoringPanel />
      </div>
    );
  }
  // "用对话修改" deep-links here with an exact baseline version; revise skips
  // steps 1-2 and starts a session directly on that version.
  const reviseObjectType = searchParams.get("object_type");
  const reviseSkillId = searchParams.get("skill_id");
  const reviseVersionId = searchParams.get("version_id");
  if (
    searchParams.get("mode") === "revise" &&
    (reviseObjectType === "skill" || reviseObjectType === "workflow") &&
    reviseSkillId &&
    reviseVersionId
  ) {
    return (
      <ReviseAuthoringEntry
        objectType={reviseObjectType}
        skillId={reviseSkillId}
        versionId={reviseVersionId}
      />
    );
  }
  return <CapabilityAuthoringShell onChooseClinical={user?.role === "admin" ? () => setClinicalMode(true) : undefined} />;
}

function ClinicalMethodAuthoringPanel() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestedProductId = searchParams.get("product_id");
  const studioReturnHref = isAdmin
    ? normalizeStudioReturnHref(searchParams.get("returnTo"))
    : normalizeMemberAiCreateReturnHref(searchParams.get("returnTo"));
  const leaveIntentRef = useRef<"studio" | "history" | null>(null);
  const suppressNextPopStateRef = useRef(false);
  const allowHistoryLeaveRef = useRef(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const shouldAutoScrollRef = useRef(true);
  const [streamError, setStreamError] = useState<string | null>(null);
  const [creationToken, setCreationToken] = useState<string | null>(null);
  const [leaveConfirmOpen, setLeaveConfirmOpen] = useState(false);
  const [inlineEditorDirty, setInlineEditorDirty] = useState(false);
  const [creatingBlueprintKind, setCreatingBlueprintKind] = useState<string | null>(null);
  const [solidifySummary, setSolidifySummary] = useState<string | null>(null);
  const [structuredSelectorOpen, setStructuredSelectorOpen] = useState(Boolean(requestedProductId));

  // Inline editor state
  const [skillId, setSkillId] = useState<string | null>(null);
  const [editorRefreshTrigger, setEditorRefreshTrigger] = useState(0);
  const processedToolCallIdsRef = useRef<Set<string>>(new Set());

  // Max files from backend config
  const [maxFiles, setMaxFiles] = useState(DEFAULT_MAX_FILES);
  const [productIntentResolutionEnabled, setProductIntentResolutionEnabled] = useState(false);
  useEffect(() => {
    getFeatureFlags()
      .then((f) => {
        setMaxFiles(f.studio_max_files || DEFAULT_MAX_FILES);
        setProductIntentResolutionEnabled(Boolean(f.product_registry_llm_intent));
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (isAdmin && requestedProductId) {
      setStructuredSelectorOpen(true);
    }
  }, [isAdmin, requestedProductId]);

  // Attached files — selected before skill creation (with role tags)
  const [attachedFiles, setAttachedFiles] = useState<SelectedFileWithRole[]>([]);
  const [filePickerOpen, setFilePickerOpen] = useState(false);

  // Pending note for AI: file change notification
  const [pendingNote, setPendingNote] = useState<string | null>(null);
  const [lastConfirmedFileIds, setLastConfirmedFileIds] = useState<Set<string> | null>(null);
  const prevFilesRef = useRef<Map<string, LibraryFile>>(new Map());

  // Artifact panel — used only before skill creation (after that, editor replaces it)
  const { artifactData, isOpen: artifactOpen, openArtifact, closeArtifact } = useArtifactPanel();

  // ─── Restore session on mount ──────────────────────────────────

  useEffect(() => {
    // Sync skillId from URL. Fresh navigation (no ?skill=) → clean state.
    // Page refresh with ?skill=xxx → restore editor + token.
    const urlSkill = searchParams.get("skill");
    if (urlSkill) {
      setSkillId(urlSkill);
      const savedSession = loadCreateSession();
      if (savedSession?.skillId === urlSkill) {
        setCreationToken(savedSession.token);
      }
    } else {
      setSkillId(null);
      setCreationToken(null);
      clearCreateSession();
      processedToolCallIdsRef.current.clear();
    }
  }, [searchParams]);

  // Sync skillId to URL
  const updateSkillSession = useCallback(
    (newSkillId: string, newToken?: string) => {
      setSkillId(newSkillId);
      const nextParams = new URLSearchParams(searchParams.toString());
      nextParams.set("skill", newSkillId);
      router.replace(`?${nextParams.toString()}`, { scroll: false });
      if (newToken) {
        setCreationToken(newToken);
        saveCreateSession(newSkillId, newToken);
      }
    },
    [router, searchParams]
  );

  const handleCreateFromProductType = useCallback(async (option: ProductTypeOption) => {
    if (!isAdmin) {
      setStreamError("结构化创建仅管理员可用。普通用户请继续通过对话描述需求。");
      return;
    }
    setStreamError(null);
    setCreatingBlueprintKind(option.artifactKind);
    try {
      const creation = buildClinicalProductCreation(option);
      const result = creation.owner === "product_registry"
        ? await createSkillPlatformDraft(creation.payload)
        : creation.owner === "decision_tree"
          ? await createSkillFromDecisionTreeTemplate(creation.payload)
          : creation.owner === "weighted_scoring"
            ? await createSkillFromWeightedScoringTemplate(creation.payload)
            : await createSkillFromBlueprint(creation.payload);
      updateSkillSession(result.skill_id);
      setSolidifySummary(
        option.productId
          ? `已根据 ProductRegistry 创建 ${option.title} draft。该版本尚未发布，请在右侧编辑器确认三轴、输入契约和 Pilot 状态后再发布。`
          : option.archetype === "decision_tree"
          ? "已创建 PPI/SUP 决策树 skill。该版本通过关键词扫描 + 决策分支生成结果（开发演示），请在右侧编辑器确认说明后再运行。"
          : option.archetype === "weighted_scoring"
            ? "已创建集采药品综合评分 skill。该版本使用确定性加权评分生成 artifact，请在右侧评分页签用结构化样例预览后再运行。"
            : null
      );
      if (option.productId) {
        toast.success(`已创建 ${option.title} draft`);
      } else if (option.archetype === "decision_tree") {
        toast.success("已创建 PPI/SUP 决策树 skill");
      } else if (option.archetype === "weighted_scoring") {
        toast.success("已创建集采药品综合评分 skill");
      }
      setEditorRefreshTrigger((n) => n + 1);
    } catch (err) {
      if (err instanceof ApiRequestError && err.error_code === "confirmation_answers_required") {
        setStreamError("请先在预览三轴中补全创建前确认。");
      } else {
        setStreamError(err instanceof Error ? err.message : "创建 artifact-first skill 失败");
      }
    } finally {
      setCreatingBlueprintKind(null);
    }
  }, [isAdmin, updateSkillSession]);

  // ─── useChat ───────────────────────────────────────────────────

  const {
    messages,
    input,
    setInput,
    data,
    handleSubmit,
    append,
    status,
    reload,
    error,
  } = useChat({
    api: STUDIO_AI_CREATE_API,
    headers: userHeaders(),
    experimental_prepareRequestBody: ({ messages: msgs }) => {
      return {
        messages: normalizeStudioMessages(msgs),
        ...(creationToken ? { creation_token: creationToken } : {}),
        ...(attachedFiles.length > 0 ? { file_ids: attachedFiles.map(f => f.file.file_id) } : {}),
      };
    },
    onFinish: (_message, options) => {
      if (options.finishReason === "error") {
        setStreamError("AI 回复出错，请重试");
      }
    },
    onError: (err) => {
      setStreamError(err.message || "网络错误，请重试");
    },
  });

  const handleCreateFromChatDraft = useCallback(async (option: ProductTypeOption) => {
    if (!isAdmin) {
      setStreamError("固化为结构化临床方法仅管理员可用。普通用户请继续通过对话描述需求。");
      return;
    }
    const creation = buildClinicalChatDraftCreation(option, messages, input);
    const conversationText = creation.conversation_text;
    if (!conversationText.trim()) {
      setStreamError("请先输入一段创建目标，或先通过对话描述你想固化的 skill。");
      return;
    }
    setStreamError(null);
    setCreatingBlueprintKind(`${option.artifactKind}:chat-draft`);
    try {
      const result = await createSkillFromChatDraft(creation);
      updateSkillSession(result.skill_id);
      const summary = summarizeSolidifyDerivation(result.derived);
      setSolidifySummary(summary);
      toast.success("已按关键词推断固化为住院药历 skill");
      setInput("");
      setEditorRefreshTrigger((n) => n + 1);
    } catch (err) {
      setStreamError(err instanceof Error ? err.message : "根据对话固化 artifact-first skill 失败");
    } finally {
      setCreatingBlueprintKind(null);
    }
  }, [input, isAdmin, messages, setInput, updateSkillSession]);

  // ─── Scan tool results for skillId + token + refresh ────────

  useEffect(() => {
    for (let i = messages.length - 1; i >= 0; i--) {
      const msg = messages[i];
      if (!msg.parts) continue;
      for (let j = msg.parts.length - 1; j >= 0; j--) {
        const part = msg.parts[j];
        if (part.type !== "tool-invocation" || !("toolInvocation" in part)) continue;
        const inv = part.toolInvocation;
        if (inv.state !== "result") continue;

        const tcId = inv.toolCallId;

        // create_skill_from_chat → extract skillId + token + trigger refresh
        if (inv.toolName === "create_skill_from_chat") {
          try {
            const result = typeof inv.result === "string" ? JSON.parse(inv.result) : inv.result;
            if (result?.ok && result?.skill_id) {
              if (!processedToolCallIdsRef.current.has(tcId)) {
                processedToolCallIdsRef.current.add(tcId);
                updateSkillSession(result.skill_id, result.creation_token);
                setEditorRefreshTrigger((n) => n + 1);
              }
              return; // found latest creation, stop scanning
            }
          } catch { /* ignore parse errors */ }
        }

        // update_skill_prompt → trigger refresh
        if (inv.toolName === "update_skill_prompt") {
          try {
            const result = typeof inv.result === "string" ? JSON.parse(inv.result) : inv.result;
            if (result?.ok && !processedToolCallIdsRef.current.has(tcId)) {
              processedToolCallIdsRef.current.add(tcId);
              setEditorRefreshTrigger((n) => n + 1);
            }
          } catch { /* ignore */ }
        }
      }
    }
  }, [messages, updateSkillSession]);

  // ─── Scan for confirm_requirements complete → update confirmed snapshot ──
  // Uses a ref to avoid setting state with a new Set every render (prevents infinite loop).
  const lastConfirmedSnapshotRef = useRef<string>("");
  useEffect(() => {
    for (let i = messages.length - 1; i >= 0; i--) {
      const msg = messages[i];
      if (msg.role !== "assistant" || !msg.parts) continue;
      for (let j = msg.parts.length - 1; j >= 0; j--) {
        const part = msg.parts[j];
        if (part.type !== "tool-invocation" || !("toolInvocation" in part)) continue;
        const inv = part.toolInvocation;
        if (inv.toolName !== "confirm_requirements" || inv.state !== "result") continue;
        try {
          const result = typeof inv.result === "string" ? JSON.parse(inv.result) : inv.result;
          if (result?.status === "complete") {
            const roles = result?.confirmed_args?.file_roles;
            const idList = Array.isArray(roles)
              ? (roles as Array<{ file_id: string }>).map(f => f.file_id).sort()
              : [];
            const snapshot = idList.join(",");
            // Only update state if the confirmed set actually changed
            if (snapshot !== lastConfirmedSnapshotRef.current) {
              lastConfirmedSnapshotRef.current = snapshot;
              setLastConfirmedFileIds(new Set(idList));
              setPendingNote(null);
            }
            return;
          }
        } catch { /* ignore */ }
      }
    }
  }, [messages]);

  // Track whether the conversation has any assistant reply (for first-time note)
  const hasAssistantReplyRef = useRef(false);
  useEffect(() => {
    if (messages.some(m => m.role === "assistant")) {
      hasAssistantReplyRef.current = true;
    }
  }, [messages]);

  // ─── Attachment change → generate pending note ──
  // Only depends on attachedFiles and lastConfirmedFileIds (NOT messages)
  // to avoid re-triggering on every assistant reply.
  useEffect(() => {
    const currentIds = new Set(attachedFiles.map(s => s.file.file_id));
    attachedFiles.forEach(s => prevFilesRef.current.set(s.file.file_id, s.file));

    if (lastConfirmedFileIds === null) {
      // Never confirmed
      if (currentIds.size === 0) {
        setPendingNote(null);
        return;
      }
      if (hasAssistantReplyRef.current) {
        const fileList = attachedFiles.map(s => `${s.file.original_name} (${s.file.file_id}) → ${ROLE_LABELS[s.role]}`).join(", ");
        setPendingNote(`[附件已添加] 当前附件: ${fileList}。请确认文件角色。`);
      }
      return;
    }

    // Has confirmed → compare
    const eq = currentIds.size === lastConfirmedFileIds.size &&
      [...currentIds].every(id => lastConfirmedFileIds.has(id));
    if (eq) {
      setPendingNote(null);
      return;
    }

    // Mismatch → generate "re-confirm" note
    const addedIds = [...currentIds].filter(id => !lastConfirmedFileIds.has(id));
    const removedIds = [...lastConfirmedFileIds].filter(id => !currentIds.has(id));
    const addedNames = attachedFiles
      .filter(s => addedIds.includes(s.file.file_id))
      .map(s => `${s.file.original_name} (${s.file.file_id}) → ${ROLE_LABELS[s.role]}`);
    const removedNames = removedIds.map(id => {
      const prev = prevFilesRef.current.get(id);
      return prev ? `${prev.original_name} (${id})` : id;
    });
    const parts: string[] = [];
    if (addedNames.length) parts.push(`新增: ${addedNames.join(", ")}`);
    if (removedNames.length) parts.push(`移除: ${removedNames.join(", ")}`);
    const currentList = attachedFiles.map(s => `${s.file.original_name} (${s.file.file_id}) → ${ROLE_LABELS[s.role]}`).join(", ") || "无";
    setPendingNote(
      `[附件已更新] ${parts.join("；")}。当前附件: ${currentList}。请重新确认文件角色。`
    );
  }, [attachedFiles, lastConfirmedFileIds]);

  // Check data parts for error events
  const dataLen = data?.length ?? 0;
  useEffect(() => {
    if (!data || data.length === 0) return;
    const last = data[data.length - 1] as unknown;
    if (Array.isArray(last)) {
      const errPart = last.find(
        (d: Record<string, unknown>) => d?.type === "error"
      );
      if (errPart && typeof errPart === "object" && "message" in errPart) {
        const msg = String((errPart as { message: string }).message);
        setStreamError((prev) => (prev === msg ? prev : msg));
      }
    }
  }, [dataLen]); // eslint-disable-line react-hooks/exhaustive-deps

  const isLocked = status === "submitted" || status === "streaming";
  const hasPreCreateDraft = !skillId && Boolean(
    messages.length > 0 || attachedFiles.length > 0 || pendingNote || input.trim() || isLocked,
  );
  const hasPostCreateConversationDraft = Boolean(
    skillId && (attachedFiles.length > 0 || pendingNote || input.trim() || isLocked),
  );
  const hasUnsavedDraftChanges =
    hasPreCreateDraft || hasPostCreateConversationDraft || inlineEditorDirty;
  const inlineEditorHref = useMemo(
    () => (skillId ? withStudioReturnTo(`/skill-studio/prompt/${skillId}`, studioReturnHref) : null),
    [skillId, studioReturnHref],
  );

  function requestLeavePage() {
    if (hasUnsavedDraftChanges) {
      leaveIntentRef.current = "studio";
      setLeaveConfirmOpen(true);
      return;
    }
    leaveIntentRef.current = null;
    router.push(studioReturnHref);
  }

  function confirmLeavePage() {
    setLeaveConfirmOpen(false);
    if (leaveIntentRef.current === "history") {
      allowHistoryLeaveRef.current = true;
      window.history.back();
      leaveIntentRef.current = null;
      return;
    }
    leaveIntentRef.current = null;
    router.push(studioReturnHref);
  }

  useEffect(() => {
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      if (!hasUnsavedDraftChanges) {
        return;
      }
      event.preventDefault();
      event.returnValue = "";
    };

    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => {
      window.removeEventListener("beforeunload", handleBeforeUnload);
    };
  }, [hasUnsavedDraftChanges]);

  useEffect(() => {
    const handlePopState = () => {
      if (allowHistoryLeaveRef.current) {
        allowHistoryLeaveRef.current = false;
        return;
      }
      if (suppressNextPopStateRef.current) {
        suppressNextPopStateRef.current = false;
        return;
      }
      if (!hasUnsavedDraftChanges) {
        return;
      }

      leaveIntentRef.current = "history";
      setLeaveConfirmOpen(true);
      suppressNextPopStateRef.current = true;
      window.history.go(1);
    };

    window.addEventListener("popstate", handlePopState);
    return () => {
      window.removeEventListener("popstate", handlePopState);
    };
  }, [hasUnsavedDraftChanges]);

  // Track whether the current pendingNote has already been sent,
  // so we don't prepend it to every subsequent message.
  const noteSentRef = useRef(false);

  // Reset noteSentRef when pendingNote changes (new attachment diff)
  useEffect(() => {
    noteSentRef.current = false;
  }, [pendingNote]);

  // useChat keeps the optimistic user message on request errors, so append()
  // does not throw here. Reset the note marker to allow an explicit retry.
  useEffect(() => {
    if (status === "error" && pendingNote) {
      noteSentRef.current = false;
    }
  }, [status, pendingNote]);

  // Build role context string for AI
  const fileRoleContext = useMemo(() => {
    if (attachedFiles.length === 0) return "";
    return attachedFiles
      .map(s => `- ${s.file.original_name} (${s.file.file_id}) → ${ROLE_LABELS[s.role]}`)
      .join("\n");
  }, [attachedFiles]);

  // Track if we've sent the initial role context (first message with files)
  const initialRoleSentRef = useRef(false);
  useEffect(() => { initialRoleSentRef.current = false; }, [attachedFiles]);

  const submitWithNote = useCallback(async (userText: string) => {
    let content = userText.trim();
    // Prepend note only once — subsequent sends won't include it again.
    if (pendingNote && !noteSentRef.current) {
      content = content ? `${pendingNote}\n\n${content}` : pendingNote;
      noteSentRef.current = true;
    } else if (fileRoleContext && !initialRoleSentRef.current && messages.length === 0) {
      // First message with files: include role context so AI knows file purposes
      content = `[用户已标注文件角色]\n${fileRoleContext}\n\n${content}`;
      initialRoleSentRef.current = true;
    }
    if (!content) return;
    setStreamError(null);
    setInput("");
    shouldAutoScrollRef.current = true;
    try {
      await append({ role: "user", content });
    } catch {
      // network error — allow re-sending the note
      noteSentRef.current = false;
    }
  }, [append, fileRoleContext, messages.length, pendingNote, setInput]);

  // Note-only send is allowed only if note hasn't been sent yet.
  // After note is sent, user needs to type something to send again.
  const hasUnsent = !!pendingNote && !noteSentRef.current;
  const canSubmit = (input.trim().length > 0 || hasUnsent) && !isLocked;
  const busyStatus = useMemo(() => {
    if (!isLocked) return null;
    const pendingTool = findLatestPendingStudioTool(messages);
    if (pendingTool) {
      return `正在执行：${getStudioToolLabel(pendingTool.toolName)}...`;
    }
    return "AI 处理中...";
  }, [isLocked, messages]);
  const hasStreamingAssistantText = useMemo(
    () => hasCurrentTurnAssistantText(messages),
    [messages],
  );
  const showBusyStatusBubble = !!busyStatus && !hasStreamingAssistantText;

  useEffect(() => {
    if (!shouldAutoScrollRef.current) return;
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages, busyStatus, showBusyStatusBubble]);

  const handleMessageListScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    // Keep this handler ref-only so scroll events do not trigger React renders.
    shouldAutoScrollRef.current = isScrollNearBottom(el);
  }, []);

  const wrappedHandleSubmit = useCallback(
    (e: React.FormEvent) => {
      e.preventDefault();
      void submitWithNote(input);
    },
    [submitWithNote, input]
  );

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
      if (e.key === "Enter" && e.shiftKey && canSubmit) {
        e.preventDefault();
        void submitWithNote(input);
      }
    },
    [submitWithNote, input, canSubmit]
  );

  const hasEditor = !!skillId;

  return (
    <>
      <Header
        breadcrumbs={[
          { label: "创作中心", href: hasUnsavedDraftChanges ? undefined : studioReturnHref },
          { label: "AI 对话创建" },
        ]}
      />
      <section className="min-h-0 flex-1 overflow-hidden rounded-[12px] border border-faint bg-card shadow-sm">
        <div className="flex h-full min-h-0 overflow-hidden">
          <div className="flex h-full min-w-[360px] w-[45%] flex-col">
            <div className="flex items-center gap-3 border-b border-faint bg-card px-4 py-3">
              <Button variant="ghost" size="icon" className="h-8 w-8" onClick={requestLeavePage}>
                <ArrowLeft className="h-4 w-4" />
              </Button>
              <h1 className="text-caption font-semibold text-foreground">
                AI 对话创建
              </h1>
              {hasUnsavedDraftChanges ? (
                <Badge
                  variant="outline"
                  className="border-warning-border bg-warning-bg text-warning-fg text-badge"
                >
                  有未保存修改
                </Badge>
              ) : null}
            </div>

            <div
              ref={scrollRef}
              data-testid="ai-create-message-list"
              className="flex-1 space-y-4 overflow-y-auto p-4"
              onScroll={handleMessageListScroll}
            >
              {messages.length === 0 && (
                <div className="mx-auto mt-10 max-w-2xl space-y-5">
                  <div className="rounded-[12px] border border-faint bg-secondary/40 px-5 py-5 text-sm">
                    <div className="space-y-2">
                      <Badge variant="outline" className="text-[10px]">对话创建</Badge>
                      <h2 className="text-base font-semibold text-foreground">描述你想创建的 Skill</h2>
                      <p className="leading-6 text-muted-foreground">
                        直接说明目标、输入材料和期望输出；也可以先附加指南、表格、规则说明或样例文件。
                      </p>
                      {isAdmin ? (
                        <p className="text-xs leading-5 text-muted-foreground">
                          要创建病历质控、用药点评、PPI 或医保申诉等结构化方法，请展开下方“选择结构化方法类型”。
                        </p>
                      ) : null}
                      {requestedProductId ? (
                        <p className="rounded-md border border-info-border bg-info-bg px-3 py-2 text-xs leading-5 text-info-fg">
                          已收到参考方向：{requestedProductId}。请在下方继续描述具体需求，系统仍按对话流程创建草案。
                        </p>
                      ) : null}
                    </div>
                  </div>
                  {isAdmin ? (
                    <Collapsible
                      open={structuredSelectorOpen}
                      onOpenChange={setStructuredSelectorOpen}
                      className="rounded-[12px] border border-dashed border-faint bg-card"
                    >
                      <CollapsibleTrigger className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left">
                        <div className="space-y-1">
                          <div className="text-sm font-semibold text-foreground">选择结构化方法类型</div>
                          <div className="text-xs leading-5 text-muted-foreground">
                            已明确要做病历质控、用药点评、PPI 或医保申诉时再展开；否则直接用上方对话描述需求。
                          </div>
                        </div>
                        <ChevronDown
                          className={`h-4 w-4 shrink-0 text-muted-foreground transition-transform ${structuredSelectorOpen ? "rotate-180" : ""}`}
                          aria-hidden="true"
                        />
                      </CollapsibleTrigger>
                      <CollapsibleContent className="space-y-4 border-t border-faint px-4 py-4">
                        <ProductTypeSelector
                          creating={Boolean(creatingBlueprintKind)}
                          draftText={input}
                          displayMode="admin_declutter"
                          intentResolutionEnabled={productIntentResolutionEnabled}
                          preferredProductId={requestedProductId}
                          onCreateFromDraft={(option) => void handleCreateFromChatDraft(option)}
                          onSelect={(option) => void handleCreateFromProductType(option)}
                        />
                      </CollapsibleContent>
                    </Collapsible>
                  ) : null}
                </div>
              )}

              {messages.map((message) => (
                <MessageBubble
                  key={message.id}
                  message={message}
                  onOpenArtifact={openArtifact}
                  hasEditor={hasEditor}
                  studioReturnHref={studioReturnHref}
                  isAdmin={isAdmin}
                />
              ))}

              {showBusyStatusBubble ? <BusyStatusBubble status={busyStatus} /> : null}
            </div>
            <span className="sr-only" aria-live="polite" aria-atomic="true">
              {busyStatus ?? ""}
            </span>

            {(streamError || error) ? (
              <div className="flex items-center justify-between border-t border-danger-border bg-danger-bg px-4 py-2 text-badge text-danger-fg">
                <span>{streamError || error?.message}</span>
                <Button
                  variant="link"
                  size="sm"
                  className="ml-2 h-auto shrink-0 p-0 text-badge text-danger-fg hover:text-foreground"
                  onClick={() => {
                    setStreamError(null);
                    shouldAutoScrollRef.current = true;
                    reload();
                  }}
                >
                  重试
                </Button>
              </div>
            ) : null}

            {solidifySummary ? (
              <div className="flex items-start justify-between gap-3 border-t border-warning-border bg-warning-bg px-4 py-2 text-badge leading-5 text-warning-fg">
                <span>{solidifySummary}</span>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className="h-5 w-5 shrink-0 p-0 text-warning-fg hover:bg-warning-bg"
                  onClick={() => setSolidifySummary(null)}
                  aria-label="关闭固化提示"
                >
                  <X className="h-3.5 w-3.5" />
                </Button>
              </div>
            ) : null}

            {pendingNote ? (
              <div className="border-t border-warning-border bg-warning-bg px-4 py-1.5 text-badge text-warning-fg">
                附件已变更，下次发送时将通知 AI {lastConfirmedFileIds ? "重新" : ""}确认文件角色
              </div>
            ) : null}

            <div className="space-y-2 border-t border-faint bg-card p-4">
              {isAdmin && !skillId && messages.length > 0 ? (
                <div className="flex items-center justify-between gap-3 rounded-md border border-faint bg-secondary/40 px-3 py-2 text-xs">
                  <span className="text-muted-foreground">
                    已有对话草稿，可以直接固化成住院药历 skill。
                  </span>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={isLocked || Boolean(creatingBlueprintKind)}
                    onClick={() => void handleCreateFromChatDraft(PHASE1_INPATIENT_PRODUCT_OPTION)}
                  >
                    固化为住院药历
                  </Button>
                </div>
              ) : null}
              {attachedFiles.length > 0 ? (
                <div className="flex flex-wrap gap-1.5">
                  {attachedFiles.map((sel) => (
                    <Badge
                      key={sel.file.file_id}
                      variant="secondary"
                      className="flex items-center gap-1 pr-1 text-badge"
                    >
                      <span className="max-w-[140px] truncate">{sel.file.original_name}</span>
                      <span className="text-[10px] text-primary">{ROLE_LABELS[sel.role]}</span>
                      {!skillId && !isLocked ? (
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          className="ml-0.5 h-4 w-4 rounded-full p-0 hover:bg-secondary"
                          onClick={() =>
                            setAttachedFiles((prev) =>
                              prev.filter((x) => x.file.file_id !== sel.file.file_id),
                            )
                          }
                        >
                          <X className="h-3 w-3" />
                        </Button>
                      ) : null}
                    </Badge>
                  ))}
                </div>
              ) : null}

              <form onSubmit={wrappedHandleSubmit} className="flex gap-2">
                {!skillId ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    onClick={() => setFilePickerOpen(true)}
                    disabled={isLocked || attachedFiles.length >= maxFiles}
                    className="h-[44px] w-[44px] shrink-0 text-muted-foreground hover:text-foreground"
                    title="附加数据文件"
                  >
                    <Paperclip className="h-4 w-4" />
                  </Button>
                ) : null}
                <Textarea
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  onKeyDown={handleKeyDown}
                  placeholder={
                    attachedFiles.length > 0
                      ? "已附加文件，描述你想创建的技能..."
                      : "描述你想创建的技能..."
                  }
                  className="min-h-[44px] max-h-[120px] resize-none text-sm"
                  rows={1}
                />
                <Button
                  type="submit"
                  size="icon"
                  disabled={!canSubmit}
                  className="h-[44px] w-[44px] shrink-0"
                  aria-label={isLocked ? "AI 处理中" : "发送"}
                  title={isLocked ? "AI 处理中" : "发送"}
                >
                  {isLocked ? (
                    <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                  ) : (
                    <Send className="h-4 w-4" />
                  )}
                </Button>
              </form>
            </div>

            <EnhancedFilePicker
              referenceDocumentsOnly
              open={filePickerOpen}
              onClose={() => setFilePickerOpen(false)}
              onConfirm={(selections) => {
                setAttachedFiles((prev) => {
                  const existingIds = new Set(prev.map((s) => s.file.file_id));
                  const newSelections = selections.filter(
                    (s) => !existingIds.has(s.file.file_id),
                  );
                  return [...prev, ...newSelections];
                });
                setFilePickerOpen(false);
              }}
              excludeFileIds={new Set(attachedFiles.map((s) => s.file.file_id))}
              maxFiles={maxFiles}
            />
          </div>

          <div className="flex-1 overflow-hidden border-l border-faint">
            {hasEditor ? (
              <InlineSkillEditor
                skillId={skillId}
                refreshTrigger={editorRefreshTrigger}
                fullEditorHref={inlineEditorHref ?? undefined}
                showFullEditorLink={isAdmin}
                onDirtyChange={setInlineEditorDirty}
              />
            ) : (
              <div className="flex h-full items-center justify-center px-8">
                <EmptyState
                  title="等待技能草稿生成"
                  description="继续在左侧描述需求、上传附件并确认文件角色。生成成功后，这里会自动切到内联编辑器。"
                />
              </div>
            )}
          </div>
        </div>
      </section>

      {artifactOpen && artifactData ? (
        <Dialog open onOpenChange={(open) => { if (!open) closeArtifact(); }}>
          <DialogContent className="h-[90vh] max-w-[95vw] p-0">
            <ArtifactPanel data={artifactData} onClose={closeArtifact} />
          </DialogContent>
        </Dialog>
      ) : null}

      <AlertDialog
        open={leaveConfirmOpen}
        onOpenChange={(open) => {
          setLeaveConfirmOpen(open);
          if (!open) {
            leaveIntentRef.current = null;
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>离开 AI 对话创建页？</AlertDialogTitle>
            <AlertDialogDescription>
              当前页面里还有未保存的对话草稿、附件变更或内联编辑修改。现在离开会丢失这些本地状态。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>继续留在当前页</AlertDialogCancel>
            <AlertDialogAction onClick={confirmLeavePage}>
              放弃修改并离开
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

// ─── Message Bubble ─────────────────────────────────────────────────

function MessageBubble({
  message,
  onOpenArtifact,
  hasEditor,
  studioReturnHref,
  isAdmin,
}: {
  message: Message;
  onOpenArtifact?: (data: import("@/components/chat/ArtifactPanel").ArtifactPanelData) => void;
  hasEditor?: boolean;
  studioReturnHref: string;
  isAdmin: boolean;
}) {
  const isUser = message.role === "user";

  return (
    <div className={`flex ${isUser ? "justify-end" : "justify-start"}`}>
      <div
        className={`max-w-[85%] px-4 py-3 rounded-xl text-sm leading-relaxed ${
          isUser
            ? "bg-primary text-primary-foreground"
            : "bg-muted text-foreground"
        }`}
      >
        {message.parts && message.parts.length > 0
          ? message.parts.map((part, i) => {
              if (part.type === "text") {
                return isUser ? (
                  <span key={i}>{part.text}</span>
                ) : (
                  <MarkdownRenderer
                    key={i}
                    content={part.text}
                    enableArtifactPanel={!!onOpenArtifact}
                    onOpenArtifact={onOpenArtifact}
                  />
                );
              }
              if (part.type === "tool-invocation" && "toolInvocation" in part) {
                return (
                  <ToolResultCard
                    key={i}
                    inv={part.toolInvocation}
                    onOpenArtifact={onOpenArtifact}
                    hasEditor={hasEditor}
                    studioReturnHref={studioReturnHref}
                    isAdmin={isAdmin}
                  />
                );
              }
              return null;
            })
          : isUser ? (
              <span>{message.content}</span>
            ) : (
              <MarkdownRenderer content={message.content} enableArtifactPanel={!!onOpenArtifact} onOpenArtifact={onOpenArtifact} />
            )}
      </div>
    </div>
  );
}

function BusyStatusBubble({ status }: { status: string }) {
  return (
    <div className="flex justify-start">
      <div
        aria-hidden="true"
        data-testid="ai-create-busy-status"
        className="flex max-w-[85%] items-center gap-2 rounded-xl bg-muted px-4 py-3 text-sm leading-relaxed text-muted-foreground"
      >
        <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
        <span>{status}</span>
      </div>
    </div>
  );
}

// ─── Tool Result Card ────────────────────────────────────────────────

function ToolResultCard({
  inv,
  onOpenArtifact,
  hasEditor,
  studioReturnHref,
  isAdmin,
}: {
  inv: {
    toolCallId: string;
    toolName: string;
    args: Record<string, unknown>;
    state: string;
    result?: unknown;
  };
  onOpenArtifact?: (data: import("@/components/chat/ArtifactPanel").ArtifactPanelData) => void;
  hasEditor?: boolean;
  studioReturnHref: string;
  isAdmin: boolean;
}) {
  const [open, setOpen] = useState(false);
  const isComplete = inv.state === "result";

  const parsedResult = useMemo(() => {
    if (!inv.result) return null;
    const text = typeof inv.result === "string" ? inv.result : JSON.stringify(inv.result);
    try {
      return JSON.parse(text);
    } catch {
      return null;
    }
  }, [inv.result]);

  const isSuccess = parsedResult?.ok === true;

  const toolLabel = useMemo(() => getStudioToolLabel(inv.toolName), [inv.toolName]);

  const warnings = Array.isArray(parsedResult?.warnings)
    ? parsedResult.warnings.filter((w: unknown): w is string => typeof w === "string")
    : [];

  return (
    <div className="mt-2 space-y-2">
      <Collapsible open={open} onOpenChange={setOpen}>
        <div className="rounded-md border border-faint bg-card overflow-hidden">
          <CollapsibleTrigger className="w-full flex items-center gap-2 px-3 py-2 text-badge text-muted-foreground hover:bg-secondary transition-colors">
            {isComplete ? (
              <span className={isSuccess ? "text-success-fg" : "text-danger-fg"}>
                {isSuccess ? "\u2713" : "\u2717"}
              </span>
            ) : (
              <span className="text-muted-foreground animate-pulse">{"\u2022"}</span>
            )}
            <span className="font-medium">{toolLabel}</span>
          </CollapsibleTrigger>
          <CollapsibleContent>
            <div className="px-3 pb-2 text-badge">
              <CodeArtifact code={JSON.stringify(inv.args, null, 2)} language="json" showOpenInPanel={!!onOpenArtifact} onOpenInPanel={onOpenArtifact} />
              {inv.result != null && (
                <div className="mt-1">
                  <CodeArtifact
                    code={typeof inv.result === "string"
                      ? inv.result
                      : JSON.stringify(inv.result as Record<string, unknown>, null, 2)}
                    language="json"
                    showOpenInPanel={!!onOpenArtifact}
                    onOpenInPanel={onOpenArtifact}
                  />
                </div>
              )}
            </div>
          </CollapsibleContent>
        </div>
      </Collapsible>

      {/* propose_plan result card */}
      {isComplete && isSuccess && inv.toolName === "propose_plan" && parsedResult?.plan && (
        <div className="rounded-md border border-info-border bg-info-bg p-3 space-y-2">
          <div className="flex items-center gap-2">
            <span className="text-primary text-caption font-medium">方案待确认</span>
            <Badge variant="secondary" className="text-badge">
              {parsedResult.plan.proposed_runtime_mode}
            </Badge>
          </div>

          {parsedResult.plan.understood_intent && (
            <div className="text-badge">
              <p className="font-medium text-foreground mb-0.5">我理解到的需求：</p>
              <p className="text-muted-foreground">{parsedResult.plan.understood_intent}</p>
            </div>
          )}

          {(() => {
            const rawJudgements = parsedResult.plan.file_role_judgements;
            if (!Array.isArray(rawJudgements)) return null;
            const judgements = rawJudgements.filter(
              (j: unknown): j is { file_id: string; proposed_role: string; reason?: string } =>
                !!j && typeof j === "object"
                && typeof (j as { file_id?: unknown }).file_id === "string"
                && typeof (j as { proposed_role?: unknown }).proposed_role === "string"
            );
            if (judgements.length === 0) return null;
            return (
              <div className="text-badge space-y-1">
                <p className="font-medium text-foreground mb-0.5">文件角色判定：</p>
                <ul className="space-y-0.5 list-disc pl-4 text-muted-foreground">
                  {judgements.map((j, idx) => (
                    <li key={idx}>
                      <code className="text-foreground">{j.file_id}</code>
                      {" → "}
                      <Badge variant="secondary" className="text-badge mx-1">
                        {j.proposed_role}
                      </Badge>
                      {typeof j.reason === "string" && j.reason ? (
                        <span>{j.reason}</span>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </div>
            );
          })()}

          {(() => {
            const rawQuestions = parsedResult.plan.questions_for_user;
            if (!Array.isArray(rawQuestions)) return null;
            const questions = rawQuestions.filter(
              (q: unknown): q is string => typeof q === "string" && q.length > 0
            );
            if (questions.length === 0) return null;
            return (
              <div className="text-badge space-y-1">
                <p className="font-medium text-foreground mb-0.5">想请你确认：</p>
                <ul className="space-y-0.5 list-disc pl-4 text-muted-foreground">
                  {questions.map((q, idx) => (
                    <li key={idx}>{q}</li>
                  ))}
                </ul>
              </div>
            );
          })()}

          <p className="text-badge text-muted-foreground italic">
            请在下方回复确认或提出调整意见。
          </p>
        </div>
      )}

      {/* preview_skill result card */}
      {isComplete && isSuccess && inv.toolName === "preview_skill" && parsedResult?.preview && (
        <div className="rounded-md border border-info-border bg-info-bg p-3 space-y-1.5">
          <div className="flex items-center gap-2">
            <span className="text-primary text-caption font-medium">技能预览</span>
            <Badge variant="secondary" className="text-badge">
              {parsedResult.preview.skill_name}
            </Badge>
          </div>
          {parsedResult.preview.clinical_intent && (
            <p className="text-badge text-muted-foreground">
              用途：{parsedResult.preview.clinical_intent}
            </p>
          )}
          {parsedResult.preview.fields_summary && (
            <div className="text-badge text-muted-foreground">
              <p className="font-medium text-foreground mb-0.5">输入字段：</p>
              <pre className="whitespace-pre-wrap">{parsedResult.preview.fields_summary}</pre>
            </div>
          )}
          {parsedResult.preview.prompt_preview && (
            <div className="text-badge text-muted-foreground">
              <p className="font-medium text-foreground mb-0.5">提示词预览：</p>
              <p className="bg-card rounded-md px-2 py-1 font-mono">
                {parsedResult.preview.prompt_preview}
              </p>
            </div>
          )}
        </div>
      )}

      {/* test_skill_prompt result card */}
      {isComplete && inv.toolName === "test_skill_prompt" && parsedResult && (
        <div className={`rounded-md border p-3 space-y-1.5 ${
          isSuccess ? "border-success-border bg-success-bg" : "border-warning-border bg-warning-bg"
        }`}>
          <div className="flex items-center gap-2">
            <span className={`text-caption font-medium ${isSuccess ? "text-success-fg" : "text-warning-fg"}`}>
              {isSuccess ? "测试结果" : "测试失败"}
            </span>
            {isSuccess && parsedResult.usage?.total_tokens && (
              <Badge variant="secondary" className="text-badge">
                {parsedResult.usage.total_tokens} tokens
              </Badge>
            )}
          </div>
          {isSuccess && parsedResult.output ? (
            <div className="text-badge bg-card rounded-md p-2 max-h-[300px] overflow-y-auto">
              <MarkdownRenderer content={parsedResult.output} />
            </div>
          ) : parsedResult.error ? (
            <p className="text-badge text-warning-fg">{parsedResult.error}</p>
          ) : null}
        </div>
      )}

      {/* update_skill_prompt result card */}
      {isComplete && isSuccess && inv.toolName === "update_skill_prompt" && parsedResult && (
        <div className="rounded-md border border-success-border bg-success-bg p-3 space-y-1">
          <div className="flex items-center gap-2">
            <span className="text-success-fg text-caption font-medium">版本已更新</span>
            {parsedResult.version_label && (
              <Badge variant="secondary" className="text-badge">
                {parsedResult.version_label}
              </Badge>
            )}
          </div>
          {hasEditor && (
            <p className="text-badge text-muted-foreground">右侧编辑器已同步最新版本</p>
          )}
          {warnings.length > 0 && (
            <div className="rounded-md border border-warning-border bg-warning-bg px-2 py-1.5 text-badge text-warning-fg space-y-1">
              {warnings.map((warning: string, index: number) => (
                <div key={index}>⚠ {warning}</div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* create_skill_from_chat success card */}
      {isComplete && isSuccess && inv.toolName === "create_skill_from_chat" && parsedResult && (
        <div className="rounded-md border border-success-border bg-success-bg p-3 space-y-2">
          <div className="flex items-center gap-2">
            <span className="text-success-fg text-caption font-medium">
              技能创建成功
            </span>
            <Badge variant="secondary" className="text-badge">
              {parsedResult.skill_name}
            </Badge>
          </div>
          {parsedResult.activation_hint && (
            <p className="text-badge text-muted-foreground">
              {parsedResult.activation_hint}
            </p>
          )}
          {warnings.length > 0 && (
            <div className="rounded-md border border-warning-border bg-warning-bg px-2 py-1.5 text-badge text-warning-fg space-y-1">
              {warnings.map((warning: string, index: number) => (
                <div key={index}>⚠ {warning}</div>
              ))}
            </div>
          )}
          {isAdmin && hasEditor ? (
            <div className="flex items-center gap-2 text-badge text-muted-foreground">
              <span>右侧编辑器已就绪</span>
              <span>·</span>
              <a
                href={buildPromptEditorHrefWithReturn(studioReturnHref, parsedResult.skill_id, parsedResult.editor_url)}
                target="_blank"
                rel="noopener noreferrer"
                className="text-foreground hover:text-primary underline"
              >
                新标签页打开完整编辑器
              </a>
            </div>
          ) : isAdmin ? (
            <Button
              size="sm"
              className="h-7 text-badge mt-1"
              onClick={() => window.open(buildPromptEditorHrefWithReturn(studioReturnHref, parsedResult.skill_id, parsedResult.editor_url), "_blank")}
            >
              进入编辑器
            </Button>
          ) : null}
        </div>
      )}
    </div>
  );
}
