"""Document-version attribution for new Source QA requests with named parts."""
from collections import Counter
import json
import re

from app.services.source_qa_contract import (
    CITATION_FORMAT_POLICIES, CITATION_FORMAT_POLICY_V2, UNIT_AWARE_ANSWER_FIDELITY_POLICY,
    _compact_name, annotate_name_violations, name_citation_violations, parse_answer,
)
from app.services.source_qa_identity_evidence import version

POLICY = "source-qa-document-parts/v1"
SYSTEM = (
    '本次按已绑定的资料分项。回答使用 {"kind":"answer","parts":'
    '[{"id":"D1","body":"依据原文的回答[S1]","completeness":"answered"}]}。'
    '每项只回答所列子问，只用所列资料编号下的引用；不要在正文另写资料标题。'
    '用题目给定的数值换算时，说明该数值来自题目；文件名只用于定位。'
    '缺证据的项省略，由程序提示。部分内容有据时用 partial，核不实的细节就地注明。'
    '补查和整表筛选仍用原有 lookup、table 格式。'
)
SELECTION_SYSTEM = ('对于只能选引用的分项，输出 {"id":"D1","citations":["S1"]}，由程序回填完整原文。'
                    '只选择直接回答该子问的引用，否则省略该项。不能从未读到禁令推断允许。')
_ROLE_LABELS = {"manufacturer": "生产", "marketing_authorization_holder": "持有"}
_ROUTE_WORD = r"(?:给药途径|静注|静脉|皮下|肌内|肌注|口服|外用|雾化|吸入)"
_PERMISSION = re.compile(rf"(?:能否|是否(?:可(?:以)?|能|支持|允许)|可不可以)[^。！？!?]{{0,16}}{_ROUTE_WORD}"
                         rf"|(?:可(?:以)?|能){_ROUTE_WORD}[^。！？!?]{{0,10}}(?:吗|么)"
                         rf"|{_ROUTE_WORD}[^。！？!?]{{0,10}}(?:可以吗|可行吗|是否允许)")


def identity(item):
    return tuple(item.get(key) for key in ("doc_id", "parse_run_id", "projection_id"))


def freeze_parts(context, *, version_labels=None):
    requirement = context.get("delivery_requirement") or {}
    from app.services.source_qa_identity_service import POLICY as IDENTITY_POLICY, title_key
    if requirement.get("source_identity_policy") != IDENTITY_POLICY:
        return None
    targets = requirement.get("target_document_ids") or []
    bindings = requirement.get("source_identity_bindings") or []
    gaps = requirement.get("source_identity_gaps") or []
    if not targets and not gaps:
        return None
    docs = {d["source_document_id"]: d for d in context.get("documents", ())}
    by_doc = {}
    for binding in bindings:
        by_doc.setdefault(binding["doc_id"], []).append(binding)
    entries = []
    for doc_id in targets:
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
                question = subquestion["question"]
                for item in blocked:
                    if subquestion["depends_on"].get(item["field"]) != item["value"]:
                        pattern = _dependency_subject(item)
                        if pattern:
                            question = re.sub(pattern, "", question, flags=re.I)
                subquestion = {**subquestion, "question": question}
                if subquestion not in questions:
                    questions.append(subquestion)
            protected = any(g.get("identity_fields_requested") and doc["source_document_id"] in g.get("candidate_document_ids", ())
                            for g in gaps)
            permission = any(_PERMISSION.search(q["question"]) for q in questions)
            roles = list(dict.fromkeys(value + _ROLE_LABELS[field] + "的版本" for q in questions
                                       for field, value in q["depends_on"].items() if field in _ROLE_LABELS))
            parts.append({"id": f"D{len(parts) + 1}", "title": title, **version(doc),
                          **({"subquestions": questions} if questions else {}),
                          **({"selection_only": True} if excerpt or protected or permission else {}),
                          **({"verified_roles": roles} if protected and roles else {}),
                          **({"excerpt_only": True, "product_pending": product_pending} if excerpt else {})})
    return {"policy": POLICY, "parts": parts, "missing": list(dict.fromkeys(missing)),
            **({"clarifications": clarifications} if clarifications else {}),
            **({"unverified_subquestions": [g.get("question", g["text"]) for g in gaps]} if gaps else {}),
            **({"blocked_dependencies": blocked} if blocked else {})}


def visible_ids(messages):
    if not messages:
        return set()
    return {unit["citation"] for unit in json.loads(messages[-1]["content"]).get("sources", ())}


def model_parts(partition, sources, delivered):
    return [{"id": part["id"], "title": part["title"],
             **({"subquestions": part["subquestions"]} if "subquestions" in part else {}),
             **({"mode": "只选已送达的原文引用，由程序回填，不写正文。"} if part.get("selection_only") else
                {"mode": "逐字摘录原文。每行附同一资料的引用，正文只写该引用内连续的原文。"}
                if part.get("excerpt_only") else {}),
             "citations": [ref for ref, unit in sources.items()
                           if ref in delivered and identity(unit) == identity(part)]}
            for part in partition["parts"]]


def parse(raw, frozen, sources, delivered, *, max_citation_range=None):
    from app.services.document_source_json_review_service import json_review_body, _unique_object
    from app.services.source_qa_target_delivery import enabled
    def invalid(_):
        raise ValueError("source_qa_invalid_json_constant")
    value = json.loads(json_review_body(raw), object_pairs_hook=_unique_object, parse_constant=invalid)
    if isinstance(value, dict) and value.get("kind") == "lookup":
        return parse_answer(raw, sources, transport_complete=True)
    if isinstance(value, dict) and value.get("kind") == "table":
        table_part(frozen, sources, delivered, value.get("source"))
        return parse_answer(raw, sources, transport_complete=True)
    if not isinstance(value, dict) or set(value) != {"kind", "parts"} or value["kind"] != "answer" or not isinstance(value["parts"], list):
        raise ValueError("source_qa_parts_shape")
    partition = frozen["source_partitions"]
    parts = {p["id"]: p for p in partition["parts"]}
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
            if set(item) != {"id", "citations"}:
                raise ValueError("source_qa_part_requires_source_selection")
            parsed[part_id] = {"citations": item["citations"]}
            continue
        if not {"id", "body"} <= set(item) <= {"id", "body", "completeness"}:
            raise ValueError("source_qa_part_shape")
        answer = parse_answer(json.dumps({"kind": "answer", "body": item["body"],
                             "completeness": item.get("completeness", "answered")}), scoped,
                             transport_complete=True,
                             normalize_citation_ranges=frozen.get("citation_format_policy") in CITATION_FORMAT_POLICIES,
                             normalize_citation_lists=frozen.get("citation_format_policy") == CITATION_FORMAT_POLICY_V2,
                             normalize_verified_footnotes=enabled(frozen),
                             max_citation_range=max_citation_range)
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


def _render_selection(part, item, sources, delivered):
    refs = item.get("citations")
    if (set(item) != {"citations"} or not isinstance(refs, list) or not 1 <= len(refs) <= 30
            or any(not isinstance(ref, str) or ref not in delivered
                   or identity(sources.get(ref, {})) != identity(part) for ref in refs)
            or len(set(refs)) != len(refs)):
        raise ValueError("source_qa_part_selection_invalid")
    excerpts = [_whole_excerpt(sources[ref]) for ref in refs]
    if not all(excerpts):
        raise ValueError("source_qa_part_complete_excerpt_required")
    if part.get("product_pending"):
        notice = "按指定文件摘录，产品身份待核"
    elif part.get("excerpt_only"):
        notice = "按指定文件摘录"
    else:
        notice = "原文依据"
    lines = [notice, *(_plain_line(role) for role in part.get("verified_roles", ()))]
    for excerpt, ref in zip(excerpts, refs):
        lines.append(re.sub(r"([\\`*_{}\[\]()#+!<>|])", r"\\\1", excerpt) + f"[{ref}]")
    return "\n\n".join(lines), refs


def table_part(frozen, sources, delivered, ref):
    """The model may nominate a seed it actually read from an ordinary bound part."""
    if not isinstance(ref, str) or ref not in delivered or sources.get(ref, {}).get("source_type") != "table_row":
        raise ValueError("source_qa_table_seed_not_delivered")
    part = next((p for p in frozen["source_partitions"]["parts"] if identity(p) == identity(sources[ref])), None)
    if not part or part.get("selection_only") or part.get("excerpt_only"):
        raise ValueError("source_qa_table_seed_outside_part")
    return part


def render_table(frozen, sources, delivered, seed_ref, plan):
    from app.services.document_table_result_service import initial_segments
    part = table_part(frozen, sources, delivered, seed_ref)
    seed = sources[seed_ref]
    table_id = (seed.get("structural_ref") or {}).get("table_id")
    if (not table_id or table_id != plan.get("table_id") or part["parse_run_id"] != plan.get("parse_run_id")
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
    body += "\n\n以上是该表按所列原值条件筛出的全部项目。"
    partition = frozen["source_partitions"]
    missing = list(dict.fromkeys([*partition["missing"], *(p["title"] for p in partition["parts"] if p != part)]))
    sections = ["### " + _plain_line(part["title"]) + "\n\n" + body,
                *("本次在可用资料中未确认 " + _plain_line(title) for title in missing),
                *partition.get("clarifications", ())]
    return {"kind": "answer", "body": "\n\n".join(sections), "source_ids": refs, "table_seed": seed_ref,
            "completeness": "partial" if missing or partition.get("clarifications") else "answered"}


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
        if part.get("selection_only"):
            if not item:
                missing.append(part["title"])
                continue
            body, seen = _render_selection(part, item, sources, delivered)
            sections.append("### " + _plain_line(part["title"]) + "\n\n" + body)
            refs.extend(seen)
            continue
        body = item.get("body", "")
        seen = list(dict.fromkeys(re.findall(r"\[(S[1-9][0-9]*)\]", body)))
        if seen != item.get("source_ids", []) or any(
                ref not in delivered or identity(sources.get(ref, {})) != identity(part) for ref in seen):
            raise ValueError("source_qa_part_citation_outside_document")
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
        # Headings come from the frozen part. Attribution can be proved;
        # an uncited or paraphrased line still needs local human review.
        lines = []
        for original, line in zip(item["body"].strip().splitlines(), body.strip().splitlines()):
            line = re.sub(r"^\s*#{1,6}\s+", "", line)
            line_refs = re.findall(r"\[(S[1-9][0-9]*)\]", original)
            claim = re.sub(r"\[S[1-9][0-9]*\]", "", original)
            claim = _compact_name(claim.strip(" \t*#>-。；;,，"))
            if claim and not any(claim in _compact_name(str(sources[ref].get("text") or ""))
                                 for ref in line_refs):
                line += "（此处依据待核对）"
                partial = True
            lines.append(line)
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
