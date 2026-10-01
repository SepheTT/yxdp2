You are a senior platform engineer. In the worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-phase3` (branch `docs/phase3-slice1-plan`, based on origin/main 8b2899802), write the **wiring plan** for the first slice of patient-record platform phase 3. This task is **investigation and planning only: do not change any production code** (`backend/`, `frontend/`, `agent-runtime/`, `ocr-adapter/`, `scripts/`). You may only add or modify files under `tasks/patient-record-platform/`.

# Required reading (in order)

1. `AGENTS.md` section `## Decision and Execution Standard (Required)`
2. `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` (follow its five steps and its wiring-plan template strictly; step 5, "implement", is out of scope for this task)
3. `docs/skill-authoring/SKILL_CAPABILITY_SOURCES.md` and the live fact sources it points to
4. `tasks/patient-record-platform/README.md`
5. `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md`, in particular sections C, D, E (including the new entry "阶段 3 第一刀的运行方式"), F, G, K and L

# Confirmed decisions (do not reopen)

- Patient-record capabilities are built **once, as Python gateway tools**, so that deep_agent and pi both call the same tools. The first slice runs on the existing deep_agent. Pi migration is not part of this slice.
- Acceptance for the first slice covers the **fact layer** only (every drug, diagnosis and lab result cited exists in the record, and each source points to the right place). The clinical-judgment layer waits for pharmacist labelling. The plan must not claim "review accuracy".
- Patient-record tasks are pinned to `qwen3.8-27b` (FP8 in the hospital). MiniMax is permanently banned.
- A patient-record-bound chat session only answers questions about the record. "Record plus guideline" judgments belong to skills (decision C).

# Target of the first slice (fill in protocol step 1 from this)

- **Scenario**: hospital inpatient medication-appropriateness review. One encounter, identified by an encounter id plus a fixed version, produces a medication review report. Each issue must cite the original record text (page or document, openable back to the source page) and a guideline or regulatory basis. A basis that cannot be verified is marked as such and never presented as verified.
- **Two ways the skill is built**: authored by us on the development side and brought into the hospital, or built by a hospital user in Skill Studio with 27B. Both must produce the same kind of skill: deep_agent, input declared as "一次就诊", able to call the patient-record tools and knowledge-base retrieval.
- **Entry points**: primary entry is a "run capability" action on the patient record detail page, with results attached to that record. Secondary entry is a "select one encounter" field on the skill run page (`/skill-run/[skillId]`) when the skill declares an encounter input.
- **Out of scope**: batch runs, Excel import, resume after interruption, merged create entry, pi migration, HIS, write-back.

# What to verify on site (every claim needs file:line, an API, or a read-only query; mark anything unproven as `unverified`)

1. **deep_agent / tool_runtime_v1 skills**:
   - how the input schema declares field types (which types exist today, and where an "encounter" type would go);
   - how tools are registered, authorised and exposed to the model;
   - where run results and evidence are persisted;
   - what evidence/citation mechanism exists (see the Evidence enforcement conventions in `CLAUDE.md`).
   Use the existing `PPI-Single Agentic点评` / `病历质控new` as inventory samples, not as templates.
2. **Pi gateway**: the actual gateway through which pi calls Python tools and the sandbox (owner, registration point, authorisation). Can a patient-record tool registered once be called by both deep_agent and pi? If not, where is the gap?
3. **Patient-record services**: the callable service boundaries of phase-2 record Q&A (`patient_record_sourceqa_*`, `source_scope='patient_record'`), the facts dimensions (`RecordFacts` backend), and document reading. How authorisation is done (per-uploader isolation, admin across uploaders, `AuthorizationContext(kind='patient_record')`). Which of these can be wrapped as tools and which need new code.
4. **Knowledge base**: which medication-related KB documents exist locally (read-only queries on `kb_documents` and related tables; list titles and counts only, no content). How a skill binds a KB and how retrieval evidence is returned. How the evidence_required/knowledge-source warning added in PR #587 fits in.
5. **Skill Studio**: how the creation assistant learns about input types and tools (operation catalog, capability catalog `/skills/capability-catalog`, `general_capability_authoring_v1` prompt). The minimum change to make it know "一次就诊" and the patient-record tools.
6. **Run entry and results display**: whether `/skill-run/[skillId]` renders input fields from the input schema, where run results are stored, and how to attach them to a patient record (existing tables or new ones).
7. **Existing asset inventory**: for each asset, mark reuse / extend / new / not creating / platform gap, with the basis.

# Deliverable

Write `tasks/patient-record-platform/phase3-slice1-wiring-plan.md`, containing:

1. The protocol's full wiring-plan template (需求理解 / 平台路由 / 库存与复用 / 接线设计 / 缺口与不确定项 / 验证方案). For hard-judgement scope: default to "no deterministic hard judgements; all conclusions are model prompts carrying evidence". If the site already has rule assets that can make deterministic checks (e.g. duplicate identical drugs, over-maximum dose), list them as options with evidence. Do not add them yourself.
2. **Slice breakdown**: the smallest independently verifiable steps in order (for example: tool layer, then input type, then run entry, then results attached to the record, then creation-assistant awareness, then first scenario skill). For each step: files touched, new tables or fields, tests, verification method, and whether real models are needed.
3. **Fact-layer acceptance protocol**: which real records to use (the de-identified test records on this machine; list the version ids), how cited drugs, diagnoses and lab results are checked against the record, quantitative thresholds (proposed, for user decision), and the review format.
4. **Risks and decisions the user must make**: say what each option changes. Only list items that change the structure; do not pick at details.
5. Put the list of commands and queries used at the end of the document.

# Discipline

- Do not read or print `.env`/secrets. Databases are **read-only**. Do not call real models (not needed for this task). Do not restart services. Do not touch `yxdp2-wt-prp-impl` or `yxdp2-wt-authoring`.
- Do not commit or push.
- Claims about platform capabilities must cite on-site evidence. Do not infer "missing" from "didn't find"; mark it `unverified`.

# Final reply (in Chinese)

A summary of the plan: the recommended slices, the key gaps, and the decisions that need the user. Put the full content in the plan file.
