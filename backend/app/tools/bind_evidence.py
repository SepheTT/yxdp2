from __future__ import annotations


def bind_evidence(finding: dict, evidence_chunks: list[dict]) -> list[dict]:
    if not evidence_chunks:
        return []
    bound: list[dict] = []
    for idx, chunk in enumerate(evidence_chunks[:2]):
        bound.append(
            {
                "evidence_id": f"ev_{finding['finding_id']}_{idx}",
                "doc_title": chunk.get("doc_title") or "case_record.pdf",
                "doc_version": chunk.get("doc_version") or "uploaded",
                "page_no": chunk.get("page_no"),
                "paragraph_id": chunk.get("paragraph_id"),
                "quote_text": chunk.get("text", "")[:180],
                "retrieval_score": 0.9 - idx * 0.08,
            }
        )
    return bound
