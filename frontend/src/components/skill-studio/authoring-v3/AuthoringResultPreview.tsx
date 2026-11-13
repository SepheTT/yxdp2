import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';

/** Fixed output contracts only: no invented findings, counts or editable contract. */
export function AuthoringResultPreview({ batch = false }: { batch?: boolean }) {
  return <Card><CardHeader><CardTitle className="text-base">看结果样子</CardTitle>
    <p className="text-sm text-muted-foreground">下面是样式示例，还没有开始检查</p></CardHeader>
    <CardContent className="space-y-3 text-sm"><p>{batch ? '每份结果和最后的汇总分别保留，汇总报告与明细可以下载。' : '结果会列出发现的问题、需要你核对和没查完的部分。正常项只显示实际数量。'}</p>
      <div className="grid grid-cols-4 gap-2 rounded-md border p-3" aria-label="结果栏目">{['问题或待核对内容','判断理由','原文出处','建议'].map(label => <span key={label}>{label}</span>)}</div>
      <p>试用后才能看到实际结果。检查范围和未完成的内容会另外说明。</p>
    </CardContent></Card>;
}

