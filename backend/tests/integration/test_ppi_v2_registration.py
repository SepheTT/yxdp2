"""A1a/A1b: PPI-Single Agentic v2 clone + registration tests.

A1a (this commit): pure-file clone invariant — v2 mirrors v1 except identity
(skill.pkg.json). No DB, no app imports; runs anywhere with stdlib.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import unittest

V1 = pathlib.Path("storage/skill-templates/ppi-single-agentic")
V2 = pathlib.Path("storage/skill-templates/ppi-single-agentic-v2")


def _files(root: pathlib.Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


class TestPpiV2BundleClone(unittest.TestCase):
    def test_mirrors_v1_except_identity(self):
        v1_files, v2_files = _files(V1), _files(V2)
        # v2 contains at least every v1 file (may add search_kb etc. later)
        self.assertTrue(
            v2_files >= v1_files,
            f"v2 missing files: {sorted(v1_files - v2_files)}",
        )
        pkg = json.loads((V2 / "skill.pkg.json").read_text())
        self.assertEqual(pkg["skill"]["skill_code"], "platform-ppi-single-agentic-v2")
        self.assertEqual(pkg["skill"]["skill_name"], "PPI-Single Agentic点评V2")
        self.assertTrue(pkg["evidence_convergence"]["enabled"])
        # R10-P1-3: every common file is byte-identical except skill.pkg.json
        for rel in v1_files & v2_files:
            if rel == "skill.pkg.json":
                continue
            self.assertEqual(
                hashlib.sha256((V1 / rel).read_bytes()).hexdigest(),
                hashlib.sha256((V2 / rel).read_bytes()).hexdigest(),
                f"{rel} drifted from v1",
            )

    def test_kb_sqlite_present_and_git_tracked(self):
        """Guard the .gitignore trap surfaced during A1a execution.

        storage/**/*.sqlite is gitignored, so a plain `git add` silently drops
        the distilled KB; an untracked KB means a fresh checkout / deploy gets a
        broken v2 bundle (no knowledge base). The KB must ship AND be tracked.
        """
        import subprocess

        kb = V2 / "references" / "ppi_distilled_kb.sqlite"
        self.assertTrue(kb.is_file(), "v2 KB sqlite missing from working tree")
        tracked = subprocess.run(
            ["git", "ls-files", "--", kb.as_posix()],
            capture_output=True,
            text=True,
        ).stdout.strip()
        self.assertTrue(
            tracked,
            f"v2 KB sqlite is NOT git-tracked (gitignore trap; needs `git add -f`): {kb}",
        )


if __name__ == "__main__":
    unittest.main()
