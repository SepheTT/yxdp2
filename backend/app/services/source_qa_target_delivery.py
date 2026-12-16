"""Plan evidence delivery for already-bound ordinary Source QA documents."""
from collections import defaultdict
from copy import deepcopy
from itertools import zip_longest
import json
import re
import unicodedata

from app.core.database import fetch_one
from app.retrieval.query_priority_terms import select_lexical_query_facets
from app.services import document_retrieval_gateway as gateway
from app.services import document_source_reading_service as reading
from app.services.document_ir_repository_service import load_document_ir_view
from app.services.document_retrieval_projection_service import row_cell_ids_with_merged_origins
from app.services.document_retrieval_projection_repository_service import load_retrieval_projection
from app.services.document_section_attribution_service import freeze_requirements
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.source_qa_contract import TARGET_DELIVERY_POLICY, table_context_label

INSTRUCTIONS = (
    "reading_scope 分别记录每份资料的全文、片段或未读；仅标整节已读的章节可以描述完整读取。"
    "未读到的内容不能据此认定原文没有。表注、表题有自己的 S 编号时只引用它本身的原文；"
    "归属未核实的表注不是任何一行的依据。"
)
_NOTE = re.compile(r"^\s*(?:注[:：]\s*)?(?:\$?\^\{([A-Za-z*†‡①-⑳])\}\$?|([A-Za-z*†‡①-⑳])(?![A-Za-z]))")
_MORE_NOTE = re.compile(r"\^\{[a-zA-Z*†‡①-⑳]\}|(?:[。；;\n]|\d)[a-zA-Z](?=\s|[\u3400-\u9fff])")
_TABLE = re.compile(r"表\s*([0-9]+)(?![0-9])")


def enabled(frozen):
    return frozen.get("target_delivery_policy") == TARGET_DELIVERY_POLICY and not frozen.get("patient_record_context")


def linked_note_markers(notes, cell_text):
    """Only a unique, unambiguous index for a marker actually on the raw row."""
    by_marker = defaultdict(list)
    fused = set()
    for index, note in enumerate(notes, 1):
        match = _NOTE.match(note)
        if match:
            marker = match.group(1) or match.group(2)
            by_marker[marker].append(index)
            if _MORE_NOTE.search(note[match.end():]):
                fused.add(marker)
    return {indices[0]: marker for marker, indices in by_marker.items() if len(indices) == 1
            and marker not in fused
            and any(re.search(rf"(?<![a-zA-Z]){re.escape(marker)}(?![a-zA-Z0-9])", text)
                    for text in cell_text)}


def _table_targets(ir, question):
    requested = set(_TABLE.findall(unicodedata.normalize("NFKC", question)))
    return {table["table_id"] for table in ir.get("tables", [])
            if requested.intersection(_TABLE.findall(" ".join(table.get("caption") or [])))}


def _table_footnotes(unit, tables, rows, cells):
    structure = unit.get("structural_ref") or {}
    table_id = structure.get("table_id")
    table = tables.get(table_id)
    row = rows.get((table_id, structure.get("row_id")))
    if not table or not row:
        return {}
    notes = table.get("footnote") or []
    cell_text = [str(cells.get((table_id, cell), {}).get("text") or "") for cell in row.get("cell_ids", [])]
    bound = linked_note_markers(notes, cell_text)
    row_cells = set(row_cell_ids_with_merged_origins(table, row))
    for index, note in (table.get("reviewed_table_notes") or {}).items():
        index = int(index)
        bound.pop(index, None)
        if note.get("marker") and row_cells.intersection(note.get("cell_ids") or []):
            bound[index] = note["marker"]
    # Reuse the hosted row's own original indices; a textual lookalike cannot
    # enlarge what the signed row represents.
    binding = structure.get("table_context_binding") or {}
    if binding.get("relation_status") == "row_key_conflict":
        return {}
    display = binding.get("display") or {}
    values = dict(zip(binding.get("linked_footnote_indices") or [], display.get("linked_footnotes") or []))
    result = {i: marker for i, marker in bound.items() if i in values}
    unit["_target_table_notes"] = {"markers": list(result.values()), "texts": [values[i] for i in result]}
    return result


def restrict_table_notes(visible, source):
    if "table_semantics" not in visible:
        return
    texts = (source.get("_target_table_notes") or {}).get("texts", [])
    for field in ("table_semantics", "_table_model_view"):
        if field not in visible:
            continue
        view = deepcopy(visible[field])
        display = view.get("display") or {}
        display["linked_footnotes"] = [text for text in display.get("linked_footnotes", []) if text in texts]
        display.pop("whole_table_footnotes", None)
        visible[field] = view
    # The immutable signed row retains the original text and audit hash. The
    # model reads its notes only via same-row bindings or unbound context.
    visible["text"] = re.split(
        r"\n(?:本行标记关联表注|整表原文限制[^\n：]*|表注)[:：]", visible.get("text", ""), maxsplit=1)[0]


def delivered_notes(sources, payload):
    """Only notes in the actual row view qualify for citation normalization."""
    tables = payload.get("tables", [])
    result = {}
    for source in payload["sources"]:
        ref = source["citation"]
        proof = sources[ref].get("_target_table_notes") or {}
        table_no = source.get("table")
        notes = tables[table_no - 1]["notes"] if table_no else []
        visible = {notes[i - 1] for i in source.get("linked_footnotes", [])}
        result[ref] = [marker for marker, value in zip(proof.get("markers", []), proof.get("texts", []))
                       if value in visible]
    return result


def _query_anchors(raw, question):
    """Anchor every question clause against the exact local projection."""
    groups = []
    clauses = re.split(r"[，,。；;？、\n]|[：:](?=[\u3400-\u9fff])", question)
    # The existing lexical facet limit can leave the other end of a long
    # clause with no anchor. Keep both ends eligible before opening extras.
    ends = []
    for clause in clauses:
        plain = re.sub(r"\([^()]*\)|（[^（）]*）", "", clause)
        if len(plain) > 14:
            ends.extend((plain[:12], plain[-12:]))
    for clause in dict.fromkeys([*re.findall(r"【([^】\n]+)】", question), *clauses, *ends]):
        facets = tuple(t for t in select_lexical_query_facets(clause) if len(t) > 1)
        if not facets:
            continue
        scored = [(gateway._candidate_query_signal(facets, row), key) for key, row in raw.items()
                  if row["source_ref"].get("unit_kind") in {"block", "table_row"}]
        found = [key for score, key in sorted(scored, key=lambda item: item[0], reverse=True)[:3] if score[0]]
        if found and found not in groups:
            groups.append(found)
    return groups


def _read_inventory(conn, doc, auth, sections, question, allowed, check, max_units):
    _, exact = reading._resolve_bound_canonical_scope(conn, context=doc, authorization_context=auth)
    record = fetch_one(conn, "SELECT * FROM document_retrieval_projections WHERE projection_id=%s",
                       (exact.active_projection_id,))
    if not record or (record.get("source_document_id"), record.get("parse_run_id"), record.get("status")) != (
            exact.doc_id, exact.active_parse_run_id, "active"):
        raise reading.DocumentSourceReadingError("reading_version_changed")
    loaded = load_document_ir_view(conn, exact.active_parse_run_id, shared=True)
    ir = loaded["document_ir"]
    if (loaded["source_document_id"], ir.get("ir_hash"), ir.get("source_file_sha256")) != (
            exact.doc_id, doc.get("document_ir_hash"), doc.get("source_file_sha256")):
        raise reading.DocumentSourceReadingError("reading_source_identity_changed")
    projection = load_retrieval_projection(record, document_ir=ir)
    raw = {r["chunk_id"]: r for r in projection["chunks"]}
    full = len(raw) <= max_units
    availability = reading.read_bound_projection_availability(conn, context=doc, authorization_context=auth)
    exact_inventory = (availability["projected_unit_count"] == len(raw)
                       and not availability["excluded_page_numbers"])
    table_targets = _table_targets(ir, question)
    members = {m["chunk_id"] for s in sections for m in s["members"]}
    anchors = _query_anchors(raw, question)
    ranked_ids = list(dict.fromkeys(key for group in anchors for key in group))
    positions = {key: i for i, key in enumerate(raw)}
    nearby = {positions[key] + offset for key in ranked_ids if key in positions for offset in range(-2, 5)}
    candidate_tables = {raw[k]["source_ref"].get("table_id") for k in ranked_ids if k in raw}
    anchor_paths = {tuple(raw[k].get("section_path_json") or []) for k in ranked_ids if k in raw}
    anchor_paths.discard(())
    normalized_question = gateway._normalize_source_title(question)
    named_paths = set()
    areas = defaultdict(list)
    for key, row in raw.items():
        path = tuple(row.get("section_path_json") or [])
        if path:
            label = re.sub(r"^\s*\d+(?:\.\d+)*[.、)）]?\s*", "", path[-1])
            label = gateway._normalize_source_title(label)
            if len(label) >= 2 and label in normalized_question:
                named_paths.add(path)
        if path in anchor_paths or path in named_paths:
            areas[path].append(key)
    edges = list(raw)[:3] + list(raw)[-24:]
    # A long projection still exposes known named sections, table operands
    # and ranked anchors; it never widens to different versions.
    # Keep local context bounded when a document exceeds the full-read limit.
    fragments = {key for key in raw if positions[key] in nearby} | set(edges)
    fragments.update(key for path in named_paths for key in areas[path])
    wanted = [key for key, row in raw.items() if full or key in members or key in fragments
              or row["source_ref"].get("table_id") in table_targets
              or (row["source_ref"].get("unit_kind") == "table_footnote"
                  and row["source_ref"].get("table_id") in candidate_tables)]
    units, contexts, missing, linked = {}, {}, set(), defaultdict(set)
    tables = {t["table_id"]:t for t in ir.get("tables", [])}
    table_rows = {(r["table_id"],r["row_id"]):r for r in ir.get("table_rows", [])}
    cells = {(c["table_id"],c["cell_id"]):c for c in ir.get("table_cells", [])}
    for offset in range(0, len(wanted), 64):
        check()
        ids = wanted[offset:offset + 64]
        opened = {r["chunk_id"]: r for r in gateway.fetch_evidence(conn, exact_chunk_ids=ids, exact_evidence_scope=exact)}
        for key in ids:
            row = opened.get(key)
            if row is None:
                missing.add(key)
                continue
            ref = row["source_ref"]
            if isinstance(ref, str):
                ref = json.loads(ref)
            anchor = raw[key]
            if ((row["doc_id"], row["parse_run_id"], row["projection_id"])
                    != (exact.doc_id, exact.active_parse_run_id, exact.active_projection_id)
                    or ref != anchor["source_ref"] or any(row.get(k) != anchor.get(k) for k in
                        ("source_unit_id", "paragraph_id", "page_no", "evidence_text_hash", "evidence_text"))):
                raise reading.DocumentSourceReadingError("target_delivery_projection_changed")
            kind = ref.get("unit_kind")
            if row["source_unit_type"] not in allowed:
                if kind in {"table_footnote", "table_caption"}:
                    contexts[key] = {"reference": key, "text": row["evidence_text"],
                                     "page_no": row["page_no"], "table_id": ref.get("table_id"),
                                     "kind": kind, "citable": False}
                    if kind == "table_footnote":
                        contexts[key]["relationship"] = "关系未核实"
                        contexts[key]["note_index"] = ref.get("footnote_index")
                        caption = tables.get(ref.get("table_id"), {}).get("caption") or []
                        if caption:
                            contexts[key]["table_caption"] = caption[0]
                    # The note/caption is the projection's own hashed text, re-read
                    # at publication like any unit: sign it as its own citation.
                    try:
                        candidate = reading._candidate_from_row(context=doc, exact=exact, row=row, unit_ref="")
                    except reading.DocumentSourceReadingError:
                        candidate = {}  # Stays uncitable context, as before.
                    if table_context_label(candidate):
                        contexts[key]["_unit"] = {**candidate, "_whole_document_view": True}
                else:
                    missing.add(key)
                continue
            unit = reading._candidate_from_row(context=doc, exact=exact, row=row, unit_ref="")
            try:
                reading._require_structural_identity(unit)
            except reading.DocumentSourceReadingError as exc:
                if str(exc) != "open_structural_identity_invalid":
                    raise
                missing.add(key)
                continue
            if unit["source_type"] == "table_row":
                bound = _table_footnotes(unit, tables, table_rows, cells)
                table_id = unit["structural_ref"]["table_id"]
                for ix in bound:
                    linked[table_id, ix].add(key)
            units[key] = {**unit, "_whole_document_view": True}
    groups = []
    for section in sections:
        ids = [m["chunk_id"] for m in section["members"] if m.get("confirmed")]
        if ids:
            groups.append((section["section_label"], ids))
    for table in sorted(table_targets):
        ids = [key for key in wanted if raw[key]["source_ref"].get("table_id") == table]
        if ids:
            groups.append((f"表 {next(iter(_TABLE.findall(' '.join(tables[table].get('caption') or []))), '')}", ids))
    # Literal projection paths are useful anchors even when an OCR heading
    # failed verification. They can supply excerpts, never a section receipt.
    for path, ids in areas.items():
        if path in named_paths and not any(path[-1] == s["section_label"] for s in sections):
            groups.append((path[-1], ids))
    pool = [key for key in ranked_ids if key in units]
    if not pool and units:
        pool = [next(iter(units))]
    # Exact local anchor text can remain usable when OCR did not establish a
    # chapter. Do not count those windows towards full chapter coverage.
    fragment_runs = [edges, *areas.values(), [key for key in wanted if positions[key] in nearby]]
    return {"doc": doc, "raw": raw, "units": units, "context": contexts, "linked": linked,
            "required": list(raw) if full and exact_inventory and not missing else [],
            "whole_candidate": list(raw) if full else [], "sections": sections, "groups": groups,
            "ranked": pool, "anchors": anchors, "fragments": fragment_runs}


def _deliver(parts, selected):
    units = []
    for part in parts:
        available = selected.get(part["doc"]["source_document_id"], set())
        current = [part["units"][k] if k in part["units"] else part["context"][k]["_unit"] for k in part["raw"]
                   if k in available and (k in part["units"] or "_unit" in part["context"].get(k, {}))]
        if current and any(k in part["units"] for k in available):
            extra = []
            for key, item in part["context"].items():
                if key not in available or "_unit" in item:
                    continue
                bound_rows = part["linked"].get((item["table_id"],item.get("note_index")), set())
                if item.get("kind") == "table_footnote" and bound_rows & available:
                    item = {**item, "relationship":"同一表格中的已核实标注"}
                extra.append({**item,"document_title":part["doc"]["document_title"]})
            current[0] = {**current[0],"_whole_document_context":extra}
        elif not any(k in part["units"] for k in available):
            current = []
        units.extend(current)
    return units


def plan(conn, *, frozen, documents, auth, query, budget, source_limit, check,
         allowed, previously_read, max_units, max_tokens, byte_reserve):
    from app.services import source_qa_service as qa

    bound = gateway.resolve_retrieval_scope(conn, auth, gateway.RequestedScope(
        requested_doc_ids=tuple(doc["source_document_id"] for doc in documents)))
    paths = gateway._named_document_topic_hits(conn, query=query, scope=bound,
                                              named_doc_ids=bound.doc_ids, paths_only=True)
    by_doc = {d["source_document_id"]: d for d in documents}
    requirements = freeze_requirements(conn, query, documents,
        bound_sections=[(by_doc[r["doc_id"]],r["section_path_json"]) for r in paths])
    pieces, reports = [], []
    partition = {p["doc_id"]: p for p in (frozen.get("source_partitions") or {}).get("parts", [])}
    for doc in documents:
        check()
        doc_id = doc["source_document_id"]
        part = partition.get(doc_id)
        report = {"document_id": doc_id,
                  "document_title": part["title"] if part else doc["document_title"],
                  "required": [], "sections": []}
        if part:
            report["part"] = part["id"]
        reports.append(report)
        try:
            piece = _read_inventory(conn, doc, auth,
                [r for r in requirements if r["document_id"] == doc_id],
                query, allowed, check, max_units)
        except reading.DocumentSourceReadingError as exc:
            if str(exc) not in {"reading_permission_denied", "reading_source_unavailable"}:
                raise
            report["reason"] = str(exc)
            continue
        pieces.append(piece)
        report["required"] = piece["required"]
        report["sections"] = [{"section_label": s["section_label"], "complete": s["inventory_complete"],
                               "members": [m["chunk_id"] for m in s["members"]]} for s in piece["sections"]]
    trace = {"target_delivery": reports, "reads": []}
    selected = defaultdict(set)
    earlier_ids = {u["chunk_id"] for u in previously_read} | {
        item["reference"] for u in previously_read for item in u.get("_whole_document_context", [])
        if "reference" in item}
    charge = 0
    source_room = max(0,source_limit - budget.consumed_bytes)
    available_units = {p["doc"]["source_document_id"]: set(p["units"])|set(p["context"]) for p in pieces}
    for piece in pieces:
        notes = {key: item for key, item in piece["context"].items() if item.get("kind") == "table_footnote"}
        linked = defaultdict(set)
        for key, item in notes.items():
            for row in piece.get("linked", {}).get((item["table_id"], item.get("note_index")), ()):
                linked[row].add(key)
        piece["notes"] = notes
        piece["notes_by_row"] = linked
    rejected = set()
    if budget.action_count >= budget.max_actions or not source_room:
        return [], trace

    def admit(part, ids, *, context_only=False):
        nonlocal charge
        check()
        doc_id = part["doc"]["source_document_id"]
        requested = set(ids) & available_units[doc_id]
        if not context_only:
            requested.difference_update(part["notes"])
            requested.update(note for key in tuple(requested) for note in part["notes_by_row"][key])
        new = requested - selected[doc_id] - earlier_ids
        if not new:
            return True
        if not (new | selected[doc_id]).intersection(part["units"]):
            return False
        cost = sum(len(part["raw"][key]["evidence_text"].encode()) for key in new)
        if charge + cost > source_room:
            rejected.add(doc_id)
            return False
        selected[doc_id].update(new)
        units = _deliver(pieces,selected)
        signed = {}
        qa.admit_units(frozen,signed,[*previously_read,*units])
        messages, size = qa.generation_messages(frozen,signed,[trace],None,True)
        if (size > frozen["whole_document_max_input_bytes"] - byte_reserve
                or estimate_tokens({"messages": messages}) > max_tokens):
            selected[doc_id].difference_update(new)
            rejected.add(doc_id)
            return False
        charge += cost
        return True

    # Grant a source to every named document/section/table before expanding any.
    for part in pieces:
        groups = [*part["groups"], *(("", group) for group in part["anchors"])]
        if not groups:
            groups = [("", part["ranked"])]
        for _, group in groups:
            ranked = next((key for key in part["ranked"] if key in group),None)
            first = ranked or next((key for key in group if key in part["units"]),None)
            if first:
                admit(part,[first])
    for part in pieces:
        for _, group in part["groups"]:
            if not admit(part,group):
                order = {key:i for i,key in enumerate(group)}
                ranked = [order[key] for key in part["ranked"] if key in order] or [0]
                near = sorted(enumerate(group),key=lambda pair:min(abs(pair[0]-i) for i in ranked))
                admit(part,[key for _,key in near[:12]])
    for part in pieces:
        for group in part["anchors"]:
            admit(part, group)
    # Keep other document/section grants while an individual whole read fits.
    for part in sorted(pieces, key=lambda p: len(p["whole_candidate"]) or max_units + 1):
        if part["whole_candidate"]:
            admit(part, part["whole_candidate"])
    for part in pieces:
        if not admit(part, part["ranked"]):
            for key in part["ranked"]:
                admit(part, [key])
    for groups in zip_longest(*(p["fragments"] for p in pieces)):
        for part, group in zip(pieces, groups):
            if group:
                admit(part, group)
    for part in pieces:
        selected_keys = selected[part["doc"]["source_document_id"]]
        table_ids = {part["raw"][key].get("source_ref", {}).get("table_id") for key in selected_keys}
        for key, item in part["notes"].items():
            if item["table_id"] in table_ids:
                admit(part, [key], context_only=True)
    for decision in trace["target_delivery"]:
        if decision["document_id"] in rejected:
            decision["reason"] = "capacity"
    if charge:
        check()
        budget.max_total_bytes = source_limit
        budget.begin()
        budget.consume(charge,per_call_remaining=budget.remaining_bytes)
    return _deliver(pieces,selected),trace


def visible_coverage(sources, payload, traces):
    visible = {sources[s["citation"]]["chunk_id"] for s in payload["sources"]
               if (s.get("table_semantics") or {}).get("relation_status") != "row_key_conflict"}
    visible.update(row["reference"] for row in payload.get("whole_document_context", []) if "reference" in row)
    reports = {}
    for trace in traces:
        for item in trace.get("target_delivery", []):
            report = reports.setdefault(item["document_id"], {**item, "sections": {}})
            if item["required"]:
                report["required"] = item["required"]
            for section in item["sections"]:
                key = (section["section_label"], tuple(section["members"]))
                report["sections"][key] = section
    current_docs = {s["doc_id"] for s in sources.values() if s["chunk_id"] in visible}
    result = []
    for d, item in reports.items():
        required = set(item["required"])
        state = "全文" if required and required <= visible else "片段" if d in current_docs else "未读"
        result.append({"document_title":item["document_title"],"delivery":state,
                       **({"part": item["part"]} if "part" in item else {}),
                       "sections":[{"name":s["section_label"],"delivery":"整节已读"
                           if s["complete"] and s["members"] and set(s["members"])<=visible else "片段"
                           if visible.intersection(s["members"]) else "未读"} for s in item["sections"].values()]})
    return result
