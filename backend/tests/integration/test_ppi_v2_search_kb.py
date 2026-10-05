"""A3.4: search-kb (Python full-table substring, opaque leads) + resolve-lead.

Subprocess-runs the real bundle tool against the real KB. search-kb uses LIKE-style Python
substring matching with CJK bigram tokenization (FTS5 was empirically vetoed for Chinese
2-char terms, plan §"实测否决 R14"); leads are opaque (no real ref_id) and must be resolved
via resolve-lead, which stamps provenance.channel=search_kb_resolved.
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import unittest

BUNDLE = (pathlib.Path(__file__).resolve().parents[3] / "storage/skill-templates/ppi-single-agentic-v2")
TOOLS = BUNDLE / "scripts" / "ppi_review_tools.py"


class TestSearchKbLike(unittest.TestCase):
    def _run(self, *args, ok=True, timeout=30):
        out = subprocess.run(
            [sys.executable, str(TOOLS), *args], capture_output=True, text=True, timeout=timeout
        )
        if ok:
            self.assertEqual(out.returncode, 0, out.stderr)
        return out

    def test_pinned_angle_terms_recall(self):
        # all five have REAL semantic evidence in the KB (重复/duplicate-therapy deliberately
        # excluded — the KB has none; search-kb 重复用药 only hits pharmacokinetic false positives)
        for term in ("肠溶", "禁忌", "老年", "适应症", "相互作用"):
            res = json.loads(self._run("search-kb", "--query", term, "--limit", "5").stdout)
            self.assertTrue(res["leads"], f"no lead for {term}")
            for lead in res["leads"]:
                self.assertEqual(lead["channel"], "search_kb_lead")
                self.assertTrue(lead["lead_id"].startswith("lead:"))
                self.assertNotIn("ref_id", lead)        # opaque — real ref_id not leaked
                self.assertNotIn("quote_text", lead)     # a lead is not citable evidence

    def test_natural_phrases_recall(self):
        for phrase in ("老年禁忌", "反流性食管炎禁忌", "PPI相互作用"):
            res = json.loads(self._run("search-kb", "--query", phrase, "--limit", "5").stdout)
            self.assertTrue(res["leads"], f"natural phrase {phrase} recalled nothing")

    def test_long_query_keeps_tail_intent(self):
        # tail intent = 相互作用 (real DDI evidence — not a false positive like 重复用药)
        q = "处方里有奥美拉唑和氯吡格雷两个药需要核对相互作用"
        res = {l["lead_id"] for l in json.loads(self._run("search-kb", "--query", q, "--limit", "10").stdout)["leads"]}
        direct = {l["lead_id"] for l in json.loads(self._run("search-kb", "--query", "相互作用", "--limit", "10").stdout)["leads"]}
        self.assertTrue(res and direct and (res & direct), "tail intent 相互作用 dropped from long query")

    def test_top_lead_ranking_is_relevant(self):
        # ranking quality: a DDI query's top lead resolves to ddi_interaction evidence
        top = json.loads(self._run("search-kb", "--query", "相互作用", "--limit", "1").stdout)["leads"][0]
        ev = json.loads(self._run("resolve-lead", "--lead-id", top["lead_id"]).stdout)["resolved"]
        self.assertEqual(ev["owner_type"], "ddi_interaction", "top lead drifted off the DDI query")

    def test_never_crashes_on_pathological_query(self):
        huge = "奥美拉唑肠溶胶囊反流性食管炎老年禁忌相互作用" * 200
        for q in ["奥美拉唑/肠溶", "反流\"食管", "%_\\", "*", "", huge]:
            res = json.loads(self._run("search-kb", "--query", q, "--limit", "10", timeout=30).stdout)
            self.assertIn("leads", res)
            self.assertLessEqual(len(res["leads"]), 10)   # count bounded

    def test_lead_id_unique_full_table(self):
        import hashlib
        import sqlite3

        refs = [
            r[0] for r in sqlite3.connect(str(BUNDLE / "references" / "ppi_distilled_kb.sqlite"))
            .execute("SELECT ref_id FROM evidence_refs")
        ]
        ids = ["lead:" + hashlib.sha256(r.encode("utf-8")).hexdigest()[:32] for r in refs]
        self.assertEqual(len(ids), len(set(ids)), "lead_id collision over full evidence_refs")

    def test_resolve_lead_stamps_resolved(self):
        lead = json.loads(self._run("search-kb", "--query", "适应症", "--limit", "1").stdout)["leads"][0]
        ev = json.loads(self._run("resolve-lead", "--lead-id", lead["lead_id"]).stdout)["resolved"]
        self.assertEqual(ev["provenance"]["channel"], "search_kb_resolved")
        self.assertEqual(ev["provenance"]["resolved_from_lead_id"], lead["lead_id"])
        self.assertTrue(ev["doc_title"] and ev["quote_text"])   # real citable evidence

    def test_resolve_rejects_unknown(self):
        self.assertNotEqual(
            self._run("resolve-lead", "--lead-id", "lead:" + "0" * 32, ok=False).returncode, 0
        )

    def test_validate_rejects_unresolved_lead_evidence(self):
        """A3 (P2): the bundle self-check rejects a raw, unresolved 翻书 lead dumped as evidence —
        whether the lead marker is nested (provenance.channel) OR top-level (channel / lead_id, the
        realistic LLM mis-copy). The 'proven via resolve/tool trace' hard gate is A4/G6."""
        import tempfile

        validate_py = BUNDLE / "scripts" / "validate_result.py"

        def _result(evidence_extra):
            ev = {"source_type": "drug_label_kb_distillation", "doc_title": "X.pdf", "quote_text": "原文"}
            ev.update(evidence_extra)   # format-complete evidence, but tainted as a lead
            return {
                "schema_version": "ppi_single_agentic_findings_v1",
                "records": [{"record_id": "RX1", "findings": [{
                    "finding_id": "f1", "dimension": "ddi", "status": "needs_review",
                    "conclusion": "c", "reasoning": "r", "evidence": [ev],
                }]}],
            }

        for extra in (
            {"provenance": {"channel": "search_kb_lead", "ref_id": "r1"}},   # nested
            {"channel": "search_kb_lead", "lead_id": "lead:abc"},            # top-level (LLM mis-copy)
            {"lead_id": "lead:abc"},                                          # stray lead_id
        ):
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as tmp:
                p = pathlib.Path(tmp) / "result.json"
                p.write_text(json.dumps(_result(extra), ensure_ascii=False), encoding="utf-8")
                out = subprocess.run(
                    [sys.executable, str(validate_py), "--input", str(p)], capture_output=True, text=True
                )
                self.assertNotEqual(out.returncode, 0, f"validator passed a lead bypass {extra}: {out.stdout}")
                self.assertIn("search_kb_lead", out.stdout)

    @unittest.skipUnless(os.getenv("PPI_V2_SANDBOX_INTEGRATION") == "1",
                         "real sandbox image smoke requires PPI_V2_SANDBOX_INTEGRATION=1 and an available Docker daemon/image")
    def test_search_kb_runs_inside_sandbox_image(self):
        """A3.5: search-kb must run inside the real runtime image (skill-runtime:latest).
        Python substring needs no FTS5, so this is expected to pass on any sqlite — the smoke
        guards against the tool depending on something absent in the image."""
        mount = str(BUNDLE.resolve())
        for q in ("肠溶", "PPI相互作用"):
            out = subprocess.run(
                ["docker", "run", "--rm", "-v", f"{mount}:/skill:ro", "skill-runtime:latest",
                 "python", "/skill/scripts/ppi_review_tools.py", "search-kb",
                 "--query", q, "--limit", "3", "--db", "/skill/references/ppi_distilled_kb.sqlite"],
                capture_output=True, text=True, timeout=180,
            )
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("search_kb_lead", out.stdout)


if __name__ == "__main__":
    unittest.main()
