"""Rebuild Source QA input from exported immutable sources, offline."""
import argparse
from collections import Counter
from contextlib import ExitStack, nullcontext
from functools import lru_cache
import json
from pathlib import Path
import re
import time
from unittest.mock import patch

from app.core import database
from app.services import document_dual_layer_rag_service as retrieval
from app.services import document_ir_repository_service as ir_repo
from app.services import document_retrieval_gateway as gateway
from app.services import document_retrieval_projection_repository_service as projection_repo
from app.services import document_source_reading_service as reading
from app.services import source_qa_contract as contract
from app.services import source_qa_service as qa
from app.services import source_qa_target_delivery as target_delivery
from app.services import text_supplement_service as supplements
from app.services.document_source_continuation_service import VERSION as CONTINUATION_VERSION
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.source_qa_identity_evidence import version
from app.services.source_qa_identity_service import POLICY
from app.services.source_qa_partitions import freeze_parts, resolve_document_table


def json_lines(path):
    with path.open() as stream:
        return [json.loads(line) for line in stream if line.strip()]


def category(row):
    return row["category"]["value"] if isinstance(row["category"], dict) else row["category"]


def last_turn(row):
    t = row["turn"]
    attempts = t.get("attempts") or []
    return t.get("last") or ([a for a in attempts if a.get("last")] or attempts or [t["registered"]])[-1]


class Export:
    def __init__(self, root, documents):
        self.active = {}
        self.projections = {}
        self.parses = {}
        self.confirmations = {}
        for item in json_lines(root / "supplement-confirmations.jsonl"):
            self.confirmations[item["doc_id"], item["draft_id"], item["revision"]] = item
        for row in json_lines(root / "document-versions.jsonl"):
            if row["version_origin"] != "active" or row["doc_id"] not in documents:
                continue
            doc, parse, proj = (row[k] for k in ("doc_id", "parse_run_id", "projection_id"))
            path = root / "artifacts" / doc / parse / proj
            row["annotation"]["artifact_path"] = str(path / "structure_annotation.json")
            row["projection"]["artifact_path"] = str(path / "retrieval_projection.json")
            row["parse"]["parse_run_id"] = parse
            row["parse"]["artifact_paths_json"] = json.dumps({
                "files": {"document_ir.json": str(path / "document_ir.json")},
                "hashes": {"document_ir.json": row["parse"]["document_ir_file_hash"]}})
            row["by_chunk"] = {c["kb_chunk_id"]: c for c in row["chunks"]}
            row["blocks_by_id"] = {b["block_id"]: b for b in row["blocks"]}
            row["table_ids"] = {t["table_id"] for t in row["tables"]}
            row["table_rows"] = {(t["table_id"], t["row_id"]) for t in row["table_row_index"]}
            self.active[doc] = self.projections[proj] = self.parses[parse] = row

    def context(self, doc):
        row = self.active[doc]
        return {
            "source_document_id": doc, "parse_run_id": row["parse_run_id"],
            "retrieval_projection_id": row["projection_id"],
            "document_title": row["document"]["original_name"] or row["document"]["doc_title"],
            "version_label": row["document"]["version_label"],
            "source_file_id": row["document"]["source_file_id"],
            "source_file_sha256": row["parse"]["source_file_sha256"],
            "document_ir_hash": row["parse"]["document_ir_hash"],
            "source_continuation_policy": CONTINUATION_VERSION,
            "medical_evidence_contract": {
                "schema_version": "medical-document-evidence-contract/v2",
                "supported_source_types": ["paragraph", "heading", "table_row"],
                "table_context_schema_version": "document-table-row-context/v1",
                "source_explicit_dosage": True, "patient_specific_decisions": False,
                "patient_applicability": "not_evaluated",
            },
        }

    def resolve(self, conn, auth, requested):
        ids = requested.requested_doc_ids
        editions = tuple(gateway.CanonicalDocumentScope(d, self.active[d]["parse_run_id"],
                          self.active[d]["projection_id"]) for d in ids)
        return gateway.ResolvedRetrievalScope("offline-current-scope", "user_chat",
            "offline", editions, (), (), (), (), (),
            _display_metadata=tuple(gateway._DocumentDisplayMetadata(d, self.context(d)["document_title"]) for d in ids),
            _seal=gateway._RESOLVED_SCOPE_SEAL)

    def known_version(self, doc, parse, projection):
        item = self.projections[projection]
        assert (item["doc_id"], item["parse_run_id"]) == (doc, parse)
        return item

    @staticmethod
    def canonical_row(item, row):
        ref = json.loads(row["source_ref_json"])
        fields = row["paragraph_id"].split(":")
        kind = "unknown"
        if len(fields) >= 4 and fields[0] == "block" and fields[2] == "window" and re.fullmatch(r"0|[1-9][0-9]*", fields[3]):
            block = item["blocks_by_id"].get(fields[1])
            if block and row["chunk_kind"] == "body":
                kind = "paragraph"
            if block and row["chunk_kind"] == "heading" and (block["block_kind"], block["role_hint"]) == ("section_heading", "heading"):
                kind = "heading"
        if (len(fields) >= 4 and fields[0] == "table" and fields[2] == "row"
                and row["chunk_kind"] == "table_row" and fields[1] in item["table_ids"]
                and (fields[1], fields[3]) in item["table_rows"]):
            kind = "table_row"
        if row["chunk_kind"] in {"figure_node", "figure_edge"} and fields[0] == "figure" and fields[1] in item["figure_index"]:
            kind = "figure"
        return {**row, "source_ref": ref, "source_unit_type": kind}

    def one(self, _conn, sql, params=()):
        if "FROM document_parse_runs" in sql:
            return self.parses[params[0]]["parse"]
        if "FROM document_retrieval_projections" in sql:
            item = self.projections[params[-1]]
            return {**item["projection"], "ruleset_version": item["annotation"]["ruleset_version"]}
        if "FROM document_structure_annotations" in sql:
            return self.known_version(*params)["annotation"]
        if "FROM document_structure_repairs" in sql:
            return {"body_doc_ids": [d for d in params[0] if self.active[d]["has_text_supplement_repair"]]}
        if "FROM text_supplement_drafts" in sql:
            return {"payload_hash": self.confirmations[tuple(params)]["draft_payload_hash"]}
        raise AssertionError(f"unsupported read: {sql}")

    def all(self, _conn, sql, params=()):
        if "FROM text_supplement_events" in sql:
            return [{"payload_json": json.dumps(c)} for key, item in self.confirmations.items()
                    if key[:2] == tuple(params) for c in item["confirmations"]]
        if "FROM document_figure_structure_reviews" in sql:
            return self.parses[params[0]]["figure_reviews"]
        if "SELECT DISTINCT c.doc_id,c.section_path_json" in sql:
            return [{"doc_id": doc, "section_path_json": node["path_json"], "label": node["label"]}
                    for doc, parse, proj in zip(*params)
                    for node in self.known_version(doc, parse, proj)["structure_nodes"]
                    if node["node_kind"] == "section" and node["heading_block_id"]]
        if "ROW_NUMBER() OVER(PARTITION BY doc_id,section_path_json" in sql:
            wanted = {(doc, tuple(json.loads(path))) for doc, path in zip(*params[-2:])}
            result = []
            for doc, parse, proj in zip(*params[:3]):
                order = Counter()
                for row in self.known_version(doc, parse, proj)["chunks"]:
                    path = tuple(row["section_path_json"] or [])
                    if (doc, path) in wanted:
                        order[path] += 1
                        if order[path] <= 2:
                            result.append({**row, "chunk_id": row["kb_chunk_id"], "source_ref": row["source_ref_json"], "topic_order": order[path]})
            return sorted(result, key=lambda row: (row["topic_order"],row["doc_id"],row["chunk_order"]))[:4]
        if "WHERE c.kb_chunk_id=ANY" in sql:
            ids, doc, parse, proj = params
            item = self.known_version(doc, parse, proj)
            return [self.canonical_row(item, item["by_chunk"][i]) for i in ids if i in item["by_chunk"]]
        if "SELECT kb_chunk_id,chunk_order FROM kb_chunks" in sql:
            doc, parse, proj, boundary, size = params
            rows = self.known_version(doc, parse, proj)["chunks"]
            return ([c for c in reversed(rows) if c["chunk_order"] < boundary] if "DESC" in sql else
                    [c for c in rows if c["chunk_order"] > boundary])[:size]
        if "SELECT kb_chunk_id,child_order_in_parent FROM kb_chunks" in sql:
            doc, parse, proj, parent = params
            return sorted((r for r in self.known_version(doc,parse,proj)["chunks"] if r["semantic_parent_id"] == parent),
                          key=lambda r: r["child_order_in_parent"])
        if "FROM kb_chunks" in sql and len(params) == 3:
            return self.known_version(*params)["chunks"]
        raise AssertionError(f"unsupported read: {sql}")

    def ranked(self, conn, *, query, scope, authorization_context, named_doc_ids=(), **_):
        ids = tuple(scope["ordinary_kb_doc_ids"])
        resolved = self.resolve(conn, authorization_context, gateway.RequestedScope(requested_doc_ids=ids))
        anchors = gateway._named_document_topic_hits(conn, query=query, scope=resolved, named_doc_ids=named_doc_ids)
        anchor_ids = {r["chunk_id"] for r in anchors}
        terms = set(re.findall(r"[A-Za-z0-9]+|[\u3400-\u9fff]+", query.casefold()))
        terms |= {s[i:i+2] for s in terms for i in range(len(s)-1) if s[i:i+2].isalpha()}
        candidates = []
        for exact in resolved.canonical_scopes:
            ctx = self.context(exact.doc_id)
            item = self.active[exact.doc_id]
            def score(row):
                hit = row["evidence_text"].casefold()
                return (sum(len(t) for t in terms if t in hit), row["kb_chunk_id"] in anchor_ids, -row["chunk_order"])
            pool = [r for r in item["chunks"] if r["chunk_kind"] in {"body","heading","table_row"} and r["evidence_text"]]
            best = sorted(pool, key=score, reverse=True)[:8]
            best = list(dict.fromkeys([r["chunk_id"] for r in anchors if r["doc_id"]==exact.doc_id] + [r["kb_chunk_id"] for r in best]))
            for i, row in enumerate(gateway.fetch_evidence(conn, exact_chunk_ids=best, exact_evidence_scope=exact)):
                c = reading._candidate_from_row(context=ctx, exact=exact, row=row, unit_ref=row["chunk_id"])
                candidates.append({**c, "retrieval_score": 1/(1+i), "retrieval_scores": {"hybrid": 1/(1+i)},
                                   "named_document_topic_anchor": c["chunk_id"] in anchor_ids})
        receipt = {"contract_version":reading.QUERY_RECEIPT_VERSION, "authorization_scope_hash":resolved.authorization_scope_hash,
                   "query_hash":reading._hash_payload(query), "retrieval_status":"complete",
                   "candidate_ids":[c["chunk_id"] for c in candidates],
                   "candidate_scope_hashes":[reading._hash_payload(c["exact_evidence_scope"]) for c in candidates]}
        receipt["receipt_hash"] = reading._hash_payload(receipt)
        return candidates, {"retrieval_status":"complete", "authorization_scope_hash":resolved.authorization_scope_hash,
                            "retrieval_receipt":receipt}

    def install(self, stack, targeted):
        for module in (gateway, database, ir_repo, reading, supplements, target_delivery):
            if hasattr(module,"fetch_all"):
                stack.enter_context(patch.object(module,"fetch_all",self.all))
            if hasattr(module,"fetch_one"):
                stack.enter_context(patch.object(module,"fetch_one",self.one))
        stack.enter_context(patch.object(qa,"get_conn",lambda: nullcontext(self)))
        stack.enter_context(patch.object(gateway,"_deadline_connection",lambda conn, _: conn))
        stack.enter_context(patch.object(gateway,"resolve_retrieval_scope",self.resolve))
        stack.enter_context(patch.object(gateway,"filter_default_doc_ids",lambda _conn, ids, **kw: (ids, {})))
        if targeted:
            stack.enter_context(patch.object(retrieval, "retrieve_dual_layer_candidates",
                side_effect=AssertionError("targeted replay must not call general retrieval")))
        else:
            stack.enter_context(patch.object(retrieval, "retrieve_dual_layer_candidates", self.ranked))
        stack.enter_context(patch("app.services.agent_controlled_excerpt_tool_service._controlled_retrieval_kwargs",
                                  return_value=({}, {"strategy": "existing_kb"})))
        # Immutable on-disk artifacts are equivalent to one verified request-local cache.
        original = projection_repo.load_retrieval_projection
        @lru_cache(maxsize=12)
        def projection(projection_id):
            item = self.projections[projection_id]
            return original(item["projection"], document_ir=ir_repo.load_document_ir_view(self,item["parse_run_id"],shared=True)["document_ir"])
        stack.enter_context(patch.object(projection_repo,"load_retrieval_projection",lambda record, **_: projection(record["projection_id"])))


def shown_texts(source, tables, *, same_row):
    """Only material present in this citation's final view, in reading order."""
    if (source.get("table_semantics") or {}).get("relation_status") == "row_key_conflict":
        return []
    texts = [source["text"]] if source.get("text") else []
    if not source.get("table"):
        return texts
    table = tables[source["table"] - 1]
    if same_row:
        captions = table.get("captions", [])
        texts.extend(captions)
        texts.extend("表题：" + caption for caption in captions)
        row = source["row"]
        positional = "column_paths" in table
        paths = dict(table.get("column_paths", []))
        columns = table.get("columns", [])
        cells, labelled, ascii_labelled = [], [], []
        blanks = set(row.get("blank_columns", []))
        for index, value in row.get("cells", []):
            header = paths.get(index, []) if positional else [columns[index - 1]]
            if isinstance(header, str):
                header = [header]
            texts.extend(label for label in header if label)
            if value and index not in blanks:
                cells.append(value)
                label = " > ".join(part for part in header if part)
                labelled.append(f"{label}：{value}" if label else value)
                ascii_labelled.append(f"{label}: {value}" if label else value)
        cells.extend(columns[index - 1] for index in row.get("unlabelled_cells", []))
        texts.extend(cells)
        for values in (cells, labelled, ascii_labelled):
            if values:
                rendered = "；".join(values)
                texts.extend((rendered, "表格行：" + rendered))
                texts.extend("表题：" + caption + "\n表格行：" + rendered for caption in captions)
    texts.extend(table["notes"][i - 1] for i in source.get("linked_footnotes", []))
    return texts


def replay(root, selected, targeted, identity_path):
    ledger = json.loads((root/"calibration/LEDGER.json").read_text())
    ledger = [r for r in ledger if r["evidence_level"]=="chunk_verified" and category(r)!="D"
              and (not selected or r["row"] in selected)]
    identity = {(r["session"],r["seq"]):r for r in json_lines(identity_path)}
    turns_path = root/"turns.json"
    if not turns_path.exists():
        turns_path = root/"evidence/turns.json"
    turns = {(r["session"],r["seq"]):r for r in json.loads(turns_path.read_text())}
    pairs = [(r,last_turn(r)) for r in ledger]
    keys = [(t["session"],t["seq"]) for _,t in pairs]
    export = Export(root/"evidence/delivery",{d for k in keys for d in identity[k]["new"]["target_ids"]})
    with ExitStack() as stack:
        export.install(stack, targeted)
        for (row,_), key in zip(pairs,keys):
            picked = identity[key]["new"]
            absent = [d for d in picked["target_ids"] if d not in export.active]
            available_ids = [d for d in picked["target_ids"] if d in export.active]
            docs = [export.context(d) for d in available_ids]
            versions = {d["source_document_id"]: version(d) for d in docs}
            bindings = []
            for binding in picked["bindings"]:
                exact = versions.get(binding["doc_id"])
                if exact is None:
                    continue
                if any(binding.get(field) and binding[field] != value for field, value in exact.items()):
                    raise ValueError("replay_identity_export_version_mismatch")
                bindings.append({**binding, **exact})
            gaps = [*picked["gaps"], *({"text": "该版次未导出 " + d} for d in absent)]
            requirement = {"source_identity_policy": POLICY, "target_document_ids":available_ids,
                           "source_identity_bindings":bindings,"source_identity_gaps":gaps,
                           "needs_clarification":picked["clarify"]}
            context = {"documents":docs,"delivery_requirement":requirement}
            question = turns[key]["q"]
            settings = {"source_partitions":freeze_parts(context, question=question,
                resolve_table=lambda doc, selector: resolve_document_table(export, doc, selector))}
            if targeted:
                settings["target_delivery"]=True
            frozen = contract.freeze(question=question, actor="offline", session_id="offline",context=context,
                                     scope={},history=[], **settings)
            budget = reading.ReadingBudget()
            states = []
            with gateway.source_span_read_request():
                if docs and not picked["clarify"] and (not frozen.get("source_partitions") or frozen["source_partitions"]["parts"]):
                    units, state = qa.retrieve(frozen,question,budget,time.monotonic()+360,lambda:None)
                    states.append(state)
                else:
                    units=[]
            sources={}
            qa.admit_units(frozen,sources,units)
            with gateway.source_span_read_request():
                qa.revalidate(export, frozen, sources, deadline=time.monotonic() + 360)
            messages,input_bytes=qa.generation_messages(frozen,sources,states,None,True)
            payload=json.loads(messages[-1]["content"])
            matches=[]
            for excerpt in row["expected"]["quotes"]:
                found=None
                exported = export.active.get(excerpt["doc_id"], {}).get("by_chunk", {}).get(excerpt["chunk_id"], {})
                row_expected = exported.get("chunk_kind") == "table_row"
                row_present = False
                for shown in payload["sources"]:
                    src=sources[shown["citation"]]
                    if src["doc_id"] != excerpt["doc_id"]:
                        continue
                    same_row = src["chunk_id"] == excerpt["chunk_id"]
                    row_present |= same_row and bool(shown.get("row"))
                    if row_expected and not same_row:
                        continue
                    if any(excerpt["quote"] in text for text in shown_texts(shown, payload.get("tables", []),
                                                                           same_row=same_row)):
                        found=shown["citation"]
                        break
                if not found:
                    for shown in payload.get("whole_document_context", []):
                        if shown.get("reference") == excerpt["chunk_id"] and excerpt["quote"] in shown.get("text", ""):
                            found = "context:" + shown.get("relationship", shown["kind"])
                            break
                matches.append({"doc_id":excerpt["doc_id"],"chunk_id":excerpt["chunk_id"],"citation":found,
                                **({"table_row_visible": row_present} if row_expected and not found else {})})
            yield dict(row=row["row"],category=category(row),seq=key[1],
                       delivery="delivered" if matches and all(m["citation"] for m in matches) else "partial" if any(m["citation"] for m in matches) else "missing",
                       estimate=estimate_tokens({"messages":messages}),input_bytes=input_bytes,
                       source_bytes=budget.consumed_bytes,target_ids=picked["target_ids"],matches=matches,
                       **({"unexported_document_ids": absent} if absent else {}),
                       reading_scope=[s for s in payload["reading_scope"] if "document_title" in s],
                       receipts=[{"whole_document": t.get("whole_document", []),
                                  "target_delivery": [
                                      {**i, "required": len(i["required"]), "sections": [
                                          {**s, "members": len(s["members"])} for s in i["sections"]]}
                                      for i in t.get("target_delivery", [])]} for t in states])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("--rows",type=int,nargs="+")
    parser.add_argument("--targeted",action="store_true")
    parser.add_argument("--identity", required=True, type=Path, help="identity replay JSONL for this run")
    parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args()
    if args.output.resolve() == args.identity.resolve() or args.output.resolve().is_relative_to(args.root.resolve()):
        parser.error("output must be distinct from the read-only inputs")
    totals=Counter()
    with args.output.open("w") as out:
        for r in replay(args.root,args.rows,args.targeted,args.identity):
            totals[r["delivery"]]+=1
            print(json.dumps(r,ensure_ascii=False),file=out,flush=True)
    print(dict(totals))


if __name__=="__main__":
    main()
