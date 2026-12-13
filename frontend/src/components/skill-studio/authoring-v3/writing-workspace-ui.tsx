import { moveOrderedItem, OrderedItemActions } from "./ordered-items";
import { AuthorResult } from "@/components/result-view/AuthorResult";
import { RunAnswers } from "@/components/skill-run/RunAnswers";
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

// The box shows several quotes separated by a blank line and keeps the typed text as one
// entry while editing; saving splits it back so each quote is located on its own.
function splitQuotes(quotes: string[]) {
  return quotes.flatMap(quote => quote.split(/\n[ \t]*\n/)).map(quote => quote.trim()).filter(Boolean);
}

function savedSections(shape: unknown): WorkspaceSections {
  return sectionsFrom(shape).map(section => ({ ...section, source_quotes: splitQuotes(section.source_quotes) }));
}

function ready(shape: unknown) {
  const sections = savedSections(shape);
  return sections.length > 0 && sections.every(section => section.title.trim() && section.source_quotes.length > 0);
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
        <summary className="text-sm">优先看哪些病历内容</summary>
        <p className="text-xs text-muted-foreground">会先看这些，其余内容仍会读。</p>
        <ol className="space-y-1 pl-6">
          {(section.priority_sources || []).map((id, position, order) => <li key={id}>
            {options.find(option => option.id === id)?.label || "这类内容现在用不了"}
            <OrderedItemActions disabled={disabled || locked} first={position === 0} upText="前移"
              onMoveUp={() => edit(index, { priority_sources: moveOrderedItem(order, position, position - 1) })}
              onRemove={() => edit(index, { priority_sources: order.filter(value => value !== id) })} />
          </li>)}
        </ol>
        <select aria-label={`第 ${index + 1} 部分再加一类病历内容`} value="" disabled={disabled || locked}
          onChange={event => edit(index, { priority_sources: [...(section.priority_sources || []), event.target.value] })}>
          <option value="" disabled>再加一类</option>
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
  savedShape: shape => ready(shape) ? { ...(shape as object), sections: savedSections(shape) } : undefined,
  ready: (_workspace, shape) => ready(shape),
  revision: () => undefined,
  Picker: WorkspaceRecordPicker,
  Configuration,
  renderResult: preview => preview.result_view
    ? <>
      <RunAnswers answers={preview.run_answers} />
      {preview.result_completion && <p role="status" className="text-sm font-medium">{preview.result_completion.label}</p>}
      <AuthorResult runId={preview.run_id} view={preview.result_view} readOnly showExport={false} />
    </>
    : null,
  Comparison: WritingWorkspaceComparison,
};
