Continue in worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-rc` (branch `feat/phase3-report-contract-v03`). The report contract v0.3 is done but not yet committed; see `prompts/phase3-report-contract-v03.report.md`. This round fixes one gap in step 5. The user has authorised it.

# Symptom (Claude tested this on local 3000)

In the Creation Center, the 27B creation assistant was given only a plain-language requirement: "针对一次住院病历，检查住院期间用药是否合理，重点看抗菌药物、剂量、疗程、溶媒，每个问题给出病历原文出处和指南依据，输出用药点评报告". On its own it declared an `encounter` input, picked the six patient-record tools plus `search_skill_kb`, set `evidence_required=true`, and wrote the ledger and "待药师审核" into the prompt. That part is correct.

But it **designed its own report fields** (`result_contract` kind=json, required_keys: report_title, encounter_summary, medication_ledger, issues, evidence_gaps, disclaimer). These do not match the host report contract (encounter_ref/facts/issues/ledger/gaps). A run would then hit an instruction conflict, or the report would be rejected.

**Root cause**: neither the capability catalogue nor the creation prompt says that an encounter skill's output format is defined by the host. The validator does not normalise it either.

# What to do

1. Runtime capability catalogue (`runtime_capability_catalog_service.py`): add a statement for the encounter input type: "绑定一次就诊的 skill，其最终输出由宿主报告契约规定（encounter_ref/facts/issues/ledger/gaps），skill 不自定义顶层输出字段；业务栏目写在 issues 的字段与推理中". Derive the contract summary from `patient_record_result_contract` rather than hard-coding a second copy.
2. Both creation prompts (the conversational `_SKILL_SYSTEM_PROMPT` and the one-shot `general_capability_authoring_v1.md`): add the same rule to the patient-record creation guide.
3. Candidate validation and normalisation:
   - When a skill declares an `encounter` input, its `output_schema.result_contract` is normalised by the host to the "host patient-record report contract" (a fixed identifier such as `kind=patient_record_report`). Any custom `required_keys` the model writes are dropped and a non-blocking prompt is recorded: "已改用系统规定的病历报告格式".
   - Apply, version creation and package import all go through the same normalisation.
   - The step-6a development package (`tasks/patient-record-platform/skills/inpatient-medication-review/`, whose `result_contract` is json with required_keys encounter_ref/facts/issues/ledger/gaps) also normalises to the same identifier on import.
   - Tell me whether this skill already imported on local 3000 needs re-importing. Explain only; do not touch the database.
4. Tests:
   - the catalogue contains the format statement;
   - both prompts contain it;
   - an encounter skill with custom output fields is normalised with a prompt;
   - non-encounter skills are unaffected;
   - package import normalisation;
   - apply persists it.

# Testing and discipline

- Set `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test` (bootstrap also defaults it).
- From `backend/`, run `-p 'test_general_authoring*.py'`, `-p 'test_skill*.py'` and `-p 'test_patient_record*.py'`.
- Frontend: `npx tsc --noEmit`.
- No real models, no writes to the main database, no service restarts, no commits, do not touch other worktrees.

# Final reply (in Chinese)

The normalisation rule, files changed, test results, and whether the imported package needs re-importing.
