"""Resolve ordinary Q&A source identity within already readable documents."""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict

from app.services.agent_composable_delivery_service import _FORMS
from app.services.document_identity_extractor import comparison_product_value
from app.services.label_specification import normalize_specification
from app.services.material_blocks.label_catalog import FORMS, INHALATION_SUFFIXES
from app.services.source_qa_identity_evidence import ROUTE_TEXT, fact, version

POLICY = "source-qa-field-identity/v1"
_NAME_FIELDS = ("generic_name", "brand_name")
_ORG_FIELDS = ("manufacturer", "marketing_authorization_holder")
_DASH = str.maketrans({char: "-" for char in "‐‑‒–—−"})
_QUOTE = re.compile(r"《([^》]+)》")
_PROSE_QUOTES = {"‘": "’", "“": "”", "「": "」", "『": "』", '"': '"', "'": "'"}
_ROMAN = re.compile(r"(?:\(([ivx]+)\)|([ivx]+)型)$", re.I)
_QUESTION_TYPE = re.compile(r"(?:\(([ivx]+)\)|([ivx]+)型)", re.I)
_TWO_TYPES = re.compile(r"(?:\()?([ivx]+)/([ivx]+)(?:型|\))", re.I)
_NAME_CODE = re.compile(r"(?<=[\u4e00-\u9fff])\(([a-z][a-z0-9]*(?:-[a-z0-9]+)*)\)$", re.I)
_ORG_SUFFIX = r"(?:集团)?(?:(?:生物|生化)?制药|药业|制药厂|药厂|股份|责任|有限|公司|厂)+"
_NEGATIVE = r"(?:(?:不(?:要|用|看|选|采用|考虑|包括)|非|排除|除去|去掉|剔除|而非)(?:用|读|看|选|参考|使用|依据|按)?)"
_ROLE = r"(?:受托生产(?:企业)?|生产(?:企业)?|上市许可持有(?:人)?|持有(?:人)?)"
_EXPLICIT_ROLE = re.compile(rf"(?:只看|只用|仅看|仅用|仅限)([^，,。;!?]{{2,50}}?)({_ROLE})(?:的|之)")
_EDITION = re.compile(r"(?:(\d{4})年?(?:版|修订版|修订)|简化版)")
_REVISION_DATE = re.compile(r"\d{4}[年./-]\d{1,2}[月./-]\d{1,2}日?")
_AMOUNT = r"(?:\d+(?:\.\d+)?|\.\d+)(?:万?(?:毫克|微克|毫升|国际单位|单位|μg|ug|mcg|mg|ml|iu|g|l|u|克|升)|%)"
_SPEC = rf"{_AMOUNT}(?:(?:[:/]){_AMOUNT})?(?:/(?:片|粒|支|瓶|袋|揿|包))?(?:[×*]\d+(?:片|粒|支|瓶|袋|揿|包)?)?"
_FOLLOWUP_STRENGTH = re.compile(rf"(?:请)?按(?:规格[:：])?({_SPEC})(?:规格|计)")
_NUMBERED_SECTION_TABLE = re.compile(r"【([^】]{2,24})】(?:项|章节)?(?:的)?表\s*([1-9][0-9]{0,2})(?![0-9])")
_STRENGTH = re.compile(rf"(?<![\d.]){_SPEC}(?![\da-z.])", re.I)
_EVENT_QUANTITY = re.compile(rf"(?:误输|输注了|注入了|服用了|误服|给了|使用了)(?:约|近|至少)?({_AMOUNT})", re.I)
_PACKAGE_QUANTITY = re.compile(rf"(?:每(?:瓶|支|袋|片|粒)(?:的)?(?:总量|含量|规格|装量)|每(?:瓶|支|袋)(?:装|含))[:=]?({_AMOUNT})", re.I)
_SOURCE_LEAD = re.compile(r"(?:请)?(?:根据|依据|按照|参照|只看|只读|仅用|只用|以.+?为准)")
_SOURCE_FILTER = re.compile(r"(?:只(?:看|用|读)|仅(?:看|用)|不用|不看|排除|除去)")
_QUOTED_LIMIT = re.compile(r"(?:只(?:看|用|选)|仅(?:看|用|限|选))(?:本品的)?$")
_LOCATION = re.compile(r"(?:表|图)\s*[0-9一二三四五六七八九十]+")
_IN_DOCUMENT = re.compile(r"(?:说明书|文件|文档|资料)(?:中|里|内|的)|表(?:\d+|[一二三四五六七八九十])?(?:中|内|里|《|的)|【[^】]+】")
_ANOTHER_SOURCE = re.compile(r"(?:另(?:请|再)?(?:看|查|读|依据|根据)|(?:另|再)(?:一份|一本))(?:《)?$")
_INDEPENDENT_SOURCE = re.compile(r"(?<=[。!?;])(?:(?:请)?(?:依据|根据|参照|查阅)(?:《)?|"
                                 + _ANOTHER_SOURCE.pattern.removesuffix("$") + r")$")
_TWO_VERSIONS = re.compile(r"(?:两|2)(?:个|份)(?:不同的?)?版本")
_ONLY_SOURCE = re.compile(r"(?:只|仅)(?:看|查|读|依据|参考|以)(?:《)?$")
_SOURCE_LIST_LINK = re.compile(r"(?:\.(?:pdf|docx?|md|txt))?[》”」]?(?:说明书)?(?:和|与|以及|及|、)[《“「]?")
_CLAUSE_END = re.compile(r"[。!?;\n]")
_LABEL_ENDS = (*INHALATION_SUFFIXES, *FORMS, "植入剂", "复合包装", "说明书")
_FORM_SUFFIX = re.compile(_FORMS + "$")
_NAME_SENTENCE = re.compile(r"[ぁ-ヿ\u31f0-\u31ff\uff66-\uff9f\s，。！？；：,.!?;:]")
_INJECTION_NAME = re.compile(r"注射用[\u3400-\u9fff0-9()]+")
_MISSING_PRODUCT_NOTICE = "正文未识别出药名"
_SOURCE_EDITION = re.compile(r"(?:请)?(?:依据|根据|按照|参照)([^，,。;!?]{2,35}?)版(?:的)?说明书")
_COMPOSITE = re.compile(r"(?:请)?(?:依据|根据|按照|参照)([^。;!?，,：:]{3,100}?/[^。;!?，,：:]{2,100}?)"
                        r"(说明书|检验规程|收费目录)(?:回答|说明|核对|作答|[：:])")
_METADATA_ASK = re.compile(r"(?:上市许可持有人|生产企业|批准文号|执行标准|有效期|贮藏)")
_REGIMEN = re.compile(r"本品\+([^。;!?，,：:]{2,80}?)组|与([^。;!?]{2,100}?)联合(?:用药|治疗)(?=[(或时])")
_PACKAGE_TOKENS = {"每片", "每粒", "每支", "每瓶", "每袋", "每揿", "每盒"}
_PAREN = r"\([^()]*(?:\([^()]*\)[^()]*)*\)"
_OTHER_SOURCE = re.compile(r"另(?:有)?一(?:份|本)(?:(?:同名|同剂型)*的?(?:说明书|文件|文档|规程|目录))?")
_FILE_NOUN = r"(?:文件|资料|文档|说明书|规程|目录)"
_FILE_PREFIX = r"(?:这份|该|本|所选|已选|选中)(?:的)?"
_FILE_TEXT = rf"{_FILE_PREFIX}?{_FILE_NOUN}"
_SELECTED_FILE_TEXT = re.compile(_FILE_PREFIX + _FILE_NOUN)
_ROUTE_VARIANT = rf"{ROUTE_TEXT}|(?:静脉|皮下|肌内|口服|吸入)(?=型|版|制剂)"
_ROUTE_SELECTION = re.compile(rf"(只(?:看|选|用)|仅(?:看|选|限|用)|不要|不选|不看|排除)(?:本品的)?({_ROUTE_VARIANT})(?:型|版|制剂)?")
_PAREN_ROUTE = re.compile(rf"(非|勿|不(?:用|选|要|是)|禁止)?({_ROUTE_VARIANT})(?:型|版|制剂|用)?")
_ROUTE_VERSION = re.compile(rf"({ROUTE_TEXT})(?:版|型|制剂)")
_ROUTE_CLARIFICATION = "请明确要查的是哪种给药方式的版本。"
_EXCERPT_SECTION = r"(?:【[\w\u3400-\u9fff]{2,24}】)?"
_EXCERPT = re.compile(
    rf"(?:请)?(?:只|仅)?(?:(?:查看|阅读|根据|依据|按)?(?:{_FILE_TEXT})?(?:的|中|里)?"
    rf"{_EXCERPT_SECTION}(?:正文|原文)?(?:写了|写的|记载了|载明了)(?:些什么|什么|哪些内容)"
    rf"|(?:逐字摘录|摘录|逐字引用|贴出)(?:{_FILE_TEXT})?(?:的|中|里)?(?:正文|原文)"
    rf"|(?:{_FILE_TEXT})?(?:的|中|里)?(?:正文|原文)是什么)[。?!]*"
)


def comparable(value):
    text = str(value or "")
    if re.search(r"\\(?:omega|mathrm|text|rm|alpha|beta|gamma|delta)\b", text):
        text = comparison_product_value(text)
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold().translate(_DASH)
                   if not c.isspace())


def _name_key(value):
    text = re.sub(r"(?<=[a-zA-Z])_\{(\d{1,3})\}", r"\1", str(value or ""))
    return comparable(text).replace("中/长链", "中长链")


def title_key(value):
    return re.sub(r"\.(?:pdf|docx?|md|txt)$", "", _name_key(value))


def _source_syntax(text, titles, names):
    """Preserve offsets and literal file operands; quoted prose cannot issue commands."""
    stack, prose = [], []
    for index, char in enumerate(text):
        if char == "'" and index and text[index - 1].isascii() and text[index - 1].isalnum():
            if not stack or stack[-1][1] != char:
                continue
        if stack and char == stack[-1][1]:
            start, _ = stack.pop()
            if not stack:
                operand = title_key(text[start + 1:index].strip("《》"))
                subject, delimiter, suffix = operand.partition("-")
                label_title = delimiter and names and names.fullmatch(subject) and re.fullmatch(
                    r"[\w.()·%:/-]+", suffix) and _STRENGTH.fullmatch(suffix.rsplit("-", 1)[-1])
                if operand not in titles and not label_title:
                    prose.append((start, index + 1))
        elif char in _PROSE_QUOTES:
            stack.append((index, _PROSE_QUOTES[char]))
    if stack:
        prose.append((stack[0][0], len(text)))
    masked = list(text)
    for start, end in prose:
        masked[start:end] = " " * (end - start)
    return "".join(masked), prose


def _file_subject(title):
    """Locate a bounded display title within an uploaded label filename."""
    for match in re.finditer("-", title):
        prefix = title[:match.start()]
        subject = _NAME_CODE.sub("", prefix)
        if subject.endswith(_LABEL_ENDS):
            return prefix.removesuffix("说明书")
    return title.removesuffix("说明书")


def _excerpt_request(text, title_span=None):
    if title_span:
        start, end = title_span
        after = re.sub(r"^\.(?:pdf|docx?|md|txt)(?![a-z])", "", text[end:])
        text = text[:start].rstrip("《") + after.lstrip("》")
        text = re.sub(r"^(?:请)?(?:依据|根据|按照|参照|按)", "", text).lstrip("，,：:")
    return bool(_EXCERPT.fullmatch(text))


def _explicit_role(text):
    match = _EXPLICIT_ROLE.search(text)
    if match:
        field = "marketing_authorization_holder" if "持有" in match[2] else "manufacturer"
        return (field, match[1]), match[0]
    return None


def _matches_title_name(title, value):
    return any(title == key or title.startswith((key + "-", key + "说明书"))
               for key in _name_aliases("generic_name", value) if key != _name_families(value)
               or key == _name_key(value))


def _filename_product(title):
    subject = _file_subject(title)
    if subject != title.removesuffix("说明书"):
        return subject
    depth = 0
    for index, char in enumerate(title):
        if char == "-" and depth == 0:
            return title[:index].removesuffix("说明书")
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(depth - 1, 0)
    return subject


def _drug_name_shape(value):
    text = unicodedata.normalize("NFKC", str(value).strip())
    return (3 <= len(text) <= 24 and not _NAME_SENTENCE.search(text)
            and bool(_FORM_SUFFIX.search(text) or _INJECTION_NAME.fullmatch(text)))


def _comparison_stem(value):
    key = _name_key(value)
    key = re.sub(r"^[a-z][a-z0-9®™_-]*|" + _PAREN + r"$", "", key)
    key = re.sub(r"[^\w]|_", "", key).removeprefix("注射用")
    return _FORM_SUFFIX.sub("", key)


def _name_is_close(value, product, title):
    if "-" not in title and _name_key(value) in title:
        return True
    left, right = _comparison_stem(value), _comparison_stem(product)
    if not left or not right:
        return False
    if left in right or right in left:
        return True
    if abs(len(left) - len(right)) > 2:
        return False
    row = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        next_row = [i]
        for j, b in enumerate(right, 1):
            next_row.append(min(row[j] + 1, next_row[-1] + 1, row[j - 1] + (a != b)))
        row = next_row
    return row[-1] <= 2


def _reading_names(items, *, exclude=()):
    keys = {_name_key(v) for v in exclude}
    result = []
    for item in items:
        for value in _values(item):
            text = str(value).strip()
            key = _name_key(text)
            if key and key not in keys:
                keys.add(key)
                result.append(text)
    return result


def _product_file(title):
    subject = _file_subject(title)
    return subject.startswith("注射用") or subject.endswith(tuple(end for end in _LABEL_ENDS if end != "说明书"))


def _route_key(value):
    return comparable(value)


def _route_matches(requested, evidence):
    requested, evidence = _route_key(requested), _route_key(evidence)
    if requested in {"静脉", "皮下", "肌内", "吸入"}:
        return evidence.startswith(requested) or requested == "吸入" and evidence == "雾化吸入"
    return requested == evidence


def _explicit_route_choices(text):
    selections = list(_ROUTE_SELECTION.finditer(text))
    explicit = [(m[2], m[1].startswith(("不", "排除"))) for m in selections]
    return [*explicit, *((m[1], False) for m in _ROUTE_VERSION.finditer(text)
                         if not any(a.start() <= m.start() < a.end() for a in selections))]


def _route_requirements(fields, choices, *, owners=1):
    explicit = [("route_excluded" if negative else "route", value) for value, negative in choices]
    requirements = list(dict.fromkeys([*fields, *explicit]))
    ways = list(dict.fromkeys(value for field, value in requirements if field in {"route", "route_excluded"}))
    ambiguous = bool(ways) and (owners != 1 or len(ways) != 1 or any(k == "route_excluded" for k, _ in requirements))
    question = None
    if ambiguous:
        question = "请明确要查的是" + "还是".join(ways) + "版。" if len(ways) > 1 else _ROUTE_CLARIFICATION
    return requirements, question


def _marked_strength(title, strength):
    # A filename marker is matched literally in its own segment. Do not use a
    # total to match a concentration or a bare strength to match a package.
    if not strength:
        return True
    tokens = strength.split("·")
    markers = title.split("-")[1:]
    return any(all(exact_strength(expected, actual) for expected, actual in zip(tokens, markers[i:i+len(tokens)]))
               for i in range(len(markers) - len(tokens) + 1))


def exact_strength(requested, supplied):
    """Compare ordered grammar, keeping packaging and composition intact."""
    left, right = comparable(requested), comparable(supplied)
    if not left or not right:
        return False
    if left == right:
        return True
    # Use the shared converter only for complete scalar operands. The existing
    # label matcher intentionally applies subset matching and trims count/notes.
    scalar = re.compile(_AMOUNT, re.I)
    pair = r"[:/]"
    lp, rp = re.split(f"({pair})", left), re.split(f"({pair})", right)
    if lp[1::2] != rp[1::2] or len(lp) != len(rp):
        return False
    for a, b in zip(lp[::2], rp[::2]):
        if not scalar.fullmatch(a) or not scalar.fullmatch(b):
            return False
        x, y = normalize_specification(a), normalize_specification(b)
        if a != b and (x is None or y is None or x != y):
            return False
    return True


def _values(item):
    value = item["value"]
    return value if isinstance(value, list) else [value]


def _edition_matches(requested, value):
    if requested == "简化版":
        return comparable(value) == requested
    date = _REVISION_DATE.fullmatch(comparable(value))
    return bool(date and value[:4] == requested[:4])


def _company_aliases(value):
    value = comparable(value)
    out = {value}
    while value:
        shortened = re.sub(r"(?:股份|责任|有限|公司)$", "", value)
        if shortened == value:
            break
        value = shortened
        if len(value) >= 2:
            out.add(value)
    # A corporate suffix can be omitted; retain the company stem as written.
    for token in tuple(out):
        stem = re.sub(r"(?:(?:生物|生化)?制药|药业|制药厂|药厂|集团)$", "", token)
        if len(stem) >= 2:
            out.add(stem)
    return {alias for alias in out if len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", alias)) >= 2}


def _company_matches(requested, supplied):
    return bool(requested in _company_aliases(supplied) or (
        len(requested) >= 4 and re.match(re.escape(requested) + _ORG_SUFFIX + "$", comparable(supplied))))


def _trusted(item, field):
    # Draft names can route us to a candidate. Selecting a product or checking
    # a factual qualifier still requires either a current formal anchor or an
    # independent original read of that field.
    return item["source"] in {"confirmed_card", "original", "material_original"}


def _field(row, field, check):
    values = [item for item in row.get(field, ()) if _trusted(item, field)]
    matched = [item for item in values if any(check(v) for v in _values(item))]
    return matched if matched and len(matched) == len(values) else []


def _agreed_name(values):
    return len({_name_key(value) for item in values if _trusted(item, "generic_name")
                for value in _values(item)}) == 1


def _generic_evidence(items):
    """Resolve a lower-quality OCR disagreement only with corroborated registry evidence."""
    names = [item for item in items if _trusted(item, "generic_name")]
    registered = {_name_key(item["value"]) for item in names if item.get("basis") == "registry"}
    if len(registered) == 1:
        target = next(iter(registered))
        heading_pages = {anchor["page_no"] for item in names if item.get("basis") == "label_title"
                         and _name_key(item["value"]) == target for anchor in item.get("anchors", ())
                         if type(anchor.get("page_no")) is int}
        if heading_pages:
            names = [item for item in names if _name_key(item["value"]) == target
                     or not (item.get("basis") == "field" and item.get("unverified_ocr")
                             and item.get("anchors") and all(a.get("page_no") in heading_pages
                                                             for a in item["anchors"]))]
    return names


def _pattern_terms(terms):
    return re.compile("|".join(map(re.escape, sorted(terms, key=lambda item: (-len(item), item))))) if terms else None


def _name_aliases(field, value):
    key = _name_key(value)
    if not key or len(key) < 3:
        return set()
    if field == "brand_name":
        aliases = set(re.split(r"/|®|™|\(", key))
        return {key, *(part.strip(")") for part in aliases if len(part.strip(")")) >= 3)}
    roman = _ROMAN.search(key)
    bare = key[:roman.start()] if roman else key
    unwrapped = _NAME_CODE.sub(r"\1", key) if not roman else key
    return {term for term in (key, bare, unwrapped, _name_families(value)) if len(term) >= 3}


def _name_families(value):
    stem = _ROMAN.sub("", _name_key(value))
    if stem.startswith("注射用"):
        return stem.removeprefix("注射用")
    suffix = next((f for f in INHALATION_SUFFIXES + FORMS if stem.endswith(f)), "")
    return stem.removesuffix(suffix) if suffix else stem


def _collect_spans(pattern, text):
    return list(pattern.finditer(text)) if pattern else []


_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_NEAR_MISS_LENGTHS = range(3, 13)
# Display only: a salt or acid prefix hides the shorter name a user may mean.
_NEAR_MISS_PREFIX = re.compile(r"^(?:[\u4e00-\u9fff]{1,4}?酸|盐酸|硫酸)(?=[\u4e00-\u9fff]{3,})")
_NEAR_MISS_DISPLAY = 5


def _adjacent_swaps(word):
    return {word[:i] + word[i + 1] + word[i] + word[i + 2:]
            for i in range(len(word) - 1) if word[i] != word[i + 1]}


def near_miss_names(text, vocabulary, display, known, readable=None):
    """Find words absent from the library that equal a library name with two adjacent characters swapped.

    ``vocabulary`` maps names that may trigger a near miss to document ids;
    ``display`` adds names only shown as further suggestions; ``known`` is
    the joined text of every library name and title, so no word written
    correctly can trigger. Masked text (spaces) separates words. Only ids in
    ``readable`` (all ids when ``None``) count, intersected only on a hit.
    """
    def current(ids):
        return set(ids or ()) if readable is None else set(ids or ()) & readable
    hits = []
    for run in _CJK_RUN.finditer(text):
        word_run = run[0]
        for length in _NEAR_MISS_LENGTHS:
            for index in range(len(word_run) - length + 1):
                word = word_run[index:index + length]
                strict = sorted(name for name in _adjacent_swaps(word) if current(vocabulary.get(name)))
                if strict and word not in known:
                    hits.append((run.start() + index, word, strict))
    chosen = []
    for start, word, strict in sorted(hits, key=lambda hit: (-len(hit[1]), hit[0])):
        if not any(start < a + len(w) and a < start + len(word) for a, w, _ in chosen):
            chosen.append((start, word, strict))
    out = []
    for _, word, strict in sorted(chosen):
        extra = {name: current(ids) for name, ids in display.items()
                 if len(name) == len(word) and name not in strict and name[:2] == word[:2]
                 and sum(a != b for a, b in zip(name, word)) <= 2}
        extra = sorted((name for name, ids in extra.items() if ids),
                       key=lambda name: (sum(a != b for a, b in zip(name, word)), -len(extra[name]), name))
        names = strict + extra[:_NEAR_MISS_DISPLAY - len(strict)]
        # Strict counts come from the triggering name's own documents only.
        out.append({"word": word, "strict": strict,
                    "candidates": [(name, sorted(current(vocabulary.get(name)) if name in strict
                                                 else current(display.get(name)))) for name in names]})
    return out


def near_miss_clarification(word, candidates):
    listed = "、".join(f"{name}（{len(ids)} 份）" for name, ids in candidates)
    return f"资料库里没有“{word}”。你要问的是不是：{listed}？请用正确的名称重新提问。"


def _local_strength(local):
    for field in re.split(r"[,、;；]", local[1:-1]):
        value = re.sub(r"^规格[:：为]?|规格$", "", field)
        markings = value.split("·")
        if len(markings) > 1 and all(_STRENGTH.fullmatch(mark) for mark in markings):
            return value
        if match := next((part for part in markings if _STRENGTH.match(part)), None):
            return match
    return None


class Resolver:
    def __init__(self, documents, evidence):
        self.evidence = evidence
        self.documents = {str(d["source_document_id"]): d for d in documents}
        self.titles = {}
        self.names = defaultdict(set)
        self.file_names = defaultdict(set)
        self.file_aliases = getattr(evidence, "file_aliases", {})
        self.orgs = set()
        self.label_ids = {d for d, material_type in getattr(evidence, "material_types", {}).items()
                          if material_type == "drug_label" and d in self.documents}
        self.families = defaultdict(set)
        # Source documents of each generic-name family (generic names and label file subjects).
        self.family_documents = defaultdict(set)
        self.bare_names = set()
        self.composite_titles = defaultdict(set)
        for doc_id, document in self.documents.items():
            title = title_key(document.get("document_title"))
            if title:
                self.titles.setdefault(title, []).append(doc_id)
                unwrapped = _NAME_CODE.sub(r"\1", title) if not _ROMAN.search(title) else title
                if unwrapped != title:
                    self.titles.setdefault(unwrapped, []).append(doc_id)
                self.composite_titles[title.removesuffix("说明书")].add(doc_id)
            for catalogue in (evidence.advisory.get(doc_id, {}), evidence.names.get(doc_id, {})):
                for field in _NAME_FIELDS:
                    for item in catalogue.get(field, ()):
                        for value in _values(item):
                            for alias in _name_aliases(field, value):
                                self.names[alias].add(doc_id)
                                if field == "generic_name":
                                    family = _name_families(value)
                                    self.families[alias].add(family)
                                    self.family_documents[family].add(doc_id)
                                    if family == alias and family != comparable(value):
                                        self.bare_names.add(alias)
                            self.label_ids.add(doc_id)
                for field in _ORG_FIELDS:
                    for item in catalogue.get(field, ()):
                        for value in _values(item):
                            self.orgs.update(_company_aliases(value))
            if doc_id in self.label_ids and title:
                subject = _file_subject(title)
                self.composite_titles[subject].add(doc_id)
                for alias in _name_aliases("generic_name", subject):
                    self.file_names[alias].add(doc_id)
                    self.names[alias].add(doc_id)
                    family = _name_families(subject)
                    self.families[alias].add(family)
                    self.family_documents[family].add(doc_id)
                    if family == alias and family != subject:
                        self.bare_names.add(alias)
        self.name_pattern = _pattern_terms(self.names)
        self.title_pattern = _pattern_terms(self.titles)
        self.org_pattern = _pattern_terms(self.orgs)
        from app.services.agent_composable_delivery_service import _product_prefixes
        self.name_prefixes = _product_prefixes(set(self.families))

    def _candidate_ids(self, ids, readable):
        return [d for d in readable if d in ids]

    def _related_title_candidates(self, name, candidates, readable):
        """Keep the versions of a product whose approved identity settles a title discrepancy."""
        title_ids = [d for d in candidates if d in self.file_names[name]]
        if not title_ids:
            return {}
        # Only check a display name missing from the candidate's product names.
        mismatched = [d for d in title_ids if not any(
            name in _name_aliases("generic_name", value)
            for catalogue in (self.evidence.advisory, self.evidence.names)
            for item in catalogue.get(d, {}).get("generic_name", ())
            for value in _values(item))]
        if not mismatched:
            return {}
        requested = {"generic_name", "approval_number"}
        original = self.evidence.fields(mismatched, requested)
        resolved = {}
        for row in original.values():
            names, numbers = (_field(row, field, bool) for field in ("generic_name", "approval_number"))
            if not _agreed_name(names) or len({v for item in numbers for v in _values(item)}) != 1:
                continue
            canonical = comparable(names[0]["value"])
            number = numbers[0]["value"]
            peers = [d for d in self._candidate_ids(self.names.get(canonical, ()), readable) if d not in candidates]
            for doc_id, evidence in self.evidence.fields(peers, requested).items():
                own_name = _field(evidence, "generic_name", lambda value: comparable(value) == canonical)
                own_number = _field(evidence, "approval_number", lambda value: value == number)
                if own_name and own_number and _agreed_name(evidence.get("generic_name", ())):
                    resolved[doc_id] = {"generic_name": own_name, "approval_number": own_number}
        return resolved

    def _quoted_requirements(self, text, syntax, prose):
        for start, end in prose:
            if text[end - 1] != _PROSE_QUOTES.get(text[start]) or not _QUOTED_LIMIT.search(syntax[:start]):
                continue
            value = text[start + 1:end - 1]
            if route := _ROUTE_SELECTION.fullmatch("只看" + value):
                yield start, ("route", route[2])
            elif _EDITION.fullmatch(value):
                yield start, ("edition" if value == "简化版" else "revision_date", value)
            elif variant := _QUESTION_TYPE.fullmatch(value):
                yield start, ("type", variant[1] or variant[2])
            elif role := re.fullmatch(rf"(.+?)({_ROLE})(?:的|之)?", value):
                if self.org_pattern and self.org_pattern.fullmatch(role[1]):
                    yield start, ("marketing_authorization_holder" if "持有" in role[2] else "manufacturer", role[1])

    def _organisations(self, normalized, lead, local, candidates):
        # Match wording in the question. File titles are compared whole or
        # queried as a string and never turned into a product/fact dictionary.
        titles = {title_key(self.documents[d]["document_title"]) for d in candidates}
        titles.update(comparable(item["value"]) for d in candidates for item in self.file_aliases.get(d, ()))
        local_terms = []
        terms = set(self.orgs) if self.org_pattern else set()
        for m in re.finditer(rf"(?:只看|仅看|仅采用|只用|不用|请用|由|与|和|、|^)(?:由)?"
                             rf"([\u4e00-\u9fff]{{2,35}}?)(?:负责)?{_ROLE}(?:的|之)", normalized):
            # Collective wording can attach a single role verb to two names.
            # Let the adjacent/conjoined tokens below find the individual names.
            if not re.search(r"与|两家|两厂", m[1]):
                terms.add(m[1])
        if local:
            for token in re.split(r"[,，、·;/与和]|(?<=[\u4e00-\u9fff])-", local.strip("()-:")):
                token = re.sub(r"^" + _NEGATIVE, "", token)
                token = re.sub(r"(?:版|生产的|生产|持有的|持有)$", "", token)
                if 2 <= len(token) <= 70 and not _STRENGTH.fullmatch(token) and (
                        token in self.orgs or any(token in t for t in titles)):
                    terms.add(token)
                    local_terms.append(token)
        for prefix in re.findall(r"(?:^|[-和与、,，:：]|(?:一份为|另一份为|只看|不用|与|以及))"
                r"([\u4e00-\u9fff]{1,25}?" + _ORG_SUFFIX + r")", normalized):
            if prefix in self.orgs or any(prefix in title for title in titles):
                terms.add(prefix)
        for match in re.finditer(r"(?:仅看|只看|不用|不看|不选|排除|与|和|、|一份为|另一份为|由)"
                                 r"([\u4e00-\u9fff]{2,24})", normalized):
            fragment = match[1]
            fragment = re.split(rf"(?:负责|受托)?{_ROLE}(?:的|之)", fragment, maxsplit=1)[0]
            prefixes = [fragment[:end] for end in range(2, len(fragment) + 1)
                        if any(fragment[:end] in title for title in titles)]
            if prefixes:
                terms.add(prefixes[-1])
        for match in re.finditer(r"([\u4e00-\u9fff]{2,32})(?:与|和|、|和另一家)", normalized):
            fragment = match[1]
            aliases = [fragment[i:] for i in range(len(fragment) - 1)
                       if any(fragment[i:] in title for title in titles)]
            if aliases:
                terms.add(aliases[0])
        # Prefix of a full manufacturer immediately before “版” in a source
        # nickname such as “按某某版说明书” or “某某版<product>”.
        for match in re.finditer(r"([\u4e00-\u9fff]{2,24})版", normalized):
            fragment = match[1]
            aliases = [fragment[i:] for i in range(len(fragment) - 1)
                       if any(fragment[i:] in title for title in titles)]
            if aliases:
                terms.add(aliases[0])
        if lead:
            for title in titles:
                for start in range(max(0, len(lead) - 18), len(lead) - 1):
                    suffix = lead[start:]
                    if suffix in title and suffix in self.orgs:
                        terms.add(suffix)
        # Known names may be very short. Require locality or an explicit
        # source cue for abbreviated names elsewhere in the same clause.
        if not terms:
            return []
        pattern = self.org_pattern if terms == self.orgs else _pattern_terms(terms & set(
            m[0] for m in _collect_spans(self.org_pattern, normalized)) | (terms - self.orgs))
        organisations = []
        for m in _collect_spans(pattern, normalized):
            name = m[0]
            if name in _PACKAGE_TOKENS or (name in self.names and name not in self.orgs):
                continue
            before, after = normalized[max(0, m.start()-16):m.start()], normalized[m.end():m.end()+22]
            negative = bool(re.search(_NEGATIVE + r"(?:由)?$", before))
            ending = r"(?:的|之|(?=[,、。;!?]|$))" if before.endswith("由") else r"(?:的|之)"
            role_match = re.match(rf"(?:负责|受托)?({_ROLE}){ending}|(?:两家|厂家)生产的", after)
            preceding_role = re.search(rf"({_ROLE})(?:为|是|[:：])(?:由)?$", before)
            factual = bool(role_match or preceding_role)
            if not factual and re.search(r"(?:两家|厂家)生产的", normalized):
                factual = True
            relevant = (name in local or negative or factual or name in self.orgs
                        or any(name in title for title in titles))
            if not relevant:
                continue
            field = "marketing_authorization_holder" if factual and "持有" in (
                (role_match.group(1) or "" if role_match else "") + (preceding_role.group(1) if preceding_role else "")
            ) else "manufacturer" if factual else "file_locator"
            if (name, field, negative) not in organisations:
                organisations.append((name, field, negative))
        if local_terms:
            # Parenthesized source names belong to this full product mention.
            # A clause-level exclusion still applies.
            local_names = {m[0] for token in local_terms for m in _collect_spans(pattern, token)}
            local_orgs = [entry for entry in organisations if entry[0] in local_names or entry[2]]
            if any(not entry[2] for entry in local_orgs):
                return local_orgs
        return organisations

    def _constraints(self, text, start, end, candidates, *, full_title=False, other_spans=()):
        head = text[:start]
        left = max((m.end() for m in _CLAUSE_END.finditer(head)), default=0)
        tail = text[end:]
        stop = _CLAUSE_END.search(tail)
        right = end + stop.start() if stop else len(text)
        source_filter = ""
        explicit_edition_locator = None
        linked_qualification = None
        linked_strength = None
        stated_conversion = False
        if stop:
            following = text[right + 1:]
            if selected_strength := _FOLLOWUP_STRENGTH.match(following):
                linked_strength = selected_strength[1]
                stated_conversion = bool(re.search(r"几支|多少支|相当于|可用几天",
                                                    _CLAUSE_END.split(following, maxsplit=1)[0]))
            if _SOURCE_FILTER.match(following):
                source_filter = _CLAUSE_END.split(following, maxsplit=1)[0]
            if (edition := _SOURCE_EDITION.match(following)) and not _collect_spans(self.name_pattern, edition[1]):
                label = edition[1]
                version_match = _EDITION.fullmatch(label + "版")
                type_match = _QUESTION_TYPE.fullmatch(label)
                if version_match:
                    kind = "edition" if label == "简化" else "revision_date"
                    linked_qualification = (kind, version_match[0])
                elif re.fullmatch(ROUTE_TEXT, label):
                    linked_qualification = ("route", label)
                elif type_match:
                    linked_qualification = ("type", type_match[1] or type_match[2])
                else:
                    explicit_edition_locator = label
        # A stated scenario and the source to consult can name the same product.
        # Keep the explicit source clause separate from the scenario.
        source_leads = list(_SOURCE_LEAD.finditer(text[left:right]))
        if source_leads:
            source_start = left + source_leads[-1].start()
            if start >= source_start:
                left = source_start
            elif end <= source_start:
                right = source_start
        for other_start, other_end in other_spans:
            if end <= other_start < right:
                right = other_start
            elif left < other_end <= start:
                left = other_end
        clause = text[left:right]
        lead = text[left:start]
        after = text[end:right]
        adjacent = re.match(rf"(?:说明书)?({_PAREN}|-[^,。;!?\n ]+)", after)
        local = adjacent[1] if adjacent else ""
        remainder = after[adjacent.end():] if adjacent else after
        selector = re.search(rf"(?:规格[:：为]?)?({_SPEC})(?:规格|型|版本)|(?:规格[:：为])({_SPEC})", remainder)
        edition = _EDITION.search(local) or re.match(r"(?:的)?(\d{4}年?(?:版|修订版|修订)|简化版)", remainder)
        matching_type = _QUESTION_TYPE.search(local) or re.match(r"([ivx]+)型", remainder)
        local_routes = [_PAREN_ROUTE.fullmatch(item) for item in re.split(r"[,、;·]", local[1:-1])] if local.startswith("(") else []
        route_constraints = [("route_excluded" if item[1] else "route", item[2]) for item in local_routes if item]
        if route_name := re.match(rf"(?:的)?({_ROUTE_VARIANT})(?:型|版|制剂)", remainder):
            route_constraints.append(("route", route_name[1]))
        has_full_file_reference = full_title
        strength = None
        strength_label = None
        if not has_full_file_reference:
            if local.startswith("("):
                strength = _local_strength(local)
        if not strength and selector and re.match(r"(?:规格|为|[:：]|\d)", remainder):
            strength = next((g for g in selector.groups() if g), None)
        orgs = [] if has_full_file_reference else self._organisations(
            clause + (";" + source_filter if source_filter else ""), lead, local, candidates)
        if has_full_file_reference and re.search(_ROLE + r"(?:的|之|为|是)", lead + remainder + source_filter):
            orgs = [org for org in self._organisations(lead + ";" + remainder + ";" + source_filter,
                                                      lead, local, candidates) if org[1] in _ORG_FIELDS]
        if explicit_edition_locator and not has_full_file_reference:
            orgs = [(explicit_edition_locator, "file_locator", False)]
        factual_selection = re.search(r"规格|只(?:看|要|选)|仅(?:限|看)", local + lead)
        markings = local[1:-1].split("·")
        if (not factual_selection and len(markings) > 1 and all(_STRENGTH.fullmatch(s) for s in markings)
                and any(field == "file_locator" and not negative and remainder.startswith("-" + value)
                        for value, field, negative in orgs)):
            strength_label, strength = "·".join(markings), None
        if strength and not factual_selection and (
                _METADATA_ASK.search(remainder) or
                (len(other_spans) > 0 and "各自说明书" in text and "·" in local)):
            strength_label, strength = strength, None
        clauses = [linked_qualification] if linked_qualification else []
        if strength:
            clauses.append(("specifications", strength))
        if linked_strength and not strength:
            if stated_conversion:
                strength_label = linked_strength
            else:
                clauses.append(("specifications", linked_strength))
        if edition:
            expected = "简化版" if "简化版" in edition[0] else edition[0]
            clauses.append(("edition" if expected == "简化版" else "revision_date", expected))
        if matching_type:
            clauses.append(("type", re.sub(r"[()型]", "", matching_type[0])))
        # In a named pair of dosage forms, “片（口服）” in a switch scenario
        # describes the scenario. It makes no assertion about the original's route.
        oral_form_context = (not factual_selection and local == "(口服)" and text[start:end].endswith(("片", "胶囊"))
                             and "切换剂型" in _CLAUSE_END.split(tail, maxsplit=1)[0] and other_spans)
        if not oral_form_context:
            clauses.extend(route_constraints)
        return clauses, orgs, strength_label

    def _evaluate(self, candidates, name, constraints, locator, excluded, *, navigation_title=False,
                  strength_label=None, related=None):
        requested = {f for f, _ in constraints} | set(_NAME_FIELDS)
        if "route" in requested:
            requested.add("route_prohibited")
        requested = (requested - {"type"}) | ({"generic_name"} if "type" in requested else set())
        all_fields = self.evidence.fields(candidates, requested) if candidates else {}
        parts = []
        rejected = []
        for doc_id in candidates:
            doc = self.documents[doc_id]
            title = title_key(doc.get("document_title"))
            if any(self._satisfies_exclusion(doc_id, company) for company in excluded):
                rejected.append({"doc_id": doc_id, "reason": "explicit_exclusion"})
                continue
            row = all_fields.get(doc_id, {})
            evidence = {}
            product_status = {}
            if navigation_title:
                evidence["file_locator"] = [fact(doc["document_title"], "requested_title")]
            if locator:
                aliases = [item for item in self.file_aliases.get(doc_id, ()) if locator == comparable(item["value"])]
                if locator not in title and not aliases:
                    rejected.append({"doc_id": doc_id, "reason": "file_locator_mismatch"})
                    continue
                evidence["file_locator"] = [fact(doc["document_title"], "requested_title")]
                if aliases:
                    evidence["file_locator"].extend(aliases)
            if strength_label:
                if not _marked_strength(title, strength_label):
                    rejected.append({"doc_id": doc_id, "reason": "file_strength_marker_mismatch"})
                    continue
                evidence["file_strength_marker"] = [fact(doc["document_title"], "requested_title")]
            if not navigation_title or doc_id in self.label_ids or _product_file(title) or constraints or "说明书" in title:
                generics = _generic_evidence(row.get("generic_name", ()))
                generic_items = [item for item in generics if any(
                    name in _name_aliases("generic_name", v) or (navigation_title and _matches_title_name(title, v))
                    for v in _values(item))]
                brand_items = _field(row, "brand_name", lambda v: name in _name_aliases("brand_name", v))
                agreed = _agreed_name(generics)
                navigation = navigation_title or doc_id in (related or {}) or doc_id in self.file_names[name]
                if not agreed or not (generic_items or brand_items):
                    product = _filename_product(title)
                    brand_items = [item for item in row.get("brand_name", ()) if _trusted(item, "brand_name") and any(
                        name in aliases or navigation and product in aliases
                        for v in _values(item) if (aliases := _name_aliases("brand_name", v)))]
                if generic_items or brand_items:
                    evidence["generic_name"] = generic_items or generics
                    if brand_items:
                        evidence["brand_name"] = brand_items
                    if not agreed:
                        matches = _reading_names(generic_items)
                        primary = next((v for v in matches if _name_key(v) in {name, product}),
                                       matches[0] if matches else None)
                        extra = _reading_names(generics, exclude=(primary,) if primary else ())
                        if extra:
                            product_status["identity_notice"] = "正文另出现" + "、".join(f"「{v}」" for v in extra)
                else:
                    has_unsupported_anchor = not row.get("generic_name") and any(
                        item["source"] in {"confirmed_card", "draft_anchor"} and name in _name_aliases("generic_name", item["value"])
                        for item in self.evidence.advisory.get(doc_id, {}).get("generic_name", ()))
                    if not navigation or (has_unsupported_anchor and not navigation_title):
                        rejected.append({"doc_id": doc_id, "reason": "product_unverified_or_conflicting",
                                         "field": "generic_name", "observed": row.get("generic_name", ())})
                        continue
                    evidence["file_locator"] = [fact(doc["document_title"], "file_title_navigation")]
                    evidence.update((related or {}).get(doc_id, {}))
                    actual = next((v for v in _reading_names(i for i in generics if i.get("basis") != "label_title")
                                   if _drug_name_shape(v) and not _name_is_close(v, product, title)), None)
                    if actual:
                        product_status = {"navigation_only": True, "identity_pending": "product_different",
                                          "actual_product": actual}
                    elif names := _reading_names(generics):
                        product_status["identity_notice"] = ("正文药名识别为" + "、".join(f"「{v}」" for v in names)
                                                             + "，与文件名不完全一致，请核对原文")
                    else:
                        product_status["identity_notice"] = _MISSING_PRODUCT_NOTICE
            for field, expected in constraints:
                if field in _ORG_FIELDS:
                    matched = _field(row, field, lambda v: _company_matches(expected, v))
                elif field == "specifications":
                    matched = _field(row, field, lambda v: exact_strength(expected, v))
                elif field == "route":
                    positive = [item for item in row.get(field, ()) if _trusted(item, field)
                                and _route_matches(expected, item["value"])]
                    prohibited = any(_trusted(item, field) and any(
                        _route_matches(v, known["value"]) for v in _values(item) for known in positive)
                        for item in row.get("route_prohibited", ()))
                    matched = [] if prohibited else positive
                elif field == "type":
                    def type_matches(value):
                        m = _ROMAN.search(comparable(value))
                        return bool(m and (m[1] or m[2]) == expected)
                    matched = _field(row, "generic_name", type_matches)
                else:
                    matched = _field(row, field, lambda v: _edition_matches(expected, v))
                if not matched:
                    rejected.append({"doc_id": doc_id, "reason": "qualification_unverified_or_conflicting",
                                     "field": field, "requested": expected,
                                     "observed": row.get("generic_name" if field == "type" else field, ())})
                    break
                evidence[field] = matched
            else:
                parts.append({**version(doc), "field_evidence": evidence, **product_status})
        return parts, rejected

    def _satisfies_exclusion(self, doc_id, name):
        title = title_key(self.documents[doc_id].get("document_title"))
        return name in title or any(_company_matches(name, value)
            for field in _ORG_FIELDS for item in self.evidence.advisory.get(doc_id, {}).get(field, ())
            for value in _values(item))

    def _variant_locator(self, value, candidates):
        """Recognize a file label inside an explicit source-list item."""
        if re.search(rf"{_ROLE}(?:的|为)|规格[:：为]|{ROUTE_TEXT}|{_EDITION.pattern}", value):
            return None
        value = value.removesuffix("版本").removesuffix("版")
        if re.fullmatch(_PAREN, value):
            value = value[1:-1]
        strength = next((m[0] for m in _STRENGTH.finditer(value) if m.end() == len(value)), None)
        if strength:
            value = value[:-len(strength)].rstrip(",-·")
        outer, *inner = re.split(r"[()]", value)
        labels = [part for part in (*inner, outer) if len(part) >= 2]
        for label in labels:
            if any(label in title_key(self.documents[d]["document_title"]) or any(
                    label == comparable(item["value"]) for item in self.file_aliases.get(d, ()))
                    for d in candidates):
                return label, strength
        return None

    def _continued_sources(self, text, references, readable):
        """Attach following source labels to their product without inheriting the first file's qualifiers."""
        overrides, consumed, additions = {}, [], []
        ordered = sorted(references, key=lambda ref: ref[:2])
        for start, end, _, name, _, full in ordered:
            if not name or full:
                continue
            lead = _CLAUSE_END.split(text[:start])[-1]
            following = re.match(rf"(?:{_PAREN})?:([^。;!?]{{3,130}})", text[end:])
            if not following or not re.search(r"备有两(?:种|份|版)|有两(?:份|版)", lead):
                continue
            if (re.search(r"规格|只(?:看|要|选)|仅(?:限|看)", lead + text[end:end + following.start(1)])
                    or re.search(r"(?:比较|对比).{0,12}(?:不同|两(?:种|个))规格", text[end:])):
                continue
            candidates = self._candidate_ids(self.names[name], readable)
            labels = re.split(r"[与和、](?![^()]*\))", following[1])
            locators = [self._variant_locator(label, candidates) for label in labels]
            if len(locators) >= 2 and all(locators):
                overrides[start, end] = locators
                consumed.append((end + following.start(1), end + following.end(1)))
        for cue in _OTHER_SOURCE.finditer(text):
            previous = next((ref for ref in reversed(ordered)
                             if ref[1] <= cue.start() and ref[3] and ref[5] is not None), None)
            if previous is None:
                continue
            name = previous[3]
            candidates = self._candidate_ids(self.names.get(name, ()), readable)
            suffix = re.match(rf"{_PAREN}|[^,。;!?：“”《》]{{2,40}}", text[cue.end():])
            if not suffix:
                continue
            value = suffix[0].split("版本", 1)[0] if not suffix[0].startswith("(") else suffix[0]
            locator = self._variant_locator(value, candidates)
            if locator:
                end = cue.end() + suffix.end()
                overrides[cue.start(), end] = [locator]
                additions.append((cue.start(), end, name, name, candidates, False))
        return overrides, consumed, additions

    def _location(self, text, start, end):
        before = text[max(0, start-60):start]
        after = text[end:end+60]
        match = re.search(rf"({_LOCATION.pattern})[：:]?《?$", before)
        return match[1] if match else (m[0] if (m := _LOCATION.match(after)) else None)

    def match(self, question, readable, *, origin="question"):
        normalized = _name_key(question.replace("\n", "；"))
        if not normalized:
            return []
        syntax, prose = _source_syntax(normalized, self.titles, self.name_pattern)
        readable_ids = list(readable)
        readable_set = set(readable_ids)
        from app.services.agent_composable_delivery_service import _mention_starts_word
        quoted = list(_QUOTE.finditer(normalized))
        established_quotes = {m.span() for m in quoted if title_key(m[1]) in self.titles
                             or any(self.names.get(n[0], set()) & readable_set
                                    for n in _collect_spans(self.name_pattern, m[1]))}
        references = []
        full_spans = []
        exact_title_spans = set()
        composite_scope = []
        regimen_spans = [m.span(m.lastindex) for m in _REGIMEN.finditer(normalized)]
        for m in _COMPOSITE.finditer(normalized):
            subject = m[1].replace("/", "")
            ids = self.composite_titles.get(subject, set()) | self.composite_titles.get(subject + m[2], set())
            if not ids and not re.search(r"复合|联合|组合", m[1]):
                continue
            span = m.span(1)
            full_spans.append(span)
            # Content after the source citation may discuss active ingredients
            # or sub-items. A later explicit source opens a separate scope.
            next_source = _SOURCE_LEAD.search(normalized, m.end())
            composite_scope.append((m.end(), next_source.start() if next_source else len(normalized)))
            references.append((*span, m[1], m[1], self._candidate_ids(ids, readable_ids), True))
        for m in _collect_spans(self.title_pattern, normalized):
            key = m[0]
            if any(a <= m.start() < b for a, b in full_spans + composite_scope):
                continue
            enclosing = next((quote for quote in quoted if quote.start(1) <= m.start() < quote.end(1)), None)
            if enclosing and title_key(enclosing[1]) != key:
                continue
            ids = self._candidate_ids(set(self.titles[key]), readable_ids)
            extension = re.match(r"\.(?:pdf|docx?|md|txt)(?![a-z])", normalized[m.end():])
            # A complete dash-delimited filename is explicit even when the
            # legacy convenience index also treated the whole stem as a name.
            filename_marker = "-" in key and _STRENGTH.fullmatch(key.rsplit("-", 1)[1])
            if not ids or (key in self.names and not enclosing and not extension
                           and not filename_marker and not any(d not in self.label_ids for d in ids)):
                continue
            # If the exact title has a product stem, the same original name
            # still has to be checked against the document in `_evaluate`.
            product_matches = _collect_spans(self.name_pattern, key)
            name = product_matches[0][0] if product_matches else ""
            full_spans.append(m.span())
            if len(ids) == 1:
                exact_title_spans.add(m.span())
            references.append((m.start(), m.end(), key, name, ids, True))
        for m in _collect_spans(self.name_pattern, normalized):
            span = m.span()
            if any(a <= span[0] and span[1] <= b for a,b in full_spans + composite_scope):
                continue
            if re.search(r"[a-z0-9]$", normalized[:span[0]]) and re.match(r"[a-z0-9]", m[0]):
                continue
            if re.search(r"[a-z0-9]$", m[0]) and re.match(r"[a-z0-9]", normalized[span[1]:]):
                continue
            if not _mention_starts_word(normalized, span[0], self.name_prefixes):
                continue
            if any(a <= span[0] < b for a, b in regimen_spans) and any(
                    end <= span[0] and reference_ids for _, end, _, _, reference_ids, _ in references):
                continue
            if m[0] in self.bare_names and any(normalized[m.end():].startswith(form)
                                             for form in INHALATION_SUFFIXES + FORMS):
                # A different, unavailable form must not select the shorter
                # family name just because that stem was indexed.
                form = next(f for f in INHALATION_SUFFIXES + FORMS if normalized[m.end():].startswith(f))
                references.append((m.start(), m.end() + len(form), m[0] + form, m[0], [], False))
                continue
            references.append((*span, m[0], m[0], self._candidate_ids(self.names[m[0]], readable_ids), False))
        for m in quoted:
            if m.span() in established_quotes or any(m.start() <= a < m.end() for a,b in full_spans):
                continue
            prior = any(start < m.start() for start, *_ in references)
            internal = prior and not re.search(r"(?:比较|对比|参照|另一份|另一本|与|以及|和)$", normalized[:m.start()])
            if internal:
                references.append((m.start(), m.end(), m[1], "", [], None))
            else:
                references.append((m.start(), m.end(), m[1], "", [], False))
        references = [(a, b, text, "", [], None) if any(start <= a < end for start, end in prose)
                      else (a, b, text, name, ids, full) for a, b, text, name, ids, full in references]
        variants, consumed, additions = self._continued_sources(syntax, references, readable_ids)
        references = [ref for ref in references if not any(
            a <= ref[0] and ref[1] <= b for a, b in consumed)] + additions
        starts = {0}
        for start, _, _, _, _, full in references:
            if full is None:
                continue
            opening = _INDEPENDENT_SOURCE.search(syntax[:start])
            if not opening:
                continue
            prior_declaration = any(a < opening.start() and full and (
                _OTHER_SOURCE.search(syntax[:a]) or _SOURCE_LEAD.search(syntax[:a]))
                for a, _, _, _, _, full in references)
            if opening[0].startswith("另") or prior_declaration:
                starts.add(opening.start())
        starts = sorted(starts)
        stops = [*starts[1:], len(normalized)]
        scoped = []
        for left, right in zip(starts, stops):
            segment = [(a - left, b - left, *value) for a, b, *value in references if left <= a < right]
            local_variants = {(a - left, b - left) for a, b in variants if left <= a < right}
            scoped.extend((a + left, b + left, *value) for a, b, *value in
                          self._source_operands(syntax[left:right], segment, local_variants))
        references = scoped
        operands = [ref for ref in references if ref[5] is not None]
        quoted_requirements = list(self._quoted_requirements(normalized, syntax, prose))
        # Scope selection words may appear before or after the source operand,
        # outside quoted locations. More than one product needs an owner first.
        qualifications = list(syntax)
        for start, end, *_ in operands:
            qualifications[start:end] = " " * (end - start)
        masked = "".join(qualifications)
        scopes = {ref[0]: (left, right) for left, right in zip(starts, stops) for ref in operands
                  if left <= ref[0] < right}
        qualifiers = {}
        for left, right in zip(starts, stops):
            owners = len({ref[3] or ref[2] for ref in operands if left <= ref[0] < right})
            fields = [(field, value) for pos, (field, value) in quoted_requirements if left <= pos < right]
            choices = _explicit_route_choices(_QUOTE.sub("", masked[left:right]))
            choices.extend((value, False) for field, value in fields if field == "route")
            qualifiers[left] = choices, owners, [(field, value) for field, value in fields if field != "route"]
        results = []
        requests = []
        for start, end, mention, name, candidates, full in sorted(references, key=lambda ref: ref[:2]):
            if full is None:
                results.append({"origin": origin, "text": mention, "reason": "internal_reference"})
                continue
            left, right = scopes[start]
            family = self.families.get(name, set())
            other_spans = [(a - left, b - left) for a, b, _, other, _, explicit in references
                           if (a, b) != (start, end) and explicit is not None and other
                           and left <= a < right
                           and other != name and (not family or other not in family)]
            constraints, orgs, strength_label = self._constraints(normalized[left:right], start - left, end - left, candidates,
                full_title=full, other_spans=other_spans)
            if (start, end) in exact_title_spans and len(references) == 1:
                role = _explicit_role(normalized[:start] + "。" + normalized[end:])
                if role and role[0] not in constraints:
                    constraints.append(role[0])
            if locators := variants.get((start, end)):
                # The labels identify independent files. The header's amount
                # describes the batch; an item carries its own filename marker.
                independent_fields = [item for item in constraints if item[0] != "specifications"]
                requests.extend((start, end, mention, name, candidates, full, independent_fields,
                                 [(company, "file_locator", False)], strength)
                                for company, strength in locators)
                continue
            if full and name:
                edition = _EDITION.search(mention)
                if edition:
                    constraints.append(("edition" if edition[0] == "简化版" else "revision_date", edition[0]))
                if route_name := re.search(rf"\(({ROUTE_TEXT})\)", mention):
                    if not re.search(rf"\({route_name[1]}\)", name):
                        constraints.append(("route", route_name[1]))
            two_types = _TWO_TYPES.match(normalized[end:])
            if two_types:
                for value in two_types.groups():
                    typed = [(field, v) for field, v in constraints if field != "type"] + [("type", value)]
                    requests.append((start, end, mention, name, candidates, full, typed, orgs, strength_label))
            else:
                requests.append((start, end, mention, name, candidates, full, constraints, orgs, strength_label))
        columns = tuple(dict.fromkeys(re.findall(r"(?<![a-z0-9])[a-z]\d{1,2}(?![a-z0-9])", normalized)))
        numbered_table = _NUMBERED_SECTION_TABLE.search(normalized)
        for start, end, mention, name, candidates, full, constraints, orgs, strength_label in requests:
            left, right = scopes[start]
            choices, owners, quoted = qualifiers[left]
            if owners == 1:
                constraints = list(dict.fromkeys([*constraints, *quoted]))
            local_qualification = bool(full or orgs or constraints or choices)
            independent = (start, end) in variants
            if local_qualification and name and not independent and not re.search(r"比较|对比|分别", normalized):
                # When two mentions of the same product qualify one source, bind
                # both restrictions onto one document. Explicit named sources
                # remain independent even when the product is the same.
                peers = [p for p in requests if left <= p[0] < right and p[0] != start and p[3] == name and p[6]
                         and not p[5] and not p[7] and not _SOURCE_LEAD.search(
                             normalized[min(end, p[1]):max(start, p[0])])]
                if not full and not orgs and any(left <= p[0] < right and p[3] == name and (p[5] or p[7]) and p[0] != start
                        and not _SOURCE_LEAD.search(normalized[min(end, p[1]):max(start, p[0])]) for p in requests):
                    continue
                constraints = list(dict.fromkeys([*constraints, *(item for p in peers for item in p[6])]))
            related = self._related_title_candidates(name, candidates, readable_ids) if (
                name and not (local_qualification or strength_label)) else {}
            candidates = self._candidate_ids(set(candidates).union(related), readable_ids)
            if (not local_qualification and "表" in normalized and len(candidates) > 1 and len(columns) >= 2
                    and len({column[0] for column in columns}) == 1 and hasattr(self.evidence, "matching_table_documents")):
                candidates = self.evidence.matching_table_documents(candidates, columns) or candidates
            if (not local_qualification and numbered_table and len(candidates) > 1
                    and hasattr(self.evidence, "matching_numbered_table_documents")):
                candidates = self.evidence.matching_numbered_table_documents(
                    candidates, *numbered_table.groups()) or candidates
            sources = [(company, field) for company, field, negative in orgs if not negative]
            excluded = [company for company, _, negative in orgs if negative]
            if not sources:
                sources = [(None, None)]
            for company, field in sources:
                requirements, clarify_route = _route_requirements(
                    constraints + ([(field, company)] if field in _ORG_FIELDS else []), choices, owners=owners)
                parts, rejected = ([], []) if clarify_route else self._evaluate(candidates, name, requirements,
                    company if field == "file_locator" else None, excluded, navigation_title=full,
                    strength_label=strength_label, related=related)
                if full or field == "file_locator":
                    # A locator may name only one file (identical byte copies can
                    # safely share a navigation result).
                    shas = {part["file_sha256"] for part in parts}
                    if len(parts) > 1 and len(shas) == 1 and None not in shas and "" not in shas:
                        parts = parts[:1]
                    if field == "file_locator" and len(parts) > 1:
                        same_title = len({title_key(self.documents[p["doc_id"]]["document_title"]) for p in parts}) == 1
                        if not same_title and "各自说明书" in normalized and len(requests) > 1:
                            for part in parts:
                                part["navigation_only"] = True
                                part["identity_pending"] = "locator_ambiguous"
                        elif not same_title:
                            rejected.extend({"doc_id": p["doc_id"], "reason": "file_locator_ambiguous"} for p in parts)
                            parts = []
                if (origin == "question" and (start, end) in exact_title_spans and not requirements
                        and not company and not excluded and len(parts) == 1 and len(requests) == 1
                        and _excerpt_request(normalized, (start, end))):
                    self._permit_excerpt(parts[0])
                reason = ("identity_not_found" if not parts else "file_navigation" if
                          all(p.get("navigation_only") for p in parts) else "identity_confirmed")
                labels = [mention, *(v for _, v in requirements), *([strength_label] if strength_label else [])]
                if company and field in _ORG_FIELDS:
                    role = "生产的" if field == "manufacturer" else "持有的"
                    labels = [company + role + mention, *(v for k, v in requirements if k != field)]
                if company and field == "file_locator":
                    labels.append(company)
                results.append({
                    "origin": origin, "text": " · ".join(dict.fromkeys(labels)),
                    "reason": reason, "candidate_document_ids": candidates,
                    "retained_document_ids": [p["doc_id"] for p in parts],
                    "excluded_document_ids": [d for d in candidates if not any(p["doc_id"] == d for p in parts)],
                    "identity_fields_requested": dict(requirements),
                    **({"clarification": clarify_route} if clarify_route else {}),
                    "file_locator_requested": company if field == "file_locator" else None,
                    **({"file_strength_marker_requested": strength_label} if strength_label else {}),
                    "explicit_exclusions": excluded,
                    "field_decisions": rejected,
                    "bindings": parts,
                    **({"question_scope": left} if len(starts) > 1 else {}),
                    "question": self._operand_question(normalized[left:right], start - left, end - left, requirements, orgs,
                                                       separate=len(requests) > 1),
                    "location": self._location(normalized, start, end),
                    "_span": (start, end), "_name": name, "_full": full or independent,
                })
        self._separate_role_versions(results, normalized)
        if origin == "question":
            results.extend(self._near_miss_gaps(syntax, normalized, readable_set))
        return self._remove_restatements(results, normalized)

    def _near_miss_vocabulary(self):
        if not hasattr(self, "_near_miss_cache"):
            vocabulary, display = defaultdict(set), defaultdict(set)
            for family, ids in self.family_documents.items():
                if _CJK_RUN.fullmatch(family) and len(family) in _NEAR_MISS_LENGTHS:
                    vocabulary[family] |= ids
            for title, ids in self.titles.items():
                head = re.split(r"[-_ (.]", title)[0]
                if _CJK_RUN.fullmatch(head) and len(head) in _NEAR_MISS_LENGTHS:
                    vocabulary[head].update(ids)
            for name, ids in vocabulary.items():
                display[name] |= ids
                core = _NEAR_MISS_PREFIX.sub("", name)
                if core != name and len(core) in _NEAR_MISS_LENGTHS:
                    display[core] |= ids
            # A user may drop a trailing character (salt, dosage form) of a
            # library name. Each such stem joins only when no whole name owns
            # it, keeping its own sources; stems are never shortened again.
            stems = defaultdict(set)
            for name, ids in vocabulary.items():
                if len(name) - 1 in _NEAR_MISS_LENGTHS and name[:-1] not in vocabulary:
                    stems[name[:-1]] |= ids
            vocabulary.update(stems)
            known ="\n".join([*self.names, *self.titles])
            self._near_miss_cache = vocabulary, display, known
        return self._near_miss_cache

    def _near_miss_gaps(self, syntax, normalized, readable):
        """Ask back when an unknown word is a library name with two adjacent characters swapped."""
        masked = list(syntax)
        for pattern in (self.name_pattern, self.title_pattern, _QUOTE):
            for m in _collect_spans(pattern, normalized):
                masked[m.start():m.end()] = " " * (m.end() - m.start())
        vocabulary, display, known = self._near_miss_vocabulary()
        records = []
        for hit in near_miss_names("".join(masked), vocabulary, display, known, readable):
            strict_ids = [d for d in self.documents if d in readable and any(
                d in vocabulary[name] for name in hit["strict"])]
            records.append({
                "origin": "question", "text": hit["word"], "reason": "identity_not_found",
                "candidate_document_ids": strict_ids, "retained_document_ids": [],
                "excluded_document_ids": strict_ids, "identity_fields_requested": {},
                "clarification": near_miss_clarification(hit["word"], hit["candidates"]),
                "file_locator_requested": None, "explicit_exclusions": [], "field_decisions": [],
                "bindings": [], "question": hit["word"], "location": None,
            })
        return records

    @staticmethod
    def _separate_role_versions(records, text):
        if not _TWO_VERSIONS.search(text):
            return
        groups = defaultdict(list)
        for record in records:
            roles = record.get("identity_fields_requested", {}).keys() & set(_ORG_FIELDS)
            if roles and "_name" in record:
                groups[record.get("question_scope"), record["_name"]].append(record)
        for group in groups.values():
            ownership = defaultdict(set)
            for record in group:
                role = tuple((field, value) for field, value in record["identity_fields_requested"].items()
                             if field in _ORG_FIELDS)
                for part in record["bindings"]:
                    ownership[part["doc_id"]].add(role)
            shared = {doc_id for doc_id, roles in ownership.items() if len(roles) > 1}
            for record in group:
                if not shared.intersection(record["retained_document_ids"]):
                    continue
                record["bindings"] = [b for b in record["bindings"] if b["doc_id"] not in shared]
                record["retained_document_ids"] = [b["doc_id"] for b in record["bindings"]]
                if not record["bindings"]:
                    record["reason"] = "identity_not_found"
                    record["field_decisions"].append({"reason": "requested_roles_require_distinct_versions"})

    def _source_operands(self, text, references, variants):
        """Prefer actual source operands when the question opens a document scope."""
        ordered = sorted(references, key=lambda ref: ref[:2])
        named = []
        for ref in ordered:
            start, end, _, name, _, full = ref
            if full is None:
                continue
            lead, tail = text[:start], text[end:]
            # A labelled heading/section or a direct “依据 X” selects a
            # source; a medicine inside a quotation or a table does not.
            opening = _ONLY_SOURCE.search(lead) or re.search(r"(?:根据|依据|按照|参照|查阅)(?:该|这份|本品的)?$", lead)
            own_section = re.match(rf"(?:{_PAREN})?(?:说明书|【[^】]+】)", tail)
            if full or (start, end) in variants or opening or own_section:
                named.append(ref)
        # “说明书中 A 与 B 的相互作用” opens one document scope.
        if not named:
            scoped = next((r for r in ordered if r[5] is not None and
                           re.search(r"说明书(?:中|里|上|的)$", text[:r[0]])), None)
            if scoped:
                named.append(scoped)
        if not named and re.search(r"(?:根据|依据|按照|参照)说明书", text):
            regimen = next((r for r in ordered if r[5] is not None and text[r[1]:].startswith("联合")), None)
            if regimen:
                named.append(regimen)
            planned = [r for r in ordered if r[5] is not None and
                       re.search(r"(?:拟|计划|打算)(?:静脉|皮下|肌内|注射|输注|滴注|口服|给|先|用|使用){0,5}$",
                                 text[max(0, r[0] - 20):r[0]])]
            if len(planned) == 1 and re.search(r"正在(?:使用|服用)|目前(?:使用|服用)|原用|已使用",
                                               text[:planned[0][0]]):
                named.extend(planned)
        if not named:
            return ordered
        restricted = next((ref for ref in named if _ONLY_SOURCE.search(text[:ref[0]])), None)
        scope = restricted or named[0]
        suffix = text[scope[1]:]
        content = _IN_DOCUMENT.search(suffix)
        already_inside = re.search(r"说明书(?:中|里|上|的)$", text[:scope[0]])
        edge = scope[1] if already_inside else scope[1] + content.start() if content else len(text)
        kept = []
        last_owner_end = scope[1]
        for ref in ordered:
            start, end, mention, name, _, full = ref
            opening = _ANOTHER_SOURCE.search(text[:start])
            new_source = opening and (not restricted and start < edge or
                                       opening.start() > scope[1] and _CLAUSE_END.search(text[scope[1]:opening.start()]))
            declared_together = (full is not None and last_owner_end <= start < edge
                                 and (_SOURCE_LIST_LINK.fullmatch(text[last_owner_end:start]) or
                                      re.fullmatch(rf"(?:{_PAREN})?(?:说明书)?(?:与|和|及|以及|、)",
                                                   text[last_owner_end:start])))
            declared_variant = not restricted and (start, end) in variants and start < edge
            if ref == scope or new_source or declared_together or declared_variant:
                kept.append(ref)
                last_owner_end = end
            elif start >= edge or restricted:
                kept.append((start, end, mention, "", [], None))
            elif full is None or not scope[5] and any(
                    name and other[3] and self.families.get(name, set()) & self.families.get(other[3], set())
                    for other in named):
                kept.append(ref)
        return kept

    @staticmethod
    def _operand_question(text, start, end, requirements, orgs, *, separate):
        allowed = set(requirements)
        # Keep the question in the source's own sentence when it is a
        # complete subquestion. Shared question tails are applied per operand.
        left = max((m.end() for m in _CLAUSE_END.finditer(text[:start])), default=0)
        stop = _CLAUSE_END.search(text[end:])
        local = text[left:end + stop.start() if stop else len(text)]
        question = local if separate and stop and stop[0] == "?" else text
        for company, field, negative in orgs:
            if negative or field not in _ORG_FIELDS or (field, company) in allowed:
                continue
            role = r"(?:负责)?(?:受托)?生产(?:企业)?" if field == "manufacturer" else r"(?:上市许可)?持有(?:人)?"
            question = re.sub(re.escape(company) + role + r"(?:的|之)?", "", question)
        return question

    def _permit_excerpt(self, part):
        if part.get("identity_pending") in {None, "product_missing"} and all(
                part.get(key) for key in ("doc_id", "parse_run_id", "projection_id", "file_sha256")):
            part.pop("navigation_only", None)
            part["excerpt_only"] = True

    def explicit_file_request(self, question, doc_id, *, force=False, owners=1):
        normalized = _name_key(question)
        syntax, prose = _source_syntax(normalized, self.titles, self.name_pattern)
        quoted = [field for _, field in self._quoted_requirements(normalized, syntax, prose)]
        role_filter = _explicit_role(syntax)
        excerpt = bool(doc_id and _excerpt_request(normalized))
        reference = _SELECTED_FILE_TEXT.search(normalized) if doc_id else None
        if not excerpt and not role_filter and not reference and not force and not quoted:
            return None
        candidates = [doc_id] if doc_id else []
        requirements = [role_filter[0]] if role_filter else []
        if reference and not excerpt:
            clauses, orgs, _ = self._constraints(syntax, *reference.span(), candidates, full_title=True)
            requirements.extend(clauses)
            requirements.extend((field, company) for company, field, negative in orgs if not negative)
            requirements = list(dict.fromkeys(requirements))
        requirements, clarify_route = _route_requirements([*requirements, *quoted], _explicit_route_choices(syntax), owners=owners)
        parts, rejected = ([], []) if clarify_route else self._evaluate(
            candidates, "", requirements, None, [], navigation_title=True)
        if excerpt and parts:
            self._permit_excerpt(parts[0])
        reason = ("identity_not_found" if not parts else "file_navigation" if parts[0].get("navigation_only")
                  else "identity_confirmed")
        return {"origin": "question", "text": role_filter[1] if role_filter else self.documents[doc_id]["document_title"],
                "reason": reason, "candidate_document_ids": candidates,
                "question": normalized,
                "retained_document_ids": [p["doc_id"] for p in parts], "bindings": parts,
                **({"clarification": clarify_route} if clarify_route else {}),
                "identity_fields_requested": dict(requirements), "file_locator_requested": None,
                "field_decisions": rejected}

    def rebind_antecedent(self, question, binding, *, owners=1):
        normalized = _name_key(question)
        text, prose = _source_syntax(normalized, self.titles, self.name_pattern)
        name = re.search(r"(?:本品|该药|这种药|这份说明书|该说明书|本说明书)", text)
        requirements = []
        if name:
            clauses, orgs, _ = self._constraints(text, *name.span(), [binding["doc_id"]], full_title=True)
            requirements.extend(clauses)
            requirements.extend((field, company) for company, field, negative in orgs if not negative)
        requirements.extend(field for _, field in self._quoted_requirements(normalized, text, prose))
        requirements, clarification = _route_requirements(requirements, _explicit_route_choices(text), owners=owners)
        if clarification:
            return None, requirements, [{"field": "route", "clarification": clarification}]
        if not requirements:
            return binding, [], []
        parts, rejected = self._evaluate([binding["doc_id"]], "", requirements, None, [], navigation_title=True)
        new = next((part for part in parts if not part.get("navigation_only")), None)
        return new, requirements, rejected

    def _remove_restatements(self, records, text):
        kept = []
        for record in records:
            if "_span" not in record:
                kept.append(record)
                continue
            start, _ = record["_span"]
            name = record["_name"]
            bare = name in self.bare_names
            families = self.families.get(name, set())
            peers = [r for r in records if r is not record and "_span" in r
                and r.get("question_scope") == record.get("question_scope")
                and ((name and r["_name"] == name)
                    or (bare and families & self.families.get(r["_name"], set())))]
            # A user may describe a product in a scenario, then explicitly name
            # the document to use. Likewise an unconstrained repeat must not
            # widen a preceding qualified mention of the same product.
            leads = [m.start() for m in _SOURCE_LEAD.finditer(text)]
            in_scenario = not record["_full"] and any(start < lead <= r["_span"][0] and (
                r["_full"] or r["file_locator_requested"] or r["identity_fields_requested"])
                for lead in leads for r in peers)
            weak = not (record["_full"] or record["file_locator_requested"] or record["identity_fields_requested"]
                        or record["explicit_exclusions"] or record["location"])
            restrained = any(r["_full"] or r["file_locator_requested"] or r["identity_fields_requested"]
                              or r["explicit_exclusions"] for r in peers)
            if bare and any(r["_name"] not in self.bare_names and r["_name"] != name for r in peers):
                restrained = True
            # Two mentions of the same named document may add a factual
            # requirement, as with a name plus a later explicit edition.
            if in_scenario or (weak and restrained):
                continue
            kept.append({k: v for k, v in record.items() if not k.startswith("_")})
        unique = {}
        for r in kept:
            key = (r["reason"], r["text"], tuple(r.get("retained_document_ids", ())), r.get("location"), r.get("question_scope"))
            unique.setdefault(key, r)
        return list(unique.values())

    @staticmethod
    def quantities(question):
        text = comparable(question)
        return {"administration_event": _EVENT_QUANTITY.findall(text), "package_total": _PACKAGE_QUANTITY.findall(text)}
