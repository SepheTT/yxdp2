# UI QA First-Pass Remediation Notes

Date: 2026-06-28
Branch: `main`

## Fixed

- QA-01 `/login`: verified the login page renders as an independent full-width split layout, not inside the app sidebar.
- QA-02 `/skills/[skillId]`: added a primary "运行能力" action for ordinary users who land on the lightweight detail page.
- QA-03 `/skills/[skillId]/run`: `run-config-v2` now returns the authoritative `can_run` readiness fields used by the run overview.
- QA-04 `/skill-runs` narrow viewport: task rows switch to mobile cards with title, status, result, time, and primary actions visible.

## Verification

- `PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend python3 -m unittest backend.tests.unit.test_skill_run_service -v`
- `cd frontend && npx tsx src/components/skill-editor/skillOverview.test.ts`
- `cd frontend && npx tsc --noEmit --pretty false`
- `scripts/run_agent_platform_regression_tests.sh` — 127 passed

Screenshots were refreshed under `remediation-screenshots/`:

- `login-desktop.png`
- `skill-detail-desktop.png`
- `skill-run-desktop.png`
- `skill-runs-mobile.png`
