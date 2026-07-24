# Chat conversation-first validation manifest

## Source

- Date: `2026-07-24`
- Branch: `codex/chat-ui-conversation-first`
- Baseline Git SHA: `ba589714dd76e25cd08cfcec18cd4e721e0d2b20`
- Final implementation SHA: resolve with `git rev-parse HEAD` after the three planned commits are assembled; the final commit contains this manifest, so its own SHA is not embedded recursively.
- Scope: frontend Chat presentation only; no backend protocol, database, Agent/Skill governance, Artifact protocol, global design-system, or preference-system changes.

## Deterministic fixture matrix

| Scenario | Role / access profile | Route | Viewport | Result |
| --- | --- | --- | --- | --- |
| Plain legacy Default Agent reply | Member / standard | `/chat/e2e-chat-plain` | `1440x900` | One text primary; no result wrapper; no diagnostics |
| Capability selection, 20 candidates | Member / standard | `/chat/e2e-chat-selection` | `1280x800` | One prompt; 1/6/10/20 each submit the exact `requested_skill_id` once |
| Running and cancelled with result | Member / standard | `/chat/e2e-chat-running-result` | `1280x800` | Results remain visible through a real streamed running → success transition; cancelled history also remains visible |
| Multiple artifacts | Member / standard | `/chat/e2e-chat-multi-artifact` | `1440x900` | Distinct files remain reachable; download succeeds |
| Grounded answer + hidden download | Admin / standard | `/chat/e2e-chat-grounded` | `1440x900` | Evidence and the deduplicated generated-file download remain in one primary surface; download succeeds |
| Partial result | Member / standard | `/chat/e2e-chat-partial` | `1280x800` | Result leads; exactly one diagnostics trigger |
| Terminal empty failure | Member / standard | `/chat/e2e-chat-failure` | `1280x800` | One honest failure surface; no unsafe retry |
| Role reachability | Admin / standard | `/chat/e2e-chat-plain` | `1280x800` | Passed |
| Role reachability | Member / standard | `/chat/e2e-chat-plain` | `1280x800` | Passed |
| Role reachability | Viewer / standard | `/chat/e2e-chat-plain` | `1280x800` | Passed with current permissions |
| Global navigation state | Member / standard | `/chat/e2e-chat-plain` | `1280x800` | `sidebar_state=true` preserved |
| Global navigation state | Member / standard | `/chat/e2e-chat-plain` | `1280x800` | `sidebar_state=false` preserved |
| Mobile shell | Member / `chat_first` | `/chat/e2e-chat-plain` | `390x844` | Session Sheet opens, navigates, and closes |

Every fixture scenario asserted no horizontal overflow, no more than one assistant primary surface per turn, no more than one diagnostics trigger per turn, and zero console errors, page errors, failed requests, or unexpected API requests. The machine-readable result is `console.json`.

## Real local data smoke

The local user was `default`, role `admin`, access profile `standard`.

| Data shape | Route | Viewport | Assertion | Evidence |
| --- | --- | --- | --- | --- |
| Plain historical answer | `/chat/ad73a5e7-6766-4ef7-a6a1-8937641065ad` | `1440x900` | Legacy generic artifact metadata no longer creates result/diagnostics chrome | `real-plain-standard-admin-1440x900.png` |
| File result | `/chat/8f2d3aba-1b02-487f-9e6c-51e62313f288` | `1440x900` | Each filename appears once with an accessible download action | `real-artifact-standard-admin-1440x900.png` |
| Grounded answer | `/chat/7219e71f-e20a-4879-a4b6-e6efe9af19a7` | `1440x900` | Reviewed/document evidence remains visible and distinct | browser DOM smoke |
| Partial / selection history | `/chat/b1f81d07-75dc-4b88-be2a-82abb7ff595d` | `1440x900` | Warnings and activity are compact and expandable instead of separate competing cards | `real-selection-standard-admin-1440x900.png` |

All four real routes were re-confirmed against the live local API. Browser metrics reported `scrollWidth === clientWidth` and no console warning/error entries for the inspected routes.

## Commands

```bash
cd frontend
npx tsx src/lib/assistantTurnView.test.ts
npx tsx src/components/chat/AssistantTurnCard.test.tsx
npx tsx src/components/chat/ChatView.capabilitySelection.test.ts
npx tsx src/components/chat/ChatView.copyAction.test.ts
npx tsx src/components/chat/DocumentGroundedAnswer.test.tsx
npx tsx src/components/chat/chat-session-list.test.ts
npx tsx src/components/chat/ChatView.turnPresentation.test.tsx
npx tsx src/lib/assistantTurnArtifactAutoOpen.test.ts
npx tsx src/components/chat/ChatInputArea.test.tsx
npx tsx src/components/chat/ChatSessionSidebarNav.test.tsx
npm run test:artifacts
npm run test:document-grounded-chat
npx tsc --noEmit
npm run build
npx playwright test tests/e2e/chat-conversation-first.spec.ts --workers=1
```

Result: all focused tests and aggregate gates passed; production build passed; Playwright passed `13/13`.
