"""Model-only, lossless section projection for ordinary text skills."""
import json

from app.services.material_blocks.run_budget import estimate_tokens

MODEL_RESULT_MAX_CHARS = 32000
CITATION_NOTICE = ('每个fragments子片段带自己的完整source_ref；同次读取中同一来源、同页连续交付的片段可逐字相接引用，'
                   '附起始片段的source_ref及逐字原文。不得跨来源、跨页、跳过中间片段或改写后拼接。')


def project_section_result(payload):
    results = payload.get('results')
    if not payload.get('ok') or not results:
        return payload
    titles = {r.get('doc_title') for r in results}
    if len(titles) != 1 or not all(isinstance(r.get('content'), str) for r in results):
        return payload
    # Group adjacent runs only, never reorder interleaved page/section paths.
    groups = []
    for result in results:
        page, path = result.get('page_no'), result.get('section_path', [])
        if not groups or (groups[-1]['page_no'], groups[-1]['section_path']) != (page, path):
            groups.append(dict(page_no=page, section_path=path, fragments=[]))
        groups[-1]['fragments'].append({k: v for k, v in result.items()
            if k not in ('doc_title', 'page_no', 'section_path')})
    progress = payload.get('reading_progress') or {}
    document = dict(doc_title=next(iter(titles)))
    if progress.get('document_id'):
        document['document_id'] = progress['document_id']
    projected = {k: v for k, v in payload.items() if k not in ('results', 'reading_progress')}
    projected.update(document=document, groups=groups, citation_notice=CITATION_NOTICE)
    if progress:
        projected['reading_progress'] = {k: v for k, v in progress.items()
            if k not in ('document_name', 'document_id')}
    return projected


def fits_remaining_request(budget, messages, tools, kwargs, tool_call_id, payload):
    candidate = [*messages, dict(role='tool', tool_call_id=tool_call_id,
        content=json.dumps(payload, ensure_ascii=False))]
    request = budget.payload(candidate, tools, kwargs)
    # Leave a small envelope margin for the other tool receipts in this batch.
    if estimate_tokens(request) + 512 > budget.max_input:
        return False
    return (budget.max_total_input is None
        or budget.total_input + budget.admission_tokens(request) + 512 <= budget.max_total_input)
