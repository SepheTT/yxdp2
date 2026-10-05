"""Presentation-only removal of explicit model self-talk, after validation.

English language/length is never a rejection signal: drug names, abbreviations
and guideline quotations are clinical content. Positive meta-instruction cues
start a contaminated suffix; Chinese clinical paragraphs after it survive.
"""
import re


SELF_TALK = re.compile(
    r"\blet['’]s\s+(?:look at the instructions|think|reason|check the (?:prompt|instructions))\b"
    r"|\bI\s+(?:will|should|must|need to)\s+(?:mark|output|return|classify|answer|follow|decide|produce)\b"
    r"|\bwith caution\?"
    r"|\b(?:the|these)\s+(?:prompt|instructions)\s+(?:says?|requires?|tells?)\b"
    r"|\bwe need to\s+(?:output|return|follow|answer|produce)\b",
    re.I,
)
QUOTED = re.compile(r'“[^”]*”|‘[^’]*’|「[^」]*」|"(?:\\.|[^"\\])*"|(?<!\w)\'[^\'\n]+\'(?!\w)', re.S)
CITATION_LABEL = re.compile(r'(?:指南(?:英文)?原文|原文引用|引用|guideline\s*(?:quote|states?)|quote)\s*[:：]?\s*$', re.I)
CITED_LINE = re.compile(r'(?:指南(?:英文)?原文|原文引用|guideline\s*(?:quote|states?)|quote)\s*[:：][^\n]*', re.I)


def clean_text(text):
    quoted = list(QUOTED.finditer(text))
    protected = [(m.start(), m.end()) for m in quoted
                 if CITATION_LABEL.search(text[max(0, m.start() - 32):m.start()])]
    protected.extend((m.start(), m.end()) for m in CITED_LINE.finditer(text))
    # A phrase such as "Use with caution?" inside a direct quotation is not
    # self-talk merely because it contains one of the same words.
    trigger_protection = protected + [(m.start(), m.end()) for m in quoted]
    marker = next((m for m in SELF_TALK.finditer(text)
                   if not any(a <= m.start() < b for a, b in trigger_protection)), None)
    if marker is None:
        return text, False
    start = marker.start()
    # Include an English lead-in in the same sentence, but retain the preceding
    # clinical Chinese statement. Quoted clinical text is never cut here.
    boundary = max(text.rfind(c, 0, start) for c in ('。', '；', '\n')) + 1
    lead = text[boundary:start]
    if not re.search(r'[\u3400-\u9fff]', lead) and not any(a < start and b > boundary for a, b in protected):
        start = boundary
    # Self-talk can contain Chinese verdict labels. Only a new paragraph that
    # begins with Chinese clinical prose is a safe resumption boundary.
    end = len(text)
    for paragraph in re.finditer(r'\n\s*(?=[\u3400-\u9fff])', text[marker.end():]):
        candidate = marker.end() + paragraph.end()
        remainder = text[candidate:]
        if not SELF_TALK.search(remainder):
            end = candidate
            break
    # Preserve a separately labelled direct guideline quotation after the
    # contamination, even if it is entirely English.
    for a, _ in protected:
        if a > marker.start():
            label = max(text.rfind(c, marker.end(), a) for c in ('。', '；', '\n')) + 1
            end = min(end, max(marker.end(), label))
            break
    cleaned = (text[:start].rstrip() + ('\n' + text[end:].lstrip() if end < len(text) else '')).strip()
    return cleaned, True


def clean_result(result):
    from app.services.table_review_result_contract import TEXT_RUNAWAY_GUARD_CHARS, TEXT_TRUNCATION_MARKER
    for check in result.get('checks', []):
        for field in ('reason', 'recommendation'):
            if isinstance(check.get(field), str):
                text, changed = clean_text(check[field])
                if changed:
                    check[field] = text
                    check['reason_cleaned'] = True
                    result['reason_cleaned'] = True
                if len(check[field]) > TEXT_RUNAWAY_GUARD_CHARS:
                    check[field] = check[field][:TEXT_RUNAWAY_GUARD_CHARS - len(TEXT_TRUNCATION_MARKER)] + TEXT_TRUNCATION_MARKER
                    check[field + '_truncated'] = True
    return result
