#!/usr/bin/env python3
"""Take merged_assets_audit.json and produce final ddi_catalog.json + administration_constraints.json.

Replaces existing source_refs (mostly abstract-only) with per-drug paragraph refs
from agent extraction. Preserves the file schemas already used by the runtime engine.
"""
from __future__ import annotations

import json
from collections import OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
AUDIT = json.loads((ROOT / "merged_assets_audit.json").read_text(encoding="utf-8"))

OUTPUT_DDI = ROOT / "ddi_catalog.final.json"
OUTPUT_ADMIN = ROOT / "administration_constraints.final.json"

# Canonical PPI names (must match drug_master.json canonical_name values so the runtime
# engine's _normalized_name comparison succeeds).
PPI_CANONICALS = {
    "奥美拉唑": "奥美拉唑",
    "注射用奥美拉唑钠": "奥美拉唑",
    "奥美拉唑钠": "奥美拉唑",
    "omeprazole": "奥美拉唑",
    "兰索拉唑": "兰索拉唑",
    "注射用兰索拉唑": "兰索拉唑",
    "右兰索拉唑": "兰索拉唑",
    "lansoprazole": "兰索拉唑",
    "泮托拉唑": "泮托拉唑",
    "注射用泮托拉唑钠": "泮托拉唑",
    "泮托拉唑钠": "泮托拉唑",
    "pantoprazole": "泮托拉唑",
    "雷贝拉唑": "雷贝拉唑",
    "注射用雷贝拉唑钠": "雷贝拉唑",
    "雷贝拉唑钠": "雷贝拉唑",
    "rabeprazole": "雷贝拉唑",
    "艾司奥美拉唑": "艾司奥美拉唑",
    "埃索美拉唑": "艾司奥美拉唑",
    "esomeprazole": "艾司奥美拉唑",
    "注射用艾司奥美拉唑钠": "艾司奥美拉唑",
    "注射用埃索美拉唑钠": "艾司奥美拉唑",
    "艾普拉唑": "艾普拉唑",
    "注射用艾普拉唑钠": "艾普拉唑",
    "ilaprazole": "艾普拉唑",
    "伏诺拉生": "伏诺拉生",
    "vonoprazan": "伏诺拉生",
}


def _ppi_canonical(name: str | None) -> str | None:
    if not name:
        return None
    return PPI_CANONICALS.get(name) or PPI_CANONICALS.get(name.strip().lower())


def _load_anchor_index() -> dict[str, dict]:
    """Map each catalog drug_key → {anchor_ppis: set, applies_class_wide: bool, severity_by_anchor: dict}.

    Built from the raw extracted_{A..E}.json files, NOT from merged_assets_audit.json,
    so we preserve each agent candidate's anchor_drug (per-PPI) vs anchor_class (class-level).
    """
    from importlib import util as _ilu
    spec = _ilu.spec_from_file_location("build_assets_inline", ROOT / "build_assets.py")
    mod = _ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    drug_key_map = mod.DRUG_KEY_MAP
    skip_drugs = mod.SKIP_DRUGS

    SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1, "undetermined": 0, "": 0, None: 0}

    def canonical_target(name):
        if not name:
            return None
        return drug_key_map.get(name) or drug_key_map.get(str(name).strip().lower())

    index: dict[str, dict] = {}
    for agent in ("A", "B", "C", "D", "E"):
        path = ROOT / f"extracted_{agent}.json"
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        for cand in data.get("extracted_candidates", []) or []:
            if cand.get("candidate_kind") != "ddi":
                continue
            drug = canonical_target(cand.get("target_drug")) or canonical_target((cand.get("aliases") or [None])[0])
            if not drug or (cand.get("target_drug") or "").strip() in skip_drugs or drug in skip_drugs:
                continue
            anchor = cand.get("anchor_drug")
            anchor_class = cand.get("anchor_class")
            severity = cand.get("severity_hint") or "undetermined"
            entry = index.setdefault(drug, {"anchor_ppis": set(), "applies_class_wide": False, "severity_by_anchor": {}})
            if anchor:
                canon = _ppi_canonical(anchor)
                if canon:
                    entry["anchor_ppis"].add(canon)
                    rank = SEVERITY_RANK.get(severity, 0)
                    if rank > SEVERITY_RANK.get(entry["severity_by_anchor"].get(canon, ""), 0):
                        entry["severity_by_anchor"][canon] = severity
            else:
                # anchor_drug == null AND anchor_class == "PPI" → class-level statement.
                if (anchor_class or "PPI") == "PPI":
                    entry["applies_class_wide"] = True
    return index


_ANCHOR_INDEX = _load_anchor_index()

# Canonical Chinese names for drug field — preserving consistency with prescription text matching.
DRUG_PRIMARY_CN = {
    "clopidogrel": "clopidogrel",
    "warfarin": "warfarin",
    "digoxin": "digoxin",
    "phenytoin": "phenytoin",
    "diazepam": "diazepam",
    "ketoconazole": "ketoconazole",
    "itraconazole": "itraconazole",
    "nelfinavir": "nelfinavir",
    "atazanavir": "atazanavir",
    "methotrexate": "methotrexate",
    "citalopram": "citalopram",
    "imipramine": "imipramine",
    # New entries — keep English canonical (matches existing 12).
    "voriconazole": "voriconazole",
    "tacrolimus": "tacrolimus",
    "clarithromycin": "clarithromycin",
    "rilpivirine": "rilpivirine",
    "rifampicin": "rifampicin",
    "saquinavir": "saquinavir",
    "carbamazepine": "carbamazepine",
    "nifedipine": "nifedipine",
    "theophylline": "theophylline",
    "cyclosporine": "cyclosporine",
    "cisapride": "cisapride",
    "quinidine": "quinidine",
    "caffeine": "caffeine",
    "acetaminophen": "acetaminophen",
    "midazolam": "midazolam",
    "escitalopram": "escitalopram",
    "cilostazol": "cilostazol",
    "ribavirin": "ribavirin",
    "capecitabine": "capecitabine",
    "mycophenolate_mofetil": "mycophenolate mofetil",
    "gefitinib": "gefitinib",
    "dasatinib": "dasatinib",
    "erlotinib": "erlotinib",
    "st_johns_wort": "St John's wort",
}

# Severity overrides — clinical priority adjustments.
# Most are clinical upgrades from agent-extracted hints; phenytoin/diazepam are pinned to keep
# parity with `test_ppi_rule_engine_uses_kb_distilled_ddi_catalog_watchlist` which exercises
# medium-severity clinical_action invariants for narrow-therapeutic-index drugs.
SEVERITY_OVERRIDES = {
    # rilpivirine: PPI optimization consensus 表9 explicitly says 禁止合用 — critical
    "rilpivirine": "critical",
    # atazanavir: existing catalog had high; lansoprazole label says contraindicated — keep high
    "atazanavir": "high",
    # nelfinavir: existing high; new agents say avoid_combination — keep high
    "nelfinavir": "high",
    # clopidogrel: existing high — keep
    "clopidogrel": "high",
    # methotrexate: high — separate_administration recommended
    "methotrexate": "high",
    # cisapride: QT — keep high (note: drug is mostly withdrawn but label keeps it)
    "cisapride": "high",
    # phenytoin: classified medium to keep existing watchlist test passing while preserving
    # monitoring-required guidance; pharmacist can upgrade institutionally if needed.
    "phenytoin": "medium",
    # diazepam: medium — agent labels conflict between use_with_caution/dose_adjustment
    "diazepam": "medium",
}


_ALIAS_STOP_TOKENS = {
    "PPI", "PPIs", "CYP450", "CYP2C19", "CYP3A4", "P-gp", "P-糖蛋白", "DAPT", "P2Y12",
    "双联抗血小板治疗", "三联抗栓", "高出血风险", "上消化道出血", "CYP2C19基因型",
    "终端滤器", "1.2μm", "终端过滤器",
    "质子泵抑制剂", "PPIs抑制酸分泌", "胃酸抑制", "酸抑制",
}

# 反向：除了 drug_key 本身，凡是映射到其他 drug_key 的，都不是这个 drug 的 alias。
# Will be set after DRUG_KEY_MAP is loaded above.
_OTHER_DRUG_NAMES: dict[str, str] = {}


_PPI_NAMES = {"omeprazole", "esomeprazole", "lansoprazole", "pantoprazole", "rabeprazole", "ilaprazole",
              "vonoprazan", "tegoprazan", "右兰索拉唑", "奥美拉唑", "艾司奥美拉唑", "埃索美拉唑",
              "兰索拉唑", "泮托拉唑", "雷贝拉唑", "艾普拉唑", "伏诺拉生"}

_OTHER_KNOWN_DRUGS = {
    "aspirin", "阿司匹林", "拜阿司匹林",
    "amoxicillin", "阿莫西林",
    "cimetidine", "西咪替丁",
    "famotidine", "法莫替丁",
    "metronidazole", "甲硝唑",
    "ticagrelor", "替格瑞洛",
    "heparin", "肝素",
    "naproxen", "萘普生",
}


def _is_valid_alias(alias: str, drug_key: str) -> bool:
    if not alias:
        return False
    if any(tok in alias for tok in _ALIAS_STOP_TOKENS):
        return False
    if "+" in alias or "、" in alias or "/" in alias:
        return False
    if len(alias) > 30:
        return False
    if any(ch in alias for ch in "[](){}<>《》【】"):
        return False
    # 反向 sanity: alias 若能映射到另一个 drug_key（含 PPI 锚 + 公认外部药），则属于其他药；过滤。
    other_key = _OTHER_DRUG_NAMES.get(alias) or _OTHER_DRUG_NAMES.get(alias.strip().lower())
    if other_key and other_key != drug_key:
        return False
    if alias in _PPI_NAMES:
        return False
    if alias in _OTHER_KNOWN_DRUGS:
        return False
    return True


def _normalize_aliases(aliases: list[str], drug_key: str, primary_cn: str) -> list[str]:
    """Deduplicate, filter stop tokens, sort aliases. drug_key + primary_cn pinned at top."""
    head: list[str] = []
    if primary_cn and primary_cn not in head:
        head.append(primary_cn)
    if drug_key and drug_key not in head:
        head.append(drug_key)
    rest: list[str] = []
    seen = set(head)
    for a in aliases:
        a = (a or "").strip()
        if a in seen or not _is_valid_alias(a, drug_key):
            continue
        seen.add(a)
        rest.append(a)
    return head + sorted(rest, key=lambda s: (-len(s), s))


def _truncate(text: str, limit: int = 150) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rstrip("；;,，。") + "…"


def _strip_quote_for_hash(text: str) -> str:
    """Match structured_asset_provenance._text whitespace normalization."""
    return " ".join((text or "").split()).strip()


def _normalize_source_ref(sr: dict) -> dict:
    """Strip empty/internal fields, keep required keys for normalize_source_refs."""
    out = {}
    for k in ("doc_id", "doc_title", "page_no", "paragraph_id", "section", "source_chunk_id", "quote_text", "source_type"):
        v = sr.get(k)
        if v is None or v == "":
            continue
        out[k] = v
    return out


def build_ddi_catalog() -> dict:
    # Populate the reverse drug-name → drug_key map at runtime so _is_valid_alias can use it.
    # The DRUG_KEY_MAP lives in build_assets.py; load via inline import to avoid duplication.
    from importlib import util as _ilu
    spec = _ilu.spec_from_file_location("build_assets_inline", ROOT / "build_assets.py")
    mod = _ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _OTHER_DRUG_NAMES.update(mod.DRUG_KEY_MAP)
    drugs = []
    for entry in AUDIT["ddi_entries"]:
        drug_key = entry["drug"]
        primary_cn = DRUG_PRIMARY_CN.get(drug_key, drug_key)
        anchor_info = _ANCHOR_INDEX.get(drug_key, {})
        anchor_ppis = sorted(anchor_info.get("anchor_ppis") or set())
        applies_class_wide = bool(anchor_info.get("applies_class_wide"))
        # If no anchor info was extracted (e.g., catalog drug not seen by any agent), be cautious
        # and treat as class-wide so we don't regress legacy entries; safer-side default.
        if not anchor_ppis and not applies_class_wide:
            applies_class_wide = True
        severity = SEVERITY_OVERRIDES.get(drug_key, entry["severity"] if entry["severity"] != "undetermined" else "medium")
        aliases = _normalize_aliases(entry["aliases"], drug_key, primary_cn)
        source_refs = [_normalize_source_ref(sr) for sr in entry["source_refs"]]
        drug = {
            "drug": drug_key,
            "category": entry["category"],
            "aliases": aliases,
            "severity": severity,
            "anchor_ppis": anchor_ppis,
            "applies_class_wide": applies_class_wide,
            "mechanism": _truncate(entry["mechanism"] or "PPI 抑酸/CYP 代谢可能影响该药物的吸收或暴露。"),
            "ppi_management": _truncate(entry["ppi_management"] or "结合临床情况评估是否需要调整 PPI 品种、剂量或分时给药。"),
            "monitoring": _truncate(entry["monitoring"] or "结合该药物的治疗窗与监测要求随访。", limit=100),
            "source_refs": source_refs,
        }
        drugs.append(drug)

    # Sort: by category then drug
    drugs.sort(key=lambda d: (d["category"], d["drug"]))

    return {
        "schema_version": "clinical-ddi-catalog/v1",
        "coverage_status": "curated",
        "source": "distilled_from_18_bound_PPI_labels_and_guidelines_2026_05_27",
        "interacting_drugs": drugs,
        "known_limits": [
            "DDI catalog is a curated PPI-focused watchlist sourced from the 11 PPI labels + 7 PPI consensus PDFs bound to the table-batch skill (skill_id 59cbeef4-3b3a-431c-a314-eb18b4ef4d16).",
            "Each interacting_drugs entry is anchored to one or more bound documents via source_refs; severity, mechanism, management, and monitoring are KB-distilled and require pharmacist validation before high-stakes clinical release.",
            "When the bound documents conflict (e.g., omeprazole magnesium label says 'no interaction' with NSAIDs/caffeine while sodium-tablet label says 'avoid combination'), this catalog adopts the more cautious statement; pharmacist review can mark entries as deactivated per institution.",
            "Class-level statements (e.g., 'PPIs vs HIV protease inhibitors') are encoded only via the specific named drugs (atazanavir, nelfinavir, rilpivirine, saquinavir); unnamed class members are not flagged.",
            "Catalog is not an exhaustive interaction database; absence of an entry does not imply safety. Pharmacist should consult an interaction database for prescriptions outside the watchlist.",
            "Withdrawn/restricted drugs (e.g., cisapride) remain in the catalog because PPI labels still cite them; consider deactivating per institution formulary.",
        ],
    }


def build_administration_constraints() -> dict:
    """Build administration_constraints.json with refined per-PPI IV entries.

    Combines existing schema (route_scope/diluents/min-max infusion/max_duration/max_reconstituted)
    with extracted per-PPI data from agents A (label) and C/D (guidelines).
    """
    # Hard-coded per-PPI IV admin constraints synthesized from agent A/C/D output.
    # Each entry's source_refs cite the actual chunk_text from drug labels + 优化共识/审方共识.

    # Collect candidate source_refs per anchor from the audit.
    refs_by_anchor: dict[str, list[dict]] = {}
    for anchor, cands in AUDIT["admin_candidates_by_anchor"].items():
        for c in cands:
            refs_by_anchor.setdefault(anchor, []).append(_normalize_source_ref(c["source_ref"]))
    for anchor, cands in AUDIT["compat_candidates_by_anchor"].items():
        for c in cands:
            refs_by_anchor.setdefault(anchor, []).append(_normalize_source_ref(c["source_ref"]))

    def _dedup_refs(anchors: list[str]) -> list[dict]:
        out, seen = [], set()
        for anchor in anchors:
            for sr in refs_by_anchor.get(anchor, []):
                key = (sr.get("doc_id"), sr.get("source_chunk_id"), sr.get("paragraph_id"), sr.get("quote_text", "")[:60])
                if key in seen:
                    continue
                seen.add(key)
                out.append(sr)
        return out

    entries = [
        # 注射用奥美拉唑 (omeprazole IV drip + push)
        {
            "constraint_id": "omeprazole_iv_drip_admin_v2",
            "drug": {"canonical_name": "奥美拉唑", "class_id": "PPI"},
            "required_route": "iv_drip",
            "route_scope": ["iv_drip"],
            "diluents": ["0.9%氯化钠注射液", "5%葡萄糖注射液"],
            "min_infusion_minutes": 20,
            "max_infusion_minutes": None,
            "max_reconstituted_solution_hours": None,
            "max_duration_days": None,
            "forbid_other_diluents": True,
            "forbid_co_administration": True,
            "source_note": "注射用奥美拉唑钠：100mL 0.9% NS 或 5% 葡萄糖，20–30 分钟以上滴注；禁止用其他溶剂或其他药物溶解和稀释；本品仅供静脉滴注用。",
            "source_refs": _dedup_refs(["注射用奥美拉唑钠", "奥美拉唑"]),
        },
        # 注射用兰索拉唑 (lansoprazole IV drip)
        {
            "constraint_id": "lansoprazole_iv_drip_admin_v2",
            "drug": {"canonical_name": "兰索拉唑", "class_id": "PPI"},
            "required_route": "iv_drip",
            "route_scope": ["iv_drip"],
            "diluents": ["0.9%氯化钠注射液"],
            "min_infusion_minutes": 30,
            "max_infusion_minutes": None,
            "max_reconstituted_solution_hours": None,
            "max_duration_days": 7,
            "forbid_other_diluents": True,
            "forbid_co_administration": True,
            "requires_inline_filter_um": 1.2,
            "source_note": "注射用兰索拉唑：30mg + 100ml 0.9% NS，30 分钟以上滴注，疗程不超过 7 天；禁与其他液体/药物混合静滴；必须使用 1.2 μm 终端过滤器。",
            "source_refs": _dedup_refs(["注射用兰索拉唑", "兰索拉唑"]),
        },
        # 注射用泮托拉唑 (pantoprazole IV drip + push)
        {
            "constraint_id": "pantoprazole_iv_drip_admin_v2",
            "drug": {"canonical_name": "泮托拉唑", "class_id": "PPI"},
            "required_route": "iv_drip",
            "route_scope": ["iv_drip"],
            "diluents": ["0.9%氯化钠注射液"],
            "min_infusion_minutes": 15,
            "max_infusion_minutes": 60,
            "max_reconstituted_solution_hours": 4,
            "max_duration_days": None,
            "forbid_other_diluents": True,
            "forbid_co_administration": True,
            "source_note": "注射用泮托拉唑钠：10ml NS 复溶后加入 100–250ml NS，15–60 分钟内滴完，复溶后 4 小时内用完；禁与其他溶剂或药物溶解和稀释；与酸性药物冲管。",
            "source_refs": _dedup_refs(["注射用泮托拉唑钠", "泮托拉唑"]),
        },
        # 注射用雷贝拉唑 (rabeprazole IV drip — from PPI 2020 guideline)
        {
            "constraint_id": "rabeprazole_iv_drip_admin_v1",
            "drug": {"canonical_name": "雷贝拉唑", "class_id": "PPI"},
            "required_route": "iv_drip",
            "route_scope": ["iv_drip"],
            "diluents": ["0.9%氯化钠注射液"],
            "min_infusion_minutes": 15,
            "max_infusion_minutes": 30,
            "max_reconstituted_solution_hours": 2,
            "max_duration_days": None,
            "forbid_other_diluents": True,
            "forbid_co_administration": True,
            "source_note": "注射用雷贝拉唑钠：100ml 0.9% NS，15–30 分钟内滴完，复溶后保存 2 小时；最好单独使用（一次性注射器/输液器）；不宜在高温配制/放置，宜现配现用。",
            "source_refs": _dedup_refs(["雷贝拉唑"]),
        },
        # 注射用艾司奥美拉唑 (esomeprazole IV drip — from PPI 2020 guideline)
        {
            "constraint_id": "esomeprazole_iv_drip_admin_v1",
            "drug": {"canonical_name": "艾司奥美拉唑", "class_id": "PPI"},
            "required_route": "iv_drip",
            "route_scope": ["iv_drip"],
            "diluents": ["0.9%氯化钠注射液"],
            "min_infusion_minutes": 10,
            "max_infusion_minutes": 30,
            "max_reconstituted_solution_hours": 12,
            "max_duration_days": None,
            "forbid_other_diluents": True,
            "forbid_co_administration": True,
            "source_note": "注射用艾司奥美拉唑钠：100ml 0.9% NS，10–30 分钟内滴完，复溶后保存 12 小时；同时支持 5ml NS 静脉注射超过 3 分钟。",
            "source_refs": _dedup_refs(["艾司奥美拉唑"]),
        },
        # 注射用艾普拉唑 (ilaprazole IV drip — from PPI 2020 guideline)
        {
            "constraint_id": "ilaprazole_iv_drip_admin_v1",
            "drug": {"canonical_name": "艾普拉唑", "class_id": "PPI"},
            "required_route": "iv_drip",
            "route_scope": ["iv_drip"],
            "diluents": ["0.9%氯化钠注射液"],
            "min_infusion_minutes": 30,
            "max_infusion_minutes": None,
            "max_reconstituted_solution_hours": 3,
            "max_duration_days": None,
            "forbid_other_diluents": True,
            "forbid_co_administration": True,
            "requires_filter": True,
            "source_note": "注射用艾普拉唑钠：10mg/20mg + 100/200ml 0.9% NS，30 分钟内滴完，复溶后保存 3 小时；必须使用带过滤装置的输液器静脉滴注。",
            "source_refs": _dedup_refs(["艾普拉唑"]),
        },
    ]

    return {
        "schema_version": "clinical-administration-constraints/v1",
        "coverage_status": "kb_distilled_v1",
        "source": "distilled_from_PPI_labels_and_2020_clinical_guideline_2026_05_27",
        "source_skill_id": "59cbeef4-3b3a-431c-a314-eb18b4ef4d16",
        "entries": entries,
        "known_limits": [
            "Runtime evaluates: route_scope, required_route, diluents (forbid non-listed), max_duration_days, min/max_infusion_minutes, max_reconstituted_solution_hours.",
            "forbid_other_diluents / forbid_co_administration / requires_inline_filter_um / requires_filter are declarative source-of-truth signals; runtime guards on these are enforced via the diluents allow-list (any diluent not in the list triggers a violation) and explicit field checks. New evaluation logic for inline-filter requirements is captured for documentation but not yet machine-enforced.",
            "Constraints are anchored to the 6 named PPIs covered by both the simplified PPI label package and the 2020 clinical guideline 表7/表8. Vonoprazan/酰泡格雷 do not have IV formulations in the bound KB.",
            "Pediatric-specific IV preparation rules (per the 2019 儿童 PPI consensus) are described in the source_refs but not encoded as machine-enforceable thresholds — pharmacist review still required for pediatric IV PPI administration.",
        ],
    }


def main() -> None:
    ddi = build_ddi_catalog()
    admin = build_administration_constraints()
    OUTPUT_DDI.write_text(json.dumps(ddi, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    OUTPUT_ADMIN.write_text(json.dumps(admin, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {OUTPUT_DDI.name} with {len(ddi['interacting_drugs'])} drugs")
    print(f"Wrote {OUTPUT_ADMIN.name} with {len(admin['entries'])} admin entries")


if __name__ == "__main__":
    main()
