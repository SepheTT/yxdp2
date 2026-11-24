"use client";

import Link from 'next/link';
import { useState, type ComponentProps, type ReactNode } from 'react';
import { PageHeader, type PageHeaderProps } from '@/components/shared/PageHeader';
import { Badge } from '@/components/ui/badge';
import { cn } from '@/lib/utils';

type WorkbenchTab = 'workspace' | 'records';
export type RunWorkbenchShellProps = {
  overview?: ReactNode;
  breadcrumbs?: PageHeaderProps['breadcrumbs'];
  statusNote?: string | null;
  keepWorkspaceMounted?: boolean;
  objectLabelTitle?: string;
  title: string; versionLabel?: string | null;
  statusLabel?: string; statusBadge?: ComponentProps<typeof Badge>['variant']; statusSummary?: string | null;
  durationLabel?: string | null;
  workspace: ReactNode; records: ReactNode | ((showResult: () => void) => ReactNode); defaultTab?: WorkbenchTab; actions?: ReactNode; objectLabel?: string | null;
  startedLabel?: string; startedAt?: string | null; operatorLabel?: string | null; active?: boolean;
};
export function RunWorkbenchShell({title, statusLabel, statusBadge = 'secondary', versionLabel, workspace, records,
  defaultTab = 'workspace', actions, objectLabel, startedLabel = '开始时间', startedAt, operatorLabel, active,
  statusSummary, durationLabel, overview, breadcrumbs, statusNote, keepWorkspaceMounted = false, objectLabelTitle = "检查对象"}: RunWorkbenchShellProps) {
  const [tab, setTab] = useState<WorkbenchTab>(defaultTab);
  const metadata = [[startedLabel, startedAt], [active ? '已用时' : '用时', tab === 'records' ? null : durationLabel], ['能力版本', versionLabel], ['运行人', operatorLabel]];
  return <section className="space-y-4" data-testid="run-workbench-shell">
    <div className="space-y-4 rounded-[10px] border border-faint bg-surface px-6 py-5" data-testid="run-result-header">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-2">
          {breadcrumbs?.length ? (
            <nav aria-label="面包屑" className="text-caption text-muted-foreground">
              <ol className="flex flex-wrap items-center gap-1.5">
                {breadcrumbs.map(({ label, href }) => <li key={label} className="flex items-center gap-1.5">
                  {href ? <Link href={href} className="hover:text-foreground hover:underline">{label}</Link> : label}
                  <span aria-hidden="true">/</span>
                </li>)}
                <li aria-current="page" className="font-medium text-foreground">运行详情</li>
              </ol>
            </nav>
          ) : null}
          <PageHeader title={title} />
          {(statusLabel || objectLabel) ? <div className="flex flex-wrap items-center gap-3">
            {statusLabel ? <Badge variant={statusBadge}>{statusLabel}</Badge> : null}
            {objectLabel ? <p className="text-sm text-muted-foreground">{objectLabelTitle}：{objectLabel}</p> : null}
          </div> : null}
          {statusNote && <p className="text-sm text-muted-foreground">{statusNote}</p>}
        </div>
        <div className="flex flex-wrap gap-2">{actions}</div>
      </div>
      <dl className="flex flex-wrap gap-x-8 gap-y-3">{metadata.filter(([, value]) => value).map(([label, value]) => <div key={label} className="space-y-1"><dt className="text-xs text-muted-foreground">{label}</dt><dd className="text-sm">{value}</dd></div>)}</dl>
      {tab === 'workspace' ? overview : null}
      {active && tab === 'workspace' ? <div className="space-y-2 border-t border-faint pt-3"><p role="status" className="text-sm">{statusSummary || '正在准备材料'} · 已用 {durationLabel}</p>
        <p className="text-sm text-muted-foreground">可以离开页面，跑完后在运行记录里看</p></div> : null}
    </div>
    <div className="flex gap-6 border-b border-faint" role="tablist" aria-label="运行视图">
      {([['workspace', '结果'], ['records', '执行过程']] as const).map(([value, label]) => <button key={value} type="button" role="tab" aria-selected={tab === value}
        className={cn('border-b-2 px-0.5 py-2 text-sm', tab === value ? 'border-primary font-semibold text-primary' : 'border-transparent text-muted-foreground')}
        onClick={() => setTab(value)}>{label}</button>)}
    </div>
    {(tab === 'workspace' || keepWorkspaceMounted) &&
      <div role="tabpanel" hidden={tab !== 'workspace'} data-testid="run-workbench-workspace">{workspace}</div>}
    {tab === 'records' && <div role="tabpanel" data-testid="run-workbench-records">
      {typeof records === 'function' ? records(() => setTab('workspace')) : records}
    </div>}
  </section>;
}
