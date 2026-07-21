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
