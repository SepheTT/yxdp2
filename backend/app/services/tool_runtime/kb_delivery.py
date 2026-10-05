"""One shared emergency bound; citation text excludes the host notice."""
MAX_KB_CHUNK_CHARS = 4000
TRUNCATION_NOTICE = '（已截断）'


def render_chunk(text):
    text = str(text or '')
    if len(text) <= MAX_KB_CHUNK_CHARS:
        return dict(content=text)
    return dict(content=text[:MAX_KB_CHUNK_CHARS] + TRUNCATION_NOTICE,
                truncated=True, original_chars=len(text), delivered_start=0,
                delivered_end=MAX_KB_CHUNK_CHARS)


def delivered_text(item):
    text = str(item.get('content') or item.get('quote_text') or '')
    if item.get('truncated') is True and type(item.get('delivered_end')) is int:
        return text[:item['delivered_end']]
    return text
