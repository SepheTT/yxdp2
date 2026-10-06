#!/usr/bin/env python3
"""Deterministic M4 content scoring. No model, database, or service calls."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import unicodedata
from decimal import Decimal
from pathlib import Path


DIMENSIONS = (
    "basic_info", "diagnosis", "medication_order", "lab_result",
    "exam_report", "vital_sign", "procedure", "billing",
)
PAGES = {
    "s1": set(range(1, 50)),
    "s2": set(range(1, 18)),
    "s3": set(range(25, 47)) | {
        1, 10, 14, 16, 18, 24, 53, 55, 60, 62, 63, 67,
        69, 74, 82, 85, 86, 91, 108, 110,
    },
    "s4": set(range(1, 81)),
    "s5": set(range(1, 44)),
}
FIELDS = {
    "basic_info": {"name", "value", "date"},
    "diagnosis": {"name", "code", "category", "assertion"},
    "medication_order": {"name", "order_type", "start_time", "stop_time", "dose", "unit", "route", "frequency", "combination"},
    "lab_result": {"name", "result", "unit", "reference_range", "abnormal_flag", "report_time", "sampling_time", "report_id"},
    "exam_report": {"name", "findings", "conclusion", "time", "report_id"},
    "vital_sign": {"name", "value", "unit", "time"},
    "procedure": {"name", "date", "details"},
    "billing": {"name", "code", "quantity", "unit", "unit_price", "amount", "date"},
}
LONG_TEXT = {"findings", "conclusion", "record_text"}
VERDICTS = {"gold_correct", "system_correct", "both_wrong", "undecidable", "not_countable"}
SEED = 20260927
SYSTEM_DIR = "system-facts-r12"  # overridden by --system-dir
ELECTRONIC_V2 = False  # opt-in: keep the original s1-s3 default comparison
LEGACY_PAIRING = False  # anchor existing pairs before using v2 forms on unmatched facts
SUPERSCRIPT_DIGITS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
UNIT_CASE = {"mg": "mg", "g": "g", "kg": "kg", "ng": "ng", "pg": "pg",
             "ml": "mL", "l": "L", "dl": "dL", "mmol": "mmol", "umol": "umol",
             "μmol": "μmol", "mol": "mol", "iu": "IU", "u": "U", "mmhg": "mmHg"}
MULTIPLICATIVE_FIELDS = {"unit", "result", "value", "dose", "reference_range",
                         "quantity", "amount", "unit_price"}


def normalize(value: object) -> str:
    if value is None:
        return ""
    return "".join(ch for ch in unicodedata.normalize("NFKC", str(value)) if not ch.isspace())


def equivalent_form(field: str, value: object) -> str:
    """V2 notation equivalence only; do not parse or round numeric values."""
    raw = "" if value is None else str(value)
    raw = re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]+", lambda m: "^" + m.group().translate(SUPERSCRIPT_DIGITS), raw)
    result = normalize(raw)
    if field in MULTIPLICATIVE_FIELDS:
        result = re.sub(r"(?<=\d)[×*xX](?=\d)", "×", result)
    if field == "unit":
        result = re.sub(r"^[×*xX](?=\d)", "×", result)
        result = re.sub(r"[A-Za-zμ]+", lambda m: UNIT_CASE.get(m.group().lower(), m.group()), result)
    if field == "reference_range":
        result = re.sub(r"[-‐‑‒–—―−]+", "-", result)
    return result


def long_text_equal(left: object, right: object) -> bool:
    """Use the longest common contiguous run; this is a strict reading of overlap."""
    a, b = normalize(left), normalize(right)
    if not a or not b:
        return a == b
    if len(a) > len(b):
        a, b = b, a
    needed = math.ceil(len(a) * 0.8)
    previous = [0] * (len(b) + 1)
    best = 0
    for char in a:
        current = [0] * (len(b) + 1)
        for j, other in enumerate(b, 1):
            if char == other:
                current[j] = previous[j - 1] + 1
                best = max(best, current[j])
        if best >= needed:
            return True
        previous = current
    return False


def field_equal(field: str, left: object, right: object) -> bool:
    if field in LONG_TEXT:
        return long_text_equal(left, right)
    if ELECTRONIC_V2 and not LEGACY_PAIRING:
        return equivalent_form(field, left) == equivalent_form(field, right)
    return normalize(left) == normalize(right)


def has_value(fields: dict, field: str) -> bool:
    return field in fields and normalize(fields[field]) != ""


# Revision 2026-09-27 (protocol §7): times and values are compared fields, not
# alignment gates. A misread time or value is a field error, not a miss plus an
# extra. Passes run from strict to relaxed; each pair records its pass.
PRIMARY = {"vital_sign": ("value",), "lab_result": ("result",)}
TIMES = {"vital_sign": ("time",), "lab_result": ("report_time", "sampling_time"),
         "medication_order": ("start_time",), "billing": ("date",), "procedure": ("date",),
         "exam_report": ("time",), "basic_info": ("date",)}
PASSES = ("exact", "exact_untimed", "value_differs", "containment")


def billing_compatible(gf: dict, sf: dict) -> bool:
    # The protocol says amount OR quantity. Prefer amount when both sides have it.
    if has_value(gf, "amount") and has_value(sf, "amount"):
        return field_equal("amount", gf["amount"], sf["amount"])
    if has_value(gf, "quantity") and has_value(sf, "quantity"):
        return field_equal("quantity", gf["quantity"], sf["quantity"])
    return not any(has_value(f, key) for f in (gf, sf) for key in ("amount", "quantity"))


def primary_equal(dim: str, gf: dict, sf: dict) -> bool:
    if dim == "billing":
        return billing_compatible(gf, sf)
    # Pair when the joint value+unit agrees OR the raw value agrees: a wrong unit
    # is then a field error, never a miss plus an extra.
    gv, sv = compare_view({"dimension": dim, "fields": gf}), compare_view({"dimension": dim, "fields": sf})
    if ELECTRONIC_V2 and not LEGACY_PAIRING:
        gfact, sfact = {"dimension": dim, "fields": gf}, {"dimension": dim, "fields": sf}
        return all(pair_equal(dim, key, gfact, sfact) or field_equal(key, gf.get(key), sf.get(key))
                   for key in PRIMARY.get(dim, ()))
    return all(field_equal(key, gv.get(key), sv.get(key)) or field_equal(key, gf.get(key), sf.get(key))
               for key in PRIMARY.get(dim, ()))


def times_equal(dim: str, gf: dict, sf: dict) -> bool:
    return all(field_equal(key, gf.get(key), sf.get(key)) for key in TIMES.get(dim, ()))


def match_kind(gold: dict, system: dict) -> str | None:
    """Return the strictest pass that pairs the two facts, or None."""
    if gold["page"] != system["page"] or gold["dimension"] != system["dimension"]:
        return None
    dim, gf, sf = gold["dimension"], gold["fields"], system["fields"]
    gn, sn = normalize(gf.get("name")), normalize(sf.get("name"))
    if not gn or not sn:
        return None
    same_primary = primary_equal(dim, gf, sf)
    if gn == sn:
        if same_primary:
            return "exact" if times_equal(dim, gf, sf) else "exact_untimed"
        timed = [k for k in TIMES.get(dim, ()) if has_value(gf, k) and has_value(sf, k)]
        if dim in PRIMARY and timed and times_equal(dim, gf, sf):
            return "value_differs"
        return None
    if (gn in sn or sn in gn) and same_primary:
        return "containment"
    return None


def align_once(golds: list[dict], systems: list[dict]) -> tuple[list[tuple[int, int, str]], list[int], list[int]]:
    """Page/dimension groups; strict passes first, stable input order, one-to-one."""
    used_g, used_s = set(), set()
    pairs = []
    for kind in PASSES:
        for gi, gold in enumerate(golds):
            if gi in used_g:
                continue
            for si, system in enumerate(systems):
                if si not in used_s and match_kind(gold, system) == kind:
                    used_g.add(gi)
                    used_s.add(si)
                    pairs.append((gi, si, kind))
                    break
    return pairs, [i for i in range(len(golds)) if i not in used_g], [i for i in range(len(systems)) if i not in used_s]


def align(golds: list[dict], systems: list[dict]) -> tuple[list[tuple[int, int, str]], list[int], list[int]]:
    if not ELECTRONIC_V2:
        return align_once(golds, systems)
    global LEGACY_PAIRING
    try:
        LEGACY_PAIRING = True
        pairs, remaining_g, remaining_s = align_once(golds, systems)
    finally:
        LEGACY_PAIRING = False
    # New notation equivalence may recover additional pairs, but must not
    # rearrange already paired repeated tests into artificial misses/extras.
    new_pairs, missing_g, extra_s = align_once(
        [golds[i] for i in remaining_g], [systems[i] for i in remaining_s])
    pairs.extend((remaining_g[gi], remaining_s[si], kind) for gi, si, kind in new_pairs)
    return pairs, [remaining_g[i] for i in missing_g], [remaining_s[i] for i in extra_s]


def compare_view(fact: dict) -> dict:
    """Fields as compared (protocol §7, 2026-09-27): dose and unit are one value,
    so "25mg" equals dose "25" plus unit "mg"."""
    fields = dict(fact["fields"])
    # Revision 2: a value and its unit are also one value for vitals and labs.
    joint = {"vital_sign": "value", "lab_result": "result"}.get(fact["dimension"])
    if joint and has_value(fields, joint):
        value, unit = str(fields[joint]), str(fields.get("unit") or "")
        if ELECTRONIC_V2 and not LEGACY_PAIRING and unit:
            value, unit = equivalent_form("unit", value), equivalent_form("unit", unit)
        if unit and not normalize(value).endswith(normalize(unit)):
            value += unit
        fields[joint] = value
        fields.pop("unit", None)
    if fact["dimension"] == "medication_order" and has_value(fields, "dose"):
        dose, unit = str(fields["dose"]), str(fields.get("unit") or "")
        if ELECTRONIC_V2 and not LEGACY_PAIRING and unit:
            dose, unit = equivalent_form("unit", dose), equivalent_form("unit", unit)
        if unit and not normalize(dose).endswith(normalize(unit)):
            dose += unit
        fields["dose"] = dose
        fields.pop("unit", None)
    return fields


JOINT = {"vital_sign": "value", "lab_result": "result", "medication_order": "dose"}


def pair_equal(dim: str, field: str, gold: dict, system: dict) -> bool:
    """Compare one field of a pair. For a value+unit field, a side that carries no
    unit at all is compared on the value alone: a missing unit is incompleteness,
    which the protocol keeps out of field accuracy."""
    gv, sv = compare_view(gold), compare_view(system)
    if ELECTRONIC_V2 and JOINT.get(dim) == field and (
        equivalent_form("unit", gv.get(field)) == equivalent_form("unit", sv.get(field))
    ):
        return True
    if field_equal(field, gv.get(field), sv.get(field)):
        return True
    if JOINT.get(dim) == field:
        gf, sf = gold["fields"], system["fields"]
        unitless = not has_value(gf, "unit") or not has_value(sf, "unit")
        return unitless and field_equal(field, gf.get(field), sf.get(field))
    return False


def comparable_fields(gold: dict, system: dict) -> list[str]:
    gf, sf = compare_view(gold), compare_view(system)
    return sorted(k for k in gf.keys() & sf.keys() if has_value(gf, k) and has_value(sf, k))


def different_fields(gold: dict, system: dict) -> list[str]:
    gf, sf = compare_view(gold), compare_view(system)
    return [k for k in sorted(gf.keys() | sf.keys())
            if has_value(gf, k) != has_value(sf, k)
            or (has_value(gf, k) and has_value(sf, k) and not pair_equal(gold["dimension"], k, gold, system))] + (
        # A unit present on one side only is shown for adjudication (incompleteness),
        # though it does not count against field accuracy.
        ["unit"] if gold["dimension"] in JOINT and "unit" not in gf and "unit" not in sf
        and has_value(gold["fields"], "unit") != has_value(system["fields"], "unit")
        and not field_equal(JOINT[gold["dimension"]], gf.get(JOINT[gold["dimension"]]), sf.get(JOINT[gold["dimension"]]))
        and not (ELECTRONIC_V2 and equivalent_form("unit", gf.get(JOINT[gold["dimension"]]))
                 == equivalent_form("unit", sf.get(JOINT[gold["dimension"]])))
        and pair_equal(gold["dimension"], JOINT[gold["dimension"]], gold, system)
        else [])


def stable_id(sample: str, kind: str, gold: dict | None, system: dict | None) -> str:
    payload = [sample, kind, gold["source_index"] if gold else None,
               gold["page"] if gold else None, system["fact_id"] if system else None,
               system["source_index"] if system else None]
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def public_gold(gold: dict | None) -> dict | None:
    return None if gold is None else gold["entry"]


def public_system(system: dict | None) -> dict | None:
    return None if system is None else system["entry"]


def item(sample: str, kind: str, gold: dict | None, system: dict | None,
         fields: list[str], pairing: str | None = None) -> dict:
    return {
        "id": stable_id(sample, kind, gold, system), "type": kind,
        "page": gold["page"] if gold else system["page"],
        "dimension": gold["dimension"] if gold else system["dimension"],
        "gold": public_gold(gold), "system": public_system(system),
        "gold_index": gold["source_index"] if gold else None,
        "system_index": system["source_index"] if system else None,
        "different_fields": fields,
        "containment_match": pairing == "containment",
    }


def initial_comparison(sample: str, golds: list[dict], systems: list[dict]) -> tuple[list[dict], list[dict]]:
    pairs, missing_g, extra_s = align(golds, systems)
    disagreements, agreements = [], []
    for gi, si, pairing in pairs:
        gold, system = golds[gi], systems[si]
        differences = different_fields(gold, system)
        dest = disagreements if differences else agreements
        dest.append(item(sample, "field_mismatch" if differences else "agreement",
                         gold, system, differences, pairing))
    disagreements.extend(item(sample, "missed", golds[i], None, []) for i in missing_g)
    disagreements.extend(item(sample, "extra", None, systems[i], []) for i in extra_s)
    return disagreements, agreements


def agreement_sample(agreements: list[dict]) -> list[dict]:
    ids = sorted(agreements, key=lambda x: x["id"])
    rng = random.Random(SEED)
    rng.shuffle(ids)
    return sorted(ids[:math.ceil(len(ids) * 0.1)], key=lambda x: x["id"])


SCHEMA_GAPS: list[dict] = []


def validate_fields(dimension: str, fields: dict) -> None:
    if not isinstance(fields, dict) or not set(fields) <= FIELDS[dimension]:
        raise ValueError(f"invalid fields for {dimension}: {fields!r}")


def load_gold(base: Path, sample: str) -> tuple[list[dict], list[int], list[dict]]:
    golds, covered, illegible = [], [], []
    folder = base / "gold-candidates" / sample
    for path in sorted(folder.glob("p*.json")):
        match = re.fullmatch(r"p(\d{3})\.json", path.name)
        if not match:
            raise ValueError(f"invalid gold filename: {path}")
        page = int(match.group(1))
        if page not in PAGES[sample]:
            raise ValueError(f"gold page outside frozen checklist: {path}")
        doc = json.loads(path.read_text(encoding="utf-8"))
        if doc.get("sample") != sample or doc.get("page") != page:
            raise ValueError(f"gold identity mismatch: {path}")
        covered.append(page)
        for index, entry in enumerate(doc["facts"]):
            dim = entry["dimension"]
            if dim not in DIMENSIONS or entry.get("certainty") not in ("clear", "uncertain"):
                raise ValueError(f"invalid gold fact: {path}:{index}")
            # Empty strings state nothing. Fields outside the system schema are real
            # page content the system cannot hold: report them as schema gaps.
            fields = {k: v for k, v in entry["fields"].items() if isinstance(v, str) and v.strip()}
            for key in sorted(set(fields) - FIELDS[dim]):
                SCHEMA_GAPS.append({"sample": sample, "page": page, "dimension": dim,
                                    "field": key, "value": fields.pop(key)})
            validate_fields(dim, fields)
            golds.append({"page": page, "dimension": dim, "fields": fields,
                          "entry": entry, "source_index": [page, index]})
        for entry in doc.get("illegible", []):
            illegible.append({"page": page, "description": entry.get("description", ""),
                              "reason": entry.get("reason", "")})
    return golds, covered, illegible


def load_system(base: Path, sample: str, covered: list[int]) -> list[dict]:
    source = base / SYSTEM_DIR / f"{sample}.json"
    data = json.loads(source.read_text(encoding="utf-8"))
    result = []
    for index, entry in enumerate(data):
        first = entry.get("sources") or []
        page = first[0].get("page_no") if first else entry.get("page_no")
        if page not in PAGES[sample] or page not in covered:
            continue
        dim = entry["dimension"]
        if dim not in DIMENSIONS:
            raise ValueError(f"invalid system dimension: {sample}:{index}")
        result.append({"page": page, "dimension": dim, "fields": entry["fields"],
                       "entry": entry, "source_index": index, "fact_id": entry.get("fact_id")})
    return result


def corrected_gold(original: dict | None, corrected: dict | None, system: dict | None) -> dict:
    if corrected is None:
        if system is None:
            raise ValueError("corrected gold required without a system fact")
        return {"page": system["page"], "dimension": system["dimension"],
                "fields": system["fields"], "entry": {"dimension": system["dimension"], "fields": system["fields"]},
                "source_index": [system["page"], "corrected", system["source_index"]]}
    if not isinstance(corrected, dict):
        raise ValueError("corrected must be a gold fact object")
    dimension = corrected.get("dimension", original["dimension"] if original else system["dimension"])
    page = corrected.get("page", original["page"] if original else system["page"])
    if dimension not in DIMENSIONS or page != (original["page"] if original else system["page"]):
        raise ValueError("correction must keep the same page and a valid dimension")
    fields = corrected.get("fields")
    validate_fields(dimension, fields)
    return {"page": page, "dimension": dimension, "fields": fields,
            "entry": corrected, "source_index": original["source_index"] if original else [page, "corrected", system["source_index"]]}


def apply_adjudications(sample: str, golds: list[dict], systems: list[dict],
                        disagreements: list[dict], sampled: list[dict], adjudications: dict
                        ) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    known = {x["id"]: x for x in disagreements + sampled}
    unknown = set(adjudications) - set(known)
    if unknown:
        raise ValueError(f"unknown adjudication IDs for {sample}: {sorted(unknown)}")
    gold_by_index = {tuple(g["source_index"]): g for g in golds}
    system_by_index = {s["source_index"]: s for s in systems}
    undecidable, awaiting_correction = [], []
    for ident, decision in sorted(adjudications.items()):
        verdict = decision.get("verdict")
        if verdict not in VERDICTS:
            raise ValueError(f"invalid verdict: {ident}")
        entry = known[ident]
        gold = gold_by_index.get(tuple(entry["gold_index"])) if entry["gold_index"] is not None else None
        system = system_by_index.get(entry["system_index"]) if entry["system_index"] is not None else None
        gkey = tuple(gold["source_index"]) if gold else None
        skey = system["source_index"] if system else None
        if verdict in ("undecidable", "not_countable"):
            if gkey is not None:
                gold_by_index.pop(gkey, None)
            if skey is not None:
                system_by_index.pop(skey, None)
            if verdict == "undecidable":
                undecidable.append({"id": ident, "page": entry["page"],
                                    "reason": decision.get("note", ""), "type": entry["type"]})
        elif verdict == "system_correct":
            if gkey is not None:
                gold_by_index.pop(gkey, None)
            if gold is not None and system is None and "corrected" not in decision:
                continue  # The candidate was a false positive.
            replacement = corrected_gold(gold, decision.get("corrected"), system)
            gold_by_index[tuple(replacement["source_index"])] = replacement
        elif verdict == "both_wrong":
            if gkey is not None:
                gold_by_index.pop(gkey, None)
            if "corrected" not in decision:
                if skey is not None:
                    system_by_index.pop(skey, None)
                awaiting_correction.append({"id": ident, "page": entry["page"],
                                            "reason": decision.get("note", "")})
                continue
            replacement = corrected_gold(gold, decision["corrected"], system)
            gold_by_index[tuple(replacement["source_index"])] = replacement
    return list(gold_by_index.values()), list(system_by_index.values()), undecidable, awaiting_correction


def metric(golds: list[dict], systems: list[dict]) -> dict:
    pairs, _, _ = align(golds, systems)
    result = {"recall_n": len(pairs), "recall_d": len(golds),
              "field_n": 0, "field_d": 0, "needs_review": sum(s["entry"].get("quality") == "needs_review" for s in systems),
              "containment": sum(kind == "containment" for _, _, kind in pairs)}
    for gi, si, _ in pairs:
        fields = comparable_fields(golds[gi], systems[si])
        result["field_d"] += len(fields)
        result["field_n"] += sum(pair_equal(golds[gi]["dimension"], f, golds[gi], systems[si]) for f in fields)
    return result


# Policy B operates within one frozen admission snapshot. It never uses system
# predictions as evidence to remove gold, and never changes legacy pairing.
BODY_LAB_DOCUMENTS = {"入院记录", "出院记录", "日常病程记录", "首次病程记录",
                      "术后首次病程记录", "查房记录", "麻醉记录", "麻醉小结",
                      "术前讨论", "会诊记录", "手术记录", "正文（混合文书）"}


def policy_b_page_types(snapshot: dict) -> dict[int, str]:
    """Unique type or all-body ownership qualifies; report/body mixtures stay unknown."""
    types = {}
    for doc in snapshot["documents"]:
        for page in range(doc["start_page"], doc["end_page"] + 1):
            types.setdefault(page, set()).add(doc["document_type"])
    return {page: next(iter(values)) if len(values) == 1 else
            "正文（混合文书）" if values <= BODY_LAB_DOCUMENTS else "未识别"
            for page, values in types.items()}


def lab_name(value: object) -> str:
    return re.sub(r"^[★*]+", "", normalize(value))


def lab_value(value: object) -> tuple[str, object]:
    text = normalize(value)
    # Exact mathematical decimal equality, no rounding, thresholds or clinical
    # synonym inference. Comparators/qualitative values stay literal.
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", text):
        return "number", Decimal(text)
    return "literal", text


def lab_date(fields: dict) -> tuple[str, str]:
    dates = set()
    for key in ("sampling_time", "report_time"):
        text = normalize(fields.get(key))
        if not text:
            continue
        match = re.fullmatch(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})(?:日)?(?:[T ]?\d{1,2}:\d{2}(?::\d{2})?)?", text)
        if not match:
            return "uncertain", ""
        from datetime import date
        try:
            dates.add(date(*map(int, match.groups())).isoformat())
        except ValueError:
            return "uncertain", ""
    if len(dates) > 1:
        return "uncertain", ""
    return ("dated", next(iter(dates))) if dates else ("absent", "")


def lab_policy_b(golds: list[dict], page_types: dict[int, str]) -> tuple[list[dict], dict]:
    """Remove proven body copies; retain unmatched and ambiguous gold.

    Exact name except whitespace/NFKC/leading test markers. Units, when both
    present, must agree. If repeated tests exist, require a unique dated event;
    absent/contradictory times, multiple reports on a date or date conflicts
    retain the body denominator. A single undated report is enough only when
    neither side asserts an incompatible date. Uncertain gold is no proof.
    """
    originals = [g for g in golds if g["dimension"] == "lab_result"
                 and page_types.get(g["page"]) == "检验报告"]
    stats = {"body_total": 0, "original_already_present": 0, "body_only": 0,
             "ambiguous_retained": 0, "unknown_type_retained": 0,
             "by_document_type": {}}
    kept = []
    for g in golds:
        dtype = page_types.get(g["page"], "未识别")
        if g["dimension"] != "lab_result" or dtype not in BODY_LAB_DOCUMENTS:
            kept.append(g)
            if g["dimension"] == "lab_result" and dtype == "未识别":
                stats["unknown_type_retained"] += 1
            continue
        stats["body_total"] += 1
        f = g["fields"]
        named = [r for r in originals if lab_name(r["fields"].get("name")) == lab_name(f.get("name")) and lab_name(f.get("name"))]
        candidates = [r for r in named if r["entry"].get("certainty", "clear") == "clear"
                      and normalize(f.get("result"))
                      and lab_value(r["fields"].get("result")) == lab_value(f["result"])
                      and (not has_value(f, "unit") or not has_value(r["fields"], "unit")
                           or equivalent_form("unit", f["unit"]) == equivalent_form("unit", r["fields"]["unit"]))]
        status, day = lab_date(f)
        duplicate = False
        if candidates and status != "uncertain" and g["entry"].get("certainty", "clear") == "clear":
            if len(named) == 1:
                other_status, other_day = lab_date(named[0]["fields"])
                duplicate = other_status != "uncertain" and (
                    status == other_status == "absent" or
                    other_status == "dated" and (status == "absent" or day == other_day))
            elif status == "dated":
                dated = [r for r in named if lab_date(r["fields"]) == ("dated", day)]
                # Unknown dates may be another event on this same day.
                duplicate = (len(dated) == 1 and dated[0] in candidates
                             and all(lab_date(r["fields"])[0] == "dated"
                                     and r["entry"].get("certainty", "clear") == "clear" for r in named))
        category = "original_already_present" if duplicate else "ambiguous_retained" if candidates else "body_only"
        stats[category] += 1
        counts = stats["by_document_type"].setdefault(dtype, {"original_already_present": 0, "body_only": 0, "ambiguous_retained": 0})
        counts[category] += 1
        if not duplicate:
            kept.append(g)
    return kept, stats


def policy_b_metric(golds: list[dict], systems: list[dict], kept: list[dict]) -> dict:
    """Same legacy alignments: excluded copies cannot steal/reassign a match."""
    pairs, _, _ = align(golds, systems)
    keep_ids = {tuple(g["source_index"]) for g in kept}
    legacy = metric(golds, systems)
    retained = [(gi, si) for gi, si, _ in pairs if tuple(golds[gi]["source_index"]) in keep_ids]
    return {"recall_n": len(retained), "recall_d": len(kept),
            "excluded_gold": len(golds) - len(kept),
            "excluded_matched": len(pairs) - len(retained),
            "legacy_field_n": legacy["field_n"], "legacy_field_d": legacy["field_d"]}


def critical_field(dimension: str, field: str, gold: dict | None = None) -> bool:
    if dimension == "basic_info":
        identity = {"姓名", "性别", "年龄", "病案号", "住院号", "身份证号", "入院日期", "出院日期"}
        return field in {"name", "value", "date"} and gold is not None and normalize(gold["fields"].get("name")) in identity
    return ((dimension == "medication_order" and field in {"name", "dose", "unit"})
            or (dimension == "lab_result" and field in {"result", "unit"})
            or field in {"time", "date", "start_time", "stop_time", "report_time", "sampling_time"})


def critical_errors(sample: str, golds: list[dict], systems: list[dict],
                    disagreements: list[dict], sampled: list[dict], decisions: dict) -> list[dict]:
    errors = []
    adjudicated_system_indices = {x["system_index"] for x in disagreements + sampled
                                  if x["system_index"] is not None
                                  and decisions.get(x["id"], {}).get("verdict") in {"gold_correct", "system_correct", "both_wrong"}}
    pairs, _, extra = align(golds, systems)
    for gi, si, _ in pairs:
        g, s = golds[gi], systems[si]
        if s["entry"].get("quality") != "confirmed" or s["source_index"] not in adjudicated_system_indices:
            continue
        fields = [f for f in different_fields(g, s) if critical_field(g["dimension"], f, g)]
        if fields:
            errors.append({"page": g["page"], "dimension": g["dimension"], "fields": fields,
                           "gold": g["entry"], "system": s["entry"]})
    # An adjudicated, unpaired assertion is an incorrect inclusion or value.
    for si in extra:
        s = systems[si]
        if s["entry"].get("quality") != "confirmed":
            continue
        if s["source_index"] in adjudicated_system_indices:
            fields = [f for f in s["fields"] if critical_field(s["dimension"], f, s)]
            if fields:
                errors.append({"page": s["page"], "dimension": s["dimension"],
                               "fields": sorted(fields), "gold": None, "system": s["entry"]})
    return errors


def ratio(n: int, d: int) -> str:
    return "N/A" if d == 0 else f"{n}/{d} ({n / d:.2%})"


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


GROUPED: dict = {}


def score(base: Path, samples: list[str] | None = None,
          output_dir: Path | None = None, coverage_file: Path | None = None,
          lab_policy_b_snapshot_dir: Path | None = None, counts_only: bool = False) -> str:
    samples = samples or ["s1", "s2", "s3"]
    canonical = Path(__file__).resolve().parent
    output_dir = output_dir or (base / "score-m4-output" if base.resolve() == canonical else base)
    repo = canonical.parents[2]
    if base.resolve() == repo or repo in base.resolve().parents:
        raise ValueError("patient gold must stay outside the repository")
    safe_counts = counts_only and ((repo / ".codex-out").resolve() == output_dir.resolve()
                                 or (repo / ".codex-out").resolve() in output_dir.resolve().parents)
    if not safe_counts and (output_dir.resolve() == repo or repo in output_dir.resolve().parents):
        raise ValueError("patient gold and scoring outputs must stay outside the repository")
    if (output_dir / "report-m4.md").resolve() == (canonical / "report-m4.md").resolve():
        raise ValueError("evaluation/report-m4.md is protected; choose another --output-dir")
    coverage_file = coverage_file or base / "transcript-coverage.json"
    GROUPED.clear()
    SCHEMA_GAPS.clear()
    lines = ["# M4 第三层内容验收评分", "", "**状态：候选答案与判定仍须人工核实。尚未完成 Claude 判定和用户抽查时，不能宣布验收通过。**", "",
             f"被评系统结果：`{SYSTEM_DIR}`。", "",
             f"本次样例：{', '.join(samples)}。已有判定修订写入候选答案的部分直接沿用；本次不改判定文件。", "",
             "口径：仅纳入冻结清单中已有候选答案文件的页面；其余页面不进入暂定分母，也不把系统事实判为多抽。", "",
             "协议歧义的严格解释：名称包含配对仅在其余关键字段相同的前提下进行；缺失的关键字段仅在两边均缺失时视为相同。费用先比双方都有的金额，否则比双方都有的数量。长文本使用规范化后最长连续公共片段长度 ÷ 较短文本长度 ≥80%；单边缺值列为字段不一致，但不进入字段准确率分母。", "",
             "验收线仅适用于电子版且转录完整的页：召回率 ≥95%；字段准确率 ≥98%；关键事实不得有已确认但实际错误。出处跳转需另行按原页抽查，本脚本不作证明。", ""]
    policy_b = {}
    page_types_by_sample = {}
    total = {"recall_n": 0, "recall_d": 0, "field_n": 0, "field_d": 0}
    for sample in samples:
        golds, covered, illegible = load_gold(base, sample)
        if sample in {"s4", "s5"} and set(covered) != PAGES[sample]:
            raise ValueError(f"{sample} gold candidates incomplete: {len(covered)}/{len(PAGES[sample])} pages")
        systems = load_system(base, sample, covered)
        disagreements, agreements = initial_comparison(sample, golds, systems)
        sampled = agreement_sample(agreements)
        if not counts_only:
            write_json(output_dir / "disagreements" / f"{sample}.json", disagreements)
            write_json(output_dir / "agreement-sample" / f"{sample}.json", sampled)
        adjudication_path = base / "adjudication" / f"{sample}.json"
        decisions = json.loads(adjudication_path.read_text(encoding="utf-8")) if adjudication_path.exists() else {}
        if not isinstance(decisions, dict):
            raise ValueError(f"adjudication must be a JSON object: {adjudication_path}")
        adjusted_g, adjusted_s, undecidable, awaiting_correction = apply_adjudications(sample, golds, systems, disagreements, sampled, decisions)
        GROUPED[sample] = (adjusted_g, adjusted_s)
        if lab_policy_b_snapshot_dir is not None:
            snapshot = json.loads((lab_policy_b_snapshot_dir / f"{sample}.snapshot.json").read_text(encoding="utf-8"))
            page_types_by_sample[sample] = policy_b_page_types(snapshot)
            kept, counts = lab_policy_b(adjusted_g, page_types_by_sample[sample])
            policy_b[sample] = (kept, counts)
        errors = critical_errors(sample, adjusted_g, adjusted_s, disagreements, sampled, decisions)
        pending = sum(x["id"] not in decisions for x in disagreements)
        lines.extend([f"## {sample}", "", f"候选答案：{len(covered)}/{len(PAGES[sample])} 页；已覆盖页：{', '.join(map(str, covered)) or '无'}。",
                      f"不一致 {len(disagreements)} 条，未判定 {pending} 条；一致 {len(agreements)} 条，固定种子抽样 {len(sampled)} 条，其中待复核 {sum(x['id'] not in decisions for x in sampled)} 条。",
                      f"包含配对 {sum(x['containment_match'] for x in disagreements + agreements)} 条（原始对齐）；待核对系统条目 {sum(s['entry'].get('quality') == 'needs_review' for s in systems)} 条（已有候选页）。",
                      f"原页不可辨认 {len(illegible)} 条；判定不可判定 {len(undecidable)} 条；两边都错但待修正 {len(awaiting_correction)} 条；判定不计数 {sum(d.get('verdict') == 'not_countable' for d in decisions.values())} 条。", "",
                      "| 维度 | 召回率 | 字段准确率 | 待核对 | 包含配对 |", "|---|---:|---:|---:|---:|"])
        for dim in DIMENSIONS:
            m = metric([g for g in adjusted_g if g["dimension"] == dim],
                       [s for s in adjusted_s if s["dimension"] == dim])
            for key in total:
                total[key] += m[key]
            lines.append(f"| {dim} | {ratio(m['recall_n'], m['recall_d'])} | {ratio(m['field_n'], m['field_d'])} | {m['needs_review']} | {m['containment']} |")
        sample_metric = metric(adjusted_g, adjusted_s)
        lines.extend(["", f"样例全候选页诊断合计：召回率 {ratio(sample_metric['recall_n'], sample_metric['recall_d'])}；字段准确率 {ratio(sample_metric['field_n'], sample_metric['field_d'])}。验收判断见下方电子版完整页分组。", "",
                      "### 已确认但错误的关键事实", ""])
        if errors:
            for error in errors:
                lines.append(f"- 第 {error['page']} 页 {error['dimension']}，字段 {', '.join(error['fields'])}：标准答案 {json.dumps(error['gold'], ensure_ascii=False)}；系统 {json.dumps(error['system'], ensure_ascii=False)}")
        else:
            lines.append("- 当前已判定范围内无；未判定项仍可能发现错误。")
        lines.extend(["", "### 不可判定", ""])
        for entry in illegible:
            lines.append(f"- 第 {entry['page']} 页：{entry['description']}；原因：{entry['reason']}")
        for entry in undecidable:
            lines.append(f"- 第 {entry['page']} 页，{entry['id']}：{entry['reason'] or '未注明原因'}")
        if not illegible and not undecidable:
            lines.append("- 无记录。")
        lines.extend(["", "### 两边都错、待修正标准答案", ""])
        for entry in awaiting_correction:
            lines.append(f"- 第 {entry['page']} 页，{entry['id']}：暂不计分；{entry['reason'] or '未注明原因'}")
        if not awaiting_correction:
            lines.append("- 无记录。")
        lines.append("")
    lines.extend(["## 所选样例暂定合计（全部候选页，仅供诊断）", "", f"召回率 {ratio(total['recall_n'], total['recall_d'])}；字段准确率 {ratio(total['field_n'], total['field_d'])}。", "",
                  "当前数字仅覆盖已生成候选页，并按已有判定修正；未判定不一致仍按候选答案暂计。尚未完成 Claude 判定和用户抽查时，不能宣布验收通过。", ""])
    lines.extend(["## 系统字段缺口", "", "原页上有、但系统字段定义里没有的信息（候选答案中出现的字段，已从评分中剔除）：", ""])
    gaps: dict = {}
    for gap in SCHEMA_GAPS:
        gaps.setdefault((gap["dimension"], gap["field"]), []).append(f"{gap['sample']} 第{gap['page']}页")
    for (dim, field), where in sorted(gaps.items()):
        lines.append(f"- {dim}.{field}：{len(where)} 处（{'、'.join(where[:6])}{'…' if len(where) > 6 else ''}）")
    if not gaps:
        lines.append("- 无记录。")
    lines.append("")
    coverage_path = coverage_file
    metrics_data: dict[str, dict] = {}
    if coverage_path.exists():
        coverage = json.loads(coverage_path.read_text(encoding="utf-8"))
        modern = all("page_type" in v for sample in samples for v in coverage.get(sample, {}).values())
        page_rule = ("有 text_layer（含 text_layer+ocr）的页为电子版；只有 OCR 的页为扫描页。转录不全优先单列。单元没有可靠的事实级来源绑定，因此嵌图内容不另行推断分组。"
                     if ELECTRONIC_V2 else
                     "只含 text_layer 为电子版，含 OCR 为扫描或混合。转录不全优先单列；扫描或混合页即使转录完整也不适用电子版验收线。")
        lines.extend(["## 按页面类型与转录完整性分组（协议第 7 节）", "",
                      "页面类型依据 content_units.csv 每条单元的 recognition_method 或 source_json.method／quality_json.recognition_method：" + page_rule + "无转录单元、无法判明来源的页保守列入转录不全组。", "",
                      "| 样例 | 分组 | 维度 | 页数 | 召回率 | 字段准确率 |", "|---|---|---|---:|---:|---:|"])
        for sample in samples:
            pages = coverage.get(sample, {})
            metrics_data[sample] = {}
            missing = PAGES[sample] - {int(p) for p in pages}
            if missing:
                raise ValueError(f"coverage missing checklist pages for {sample}: {sorted(missing)}")
            scan_label = "扫描页" if ELECTRONIC_V2 else "扫描或混合页"
            scan_type = "scan" if ELECTRONIC_V2 else "scan_or_mixed"
            groups = (("电子版完整页（验收线适用）", lambda v: v["complete"] and v["page_type"] == "electronic"),
                      (scan_label, lambda v: v["complete"] and v["page_type"] == scan_type),
                      ("转录不全页", lambda v: not v["complete"])) if modern else (
                      ("转录完整", lambda v: v["complete"]), ("转录不全", lambda v: not v["complete"]))
            for label, predicate in groups:
                chosen = {int(p) for p, v in pages.items() if predicate(v)}
                metrics_data[sample][label] = {"pages": sorted(chosen), "dimensions": {}}
                if sample in policy_b:
                    kept, counts = policy_b[sample]
                    all_gold, all_system = GROUPED[sample]
                    group_gold = [x for x in all_gold if x["page"] in chosen]
                    group_system = [x for x in all_system if x["page"] in chosen]
                    b_metrics = {}
                    for b_dim in ("合计", "lab_result"):
                        select = lambda x: b_dim == "合计" or x["dimension"] == b_dim
                        b_metrics[b_dim] = policy_b_metric(
                            [x for x in group_gold if select(x)], [x for x in group_system if select(x)],
                            [x for x in kept if x["page"] in chosen and select(x)])
                    # Classify against all admission originals, then select body counts
                    # within this page group (do not lose originals on other pages).
                    excluded = {tuple(x["source_index"]) for x in all_gold} - {tuple(x["source_index"]) for x in kept}
                    body = [x for x in group_gold if x["dimension"] == "lab_result" and page_types_by_sample[sample].get(x["page"]) in BODY_LAB_DOCUMENTS]
                    metrics_data[sample][label]["lab_policy_b"] = {
                        "dimensions": b_metrics, "body_total": len(body),
                        "original_already_present": sum(tuple(x["source_index"]) in excluded for x in body),
                        "body_retained": sum(tuple(x["source_index"]) not in excluded for x in body)}
                for dim in ("合计", *DIMENSIONS):
                    g = [x for x in GROUPED[sample][0] if x["page"] in chosen and (dim == "合计" or x["dimension"] == dim)]
                    sy = [x for x in GROUPED[sample][1] if x["page"] in chosen and (dim == "合计" or x["dimension"] == dim)]
                    m = metric(g, sy)
                    metrics_data[sample][label]["dimensions"][dim] = m
                    lines.append(f"| {sample} | {label} | {dim} | {len(chosen) if dim == '合计' else '—'} | {ratio(m['recall_n'], m['recall_d'])} | {ratio(m['field_n'], m['field_d'])} |")
            if modern:
                lines.extend(["", f"{sample} 分组页号：" + "；".join(
                    f"{label} {','.join(str(p) for p in sorted(int(p) for p, v in pages.items() if predicate(v))) or '无'}"
                    for label, predicate in groups), ""])
        lines.append("")
    else:
        raise FileNotFoundError(f"coverage file required: {coverage_path}")
    if policy_b:
        lines.extend(["## 化验口径 B（2026-10-06）", "",
                      "旧口径全部保留。B 仅减少已证明原单重复的正文召回分母及对应已匹配分子；字段准确率仍报旧口径。原单匹配只用同一住院金标，重复检测日期或项目歧义保留分母。", "",
                      "B 化验召回验收线为 90%（tasks/acceptance-criteria-2026-10-05.md，2026-10-06）；总召回仅作辅助统计。仅正文未匹配是有限字面规则未找到原单同名同值，未证明医学别名或概括性描述不存在。", "",
                      "| 样例 | 原单已有正文 | 仅正文未匹配 | 歧义保留 | 分组 | B 化验召回 | B 总召回 |",
                      "|---|---:|---:|---:|---|---:|---:|"])
        for sample, (_, counts) in policy_b.items():
            metrics_data[sample]["lab_policy_b_classification"] = counts
            for label, group in list(metrics_data[sample].items()):
                if "lab_policy_b" not in group:
                    continue
                b = group["lab_policy_b"]["dimensions"]
                lab, overall = b["lab_result"], b["合计"]
                lines.append(f"| {sample} | {counts['original_already_present']} | {counts['body_only']} | {counts['ambiguous_retained']} | {label} | {ratio(lab['recall_n'], lab['recall_d'])} | {ratio(overall['recall_n'], overall['recall_d'])} |")
    if counts_only:
        lines = ["# M4 counts only", "", "候选金标，非真实新双轮验收。旧口径字段指标保留。", "",
                 "| 样例 | 分组 | 口径 | 维度 | 召回 |", "|---|---|---|---|---:|"]
        for sample, groups in metrics_data.items():
            for label, group in groups.items():
                if "dimensions" not in group:
                    continue
                for dimension in ("合计", "lab_result"):
                    old = group["dimensions"][dimension]
                    lines.append(f"| {sample} | {label} | 旧 | {dimension} | {ratio(old['recall_n'], old['recall_d'])} |")
                    if "lab_policy_b" in group:
                        b = group["lab_policy_b"]["dimensions"][dimension]
                        lines.append(f"| {sample} | {label} | B | {dimension} | {ratio(b['recall_n'], b['recall_d'])} |")
    report = "\n".join(lines)
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / "metrics.json", metrics_data)
    (output_dir / "report-m4.md").write_text(report, encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evaluation-dir", type=Path, required=True)
    parser.add_argument("--system-dir", default="system-facts-r12",
                        help="system facts directory under the evaluation dir, e.g. system-facts-r13")
    parser.add_argument("--samples", nargs="+", choices=tuple(PAGES), default=["s1", "s2", "s3"])
    parser.add_argument("--output-dir", type=Path, help="isolated report/intermediate directory; defaults to evaluation/score-m4-output for the canonical evaluation directory")
    parser.add_argument("--coverage-file", type=Path, help="transcript coverage JSON; defaults to evaluation/transcript-coverage.json")
    parser.add_argument("--electronic-v2", action="store_true", help="opt in to the notation and page-group revisions in protocol section 7")
    parser.add_argument("--counts-only", action="store_true", help="write aggregate counts only; safe output under .codex-out")
    parser.add_argument("--lab-policy-b-snapshot-dir", type=Path,
                        help="opt in to additional Policy B metrics using same-admission frozen M3 snapshot document types")
    args = parser.parse_args()
    global SYSTEM_DIR, ELECTRONIC_V2
    SYSTEM_DIR = args.system_dir
    ELECTRONIC_V2 = args.electronic_v2
    score(args.evaluation_dir, args.samples, args.output_dir, args.coverage_file, args.lab_policy_b_snapshot_dir, args.counts_only)


if __name__ == "__main__":
    main()
