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


ORIGINAL_QUOTE_LINE = re.compile(
    r'^[ \t]*(?:[-*][ \t]+)?(?:依据原文|原文|引用原文)[ \t]*[:：][ \t]*(.+)$', re.M)
ITEM_HEADING_LINE = re.compile(
    r'^[ \t]*(?:#{1,6}[ \t]*)?(?:\d+[.、)）]|[-*][ \t]+)[ \t]*(?!依据|来源|引用|原文|审核对象原文|理由|检查项|说明)[^\s][^\n]*', re.M)


def object_original_quotes(text, records):
    """Resolve anonymous verbatim claims against host input, keeping locators strict.

    A named document/receipt in the same paragraph is a reference claim. It
    cannot be rescued by an identical input quote. Each anonymous claim must
    match a whole continuous span in one original field/passage; no fuzzy or
    cross-object concatenation. Return offsets so display audits use this same
    decision without changing visible text.
    """
    accepted = []
    for claim in ORIGINAL_QUOTE_LINE.finditer(text):
        prefix = re.split(r'\n[ \t]*\n', text[:claim.start()])[-1]
        # A new item starts its own citation context even without a blank line.
        item_starts = [h.start() for h in ITEM_HEADING_LINE.finditer(prefix)]
        if item_starts:
            prefix = prefix[item_starts[-1]:]
        if re.search(r'《[^》]+》|\[\[source:|\S+\.(?:pdf|docx?|md|txt)\b', prefix, re.I):
            continue
        raw = claim[1].strip()
        quoted = re.fullmatch(r'[“「"]([^”」"]+)[”」"]', raw)
        # Do not discard a second quote or invented suffix after a real quote.
        if raw[:1] in '“「"' and not quoted:
            continue
        quote = quoted[1] if quoted else raw
        if not quote or re.search(r'…|\.{3,}', quote):
            continue
        matches = []
        for row in records.get('rows', []):
            for column, value in row['fields'].items():
                if _compact(quote) in _compact(value):
                    matches.append(dict(kind='record', role='object_original', row=row['row'],
                                        column_name=column, value=value, quote=quote))
        if not matches:
            for passage in records.get('passages', []):
                if _compact(quote) in _compact(passage):
                    matches.append(dict(kind='record', role='object_original', row=1,
                                        column_name='审核对象原文', value=passage, quote=quote))
        if matches:
            accepted.append((claim.start(), claim.end(), matches))
    return accepted


def without_object_quotes(text, accepted):
    for start, end, _ in reversed(accepted):
        text = text[:start] + text[end:]
    return text


def record_basis(obj, text, *, rejected=None):
    located, remainder, invalid = _located_record_basis(obj, text)
    if invalid:
        if rejected is not None:
            rejected.append({'reason': 'record_quote_not_in_input'})
        return []
    text = remainder
    # Explicit object quotes are whole claims: a real drug name must never
    # rescue a fabricated dose or another object's text later in that quote.
    claims = []
    for line in text.splitlines():
        if '审核对象原文' in line:
            claim_text = line.split('审核对象原文', 1)[1]
            quoted = re.findall(r'[“「"\']([^”」"\'\n]+)[”」"\']', claim_text)
            if not quoted:
                unquoted = re.match(r'^\s*[:：]\s*(.+)', claim_text)
                # Without quote marks, ordinary field descriptions (e.g.
                # "原剂量80mg") retain the existing labelled-fact semantics.
                if unquoted and re.search(r'…|\.{3,}', unquoted.group(1)):
                    quoted = [unquoted.group(1)]
            claims.extend(quoted)
    if claims:
        basis = list(located)
        for quote in claims:
            matches = []
            for row in obj.get('rows', []):
                # A frozen row can expose drug/dose/frequency as separate cells.
                fields = row['fields']
                for column, value in fields.items():
                    if _quote_spans(quote, value, exact_only=True):
                        matches.append(dict(kind='record', row=row['row'], column_name=column,
                                            value=value, quote=quote))
                for raw_row in ('，'.join(str(v) for v in fields.values()),
                                '；'.join(f'{k}：{v}' for k, v in fields.items())):
                    if not matches and _quote_spans(quote, raw_row, exact_only=True):
                        matches.append(dict(kind='record', row=row['row'], column_name='原文',
                                            value=raw_row, quote=quote))
            if not matches:
                # Only original_records creates these host input scopes; it
                # keeps nested objects separate rather than joining flat rows.
                for passage in obj.get('passages', []):
                    if _quote_spans(quote, passage, exact_only=True):
                        first = _quote_parts(quote)[0]
                        row = next((r['row'] for r in obj.get('rows', []) if _quote_spans(
                            first, '，'.join(f'{k}：{v}' for k, v in r['fields'].items()), exact_only=True)),
                            next((r['row'] for r in obj.get('rows', [])), 1))
                        matches.append(dict(kind='record', row=row, column_name='审核对象原文',
                                            value=passage, quote=quote))
            if not matches:
                if rejected is not None:
                    rejected.append({'reason': 'record_quote_not_in_input'})
                return []
            basis.extend(matches)
        return basis
    # External evidence and the check heading cannot masquerade as input facts.
    lines = []
    for line in text.splitlines():
        if re.match(r'^\s*(?:总体|依据|来源|原文|引用原文|参考)', line):
            continue
        line = re.sub(r'^\s*\d+[.、)）]\s*[^\n：:]+[:：]\s*'
                      r'(?:不合理|合理|需人工)(?:[（(][^）)]*[）)])?[。.\s]*', '', line)
        lines.append(re.split(r'(?:依据|来源|引用原文)\s*[:：]', line)[0])
    reason = _compact('\n'.join(lines))
    basis = list(located)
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


_CELL_NUMBER = re.compile(r'([+-]?\d+(?:\.\d+)?)(岁|年|月|天|日|小时|分钟|秒|kg|g|mg|μg|ug|mL|ml|L|cm|mm|h|min|s|%)?')
_ROW_CELL = re.compile(r'(?:原表)?第\s*(\d+)\s*(?:[–—\-~～至]\s*(\d+)\s*)?行\s*([^：:\n]+)[:：]\s*')


def _same_cell(quote, value):
    """Whole-cell equality, optionally a common unit on a bare number.

    No conversion, rounding, synonyms or fuzzy match. Different explicit units
    remain different; a suffix cannot change any digit of the source value.
    """
    q, v = _compact(quote), _compact(value)
    if q == v:
        return True
    a, b = _CELL_NUMBER.fullmatch(q), _CELL_NUMBER.fullmatch(v)
    return bool(a and b and Decimal(a[1]) == Decimal(b[1])
                and (not a[2] or not b[2] or a[2] == b[2]))


def _located_record_basis(obj, text):
    basis, lines, invalid = [], [], False
    scopes = set()
    for line in text.splitlines():
        locators = list(_ROW_CELL.finditer(line))
        if not locators:
            # A labelled original-cell list may omit row numbers. Each member
            # must still equal a complete cell in this object's same column.
            listed = re.match(r'^\s*(?:[-*]\s*)?(?:(?:依据[:：]\s*)?审核对象原文[:：]\s*)?([^：:]+)[:：]\s*(.+)', line)
            if (listed and '、' in listed[2] and '《' not in line
                    and (any(listed[1].strip() in r['fields'] for r in obj.get('rows', []))
                         or '审核对象原文：' in line or '审核对象原文:' in line)):
                column = listed[1].strip()
                values = [v.strip().strip('“”「」"\'') for v in re.split(r'[（(]', listed[2], 1)[0].rstrip('。；;').split('、')]
                for quote in values:
                    matches = [dict(kind='record', row=r['row'], column_name=column,
                                    value=r['fields'][column], quote=quote) for r in obj.get('rows', [])
                               if quote and column in r['fields'] and _compact(quote) == _compact(r['fields'][column])]
                    if not matches:
                        invalid = True
                    scopes.update(repr(r.get('_object_scope')) for r in obj.get('rows', [])
                                  if any(b['row'] == r['row'] for b in matches))
                    basis.extend(matches)
                continue
            lines.append(line)
            continue
        for index, match in enumerate(locators):
            first, last = int(match[1]), int(match[2] or match[1])
            column = match[3].strip()
            segment = line[match.end():locators[index+1].start() if index+1 < len(locators) else len(line)].strip()
            # A trailing parenthetical explanation is not part of an unquoted
            # cell list. Quoted cells may themselves contain parentheses.
            explicit_quote = segment[:1] in '“「"\''
            if explicit_quote:
                quoted = re.match(r'[“「"\']([^”」"\']+)[”」"\']', segment)
                values = [quoted[1]] if quoted else []
                tail = segment[quoted.end():].strip() if quoted else ''
                if tail.startswith('、'):
                    values = [v.strip().strip('“”「」"\'') for v in
                              re.split(r'[（(]', segment, maxsplit=1)[0].rstrip('。；;').split('、')]
                    explicit_quote = False  # A list requires whole-cell equality.
                elif re.search(r'[“「"\']', tail):
                    # Additional quoted fields need their own row/column locator;
                    # the first real name must not rescue an unchecked fake dose.
                    invalid = True
            else:
                segment = re.split(r'[（(]', segment, maxsplit=1)[0].rstrip('。；;，, ')
                values = [v.strip().strip('“”「」"\'') for v in segment.split('、')]
            rows = [r for r in obj.get('rows', []) if first <= r['row'] <= last]
            if (first > last or not rows or not values or any(not v for v in values)
                    or len({repr(r.get('_object_scope')) for r in rows}) > 1):
                invalid = True
                continue
            for quote in values:
                matches = [dict(kind='record', row=r['row'], column_name=column,
                                value=r['fields'][column], quote=quote) for r in rows
                           if column in r['fields'] and (_same_cell(quote, r['fields'][column])
                               or explicit_quote and not _CELL_NUMBER.fullmatch(_compact(quote))
                               and _compact(quote) in _compact(r['fields'][column]))]
                if not matches:
                    invalid = True
                scopes.update(repr(r.get('_object_scope')) for r in rows if any(b['row'] == r['row'] for b in matches))
                basis.extend(matches)
        # Never let a failed located quote fall back to an unlocated drug name.
    return basis, '\n'.join(lines), invalid or len(scopes) > 1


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


def _quote_spans(quote, excerpt, *, exact_only=False):
    """A quote is supported when it is (nearly) verbatim delivered text.

    Each ellipsis-delimited part must match after the preceding part: exact
    containment after typography normalisation, or >=90% of its characters
    with every number present in its matched span. Short parts are exact only.
    Enumerators and sub/superscript styling may differ; doses may not.
    """
    e = _passage_text(str(excerpt).translate(_SUPERSCRIPT))
    parts = _quote_parts(str(quote))
    spans, cursor = [], 0
    for part in parts:
        q = _passage_text(part.translate(_SUPERSCRIPT))
        if not q:
            return []
        start = e.find(q, cursor)
        if start >= 0:
            end = start + len(q)
        else:
            if exact_only or len(q) < 10:
                return []
            blocks = [b for b in SequenceMatcher(None, q, e[cursor:], autojunk=False).get_matching_blocks() if b.size]
            if not blocks or sum(b.size for b in blocks) / len(q) < 0.9:
                return []
            start, end = cursor + blocks[0].b, cursor + blocks[-1].b + blocks[-1].size
            numbers = re.findall(r'\d+(?:\.\d+)?', q)
            excerpt_numbers = set(re.findall(r'\d+(?:\.\d+)?', e[start:end]))
            if any(n not in excerpt_numbers for n in numbers):
                return []
        spans.append((start, end))
        cursor = end
    return spans


def _quote_supported(quote, excerpt):
    """Every ellipsis-delimited part must match in order in one original."""
    return bool(_quote_spans(quote, excerpt))


def _quote_parts(quote):
    quote = re.sub(r'\[\[source:[^\]]+\]\]', '', quote).strip().strip('“”「」"')
    return [part.strip() for part in re.split(r'…+|\.{3,}', quote) if part.strip()]


def delivered_quote_offsets(quote, excerpt):
    """Unique exact passage locations in original character coordinates.

    Evidence matching accepts typography and ordered ellipses. Ownership must
    use the same typography, but never guess a fuzzy or repeated location.
    """
    indexed = [(c, i) for i, c in enumerate(str(excerpt)) if not c.isspace()]
    compact = ''.join(c for c, _ in indexed)
    removed = set()
    for match in re.finditer(r'(?:\^\{)?[\[［]\d+(?:[-,，]\d+)*[\]］](?:\})?', compact):
        removed.update(range(match.start(), match.end()))
    indexed = [v for i, v in enumerate(indexed) if i not in removed]
    compact = ''.join(c for c, _ in indexed)
    removed = set()
    for match in re.finditer(r'[_^]\{([^{}]{1,12})\}', compact):
        removed.update((match.start(), match.start()+1, match.end()-1))
    indexed = [(c.translate(_SUPERSCRIPT).translate(_PUNCT), i)
               for n, (c, i) in enumerate(indexed) if n not in removed]
    normalized = ''.join(c for c, _ in indexed)
    cursor, result = 0, []
    for part in _quote_parts(quote):
        needle = _passage_text(part.translate(_SUPERSCRIPT))
        if not needle:
            return []
        start = normalized.find(needle, cursor)
        if start < 0 or normalized.find(needle, start+1) >= 0:
            return []
        end = start + len(needle)
        result.append((indexed[start][1], indexed[end-1][1]+1))
        cursor = end
    return result


def delivered_quote_basis(quote, source, read_windows=()):
    """Only exact ordered text may cross units in one host-returned window.

    A ref anchors the first unit of the quote. Never join separate reads,
    skip a unit, cross document/page identity, or use fuzzy matching across
    units. Windows retain actual returned spans, including long/re-read text
    that the display registry's bounded, idempotent excerpt cannot represent.
    """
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
            spans = _quote_spans(quote, ''.join(texts), exact_only=True)
            if not spans or spans[0][0] >= len(texts[0]):
                continue
            offset, used = 0, []
            for s, text in zip(contiguous, texts):
                if any(offset < end and offset+len(text) > start for start, end in spans):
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


def child_basis(text, sources, child_run_id, *, read_windows=(), quote_names_document=False):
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
            matches = [bound for s in candidates
                       if (bound := delivered_quote_basis(quote, s, read_windows))]
            if not matches:
                rejected.append({'reason': 'child_quote_not_delivered'})
            for bound in matches:
                for source, supported_quote in bound:
                    selected[source['source_ref']] = (source, supported_quote)
        if not quotes:
            for source in candidates:
                selected[source['source_ref']] = (source, source['excerpt'])

    # Titles and optional pages identify only this finding's deliveries. Never
    # fall back to all child sources when there is no citation.
    citations = list(re.finditer(r'《([^》]{1,160})》(?:\s*[,，]?\s*第\s*(\d+)\s*页)?', text))
    cited_documents = {}

    def documents_for(citation, suffix):
        named = [s for s in sources if _same_document(citation.group(1), s['document_name'], _canonical_title)]
        if named or not quote_names_document:
            return named
        # A misspelled title still names the one delivered document whose
        # passage it quotes; titles and pages never match on their own.
        quotes = [*_inline_quotes(suffix.split('\n')[0]),
                  *(_explicit_quote(q.group(1)) for q in ORIGINAL_QUOTE_LINE.finditer(suffix))]
        owners = {s['document_name'] for s in sources for q in quotes if delivered_quote_basis(q, s, read_windows)}
        return [s for s in sources if s['document_name'] in owners] if len(owners) == 1 else []

    for index, citation in enumerate(citations):
        end = citations[index+1].start() if index+1 < len(citations) else len(text)
        suffix = text[citation.end():end]
        document_sources = cited_documents[citation.start()] = documents_for(citation, suffix)
        if _unavailable(text[:citation.start()], suffix):
            continue
        title, page = citation.group(1), citation.group(2)
        candidates = [s for s in document_sources if page is None or s['page_no'] == int(page)]
        first_line = suffix.split('\n')[0]
        quoted_here = bool(_inline_quotes(first_line)) or bool(
            ORIGINAL_QUOTE_LINE.search(suffix))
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
        explicit = [_explicit_quote(q[1]) for q in ORIGINAL_QUOTE_LINE.finditer(suffix)]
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
    for quote_match in ORIGINAL_QUOTE_LINE.finditer(text):
        quote = _explicit_quote(quote_match.group(1))
        prior = [c for c in citations if c.end() < quote_match.start()]
        candidates = sources
        if prior:
            citation = prior[-1]
            if not _unavailable(text[:citation.start()], text[citation.end():quote_match.start()]):
                candidates = [s for s in cited_documents[citation.start()]
                              if citation.group(2) is None or s['page_no'] == int(citation.group(2))]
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
