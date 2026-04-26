#!/usr/bin/env python3
"""Adopt generated medical dictionary outputs into production resources.

The generated inputs under scripts/output/medical_dict are intentionally
gitignored. This script merges those outputs into the packaged backend
resources without dropping manually curated entries or comments.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import re
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "scripts" / "output" / "medical_dict"
GENERATED_RESOURCES = OUTPUT_DIR / "linearrag_resources"
BACKEND_RESOURCES = ROOT / "backend" / "app" / "retrieval" / "linearrag" / "resources"
MEDICATION_CONSTANTS = ROOT / "backend" / "app" / "constants" / "medication_constants.py"
PATCH_MODULE = OUTPUT_DIR / "medication_aliases_patch.py"
REPORT_DIR = OUTPUT_DIR / "adoption_report"

AUTO_MARKER = "# auto-merged from medical_dict by scripts/apply_medical_dictionary.py"
AUTO_END_MARKER = "# end auto-merged from medical_dict"

RESOURCE_MERGES = {
    "drug": ("drug.txt", "drug_names.txt"),
    "disease": ("disease.txt", "disease_names.txt"),
    "symptom": ("symptom.txt", "symptom_names.txt"),
    "procedure": ("procedure.txt", "procedure_names.txt"),
    "body_part": ("body_part.txt", "body_part_names.txt"),
}

SYMPTOM_JUDGEMENT_WORDS = ("正常", "阳性", "阴性")
SYMPTOM_DISQUALIFY_WORDS = (
    "正常", "阳性", "阴性", "异常", "升高", "降低", "增高", "减低",
    "无", "(+)", "(-)", "（+）", "（-）",
)
SYMPTOM_EPONYM_PREFIXES = (
    "Cheyne-Stokes", "Courvoisier", "Cushing", "Babinski", "Brudzinski",
    "Chaddock", "Hoffman", "Hoffmann", "Romberg", "Murphy", "McBurney",
    "Kernig", "Lasegue", "Obturator", "Moro", "Trendelenburg",
)
SYMPTOM_EXAM_WORDS = (
    "试验", "征", "反射", "杂音", "呼吸音", "啰音", "罗音", "鸣音",
    "压痛", "叩痛", "肿大", "水肿", "黄染", "充血", "红肿", "发红",
    "苍白", "潮红", "紫绀", "发绀", "增高", "降低", "增强", "减弱",
    "消失", "清晰", "粗糙", "活跃", "亢进", "迟钝", "模糊", "扩大",
    "缩小", "升高", "偏高", "偏低", "增快", "减慢", "过速", "过缓",
    "活动", "运动", "体征", "面容", "音", "界", "径", "波动", "反应",
    "刺激", "固定", "拒按", "浊音", "移动性", "收缩期", "舒张期",
)
SYMPTOM_CONTEXT_WORDS = (
    "未见", "未闻", "未触", "未开", "未及", "不明显", "不清", "不能",
    "无三凹", "无震颤", "无压痛", "无水肿", "无黄染", "无充血",
    "无红肿", "无畸形", "无肿大", "无杂音", "无啰音", "无罗音",
    "无鸣音", "无反应", "一侧", "双侧", "左侧", "右侧", "腹部",
    "胸部", "颈部", "腰部", "背部", "手部", "足部", "额区", "鼠蹊部",
    "几周", "数周", "超过", "长期", "短暂", "持续", "发作性", "阵发性",
    "夜间", "午后", "晨起", "活动后", "休息后", "进食后", "可见",
    "触及", "听诊", "叩诊", "质地", "边界", "居中", "对称", "规则",
    "增宽", "狭窄", "偏移", "程度", "部位", "区域", "状态", "时", "后",
)
SYMPTOM_MEASUREMENT_RE = re.compile(
    r"(?:\d+(?:\.\d+)?\s*(?:mmhg|mmHg|MMHG|级|度|℃|%)|BP\s*\d+\s*/\s*\d+)",
)
SYMPTOM_NAMED_SIGN_RE = re.compile(r"^[A-Za-z\u4e00-\u9fff][A-Za-z\u4e00-\u9fff·.\- ]{0,15}(?:三联征|体征|现象|征)$")

DRUG_STRUCTURAL_MARKERS = (
    "基金予以支付", "基金不予支付", "（一）", "（二）", "（三）", "首部、附录",
)
DRUG_CATEGORY_WORDS = ("中药饮片", "中成药", "西药")


def main() -> None:
    _assert_inputs_exist()
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    resource_stats: list[dict[str, Any]] = []
    symptom_filter_report: dict[str, Any] | None = None
    for kind, (source_name, target_name) in RESOURCE_MERGES.items():
        source_path = GENERATED_RESOURCES / source_name
        target_path = BACKEND_RESOURCES / target_name
        source_terms = _read_terms(source_path)
        filtered_terms: list[tuple[str, str]] = []
        recovered_terms: list[tuple[str, str]] = []
        pollution_terms: list[tuple[str, str]] = []
        if kind == "drug":
            source_terms, pollution_terms = _filter_drug_pollution(source_terms)
        if kind == "symptom":
            source_terms, filtered_terms, recovered_terms = _filter_symptoms(source_terms)
            symptom_filter_report = {
                "before": len(_read_terms(source_path)),
                "after": len(source_terms),
                "filtered": len(filtered_terms),
                "recovered": len(recovered_terms),
                "sample": filtered_terms[:20],
                "recovered_sample": recovered_terms[:30],
            }
        stat = _merge_term_resource(
            target_path=target_path,
            source_path=source_path,
            source_terms=source_terms,
            kind=kind,
        )
        if pollution_terms:
            stat["pollution_removed"] = len(pollution_terms)
            stat["pollution_sample"] = pollution_terms[:20]
        resource_stats.append(stat)

    patch = _load_patch_module(PATCH_MODULE)
    alias_patch = getattr(patch, "MEDICATION_ALIASES_PATCH")
    keywords_patch = getattr(patch, "MEDICATION_KEYWORDS_PATCH")
    alias_patch, keywords_patch, constants_pollution = _filter_medication_patch_pollution(
        alias_patch,
        keywords_patch,
    )

    alias_resource_stat = _merge_drug_alias_resource(alias_patch, keywords_patch)
    constants_stat = _merge_medication_constants(alias_patch, keywords_patch)

    _print_resource_stats(resource_stats)
    if symptom_filter_report:
        _print_symptom_filter_report(symptom_filter_report)
    _print_drug_pollution_report(resource_stats, constants_pollution)
    _print_alias_resource_stat(alias_resource_stat)
    _print_constants_stat(constants_stat)


def _assert_inputs_exist() -> None:
    missing = []
    for source_name, _target_name in RESOURCE_MERGES.values():
        path = GENERATED_RESOURCES / source_name
        if not path.exists():
            missing.append(str(path.relative_to(ROOT)))
    if not PATCH_MODULE.exists():
        missing.append(str(PATCH_MODULE.relative_to(ROOT)))
    if missing:
        raise FileNotFoundError("Missing generated medical dictionary outputs: " + ", ".join(missing))


def _read_terms(path: Path) -> list[str]:
    terms: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        item = line.strip()
        if item and not item.startswith("#"):
            terms.append(item)
    return _dedupe_preserve_order(terms)


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result


def _sort_terms(items: set[str] | list[str]) -> list[str]:
    return sorted(items, key=lambda item: (item.casefold(), item))


def _filter_symptoms(terms: list[str]) -> tuple[list[str], list[tuple[str, str]], list[tuple[str, str]]]:
    kept: list[str] = []
    filtered: list[tuple[str, str]] = []
    recovered: list[tuple[str, str]] = []
    for term in terms:
        keep_reason = _symptom_keep_reason(term)
        if keep_reason:
            kept.append(term)
            if _symptom_base_filter_reason(term):
                recovered.append((term, keep_reason))
            continue
        reason = _symptom_filter_reason(term)
        if reason:
            filtered.append((term, reason))
        else:
            kept.append(term)
    _write_symptom_recovered_report(recovered)
    return kept, filtered, recovered


def _symptom_filter_reason(term: str) -> str | None:
    if _symptom_keep_reason(term):
        return None
    return _symptom_base_filter_reason(term)


def _symptom_base_filter_reason(term: str) -> str | None:
    if len(term) > 14:
        return "length_gt_14"
    if SYMPTOM_MEASUREMENT_RE.search(term):
        return "measurement_or_bp"
    for word in SYMPTOM_JUDGEMENT_WORDS:
        if word in term:
            return f"judgement:{word}"
    for word in SYMPTOM_EXAM_WORDS:
        if word in term:
            return f"exam_finding:{word}"
    for word in SYMPTOM_CONTEXT_WORDS:
        if word in term:
            return f"context:{word}"
    return None


def _symptom_keep_reason(term: str) -> str | None:
    if term in {"征", "三联征", "现象", "体征"}:
        return None
    if _has_symptom_disqualifier(term):
        return None
    for prefix in SYMPTOM_EPONYM_PREFIXES:
        if term.startswith(prefix):
            return f"named_eponym:{prefix}"
    if term.endswith("综合征"):
        return None
    if len(term) <= 18 and SYMPTOM_NAMED_SIGN_RE.match(term):
        return "named_sign_pattern"
    return None


def _has_symptom_disqualifier(term: str) -> bool:
    if any(word in term for word in SYMPTOM_DISQUALIFY_WORDS):
        return True
    # Treat visible plus/minus markers as test-result notation, but keep hyphenated eponyms.
    if "+" in term or "＋" in term:
        return True
    if term.endswith("-") or "(-" in term or "（-" in term:
        return True
    return False


def _write_symptom_recovered_report(recovered: list[tuple[str, str]]) -> None:
    path = REPORT_DIR / "symptom_recovered.tsv"
    lines = ["term\trecovery_reason"]
    lines.extend(f"{term}\t{reason}" for term, reason in recovered)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _filter_drug_pollution(terms: list[str]) -> tuple[list[str], list[tuple[str, str]]]:
    kept: list[str] = []
    removed: list[tuple[str, str]] = []
    for term in terms:
        reason = _drug_pollution_reason(term)
        if reason:
            removed.append((term, reason))
        else:
            kept.append(term)
    _write_drug_pollution_report("drug_resource_pollution.tsv", removed)
    return kept, removed


def _filter_medication_patch_pollution(
    alias_patch: dict[str, list[str]],
    keywords_patch: list[str],
) -> tuple[dict[str, list[str]], list[str], list[tuple[str, str]]]:
    removed: list[tuple[str, str]] = []
    cleaned_alias_patch: dict[str, list[str]] = {}
    for canonical, aliases in alias_patch.items():
        reason = _drug_pollution_reason(canonical)
        if reason:
            removed.append((canonical, f"alias_patch_key:{reason}"))
            continue
        cleaned_aliases = []
        for alias in aliases:
            alias_reason = _drug_pollution_reason(alias)
            if alias_reason:
                removed.append((alias, f"alias_value:{alias_reason}"))
            else:
                cleaned_aliases.append(alias)
        cleaned_alias_patch[canonical] = cleaned_aliases

    cleaned_keywords: list[str] = []
    for term in keywords_patch:
        reason = _drug_pollution_reason(term)
        if reason:
            removed.append((term, f"keyword:{reason}"))
        else:
            cleaned_keywords.append(term)
    _write_drug_pollution_report("medication_patch_pollution.tsv", removed)
    return cleaned_alias_patch, cleaned_keywords, removed


def _drug_pollution_reason(term: str) -> str | None:
    if any(marker in term for marker in DRUG_STRUCTURAL_MARKERS):
        return "structural_marker"
    if len(term) > 18 and any(word in term for word in DRUG_CATEGORY_WORDS):
        return "long_category_heading"
    return None


def _write_drug_pollution_report(filename: str, removed: list[tuple[str, str]]) -> None:
    path = REPORT_DIR / filename
    lines = ["term\treason"]
    lines.extend(f"{term}\t{reason}" for term, reason in removed)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _split_manual_and_auto(lines: list[str]) -> list[str]:
    for idx, line in enumerate(lines):
        if line.strip() == AUTO_MARKER:
            manual = lines[:idx]
            while manual and not manual[-1].strip():
                manual.pop()
            return _dedupe_manual_term_lines(manual)
    return _dedupe_manual_term_lines(lines[:])


def _dedupe_manual_term_lines(lines: list[str]) -> list[str]:
    seen_terms: set[str] = set()
    result: list[str] = []
    for line in lines:
        item = line.strip()
        if item and not item.startswith("#"):
            if item in seen_terms:
                continue
            seen_terms.add(item)
        result.append(line)
    return result


def _manual_terms_from_lines(lines: list[str]) -> set[str]:
    terms: set[str] = set()
    for line in lines:
        item = line.strip()
        if item and not item.startswith("#"):
            terms.add(item)
    return terms


def _merge_term_resource(
    *,
    target_path: Path,
    source_path: Path,
    source_terms: list[str],
    kind: str,
) -> dict[str, Any]:
    old_lines = target_path.read_text(encoding="utf-8").splitlines() if target_path.exists() else []
    manual_lines = _split_manual_and_auto(old_lines)
    manual_terms = _manual_terms_from_lines(manual_lines)
    additions = _sort_terms(set(source_terms) - manual_terms)
    final_count = len(manual_terms | set(source_terms))

    out_lines = manual_lines[:]
    if out_lines:
        out_lines.append("")
    out_lines.extend(_auto_block_header(kind=kind, source_path=source_path, total_terms=final_count))
    out_lines.extend(additions)
    out_lines.append(AUTO_END_MARKER)
    target_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")

    return {
        "file": str(target_path.relative_to(ROOT)),
        "source": str(source_path.relative_to(ROOT)),
        "manual_terms": len(manual_terms),
        "source_terms": len(source_terms),
        "added_terms": len(additions),
        "final_terms": final_count,
    }


def _auto_block_header(*, kind: str, source_path: Path, total_terms: int) -> list[str]:
    return [
        AUTO_MARKER,
        f"# source: {source_path.relative_to(ROOT)}",
        f"# kind: {kind}",
        f"# last updated: {datetime.now(timezone.utc).isoformat()}",
        f"# total terms: {total_terms}",
    ]


def _load_patch_module(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("medical_aliases_patch", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot import patch module: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _parse_alias_resource(lines: list[str]) -> OrderedDict[str, tuple[str, str]]:
    result: OrderedDict[str, tuple[str, str]] = OrderedDict()
    for line in lines:
        item = line.strip()
        if not item or item.startswith("#") or "|" not in item:
            continue
        alias, canonical = [part.strip() for part in item.split("|", 1)]
        if alias and canonical:
            result.setdefault(alias.casefold(), (alias, canonical))
    return result


def _merge_drug_alias_resource(
    alias_patch: dict[str, list[str]],
    keywords_patch: list[str],
) -> dict[str, Any]:
    target_path = BACKEND_RESOURCES / "drug_aliases.txt"
    old_lines = target_path.read_text(encoding="utf-8").splitlines()
    manual_lines = _split_manual_and_auto(old_lines)
    manual_aliases = _parse_alias_resource(manual_lines)
    canonical_terms = {term.casefold(): term for term in set(alias_patch) | set(keywords_patch)}
    merged = OrderedDict(manual_aliases)
    additions: list[tuple[str, str]] = []
    conflicts: list[dict[str, str]] = []

    for canonical in _sort_terms(set(alias_patch)):
        aliases = alias_patch.get(canonical, [])
        for alias in _sort_terms(set(aliases)):
            if not alias or alias.casefold() == canonical.casefold():
                continue
            key = alias.casefold()
            reserved_canonical = canonical_terms.get(key)
            if reserved_canonical is not None and reserved_canonical != canonical:
                conflicts.append({
                    "alias": alias,
                    "existing_canonical": reserved_canonical,
                    "new_canonical": canonical,
                    "decision": "kept reserved canonical identity",
                })
                continue
            existing = merged.get(key)
            if existing:
                old_alias, old_canonical = existing
                if old_canonical != canonical:
                    conflicts.append({
                        "alias": alias,
                        "existing_canonical": old_canonical,
                        "new_canonical": canonical,
                        "decision": f"kept existing mapping {old_alias}|{old_canonical}",
                    })
                continue
            merged[key] = (alias, canonical)
            additions.append((alias, canonical))

    conflict_report = REPORT_DIR / "drug_alias_conflicts.tsv"
    _write_alias_conflict_report(conflict_report, conflicts)

    out_lines = manual_lines[:]
    if out_lines:
        out_lines.append("")
    out_lines.extend([
        AUTO_MARKER,
        f"# source: {PATCH_MODULE.relative_to(ROOT)}::MEDICATION_ALIASES_PATCH",
        "# format: alias|canonical",
        f"# last updated: {datetime.now(timezone.utc).isoformat()}",
        f"# total mappings: {len(merged)}",
        f"# conflicts kept existing: {len(conflicts)}",
    ])
    for alias, canonical in sorted(additions, key=lambda pair: (pair[0].casefold(), pair[0], pair[1])):
        out_lines.append(f"{alias}|{canonical}")
    out_lines.append(AUTO_END_MARKER)
    target_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")

    return {
        "file": str(target_path.relative_to(ROOT)),
        "manual_mappings": len(manual_aliases),
        "patch_alias_values": sum(len(v) for v in alias_patch.values()),
        "added_mappings": len(additions),
        "conflicts": len(conflicts),
        "final_mappings": len(merged),
        "conflict_report": str(conflict_report),
    }


def _write_alias_conflict_report(path: Path, conflicts: list[dict[str, str]]) -> None:
    lines = ["alias\texisting_canonical\tnew_canonical\tdecision"]
    for item in conflicts:
        lines.append(
            "\t".join([
                item["alias"],
                item["existing_canonical"],
                item["new_canonical"],
                item["decision"],
            ])
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _merge_medication_constants(
    alias_patch: dict[str, list[str]],
    keywords_patch: list[str],
) -> dict[str, Any]:
    source = MEDICATION_CONSTANTS.read_text(encoding="utf-8")
    tree = ast.parse(source)

    alias_node = _find_assignment(tree, "MEDICATION_ALIASES")
    keywords_node = _find_assignment(tree, "MEDICATION_KEYWORDS")
    extra_node = _find_assignment(tree, "MEDICATION_KEYWORDS_EXTRA")
    if alias_node is None:
        raise ValueError("MEDICATION_ALIASES assignment not found")
    if keywords_node is None:
        raise ValueError("MEDICATION_KEYWORDS assignment not found")

    existing_aliases = ast.literal_eval(alias_node.value)  # type: ignore[arg-type]
    medication_group_terms = _collect_medication_group_terms(tree)

    merged_aliases = _merge_alias_dict(existing_aliases, alias_patch, keywords_patch)
    extra_keywords = _build_keywords_extra(
        alias_patch=alias_patch,
        keywords_patch=keywords_patch,
        existing_group_terms=medication_group_terms,
    )

    replacements: list[tuple[int, int, str]] = []
    replacements.append((
        alias_node.lineno,
        alias_node.end_lineno or alias_node.lineno,
        _format_alias_dict(merged_aliases),
    ))

    keyword_start = extra_node.lineno if extra_node is not None else keywords_node.lineno
    replacements.append((
        keyword_start,
        keywords_node.end_lineno or keywords_node.lineno,
        _format_keywords_block(extra_keywords),
    ))

    new_source = _replace_line_ranges(source, replacements)
    ast.parse(new_source)
    MEDICATION_CONSTANTS.write_text(new_source, encoding="utf-8")

    return {
        "file": str(MEDICATION_CONSTANTS.relative_to(ROOT)),
        "aliases_before_keys": len(existing_aliases),
        "aliases_after_keys": len(merged_aliases),
        "aliases_before_values": sum(len(v) for v in existing_aliases.values()),
        "aliases_after_values": sum(len(v) for v in merged_aliases.values()),
        "keywords_extra": len(extra_keywords),
    }


def _find_assignment(tree: ast.Module, name: str) -> ast.Assign | ast.AnnAssign | None:
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    return node
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name:
            return node
    return None


def _collect_medication_group_terms(tree: ast.Module) -> set[str]:
    terms: set[str] = set()
    for node in tree.body:
        name = None
        value = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            name = node.target.id
            value = node.value
        if name and name.endswith("_MEDICATIONS") and value is not None:
            terms.update(ast.literal_eval(value))
    return terms


def _merge_alias_dict(
    existing_aliases: dict[str, list[str]],
    alias_patch: dict[str, list[str]],
    keywords_patch: list[str],
) -> OrderedDict[str, list[str]]:
    merged: OrderedDict[str, list[str]] = OrderedDict()
    for key, aliases in existing_aliases.items():
        if _drug_pollution_reason(key):
            continue
        merged[key] = _dedupe_preserve_order([
            alias for alias in list(aliases) if not _drug_pollution_reason(alias)
        ])

    all_keys = set(alias_patch) | set(keywords_patch)
    for key in _sort_terms(all_keys):
        current = merged.setdefault(key, [])
        seen = set(current)
        for alias in _sort_terms(set(alias_patch.get(key, []))):
            if alias not in seen:
                current.append(alias)
                seen.add(alias)
    return merged


def _build_keywords_extra(
    *,
    alias_patch: dict[str, list[str]],
    keywords_patch: list[str],
    existing_group_terms: set[str],
) -> list[str]:
    terms = (set(alias_patch) | set(keywords_patch)) - existing_group_terms
    return _sort_terms(terms)


def _format_alias_dict(aliases: OrderedDict[str, list[str]]) -> str:
    lines = ["MEDICATION_ALIASES: dict[str, list[str]] = {"]
    for key, values in aliases.items():
        if values:
            value_repr = _format_string_list(values, indent=8)
            lines.append(f"    {_py_string(key)}: {value_repr},")
        else:
            lines.append(f"    {_py_string(key)}: [],")
    lines.append("}")
    return "\n".join(lines)


def _format_keywords_block(extra_keywords: list[str]) -> str:
    return "\n".join([
        "MEDICATION_KEYWORDS_EXTRA = " + _format_string_list(extra_keywords, indent=4),
        "",
        "MEDICATION_KEYWORDS = (",
        "    ANTIPLATELET_MEDICATIONS",
        "    + ANTICOAGULANT_MEDICATIONS",
        "    + STATIN_MEDICATIONS",
        "    + PPI_MEDICATIONS",
        "    + NEUROPROTECTIVE_MEDICATIONS",
        "    + ANTIBIOTIC_MEDICATIONS",
        "    + CARDIOVASCULAR_MEDICATIONS",
        "    + METABOLIC_MEDICATIONS",
        "    + THROMBOLYTIC_MEDICATIONS",
        "    + MEDICATION_KEYWORDS_EXTRA",
        ")",
    ])


def _format_string_list(values: list[str], *, indent: int) -> str:
    if not values:
        return "[]"
    pad = " " * indent
    lines = ["["]
    for value in values:
        lines.append(f"{pad}{_py_string(value)},")
    lines.append(" " * (indent - 4) + "]")
    return "\n".join(lines)


def _py_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _replace_line_ranges(source: str, replacements: list[tuple[int, int, str]]) -> str:
    lines = source.splitlines()
    for start, end, replacement in sorted(replacements, reverse=True):
        lines[start - 1:end] = replacement.splitlines()
    return "\n".join(lines) + "\n"


def _print_resource_stats(stats: list[dict[str, Any]]) -> None:
    print("RESOURCE_MERGE_STATS")
    for item in stats:
        print(
            f"{item['file']}: manual_terms={item['manual_terms']} "
            f"source_terms={item['source_terms']} added_terms={item['added_terms']} "
            f"final_terms={item['final_terms']}"
        )


def _print_symptom_filter_report(report: dict[str, Any]) -> None:
    print("SYMPTOM_FILTER")
    print(
        f"before={report['before']} after={report['after']} "
        f"filtered={report['filtered']} recovered={report['recovered']}"
    )
    print("SYMPTOM_FILTER_SAMPLE")
    for term, reason in report["sample"]:
        print(f"{term}\t{reason}")
    print("SYMPTOM_RECOVERED_SAMPLE")
    for term, reason in report["recovered_sample"]:
        print(f"{term}\t{reason}")


def _print_drug_pollution_report(
    resource_stats: list[dict[str, Any]],
    constants_pollution: list[tuple[str, str]],
) -> None:
    print("DRUG_POLLUTION_FILTER")
    for item in resource_stats:
        if "pollution_removed" not in item:
            continue
        print(f"{item['file']}: removed={item['pollution_removed']}")
        for term, reason in item["pollution_sample"]:
            print(f"{term}\t{reason}")
    print(f"medication_patch_pollution_removed={len(constants_pollution)}")
    for term, reason in constants_pollution[:20]:
        print(f"{term}\t{reason}")


def _print_alias_resource_stat(stat: dict[str, Any]) -> None:
    print("DRUG_ALIAS_RESOURCE")
    print(
        f"{stat['file']}: manual_mappings={stat['manual_mappings']} "
        f"patch_alias_values={stat['patch_alias_values']} added_mappings={stat['added_mappings']} "
        f"conflicts={stat['conflicts']} final_mappings={stat['final_mappings']}"
    )
    print(f"alias_conflict_report={stat['conflict_report']}")


def _print_constants_stat(stat: dict[str, Any]) -> None:
    print("MEDICATION_CONSTANTS")
    print(
        f"{stat['file']}: aliases_before_keys={stat['aliases_before_keys']} "
        f"aliases_after_keys={stat['aliases_after_keys']} "
        f"aliases_before_values={stat['aliases_before_values']} "
        f"aliases_after_values={stat['aliases_after_values']} "
        f"keywords_extra={stat['keywords_extra']}"
    )


if __name__ == "__main__":
    main()
