#!/usr/bin/env python3
"""LinearRAG NER & Canonicalization Evaluation Script.

Evaluates medical NER (extract_entities) and DRUG canonicalization
(normalize_drug_name) against a gold-standard annotation set.

Usage:
    python -m scripts.eval_linearrag_ner                              # defaults
    python -m scripts.eval_linearrag_ner ner.jsonl                    # custom NER gold
    python -m scripts.eval_linearrag_ner ner.jsonl router.jsonl       # custom both

Output:
    - JSON report to stdout (machine-readable)
    - Human-readable summary to stderr
    - Exit code 0 if thresholds met, 1 otherwise

Metrics (gated):
    - drug_recall:    TP_DRUG / (TP_DRUG + FN_DRUG)        [gate: >= 80%]
    - disease_recall: TP_DISEASE / (TP_DISEASE + FN_DISEASE) [gate: >= 70%]

Metrics (informational, no gate):
    - lab_recall:     TP_LAB / (TP_LAB + FN_LAB)
    - procedure_recall: TP_PROCEDURE / (TP_PROCEDURE + FN_PROCEDURE)
    - entity_precision: TP_all / (TP_all + FP_all)
    - canonicalization_hit_rate: end-to-end (NER extract -> normalize -> compare)

Matching rule:
    An extracted entity is a TRUE POSITIVE if there exists a gold entity
    with the same (text.lower(), type) pair. Position is NOT required to
    match — this avoids false negatives from minor tokenization shifts.

Canonicalization matching (end-to-end):
    A canonical hit requires BOTH:
      1. extract_entities(text) successfully extracts the entity
      2. normalize_drug_name(entity_text) == expected_canonical
    This ensures alias-only brand names that NER misses are counted as misses.

Metrics (router, gated):
    - router_accuracy: correct routing decisions / total queries [gate: >= 90%]

Thresholds (gate):
    - DRUG recall >= 80%
    - DISEASE recall >= 70%
    - Router accuracy >= 90%
    - LAB/PROCEDURE: informational only, not gated
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

# Ensure backend/ is on sys.path for imports
_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

# Default fixture paths
_DEFAULT_GOLD_PATH = _BACKEND_DIR / "tests" / "fixtures" / "linearrag_eval" / "ner_gold.jsonl"
_DEFAULT_ROUTER_GOLD_PATH = _BACKEND_DIR / "tests" / "fixtures" / "linearrag_eval" / "router_gold.jsonl"

# Thresholds
DRUG_RECALL_THRESHOLD = 0.80
DISEASE_RECALL_THRESHOLD = 0.70
ROUTER_ACCURACY_THRESHOLD = 0.90

_EXPECTED_SAMPLE_COUNT = 110  # Exact count in the shipped NER gold file
_EXPECTED_ROUTER_SAMPLE_COUNT = 30  # Exact count in the shipped router gold file


def load_gold(path: str | Path | None = None) -> list[dict[str, Any]]:
    """Load gold-standard annotations from JSONL file.

    Strict: any malformed line raises ValueError (no silent degradation).
    When loading the shipped default file, also validates exact sample count.
    """
    using_default = path is None
    p = Path(path) if path else _DEFAULT_GOLD_PATH
    if not p.exists():
        raise FileNotFoundError(f"Gold file not found: {p}")
    samples: list[dict[str, Any]] = []
    with open(p, encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                samples.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise ValueError(f"Malformed JSONL at line {line_no}: {e}") from e
    if using_default and len(samples) != _EXPECTED_SAMPLE_COUNT:
        raise ValueError(
            f"Gold file has {len(samples)} samples, expected exactly {_EXPECTED_SAMPLE_COUNT}. "
            f"File may be corrupted or truncated."
        )
    return samples


class _lock_ner_profile:
    """Context manager that disables spaCy in NER for reproducible benchmarks.

    Saves and restores the original module globals on exit so downstream
    tests/callers are not permanently affected.
    """

    def __enter__(self) -> str:
        import app.retrieval.linearrag.medical_ner as ner_mod
        self._mod = ner_mod
        self._prev_loaded = ner_mod._spacy_loaded
        self._prev_nlp = ner_mod._spacy_nlp
        ner_mod._spacy_loaded = True
        ner_mod._spacy_nlp = None
        return "dict+regex (spacy disabled)"

    def __exit__(self, *exc):
        self._mod._spacy_loaded = self._prev_loaded
        self._mod._spacy_nlp = self._prev_nlp
        return False


def evaluate_ner(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Run NER on all samples and compute metrics."""
    from app.retrieval.linearrag.medical_ner import extract_entities

    # Per-type counters
    types = ["DRUG", "DISEASE", "LAB", "PROCEDURE"]
    tp: dict[str, int] = {t: 0 for t in types}
    fn: dict[str, int] = {t: 0 for t in types}
    fp: dict[str, int] = {t: 0 for t in types}

    # Per-sample details for debugging
    errors: list[dict[str, Any]] = []

    for sample in samples:
        text = sample["text"]
        gold_entities = sample.get("entities", [])

        # Gold set: {(text_lower, type)}
        gold_set: set[tuple[str, str]] = set()
        for ge in gold_entities:
            if ge.get("type") in types:
                gold_set.add((ge["text"].lower(), ge["type"]))

        # Predicted set
        predicted = extract_entities(text)
        pred_set: set[tuple[str, str]] = set()
        for pe in predicted:
            if pe.type in types:
                pred_set.add((pe.text.lower(), pe.type))

        # Compute per-type TP/FN/FP
        sample_fn: list[dict[str, str]] = []
        sample_fp: list[dict[str, str]] = []

        for key in gold_set:
            ent_type = key[1]
            if key in pred_set:
                tp[ent_type] += 1
            else:
                fn[ent_type] += 1
                sample_fn.append({"text": key[0], "type": ent_type})

        for key in pred_set:
            ent_type = key[1]
            if key not in gold_set:
                fp[ent_type] += 1
                sample_fp.append({"text": key[0], "type": ent_type})

        if sample_fn or sample_fp:
            errors.append({
                "id": sample.get("id"),
                "text": text[:80],
                "missed": sample_fn,
                "spurious": sample_fp,
            })

    # Compute metrics
    total_tp = sum(tp.values())
    total_fp = sum(fp.values())
    total_fn = sum(fn.values())

    def _recall(t: str) -> float:
        total = tp[t] + fn[t]
        return tp[t] / total if total > 0 else 1.0

    def _precision_all() -> float:
        total = total_tp + total_fp
        return total_tp / total if total > 0 else 1.0

    metrics = {
        "drug_recall": round(_recall("DRUG"), 4),
        "disease_recall": round(_recall("DISEASE"), 4),
        "lab_recall": round(_recall("LAB"), 4),
        "procedure_recall": round(_recall("PROCEDURE"), 4),
        "entity_precision": round(_precision_all(), 4),
        "counts": {
            "total_samples": len(samples),
            "tp": dict(tp),
            "fn": dict(fn),
            "fp": dict(fp),
            "total_tp": total_tp,
            "total_fp": total_fp,
            "total_fn": total_fn,
        },
    }

    return metrics, errors


def evaluate_canonicalization(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Evaluate DRUG canonicalization hit rate (end-to-end).

    Only samples with entities that have a 'canonical' field are evaluated.
    End-to-end: text -> extract_entities() -> normalize_drug_name() -> compare.
    A hit requires BOTH:
      1. The entity text is extracted by NER (or alias-map fallback)
      2. normalize_drug_name(extracted_text) == expected_canonical

    This avoids over-optimistic results from testing the alias map in isolation.
    """
    from app.retrieval.linearrag.drug_normalizer import normalize_drug_name
    from app.retrieval.linearrag.medical_ner import extract_entities

    total = 0
    hits = 0
    misses: list[dict[str, str]] = []

    for sample in samples:
        text = sample["text"]
        # Run NER to get actually extracted entities
        predicted = extract_entities(text)
        pred_drug_texts = {pe.text.lower() for pe in predicted if pe.type == "DRUG"}

        for ge in sample.get("entities", []):
            expected = ge.get("canonical")
            if expected is None:
                continue
            total += 1
            ge_text_lower = ge["text"].lower()

            # Step 1: Was the entity extracted by NER?
            if ge_text_lower not in pred_drug_texts:
                misses.append({
                    "text": ge["text"],
                    "expected": expected,
                    "got": None,
                    "reason": "not_extracted_by_ner",
                })
                continue

            # Step 2: Does canonicalization produce the right result?
            result = normalize_drug_name(ge["text"])
            if result and result == expected:
                hits += 1
            else:
                misses.append({
                    "text": ge["text"],
                    "expected": expected,
                    "got": result,
                    "reason": "wrong_canonical",
                })

    rate = round(hits / total, 4) if total > 0 else 1.0
    return {
        "canonicalization_hit_rate": rate,
        "canonicalization_total": total,
        "canonicalization_hits": hits,
        "canonicalization_misses": misses,
    }


def load_router_gold(path: str | Path | None = None) -> list[dict[str, Any]]:
    """Load router gold-standard annotations from JSONL file.

    Same strict loading as load_gold: malformed lines raise ValueError.
    When loading the shipped default file, also validates exact sample count.
    """
    using_default = path is None
    p = Path(path) if path else _DEFAULT_ROUTER_GOLD_PATH
    if not p.exists():
        raise FileNotFoundError(f"Router gold file not found: {p}")
    samples: list[dict[str, Any]] = []
    with open(p, encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                samples.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise ValueError(f"Malformed JSONL at line {line_no}: {e}") from e
    if using_default and len(samples) != _EXPECTED_ROUTER_SAMPLE_COUNT:
        raise ValueError(
            f"Router gold file has {len(samples)} samples, expected exactly {_EXPECTED_ROUTER_SAMPLE_COUNT}. "
            f"File may be corrupted or truncated."
        )
    return samples


def evaluate_router(router_samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Evaluate query router accuracy on relation-query gold set.

    Tests the full should_use_linearrag() pipeline:
      query -> extract_entities() -> should_use_linearrag(query, entities)
    This covers NER + alias-map fallback in the router.
    """
    from app.retrieval.linearrag.medical_ner import extract_entities
    from app.retrieval.linearrag.query_router import should_use_linearrag

    correct = 0
    total = len(router_samples)
    errors: list[dict[str, Any]] = []

    for sample in router_samples:
        query = sample["query"]
        expected = sample["expected_route"]

        entities = extract_entities(query)
        decision = should_use_linearrag(query, entities)
        actual = decision.use_linearrag

        if actual == expected:
            correct += 1
        else:
            errors.append({
                "id": sample.get("id"),
                "query": query,
                "expected": expected,
                "actual": actual,
                "reason": decision.reason,
                "category": sample.get("category", ""),
            })

    accuracy = round(correct / total, 4) if total > 0 else 1.0
    return {
        "router_accuracy": accuracy,
        "router_total": total,
        "router_correct": correct,
        "router_errors": errors,
    }


def run_evaluation(
    gold_path: str | Path | None = None,
    router_gold_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run full evaluation and return combined report."""
    with _lock_ner_profile() as ner_profile:
        samples = load_gold(gold_path)

        ner_metrics, ner_errors = evaluate_ner(samples)
        canon_metrics = evaluate_canonicalization(samples)

        # Router evaluation
        router_samples = load_router_gold(router_gold_path)
        router_metrics = evaluate_router(router_samples)

    # Gate check
    drug_pass = ner_metrics["drug_recall"] >= DRUG_RECALL_THRESHOLD
    disease_pass = ner_metrics["disease_recall"] >= DISEASE_RECALL_THRESHOLD
    router_pass = router_metrics["router_accuracy"] >= ROUTER_ACCURACY_THRESHOLD

    report = {
        "ner_profile": ner_profile,
        **ner_metrics,
        **canon_metrics,
        **router_metrics,
        "thresholds": {
            "drug_recall_threshold": DRUG_RECALL_THRESHOLD,
            "disease_recall_threshold": DISEASE_RECALL_THRESHOLD,
            "router_accuracy_threshold": ROUTER_ACCURACY_THRESHOLD,
            "drug_recall_pass": drug_pass,
            "disease_recall_pass": disease_pass,
            "router_accuracy_pass": router_pass,
            "all_pass": drug_pass and disease_pass and router_pass,
        },
    }

    # Attach errors only if there are any (keep output concise)
    if ner_errors:
        report["ner_errors"] = ner_errors

    return report


def main() -> int:
    gold_path = sys.argv[1] if len(sys.argv) > 1 else None
    router_gold_path = sys.argv[2] if len(sys.argv) > 2 else None
    report = run_evaluation(gold_path, router_gold_path)

    # Machine-readable JSON to stdout
    print(json.dumps(report, ensure_ascii=False, indent=2))

    # Human-readable summary to stderr
    print("\n" + "=" * 60, file=sys.stderr)
    print("LinearRAG Evaluation Summary", file=sys.stderr)
    print("=" * 60, file=sys.stderr)
    print(f"  NER profile:          {report['ner_profile']}", file=sys.stderr)
    print(f"  Samples:              {report['counts']['total_samples']}", file=sys.stderr)
    print(f"  DRUG recall:          {report['drug_recall']:.1%}  (threshold: {DRUG_RECALL_THRESHOLD:.0%})"
          f"  {'PASS' if report['thresholds']['drug_recall_pass'] else 'FAIL'}", file=sys.stderr)
    print(f"  DISEASE recall:       {report['disease_recall']:.1%}  (threshold: {DISEASE_RECALL_THRESHOLD:.0%})"
          f"  {'PASS' if report['thresholds']['disease_recall_pass'] else 'FAIL'}", file=sys.stderr)
    print(f"  LAB recall:           {report['lab_recall']:.1%}  (informational, no gate)", file=sys.stderr)
    print(f"  PROCEDURE recall:     {report['procedure_recall']:.1%}  (informational, no gate)", file=sys.stderr)
    print(f"  Entity precision:     {report['entity_precision']:.1%}", file=sys.stderr)
    print(f"  Canon. hit rate:      {report['canonicalization_hit_rate']:.1%}"
          f"  ({report['canonicalization_hits']}/{report['canonicalization_total']})", file=sys.stderr)
    print(f"  Router accuracy:      {report['router_accuracy']:.1%}"
          f"  ({report['router_correct']}/{report['router_total']})"
          f"  (threshold: {ROUTER_ACCURACY_THRESHOLD:.0%})"
          f"  {'PASS' if report['thresholds']['router_accuracy_pass'] else 'FAIL'}", file=sys.stderr)
    print("-" * 60, file=sys.stderr)

    if report.get("ner_errors"):
        n_err = len(report["ner_errors"])
        print(f"  Samples with errors:  {n_err}", file=sys.stderr)
        for err in report["ner_errors"][:10]:
            if err.get("missed"):
                missed_str = ", ".join(f"{m['text']}({m['type']})" for m in err["missed"])
                print(f"    #{err['id']} missed: {missed_str}", file=sys.stderr)
            if err.get("spurious"):
                spur_str = ", ".join(f"{s['text']}({s['type']})" for s in err["spurious"])
                print(f"    #{err['id']} spurious: {spur_str}", file=sys.stderr)
        if n_err > 10:
            print(f"    ... and {n_err - 10} more", file=sys.stderr)

    if report.get("canonicalization_misses"):
        print(f"  Canon. misses:", file=sys.stderr)
        for m in report["canonicalization_misses"]:
            reason = m.get("reason", "unknown")
            if reason == "not_extracted_by_ner":
                print(f"    '{m['text']}' -> NER missed (not extracted)", file=sys.stderr)
            else:
                print(f"    '{m['text']}' -> expected '{m['expected']}', got '{m['got']}'", file=sys.stderr)

    if report.get("router_errors"):
        print(f"  Router misroutes:", file=sys.stderr)
        for e in report["router_errors"]:
            direction = "should route" if e["expected"] else "should NOT route"
            print(f"    #{e['id']} '{e['query']}' -> {direction} (got reason={e['reason']})", file=sys.stderr)

    print("=" * 60, file=sys.stderr)
    gate = report["thresholds"]["all_pass"]
    print(f"  GATE: {'PASS' if gate else 'FAIL'}", file=sys.stderr)
    print("=" * 60, file=sys.stderr)

    return 0 if gate else 1


if __name__ == "__main__":
    sys.exit(main())
