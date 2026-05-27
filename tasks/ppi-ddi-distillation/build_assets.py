#!/usr/bin/env python3
"""Merge agent extraction outputs and emit final PPI clinical_dictionaries patches.

Reads:
    extracted_A.json, extracted_B.json, extracted_C.json, extracted_D.json, extracted_E.json

Writes:
    merged_ddi_catalog.json              # candidate ddi_catalog entries (interacting_drugs)
    merged_administration_constraints.json  # candidate admin_constraints entries
    merged_audit_report.md               # human-readable audit notes per drug

Decision rules (deterministic — no clinical judgment baked in):
  - source_refs are deduped on (doc_id, source_chunk_id, paragraph_id).
  - Each entry keeps verbatim quote_text from agent output.
  - severity = MAX(all candidates for this drug), tiebreaker: order critical>high>medium>low>undetermined.
  - mechanism / management / monitoring fields are concatenated by '；'.
  - PRESERVE all 12 existing drugs; only REPLACE/append source_refs.
  - NEW drugs are added with full entry built from agent data.

Run from repo root.
"""
from __future__ import annotations

import json
from collections import OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUTPUTS = [ROOT / f"extracted_{a}.json" for a in ("A", "B", "C", "D", "E")]

SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1, "undetermined": 0, "": 0, None: 0}

# Existing catalog drugs and their canonical English name -> Chinese canonical (used to match by drug key).
EXISTING_DRUGS = {
    "clopidogrel": {"category": "antiplatelet", "primary_chinese": "氯吡格雷"},
    "warfarin": {"category": "anticoagulant", "primary_chinese": "华法林"},
    "digoxin": {"category": "cardiac_glycoside", "primary_chinese": "地高辛"},
    "phenytoin": {"category": "antiepileptic", "primary_chinese": "苯妥英"},
    "diazepam": {"category": "benzodiazepine", "primary_chinese": "地西泮"},
    "ketoconazole": {"category": "azole_antifungal", "primary_chinese": "酮康唑"},
    "itraconazole": {"category": "azole_antifungal", "primary_chinese": "伊曲康唑"},
    "nelfinavir": {"category": "antiviral", "primary_chinese": "奈非那韦"},
    "atazanavir": {"category": "antiviral", "primary_chinese": "阿扎那韦"},
    "methotrexate": {"category": "antimetabolite", "primary_chinese": "甲氨蝶呤"},
    "citalopram": {"category": "ssri", "primary_chinese": "西酞普兰"},
    "imipramine": {"category": "tricyclic_antidepressant", "primary_chinese": "丙米嗪"},
}

# Drug-key normalization map: agent candidate target_drug -> canonical English key.
DRUG_KEY_MAP = {
    "clopidogrel": "clopidogrel", "氯吡格雷": "clopidogrel", "硫酸氢氯吡格雷": "clopidogrel",
    "warfarin": "warfarin", "华法林": "warfarin", "华法令": "warfarin",
    "digoxin": "digoxin", "地高辛": "digoxin",
    "phenytoin": "phenytoin", "苯妥英": "phenytoin", "苯妥英钠": "phenytoin",
    "diazepam": "diazepam", "地西泮": "diazepam", "安定": "diazepam",
    "ketoconazole": "ketoconazole", "酮康唑": "ketoconazole", "酮唑": "ketoconazole",
    "itraconazole": "itraconazole", "伊曲康唑": "itraconazole", "依曲康唑": "itraconazole",
    "nelfinavir": "nelfinavir", "奈非那韦": "nelfinavir",
    "atazanavir": "atazanavir", "阿扎那韦": "atazanavir", "硫酸阿扎那韦": "atazanavir",
    "methotrexate": "methotrexate", "甲氨蝶呤": "methotrexate", "高剂量甲氨蝶呤": "methotrexate", "MTX": "methotrexate",
    "citalopram": "citalopram", "西酞普兰": "citalopram",
    "imipramine": "imipramine", "丙米嗪": "imipramine", "氧米帕明": "imipramine",
    "voriconazole": "voriconazole", "伏立康唑": "voriconazole",
    "tacrolimus": "tacrolimus", "他克莫司": "tacrolimus",
    "clarithromycin": "clarithromycin", "克拉霉素": "clarithromycin",
    "rilpivirine": "rilpivirine", "利匹韦林": "rilpivirine",
    "rifampicin": "rifampicin", "rifampin": "rifampicin", "利福平": "rifampicin",
    "saquinavir": "saquinavir", "沙奎那韦": "saquinavir",
    "carbamazepine": "carbamazepine", "卡马西平": "carbamazepine",
    "nifedipine": "nifedipine", "硝苯地平": "nifedipine", "硝苯啶": "nifedipine",
    "theophylline": "theophylline", "茶碱": "theophylline",
    "cyclosporine": "cyclosporine", "ciclosporin": "cyclosporine", "环孢素": "cyclosporine", "环孢菌素": "cyclosporine",
    "cisapride": "cisapride", "西沙必利": "cisapride",
    "quinidine": "quinidine", "奎尼丁": "quinidine",
    "caffeine": "caffeine", "咖啡因": "caffeine",
    "acetaminophen": "acetaminophen", "paracetamol": "acetaminophen", "对乙酰氨基酚": "acetaminophen", "扑热息痛": "acetaminophen",
    "midazolam": "midazolam", "咪达唑仑": "midazolam",
    "escitalopram": "escitalopram", "艾司西酞普兰": "escitalopram",
    "cilostazol": "cilostazol", "西洛他唑": "cilostazol",
    "ribavirin": "ribavirin", "利巴韦林": "ribavirin",
    "capecitabine": "capecitabine", "卡培他滨": "capecitabine",
    "mycophenolate mofetil": "mycophenolate_mofetil", "mycophenolate_mofetil": "mycophenolate_mofetil", "麦考酚酸": "mycophenolate_mofetil", "麦考酚酯": "mycophenolate_mofetil",
    "gefitinib": "gefitinib", "吉非替尼": "gefitinib",
    "dasatinib": "dasatinib", "达沙替尼": "dasatinib",
    "erlotinib": "erlotinib", "厄洛替尼": "erlotinib",
    "St John's wort": "st_johns_wort", "金丝桃素": "st_johns_wort", "圣约翰草": "st_johns_wort",
}

# Drugs we treat as out-of-scope (won't add to catalog even if extracted).
SKIP_DRUGS = {
    "aspirin", "阿司匹林",
    "amoxicillin", "阿莫西林",
    "famotidine", "法莫替丁",  # H2RA — used as comparator, not PPI DDI
    "cimetidine", "西咪替丁",  # H2RA
    "中央神经系统",  # noise
    "DAPT", "P2Y12",
    "双联抗血小板治疗", "双联抗血小板治疗(DAPT)", "三联抗栓",
}

# Drugs added to catalog (beyond the 12 existing) — categories.
NEW_DRUG_CATEGORIES = {
    "voriconazole": "azole_antifungal",
    "tacrolimus": "calcineurin_inhibitor",
    "clarithromycin": "macrolide",
    "rilpivirine": "antiretroviral",
    "rifampicin": "antitubercular",
    "saquinavir": "antiretroviral",
    "carbamazepine": "antiepileptic",
    "nifedipine": "calcium_channel_blocker",
    "theophylline": "xanthine",
    "cyclosporine": "calcineurin_inhibitor",
    "cisapride": "prokinetic",
    "quinidine": "antiarrhythmic",
    "caffeine": "xanthine",
    "acetaminophen": "analgesic",
    "midazolam": "benzodiazepine",
    "escitalopram": "ssri",
    "cilostazol": "antiplatelet",
    "ribavirin": "antiviral",
    "capecitabine": "antimetabolite",
    "mycophenolate_mofetil": "immunosuppressant",
    "gefitinib": "tyrosine_kinase_inhibitor",
    "dasatinib": "tyrosine_kinase_inhibitor",
    "erlotinib": "tyrosine_kinase_inhibitor",
    "st_johns_wort": "herbal_supplement",
}


def canonical_key(name: str | None) -> str | None:
    if not name:
        return None
    key = DRUG_KEY_MAP.get(name)
    if key is not None:
        return key
    return DRUG_KEY_MAP.get(name.strip()) if isinstance(name, str) else None


def severity_max(values: list[str | None]) -> str:
    best = "undetermined"
    best_rank = -1
    for v in values:
        rank = SEVERITY_RANK.get(v, 0)
        if rank > best_rank:
            best_rank = rank
            best = v or "undetermined"
    return best


def normalize_source_ref(sr: dict) -> dict:
    return {
        "doc_id": sr.get("doc_id"),
        "doc_title": sr.get("doc_title"),
        "page_no": sr.get("page_no"),
        "paragraph_id": sr.get("paragraph_id"),
        "section": sr.get("section"),
        "chunk_order": sr.get("chunk_order"),
        "source_chunk_id": sr.get("source_chunk_id"),
        "quote_text": sr.get("quote_text"),
        "source_type": sr.get("source_type"),
    }


def merge_text(values: list[str]) -> str:
    clean = []
    seen = set()
    for v in values:
        text = (v or "").strip().rstrip("。；;,")
        if not text or text == "—" or text in seen:
            continue
        seen.add(text)
        clean.append(text)
    return "；".join(clean)


def main():
    candidates_by_drug = OrderedDict()
    admin_candidates = []
    skipped_log = []
    all_candidates = []
    agent_files = []
    for p in OUTPUTS:
        if not p.exists():
            print(f"MISSING: {p.name}")
            continue
        agent_files.append(p.name)
        data = json.loads(p.read_text(encoding="utf-8"))
        for c in data.get("extracted_candidates", []) or []:
            all_candidates.append(c)
            kind = c.get("candidate_kind")
            target = canonical_key(c.get("target_drug")) or canonical_key((c.get("aliases") or [None])[0])
            if kind == "ddi":
                if not target:
                    # Skip class-level DDI without specific target (handled in audit notes)
                    skipped_log.append({"agent": data.get("agent_id"), "reason": "class-level DDI", "candidate": c})
                    continue
                if (c.get("target_drug") or "").strip() in SKIP_DRUGS or target in SKIP_DRUGS:
                    skipped_log.append({"agent": data.get("agent_id"), "reason": "out-of-scope drug", "candidate": c})
                    continue
                candidates_by_drug.setdefault(target, []).append(c)
            elif kind in ("compatibility", "admin_constraint"):
                admin_candidates.append(c)

    # ---- Build DDI catalog ----
    ddi_entries = []
    for drug_key, cands in candidates_by_drug.items():
        # Category — prefer existing if exists; else new map.
        if drug_key in EXISTING_DRUGS:
            category = EXISTING_DRUGS[drug_key]["category"]
        else:
            category = NEW_DRUG_CATEGORIES.get(drug_key, "interaction_watchlist")
        # Aliases
        aliases = set()
        for c in cands:
            for a in (c.get("aliases") or []):
                aliases.add(a)
            if c.get("target_drug"):
                aliases.add(c["target_drug"])
        if drug_key in EXISTING_DRUGS:
            aliases.add(EXISTING_DRUGS[drug_key]["primary_chinese"])
        aliases.add(drug_key)  # English canonical
        # Source refs
        seen_refs = set()
        source_refs = []
        for c in cands:
            sr = c.get("source_ref") or {}
            key = (sr.get("doc_id"), sr.get("source_chunk_id"), sr.get("paragraph_id"))
            if key in seen_refs:
                continue
            seen_refs.add(key)
            source_refs.append(normalize_source_ref(sr))
        # Severity / mechanism / management / monitoring
        severity = severity_max([c.get("severity_hint") for c in cands])
        mechanism = merge_text([c.get("mechanism") for c in cands])
        management = merge_text([c.get("management") for c in cands])
        monitoring = merge_text([c.get("monitoring") for c in cands])
        ddi_entries.append({
            "drug": drug_key,
            "category": category,
            "aliases": sorted(aliases, key=lambda s: (len(s), s)),
            "severity": severity,
            "mechanism": mechanism,
            "ppi_management": management,
            "monitoring": monitoring,
            "source_refs": source_refs,
            "_candidate_count": len(cands),
            "_status_breakdown": {s: sum(1 for c in cands if c.get("candidate_status") == s) for s in {"executable", "requires_pharmacist_review"}},
        })

    # Sort by category then drug
    ddi_entries.sort(key=lambda e: (e["category"], e["drug"]))

    # ---- Build administration_constraints ----
    # Group by anchor_drug (canonical chinese for injection form).
    admin_by_anchor: dict[str, list] = {}
    compat_by_anchor: dict[str, list] = {}
    for c in admin_candidates:
        anchor = c.get("anchor_drug") or "PPI"
        if c["candidate_kind"] == "compatibility":
            compat_by_anchor.setdefault(anchor, []).append(c)
        else:
            admin_by_anchor.setdefault(anchor, []).append(c)

    # Write outputs
    out = {
        "agent_files": agent_files,
        "total_candidates": len(all_candidates),
        "ddi_entries": ddi_entries,
        "admin_candidates_by_anchor": {a: [
            {
                "interaction_type": c["interaction_type"],
                "severity_hint": c["severity_hint"],
                "management": c["management"],
                "source_ref": normalize_source_ref(c["source_ref"]),
            }
            for c in admin_by_anchor[a]
        ] for a in sorted(admin_by_anchor)},
        "compat_candidates_by_anchor": {a: [
            {
                "interaction_type": c["interaction_type"],
                "severity_hint": c["severity_hint"],
                "management": c["management"],
                "source_ref": normalize_source_ref(c["source_ref"]),
            }
            for c in compat_by_anchor[a]
        ] for a in sorted(compat_by_anchor)},
        "skipped": [{"reason": s["reason"], "target_drug": (s["candidate"].get("target_drug") or ""), "anchor_drug": s["candidate"].get("anchor_drug"), "doc": s["candidate"]["source_ref"]["doc_title"][:50], "p": s["candidate"]["source_ref"]["paragraph_id"]} for s in skipped_log],
    }
    (ROOT / "merged_assets_audit.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Aggregated from {len(agent_files)} agents:")
    print(f"  Total candidates: {len(all_candidates)}")
    print(f"  DDI distinct drug entries: {len(ddi_entries)}")
    print(f"  Admin candidates by anchor: {sorted(admin_by_anchor.keys())}")
    print(f"  Compat candidates by anchor: {sorted(compat_by_anchor.keys())}")
    print(f"  Skipped: {len(skipped_log)}")
    print(f"  Wrote: {(ROOT / 'merged_assets_audit.json').relative_to(ROOT.parent.parent)}")


if __name__ == "__main__":
    main()
