# NL Authoring Fixtures

This directory holds the fixture contract for NL clinical method authoring v1.

## Current Scope

- The three canonical fixtures are populated with **synthetic, de-identified evaluation records** so `/skills/nl-author` can execute a real dry-run path.
- Two adversarial fixtures are also now `ready`:
  - `noisy_ocr_fragmented_chart`
  - `medication_timeline_conflict`
- One placeholder adversarial fixture is intentionally retained:
  - `dirty_ocr_missing_sections`
- No real patient record content is included here.
- Placeholder fixtures keep `patient_record_text` empty on purpose.
- `load_fixture()` must still raise `fixture_content_not_populated` for any fixture whose status remains `placeholder`.

## Required Compliance Flow Before Populating Real Records

1. Confirm the case can be used for internal evaluation.
2. Complete de-identification according to the project compliance process.
3. Record the de-identification owner and signoff date in the intake record outside this fixture file.
4. Ask a pharmacist reviewer to complete the expert baseline findings before the fixture is marked `ready`.

For the current synthetic fixtures, the equivalent bar is:

1. Keep every fixture explicitly synthetic and non-identifying.
2. Avoid organization-, ward-, physician-, patient-, or timeline-specific identifiers.
3. Keep the baseline findings educational and method-oriented rather than tied to a real person.

## Authoring Notes

- Keep fixture IDs stable once downstream dry-run references exist.
- Do not store names, MRNs, admission IDs, phone numbers, or other direct identifiers here.
- Keep the JSON shape aligned with `backend/app/services/skill_normalizer/fixtures_registry.py`.
