#!/usr/bin/env bash
# Finish the verified change when Git metadata is writable. Never pushes.
set -euo pipefail
cd "$(dirname "$0")/../.."
expected_branch='fix/record-picker-load'
expected_head='2548c2472ad5a8a125620f1b2882918df81933eb'
if [[ "$(git branch --show-current)" != "$expected_branch" || "$(git rev-parse HEAD)" != "$expected_head" ]]; then
  echo 'Branch or HEAD changed since verification; inspect the changes before committing.' >&2
  exit 1
fi
files=(
  backend/app/api/v1/patient_records.py
  backend/app/services/patient_record_run_access.py
  backend/tests/unit/test_record_picker_paging.py
  backend/tests/unit/test_run_ui_batch1.py
  frontend/package.json
  frontend/src/components/chat/PatientRecordPicker.tsx
  frontend/src/components/patient-records/RecordPickers.paging.dom.test.tsx
  frontend/src/components/patient-records/RecordVersionChoices.tsx
  frontend/src/components/patient-records/useEncounterPage.ts
  frontend/src/components/skill-run/RecordPicker.tsx
  frontend/src/components/skill-run/RunEntry.batch2.dom.test.tsx
  frontend/src/lib/api.ts
  tasks/record-picker-load/benchmark.py
  tasks/record-picker-load/verification.md
  tasks/record-picker-load/finish-commit.sh
)
# Refuse to include unrelated staged work; never unstage or overwrite it.
while IFS= read -r staged_path; do
  permitted=false
  for task_path in "${files[@]}"; do
    if [[ "$staged_path" == "$task_path" ]]; then permitted=true; break; fi
  done
  if [[ "$permitted" != true ]]; then
    echo "Unrelated staged file: $staged_path; inspect the index before committing." >&2
    exit 1
  fi
done < <(git diff --cached --name-only)
git diff --check
git add -- "${files[@]}"
git diff --cached --check
commit_message_file=$(mktemp /tmp/record-picker-commit.XXXXXX)
trap 'rm -f "$commit_message_file"' EXIT
cat > "$commit_message_file" <<'MESSAGE'
fix: load patient record pickers one page at a time

Share paged server search and fixed-version choices across chat and run
pickers; remove the hidden hospital-options encounter scan.
Use persisted list readiness and ID-only history filters; project saved
reports only for the visible page after selecting latest run IDs.

Validation: frontend 30/30, backend 41/41, tsc --noEmit, diff checks.
Read-only same-database comparison: chat 12.608s -> 0.084s median;
run main page 12.852s -> 0.523s median. All 214 readiness flags and
50 visible latest-run objects match the baseline.
Evidence and reproduction: tasks/record-picker-load/verification.md.
Existing services were not restarted; live browser paint timing remains
for separately authorized activation. No push or deployment included.

Claude-Session: https://claude.ai/code/session_01JzGGBY7bYRDihkgFmKJPfW
MESSAGE
git commit --file "$commit_message_file"
git log -1 --format='%H%n%B'
git status --short
