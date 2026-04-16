#!/usr/bin/env python3
from __future__ import annotations

"""Best-effort guardrail against new direct stored_path I/O.

This script intentionally focuses on the most common path-bypass patterns in
our codebase. It is not a full dataflow or AST-enforced proof that every new
reader goes through storage-key helpers, so code review still needs to verify
new third-party file readers and alias-heavy I/O paths.
"""

import argparse
import json
import re
import sys
from pathlib import Path

RULE_PATTERNS = {
    "path_stored_path": re.compile(r"$^"),
    "direct_stored_path_io": re.compile(r"$^"),
    "normalize_stored_path": re.compile(r"normalize_stored_path\("),
    "import_normalize_stored_path": re.compile(r"from\s+app\.core\.config\s+import\s+[^#\n]*\bnormalize_stored_path\b"),
    "insert_into_files": re.compile(r"INSERT INTO files\b(?!\w)"),
}
_CALL_START_PATTERNS = {
    "path_stored_path": re.compile(r"\bPath\("),
    "direct_stored_path_io": re.compile(
        r"\b(?:open|shutil\.(?:copy|copy2|move)|copy|copy2|move|(?:pd|pandas)\.(?:read_csv|read_excel|read_json)|Image\.open|subprocess\.(?:run|Popen)|magic\.from_file|fitz\.open|pdfplumber\.open|docx\.Document)\("
    ),
}
_CALL_SNIPPET_PATTERNS = {
    "path_stored_path": re.compile(r"Path\((?s:.*?)stored_path(?s:.*?)\)"),
    "direct_stored_path_io": re.compile(
        r"(?:\bopen|shutil\.(?:copy|copy2|move)|copy|copy2|move|(?:pd|pandas)\.(?:read_csv|read_excel|read_json)|Image\.open|subprocess\.(?:run|Popen)|magic\.from_file|fitz\.open|pdfplumber\.open|docx\.Document)\((?s:.*?)stored_path(?s:.*?)\)"
    ),
}
_MAX_CALL_LINES = 6


def load_allowlist(path: Path) -> dict[str, set[str]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("allowlist must be a JSON/YAML object")

    allowlist: dict[str, set[str]] = {}
    for rule_name, entries in data.items():
        if rule_name not in RULE_PATTERNS:
            raise ValueError(f"unknown allowlist rule: {rule_name}")
        if not isinstance(entries, list) or not all(isinstance(item, str) for item in entries):
            raise ValueError(f"allowlist rule {rule_name} must be a list of paths")
        allowlist[rule_name] = set(entries)

    for rule_name in RULE_PATTERNS:
        allowlist.setdefault(rule_name, set())
    return allowlist


def _collect_call_snippet(lines: list[str], start_index: int, start_col: int) -> str:
    snippet_chars: list[str] = []
    depth = 0
    saw_open = False
    for offset in range(_MAX_CALL_LINES):
        idx = start_index + offset
        if idx >= len(lines):
            break
        line = lines[idx]
        start = start_col if offset == 0 else 0
        for ch in line[start:]:
            snippet_chars.append(ch)
            if ch == "(":
                depth += 1
                saw_open = True
            elif ch == ")":
                depth -= 1
                if saw_open and depth <= 0:
                    return "".join(snippet_chars)
        snippet_chars.append("\n")
    return "".join(snippet_chars)


def scan_repo(root: Path, allowlist: dict[str, set[str]]) -> list[dict[str, object]]:
    findings: list[dict[str, object]] = []
    repo_root = root.parent.parent
    for file_path in sorted(root.rglob("*.py")):
        rel_path = file_path.relative_to(repo_root).as_posix()
        try:
            text = file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        lines = text.splitlines()
        for lineno, line in enumerate(lines, start=1):
            for rule_name, pattern in _CALL_START_PATTERNS.items():
                if rel_path in allowlist.get(rule_name, set()):
                    continue
                for match in pattern.finditer(line):
                    snippet = _collect_call_snippet(lines, lineno - 1, match.start())
                    if not _CALL_SNIPPET_PATTERNS[rule_name].search(snippet):
                        continue
                    if rule_name == "path_stored_path" and "normalize_stored_path(" in snippet:
                        continue
                    findings.append(
                        {
                            "rule": rule_name,
                            "path": rel_path,
                            "line": lineno,
                            "text": " ".join(snippet.split()),
                        }
                    )
        for lineno, line in enumerate(lines, start=1):
            for rule_name, pattern in RULE_PATTERNS.items():
                if rule_name in {"path_stored_path", "direct_stored_path_io"}:
                    continue
                if rel_path in allowlist.get(rule_name, set()):
                    continue
                if pattern.search(line):
                    findings.append(
                        {
                            "rule": rule_name,
                            "path": rel_path,
                            "line": lineno,
                            "text": line.strip(),
                        }
                    )
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description="Fail when new code bypasses storage-key guardrails")
    parser.add_argument(
        "--root",
        default="backend/app",
        help="Repository subtree to scan",
    )
    parser.add_argument(
        "--allowlist",
        default="tools/storage_guard_allowlist.yml",
        help="Allowlist file (JSON syntax is valid YAML)",
    )
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    scan_root = (repo_root / args.root).resolve()
    allowlist_path = (repo_root / args.allowlist).resolve()

    allowlist = load_allowlist(allowlist_path)
    findings = scan_repo(scan_root, allowlist)

    if not findings:
        print("storage guard passed")
        return 0

    print("storage guard found disallowed matches:", file=sys.stderr)
    for finding in findings:
        print(
            f"{finding['path']}:{finding['line']}: [{finding['rule']}] {finding['text']}",
            file=sys.stderr,
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
