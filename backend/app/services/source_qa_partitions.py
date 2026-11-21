"""Document-version attribution for new Source QA requests with named parts."""
from collections import Counter
import json
import re

from app.services.source_qa_contract import (
    CITATION_FORMAT_POLICIES, CITATION_FORMAT_POLICY_V2, UNIT_AWARE_ANSWER_FIDELITY_POLICY,
    annotate_name_violations, name_citation_violations, parse_answer,
)
from app.services.source_qa_identity_evidence import version

POLICY = "source-qa-document-parts/v1"
TABLE_FILTER_POLICY = "source-qa-bound-table/v1"
SYSTEM = (
    '本次按已绑定的资料分项。回答使用 {"kind":"answer","parts":'
    '[{"id":"D1","body":"依据原文的回答[S1]","completeness":"answered"}]}，顶层只有 kind 和 parts。'
    '每项只回答所列子问，只用所列资料编号下的引用；不要在正文另写资料标题。'
    '用题目给定的数值换算时，说明该数值来自题目；文件名只用于定位。'
    '缺证据的项省略，由程序提示。部分内容有据时用 partial，核不实的细节就地注明。'
    '补查仍用原有 lookup 格式。'
)
SELECTION_SYSTEM = ('对于只能选引用的分项，输出 {"id":"D1","citations":["S1"]}，由程序回填完整原文。'
                    '只选择直接回答该子问的引用，否则省略该项。不能从未读到禁令推断允许。')
_ROLE_LABELS = {"manufacturer": "生产", "marketing_authorization_holder": "持有"}
_ROUTE_WORD = r"(?:给药途径|静注|静脉|皮下|肌内|肌注|口服|外用|雾化|吸入)"
_PERMISSION = re.compile(rf"(?:可否|能不能|可不可以|能否|是否(?:可(?:以)?|能|支持|允许))[^。！？!?]{{0,16}}{_ROUTE_WORD}"
                         rf"|(?:可(?:以)?|能|适合|允许|支持)[^。！？!?]{{0,16}}?{_ROUTE_WORD}[^。！？!?]{{0,10}}(?:吗|么)"
                         rf"|{_ROUTE_WORD}[^。！？!?]{{0,10}}(?:可以吗|可行吗|是否允许)")
_METHOD = re.compile(r"静脉(?:滴注|注射|输注|给药)?|静注|皮下(?:注射|给药)?|肌内(?:注射)?|肌注|口服|外用|雾化(?:吸入)?|吸入")
_PERMISSION_VERB = r"(?:禁止|不得|不可|不适用于|不用于|仅供|仅限|允许|可采用|可经|可进行)"
_CONDITION_SUBJECT = re.compile(r"^(?:在)?(?:应用|使用|服用|合用)([^，,。；;]{2,28}?)(?:期间|时)$")
_TABLE_NUMBER = re.compile(r"表\s*([0-9]+)(?![0-9])")
_TABLE_TITLE = re.compile(r"《([^》]+(?:表|列表))》|(?:表题|表名|表(?:格)?(?:标题|称为|题为))\s*[:：]?《([^》]+)》")
_TABLE_FILTER_ACTION = re.compile(r"列出|筛选|筛出|逐项列举")
_TABLE_FILTER_ALL = re.compile(r"(?:全部|所有)(?!\s*等级)|完整清单|逐项")
_TABLE_ENUMERATION = re.compile(r"(?:全部|所有)(?:项目|条目|行|给药方案)|完整清单|逐项(?:列出|列举)")
_LIST_ITEM = re.compile(r"^\s*(?:[（(][0-9一二三四五六七八九十]+[）)]|[0-9一二三四五六七八九十]+[、.)）]|[•●-]\s)")
_LIST_INTRO = re.compile(r"下列|以下|[:：]\s*$")
_TABLE_CLARIFICATIONS = {
    "table_result_requested_table_missing": "本次未在该版资料中核实指定的表。请确认表号或表题。",
    "table_result_requested_table_ambiguous": "该版资料中有多张匹配的表。请补充表题或页码。",
}


def identity(item):
    return tuple(item.get(key) for key in ("doc_id", "parse_run_id", "projection_id"))


def freeze_parts(context, *, version_labels=None, question="", resolve_table=None):
    requirement = context.get("delivery_requirement") or {}
    from app.services.source_qa_identity_service import POLICY as IDENTITY_POLICY, title_key
    if requirement.get("source_identity_policy") != IDENTITY_POLICY:
        return None
    targets = requirement.get("target_document_ids") or []
    bindings = requirement.get("source_identity_bindings") or []
    gaps = requirement.get("source_identity_gaps") or []
    if not targets and not gaps:
        return None
    blocked_docs = {d for gap in gaps if gap.get("identity_fields_requested")
                    for d in gap.get("candidate_document_ids", ())}
    docs = {d["source_document_id"]: d for d in context.get("documents", ())}
    by_doc = {}
    for binding in bindings:
        by_doc.setdefault(binding["doc_id"], []).append(binding)
    entries = []
    for doc_id in targets:
        if doc_id in blocked_docs:
            continue
        doc = docs.get(doc_id)
        bound = by_doc.get(doc_id, ())
        current = version(doc) if doc else {}
        if not bound or not current or any(
                any(binding.get(field) != value for field, value in current.items()) for binding in bound):
            raise ValueError("source_qa_part_identity_mismatch")
        if not all(current.values()):
            raise ValueError("source_qa_part_identity_missing")
        entries.append((doc, any(b.get("navigation_only") for b in bound),
                        all(b.get("excerpt_only") for b in bound),
                        any(b.get("identity_pending") == "product_missing" for b in bound),
                        [b["subquestion"] for b in bound if b.get("subquestion")]))
    titles = Counter(title_key(doc["document_title"]) for doc, *_ in entries)
    labels = version_labels or {}
    def label_for(doc):
        return (labels.get(doc["source_document_id"], doc.get("version_label")) or "").strip()
    version_counts = Counter((title_key(doc["document_title"]), label_for(doc)) for doc, *_ in entries)
    counts = Counter()
    parts, missing = [], [str(g["text"]) for g in gaps if not g.get("clarification")]
    clarifications = list(dict.fromkeys(g["clarification"] for g in gaps if g.get("clarification")))
    blocked = []
    for gap in gaps:
        requested = gap.get("identity_fields_requested", {})
        failed = {d.get("field") for d in gap.get("field_decisions", ())} & requested.keys()
        blocked.extend({"field": field, "value": value} for field, value in requested.items()
                       if not failed or field in failed)
    for doc, pending, excerpt, product_pending, subquestions in entries:
        title = doc["document_title"]
        key = title_key(title)
        if titles[key] > 1:
            counts[key] += 1
            label = label_for(doc)
            title += ("（" + label + "）" if label and version_counts[key, label] == 1
                      else f"（资料 {counts[key]}）")
        if pending:
            missing.append(title)
        else:
            questions = []
            for subquestion in subquestions:
                subquestion_text = subquestion["question"]
                for item in blocked:
                    if subquestion["depends_on"].get(item["field"]) != item["value"]:
                        pattern = _dependency_subject(item)
                        if pattern:
                            subquestion_text = re.sub(pattern, "", subquestion_text, flags=re.I)
                subquestion = {**subquestion, "question": subquestion_text}
                if subquestion not in questions:
                    questions.append(subquestion)
            permission = next((q["question"] for q in questions if _PERMISSION.search(q["question"])), None)
            roles = list(dict.fromkeys(value + _ROLE_LABELS[field] + "的版本" for q in questions
                                       for field, value in q["depends_on"].items() if field in _ROLE_LABELS))
            if roles:
                title += "（" + "、".join(roles) + "）"
            subquery = question if len(targets) == 1 else "。".join(q["question"] for q in questions)
            selector = table_selector(subquery)
            table_binding = resolve_table(doc, selector) if selector and resolve_table else None
            if table_binding and table_binding.get("actual_title"):
                title += "（" + table_binding["actual_title"] + "）"
            bound_table = bool(table_binding and table_binding.get("table_ids"))
            filter_required = (selector and not (excerpt or permission) and (
                (_TABLE_FILTER_ACTION.search(subquery) and _TABLE_FILTER_ALL.search(subquery))
                or (bound_table and _TABLE_ENUMERATION.search(subquery))))
            selection_only = bool(excerpt or permission or bound_table and not filter_required)
            parts.append({"id": f"D{len(parts) + 1}", "title": title, **version(doc),
                          **({"subquestions": questions} if questions else {}),
                          **({"selection_only": True, "complete_context": True} if selection_only else {}),
                          **({"permission_question": permission} if permission else {}),
                          **({"table_selector": selector} if selector else {}),
                          **({"table_binding": table_binding} if table_binding is not None else {}),
                          **({"table_filter_required": True} if filter_required else {}),
                          **({"excerpt_only": True, "product_pending": product_pending} if excerpt else {})})
    return {"policy": POLICY, "table_filter_policy": TABLE_FILTER_POLICY,
            "parts": parts, "missing": list(dict.fromkeys(missing)),
            **({"clarifications": clarifications} if clarifications else {}),
            **({"unverified_subquestions": [g.get("question", g["text"]) for g in gaps]} if gaps else {}),
            **({"blocked_dependencies": blocked} if blocked else {})}


def table_selector(question):
    from unicodedata import normalize
    text = normalize("NFKC", question)
    text = re.sub(r"《[^》]+\.(?:pdf|docx?|txt|md)》", "", text, flags=re.I)
    numbers = sorted(set(_TABLE_NUMBER.findall(text)))
    titles = sorted({m[1] or m[2] for m in _TABLE_TITLE.finditer(text)})
    return {"numbers": numbers, "titles": titles} if numbers or titles else {}


def resolve_document_table(conn, doc, selector):
    from app.services.document_ir_repository_service import DocumentIrRepositoryError, load_document_ir_view
    from app.services.document_source_reading_service import DocumentSourceReadingError
    from app.services.document_table_result_service import bind_table
    missing = {"clarification": "table_result_requested_table_missing"}
    try:
        ir = load_document_ir_view(conn, doc["parse_run_id"], shared=True)["document_ir"]
        if (ir.get("ir_hash"), ir.get("parse_run_id"), ir.get("source_file_sha256")) != (
                doc.get("document_ir_hash"), doc["parse_run_id"], doc.get("source_file_sha256")):
            return missing
        root, _, groups, actual_title = bind_table(ir, selector)
        table_ids = groups[root]
        # The original may store a table's immediate explanation as prose,
        # outside the projection's table section (e.g. a note after a scan).
        after_table = {(t["page_no"], t["page_order_index"] + 1) for t in ir["tables"]
                       if t["table_id"] in table_ids and type(t.get("page_order_index")) is int}
        adjacent = [b for b in ir.get("blocks", ()) if (b.get("page_no"), b.get("page_order_index")) in after_table]
        explanations = [b["block_id"] for b in adjacent if re.match(r"\s*(?:表注|说明)[:：]", b.get("text") or "")]
        return {"table_ids": table_ids, **({"actual_title": actual_title} if actual_title else {}),
                **({"explanation_blocks": explanations} if explanations else {})}
    except DocumentIrRepositoryError:
        return missing
    except DocumentSourceReadingError as exc:
        if str(exc) not in _TABLE_CLARIFICATIONS:
            raise
        return {"clarification": str(exc)}


def _bound_table_reference(part, source):
    binding = part.get("table_binding")
    if binding is None or source.get("source_type") != "table_row":
        return True
    return (source.get("structural_ref") or {}).get("table_id") in binding.get("table_ids", ())


def _section_path(source):
    return tuple((source.get("source_identity") or {}).get("section_path_json") or ())


def _table_prose_context(binding, source, row_paths):
    if not row_paths:
        return None
    block = (source.get("paragraph_id") or "").split(":")
    if (source.get("source_type") == "paragraph" and len(block) >= 2 and block[0] == "block"
            and block[1] in binding.get("explanation_blocks", ())):
        return "explanation"
    path = _section_path(source)
    if path and path in row_paths:
        return "section"
    return None


def _model_part_citations(part, sources, delivered):
    eligible = {ref: unit for ref, unit in sources.items()
                if ref in delivered and identity(unit) == identity(part) and _bound_table_reference(part, unit)}
    binding = part.get("table_binding")
    if not part.get("selection_only") or not binding:
        return list(eligible)
    row_paths = {_section_path(unit) for unit in eligible.values() if unit.get("source_type") == "table_row"}
    return [ref for ref, unit in eligible.items() if unit.get("source_type") == "table_row"
            or _table_prose_context(binding, unit, row_paths)]


def visible_ids(messages):
    if not messages:
        return set()
    return {unit["citation"] for unit in json.loads(messages[-1]["content"]).get("sources", ())}


def model_parts(partition, sources, delivered):
    return [{"id": part["id"], "title": part["title"],
             **({"subquestions": part["subquestions"]} if "subquestions" in part else {}),
             **({"table_mode": "请用 table 筛选指定表格。"} if part.get("table_filter_required")
                and partition.get("table_filter_policy") == TABLE_FILTER_POLICY else {}),
             **({"mode": "只选已送达的原文引用，由程序回填，不写正文。"} if part.get("selection_only") else
                {"mode": "逐字摘录原文。每行附同一资料的引用，正文只写该引用内连续的原文。"}
                if part.get("excerpt_only") else {}),
             "citations": _model_part_citations(part, sources, delivered)}
            for part in partition["parts"]]


def _table_part_allowed(part):
    return not (part.get("selection_only") or part.get("excerpt_only"))


def table_available(partition, sources):
    if partition.get("table_filter_policy") != TABLE_FILTER_POLICY:
        return False
    for part in partition["parts"]:
        if _table_part_allowed(part) and (part.get("table_filter_required") or any(
                unit.get("source_type") == "table_row" and identity(unit) == identity(part)
                and _bound_table_reference(part, unit) for unit in sources.values())):
            return True
    return False


class OtherPartCitation(ValueError):
    def __init__(self, owners):
        super().__init__("source_qa_part_citation_other_part")
        self.owners = owners


def _check_other_part_citations(part, parts, refs, sources, delivered):
    owners = {identity(p): p for p in parts if p["id"] != part["id"]}
    grouped = {}
    for ref in refs:
        target = owners.get(identity(sources.get(ref, {}))) if ref in delivered else None
        if target:
            grouped.setdefault((target["id"], target["title"]), []).append(ref)
    if grouped:
        raise OtherPartCitation(grouped)


def parse(raw, frozen, sources, delivered, *, max_citation_range=None):
    from app.services.document_source_json_review_service import json_review_body, _unique_object
    from app.services.source_qa_target_delivery import enabled
    def invalid(_):
        raise ValueError("source_qa_invalid_json_constant")
    value = json.loads(json_review_body(raw), object_pairs_hook=_unique_object, parse_constant=invalid)
    if isinstance(value, dict) and value.get("kind") == "lookup":
        return parse_answer(raw, sources, transport_complete=True)
    if isinstance(value, dict) and value.get("kind") == "table":
        if frozen["source_partitions"].get("table_filter_policy") != TABLE_FILTER_POLICY:
            raise ValueError("source_qa_parts_shape")
        table_part(frozen, sources, delivered, value.get("source"))
        return parse_answer(raw, sources, transport_complete=True)
    if not isinstance(value, dict) or value.get("kind") != "answer":
        raise ValueError("source_qa_parts_shape")
    partition = frozen["source_partitions"]
    parts = {p["id"]: p for p in partition["parts"]}
    if "parts" not in value and "body" in value and set(value) <= {"kind", "body", "completeness"} and len(parts) == 1:
        only_part, = parts.values()
        if not (only_part.get("selection_only") or only_part.get("table_filter_required")):
            value = {"kind": "answer", "parts": [{"id": only_part["id"], **{k: v for k, v in value.items() if k != "kind"}}]}
    if not isinstance(value.get("parts"), list) or set(value) - {"kind", "parts", "completeness"}:
        raise ValueError("source_qa_parts_shape")
    parsed = {}
    for item in value["parts"]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise ValueError("source_qa_part_shape")
        part_id = item["id"].strip()
        if part_id not in parts or part_id in parsed:
            raise ValueError("source_qa_part_unknown_or_duplicate")
        # Use the existing citation syntax, range, page and link checks against
        # this part's delivered, signed source bundle only.
        scoped = {ref: unit for ref, unit in sources.items()
                  if ref in delivered and identity(unit) == identity(parts[part_id])}
        if parts[part_id].get("selection_only"):
            if set(item) - {"id", "citations", "body", "completeness"} or item.get("body", "") != "":
                raise ValueError("source_qa_part_requires_source_selection")
            if item.get("completeness") == "insufficient":
                parsed[part_id] = {}
                continue
            if "citations" not in item:
                raise ValueError("source_qa_part_requires_source_selection")
            parsed[part_id] = {"citations": item["citations"]}
            continue
        if not {"id", "body"} <= set(item) <= {"id", "body", "completeness"}:
            raise ValueError("source_qa_part_shape")
        raw_answer = json.dumps({"kind": "answer", "body": item["body"],
                                 "completeness": item.get("completeness", "answered")})
        options = dict(transport_complete=True,
                       normalize_citation_ranges=frozen.get("citation_format_policy") in CITATION_FORMAT_POLICIES,
                       normalize_citation_lists=frozen.get("citation_format_policy") == CITATION_FORMAT_POLICY_V2,
                       normalize_verified_footnotes=enabled(frozen), max_citation_range=max_citation_range)
        try:
            answer = parse_answer(raw_answer, scoped, **options)
        except ValueError as exc:
            if str(exc) == "source_qa_unknown_citation":
                try:
                    observed = parse_answer(raw_answer, {ref: sources[ref] for ref in delivered if ref in sources}, **options)
                except ValueError:
                    raise exc from None
                _check_other_part_citations(parts[part_id], parts.values(), observed["source_ids"], sources, delivered)
            raise
        parsed[part_id] = answer
    return render(frozen, sources, delivered, parsed)


def _plain_line(text):
    return re.sub(r"([\\`*_{}\[\]()#+!<>|])", r"\\\1", " ".join(text.split()))


def _whole_excerpt(unit):
    if unit.get("source_type") == "table_row":
        binding = (unit.get("structural_ref") or {}).get("table_context_binding") or {}
        if binding.get("relation_status") == "row_key_conflict":
            return None
        display = binding.get("display") or {}
        cells = (display.get("target_row") or {}).get("cells") or []
        if not cells or any(not cell.get("label") for cell in cells):
            return None
        row = "；".join(f'{cell["label"]}：{cell.get("value", "")}' for cell in cells)
        notes = display.get("linked_footnotes", [])
        if "texts" in (unit.get("_target_table_notes") or {}):
            notes = [note for note in notes if note in unit["_target_table_notes"].get("texts", ())]
        return "\n".join([row, *notes])
    from app.services.document_source_reading_service import sentence_complete
    text = (unit.get("text") or "").strip()
    if not text or unit.get("source_type") not in {None, "paragraph", "heading"}:
        return None
    if (unit.get("source_identity", {}).get("complete_excerpt_window") is not True
            or unit.get("reading_status") == "group_not_fully_read"):
        return None
    return text if sentence_complete(text) or re.match(r"^(?:【[^】]+】\s*|[^：:\n]{1,24}[:：]\s*)\S", text) else None


def _context_excerpt(ref, sources, delivered):
    from app.services.document_source_reading_service import sentence_complete
    unit = sources[ref]
    if unit.get("source_type") == "table_row":
        display = (unit.get("structural_ref", {}).get("table_context_binding") or {}).get("display", {})
        required = set(display.get("linked_footnotes", ())) | set(display.get("whole_table_footnotes", ()))
        if not required <= set((unit.get("_target_table_notes") or {}).get("texts", ())):
            return None, []
        return _whole_excerpt(unit), [ref]
    text = _whole_excerpt(unit)
    order = unit.get("source_identity", {}).get("excerpt_order")
    if not text or type(order) is not int or order < 0:
        return None, []
    same = {s.get("source_identity", {}).get("excerpt_order"): (alias, s) for alias, s in sources.items()
            if alias in delivered and identity(s) == identity(unit)}
    path = unit["source_identity"].get("section_path_json") or []
    heading = None
    preceding_units = []
    # A complete sentence can still be an item governed by an earlier intro.
    # Walk exact, delivered neighbours until the section's left boundary.
    while order > 0:
        preceding = same.get(order - 1)
        if preceding is None:
            return None, []
        alias, prior = preceding
        prior_identity = prior.get("source_identity") or {}
        if (prior_identity.get("section_path_json") or []) != path:
            break
        if prior_identity.get("complete_excerpt_window") is not True:
            return None, []
        previous = (prior.get("text") or "").strip()
        if not previous:
            return None, []
        if prior.get("source_type") == "heading":
            heading = (alias, previous)
            break
        preceding_units.append((alias, previous))
        order -= 1
    if path and heading is None:
        return None, []
    take = 0
    for take, (_, previous) in enumerate(preceding_units, 1):
        if sentence_complete(previous) and not _LIST_ITEM.match(previous):
            break
    take = max([take, *(index for index, (_, previous) in enumerate(preceding_units, 1) if _LIST_INTRO.search(previous))])
    selected = [*([heading] if heading else []), *reversed(preceding_units[:take]), (ref, text)]
    if len(selected) > 30:
        return None, []
    return "\n".join(value for _, value in selected), [alias for alias, _ in selected]


def _supports_permission(question, text):
    from app.services.source_qa_identity_evidence import original_fields
    clause = _PERMISSION.search(question)
    methods = [m[0] for m in _METHOD.finditer(question) if clause and clause.start() <= m.start() < clause.end()]
    if not methods:
        methods = _METHOD.findall(question)
    def method_key(term):
        return {"静注": "静脉注射", "肌注": "肌内注射", "皮下给药": "皮下"}.get(term, term)
    requested = {method_key(value) for value in methods}
    def matches(value):
        key = method_key(value)
        return key in requested or "静脉给药" in requested and key in {"静脉注射", "静脉给药"} or (
            "皮下" in requested and key == "皮下注射")
    standalone = clause and re.fullmatch(r"(?:请问)?(?:根据|依据|据)?(?:《[^》]+》|[^，,。!?]{0,40}说明书)?"
                                          r"[,，]?(?:判断)?", question[:clause.start()])
    for statement in re.split(r"(?<=[。；;！？!?])", text):
        for match in re.finditer(rf"{_PERMISSION_VERB}\s*({_METHOD.pattern})", statement):
            if not matches(match[1]):
                continue
            condition = re.sub(r"【[^】]+】|\s+|^本品$", "", statement[:match.start()]).strip("，,、")
            if condition:
                subject = _CONDITION_SUBJECT.fullmatch(condition)
                if subject and subject[1] in question:
                    return True
            elif standalone:
                return True
    return bool(standalone and any(field == "route" and matches(value) for field, value, *_ in original_fields(text)))


def _render_selection(part, parts, item, sources, delivered):
    refs = item.get("citations")
    if (set(item) != {"citations"} or not isinstance(refs, list) or not 1 <= len(refs) <= 30
            or any(not isinstance(ref, str) or ref not in delivered or ref not in sources for ref in refs)
            or len(set(refs)) != len(refs)):
        raise ValueError("source_qa_part_selection_invalid")
    _check_other_part_citations(part, parts, refs, sources, delivered)
    if any(identity(sources[ref]) != identity(part) for ref in refs):
        raise ValueError("source_qa_part_selection_invalid")
    if any(not _bound_table_reference(part, sources[ref]) for ref in refs):
        raise ValueError("source_qa_part_citation_outside_requested_table")
    discarded = False
    if binding := part.get("table_binding"):
        row_paths = {_section_path(sources[ref])
                     for ref in refs if sources[ref].get("source_type") == "table_row"}
        material = []
        for ref in refs:
            unit = sources[ref]
            if unit.get("source_type") == "table_row":
                material.append(_context_excerpt(ref, sources, delivered))
                continue
            context = _table_prose_context(binding, unit, row_paths)
            if context == "explanation":
                text, aliases = _whole_excerpt(unit), [ref]
            elif context == "section":
                text, aliases = _context_excerpt(ref, sources, delivered)
            else:
                discarded = True
                continue
            if text:
                material.append((text, aliases))
            else:
                discarded = True
    else:
        material = [_context_excerpt(ref, sources, delivered) if part.get("complete_context")
                    else (_whole_excerpt(sources[ref]), [ref]) for ref in refs]
    if not material:
        return None, [], discarded
    if not all(text for text, _ in material):
        if part.get("complete_context"):
            return None, [], discarded
        raise ValueError("source_qa_part_complete_excerpt_required")
    if part.get("permission_question") and not all(_supports_permission(part["permission_question"], text)
                                                   for text, _ in material):
        return None, [], discarded
    if part.get("product_pending"):
        notice = "按指定文件摘录，产品身份待核"
    elif part.get("excerpt_only"):
        notice = "按指定文件摘录"
    else:
        notice = "原文依据"
    lines = [notice, *(_plain_line(role) for role in part.get("verified_roles", ()))]
    for excerpt, aliases in material:
        lines.append(re.sub(r"([\\`*_{}\[\]()#+!<>|])", r"\\\1", excerpt) + "".join(f"[{s}]" for s in aliases))
    return "\n\n".join(lines), list(dict.fromkeys(s for _, aliases in material for s in aliases)), discarded


def table_part(frozen, sources, delivered, ref):
    """The model may nominate a seed it actually read from an ordinary bound part."""
    if frozen["source_partitions"].get("table_filter_policy") != TABLE_FILTER_POLICY:
        raise ValueError("source_qa_parts_shape")
    if not isinstance(ref, str) or ref not in delivered or sources.get(ref, {}).get("source_type") != "table_row":
        raise ValueError("source_qa_table_seed_not_delivered")
    part = next((p for p in frozen["source_partitions"]["parts"] if identity(p) == identity(sources[ref])), None)
    if not part:
        raise ValueError("source_qa_table_seed_outside_part")
    if not _bound_table_reference(part, sources[ref]) and not part["table_binding"].get("clarification"):
        raise ValueError("source_qa_table_seed_outside_requested_table")
    if not _table_part_allowed(part):
        raise ValueError("source_qa_table_seed_outside_part")
    return part


def render_table(frozen, sources, delivered, seed_ref, plan):
    from app.services.document_table_result_service import initial_segments
    part = table_part(frozen, sources, delivered, seed_ref)
    binding = part.get("table_binding", {})
    clarification = _TABLE_CLARIFICATIONS.get(binding.get("clarification") or plan.get("clarification"))
    if clarification:
        return {"kind": "answer", "body": "### " + _plain_line(part["title"]) + "\n\n" + clarification,
                "source_ids": [], "table_seed": seed_ref, "completeness": "insufficient"}
    seed = sources[seed_ref]
    table_id = (seed.get("structural_ref") or {}).get("table_id")
    group = plan.get("table_group_ids") or []
    if (not table_id or table_id != plan.get("table_id") or table_id not in group
            or "table_ids" in binding and group != binding["table_ids"]
            or part["parse_run_id"] != plan.get("parse_run_id")
            or part["projection_id"] != plan.get("projection_id")
            or seed.get("candidate_id") != (plan.get("selection") or {}).get("unit_ref")):
        raise ValueError("source_qa_table_readback_identity")
    members = [c["chunk_id"] for c in plan["chunks"]]
    by_chunk = {unit["chunk_id"]: (ref, unit) for ref, unit in sources.items()
                if identity(unit) == identity(part) and unit.get("source_type") == "table_row"
                and (unit.get("structural_ref") or {}).get("table_id") == table_id}
    if (seed["chunk_id"] not in members or plan.get("delivered_chunk_ids") != members
            or len(set(members)) != len(members) or any(chunk not in by_chunk for chunk in members)):
        raise ValueError("source_qa_table_readback_members")
    units = [by_chunk[chunk][1] for chunk in members]
    aliases = {unit["candidate_id"]: by_chunk[unit["chunk_id"]][0] for unit in units}
    segments = initial_segments(plan, units)
    refs = list(dict.fromkeys(aliases[r] for s in segments for r in s["evidence_refs"]))
    body = "\n\n".join(s["text"] + " " + "".join("[" + aliases[r] + "]" for r in s["evidence_refs"]) for s in segments)
    partial_table = len(group) > 1
    if partial_table:
        pages = "、".join(map(str, plan.get("physical_pages", ())))
        visible_scope = f"第 {pages} 页" if pages else "该引用所在页"
        body += f"\n\n本次只筛了{visible_scope}的表格部分，整组续表尚未读全。"
    else:
        body += "\n\n以上是该表按所列原值条件筛出的全部项目。"
    partition = frozen["source_partitions"]
    missing = list(dict.fromkeys([*partition["missing"], *(p["title"] for p in partition["parts"] if p != part)]))
    sections = ["### " + _plain_line(part["title"]) + "\n\n" + body,
                *("本次在可用资料中未确认 " + _plain_line(title) for title in missing),
                *partition.get("clarifications", ())]
    return {"kind": "answer", "body": "\n\n".join(sections), "source_ids": refs, "table_seed": seed_ref,
            "completeness": "partial" if partial_table or missing or partition.get("clarifications") else "answered"}


def _literal_excerpt(unit, quote):
    if unit.get("source_type") != "table_row":
        return quote in str(unit.get("text") or "")
    binding = (unit.get("structural_ref") or {}).get("table_context_binding") or {}
    if binding.get("relation_status") == "row_key_conflict":
        return False
    row = (binding.get("display") or {}).get("target_row") or {}
    return any(quote in str(cell.get("value") or "") for cell in row.get("cells", ()))


def _dependency_subject(item):
    role = {
        "manufacturer": r"(?:负责)?(?:受托)?生产(?:企业|厂家)?",
        "marketing_authorization_holder": r"(?:上市许可)?持有(?:人)?",
    }.get(item["field"])
    value = re.escape(str(item["value"]))
    if role:
        return value + r"(?:有限公司|股份有限公司|药业|制药|公司)*\s*" + role + r"(?:的|之)?"
    if item["field"] in {"route", "edition", "type", "revision_date"}:
        return value + r"(?:版|型|制剂|的产品)"
    if item["field"] == "specifications":
        return rf"(?:规格(?:为|是|[:：])?{value}|{value}(?:规格|制剂|版))"
    return None


def _check_dependencies(partition, part, body):
    from app.services.source_qa_identity_service import comparable
    body = comparable(re.sub(r"\[S[1-9][0-9]*\]|[*_`]", "", body))
    for item in partition.get("blocked_dependencies", ()):
        if any(q["depends_on"].get(item["field"]) == item["value"] for q in part.get("subquestions", ())):
            continue
        pattern = _dependency_subject(item)
        role_subject = {"manufacturer": r"(?:生产|受托生产)的(?:产品|药品)",
                        "marketing_authorization_holder": r"(?:持有|上市许可持有)的(?:产品|药品)"}.get(item["field"])
        if pattern and re.search(pattern, body, re.I) or role_subject and re.search(role_subject, body):
            raise ValueError("source_qa_part_dependency_unverified")


def render(frozen, sources, delivered, parsed):
    partition = frozen["source_partitions"]
    if set(parsed) - {p["id"] for p in partition["parts"]}:
        raise ValueError("source_qa_part_unknown_or_duplicate")
    sections, refs, notices = [], [], []
    missing = list(partition["missing"])
    partial = False
    for part in partition["parts"]:
        item = parsed.get(part["id"]) or {}
        binding = part.get("table_binding")
        if binding and binding.get("clarification"):
            sections.append("### " + _plain_line(part["title"]) + "\n\n" + _TABLE_CLARIFICATIONS[binding["clarification"]])
            partial = True
            continue
        if item and part.get("table_filter_required") and partition.get("table_filter_policy") == TABLE_FILTER_POLICY:
            raise ValueError("source_qa_part_requires_table_filter")
        if part.get("selection_only"):
            if not item:
                missing.append(part["title"])
                continue
            body, seen, discarded = _render_selection(part, partition["parts"], item, sources, delivered)
            if body is None:
                missing.append(part["title"])
                continue
            sections.append("### " + _plain_line(part["title"]) + "\n\n" + body)
            refs.extend(seen)
            partial |= discarded
            continue
        body = item.get("body", "")
        seen = list(dict.fromkeys(re.findall(r"\[(S[1-9][0-9]*)\]", body)))
        if seen != item.get("source_ids", []) or any(
                ref not in delivered or identity(sources.get(ref, {})) != identity(part) for ref in seen):
            raise ValueError("source_qa_part_citation_outside_document")
        if any(not _bound_table_reference(part, sources[ref]) for ref in seen):
            raise ValueError("source_qa_part_citation_outside_requested_table")
        if not seen or item.get("completeness") == "insufficient":
            missing.append(part["title"])
            continue
        _check_dependencies(partition, part, body)
        if part.get("excerpt_only"):
            for line in body.splitlines():
                if not line.strip():
                    continue
                refs_on_line = re.findall(r"\[(S[1-9][0-9]*)\]", line)
                quote = re.sub(r"\[S[1-9][0-9]*\]", "", line).strip().strip("「」“”")
                if not quote or not any(_literal_excerpt(sources[ref], quote) for ref in refs_on_line):
                    raise ValueError("source_qa_excerpt_not_verbatim")
            notice = "按指定文件摘录，产品身份待核" if part["product_pending"] else "按指定文件摘录"
            sections.append("### " + _plain_line(part["title"]) + "\n\n" + notice + "\n\n" + body)
            refs.extend(seen)
            partial |= item.get("completeness") == "partial"
            continue
        partial |= item.get("completeness") == "partial"
        # Deliberately preserve stated uncertainty and flag locally when an
        # identifier lacks literal support in the cited text.
        violations = name_citation_violations(body, frozen["question"], sources,
            exclude_issued_source_ids=True,
            exclude_measurements=frozen.get("answer_fidelity_policy") == UNIT_AWARE_ANSWER_FIDELITY_POLICY)
        if violations:
            body = annotate_name_violations(body, violations)
            notices.extend({"name": v["name"], "refs": v["refs"]} for v in violations)
        # Only the host can supply a part heading.
        lines = [re.sub(r"^\s*#{1,6}\s+", "", line) for line in body.strip().splitlines()]
        sections.append("### " + _plain_line(part["title"]) + "\n\n" + "\n".join(lines))
        refs.extend(seen)
    sections.extend("本次在可用资料中未确认 " + _plain_line(title) for title in dict.fromkeys(missing))
    sections.extend(partition.get("clarifications", ()))
    body = "\n\n".join(sections)
    if len(body.encode()) > 24000:
        raise ValueError("source_qa_answer_size")
    return {"kind": "answer", "body": body,
            "completeness": "partial" if refs and (missing or partial or partition.get("clarifications"))
            else "answered" if refs else "insufficient",
            "source_ids": list(dict.fromkeys(refs)), "partition_answers": parsed,
            **({"name_citation_violations": notices} if notices else {})}
