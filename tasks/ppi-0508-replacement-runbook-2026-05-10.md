# PPI 0508 Replacement Runbook

Status: Pilot operations guide, pending human execution.

This runbook covers only the replacement marker flow for a legacy PPI 0508 skill.
It does not create a new skill, publish a skill, delete old records, or change
historical skill runs. The write step marks the legacy skill as archived and
sets `replaced_by_skill_id` to the published canonical PPI table-batch skill.

## Scope

Target canonical replacement:

- `skill_code`: `platform-ppi-table-batch-v1`
- `product_id`: `clinical_table_batch_review`
- `review_type`: `ppi_medication_review`
- `runtime_adapter`: `clinical_table_batch`

The script enforces these axes before any write:

- old skill identity must look like a PPI 0508 asset
- old skill must require rebuild
- old skill must not already be replaced
- replacement skill must be published
- replacement version must be published
- execute mode must include `--confirm-replacement`

## Operator Inputs

Required before execute:

- `OLD_SKILL_ID`: legacy PPI 0508 skill id selected from audit or manual lookup
- `ACTOR_USER_ID`: admin/operator user id recorded as `archived_by`
- optional `REPLACEMENT_SKILL_ID`: only when the canonical skill code lookup is not used

Output files should first be written outside the repo, or to a private review
location. Commit an output file only after confirming it contains no sensitive
case or patient content.

## Step 1: Audit Candidates

Read-only. Lists candidate skills that match the 0508 + PPI search guard.

```bash
PYTHONPATH=backend backend/.venv/bin/python \
  backend/scripts/audit_rebuild_ppi_0508_asset.py \
  --output-path /tmp/ppi-0508-replacement-audit.json
```

Review the JSON:

- `mode` must be `audit`
- candidates should include the intended legacy skill
- `classification` should be `rebuild_required` for the old skill
- do not execute if the target old skill is absent or ambiguous

## Step 2: Build Dry-Run Plan

Read-only. Resolves the old skill and canonical replacement skill, then prints a
replacement plan.

```bash
PYTHONPATH=backend backend/.venv/bin/python \
  backend/scripts/audit_rebuild_ppi_0508_asset.py \
  --old-skill-id "$OLD_SKILL_ID" \
  --output-path /tmp/ppi-0508-replacement-dry-run.json
```

Required dry-run checks:

- `mode` is `dry_run`
- `ready_to_execute` is `true`
- `old_skill.skill_id` equals `OLD_SKILL_ID`
- `old_skill.classification` is `rebuild_required`
- `old_skill.replaced_by_skill_id` is null
- `replacement_skill.classification` is `canonical`
- `replacement_skill.skill_code` is `platform-ppi-table-batch-v1`
- `replacement_reason` contains the three axes:
  `clinical_table_batch_review`, `ppi_medication_review`, `clinical_table_batch`

Stop here if any required check fails.

## Step 3: Execute Replacement Marker

Write step. Requires `--execute`, `--confirm-replacement`, `--old-skill-id`, and
an explicit operator id.

```bash
PYTHONPATH=backend backend/.venv/bin/python \
  backend/scripts/audit_rebuild_ppi_0508_asset.py \
  --old-skill-id "$OLD_SKILL_ID" \
  --actor-user-id "$ACTOR_USER_ID" \
  --execute \
  --confirm-replacement \
  --output-path /tmp/ppi-0508-replacement-execute.json
```

Required execute checks:

- `mode` is `execute`
- `archive_result.skill.skill_id` equals `OLD_SKILL_ID`
- archived skill status is `archived`
- `replacement_skill.classification` is `canonical`
- the output file matches stdout

## Step 4: Post-Execute Verification

Run a second dry-run. It should fail closed with
`ppi_0508_skill_already_replaced`.

```bash
PYTHONPATH=backend backend/.venv/bin/python \
  backend/scripts/audit_rebuild_ppi_0508_asset.py \
  --old-skill-id "$OLD_SKILL_ID"
```

Then verify the admin skills list behavior:

- default list hides replaced skills
- admin `lifecycle_state=replaced` shows the legacy skill
- replacement target remains visible and published

## Rollback

Rollback is a manual admin operation, not part of this script.

Use the existing restore lifecycle path only if the replacement marker was set
on the wrong skill. After restore, rerun the dry-run plan and repeat Step 2
before any new execute attempt.

Do not force-delete the replacement target during Pilot replacement review.
