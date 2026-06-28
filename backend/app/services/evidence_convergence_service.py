"""Evidence-Convergence Layer (ECL) — platform-side strict convergence.

This module is the *sole authority* for the deterministic gate that runs over an
agent's `result.json` findings after a tool-runtime run completes, before artifacts
are collected. The gate is a pure function (no LLM, no sandbox): it reads the
published bundle's distilled KB (read-only sqlite), strips invalid source-backed
citations while keeping valid ones, and then re-decides each finding's status. A
separate independent verifier may call an LLM; see `run_evidence_verifier`.

Gate semantics (A4a; strip-bad-keep-good + downgrade):
  G6  unresolved search-kb lead → strip that evidence (not a citation yet)
  G3  source-backed citation must carry a real ref_id whose row exists and whose
      doc_title matches → else that citation is stripped
  G2  quote_text must be a substring of the KB row's quote_text after a shared
      normalization (NFKC + strip whitespace + strip table glyphs + casefold) → else stripped
  G5  support_quote_span (if present) must be a substring of quote_text → else stripped
  G4  the cited owner_type must fall in the finding.dimension's owner-type family
      (coarse cross-family check; same-family pairs are not distinguished here) → else stripped
  G1  after stripping, a hard finding with ≥1 surviving source-backed citation is kept.
      With none surviving, `_g1_verdict` decides: had a citation but all invalid →
      block (invalid_citation); needs_review/unreasonable with no citation → block
      (G1_no_source_backed); a reasonable finding that never had a source-backed
      citation → downgrade to insufficient_info (G1_downgraded_unverified), not blocked.

Per-citation order: G3 → G2 → G5 → G4 (ref_id is extracted and validated before
the quote check so a missing ref_id reports G3, never G2). `evidence_convergence`
on a finding is a platform-owned audit field; any agent-provided value is discarded
before gating.

The verifier (LLM) and write-back live in the same service; this top section only
describes the deterministic gate.
"""
from __future__ import annotations

import json as _json
import os
import sqlite3
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable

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


def _g1_verdict(
    status: str, surviving_source_backed: int, had_source_backed_attempt: bool
) -> tuple[str, str | None]:
    """G1 outcome for a finding after all evidence checks. Returns (verdict, gate_reason)
    where verdict is one of "keep" / "block" / "downgrade".

    - surviving_source_backed > 0                          -> ("keep", None)
    - status not a hard conclusion status                  -> ("keep", None)   # G1 only governs hard conclusions
    - (hard status, surviving == 0):
        - had_source_backed_attempt is True                -> ("block", "invalid_citation")
              # the finding DID cite source-backed evidence but every piece failed validation
              # / was stripped — a bad or fabricated citation, NOT mere "insufficient info".
        - status == "reasonable"                           -> ("downgrade", "G1_downgraded_unverified")
              # a "reasonable" conclusion that never produced any verifiable citation is honestly
              # "unverified" -> downgrade to insufficient_info (not blocked, not a black box).
        - status in {"needs_review", "unreasonable"}       -> ("block", "G1_no_source_backed")
              # asserting a PROBLEM with no evidence stays blocked.
    """
    if surviving_source_backed > 0:
        return ("keep", None)
    if status not in _NON_PASS_HARD_STATUSES:
        return ("keep", None)
    # hard conclusion status, surviving == 0
    if had_source_backed_attempt:
        return ("block", "invalid_citation")
    if status == "reasonable":
        return ("downgrade", "G1_downgraded_unverified")
    return ("block", "G1_no_source_backed")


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
        self._cache: dict[str, Any] = {}
        # A present-but-corrupt / wrong-schema KB is a bad ECL *input* (the published
        # bundle is broken), not a runtime execution error — surface it as
        # EvidenceConvergenceInputError so error_stage=convergence_input_invalid
        # instead of a generic execution failure (Codex P2). Validate the schema up
        # front by probing the exact columns the gate reads.
        try:
            self._conn = sqlite3.connect(path)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute(
                "SELECT ref_id, doc_title, quote_text, owner_type FROM evidence_refs LIMIT 0"
            ).fetchall()
        except sqlite3.Error as exc:
            raise EvidenceConvergenceInputError(
                f"evidence convergence: invalid kb schema ({exc})"
            ) from exc

    def row(self, ref_id: str):
        if ref_id not in self._cache:
            try:
                cur = self._conn.execute(
                    "SELECT doc_title, quote_text, owner_type FROM evidence_refs WHERE ref_id = ?",
                    (ref_id,),
                )
                self._cache[ref_id] = cur.fetchone()
            except sqlite3.Error as exc:
                raise EvidenceConvergenceInputError(
                    f"evidence convergence: kb read failed ({exc})"
                ) from exc
        return self._cache[ref_id]

    def close(self):
        try:
            self._conn.close()
        except Exception:
            pass


def _check_source_backed_evidence(ev: dict, finding: dict, kb: "_KB") -> str | None:
    """G3/G2/G5/G4 checks for ONE source-backed citation. Returns a gate_reason
    string if invalid, else None (valid)."""
    ref_id = _evidence_ref_id(ev)                                   # G3
    if not ref_id:
        return "G3_ref_id_missing"
    row = kb.row(ref_id)
    if row is None:
        return "G3_ref_not_found"
    if _normalize(ev.get("doc_title")) != _normalize(row["doc_title"]):
        return "G3_ref_field_mismatch"
    if _normalize(ev.get("quote_text")) not in _normalize(row["quote_text"]):   # G2
        return "G2_quote_mismatch"
    span = ev.get("support_quote_span")                              # G5
    if _is_text(span) and _normalize(span) not in _normalize(ev.get("quote_text")):
        return "G5_span_not_in_quote"
    family = _DIMENSION_FAMILY.get(str(finding.get("dimension") or ""))   # G4
    if family is not None and row["owner_type"] not in family:
        return "G4_family_mismatch"
    return None


def _ref_hash(ev: dict) -> str:
    import hashlib
    return hashlib.sha256(str(_evidence_ref_id(ev) or "").encode("utf-8")).hexdigest()[:12]


def _gate_finding(finding: dict, kb: "_KB") -> tuple[str, str | None, list[dict]]:
    """G6 lead-strip → per-evidence G3/G2/G5/G4 (STRIP invalid source-backed, KEEP valid +
    auxiliary) → G1 via _g1_verdict. Mutates `finding`: rewrites finding['evidence'] to the
    kept set, and on any strip records finding['evidence_convergence']['stripped_evidence'] =
    [{reason, evidence_index, ref_id_hash}] (counts/codes/hash only — NO quote/原文).
    Returns (verdict, gate_reason, stripped_evidence) — counts come from the returned list,
    never re-read off the (untrusted) finding."""
    # evidence_convergence is a PLATFORM-OWNED audit field: discard any agent-seeded value
    # up front so a forged stripped_evidence can neither pollute the trace nor crash the gate.
    finding.pop("evidence_convergence", None)
    status = finding.get("status")
    evidence = finding.get("evidence")
    if not isinstance(evidence, list):
        evidence = []

    surviving_source_backed = 0
    had_source_backed_attempt = False
    stripped: list[dict] = []
    final_evidence: list = []
    # Iterate the ORIGINAL evidence so stripped_evidence.evidence_index is the agent's
    # original index (G6 leads are dropped inline, NOT re-indexed — else a leading lead
    # would shift every later strip's index and mislead a misfire investigation).
    for idx, ev in enumerate(evidence):
        if isinstance(ev, dict) and _is_unresolved_lead(ev):
            continue                           # G6: an unresolved lead is never a citation → drop
        if not isinstance(ev, dict) or not _looks_source_backed(ev):
            final_evidence.append(ev)          # auxiliary (table_cell/raw_value/non-dict) — keep as-is
            continue
        had_source_backed_attempt = True
        reason = _check_source_backed_evidence(ev, finding, kb)
        if reason is not None:
            stripped.append({"reason": reason, "evidence_index": idx, "ref_id_hash": _ref_hash(ev)})
        else:
            surviving_source_backed += 1
            final_evidence.append(ev)

    finding["evidence"] = final_evidence
    if stripped:
        finding["evidence_convergence"] = {"stripped_evidence": stripped}  # fresh, platform-written

    verdict, reason = _g1_verdict(status, surviving_source_backed, had_source_backed_attempt)
    return verdict, reason, stripped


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
    downgraded = 0
    evidence_stripped = 0
    strip_by_reason: dict[str, int] = {}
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
                verdict, reason, stripped = _gate_finding(finding, kb)
                if verdict == "block":
                    finding["status"] = "blocked"
                    finding["gate_reason"] = reason
                    blocked += 1
                    by_reason[reason] = by_reason.get(reason, 0) + 1
                elif verdict == "downgrade":
                    finding["status"] = "insufficient_info"
                    finding["gate_reason"] = reason
                    downgraded += 1
                    by_reason[reason] = by_reason.get(reason, 0) + 1
                # verdict == "keep": leave status as-is
                # counts come from the gate's OWN return value, never re-read off the finding.
                for s in stripped:
                    evidence_stripped += 1
                    strip_by_reason[s["reason"]] = strip_by_reason.get(s["reason"], 0) + 1
    finally:
        kb.close()

    return {
        "converged": result_obj,
        "gate_trace": {
            "checked": checked,
            "blocked": blocked,
            "by_reason": by_reason,
            "g4_granularity": "coarse_family",
            "downgraded": downgraded,
            "evidence_stripped": evidence_stripped,
            "strip_by_reason": strip_by_reason,
        },
    }


# ─── A4c: independent re-reader (verifier) ────────────────────────────────────

_HARD_STATUSES = frozenset({"reasonable", "needs_review", "unreasonable"})
_VERIFIER_DEFAULTS = {"timeout_s": 60, "max_total_timeout_s": 180, "max_findings": 20, "max_evidence_snippets": 8}
_ALLOWED_STRENGTHS = frozenset({"direct", "indirect_partial", "related_only", "unrelated"})
# disable LLM-layer retries for the verifier: a verifier timeout/failure is
# fail-closed, so retrying only burns the wall-clock budget (Codex P1: retries +
# fixed connect timeout broke the hard budget).
_VERIFIER_MAX_ATTEMPTS = 1

_VERIFIER_SYSTEM = (
    "你是药学点评的独立复读员。给定结论(conclusion)、维度(dimension)、结论判定(status)和若干原文片段，"
    "判断每条原文能否支撑该结论。对每条证据给 support_strength："
    "direct（直接陈述该事实）/ indirect_partial（部分相关、经合理推断即可支撑）/ "
    "related_only（仅话题相关、无支撑作用）/ unrelated（不相关）。\n"
    "按结论类型分档：\n"
    "- status=reasonable（确认无问题/合理）：这类结论常基于\"未发现禁忌/在范围内\"的推断，"
    "原文只要在逻辑上支撑该判断即可给 indirect_partial，不要因为\"非逐字直述结论原话\"就判 related_only。\n"
    "- status=needs_review/unreasonable（指出问题）：从严，要求原文较直接地支撑所指问题。\n"
    "只降不升、宁严勿宽；但勿把对推断型合理结论有逻辑支撑的原文误判为 related_only。"
    '只输出 JSON：{"evidence":[{"support_strength":"..."}, ...]}，顺序与给定证据一致。'
)


def _iter_findings(converged: dict):
    for record in (converged or {}).get("records", []) or []:
        if isinstance(record, dict):
            for finding in record.get("findings", []) or []:
                if isinstance(finding, dict):
                    yield finding


def _source_backed_evidence(finding: dict) -> list[dict]:
    out = []
    for ev in finding.get("evidence") or []:
        if isinstance(ev, dict) and not _is_unresolved_lead(ev) and _looks_source_backed(ev):
            out.append(ev)
    return out


def _build_verifier_messages(finding: dict, sb: list[dict]) -> list[dict]:
    snippets = [
        {"i": i, "doc_title": ev.get("doc_title"), "quote_text": ev.get("quote_text")}
        for i, ev in enumerate(sb)
    ]
    user = _json.dumps(
        {
            "conclusion": finding.get("conclusion"),
            "dimension": finding.get("dimension"),
            "status": finding.get("status"),
            "evidence": snippets,
        },
        ensure_ascii=False,
    )
    return [{"role": "system", "content": _VERIFIER_SYSTEM}, {"role": "user", "content": user}]


def _call_verifier(finding, sb, *, mock, timeout, run_id):
    """Return a verdict dict ({"evidence":[{support_strength}, ...]}) or None on any
    failure (timeout / empty / parse) → caller fail-closes the finding."""
    if mock:
        return {"evidence": [{"support_strength": "direct"} for _ in sb]}
    try:
        from app.llm.model_router import resolve_task_model
        from app.llm.registry_runtime import post_chat_completion

        resp = post_chat_completion(
            task_name="evidence_verifier",
            model_override=resolve_task_model("evidence_verifier"),
            messages=_build_verifier_messages(finding, sb),
            timeout=timeout,
            max_attempts=_VERIFIER_MAX_ATTEMPTS,  # no retries → hard wall-clock budget
            source_context={"source_kind": "general_run", "source_id": run_id, "general_run_id": run_id},
        )
        content = (((resp or {}).get("choices") or [{}])[0].get("message") or {}).get("content")
        if not _is_text(content):
            return None
        verdict = _json.loads(content)
        # Fail-closed validation: the verdict MUST judge every source-backed snippet
        # with a known strength. A short / empty / malformed verdict can't be trusted
        # to silently pass evidence through as "direct" — return None → caller blocks
        # the finding (verifier_unavailable). (Codex P1: unjudged ⇒ direct was a hole.)
        if not isinstance(verdict, dict):
            return None
        verdicts = verdict.get("evidence")
        if not isinstance(verdicts, list) or len(verdicts) != len(sb):
            return None
        for entry in verdicts:
            if not isinstance(entry, dict) or entry.get("support_strength") not in _ALLOWED_STRENGTHS:
                return None
        return verdict
    except Exception:
        return None


def _apply_verdict(finding: dict, sb: list[dict], verdict: dict, trace: dict) -> int:
    """Set support_strength per evidence; strip related_only/unrelated (only降不升).
    Returns the number of evidence pieces stripped. The verdict is pre-validated by
    _call_verifier (length == len(sb), every support_strength in _ALLOWED_STRENGTHS)."""
    verdicts = verdict.get("evidence") or []
    stripped: list[int] = []
    for i, ev in enumerate(sb):
        strength = verdicts[i].get("support_strength")
        if strength in ("related_only", "unrelated"):
            stripped.append(id(ev))
            trace["stripped"] += 1
        else:
            ev["support_strength"] = strength
    if stripped:
        finding["evidence"] = [e for e in (finding.get("evidence") or []) if id(e) not in stripped]
    return len(stripped)


def run_evidence_verifier(
    converged: dict,
    ecl_config: dict,
    *,
    run_id: str,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict:
    """Independent re-reader over gate-surviving hard conclusions (modifies
    `converged` in place). Only降不升: strips evidence the verifier finds
    related_only/unrelated, then re-applies G1 (source-backed) — a hard conclusion
    stripped below source-backed becomes blocked (never silently needs_review,
    never insufficient_info; P1-2/P2-2). Fail-closed: timeout / empty / parse →
    the affected hard conclusion is blocked (verifier_unavailable). Global budget
    (P1-2/P1-5): per-call timeout is clamped to min(timeout_s, remaining); once the
    wall-clock budget is exhausted the rest are blocked (verifier_budget_exceeded).
    Cap (P1-3): findings beyond max_findings → verifier_cap_exceeded; evidence
    beyond max_evidence_snippets is stripped (unverified ⇒ not source-backed).

    Audit honesty (P1-4): post_chat_completion routes via task_name=evidence_verifier
    and the explicit general_run source_context, but record_chat_completion_attempt
    early-returns under the default registry (MODEL_REGISTRY_ENABLED != "true"), so an
    audit row is only written when the registry is enabled.
    """
    cfg = dict(_VERIFIER_DEFAULTS)
    cfg.update((ecl_config or {}).get("verifier") or {})
    max_total = cfg["max_total_timeout_s"]
    per_finding_timeout = cfg["timeout_s"]
    max_findings = cfg["max_findings"]
    max_snippets = cfg["max_evidence_snippets"]

    from app.core.config import get_settings

    mock = bool(getattr(get_settings(), "llm_mock_mode", False))
    # `downgraded` = findings the verifier forced to blocked; `degraded` (finding-level)
    # = findings the verifier WEAKENED — blocked OR had ≥1 evidence stripped (Codex P2:
    # the public summary must not show 0 when evidence was actually stripped).
    trace = {"checked": 0, "stripped": 0, "downgraded": 0, "degraded": 0,
             "model_purpose": cfg.get("model_purpose", "evidence_verifier")}
    caps: dict[str, Any] = {}

    # Verify only gate survivors that are still hard conclusions.
    targets = [f for f in _iter_findings(converged) if f.get("status") in _HARD_STATUSES and not f.get("gate_reason")]
    start = monotonic()
    verified = 0
    for finding in targets:
        if verified >= max_findings:
            finding["status"] = "blocked"
            finding["gate_reason"] = "verifier_cap_exceeded"
            trace["downgraded"] += 1
            trace["degraded"] += 1
            caps["verifier_cap_exceeded"] = caps.get("verifier_cap_exceeded", 0) + 1
            continue
        remaining = max_total - (monotonic() - start)
        if remaining <= 0:
            finding["status"] = "blocked"
            finding["gate_reason"] = "verifier_budget_exceeded"
            trace["downgraded"] += 1
            trace["degraded"] += 1
            caps["verifier_budget_exceeded"] = True
            continue
        per_call_timeout = min(per_finding_timeout, remaining)
        verified += 1
        trace["checked"] += 1

        sb = _source_backed_evidence(finding)
        cap_stripped = 0
        if len(sb) > max_snippets:  # strip unverified overflow (not trusted)
            cap_stripped = len(sb) - max_snippets
            overflow = {id(e) for e in sb[max_snippets:]}
            finding["evidence"] = [e for e in (finding.get("evidence") or []) if id(e) not in overflow]
            # the truncation IS a platform modification — count it so the audit
            # summary doesn't under-report degraded (Codex P2).
            trace["stripped"] += cap_stripped
            caps["evidence_snippets_truncated"] = caps.get("evidence_snippets_truncated", 0) + 1
            sb = sb[:max_snippets]

        verdict = _call_verifier(finding, sb, mock=mock, timeout=per_call_timeout, run_id=run_id)
        if verdict is None:  # fail-closed
            finding["status"] = "blocked"
            finding["gate_reason"] = "verifier_unavailable"
            trace["downgraded"] += 1
            trace["degraded"] += 1
            continue
        n_stripped = _apply_verdict(finding, sb, verdict, trace)
        if not _source_backed_evidence(finding):  # re-run G1 after stripping
            finding["status"] = "blocked"
            finding["gate_reason"] = "G1_no_source_backed"
            trace["downgraded"] += 1
            trace["degraded"] += 1
        elif n_stripped > 0 or cap_stripped > 0:  # weakened (evidence stripped) but kept
            trace["degraded"] += 1

    return {"trace": trace, "caps": caps}


def build_ecl_summary(converged: dict, verifier_trace: dict) -> dict:
    """Run-level PUBLIC summary (counts only; no quotes/config/case text). Status is
    three-state so a run that ECL modified is never shown as 'passed'.

    Two distinct modification scopes (do NOT conflate): `gate_modified_count` = findings the
    GATE downgraded / blocked-as-invalid / stripped (visible per-finding); `degraded_count`
    = findings the VERIFIER weakened (a verifier-only strip can leave the finding alive with
    no per-finding gate mark, so it is tracked separately). status=modified_present iff either."""
    total = blocked = downgraded = invalid_citation = evidence_stripped = gate_modified = 0
    for finding in _iter_findings(converged):
        total += 1
        gr = finding.get("gate_reason")
        has_strip = bool((finding.get("evidence_convergence") or {}).get("stripped_evidence"))
        if finding.get("status") == "blocked":
            blocked += 1
        if gr == "G1_downgraded_unverified":
            downgraded += 1
        if gr == "invalid_citation":
            invalid_citation += 1
        if has_strip:
            evidence_stripped += 1
        if gr or has_strip:            # any GATE mark = the gate modified this finding
            gate_modified += 1
    degraded = int((verifier_trace or {}).get("degraded", 0))
    if blocked:
        status = "blocked_present"
    elif gate_modified or degraded:
        status = "modified_present"
    else:
        status = "passed"
    return {
        "status": status,
        "finding_count": total,
        "blocked_count": blocked,
        "downgraded_to_insufficient_count": downgraded,
        "invalid_citation_count": invalid_citation,
        "evidence_stripped_count": evidence_stripped,
        "gate_modified_count": gate_modified,
        "degraded_count": degraded,
        "verifier_model_purpose": (verifier_trace or {}).get("model_purpose", "evidence_verifier"),
    }
