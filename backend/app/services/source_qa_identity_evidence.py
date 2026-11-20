"""Read-only identity evidence for the ordinary source Q&A prototype."""
from __future__ import annotations

import json
import re
from collections import defaultdict

from app.core.database import fetch_all
from app.services.document_file_identity_service import confirmed_sql, projection_matches
from app.services.document_identity_extractor import (
    PRODUCT_FIELDS, _product_matches, anchors, clean_product, load_identity_windows as _chunks,
)
from app.services.material_blocks.label_sections import split_sections

# Each material type supplies its own field readers. Other types can use full
# titles until a field reader has been declared for that type.
LABEL_FIELDS = (*PRODUCT_FIELDS, "route", "edition")
ROUTE_TEXT = r"静脉(?:滴注|注射|输注)|皮下注射|肌内注射|肌肉注射|口服|雾化吸入"
_INLINE = {
    "generic_name": r"通用名称?",
    "brand_name": r"商品名称?",
    "manufacturer": r"(?:受托)?生产企业(?:名称)?",
    "marketing_authorization_holder": r"上市许可持有人(?:名称)?",
    "specifications": r"规\s*格",
}
_SEPARATE = {field: re.compile(rf"^\s*[【\[]\s*{_INLINE[field]}\s*[】\]]\s*$")
             for field in ("manufacturer", "marketing_authorization_holder", "specifications")}
_EDITION = re.compile(
    r"(?:简化版说明书|说明书[（(]简化版[）)]|本说明书(?:为|系)简化版"
    r"|本说明书(?:仅|只)(?:包含|包括|保留)[^。\n]{2,100}(?:详见|请查阅)[^。\n]{0,30}(?:电子版)?说明书全文)"
)
_ROUTE_FIELD = re.compile(
    rf"(?:给药途径\s*[:：]\s*|(?:本品)?(?:仅限|仅供|仅用于|用于)\s*)({ROUTE_TEXT})"
    rf"|({ROUTE_TEXT})\s*(?:给药|用法用量)"
)
# Includes the existing labelled fields even when a whole section is one chunk.
_ORIGINAL_PATTERN = (
    r"通用名|商品名|生产企业|持有人|规[[:space:]]*格|修订日期|修改日期|"
    r"批准文号|国药准字|给药途径|简化版|说明书|备案号|" + ROUTE_TEXT
)
_NEXT_NAME_FIELD = re.compile(r"(?:【\s*)?(?:英文名称?|汉语拼音|商品名称?|通用名称?|曾用名)\s*(?:】\s*)?[:：]")
_LABEL_TITLE = re.compile(r"^([^\n【】[:：]{3,96}?)说明书"
                          r"(?:[（(]简化版[）)])?(?=\s|请仔细阅读|$)")
_REGISTRY_NAME = re.compile(r"^表格行[:：]\s*药品通用名称?\s*[;；]\s*([^;；\n]+?)\s*$")
_TITLE_LOGO = re.compile(r"^[A-Za-z][A-Za-z .&-]{2,30}\s+([\u3400-\u9fff].+)$")
_FILE_ALIAS_SQL = r"^[[:space:]]*[A-Za-z][A-Za-z .&-]+[[:space:]]+[^ -~]"
_FILE_ALIAS = re.compile(r"\s*([A-Za-z][A-Za-z .&-]+?)\s+([\u4e00-\u9fff]{3,32})\s*")


def bilingual_file_label(text, title):
    match = _FILE_ALIAS.fullmatch(text)
    if match and re.search(r"(?<![A-Za-z])" + re.escape(match[1]) + r"(?![A-Za-z])", title, re.I):
        return match[2], *match.span(2)
    return None


def version(document):
    return {
        "doc_id": document["source_document_id"],
        "parse_run_id": document.get("parse_run_id"),
        "projection_id": document.get("retrieval_projection_id"),
        "file_sha256": document.get("source_file_sha256"),
    }


def original_fields(text, *, material_type="drug_label"):
    """Read independently labelled values in one window, with exact offsets."""
    if material_type != "drug_label":
        return
    sections = split_sections(text)
    for field, label in _INLINE.items():
        direct = re.finditer(
            rf"(?:^|\n)\s*(?:【\s*{label}\s*】\s*|{label}\s*[:：]\s*)([^\n]+)",
            text, re.M,
        )
        spans = [(m[1], m.start(1), m.end(1)) for m in direct]
        if not spans:
            spans = _product_matches(text, sections, field)
        for raw, start, end in spans:
            if field in {"generic_name", "brand_name"} and (following := _NEXT_NAME_FIELD.search(raw)):
                end = start + following.start()
                raw = text[start:end]
            # A heading followed by another heading supplies no field value.
            if not raw.lstrip().startswith(("【", "[")):
                value = clean_product(field, raw)
                if value:
                    yield field, value, start, end
    for raw, start, end in _product_matches(text, sections, "revision_date"):
        yield "revision_date", raw, start, end
    approval = re.fullmatch(r"\s*(?:[【\[]?批准文号[】\]]?\s*[:：]?\s*)?(国药准字\s*[A-Za-z]{1,2}\s*\d{8})[。\s]*", text)
    if approval and (value := clean_product("approval_number", approval[1])):
        yield "approval_number", value, *approval.span(1)
    for m in _ROUTE_FIELD.finditer(text):
        start, end = m.span()
        # A warning, hypothetical or prohibited route cannot name the formulation.
        start_of_sentence = max(text.rfind(mark, 0, start) for mark in ("。", "\n", "；")) + 1
        if not re.search(r"不可|不得|不应|不能|禁止|误|对照|既往", text[start_of_sentence:end]):
            yield "route", m[1] or m[2], start, end
    for m in _EDITION.finditer(text):
        yield "edition", "简化版", *m.span()


def _ref(chunk):
    ref = chunk.get("source_ref")
    if isinstance(ref, str):
        ref = json.loads(ref)
    return ref or {}


def original_identity_windows(row, chunks):
    """Read names from exact metadata windows, including typed registry rows."""
    registries = defaultdict(dict)
    for chunk in chunks:
        ref = _ref(chunk)
        if ref.get("unit_kind") != "table_row" or not ref.get("table_id") or not ref.get("row_id"):
            continue
        key = (chunk["page_no"], ref.get("table_id"))
        text = chunk["text"]
        for label in ("备案号", "药品批准文号"):
            if re.match(rf"^表格行[:：]\s*{label}(?:[;；/])", text):
                locator = anchors([(0, len(text), chunk, 0)], 0, len(text), row)
                if locator:
                    registries[key][label] = locator
    for chunk in chunks:
        text = chunk["text"]
        ref = _ref(chunk)
        key = (chunk["page_no"], ref.get("table_id"))
        fields = [(f, v, a, b, "field") for f, v, a, b in original_fields(text)]
        title = _LABEL_TITLE.match(text)
        if (title and ref.get("unit_kind") == "block" and chunk["page_no"] == 1
                and chunk.get("chunk_order", 100) < 32):
            subject = title[1]
            # A brand registered beside the original heading is a separate
            # label, never part of the generic name.
            prefix, sep, suffix = re.sub(r"[*®™]", "®", subject).partition("®")
            if sep and prefix and suffix:
                subject = suffix
            logo = _TITLE_LOGO.fullmatch(subject)
            if logo:
                for witness in chunks:
                    if witness["page_no"] != chunk["page_no"] or "通用名" not in witness["text"]:
                        continue
                    original = witness["text"]
                    if any(field == "generic_name" and value == logo[1]
                           and anchors([(0, len(original), witness, 0)], left, right, row)
                           for field, value, left, right in original_fields(original)):
                        subject = logo[1]
                        break
            if subject and not subject.startswith(("本", "见", "详见", "详阅", "/", "／")):
                fields.append(("generic_name", subject, title.end(1) - len(subject), title.end(1), "label_title"))
        registry = _REGISTRY_NAME.fullmatch(text)
        if (registry and ref.get("unit_kind") == "table_row" and ref.get("row_id")
                and registries[key].keys() == {"备案号", "药品批准文号"}):
            fields.append(("generic_name", registry[1], *registry.span(1), "registry"))
        for field, value, left, right, kind in fields:
            locators = anchors([(0, len(text), chunk, 0)], left, right, row)
            if locators:
                receipt = ref.get("source_boundary_receipt") or {}
                support = [a for group in registries[key].values() for a in group] if kind == "registry" else []
                yield field, {**fact(value, "original", anchor=locators + support, original=text[left:right]),
                    "basis": kind, "unverified_ocr": receipt.get("status") == "ocr_accepted"
                    and receipt.get("source_file_sha256") == row.get("file_sha256")
                    and "source_pdf_bbox_text_unavailable" in receipt.get("quality_issues", [])}


def fact(value, source, *, anchor=None, original=None):
    result = {"value": value, "source": source}
    if anchor:
        result["anchors"] = anchor
    if original:
        result["original"] = original
    return result


def _identity_rows(conn, ids):
    return fetch_all(conn, f"""SELECT d.doc_id,d.doc_type,d.doc_title,f.original_name,d.source_file_id,f.file_sha256,
        d.active_parse_run_id,d.active_retrieval_projection_id,d.active_projection_hash,
        d.identity_card_json,d.identity_card_draft_json,
        {confirmed_sql()} AS confirmed
        FROM kb_documents d JOIN files f ON f.file_id=d.source_file_id WHERE d.doc_id=ANY(%s)""", (ids,))


def _anchor_excerpt(anchor, chunk, row):
    if not chunk:
        return None
    original = chunk["text"]
    ref = chunk["source_ref"] or {}
    if isinstance(ref, str):
        try:
            ref = json.loads(ref)
        except ValueError:
            return None
    base = ref.get("char_start") if isinstance(ref, dict) else None
    start, end = anchor.get("char_start"), anchor.get("char_end")
    if type(base) is not int or type(start) is not int or type(end) is not int:
        return None
    left, right = start - base, end - base
    if 0 <= left < right <= len(original) and anchors(
            [(0, len(original), chunk, 0)], left, right, row) == [anchor]:
        return original[left:right]
    return None


class LiveEvidence:
    """Only accepts documents already frozen by the canonical scope builder."""

    def __init__(self, conn, documents):
        self.conn = conn
        self.rows = {}
        self.advisory = defaultdict(lambda: defaultdict(list))
        self.names = defaultdict(lambda: defaultdict(list))
        self.file_aliases = defaultdict(list)
        self.material_types = {}
        self._cards = defaultdict(list)
        by_id = {document["source_document_id"]: document for document in documents}
        if by_id:
            for row in _identity_rows(conn, list(by_id)):
                doc_id = row["doc_id"]
                document = by_id[doc_id]
                if (row["active_parse_run_id"], row["active_retrieval_projection_id"],
                    row["source_file_id"], row["file_sha256"], row["original_name"] or row["doc_title"]) != (
                        document.get("parse_run_id"), document.get("retrieval_projection_id"),
                        document.get("source_file_id"), document.get("source_file_sha256"),
                        document.get("document_title")):
                    continue
                self.rows[doc_id] = row
                self.material_types[doc_id] = row["doc_type"]
                for key, source in (("identity_card_json", "confirmed_card"),
                                    ("identity_card_draft_json", "draft_anchor")):
                    card = row.get(key) or {}
                    if (not card or (source == "confirmed_card" and not row["confirmed"])
                            or not projection_matches(card.get("source_snapshot"), row)
                            or card["source_snapshot"].get("source_file_id", row["source_file_id"]) != row["source_file_id"]):
                        continue
                    self._cards[doc_id].append((card, source))
                    for field in LABEL_FIELDS:
                        value = (card.get("product") or {}).get(field)
                        locators = (card.get("provenance") or {}).get("product." + field)
                        if value and isinstance(locators, list) and locators:
                            self.advisory[doc_id][field].append(fact(value, source))
        # Plain names also find misclassified and older documents. This lookup
        # does not construct aliases by decomposing the file title.
        missing = [doc_id for doc_id in self.rows if not self.advisory[doc_id].get("generic_name")]
        if missing:
            for chunk in _chunks(conn, [self.rows[doc_id] for doc_id in missing],
                                 pattern=r"通用名|商品名|" + _FILE_ALIAS_SQL):
                doc_id = chunk["doc_id"]
                for field, item in self._original(doc_id, chunk):
                    if field in {"generic_name", "brand_name"}:
                        self.names[doc_id][field].append(item)
                text = chunk["text"]
                if alias := bilingual_file_label(text, by_id[doc_id]["document_title"]):
                    value, left, right = alias
                    locator = anchors([(0, len(text), chunk, 0)], left, right, self.rows[doc_id])
                    if locator:
                        self.file_aliases[doc_id].append(fact(value, "original_file_label", anchor=locator, original=text))

    def _original(self, doc_id, chunk):
        row = self.rows[doc_id]
        text = chunk["text"]
        for field, value, left, right in original_fields(text):
            locator = anchors([(0, len(text), chunk, 0)], left, right, row)
            if locator:
                yield field, fact(value, "original", anchor=locator, original=text[left:right])

    def fields(self, doc_ids, required):
        ids = [doc_id for doc_id in doc_ids if doc_id in self.rows]
        result = {doc_id: defaultdict(list) for doc_id in ids}
        if not ids:
            return result
        refs = set()
        for doc_id in ids:
            for card, _ in self._cards[doc_id]:
                for field in required:
                    locators = (card.get("provenance") or {}).get("product." + field)
                    if isinstance(locators, list):
                        refs.update(a["chunk_id"] for a in locators if a.get("chunk_id"))
        windows = {c["chunk_id"]: c for c in _chunks(
            self.conn, [self.rows[doc_id] for doc_id in ids], chunk_ids=sorted(refs))} if refs else {}
        need_original = []
        adjacent_fields = defaultdict(list)
        for doc_id in ids:
            for field in required:
                result[doc_id][field].extend(self.names[doc_id].get(field, []))
                for card, source in self._cards[doc_id]:
                    value = (card.get("product") or {}).get(field)
                    locators = (card.get("provenance") or {}).get("product." + field)
                    if not value or not isinstance(locators, list) or not locators:
                        continue
                    snippets = [_anchor_excerpt(a, windows.get(a.get("chunk_id")), self.rows[doc_id]) for a in locators]
                    if all(snippets):
                        result[doc_id][field].append(fact(value, source, anchor=locators, original="\n".join(snippets)))
                        if (source == "draft_anchor" and field in _SEPARATE and len(locators) == 1
                                and "label_order_unreliable" not in (card.get("issues") or ())):
                            value_chunk = windows[locators[0]["chunk_id"]]
                            order = value_chunk.get("chunk_order")
                            if type(order) is int and clean_product(field, snippets[0]) == value:
                                key = (doc_id, value_chunk["page_no"], order - 1)
                                adjacent_fields[key].append((field, value, snippets[0], locators))
                if not any(f["source"] in {"confirmed_card", "original"} for f in result[doc_id][field]):
                    need_original.append(doc_id)
            if "generic_name" in required and self.rows[doc_id]["doc_type"] == "drug_label":
                need_original.append(doc_id)
        if need_original:
            grouped = defaultdict(list)
            for chunk in _chunks(self.conn, [self.rows[d] for d in sorted(set(need_original))],
                                 pattern=_ORIGINAL_PATTERN):
                grouped[chunk["doc_id"]].append(chunk)
            for doc_id, chunks in grouped.items():
                typed = self.rows[doc_id]["doc_type"] == "drug_label"
                if typed and "generic_name" in required:
                    result[doc_id]["generic_name"] = [f for f in result[doc_id]["generic_name"]
                                                       if f["source"] != "original"]
                readings = original_identity_windows(self.rows[doc_id], chunks) if typed else (
                    reading for chunk in chunks for reading in self._original(doc_id, chunk))
                for field, item in readings:
                    if field in required:
                        values = result[doc_id][field]
                        if item not in values:
                            values.append(item)
            for chunk in (chunk for chunks in grouped.values() for chunk in chunks):
                key = (chunk["doc_id"], chunk["page_no"], chunk.get("chunk_order"))
                for field, value, original, locators in adjacent_fields.get(key, ()):
                    heading = chunk["text"]
                    if _SEPARATE[field].fullmatch(heading):
                        heading_anchor = anchors([(0, len(heading), chunk, 0)], 0, len(heading), self.rows[chunk["doc_id"]])
                        if heading_anchor:
                            result[chunk["doc_id"]][field].append(fact(value, "original",
                                anchor=heading_anchor + locators, original=heading + "\n" + original))
        return result
