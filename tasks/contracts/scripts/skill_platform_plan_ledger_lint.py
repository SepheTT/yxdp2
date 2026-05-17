#!/usr/bin/env python3
"""Lint the Skill Platform unified-entry plan/review-ledger pair.

This is the Phase -1 v0 guard. It is intentionally narrow:

1. A plan diff must be accompanied by a ledger diff, unless the HEAD commit
   message contains [plan-typo-only].
2. When the ledger changes, the ledger diff must either consume an existing
   planned review entry or add a new non-TBD review entry with findings.
3. When the ledger changes and the baseline ledger's last entry was Planned
   Next Review, the working tree ledger must consume that same sequence.
4. When the ledger changes, fact_check_anchors that are plain repo paths must
   resolve to existing files or directories. Dynamic/prose/command anchors
   warn; more than 3 warnings fail.

Bootstrap behavior: if the ledger does not exist in origin/main or HEAD~1, all
working-tree entries are treated as new for check 2, and check 3 is skipped with
a BOOTSTRAP info log.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


DEFAULT_PLAN = Path("tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md")
DEFAULT_LEDGER = Path("tasks/skill-platform-unified-entry-resource-readiness-review-ledger-2026-05-12.md")
TYPO_TOKEN = "[plan-typo-only]"
KNOWN_REPO_PREFIXES = (
    ".github/",
    "backend/",
    "frontend/",
    "scripts/",
    "tasks/",
)


@dataclass(frozen=True)
class ReviewEntry:
    sequence: int
    verdict: str
    has_findings: bool
    raw: str

    @property
    def is_tbd(self) -> bool:
        return self.verdict.strip().strip('"').strip("'").upper() == "TBD"


def _run_git(args: list[str], *, allow_fail: bool = False) -> str | None:
    proc = subprocess.run(
        ["git", *args],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        if allow_fail:
            return None
        raise RuntimeError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc.stdout


def _repo_root() -> Path:
    out = _run_git(["rev-parse", "--show-toplevel"])
    return Path(str(out).strip())


def _head_message() -> str:
    return _run_git(["log", "-1", "--pretty=%B"], allow_fail=True) or ""


def _changed_paths() -> set[str]:
    paths: set[str] = set()
    for args in (
        ["diff", "--name-only"],
        ["diff", "--cached", "--name-only"],
        ["ls-files", "--others", "--exclude-standard"],
    ):
        out = _run_git(args, allow_fail=True) or ""
        paths.update(line.strip() for line in out.splitlines() if line.strip())
    return paths


def _git_show(ref: str, path: Path) -> str | None:
    return _run_git(["show", f"{ref}:{path.as_posix()}"], allow_fail=True)


def _baseline_ledger(path: Path) -> tuple[str | None, str | None]:
    for ref in ("origin/main", "HEAD~1"):
        content = _git_show(ref, path)
        if content is not None:
            return ref, content
    return None, None


def _extract_yaml_blocks(text: str) -> list[str]:
    blocks: list[str] = []
    in_block = False
    current: list[str] = []
    for line in text.splitlines():
        if line.strip() == "```yaml":
            in_block = True
            current = []
            continue
        if in_block and line.strip() == "```":
            blocks.append("\n".join(current))
            in_block = False
            current = []
            continue
        if in_block:
            current.append(line)
    return blocks


def _parse_review_entries(text: str) -> dict[int, ReviewEntry]:
    entries: dict[int, ReviewEntry] = {}
    for block in _extract_yaml_blocks(text):
        seq_match = re.search(r"(?m)^sequence:\s*(\d+)\s*$", block)
        if not seq_match:
            continue
        verdict_match = re.search(r"(?m)^verdict:\s*(.+?)\s*$", block)
        if not verdict_match:
            continue
        sequence = int(seq_match.group(1))
        verdict = verdict_match.group(1).strip()
        has_findings = _block_has_findings(block)
        entries[sequence] = ReviewEntry(
            sequence=sequence,
            verdict=verdict,
            has_findings=has_findings,
            raw=block,
        )
    return entries


def _block_has_findings(block: str) -> bool:
    lines = block.splitlines()
    for idx, line in enumerate(lines):
        if not line.startswith("findings:"):
            continue
        remainder = line.split(":", 1)[1].strip()
        if remainder == "[]":
            return False
        if remainder:
            return True
        for next_line in lines[idx + 1 :]:
            stripped = next_line.strip()
            if not stripped:
                continue
            if re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*:", stripped):
                return False
            if stripped.startswith("- "):
                return True
        return False
    return False


def _is_plain_repo_path(value: str) -> bool:
    if not value:
        return False
    if any(token in value for token in ("{", "}", "|", "$(", "&&")):
        return False
    if value.startswith(("git ", "rg ", "shasum ", "sed ", "cat ", "ls ")):
        return False
    if " " in value:
        return False
    return value.startswith(KNOWN_REPO_PREFIXES) or value in {"tasks", "tasks/"}


def _extract_fact_check_anchors(text: str) -> list[str]:
    anchors: list[str] = []
    in_anchors = False
    base_indent: int | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("fact_check_anchors:"):
            in_anchors = True
            base_indent = len(line) - len(line.lstrip())
            continue
        if not in_anchors:
            continue
        indent = len(line) - len(line.lstrip())
        if stripped.startswith("- "):
            anchors.append(stripped[2:].strip().strip('"').strip("'"))
            continue
        if stripped and base_indent is not None and indent <= base_indent:
            in_anchors = False
            base_indent = None
    return anchors


def _check_plan_ledger_pair(plan: Path, ledger: Path, changed: set[str], errors: list[str]) -> None:
    plan_changed = plan.as_posix() in changed
    ledger_changed = ledger.as_posix() in changed
    if plan_changed and not ledger_changed and TYPO_TOKEN not in _head_message():
        errors.append(
            f"{plan} changed without {ledger}; update the review ledger or use {TYPO_TOKEN} for true typos"
        )


def _check_review_entries(
    *,
    baseline_ref: str | None,
    baseline_text: str | None,
    working_text: str,
    errors: list[str],
    infos: list[str],
) -> None:
    working = _parse_review_entries(working_text)
    if not working:
        errors.append("working ledger has no parseable review entries")
        return

    if baseline_text is None:
        infos.append("BOOTSTRAP: no baseline ledger in origin/main or HEAD~1; treating working entries as new")
        if not any((not entry.is_tbd and entry.has_findings) for entry in working.values()):
            errors.append("bootstrap ledger must contain at least one non-TBD entry with findings")
        infos.append("BOOTSTRAP: skipping planned-next consumption check")
        return

    baseline = _parse_review_entries(baseline_text)
    if not baseline:
        errors.append(f"baseline ledger from {baseline_ref} has no parseable review entries")
        return

    consumed_existing = any(
        seq in baseline
        and baseline[seq].is_tbd
        and not entry.is_tbd
        and entry.has_findings
        for seq, entry in working.items()
    )
    added_complete = any(
        seq not in baseline and not entry.is_tbd and entry.has_findings
        for seq, entry in working.items()
    )
    if not (consumed_existing or added_complete) and TYPO_TOKEN not in _head_message():
        errors.append(
            "ledger diff must consume a TBD review entry or add a non-TBD review entry with findings"
        )

    last_seq = max(baseline)
    last = baseline[last_seq]
    if last.is_tbd:
        current = working.get(last_seq)
        if current is None or current.is_tbd or not current.has_findings:
            errors.append(
                f"baseline last entry sequence {last_seq} was Planned Next Review; working ledger must consume it"
            )


def _check_fact_check_anchors(repo: Path, ledger_text: str, errors: list[str], warnings: list[str]) -> None:
    for anchor in _extract_fact_check_anchors(ledger_text):
        if _is_plain_repo_path(anchor):
            target = repo / anchor.rstrip("/")
            if not target.exists():
                errors.append(f"fact_check_anchors path does not exist: {anchor}")
        else:
            warnings.append(f"skipped non-path fact_check_anchor: {anchor}")
    if len(warnings) > 3:
        errors.append(f"too many skipped dynamic/prose fact_check_anchors: {len(warnings)} > 3")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, default=DEFAULT_PLAN)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    repo = _repo_root()
    plan = args.plan
    ledger = args.ledger
    errors: list[str] = []
    warnings: list[str] = []
    infos: list[str] = []

    changed = _changed_paths()
    _check_plan_ledger_pair(plan, ledger, changed, errors)

    ledger_path = repo / ledger
    plan_changed = plan.as_posix() in changed
    ledger_changed = ledger.as_posix() in changed

    if not ledger_path.exists():
        errors.append(f"ledger file does not exist: {ledger}")
    else:
        working_text = ledger_path.read_text(encoding="utf-8")
        if ledger_changed:
            baseline_ref, baseline_text = _baseline_ledger(ledger)
            _check_review_entries(
                baseline_ref=baseline_ref,
                baseline_text=baseline_text,
                working_text=working_text,
                errors=errors,
                infos=infos,
            )
            _check_fact_check_anchors(repo, working_text, errors, warnings)
        elif not plan_changed:
            infos.append("no plan/ledger diff; skipping review-entry consumption checks")

    if not args.quiet:
        for item in infos:
            print(f"INFO: {item}")
        for item in warnings:
            print(f"WARN: {item}")
        if errors:
            for item in errors:
                print(f"ERROR: {item}", file=sys.stderr)
        else:
            print("skill_platform_plan_ledger_lint: OK")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
