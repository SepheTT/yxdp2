"use client";
import { useEffect, useState } from 'react';
import { getRunProcessRetentionSettings, updateRunProcessRetentionSettings, type RunProcessRetentionSettings } from '@/lib/api';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';

export function RunProcessRetentionPanel() {
  const [value, setValue] = useState<RunProcessRetentionSettings | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [dirty, setDirty] = useState(false);
  async function load() {
    setBusy(true);
    try { setValue(await getRunProcessRetentionSettings()); setDirty(false); }
    catch { setMessage('无法读取设置，请重试。'); }
    finally { setBusy(false); }
  }
  useEffect(() => { void load(); }, []);
  async function save() {
    if (!value) return;
    setBusy(true);
    try { setValue(await updateRunProcessRetentionSettings(value)); setDirty(false); setMessage('已保存，下次每日清理使用新设置，无需重启。'); }
    catch { setMessage('保存失败，请重试。'); }
    finally { setBusy(false); }
  }
  return <section className="rounded-xl border bg-card p-6 space-y-5">
    <div><h2 className="text-lg font-semibold">运行过程保留期</h2>
      <p className="text-sm text-muted-foreground">结论、引用原文与出处、覆盖统计和运行记录永久保留。仅清理到期的过程明细；被报告、示例、对话或人工修改引用的运行会保留。</p></div>
    {value ? <>
      <fieldset disabled={busy} className="space-y-4 max-w-xl">
        <label className="flex gap-2"><input type="checkbox" checked={value.enabled} onChange={e => {setValue({...value, enabled: e.target.checked}); setDirty(true);}}/>启用每日清理</label>
        <label className="block">过程明细保留天数<Input type="number" min={1} max={36500} value={value.days} onChange={e => {setValue({...value, days: Number(e.target.value)}); setDirty(true);}}/></label>
      </fieldset>
      <p className="text-sm text-muted-foreground">当前{value.enabled ? '已启用' : '不清理'}。清理后仍可整次重跑；原输入恢复和只补跑失败项将不可用。已有环境升级后保持不清理，开启后每天凌晨执行，历史过程明细也会按本设置处理。</p>
      {value.exclude_run_ids.length > 0 && <p className="text-sm text-muted-foreground">另有 {value.exclude_run_ids.length} 次运行已列入保留清单。</p>}
      <div className="flex gap-3"><Button disabled={busy || !dirty || !Number.isInteger(value.days) || value.days < 1 || value.days > 36500} onClick={save}>保存设置</Button><Button variant="ghost" disabled={busy} onClick={load}>刷新</Button></div>
    </> : <Button disabled={busy} onClick={load}>重新读取设置</Button>}
    {message && <p role="status" className="text-sm">{message}</p>}
  </section>;
}
