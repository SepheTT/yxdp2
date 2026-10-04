Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-l7ledger` (branch `fix/l7-ledger-coverage`, from main 345b65b54). Production and skill-package changes are authorised for the three items below; the user confirmed all three on 2026-10-04. First verify every claim against the code and data paths, and report anything wrong.

Context: the material-block runtime (`backend/app/services/material_blocks/`), the report gate (`patient_record_result_contract.py`) and the skill package `tasks/patient-record-platform/skills/inpatient-medication-review/` (now 0.3.3). Ledger rule (user decision, unchanged): every medication entry in the host medication list gets one ledger row.

## Item 1 — a "不适用" ledger state for drugs that are not therapy targets

Evidence: 6 L7 runs had about 40 `not_checked` rows. About 9 were solvents / carrier fluids / basic infusions / contrast agents / topical disinfectants that the model chose to skip ("溶媒载体，未单独完成适用检查", "造影用溶媒，非重点"). Counting them as "not checked" makes reports look incomplete when nothing was missed.

Build:
- A new ledger verdict `not_applicable`. It is allowed only with one of a small fixed set of category codes:
  - `solvent_or_carrier`;
  - `basic_infusion`;
  - `contrast_agent`;
  - `topical_disinfectant`;
  - (add others only if the code already has a classification for them).
- It requires a short reason. It is rendered as its own group ("不适用（溶媒/造影剂等）"). It does not count as not_checked, and it does not count as checked-ok.
- If the host medication projection already classifies entries (look for `classification` in the medication list / `MED_FIELDS` / `catalog_from_text`), use that.
  - Where the host already knows an entry is a solvent or carrier, the host may pre-fill the verdict instead of the model.
  - Where the host does not know, the model may choose it, and the gate checks only the category code and reason shape.
- Update the model-facing shape, the report rendering, the batch summary counts (`batch_check_service.project_item` / export) and the authoring catalogue text, so they all agree.
- `analysis_completion` must not become `complete` merely because rows were moved to not_applicable when real drugs remain not_checked.

## Item 2 — every ledger entry must reach the model

Evidence: in sample 1, the trace shows expected 20 medication entries and delivered 16 in both runs. The 4 undelivered entries ended up as "未检查：材料未交付". This is a real miss caused by the system, not by the model.

Build:
- Find where those 4 entries are dropped: `select_materials`, the round input budget, the KB reserve, or the medication block's own limits. Report the actual cause with file:line.
- Make sure every ledger entry is delivered at least in a compact form (name / dose / unit / frequency / route / times / entry_id) before any long original text or lab results are trimmed. If that is impossible within the 30k per-call budget, say so with numbers.
- Do not raise the per-call or cumulative budgets.

## Item 3 — discharge medication without dose/frequency is a documentation issue

Evidence (checked against the original record text, 2026-10-04):
- Sample 4: all 4 discharge medications appear only as drug names in the discharge paragraphs, with no dose and no frequency anywhere.
- Sample 5: the 2 discharge entries also lack them in the discharge part.

Both national documentation rules require the discharge orders to carry 用法用量. Today the model marks these rows not_checked ("出院带药缺剂量频次").

Build (skill package, not platform code, unless the template requires it):
- Add a rule to the skill (SKILL.md and whatever the package uses to build the prompt). When an entry is a discharge medication (`order_type == 出院带药`, or the platform's equivalent) and dose or frequency is missing in the delivered fields, report one issue for it:
  - 问题点: 出院带药用法用量记录缺失;
  - 触发条件: cite the fact;
  - 推理链路: the record has only the drug name, so the patient's home dosing cannot be checked;
  - 建议动作: 请医生补全出院医嘱的剂量、频次、途径.
  - No guideline basis is required; evidence is the record fact.
- Mark the ledger row as an issue, not not_checked.
- Bump the package version to 0.3.4 and update its manifest/hash the way the package tooling expects. Write the exact rule text into the report so I can show it to the user.

## Tests

- Unit tests for the not_applicable verdict (allowed codes, rendering, counts, completion) and for compact delivery of all entries under budget pressure. Replay the sample-1 frozen materials if a replay fixture exists (`tests/support/material_blocks_replay.py`).
- Run from `backend/` with `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_l7ledger_test`:
  - `-p 'test_patient_record*.py'`;
  - `-p 'test_batch_check*.py'`;
  - then the FULL suite `-p 'test_*.py'`, comparing failures against origin/main. Missing local fixtures (FileNotFoundError on evidence/*.json) are pre-existing.

Do not touch the JSON parsing / response_format path in `runtime.py`; another worktree is changing it. No `.env`, no real model calls, no commit. Write the report to `tasks/patient-record-platform/prompts/l7-ledger-coverage.report.md`; final reply in Chinese, short.
