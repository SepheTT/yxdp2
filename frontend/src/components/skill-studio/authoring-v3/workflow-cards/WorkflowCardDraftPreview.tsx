import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import type { AuthoringFormPrepared, WorkflowAuthoringFormInput } from '@/lib/api';
import { workflowCardIssueMessage } from '../../authoring/workflow-cards/workflow-card-model';

export function WorkflowCardDraftPreview({ form, prepared, onFocus }: { form: WorkflowAuthoringFormInput; prepared: AuthoringFormPrepared | null; onFocus: (stepId?: string | null, field?: string | null) => void }) {
  return <Card className="min-w-0"><CardHeader><CardTitle className="text-base">流程设计概要</CardTitle><p className="text-xs leading-5 text-muted-foreground">按填写顺序连接能力；未完成也可保存设计稿。</p></CardHeader><CardContent className="space-y-3 text-sm">
    {!form.cards.steps.length && <p className="text-muted-foreground">添加步骤后在这里查看顺序。</p>}
    <ol className="space-y-3">{form.cards.steps.map((step, i) => <li key={step.step_id} className="min-w-0 rounded-md border p-3">
      <p className="break-words font-medium">{i + 1}. {step.description || '步骤内容待填写'}</p>
      <p className="mt-2 text-xs text-muted-foreground">{step.handling === 'each' ? '逐个处理' : step.handling === 'all' ? '整体处理' : '处理方式待选择'} · {step.skill_ref ? '使用所选固定版本' : '能力待准备'}</p>
      <p className="mt-2 break-words text-xs">{i === form.cards.steps.length - 1 ? '最后输出' : '交给下一步'}：{step.handoff_text || '待填写'}</p>
    </li>)}</ol>
    {!prepared && <p role="status" className="text-xs text-muted-foreground">已修改，待平台重新核对。设计概要不代表可执行草稿。</p>}
    {prepared && <div className="space-y-3 border-t pt-3"><p className="font-medium">{prepared.issues.length ? `必须修改 ${prepared.issues.length} 处 · 平台检查` : '平台检查完成，可以生成未发布草稿'}</p>
      {prepared.issues.map((issue, i) => <div key={i} className="space-y-1">
        <p className="break-words">{'message_template' in issue ? issue.message_template : workflowCardIssueMessage(issue)}</p>
        <Button size="sm" variant="ghost" onClick={() => onFocus('step_id' in issue ? issue.step_id : null, 'field' in issue ? issue.field : 'field_keys' in issue ? issue.field_keys[0] : null)}>定位填写项 {i + 1}</Button>
      </div>)}
      {prepared.warnings?.map((issue, i) => <p key={i} className="break-words text-xs text-muted-foreground">{workflowCardIssueMessage(issue)}</p>)}
    </div>}
    <p className="border-t pt-3 text-xs text-muted-foreground">文件和依据保留在当前流程；各步能力使用自己的资料范围。</p>
  </CardContent></Card>;
}
