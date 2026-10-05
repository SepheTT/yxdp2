Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-brief` (branch `docs/skill-brief-plan`). The user confirmed (2026-10-04): do only **P0, the static prototype**, from `tasks/platform-capability/skill-brief/skill-brief-plan.v1.md` §5. Reply in Chinese.

Build it under `tasks/platform-capability/skill-brief/prototype/`: plain HTML + CSS + a small amount of vanilla JS + an external JSON file. No API calls, no models, no uploads, no production code changes.

Content:
- Step 1, choose what to do: the processing object (检查一份病历 / 批量检查一批病历 / 逐行审核一张表格 / 回答资料里的问题 / 整理一份文档) plus data source and result form. Each option has one plain-language sentence and an example. There is also an option to start from a similar existing skill (a demo list is enough).
- Step 2, write your requirements: one large free-text area.
  - At the top, a clear notice: 写得越具体，生成的 skill 越好用；写得太简单，平台只能按常识判断，结果不会好。
  - Beside it, hints for "建议写到的方面". These are hints, not required fields.
  - The five rough → detailed example pairs from `tasks/platform-capability/skill-brief/examples-draft.md`. Show them as a switchable panel per specialty, with a "用这个范例开头" button that copies the detailed text into the box, and the note 范例只为说明写到什么程度，请按你自己的需要写.
- Step 3, read-back: show a prepared "我理解的是……" structure for the chosen example (object, check points listed one by one, basis, result form, missing items as reminders). Mark it 演示示例. The user can edit, then confirm. If the user typed custom text, show an honest note that the prototype cannot understand free text and that read-back is simulated.
- Plain Chinese for the least IT-literate pharmacist. Works at phone width. Accessible. No native browser dialogs.

Also write `prototype/README.md`: how to open it (a file path is enough), what to ask the 1–2 test users, and a short record sheet for their difficulties.

No production code, no `.env`, no models, no commit. Write the detailed report to `tasks/platform-capability/skill-brief/prompts/skill-brief-P0.report.md`.
