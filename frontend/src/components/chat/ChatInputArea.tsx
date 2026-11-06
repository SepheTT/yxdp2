"use client";

import React, { useLayoutEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, BookOpen, ChevronDown, File, Files, Loader2, Paperclip, Plus, SendHorizontal, Square, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Textarea } from "@/components/ui/textarea";
import type { SkillItem } from "@/lib/api";
import { filterActivePublishedSkills } from "@/lib/skills";
import { skillRecommendationCategory, SkillMaterialRequirementsSummary } from "./SkillRecommendationCards";
import { ReferencedFileChips, type ReferencedFile } from "./ReferencedFileChips";
import type { ComposerSkill } from './composer-state';

export type AttachedFile = {
  file: File; batchId: string; fileId?: string; uploading: boolean; error?: string;
  parseProgress?: number; parseReady?: boolean; sourceKind?: "temporary_chat_pdf" | string;
  parseQuality?: "text_layer_fast" | string; readinessReason?: "fast_text_unavailable" | string;
};

type ChatInputAreaProps = {
  input: string;
  onInputChange: (e: React.ChangeEvent<HTMLTextAreaElement>) => void;
  onSubmit: (e: React.FormEvent) => void;
  onKeyDown: (e: React.KeyboardEvent<HTMLTextAreaElement>) => void;
  onStop: (event: React.MouseEvent<HTMLButtonElement>) => void;
  status: string;
  disabled?: boolean;
  verificationControl?: React.ReactNode;
  scopeTags?: React.ReactNode;
  materialChecklist?: React.ReactNode;
  recoveryNotice?: React.ReactNode;
  selectedSkill?: ComposerSkill | null;
  onClearSkill?: () => void;
  skills: SkillItem[]; skillsLoading?: boolean; skillsError?: string | null; onRetrySkills?: () => void;
  onSkillSelect: (skillId: string) => void;
  onSkillsOpen?: () => void;
  attachedFiles: AttachedFile[]; onFileSelect: (e: React.ChangeEvent<HTMLInputElement>) => void;
  onRemoveFile: (index: number) => void; fileInputRef: React.RefObject<HTMLInputElement>;
  referencedFiles: ReferencedFile[]; onOpenReferencePicker: () => void; onRemoveReference: (fileId: string) => void;
  canSubmit: boolean; hasUploadingFiles: boolean;
  documentMode?: boolean; documentInputPlaceholder?: string;
  allowDocumentPicker?: boolean; onOpenDocumentPicker?: () => void; onOpenPatientRecordPicker?: () => void;
  allowTemporaryAttachments?: boolean; inputPlaceholder?: string;
};

export const ChatInputArea = React.memo(function ChatInputArea({
  input, onInputChange, onSubmit, onKeyDown, onStop, status, disabled = false,
  verificationControl, scopeTags, materialChecklist, recoveryNotice, selectedSkill, onClearSkill,
  skills, skillsLoading = false, skillsError = null, onRetrySkills, onSkillSelect, onSkillsOpen,
  attachedFiles, onFileSelect, onRemoveFile, fileInputRef, referencedFiles,
  onOpenReferencePicker, onRemoveReference, canSubmit, hasUploadingFiles,
  documentMode = false, documentInputPlaceholder = '询问这份资料中的内容…',
  allowDocumentPicker = false, onOpenDocumentPicker, onOpenPatientRecordPicker,
  allowTemporaryAttachments = true, inputPlaceholder = '输入消息',
}: ChatInputAreaProps) {
  const [addOpen, setAddOpen] = useState(false);
  const [skillsOpen, setSkillsOpen] = useState(false);
  const [skillSearch, setSkillSearch] = useState('');
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const isBusy = status === 'submitted' || status === 'streaming';
  const controlsDisabled = disabled || isBusy;
  const activeSkills = useMemo(() => filterActivePublishedSkills(skills), [skills]);
  const filteredSkills = activeSkills.filter(skill => `${skill.skill_name} ${skillRecommendationCategory(skill.skill_category) || ''}`.toLocaleLowerCase().includes(skillSearch.toLocaleLowerCase()));
  useLayoutEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    textarea.style.height = '0px';
    textarea.style.height = `${Math.min(Math.max(textarea.scrollHeight, 64), 160)}px`;
  }, [input]);
  const action = (callback?: () => void) => { if (controlsDisabled) return; setAddOpen(false); callback?.(); };
  return <div className="px-4 pb-4 pt-2 md:px-6 md:pb-5">
    <div className="mx-auto max-w-[760px]">
      <form data-testid="chat-composer" aria-busy={disabled || isBusy}
        onSubmit={event => { if (disabled || !canSubmit || hasUploadingFiles || isBusy) event.preventDefault(); else onSubmit(event); }}
        className="rounded-lg border border-border bg-surface px-3 py-2 shadow-sm focus-within:border-ring">
        <input ref={fileInputRef} type="file" multiple className="hidden" disabled={controlsDisabled} onChange={event => { if (!controlsDisabled) onFileSelect(event); }}
          accept=".pdf,.doc,.docx,.rtf,.txt,.md,.csv,.tsv,.xlsx,.xls,.json,.jsonl,.xml,.html,.htm,.png,.jpg,.jpeg,.bmp,.tif,.tiff" />
        {scopeTags ? <div className="flex flex-wrap gap-2 px-1 pt-1" data-testid="composer-scope-tags">{scopeTags}</div> : null}
        {materialChecklist}
        {selectedSkill && !materialChecklist ? <div className="px-1 pt-1">
          <span className="inline-flex max-w-full items-center gap-1 rounded-sm border border-info-border bg-info-bg px-2 py-1 text-xs text-info-fg">
            <span className="truncate">技能：{selectedSkill.name}</span>
            <Button type="button" variant="ghost" size="icon" className="size-5 shrink-0" disabled={controlsDisabled} onClick={onClearSkill} aria-label={`取消技能 ${selectedSkill.name}`}><X className="size-3" /></Button>
          </span>
        </div> : null}
        {(attachedFiles.length > 0 || referencedFiles.length > 0) && <div className="flex flex-wrap gap-2 px-1 pt-2" data-testid="composer-context-files">
          {attachedFiles.map((item, index) => {
            const insufficient = item.readinessReason === 'fast_text_unavailable';
            const pending = item.uploading || !item.parseReady;
            const statusText = item.error || (item.uploading ? '上传中' : insufficient ? '快速读取不足，请上传资料库精确解析' : item.parseReady ? '可读取' : `解析中 ${item.parseProgress ?? 0}%`);
            const Icon = item.error || insufficient ? AlertCircle : pending ? Loader2 : File;
            return <span key={`${item.batchId}-${index}`} title={`${item.file.name} · ${statusText}`}
              className={`inline-flex max-w-[280px] items-center gap-2 rounded-sm border px-2 py-1 text-xs ${item.error ? 'border-danger-border bg-danger-bg text-danger-fg' : pending || insufficient ? 'border-warning-border bg-warning-bg text-warning-fg' : 'border-success-border bg-success-bg text-success-fg'}`}>
              <Icon className={`size-4 shrink-0 ${pending && !item.error && !insufficient ? 'animate-spin' : ''}`} aria-hidden="true" />
              <span className="min-w-0"><span className="block truncate">{item.file.name}</span><span className="block text-[11px]">{statusText}</span></span>
              <Button type="button" variant="ghost" size="icon" className="size-6 shrink-0" disabled={controlsDisabled} onClick={() => onRemoveFile(index)} aria-label={`移除附件 ${item.file.name}`}><X className="size-3.5" /></Button>
            </span>;
          })}
          <ReferencedFileChips files={referencedFiles} onRemove={onRemoveReference} disabled={controlsDisabled} />
        </div>}
        <Textarea ref={textareaRef} value={input} disabled={disabled} onChange={event => { if (!disabled) onInputChange(event); }}
          onKeyDown={event => { if (disabled) event.preventDefault(); else onKeyDown(event); }}
          placeholder={documentMode ? documentInputPlaceholder : inputPlaceholder} rows={1} aria-label="消息"
          className="min-h-16 max-h-40 resize-none overflow-y-auto border-0 bg-transparent px-1 py-2 text-sm leading-6 shadow-none focus-visible:ring-0" />
        <div className="mt-1 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1">
            {!documentMode && <Popover open={addOpen && !controlsDisabled} onOpenChange={setAddOpen}>
              <PopoverTrigger asChild><Button type="button" variant="ghost" size="sm" className="h-8 px-2 text-xs text-muted-foreground" disabled={controlsDisabled} aria-label="添加内容"><Plus className="mr-1 size-4" />添加</Button></PopoverTrigger>
              <PopoverContent align="start" side="top" className="w-72 p-1.5">
                {allowTemporaryAttachments && <MenuAction icon={Paperclip} title="上传本机文件" description="添加文件，在本次对话中读取" disabled={controlsDisabled} onClick={() => action(() => fileInputRef.current?.click())} />}
                <MenuAction icon={BookOpen} title="从资料库选" description="引用已有资料，保留当前对话" disabled={controlsDisabled} onClick={() => action(onOpenReferencePicker)} />
                {onOpenPatientRecordPicker && <MenuAction icon={Files} title="选病历" description="选择一份病历，再确认处理方式" disabled={controlsDisabled} onClick={() => action(onOpenPatientRecordPicker)} />}
                {allowDocumentPicker && onOpenDocumentPicker && <><div className="my-1 border-t border-faint" role="separator" /><MenuAction icon={Files} title="只在几份资料里问答" description="新开固定资料对话，不改变当前会话" disabled={controlsDisabled} onClick={() => action(onOpenDocumentPicker)} /></>}
              </PopoverContent>
            </Popover>}
            {!documentMode && (activeSkills.length > 0 || skillsLoading || skillsError || onRetrySkills) && <Popover open={skillsOpen && !controlsDisabled} onOpenChange={open => { setSkillsOpen(open); if (open) onSkillsOpen?.(); }}>
              <PopoverTrigger asChild><Button type="button" variant="ghost" size="sm" className="h-8 px-2 text-xs text-muted-foreground" disabled={controlsDisabled}>技能<ChevronDown className="ml-1 size-3" /></Button></PopoverTrigger>
              <PopoverContent align="start" side="top" className="w-80 p-2">
                {skillsLoading ? <p role="status" className="p-2 text-xs text-muted-foreground">正在加载技能…</p> : skillsError ? <div role="alert" className="p-2 text-xs text-danger-fg">{skillsError}<Button type="button" variant="outline" size="sm" disabled={controlsDisabled} onClick={onRetrySkills}>重试加载技能</Button></div> : <>
                  <input type="search" aria-label="搜索技能" placeholder="搜索技能" disabled={controlsDisabled} value={skillSearch} onChange={event => setSkillSearch(event.target.value)} className="mb-2 h-8 w-full rounded-sm border border-border bg-surface px-2 text-xs" />
                  <div className="max-h-60 overflow-auto">
                    {!filteredSkills.length && <p className="p-2 text-xs text-muted-foreground">暂无可用技能</p>}
                    {filteredSkills.map(skill => {
                      const categoryLabel = skillRecommendationCategory(skill.skill_category);
                      return <button type="button" key={skill.skill_id} disabled={controlsDisabled} className="block w-full rounded-sm px-2 py-2 text-left hover:bg-surface-hover" onClick={() => { setSkillsOpen(false); setSkillSearch(''); onSkillSelect(skill.skill_id); }}>
                      <span className="block text-sm font-medium">{skill.skill_name}</span>
                      <span className="block truncate text-xs text-muted-foreground" title={skill.description || skill.clinical_intent || undefined}>{skill.material_requirements?.description || skill.description?.trim() || skill.clinical_intent?.trim() || '用途未填写'}</span>
                      {categoryLabel && <span className="block text-[11px] text-muted-foreground">{categoryLabel}</span>}
                      <SkillMaterialRequirementsSummary requirements={skill.material_requirements} />
                    </button>;
                    })}
                  </div>
                </>}
              </PopoverContent>
            </Popover>}
          </div>
          <div className="ml-auto flex items-center gap-3">
            {verificationControl}
            {isBusy ? <Button type="button" variant="outline" size="icon" className="size-9 shrink-0 rounded-[calc(var(--radius-md)-2px)]" disabled={disabled} onClick={onStop} aria-label="停止生成"><Square className="size-3.5 fill-current" /></Button>
              : <Button type="submit" size="icon" className="size-9 shrink-0 rounded-[calc(var(--radius-md)-2px)]" disabled={disabled || !canSubmit || hasUploadingFiles} aria-label="发送消息"><SendHorizontal className="size-4" /></Button>}
          </div>
        </div>
      </form>
      {recoveryNotice}
      {!documentMode && (attachedFiles.length > 0 || referencedFiles.length > 0) && <p className="mt-2 px-1 text-xs text-muted-foreground">需要结构化结果，可在“技能”中选择合适技能。</p>}
    </div>
  </div>;
});

function MenuAction({ icon: Icon, title, description, onClick, disabled }: { icon: typeof File; title: string; description: string; onClick: () => void; disabled: boolean }) {
  return <button type="button" disabled={disabled} onClick={onClick} className="flex w-full items-center gap-3 rounded-sm px-3 py-2 text-left hover:bg-surface-hover">
    <Icon className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" /><span><span className="block text-sm">{title}</span><span className="block text-xs text-muted-foreground">{description}</span></span>
  </button>;
}
