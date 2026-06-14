#!/usr/bin/env python3
"""Read-only helper tools for the PPI-Single agentic skill."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any


SCRIPT_PATH = Path(__file__).resolve()
SKILL_DIR = SCRIPT_PATH.parent.parent
DEFAULT_DB = SKILL_DIR / "references/ppi_distilled_kb.sqlite"

INDICATION_TAG_ALIASES = {
    "GERD": {"GERD", "reflux_esophagitis", "erosive_esophagitis", "symptomatic_gerd"},
    "reflux_esophagitis": {"GERD", "reflux_esophagitis", "erosive_esophagitis"},
    "erosive_esophagitis": {"GERD", "reflux_esophagitis", "erosive_esophagitis"},
    "symptomatic_gerd": {"GERD", "reflux_esophagitis", "symptomatic_gerd"},
    "peptic_ulcer": {
        "peptic_ulcer",
        "gastric_ulcer",
        "duodenal_ulcer",
        "anastomotic_ulcer",
    },
    "gastric_ulcer": {"peptic_ulcer", "gastric_ulcer"},
    "duodenal_ulcer": {"peptic_ulcer", "duodenal_ulcer"},
    "anastomotic_ulcer": {"peptic_ulcer", "anastomotic_ulcer"},
}


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def _loads(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


def _dump(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False))


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _contains_any(text: str, keywords: list[str]) -> list[str]:
    lowered = text.lower()
    return [kw for kw in keywords if kw and kw.lower() in lowered]


def _split_tags(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in re.split(r"[,，;；\s]+", value) if item.strip()]


def _normalize_route(value: Any) -> str:
    text = _text(value).lower()
    if not text:
        return ""
    if text in {"oral", "po"} or "口服" in text:
        return "oral"
    if text in {"iv_drip", "intravenous_drip"} or "静脉滴注" in text or "静滴" in text:
        return "iv_drip"
    if text in {"iv", "injection"} or "注射" in text:
        return "injection"
    return text


def _parse_days(value: Any) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value)
    match = re.search(r"(\d+(?:\.\d+)?)", text)
    if not match:
        return None
    return int(float(match.group(1)))


def _first(row: dict[str, Any], aliases: list[str]) -> Any:
    for key in aliases:
        if key in row and row[key] not in (None, ""):
            return row[key]
    return None


def _load_input(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _extract_rows(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if not isinstance(data, dict):
        return []
    for key in ("records", "prescriptions", "rows", "data", "items"):
        value = data.get(key)
        if isinstance(value, list):
            return [row for row in value if isinstance(row, dict)]
    if isinstance(data.get("drugs"), list):
        patient = {k: v for k, v in data.items() if k != "drugs"}
        return [{**patient, "drugs": data["drugs"]}]
    return [data]


def _normalize_drug(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "drug_name": _text(_first(raw, ["drug_name", "药品名称", "药品", "name"])),
        "spec": _text(_first(raw, ["spec", "规格"])),
        "dose": _first(raw, ["dose", "剂量", "单次剂量"]),
        "dose_unit": _text(_first(raw, ["dose_unit", "剂量单位", "单位"])),
        "frequency": _text(_first(raw, ["frequency", "freq", "频次"])),
        "route": _normalize_route(_first(raw, ["route", "给药途径", "途径"])),
        "duration_days": _parse_days(
            _first(raw, ["duration_days", "days", "duration", "疗程", "疗程天数", "用药天数", "疗程 / 天数"])
        ),
        "quantity": _first(raw, ["quantity", "数量"]),
        "raw": raw,
    }


def normalize_prescription(args: argparse.Namespace) -> int:
    data = _load_input(args.input)
    records = []
    for idx, row in enumerate(_extract_rows(data), start=1):
        drugs_value = row.get("drugs")
        if isinstance(drugs_value, list):
            drugs = [_normalize_drug(item) for item in drugs_value if isinstance(item, dict)]
        else:
            drugs = [_normalize_drug(row)]
        record_id = _text(_first(row, ["record_id", "prescription_no", "处方号", "rx_no"])) or f"record_{idx}"
        records.append(
            {
                "record_id": record_id,
                "patient": {
                    "patient_id": _text(_first(row, ["patient_id", "患者ID", "患者id"])),
                    "name": _text(_first(row, ["patient_name", "患者姓名", "姓名"])),
                    "sex": _text(_first(row, ["sex", "gender", "性别"])),
                    "age": _parse_days(_first(row, ["age", "年龄"])),
                    "department": _text(_first(row, ["department", "科室"])),
                    "diagnosis": _text(_first(row, ["diagnosis", "疾病诊断", "诊断"])),
                },
                "drugs": drugs,
            }
        )
    _dump({"schema_version": "normalized_ppi_prescription_v1", "records": records})
    return 0


def canonicalize_drug(conn: sqlite3.Connection, drug_name: str) -> dict[str, Any] | None:
    name = drug_name.strip()
    if not name:
        return None
    row = conn.execute(
        "SELECT alias, canonical_name, entry_id, class_id FROM drug_aliases WHERE alias = ?",
        (name,),
    ).fetchone()
    if row:
        return dict(row)

    rows = conn.execute(
        "SELECT alias, canonical_name, entry_id, class_id FROM drug_aliases ORDER BY length(alias) DESC"
    ).fetchall()
    for row in rows:
        alias = row["alias"]
        if alias and alias in name:
            return dict(row)
    return None


def evidence_for_owner(conn: sqlite3.Connection, owner_type: str, owner_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT ref_id, doc_title, page_no, paragraph_id, section, quote_text,
               source_chunk_id, source_type, retrieval_score
        FROM evidence_refs
        WHERE owner_type = ? AND owner_id = ?
        ORDER BY ref_id
        """,
        (owner_type, owner_id),
    ).fetchall()
    return [dict(row) for row in rows]


def _evidence_rank(item: dict[str, Any]) -> int:
    text = _text(item.get("quote_text"))
    section = _text(item.get("section"))
    if "适应症" in text or "适用于" in text:
        return 0
    if "适应症" in section:
        return 1
    if "用法用量" in section:
        return 2
    return 3


def _dedupe_evidence(items: Iterable[dict[str, Any]], limit: int = 3) -> list[dict[str, Any]]:
    deduped = []
    seen: set[tuple[str, str, str]] = set()
    ranked_items = sorted(enumerate(items), key=lambda pair: (_evidence_rank(pair[1]), pair[0]))
    for _idx, item in ranked_items:
        key = (
            _text(item.get("doc_title")),
            _text(item.get("paragraph_id")),
            _text(item.get("quote_text")),
        )
        if not key[0] or not key[2] or key in seen:
            continue
        seen.add(key)
        deduped.append(dict(item))
        if len(deduped) >= limit:
            break
    return deduped


def _dose_rows_for_drug(conn: sqlite3.Connection, canonical_drug: str) -> list[sqlite3.Row]:
    if canonical_drug:
        rows = conn.execute(
            "SELECT * FROM dose_regimens WHERE drug_name = ? ORDER BY regimen_id",
            (canonical_drug,),
        ).fetchall()
        if rows:
            return rows
    return conn.execute("SELECT * FROM dose_regimens ORDER BY regimen_id").fetchall()


def _row_indication_tags(row: sqlite3.Row) -> set[str]:
    return set(_loads(row["indication_tags_json"], []))


def _concept_evidence_tags(concept_id: str) -> set[str]:
    return set(INDICATION_TAG_ALIASES.get(concept_id, {concept_id}))


def evidence_for_indication_concept(
    conn: sqlite3.Connection,
    concept_id: str,
    canonical_drug: str,
    limit: int = 3,
) -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []
    evidence_tags = _concept_evidence_tags(concept_id)
    for row in _dose_rows_for_drug(conn, canonical_drug):
        if not (evidence_tags & _row_indication_tags(row)):
            continue
        evidence.extend(evidence_for_owner(conn, "dose_regimen", row["regimen_id"]))
    return _dedupe_evidence(evidence, limit=limit)


def indication_scope_evidence(
    conn: sqlite3.Connection,
    canonical_drug: str,
    limit: int = 3,
) -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []
    for row in _dose_rows_for_drug(conn, canonical_drug):
        evidence.extend(evidence_for_owner(conn, "dose_regimen", row["regimen_id"]))
    return _dedupe_evidence(evidence, limit=limit)


def query_indication(args: argparse.Namespace) -> int:
    conn = _connect(args.db)
    try:
        text = " ".join([_text(args.diagnosis), _text(args.department)])
        drug = canonicalize_drug(conn, args.drug_name or "")
        canonical_drug = drug["canonical_name"] if drug else ""

        concept_matches: list[dict[str, Any]] = []
        matched_tags: set[str] = set()
        for row in conn.execute("SELECT concept_id, keywords_json FROM indication_concepts"):
            keywords = _loads(row["keywords_json"], [])
            hits = _contains_any(text, keywords)
            if hits:
                concept_id = row["concept_id"]
                matched_tags.add(row["concept_id"])
                concept_matches.append(
                    {
                        "concept_id": concept_id,
                        "matched_keywords": hits[:8],
                        "evidence": evidence_for_indication_concept(
                            conn,
                            concept_id,
                            canonical_drug,
                        ),
                    }
                )

        conditional_matches = []
        conditional_misses = []
        for row in conn.execute(
            "SELECT condition_id, display_name, indication_tag, rationale, required_signals_json FROM conditional_indications"
        ):
            signals = _loads(row["required_signals_json"], [])
            signal_results = []
            ok = True
            for signal in signals:
                hits = _contains_any(text, signal.get("keywords") or [])
                if not hits:
                    ok = False
                signal_results.append(
                    {
                        "signal_type": signal.get("signal_type"),
                        "matched_keywords": hits,
                    }
                )
            item = {
                "condition_id": row["condition_id"],
                "display_name": row["display_name"],
                "indication_tag": row["indication_tag"],
                "rationale": row["rationale"],
                "signals": signal_results,
                "evidence": evidence_for_owner(conn, "conditional_indication", row["condition_id"]),
            }
            if ok:
                matched_tags.add(row["indication_tag"])
                conditional_matches.append(item)
            elif args.include_misses:
                conditional_misses.append({key: value for key, value in item.items() if key != "evidence"})

        negative_matches = []
        for row in conn.execute(
            "SELECT boundary_id, display_name, kind, guidance_note, trigger_logic_json FROM negative_boundaries"
        ):
            logic = _loads(row["trigger_logic_json"], {})
            all_ok = True
            signal_results = []
            for signal in logic.get("all_of") or []:
                hits = _contains_any(text, signal.get("keywords") or [])
                if not hits:
                    all_ok = False
                signal_results.append(
                    {
                        "signal_type": signal.get("signal_type"),
                        "matched_keywords": hits,
                    }
                )
            none_of = set(logic.get("none_of_indication_tags") or [])
            if all_ok and not (matched_tags & none_of):
                negative_matches.append(
                    {
                        "boundary_id": row["boundary_id"],
                        "display_name": row["display_name"],
                        "kind": row["kind"],
                        "guidance_note": row["guidance_note"],
                        "signals": signal_results,
                        "evidence": evidence_for_owner(conn, "negative_boundary", row["boundary_id"]),
                    }
                )

        _dump(
            {
                "query": {
                    "diagnosis": args.diagnosis,
                    "department": args.department,
                    "drug_name": args.drug_name,
                },
                "drug": drug,
                "matched_indication_tags": sorted(matched_tags),
                "concept_matches": concept_matches,
                "indication_scope_evidence": indication_scope_evidence(conn, canonical_drug),
                "conditional_matches": conditional_matches,
                "conditional_misses": conditional_misses,
                "negative_boundary_matches": negative_matches,
            }
        )
        return 0
    finally:
        conn.close()


def query_dose_regimen(args: argparse.Namespace) -> int:
    conn = _connect(args.db)
    try:
        drug = canonicalize_drug(conn, args.drug)
        canonical = drug["canonical_name"] if drug else args.drug
        tags = set(_split_tags(args.indication_tags))
        route = _normalize_route(args.route)
        rows = conn.execute(
            """
            SELECT * FROM dose_regimens
            WHERE drug_name = ?
            ORDER BY regimen_id
            """,
            (canonical,),
        ).fetchall()
        matches = []
        for row in rows:
            row_tags = set(_loads(row["indication_tags_json"], []))
            if route and row["route"] and route != row["route"]:
                continue
            if tags and not (tags & row_tags):
                continue
            score = len(tags & row_tags) if tags else 0
            matches.append(
                {
                    "regimen_id": row["regimen_id"],
                    "drug_name": row["drug_name"],
                    "indication_text": row["indication_text"],
                    "indication_tags": sorted(row_tags),
                    "route": row["route"],
                    "single_dose": {
                        "min": row["single_dose_min"],
                        "max": row["single_dose_max"],
                        "text": row["single_dose_text"],
                        "unit": row["dose_unit"],
                    },
                    "frequency": {
                        "text": row["frequency_text"],
                        "normalized": _loads(row["frequency_normalized_json"], []),
                    },
                    "duration": {
                        "min_days": row["duration_min_days"],
                        "max_days": row["duration_max_days"],
                        "text": row["duration_text"],
                    },
                    "match_score": score,
                    "evidence": evidence_for_owner(conn, "dose_regimen", row["regimen_id"]),
                }
            )
        matches.sort(key=lambda item: (-item["match_score"], item["regimen_id"]))
        _dump({"drug": drug, "query_tags": sorted(tags), "route": route, "matches": matches})
        return 0
    finally:
        conn.close()


def _canonical_drug_names(conn: sqlite3.Connection, names: list[str]) -> list[dict[str, Any]]:
    normalized = []
    for name in names:
        drug = canonicalize_drug(conn, name)
        normalized.append(
            {
                "input": name,
                "canonical_name": drug["canonical_name"] if drug else name,
                "class_id": drug["class_id"] if drug else "",
            }
        )
    return normalized


def query_ddi(args: argparse.Namespace) -> int:
    conn = _connect(args.db)
    try:
        drugs = list(args.drug or [])
        if args.drugs_json:
            payload = json.loads(args.drugs_json)
            if isinstance(payload, list):
                drugs.extend(_text(item.get("drug_name") if isinstance(item, dict) else item) for item in payload)
        normalized = _canonical_drug_names(conn, [d for d in drugs if d])
        ppis = {item["canonical_name"] for item in normalized if item["class_id"] == "PPI"}
        raw_text = " ".join(drugs).lower()
        matches = []
        for row in conn.execute("SELECT * FROM ddi_interactions"):
            aliases = _loads(row["aliases_json"], [])
            anchors = set(_loads(row["anchor_ppis_json"], []))
            ppi_ok = bool(ppis) and (bool(row["applies_class_wide"]) or bool(ppis & anchors))
            other_ok = any(alias and alias.lower() in raw_text for alias in aliases + [row["drug"]])
            if ppi_ok and other_ok:
                matches.append(
                    {
                        "interaction_id": row["interaction_id"],
                        "drug": row["drug"],
                        "severity": row["severity"],
                        "mechanism": row["mechanism"],
                        "monitoring": row["monitoring"],
                        "ppi_management": row["ppi_management"],
                        "anchor_ppis": sorted(anchors),
                        "evidence": evidence_for_owner(conn, "ddi_interaction", row["interaction_id"]),
                    }
                )
        _dump({"normalized_drugs": normalized, "matches": matches})
        return 0
    finally:
        conn.close()


def query_administration(args: argparse.Namespace) -> int:
    conn = _connect(args.db)
    try:
        drug = canonicalize_drug(conn, args.drug)
        canonical = drug["canonical_name"] if drug else args.drug
        route = _normalize_route(args.route)
        rows = conn.execute(
            "SELECT * FROM administration_constraints WHERE drug_name = ? ORDER BY constraint_id",
            (canonical,),
        ).fetchall()
        matches = []
        for row in rows:
            scope = _loads(row["route_scope_json"], [])
            if route and scope and route not in scope and route != row["required_route"]:
                continue
            matches.append(
                {
                    "constraint_id": row["constraint_id"],
                    "drug_name": row["drug_name"],
                    "required_route": row["required_route"],
                    "route_scope": scope,
                    "source_note": row["source_note"],
                    "evidence": evidence_for_owner(
                        conn, "administration_constraint", row["constraint_id"]
                    ),
                }
            )
        _dump({"drug": drug, "route": route, "matches": matches})
        return 0
    finally:
        conn.close()


def get_evidence(args: argparse.Namespace) -> int:
    conn = _connect(args.db)
    try:
        if args.ref_id:
            rows = conn.execute(
                """
                SELECT ref_id, owner_type, owner_id, doc_title, page_no, paragraph_id,
                       section, quote_text, source_chunk_id, source_type, retrieval_score
                FROM evidence_refs
                WHERE ref_id = ?
                """,
                (args.ref_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT ref_id, owner_type, owner_id, doc_title, page_no, paragraph_id,
                       section, quote_text, source_chunk_id, source_type, retrieval_score
                FROM evidence_refs
                WHERE owner_type = ? AND owner_id = ?
                ORDER BY ref_id
                """,
                (args.owner_type, args.owner_id),
            ).fetchall()
        _dump({"evidence": [dict(row) for row in rows]})
        return 0
    finally:
        conn.close()


def _tokens(raw: str) -> list[str]:
    """alnum 整段保留；CJK 段 >2 字→2 字滑动 bigram（自然短语如 老年禁忌 召回含 老年 或 禁忌 的文档）。
    正则天然丢 %/_/\\、引号、/、*。去重保序，不截断（241 行小表 Python 扫，无需 cap）。"""
    out: list[str] = []
    for run in re.findall(r"[0-9A-Za-z]+|[一-鿿]+", raw or ""):
        if run[0].isascii() or len(run) <= 2:
            out.append(run)
        else:
            out.extend(run[i:i + 2] for i in range(len(run) - 1))
    seen: set[str] = set()
    ded: list[str] = []
    for t in out:
        k = t.lower()
        if k not in seen:
            seen.add(k)
            ded.append(t)
    return ded


def _lead_id(ref_id: str) -> str:
    return "lead:" + hashlib.sha256(ref_id.encode("utf-8")).hexdigest()[:32]


def _snippet(quote: str, tokens: list[str], width: int = 28) -> str:
    q = quote or ""
    low = q.lower()
    for t in tokens:
        i = low.find(t.lower())
        if i >= 0:
            s = max(0, i - 6)
            return ("…" if s else "") + q[s:s + width] + ("…" if s + width < len(q) else "")
    return q[:width]


def search_kb(args: argparse.Namespace) -> int:
    tokens = _tokens(args.query)
    if not tokens:
        _dump({"leads": [], "warnings": ["empty_or_unsearchable_query"]})
        return 0
    conn = _connect(args.db)
    try:
        limit = max(1, min(int(args.limit or 10), 50))
        # 241 行小表：全表读出，Python 子串打分。无 SQL OR/escape/expression-depth/截断 —— 尾部意图不丢。
        rows = conn.execute("SELECT ref_id, doc_title, section, quote_text FROM evidence_refs").fetchall()
        toks = [t.lower() for t in tokens]
        scored = []
        for r in rows:
            title = (r["doc_title"] or "").lower()
            section = (r["section"] or "").lower()
            quote = (r["quote_text"] or "").lower()
            cover = 0
            score = 0
            for t in toks:
                inq = quote.count(t)
                ind = t in title
                ins = t in section
                if inq or ind or ins:
                    cover += 1
                score += inq + 3 * int(ind) + 2 * int(ins)
            if cover:
                scored.append((cover, score, r["ref_id"], r))
        scored.sort(key=lambda x: (-x[0], -x[1], x[2]))      # 确定性：覆盖↓ 分↓ ref_id↑
        leads = [
            {
                "lead_id": _lead_id(r["ref_id"]),
                "channel": "search_kb_lead",
                "doc_title": r["doc_title"],
                "section": r["section"],
                "snippet": _snippet(r["quote_text"], tokens),
                "matched_tokens": cov,
                "score": sc,
            }
            for (cov, sc, _ref, r) in scored[:limit]
        ]
        _dump({"leads": leads, "note": "leads are NOT evidence; cite only after resolve-lead"})
        return 0
    finally:
        conn.close()


def resolve_lead(args: argparse.Namespace) -> int:
    lead_id = str(args.lead_id or "")
    if not lead_id.startswith("lead:"):
        print("resolve-lead: --lead-id must look like 'lead:<hash>'", file=sys.stderr)
        return 2
    conn = _connect(args.db)
    try:
        for row in conn.execute(
            "SELECT ref_id, owner_type, owner_id, doc_title, page_no, paragraph_id, section, "
            "quote_text, source_chunk_id, source_type, retrieval_score FROM evidence_refs"
        ):
            if _lead_id(row["ref_id"]) == lead_id:               # opaque 反查（241 行）
                ev = dict(row)
                ev["provenance"] = {
                    "channel": "search_kb_resolved",
                    "resolved_from_lead_id": lead_id,
                    "ref_id": row["ref_id"],
                }
                _dump({"resolved": ev})
                return 0
        print(f"resolve-lead: no evidence for {lead_id}", file=sys.stderr)
        return 1
    finally:
        conn.close()


def _add_db(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)


def main() -> int:
    parser = argparse.ArgumentParser(description="PPI-Single agentic review tools")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("normalize-prescription")
    p.add_argument("--input", type=Path, required=True)
    p.set_defaults(func=normalize_prescription)

    p = sub.add_parser("query-indication")
    _add_db(p)
    p.add_argument("--diagnosis", default="")
    p.add_argument("--department", default="")
    p.add_argument("--drug-name", default="")
    p.add_argument("--include-misses", action="store_true")
    p.set_defaults(func=query_indication)

    p = sub.add_parser("query-dose-regimen")
    _add_db(p)
    p.add_argument("--drug", required=True)
    p.add_argument("--indication-tags", default="")
    p.add_argument("--route", default="")
    p.set_defaults(func=query_dose_regimen)

    p = sub.add_parser("query-ddi")
    _add_db(p)
    p.add_argument("--drug", action="append")
    p.add_argument("--drugs-json")
    p.set_defaults(func=query_ddi)

    p = sub.add_parser("query-administration")
    _add_db(p)
    p.add_argument("--drug", required=True)
    p.add_argument("--route", default="")
    p.set_defaults(func=query_administration)

    p = sub.add_parser("get-evidence")
    _add_db(p)
    p.add_argument("--ref-id")
    p.add_argument("--owner-type")
    p.add_argument("--owner-id")
    p.set_defaults(func=get_evidence)

    p = sub.add_parser("search-kb")
    _add_db(p)
    p.add_argument("--query", required=True)
    p.add_argument("--limit", type=int, default=10)
    p.set_defaults(func=search_kb)

    p = sub.add_parser("resolve-lead")
    _add_db(p)
    p.add_argument("--lead-id", required=True)
    p.set_defaults(func=resolve_lead)

    args = parser.parse_args()
    if args.command == "get-evidence" and not (
        args.ref_id or (args.owner_type and args.owner_id)
    ):
        parser.error("get-evidence requires --ref-id or --owner-type plus --owner-id")
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
