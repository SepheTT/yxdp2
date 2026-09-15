"""Offline replay of the supplied PDF/OCR through canonical IR and Projection v3.

No OCR/model calls, database writes, embedding requests or production activation.
Run with PYTHONPATH=backend and pass --pdf, --raw-ocr and --output-dir.
"""
import argparse
import ast
import copy
import hashlib
import json
import subprocess
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from app.parsing.types import ParseResult
from app.services import document_parse_orchestrator_service as orchestrator
from app.services.document_distillation_ir_service import build_document_ir
from app.services.document_distillation_pipeline import build_source_packet
from app.services.document_retrieval_projection_service import (
    build_document_retrieval_projection_v3, validate_document_retrieval_projection_v3,
)
from app.services.document_structure_annotation_service import build_document_structure_annotation
from app.services.document_table_page_safety_service import filter_parse_result_for_table_page_safety

BASELINE = "68f960c0"
MODULE = "backend/app/services/document_parse_orchestrator_service.py"


def replay(pdf, raw, alignment_key):
    # Reconstruct only the flat ParseResult envelope; retain every raw OCR item.
    pages = [{"page_no": p["page_idx"] + 1, "source": "vlm_ocr",
              "text": "\n\n".join(str(i.get("content", {}).get("text") or "") for i in p["items"])}
             for p in raw["pages"]]
    parsed = ParseResult(text="\n\n".join(p["text"] for p in pages), pages=pages,
                         total_pages=len(pages), ocr_pages=len(pages), parse_status="success",
                         metadata={"structured_content": copy.deepcopy(raw)})
    plan = orchestrator.build_parse_plan(source_path=pdf, requested_strategy="mineru_table_first",
                                          ocr_transmission_authorized=True)
    with patch.object(orchestrator, "_table_alignment_key", alignment_key), patch.object(
        orchestrator, "parse_pdf_routed", return_value=parsed
    ):
        parsed = orchestrator.execute_parse_plan(source_path=pdf, plan=plan, allow_table_page_degradation=True)
    safety = parsed.metadata.get("table_page_safety")
    filtered = filter_parse_result_for_table_page_safety(parsed)
    manifest = {"source_id": "ppi-offline-replay", "source_title": "PPI source validation",
                "source_file_sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
                "parse_strategy": "mineru_table_first", "parse_run_id": "ppi-offline-parse"}
    packet, _ = build_source_packet(manifest, filtered)
    ir = build_document_ir(manifest=manifest, source_packet=packet, parsed=filtered, source_path=pdf)
    annotation = build_document_structure_annotation(
        ir, source_document_id=manifest["source_id"], parse_run_id=manifest["parse_run_id"],
        annotation_id="ppi-offline-annotation")
    projection = build_document_retrieval_projection_v3(
        ir, annotation, source_document_id=manifest["source_id"], parse_run_id=manifest["parse_run_id"],
        projection_id="ppi-offline-projection", table_page_safety=safety,
        embedding_identity={"model": "offline-no-embedding", "revision": "offline", "dimension": 1})
    validate_document_retrieval_projection_v3(projection, document_ir=ir, structure_annotation=annotation)
    chunks = projection["chunks"]
    by_page = Counter(c["page_no"] for c in chunks)
    text = "\n".join(c["evidence_text"] for c in chunks)
    checks = {
        "table_3_1": "表3-1" in text,
        "six_ppi_rows": all(any(c["page_no"] == 4 and name in c["evidence_text"]
                               and "标准治疗剂量" in c["evidence_text"] for c in chunks)
                            for name in ["奥美拉唑", "兰索拉唑", "泮托拉唑", "雷贝拉唑", "艾司奥美拉唑", "艾普拉唑"]),
        "injection_paragraph": any(c["page_no"] == 4 and "3.2.2" in c["evidence_text"]
                                   and "过滤器" in c["evidence_text"] for c in chunks),
        "ulcer_duration_paragraph": any(c["page_no"] == 6 and all(
            term in "".join(c["evidence_text"].split())
            for term in ["十二指肠溃疡", "4~6周", "胃溃疡", "6~8周", "高危因素", "巨大溃疡", "延长疗程到12周"]
        ) for c in chunks),
    }
    return {"alignment": safety or parsed.metadata["table_page_alignment"],
            "excluded_pages": (safety or {}).get("excluded_page_numbers", []),
            "chunks_per_page": dict(sorted(by_page.items())), "chunk_count": len(chunks),
            "checks": checks, "projection_valid": True}, projection


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--raw-ocr", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    raw = json.loads(args.raw_ocr.read_text())
    original_hash = orchestrator.canonical_hash(raw)
    source = subprocess.check_output(["git", "show", BASELINE + ":" + MODULE], text=True)
    node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == "_table_alignment_key")
    namespace = dict(vars(orchestrator))
    exec(compile(ast.Module(body=[node], type_ignores=[]), "baseline-alignment", "exec"), namespace)
    before, _ = replay(args.pdf, raw, namespace["_table_alignment_key"])
    after, projection = replay(args.pdf, raw, orchestrator._table_alignment_key)
    assert before["excluded_pages"] == [2, 4]
    assert not before["checks"]["table_3_1"] and not before["checks"]["injection_paragraph"]
    assert after["excluded_pages"] == [] and all(after["checks"].values())
    assert orchestrator.canonical_hash(raw) == original_hash
    report = {"baseline": BASELINE, "source_pdf_sha256": hashlib.sha256(args.pdf.read_bytes()).hexdigest(),
              "raw_ocr_file_sha256": hashlib.sha256(args.raw_ocr.read_bytes()).hexdigest(),
              "before": before, "after": after, "raw_ocr_unchanged": True,
              "model_calls": 0, "database_writes": 0, "production_activation": False,
              "scope": "saved OCR replay through parsing gates, IR, annotation and Projection v3; no visual enrichment"}
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "replay-result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    (args.output_dir / "offline-projection.json").write_text(json.dumps(projection, ensure_ascii=False))
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
