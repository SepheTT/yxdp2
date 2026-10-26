"""One shared emergency bound; citation text excludes the host notice."""
MAX_KB_CHUNK_CHARS = 4000
TRUNCATION_NOTICE = '（已截断）'


def render_chunk(text, *, max_chars=MAX_KB_CHUNK_CHARS):
    text = str(text or '')
    max_chars = max(1, min(int(max_chars), MAX_KB_CHUNK_CHARS))
    if len(text) <= max_chars:
        return dict(content=text)
    return dict(content=text[:max_chars] + TRUNCATION_NOTICE,
                truncated=True, original_chars=len(text), delivered_start=0,
                delivered_end=max_chars)


def delivered_text(item):
    text = str(item.get('content') or item.get('quote_text') or '')
    if item.get('truncated') is True and type(item.get('delivered_end')) is int:
        return text[:item['delivered_end']]
    return text


def figure_text_notice(hit):
    """Tell the model a figure-text hit is program-recognized text only."""
    if hit.get('source_type') != 'figure_text':
        return {}
    from app.services.document_evidence_status_service import FIGURE_TEXT_NOTICE
    return dict(notice=FIGURE_TEXT_NOTICE)
