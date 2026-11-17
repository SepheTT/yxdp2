"""Comparison-only display decoding; never rewrite stored evidence or units."""
import re


# One explicit inventory. Unknown commands, letters, case, numbers, operators,
# units and script meaning stay literal; no NFKC, case folding or fuzzy match.
REFERENCE_MARKUP = {
    'wrappers': frozenset({'text', 'mathrm', 'mathbf', 'mathit', 'mathsf', 'mathtt'}),
    'symbols': {'geqslant': '≥', 'geq': '≥', 'leqslant': '≤', 'leq': '≤',
                'times': '×', 'pm': '±', 'sim': '~'},
    'characters': {'～': '~'},
    'delimiters': {r'\(': r'\)', '$': '$'},
}
_COMMAND = re.compile(r'\\([A-Za-z]+)')


def _group_end(text, start):
    depth, index = 0, start
    while index < len(text):
        if text[index] == '\\' and index + 1 < len(text):
            index += 2
            continue
        if text[index] == '{':
            depth += 1
        elif text[index] == '}':
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return None


def _escaped(text, index):
    before = index - 1
    while before >= 0 and text[before] == '\\':
        before -= 1
    return (index - before - 1) % 2 == 1


def normalize_reference_text(text, _depth=0):
    """Decode only the inventory above and ignore layout whitespace on both sides.

    Keep _ and ^: H_2 is not H2, and x^2 is not x_2. A braced single atom has
    the same script meaning as its unbraced spelling; multi-atom grouping stays.
    Malformed/unknown syntax is retained rather than guessed or discarded.
    """
    if _depth > 64:
        return text
    result, index = [], 0
    while index < len(text):
        delimiter = next((d for d in REFERENCE_MARKUP['delimiters'] if text.startswith(d, index)), None)
        if delimiter:
            closing = REFERENCE_MARKUP['delimiters'][delimiter]
            end = text.find(closing, index + len(delimiter))
            while end >= 0 and _escaped(text, end):
                end = text.find(closing, end + len(closing))
            if end >= 0:
                result.append(normalize_reference_text(text[index+len(delimiter):end], _depth+1))
                index = end + len(closing)
                continue
        if text[index] == '\\' and index+1 < len(text) and text[index+1] in '\\${}_^()':
            result.append(text[index:index+2])
            index += 2
            continue
        command = _COMMAND.match(text, index)
        if command:
            name = command[1]
            after = command.end()
            while after < len(text) and text[after].isspace():
                after += 1
            if name in REFERENCE_MARKUP['wrappers'] and after < len(text) and text[after] == '{':
                end = _group_end(text, after)
                if end is not None:
                    result.append(normalize_reference_text(text[after+1:end], _depth+1))
                    index = end + 1
                    continue
            if name in REFERENCE_MARKUP['symbols']:
                result.append(REFERENCE_MARKUP['symbols'][name])
            else:
                result.append(command[0])
            index = command.end()
            continue
        if text[index] in '_^':
            after = index + 1
            while after < len(text) and text[after].isspace():
                after += 1
            if after < len(text) and text[after] == '{':
                end = _group_end(text, after)
                if end is not None:
                    content = normalize_reference_text(text[after+1:end], _depth+1)
                    result.append(text[index] + (content if len(content) == 1 else '{'+content+'}'))
                    index = end + 1
                    continue
        result.append(REFERENCE_MARKUP['characters'].get(text[index], text[index]))
        index += 1
    return ''.join(c for part in result for c in part if not c.isspace())


def read_confirmed_reference_texts(conn, scope):
    """Internal exact read after the content API's authorization, in any lifecycle.

    validate_current checks identity/structure, not bytes. Reload every original
    through the canonical evidence owner and also verify its raw hash/length.
    """
    from app.services import authoring_reference_scope as owner
    from app.services.document_version_scope_service import resolve_document_version_scope
    from app.services.document_retrieval_gateway import fetch_evidence
    from app.services.tool_runtime.read_skill_kb_section_tool import ordered_children
    from app.services.content_release_contract import ContentReleaseError

    doc = scope['identity']['exact']['doc_id']
    resolved = resolve_document_version_scope(conn, [doc], require_projection=True)
    resolved.assert_v3_complete()
    exact = next(e for e in resolved.canonical_scopes if e.doc_id == doc)
    owner.validate_current(conn, exact, scope, ordered_children(conn, exact))
    ids = [r['chunk_id'] for r in scope['ranges']]
    hits = []
    for offset in range(0, len(ids), 8):
        hits.extend(fetch_evidence(conn, exact_chunk_ids=ids[offset:offset+8], exact_evidence_scope=exact))
    texts = {hit['chunk_id']:hit['text'] for hit in hits}
    if set(texts) != set(ids) or any(
            len(texts[r['chunk_id']]) != r['end'] or owner.text_hash(texts[r['chunk_id']]) != r['text_hash']
            for r in scope['ranges']):
        raise ContentReleaseError('general_skill_reference_current_text_invalid')
    return texts
