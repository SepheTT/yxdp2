"""A1a/A1b: PPI-Single Agentic v2 clone + registration tests.

A1a: pure-file clone invariant — v2 mirrors v1 except identity (skill.pkg.json).
No DB, no app imports; runs anywhere with stdlib.

A1b: the registration script publishes v2 as a runnable, *published* deep_agent +
tool_runtime_v1 skill carrying its ECL declaration. DB-backed; each test runs inside
a single rolled-back transaction (no fixed identifiers, nothing persists).
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import pathlib
import unittest
import uuid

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


def _load_publish_script():
    """Load scripts/publish_ppi_single_agentic_v2_skill.py by path (scripts/ is not a
    package). Module top-level is import-safe — app.* imports are lazy inside publish()."""
    root = pathlib.Path(__file__).resolve().parents[3]
    script = root / "scripts" / "publish_ppi_single_agentic_v2_skill.py"
    spec = importlib.util.spec_from_file_location("publish_ppi_v2_script", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestPpiV2Registration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.script = _load_publish_script()

    def setUp(self):
        from app.core.database import get_conn

        self._ctx = get_conn()
        self.conn = self._ctx.__enter__()

    def tearDown(self):
        try:
            self.conn.rollback()  # nothing persists — UUID identity + full rollback
        finally:
            self._ctx.__exit__(None, None, None)

    def test_publish_registers_v2_as_published_ecl_skill(self):
        from app.core.database import fetch_one

        code = f"t-ppi-v2-{uuid.uuid4().hex[:8]}"  # UUID code AND name → never hits real v2
        result = self.script.publish(
            self.conn, skill_code=code, skill_name=code, do_commit=False
        )
        sid, vid = result["skill_id"], result["version_id"]

        sv = fetch_one(
            self.conn,
            """SELECT is_published, runtime_mode, execution_protocol,
                      launch_contract_json, evidence_convergence_json
               FROM skill_versions WHERE skill_version_id = %s""",
            (vid,),
        )
        s = fetch_one(
            self.conn, "SELECT skill_code, status FROM skills WHERE skill_id = %s", (sid,)
        )

        # ① ECL declaration persisted + enabled (A0-1)
        self.assertIsNotNone(sv["evidence_convergence_json"], "ECL not persisted")
        self.assertIs(json.loads(sv["evidence_convergence_json"])["enabled"], True)
        # ② deep_agent + tool_runtime_v1 (the v2 runtime, not downgraded)
        self.assertEqual(sv["runtime_mode"], "deep_agent")
        self.assertEqual(sv["execution_protocol"], "tool_runtime_v1")
        # ③ a separate, isolated skill (our UUID code), distinct from the real v1 if present
        self.assertEqual(s["skill_code"], code)
        v1 = fetch_one(
            self.conn,
            "SELECT skill_id FROM skills WHERE skill_code = %s",
            ("platform-ppi-single-agentic",),
        )
        if v1:
            self.assertNotEqual(sid, str(v1["skill_id"]))
        # ④ launch_contract = job/artifact_preview/json (NOT inferred chat, R10-P0)
        lc = json.loads(sv["launch_contract_json"])
        self.assertEqual(lc["mode"], "job")
        self.assertEqual(lc["result_surface"], "artifact_preview")
        self.assertIn("json", lc["accepts_file_types"])
        # ⑤ published state, else active_published can't run it (R11-P0)
        self.assertEqual(int(sv["is_published"]), 1)
        self.assertEqual(s["status"], "published")


if __name__ == "__main__":
    unittest.main()
