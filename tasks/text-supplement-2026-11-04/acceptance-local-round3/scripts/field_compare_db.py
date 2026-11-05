"""Read-only: compare supplement vs ordinary body chunks in the accept3 DB (retrieval_chunks + kb_chunks), per doc."""
import json, sys
from pathlib import Path
from app.core.database import get_conn, fetch_one, fetch_all
from app.services.document_ir_repository_service import load_document_ir_view
def shape(v):
    if isinstance(v, dict): return {k: shape(x) for k, x in sorted(v.items())}
    if isinstance(v, list): return [shape(v[0])] if v else []
    return type(v).__name__
def numshape(b): return ['int_float' if isinstance(x, float) and x.is_integer() else ('frac_float' if isinstance(x, float) else type(x).__name__) for x in (b or [])]
out = {}
with get_conn() as conn:
    docs = fetch_all(conn, "select doc_id, doc_title, active_parse_run_id from kb_documents order by created_at")
    for d in docs:
        ir = load_document_ir_view(conn, d["active_parse_run_id"], shared=True)["document_ir"]
        blocks = {b["block_id"]: b for b in ir.get("blocks") or []}
        rows = fetch_all(conn, "select r.* from retrieval_chunks r join document_retrieval_projections p on p.projection_id=r.projection_id and p.status='active' where r.doc_id=%s", (d["doc_id"],))
        groups = {"ordinary": [], "supplement": []}
        for r in rows:
            ref = r["source_ref_json"]; ref = json.loads(ref) if isinstance(ref, str) else (ref or {})
            if ref.get("unit_kind") != "block": continue
            rec = ref.get("source_boundary_receipt") or {}
            b = blocks.get(ref.get("block_id")) or {}
            g = "supplement" if b.get("text_supplement_segments") else "ordinary"
            vals = {k: ref.get(k) for k in ("block_kind", "role_hint", "source_fragment_coverage_status", "bbox_space")}
            vals.update({"receipt." + k: rec.get(k) for k in ("status", "reason", "contract_version", "bbox_space", "verifier_engine", "quality_issues", "source_fragment_coverage_status")})
            vals["bbox_numeric_shape"] = numshape(ref.get("bbox"))
            vals["retrieval_tier"] = r.get("retrieval_tier"); vals["structure_source_kind"] = r.get("structure_source_kind")
            groups[g].append({"chunk_id": r["chunk_id"], "text": (r["evidence_text"] or "")[:30], "shape": json.dumps(shape(ref), sort_keys=True), "row_keys": json.dumps(sorted(k for k, v in r.items() if v is not None and k != "chunk_tsv")), "vals": vals, "bbox": ref.get("bbox")})
        res = {}
        for g, items in groups.items():
            res[g] = {"count": len(items), "examples": [(i["chunk_id"][:16], i["text"], i["bbox"]) for i in items[:4]],
                      "shapes": sorted({i["shape"] for i in items}), "row_key_sets": sorted({i["row_keys"] for i in items}),
                      "values": {k: sorted({json.dumps(i["vals"][k], ensure_ascii=False) for i in items}) for k in (items[0]["vals"] if items else {})}}
        if groups["supplement"]:
            S_, O = res["supplement"], res["ordinary"]
            res["supplement_shapes_subset"] = set(S_["shapes"]) <= set(O["shapes"])
            res["supplement_row_keys_subset"] = set(S_["row_key_sets"]) <= set(O["row_key_sets"])
            res["values_not_in_ordinary"] = {k: sorted(set(v) - set(O["values"].get(k, []))) for k, v in S_["values"].items() if set(v) - set(O["values"].get(k, []))}
        out[d["doc_title"][:8] + ":" + d["doc_id"][:8]] = res
Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False, indent=1))
for k, v in out.items():
    print(k, {g: v[g]["count"] for g in ("ordinary", "supplement")}, "shapes_subset=", v.get("supplement_shapes_subset"), "rowkeys_subset=", v.get("supplement_row_keys_subset"), "extra_values=", v.get("values_not_in_ordinary"))
