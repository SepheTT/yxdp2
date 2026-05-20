# Known Limits

- Pilot package: not a supported clinical release.
- The package activates five pilot runtime dimensions: indication, drug selection, duplicate acid suppression, dose-route-frequency screening, and selected DDI watchlist checks.
- Structured dictionaries now include a KB-distilled V0 drug-master seed, indication concept map, dose screening table, DDI catalog, and special-population flags from the bound PPI instruction/guideline KB snapshot.
- The drug-master seed is not a hospital drug master: ATC, medical-insurance code,院内药品编码,批准文号,包装规格,价格, and local formulary status still require hospital master-data integration.
- Dose-route-frequency-duration screening now uses a KB-distilled V0 regimen table before falling back to coarse dose ranges; regimen entries still require pharmacist review before supported release.
- The regimen table covers label content available in the bound simplified markdown snapshot. 伏诺拉生 and 艾司奥美拉唑 source snapshots currently contain zero regimen entries; 艾司奥美拉唑 executable coverage is represented through the 埃索美拉唑 label alias.
- DDI coverage is a curated PPI-focused watchlist, not an exhaustive interaction database.
- Fresh bootstrap does not auto-create a published canonical replacement skill row from this package; 0508 replacement operations require PR31 package-backed creation or explicit operator seeding before execute mode.
- PPI reference KB and rule assets are seeded independently of this retired demo JSON so package-backed creation can bind them in later PRs.
- `patient_external_id` is captured as parser metadata when present, but the current runtime facts layer still uses `patient_id` as the grouping-compatible key.
- Uploaded hospital data must stay outside the repository; examples in this package are metadata only.
