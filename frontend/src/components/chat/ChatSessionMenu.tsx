"use client";

import React, { useState } from 'react';
import { Eraser, FileText, MoreHorizontal } from 'lucide-react';
import type { ChatSession, SkillItem } from '@/lib/api';
import { Button } from '@/components/ui/button';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { SessionDefaultSkillDialog } from './SkillContextBadge';

export function ChatSessionMenu({ session,
  skills, canManageDefaultSkill, onSessionUpdate, onRunHistoryOpen, onClearContext, disabled, hasMessages }: {
  session: ChatSession; skills: SkillItem[]; canManageDefaultSkill: boolean;
  onSessionUpdate: (session: ChatSession) => void; onRunHistoryOpen?: () => void;
  onClearContext: () => void; disabled: boolean; hasMessages: boolean;
}) {
  const [defaultOpen, setDefaultOpen] = useState(false);
  return <>
    <DropdownMenu>
      <DropdownMenuTrigger asChild><Button type="button" variant="ghost" size="icon" className="size-8 rounded-sm text-muted-foreground" aria-label="会话菜单"><MoreHorizontal className="size-4" /></Button></DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-72">
        {canManageDefaultSkill && <><DropdownMenuItem disabled={disabled} onSelect={() => setDefaultOpen(true)}><span>本会话默认能力<span className="block text-xs text-muted-foreground">{session.default_skill_name || '未设置'}</span></span></DropdownMenuItem></>}
        {onRunHistoryOpen && <DropdownMenuItem onSelect={onRunHistoryOpen}><FileText className="mr-2 size-4" />本次对话的运行记录</DropdownMenuItem>}
        <DropdownMenuSeparator />
        <DropdownMenuItem disabled={disabled || !hasMessages} className="text-danger-fg focus:text-danger-fg" onSelect={onClearContext}><Eraser className="mr-2 size-4" /><span>清空上下文<span className="block text-xs">清空后不可恢复</span></span></DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
    <SessionDefaultSkillDialog open={defaultOpen && !disabled} onOpenChange={setDefaultOpen} session={session} skills={skills} onSessionUpdate={onSessionUpdate} />
  </>;
}
