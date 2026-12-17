"""Optional, read-only organization of already-published evidence for Chat UI.

Never called by the LLM context builder. Publication authority remains unchanged;
missing historical artifacts or current read permission only disable enrichment.
"""
from __future__ import annotations

import logging
import json
import re
from collections import defaultdict
from typing import Any

from app.core.database import fetch_all
from app.services.document_source_quote_publication_service import _validate_publication
from app.services.document_structure_contract import FIGURE_TEXT_KIND

logger = logging.getLogger(__name__)
IDENTITY = ("document_id", "source_file_id", "source_file_sha256", "parse_run_id", "projection_id", "document_ir_hash")


def document_key(document: dict) -> tuple:
    return tuple(document.get(key) for key in IDENTITY)


def _position(chunk: dict) -> tuple:
    ref = chunk.get("source_ref", {})
    # unit_index is the window ordinal, NOT the original table row ordinal.
    row_order = ref.get("row_index") if ref.get("unit_kind") == "table_row" else 0
    page_order = chunk.get("page_order_index")
    if ref.get("unit_kind") == FIGURE_TEXT_KIND:
        # Nodes of one figure share its block order; the projection's chunk
        # order separates them. A figure without block order sorts after the
        # page's ordered blocks, exactly where the projection itself put it.
        page_order = (1 << 30) if page_order is None else page_order
        row_order = chunk.get("chunk_order")
    values = [chunk.get("page_no"), page_order, row_order, chunk.get("window_index", 1)]
    if any(type(value) is not int or value < 0 for value in values):
        raise ValueError("reading_order_missing")
    return tuple(values)


def _source_chunk(excerpt: dict, document: dict, projection: dict, ir: dict) -> dict:
    chunk = projection["_chunks"].get(excerpt["chunk_id"])
    if not chunk or any(chunk.get(k) != v for k, v in {
        "doc_id": document["document_id"], "file_id": document["source_file_id"],
        "parse_run_id": document["parse_run_id"], "projection_id": document["projection_id"],
        "source_unit_id": excerpt["source_unit_id"], "page_no": excerpt["page_no"],
        "paragraph_id": excerpt["locator"],
    }.items()):
        raise ValueError("excerpt_source_mismatch")
    _position(chunk)
    text, text_hash = chunk.get("evidence_text"), chunk.get("evidence_text_hash")
    if excerpt.get("source_type", "paragraph") in {"paragraph", "heading"}:
        from app.services.document_retrieval_projection_service import BODY_SOURCE_POLICY, rebuild_v3_evidence_text
        from app.services.text_supplement_contract import retrieval_source_boundary_matches
        ref = chunk.get("source_ref", {})
        block = next((b for b in ir.get("blocks", []) if b.get("block_id") == ref.get("block_id")), None)
        boundary = ref.get("source_boundary_receipt")
        if (not block or block.get("page_no") != chunk.get("page_no")
            or block.get("page_order_index") != chunk.get("page_order_index")
            or (ref.get("source_item_id") is not None and ref["source_item_id"] != block.get("source_item_id"))
            or any(chunk.get(k) != ref.get(k) for k in ("char_start", "char_end"))
            or (boundary is not None and not (
                retrieval_source_boundary_matches(block, boundary)
                if projection.get("chunk_policy", {}).get("body_source_policy") == BODY_SOURCE_POLICY
                else boundary == block.get("source_boundary_receipt")
            ))):
            raise ValueError("source_structure_replay_mismatch")
        if rebuild_v3_evidence_text(ir, chunk) != text:
            raise ValueError("source_text_replay_mismatch")
    if excerpt.get("source_type") == "table_row":
        from app.services.document_retrieval_projection_service import (
            _anchor_for_row, build_table_row_context, table_row_context_view)
        ref = excerpt["structural_ref"]
        source = chunk["source_ref"]
        for key in ("table_id", "row_id", "paired_structure_hash"):
            if not ref.get(key) or ref[key] != source.get(key):
                raise ValueError("table_identity_mismatch")
        table = ir["_tables"].get(ref["table_id"])
        row = ir["_rows"].get(ref["row_id"])
        if not table or not row or table.get("structure_html_hash") != ref["paired_structure_hash"]:
            raise ValueError("table_structure_mismatch")
        if row.get("row_index") != source.get("row_index"):
            raise ValueError("table_row_order_mismatch")
        if (row.get("table_id") != ref["table_id"]
            or (row.get("page_no") or table.get("page_no")) != chunk["page_no"]
            or _anchor_for_row(table, row) != chunk["page_order_index"]):
            raise ValueError("table_reading_position_mismatch")
        if ref.get("table_context_binding"):
            view = table_row_context_view(ir, source)
            if view is not ir:
                table = next(t for t in view["tables"] if t["table_id"] == ref["table_id"])
                rows = [r for r in view["table_rows"] if r.get("table_id") == ref["table_id"]]
                cells = {c["cell_id"]: c for c in view["table_cells"]}
            else:
                rows, cells = ir["_table_rows"].get(ref["table_id"], []), ir["_cells"]
            context = build_table_row_context(table, row, rows, cells)
            if ref["table_context_binding"] != {k: v for k, v in context.items() if k != "rendered_text"}:
                raise ValueError("table_context_mismatch")
            text, text_hash = context["rendered_text"], context["rendered_text_hash"]
    if text != excerpt["text"] or text_hash != excerpt["content_hash"]:
        raise ValueError("excerpt_text_mismatch")
    return chunk


def _continuation(left: dict, right: dict, all_chunks: list[dict]) -> bool:
    """Cross-page/column continuity needs every original fragment, not prose similarity."""
    a, b = left.get("source_ref", {}), right.get("source_ref", {})
    ar, br = a.get("source_boundary_receipt", {}), b.get("source_boundary_receipt", {})
    if not a.get("source_item_id") or a.get("source_item_id") != b.get("source_item_id"):
        return False
    count = ar.get("fragment_count")
    if type(count) is not int or count < 2:
        return False
    fragments = {}
    for chunk in all_chunks:
        source = chunk.get("source_ref", {})
        receipt = source.get("source_boundary_receipt", {})
        if source.get("source_item_id") != a["source_item_id"]:
            continue
        if (receipt.get("status") != "verified" or receipt.get("source_fragment_coverage_status") != "complete"
            or receipt.get("repair_kind") != "column_and_page_split" or receipt.get("fragment_count") != count
            or not receipt.get("source_item_parser_text_hash")
            or receipt.get("source_item_parser_text_hash") != ar.get("source_item_parser_text_hash")
            or receipt.get("source_file_sha256") != ar.get("source_file_sha256")
            or chunk.get("window_count") != 1):
            return False
        index = receipt.get("fragment_index")
        if index in fragments and fragments[index]["source_unit_id"] != chunk["source_unit_id"]:
            return False
        fragments[index] = chunk
    if set(fragments) != set(range(1, count + 1)):
        return False
    positions = [_position(fragments[i]) for i in range(1, count + 1)]
    return (positions == sorted(positions) and len(set(positions)) == count
            and type(ar.get("fragment_index")) is int
            and br.get("fragment_index") == ar["fragment_index"] + 1)


def organize_publication(publication: dict, message_id: str, resources: dict) -> dict:
    """Pure organization using repository-verified resources; no evidence text in output."""
    owners: dict[tuple, list] = {}
    for excerpt in publication["excerpts"]:
        document = excerpt.get("document") or publication.get("document") or {}
        owners.setdefault(document_key(document), []).append((excerpt, document))
    groups = []
    for identity, excerpts in owners.items():
        resource = resources.get(identity)
        mapped = []
        for index, (excerpt, document) in enumerate(excerpts):
            try:
                if not resource:
                    raise ValueError("fixed_source_unavailable")
                projection, ir = resource
                chunk = _source_chunk(excerpt, document, projection, ir)
                parent = projection["_parents"].get(chunk.get("semantic_parent_id"))
                parent_id = None
                if parent:
                    members = parent.get("child_chunk_ids", [])
                    order = chunk.get("child_order_in_parent")
                    if type(order) is not int or not 0 <= order < len(members) or members[order] != chunk["chunk_id"]:
                        raise ValueError("parent_membership_mismatch")
                    parent_id = parent["semantic_parent_id"]
                table = excerpt.get("source_type") == "table_row"
                key = ("table", excerpt["structural_ref"]["table_id"]) if table else (
                    "section", parent_id) if parent_id and excerpt.get("source_type", "paragraph") in {"paragraph", "heading"} else ("unit", chunk["source_unit_id"])
                section = (chunk.get("section_path_json") or [""])[-1]
                number = re.match(r"^(\d+(?:\.\d+)*)(?:\s|$)", section)
                label = f"小节 {number[1]}" if number and key[0] == "section" else "相关原文"
                mapped.append((key, label, excerpt, document, chunk))
            except (ValueError, KeyError, TypeError):
                logger.debug("Evidence display unit organization unavailable", exc_info=True)
                mapped.append((("fallback", index), "相关原文（组织关系未确认）", excerpt, document, None))
        # Fallback pieces stay separate; known groups still benefit from exact structure.
        positions = defaultdict(set)
        for item in mapped:
            if item[4]:
                positions[_position(item[4])].add(item[4]["source_unit_id"])
        for index, item in enumerate(mapped):
            if item[4] and len(positions[_position(item[4])]) > 1:
                mapped[index] = (("fallback", index), "相关原文（组织关系未确认）", item[2], item[3], None)
        mapped.sort(key=lambda item: (_position(item[4]) if item[4] else (item[2]["page_no"], 10**9, 0, 0), item[2]["source_ref"]))
        local = {}
        for key, label, excerpt, document, chunk in mapped:
            # Do not move an intervening table behind a reopened prose group.
            if not local or key != next(reversed(local.values()))["_key"]:
                group = {"key": f"g{len(groups)}", "label": label, "document": document,
                         "kind": key[0], "items": [], "_key": key, "_chunks": []}
                groups.append(group)
                local[len(local)] = group
            group = next(reversed(local.values()))
            previous = group["_chunks"][-1] if group["_chunks"] else None
            relation = "first"
            if group["items"]:
                relation = "paragraph"
                if previous and chunk:
                    same_unit = previous["source_unit_id"] == chunk["source_unit_id"]
                    previous_order = previous.get("child_order_in_parent")
                    adjacent = type(previous_order) is int and chunk.get("child_order_in_parent") == previous_order + 1
                    if same_unit:
                        relation = "continuous" if previous.get("char_end") == chunk.get("char_start") else "gap"
                        if previous["chunk_id"] == chunk["chunk_id"]:
                            relation = "duplicate"
                    elif _continuation(previous, chunk, [item[4] for item in mapped if item[4]]):
                        relation = "continuation"
                    elif not adjacent:
                        relation = "gap"
            group["items"].append({"source_ref": excerpt["source_ref"], "content_hash": excerpt["content_hash"],
                                   "relation": relation, "position": list(_position(chunk)) if chunk else None,
                                   "range": [chunk.get("char_start"), chunk.get("char_end")] if chunk else None,
                                   "fragment": ({k: (chunk.get("source_ref", {}).get("source_boundary_receipt", {})).get(k)
                                                 for k in ("fragment_index", "fragment_count", "source_item_parser_text_hash")}
                                                | {"source_item_id": chunk.get("source_ref", {}).get("source_item_id")}) if chunk else None})
            group["_chunks"].append(chunk)
    return {"schema_version": "chat-evidence-display/v1", "message_id": message_id,
            "publication_hash": publication["publication_hash"],
            "groups": [{k: v for k, v in group.items() if not k.startswith("_")} for group in groups]}


def build_evidence_display_lookup(conn: Any, messages: list[dict], *, session_id: str,
                                  user_id: str, is_admin: bool = False) -> dict:
    from app.services.agent_controlled_excerpt_contract_service import _validate_contract, load_controlled_publication_contract
    from app.services.chat_message_adapter import _controlled_excerpts_from_artifact
    from app.services.document_ir_repository_service import load_document_ir_view
    from app.services.document_retrieval_projection_repository_service import load_retrieval_projection
    from app.services.library_access_service import resolve_readable_doc_ids

    candidates = []
    for row in messages:
        if row.get("role") != "assistant":
            continue
        artifact = row.get("artifact_json") or {}
        if isinstance(artifact, str):
            try:
                artifact = json.loads(artifact)
            except ValueError:
                continue
        if not isinstance(artifact, dict):
            continue
        pubs = _controlled_excerpts_from_artifact(artifact)
        answer = artifact.get("document_grounded_answer")
        nested = answer.get("publication") if isinstance(answer, dict) else None
        if isinstance(nested, dict) and not any(p.get("publication_hash") == nested.get("publication_hash") for p in pubs):
            pubs += _controlled_excerpts_from_artifact({"controlled_excerpt_publication": nested})
        candidates.append((row, pubs))
    candidates = [(row, pubs) for row, pubs in candidates if pubs]
    if not candidates:
        return {}
    try:
        session_contract = load_controlled_publication_contract(conn, chat_session_id=session_id)
        # CoreMessage deliberately omits runtime_ref_id. Resolve persisted owners
        # here, not by widening the LLM-facing CoreMessage contract.
        runs = fetch_all(conn, """SELECT m.message_id,r.frozen_target_json
            FROM chat_messages m JOIN agent_host_runs r
              ON r.runtime_run_id=split_part(m.runtime_ref_id, ':', 2)
             AND m.runtime_ref_id='run:' || r.runtime_run_id || ':final'
            WHERE m.session_id=%s AND m.message_id=ANY(%s)""",
            (session_id, [row["message_id"] for row, _ in candidates]))
        contracts = {}
        for row in runs:
            frozen = row.get("frozen_target_json") or {}
            try:
                contract = _validate_contract(frozen.get("composable_qfo_contract"), frozen.get("composable_qfo_contract_hash"))
                if contract["chat_session_id"] == session_id:
                    contracts[row["message_id"]] = contract
            except ValueError:
                continue
        validated = []
        for row, pubs in candidates:
            contract = contracts.get(row["message_id"]) or session_contract
            if not contract:
                continue
            for pub in pubs:
                try:
                    _validate_publication(pub, context=contract["document_context"])
                    if pub.get("status") == "published":
                        validated.append((row["message_id"], pub))
                except (ValueError, KeyError, TypeError):
                    continue
        documents = {document_key(excerpt.get("document") or pub.get("document") or {}): excerpt.get("document") or pub.get("document") or {}
                     for _, pub in validated for excerpt in pub["excerpts"]}
        readable = set(resolve_readable_doc_ids(conn, user_id=user_id, is_admin=is_admin,
                       requested_doc_ids=list({key[0] for key in documents if all(key)})))
        allowed = {key: doc for key, doc in documents.items() if all(key) and key[0] in readable}
        records = fetch_all(conn, "SELECT * FROM document_retrieval_projections WHERE projection_id=ANY(%s)",
                            (list({key[4] for key in allowed}),)) if allowed else []
        records = {row["projection_id"]: row for row in records}
        resources, ir_cache, projection_cache = {}, {}, {}
        for key, doc in allowed.items():
            try:
                record = records.get(doc["projection_id"])
                if not record or record["source_document_id"] != doc["document_id"] or record["parse_run_id"] != doc["parse_run_id"]:
                    continue
                parse = doc["parse_run_id"]
                if parse not in ir_cache:
                    ir_cache[parse] = None
                    ir_cache[parse] = load_document_ir_view(conn, parse)["document_ir"]
                ir = ir_cache[parse]
                if not ir or (ir.get("ir_hash"), ir.get("source_file_sha256"), ir.get("source_id"), ir.get("parse_run_id")) != (doc["document_ir_hash"], doc["source_file_sha256"], doc["document_id"], parse):
                    continue
                pid = doc["projection_id"]
                if pid not in projection_cache:
                    projection_cache[pid] = None
                    # Verify the frozen artifact and membership here; replay only
                    # cited units below. Rebuilding every unrelated table with a
                    # newer renderer would reject valid historical prose too.
                    projection_cache[pid] = load_retrieval_projection(record)
                projection = projection_cache[pid]
                if not projection or projection.get("document_ir_hash") != doc["document_ir_hash"]:
                    continue
                # Request-local indexes only. Do not mutate publications or disk artifacts.
                projection = {**projection, "_chunks": {x["chunk_id"]: x for x in projection["chunks"]},
                              "_parents": {x["semantic_parent_id"]: x for x in projection.get("semantic_parents", [])}}
                table_rows = defaultdict(list)
                for row in ir.get("table_rows", []):
                    table_rows[row.get("table_id")].append(row)
                ir = {**ir, "_tables": {x["table_id"]: x for x in ir.get("tables", [])},
                      "_rows": {x["row_id"]: x for x in ir.get("table_rows", [])},
                      "_cells": {x["cell_id"]: x for x in ir.get("table_cells", [])}, "_table_rows": table_rows}
                resources[key] = (projection, ir)
            except Exception:
                logger.debug("Evidence display fixed artifact unavailable", exc_info=True)
        result = defaultdict(list)
        for message_id, pub in validated:
            result[message_id].append(organize_publication(pub, message_id, resources))
        return dict(result)
    except Exception:
        logger.warning("Optional evidence display unavailable", exc_info=True)
        return {}
