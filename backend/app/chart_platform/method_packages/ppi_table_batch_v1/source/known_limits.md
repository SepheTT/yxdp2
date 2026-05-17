# Known Limits

- Pilot package: not a supported clinical release.
- The package activates five pilot runtime dimensions: indication, drug selection, duplicate acid suppression, dose-route-frequency screening, and selected DDI watchlist checks.
- Dose-route-frequency screening uses a pilot class-level outlier range and missing-field checks, not a supported drug-label dose table.
- DDI coverage is a curated watchlist, not an exhaustive interaction database.
- DDI category placeholders in the rule pack are documentation-only until resolved into named drugs by a curated catalog.
- Fresh bootstrap does not auto-create a published canonical replacement skill row from this package; 0508 replacement operations require PR31 package-backed creation or explicit operator seeding before execute mode.
- PPI reference KB and rule assets are seeded independently of this retired demo JSON so package-backed creation can bind them in later PRs.
- `patient_external_id` is captured as parser metadata when present, but the current runtime facts layer still uses `patient_id` as the grouping-compatible key.
- Uploaded hospital data must stay outside the repository; examples in this package are metadata only.
