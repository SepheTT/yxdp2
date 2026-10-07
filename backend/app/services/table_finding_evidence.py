"""Generic finding-local evidence binding from frozen input and child receipts.

These matches prove provenance, not the reviewer's domain judgement. Callers
must supply only this object's captured, verified child deliveries.
"""
import re
from decimal import Decimal
from difflib import SequenceMatcher


def _compact(text):
    return re.sub(r'\s+', '', str(text))


_PUNCT = str.maketrans({'，': ',', '；': ';', '：': ':', '（': '(', '）': ')', '。': '.', '、': ',',
                        '“': '"', '”': '"', '‘': "'", '’': "'", '－': '-', '—': '-', '～': '~'})


def _passage_text(text):
    # Source PDFs render reference markers as ^{[75]} or [75] and sub/superscripts
    # as H_{2}RA / m^{2}. They are typography, not claimed content; preserve
    # every other word/number. Full/half-width punctuation is equivalent.
    text = re.sub(r'(?:\^\{)?[\[［]\d+(?:[-,，]\d+)*[\]］](?:\})?', '', _compact(text))
    text = re.sub(r'[_^]\{([^{}]{1,12})\}', r'\1', text)
    return text.translate(_PUNCT)


def _same_document(cited, delivered, canonical):
    # A short title ("处方管理办法") names the delivered file ("部门规章-处方管理办法.pdf").
    a, b = canonical(cited), canonical(delivered)
    # Printed edition parentheses and filename middle dots are typography;
    # keep all words and edition digits so another year/document still fails.
    typography = lambda title: re.sub(r'[\s·•()（）]', '', title)
    return bool(a) and (a == b or (len(a) >= 4 and a in b)
                        or typography(a) == typography(b))


def record_basis(obj, text):
    # External evidence and the check heading cannot masquerade as input facts.
    lines = []
    for line in text.splitlines():
        if re.match(r'^\s*(?:总体|依据|来源|原文|引用原文|参考)', line):
            continue
        line = re.sub(r'^\s*\d+[.、)）]\s*[^\n：:]+[:：]\s*'
                      r'(?:不合理|合理|需人工)(?:[（(][^）)]*[）)])?[。.\s]*', '', line)
        lines.append(re.split(r'(?:依据|来源|引用原文)\s*[:：]', line)[0])
    reason = _compact('\n'.join(lines))
    basis = []
    for row in obj.get('rows', []):
        for column, value in row['fields'].items():
            raw = _compact(value)
            if not raw:
                continue
            quote = ''
            if re.fullmatch(r'[+-]?\d+(?:\.\d+)?', raw):
                # Bare numbers in headings, thresholds or unrelated fields are
                # not facts. Numeric equivalence needs an explicit column label.
                for match in re.finditer(re.escape(column) + r'(?:为|是|[:：=])?([+-]?\d+(?:\.\d+)?)', reason):
                    if Decimal(match.group(1)) == Decimal(raw):
                        quote = match.group(1)
                        break
            elif re.search(r'[\u3400-\u9fff]', raw):
                if len(raw) >= 2 and raw in reason:
                    quote = raw
                else:
                    # Literal fragments support shortened names and one fact
                    # within a multi-fact cell; no synonym/domain inference.
                    match = SequenceMatcher(None, raw, reason, autojunk=False).find_longest_match()
                    fragment = raw[match.a:match.a+match.size]
                    if len(re.findall(r'[\u3400-\u9fff]', fragment)) >= 4:
                        quote = fragment
            else:
                match = re.search(r'(?<![A-Za-z0-9.])' + re.escape(raw) + r'(?![A-Za-z0-9.])', reason, re.I)
                if match:
                    quote = match.group()
            if quote:
                basis.append(dict(kind='record', row=row['row'], column_name=column,
                                  value=value, quote=quote))
    return basis


def _unavailable(prefix, suffix):
    # Scope absence to the current clause. A subsequent affirmative return
    # starts a new claim even when it is on the same line.
    clause = re.split(r'[。；;\n]', prefix)[-1]
    claims = list(re.finditer(r'未[^。；;《》]{0,16}(?:返回|检索到|获取|获得)|'
                             r'查不到|缺乏|需(?:人工)?(?:补查|查|核对)|需要核对|'
                             r'已返回|已获得|检索返回', clause))
    tail = re.split(r'[。；;\n]', suffix)[0]
    return bool((claims and re.match(r'未|查不到|缺乏|需', claims[-1].group()))
                or re.search(r'未[^。；;《》]{0,20}(?:返回|检索到|获取|获得)|未直接用于本项判定', tail))


_SUPERSCRIPT = str.maketrans('⁰¹²³⁴⁵⁶⁷⁸⁹⁻₀₁₂₃₄₅₆₇₈₉', '0123456789-0123456789')


def _quote_supported(quote, excerpt):
    """A quote is supported when it is (nearly) verbatim delivered text.

    Exact containment after typography normalisation, or >=90% of the quote's
    characters found in order in one delivered excerpt with every number of
    the quote present in that excerpt. Enumerators, punctuation and
    sub/superscript styling may differ; doses, pages and other numbers may not.
    """
    q = _passage_text(str(quote).translate(_SUPERSCRIPT))
    e = _passage_text(str(excerpt).translate(_SUPERSCRIPT))
    if not q:
        return False
    if q in e:
        return True
    if len(q) < 10:
        return False
    numbers = re.findall(r'\d+(?:\.\d+)?', q)
    excerpt_numbers = set(re.findall(r'\d+(?:\.\d+)?', e))
    if any(n not in excerpt_numbers for n in numbers):
        return False
    blocks = SequenceMatcher(None, q, e, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks) / len(q) >= 0.9


def _quote_parts(quote):
    quote = re.sub(r'\[\[source:[^\]]+\]\]', '', quote).strip().strip('“”「」"')
    return [part.strip() for part in re.split(r'…+|\.{3,}', quote) if part.strip()]


def delivered_quote_basis(quote, source, read_windows=()):
    """Only exact ordered text may cross units in one host-returned window.

    A ref anchors the first unit of the quote. Never join separate reads,
    skip a unit, cross document/page identity, or use fuzzy matching across
    units. Windows retain actual returned spans, including long/re-read text
    that the display registry's bounded, idempotent excerpt cannot represent.
    """
    q = _passage_text(quote.translate(_SUPERSCRIPT))
    for window in read_windows:
        for index, item in enumerate(window):
            if item['source_ref'] != source['source_ref']:
                continue
            contiguous = []
            for next_item in window[index:]:
                if (next_item['document_id'], next_item['page_no']) != (source['document_id'], source['page_no']):
                    break
                contiguous.append(next_item)
            texts = [_passage_text(s['excerpt'].translate(_SUPERSCRIPT)) for s in contiguous]
            start = ''.join(texts).find(q) if q else -1
            if start < 0 or start >= len(texts[0]):
                continue
            end, offset, used = start+len(q), 0, []
            for s, text in zip(contiguous, texts):
                if offset < end and offset+len(text) > start:
                    used.append(s)
                offset += len(text)
            return [(s, quote if len(used) == 1 else s['excerpt']) for s in used]
    if _quote_supported(quote, source['excerpt']):
        return [(source, quote)]
    return []


def _explicit_quote(value):
    quoted = re.match(r'[“「"]([^”」"]+)[”」"]', value.strip())
    return quoted.group(1) if quoted else value


def _inline_quotes(segment):
    # Only a passage immediately following the locator, or explicitly labelled
    # as verbatim text, is a quote claim. Later quoted words in reasoning (e.g.
    # "说明书未提及") must not turn a bare title mention into evidence.
    return re.findall(r'(?:^\s*[:：,，]?\s*|(?:原文|表述)\s*[:：]\s*)'
                      r'[“「"]([^”」"]+)[”」"]', segment)


def child_basis(text, sources, child_run_id, *, read_windows=()):
    from app.services.tool_runtime.kb_citation_audit import _canonical_title

    # Treat bare filenames exactly like book-title citations, including unknown
    # files/pages. Leave existing brackets untouched.
    parts = re.split(r'(《[^》]*》)', text)
    for index, part in enumerate(parts):
        if part.startswith('《'):
            continue
        for name in sorted({s['document_name'] for s in sources if ' ' in s['document_name']
                            and re.search(r'\.(?:pdf|docx?|md|txt)$', s['document_name'], re.I)}, key=len, reverse=True):
            part = part.replace(name, '《' + name + '》')
        parts[index] = part
    text = ''.join(part if part.startswith('《') else re.sub(
        r'([^\s《》“”「」"\'：:，,；;]+\.(?:pdf|docx?|md|txt))', r'《\1》', part, flags=re.I)
        for part in re.split(r'(《[^》]*》)', ''.join(parts)))
    selected = {}
    rejected = []

    def bind(candidates, quotes=()):
        for quote in quotes:
            parts = _quote_parts(quote)
            matches = [s for s in candidates if parts and all(
                delivered_quote_basis(part, s, read_windows) for part in parts)]
            if not matches:
                rejected.append({'reason': 'child_quote_not_delivered'})
            for source in matches:
                selected[source['source_ref']] = (source, quote)
        if not quotes:
            for source in candidates:
                selected[source['source_ref']] = (source, source['excerpt'])

    # Titles and optional pages identify only this finding's deliveries. Never
    # fall back to all child sources when there is no citation.
    citations = list(re.finditer(r'《([^》]{1,160})》(?:\s*[,，]?\s*第\s*(\d+)\s*页)?', text))
    for index, citation in enumerate(citations):
        end = citations[index+1].start() if index+1 < len(citations) else len(text)
        suffix = text[citation.end():end]
        if _unavailable(text[:citation.start()], suffix):
            continue
        title, page = citation.group(1), citation.group(2)
        document_sources = [s for s in sources if _same_document(title, s['document_name'], _canonical_title)]
        candidates = [s for s in document_sources if page is None or s['page_no'] == int(page)]
        first_line = suffix.split('\n')[0]
        quoted_here = bool(_inline_quotes(first_line)) or bool(
            re.search(r'^[ \t]*(?:依据原文|原文|引用原文)[ \t]*[:：]', suffix, re.M))
        if page is None and not quoted_here:
            # A bare title mention in reasoning claims no page or text; it is
            # not evidence, and not a false citation either.
            continue
        if not candidates:
            rejected.append(dict(document_name=title, page_no=int(page) if page else None,
                                 reason='child_visible_citation_rejected'))
            continue
        # Inline "第N页原文：“...”" and "第N页：“...”" quotes,
        # plus explicit quote lines belonging to this citation.
        # "《文件》第5页：...以及第10页：..." inherits the title,
        # but each page/quote is matched independently.
        extra_pages = list(re.finditer(r'第\s*(\d+)\s*页', suffix.split('\n')[0]))
        segments = [(page, suffix[:extra_pages[0].start()] if extra_pages else suffix.split('\n')[0])]
        segments.extend((p.group(1), suffix[p.end():extra_pages[k+1].start()
                            if k+1 < len(extra_pages) else len(suffix.split('\n')[0])])
                        for k, p in enumerate(extra_pages))
        explicit = [_explicit_quote(q) for q in re.findall(
            r'^[ \t]*(?:依据原文|原文|引用原文)[ \t]*[:：][ \t]*(.+)$', suffix, re.M)]
        for segment_page, segment in segments:
            inline = _inline_quotes(segment)
            matching = [s for s in document_sources if segment_page is None or s['page_no'] == int(segment_page)]
            if not matching:
                rejected.append(dict(document_name=title, page_no=int(segment_page),
                                     reason='child_visible_citation_rejected'))
            bind(matching, [*inline, *explicit] if segment_page == page else inline)

    for ref in re.findall(r'\[\[source:([^\]]+)\]\]', text):
        candidates = [s for s in sources if s['source_ref'] == ref]
        if not candidates:
            rejected.append(dict(source_ref=ref, reason='child_source_ref_unknown'))
        else:
            bind(candidates)

    # A quote without a named document can still uniquely match a delivered
    # passage. A claimed quote that matches none remains a rejected citation.
    for quote_match in re.finditer(r'^[ \t]*(?:依据原文|原文|引用原文)[ \t]*[:：][ \t]*(.+)$', text, re.M):
        quote = _explicit_quote(quote_match.group(1))
        prior = [c for c in citations if c.end() < quote_match.start()]
        candidates = sources
        if prior:
            citation = prior[-1]
            if not _unavailable(text[:citation.start()], text[citation.end():quote_match.start()]):
                candidates = [s for s in sources if _same_document(citation.group(1), s['document_name'], _canonical_title)
                              and (citation.group(2) is None or s['page_no'] == int(citation.group(2)))]
        bind(candidates, [quote])

    # Literal excerpts without a file locator can identify returned passages.
    if not citations:
        for source in sources:
            for quote in re.findall(r'[“「"]([^”」"\n]{8,})[”」"]', text):
                if _passage_text(quote) in _passage_text(source['excerpt']):
                    bind([source], [quote])
            excerpt = _compact(source['excerpt'])
            if len(excerpt) >= 8 and excerpt in _compact(text):
                bind([source])
    basis = [dict(kind='kb', source_ref=s['source_ref'], quote=quote,
                  document_id=s['document_id'], document_name=s['document_name'],
                  page_no=s['page_no'], child_run_id=child_run_id)
             for s, quote in selected.values()]
    return basis, rejected
