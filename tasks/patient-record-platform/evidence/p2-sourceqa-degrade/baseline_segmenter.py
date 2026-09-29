"""Segmentation-only baseline copied from e2890ae584ea839f1ab11dbff577f5577854762e."""

import re

from app.services import document_source_limited_explanation_service as review

_CITATION = re.compile(r'\[(S[1-9][0-9]*)\]')

_LIST_LINE = re.compile(r'^\s*(?:[-*+]\s+|\d+[.)、]\s*|[（(]\d+[）)]\s*)')

def _colon_intro(content):
    return re.sub(r'(?:\[(?:S[1-9][0-9]*)\]\s*)+$', '', content.strip()).rstrip().endswith(('：', ':'))

def _list_or_table(content):
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    if not lines:
        return False
    if all(_LIST_LINE.match(line) for line in lines):
        return True
    return (all('|' in line for line in lines)
            and any('-' in line and re.fullmatch(r'[\s|:\-]+', line) for line in lines))

def _intro_list_pieces(intro, listed):
    """Repeat the cited introduction on each line-bounded review segment."""
    lines = listed.splitlines(keepends=True)
    prefix = intro.rstrip('\n') + '\n\n'
    pieces, current = [], prefix
    for line in lines:
        if len(current) + len(line) > review.MAX_SEGMENT_CHARS and current != prefix:
            pieces.append(current)
            current = prefix
        if len(current) + len(line) > review.MAX_SEGMENT_CHARS:
            raise ValueError('limited_explanation_candidate_invalid')
        current += line
    pieces.append(current)
    return pieces

def _candidate_from_answer_body(body):
    """Freeze cited paragraphs; keep uncited prose as withheld draft remarks."""
    texts, start = [], 0
    for separator in re.finditer(r'\n[ \t]*\n+', body):
        if body[start:separator.start()].strip():
            texts.append(body[start:separator.end()])
            start = separator.end()
    tail = body[start:]
    if tail.strip() or not texts:
        texts.append(tail)
    else:
        texts[-1] += tail
    segments, remarks = [], []
    index = 0
    while index < len(texts):
        content = texts[index]
        refs = list(dict.fromkeys(re.findall(r'\[(S[1-9][0-9]*)\]', content)))
        if not refs:
            remarks.append({'original_segment_index': index, 'text': content,
                            'evidence_refs': [], 'publication_status': 'withheld_untrusted_draft'})
            index += 1
            continue
        following = texts[index + 1] if index + 1 < len(texts) else None
        if following and _colon_intro(content) and not _CITATION.search(following) and _list_or_table(following):
            if len(refs) > review.MAX_EVIDENCE_REFS_PER_SEGMENT:
                raise ValueError('limited_explanation_candidate_invalid')
            for piece in _intro_list_pieces(content, following):
                segments.append({'segment_id': f'segment-{len(segments) + 1}',
                                 'text': piece, 'evidence_unit_refs': refs})
            index += 2
            continue
        # A paragraph may cite more units than the shared candidate protocol
        # permits per segment. Split only at its existing line boundaries.
        pieces, current, current_refs = [], '', []
        for line in content.splitlines(keepends=True):
            line_refs = re.findall(r'\[(S[1-9][0-9]*)\]', line)
            combined = list(dict.fromkeys([*current_refs, *line_refs]))
            if len(combined) > review.MAX_EVIDENCE_REFS_PER_SEGMENT and current_refs:
                pieces.append((current, current_refs))
                current, current_refs = line, list(dict.fromkeys(line_refs))
            else:
                current += line
                current_refs = combined
            if len(current_refs) > review.MAX_EVIDENCE_REFS_PER_SEGMENT:
                raise ValueError('limited_explanation_candidate_invalid')
        pieces.append((current, current_refs))
        for text, local_refs in pieces:
            if not local_refs or len(text) > review.MAX_SEGMENT_CHARS:
                raise ValueError('limited_explanation_candidate_invalid')
            segments.append({'segment_id': f'segment-{len(segments) + 1}',
                             'text': text, 'evidence_unit_refs': local_refs})
        index += 1
    if len(segments) > review.MAX_SEGMENTS or sum(len(row['text']) for row in segments) > review.MAX_TOTAL_CHARS:
        raise ValueError('limited_explanation_candidate_invalid')
    return {'segments': segments, 'untrusted_draft_remarks': remarks}
