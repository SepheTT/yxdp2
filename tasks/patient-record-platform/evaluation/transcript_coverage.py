# -*- coding: utf-8 -*-
"""Classify checklist pages by transcription completeness (protocol §7, 2026-09-27).

A page is "transcription-incomplete" when more than 10% of its gold facts cannot be
found in the page's own transcript: every short field value (<= 40 chars) of the
fact must appear verbatim (NFKC, whitespace removed) in the text of the page's
content units. This uses only the transcript and the gold answer, never the
system's extracted facts, so it cannot be tuned by extraction results.
"""
import csv
import argparse
import json
import sys
import unicodedata
from pathlib import Path

BASE = Path(__file__).resolve().parent
FIXTURES = BASE.parents[2] / "backend" / "tests" / "fixtures" / "patient_record_facts" / "eval_pages"
THRESHOLD = 0.90
# Only values that are verbatim transcriptions. Classifications (category, order
# type), labels and section headings, combination marks and composed times are
# excluded, because by rule they are not copied from the page text.
CORE_VALUES = {"basic_info": ("value",), "diagnosis": ("name",), "medication_order": ("name", "dose"),
               "lab_result": ("name", "result"), "vital_sign": ("value",), "billing": ("name", "amount")}
csv.field_size_limit(sys.maxsize)


def norm(value) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKC", str(value or "")) if not ch.isspace())


def page_texts(sample: str, electronic_v2: bool = False, fixtures: Path = FIXTURES) -> tuple[dict[int, str], dict[int, str], dict[int, set[str]]]:
    texts: dict[int, list[str]] = {}
    methods: dict[int, set[str]] = {}
    with open(fixtures / sample / "content_units.csv", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            page = int(row["page_no"])
            texts.setdefault(page, []).append(row["full_text"] or "")
            if row.get("table_ref_json"):
                texts[page].append(row["table_ref_json"])
            source = json.loads(row.get("source_json") or "{}")
            quality = json.loads(row.get("quality_json") or "{}")
            method = row.get("recognition_method") or source.get("recognition_method") or source.get("method") or quality.get("recognition_method")
            methods.setdefault(page, set()).add(str(method or "unknown").lower())
    kind = {}
    for page, values in methods.items():
        # V2 classifies the PDF page, not every embedded image on that page.
        # The default branch preserves the frozen s1-s3 scoring behavior.
        if electronic_v2 and any("text_layer" in value for value in values):
            kind[page] = "electronic"
        elif any("ocr" in value for value in values):
            kind[page] = "scan" if electronic_v2 else "scan_or_mixed"
        elif values == {"text_layer"}:
            kind[page] = "electronic"
        else:
            kind[page] = "unknown"
    return {page: norm("".join(parts)) for page, parts in texts.items()}, kind, methods


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", nargs="+", choices=("s1", "s2", "s3", "s4", "s5"), default=("s1", "s2", "s3"))
    parser.add_argument("--output-file", type=Path, default=BASE / "transcript-coverage-current.json")
    parser.add_argument("--electronic-v2", action="store_true", help="classify text_layer+ocr as electronic; OCR-only as scan")
    parser.add_argument("--evaluation-dir", type=Path, required=True, help="external gold-candidates directory")
    parser.add_argument("--fixtures-dir", type=Path, default=Path.home()/".yxdp2/prp-repo-archive/fixtures/patient_record_facts/eval_pages")
    args = parser.parse_args()
    if BASE.parents[2] in args.output_file.resolve().parents:
        parser.error("patient coverage output must be outside the repository")
    if args.output_file.resolve() == (BASE / "transcript-coverage.json").resolve():
        parser.error("the frozen transcript-coverage.json must not be overwritten")
    result = {}
    for sample in args.samples:
        texts, kinds, methods = page_texts(sample, args.electronic_v2, args.fixtures_dir)
        pages = {}
        for path in sorted((args.evaluation_dir / "gold-candidates" / sample).glob("p*.json")):
            doc = json.loads(path.read_text(encoding="utf-8"))
            page, text = doc["page"], texts.get(doc["page"], "")
            found = missing = 0
            examples = []
            for fact in doc["facts"]:
                keys = CORE_VALUES.get(fact["dimension"], ())
                values = [norm(fact["fields"].get(k)) for k in keys
                          if isinstance(fact["fields"].get(k), str) and 0 < len(norm(fact["fields"].get(k))) <= 40]
                if not values:
                    continue
                if all(v in text for v in values):
                    found += 1
                else:
                    missing += 1
                    if len(examples) < 5:
                        examples.append({k: v for k, v in fact["fields"].items()})
            total = found + missing
            coverage = found / total if total else 1.0
            # Missing/unknown provenance cannot qualify for the strict electronic group.
            pages[page] = {"facts": total, "found_in_transcript": found, "coverage": round(coverage, 4),
                           "complete": coverage >= THRESHOLD and kinds.get(page, "unknown") != "unknown",
                           "page_type": kinds.get(page, "unknown"),
                           "recognition_methods": sorted(methods.get(page, set())),
                           "missing_examples": examples}
        result[sample] = pages
    args.output_file.parent.mkdir(parents=True, exist_ok=True)
    args.output_file.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for sample, pages in result.items():
        bad = sorted(p for p, v in pages.items() if not v["complete"])
        print(sample, "incomplete pages:", bad)


if __name__ == "__main__":
    main()
