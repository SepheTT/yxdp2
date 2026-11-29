import { AuthorResult } from "@/components/result-view/AuthorResult";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { WorkspaceSections } from "@/lib/api";
import { WorkspaceRecordPicker } from "./WorkspaceRecordPicker";
import { WritingWorkspaceComparison } from "./WritingWorkspaceComparison";
import type { WorkspaceConfigurationProps, WorkspaceUi } from "./workspace-ui";

function sectionsFrom(shape: unknown): WorkspaceSections {
  return (shape as { sections?: WorkspaceSections } | undefined | null)?.sections || [];
}

function ready(shape: unknown) {
  const sections = sectionsFrom(shape);
  return sections.length > 0 && sections.every(section => section.title.trim()
    && section.source_quotes.every(quote => quote.trim()));
}

function Configuration({ shape, setShape, disabled, locked }: WorkspaceConfigurationProps) {
  const sections = sectionsFrom(shape);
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
  Result: ({ preview }) => preview.result_view
    ? <AuthorResult runId={preview.run_id} view={{ ...preview.result_view, editable: false }} showExport={false} />
    : <p>这次没有可查看的正文。可以更换材料或重试。</p>,
  Comparison: WritingWorkspaceComparison,
};
