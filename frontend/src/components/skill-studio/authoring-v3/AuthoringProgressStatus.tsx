export function AuthoringProgressStatus({ saved, trial, reviewed, published, scope }: {
  saved: boolean; trial?: 'running'|'done'|'failed'|'unknown'; reviewed?: boolean | 'not_required'; published?: boolean; scope?: string;
}) {
  return <section aria-label="保存与发布状态" className="space-y-2 rounded-md border p-3 text-sm">
    <ul className="flex flex-wrap gap-4"><li>{saved ? '草稿已保存' : '有更改未保存'}</li>
      <li>{trial === 'done' ? '已试一试' : trial === 'running' ? '正在试一试' : trial === 'failed' ? '这次试用未完成' : trial === 'unknown' ? '正在读取试用状态' : '尚未试一试'}</li>
      <li>{reviewed === 'not_required' ? '此类工作无需管理员核对' : reviewed === true ? '管理员已核对' : reviewed === false && trial === 'done' ? '等待管理员核对' : '管理员核对状态待查看'}</li>
      <li>{published ? '已发布' : '尚未发布'}</li></ul>
    {scope && <p>谁可以用：{scope}</p>}
    <p className="text-muted-foreground">发布后，当前使用范围内有权限的人就能用。</p>
  </section>;
}

