"""Replay captured sources through real parser/IR/projection builders, offline.

Inputs are the four source files and their hash-verified capture metadata.
Does not write business data, call models, embed text, or contact OCR services.
"""
import argparse
import hashlib
import json
import unicodedata
from pathlib import Path

from app.parsing.non_pdf_parser import parse_non_pdf_document
from app.services.document_parse_orchestrator_service import replay_mineru_payload
from app.services.document_distillation_pipeline import build_source_packet
from app.services.document_distillation_ir_service import build_document_ir
from app.services.document_table_page_safety_service import filter_parse_result_for_table_page_safety
from app.services.document_structure_annotation_service import build_document_structure_annotation
from app.services.document_retrieval_projection_service import build_document_retrieval_projection_v3, rebuild_v3_evidence_text


def check(root: Path):
    results = []
    for name in ("fungal", "biliary", "prescription", "pharmacy"):
        meta = json.loads((root / f"{name}.metadata.json").read_text())
        is_pdf = name in ("fungal", "biliary")
        path = root / (name + (".pdf" if is_pdf else ".doc"))
        if hashlib.sha256(path.read_bytes()).hexdigest() != meta["file_sha256"].removeprefix("sha256:"):
            raise ValueError(f"{name}: source file changed")
        if is_pdf:
            raw = json.loads((root / f"{name}.raw_ocr_payload.json").read_text())
            saved_manifest = json.loads((root / f"{name}.manifest.json").read_text())
            parsed, _ = replay_mineru_payload(source_path=path, raw_payload=raw,
                expected_file_sha256=meta["file_sha256"], expected_raw_hash=saved_manifest["raw_artifact_hash"])
            parsed = filter_parse_result_for_table_page_safety(parsed)
        else:
            parsed = parse_non_pdf_document(path)
        if not parsed.text or parsed.parse_status == "failed":
            raise ValueError(f"{name}: {parsed.parse_status} {parsed.metadata}")
        manifest = {"source_id": meta["doc_id"], "source_document_id": meta["doc_id"],
            "source_title": meta["doc_title"], "parse_run_id": "replay-" + name,
            "source_file_sha256": meta["file_sha256"], "parse_strategy": "mineru_table_first" if is_pdf else "fast"}
        packet, _ = build_source_packet(manifest, parsed)
        ir = build_document_ir(manifest=manifest, source_packet=packet, parsed=parsed, source_path=path)
        annotation = build_document_structure_annotation(ir, source_document_id=meta["doc_id"],
            parse_run_id=manifest["parse_run_id"], annotation_id="replay-annotation")
        projection = build_document_retrieval_projection_v3(ir, annotation,
            source_document_id=meta["doc_id"], parse_run_id=manifest["parse_run_id"], projection_id="replay-projection",
            embedding_identity={"model": "offline-fixture", "revision": "1", "dimension": 8})
        for chunk in projection["chunks"]:
            assert rebuild_v3_evidence_text(ir, chunk) == chunk["evidence_text"]
        for key, value in (("rebuilt-ir", ir), ("projection", projection)):
            (root / f"{name}.{key}.json").write_text(json.dumps(value, ensure_ascii=False))
        target_page = {"fungal": 4, "biliary": 3}.get(name)
        target = "\n".join(c["evidence_text"] for c in projection["chunks"] if not target_page or c["page_no"] == target_page)
        needles = {"fungal": ["proven", "probable", "possible", "和（或）"],
                   "biliary": ["经验", "头孢"], "prescription": ["处方审核"], "pharmacy": ["药事管理"]}[name]
        checks = {n: unicodedata.normalize("NFKC", n) in unicodedata.normalize("NFKC", target) for n in needles}
        result = {"document": name, "source_sha256": meta["file_sha256"], "characters": len(parsed.text),
            "blocks": len(ir["blocks"]), "tables": len(ir["tables"]), "chunks": len(projection["chunks"]),
            "target_page": target_page, "content_checks": checks, "exact_chunk_reconstruction": True}
        results.append(result)
        print(json.dumps(result, ensure_ascii=False), flush=True)
        if not all(checks.values()):
            raise ValueError(f"{name}: target content missing")
    (root / "replay-results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture_directory", type=Path)
    check(parser.parse_args().capture_directory)
