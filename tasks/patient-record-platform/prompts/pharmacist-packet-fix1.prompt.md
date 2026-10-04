Same worktree, uncommitted packet work. Review finding (Claude looked at the generated `sample-01.html`): readable, but not pharmacist-friendly yet. Fix in the generator, then regenerate part A into a NEW output folder. Reply in Chinese.

1. Internal ids leak into the text: fact tokens like `[m_168976e526e6a972f37af269]` and `[source:src5-df0b364fe832]`, plus run ids at the top. Replace fact/basis tokens with readable footnote labels (原文1, 原文2… / 指南1, 指南2…) that link to the excerpt list below each issue. Move run ids into a small "技术信息" footer.
2. Status codes are English (partial, verified, unverified, source_verified, matched, pending_pharmacist_review). Show plain Chinese labels (e.g. 病历原文已核对 / 部分核对；指南出处已核对 / 未核实；待药师审核). Keep a mapping table in the script.
3. The trigger text repeats the same order line many times, because fact excerpts are expanded inline. Show each referenced excerpt once, deduplicated, in the footnote list. Inline, show only the label.
4. The page is very long (about 18k px for one sample). Keep the issues first. Collapse the ledger and gaps sections behind `<details>` (they stay printable via a print stylesheet that expands them).

Re-run the unit tests and add assertions: no raw token pattern `[m_` / `[source:` / `[fact:` / `[basis:` in the output, and no English status codes. Do not print patient content. No commit. Write the detailed report to `tasks/patient-record-platform/prompts/pharmacist-packet-fix1.report.md`.
