"""Synthetic single-document protocol packs, never real model qualifications.

Receipts and decisions are constructed transport inputs. They exercise hash,
review, staging and source-grounding contracts without local capture files.
"""
import json
from pathlib import Path

from app.services import document_distillation_workbench as workbench


def build_run(root: Path, *, doc_type: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    source_id = ("ppi_expert_consensus_2022_single_doc_v1" if doc_type == "expert_consensus"
                 else "synthetic_guideline")
    packet = root / "synthetic-source.md"
    prompt = root / "synthetic-prompt.md"
    prompt.write_text("Constructed protocol test input; no external model was called.")
    packet.write_text("\n".join(
        f"\n## Synthetic section {i}\n- paragraph_id: p{i}\n- locator: synthetic:{i}\n"
        f"- page: {i}\n- verbatim_from_pdf_except_whitespace_normalization: true\n\n"
        f"Synthetic source statement {i}."
        for i in range(1, 11)))
    manifest = {
        "source_id": source_id, "source_doc_type": doc_type,
        "source_title": "Synthetic protocol document", "source_authority": "synthetic-tests",
        "source_packet_path": str(packet), "prompt_path": str(prompt),
        "source_packet_hash": workbench.sha256_uri_bytes(packet.read_bytes()),
        "prompt_hash": workbench.sha256_uri_bytes(prompt.read_bytes()),
        "commit_policy": "redacted_summary_only",
    }
    workbench.write_json(root / "source_manifest.json", manifest)
    types = (["administration", "conditional_indication"] if doc_type == "expert_consensus"
             else ["monitoring_recommendation", "other"])
    raw = {"source_id": source_id, "items": [
        {"source_record_id": f"synthetic-{i}", "item_type": types[(i - 1) % 2],
         "claim_text": f"Synthetic source statement {i}.",
         "source_ref_paragraph_ids": [f"p{i}"], "proposed_outlets": ["structured_rag"]}
        for i in range(1, 11)]}
    raw_path = workbench.raw_output_path(root, source_id)
    raw_path.parent.mkdir()
    raw_path.write_text("```json\n" + json.dumps(raw) + "\n```\n")
    workbench.seal_raw_receipt(root, model_or_agent="synthetic-test-double",
                               distiller_session_id="synthetic-distiller",
                               capture_method="constructed-test-fixture")
    artifacts = workbench.parse_raw(root)
    workbench.write_json(workbench.reviewer_decisions_path(root, source_id), {
        "reviewer_id": "synthetic-reviewer", "reviewer_session_id": "synthetic-review",
        "distiller_session_id": "synthetic-distiller", "review_independent_from_distiller": True,
        "decisions": [{"item_id": item["item_id"], "evidence_support": "direct",
                       "medical_usefulness": "useful", "outlet_correctness": "correct",
                       "field_quality": "complete", "action": "accept",
                       "review_note": "Constructed test decision", "reviewer_id": "synthetic-reviewer",
                       "reviewed_at": "2026-01-01T00:00:00Z",
                       "review_independent_from_distiller": True}
                      for item in artifacts["knowledge_items"]],
    })
    workbench.validate_pack(root)
    return root
