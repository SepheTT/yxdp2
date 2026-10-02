You are a senior backend engineer. In the worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-slim` (branch `feat/phase3-tool-output-budget`, based on main cbcc9a5b0, the same code running on local 3000), implement **patient-record tool output slimming (option 1) and page-level original-text reading (option 3)**. The user approved this on 2026-10-02. Option 2 (a total cap on conversation history) is **out of scope** for this round.

# Background (verified)

See section 3 of `tasks/patient-record-platform/prompts/phase3-trial-run-issues.report.md` (copied from the fix branch; if this worktree does not have it, read `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-fix/tasks/patient-record-platform/prompts/phase3-trial-run-issues.report.md`). In the real trial run on sample 1 (run 78d2c404…):

- Round 2, reading by category (basic_info 168 rows + diagnosis 39 rows), returned **about 612,000 characters**.
- The overview is about 140,000 characters and the default medication list about 50,000 characters.
- Before the third model call the history was about 800,000 characters, and that single call took 145 seconds.
- After that the model read original text in tiny blocks (5–67 characters each), one at a time, for 20+ rounds.

The earlier hand-assembled slim input (`skill-trial-v2c`, about 18,000 tokens) ran in about 30 seconds per call. The hospital model is 27B, so tool output must have a hard cap.

# What to do (only the six patient-record tools in the shared catalog; the chat-path behaviour stays the same or degrades acceptably — explain)

1. **Per-call output budget**: each tool response has a hard character budget (suggested default ≤ 8,000 characters; it may differ per tool; give your reasoning). Anything over the budget must be **paged with a cursor**. Never truncate silently: the response must say "第 N/M 页，还有更多".
2. **Overview** (`patient_record_overview`): return only a document list (type, title, page range, count) plus category counts. No detail rows. Target ≤ 4,000 characters.
3. **Read by category** (`patient_record_list_records`):
   - Return **compact rows** by default: key fields only (for example, for diagnosis: name / category / time / quality; for labs: item / value / unit / time / flag) plus `fact_id` and page number.
   - Paginate.
   - Support a `fields`/`query` filter (for example: only labs whose item names contain a keyword).
   - Original text and full fields come through `read_original` or a "detail" parameter.
4. **Medication list**: the default response is the compact item list (`entry_id`/name/dose/unit/route/frequency/start-stop/order_type/group/key issues); occurrences show only the count and page numbers; reference partitions keep only counts. Paginate when over budget.
5. **Page-level original reading** (option 3): `patient_record_read_original` supports reading **a whole page** (or a contiguous range of units on a page) by page number, merged into one response. Page by budget when the content is too long. **The citation rules do not change**: register a receipt for each actually delivered contiguous unit/range (citation_eligible), and the model can cite any unit within it. Keep the existing per-unit reading for backward compatibility.
6. **Tool descriptions**: update the tool descriptions (what the model sees) to say "返回有上限、可翻页；读原文请按页读". Also update the patient-record creation guide in the creation-assistant prompt (from step 5) to match.
7. Do not change citation validation, report validation, permissions or model routing.

# Validation

- **Offline replay**: on the sample 1/4/5 snapshots in the local main database (read-only), call each tool's default and page-turning responses and report the character count for each response. Every response must be ≤ its budget.
- Reconstruct the call sequence of run 78d2c404 (overview → medication list → category reads → original reads) and estimate cumulative input after slimming, versus 800,000 characters before.
- Unit tests:
  - budget and paging (none dropped, none duplicated, page turns stay consistent);
  - compact fields;
  - filters;
  - the receipt range for page-level reads;
  - citation positive and negative cases;
  - old-path compatibility;
  - the chat path.
- Run from `backend/`: `-p 'test_patient_record*.py'`, `-p 'test_tool_runtime*.py'`, `-p 'test_skill_run*.py'`, `-p 'test_general_authoring*.py'`.
- **Do not call real models.** Claude runs the real trial after this is merged and deployed.

# Discipline

No reading or printing `.env`/secrets; the database is read-only; no service restarts; no commits; do not touch other worktrees; keep changes minimal.

# Final reply (in Chinese)

The budget for each tool and the reasoning, before/after response sizes (table), estimated cumulative input for the run 78d2c404 sequence, changes to citation receipts, files changed, test results, and anything not done.
