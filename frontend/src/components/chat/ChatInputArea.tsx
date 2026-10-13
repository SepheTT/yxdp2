"use client";

import React, {
  useCallback,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  AlertCircle,
  ArrowUpRight,
  BookOpen,
  Bot,
  Check,
  CheckCircle2,
  File,
  Files,
  Loader2,
  Paperclip,
  Plus,
  ScanSearch,
  Square,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { Textarea } from "@/components/ui/textarea";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { toast } from "sonner";
import type { ChatModel, SkillItem } from "@/lib/api";
import { filterActivePublishedSkills } from "@/lib/skills";
import {
  ReferencedFileChips,
  type ReferencedFile,
} from "./ReferencedFileChips";

export type AttachedFile = {
  file: File;
  batchId: string;
  fileId?: string;
  uploading: boolean;
  error?: string;
  /** Parse progress: 0-100. Only tracked after upload completes. */
  parseProgress?: number;
  /** Whether KB parsing is complete and high-quality text is ready. */
  parseReady?: boolean;
  /** Set for chat-uploaded PDFs: they never enter the KB parse pipeline. */
  sourceKind?: "temporary_chat_pdf" | string;
  parseQuality?: "text_layer_fast" | string;
  /** Set when the attachment cannot be used at all (e.g. scanned PDF with no text layer). */
  readinessReason?: "fast_text_unavailable" | string;
};

type ChatInputAreaProps = {
  input: string;
  onInputChange: (e: React.ChangeEvent<HTMLTextAreaElement>) => void;
  onSubmit: (e: React.FormEvent) => void;
  onKeyDown: (e: React.KeyboardEvent<HTMLTextAreaElement>) => void;
  onStop: (event: React.MouseEvent<HTMLButtonElement>) => void;
  status: string;
  models: ChatModel[];
  modelSelectionLocked?: boolean;
  currentModel: string;
  onModelChange: (modelId: string) => Promise<void>;
  skills: SkillItem[];
  skillsLoading?: boolean;
  skillsError?: string | null;
  onRetrySkills?: () => void;
  currentUserId?: string;
  onSkillSelect: (prompt: string, skillId: string) => void;
  attachedFiles: AttachedFile[];
  onFileSelect: (e: React.ChangeEvent<HTMLInputElement>) => void;
  onRemoveFile: (index: number) => void;
  fileInputRef: React.RefObject<HTMLInputElement>;
  referencedFiles: ReferencedFile[];
  onOpenReferencePicker: () => void;
  onRemoveReference: (fileId: string) => void;
  onClearContext: () => void;
  messagesLength: number;
  canSubmit: boolean;
  hasUploadingFiles: boolean;
  documentMode?: boolean;
  documentModeLabel?: string;
  documentInputPlaceholder?: string;
  allowDocumentPicker?: boolean;
  onOpenDocumentPicker?: () => void;
  onOpenPatientRecordPicker?: () => void;
  allowTemporaryAttachments?: boolean;
  inputPlaceholder?: string;
  groundedExtractionSkill?: SkillItem | null;
  /**
   * 插在输入框动作行「左侧控件组」**最后一位**的控件（当前是「回答模式」选择框）：
   * 排序因此是 引用（加号）→ 机器人 → 问答模式。
   */
  modeControl?: React.ReactNode;
};

const ChatInputArea = React.memo(function ChatInputArea({
  input,
  onInputChange,
  onSubmit,
  onKeyDown,
  onStop,
  status,
  models,
  modelSelectionLocked = false,
  currentModel,
  onModelChange,
  skills,
  skillsLoading = false,
  skillsError = null,
  onRetrySkills,
  currentUserId,
  onSkillSelect,
  attachedFiles,
  onFileSelect,
  onRemoveFile,
  fileInputRef,
  referencedFiles,
  onOpenReferencePicker,
  onRemoveReference,
  messagesLength,
  canSubmit,
  hasUploadingFiles,
  documentMode = false,
  documentModeLabel = "仅查询当前已绑定文档",
  documentInputPlaceholder = "询问这份文档中的内容...",
  allowDocumentPicker = false,
  onOpenDocumentPicker,
  onOpenPatientRecordPicker,
  allowTemporaryAttachments = true,
  inputPlaceholder = "输入消息",
  groundedExtractionSkill = null,
  modeControl = null,
}: ChatInputAreaProps) {
  const [addOpen, setAddOpen] = useState(false);
  const [toolsOpen, setToolsOpen] = useState(false);
  const [modelChanging, setModelChanging] = useState(false);
  const [skillSearch, setSkillSearch] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const activeSkills = useMemo(() => filterActivePublishedSkills(skills), [skills]);
  const isBusy = status === "submitted" || status === "streaming";

  const filteredSkills = useMemo(() => {
    if (!skillSearch.trim()) return activeSkills;
    const query = skillSearch.toLocaleLowerCase();
    return activeSkills.filter(
      (skill) =>
        skill.skill_name.toLocaleLowerCase().includes(query) ||
        (skill.skill_code || "").toLocaleLowerCase().includes(query) ||
        (skill.skill_category || "").toLocaleLowerCase().includes(query)
    );
  }, [activeSkills, skillSearch]);

  useLayoutEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    const form = textarea.closest('form');

    const apply = () => {
      textarea.style.height = "0px";
      // 单行高度按当前字号/行高/内边距算，不写死（会话页 16px、hero 16px、手机 13px）
      const styles = window.getComputedStyle(textarea);
      const lineHeight = parseFloat(styles.lineHeight) || 24;
      const paddingY = (parseFloat(styles.paddingTop) || 0) + (parseFloat(styles.paddingBottom) || 0);
      const singleLine = Math.ceil(lineHeight + paddingY);
      const maxHeight = 160;
      const next = Math.min(Math.max(textarea.scrollHeight, singleLine), maxHeight);
      textarea.style.height = `${next}px`;
      // UI v2：**初始一行输入框**，文字与动作同一行；文字一多就长成多行输入框。
      // 只在"确实多行"时写 data-multiline="true"，否则**移除**这个属性 ——
      // 单行是 CSS 的默认态（:not([data-multiline="true"])）。这样首帧/脚本未跑时
      // 也不会落进多行布局（那会让空输入框里的文字贴在盒子顶部，看着"不垂直居中"）。
      if (!form) return;
      if (textarea.scrollHeight > singleLine + 2) form.setAttribute('data-multiline', 'true');
      else form.removeAttribute('data-multiline');
    };

    apply();
    // 首帧可能还没吃到样式表 / 字体（Next dev 下 CSS 是异步注入的），
    // 量出来的行高会偏，所以下一帧和字体就绪后各再量一次。
    // jsdom（单元测试环境）没有 requestAnimationFrame，用 setTimeout 兜底，
    // 否则测试里会抛 "window.requestAnimationFrame is not a function"。
    let cancelFollowUp = () => {};
    if (typeof window.requestAnimationFrame === "function") {
      const raf = window.requestAnimationFrame(apply);
      cancelFollowUp = () => window.cancelAnimationFrame(raf);
    } else {
      const timer = window.setTimeout(apply, 0);
      cancelFollowUp = () => window.clearTimeout(timer);
    }
    const fonts = (document as Document & { fonts?: FontFaceSet }).fonts;
    if (fonts?.ready) void fonts.ready.then(apply).catch(() => {});
    return () => cancelFollowUp();
  }, [input]);

  const handleModelSelect = useCallback(
    async (modelId: string) => {
      if (modelSelectionLocked || modelChanging) return;
      setModelChanging(true);
      try {
        await onModelChange(modelId);
        setToolsOpen(false);
      } catch {
        toast.error("切换模型失败，仍使用当前模型，请重试");
      } finally {
        setModelChanging(false);
      }
    },
    [onModelChange, modelSelectionLocked, modelChanging]
  );

  const handleSkillClick = useCallback(
    (skill: SkillItem) => {
      setToolsOpen(false);
      setSkillSearch("");
      onSkillSelect(`使用【${skill.skill_name}】能力，请输入指令：`, skill.skill_id);
    },
    [onSkillSelect]
  );

  const openAttachmentPicker = useCallback(() => {
    setAddOpen(false);
    fileInputRef.current?.click();
  }, [fileInputRef]);

  const openReferencePicker = useCallback(() => {
    setAddOpen(false);
    onOpenReferencePicker();
  }, [onOpenReferencePicker]);

  const openDocumentPicker = useCallback(() => {
    setAddOpen(false);
    onOpenDocumentPicker?.();
  }, [onOpenDocumentPicker]);

  const requestGroundedExtraction = useCallback(() => {
    if (!groundedExtractionSkill) return;
    onSkillSelect(
      `使用【${groundedExtractionSkill.skill_name}】能力，从当前文件中抽取结构化事实，并为每条事实标注可核验的原文位置。`,
      groundedExtractionSkill.skill_id,
    );
  }, [groundedExtractionSkill, onSkillSelect]);

  return (
    <div className="bg-surface px-4 pb-4 pt-2 md:px-6 md:pb-5">
      {/* 输入框列的宽度写显式 px：`max-w-3xl` = `48rem`，本项目根字号 14px → 672px；
         会话页靠 chat-hero.css 的 `.ch-session-composer > div > div{max-width:768px}` 兜到 768，
         但那是隐式依赖，稍一改动就会和消息列错开（2026-10-12 就踩过）。这里直接写 768px，
         与消息列 `max-w-[768px]` 同值。 */}
      <div className="mx-auto max-w-[768px]">
        <input
          ref={fileInputRef}
          type="file"
          multiple
          className="hidden"
          onChange={onFileSelect}
          accept=".pdf,.doc,.docx,.rtf,.txt,.md,.csv,.tsv,.xlsx,.xls,.json,.jsonl,.xml,.html,.htm,.png,.jpg,.jpeg,.bmp,.tif,.tiff"
        />

        {(attachedFiles.length > 0 || referencedFiles.length > 0) && (
          <div className="mb-2 flex flex-wrap gap-2 px-1" data-testid="composer-context-files">
            {attachedFiles.map((attachedFile, index) => {
              const isParsing =
                !attachedFile.uploading &&
                attachedFile.fileId &&
                !attachedFile.parseReady &&
                !attachedFile.error;
              const isFastTextUnavailable =
                attachedFile.readinessReason === "fast_text_unavailable";
              const statusText = attachedFile.error
                ? attachedFile.error
                : attachedFile.uploading
                  ? "上传中"
                  : isFastTextUnavailable
                    ? "快速读取不足，请上传资料库精确解析"
                    : isParsing
                      ? `解析中 ${attachedFile.parseProgress ?? 0}%`
                      : attachedFile.parseReady
                        ? attachedFile.sourceKind === "temporary_chat_pdf"
                          ? "临时附件 · 快速文本提取"
                          : "已可用"
                        : "等待发送";

              return (
                <div
                  key={`${attachedFile.batchId}-${index}`}
                  title={`${attachedFile.file.name} · ${statusText}`}
                  className={`flex min-w-0 max-w-[260px] items-center gap-2 rounded-xl border px-2.5 py-2 text-xs ${
                    attachedFile.error
                      ? "border-danger-border bg-danger-bg text-danger-fg"
                      : isFastTextUnavailable
                        ? "border-warning-border bg-warning-bg text-warning-fg"
                        : "border-faint bg-surface-subtle text-foreground"
                  }`}
                >
                  {attachedFile.error ? (
                    <AlertCircle className="size-4 shrink-0" aria-hidden="true" />
                  ) : attachedFile.uploading ? (
                    <Loader2 className="size-4 shrink-0 animate-spin text-muted-foreground" aria-hidden="true" />
                  ) : isFastTextUnavailable ? (
                    <AlertCircle className="size-4 shrink-0" aria-hidden="true" />
                  ) : isParsing ? (
                    <Loader2 className="size-4 shrink-0 animate-spin text-info-fg" aria-hidden="true" />
                  ) : attachedFile.parseReady ? (
                    <CheckCircle2 className="size-4 shrink-0 text-success-fg" aria-hidden="true" />
                  ) : (
                    <File className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-medium">{attachedFile.file.name}</div>
                    <div className="truncate text-[11px] text-muted-foreground">{statusText}</div>
                  </div>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="size-6 shrink-0 rounded-full text-muted-foreground"
                    onClick={() => onRemoveFile(index)}
                    aria-label={`移除附件 ${attachedFile.file.name}`}
                  >
                    <Plus className="size-3.5 rotate-45" aria-hidden="true" />
                  </Button>
                </div>
              );
            })}

            <ReferencedFileChips
              files={referencedFiles}
              onRemove={onRemoveReference}
            />
          </div>
        )}

        {!documentMode && groundedExtractionSkill && (attachedFiles.length > 0 || referencedFiles.length > 0) ? (
          <div className="mb-2 px-1" data-testid="grounded-extraction-quick-action">
            <Button type="button" variant="outline" size="sm" disabled={isBusy || hasUploadingFiles} onClick={requestGroundedExtraction}>
              <ScanSearch className="mr-1.5 size-4" aria-hidden="true" />
              抽取结构化事实
            </Button>
            <span className="ml-2 text-xs text-muted-foreground">仅在点击后运行，不改变普通问答。</span>
          </div>
        ) : null}

        <form
          onSubmit={onSubmit}
          className="rounded-[24px] border border-border bg-surface px-3 py-2 shadow-sm transition-shadow focus-within:border-ring focus-within:shadow-md"
          data-testid="chat-composer"
        >
          {documentMode && (
            <div className="px-1 pb-1.5 text-xs font-medium text-muted-foreground">
              {documentModeLabel}
            </div>
          )}

          <Textarea
            ref={textareaRef}
            value={input}
            onChange={onInputChange}
            onKeyDown={onKeyDown}
            placeholder={documentMode ? documentInputPlaceholder : inputPlaceholder}
            rows={1}
            aria-label="消息"
            className="min-h-12 max-h-40 resize-none overflow-y-auto border-0 bg-transparent px-1 py-2 text-sm leading-6 shadow-none focus-visible:ring-0"
          />

          <div className="mt-1 flex items-center justify-between gap-2">
            <div className="flex min-w-0 items-center gap-1">
              {!documentMode && (
                <Popover open={addOpen} onOpenChange={setAddOpen}>
                  <PopoverTrigger asChild>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="size-8 rounded-full text-muted-foreground"
                      disabled={isBusy}
                      aria-label="添加内容"
                      title="添加内容"
                    >
                      {/* 触发器图标用加号（按需求，从参考页的"附件"纸夹换过来）。
                          菜单内容不变：上传附件 / 引用资料库文件 / 选择问答文档。 */}
                      <Plus className="size-4" aria-hidden="true" />
                    </Button>
                  </PopoverTrigger>
                  <PopoverContent align="start" side="top" className="chat-popover !w-56">
                    {allowTemporaryAttachments ? (
                      <button
                        type="button"
                        className="chat-popover-row flex w-full items-center gap-3 px-3 py-2 text-left text-sm"
                        onClick={openAttachmentPicker}
                      >
                        <Paperclip className="size-4 text-muted-foreground" aria-hidden="true" />
                        上传附件
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className="chat-popover-row flex w-full items-center gap-3 px-3 py-2 text-left text-sm"
                      onClick={openReferencePicker}
                    >
                      <BookOpen className="size-4 text-muted-foreground" aria-hidden="true" />
                      引用资料库文件
                      {referencedFiles.length > 0 && (
                        <span className="ml-auto text-xs text-muted-foreground">
                          {referencedFiles.length}
                        </span>
                      )}
                    </button>
                    {onOpenPatientRecordPicker ? <button type="button"
                      className="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sm hover:bg-surface-subtle"
                      onClick={() => { setAddOpen(false); onOpenPatientRecordPicker(); }}>
                      <Files className="size-4 text-muted-foreground" aria-hidden="true" />选择病历
                    </button> : null}
                    {allowDocumentPicker && onOpenDocumentPicker ? (
                      <button
                        type="button"
                        className="chat-popover-row flex w-full items-center gap-3 px-3 py-2 text-left text-sm"
                        onClick={openDocumentPicker}
                        data-testid="document-set-picker-trigger"
                      >
                        <Files className="size-4 text-muted-foreground" aria-hidden="true" />
                        选择问答文档
                      </button>
                    ) : null}
                  </PopoverContent>
                </Popover>
              )}

              {!documentMode && (models.length > 0 || activeSkills.length > 0 || skillsLoading || skillsError || onRetrySkills) && (
                <Popover open={toolsOpen} onOpenChange={setToolsOpen}>
                  <PopoverTrigger asChild>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="size-8 rounded-full text-muted-foreground"
                      disabled={isBusy}
                      aria-label="工具"
                      title="工具"
                    >
                      {/* UI v2：图标用机器人（lucide Bot）。参考页这里是麦克风，按需求改成机器人——
                          语义上也更对：这个按钮开的是模型 / 技能菜单，不是语音输入。
                          仍是纯图标按钮（不再带"工具"文字）。 */}
                      <Bot className="size-5" aria-hidden="true" />
                    </Button>
                  </PopoverTrigger>
                  <PopoverContent align="start" side="top" className="chat-popover !w-80">
                    {models.length > 0 && (
                      <div>
                        <div className="px-2 py-1 text-[12px] font-normal text-[#8798b7]">
                          模型{modelSelectionLocked ? "（本会话已锁定）" : ""}
                        </div>
                        <div className="space-y-0.5">
                          {models.map((model) => (
                            <button
                              key={model.id}
                              type="button"
                              className="chat-popover-row flex w-full items-center px-2.5 py-2 text-left text-sm"
                              onClick={() => void handleModelSelect(model.id)}
                              disabled={modelSelectionLocked || modelChanging}
                            >
                              <span className="truncate">{model.name}</span>
                              {model.default && (
                                <span className="ml-2 text-xs text-muted-foreground">默认</span>
                              )}
                              {model.id === currentModel && (
                                <Check className="ml-auto size-4 text-primary" aria-label="当前模型" />
                              )}
                            </button>
                          ))}
                        </div>
                      </div>
                    )}

                    {(skillsLoading || skillsError || onRetrySkills || activeSkills.length > 0) && (
                      <div className={models.length > 0 ? "mt-2 border-t border-[rgba(123,151,198,0.16)] pt-2" : ""}>
                        <div className="px-2 py-1 text-[12px] font-normal text-[#8798b7]">
                          插入能力提示
                        </div>
                        {skillsLoading ? (
                          <p className="px-2 py-3 text-xs text-muted-foreground" role="status">正在加载能力列表…</p>
                        ) : skillsError ? (
                          <div className="px-2 py-3 text-xs text-danger-fg" role="alert">
                            <p>{skillsError}</p>
                            <Button type="button" variant="outline" size="sm" className="mt-2" onClick={onRetrySkills}>重试加载能力</Button>
                          </div>
                        ) : activeSkills.length === 0 ? (
                          <p className="px-2 py-3 text-xs text-muted-foreground">暂无可用能力</p>
                        ) : null}
                        {!skillsLoading && !skillsError && activeSkills.length > 0 && <>
                          <input
                            type="search"
                            placeholder="搜索能力"
                            value={skillSearch}
                            onChange={(event) => setSkillSearch(event.target.value)}
                            aria-label="搜索能力"
                            className="mb-1.5 h-8 w-full rounded-[10px] border border-[rgba(123,151,198,0.22)] bg-[#f6f9ff] px-2.5 text-xs outline-none focus:border-ring"
                          />
                          <div className="max-h-52 space-y-0.5 overflow-y-auto">
                            {filteredSkills.length === 0 && (
                              <div className="px-2 py-4 text-center text-xs text-muted-foreground">
                                无匹配能力
                              </div>
                            )}
                            {filteredSkills.map((skill) => (
                              <button
                                key={skill.skill_id}
                                type="button"
                                className="chat-popover-row flex w-full items-center gap-2 px-2.5 py-2 text-left text-sm"
                                onClick={() => handleSkillClick(skill)}
                              >
                                <span className="min-w-0 flex-1">
                                  <span className="block truncate">{skill.skill_name}</span>
                                  <span className="block text-[11px] text-muted-foreground">
                                    {skill.owner_user_id === currentUserId && currentUserId ? "我的能力 · " : ""}
                                    {skill.runnable_version_label || skill.published_version || skill.current_version || "版本未标注"}
                                    {skill.updated_at ? ` · 更新于 ${skill.updated_at.slice(0, 10)}` : ""}
                                  </span>
                                  <span className="block break-all text-[10px] text-muted-foreground">编号：{skill.skill_id}</span>
                                </span>
                                <Badge variant="outline" className="h-5 shrink-0 px-1.5 text-[10px]">
                                  {skill.execution_profile === "general_flexible" ? "通用" : "分析"}
                                </Badge>
                              </button>
                            ))}
                          </div>
                        </>}
                      </div>
                    )}
                  </PopoverContent>
                </Popover>
              )}

              {/* UI v2：删掉"更多输入选项 / 清空上下文"这个入口（该菜单里只有这一项）。
                  onClearContext 仍留在 props 接口里，调用方不用改。 */}
            </div>

            {/* 问答模式等外部控件：UI v2 挪到动作行里、左组**外面**，这样
                单行态与多行态都能靠 margin-left:auto 贴到发送键左边（两个状态位置一致）；
                原来它在左组第三个位置，多行态就只能留在左边。 */}
            {modeControl}

            {isBusy ? (
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    type="button"
                    variant="outline"
                    size="icon"
                    className="size-8 shrink-0 rounded-full"
                    onClick={onStop}
                    aria-label="停止生成"
                  >
                    {/* 停止图标尺寸由 chat-hero.css 按 composer 上下文定（
                        .ch-composer-slot / .ch-session-composer [aria-label="停止生成"] svg），
                        这里的类只是无 CSS 时的兜底。 */}
                    <Square className="size-3 fill-current" aria-hidden="true" />
                  </Button>
                </TooltipTrigger>
                <TooltipContent>停止生成</TooltipContent>
              </Tooltip>
            ) : (
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    type="submit"
                    variant="default"
                    size="icon"
                    className="size-8 shrink-0 rounded-full"
                    disabled={!canSubmit || hasUploadingFiles}
                    aria-label="发送消息"
                  >
                    {/* UI v2：发送图标换参考页那枚右上箭头（原 SendHorizontal 形状不同） */}
                    <ArrowUpRight className="size-3.5" strokeWidth={1.8} aria-hidden="true" />
                  </Button>
                </TooltipTrigger>
                <TooltipContent>
                  {hasUploadingFiles ? "等待文件处理完成" : "发送"}
                </TooltipContent>
              </Tooltip>
            )}
          </div>
        </form>
      </div>
    </div>
  );
});

export { ChatInputArea };
