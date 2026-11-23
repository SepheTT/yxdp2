"use client";

import React, { useState } from 'react';
import { Check, Eraser, FileText, MoreHorizontal } from 'lucide-react';
import { toast } from 'sonner';
import type { ChatModel, ChatSession, SkillItem } from '@/lib/api';
import { Button } from '@/components/ui/button';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { SessionDefaultSkillDialog } from './SkillContextBadge';

export function ChatSessionMenu({ session, models, currentModel, modelLocked, onModelChange,
  skills, canManageDefaultSkill, onSessionUpdate, onRunHistoryOpen, onClearContext, disabled, hasMessages }: {
  session: ChatSession; models: ChatModel[]; currentModel: string; modelLocked: boolean;
  onModelChange: (id: string) => Promise<void>; skills: SkillItem[]; canManageDefaultSkill: boolean;
  onSessionUpdate: (session: ChatSession) => void; onRunHistoryOpen?: () => void;
  onClearContext: () => void; disabled: boolean; hasMessages: boolean;
}) {
  const [defaultOpen, setDefaultOpen] = useState(false);
  const [changing, setChanging] = useState(false);
  async function changeModel(id: string) {
    if (disabled || modelLocked || changing) return;
    setChanging(true);
    try { await onModelChange(id); }
    catch { toast.error('切换模型失败，仍使用当前模型，请重试'); }
    finally { setChanging(false); }
  }
  return <>
    <DropdownMenu>
      <DropdownMenuTrigger asChild><Button type="button" variant="ghost" size="icon" className="size-8 rounded-sm text-muted-foreground" aria-label="会话菜单"><MoreHorizontal className="size-4" /></Button></DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-72">
        {models.length > 1 || (models.length > 0 && modelLocked) ? <>
        <DropdownMenuLabel>模型{modelLocked ? ' · 本会话已锁定' : ''}</DropdownMenuLabel>
        {modelLocked ? <div className="px-2 pb-2 text-xs text-muted-foreground">{models.find(model => model.id === currentModel)?.name || currentModel || '默认模型'}</div>
          : models.map(model => <DropdownMenuItem key={model.id} disabled={disabled || changing} onSelect={() => void changeModel(model.id)}>{model.name}{model.id === currentModel && <Check className="ml-auto size-4" aria-label="当前模型" />}</DropdownMenuItem>)}
        <DropdownMenuSeparator /></> : null}
        {canManageDefaultSkill && <><DropdownMenuItem disabled={disabled} onSelect={() => setDefaultOpen(true)}><span>本会话默认技能<span className="block text-xs text-muted-foreground">{session.default_skill_name || '未设置'}</span></span></DropdownMenuItem></>}
        {onRunHistoryOpen && <DropdownMenuItem onSelect={onRunHistoryOpen}><FileText className="mr-2 size-4" />本次对话的运行记录</DropdownMenuItem>}
        <DropdownMenuSeparator />
        <DropdownMenuItem disabled={disabled || !hasMessages} className="text-danger-fg focus:text-danger-fg" onSelect={onClearContext}><Eraser className="mr-2 size-4" /><span>清空上下文<span className="block text-xs">清空后不可恢复</span></span></DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
    <SessionDefaultSkillDialog open={defaultOpen && !disabled} onOpenChange={setDefaultOpen} session={session} skills={skills} onSessionUpdate={onSessionUpdate} />
  </>;
}
