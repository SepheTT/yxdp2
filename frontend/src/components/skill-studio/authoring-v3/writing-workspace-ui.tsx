import { AuthorResult } from "@/components/result-view/AuthorResult";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { WorkspaceSections } from "@/lib/api";
import { WorkspaceRecordPicker } from "./WorkspaceRecordPicker";
import { WritingWorkspaceComparison } from "./WritingWorkspaceComparison";
import type { WorkspaceConfigurationProps, WorkspaceUi } from "./workspace-ui";

export const WRITING_WORKSPACE_KEY = "record-writing";

function sectionsFrom(shape: unknown): WorkspaceSections {
  return (shape as { sections?: WorkspaceSections } | undefined | null)?.sections || [];
}

function ready(shape: unknown) {
  const sections = sectionsFrom(shape);
  return sections.length > 0 && sections.every(section => section.title.trim()
    && section.source_quotes.every(quote => quote.trim()));
}

function Configuration({ draft, shape, setShape, disabled, locked }: WorkspaceConfigurationProps) {
  const sections = sectionsFrom(shape);
  const options = draft.writing_source_options || [];
  function edit(index: number, fields: Partial<WorkspaceSections[number]>) {
    setShape({ sections: sections.map((section, i) => i === index ? { ...section, ...fields } : section) });
  }

  return <>
    <h3 className="font-medium">报告会写哪些部分</h3>
    {sections.map((section, index) => <div key={section.key || index} className="grid grid-cols-[10rem_1fr] gap-2">
      <Input aria-label={`第 ${index + 1} 部分标题`} value={section.title} disabled={disabled || locked}
        onChange={event => edit(index, { title: event.target.value })} />
      <Textarea aria-label={`第 ${index + 1} 部分的工作说明原句`} rows={2}
        value={section.source_quotes.join("\n\n")} disabled={disabled || locked}
        onChange={event => edit(index, { source_quotes: [event.target.value] })} />
      {options.length > 0 && <details className="col-span-2">
        <summary className="text-sm">先读哪些原文</summary>
        <ol className="space-y-1 pl-6">
          {(section.priority_sources || []).map((id, position, order) => <li key={id}>
            {options.find(option => option.id === id)?.label || "当前无法使用的原文"}
            <Button type="button" variant="ghost" size="sm" disabled={disabled || locked || position === 0}
              onClick={() => {
                const updated = [...order];
                [updated[position - 1], updated[position]] = [updated[position], updated[position - 1]];
                edit(index, { priority_sources: updated });
              }}>前移</Button>
            <Button type="button" variant="ghost" size="sm" disabled={disabled || locked}
              onClick={() => edit(index, { priority_sources: order.filter(value => value !== id) })}>移除</Button>
          </li>)}
        </ol>
        <select aria-label={`第 ${index + 1} 部分增加原文来源`} value="" disabled={disabled || locked}
          onChange={event => edit(index, { priority_sources: [...(section.priority_sources || []), event.target.value] })}>
          <option value="" disabled>增加原文来源</option>
          {options.filter(option => !section.priority_sources?.includes(option.id)).map(option =>
            <option value={option.id} key={option.id}>{option.label}</option>)}
        </select>
      </details>}
    </div>)}
    <Button variant="ghost" disabled={disabled || locked || sections.length >= 20}
      onClick={() => setShape({ sections: [...sections, { title: "", source_quotes: [""] }] })}>增加一部分</Button>
  </>;
}

export const writingWorkspaceUi: WorkspaceUi = {
  materialName: "病历",
  noResult: "这次没有可查看的正文。可以更换材料或重试。",
  markPlaceholder: "例：这段少写了出院后的复诊时间。",
  step: () => "materials",
  editableShape: workspace => ({ sections: sectionsFrom(workspace?.shape || workspace?.adapter_view).length
    ? sectionsFrom(workspace?.shape || workspace?.adapter_view) : [{ title: "", source_quotes: [""] }] }),
  savedShape: shape => ready(shape) ? shape : undefined,
  ready: (_workspace, shape) => ready(shape),
  revision: () => undefined,
  Picker: WorkspaceRecordPicker,
  Configuration,
  renderResult: preview => preview.result_view
    ? <>
      {preview.result_completion && <p role="status" className="text-sm font-medium">{preview.result_completion.label}</p>}
      <AuthorResult runId={preview.run_id} view={preview.result_view} readOnly showExport={false} />
    </>
    : null,
  Comparison: WritingWorkspaceComparison,
};
