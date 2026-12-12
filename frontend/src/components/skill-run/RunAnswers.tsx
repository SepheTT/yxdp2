import type { RunAnswer } from "@/lib/api";

/** What the user answered before this run, word for word; shown only when the skill asked anything. */
export function RunAnswers({ answers }: { answers?: RunAnswer[] | null }) {
  if (!answers?.length) return null;
  return <section aria-label="本次使用者填写" className="overflow-x-auto rounded-md border border-faint">
    <h3 className="bg-muted/40 px-3 py-2 text-sm font-medium">本次使用者填写</h3>
    <dl className="text-sm">
      {answers.map((answer, index) => <div key={`${index}:${answer.label}`}
        className="grid grid-cols-2 gap-3 border-t border-faint px-3 py-2">
        <dt className="text-muted-foreground">{answer.label}</dt>
        <dd className={answer.value === null ? "text-warning-fg" : "whitespace-pre-wrap break-words"}>
          {answer.value ?? "未填写"}
        </dd>
      </div>)}
    </dl>
  </section>;
}
