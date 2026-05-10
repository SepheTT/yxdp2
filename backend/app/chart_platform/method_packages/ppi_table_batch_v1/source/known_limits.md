# Known Limits

- Pilot package: not a supported clinical release.
- The package encodes the five requested review dimensions as method assets, but runtime activation is staged.
- Current deterministic runtime covers duplicate acid suppression and selected DDI watchlist checks.
- Indication, drug-selection, and dose-route-frequency evaluators are activated in PR32.
- DDI coverage is a curated watchlist, not an exhaustive interaction database.
- DDI category placeholders in the rule pack must be resolved by PR32 dictionary assets before runtime activation.
- Fresh bootstrap does not auto-create a published canonical replacement skill row from this package; 0508 replacement operations require PR31 package-backed creation or explicit operator seeding before execute mode.
- PPI reference KB and rule assets are seeded independently of this retired demo JSON so package-backed creation can bind them in later PRs.
- `patient_external_id` is captured as parser metadata when present, but the current runtime facts layer still uses `patient_id` as the grouping-compatible key until PR32.
- Uploaded hospital data must stay outside the repository; examples in this package are metadata only.
