#!/usr/bin/env python3
"""Probe: recover an unreadable PDF text layer by recognizing each distinct glyph once.

Target case: embedded simple fonts (e.g. FzBookMaker Type1 subsets) with no
/ToUnicode and non-semantic /Differences glyph names, so every extractor emits
garbage although the glyph outlines are intact.

Read-only on the source PDF and on parse artifacts; writes only under --out.
Three stages, run separately so the online call is an explicit step:

  extract    offline  font audit, per-char crops, glyph clustering, glyph sheet PDF
  recognize  ONLINE   send the glyph sheet through the production OCR path
                      (backend parse_pdf_with_vlm -> ocr-adapter -> MinerU API)
  evaluate   offline  decode the text layer, compare with the MinerU page parse,
                      rerun the table-cell alignment gate on the decoded text
  disagreements offline  per-glyph agreement with the MinerU page parse; lists
                      glyphs whose decoded reading is disputed, for human review

Independence caveat: the recognizer is MinerU again, reading isolated glyphs
instead of whole pages. The decoded layer is therefore a cross-check with a
global one-glyph-one-character constraint, not a fully independent source.

Usage (from repo root):
  backend/.venv/bin/python scripts/pdf_glyph_decode_probe.py extract --pdf X.pdf
  backend/.venv/bin/python scripts/pdf_glyph_decode_probe.py recognize --out DIR
  backend/.venv/bin/python scripts/pdf_glyph_decode_probe.py evaluate --out DIR \
      --mineru-payload .../raw_ocr_payload.json
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

import fitz
import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND = REPO_ROOT / "backend"

RENDER_ZOOM = 8            # page raster scale used for glyph crops
NORM_SIZE = 32             # clustering thumbnail edge (px)
CLUSTER_DISTANCE = 0.08    # mean abs grey diff (0..1) to join a cluster
BLANK_INK_PIXELS = 3       # crops with fewer dark pixels are whitespace glyphs
SHEET_COLUMNS = 4
SHEET_ROWS = 26
SHEET_DPI = 200
LABEL_RE = re.compile(r"G\s*(\d{4})\s*[=＝:：]\s*(.*?)(?=\s*G\s*\d{4}\s*[=＝:：]|\s*$)", re.M)
NONSEMANTIC_GLYPH_NAME = re.compile(r"^/(G[0-9A-Fa-f]{2,4}|g\d+|glyph\d+|cid\d+|index\d+|C\d+)$")


def _cjk(text: str) -> int:
    return sum("一" <= ch <= "鿿" for ch in text)


def _write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")


# --------------------------------------------------------------------------
# extract
# --------------------------------------------------------------------------

def _encoding_names(doc: fitz.Document, xref: int) -> list[str]:
    kind, value = doc.xref_get_key(xref, "Encoding")
    if kind == "xref":
        value = doc.xref_object(int(value.split()[0]))
    elif kind != "dict":
        return []
    match = re.search(r"/Differences\s*\[(.*?)\]", value, re.S)
    return re.findall(r"/[^\s/\[\]]+", match.group(1)) if match else []


def audit_fonts(doc: fitz.Document) -> dict[str, dict]:
    """Classify every embedded font; key = BaseFont without subset tag."""
    fonts: dict[str, dict] = {}
    for page in doc:
        for xref, _ext, ftype, basefont, _res, encoding, *_ in page.get_fonts(full=True):
            name = basefont.split("+", 1)[-1]
            if name in fonts:
                continue
            info = {"xref": xref, "basefont": basefont, "type": ftype, "encoding": encoding,
                    "to_unicode": False, "nonsemantic_names": 0, "difference_names": 0}
            if xref:
                try:
                    info["to_unicode"] = doc.xref_get_key(xref, "ToUnicode")[0] != "null"
                    names = _encoding_names(doc, xref)
                except RuntimeError:
                    names = []
                info["difference_names"] = len(names)
                info["nonsemantic_names"] = sum(bool(NONSEMANTIC_GLYPH_NAME.match(n)) for n in names)
            standard_simple = xref == 0 or (encoding in {"WinAnsiEncoding", "MacRomanEncoding", "StandardEncoding"}
                                            and not info["nonsemantic_names"])
            info["trusted"] = bool(info["to_unicode"] or standard_simple)
            fonts[name] = info
    return fonts


def _span_fonts(span_font: str, fonts: dict[str, dict]) -> list[dict]:
    # MuPDF truncates span font names; one span name can match several fonts.
    return [info for name, info in fonts.items() if name == span_font or name.startswith(span_font)]


def _page_gray(page: fitz.Page) -> tuple[np.ndarray, fitz.Matrix]:
    matrix = fitz.Matrix(RENDER_ZOOM, RENDER_ZOOM)
    pix = page.get_pixmap(matrix=matrix, colorspace=fitz.csGRAY, alpha=False)
    image = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.stride)[:, : pix.width]
    return image, matrix


def _crop(image: np.ndarray, matrix: fitz.Matrix, bbox) -> np.ndarray | None:
    rect = fitz.Rect(bbox) * matrix
    x0, y0 = max(int(rect.x0), 0), max(int(rect.y0), 0)
    x1, y1 = min(int(rect.x1 + 0.999), image.shape[1]), min(int(rect.y1 + 0.999), image.shape[0])
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return image[y0:y1, x0:x1]


def _thumb(crop: np.ndarray) -> np.ndarray:
    return np.asarray(Image.fromarray(crop).resize((NORM_SIZE, NORM_SIZE), Image.BILINEAR), dtype=np.float32) / 255.0


def extract(pdf: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "glyphs").mkdir(exist_ok=True)
    doc = fitz.open(str(pdf))
    fonts = audit_fonts(doc)

    clusters: list[dict] = []                 # recognition units
    reps_by_key: dict[tuple, list[tuple[np.ndarray, int]]] = defaultdict(list)
    best_crop: dict[int, np.ndarray] = {}
    pages: list[dict] = []
    for page in doc:
        image, matrix = _page_gray(page)
        tokens: list = []                     # str = literal char, int = cluster id
        stats = Counter()
        for block in page.get_text("rawdict")["blocks"]:
            if block.get("type") != 0:
                continue
            for line in block["lines"]:
                line_chars = [(span, ch) for span in line["spans"] for ch in span["chars"]]
                for index, (span, ch) in enumerate(line_chars):
                    candidates = _span_fonts(span["font"], fonts)
                    trusted = bool(candidates) and all(info["trusted"] for info in candidates)
                    if trusted:
                        tokens.append(ch["c"])
                        stats["trusted_chars"] += 1
                        continue
                    stats["untrusted_chars"] += 1
                    # Widths in these fonts are em-sized even for Latin glyphs, so the
                    # reported bbox overlaps the next glyph; clip at the next origin.
                    bbox = list(ch["bbox"])
                    if index + 1 < len(line_chars):
                        next_x0 = line_chars[index + 1][1]["bbox"][0]
                        if bbox[0] < next_x0 < bbox[2]:
                            bbox[2] = next_x0
                    crop = _crop(image, matrix, bbox)
                    if crop is None or int((crop < 128).sum()) < BLANK_INK_PIXELS:
                        tokens.append(" ")
                        stats["blank_glyphs"] += 1
                        continue
                    thumb = _thumb(crop)
                    key = (span["font"], ch["c"])
                    cluster_id = next((cid for rep, cid in reps_by_key[key]
                                       if float(np.abs(rep - thumb).mean()) < CLUSTER_DISTANCE), None)
                    if cluster_id is None:
                        cluster_id = len(clusters)
                        reps_by_key[key].append((thumb, cluster_id))
                        clusters.append({"cluster_id": cluster_id, "span_font": key[0],
                                         "code": ord(key[1]) if len(key[1]) == 1 else key[1],
                                         "font_candidates": len(candidates), "count": 0,
                                         "first_page": page.number + 1,
                                         "first_bbox": [round(v, 2) for v in bbox]})
                    clusters[cluster_id]["count"] += 1
                    if cluster_id not in best_crop or crop.size > best_crop[cluster_id].size:
                        best_crop[cluster_id] = crop.copy()
                    tokens.append(cluster_id)
                tokens.append("\n")
        pages.append({"page_no": page.number + 1, "tokens": tokens, **stats})

    for cluster in clusters:
        Image.fromarray(best_crop[cluster["cluster_id"]]).save(out / "glyphs" / f"c{cluster['cluster_id']:05d}.png")
    split_keys = {key: len(reps) for key, reps in reps_by_key.items() if len(reps) > 1}
    _build_sheet(out, clusters)

    summary = {
        "source_pdf": str(pdf),
        "source_sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
        "page_count": len(pages),
        "fonts_total": len(fonts),
        "fonts_untrusted": sum(not f["trusted"] for f in fonts.values()),
        "untrusted_chars": sum(p.get("untrusted_chars", 0) for p in pages),
        "trusted_chars": sum(p.get("trusted_chars", 0) for p in pages),
        "blank_glyphs": sum(p.get("blank_glyphs", 0) for p in pages),
        "font_code_keys": len(reps_by_key),
        "glyph_clusters": len(clusters),
        "keys_split_by_shape": len(split_keys),
        "sheet_pages": -(-len(clusters) // (SHEET_COLUMNS * SHEET_ROWS)),
        "pages_untrusted_ratio": {p["page_no"]: round(p.get("untrusted_chars", 0) / max(1, p.get("untrusted_chars", 0) + p.get("trusted_chars", 0)), 3) for p in pages},
    }
    _write_json(out / "fonts.json", fonts)
    _write_json(out / "clusters.json", clusters)
    _write_json(out / "pages.json", pages)
    _write_json(out / "extract_summary.json", summary)
    print(json.dumps({k: v for k, v in summary.items() if k != "pages_untrusted_ratio"}, ensure_ascii=False, indent=1))


def _build_sheet(out: Path, clusters: list[dict], *, filename: str = "glyph_sheet.pdf",
                 columns: int = SHEET_COLUMNS, rows: int = SHEET_ROWS, separator: str = "=") -> Path:
    """Image-only PDF: one 'G0001<sep> <glyph>' entry per cluster, laid out as text lines.

    A dense multi-column grid can be classified as a table and '=' can trigger
    formula recognition; the retry sheet therefore uses one column and ':'.
    """
    per_page = columns * rows
    width, height, margin = 595, 842, 36
    col_w = (width - 2 * margin) / columns
    row_h = (height - 2 * margin) / rows
    glyph_pt = min(row_h * 0.62, 16)
    sheet = fitz.open()
    for start in range(0, len(clusters), per_page):
        draft = fitz.open()
        page = draft.new_page(width=width, height=height)
        for offset, cluster in enumerate(clusters[start : start + per_page]):
            col, row = divmod(offset, rows)
            x = margin + col * col_w
            baseline = margin + row * row_h + row_h * 0.72
            page.insert_text((x, baseline), f"G{cluster['cluster_id'] + 1:04d}{separator}", fontsize=11, fontname="helv")
            crop_path = out / "glyphs" / f"c{cluster['cluster_id']:05d}.png"
            with Image.open(crop_path) as im:
                aspect = im.width / max(1, im.height)
            left = x + 52
            page.insert_image(fitz.Rect(left, baseline - glyph_pt * 0.85, left + glyph_pt * aspect, baseline + glyph_pt * 0.15),
                              filename=str(crop_path))
        pix = page.get_pixmap(dpi=SHEET_DPI, colorspace=fitz.csGRAY)
        target = sheet.new_page(width=width, height=height)
        # PNG keeps the sheet under the OCR batch size limit (raw pixmaps force splits).
        target.insert_image(target.rect, stream=pix.tobytes("png"))
    path = out / filename
    sheet.save(str(path), deflate=True, garbage=3)
    return path


# --------------------------------------------------------------------------
# recognize (online)
# --------------------------------------------------------------------------

def _result_texts(result) -> str:
    """Page text plus every structured item (tables/formulas are not in page text)."""
    parts = [result.text or ""]
    structured = (result.metadata or {}).get("structured_content") or {}
    for page in structured.get("pages") or []:
        for item in page.get("items") or []:
            content = item.get("content") if isinstance(item.get("content"), dict) else {}
            for key in ("text", "markdown", "html"):
                value = content.get(key)
                if isinstance(value, str) and value:
                    parts.append(re.sub(r"<[^>]+>", " ", value) if key == "html" else value)
    return "\n".join(parts)


def _valid_reading(value: str) -> bool:
    return bool(value) and "\\" not in value and "lateximages" not in value and len(value) <= 4


ROMAN_GLYPHS = {"II", "III", "IV", "VI", "VII", "VIII", "IX", "XI", "XII"}
LATEX_GLYPHS = {r"\geqslant": "≥", r"\geq": "≥", r"\leqslant": "≤", r"\leq": "≤",
                r"\alpha": "α", r"\beta": "β", r"\gamma": "γ", r"\mu": "μ", r"\sim": "~", r"\pm": "±"}


def _decode_reading(value: str) -> str | None:
    """One glyph must decode to one character; anything else stays unknown.

    Multi-character readings come from a dropped neighbour label or from the
    recognizer completing a word; taking the first character would be a guess.
    """
    value = value.strip()
    if len(value) == 1:
        return value
    if value in ROMAN_GLYPHS:
        return value
    return LATEX_GLYPHS.get(value.strip("$ "))


def recognize(out: Path, *, retry_unresolved: bool = False) -> None:
    sys.path.insert(0, str(BACKEND))
    from app.parsing.vlm_ocr_parser import parse_pdf_with_vlm

    clusters = json.loads((out / "clusters.json").read_text(encoding="utf-8"))
    map_path = out / "glyph_map.json"
    mapping: dict[str, str] = {}
    if retry_unresolved:
        mapping = {k: v for k, v in json.loads(map_path.read_text(encoding="utf-8")).items()
                   if _valid_reading(v) and len(v) == 1}
        targets = [c for c in clusters if str(c["cluster_id"]) not in mapping]
        sheet = _build_sheet(out, targets, filename="glyph_sheet_retry.pdf", columns=1, rows=30, separator=":")
        raw_name = "recognize_raw_retry.json"
    else:
        targets = clusters
        sheet = out / "glyph_sheet.pdf"
        raw_name = "recognize_raw.json"
    result = parse_pdf_with_vlm(sheet, force_all_pages=True)
    text = _result_texts(result)
    _write_json(out / raw_name, {
        "sheet": sheet.name, "target_clusters": len(targets),
        "parse_status": result.parse_status, "total_pages": result.total_pages,
        "ocr_pages": result.ocr_pages, "parse_failed_pages": result.parse_failed_pages,
        "parse_sources": result.parse_sources, "text": result.text, "all_text": text,
        "pages": [{"page_no": p.get("page_no"), "text": p.get("text")} for p in result.pages],
        "structured_content": (result.metadata or {}).get("structured_content"),
    })
    if result.parse_status != "success":
        raise SystemExit(f"recognize failed: parse_status={result.parse_status}")

    readings: dict[int, list[str]] = defaultdict(list)
    for match in LABEL_RE.finditer(text):
        readings[int(match.group(1)) - 1].append(match.group(2).strip())
    conflicts, invalid = [], []
    for cluster in targets:
        cid = cluster["cluster_id"]
        values = list(dict.fromkeys(v for v in readings.get(cid, []) if v))
        valid = [v for v in values if _valid_reading(v) or v.strip("$ ") in LATEX_GLYPHS]
        if len(set(valid)) > 1:
            conflicts.append({"cluster_id": cid, "readings": valid})
            continue                     # ambiguous: leave unmapped, never guess
        if valid:
            mapping[str(cid)] = valid[0]
        elif values:
            invalid.append({"cluster_id": cid, "readings": values})
    target_ids = {c["cluster_id"] for c in clusters}
    stray = sorted(k for k in readings if k not in target_ids)
    _write_json(map_path, mapping)
    unmatched = [c["cluster_id"] for c in clusters if str(c["cluster_id"]) not in mapping]
    multi_char = [{"cluster_id": int(k), "reading": v} for k, v in mapping.items() if len(v) != 1]
    summary = {
        "clusters": len(clusters),
        "this_run_targets": len(targets),
        "mapped": len(mapping),
        "unmatched": len(unmatched),
        "unmatched_occurrences": sum(clusters[c]["count"] for c in unmatched),
        "label_conflicts": len(conflicts),
        "invalid_readings": len(invalid),
        "multi_char_readings": len(multi_char),
        "stray_labels": len(stray),
    }
    unmatched_rows = [{"cluster_id": c, "count": clusters[c]["count"]} for c in unmatched]
    _write_json(out / ("recognize_summary_retry.json" if retry_unresolved else "recognize_summary.json"),
                {**summary, "unmatched": unmatched_rows, "conflicts": conflicts,
                 "invalid": invalid, "multi_char": multi_char})
    _write_review_html(out, clusters, mapping)
    print(json.dumps(summary, ensure_ascii=False, indent=1))


def _write_review_html(out: Path, clusters: list[dict], mapping: dict[str, str]) -> None:
    rows = []
    for cluster in sorted(clusters, key=lambda c: -c["count"]):
        cid = cluster["cluster_id"]
        reading = mapping.get(str(cid))
        rows.append(
            f"<tr><td>G{cid + 1:04d}</td><td><img src='glyphs/c{cid:05d}.png' height='40'></td>"
            f"<td class='r'>{html.escape(reading) if reading is not None else '<b>—</b>'}</td>"
            f"<td>{cluster['count']}</td><td>{html.escape(cluster['span_font'])}</td>"
            f"<td>p{cluster['first_page']}</td></tr>"
        )
    (out / "review.html").write_text(
        "<!doctype html><meta charset='utf-8'><title>Glyph review</title>"
        "<style>body{font-family:sans-serif}td{border-bottom:1px solid #ddd;padding:2px 8px}"
        ".r{font-size:28px}</style><p>按出现次数排序，先抽查高频字形。</p><table>"
        "<tr><th>id</th><th>字形</th><th>识别</th><th>次数</th><th>字体</th><th>首见</th></tr>"
        + "".join(rows) + "</table>",
        encoding="utf-8",
    )


# --------------------------------------------------------------------------
# evaluate
# --------------------------------------------------------------------------

def _glyph_mapping(out: Path) -> tuple[dict[str, str], dict[str, str]]:
    """Return (cluster id -> decoded text, cluster id -> reading source)."""
    mapping = {k: d for k, v in json.loads((out / "glyph_map.json").read_text(encoding="utf-8")).items()
               if (d := _decode_reading(v)) is not None}
    sources = {k: "mineru_glyph" for k in mapping}
    manual_path = out / "manual_map.json"
    if manual_path.is_file():
        # Fills only glyphs the recognizer left unresolved; never overrides a reading.
        manual = json.loads(manual_path.read_text(encoding="utf-8"))
        for k, v in manual["map"].items():
            if k not in mapping:
                mapping[k] = v
                sources[k] = manual.get("source", "manual")
    corrections_path = out / "corrections.json"
    if corrections_path.is_file():
        # Human-confirmed corrections outrank every automatic or assisted reading.
        corrections = json.loads(corrections_path.read_text(encoding="utf-8"))
        for k, v in corrections["map"].items():
            mapping[k] = v
            sources[k] = corrections.get("source", "human_confirmed")
    return mapping, sources


def _decode_pages(out: Path) -> dict[int, str]:
    pages = json.loads((out / "pages.json").read_text(encoding="utf-8"))
    mapping, _sources = _glyph_mapping(out)
    decoded = {}
    for page in pages:
        decoded[page["page_no"]] = "".join(
            token if isinstance(token, str) else mapping.get(str(token), "�")
            for token in page["tokens"]
        )
    return decoded


def _classify_failure(cell_key: str, page_key: str) -> tuple[str, str]:
    """'unknown_only' if every mismatch in the best window is an undecoded glyph."""
    length = len(cell_key)
    best_score, best_window = -1.0, ""
    for start in range(0, max(1, len(page_key) - length + 1)):
        window = page_key[start : start + length]
        score = SequenceMatcher(None, cell_key, window, autojunk=False).ratio()
        if score > best_score:
            best_score, best_window = score, window
    unknown = other = 0
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, cell_key, best_window, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        span_unknown = best_window[j1:j2].count("�")
        unknown += span_unknown
        other += max(i2 - i1, j2 - j1) - span_unknown
    return ("unknown_only" if other <= 0 < unknown else "text_differs"), best_window


def evaluate(out: Path, mineru_payload: Path | None) -> None:
    sys.path.insert(0, str(BACKEND))
    from app.services import document_parse_orchestrator_service as orch

    decoded = _decode_pages(out)
    (out / "decoded_text.txt").write_text(
        "".join(f"\n\n===== page {n} =====\n{t}" for n, t in sorted(decoded.items())), encoding="utf-8")
    report: dict = {
        "decoded_cjk_total": sum(_cjk(t) for t in decoded.values()),
        "decoded_unknown_total": sum(t.count("�") for t in decoded.values()),
        "pages": {},
    }
    if mineru_payload:
        payload = json.loads(mineru_payload.read_text(encoding="utf-8"))
        mineru_text: dict[int, list[str]] = defaultdict(list)
        for page in payload.get("pages") or []:
            for item in page.get("items") or []:
                if item.get("type") == "table":
                    continue
                text = (item.get("content") or {}).get("text")
                if text:
                    mineru_text[page["page_idx"] + 1].append(str(text))
        decoded_keys = {n: orch._table_alignment_key(t) for n, t in decoded.items()}
        for page_no, decoded_text in sorted(decoded.items()):
            m_key = orch._table_alignment_key("\n".join(mineru_text.get(page_no, [])))
            d_key = decoded_keys[page_no]
            report["pages"][page_no] = {
                "decoded_cjk": _cjk(decoded_text),
                "unknown": decoded_text.count("�"),
                "mineru_prose_cjk": _cjk(m_key),
                "prose_similarity": round(SequenceMatcher(None, m_key, d_key, autojunk=False).ratio(), 4)
                if m_key and d_key else None,
            }
        # Same gate as _validate_mineru_table_page_contract, decoded text as native layer.
        checked = failed = 0
        per_page = defaultdict(lambda: {"checked": 0, "failed": 0})
        failures = []
        for table in payload.get("tables") or []:
            page_no = int(table.get("page_idx") or 0) + 1
            page_key = decoded_keys.get(page_no, "")
            for cell in orch._table_item_cells(table):
                cell_key = orch._table_alignment_key(cell.get("text") or "")
                if len(cell_key) < 2:
                    continue
                score = orch._partial_window_similarity(cell_key, page_key)
                checked += 1
                per_page[page_no]["checked"] += 1
                if score < orch._TABLE_PAGE_ALIGNMENT_THRESHOLD:
                    failed += 1
                    per_page[page_no]["failed"] += 1
                    kind, window = _classify_failure(cell_key, page_key)
                    per_page[page_no][kind] = per_page[page_no].get(kind, 0) + 1
                    failures.append({"page_no": page_no, "cell": cell.get("text"), "similarity": round(score, 3),
                                     "kind": kind, "best_decoded_window": window})
        report["table_gate"] = {
            "threshold": orch._TABLE_PAGE_ALIGNMENT_THRESHOLD,
            "checked_cells": checked,
            "failed_cells": failed,
            "pages": dict(sorted(per_page.items())),
            "pages_would_pass": sorted(p for p, v in per_page.items() if v["failed"] == 0),
            "failure_kinds": dict(Counter(f["kind"] for f in failures)),
        }
        _write_json(out / "table_gate_failures.json", failures)
    _write_json(out / "evaluate_report.json", report)
    print(json.dumps({k: v for k, v in report.items() if k != "pages"}, ensure_ascii=False, indent=1))
    for page_no, row in report["pages"].items():
        print(page_no, row)


# --------------------------------------------------------------------------
# disagreements (offline): per-glyph comparison with the MinerU page parse
# --------------------------------------------------------------------------

def _norm(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", ch).lower() for ch in text if not ch.isspace())


def _mineru_page_texts(payload: dict, orch) -> dict[int, str]:
    """MinerU reading per page: prose items plus table cells, TeX display decoded."""
    def untex(text: str) -> str:
        for command, symbol in orch._TABLE_PAGE_ALIGNMENT_LATEX_SYMBOLS.items():
            text = re.sub(re.escape(command) + r"(?![A-Za-z])", symbol, text)
        text = re.sub(r"\\(?:text|mathrm)\{([^{}]*)\}", r"\1", text)
        return re.sub(r"[${}^_]|\\[A-Za-z]+", "", text)

    texts: dict[int, list[str]] = defaultdict(list)
    for page in payload.get("pages") or []:
        for item in page.get("items") or []:
            if item.get("type") == "table":
                parts = [cell.get("text") or "" for cell in orch._table_item_cells(item)]
            else:
                parts = [str((item.get("content") or {}).get("text") or "")]
            texts[page["page_idx"] + 1].extend(untex(part) for part in parts)
    return {page_no: _norm("".join(parts)) for page_no, parts in texts.items()}


def disagreements(out: Path, mineru_payload: Path) -> None:
    sys.path.insert(0, str(BACKEND))
    from app.services import document_parse_orchestrator_service as orch

    clusters = json.loads((out / "clusters.json").read_text(encoding="utf-8"))
    pages = json.loads((out / "pages.json").read_text(encoding="utf-8"))
    mapping, sources = _glyph_mapping(out)
    mineru = _mineru_page_texts(json.loads(mineru_payload.read_text(encoding="utf-8")), orch)

    agree, extra = Counter(), Counter()
    differ: dict[int, Counter] = defaultdict(Counter)
    contexts: dict[int, list[dict]] = defaultdict(list)
    aligned_chars = total_chars = 0
    for page in pages:
        chars: list[str] = []
        owners: list[int | None] = []            # glyph cluster behind each normalized char
        for token in page["tokens"]:
            text = _norm(token if isinstance(token, str) else mapping.get(str(token), "\ufffd"))
            chars.extend(text)
            owners.extend([token if isinstance(token, int) else None] * len(text))
        decoded, reference = "".join(chars), mineru.get(page["page_no"], "")
        total_chars += len(decoded)
        for tag, i1, i2, j1, j2 in SequenceMatcher(None, decoded, reference, autojunk=False).get_opcodes():
            if tag == "equal":
                aligned_chars += i2 - i1
                agree.update(o for o in owners[i1:i2] if o is not None)
            elif tag == "replace" and i2 - i1 == j2 - j1:
                aligned_chars += i2 - i1
                for offset in range(i2 - i1):
                    owner = owners[i1 + offset]
                    if owner is None:
                        continue
                    differ[owner][reference[j1 + offset]] += 1
                    if len(contexts[owner]) < 3:
                        contexts[owner].append({
                            "page_no": page["page_no"],
                            "decoded": decoded[max(0, i1 + offset - 8): i1 + offset + 9],
                            "mineru": reference[max(0, j1 + offset - 8): j1 + offset + 9],
                        })
            elif tag == "delete":
                extra.update(o for o in owners[i1:i2] if o is not None)

    rows = []
    for cluster in clusters:
        cid = cluster["cluster_id"]
        n_agree, n_extra = agree[cid], extra[cid]
        n_differ = sum(differ[cid].values())
        compared = n_agree + n_differ
        if n_differ >= 2 and n_differ >= n_agree:
            flag = "reading_disputed"
        elif n_differ == 1 and n_agree == 0:
            flag = "single_occurrence_disputed"
        elif n_extra >= 3 and n_extra > 2 * compared:
            flag = "decoded_char_unmatched"     # e.g. a spacing glyph read as punctuation
        else:
            continue
        rows.append({
            "cluster_id": cid, "flag": flag, "decoded": mapping.get(str(cid)),
            "reading_source": sources.get(str(cid)), "occurrences": cluster["count"],
            "agree": n_agree, "differ": n_differ, "unmatched": n_extra,
            "mineru_readings": dict(differ[cid].most_common(3)), "contexts": contexts[cid],
            "first_page": cluster["first_page"],
        })
    rows.sort(key=lambda row: -row["occurrences"])
    summary = {
        "glyph_clusters": len(clusters),
        "decoded_chars_aligned_to_mineru": round(aligned_chars / max(1, total_chars), 3),
        "flagged": len(rows),
        "flagged_occurrences": sum(row["occurrences"] for row in rows),
        "by_flag": dict(Counter(row["flag"] for row in rows)),
        "by_source": dict(Counter(row["reading_source"] for row in rows)),
    }
    _write_json(out / "disagreements.json", {"summary": summary, "rows": rows})
    _write_disagreement_html(out, rows, summary)
    print(json.dumps(summary, ensure_ascii=False, indent=1))


def _write_disagreement_html(out: Path, rows: list[dict], summary: dict) -> None:
    def esc(value) -> str:
        return html.escape("" if value is None else str(value))

    body = []
    for row in rows:
        ctx = "<br>".join(f"p{c['page_no']} 解码 <code>{esc(c['decoded'])}</code> / MinerU <code>{esc(c['mineru'])}</code>"
                          for c in row["contexts"])
        readings = "、".join(f"{esc(k)}×{v}" for k, v in row["mineru_readings"].items())
        body.append(
            f"<tr><td>G{row['cluster_id'] + 1:04d}</td>"
            f"<td><img src='glyphs/c{row['cluster_id']:05d}.png' height='44'></td>"
            f"<td class='r'>{esc(row['decoded'])}</td><td class='r'>{readings}</td>"
            f"<td>{row['occurrences']}</td><td>{row['agree']}/{row['differ']}/{row['unmatched']}</td>"
            f"<td>{esc(row['flag'])}<br><small>{esc(row['reading_source'])}</small></td><td>{ctx}</td><td></td></tr>"
        )
    (out / "disagreements.html").write_text(
        "<!doctype html><meta charset='utf-8'><title>Glyph disagreements</title>"
        "<style>body{font-family:sans-serif;margin:16px}td,th{border-bottom:1px solid #ddd;padding:4px 8px;vertical-align:top}"
        ".r{font-size:24px}code{font-size:15px}</style>"
        f"<p>{esc(json.dumps(summary, ensure_ascii=False))}</p>"
        "<p>一致/不一致/未对齐：同一字形在各处与 MinerU 整页识别的比对次数。按出现次数排序；最后一列供人工判定。</p><table>"
        "<tr><th>id</th><th>字形</th><th>解码</th><th>MinerU 读法</th><th>出现</th><th>一致/不一致/未对齐</th>"
        "<th>标记/来源</th><th>上下文</th><th>判定</th></tr>" + "".join(body) + "</table>",
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="stage", required=True)
    p_extract = sub.add_parser("extract")
    p_extract.add_argument("--pdf", type=Path, required=True)
    p_extract.add_argument("--out", type=Path)
    p_recognize = sub.add_parser("recognize")
    p_recognize.add_argument("--out", type=Path, required=True)
    p_recognize.add_argument("--retry-unresolved", action="store_true",
                             help="re-send only unmapped/invalid clusters on a one-column ':' sheet")
    p_evaluate = sub.add_parser("evaluate")
    p_evaluate.add_argument("--out", type=Path, required=True)
    p_evaluate.add_argument("--mineru-payload", type=Path)
    p_disagree = sub.add_parser("disagreements")
    p_disagree.add_argument("--out", type=Path, required=True)
    p_disagree.add_argument("--mineru-payload", type=Path, required=True)
    args = parser.parse_args()

    if args.stage == "extract":
        out = args.out or REPO_ROOT / "tmp" / "glyph_decode_probe" / hashlib.sha256(args.pdf.read_bytes()).hexdigest()[:12]
        extract(args.pdf, out)
        print(f"out: {out}")
    elif args.stage == "recognize":
        recognize(args.out, retry_unresolved=args.retry_unresolved)
    elif args.stage == "evaluate":
        evaluate(args.out, args.mineru_payload)
    else:
        disagreements(args.out, args.mineru_payload)


if __name__ == "__main__":
    main()
