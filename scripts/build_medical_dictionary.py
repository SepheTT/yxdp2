#!/usr/bin/env python3
"""Build medical dictionary from 5 raw sources.

Sources (in scripts/data/medical_dict_raw/):
  - dict_icd10.csv               -> disease
  - 2025药品目录.xlsx            -> drug (主表 + 中药饮片)
  - data_processed1.xlsx         -> drug (别名 / 注册名 / 商品名)
  - ICD-9-CM3医保代码.xlsx       -> procedure
  - symptoms_merged.json         -> symptom + body_part
  - 07_symptoms.dict             -> symptom 补漏

Outputs (in scripts/output/medical_dict/):
  - medical_terms.jsonl                    # all records, one per line
  - stats.txt                              # quick stats
  - linearrag_resources/{drug,disease,symptom,procedure,body_part}.txt
  - medication_aliases_patch.py            # patch for medication_constants.py
  - jieba_userdict.txt                     # bonus: jieba format

NOTE: This script does NOT modify any production code under backend/.
Outputs are draft artifacts to review before integration.
"""
from __future__ import annotations

import csv
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "scripts" / "data" / "medical_dict_raw"
OUT = ROOT / "scripts" / "output" / "medical_dict"
LINEARRAG_OUT = OUT / "linearrag_resources"

# ─── Data Model ────────────────────────────────────────────────────────

@dataclass
class TermRecord:
    term: str
    type: str                          # drug / disease / symptom / procedure / body_part
    aliases: list[str] = field(default_factory=list)
    code: str | None = None
    chapter: str | None = None
    sources: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)


# ─── Cleaning helpers ──────────────────────────────────────────────────

_NOISE_PATTERNS = [
    re.compile(r"^\s*$"),
    re.compile(r"^[\d\s\.\-:：，,；;()（）\[\]【】]+$"),
]
_PARENTHETICAL = re.compile(r"[（(]([A-Za-z][\w\-/]*)[)）]")
# 已知乱串特征：数字/字母嵌入中文中间且字符顺序混乱（来自源数据 cell 错误合并）
_GARBAGE_HINT = re.compile(r"(?:复1方|硝单酸硝|恩他卡朋双多巴恩|双多巴恩|酸异酸山|基Ⅱ酸|氨A-基)")
# 同一字段紧邻重复出现 4+ 字符子串 → 多药拼接错误（"单硝酸异山单硝酸异山" 这种）
_REPEAT_HINT = re.compile(r"(.{4,10})\1+")
# "看起来不像独立完整药名"的特征（拆 \n 后判断每一段是否独立）
_INCOMPLETE_HEAD = re.compile(r"^[（(\-/、]")
_INCOMPLETE_TAIL = re.compile(r"[（(\-/、]$")
_BAD_HEAD_NUM_PAREN = re.compile(r"^[（(][0-9０-９%％ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩa-zA-Z]")  # "(10%)..." "(Ⅰ)" "(40/60)"
_LONE_TAIL_PAREN = re.compile(r"^[0-9a-zA-Z]+[)）\]]?$")     # "1b)" "2a)" "Fina"
_BAD_PUNCT_HEAD = re.compile(r"^[、,，;；:：]")             # "、瑞聚..." 之类


def is_garbage(term: str) -> bool:
    if not term or len(term.strip()) < 2:
        return True
    # 收紧上限到 30 字符（真实药名/疾病名/手术名几乎都 < 30）
    if len(term) > 30:
        return True
    if _GARBAGE_HINT.search(term):
        return True
    if _REPEAT_HINT.search(term):
        return True
    if _BAD_HEAD_NUM_PAREN.search(term):
        return True
    if _LONE_TAIL_PAREN.search(term):
        return True
    if _BAD_PUNCT_HEAD.search(term):
        return True
    for p in _NOISE_PATTERNS:
        if p.match(term):
            return True
    return False


def looks_like_complete_term(term: str) -> bool:
    """是否看起来是一个独立完整药名/术语（拆 \\n 后用来判断）"""
    if not term or len(term) < 3:
        return False
    if _INCOMPLETE_HEAD.search(term) or _INCOMPLETE_TAIL.search(term):
        return False
    return True


def clean_term(s: str | None) -> str:
    if s is None:
        return ""
    s = str(s).strip()
    s = re.sub(r"\s+", "", s)
    return s


def split_multiline(cell_value: Any) -> list[str]:
    """医保的某些单元格里塞了多行多药名，按 \\n 拆开。

    关键启发：拆完后**所有段都得"独立完整"**（不以 (、-、/ 开头/结尾），
    才认为是真多药列表；否则当作"单药因 cell 宽度被换行展示"——合并成单条。
    """
    if cell_value is None:
        return []
    s = str(cell_value)
    raw_parts = [p.strip() for p in s.split("\n") if p.strip()]
    if not raw_parts:
        return []
    # 单段：直接清洗
    if len(raw_parts) == 1:
        c = clean_term(raw_parts[0])
        return [c] if c and not is_garbage(c) else []
    # 多段：检查每段是否独立完整
    if all(looks_like_complete_term(p) for p in raw_parts):
        cleaned = [clean_term(p) for p in raw_parts]
        return [c for c in cleaned if c and not is_garbage(c)]
    # 否则当作"单药换行展示"，合并成一条
    merged = clean_term("".join(raw_parts))
    return [merged] if merged and not is_garbage(merged) else []


def extract_paren_aliases(name: str) -> list[str]:
    """提取括号内的英文/字母缩写作为额外别名: '内镜下...(EST)' -> ['EST']"""
    return [m.group(1) for m in _PARENTHETICAL.finditer(name)]


# ─── Loaders ───────────────────────────────────────────────────────────

def load_icd10(path: Path) -> list[TermRecord]:
    """ICD-10: aggregate by category_code (3-digit). category_name as primary,
    name (longer leaf names) as aliases."""
    print(f"[load] ICD-10: {path.name}")
    by_cat: dict[str, dict] = {}

    with path.open(encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            cat_code = row.get("category_code", "").strip()
            cat_name = clean_term(row.get("category_name"))
            leaf_name = clean_term(row.get("name"))
            chapter = clean_term(row.get("chapter_name"))
            if not cat_code or not cat_name:
                continue
            if is_garbage(cat_name):
                continue

            entry = by_cat.setdefault(cat_code, {
                "term": cat_name,
                "aliases": set(),
                "chapter": chapter,
            })
            # 收集 leaf 作为 alias，丢掉过长描述
            if leaf_name and not is_garbage(leaf_name) and leaf_name != cat_name:
                entry["aliases"].add(leaf_name)
            # subcategory_name 作为可选 alias
            sub_name = clean_term(row.get("subcategory_name"))
            if sub_name and not is_garbage(sub_name) and sub_name != cat_name:
                entry["aliases"].add(sub_name)

    records = []
    for code, e in by_cat.items():
        rec = TermRecord(
            term=e["term"],
            type="disease",
            aliases=sorted(e["aliases"]),
            code=code,
            chapter=e["chapter"],
            sources=["icd10_national_clinical"],
        )
        records.append(rec)
    print(f"  -> {len(records)} disease records")
    return records


def load_yibao_drug(path: Path) -> list[TermRecord]:
    """2025 医保目录: 6 个 sheet，多级表头，分类行混入。"""
    print(f"[load] 医保目录: {path.name}")
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    drugs: dict[str, dict] = {}  # term -> {aliases, metadata}
    饮片_count = 0

    sheet_configs = {
        # sheet_name -> (找含"药品名称"的 header row, 列索引依赖 header)
        "西药部分": "drug",
        "中成药部分": "drug",
        "谈判药品西药部分": "drug",
        "谈判中成药部分": "drug",
        "竞价药品部分": "drug",
        "中药饮片部分": "herb",
    }

    for sheet_name, kind in sheet_configs.items():
        if sheet_name not in wb.sheetnames:
            continue
        ws = wb[sheet_name]
        rows = list(ws.iter_rows(values_only=True))

        if kind == "drug":
            # 找 header 行：含"药品名称"列
            header_row_idx = None
            for i, row in enumerate(rows[:8]):
                if row and any(c and "药品名称" in str(c) for c in row):
                    header_row_idx = i
                    break
            if header_row_idx is None:
                continue
            header = rows[header_row_idx]
            # 关键列索引
            try:
                name_idx = next(i for i, c in enumerate(header) if c and "药品名称" in str(c))
                num_idx = next(i for i, c in enumerate(header) if c and str(c).strip() == "编号")
            except StopIteration:
                continue
            tier_idx = None
            for i, c in enumerate(header):
                if c and str(c).strip() == "甲乙类":
                    tier_idx = i
                    break

            for row in rows[header_row_idx + 1:]:
                if not row:
                    continue
                num = row[num_idx] if num_idx < len(row) else None
                name = row[name_idx] if name_idx < len(row) else None
                if num is None or not name:
                    continue  # 分类行，跳
                # 一个单元格可能含多个药名（多行）→ 拆开每个独立做 entry
                terms = split_multiline(name)
                if not terms:
                    continue
                tier = str(row[tier_idx]).strip() if tier_idx is not None and tier_idx < len(row) and row[tier_idx] else ""
                for term in terms:
                    entry = drugs.setdefault(term, {"aliases": set(), "tier": tier, "sources": set(), "is_herb": False})
                    entry["sources"].add(f"yibao_2025_{sheet_name}")
                    if tier and not entry.get("tier"):
                        entry["tier"] = tier
                    # 当一个格子有多个药名时，互为别名记录
                    if len(terms) > 1:
                        entry["aliases"].update(t for t in terms if t != term)

        else:  # 中药饮片：双列结构 (序号|饮片名|备注 || 序号|饮片名|备注)
            # header 行通常是 row 2
            for row in rows:
                if not row or len(row) < 5:
                    continue
                # 左半 (col 1) 和 右半 (col 4)
                for name_col in (1, 4):
                    if name_col >= len(row):
                        continue
                    val = row[name_col]
                    if not val:
                        continue
                    term = clean_term(val)
                    if is_garbage(term) or "饮片名称" in term or "饮片部分" in term:
                        continue
                    entry = drugs.setdefault(term, {"aliases": set(), "tier": "", "sources": set(), "is_herb": True})
                    entry["sources"].add("yibao_2025_中药饮片")
                    entry["is_herb"] = True
                    饮片_count += 1

    records = []
    for term, e in drugs.items():
        meta = {"tier": e["tier"]} if e["tier"] else {}
        if e.get("is_herb"):
            meta["subtype"] = "chinese_herb"
        rec = TermRecord(
            term=term,
            type="drug",
            aliases=sorted(e["aliases"]),
            sources=sorted(e["sources"]),
            metadata=meta,
        )
        records.append(rec)
    print(f"  -> {len(records)} drug records (含 ~{饮片_count} 饮片词形)")
    return records


def load_drug_registration(path: Path) -> dict[str, set[str]]:
    """data_processed1.xlsx: 药品注册库 ⨝ 医保。
    返回 {规范名(列16): 别名集合(列1 注册名 + 列4 商品名)}"""
    print(f"[load] 药品注册库 ⨝ 医保: {path.name}")
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb["Sheet1"]

    aliases_map: dict[str, set[str]] = defaultdict(set)
    rows_iter = ws.iter_rows(values_only=True)
    next(rows_iter)  # skip header

    for row in rows_iter:
        if len(row) < 17:
            continue
        # 注册库的列16/列1 含 \n 时多是单药换行展示（不是多药列表）
        # 取最短非 garbage 段作为代表（最可能是规范名简短形式）
        def pick_shortest_clean(cell_value):
            parts = split_multiline(cell_value)
            return min(parts, key=len) if parts else ""

        primary = pick_shortest_clean(row[16])  # 药品名称（医保规范名）
        register = pick_shortest_clean(row[1])    # 注册名称
        brand = clean_term(row[4])                # 商品名称（一般单值）
        if not primary or is_garbage(primary):
            continue
        if register and register != primary and not is_garbage(register):
            aliases_map[primary].add(register)
        if brand and brand not in ("无", "None") and brand != primary and not is_garbage(brand):
            aliases_map[primary].add(brand)

    # 统计
    total_aliases = sum(len(v) for v in aliases_map.values())
    print(f"  -> {len(aliases_map)} 主名 + {total_aliases} 别名")
    return aliases_map


def load_icd9cm3(path: Path) -> list[TermRecord]:
    """ICD-9-CM3: aggregate by 细目代码. 细目名称 as primary; 手术操作名称 as aliases."""
    print(f"[load] ICD-9-CM3: {path.name}")
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb["Sheet1"]
    by_xm: dict[str, dict] = {}

    rows_iter = ws.iter_rows(values_only=True)
    header = next(rows_iter)
    # 表头: 章/章的名称/类目代码/类目名称/亚目代码/亚目名称/细目代码/细目名称/手术操作代码/手术操作名称
    idx = {name: i for i, name in enumerate(header) if name}
    chap_idx = idx.get("章的名称", 1)
    xm_code_idx = idx.get("细目代码", 6)
    xm_name_idx = idx.get("细目名称", 7)
    op_name_idx = idx.get("手术操作名称", 9)

    for row in rows_iter:
        if not row or len(row) < 10:
            continue
        xm_code = clean_term(row[xm_code_idx])
        xm_name = clean_term(row[xm_name_idx])
        op_name = clean_term(row[op_name_idx])
        chapter = clean_term(row[chap_idx])
        if not xm_code or not xm_name:
            continue
        if is_garbage(xm_name):
            continue
        entry = by_xm.setdefault(xm_code, {
            "term": xm_name,
            "aliases": set(),
            "chapter": chapter,
        })
        if op_name and not is_garbage(op_name) and op_name != xm_name:
            entry["aliases"].add(op_name)
        # 提取括号内英文缩写
        for paren in extract_paren_aliases(op_name or ""):
            if not is_garbage(paren):
                entry["aliases"].add(paren)

    records = []
    for code, e in by_xm.items():
        rec = TermRecord(
            term=e["term"],
            type="procedure",
            aliases=sorted(e["aliases"]),
            code=code,
            chapter=e["chapter"],
            sources=["icd9_cm3_yibao"],
        )
        records.append(rec)
    print(f"  -> {len(records)} procedure records")
    return records


def load_symptoms_json(path: Path) -> tuple[list[TermRecord], set[str]]:
    """symptoms_merged.json: 结构化 symptom + 反抽 body_part 集合."""
    print(f"[load] symptoms json: {path.name}")
    with path.open(encoding="utf-8") as f:
        data = json.load(f)

    sym_records: list[TermRecord] = []
    body_parts: set[str] = set()

    for item in data:
        term = clean_term(item.get("term"))
        if not term or is_garbage(term):
            continue
        synonyms = [clean_term(s) for s in (item.get("synonyms") or []) if s]
        synonyms = [s for s in synonyms if s and not is_garbage(s) and s != term]
        bp = clean_term(item.get("body_part"))
        attr = clean_term(item.get("attribute"))
        cats = item.get("source_categories") or []

        meta = {}
        if bp:
            meta["body_part"] = bp
            body_parts.add(bp)
        if attr:
            meta["attribute"] = attr
        if cats:
            meta["source_categories"] = cats

        rec = TermRecord(
            term=term,
            type="symptom",
            aliases=sorted(set(synonyms)),
            sources=["symptoms_merged_json"],
            metadata=meta,
        )
        sym_records.append(rec)

    print(f"  -> {len(sym_records)} symptom records, {len(body_parts)} body_parts 反抽")
    return sym_records, body_parts


def load_symptoms_dict(path: Path) -> set[str]:
    """07_symptoms.dict: jieba userdict 格式. 返回所有词形集合."""
    print(f"[load] symptoms dict: {path.name}")
    terms: set[str] = set()
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if not parts:
                continue
            term = clean_term(parts[0])
            if term and not is_garbage(term):
                terms.add(term)
    print(f"  -> {len(terms)} symptom 词形")
    return terms


# ─── Merge ─────────────────────────────────────────────────────────────

def merge_drug_aliases(drug_records: list[TermRecord], reg_aliases: dict[str, set[str]]) -> list[TermRecord]:
    """把注册库别名合并到医保 drug 主表."""
    by_term = {r.term: r for r in drug_records}
    merged_count = 0
    new_count = 0
    for primary, aliases in reg_aliases.items():
        if primary in by_term:
            r = by_term[primary]
            before = len(r.aliases)
            r.aliases = sorted(set(r.aliases) | aliases)
            r.sources = sorted(set(r.sources) | {"drug_registration_2025"})
            if len(r.aliases) > before:
                merged_count += 1
        else:
            # 注册库有，但医保目录没有 → 作为孤儿主名加入
            r = TermRecord(
                term=primary,
                type="drug",
                aliases=sorted(aliases),
                sources=["drug_registration_2025"],
            )
            by_term[primary] = r
            new_count += 1
    print(f"[merge] drug: {merged_count} 主名补充别名, {new_count} 孤儿主名加入")
    return list(by_term.values())


def merge_symptom_orphans(json_records: list[TermRecord], dict_terms: set[str]) -> list[TermRecord]:
    """从 .dict 里挑 .json 没收的词条，作为孤儿主名加入."""
    known: set[str] = set()
    for r in json_records:
        known.add(r.term)
        known.update(r.aliases)
    orphans = dict_terms - known
    print(f"[merge] symptom: .dict 有 .json 无的孤儿: {len(orphans)}")
    for o in orphans:
        if is_garbage(o):
            continue
        json_records.append(TermRecord(
            term=o, type="symptom",
            sources=["symptoms_dict_only"],
        ))
    return json_records


def make_body_part_records(body_parts: set[str]) -> list[TermRecord]:
    return [
        TermRecord(term=bp, type="body_part", sources=["symptoms_merged_json_extracted"])
        for bp in sorted(body_parts) if not is_garbage(bp)
    ]


# ─── Output ────────────────────────────────────────────────────────────

def write_jsonl(records: list[TermRecord], path: Path) -> None:
    with path.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(asdict(r), ensure_ascii=False) + "\n")
    print(f"[out] {path.relative_to(ROOT)}: {len(records)} records")


def write_linearrag_dict(records: list[TermRecord], type_: str, path: Path) -> None:
    """LinearRAG resources 格式：每行一个词（term + aliases 全部展开），去重."""
    terms: set[str] = set()
    for r in records:
        if r.type != type_:
            continue
        terms.add(r.term)
        terms.update(r.aliases)
    with path.open("w", encoding="utf-8") as f:
        f.write(f"# {type_} dictionary, generated from medical_terms.jsonl\n")
        f.write(f"# total terms: {len(terms)}\n")
        for t in sorted(terms):
            f.write(t + "\n")
    print(f"[out] {path.relative_to(ROOT)}: {len(terms)} terms")


def write_jieba_userdict(records: list[TermRecord], path: Path) -> None:
    """jieba userdict format: term freq pos"""
    rows: set[tuple[str, int, str]] = set()
    pos_map = {"drug": "n", "disease": "n", "symptom": "n",
               "procedure": "n", "body_part": "n"}
    for r in records:
        pos = pos_map.get(r.type, "n")
        # term + aliases 都加入；规范名词频高，别名次之
        rows.add((r.term, 8000, pos))
        for a in r.aliases:
            rows.add((a, 6000, pos))
    with path.open("w", encoding="utf-8") as f:
        for term, freq, pos in sorted(rows):
            f.write(f"{term} {freq} {pos}\n")
    print(f"[out] {path.relative_to(ROOT)}: {len(rows)} jieba userdict 行")


def write_medication_aliases_patch(records: list[TermRecord], path: Path) -> None:
    """生成给 medication_constants.MEDICATION_ALIASES 的补丁脚本.
    格式：drug 主名 -> [aliases]"""
    drug_records = [r for r in records if r.type == "drug"]
    drug_records.sort(key=lambda r: r.term)
    lines = [
        '"""Patch for backend/app/constants/medication_constants.py.',
        "",
        "Generated by scripts/build_medical_dictionary.py.",
        f"Source: 2025 医保药品目录 + 注册库别名映射, total {len(drug_records)} drugs.",
        "",
        "Usage: 审阅后 merge into MEDICATION_ALIASES dict.",
        '"""',
        "from __future__ import annotations",
        "",
        "MEDICATION_ALIASES_PATCH: dict[str, list[str]] = {",
    ]
    for r in drug_records:
        if not r.aliases:
            continue
        aliases_repr = ", ".join(repr(a) for a in r.aliases)
        lines.append(f"    {r.term!r}: [{aliases_repr}],")
    lines.append("}")
    lines.append("")
    lines.append("# Drugs with NO aliases (主名 only):")
    no_alias = [r.term for r in drug_records if not r.aliases]
    lines.append(f"MEDICATION_KEYWORDS_PATCH: list[str] = [")
    for term in no_alias:
        lines.append(f"    {term!r},")
    lines.append("]")
    path.write_text("\n".join(lines), encoding="utf-8")
    print(f"[out] {path.relative_to(ROOT)}: {len(drug_records)} drugs ({sum(1 for r in drug_records if r.aliases)} with aliases)")


def write_stats(records: list[TermRecord], path: Path) -> None:
    by_type: dict[str, int] = defaultdict(int)
    aliases_by_type: dict[str, int] = defaultdict(int)
    sources_by_type: dict[str, set[str]] = defaultdict(set)
    for r in records:
        by_type[r.type] += 1
        aliases_by_type[r.type] += len(r.aliases)
        sources_by_type[r.type].update(r.sources)

    lines = ["Medical Dictionary Build Stats", "=" * 50, ""]
    total_terms = sum(by_type.values())
    total_alias = sum(aliases_by_type.values())
    lines.append(f"Total primary terms: {total_terms}")
    lines.append(f"Total aliases:       {total_alias}")
    lines.append(f"Total word forms:    {total_terms + total_alias}")
    lines.append("")
    lines.append("By type:")
    for t in sorted(by_type):
        lines.append(f"  {t:12s}  primary={by_type[t]:>6d}  aliases={aliases_by_type[t]:>6d}  sources={sorted(sources_by_type[t])}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[out] {path.relative_to(ROOT)}")
    print()
    for line in lines:
        print(f"      {line}")


# ─── Main ──────────────────────────────────────────────────────────────

def main() -> int:
    if not RAW.is_dir():
        print(f"[fatal] raw directory not found: {RAW}", file=sys.stderr)
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    LINEARRAG_OUT.mkdir(parents=True, exist_ok=True)

    all_records: list[TermRecord] = []

    # 1. ICD-10 disease
    icd10_path = RAW / "dict_icd10.csv"
    if icd10_path.exists():
        all_records.extend(load_icd10(icd10_path))

    # 2. 医保药品目录 + 中药饮片
    yibao_path = RAW / "2025药品目录.xlsx"
    yibao_drugs: list[TermRecord] = []
    if yibao_path.exists():
        yibao_drugs = load_yibao_drug(yibao_path)

    # 3. 注册库别名 → merge 进 yibao_drugs
    reg_path = RAW / "data_processed1.xlsx"
    if reg_path.exists() and yibao_drugs:
        reg_aliases = load_drug_registration(reg_path)
        yibao_drugs = merge_drug_aliases(yibao_drugs, reg_aliases)
    all_records.extend(yibao_drugs)

    # 4. ICD-9-CM3 procedure
    icd9_path = RAW / "ICD-9-CM3医保代码.xlsx"
    if icd9_path.exists():
        all_records.extend(load_icd9cm3(icd9_path))

    # 5. symptoms json (主源) + 反抽 body_part
    sym_json_path = RAW / "symptoms_merged.json"
    sym_records: list[TermRecord] = []
    body_parts: set[str] = set()
    if sym_json_path.exists():
        sym_records, body_parts = load_symptoms_json(sym_json_path)

    # 6. symptoms dict (补漏)
    sym_dict_path = RAW / "07_symptoms.dict"
    if sym_dict_path.exists() and sym_records:
        dict_terms = load_symptoms_dict(sym_dict_path)
        sym_records = merge_symptom_orphans(sym_records, dict_terms)
    all_records.extend(sym_records)

    # 7. body_part records (从 symptoms json 反抽)
    if body_parts:
        all_records.extend(make_body_part_records(body_parts))

    # ─── Outputs ─────────────────────────────────────────────────────
    write_jsonl(all_records, OUT / "medical_terms.jsonl")
    for type_ in ("drug", "disease", "symptom", "procedure", "body_part"):
        write_linearrag_dict(all_records, type_, LINEARRAG_OUT / f"{type_}.txt")
    write_jieba_userdict(all_records, OUT / "jieba_userdict.txt")
    write_medication_aliases_patch(all_records, OUT / "medication_aliases_patch.py")
    write_stats(all_records, OUT / "stats.txt")

    print(f"\n[done] all outputs in {OUT.relative_to(ROOT)}/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
