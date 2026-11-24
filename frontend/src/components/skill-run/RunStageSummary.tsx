import type {BusinessRunStage, PacketTrialProgress} from '@/lib/api';

export function RunStageSummary({packet, stages = [], terminal = false, showHeadline = true}: {
  packet?: PacketTrialProgress | null; stages?: BusinessRunStage[]; terminal?: boolean; showHeadline?: boolean;
}) {
  if (packet) {
    const recorded = packet.stages.filter(stage => stage.state !== 'pending' && stage.state !== 'not_required');
    return <div className="space-y-2 text-sm" aria-label="执行阶段">
      {showHeadline && <p role="status">{packet.label}{packet.stage === 'stopped' && packet.result_saved ? '，已保存部分结果' : ''}</p>}
      {recorded.length > 0 && <ol className="space-y-2">{recorded.map(stage => {
        const count = stage.segments || stage.pages;
        const status = stage.state === 'completed' ? '已结束' : stage.state === 'stopped' ? '已停止' : terminal ? '未确认完成' : '进行中';
        const responseCount = stage.pages && typeof stage.response_pages === 'number' ? stage.response_pages : null;
        return <li key={stage.code} className="border-t border-faint py-2">
          {stage.label} · {status}{count ? responseCount !== null ? ` · 已收到 ${responseCount} / ${count.total} 组结果`
            : ` · 已处理 ${count.completed + count.failed} / ${count.total} ${stage.segments ? '段' : '组'}` : ''}
          {responseCount === null && !!count?.failed && `，其中 ${count.failed} ${stage.segments ? '段' : '组'}未完成`}
        </li>;
      })}</ol>}
      {recorded.length === 0 && <p className="text-muted-foreground">未记录执行阶段。</p>}
    </div>;
  }
  if (!stages.length) return null;
  return <ol className="space-y-2 text-sm" aria-label="执行阶段">
    {stages.map(stage => <li key={stage.code} className="border-t border-faint py-2">
      {stage.label}{!terminal && stage.state === 'running' ? ' · 进行中' : ''}
    </li>)}
  </ol>;
}
