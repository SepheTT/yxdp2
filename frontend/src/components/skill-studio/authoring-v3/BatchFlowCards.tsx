"use client";
import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { getBatchFlowOptions, type BatchFlowOption, type BatchFlowPlan, type WorkflowAuthoringFormInput } from '@/lib/api';
import { formError } from './use-authoring-form';
import { versionLabelDisplay } from '@/lib/version-label';

const readableVersion = (label: string) => /^package-\d+$/.test(label) ? '导入版' : versionLabelDisplay(label);

export function BatchFlowCards({ form, disabled, onChange, onCreateSingle }: {
  form: WorkflowAuthoringFormInput; disabled: boolean;
  onChange: (form: WorkflowAuthoringFormInput) => void; onCreateSingle: () => void;
}) {
  const plan = form.batch_plan!;
  const [options, setOptions] = useState<BatchFlowOption[]>([]);
  const [error, setError] = useState('');
  const [loaded, setLoaded] = useState(false);
  useEffect(() => { let alive = true; void getBatchFlowOptions().then(value => { if (alive) { setOptions(value); setLoaded(true); } }).catch(err => { if (alive) setError(formError(err)); }); return () => { alive = false; }; }, []);
  function change(patch: Partial<BatchFlowPlan>) { onChange({ ...form, batch_plan: { ...plan, confirmed: false, ...patch } }); }
  const matches = options.filter(o => o.object_kind === plan.object_kind);
  const selected = matches.find(o => o.skill_id === plan.child_skill_id && o.version_id === plan.child_version_id);
  return <div className="space-y-4">
    <details className="rounded-md border p-4"><summary>你最初说的工作</summary><p className="mt-2 whitespace-pre-wrap text-sm">{plan.original_text}</p></details>
    {plan.unsupported_reason && <p role="alert" className="rounded-md border p-4">{plan.unsupported_reason}。目前支持一套只读技能逐份或逐行处理，再汇总。请修改原需求后重新创建。</p>}
    <section className="space-y-3 rounded-md border p-4" aria-label="准备对象">
      <h2 className="font-semibold">① 准备对象</h2>
      <p>{plan.object_kind === 'table' ? '每次运行时选一张 Excel 或 CSV，核对表头、列对应和对象数。' : '每次运行时从病历中心选择病历，逐份核验查看权限并固定版本。'}</p>
      {plan.object_kind === 'table' && <label className="block text-sm">怎样算一份？ <select aria-label="怎样算一份" className="rounded border p-2" disabled={disabled} value={plan.grouping} onChange={e => change({ grouping: e.target.value as BatchFlowPlan['grouping'] })}>
        <option value="unspecified">请选择</option><option value="row">每行一份</option><option value="group">同一编号的多行合成一份</option></select></label>}
    </section>
    <section className="space-y-3 rounded-md border p-4" aria-label="逐项检查">
      <h2 className="font-semibold">② 逐项检查</h2><p className="text-sm">你指定的工作：{plan.child_query || '请选一套已发布技能'}</p>
      {error && <p role="alert">{error}</p>}
      <label className="block text-sm">每份使用哪个技能？<select aria-label="每份使用哪个技能" className="mt-2 block w-full rounded border p-2" disabled={disabled || !loaded} value={selected ? `${selected.skill_id}:${selected.version_id}` : ''} onChange={e => {
        const item = matches.find(o => `${o.skill_id}:${o.version_id}` === e.target.value);
        change({ child_skill_id: item?.skill_id || null, child_version_id: item?.version_id || null });
      }}><option value="">{loaded ? '选择已发布的单份技能与版本' : '正在查找可用技能…'}</option>{matches.map(o => <option key={o.version_id} value={`${o.skill_id}:${o.version_id}`}>{o.name} · {readableVersion(o.version_label)}</option>)}</select></label>
      {selected && <div className="whitespace-pre-wrap rounded bg-secondary p-3 text-sm"><p>已选：{selected.name} · {readableVersion(selected.version_label)}</p><p className="mt-1">{selected.description.slice(0, 1200)}</p><details className="mt-2 text-xs"><summary>查看版本标识</summary><p>{selected.version_id}</p></details></div>}
      {loaded && !matches.length && <p>当前没有符合条件的已发布技能。先完成单份技能；病历技能还需管理员核对事实和出处。</p>}
      <Button variant="outline" disabled={disabled} onClick={onCreateSingle}>没有合适的，先创建单份技能</Button>
    </section>
    <section className="space-y-3 rounded-md border p-4" aria-label="生成汇总">
      <h2 className="font-semibold">③ 生成汇总</h2><p className="text-sm">检查结束后按这些要求生成 Word 汇总和 Excel 明细。问题、需人工、没查完与检查限制都会保留。</p>
      <Textarea aria-label="汇总要求" rows={5} disabled={disabled} value={plan.summary_requirement} onChange={e => change({ summary_requirement: e.target.value })} />
      <label className="flex gap-2 text-sm"><input type="checkbox" disabled={disabled || !selected || !!plan.unsupported_reason || !plan.summary_requirement.trim() || plan.object_kind === 'table' && plan.grouping === 'unspecified'} checked={plan.confirmed} onChange={e => change({ confirmed: e.target.checked })} />我已核对对象、单份技能版本和汇总要求</label>
    </section>
  </div>;
}
