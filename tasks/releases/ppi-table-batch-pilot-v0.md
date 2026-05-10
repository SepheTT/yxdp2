# PPI Table Batch Pilot V0 Release Notes

Status: Pilot, unsigned by clinician.

## Included

- Table-batch Pilot visibility in the skill-run list and run detail header.
- A desensitized automated acceptance harness covering merged cells, multiple sheets, table-cell provenance, reference KB evidence, and the v2 report contract.
- A clinical-pending folder for later five-axis signoff materials.

## Safety Boundary

- The report keeps `pilot_status=pilot_unsigned_by_clinician`.
- The user-facing report keeps the Pilot watermark.
- Rule-hit fields keep `clinical_action=null` and `recommendation=null`.
- Shared-safe exports keep patient-level table details hidden.

## Not Included

- Real hospital golden fixtures.
- Clinical-side five-axis signoff.
- Creator UX expansion.
- Production release approval workflow.
