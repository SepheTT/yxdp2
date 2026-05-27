#!/usr/bin/env python3
"""Scan PPI bound docs for DDI / compatibility / admin-constraint keywords.

For each (doc, chunk) tuple, list which keyword classes matched and emit a
JSON file with full chunk_text for human review. Helper only; not run in prod.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DOCS = {
    "vonoprazan": ("72fa47d4-85ee-4aa1-b97a-effef6756aab", "PPI_说明书包_精简版_20260511/伏诺拉生.md", "drug_label"),
    "lansoprazole": ("8cd84b8d-1af3-461e-86fa-1b7aa27697e6", "PPI_说明书包_精简版_20260511/兰索拉唑.md", "drug_label"),
    "warfarin": ("d3112ad1-3cb1-447f-979d-81103a35c311", "PPI_说明书包_精简版_20260511/华法林.md", "drug_label"),
    "digoxin": ("e2996455-9faa-4600-bdd7-b37aa796e1e2", "PPI_说明书包_精简版_20260511/地高辛.md", "drug_label"),
    "esomeprazole_label_a": ("d066dc3e-289a-4c86-af21-f93335d0fe28", "PPI_说明书包_精简版_20260511/埃索美拉唑.md", "drug_label"),
    "omeprazole": ("a83811ac-2069-432e-9267-a440c4461945", "PPI_说明书包_精简版_20260511/奥美拉唑.md", "drug_label"),
    "clopidogrel": ("3b2818c7-6698-4af7-a14d-6c5f1e0046f8", "PPI_说明书包_精简版_20260511/氯吡格雷.md", "drug_label"),
    "pantoprazole": ("c817a47e-fb48-4bdd-a4b8-ec621682c5ff", "PPI_说明书包_精简版_20260511/泮托拉唑.md", "drug_label"),
    "esomeprazole_label_b": ("e1819e3e-c4f1-46e6-8cee-77c5cef33188", "PPI_说明书包_精简版_20260511/艾司奥美拉唑.md", "drug_label"),
    "ilaprazole": ("f2941a8f-3a7e-48e2-acb6-a2eac57b902e", "PPI_说明书包_精简版_20260511/艾普拉唑.md", "drug_label"),
    "rabeprazole": ("bc341c63-f3f0-4e1a-b706-6c8460ab15e1", "PPI_说明书包_精简版_20260511/雷贝拉唑.md", "drug_label"),
    "pediatric_ppi_consensus": ("1aefe377-bf36-4a4a-a684-44394e18a16e", "PPI相关指南-知识库上传/儿童质子泵抑制剂合理使用专家共识(2019年版)_王刚.pdf", "consensus"),
    "oral_antithrombotic_gi": ("0fcadd8f-4cfe-4fa9-ac50-b1cc3cc21b9b", "PPI相关指南-知识库上传/口服抗栓药物相关消化道损伤防治专家共识.pdf", "consensus"),
    "laryngopharyngeal_reflux": ("b3b7892d-c716-4bbd-9649-d5073a778d2a", "PPI相关指南-知识库上传/咽喉反流性疾病诊断与治疗专家共识.pdf", "consensus"),
    "antiplatelet_gi_2012": ("50c0b733-ba69-4d1a-b4f2-a780ba012447", "PPI相关指南-知识库上传/抗血小板药物消化道损伤的预防和治疗中国专家共识(2012更新版).pdf", "consensus"),
    "ppi_clinical_guideline_2020": ("0c2dcfaf-9aa3-4ae3-b41e-6496aa33a599", "PPI相关指南-知识库上传/质子泵抑制剂临床应用指导原则(2020年版).pdf", "consensus"),
    "ppi_optimization_consensus": ("70e46272-1a62-487c-adc9-3200d5fda3f5", "PPI相关指南-知识库上传/质子泵抑制剂优化应用专家共识.pdf", "consensus"),
    "ppi_prescription_review_consensus": ("d3d17a37-748b-4102-ad7d-bb31a63fa399", "PPI相关指南-知识库上传/质子泵抑制剂审方规则专家共识.pdf", "consensus"),
}

KEYWORD_GROUPS = {
    "ddi_generic": [
        "药物相互作用", "联合用药", "合用", "禁止合用", "不宜合用", "避免合用",
        "慎用", "需监测", "需要监测", "调整剂量", "减量", "间隔给药",
    ],
    "ddi_target_drug": [
        "华法林", "warfarin", "氯吡格雷", "clopidogrel", "替格瑞洛", "ticagrelor",
        "阿司匹林", "aspirin", "NSAID", "非甾体", "萘普生", "酮咯酸",
        "地高辛", "digoxin", "苯妥英", "phenytoin", "地西泮", "diazepam",
        "酮康唑", "ketoconazole", "伊曲康唑", "itraconazole", "伏立康唑", "voriconazole",
        "阿扎那韦", "atazanavir", "奈非那韦", "nelfinavir", "利匹韦林", "rilpivirine",
        "甲氨蝶呤", "methotrexate", "西酞普兰", "citalopram", "艾司西酞普兰", "escitalopram",
        "丙米嗪", "imipramine", "克拉霉素", "clarithromycin", "阿莫西林", "amoxicillin",
        "他克莫司", "tacrolimus", "环孢素", "cyclosporine", "西罗莫司", "sirolimus",
        "利福平", "rifampin", "rifampicin", "氟康唑", "fluconazole", "氟伏沙明", "fluvoxamine",
        "卡马西平", "carbamazepine", "茶碱", "theophylline",
    ],
    "cyp_pgp": [
        "CYP2C19", "CYP3A4", "CYP2C9", "P-gp", "P-糖蛋白", "肝药酶", "细胞色素P450",
        "细胞色素 P450", "代谢", "酶诱导", "酶抑制",
    ],
    "antithrombotic": [
        "抗血小板", "抗凝", "双联抗血小板", "DAPT", "口服抗栓",
        "出血", "消化道出血", "INR",
    ],
    "compatibility": [
        "配伍禁忌", "禁忌", "禁止混合", "禁用", "不可混合",
    ],
    "admin_constraint": [
        "溶媒", "稀释", "复溶", "静脉滴注", "滴注", "用药时间",
        "禁止用其他溶剂", "禁止用其他药物溶解", "不应与其他药物", "现用现配",
        "0.9%氯化钠", "5%葡萄糖", "氯化钠注射液", "葡萄糖注射液",
        "输注时间", "滴注速度", "min", "分钟",
    ],
    "pediatric_population": [
        "儿童", "新生儿", "婴儿", "妊娠", "哺乳", "孕妇", "老年",
    ],
}

ALL_KEYWORDS = sorted({kw for group in KEYWORD_GROUPS.values() for kw in group}, key=len, reverse=True)


def find_matches(text: str) -> dict[str, list[str]]:
    matched: dict[str, list[str]] = {}
    for group_name, kws in KEYWORD_GROUPS.items():
        hits = [kw for kw in kws if kw in text]
        if hits:
            matched[group_name] = hits
    return matched


def main() -> None:
    manifest: list[dict] = []
    candidates_per_doc: dict[str, list[dict]] = {}
    for alias, (doc_id, doc_title, doc_kind) in DOCS.items():
        path = ROOT / f"chunks_{alias}.json"
        if not path.exists():
            print(f"MISSING: {path}")
            continue
        chunks = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(chunks, list):
            print(f"WARNING: {path} not a list")
            chunks = []
        doc_summary = {
            "alias": alias,
            "doc_id": doc_id,
            "doc_title": doc_title,
            "doc_kind": doc_kind,
            "total_chunks": len(chunks),
            "candidates": [],
        }
        for chunk in chunks:
            text = chunk.get("chunk_text", "")
            matched = find_matches(text)
            if not matched:
                continue
            # Compute non-overlap match group counts to prioritize candidates
            relevant_groups = {
                g for g in matched
                if g in {"ddi_generic", "ddi_target_drug", "compatibility", "admin_constraint", "cyp_pgp", "antithrombotic"}
            }
            doc_summary["candidates"].append(
                {
                    "chunk_order": chunk.get("chunk_order"),
                    "page_no": chunk.get("page_no"),
                    "paragraph_id": chunk.get("paragraph_id"),
                    "matched_groups": sorted(matched.keys()),
                    "relevant_group_count": len(relevant_groups),
                    "match_hits": matched,
                    "text_len": len(text),
                    "text_preview": text[:600].replace("\n", " ").strip(),
                }
            )
        # Sort candidates by relevance: most matched relevant groups first
        doc_summary["candidates"].sort(key=lambda c: (-c["relevant_group_count"], c["chunk_order"]))
        doc_summary["candidate_count"] = len(doc_summary["candidates"])
        manifest.append(doc_summary)
        candidates_per_doc[alias] = doc_summary["candidates"]

    (ROOT / "scan_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    summary = [
        {
            "alias": d["alias"],
            "doc_title": d["doc_title"],
            "total_chunks": d["total_chunks"],
            "candidate_count": d["candidate_count"],
        }
        for d in manifest
    ]
    (ROOT / "scan_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
