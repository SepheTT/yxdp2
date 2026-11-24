import type { ScheduledTask } from '@/lib/api';

export function oneShotEndLabel(task: Pick<ScheduledTask, 'completed_at' | 'last_skip_reason'>): string {
  if (!task.completed_at) return '';
  if (task.last_skip_reason === 'missed_schedule') return '已错过，未执行';
  if (task.last_skip_reason === 'maintenance_window') return '已跳过，未执行';
  return '已完成';
}

export function shanghaiDateTime(iso: string | null | undefined): string {
  return iso ? new Date(iso).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '—';
}

export function shanghaiMinute(iso: string): string {
  return new Date(iso).toLocaleString('zh-CN', {
    timeZone: 'Asia/Shanghai', hour12: false,
    year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
  });
}

export function oneShotInputValue(iso: string | null | undefined): string {
  return iso ? new Date(Date.parse(iso) + 8 * 3600_000).toISOString().slice(0, 16) : '';
}

export function oneShotInstant(input: string): string | undefined {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(input)) return undefined;
  const instant = new Date(`${input}:00+08:00`);
  if (!Number.isFinite(instant.getTime()) || instant.getTime() <= Date.now()) return undefined;
  return instant.toISOString();
}
