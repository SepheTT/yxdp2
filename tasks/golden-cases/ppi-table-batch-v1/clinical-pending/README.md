# PPI Table Batch V1 Clinical Pending

This folder is the placeholder for clinical-side five-axis signoff materials for the PPI table-batch Pilot.

Current status:

- Automated desensitized acceptance is tracked in `../desensitized/golden_set.json`.
- Clinical-side review across indication, medication choice, duplicate medication, dose/frequency, and DDI is pending.
- The runtime output remains `pilot_unsigned_by_clinician`.
- Reports must keep the Pilot watermark until a later PR adds signed clinical evidence and release governance.

Scope note:

PR13 does not add real hospital fixtures, clinician signoff records, or production release approval. It only makes the Pilot state visible and gives reviewers a stable place to attach those materials later.
