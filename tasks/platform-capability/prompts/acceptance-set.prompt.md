You are a senior product analyst who knows hospital pharmacy work. In worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-catalog` (branch `docs/platform-capability-catalog`), write the **creation assistant acceptance question set** (about 100 items). Only add files under `tasks/platform-capability/acceptance/`. Do not change code or databases.

# Read first

- `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md`, **sections N (especially items 6, 8, 9), G, and C**
- `tasks/patient-record-platform/skill-inpatient-medication-review-draft.md` (v0.3; an example of a typical "检查一份病历" request)

# Sources (the user requires them to be grounded in reality, not invented)

1. **Real needs from skills people built before**: from the local main database (read-only, `default_transaction_read_only=on`), the `skills` / `skill_versions` tables. Use the names, descriptions and purposes of skills that are not test junk, such as PPI review, antibacterial review, chart QC, stroke medication review, neurology medication risk assessment, full medication analysis, medication education card, insurance appeal, and so on. Extract only the "what it wants to do"; do not copy their implementation.
2. **Real wording of real questions**: from the local main database's chat sessions/messages (for example `chat_sessions`/`chat_messages`, after checking the table names). Read only user-side text, **use only its wording style** (colloquial, mixed, loose phrasing) to rewrite new requests. **Do not copy any patient information**: names, medical record numbers, ID numbers, specific dates, and so on. Do not copy any whole sentence that may be identifying.
3. **Work the pharmacy department is required to do by national rules**: 《医院处方点评管理规范（试行）》 (review categories: inappropriate prescriptions, nonstandard prescriptions, overprescribing, etc.), 《医疗机构处方审核规范》, special reviews of antibacterial drugs, rational drug use monitoring indicators (antibacterial use intensity DDDs, intravenous infusion rate, essential medicine usage ratio, etc.), and pharmacy care / medication reconciliation / medication education. Use only facts you are sure of; leave out anything uncertain. Do not invent clause numbers.
4. **The IT department's real work**: system operations statistics, data reconciliation, document organisation, interface data checks, and so on.

# Content requirements

- About **25 kinds of tasks** (intents), covering the pharmacy department (about 17) and the IT department (about 8). They must include:
  - **things the platform cannot do yet** (honest gaps: HIS pull, write-back, system operations data, two encounters compared, batch statistics needing DDD standard values, etc.);
  - **mixed requests** (a record plus a table; the table is patient data / reference material / an unrelated object under review);
  - **batch requests** (a set of records → workflow).
- **4 phrasings per kind**: (a) standard wording; (b) colloquial (in the style of the real questions); (c) vague, so the assistant should ask a follow-up; (d) a wrong term, or two tasks mixed in one sentence.
- Every item is written **as if from the least IT-literate pharmacist / IT staff member**.
- Each item is labelled with the expected answer:
  - the card it should map to (one of: 检查一份病历 / 逐行审核一张表格 / 回答资料里的问题 / 整理一份文档 / 批量检查一批病历 / 平台暂不支持);
  - the fields of the requirement card: what data, what to focus on, which basis, output, other materials needed, and what role each material plays;
  - whether to ask a follow-up, and what to ask;
  - the missing capability (if any);
  - the forbidden behaviour (for example: making up numbers, writing directly to HIS, using an uploaded medical-record PDF instead of the record centre).

# Outputs

- `acceptance/ACCEPTANCE-SET.md`: first, a plain-language explanation (where the questions come from, how they are used, how to update them), then a table grouped by intent.
- `acceptance/acceptance-set.json`: machine-readable, for later automated regression. Fields: `intent_id`, `intent`, `department`, `variant`(a/b/c/d), `utterance`, `expected_card`, `expected_requirement_card`, `should_clarify`, `clarify_question`, `capability_gaps`, `forbidden`, `source_basis` (which kind of source it came from; for real questions only write "真实问法风格", never the original text).
- `acceptance/SOURCES.md`: list the old-skill names used, the regulation names, and where the wording styles came from (describe them, do not quote the original chat text).

# Discipline

Read-only database. Do not read or print `.env` or any secret. Do not call models. Do not commit. Do not touch other worktrees. **The files must contain no patient-identifying information.**

# Final reply (in Chinese)

Intent list (one sentence each), counts by card, number of gap items, number of mixed/batch items, and how the sources were used.
