# Document Workspace Design QA

Final result: **PASSED**

## Compared evidence

- Reading target: `tasks/assets/document-workspace-reading-target-2026-08-21.png`
- Reading implementation: `tasks/assets/document-workspace-reading-implemented-2026-08-21.png`
- Reading + source implementation: `tasks/assets/document-workspace-reading-source-implemented-2026-08-21.png`
- Reading comparison: `tasks/assets/document-workspace-reading-comparison-2026-08-21.png`
- Review target: `tasks/assets/document-workspace-review-target-2026-08-21.png`
- Review implementation: `tasks/assets/document-workspace-review-implemented-2026-08-21.png`
- Review comparison: `tasks/assets/document-workspace-review-comparison-2026-08-21.png`
- Mobile reading: `tasks/assets/document-workspace-reading-mobile-implemented-2026-08-21.png`
- Mobile review: `tasks/assets/document-workspace-review-mobile-implemented-2026-08-21.png`

Desktop captures used a 1440 × 1000 viewport. Mobile captures used 390 × 844. The reference and implementation screenshots were placed together in the comparison images before the final judgment.

## Closed findings

### P1 — mode switch preserved the reading scroll position

- Evidence: switching from a scrolled reading page to review initially placed `.dw-review-shell` above the viewport (`top=-1582.5`) and left `.dw-screen.scrollTop=1654.5`.
- Impact: the review screen appeared blank or opened in the middle of a table.
- Fix: reset workspace scrolling on mode changes and give the desktop review grid a viewport-bounded height with internal panel scrolling.
- Verification: after switching and reloading, `.dw-screen.scrollTop=0`, review shell `top=72`, and its result panel scrolls independently.

### P1 — browser PDF iframe produced an empty comparison surface

- Evidence: the first desktop review screenshot showed a blank original-page column even though the PDF blob had loaded.
- Impact: users could not visually compare the source page with the extracted structure.
- Fix: reuse the existing `SourcePdfCanvas` / `react-pdf` renderer for both the review source panel and evidence drawer.
- Verification: the review surface renders one page canvas at the selected page; the evidence drawer renders a page canvas and keeps its source-location action.

### P2 — initial outline exposed technical list-group nodes

- Evidence: the first outline included parser-owned `list_group` labels that did not function as meaningful document navigation.
- Impact: unnecessary density and unclear hierarchy.
- Fix: workspace summary now exposes only document/section nodes to the reader outline.
- Verification: the current desktop outline contains seven navigable document/section entries and no `list_group` entries.

### P1 — review mode stayed blank after the active projection was rebuilt

- Evidence: `review-queue` returned 200, but `search-units` returned 409 `document_workspace_unavailable`; the shared file loader omitted `active_retrieval_projection_id`, so the two-request review screen never committed either result.
- Impact: switching to “待复核” showed only the top bar and an empty white surface.
- Fix: include the exact active retrieval projection identity in `get_file_or_raise`, which is already the authorization-checked row used by all three workspace endpoints.
- Verification: `search-units` now returns 200 with the active v4 projection; desktop and mobile review screens show the queue, original PDF page, table matrix, honest pending validation state, and object-bound natural-language search units.

## Final rubric result

- Layout and spacing: desktop reader, fixed outline, sticky page toolbar, source drawer, three-column review surface, and internal scroll ownership match the chosen product direction.
- Typography and color: existing Geist/PingFang stack, yxdp2 blue, muted evidence metadata, green verified state, amber review state, and disabled ownership-gated actions remain coherent with the current product.
- Content: the reader shows continuous source content and structure objects; review shows a real PDF page, real table matrix, structure source, validation state, and generated retrieval description rather than parser diagnostics.
- Icons: visible controls use the existing Lucide family; no custom SVG, CSS art, emoji, or fake asset substitutes were introduced.
- Interaction: reading/review switching, page navigation, review selection, preview/source tabs, source drawer, original-page location, edit/confirm permission gates, and admin search-unit view are wired.
- Responsiveness: at 390 px, document width equals viewport width with no horizontal page overflow; navigation becomes horizontally scrollable, review queue/source/result stack vertically, and the PDF remains visible.
- Accessibility: controls are semantic buttons/inputs, focus-visible outlines are present, the search and page slider are labeled, figures have alt text, and disabled review actions reflect real authorization.

## Non-blocking data-quality observation

One retained source document contains an OCR/model disclaimer sentence about a QR code. The workspace intentionally displays current canonical source content rather than silently deleting it. Classifying such parser artifacts into an excluded-source ledger is a separate ingestion-quality change, not a visual shortcut and not part of this frozen implementation.
