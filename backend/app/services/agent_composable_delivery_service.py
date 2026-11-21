"""Host-owned delivery and document references, never a clinical answer classifier.

Only explicit literal-only requests opt out of Explain/Review. Title matching
resolves navigation identities; it never normalizes or manufactures evidence.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any


SOURCE_COVERAGE_POLICY = """Host source coverage is availability metadata, never medical evidence.
Distinguish (1) an explicit negative recommendation/fact in cited source text,
(2) support not obtained in the delivered reading workset, and (3) a claim that
the entire document/KB contains no such fact. Case (1) can be supported normally.
Case (2) must stay bounded to this run and cannot establish case (3). A complete
workset means every delivered unit is shown, NOT every source unit was readable
or read. Excluded or unread ranges can contain the answer. When whole-source
coverage is not proven, reject source-wide absence claims even in a partial
answer. Preserve supported facts and express the remaining gap as this run's
insufficient support. Refusing to transfer one indication/population's regimen
does not prove absence for a different indication/population throughout the KB.
For bounded_read_result, only the exact Host-issued bounded_read_result_text
is eligible. Keep it in a separate segment beside supported source facts.
Free prose, including mixed fact/absence paragraphs, cannot use that basis.
"""

# Keep the existing small-scope wire (including its hashes). Large KB scopes
# expose details only for read documents; unread availability is counted below.
_SMALL_SOURCE_SCOPE_LIMIT = 8


def model_source_availability(state: dict[str, Any]) -> list[dict[str, Any]]:
    availability = state.get("source_availability") or []
    if len(availability) <= _SMALL_SOURCE_SCOPE_LIMIT:
        return list(availability)
    read_documents = {unit.get("doc_id") for unit in state.get("read_units") or []}
    return [item for item in availability if item["doc_id"] in read_documents]


def bounded_read_result_text(coverage: dict[str, Any]) -> str:
    """A scope statement, never a claim that an unread source lacks a fact."""
    sources = coverage.get("sources") or []
    count = sum(int(item.get("read_unit_count") or 0) for item in sources)
    read_documents = sum(int(item.get("read_unit_count") or 0) > 0 for item in sources)
    known_sources = bool(sources or (coverage.get("unread_sources_summary") or {}).get("source_count"))
    scope = f"本次查证已读取 {read_documents} 份资料中的 {count} 个完整资料单元。" if known_sources else "本次结论仅限已交付的完整资料单元。"
    return scope + "尚未回答的部分仍未核实，不能据此断言全文没有相关内容。"


def source_coverage(state: dict[str, Any], *, delivery_requirement: dict[str, Any] | None = None) -> dict[str, Any]:
    """Derive review/generator coverage from this run's Host-issued receipts."""
    availability = state.get("source_availability") or []
    visible = model_source_availability(state)
    visible_ids = {item["doc_id"] for item in visible}
    read_by_document: dict[str, set[str]] = {}
    for unit in state.get("read_units") or []:
        read_by_document.setdefault(unit.get("doc_id"), set()).add(
            str(unit.get("chunk_id") or unit.get("source_unit_id") or unit.get("candidate_id")))
    sources = []
    for item in visible:
        read_count = len(read_by_document.get(item["doc_id"], ()))
        sources.append({**item, "read_unit_count": read_count,
                        "unread_projected_unit_count": max(0, item["projected_unit_count"] - read_count)})
    coverage = {"schema_version": "host-source-coverage/v1", "sources": sources,
            "availability_known": bool(availability), "whole_source_coverage_proven": False,
            "policy": SOURCE_COVERAGE_POLICY}
    unread = [item for item in availability if item["doc_id"] not in visible_ids]
    if unread:
        coverage["unread_sources_summary"] = {
            "source_count": len(unread), "read_unit_count": 0,
            **{key: sum(int(item.get(key) or 0) for item in unread) for key in (
                "projected_unit_count", "excluded_unit_count", "unresolved_projected_unit_count")},
            "evidence_role": "availability_only",
        }
    coverage["bounded_read_result_text"] = bounded_read_result_text(coverage)
    if (delivery_requirement or {}).get("bounded_status_policy") == "host-bounded-status/v1":
        coverage["bounded_status_policy"] = "host-bounded-status/v1"
        coverage["policy"] += "\nUnder host-bounded-status/v1, copy the exact bounded_read_result_text in its own segment with evidence_refs=[] when a requested part cannot be verified. This is Host reading status, not source evidence. Do not add an input-absence claim or professional claim to this text. Source facts still require their own nonempty source refs."
    if (delivery_requirement or {}).get("bounded_status_policy") == "host-owned-notice/v2":
        coverage["bounded_status_policy"] = "host-owned-notice/v2"
        coverage["request_scope"] = dict(delivery_requirement or {})
        coverage["policy"] = SOURCE_COVERAGE_POLICY.split("For bounded_read_result,")[0] + "\nHost freezes and appends its own scope notice. Output cited substantive answer segments; do not copy Host scope text. Independent uncited draft remarks are untrusted, retained for review of omissions/conflicts, and never directly published. They cannot supply input facts or repair cited claims. The complete original question remains the answering obligation."
    return coverage


def request_scope(request: str, query: str) -> tuple[int, int]:
    """Bind a sub-question only to an exact, complete user-written clause.

    A reformulation has no authority to mint a new task. No clinical labels,
    inferred intentions or model-created task keys participate in this binding.
    """
    query = query.strip()
    matches = [m for m in re.finditer(re.escape(query), request)] if query else []
    if len(matches) == 1:
        start, end = matches[0].span()
        left = request[:start].rstrip(" \t")
        right = request[end:].lstrip(" \t")
        # Sentence/list boundaries come from the immutable user request. Do
        # not accept an arbitrary word as an independent requested task.
        if (not left or left[-1] in "\n；;。！？?!") and (
                not right or right[0] in "\n；;。！？?!" or query[-1] in "。！？?!"):
            return start, end
    return 0, len(request)


def independent_request_scope(request: str, query: str, prior_scopes: list[list[int]]) -> tuple[int, int] | None:
    scope = request_scope(request, query)
    if scope[0] == scope[1]:
        return None
    if any(scope[0] < end and start < scope[1] for start, end in prior_scopes):
        return None
    return scope


def remaining_request_parts(request: str, prior_scopes: list[list[int]]) -> list[str]:
    """Expose unused literal request clauses, not inferred tasks or answers."""
    clauses = re.findall(r"[^\n；;。！？?!]+[；;。！？?!]?", request)
    return [part for clause in clauses if (part := clause.strip()) and len(part) <= 1200
            and independent_request_scope(request, part, prior_scopes) is not None]


_GREEK = {"alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "mu": "μ", "omega": "ω"}


def _plain_markup(value: str) -> str:
    """OCR formula markup to plain characters: 维生素\\mathrm{B}_{1} -> 维生素B1, \\alpha -> α."""
    value = re.sub(r"\\(?:mathrm|text|mathbf|rm)\s*\{([^{}]*)\}", r"\1", value)
    value = re.sub(r"[_^]\{([^{}]*)\}", r"\1", value)
    return re.sub(r"\\(alpha|beta|gamma|delta|mu|omega)\b", lambda m: _GREEK[m.group(1)], value)


def _title(value: str) -> str:
    text = unicodedata.normalize("NFKC", _plain_markup(value)).casefold()
    text = re.sub(r"[‐‑‒–—−]", "-", text)
    text = re.sub(r"\s+|[《》]", "", text)
    return re.sub(r"\.(pdf|docx?|md|txt|rtf|csv|tsv|xlsx?|html?)$", "", text)


def _title_subject(value: str) -> str:
    # Category prefixes are navigation decoration, not evidence identity.
    return re.split(r"[-—–_:：]", value, maxsplit=1)[-1]


# A drug label is uploaded as "<product>-<maker>-<strength>"; the product segment
# ends in a dosage form. Users name it as "<product>（<maker or brand>）".
_FORMS = (r"(?:片|胶囊|颗粒|散|丸|口服液|溶液|滴剂|注射液|乳剂|混悬液|糖浆|乳膏|软膏|凝胶|贴剂|栓|喷雾剂|气雾剂|"
          r"粉雾剂|滴眼液|滴耳液|滴鼻液|合剂|酊|搽剂|洗剂)")
_DOSAGE_FORM = re.compile(_FORMS + r"(?:\([^()]*\))?$|^注射用")


def _segment(title: str) -> str:
    """First segment of a normalized upload title, without a maker glued onto it."""
    segment = re.split(r"[-—–_]", title, maxsplit=1)[0]
    return re.split(r"(?<=[片囊粒散丸液剂膏胶栓酊)])(?=[^()]*(?:公司|制药|药业|集团|药厂))", segment, maxsplit=1)[0]


def _product(title: str, labels: frozenset[str] = frozenset()) -> str:
    """Product segment of a normalized label title, or "" when the title is not a label.

    A title in ``labels`` belongs to a document whose text has a 通用名称 line, so
    it is a label even when its product ends in a form the list above lacks
    ("复方鲜竹沥液", "康复新液", "头孢克洛干混悬剂").
    """
    head = _segment(title)
    return head if len(head) >= 3 and (_DOSAGE_FORM.search(head) or title in labels) else ""


def _without_form(product: str, *, min_length: int = 3) -> str:
    """An exact product stem, never a fuzzy name or a synonym."""
    stem = re.sub(_FORMS + r"(?:\([^()]*\))?$", "", product)
    return stem if len(stem) >= min_length and stem != product else ""


_MAKER_WORD = re.compile(r"制药|药业|药厂|集团|公司|医药|生物|股份|pharma|gmbh|ltd|inc", re.I)
_MAKER_SUFFIX = re.compile(r"(?:有限|责任|" + _MAKER_WORD.pattern + r")+", re.I)


def _unknown_qualifier(name: str, by_title: dict[str, list[str]]) -> bool:
    """A non-maker qualifier no upload title carries (brand, edition note, abbreviation)."""
    return any(not _MAKER_WORD.search(q) and not re.search(r"\d", q) and not any(q in title for title in by_title) for q in _qualifiers(name)[1])
# Parenthesized words that describe the question, not which label is meant.
_NON_IDENTITY_QUALIFIERS = {"成人", "儿童", "小儿", "老年", "老年人", "孕妇", "哺乳期", "口服", "注射", "外用", "静脉"}


def _qualifiers(value: str) -> tuple[str, list[str]]:
    """'<product>(<a>,<b>)' -> product and its maker/brand qualifiers; the last
    balanced group only, so "(齐鲁制药(海南))" stays one qualifier."""
    if not value.endswith(")"):
        return value, []
    depth = 0
    for index in range(len(value) - 1, -1, -1):
        depth += {")": 1, "(": -1}.get(value[index], 0)
        if depth == 0:
            break
    if depth or index == 0:
        return value, []
    # A maker and strength are independent identity fields even without a
    # comma: "厂家有限公司0.5g" and "厂家有限公司-0.5g" name the same fields.
    qualifier_text = re.sub(r"(?<=[^\d./:])(?=\d+(?:\.\d+)?(?:mg|mcg|ug|μg|g|ml|l|iu|%)(?:$|[^a-z]))",
        ",", value[index + 1:-1], flags=re.I)
    qualifier_text = re.sub(r"规格$", "", qualifier_text)
    quals = [q.strip("-—–_ ：:") for q in re.split(r"[,，、;；]|/(?!(?:\d+(?:\.\d+)?)?(?:ml|l)(?:$|[^a-z]))", qualifier_text) if len(q.strip("-—–_ ：:")) >= 2]
    return value[:index], [q for q in quals if q not in _NON_IDENTITY_QUALIFIERS]


def _qualifier_matches(qualifier: str, title: str) -> bool:
    if re.match(r"\d", qualifier):
        # 10mg must not select 110mg (or 10mg/ml).
        return bool(re.search(r"(?<![\d.])" + re.escape(qualifier) + r"(?![\w./])", title))
    return qualifier in title


def _product_documents(name: str, by_title: dict[str, list[str]], *, brand_prefix: bool,
                       labels: frozenset[str] = frozenset()) -> tuple[list[str], list[str]]:
    """Label documents a product name with optional maker/brand qualifiers names.

    Returns (resolved ids, near-miss candidate ids). Every qualifier must appear
    in the same upload title (or its label-text alias): a named maker never
    resolves to another maker's label, and a brand never overrides a maker.
    """
    def ids(titles):
        return list(dict.fromkeys(doc_id for title in titles for doc_id in by_title[title]))

    products = {title: _product(title, labels) for title in by_title}
    # A product whose own name ends in parentheses ("注射用紫杉醇(白蛋白结合型)").
    whole = [title for title, product in products.items() if product == name]
    if whole:
        return ids(whole), []
    base, quals = _qualifiers(name)
    if len(base) < 3:
        return [], []
    candidates = [title for title, product in products.items() if product == base]
    if not candidates:
        candidates = [title for title, product in products.items() if _without_form(product) == base]
    if not candidates and not _DOSAGE_FORM.search(base):
        return [], []
    if brand_prefix and quals:
        for title, product in products.items():
            segment = _segment(title)
            # "长松聚乙二醇4000散" when its prefix (长松) is itself named, even
            # beside other makers' plain "聚乙二醇4000散"; "氯化钠注射液" never
            # becomes "浓氯化钠注射液". A form-less upload title ("佐匹克隆-…")
            # only when no exact product exists.
            if ((product and product != base and product.endswith(base) and product[:-len(base)] in quals)
                    or (not product and len(segment) >= 2 and base.startswith(segment)
                        and _DOSAGE_FORM.fullmatch(base[len(segment):]))):
                candidates.append(title)
    # Every qualifier must appear in the same title (or its label-text alias).
    # A word found in no title at all may be a brand, an edition note or a maker
    # abbreviation ("引朵", "简化版", "联邦"); it can neither confirm nor refute a
    # label, so the name is not resolved: the caller narrows an unquoted mention
    # to that product's labels and asks for a quoted title.
    confirmed = [title for title in candidates if all(_qualifier_matches(q, title) for q in quals)]
    if quals and not confirmed:
        return [], ids(candidates)
    return ids(confirmed if quals else candidates), []


def label_title_aliases(conn: Any, documents: list[dict[str, Any]]) -> tuple[dict[str, list[str]], set[str]]:
    """Upload titles rewritten with the label's own 通用名称 and 商品名称, and the
    ids of documents that have a 通用名称 line (labels, whatever their dosage form).

    "引哚布芬片-杭州中美华东制药有限公司-0.2g.pdf" whose text says 通用名称：吲哚布芬片,
    商品名称：引朵 also answers to "吲哚布芬片-引朵-杭州中美华东制药有限公司-0.2g", so a
    misspelled file name or a brand qualifier still resolves. Navigation only.
    """
    ids = [str(doc["source_document_id"]) for doc in documents]
    if not ids:
        return {}, set()
    from app.core.database import fetch_all
    rows = fetch_all(conn, """SELECT doc_id, chunk_text FROM retrieval_chunks
        WHERE doc_id = ANY(%s) AND lifecycle_status = 'active'
          AND (chunk_text LIKE '通用名%%' OR chunk_text LIKE '商品名%%')
        ORDER BY doc_id, page_no, chunk_id""", (ids,))
    names: dict[str, dict[str, str]] = {}
    for row in rows:
        found = names.setdefault(str(row["doc_id"]), {})
        for field, label in (("generic", "通用名称?"), ("brand", "商品名称?")):
            match = re.search(label + r"\s*[:：]\s*([^\n,，;；:：(（]+?)(?:英文名|汉语拼音|商品名|通用名|$|\n|[(（])",
                              str(row.get("chunk_text") or ""))
            if match and field not in found:
                found[field] = _title(match.group(1))
    titles = {str(doc["source_document_id"]): _title(str(doc.get("document_title") or "")) for doc in documents}
    aliases: dict[str, list[str]] = {}
    for doc_id, found in names.items():
        title = titles.get(doc_id, "")
        segment = _segment(title)
        if not segment:
            continue
        generic = found.get("generic", "")
        product = generic if generic and _DOSAGE_FORM.search(generic) else segment
        brand = found.get("brand", "")
        variants = []
        if product != segment:
            variants.append(product + title[len(segment):])
        if 2 <= len(brand) <= 12 and brand not in title:
            variants.append(product + "-" + brand + title[len(segment):])
        for variant in variants:
            aliases.setdefault(variant, []).append(doc_id)
    return aliases, {doc_id for doc_id, found in names.items() if found.get("generic")}


# Chemical morphemes describe name structure, never request verbs or a list of
# salt names. Concrete prefixes (e.g. 盐酸/马来酸) come only from scoped titles.
_CHEMICAL_END = r"(?:酸酯|酸|酯|盐|糖)"


def _product_prefixes(products: set[str]) -> tuple[str, ...]:
    """Learn left components from the current authorized product vocabulary.

    Compare full names and form-less stems so different dosage forms also teach
    a component. Suffix-set lookups avoid a quadratic all-title comparison.
    """
    names = products | {stem for p in products if (stem := _without_form(p, min_length=1))}
    prefixes = {name[:i] for name in names for i in range(1, len(name)) if name[i:] in names}
    for product in products:
        # An acid/salt/ester/sugar at a title's start is a possible component of
        # another product, even when its unsalted base has no title of its own.
        match = re.match(r"[\u4e00-\u9fff]{1,5}?" + _CHEMICAL_END + r"(?=[\u4e00-\u9fff])", product)
        if match:
            prefixes.add(match.group(0))
    return tuple(sorted(prefixes))


def _mention_starts_word(text: str, start: int, prefixes: tuple[str, ...]) -> bool:
    """Accept by default; reject only evidence of a longer product name.

    Unknown names remain ambiguous in unsegmented Chinese. A contiguous 2–6
    character chemical component is a bounded fallback (葡萄糖 + 氯化钠…);
    arbitrary prose before a product is not a reason to reject it.
    """
    lead = text[:start]
    if prefixes and lead.endswith(prefixes):
        return False
    if not start or not re.match(r"[\u4e00-\u9fff]", text[start:]):
        return True
    return re.search(r"[\u4e00-\u9fff]{1,5}" + _CHEMICAL_END + r"$", lead[-6:]) is None


def _leading_maker(text: str, start: int, by_title: dict[str, list[str]]) -> str:
    """A maker immediately before the product, with an optional 的/生产的.

    Known abbreviations must occur after a product segment in a title. Unknown
    explicit maker words still constrain the request instead of being ignored.
    """
    lead = re.split(r"[，,。；;！？?!：:\n()]+", text[:start])[-1]
    lead = re.sub(r"(?:生产|出品)?的?$", "", lead)
    candidates = [lead[i:] for i in range(max(0, len(lead) - 1))]
    makers = [part for title in by_title for part in re.split(r"[-—–_]", title[len(_segment(title)):])
              if _MAKER_WORD.search(part)]
    # A bare corporate suffix (制药/公司/…) cannot identify a maker. Prefer
    # the longest title-backed suffix; no request-word boundary is needed.
    known = [q for q in candidates if len(_MAKER_SUFFIX.sub("", q)) >= 2 and any(q in maker for maker in makers)]
    if known:
        return max(known, key=len)
    # With an unknown explicit maker, keep the entire unmatched lead as a
    # conflict. Truncating it to a common suffix could select another maker.
    return lead if any(m.end() == len(lead) for m in _MAKER_WORD.finditer(lead)) else ""


def _mentioned_products(text: str, by_title: dict[str, list[str]],
                        labels: frozenset[str] = frozenset()) -> list[dict[str, Any]]:
    """Label documents whose product an unquoted question names, e.g. "阿莫西林胶囊（石药集团）的贮藏".

    Return identity occurrences and their constrained candidates. The caller
    intersects mentions of one entity before deciding whether a weak mention
    is ambiguous; it never unions a restatement back into a precise identity.
    """
    if re.search(r"指南|共识|指导原则|规范|教材|文献", text):
        return []
    products = {title: _product(title, labels) for title in by_title}
    prefixes = _product_prefixes(set(products.values()) - {""})
    found = []
    for title, product in products.items():
        # Brand-stripped names, or an upload title that dropped the dosage form;
        # both need a confirming qualifier (marked by the last flag).
        names = [(product[skip:], bool(skip)) for skip in range(0, min(4, len(product) - 3) + 1)] if product else \
            [(m.group(0), True) for m in re.finditer(re.escape(_segment(title)) + _FORMS + r"(?=\()", text)] \
            if len(_segment(title)) >= 3 else []
        stem = _without_form(product)
        if stem:
            names.append((stem, False))
        for name, needs_qualifier in names:
            for match in re.finditer(re.escape(name), text):
                # Omission ends at a name boundary, never inside another drug
                # or an explicitly different dosage form (e.g. 片 -> 胶囊).
                if name == stem and not re.match(r"$|[^\w]|的|说明书", text[match.end():]):
                    continue
                if not _mention_starts_word(text, match.start(), prefixes):
                    continue
                maker = _leading_maker(text, match.start(), by_title)
                tail = re.match(r"\((?:[^()]|\([^()]*\))+\)", text[match.end():])
                suffix = text[match.end():]
                # Only a delimited identity field can constrain a suffix. A
                # question's later dose (e.g. 每日10mg) is never a strength.
                fields = re.match(r"[-/](.*?)(?=[\n，,。；;！？?!《》]|$)", suffix)
                extras = []
                if fields:
                    extras = re.split(r"[-/](?!(?:\d+(?:\.\d+)?)?(?:ml|l)(?:$|[^a-z]))", fields.group(1))
                    # Keep concentration denominators with their strength.
                    strength = r"\d+(?:\.\d+)?(?:mg|mcg|ug|μg|g|ml|l|iu|%)(?::\d+(?:\.\d+)?(?:mg|mcg|ug|μg|g|ml|l|iu|%))?(?:/(?:\d+(?:\.\d+)?)?(?:ml|l))?"
                    bounded = []
                    for field in extras:
                        dose = re.match(strength, field)
                        bounded.append(dose.group(0) if dose else field)
                        if dose:
                            break
                    extras = bounded
                reference = name + (tail.group(0) if tail else "")
                if extras:
                    quals = (_qualifiers(reference)[1] if tail else []) + extras
                    reference = name + "(" + ",".join(quals) + ")"
                if maker:
                    quals = [maker] + _qualifiers(reference)[1]
                    reference = name + "(" + ",".join(quals) + ")"
                found.append((match.start(), match.end(), reference, needs_qualifier))
    maximal = [item for item in found
               if not any(a <= item[0] and item[1] <= b and (a, b) != item[:2] for a, b, _, _ in found)]
    references = []
    spans: dict[tuple[int, int, str], bool] = {}
    for start, end, name, branded in maximal:
        # One mention per span; it is brand-stripped only if no reading of it is plain.
        spans[(start, end, name)] = spans.get((start, end, name), True) and branded
    for (start, end, name), branded in spans.items():
        identity_start, identity_end = start, end
        tail = re.match(r"\((?:[^()]|\([^()]*\))*\)", text[end:])
        if tail:
            identity_end += len(tail.group(0))
        elif text[end:end+1] in {'-', '/'}:
            # The last parsed qualifier is a bounded strength/maker field.
            quals = _qualifiers(name)[1]
            if quals:
                last = text.find(quals[-1], end + 1)
                if last >= 0:
                    identity_end = last + len(quals[-1])
        maker = _leading_maker(text, start, by_title)
        if maker:
            identity_start = text.rfind(maker, 0, start)
        qualified = bool(_qualifiers(name)[1])
        if branded and not qualified:
            continue
        resolved, near = _product_documents(name, by_title, brand_prefix=qualified, labels=labels)
        if not resolved and near and _unknown_qualifier(name, by_title):
            # A word no title carries ("简化版", a brand) neither picks nor
            # excludes a label: read the mention as its product name, narrowed
            # by the qualifiers that titles do carry (maker, strength).
            base, quals = _qualifiers(name)
            known = [q for q in quals if _MAKER_WORD.search(q) or re.search(r"\d", q) or any(q in t for t in by_title)]
            plain = set(_product_documents(base, by_title, brand_prefix=False, labels=labels)[0])
            resolved = list(dict.fromkeys(doc_id for title, doc_ids in by_title.items() for doc_id in doc_ids
                                         if doc_id in plain and all(_qualifier_matches(q, title) for q in known)))
        if not resolved and not near:
            continue
        base = _qualifiers(name)[0]
        references.append(dict(start=identity_start, end=identity_end, name=name, base=base,
            ids=resolved, near=near, qualified=qualified,
            weak=not any(_product(t, labels) == base for t in by_title)))
    return references


def _output_mode(question: str) -> str:
    """Current user operations only; source restrictions never request extraction.

    Source titles and quoted data are excluded. A positive interpretation task
    wins over a quote task in a mixed request; negated operations do not opt in.
    This is a narrow routing rule, not a classifier of answer completeness.
    """
    instructions = re.sub(r"《[^》]*》|[“\"][^”\"]*[”\"]|```[\s\S]*?```", "", question)
    operations = r"概括|总结|归纳|解释|分析|比较|说明|综合|回答|摘录|引用|展示|提供|返回|给出|列出"
    instructions = re.sub(
        r"(?:不要|无需|不需要|不用|禁止|不必)(?:再|进行)?(?:" + operations + r")(?:原文|内容|解释)?",
        "", instructions)
    instructions = re.sub(r"\b(?:do not|don't|no)\s+(?:explain|summari[sz]e|quote|extract)\b", "", instructions, flags=re.I)
    interpret = re.search(r"概括|总结|归纳|解释|分析|比较|说明|综合|回答|结论|为什么|如何|多少|哪些|怎样|怎么|是什么|\b(?:explain|summari[sz]e|compare)\b", instructions, re.I)
    quote = re.search(r"逐字(?:引用|摘录)|(?:只要|仅需|只需|只|仅)(?:提供|返回|给出|给我|列出|摘录|引用|展示)(?:完整|相关)?原文|(?:只要|仅需|只需)(?:原文|摘录)|\bonly (?:quote|extract)\b", instructions, re.I)
    return "excerpt" if quote and not interpret else "explanation"


def source_qa_antecedent_requested(text: str) -> bool:
    return bool(re.search(
        r"(?:^\s*(?:请问\s*)?(?:本品|该药(?:品)?)|(?:该|这份|这个|上述|前述|本)"
        r"(?:说明书|资料|文档|共识|指南|文章)|\b(?:this|that) (?:document|guideline|consensus)\b)",
        text, re.I))


def freeze_delivery_requirement(question: str, documents: list[dict[str, Any]],
                                history: list[dict[str, Any]] | None = None, *,
                                selected_document_ids: list[str] | None = None,
                                selected_source_classes: bool = False,
                                title_aliases: dict[str, list[str]] | None = None,
                                label_document_ids: set[str] | None = None,
                                source_identity_resolver: Any = None,
                                previous_source_identity: dict[str, Any] | None = None) -> dict[str, Any]:
    text = str(question or "")
    output_mode = _output_mode(text)
    # Qualification comes from the caller's explicit, already authorized scope.
    # None keeps ordinary A title resolution; an explicit empty scope stays empty.
    selected = set(selected_document_ids or [])
    if selected_document_ids is not None:
        documents = [doc for doc in documents if str(doc["source_document_id"]) in selected]
    content_sha = {str(doc["source_document_id"]): str(doc.get("source_file_sha256") or "") for doc in documents}

    def same_content(values: list[str]) -> list[str]:
        # Byte-identical uploads of one file (personal copy + system KB copy)
        # are one named source for navigation; each keeps its own identity.
        shas = {content_sha.get(doc_id, "") for doc_id in values}
        return values[:1] if len(values) > 1 and len(shas) == 1 and "" not in shas else values

    by_title: dict[str, list[str]] = {}
    for doc in documents:
        by_title.setdefault(_title(str(doc.get("document_title") or "")), []).append(str(doc["source_document_id"]))

    # Label product names also match the label's own 通用名称 (misspelled uploads).
    readable = {str(doc["source_document_id"]) for doc in documents}
    product_titles = {title: list(ids) for title, ids in by_title.items()}
    for title, ids in (title_aliases or {}).items():
        kept = [doc_id for doc_id in ids if doc_id in readable]
        if kept:
            product_titles[title] = list(dict.fromkeys(product_titles.get(title, []) + kept))
    labels = frozenset(title for title, ids in product_titles.items() if set(ids) & (label_document_ids or set()))

    aliases: dict[str, list[str]] = {}
    for doc in documents:
        doc_id = str(doc["source_document_id"])
        filename = unicodedata.normalize("NFKC", str(doc.get("document_title") or ""))
        # Strip one upload counter only, never years or arbitrary parentheses.
        # This is name compatibility, not proof of provenance or equivalent content.
        match = re.fullmatch(r"(.+?)\s*\([1-9][0-9]{0,2}\)\.(?:pdf|docx?|md)", filename, re.I)
        if doc_id in selected and match:
            base = _title(match.group(1))
            if not re.search(r"(?:卷|册|版|vol(?:ume)?|version)\s*$", base, re.I):
                aliases.setdefault(base, []).append(doc_id)

    def selected_reference(value: str) -> bool:
        # An explicit set reference, not a singular antecedent or a title alias.
        nouns = r"(?:资料|文档|文件|共识|指南|文章)" if selected_source_classes else r"(?:资料|文档|文件)"
        modifier = r"(?:的)?(?:([一二两三四五六七八九十0-9]+)(?:份|篇|个|部))?" if selected_source_classes else ""
        return bool(re.search(r"(?:所选|已选|已选择的|选中的)" + modifier + nouns, value))

    ambiguous_ids: set[str] = set()
    near_ids: set[str] = set()
    unmatched_names: list[str] = []
    ambiguous_names: list[str] = []

    def named_documents(title: str) -> list[str]:
        # The caller supplies only currently readable, version-resolved documents.
        # Preserve selected upload-copy aliases; never infer a requested version.
        if not title:
            return []
        # A selected upload copy shares the exact identity tier: its content may
        # differ from the original, so naming the shared title stays ambiguous.
        exact = by_title.get(title, []) + (aliases.get(title, []) if selected_document_ids is not None else [])
        if exact:
            return list(dict.fromkeys(exact))
        subject = _title_subject(title)
        # Strip category decoration only. A substring could silently choose a
        # year, edition, population or volume that the user never requested.
        by_subject = list(dict.fromkeys(doc_id for name, doc_ids in by_title.items()
                                        if subject and _title_subject(name) == subject for doc_id in doc_ids))
        if by_subject:
            return by_subject
        # A label named as "<product>（<maker or brand>）" for "<product>-<maker>-<strength>".
        resolved, near = _product_documents(title, product_titles, brand_prefix=True, labels=labels)
        return list(dict.fromkeys(resolved))

    reference_audit: list[dict[str, Any]] = []
    selected_count_mismatch = False
    history_ambiguous = False

    def matches(value: str, origin: str = "question") -> tuple[list[str], bool]:
        if source_identity_resolver is not None:
            references = source_identity_resolver.match(value, list(readable_in_order), origin=origin)
            if not references and origin == "question":
                chosen = readable_in_order[0] if len(selected) == len(readable_in_order) == 1 else None
                reference = source_identity_resolver.explicit_file_request(value, chosen,
                    force=bool(chosen and selected_reference(value)))
                if reference:
                    references.append(reference)
            reference_audit.extend(references)
            gaps = [r for r in references if r["reason"] == "identity_not_found"]
            unmatched_names.extend(r["text"] for r in gaps)
            near_ids.update(d for r in gaps for d in r["candidate_document_ids"])
            ids = list(dict.fromkeys(d for r in references for d in r.get("retained_document_ids", [])))
            return ids, bool(gaps)
        # Map normalized navigation coordinates back to the user's exact text.
        chars, offsets = [], []
        for index, char in enumerate(value):
            for normalized_char in unicodedata.normalize("NFKC", char).casefold():
                if not normalized_char.isspace() or normalized_char == "\n":
                    chars.append("-" if normalized_char in "‐‑‒–—−" else normalized_char)
                    offsets.append(index)
        normalized = "".join(chars)
        def original(start, end):
            return value[offsets[start]:offsets[end - 1] + 1] if end > start else ""
        records, unknown = [], []
        quoted_ranges = []
        for match in re.finditer(r"《([^》]+)》(\((?:[^()]|\([^()]*\))*\))?", normalized):
            quoted_ranges.append(match.span())
            name = _title(match.group(1))
            external = match.group(2) or ""
            ids = named_documents(name + external)
            near = []
            if not ids:
                # 说明书 is grammatical packaging only for a verified product.
                base, quals = _qualifiers(name)
                if base.endswith("说明书"):
                    base = base[:-3]
                    wrapped = base + "(" + ",".join(quals + _qualifiers("x" + external)[1]) + ")" if quals or external else base
                    ids, near = _product_documents(wrapped, product_titles, brand_prefix=True, labels=labels)
                    name = wrapped
                else:
                    ids, near = _product_documents(name + external, product_titles, brand_prefix=True, labels=labels)
            record = dict(start=match.start(), end=match.end(), name=name, ids=same_content(ids), near=near,
                qualified=True, weak=False, base=_qualifiers(name)[0], quoted=True)
            (records if ids or near else unknown).append(record)
        # Do not scan inside book quotes as if their product words were sources.
        probe = list(normalized)
        for start, end in quoted_ranges:
            probe[start:end] = " " * (end - start)
        probe = "".join(probe)
        generic_scope = (r"(?:根据|依据|参照|比较|对比)(?:全部|所有)?"
            r"(?:知识库(?:中|内|里)?的?|已授权的?|所选的?|已选的?|已选择的|选中的)?(?:全部|所有)?资料"
            r"(?=$|[\s,，。！？?!：:；;]|回答|中|里|的|及|和|与)")
        probe = re.sub(generic_scope, lambda m: ' ' * len(m.group(0)), probe)
        occurrences = [(m.start(), m.end(), title) for title in by_title if title
                       for m in re.finditer(re.escape(title), probe)]
        maximal = [(start, end, title) for start, end, title in occurrences
                   if not any(a <= start and end <= b and (a, b) != (start, end) for a, b, _ in occurrences)]
        for start, end, title in maximal:
            unavailable = probe[end:].startswith("(")
            records.append(dict(start=start, end=end, name=title, base=_product(title, labels) or title,
                ids=[] if unavailable else same_content(by_title[title]), near=by_title[title] if unavailable else [],
                qualified=True, weak=False))
        # A known quoted source makes other unquoted products question subjects.
        # Unknown quotes must not suppress a real source identity outside them.
        if not any(r.get('quoted') for r in records):
            # Keep newline boundaries so a title's suffix cannot absorb the question.
            product_probe = probe
            for record in _mentioned_products(product_probe, product_titles, labels):
                covered = next((r for r in records if r['start'] <= record['start'] and record['end'] <= r['end']), None)
                # Exact upload titles and parsed qualifiers are intersected too:
                # an extra conflicting parenthesis cannot be discarded.
                if covered and not record['qualified']:
                    continue
                records.append(record)
        # Qualified references of the same product form one entity unless an
        # explicit comparison distinguishes them. Weak restatements inherit it.
        for record in records:
            broad = _product_documents(record['base'], product_titles, brand_prefix=False, labels=labels)[0]
            record['candidate_ids'] = list(dict.fromkeys(record['ids'] + record['near'] + broad))
        compare = bool(re.search(r"比较|对比|分别|以及|另(?:一|份|本)|\bcompare\b", value, re.I))
        groups: dict[str, list[dict[str, Any]]] = {}
        for record in records:
            groups.setdefault(record['base'], []).append(record)
        for members in groups.values():
            strong = [r for r in members if r['qualified']]
            if not strong:
                continue
            connector = any(re.search(r"与|和|及|、", normalized[left['end']:right['start']])
                for left in strong for right in strong if left['end'] <= right['start'])
            independent_sources = compare or connector
            if independent_sources:
                # A comparison verb does not turn a broader restatement into
                # a new source. Distinct non-overlapping identities may coexist.
                original_sets = [set(r['ids']) for r in strong]
                for record, candidates in zip(strong, original_sets):
                    narrower = [values for values in original_sets if values and values < candidates]
                    if narrower:
                        keep = set.union(*narrower)
                        record['ids'] = [d for d in record['ids'] if d in keep]
            constrained = set(strong[0]['ids'])
            for r in strong[1:]:
                if independent_sources:
                    constrained.update(r['ids'])
                else:
                    constrained.intersection_update(r['ids'])
            for r in members:
                if independent_sources and r['qualified']:
                    continue
                if r['ids']:
                    r['ids'] = [d for d in r['ids'] if d in constrained]
                if not r['ids']:
                    r['near'] = list(dict.fromkeys(r['near'] + [d for s in strong for d in s['ids']]))
        established = [r for r in records if r['ids'] and not r['weak']]
        for record in records:
            if record['weak'] and record['ids']:
                inherited = {d for r in established for d in r['ids'] if d in record['ids']}
                if inherited:
                    record['ids'] = [d for d in record['ids'] if d in inherited]
        ids, ambiguous = [], False
        for record in records:
            values = record['ids']
            matched_titles = {title: [doc_id for doc_id in doc_ids if doc_id in values]
                for title, doc_ids in by_title.items() if any(doc_id in values for doc_id in doc_ids)}
            products = {_product(title, labels) for title in matched_titles}
            same_product = len(products) == 1 and "" not in products
            # A maker may intentionally name all its strengths. That is a
            # constrained source set, not an unresolved single-file identity.
            # Weak cross-product names and genuinely distinct same-title
            # versions still need a choice; never silently pick a version.
            distinct_versions = any(len(same_content(doc_ids)) > 1 for doc_ids in matched_titles.values())
            is_ambiguous = len(values) > 1 and (distinct_versions
                or (record['weak'] and not record['qualified'])
                or ((record['qualified'] or record['weak']) and not same_product))
            if is_ambiguous:
                ambiguous_ids.update(values)
            if not values or is_ambiguous:
                ambiguous = True
                display_name = original(record['start'], record['end'])
                if record.get('quoted'):
                    display_name = display_name.replace('《', '', 1).replace('》', '', 1)
                unmatched_names.append(display_name)
                if is_ambiguous:
                    ambiguous_names.append(display_name)
                near_ids.update(record['near'])
            else:
                ids.extend(values)
            reference_audit.append(dict(origin=origin, text=original(record['start'], record['end']),
                span=[offsets[record['start']], offsets[record['end']-1]+1],
                retained_document_ids=[] if is_ambiguous else list(values),
                excluded_document_ids=[d for d in record['candidate_ids'] if d not in values],
                exclusion_reason='identity_qualifier_mismatch' if values else 'identity_unresolved',
                reason='ambiguous_identity' if is_ambiguous else 'identity_intersection' if values else 'identity_not_found'))
        for record in unknown:
            # An unmatched quote following an established source is internal
            # text, unless syntax explicitly requests another source.
            lead = normalized[:record['start']]
            independent = bool(re.search(r"(?:比较|对比|参照|另一本|另一份|以及|与|和|及)\s*$", lead))
            if ids and not independent and any(r['start'] < record['start'] and r['ids'] for r in records):
                reference_audit.append(dict(origin=origin, text=original(record['start'], record['end']),
                    reason='internal_reference'))
            else:
                ambiguous = True
                unmatched_names.append(original(record['start']+1, record['end']-1))
        return list(dict.fromkeys(ids)), ambiguous

    readable_in_order = [str(d["source_document_id"]) for d in documents]
    ids, unresolved = matches(text)
    selected_scope_used = selected_reference(text)
    if selected_scope_used and source_identity_resolver is not None and selected_source_classes:
        counts = re.findall(r"(?:所选|已选|已选择的|选中的)(?:的)?([一二两三四五六七八九十0-9]+)(?:份|篇|个|部)(?:资料|文档|文件|共识|指南|文章)", text)
        chinese = dict(zip("一二三四五六七八九十", range(1, 11)), 两=2)
        selected_count_mismatch = any(
            (int(count) if count.isascii() and count.isdigit() else chinese.get(count)) != len(readable_in_order)
            for count in counts)
    if selected_scope_used and (not ids or re.search(r"比较|对比|全部|所有|分别", text)) and (
            source_identity_resolver is None or not reference_audit):
        # Explicit names still have to resolve. A selected set never rescues an
        # unavailable named version or a conflicting second named document.
        ids = list(dict.fromkeys(ids + [str(d["source_document_id"]) for d in documents
                                        if str(d["source_document_id"]) in selected]))
        unresolved = unresolved or not selected or not ids
        if selected_source_classes:
            counts = re.findall(r"(?:所选|已选|已选择的|选中的)(?:的)?([一二两三四五六七八九十0-9]+)(?:份|篇|个|部)(?:资料|文档|文件|共识|指南|文章)", text)
            chinese = dict(zip("一二三四五六七八九十", range(1, 11)), 两=2)
            for count in counts:
                expected = int(count) if count.isascii() and count.isdigit() else chinese.get(count)
                unresolved = unresolved or expected != len({d["source_document_id"] for d in documents if d["source_document_id"] in selected})
    deictic = bool(re.search(r"(?:该|这份|这个|上述|前述)(?:共识|指南|文档|资料|文章)|\b(?:this|that) (?:document|guideline|consensus)\b", text, re.I))
    # "该说明书" follows the previous turn's label when there is one; without
    # an antecedent it keeps the ordinary (unnarrowed) scope instead of asking.
    label_deictic = not deictic and bool(re.search(r"(?:该|这份|这个|上述|前述|本)说明书", text))
    bound_history = previous_source_identity is not None and source_identity_resolver is not None
    if bound_history and not ids and not unresolved and source_qa_antecedent_requested(text):
        from app.services.source_qa_identity_evidence import version
        from app.services.source_qa_identity_service import comparable
        prior = previous_source_identity
        current = {d["source_document_id"]: d for d in documents}
        confirmed = []
        prior_bindings = [b for b in prior.get("source_identity_bindings", ()) if not (
            b.get("navigation_only") or b.get("excerpt_only") or prior.get("needs_clarification"))]
        owners = {next((comparable(item["value"]) for item in b.get("field_evidence", {}).get("generic_name", ())),
                       b["doc_id"]) for b in prior_bindings}
        for binding in prior_bindings:
            doc_id = binding["doc_id"]
            doc = current.get(doc_id)
            if doc and all(binding.get(k) == v for k, v in version(doc).items()):
                binding, dependencies, rejected = source_identity_resolver.rebind_antecedent(text, binding, owners=len(owners))
                if binding is None:
                    reference_audit.append({"origin": "history", "text": text,
                        "question": text, "reason": "identity_not_found",
                        "identity_fields_requested": dict(dependencies),
                        **({"clarification": rejected[0]["clarification"]}
                           if rejected and rejected[0].get("clarification") else {}),
                        "file_locator_requested": None, "field_decisions": rejected})
                    continue
                binding = {**binding, "subquestion": {"question": text, "depends_on": dict(dependencies)}}
                if binding.get("document_title") and binding["document_title"] != doc["document_title"]:
                    binding = {**binding, "document_title": doc["document_title"], "part_title": None,
                               "field_evidence": {field: evidence for field, evidence in
                                   binding.get("field_evidence", {}).items() if field != "file_locator"}}
                confirmed.append(binding)
            else:
                title = binding.get("part_title") or binding.get("document_title") or "上一轮指定的资料版本"
                reference_audit.append({"origin": "history", "text": title,
                    "reason": "identity_not_found", "identity_fields_requested": {},
                    "file_locator_requested": None, "field_decisions": []})
        ids = list(dict.fromkeys(b["doc_id"] for b in confirmed))
        if ids:
            reference_audit.append({"origin": "history", "text": "上一轮确认的资料",
                "reason": "identity_confirmed", "retained_document_ids": ids, "bindings": confirmed})
        else:
            history_ambiguous = True
    if not bound_history and not ids and not unresolved and label_deictic:
        for message in reversed(history or []):
            if message.get("role") not in {"user", "assistant"}:
                continue
            previous, uncertain = matches(str(message.get("content") or ""), "history")
            if previous or uncertain:
                ids = previous if len(previous) == 1 and not uncertain else []
                history_ambiguous = not ids
                break
            if message.get("role") == "user":
                break
        unmatched_names.clear()
        ambiguous_names.clear()
        near_ids.clear()
    if not bound_history and not ids and not unresolved and deictic:
        for message in reversed(history or []):
            # The latest explicit title is a navigation antecedent only.
            # Never promote historical medical prose into evidence. Multiple
            # named sources remain ambiguous for a singular reference.
            if message.get("role") not in {"user", "assistant"}:
                continue
            previous, uncertain = matches(str(message.get("content") or ""), "history")
            if previous or uncertain:
                ids, unresolved = previous, uncertain or len(previous) != 1
                break
            if message.get("role") == "user":
                # Only the immediately preceding exchange can supply an
                # antecedent. An intervening independent request invalidates
                # older titles; lexical search through the entire conversation
                # cannot establish that a topic continued.
                break
        if not ids and len(documents) == 1 and (source_identity_resolver is None or not unresolved):
            ids = [str(documents[0]["source_document_id"])]
        unresolved = unresolved or not ids
        history_ambiguous = unresolved
    identity = {}
    if source_identity_resolver is not None:
        from app.services.source_qa_identity_service import POLICY
        if not ids and not unresolved and not reference_audit and selected:
            ids = readable_in_order
        already_bound = {p["doc_id"] for r in reference_audit for p in r.get("bindings", ())}
        for doc_id in (d for d in ids if d not in already_bound):
            reference_audit.append(source_identity_resolver.explicit_file_request(text, doc_id, force=True, owners=len(ids)))
        bound_ids = {p["doc_id"] for r in reference_audit for p in r.get("bindings", ())}
        ids = [d for d in ids if d in bound_ids]
        gaps = [{**{k: r[k] for k in ("text", "identity_fields_requested", "file_locator_requested", "field_decisions")},
                 "candidate_document_ids": r.get("candidate_document_ids", []),
                 **({"question_scope": r["question_scope"]} if "question_scope" in r else {}),
                 **({"clarification": r["clarification"]} if r.get("clarification") else {}),
                 "question": r.get("question", r["text"])}
                for r in reference_audit if r["reason"] == "identity_not_found"]
        # A recognized source with no target never widens to the whole scope.
        selected_unavailable = selected_scope_used and not selected
        if selected_count_mismatch or history_ambiguous or selected_unavailable:
            ids, unresolved = [], True
        elif gaps:
            unresolved = not ids
        bindings = [{**p, "location": r.get("location"), "subquestion": p.get("subquestion") or {
                        **({"question_scope": r["question_scope"]} if "question_scope" in r else {}),
                        "question": r.get("question", text), "depends_on": r.get("identity_fields_requested", {})}}
                    for r in reference_audit
                    for p in r.get("bindings", []) if p["doc_id"] in ids]
        identity = {
            "source_identity_policy": POLICY, "source_identity_bindings": bindings,
            "source_identity_gaps": gaps, "source_identity_quantities": source_identity_resolver.quantities(text),
            "clarification_reason": ("selected_count_mismatch" if selected_count_mismatch
                else "source_identity_qualification_ambiguous" if unresolved and any(g.get("clarification") for g in gaps)
                else "history_identity_unresolved" if history_ambiguous
                else "selected_scope_unavailable" if selected_unavailable
                else "requested_identity_unverified" if unresolved and gaps else None),
        }
    return {"schema_version": "composable-delivery-requirement/v1",
            **identity,
            **({"title_resolution_policy": "selected-upload-copy-title/v1"}
               if selected_document_ids is not None else {}),
            **({"selected_scope_resolution_policy": "explicit-selected-document-set/v3" if selected_source_classes else "explicit-selected-document-set/v1"} if selected_scope_used else {}),
            "source_reference_policy": identity.get("source_identity_policy", "source-identity-intersection/v1"),
            "source_references": reference_audit,
            "output_operation_policy": "explicit-output-operation/v2",
            "bounded_status_policy": "host-owned-notice/v2",
            "mode": output_mode,
            "target_document_ids": ids, "needs_clarification": unresolved,
            **({"unmatched_titles": list(dict.fromkeys(unmatched_names)),
                "unmatched_scope": "selected" if selected_document_ids is not None else "available"}
               if unresolved and unmatched_names else {}),
            **({"ambiguous_titles": list(dict.fromkeys(ambiguous_names))} if ambiguous_names and unresolved else {}),
            **({"title_candidates": [
                {"document_id": str(doc["source_document_id"]),
                 "document_title": str(doc.get("document_title") or "")}
                for doc in documents if str(doc["source_document_id"]) in ambiguous_ids | (near_ids if unresolved else set())
            ]} if ambiguous_ids or (unresolved and near_ids) else {})}


def publication_outcome(publication: dict[str, Any]) -> str:
    status = publication.get("status")
    if status == "clarification_required":
        return "needs_clarification"
    if status == "published":
        support = (publication.get("review") or {}).get("answer_support")
        return "answered" if support == "direct" else "partial" if support == "partial" else "insufficient_evidence" if (publication.get("host_status_binding") or publication.get("host_notice")) else "excerpt_only"
    if status in {"no_qualified_excerpt", "review_failed", "budget_exhausted", "completion_budget_exhausted"}:
        return "insufficient_evidence"
    return "execution_failed"


def combined_outcome(publications: list[dict[str, Any]], requirement: str = "", failed_local_count: int = 0,
                     delivery_coverage: str = "") -> str:
    outcomes = {publication_outcome(item) for item in publications}
    if failed_local_count:
        outcomes.add("execution_failed")
    if "answered" in outcomes or "partial" in outcomes:
        return "answered" if delivery_coverage == "complete" and requirement not in {"required", "uncertain"} else "partial"
    for status in ("needs_clarification", "execution_failed", "insufficient_evidence", "excerpt_only"):
        if status in outcomes:
            return status
    return "insufficient_evidence"


def bound_delivery_verdict(rows: list[dict[str, Any]], *, publications_hash: str,
                           candidate_hash: str) -> tuple[str, str]:
    """A coverage verdict applies only to the exact committed delivery set."""
    from app.services.agent_runtime_contracts import canonical_sha256
    for row in reversed(rows):
        result = row.get("result_json") or {}
        if result.get("phase") != "completion_review":
            continue
        completion = result.get("completion_preflight") or {}
        state = result.get("_host_state") or {}
        requirement = str(completion.get("evidence_requirement") or "")
        if (row.get("status") != "succeeded" or row.get("effect_committed") is not True
                or result.get("terminal") is not True or result.get("control") != "terminate"
                or canonical_sha256(state) != result.get("_host_state_hash")
                or any(completion.get(key) != state.get(key) for key in
                       ("publications_hash", "candidate_text_hash", "evidence_requirement", "delivery_coverage"))
                or completion.get("publications_hash") != publications_hash
                or (requirement == "not_required" and completion.get("candidate_text_hash") != candidate_hash)):
            return "", ""
        return requirement, str(completion.get("delivery_coverage") or "")
    return "", ""


def clarification_text(base: str, requirement: dict[str, Any] | None, *, render_title=str) -> str:
    """Why the question was not answered, same-title candidates and the existing way to choose one."""
    requirement = requirement or {}
    candidates = requirement.get("title_candidates") or []
    unmatched = requirement.get("unmatched_titles") or []
    if requirement.get("ambiguous_titles"):
        return ("本次没有作答：" + "、".join(f"《{render_title(name)}》" for name in requirement['ambiguous_titles'])
            + "对应到多份资料，无法确定是哪一份：\n"
            + "\n".join(f"- {render_title(item['document_title'])}（文档 ID：{item['document_id']}）" for item in candidates)
            + "\n请在输入框左侧“＋ → 引用资料库文件”中选定资料，再重新发送完整问题。")
    if unmatched:
        # Not answered because the named source is not available; distinct from
        # a source that was read and does not cover the question.
        base = ("本次没有作答：" + ("所选资料" if requirement.get("unmatched_scope") == "selected" else "可用资料") + "里没有找到"
                + "、".join(f"《{render_title(name)}》" for name in unmatched)
                + "，所以没有读取任何资料。")
        if not candidates:
            return base + "请检查资料名称，或在输入框左侧“＋ → 引用资料库文件”中选定要依据的资料后重新发送。"
        return (base + "\n名称相近的资料有：\n"
                + "\n".join(f"- {render_title(item['document_title'])}（文档 ID：{item['document_id']}）" for item in candidates)
                + "\n如果要依据其中一份，请在输入框左侧“＋ → 引用资料库文件”中选定它，再重新发送完整问题。")
    if not candidates:
        return base
    return (base + "\n匹配到多份资料：\n"
            + "\n".join(f"- {render_title(item['document_title'])}（文档 ID：{item['document_id']}）" for item in candidates)
            + "\n请在输入框左侧“＋ → 引用资料库文件”中，为上面同名的资料选定要依据的那一份"
            + "（问题还需要的其他资料也一并选上），再重新发送完整问题。")
