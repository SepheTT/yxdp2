"""Generic workflow evidence delivery: receipt identity and excerpt coverage."""
from dataclasses import dataclass
import json

class TableReviewProtocolError(ValueError):
    """Unusable model envelope is technical failure, not a clinical verdict."""

    def __init__(self, code, *, path='/', diagnostics=None):
        super().__init__(code)
        self.diagnostics = diagnostics if diagnostics is not None else [{'code': code, 'path': path}]

def _normalized(text: str) -> str:
    return " ".join(text.split())

@dataclass(frozen=True)
class GuidelineDelivery:
    run_id: str
    item_key: str
    registry_id: str
    source_ref: str
    text: str
    citation_id: str = ''

def bind_guideline_delivery(*, registry, run_id: str, item_key: str,
                            source_ref: str, delivered_text: str,
                            allowed_document_ids: frozenset[str], citation_id: str = '') -> GuidelineDelivery:
    """Host-only; catalogue entries/parent context cannot extend a receipt."""
    receipt = registry.get(source_ref)
    if (not run_id or not item_key or registry.run_id != run_id or receipt is None
            or receipt.registry_id != registry.registry_id
            or receipt.origin_run_id != run_id or receipt.runtime_owner != "workflow"
            or receipt.document_id not in allowed_document_ids
            or receipt.retrieval_tier != "canonical"
            or not receipt.parse_run_id or not receipt.projection_id
            or not receipt.page_no or not receipt.excerpt
           ):
        raise TableReviewProtocolError("guideline_receipt_identity_invalid")
    if (not isinstance(delivered_text, str) or not delivered_text.strip()
            or _normalized(delivered_text) not in _normalized(receipt.excerpt)):
        raise TableReviewProtocolError("guideline_delivery_outside_receipt")
    return GuidelineDelivery(run_id, item_key, registry.registry_id, source_ref, delivered_text, citation_id)

def render_guideline_passages(*, registry, run_id, item_key, hits, allowed_document_ids, max_chars):
    """Label only returned, receipt-covered text; truncate between whole entries.

    The exact JSON objects rendered here are checked again in the final judge
    prompt. Receipt catalog tails and retrieved-but-discarded hits are excluded.
    """
    passages = []
    for hit in hits:
        ref, text = hit['source_ref'], hit['excerpt']
        try:
            bind_guideline_delivery(registry=registry, run_id=run_id, item_key=item_key,
                source_ref=ref, delivered_text=text, allowed_document_ids=allowed_document_ids)
        except TableReviewProtocolError:
            continue
        receipt = registry.get(ref)
        entry = {'citation_id': f'[G{len(passages) + 1}]', 'source_ref': ref,
                 'document_name': receipt.document_name, 'page_no': receipt.page_no, 'excerpt': text,
                 **({"delivery_notice": "（已截断）"} if hit.get('truncated') else {})}
        if len(json.dumps(passages + [entry], ensure_ascii=False)) > max_chars:
            break
        passages.append(entry)
    return tuple(passages), json.dumps(passages, ensure_ascii=False)
