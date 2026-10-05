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
import shutil
import tempfile
import unittest
import uuid

V1 = (pathlib.Path(__file__).resolve().parents[3] / "storage/skill-templates/ppi-single-agentic")
V2 = (pathlib.Path(__file__).resolve().parents[3] / "storage/skill-templates/ppi-single-agentic-v2")

# Files A3 intentionally diverges from v1 (LIKE search keeps the KB + build script byte-identical).
DIVERGED = {
    "skill.pkg.json",                  # A1a identity
    "SKILL.md",                        # A3.2 rewrite
    "scripts/ppi_review_tools.py",     # A3.4 search-kb / resolve-lead
    "scripts/validate_result.py",      # A3 (P2): reject unresolved search_kb_lead evidence
    "references/output_contract.md",   # A3.4 provenance docs
    "references/database_schema.md",   # A3.4 tool docs
}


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
        # every common file is byte-identical to v1 EXCEPT the intentionally-diverged set
        for rel in v1_files & v2_files:
            if rel in DIVERGED:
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
        root = pathlib.Path(__file__).resolve().parents[3]
        if not (root / ".git").exists():
            self.skipTest("git archive has no index; KB file presence checked, Git tracking requires a checkout")
        tracked = subprocess.run(
            ["git", "-C", str(root), "ls-files", "--", kb.relative_to(root).as_posix()],
            capture_output=True,
            text=True,
        ).stdout.strip()
        self.assertTrue(
            tracked,
            f"v2 KB sqlite is NOT git-tracked (gitignore trap; needs `git add -f`): {kb}",
        )

    def test_skill_md_is_divergent_not_a_fixed_flowchart(self):
        """A3.2: SKILL.md is goal + unordered toolbox + angle clues, not a fixed sequence."""
        md = (V2 / "SKILL.md").read_text(encoding="utf-8")
        for banned in ("# 工作流程", "按 1", "第一步", "第二步", "依次", "按顺序"):
            self.assertNotIn(banned, md, f"sequence-mandating wording remains: {banned}")
        for token in ("工具箱", "search-kb", "resolve-lead", "角度线索", "禁忌", "特殊人群", "重复用药", "线索"):
            self.assertIn(token, md, f"missing divergence element: {token}")
        # the lead→resolve→cite contract is stated
        self.assertRegex(md, r"resolve-lead.*(才能|后).*引用|引用.*resolve-lead")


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
        cls.V2_BUNDLE = (pathlib.Path(__file__).resolve().parents[3] / "storage/skill-templates/ppi-single-agentic-v2")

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
        with tempfile.TemporaryDirectory() as snap:
            result = self.script.publish(
                self.conn, skill_code=code, skill_name=code, snapshot_root=snap, do_commit=False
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

    def test_publish_snapshots_immutably(self):
        """A3.S: publish copies the bundle to an immutable per-version dir; editing the
        canonical bundle AFTER publish must NOT change the published version's snapshot."""
        from app.core.database import fetch_one

        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            canon = tmp / "canon"
            shutil.copytree(self.V2_BUNDLE, canon)
            code = f"t-ppi-v2-{uuid.uuid4().hex[:8]}"
            res = self.script.publish(
                self.conn, skill_code=code, skill_name=code,
                bundle_root=str(canon), snapshot_root=str(tmp / "snaps"), do_commit=False,
            )
            snap = pathlib.Path(fetch_one(
                self.conn,
                "SELECT bundle_root_path FROM skill_versions WHERE skill_version_id=%s",
                (res["version_id"],),
            )["bundle_root_path"])
            self.assertEqual(snap, (tmp / "snaps" / res["version_id"]).resolve())  # .resolve(): macOS /var symlink
            self.assertTrue(
                (snap / "SKILL.md").is_file()
                and (snap / "references" / "ppi_distilled_kb.sqlite").is_file()
            )
            digest = hashlib.sha256((snap / "SKILL.md").read_bytes()).hexdigest()
            (canon / "SKILL.md").write_text("MUTATED", encoding="utf-8")   # mutate canonical AFTER publish
            self.assertEqual(hashlib.sha256((snap / "SKILL.md").read_bytes()).hexdigest(), digest)

    def test_publish_runtime_seed_deployable(self):
        """A3.S: the snapshot path must be carried by the real offline deploy channel
        (runtime_seed): export classifies it as a storage bundle; import rebases it."""
        import sys

        from app.core.database import fetch_one

        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            canon = tmp / "canon"
            shutil.copytree(self.V2_BUNDLE, canon)
            storage = tmp / "storage"
            code = f"t-ppi-v2-{uuid.uuid4().hex[:8]}"
            res = self.script.publish(
                self.conn, skill_code=code, skill_name=code,
                bundle_root=str(canon), snapshot_root=str(storage / "skill-bundles"), do_commit=False,
            )
            vid = res["version_id"]
            brp = fetch_one(
                self.conn, "SELECT bundle_root_path FROM skill_versions WHERE skill_version_id=%s", (vid,)
            )["bundle_root_path"]
            rsl_path = pathlib.Path(__file__).resolve().parents[3] / "scripts" / "runtime_seed_lib.py"
            spec = importlib.util.spec_from_file_location("runtime_seed_lib", str(rsl_path))
            rsl = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = rsl   # @dataclass needs registration before exec_module
            spec.loader.exec_module(rsl)
            resolved = rsl._resolve_existing_dir(brp, storage)               # export side
            self.assertIsNotNone(resolved, "runtime_seed export would miss the snapshot bundle")
            _p, kind, rel = resolved
            self.assertEqual((kind, rel), ("storage", f"skill-bundles/{vid}"))
            target = tmp / "target_storage"                                 # import side
            self.assertEqual(rsl._rebase_storage_path(brp, target), str(target / "skill-bundles" / vid))

    def test_publish_cleans_orphan_snapshot_on_failure(self):
        """A3.S: filesystem snapshot is not rolled back by the DB txn; on a post-snapshot
        DB failure the publish must remove the orphan snapshot dir."""
        from unittest.mock import patch

        import app.core.database as db

        real = db.execute

        def boom(conn, sql, params=None):
            if "UPDATE skill_versions" in sql and "evidence_convergence_json" in sql:  # re-assert (after snapshot)
                raise RuntimeError("boom")
            return real(conn, sql, params)

        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            canon = tmp / "canon"
            shutil.copytree(self.V2_BUNDLE, canon)
            snaps = tmp / "snaps"
            code = f"orph-{uuid.uuid4().hex[:8]}"
            with patch.object(db, "execute", side_effect=boom), self.assertRaises(RuntimeError):
                self.script.publish(
                    self.conn, skill_code=code, skill_name=code,
                    bundle_root=str(canon), snapshot_root=str(snaps), do_commit=False,
                )
            leftover = list(snaps.glob("*")) if snaps.exists() else []
            self.assertEqual(leftover, [], f"orphan snapshot not cleaned: {leftover}")

    def test_default_snapshot_root_is_durable_storage(self):
        """A3.S P1: with no snapshot_root, the snapshot must land under the durable
        storage_root (get_settings().storage_root / skill-bundles), NEVER the repo/worktree
        — else a published version's bundle vanishes when the worktree is cleaned."""
        from app.core.config import get_settings
        from app.core.database import fetch_one

        storage_root = pathlib.Path(get_settings().storage_root)
        code = f"t-ppi-v2-{uuid.uuid4().hex[:8]}"
        res = self.script.publish(self.conn, skill_code=code, skill_name=code, do_commit=False)
        vid = res["version_id"]
        try:
            brp = pathlib.Path(fetch_one(
                self.conn, "SELECT bundle_root_path FROM skill_versions WHERE skill_version_id=%s", (vid,)
            )["bundle_root_path"])
            self.assertEqual(brp, (storage_root / "skill-bundles" / vid).resolve())   # durable
            repo_root = pathlib.Path(__file__).resolve().parents[3]
            self.assertFalse(
                str(brp).startswith(str((repo_root / "storage").resolve())),
                f"snapshot under the ephemeral repo/worktree: {brp}",
            )
        finally:
            shutil.rmtree(storage_root / "skill-bundles" / vid, ignore_errors=True)

    def test_republish_after_edit_creates_distinct_immutable_version(self):
        """A3.6 acceptance: re-publishing after a canonical edit makes a NEW version with its
        own snapshot; the first version's snapshot stays untouched (immutable across publishes)."""
        from app.core.database import fetch_one

        def _brp(vid):
            return pathlib.Path(fetch_one(
                self.conn, "SELECT bundle_root_path FROM skill_versions WHERE skill_version_id=%s", (vid,)
            )["bundle_root_path"])

        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            canon = tmp / "canon"
            shutil.copytree(self.V2_BUNDLE, canon)
            snaps = tmp / "snaps"
            code = f"t-ppi-v2-{uuid.uuid4().hex[:8]}"
            r1 = self.script.publish(self.conn, skill_code=code, skill_name=code,
                                     bundle_root=str(canon), snapshot_root=str(snaps), do_commit=False)
            snap1 = _brp(r1["version_id"])
            md1 = (snap1 / "SKILL.md").read_text(encoding="utf-8")
            (canon / "SKILL.md").write_text(md1 + "\n# EDIT\n", encoding="utf-8")   # edit canonical
            r2 = self.script.publish(self.conn, skill_code=code, skill_name=code,
                                     bundle_root=str(canon), snapshot_root=str(snaps), do_commit=False)
            snap2 = _brp(r2["version_id"])
            self.assertNotEqual(r1["version_id"], r2["version_id"])
            self.assertNotEqual(snap1, snap2)
            self.assertEqual((snap1 / "SKILL.md").read_text(encoding="utf-8"), md1)        # v1 untouched
            self.assertIn("# EDIT", (snap2 / "SKILL.md").read_text(encoding="utf-8"))       # v2 has the edit


class TestPpiV2RuntimeSmokeFlagOff(unittest.TestCase):
    """A2.6-light: real-entry runtime smoke with EVIDENCE_CONVERGENCE_ENABLED=false.

    Asserts ONLY the entry/routing facts — never business output. Under LLM_MOCK_MODE
    the mock LLM (_call_llm_with_tools returns tool_calls=None) makes the tool-runtime
    agent terminate at step 1, so the bundle toolchain (scan/retrieve/validate/assemble)
    never runs and NO result.json is produced. The v1-vs-v2 result.json STRUCTURAL
    EQUIVALENCE gate therefore cannot run under mock and is DEFERRED to A5 (real LLM +
    real prescriptions). This is NOT a complete A2.6 — do not read it as one.

    What this DOES verify (the part mock can prove):
      - v2 registers + publishes and routes through the real run_skill_sync entry to
        deep_agent + tool_runtime_v1 (not downgraded);
      - with the ECL flag OFF, the run injects ZERO ECL-specific output/artifacts
        (output_object_json is null, no convergence/ecl artifact) — the "flag off =
        zero behaviour change" safety claim, checked end-to-end at the real entry.
    """

    SAMPLE = json.dumps(
        {
            "record": {
                "prescription_no": "RX-TEST-001",
                "diagnosis": "反流性食管炎",
                "drugs": [
                    {
                        "drug_name": "奥美拉唑肠溶胶囊",
                        "dose": 20,
                        "dose_unit": "mg",
                        "frequency": "qd",
                        "route": "oral",
                        "duration_days": 14,
                    }
                ],
            }
        },
        ensure_ascii=False,
    )

    @classmethod
    def setUpClass(cls):
        cls.script = _load_publish_script()

    def setUp(self):
        from app.core.config import get_settings
        from app.core.database import get_conn

        s = get_settings()
        if not getattr(s, "deep_agent_tool_runtime_enabled", False):
            self.skipTest("DEEP_AGENT_TOOL_RUNTIME_ENABLED off — tool_runtime routing unavailable")
        if not getattr(s, "llm_mock_mode", False):
            self.skipTest("requires LLM_MOCK_MODE (real-LLM A2.6 is the deferred A5 gate)")
        if getattr(s, "evidence_convergence_enabled", False):
            self.skipTest("A2.6-light verifies flag-OFF behaviour; global ECL flag is ON")
        self._staged_dir = pathlib.Path(s.sandbox_staged_dir)
        self._run_ids: list[str] = []
        self._ctx = get_conn()
        self.conn = self._ctx.__enter__()

    def tearDown(self):
        import shutil

        try:
            self.conn.rollback()  # rolls back DB ONLY — filesystem is cleaned below
        finally:
            self._ctx.__exit__(None, None, None)
        # The run only rolls back the DB, not the filesystem; clean any sandbox dirs by
        # run_id (usually none — the agent dies at step 1 before staging persists).
        for rid in self._run_ids:
            d = self._staged_dir / rid
            if d.exists():
                shutil.rmtree(d, ignore_errors=True)

    def test_flag_off_v2_routes_tool_runtime_with_no_ecl_pollution(self):
        import uuid as _uuid

        from app.core.database import fetch_all, fetch_one
        from app.services.general_task_service import run_skill_sync

        code = f"t-ppi-v2-{_uuid.uuid4().hex[:8]}"
        run_id = str(_uuid.uuid4())
        self._run_ids.append(run_id)
        # snapshot must persist through run_skill_sync (it mounts bundle_root_path), so the
        # publish + run happen inside the tempdir's lifetime.
        with tempfile.TemporaryDirectory() as snap:
            pub = self.script.publish(
                self.conn, skill_code=code, skill_name=code, snapshot_root=snap, do_commit=False
            )
            version = fetch_one(
                self.conn, "SELECT * FROM skill_versions WHERE skill_version_id = %s", (pub["version_id"],)
            )
            result = run_skill_sync(
                self.conn,
                skill_id=pub["skill_id"],
                version=dict(version),
                input_text=f"prescription_json: {self.SAMPLE}",
                lifecycle_enforcement="active_published",
                run_purpose="phasea_smoke",  # neutral (no "ecl") so the marker scan can't self-match
                run_id_override=run_id,
            )

        # entry/routing facts (what mock CAN prove): v2 reaches the deep_agent tool-runtime
        self.assertEqual(result.get("runtime_mode"), "deep_agent")
        self.assertEqual(result.get("execution_protocol"), "tool_runtime_v1")

        run_row = fetch_one(
            self.conn,
            "SELECT status, output_object_json, output_artifacts_json FROM general_runs WHERE run_id = %s",
            (run_id,),
        )
        self.assertEqual(run_row["status"], "success")  # no error from the flag-off path

        # flag OFF → ZERO ECL pollution across output object, artifacts AND events.
        # Markers are the design's distinctive ECL vocabulary; "ecl_" is safe because
        # run_purpose above is neutral, so nothing benign carries it.
        ecl_markers = ("convergence", "evidence_convergence", "ecl_")

        def _has_ecl(text: str) -> bool:
            low = (text or "").lower()
            return any(m in low for m in ecl_markers)

        self.assertIsNone(run_row["output_object_json"], "flag OFF must inject no ECL output object")
        artifacts = json.loads(run_row["output_artifacts_json"] or "[]")
        self.assertFalse(
            any(_has_ecl(str(a)) for a in artifacts),
            "flag OFF must inject no ECL-specific artifacts",
        )
        # event pollution: a real run DOES emit lifecycle events; assert none is ECL-named
        # (event_type / status / label / detail / payload_json all ECL-free).
        events = fetch_all(
            self.conn,
            """SELECT event_type, status, label, detail, payload_json
               FROM general_run_events WHERE run_id = %s ORDER BY seq""",
            (run_id,),
        )
        self.assertTrue(events, "expected lifecycle events from a real run (else the check is vacuous)")
        for ev in events:
            blob = " ".join(
                str(ev.get(k) or "")
                for k in ("event_type", "status", "label", "detail", "payload_json")
            )
            self.assertFalse(_has_ecl(blob), f"flag OFF emitted an ECL-specific event: {ev.get('event_type')}")
        # NOTE: result.json business content + v1≡v2 structural equivalence are intentionally
        # NOT asserted here — mock cannot produce result.json (see class docstring; A5 gate).


if __name__ == "__main__":
    unittest.main()
