#!/usr/bin/env bash
# Commit only this verified worktree task when Git metadata is writable. No push.
set -euo pipefail
cd "$(dirname "$0")/../.."
expected_branch='fix/record-picker-search-dup'
expected_head='4ce325a99add9306c68ad40b107e32f281bdbb12'
if [[ "$(git branch --show-current)" != "$expected_branch" || "$(git rev-parse HEAD)" != "$expected_head" ]]; then
  echo 'Branch or HEAD changed since verification; inspect before committing.' >&2
  exit 1
fi
files=(
  frontend/src/components/chat/PatientRecordPicker.tsx
  frontend/src/components/patient-records/useEncounterPage.ts
  frontend/src/components/patient-records/RecordPickers.paging.dom.test.tsx
  tasks/record-picker-search-dup/verification.md
  tasks/record-picker-search-dup/finish-commit.sh
)
while IFS= read -r -d '' staged_path; do
  permitted=false
  for task_path in "${files[@]}"; do
    if [[ "$staged_path" == "$task_path" ]]; then permitted=true; break; fi
  done
  if [[ "$permitted" != true ]]; then
    echo "Unrelated staged file: $staged_path; inspect before committing." >&2
    exit 1
  fi
done < <(git diff --cached --name-only -z)
git diff --check
git add -- "${files[@]}"
git diff --cached --check
commit_message_file=$(mktemp /tmp/record-picker-search-commit.XXXXXX)
trap 'rm -f "$commit_message_file"' EXIT
cat > "$commit_message_file" <<'MESSAGE'
fix: deduplicate encounter pages in record pickers

Deduplicate replacement and appended responses by encounter_id in the shared
hook. Use requested page offsets to stop chat load-more after the last page,
including when pages overlap. Preserve distinct encounters with equal numbers.

Add 12 DOM regressions covering both pickers, React StrictMode, replacement
after paging, debouncing, stale successes/errors/loading/counts and late pages.
Keep the existing request epoch guard, which passes the concurrency tests.

Validation: test:record-picker 42/42; related run-entry and patient-record
suites passed; tsc --noEmit --incremental false and git diff --check passed.

Read-only diagnosis found the reported MC035 repeats are distinct stored
encounters with matching files. No data cleanup or number-based hiding is
included. Evidence: tasks/record-picker-search-dup/verification.md.

Claude-Session: https://claude.ai/code/session_01JzGGBY7bYRDihkgFmKJPfW
MESSAGE
git commit --file "$commit_message_file"
git log -1 --format='%H%n%B'
git status --short
