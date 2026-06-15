"""A4c: independent re-reader (verifier) over gate survivors.

Pure unit test — no KB, no sandbox. The LLM is patched. Covers: routing
(task_name=evidence_verifier + model_override + explicit general_run
source_context), only降不升 (accept keeps; related_only/unrelated strips), strip →
re-run G1 → blocked (never insufficient_info, P1-2/P2-2), fail-closed
(timeout/empty/parse → verifier_unavailable), global budget (per-call timeout
clamped to remaining; exhausted → verifier_budget_exceeded, P1-2/P1-5), cap
(beyond max_findings → verifier_cap_exceeded, P1-3), mock no-op, and that
gate-blocked findings are not re-verified.
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch


def _ev(ref="r1", title="说明书", quote="原文片段"):
    return {"source_type": "kb", "doc_title": title, "quote_text": quote, "ref_id": ref}


def _finding(fid, status="needs_review", evidence=None, gate_reason=None):
    f = {"finding_id": fid, "dimension": "ddi", "status": status,
         "conclusion": "c", "reasoning": "r", "evidence": evidence if evidence is not None else [_ev()]}
    if gate_reason:
        f["gate_reason"] = gate_reason
    return f


def _converged(findings):
    return {"schema_version": "ppi_single_agentic_findings_v1",
            "records": [{"record_id": "rx1", "findings": findings}]}


def _resp(verdict_json):
    return {"choices": [{"message": {"content": verdict_json}}]}


class TestEvidenceVerifier(unittest.TestCase):
    def _run(self, converged, *, mock=False, post=None, resolve="VERIFIER-MODEL",
             monotonic=None, ecl_config=None):
        from app.services import evidence_convergence_service as ecs

        cfg = ecl_config or {"verifier": {"timeout_s": 60, "max_total_timeout_s": 180,
                                          "max_findings": 20, "max_evidence_snippets": 8}}
        patches = [
            patch("app.core.config.get_settings", return_value=SimpleNamespace(llm_mock_mode=mock)),
            patch("app.llm.model_router.resolve_task_model", return_value=resolve),
        ]
        if post is not None:
            patches.append(patch("app.llm.registry_runtime.post_chat_completion", post))
        for p in patches:
            p.start()
        try:
            kw = {"run_id": "run-xyz"}
            if monotonic is not None:
                kw["monotonic"] = monotonic
            return ecs.run_evidence_verifier(converged, cfg, **kw)
        finally:
            for p in reversed(patches):
                p.stop()

    def _status(self, converged, idx=0):
        return converged["records"][0]["findings"][idx]["status"]

    def _reason(self, converged, idx=0):
        return converged["records"][0]["findings"][idx].get("gate_reason")

    # ── routing ──────────────────────────────────────────────────────
    def test_routing_passes_task_model_and_source_context(self):
        from unittest.mock import MagicMock
        post = MagicMock(return_value=_resp('{"evidence":[{"support_strength":"direct"}]}'))
        conv = _converged([_finding("f1")])
        self._run(conv, mock=False, post=post)
        self.assertTrue(post.called)
        kwargs = post.call_args.kwargs
        self.assertEqual(kwargs["task_name"], "evidence_verifier")
        self.assertEqual(kwargs["model_override"], "VERIFIER-MODEL")
        self.assertEqual(kwargs["source_context"],
                         {"source_kind": "general_run", "source_id": "run-xyz", "general_run_id": "run-xyz"})
        self.assertEqual(kwargs["max_attempts"], 1)   # P1-3: no retries → hard budget

    # ── verdict validation: unjudged ⇒ fail-closed, NOT direct (Codex P1) ────────
    def test_empty_verdict_fails_closed(self):
        from unittest.mock import MagicMock
        post = MagicMock(return_value=_resp('{"evidence":[]}'))
        conv = _converged([_finding("f1", status="reasonable")])
        self._run(conv, mock=False, post=post)
        self.assertEqual(self._status(conv), "blocked")
        self.assertEqual(self._reason(conv), "verifier_unavailable")

    def test_short_verdict_fails_closed(self):
        from unittest.mock import MagicMock
        # two evidence, only one verdict entry → length mismatch → fail-closed
        post = MagicMock(return_value=_resp('{"evidence":[{"support_strength":"direct"}]}'))
        conv = _converged([_finding("f1", status="reasonable", evidence=[_ev("r1"), _ev("r2")])])
        self._run(conv, mock=False, post=post)
        self.assertEqual(self._status(conv), "blocked")
        self.assertEqual(self._reason(conv), "verifier_unavailable")

    def test_unknown_strength_fails_closed(self):
        from unittest.mock import MagicMock
        post = MagicMock(return_value=_resp('{"evidence":[{"support_strength":"totally_made_up"}]}'))
        conv = _converged([_finding("f1", status="reasonable")])
        self._run(conv, mock=False, post=post)
        self.assertEqual(self._status(conv), "blocked")
        self.assertEqual(self._reason(conv), "verifier_unavailable")

    # ── only降不升 + strip → re-run G1 ───────────────────────────────
    def test_unrelated_strips_then_g1_blocks(self):
        from unittest.mock import MagicMock
        post = MagicMock(return_value=_resp('{"evidence":[{"support_strength":"unrelated"}]}'))
        conv = _converged([_finding("f1", status="needs_review")])
        self._run(conv, mock=False, post=post)
        self.assertEqual(self._status(conv), "blocked")           # NOT insufficient_info
        self.assertEqual(self._reason(conv), "G1_no_source_backed")

    def test_accept_keeps_and_sets_support_strength(self):
        from unittest.mock import MagicMock
        post = MagicMock(return_value=_resp('{"evidence":[{"support_strength":"direct"}]}'))
        conv = _converged([_finding("f1", status="needs_review")])
        out = self._run(conv, mock=False, post=post)
        self.assertEqual(self._status(conv), "needs_review")
        self.assertEqual(conv["records"][0]["findings"][0]["evidence"][0]["support_strength"], "direct")
        self.assertEqual(out["trace"]["checked"], 1)

    def test_partial_strip_keeps_finding_with_remaining_evidence(self):
        from unittest.mock import MagicMock
        post = MagicMock(return_value=_resp(
            '{"evidence":[{"support_strength":"direct"},{"support_strength":"unrelated"}]}'))
        conv = _converged([_finding("f1", status="needs_review", evidence=[_ev("r1"), _ev("r2")])])
        out = self._run(conv, mock=False, post=post)
        self.assertEqual(self._status(conv), "needs_review")      # one survives
        self.assertEqual(len(conv["records"][0]["findings"][0]["evidence"]), 1)
        self.assertEqual(out["trace"]["stripped"], 1)
        # P2-2: a stripped-but-kept finding counts as degraded; summary must reflect it
        self.assertEqual(out["trace"]["degraded"], 1)
        from app.services.evidence_convergence_service import build_ecl_summary
        summary = build_ecl_summary(conv, out["trace"])
        self.assertEqual(summary["degraded_count"], 1)
        self.assertEqual(summary["blocked_count"], 0)            # not blocked, but degraded

    # ── fail-closed ──────────────────────────────────────────────────
    def test_timeout_fails_closed(self):
        from unittest.mock import MagicMock
        post = MagicMock(side_effect=TimeoutError("slow"))
        conv = _converged([_finding("f1", status="reasonable")])
        self._run(conv, mock=False, post=post)
        self.assertEqual(self._status(conv), "blocked")
        self.assertEqual(self._reason(conv), "verifier_unavailable")

    def test_empty_response_fails_closed(self):
        from unittest.mock import MagicMock
        post = MagicMock(return_value=_resp(""))
        conv = _converged([_finding("f1", status="reasonable")])
        self._run(conv, mock=False, post=post)
        self.assertEqual(self._reason(conv), "verifier_unavailable")

    def test_bad_json_fails_closed(self):
        from unittest.mock import MagicMock
        post = MagicMock(return_value=_resp("not json{"))
        conv = _converged([_finding("f1", status="reasonable")])
        self._run(conv, mock=False, post=post)
        self.assertEqual(self._reason(conv), "verifier_unavailable")

    # ── global budget ────────────────────────────────────────────────
    def test_budget_exhausted_blocks_remaining(self):
        from unittest.mock import MagicMock
        post = MagicMock(return_value=_resp('{"evidence":[{"support_strength":"direct"}]}'))
        # clock: start=0, f1 check=0 (ok), f2 check=200 (>180 budget) → f2 blocked
        ticks = iter([0.0, 0.0, 200.0])
        conv = _converged([_finding("f1"), _finding("f2")])
        out = self._run(conv, mock=False, post=post, monotonic=lambda: next(ticks))
        self.assertEqual(self._status(conv, 0), "needs_review")
        self.assertEqual(self._status(conv, 1), "blocked")
        self.assertEqual(self._reason(conv, 1), "verifier_budget_exceeded")
        self.assertTrue(out["caps"]["verifier_budget_exceeded"])

    def test_per_call_timeout_clamped_to_remaining(self):
        from unittest.mock import MagicMock
        post = MagicMock(return_value=_resp('{"evidence":[{"support_strength":"direct"}]}'))
        # start=0, f1 check=179.5 → remaining=0.5 → timeout clamped to 0.5 (not 60)
        ticks = iter([0.0, 179.5])
        conv = _converged([_finding("f1")])
        self._run(conv, mock=False, post=post, monotonic=lambda: next(ticks))
        self.assertAlmostEqual(post.call_args.kwargs["timeout"], 0.5, places=3)

    # ── cap ──────────────────────────────────────────────────────────
    def test_max_findings_cap_blocks_overflow(self):
        from unittest.mock import MagicMock
        post = MagicMock(return_value=_resp('{"evidence":[{"support_strength":"direct"}]}'))
        cfg = {"verifier": {"timeout_s": 60, "max_total_timeout_s": 180, "max_findings": 1, "max_evidence_snippets": 8}}
        conv = _converged([_finding("f1"), _finding("f2")])
        out = self._run(conv, mock=False, post=post, ecl_config=cfg)
        self.assertEqual(self._status(conv, 0), "needs_review")
        self.assertEqual(self._status(conv, 1), "blocked")
        self.assertEqual(self._reason(conv, 1), "verifier_cap_exceeded")
        self.assertEqual(out["caps"]["verifier_cap_exceeded"], 1)

    # ── snippet-cap truncation is reported as degraded (Codex P2) ─────
    def test_snippet_cap_truncation_counts_as_degraded(self):
        cfg = {"verifier": {"timeout_s": 60, "max_total_timeout_s": 180,
                            "max_findings": 20, "max_evidence_snippets": 8}}
        ev9 = [_ev(f"r{i}") for i in range(9)]   # 9 source-backed → 1 over the cap
        conv = _converged([_finding("f1", status="needs_review", evidence=ev9)])
        out = self._run(conv, mock=True, ecl_config=cfg)
        self.assertEqual(len(conv["records"][0]["findings"][0]["evidence"]), 8)
        self.assertEqual(out["caps"]["evidence_snippets_truncated"], 1)
        self.assertGreaterEqual(out["trace"]["stripped"], 1)
        self.assertEqual(out["trace"]["degraded"], 1)
        from app.services.evidence_convergence_service import build_ecl_summary
        self.assertEqual(build_ecl_summary(conv, out["trace"])["degraded_count"], 1)

    # ── old config compat (P1-4) ─────────────────────────────────────
    def test_missing_max_total_timeout_defaults_180(self):
        from unittest.mock import MagicMock
        post = MagicMock(return_value=_resp('{"evidence":[{"support_strength":"direct"}]}'))
        # verifier cfg WITHOUT max_total_timeout_s (old persisted config)
        cfg = {"verifier": {"timeout_s": 60, "max_findings": 20, "max_evidence_snippets": 8}}
        # clock: start=0, f1 check=0 → remaining = 180 - 0 = 180 (default applied, no KeyError)
        ticks = iter([0.0, 0.0])
        conv = _converged([_finding("f1")])
        self._run(conv, mock=False, post=post, monotonic=lambda: next(ticks), ecl_config=cfg)
        self.assertEqual(self._status(conv), "needs_review")

    # ── mock no-op + gate-blocked skipped ────────────────────────────
    def test_mock_mode_does_not_call_llm(self):
        from unittest.mock import MagicMock
        post = MagicMock()
        conv = _converged([_finding("f1", status="needs_review")])
        self._run(conv, mock=True, post=post)
        self.assertFalse(post.called)
        self.assertEqual(self._status(conv), "needs_review")

    def test_gate_blocked_finding_not_reverified(self):
        from unittest.mock import MagicMock
        post = MagicMock(return_value=_resp('{"evidence":[{"support_strength":"unrelated"}]}'))
        conv = _converged([_finding("f1", status="blocked", gate_reason="G4_family_mismatch")])
        out = self._run(conv, mock=False, post=post)
        self.assertFalse(post.called)               # already gate-blocked → skipped
        self.assertEqual(self._reason(conv), "G4_family_mismatch")
        self.assertEqual(out["trace"]["checked"], 0)


if __name__ == "__main__":
    unittest.main()
