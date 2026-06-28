# UI/UX QA First-Pass Findings

Date: 2026-06-28
Base URL: http://127.0.0.1:3000
Branch: `main`
Role observed: logged-in `default` user with admin navigation visible.

## Summary

Decision: fix P1 before broader use.

No P0 was found. The core desktop product is navigable, and the real Chat turn completed successfully without `run_id`, `tool_runtime`, `session_id`, sandbox/session IDs, host paths, or raw tool names leaking into the assistant answer.

The pass found four P1 issues:

1. Login page desktop layout collapses into a narrow vertical strip.
2. Capability detail stub does not give ordinary users a clear run/start path.
3. Capability run page says the run condition is unknown even when the backend says the capability can run.
4. Mobile task board remains table-shaped and hides critical columns/actions.

Important P2 themes:

- Several surfaces still use "技能" or "Skill" in user-facing controls.
- Some pages initially show long spinner/skeleton states before settling.
- Admin settings mobile tabs overflow horizontally.
- Run details can expose sandbox-style `/output/...` paths inside generated report text.

## Evidence Limits

- This QA used the in-app Browser and local screenshots saved under `tasks/ui-qa-first-pass-results-2026-06-28/screenshots/`.
- Screenshots are from this run only.
- The local dev server had cold route compilation delays; the first navigation to some pages took long enough to show spinner/skeleton states.
- I did not run a real patient-data workflow or upload real patient files.
- I did not perform full keyboard or screen-reader accessibility testing.
- Some role checks are limited because the current session appears to have admin navigation.

## Flow Coverage

- Flow 0 Login: captured `/login`.
- Flow A Chat: captured home, new chat, one real safe message turn, final answer.
- Flow B Find capability: captured My Capabilities, Capability Market, and a capability detail stub.
- Flow C Run capability: captured a capability run page using `PPI-Single Agentic点评`.
- Flow D Runs: captured task board and run detail on desktop and narrow viewport.
- Flow E Skill Studio: captured the main Studio landing page.
- Flow F Settings: captured system settings on desktop and narrow viewport.

## Findings

### QA-01

Severity: P1
Page/flow: Flow 0, `/login`
Screenshot: `screenshots/00-login-desktop.png`
Steps to reproduce:

1. Open `http://127.0.0.1:3000/login` at desktop width.
2. Wait for the page to finish rendering.

What the user sees:

The login content is squeezed into a very narrow column on the far left. The Chinese title and helper text render vertically, while most of the screen is empty.

Why it matters:

This is the first screen for logged-out users. It looks broken, reduces trust, and makes the login form hard to understand before users ever reach the product.

Recommended action:

Fix the login layout container width/responsive rules so desktop shows a normal centered or split login panel. Keep the current login logic; this is layout only.

Suggested batch: `quick-layout`

### QA-02

Severity: P1
Page/flow: Flow B, capability detail page `/skills/4b23fb2b-8dc2-4c36-9d09-ac145c723a72`
Screenshot: `screenshots/09-skill-detail-desktop.png`
Steps to reproduce:

1. Open a runnable capability detail URL directly.
2. Inspect the available next actions.

What the user sees:

The page says "这个能力暂时不可在这里查看". The visible actions are "进入编辑器" and "返回能力列表". There is no direct "运行" or "打开能力" path, even though the sampled capability is `can_run=True` from the API.

Why it matters:

The plan allowed this page to be lightweight, but it still needs a clear ordinary-user next step. A user who lands here from a link or search sees a dead-end-like page and an editor CTA that may be role-inappropriate.

Recommended action:

For runnable capabilities, add a primary "运行能力" or "打开能力" CTA. Keep "进入编辑器" secondary and role-gated or clearly author/admin-oriented.

Suggested batch: `flow-fix`

### QA-03

Severity: P1
Page/flow: Flow C, capability run page `/skills/4b23fb2b-8dc2-4c36-9d09-ac145c723a72/run`
Screenshots: `screenshots/10-skill-run-desktop.png`, `screenshots/18b-skill-run-mobile-after-wait.png`
Steps to reproduce:

1. Open the sampled capability run page.
2. Read the readiness/status copy in the top run card.

What the user sees:

The capability is displayed with an amber "运行条件待确认" state and the text "系统还没有返回明确的可运行状态." The API sample for this capability showed `can_run=True`.

Why it matters:

This conflicts with the page's actual ability to prepare a run. It makes a ready capability look uncertain and undermines the user's confidence before they submit inputs.

Recommended action:

Make the run page use the same readiness source/meaning as capability lists. If `can_run=True`, show a confident ready state. Reserve "待确认" for genuinely unknown states.

Suggested batch: `flow-fix`

### QA-04

Severity: P1
Page/flow: Flow D, narrow task board `/skill-runs`
Screenshot: `screenshots/19-skill-runs-mobile.png`
Steps to reproduce:

1. Set viewport to about `390 x 844`.
2. Open `/skill-runs`.
3. Inspect the task list below filters.

What the user sees:

The task list remains a wide table. The first row is cut off after the identifier column, and status/result/actions are off-screen. The user cannot comfortably scan or act on runs from the narrow layout.

Why it matters:

The task board is one of the core "return to results" surfaces. On narrow screens it should become cards or a stacked list, not a clipped table.

Recommended action:

Use responsive cards on narrow viewports, with title, status, created time, and primary action visible without horizontal scrolling. Keep the desktop table.

Suggested batch: `flow-fix`

### QA-05

Severity: P2
Page/flow: Flow A, Chat
Screenshots: `screenshots/06-chat-turn-final-desktop.png`, `screenshots/16b-chat-mobile-after-wait.png`
Steps to reproduce:

1. Open or create a chat session.
2. Send `帮我列一个调研提纲`.
3. Inspect the completed turn and composer controls.

What the user sees:

The turn completes successfully and uses understandable "已完成 / 请求已处理完成" wording. However, the UI still shows "设置默认技能" in the header and "技能" as a composer control.

Why it matters:

The product has largely shifted user-facing language to "能力". These remaining "技能" labels create inconsistency in the AI-first path.

Recommended action:

Change Chat user-facing controls to "默认能力" / "能力" or a clearer ordinary-language equivalent. Preserve internal code identifiers.

Suggested batch: `quick-copy`

### QA-06

Severity: P2
Page/flow: Flow A and mobile routes
Screenshots: `screenshots/02-chat-empty-desktop.png`, `screenshots/16-chat-mobile.png`, `screenshots/18-skill-run-mobile.png`, `screenshots/20-skill-run-detail-mobile.png`
Steps to reproduce:

1. Navigate to `/chat`, a capability run page, or a run detail page.
2. Capture within the first few seconds on a cold route or narrow viewport.

What the user sees:

Several pages initially show only a centered spinner with no explanatory text. After waiting longer, the tested pages eventually rendered.

Why it matters:

This is not a permanent failure in the captured run, but a blank spinner feels stuck. On slower local or production networks, users may not know whether the page is working.

Recommended action:

Use page-specific loading copy, such as "正在打开最近会话" or "正在加载运行详情", and add a recovery path for unusually long loads.

Suggested batch: `quick-copy`

### QA-07

Severity: P2
Page/flow: Flow F, System Settings mobile
Screenshot: `screenshots/21-admin-settings-mobile.png`
Steps to reproduce:

1. Set viewport to about `390 x 844`.
2. Open `/admin-settings`.
3. Inspect the settings tab row.

What the user sees:

The tab row is horizontally scrollable, but the next tab label is partially visible as only "高", which looks like a clipped or broken label.

Why it matters:

Settings is an admin trust surface. Partial labels make the tab row feel unfinished even though the content itself is understandable.

Recommended action:

Use a segmented control that wraps, a compact select on mobile, or ensure partially visible labels are not cut mid-character.

Suggested batch: `quick-layout`

### QA-08

Severity: P2
Page/flow: Flow D, run detail
Screenshot: `screenshots/20b-skill-run-detail-mobile-after-wait.png`
Steps to reproduce:

1. Open a completed run detail.
2. Inspect the default output result.

What the user sees:

The run detail output includes generated report text that mentions sandbox-style paths such as `/output/result.json` and `/output/research_report.md`.

Why it matters:

The UI's own produced-file list is clean, but the default visible report body still exposes implementation paths. Ordinary users only need filenames or download actions.

Recommended action:

When rendering generated reports in the product UI, consider sanitizing known `/output/...` paths to filenames or moving raw report text behind an "原始输出" disclosure.

Suggested batch: `quick-copy`

### QA-09

Severity: P2
Page/flow: Admin/sidebar terminology
Screenshots: `screenshots/09-skill-detail-desktop.png`, `screenshots/14b-admin-settings-loaded-desktop.png`
Steps to reproduce:

1. Expand or inspect admin navigation.
2. Look for user-facing terminology in the sidebar.

What the user sees:

Some admin navigation still says "技能管理" and "Skill 资产". Other main surfaces now say "能力".

Why it matters:

Admin users are still users. Mixed terminology makes the product feel mid-migration and makes it harder to explain the concept consistently.

Recommended action:

Rename user-facing admin navigation to "能力管理" and "能力资产" unless the exact string is intentionally diagnostic.

Suggested batch: `quick-copy`

### QA-10

Severity: P2
Page/flow: Flow C, capability run page diagnostics
Screenshot: `screenshots/10-skill-run-desktop.png`
Steps to reproduce:

1. Open the sampled capability run page.
2. Open browser console or inspect dev logs during route visits.

What the user sees:

No visible user breakage, but dev logs captured repeated React warnings about duplicate keys in `DebugInfoPanel` with key `能力类型`.

Why it matters:

Duplicate keys can produce unstable debug panel rendering. It is not visible in the default UI, but it can make advanced diagnostics unreliable.

Recommended action:

Make debug item keys unique, especially when translated labels collide.

Suggested batch: `quick-layout`

## Positive Findings

- Home desktop and mobile have clear primary actions: "直接说需求", "浏览能力", "查看任务".
- The real Chat turn completed successfully and did not leak internal run/session/sandbox identifiers in the assistant response.
- My Capabilities and Capability Market cards are much easier to scan than before, with visible input/output expectations.
- System Settings desktop is understandable: model routing, internet search, document parsing, and KB approval have clear status cards.
- Skill Studio now presents creation, import, and manage paths clearly, with governance content visually secondary.

## Rejected Or Replaced Screenshots

These were retained as evidence of transient states but are not the final loaded page evidence:

- `screenshots/02-chat-empty-desktop.png`: `/chat` redirect/loading spinner before session resolution.
- `screenshots/11-skill-runs-board-desktop.png`: task board skeleton captured too early.
- `screenshots/11b-skill-runs-board-loaded-desktop.png`: same-tab navigation produced a blank page; new tab recapture succeeded.
- `screenshots/14-admin-settings-desktop.png`: settings skeleton captured too early.
- `screenshots/16-chat-mobile.png`, `screenshots/18-skill-run-mobile.png`, `screenshots/20-skill-run-detail-mobile.png`: early mobile spinners; long-wait recaptures succeeded.

## Recommended Next Batch

Start with a small remediation batch:

1. Fix login desktop layout.
2. Add ordinary-user run/start CTA to capability detail stub.
3. Align run-page readiness with `can_run`.
4. Convert mobile task board rows into responsive cards.

Then do a copy/layout follow-up:

1. Replace remaining user-facing "技能" labels in Chat and admin navigation.
2. Improve loading copy for Chat/run/run-detail.
3. Fix admin settings mobile tab overflow.
4. Sanitize `/output/...` paths in default rendered result text where feasible.

Final recommendation: fix P1 before broader use.

