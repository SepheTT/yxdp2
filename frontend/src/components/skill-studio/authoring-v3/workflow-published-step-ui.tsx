"use client";

import { useRef, useState } from "react";
import { BatchReportCard } from "@/components/skill-run/BatchReportCard";
import { TableReviewPrepare } from "@/components/skill-run/TableReviewPrepare";
import { UserTableReviewSummary } from "@/components/skill-run/UserTableReviewSummary";
import type { TableInputPolicy, TableInspection, TableMapping, TablePreview } from "@/components/skill-run/table-review-types";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import type { SavedVersionPreviewDetail, WorkspaceTarget } from "@/lib/api";
import type { MaterialChoice, WorkspaceConfigurationProps, WorkspaceRevisionExtrasProps } from "./workspace-ui";

type Action = WorkspaceConfigurationProps["action"];
export type PublishedStep = { skill_id: string; version_id: string; label: string; version_label: string;
  private_only: boolean; policy?: TableInputPolicy | null };
export type TableBatchDetails = {
  kind?: string;
  grouping?: "row" | "group" | "";
  summary?: string;
  table_trial_max?: number;
  table_settings?: { policy: TableInputPolicy | null; grouping: "row" | "group" } | null;
  requirements?: { skill_id?: string; version_id?: string; grouping?: "row" | "group"; summary?: string };
  current_requirements?: { skill_id?: string; version_id?: string };
  pinned_step?: { label: string; newer_version_label: string | null };
  step_changes?: { skill_id: string; version_id: string };
};

function stepLabel(step: PublishedStep) {
  return [step.label, step.version_label, step.private_only ? "仅自己可用" : ""].filter(Boolean).join(" · ");
}

export function TableBatchConfiguration({ data, action, locked }: { data: TableBatchDetails; action: Action; locked: boolean }) {
  const [options, setOptions] = useState<PublishedStep[]>();
  const [selected, setSelected] = useState(data.requirements?.version_id || "");
  const [grouping, setGrouping] = useState<"row" | "group" | "">(data.requirements?.grouping || data.grouping || "");
  const [summary, setSummary] = useState(data.requirements?.summary || data.summary || "");
  const [error, setError] = useState("");
  const chosen = options?.find(option => option.version_id === selected);
  const fixedGrouping = chosen?.policy?.grouping;
  const effectiveGrouping = fixedGrouping || grouping;

  async function load() {
    setError("");
    try {
      const found = await action<{ options: PublishedStep[]; preselected: string | null }>("available_workflow_table_steps");
      setOptions(found?.options || []);
      if (found?.preselected && !selected) setSelected(found.preselected);
    } catch { setError("暂时无法读取可用的已发布技能。"); }
  }

  async function confirm() {
    if (!chosen || !effectiveGrouping || !summary.trim()) return;
    setError("");
    try {
      await action("confirm_workflow_requirements", { skill_id: chosen.skill_id, version_id: chosen.version_id,
        grouping: effectiveGrouping, summary: summary.trim() });
    } catch { setError("暂时无法确认要求，请核对技能、分组和汇总要求后重试。"); }
  }

  return <div className="space-y-3">
    {!options ? <Button type="button" variant="outline" disabled={locked} onClick={() => void load()}>选择每行使用的已发布技能</Button>
      : options.length ? <label className="block text-sm">每行（或每组）使用的技能
        <select aria-label="每行使用的技能" className="ml-2 rounded border bg-background p-1" value={selected}
          onChange={event => setSelected(event.target.value)}>
          <option value="">请选择</option>
          {options.map(option => <option key={option.version_id} value={option.version_id}>{stepLabel(option)}</option>)}
        </select>
      </label> : <p>当前没有能逐行使用的已发布技能。请先在新建里做好单份检查技能并发布，再回来选择。</p>}
    {options && <p className="text-xs text-muted-foreground">只列出能放进流程并完成汇总的技能；标“仅自己可用”的技能，别人运行这个流程时会被拒绝。</p>}
    {chosen && <fieldset className="space-y-1 text-sm">
      <legend>表格怎么分</legend>
      {fixedGrouping ? <p>这个技能要求{fixedGrouping === "row" ? "每行一份" : "同一编号的多行合为一组"}。</p> : <>
        <label className="mr-4"><input type="radio" name="table-grouping" checked={grouping === "row"}
          onChange={() => setGrouping("row")} /> 每行一份</label>
        <label><input type="radio" name="table-grouping" checked={grouping === "group"}
          onChange={() => setGrouping("group")} /> 同一编号的多行合为一组</label>
      </>}
    </fieldset>}
    {chosen && <label className="block text-sm">全部处理后的汇总要求
      <Textarea aria-label="汇总要求" value={summary} maxLength={16000} onChange={event => setSummary(event.target.value)} />
    </label>}
    {chosen && <Button type="button" variant="outline" disabled={locked || !effectiveGrouping || !summary.trim()}
      onClick={() => void confirm()}>确认技能、分组和汇总要求</Button>}
    {data.requirements?.skill_id && <p role="status" className="text-sm">已保存执行要求。</p>}
    {error && <p role="alert">{error}</p>}
  </div>;
}

export function TableBatchPicker({ data, action, slot, onSelect, onClose, attachments = false }: {
  data: TableBatchDetails; action: Action; slot: "primary" | "secondary"; onSelect: (choice: MaterialChoice) => void; onClose: () => void;
  attachments?: boolean;
}) {
  const settings = data.table_settings;
  const lastPreview = useRef<{ digest?: string; fileId?: string }>({});
  const [error, setError] = useState("");
  if (!settings) return <Card className="space-y-2 p-4">
    <p>先确认每行使用的技能和分组，再选表格。</p><Button variant="ghost" onClick={onClose}>返回</Button>
  </Card>;
  const policy = settings.policy || undefined;
  const columns = policy ? [...new Set([...Object.values(policy.check_fields).flat(),
    ...(policy.group_key_field ? [policy.group_key_field] : [])])] : [];
  const limit = data.table_trial_max || 2;
  return <Card className="space-y-3 p-4">
    <p className="text-sm">试用表格请只含 1 至 {limit} 组；正式运行时最多 300 组。</p>
    {attachments && <p className="text-sm">本次只用所选表格试跑，起草时附的其他资料和样例留在草稿中。</p>}
    <TableReviewPrepare skillId="workspace" versionId="draft" inputPolicy={policy} requiredGrouping={settings.grouping}
      declaredColumns={columns.map(key => ({ key, label: key, required: true }))}
      workspaceSelection={{
        wholeTable: true,
        allowLibrary: true,
        inspect: async (file_id, sheet) => {
          const result = await action<TableInspection>("inspect_workflow_table", { file_id, ...(sheet && { sheet }) });
          if (!result) throw new Error("无法打开这份表");
          return result;
        },
        preview: async (file_id, mapping: TableMapping) => {
          const result = await action<TablePreview & { selection_digest?: string }>("preview_workflow_table", { file_id, mapping });
          if (!result) throw new Error("请核对表头和列对应");
          lastPreview.current = { digest: result.selection_digest, fileId: file_id };
          return result;
        },
        select: async ({ fileId, mapping }) => {
          setError("");
          if (!lastPreview.current.digest || lastPreview.current.fileId !== fileId) {
            setError("请先预览这份表。");
            return;
          }
          const ref = await action<{ material_id: string; material_revision: string }>("confirm_workflow_material",
            { file_id: fileId, mapping, slot, selection_digest: lastPreview.current.digest,
              ...(attachments ? { confirm_attachment_roles: true } : {}) });
          if (ref) onSelect({ id: ref.material_id, revision: ref.material_revision, label: "试用表格" });
        },
      }} />
    {error && <p role="alert">{error}</p>}
    <Button variant="ghost" onClick={onClose}>返回</Button>
  </Card>;
}

export function StepChange({ data, action, current, kind }: {
  data: TableBatchDetails; action: Action; current: WorkspaceTarget; kind: "table_batch" | "encounter_batch";
}) {
  const [options, setOptions] = useState<PublishedStep[]>();
  const [selected, setSelected] = useState("");
  const [error, setError] = useState("");
  const pinned = data.pinned_step;
  const pending = data.step_changes;

  async function load() {
    setError("");
    try {
      if (kind === "table_batch") {
        const found = await action<{ options: PublishedStep[] }>("available_workflow_table_steps", {}, current);
        setOptions(found?.options || []);
      } else {
        const found = await action<{ skill_id: string; version_id: string; label: string }[]>("available_workflow_record_steps", {}, current);
        setOptions((found || []).map(item => ({ ...item, version_label: "", private_only: false })));
      }
    } catch { setError("暂时无法读取可用的已发布技能。"); }
  }

  async function change() {
    const option = options?.find(item => item.version_id === selected);
    if (!option) return;
    setError("");
    try { await action("change_workflow_step", { skill_id: option.skill_id, version_id: option.version_id }, current); }
    catch { setError("这个技能现在不能放进流程，请换一个。"); }
  }

  return <details className="rounded-md border p-3 text-sm">
    <summary className="cursor-pointer">换用技能{pinned?.newer_version_label ? `（「${pinned.label}」已发布${pinned.newer_version_label}，本流程仍用原版本）` : ""}</summary>
    <div className="space-y-2 pt-2">
      {pending ? <>
        <p role="status">已选好要换用的技能。重新试跑后生效；换用前后的技能对表格列要求不同时，需要重新选试用表格。</p>
        <Button type="button" variant="ghost" onClick={() => void action("cancel_workflow_step_change", {}, current)}>不换了</Button>
      </> : !options ? <Button type="button" variant="outline" onClick={() => void load()}>查看可换用的技能</Button>
        : <>
          <select aria-label="换用的技能" className="rounded border bg-background p-1" value={selected}
            onChange={event => setSelected(event.target.value)}>
            <option value="">请选择</option>
            {options.map(option => <option key={option.version_id} value={option.version_id}>{stepLabel(option)}</option>)}
          </select>
          <Button type="button" variant="outline" disabled={!selected} onClick={() => void change()}>换用这个技能</Button>
        </>}
      {error && <p role="alert">{error}</p>}
    </div>
  </details>;
}

export function TableBatchResult({ preview, action, current }: {
  preview: SavedVersionPreviewDetail; action?: Action; current?: WorkspaceTarget | null; data?: TableBatchDetails;
}) {
  // Any trial of the current version (first run, second table, repeat) can carry the confirmed summary.
  const sameVersion = Boolean(current && current.version_id === preview.skill_version_id);
  const report = (preview as unknown as { workspace_result?: { report?: { items?: { result_unavailable?: boolean }[] } } })
    .workspace_result?.report;
  if (report?.items?.some(item => item.result_unavailable)) {
    // Raw result pages are closed for the whole run; the checked projection explains and offers the fix.
    const withheld = report.items.filter(item => item.result_unavailable).length;
    return <div className="space-y-2">
      <p role="alert">这次试跑有 {withheld} 组的结果无法核对：所用的技能已停用或你无权使用。这次结果需要换用技能后重新试跑再查看或导出。</p>
    </div>;
  }
  return <div className="space-y-3">
    <UserTableReviewSummary runId={preview.run_id} runStatus={preview.status} embedded />
    {sameVersion && action && current && <>
      <p className="text-sm">交审前请生成并确认这次试跑的汇总报告。</p>
      <BatchReportCard runId={preview.run_id} runStatus={preview.status}
        onConfirmed={() => void action("refresh_review_eligibility", {}, current)} />
    </>}
  </div>;
}

export function PublishedStepRevision({ workspace, current, action, disabled, impactMessage, onRevise }: WorkspaceRevisionExtrasProps) {
  const data = (workspace.adapter_view || {}) as TableBatchDetails;
  if (data.kind !== "table_batch" && data.kind !== "encounter_batch") return null;
  return <div className="space-y-2">
    <StepChange data={data} action={action} current={current} kind={data.kind} />
    {data.step_changes && <>
      {impactMessage && <p role="status" className="text-sm">{impactMessage}</p>}
      <Button type="button" disabled={disabled} onClick={onRevise}>
        {impactMessage ? "确认换用，再试一次" : "核对换用技能后的试跑"}</Button>
    </>}
  </div>;
}
