"""Evidence-Convergence Layer (ECL) — platform-side strict convergence.

This module is the *sole authority* for the deterministic G1-G6 gate that runs
over an agent's `result.json` findings after a tool-runtime run completes, before
artifacts are collected. It is a pure function (no LLM, no sandbox): it reads the
published bundle's distilled KB (read-only sqlite) and rewrites each finding's
status in place when a citation can't be verified.

Gate semantics (see tasks/skill-harness-ecl-phase-a4-plan-2026-06-14.md §A4a):
  G6  unresolved search-kb lead → strip that evidence (not a citation yet)
  G3  source-backed citation must carry a real ref_id whose row exists and whose
      doc_title matches (ref_id read top-level or from provenance)
  G2  quote_text must be a substring of the KB row's quote_text after a shared
      normalization (NFKC + strip whitespace + strip table glyphs + casefold)
  G5  support_quote_span (if present) must be a substring of quote_text
  G4  the cited owner_type must fall in the finding.dimension's owner-type family
      (coarse cross-family check; same-family pairs are not distinguished here)
  G1  a non-insufficient_info finding must retain ≥1 source-backed citation that
      survived G2-G6; otherwise it is forced to blocked

Execution order per finding: G6 → G3 → G2 → G5 → G4 → G1 (ref_id is extracted and
validated before the quote check so a missing ref_id reports G3, never G2).

The verifier (LLM) and write-back live in A4c / A4b; this file only defines the
gate (A4a) and will grow the verifier in A4c.
"""
from __future__ import annotations

import os
import sqlite3
import unicodedata
from pathlib import Path
from typing import Any

from app.services.general_agent_runtime_service import EvidenceConvergenceInputError

RESULT_SCHEMA_VERSION = "ppi_single_agentic_findings_v1"

# Owner-type families (frozen from the real distilled-KB owner_type values and the
# ppi_review_tools query→owner_type mapping; see plan §V "G4 tool→owner_type").
_FAMILY_INTERACTION = frozenset({"ddi_interaction"})
_FAMILY_ADMINISTRATION = frozenset({"administration_constraint"})
_FAMILY_INDICATION_DOSE = frozenset(
    {"dose_regimen", "conditional_indication", "negative_boundary"}
)
# dimension → expected owner-type family. Dimensions not listed here have no clean
# owner-type mapping (search-kb / deterministic) and are SKIPPED by G4.
_DIMENSION_FAMILY: dict[str, frozenset] = {
    "ddi": _FAMILY_INTERACTION,
    "administration": _FAMILY_ADMINISTRATION,
    "indication": _FAMILY_INDICATION_DOSE,
    "dose_frequency_route_duration": _FAMILY_INDICATION_DOSE,
}

_NON_PASS_HARD_STATUSES = frozenset({"reasonable", "needs_review", "unreasonable"})

# table / border glyphs stripped during normalization (pipes + box-drawing block)
_GLYPHS = "|｜‖│┃┆┇┊┋╎╏─━┄┅┈┉┐┌┘└├┤┬┴┼"
_GLYPH_TABLE = {ord(c): None for c in _GLYPHS}


def _normalize(text: Any) -> str:
    """Shared normalization for verbatim comparison (G2 / G3 title / G5).

    NFKC folds full/half-width (incl. U+3000 → space); then ALL whitespace is
    removed, table/border glyphs dropped, and ASCII case folded. No length
    tolerance, no fuzzy match — pure substring containment after this.
    """
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = s.translate(_GLYPH_TABLE)
    s = "".join(ch for ch in s if not ch.isspace())
    return s.casefold()


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _safe_kb_path(bundle_root_path: str | None, kb_ref: Any) -> str:
    """Resolve ecl_config.kb_ref against the published bundle root (parse-level).

    Rejects a missing root, an absolute kb_ref, any '..' traversal, an escape of
    the bundle root, or a non-existent file → EvidenceConvergenceInputError.
    """
    if not bundle_root_path:
        raise EvidenceConvergenceInputError("evidence convergence: bundle_root_path is required")
    rel = str(kb_ref or "")
    if not rel:
        raise EvidenceConvergenceInputError("evidence convergence: kb_ref is required")
    if os.path.isabs(rel) or ".." in Path(rel).parts:
        raise EvidenceConvergenceInputError(f"evidence convergence: unsafe kb_ref {rel!r}")
    root = Path(bundle_root_path).resolve()
    target = (root / rel).resolve()
    if root != target and root not in target.parents:
        raise EvidenceConvergenceInputError(f"evidence convergence: kb_ref escapes bundle root: {rel!r}")
    if not target.is_file():
        raise EvidenceConvergenceInputError(f"evidence convergence: kb file not found: {rel!r}")
    return str(target)


def _evidence_ref_id(ev: dict) -> str | None:
    """ref_id from top-level or provenance (resolved evidence carries provenance.ref_id)."""
    top = ev.get("ref_id")
    if _is_text(top):
        return str(top).strip()
    prov = ev.get("provenance")
    if isinstance(prov, dict) and _is_text(prov.get("ref_id")):
        return str(prov["ref_id"]).strip()
    return None


def _is_unresolved_lead(ev: dict) -> bool:
    """G6: an unresolved search-kb lead dumped as evidence (mirror validate_result口径)."""
    prov = ev.get("provenance")
    prov_channel = prov.get("channel") if isinstance(prov, dict) else None
    return (
        ev.get("channel") == "search_kb_lead"
        or prov_channel == "search_kb_lead"
        or "lead_id" in ev
    )


def _looks_source_backed(ev: dict) -> bool:
    """A KB citation that must be verified: has both doc_title and quote_text."""
    return _is_text(ev.get("doc_title")) and _is_text(ev.get("quote_text"))


class _KB:
    def __init__(self, path: str):
        self._conn = sqlite3.connect(path)
        self._conn.row_factory = sqlite3.Row
        self._cache: dict[str, Any] = {}

    def row(self, ref_id: str):
        if ref_id not in self._cache:
            cur = self._conn.execute(
                "SELECT doc_title, quote_text, owner_type FROM evidence_refs WHERE ref_id = ?",
                (ref_id,),
            )
            self._cache[ref_id] = cur.fetchone()
        return self._cache[ref_id]

    def close(self):
        try:
            self._conn.close()
        except Exception:
            pass


def _gate_finding(finding: dict, kb: _KB) -> str | None:
    """Apply G6→G3→G2→G5→G4→G1 to one finding. Returns a gate_reason if the
    finding must be blocked, else None (finding kept as-is)."""
    status = finding.get("status")
    evidence = finding.get("evidence")
    if not isinstance(evidence, list):
        evidence = []

    surviving_source_backed = 0
    for ev in evidence:
        if not isinstance(ev, dict):
            continue
        if _is_unresolved_lead(ev):  # G6: strip, never counts
            continue
        if not _looks_source_backed(ev):
            continue  # auxiliary (table_cell / raw_value) — not a KB citation
        # This evidence claims to be a source-backed KB citation → verify it.
        ref_id = _evidence_ref_id(ev)  # G3: ref_id required (before quote)
        if not ref_id:
            return "G3_ref_id_missing"
        row = kb.row(ref_id)
        if row is None:
            return "G3_ref_not_found"
        if _normalize(ev.get("doc_title")) != _normalize(row["doc_title"]):
            return "G3_ref_field_mismatch"
        if _normalize(ev.get("quote_text")) not in _normalize(row["quote_text"]):  # G2
            return "G2_quote_mismatch"
        span = ev.get("support_quote_span")  # G5 (optional)
        if _is_text(span) and _normalize(span) not in _normalize(ev.get("quote_text")):
            return "G5_span_not_in_quote"
        family = _DIMENSION_FAMILY.get(str(finding.get("dimension") or ""))  # G4
        if family is not None and row["owner_type"] not in family:
            return "G4_family_mismatch"
        surviving_source_backed += 1

    # G1: hard conclusions need at least one surviving source-backed citation.
    if status in _NON_PASS_HARD_STATUSES and surviving_source_backed == 0:
        return "G1_no_source_backed"
    return None


def run_evidence_gate(
    result_obj: dict, ecl_config: dict, *, bundle_root_path: str | None
) -> dict:
    """Run the deterministic G1-G6 gate over an agent result object.

    Returns {"converged": <rewritten result>, "gate_trace": {...}}. Raises
    EvidenceConvergenceInputError on parse-level / kb-path failures (run fails);
    content-level violations only block the offending finding (run still succeeds).
    """
    if not isinstance(result_obj, dict) or result_obj.get("schema_version") != RESULT_SCHEMA_VERSION:
        raise EvidenceConvergenceInputError("evidence convergence: result schema_version mismatch")
    records = result_obj.get("records")
    if not isinstance(records, list):
        raise EvidenceConvergenceInputError("evidence convergence: result.records must be a list")

    kb_path = _safe_kb_path(bundle_root_path, (ecl_config or {}).get("kb_ref"))
    kb = _KB(kb_path)
    by_reason: dict[str, int] = {}
    checked = 0
    blocked = 0
    try:
        for record in records:
            if not isinstance(record, dict):
                raise EvidenceConvergenceInputError("evidence convergence: record must be an object")
            findings = record.get("findings")
            if not isinstance(findings, list):
                raise EvidenceConvergenceInputError("evidence convergence: record.findings must be a list")
            for finding in findings:
                if not isinstance(finding, dict):
                    raise EvidenceConvergenceInputError("evidence convergence: finding must be an object")
                checked += 1
                reason = _gate_finding(finding, kb)
                if reason is not None:
                    finding["status"] = "blocked"
                    finding["gate_reason"] = reason
                    blocked += 1
                    by_reason[reason] = by_reason.get(reason, 0) + 1
    finally:
        kb.close()

    return {
        "converged": result_obj,
        "gate_trace": {
            "checked": checked,
            "blocked": blocked,
            "by_reason": by_reason,
            "g4_granularity": "coarse_family",
        },
    }
