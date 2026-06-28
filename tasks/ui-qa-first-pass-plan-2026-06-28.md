# UI/UX QA First-Pass Plan

Date: 2026-06-28

## 1. Goal

Run a first-pass, evidence-based UI/UX QA of the current product after the recent capability-language and IA cleanup.

This pass answers one question:

> Can an ordinary user understand what to do next, complete the main workflows, recover from common states, and avoid being exposed to unnecessary implementation details?

The output is a prioritized issue list with current screenshots and reproduction notes. It is not a redesign implementation batch.

## 2. Non-Goals

- Do not start broad visual redesign during the QA pass.
- Do not change backend behavior, permissions, network gates, medical evidence gates, sandbox behavior, task/orchestration tools, or runtime contracts.
- Do not use old screenshots as evidence. Old screenshots may guide where to look, but every finding must be backed by screenshots or observations captured in this QA run.
- Do not audit every admin-only low-frequency maintenance page with equal weight. Core user flows come first.
- Do not claim full accessibility compliance from screenshots alone. Only report visible accessibility risks and note what still needs keyboard/screen-reader testing.

## 3. Evidence Destination

Default destination: local folder in the repo:

```text
tasks/ui-qa-first-pass-results-2026-06-28/
```

Expected files:

- `screenshots/01-*.png`, `screenshots/02-*.png`, etc.
- `findings.md`
- optional `route-inventory.md` if the live route list differs from this plan

If the user explicitly wants Figma instead, use Figma as the presentation destination while still keeping the local screenshot folder as the evidence copy.

## 4. Capture Tool

Preferred capture order:

1. Codex in-app Browser, if it can access the local app and auth state is sufficient.
2. User Chrome, if existing login/session state is required.
3. Playwright only after explicit user approval if Browser/Chrome cannot capture valid states.

Before accepting any screenshot:

- wait until the screen is visually stable;
- reject loading-only, blank, cropped, wrong-window, or blocked screenshots;
- inspect the saved image before using it as evidence.

## 5. Setup Checks

Before QA:

1. Confirm branch and worktree state.
2. Confirm local stack status with:

```bash
scripts/dev/status-local-stack.sh
```

3. If services are not running and QA needs live UI, start with:

```bash
scripts/dev/start-local-stack.sh
```

4. Record the base URL used, normally:

```text
http://127.0.0.1:3000
```

5. Record current user role visible in the UI, or state that role-specific verification is limited.

## 6. Product Principles For This QA

Use these as the review lens:

- User-facing language should say "能力" rather than "Skill", except for real filenames such as `SKILL.md` or deliberate diagnostic fields.
- The first screen of a workflow should answer: what is this for, what should I do next, and what will I get?
- Primary actions must be obvious; secondary actions should not compete with them.
- Avoid large cards or metrics that push the real task below the fold.
- Do not show run IDs, sandbox/session IDs, raw enum keys, host paths, payload JSON, trace sequence numbers, or internal tool names by default.
- Technical details may exist behind "高级诊断" or equivalent disclosure when they are useful for debugging.
- Disabled or blocked actions must explain why and what the user can do next.
- Empty, loading, and error states must be recoverable.
- Mobile/narrow layouts must not overflow, overlap, or truncate critical action text.

## 7. Priority Flows

### Flow 0: Login And Landing Assumption

Role: logged-out or session-expired user, if reachable during QA.

Steps:

1. Open `/login` or trigger a logged-out redirect if available.
2. Inspect whether the login screen is clear and recoverable.
3. If QA starts from an already logged-in browser session, explicitly record that login was not audited in this pass.

Questions:

- Does the logged-out user understand how to enter the product?
- If auth cannot be tested in the current browser session, is that limitation recorded rather than silently skipped?

### Flow A: First Landing To Chat

Role: ordinary logged-in user.

Steps:

1. Home page.
2. Choose primary CTA.
3. Land in Chat.
4. Inspect empty state, suggestions, sidebar, and first-message affordance.
5. Send one safe, non-medical request, such as:

```text
帮我列一个调研提纲
```

6. Observe one complete chat turn: assistant reply, activity/tool cards, any generated result affordance, and whether the conversation leaks `run_id`, `tool_runtime`, `session_id`, sandbox/session identifiers, raw tool names, or host paths.

Questions:

- Is the primary next step clear within the first viewport?
- Does the page avoid unnecessary dashboards or large summary cards?
- Does Chat explain itself without mentioning Default Agent, tool runtime, prompts, or hidden technical routing?
- In a real chat turn, do progress cards and results use ordinary language such as "查找能力", "使用能力", or "AI 助手" rather than internal runtime terms?
- If a file/result is generated, is preview/download visible from the conversation?

### Flow B: Find And Understand A Capability

Role: ordinary logged-in user.

Steps:

1. My Capabilities.
2. Capability Market.
3. Capability detail page. Current `/skills/[skillId]` may be a lightweight/stub page; audit whether that stub is honest and gives a clear next step, not whether it is a rich detail surface.
4. If available, open, install, edit, or start the capability.

Questions:

- Can the user tell what each capability is for from the card?
- Are input/output expectations visible before starting?
- Are owner/admin-only actions hidden or explained?
- Is "能力" terminology consistent across navigation, breadcrumbs, search, cards, and CTAs?

### Flow C: Run A Capability

Role: ordinary logged-in user.

Steps:

1. Open a capability run page.
2. Inspect required inputs, optional uploads, and expected result.
3. Record which shell the entry uses when applicable, such as run page, chat shell, case/review shell, or workspace/editor shell. Do not force all capabilities into one route model.
4. Start a run if safe test data is available; otherwise document the blocked state.
5. Inspect progress, completion, and result affordances.

Questions:

- Does the run page say "what to prepare" and "what you will get" in ordinary language?
- Are required uploads/forms obvious before clicking run?
- Does success avoid implying medical evidence is automatically valid?
- Are generated files previewable/downloadable where expected?

### Flow D: Runs Board And Run Detail

Role: ordinary logged-in user, plus admin if available.

Steps:

1. Skill runs board.
2. Filter/search.
3. Open a run detail page.
4. Inspect rerun/cancel/export/detail affordances where available.

Questions:

- Can users understand status without run IDs or operator columns?
- Are failed/cancelled states clear and actionable?
- Are advanced diagnostic fields hidden by default but still available for troubleshooting?

### Flow E: Skill Studio

Role: author/admin.

Steps:

1. Skill Studio landing.
2. Create/import/manage entry points.
3. Existing skill editing path if safely available.

Questions:

- Are the three main entry points clear?
- Is governance/admin content visually secondary?
- Does the page avoid "workflow/code/flow" jargon unless it is clearly diagnostic or author-facing?

### Flow F: System Settings

Role: admin.

Steps:

1. Settings overview.
2. Model settings.
3. Internet search settings.
4. Document parsing settings.
5. Advanced routing.
6. KB approval settings.

Questions:

- Can an admin understand readiness without reading env var names or internal adapter terms?
- Is Tavily/search configuration understandable, including "configured but disabled" and "system switch off" states?
- Are dangerous concepts such as network access framed as controlled capability settings, not global unlimited internet?
- Are test connection actions and failure messages recoverable?

## 8. Secondary Pages

Check only for obvious breakage, terminology mismatch, or severe layout issues unless a primary flow points there:

- Admin skills list.
- Admin market.
- KB submissions.
- Library.
- Users.
- Audits.
- Releases.
- External APIs / tenants.
- Departments.
- Scheduled tasks.
- Writing and search pages.
- Maintenance/status pages.

## 9. Viewports

Capture desktop for every primary flow:

- 1440 x 900 or current desktop browser viewport.

Capture narrow/mobile for representative high-risk pages:

- Home.
- Chat.
- My Capabilities.
- Capability run page.
- Skill runs board (`/skill-runs`), because table layouts are the highest overflow risk.
- One skill run detail page (`/skill-runs/[runId]`) if a run is available.
- System Settings.

Suggested narrow viewport: about 390 x 844.

## 10. Finding Severity

### P0

Blocks safe use or exposes a serious boundary problem.

Examples:

- user cannot log in or core pages cannot load;
- ordinary user can reach an admin-only destructive action;
- medical/evidence/network/sandbox state is misleading in a way that could cause unsafe use;
- page displays secrets, host paths, private data, or raw payloads by default.

### P1

Blocks or seriously confuses a main workflow.

Examples:

- primary CTA leads to a dead end;
- core run path cannot be completed or has no recovery;
- required input is unclear before execution;
- wrong role sees a fake entry point;
- generated artifact exists but has no visible download/preview affordance;
- page is unusable on narrow viewport.

### P2

Does not block the task but hurts comprehension, trust, or polish.

Examples:

- inconsistent wording;
- overly large cards pushing real work below the fold;
- low-priority diagnostic content too prominent;
- mild alignment, spacing, truncation, or copy issues.

## 11. Finding Format

Every finding must include:

```text
ID:
Severity:
Page/flow:
Screenshot:
Steps to reproduce:
What the user sees:
Why it matters:
Recommended action:
Suggested batch:
```

Suggested batch choices:

- `quick-copy`: text-only or label-only cleanup.
- `quick-layout`: small CSS/layout/spacing fix.
- `flow-fix`: navigation, state, permission, or CTA behavior fix.
- `needs-design`: larger information architecture or interaction decision.
- `defer`: acceptable for now.

## 12. Acceptance Criteria For The QA Pass

QA is complete when:

- all primary flows A-F have current screenshots or explicit blockers;
- every accepted screenshot is saved in the local results folder;
- every P0/P1 finding has a reproduction path and screenshot reference;
- limits are explicit, including roles not tested, pages not reachable, or states that required unavailable data;
- the final `findings.md` ends with a submit/no-submit style recommendation:
  - "safe to keep shipping, only P2";
  - "fix P1 before broader use";
  - or "stop and fix P0".

## 13. Review Questions For Claude

Ask the reviewer to check:

1. Does the plan cover the right primary user flows for this product?
2. Does it over-audit low-value admin pages or miss a critical ordinary-user path?
3. Are P0/P1/P2 definitions strict enough and not preference-driven?
4. Does the plan avoid turning QA into a broad redesign?
5. Does it protect existing boundaries: medical evidence, network access, sandbox, Default Agent, task/orchestration tools, and role permissions?
6. Is screenshot evidence handled correctly, with no reliance on old screenshots?
7. Are mobile/narrow viewport checks sufficient?
8. Should any route be moved from secondary to primary before execution?

## 14. Out Of Scope For This QA Pass

- Implementing fixes found by the audit.
- Redesigning the entire visual system.
- Changing API response shapes.
- Adding new telemetry or analytics.
- Adding new role permissions.
- Running real patient data.
- Performing full accessibility certification.
