Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-brief` (branch `docs/skill-brief-plan`, from main). This step is planning only; do not change production code. Reply in Chinese.

Read the skeleton `tasks/platform-capability/skill-brief/skill-brief-plan.md` (written by Claude after a discussion with the user on 2026-10-04). Also read:
- AGENTS.md "Decision and Execution Standard";
- `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`;
- decision N-6 in `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md`;
- the unified capability catalog plan;
- the creation assistant code (`general_authoring_*`, prompt `general_capability_authoring_v1.md`, the recent #625/#626/#627 changes);
- the 100-item acceptance set `tasks/platform-capability/acceptance/`.

Verify the skeleton against the code (file:line) and answer the 6 items under "交给 Codex 核实与补全". Write `tasks/platform-capability/skill-brief/skill-brief-plan.v1.md`:
- the skeleton completed;
- the change list (file:line);
- slices in implementation order (the prototype first, as a static UI with no backend);
- the test plan, risks, and conflicts with the code.

Keep the user's decisions:
- professional content is free text written by the user;
- the model does not guide or ask about professional content;
- only a few platform choices are point-and-click;
- the user is told clearly that brief text gives poor results, and good-vs-rough examples show what "detailed" means;
- no rigid fixed-field form.

No production code, no `.env`, no models, no commit.
