"""A4a: G1-G6 deterministic evidence gate (run_evidence_gate).

Pure-function gate: no LLM, no sandbox. A temp sqlite stands in for the distilled
KB. Verifies each gate (source-backed G1, verbatim G2, ref-id/exists/fields G3,
owner-type family G4, span-in-quote G5, unresolved-lead strip G6), the execution
order (ref_id before quote so a missing ref_id reports G3 not G2), the P1-1
regression (an `indication` finding citing dose_regimen evidence is NOT blocked),
and the parse-level / kb-path fail-closed → EvidenceConvergenceInputError.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path


def _build_kb(path: str) -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        """CREATE TABLE evidence_refs (
            ref_id TEXT, doc_title TEXT, page_no INTEGER, paragraph_id TEXT,
            section TEXT, quote_text TEXT, source_chunk_id TEXT, source_type TEXT,
            retrieval_score REAL, owner_type TEXT, owner_id TEXT)"""
    )
    rows = [
        # ref_id, doc_title, quote_text, owner_type
        ("r-dose", "泮托拉唑说明书", "适应症为胃溃疡、十二指肠溃疡。", "dose_regimen"),
        ("r-cond", "条件适应证", "幽门螺杆菌阳性时联合抗生素。", "conditional_indication"),
        ("r-ddi", "相互作用", "与氯吡格雷合用降低其抗血小板疗效。", "ddi_interaction"),
        ("r-admin", "给药约束", "静脉滴注时间不少于15分钟。", "administration_constraint"),
    ]
    for ref_id, title, quote, owner in rows:
        conn.execute(
            "INSERT INTO evidence_refs (ref_id, doc_title, quote_text, owner_type, owner_id) "
            "VALUES (?,?,?,?,?)",
            (ref_id, title, quote, owner, "o1"),
        )
    conn.commit()
    conn.close()


def _ev(ref_id=None, doc_title=None, quote_text=None, **extra):
    d = {"source_type": "kb"}
    if doc_title is not None:
        d["doc_title"] = doc_title
    if quote_text is not None:
        d["quote_text"] = quote_text
    if ref_id is not None:
        d["ref_id"] = ref_id
    d.update(extra)
    return d


def _finding(dimension, status, evidence, finding_id="f1"):
    return {
        "finding_id": finding_id,
        "dimension": dimension,
        "status": status,
        "conclusion": "c",
        "reasoning": "r",
        "evidence": evidence,
    }


def _result(findings):
    return {
        "schema_version": "ppi_single_agentic_findings_v1",
        "records": [{"record_id": "rx1", "findings": findings}],
    }


class TestEvidenceGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ecl-gate-")
        self.bundle_root = self.tmp
        refs_dir = Path(self.tmp) / "references"
        refs_dir.mkdir(parents=True, exist_ok=True)
        self.kb_rel = "references/test_kb.sqlite"
        _build_kb(str(refs_dir / "test_kb.sqlite"))
        self.cfg = {"enabled": True, "kb_ref": self.kb_rel}

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _gate(self, findings):
        from app.services.evidence_convergence_service import run_evidence_gate
        return run_evidence_gate(_result(findings), self.cfg, bundle_root_path=self.bundle_root)

    def _status(self, out, idx=0):
        return out["converged"]["records"][0]["findings"][idx]["status"]

    def _reason(self, out, idx=0):
        return out["converged"]["records"][0]["findings"][idx].get("gate_reason")

    def _stripped_reasons(self, out, idx=0):
        # A6: the specific G2/G3/G4/G5 reason now lives at the evidence level
        f = out["converged"]["records"][0]["findings"][idx]
        return [s["reason"] for s in (f.get("evidence_convergence") or {}).get("stripped_evidence") or []]

    # ── G1 ──────────────────────────────────────────────────────────
    def test_g1_reasonable_without_source_backed_downgraded(self):
        # A6: table_cell only → never attempted a KB citation → reasonable is "unverified",
        # downgraded to insufficient_info (NOT blocked — it asserts no problem).
        out = self._gate([_finding("ddi", "reasonable", [_ev(quote_text="x", source_type="table_cell")])])
        self.assertEqual(self._status(out), "insufficient_info")
        self.assertEqual(self._reason(out), "G1_downgraded_unverified")

    def test_g1_needs_review_with_valid_kb_kept(self):
        out = self._gate([_finding("ddi", "needs_review",
                                   [_ev("r-ddi", "相互作用", "与氯吡格雷合用降低其抗血小板疗效。")])])
        self.assertEqual(self._status(out), "needs_review")

    def test_insufficient_info_without_evidence_not_blocked(self):
        out = self._gate([_finding("ddi", "insufficient_info", [])])
        self.assertEqual(self._status(out), "insufficient_info")

    # ── G2 ──────────────────────────────────────────────────────────
    def test_g2_quote_not_in_kb_stripped_then_blocked(self):
        # A6: bad quote stripped (G2 at evidence level); unreasonable with no surviving
        # source-backed → blocked as invalid_citation (it cited something, but it was bad).
        out = self._gate([_finding("ddi", "unreasonable",
                                   [_ev("r-ddi", "相互作用", "这句话不在知识库里。")])])
        self.assertEqual(self._status(out), "blocked")
        self.assertEqual(self._reason(out), "invalid_citation")
        self.assertIn("G2_quote_mismatch", self._stripped_reasons(out))

    def test_g2_fullwidth_and_table_glyph_normalized_match(self):
        # same text but with full-width space + a table pipe → must still match
        noisy = "与氯吡格雷　合用｜降低其抗血小板疗效。"
        out = self._gate([_finding("ddi", "needs_review", [_ev("r-ddi", "相互作用", noisy)])])
        self.assertEqual(self._status(out), "needs_review")

    # ── G3 ──────────────────────────────────────────────────────────
    def test_g3_missing_ref_id_stripped_before_g2(self):
        # source-backed shape (title+quote) but NO ref_id → stripped with G3 (not G2);
        # had a citation attempt → blocked invalid_citation (A6).
        out = self._gate([_finding("ddi", "reasonable",
                                   [_ev(None, "相互作用", "随便一句和ref无关的话")])])
        self.assertEqual(self._status(out), "blocked")
        self.assertEqual(self._reason(out), "invalid_citation")
        self.assertIn("G3_ref_id_missing", self._stripped_reasons(out))

    def test_g3_ref_id_in_provenance_ok(self):
        ev = _ev(None, "相互作用", "与氯吡格雷合用降低其抗血小板疗效。",
                 provenance={"channel": "search_kb_resolved", "ref_id": "r-ddi"})
        out = self._gate([_finding("ddi", "needs_review", [ev])])
        self.assertEqual(self._status(out), "needs_review")

    def test_g3_ref_not_found_stripped_then_blocked(self):
        out = self._gate([_finding("ddi", "reasonable",
                                   [_ev("r-nope", "相互作用", "与氯吡格雷合用降低其抗血小板疗效。")])])
        self.assertEqual(self._status(out), "blocked")
        self.assertEqual(self._reason(out), "invalid_citation")
        self.assertIn("G3_ref_not_found", self._stripped_reasons(out))

    def test_g3_doc_title_mismatch_stripped_then_blocked(self):
        out = self._gate([_finding("ddi", "reasonable",
                                   [_ev("r-ddi", "伪造的标题", "与氯吡格雷合用降低其抗血小板疗效。")])])
        self.assertEqual(self._status(out), "blocked")
        self.assertEqual(self._reason(out), "invalid_citation")
        self.assertIn("G3_ref_field_mismatch", self._stripped_reasons(out))

    # ── G4 family (P1-1) ─────────────────────────────────────────────
    def test_g4_ddi_citing_dose_regimen_stripped_then_blocked(self):
        out = self._gate([_finding("ddi", "reasonable",
                                   [_ev("r-dose", "泮托拉唑说明书", "适应症为胃溃疡、十二指肠溃疡。")])])
        self.assertEqual(self._status(out), "blocked")
        self.assertEqual(self._reason(out), "invalid_citation")
        self.assertIn("G4_family_mismatch", self._stripped_reasons(out))

    def test_g4_indication_citing_dose_regimen_NOT_blocked(self):
        # P1-1 regression: indication evidence legitimately uses dose_regimen owner
        out = self._gate([_finding("indication", "needs_review",
                                   [_ev("r-dose", "泮托拉唑说明书", "适应症为胃溃疡、十二指肠溃疡。")])])
        self.assertEqual(self._status(out), "needs_review")

    def test_g4_indication_citing_conditional_NOT_blocked(self):
        out = self._gate([_finding("indication", "needs_review",
                                   [_ev("r-cond", "条件适应证", "幽门螺杆菌阳性时联合抗生素。")])])
        self.assertEqual(self._status(out), "needs_review")

    def test_g4_skipped_dimension_not_blocked(self):
        # duplicate_therapy has no clean owner mapping → G4 skipped
        out = self._gate([_finding("duplicate_therapy", "needs_review",
                                   [_ev("r-ddi", "相互作用", "与氯吡格雷合用降低其抗血小板疗效。")])])
        self.assertEqual(self._status(out), "needs_review")

    # ── G5 ──────────────────────────────────────────────────────────
    def test_g5_span_not_in_quote_stripped_then_blocked(self):
        ev = _ev("r-ddi", "相互作用", "与氯吡格雷合用降低其抗血小板疗效。",
                 support_quote_span="完全不在引文里的片段")
        out = self._gate([_finding("ddi", "reasonable", [ev])])
        self.assertEqual(self._status(out), "blocked")
        self.assertEqual(self._reason(out), "invalid_citation")
        self.assertIn("G5_span_not_in_quote", self._stripped_reasons(out))

    # ── G6 ──────────────────────────────────────────────────────────
    def test_g6_unresolved_lead_stripped_then_downgrade(self):
        # a top-level lead marker → stripped by G6 → no source-backed attempt remains →
        # A6: reasonable downgraded to insufficient_info (not blocked).
        lead = {"channel": "search_kb_lead", "lead_id": "lead:abc", "doc_title": "x",
                "quote_text": "y", "source_type": "kb"}
        out = self._gate([_finding("ddi", "reasonable", [lead])])
        self.assertEqual(self._status(out), "insufficient_info")
        self.assertEqual(self._reason(out), "G1_downgraded_unverified")

    def test_g6_lead_plus_valid_evidence_keeps_finding_and_strips_lead(self):
        lead = {"channel": "search_kb_lead", "lead_id": "lead:abc", "source_type": "kb"}
        good = _ev("r-ddi", "相互作用", "与氯吡格雷合用降低其抗血小板疗效。")
        out = self._gate([_finding("ddi", "needs_review", [lead, good])])
        self.assertEqual(self._status(out), "needs_review")
        # P2-1: the unresolved lead must be STRIPPED from the delivered evidence
        ev = out["converged"]["records"][0]["findings"][0]["evidence"]
        self.assertEqual(len(ev), 1)
        self.assertNotIn("lead_id", ev[0])
        self.assertNotEqual(ev[0].get("channel"), "search_kb_lead")

    # ── gate_trace ───────────────────────────────────────────────────
    def test_gate_trace_shape(self):
        out = self._gate([_finding("ddi", "reasonable",
                                   [_ev(quote_text="x", source_type="table_cell")])])
        gt = out["gate_trace"]
        self.assertEqual(gt["checked"], 1)
        self.assertEqual(gt["blocked"], 0)            # A6: reasonable+no-citation downgrades, not blocks
        self.assertEqual(gt["downgraded"], 1)
        self.assertEqual(gt["g4_granularity"], "coarse_family")
        self.assertIn("G1_downgraded_unverified", gt["by_reason"])

    # ── parse-level / kb-path fail-closed ────────────────────────────
    def test_missing_schema_version_raises(self):
        from app.services.evidence_convergence_service import run_evidence_gate
        from app.services.general_agent_runtime_service import EvidenceConvergenceInputError
        with self.assertRaises(EvidenceConvergenceInputError):
            run_evidence_gate({"records": []}, self.cfg, bundle_root_path=self.bundle_root)

    def test_kb_ref_absolute_path_raises(self):
        from app.services.evidence_convergence_service import run_evidence_gate
        from app.services.general_agent_runtime_service import EvidenceConvergenceInputError
        with self.assertRaises(EvidenceConvergenceInputError):
            run_evidence_gate(_result([]), {"kb_ref": "/etc/passwd"}, bundle_root_path=self.bundle_root)

    def test_kb_ref_traversal_raises(self):
        from app.services.evidence_convergence_service import run_evidence_gate
        from app.services.general_agent_runtime_service import EvidenceConvergenceInputError
        with self.assertRaises(EvidenceConvergenceInputError):
            run_evidence_gate(_result([]), {"kb_ref": "../../etc/passwd"}, bundle_root_path=self.bundle_root)

    def test_kb_file_missing_raises(self):
        from app.services.evidence_convergence_service import run_evidence_gate
        from app.services.general_agent_runtime_service import EvidenceConvergenceInputError
        with self.assertRaises(EvidenceConvergenceInputError):
            run_evidence_gate(_result([]), {"kb_ref": "references/nope.sqlite"},
                              bundle_root_path=self.bundle_root)

    def test_kb_bad_schema_raises_input_error_not_execution(self):
        # Codex P2: a present-but-wrong-schema KB is a bad ECL input, not a runtime
        # execution error — must surface as EvidenceConvergenceInputError.
        import sqlite3
        from app.services.evidence_convergence_service import run_evidence_gate
        from app.services.general_agent_runtime_service import EvidenceConvergenceInputError
        bad = Path(self.tmp) / "references" / "bad_kb.sqlite"
        conn = sqlite3.connect(str(bad))
        conn.execute("CREATE TABLE wrong_table (x TEXT)")  # no evidence_refs table
        conn.commit()
        conn.close()
        with self.assertRaises(EvidenceConvergenceInputError):
            run_evidence_gate(_result([]), {"kb_ref": "references/bad_kb.sqlite"},
                              bundle_root_path=self.bundle_root)


class _MockSession:
    """Minimal sandbox-session double for the ECL finalize hook + reader."""

    def __init__(self, result_text: str, *, truncate_at: int | None = None):
        self._full = result_text
        self._truncate_at = truncate_at
        self.written: dict[str, str] = {}
        self.copy_calls = 0

    def read_text_file(self, path, max_chars=12000, offset=0):
        if path != "/output/result.json":
            return (False, "missing")
        text = self._full
        # simulate the real sandbox cap: hand back at most max_chars (and, when
        # configured, a hard truncation that breaks JSON to force the fallback)
        cap = min(max_chars, self._truncate_at) if self._truncate_at else max_chars
        return (True, text[:cap])

    def write_text_file(self, path, content):
        self.written[path] = content
        return (True, "")

    def copy_from_runtime(self, path, host_path):
        self.copy_calls += 1
        Path(host_path).write_text(self._full, encoding="utf-8")
        return True


class TestEclFinalizeHook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ecl-hook-")
        self.bundle_root = self.tmp
        refs_dir = Path(self.tmp) / "references"
        refs_dir.mkdir(parents=True, exist_ok=True)
        _build_kb(str(refs_dir / "test_kb.sqlite"))
        self.cfg = {"enabled": True, "kb_ref": "references/test_kb.sqlite"}

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_hook_gates_and_rewrites_result(self):
        import json as _json
        from app.services.deep_agent_tool_runtime_service import _finalize_evidence_convergence

        # ddi finding citing dose_regimen evidence → G4 cross-family → blocked
        bad = _finding("ddi", "reasonable",
                       [_ev("r-dose", "泮托拉唑说明书", "适应症为胃溃疡、十二指肠溃疡。")], finding_id="bad")
        good = _finding("indication", "needs_review",
                        [_ev("r-dose", "泮托拉唑说明书", "适应症为胃溃疡、十二指肠溃疡。")], finding_id="good")
        session = _MockSession(_json.dumps(_result([bad, good]), ensure_ascii=False))

        out = _finalize_evidence_convergence(
            session=session, evidence_convergence=self.cfg,
            bundle_root_path=self.bundle_root, run_id="r-hook-test", emit=lambda *a, **k: None,
        )
        findings = out["output_object"]["records"][0]["findings"]
        self.assertEqual(findings[0]["status"], "blocked")          # ddi cross-family citation stripped
        self.assertEqual(findings[0]["gate_reason"], "invalid_citation")  # A6: bad citation → invalid_citation
        self.assertIn("G4_family_mismatch",
                      (findings[0].get("evidence_convergence") or {}).get("stripped_evidence", [{}])[0].get("reason", ""))
        self.assertEqual(findings[1]["status"], "needs_review")     # indication kept (verifier no-op in mock)
        self.assertEqual(out["convergence_trace"]["gate"]["blocked"], 1)
        self.assertIn("verifier", out["convergence_trace"])
        self.assertIn("caps_applied", out["convergence_trace"])
        # result.json was rewritten in place with the converged object
        self.assertIn("/output/result.json", session.written)
        rewritten = _json.loads(session.written["/output/result.json"])
        self.assertEqual(rewritten["records"][0]["findings"][0]["status"], "blocked")

    def test_reader_recovers_truncated_result_via_copy_fallback(self):
        import json as _json
        from app.services.deep_agent_tool_runtime_service import _read_ecl_runtime_json

        big = _result([_finding("indication", "needs_review",
                                [_ev("r-dose", "泮托拉唑说明书", "适应症为胃溃疡、十二指肠溃疡。")])])
        text = _json.dumps(big, ensure_ascii=False)
        # inline read hands back a hard-truncated (invalid JSON) prefix → fallback path
        session = _MockSession(text, truncate_at=20)
        parsed = _read_ecl_runtime_json(session, "/output/result.json")
        self.assertEqual(parsed["schema_version"], "ppi_single_agentic_findings_v1")
        self.assertEqual(session.copy_calls, 1)

    def test_reader_missing_file_raises(self):
        from app.services.deep_agent_tool_runtime_service import _read_ecl_runtime_json
        from app.services.general_agent_runtime_service import EvidenceConvergenceInputError

        class _Empty:
            def read_text_file(self, path, max_chars=12000, offset=0):
                return (False, "no such file")

        with self.assertRaises(EvidenceConvergenceInputError):
            _read_ecl_runtime_json(_Empty(), "/output/result.json")


if __name__ == "__main__":
    unittest.main()
