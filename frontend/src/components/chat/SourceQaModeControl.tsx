"use client";
export function SourceQaModeControl({mode, onChange, disabled=false, taskReason}: {
  mode: "source_qa" | "enhanced"; onChange: (mode: "source_qa" | "enhanced") => void;
  disabled?: boolean; taskReason?: string;
}) {
  return <div className="border-t px-4 py-3 text-sm" data-testid="source-qa-mode-control">
    {taskReason ? <p className="text-muted-foreground">本次使用原任务流程：{taskReason}。资料问答仅提供所选资料的文本回答。</p> : <>
      <div className="flex flex-wrap items-center gap-3">
        <label htmlFor="source-qa-mode">回答模式</label>
        <select id="source-qa-mode" className="rounded border bg-background px-2 py-1 focus-visible:outline focus-visible:outline-2" value={mode} disabled={disabled} onChange={e => onChange(e.target.value as "source_qa" | "enhanced")}>
          <option value="source_qa">资料问答</option><option value="enhanced">增强核验</option>
        </select><span className="text-xs text-muted-foreground">对下一次请求生效</span>
      </div>
      <p className="mt-2">{mode === "source_qa" ? "基于所选资料直接回答，适合查阅、概括和比较。" : "回答后增加模型核查，通常耗时更长。"}</p>
      <p className="mt-1 text-xs text-muted-foreground">{mode === "source_qa" ? "不增加独立模型核查，关键结论可点击引用核对。" : "模型核查不等于人工审核或临床认证。"}</p>
    </>}
  </div>;
}
