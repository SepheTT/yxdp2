"use client";

import { useEffect, useState } from 'react';
import { MessageSquare } from 'lucide-react';
import { getSkillRunConfigV2, type ChatSession, type SkillRunConfigV2 } from '@/lib/api';

const inputTypes: Record<string, string> = {
  text: '文字', textarea: '文字', string: '文字', number: '数字', boolean: '是/否',
  file: '文件', files: '多个文件', file_list: '多个文件', 'list<file>': '多个文件',
  object: '数据', json: '数据', list: '列表', array: '列表', date: '日期', select: '选项',
};

/** Use the fixed-capability entry's existing public contract, without changing submission. */
export function ChatWelcome({ session }: { session: Pick<ChatSession, 'session_type' | 'pinned_skill_id'> }) {
  const skillId = session.session_type === 'pinned_skill' ? session.pinned_skill_id : null;
  const [loaded, setLoaded] = useState<{ skillId: string; config: SkillRunConfigV2 | null } | null>(null);
  useEffect(() => {
    let active = true;
    if (skillId) void getSkillRunConfigV2(skillId).then(config => {
      if (active) setLoaded({ skillId, config: config.skill_id === skillId ? config : null });
    }).catch(() => { if (active) setLoaded({ skillId, config: null }); });
    return () => { active = false; };
  }, [skillId]);
  const current = loaded?.skillId === skillId ? loaded : null;
  const config = current?.config;
  const pinned = session.session_type === 'pinned_skill';
  const workflow = config?.skill_kind === 'workflow' || config?.runtime_mode === 'workflow';
  const fields = config?.input_schema?.fields || [];

  return <div className="rounded-md border border-dashed border-border bg-surface px-6 py-12 text-center shadow-sm">
    <div className="mx-auto flex size-14 items-center justify-center rounded-sm border border-faint bg-surface-subtle text-primary">
      <MessageSquare className="size-7" />
    </div>
    {pinned ? <div className="mt-5 space-y-2">
      <div className="text-lg font-semibold text-foreground">{config ? `开始使用${workflow ? '流程' : '能力'}：${config.skill_name}` : '固定能力对话'}</div>
      {config?.clinical_intent && <p className="mx-auto max-w-[44ch] whitespace-pre-wrap text-sm leading-7 text-muted-foreground">用途：{config.clinical_intent}</p>}
      {!current && skillId ? <p role="status">正在读取开始输入说明…</p> : !config ? <p role="status">暂时无法读取输入说明，请返回能力详情确认所需材料。</p>
        : fields.length ? <div className="mx-auto max-w-[44ch] text-left text-sm leading-7 text-muted-foreground">
          <p>请提供：</p><ul>{fields.map((field, i) => <li key={String(field.key || i)}>
            {String(field.label || '输入材料')}（{inputTypes[String(field.type)] || '按输入要求提供'}）{field.required === false ? ' · 可选' : ''}
          </li>)}</ul>
          {!!config.launch_contract?.accepts_file_types?.length && <p>也可上传文件，与文字二选一或同时提供。</p>}
        </div> : <p className="text-sm text-muted-foreground">请描述要交给这个能力处理的内容。</p>}
    </div> : <>
      <div className="mt-5 space-y-2">
        <div className="text-lg font-semibold text-foreground">开始一段新对话</div>
        <p className="mx-auto max-w-[44ch] text-sm leading-7 text-muted-foreground">直接说你想完成的事。AI 助手可以规划任务、读取你上传的文件，并在需要时调用合适的能力。</p>
      </div>
      <div className="mx-auto mt-5 grid max-w-[560px] gap-2 text-left sm:grid-cols-3">
        {['帮我整理这份病例的用药风险', '调研某个药物领域的最新资料', '生成一份报告并保存为文件'].map(example =>
          <div key={example} className="rounded-sm border border-faint bg-surface-raised px-3 py-2 text-xs leading-5 text-muted-foreground">{example}</div>)}
      </div>
    </>}
  </div>;
}
