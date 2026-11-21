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
from app.services.material_blocks.label_sections import CHINESE, split_sections

# Each material type supplies its own field readers. Other types can use full
# titles until a field reader has been declared for that type.
LABEL_FIELDS = (*PRODUCT_FIELDS, "route", "edition")
ROUTE_TEXT = r"静脉(?:滴注|注射|输注|给药)|皮下(?:注射|给药)|肌内注射|肌肉注射|口服|雾化吸入"
_INLINE = {
    "generic_name": r"通用名称?",
    "brand_name": r"商品名称?",
    "manufacturer": r"(?:受托)?生产企业(?:名称)?",
    "marketing_authorization_holder": r"上市许可持有人(?:名称)?",
    "specifications": r"规\s*格",
}
_SEPARATE = {field: re.compile(rf"^\s*[【\[]\s*{_INLINE[field]}\s*[】\]]\s*$")
             for field in ("specifications",)}
_EDITION = re.compile(
    r"(?:简化版说明书|说明书[（(]简化版[）)]|本说明书(?:为|系)简化版"
    r"|本说明书(?:仅|只)(?:包含|包括|保留)[^。\n]{2,100}(?:详见|请查阅)[^。\n]{0,30}(?:电子版)?说明书全文)"
)
_ROLE_FIELDS = ("manufacturer", "marketing_authorization_holder")
STRICT_FIELDS = frozenset((*_ROLE_FIELDS, "route"))
_TAGS = {**{field: _INLINE[field] for field in _ROLE_FIELDS}, "route": r"给药途径"}
_OTHER_TAGS = (r"(?:企业|持有人)?名称|(?:注册|生产|企业|持有人|联系|办公|住所)?地址|住所|邮政编码|"
               r"(?:咨询|质量投诉)?电话(?:号码)?|传真(?:电话|号码)?|网址|(?:电子|不良反应报告)?邮箱|"
               r"(?:药品)?批准文号|通用名称?|商品名称?|规\s*格|有效期|执行标准")
_BRACKET_TAGS = "|".join((*_TAGS.values(), _OTHER_TAGS, *CHINESE))
_FIELD_BOUNDARY = re.compile(rf"[【\[]\s*(?P<heading>{_BRACKET_TAGS})\s*[】\]]\s*[:：]?"
                             rf"|(?P<label>(?:^[ \t]*(?:{'|'.join(_TAGS.values())})|{_OTHER_TAGS}))[ \t]*[:：]", re.M)
_SUB_NAME = re.compile(r"(?:企业|持有人)?名称")
_CN_SUFFIX = r"(?:有限责任公司|股份有限公司|有限公司|集团公司|公司|药厂|制药厂|厂)"
_CN_QUALIFIER = r"[（(](?:中国|集团|[\u3400-\u9fff]{1,8}(?:省|市|区|县))[）)]"
_CN_NAME = rf"(?:(?!{_CN_SUFFIX})[\u3400-\u9fffA-Za-z0-9·]|{_CN_QUALIFIER}){{1,75}}{_CN_SUFFIX}"
_LATIN_SUFFIX = r"(?:GmbH(?:\s*&\s*Co\.\s*KG)?|S\.p\.A\.|S\.A\.|A/S|B\.V\.|Ltd\.?|Limited|Inc\.?|LLC|Co\.,?\s*Ltd\.?)"
_LATIN_NAME = rf"[A-Z](?:(?!\s{_LATIN_SUFFIX}(?:\s|$))[A-Za-z0-9 ,.'’&()\-]){{1,120}}\s{_LATIN_SUFFIX}"
_COMPANY_VALUE = re.compile(rf"(?:{_CN_NAME}|{_LATIN_NAME})")
_ROUTE_PROHIBITED = re.compile(
    rf"(?:^|(?<=[。；;\n]))[ \t]*(?:[【\[]?给药途径[】\]]?\s*[:：]?\s*)?"
    rf"(?:(?:本品\s*)?(?:禁止|不得|不可|不用于|禁用|勿)\s*({ROUTE_TEXT})(?:本品)?"
    rf"|({ROUTE_TEXT})\s*[:：]\s*(?:禁止|禁用|不允许))\s*(?:[。；;]|(?=\n|$))"
)
# Includes the existing labelled fields even when a whole section is one chunk.
_ORIGINAL_PATTERN = (
    r"通用名|商品名|生产企业|持有人|规[[:space:]]*格|修订日期|修改日期|"
    r"批准文号|国药准字|给药途径|简化版|说明书|备案号|^[[:space:]]*(\([0-9]+\)[[:space:]]*)?"
    r"[0-9.]+[[:space:]]*(mg|ml|g|μg|IU)|" + ROUTE_TEXT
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


def _complete_value(field, raw):
    if field in _ROLE_FIELDS:
        value = raw.strip().removesuffix("。").rstrip()
        return value if _COMPANY_VALUE.fullmatch(value) else None
    if field == "route":
        value = raw.strip().removesuffix("。").rstrip()
        return value if re.fullmatch(ROUTE_TEXT, value) else None
    return clean_product(field, raw)


def _strict_fields(text):
    """Parse a complete structural span; line endings and punctuation are not boundaries."""
    markers = list(_FIELD_BOUNDARY.finditer(text))
    for index, marker in enumerate(markers):
        label = (marker["heading"] or marker["label"]).strip()
        field = next((field for field, grammar in _TAGS.items() if re.fullmatch(grammar, label)), None)
        if not field:
            continue
        start = marker.end()
        next_index = index + 1
        if next_index < len(markers) and field in _ROLE_FIELDS:
            child = markers[next_index]
            if child["label"] and _SUB_NAME.fullmatch(child["label"]) and not text[start:child.start()].strip():
                start = child.end()
                next_index += 1
        stop = markers[next_index].start() if next_index < len(markers) else len(text)
        raw = text[start:stop]
        if value := _complete_value(field, raw):
            left = start + len(raw) - len(raw.lstrip())
            yield field, value, left, left + len(value), marker.start()


def original_fields(text, *, material_type="drug_label", strict=True):
    """Read independently labelled values in one window, with exact offsets."""
    if material_type != "drug_label":
        return
    sections = split_sections(text)
    for field, label in _INLINE.items():
        if field in STRICT_FIELDS:
            continue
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
                value = _complete_value(field, raw)
                if value:
                    yield field, value, start, end
    for raw, start, end in _product_matches(text, sections, "revision_date"):
        yield "revision_date", raw, start, end
    approval = re.fullmatch(r"\s*(?:[【\[]?批准文号[】\]]?\s*[:：]?\s*)?(国药准字\s*[A-Za-z]{1,2}\s*\d{8})[。\s]*", text)
    if approval and (value := clean_product("approval_number", approval[1])):
        yield "approval_number", value, *approval.span(1)
    if strict:
        yield from ((field, value, lo, hi) for field, value, lo, hi, _ in _strict_fields(text))
    for m in _ROUTE_PROHIBITED.finditer(text):
        yield "route_prohibited", m[1] or m[2], *m.span()
    for m in _EDITION.finditer(text):
        yield "edition", "简化版", *m.span()


def _ref(chunk):
    ref = chunk.get("source_ref")
    if isinstance(ref, str):
        ref = json.loads(ref)
    return ref or {}


def complete_identity_windows(row, chunks):
    """Use the same complete value spans for independent and confirmed-card evidence."""
    spans, texts, size = [], [], 0

    def read_span():
        text = "\n".join(texts)
        for field, value, lo, hi, tag in _strict_fields(text):
            if locators := anchors(spans, tag, hi, row):
                yield field, fact(value, "original", anchor=locators, original=text[lo:hi])

    previous = None
    for chunk in chunks:
        ref = _ref(chunk)
        order = chunk.get("chunk_order")
        if previous is not None and order != previous + 1:
            # A hole is not proof that the preceding field ended.
            spans, texts, size = [], [], 0
        previous = order if type(order) is int else None
        text = chunk["text"]
        if ref.get("unit_kind") in {"table_row", "table_caption", "figure"}:
            yield from read_span()
            spans, texts, size = [], [], 0
            if ref.get("unit_kind") == "table_row" and ref.get("table_id") and ref.get("row_id"):
                match = re.fullmatch(r"表格行[:：]\s*([^;；]+)[;；]\s*([^;；]+)", text)
                if match:
                    field = next((key for key, label in _TAGS.items() if re.fullmatch(label, match[1].strip())), None)
                    if field and (value := _complete_value(field, match[2])):
                        if locators := anchors([(0, len(text), chunk, 0)], 0, len(text), row):
                            yield field, fact(value, "original", anchor=locators, original=text)
            continue
        spans.append((size, size + len(text), chunk, 0))
        texts.append(text)
        size += len(text) + 1
    yield from read_span()


def original_identity_windows(row, chunks):
    """Read names from exact metadata windows, including typed registry rows."""
    registries = defaultdict(dict)
    by_order = {(c["page_no"], c.get("chunk_order")): c for c in chunks if type(c.get("chunk_order")) is int}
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
        fields = [(f, v, a, b, "field") for f, v, a, b in original_fields(text, strict=False)]
        order = chunk.get("chunk_order")
        previous = by_order.get((chunk["page_no"], order - 1)) if type(order) is int else None
        if previous and _SEPARATE["specifications"].fullmatch(previous["text"]):
            value = clean_product("specifications", text)
            if value and all(re.match(r"^[0-9.]", item) for item in value):
                heading = previous["text"]
                proof = anchors([(0, len(heading), previous, 0)], 0, len(heading), row)
                payload = anchors([(0, len(text), chunk, 0)], 0, len(text), row)
                if proof and payload:
                    yield "specifications", fact(value, "original", anchor=proof + payload,
                                                 original=heading + "\n" + text)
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


def verified_table_columns(row, chunks, columns):
    for chunk in chunks:
        ref = _ref(chunk)
        if ref.get("unit_kind") != "table_row" or not ref.get("row_id") or not ref.get("table_id"):
            continue
        text = chunk["text"]
        comparable = re.sub(r"[\s$_{}]", "", text).casefold()
        if all(re.search(r"(?<![a-z0-9])" + re.escape(key) + r"(?![a-z0-9])", comparable) for key in columns):
            if anchors([(0, len(text), chunk, 0)], 0, len(text), row):
                return True
    return False


def numbered_table_caption(text, section, number):
    return any(section in line and re.match(rf"\s*(?:表题[:：]\s*)?表\s*{number}(?![0-9])", line)
               for line in text.splitlines())


def fact(value, source, *, anchor=None, original=None):
    result = {"value": value, "source": source}
    if anchor:
        result["anchors"] = anchor
    if original:
        result["original"] = original
    return result


def _identity_rows(conn, ids):
    fields = ", ".join("'" + field + "'" for field in LABEL_FIELDS)
    provenance = ", ".join("'product." + field + "'" for field in LABEL_FIELDS)

    def product_view(column):
        def object_value(key):
            part = f"{column}->'{key}'"
            return f"CASE WHEN jsonb_typeof({part})='object' THEN {part} ELSE '{{}}'::jsonb END"
        return f"""CASE WHEN {column} IS NOT NULL THEN jsonb_build_object(
            'source_snapshot', {column}->'source_snapshot', 'issues', {column}->'issues',
            'product', (SELECT jsonb_object_agg(key, value) FROM jsonb_each({object_value('product')})
                        WHERE key IN ({fields})),
            'provenance', (SELECT jsonb_object_agg(key, value) FROM jsonb_each({object_value('provenance')})
                           WHERE key IN ({provenance}))) END"""

    return fetch_all(conn, f"""SELECT d.doc_id,d.doc_type,d.doc_title,f.original_name,d.source_file_id,f.file_sha256,
        d.active_parse_run_id,d.active_retrieval_projection_id,d.active_projection_hash,
        {product_view('d.identity_card_json')} AS identity_card_json,
        {product_view('d.identity_card_draft_json')} AS identity_card_draft_json,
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


def _same_value(field, stored, read):
    from app.services.source_qa_identity_service import _name_key, _route_key, comparable, exact_strength
    if field == "specifications":
        return isinstance(stored, list) and isinstance(read, list) and len(stored) == len(read) and all(
            exact_strength(left, right) for left, right in zip(stored, read))
    if field in {"generic_name", "brand_name"}:
        return _name_key(stored) == _name_key(read)
    if field == "route":
        return bool(_route_key(stored)) and _route_key(stored) == _route_key(read)
    return comparable(stored) == comparable(read)


def _covers_value(anchor, chunk, start, end):
    text = chunk["text"][start:end]
    base = _ref(chunk)["char_start"]
    return (anchor["char_start"] <= base + start + len(text) - len(text.lstrip())
            and anchor["char_end"] >= base + start + len(text.rstrip()))


def _confirmed_field(field, value, locators, windows):
    for anchor in locators:
        chunk = windows[anchor["chunk_id"]]
        if not any(field == key and _same_value(field, value, read) and _covers_value(anchor, chunk, start, end)
                   for key, read, start, end in original_fields(chunk["text"])):
            return False
    return True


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
        self._field_cache = defaultdict(dict)
        self._anchor_windows = {}
        self._strict_windows = {}
        self._original_windows = {}
        self._table_columns = {}
        self._numbered_tables = {}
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
        for field, value, left, right in original_fields(text, strict=False):
            locator = anchors([(0, len(text), chunk, 0)], left, right, row)
            if locator:
                yield field, fact(value, "original", anchor=locator, original=text[left:right])

    def fields(self, doc_ids, required):
        ids = [doc_id for doc_id in doc_ids if doc_id in self.rows]
        needed = {d: required - self._field_cache[d].keys() for d in ids}
        pending = {d: fields for d, fields in needed.items() if fields}
        for d, values in self._read_fields(pending).items():
            self._field_cache[d].update(values)
        return {d: {field: self._field_cache[d].get(field, []) for field in required} for d in ids}

    def matching_table_documents(self, doc_ids, columns):
        ids = [d for d in doc_ids if d in self.rows and (d, columns) not in self._table_columns]
        if ids:
            grouped = defaultdict(list)
            key = columns[0]
            pattern = rf"(?i){key[0]}[[:space:]_{{]*{key[1:]}"
            for chunk in _chunks(self.conn, [self.rows[d] for d in ids], pattern=pattern):
                grouped[chunk["doc_id"]].append(chunk)
            for d in ids:
                self._table_columns[d, columns] = verified_table_columns(self.rows[d], grouped[d], columns)
        return [d for d in doc_ids if self._table_columns.get((d, columns))]

    def matching_numbered_table_documents(self, doc_ids, section, number):
        ids = [d for d in doc_ids if d in self.rows and (d, section, number) not in self._numbered_tables]
        self._numbered_tables.update({(d, section, number): False for d in ids})
        for chunk in _chunks(self.conn, [self.rows[d] for d in ids], pattern=rf"表[[:space:]]*{number}"):
            doc_id, text = chunk["doc_id"], chunk["text"]
            if (_ref(chunk).get("unit_kind") in {"table_caption", "table_row"}
                    and numbered_table_caption(text, section, number)
                    and anchors([(0, len(text), chunk, 0)], 0, len(text), self.rows[doc_id])):
                self._numbered_tables[doc_id, section, number] = True
        return [d for d in doc_ids if self._numbered_tables.get((d, section, number))]

    def _read_fields(self, needed):
        ids = list(needed)
        result = {doc_id: {field: [] for field in needed[doc_id]} for doc_id in ids}
        if not ids:
            return result
        strict_ids = [d for d in ids if STRICT_FIELDS & needed[d] and d not in self._strict_windows]
        complete = defaultdict(list)
        for chunk in _chunks(self.conn, [self.rows[d] for d in strict_ids]) if strict_ids else ():
            complete[chunk["doc_id"]].append(chunk)
        for d in strict_ids:
            self._strict_windows[d] = list(complete_identity_windows(self.rows[d], complete[d]))
        refs = set()
        for doc_id in ids:
            for card, _ in self._cards[doc_id]:
                for field in needed[doc_id]:
                    locators = (card.get("provenance") or {}).get("product." + field)
                    if isinstance(locators, list):
                        refs.update(a["chunk_id"] for a in locators if a.get("chunk_id"))
        new_refs = refs - self._anchor_windows.keys()
        if new_refs:
            self._anchor_windows.update(dict.fromkeys(new_refs))
            self._anchor_windows.update({c["chunk_id"]: c for c in _chunks(
                self.conn, [self.rows[doc_id] for doc_id in ids], chunk_ids=sorted(new_refs))})
        windows = self._anchor_windows
        need_original = []
        adjacent_fields = defaultdict(list)
        for doc_id in ids:
            for field in needed[doc_id]:
                result[doc_id][field].extend(self.names[doc_id].get(field, []))
                for card, source in self._cards[doc_id]:
                    value = (card.get("product") or {}).get(field)
                    locators = (card.get("provenance") or {}).get("product." + field)
                    if not value or not isinstance(locators, list) or not locators:
                        continue
                    snippets = [_anchor_excerpt(a, windows.get(a.get("chunk_id")), self.rows[doc_id]) for a in locators]
                    if all(snippets):
                        proven = field not in STRICT_FIELDS and (
                            source != "confirmed_card" or _confirmed_field(field, value, locators, windows))
                        result[doc_id][field].append(fact(value, source if proven else "unverified_card",
                                                          anchor=locators, original="\n".join(snippets)))
                        if (field in _SEPARATE and len(locators) == 1
                                and "label_order_unreliable" not in (card.get("issues") or ())):
                            value_chunk = windows[locators[0]["chunk_id"]]
                            order = value_chunk.get("chunk_order")
                            complete = value_chunk["text"]
                            cleaned = _complete_value(field, complete)
                            if (type(order) is int and cleaned and _same_value(field, value, cleaned)
                                    and _covers_value(locators[0], value_chunk, 0, len(complete))):
                                key = (doc_id, value_chunk["page_no"], order - 1)
                                adjacent_fields[key].append((field, value, complete, locators))
                if not any(f["source"] in {"confirmed_card", "original"} for f in result[doc_id][field]):
                    need_original.append(doc_id)
            if "generic_name" in needed[doc_id] and self.rows[doc_id]["doc_type"] == "drug_label":
                need_original.append(doc_id)
        if need_original:
            original_ids = sorted(set(need_original))
            missing = [d for d in original_ids if d not in self._original_windows]
            if missing:
                self._original_windows.update({d: [] for d in missing})
                for chunk in _chunks(self.conn, [self.rows[d] for d in missing], pattern=_ORIGINAL_PATTERN):
                    self._original_windows[chunk["doc_id"]].append(chunk)
            for doc_id in original_ids:
                chunks = self._original_windows[doc_id]
                typed = self.rows[doc_id]["doc_type"] == "drug_label"
                if typed and "generic_name" in needed[doc_id]:
                    result[doc_id]["generic_name"] = [f for f in result[doc_id]["generic_name"]
                                                       if f["source"] != "original"]
                readings = original_identity_windows(self.rows[doc_id], chunks) if typed else (
                    reading for chunk in chunks for reading in self._original(doc_id, chunk))
                for field, item in readings:
                    if field in needed[doc_id]:
                        values = result[doc_id][field]
                        if item not in values:
                            values.append(item)
            for chunk in (chunk for d in original_ids for chunk in self._original_windows[d]):
                key = (chunk["doc_id"], chunk["page_no"], chunk.get("chunk_order"))
                for field, value, original, locators in adjacent_fields.get(key, ()):
                    heading = chunk["text"]
                    if _SEPARATE[field].fullmatch(heading):
                        heading_anchor = anchors([(0, len(heading), chunk, 0)], 0, len(heading), self.rows[chunk["doc_id"]])
                        if heading_anchor:
                            result[chunk["doc_id"]][field].append(fact(value, "original",
                                anchor=heading_anchor + locators, original=heading + "\n" + original))
        for doc_id in ids:
            for field, item in self._strict_windows.get(doc_id, ()):
                if field in needed[doc_id]:
                    result[doc_id][field].append(item)
        return result
