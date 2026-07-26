# Login Branding Design QA

## Comparison target

- Source visual truth: `/Users/ryan/.codex/generated_images/019f8293-a9bf-7122-97cb-41022a68c033/exec-461bc897-a3bb-451f-bfc3-0cf9480b5d4c.png`
- Implementation route: `http://127.0.0.1:3000/login`
- Implementation screenshot: `/Users/ryan/.codex/visualizations/2026/07/21/019f8293-a9bf-7122-97cb-41022a68c033/implemented-login-final-desktop.png`
- Desktop viewport: `1440 x 1024`
- State: unauthenticated login, public branding loaded, current Qilu deployment using a custom institution logo and the default product mark
- Full-view comparison: `/Users/ryan/.codex/visualizations/2026/07/21/019f8293-a9bf-7122-97cb-41022a68c033/login-design-comparison-final.png`
- Focused brand-region comparison: `/Users/ryan/.codex/visualizations/2026/07/21/019f8293-a9bf-7122-97cb-41022a68c033/login-brand-region-comparison.png`
- Focused form-region comparison: `/Users/ryan/.codex/visualizations/2026/07/21/019f8293-a9bf-7122-97cb-41022a68c033/login-form-region-comparison.png`
- Mobile evidence: `/Users/ryan/.codex/visualizations/2026/07/21/019f8293-a9bf-7122-97cb-41022a68c033/implemented-login-mobile-final.png` at `390 x 844`
- Admin configuration evidence: `/Users/ryan/.codex/visualizations/2026/07/21/019f8293-a9bf-7122-97cb-41022a68c033/branding-admin-page-viewport.png`

## Findings

- No actionable P0, P1, or P2 differences remain.
- Fonts and typography: the Chinese editorial headline, product hierarchy, form labels, and button type preserve the source hierarchy and readable optical weight. The implementation uses the project's installed font stack plus a system serif fallback for the editorial headline; minor glyph-shape differences from the generated mock are acceptable P3 variation.
- Spacing and layout rhythm: the desktop split, left brand grid, form width, field heights, button placement, support line, and footer divider align with the source at the same viewport. The mobile layout collapses to a single focused login surface without horizontal overflow.
- Colors and visual tokens: ice-white, pale mist-blue, deep ink-blue, cobalt, and restrained institutional green match the selected direction and the existing product tokens. Contrast remains sufficient for labels, inputs, button copy, and supporting text.
- Image quality and asset fidelity: the real uploaded Qilu institution lockup is used and remains sharp. It contains the deployment's additional institutional wording, so it intentionally differs from the simplified generated mock. No placeholder, CSS-drawn logo, or handcrafted SVG replaces a source asset.
- Copy and content: all approved login copy is present and supplied by public branding configuration. Empty optional copy collapses instead of reserving blank space.
- Icons and controls: standard library icons are aligned consistently. Username, password visibility, loading, error, and submit controls are implemented as semantic interactive elements.
- Accessibility and behavior: labels are associated with fields, the password toggle has a dynamic accessible name, errors use `role=alert`, focus styles remain visible, and the mobile surface keeps primary actions within the viewport.

## Comparison history

### Pass 1

- P2: the left support line was anchored too close to the viewport bottom, while the form gaps were too compressed.
- P2: autofocus introduced a blue focus state absent from the selected source.
- P2: the existing white-backed institution asset looked like a separate card on the pale brand surface.
- Fixes: moved the support line into the editorial rhythm, expanded form spacing, removed initial autofocus, blended the real logo's white background into the surface, and reduced button shadow.
- Post-fix evidence: `implemented-login-v2.png` and `login-design-comparison-v2.png`.

### Pass 2

- P2: the centered form group still sat above the source alignment after its internal spacing increased.
- P2: the mobile institution image overrode its container max width and caused horizontal overflow.
- Fixes: shifted the desktop form group down, restored the institution asset's responsive max width, and rechecked the password toggle and all visible mobile content at `390 x 844`.
- Post-fix evidence: `implemented-login-final-desktop.png`, `implemented-login-mobile-final.png`, and `login-design-comparison-final.png`.

### Final pass

- Full and focused comparisons show matching hierarchy, proportions, form geometry, and editorial rhythm.
- Browser console warnings/errors checked on the final login route: `0`.
- Primary interactions tested: password visibility toggle changes the input to text; admin institution-image mode switches between custom, system default, and hidden without saving or mutating current deployment data.

## Follow-up polish

- P3: a transparent PNG version of the Qilu lockup would provide slightly cleaner antialiasing than the existing white-backed upload, but the current rendering is visually integrated and does not block handoff.

## Claude review closure

- The desktop institution wrapper is now rendered only when the institution identity has visible content. Hidden/empty and custom-without-image states return no identity DOM and reserve no 72px block.
- Uploading one image slot now reconciles only that slot's server-persisted mode. An unsaved mode edit in the other slot is preserved; the product-upload and institution-upload directions are covered by a pure state regression test.
- The branding context exposes an initial-load state. Browser navigation and reload both showed only a neutral loading surface on the first DOM snapshot, followed by the configured Qilu identity after the public branding request completed; `MedAI OS` was never rendered as the loading frame.
- The final mobile DOM measured `390px` viewport, document, and main widths with no horizontal overflow. Browser console warnings/errors remained `0`.
- Added direct regressions for institution/product image modes, hidden/custom-missing collapse, legacy `login_logo_url` normalization, relative asset URL resolution, invalid mode fallback, product-logo write rollback, and missing stored product files.
- Closure verification: 15 backend unit tests passed; all three focused frontend test files passed; `tsc --noEmit`, `npm run build`, and `git diff --check` passed.

final result: passed

---

# Management center section spacing design QA

## Comparison target

- Source visual truth: `/var/folders/60/1kx6j9_90fs6yp24pzy0rm200000gn/T/codex-clipboard-f9801f60-c6d0-491c-9d6f-39cace745777.png`
- Browser-rendered implementation: `/Users/ryan/.codex/visualizations/2026/07/26/management-center-section-spacing-desktop.png`
- Same-input comparison: `/Users/ryan/.codex/visualizations/2026/07/26/management-center-section-spacing-comparison.png`
- Desktop viewport and implementation pixels: `1547 x 624`, device density `1`
- Source pixels: `3094 x 1248`; normalized to `1547 x 624` for comparison
- Mobile evidence: `/Users/ryan/.codex/visualizations/2026/07/26/management-center-section-spacing-mobile.png` at `390 x 844`
- State: authenticated Admin, standard product shell, management center directory

## Findings

- No actionable P0, P1, or P2 differences remain.
- Fonts and typography: unchanged from the approved implementation; group headings and entry hierarchy remain consistent.
- Spacing and layout rhythm: the three desktop inter-section gaps now measure `49px` at the project's `14px` root font size, up from the previous approximately `28px`. Mobile gaps measure `42px`. Entry-level spacing and grid columns are unchanged.
- Colors and visual tokens: unchanged.
- Image quality and asset fidelity: no image assets are involved; existing Lucide icons remain unchanged.
- Copy and content: unchanged.
- Responsiveness: the `390px` viewport has four sections, `42px` inter-section gaps, and no horizontal overflow (`scrollWidth = clientWidth = 390`).
- Browser console warnings/errors: `0`.
- Primary interactions: none required for this spacing-only change; route rendering and all entry links remain covered by the focused DOM test.

## Full-view comparison

- The source and implementation are combined in `management-center-section-spacing-comparison.png`.
- The source omits the product shell while the implementation includes it, so shell geometry is intentionally excluded from judgment. The directly comparable content region shows clearer separation between all four groups without changing entry density.

## Focused-region comparison

- Not needed: the requested change affects the full-page vertical rhythm, and the group headings and entry rows are readable in the normalized full-view comparison.

## Comparison history

### Pass 1

- P2: the four groups used the same compact `space-y-8` separation, producing approximately `28px` of visible desktop gap and making the categories read as one compressed block.
- Fix: changed only the shelf root to `space-y-12 lg:space-y-14`.
- Post-fix evidence: desktop gaps are consistently `49px`; mobile gaps are consistently `42px`; entry grids, copy, icons, and routes are unchanged.

## Follow-up polish

- None required for the requested spacing correction.

final result: passed

---

# Chat conversation-first design QA

## Compared surfaces

- Reference: `/Users/ryan/.codex/generated_images/019f8fd7-0a30-7e30-b20c-e2c6d70cb72f/exec-f28204b9-a3ee-42ae-8059-c6afd9415ba7.png`
- Real implementation: `tasks/chat-ui-conversation-first-evidence/real-plain-standard-admin-1440x900.png`
- Same-input comparison: `tasks/chat-ui-conversation-first-evidence/reference-vs-implementation.png`
- Viewport: `1440x900`
- State: standard shell, expanded saved global navigation, historical plain-answer session

## Visual review

- P0: none.
- P1: none.
- P2: none.
- The answer is the dominant surface; legacy “结果 / 查看结果 / 查看执行详情” wrapping is absent.
- Header, session navigation, message column, and bottom composer preserve the reference hierarchy without replacing the existing product shell.
- The real expanded global navigation and full historical session list are intentionally retained because the approved scope preserves the user's saved navigation state and existing data.
- No horizontal overflow, clipped primary action, duplicate assistant body, or duplicate file name was observed.

## Interaction review

- Composer add/tool menus, input focus, capability selection, file download, evidence display, mobile session Sheet, and saved expanded/collapsed navigation states passed browser automation.
- Real plain, file-result, grounded-answer, and partial/selection sessions loaded with zero browser console warnings or errors during the final manual smoke.

final result: passed
