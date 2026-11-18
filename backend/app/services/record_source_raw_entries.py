"""Mechanical projection of declared source boundaries; no semantic inference."""
from copy import deepcopy
import hashlib
import json
import re

SCHEMA = 'raw-entry-projection/v1'
SPLIT = 'explicit-source-boundaries/v2'
_LABEL = re.compile(r'(?m)^[ \t#]*(?!\d|[（(]\d)(?P<label>[A-Za-z\u4e00-\u9fff][^\r\n:：]{0,24}?)[ \t]*[:：][ \t]*')
_MARK = re.compile(r'(?m)^(?P<indent>[ \t]*)(?:#+[ \t]*)?(?P<marker>(?P<number>\d{1,3})[.．、)](?!\d)|[（(](?P<paren>\d{1,3})[）)]|(?P<bullet>[•●○▪■*]|[-+](?=[ \t])))[ \t]*')
_CODE = re.compile(r'(?=[A-Za-z0-9._-]*\d)[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*')
_NUMBER = re.compile(r'(?P<number>\d{1,3})[.．、)]|[（(](?P<paren>\d{1,3})[）)]')
_PAGE = re.compile(r'(?m)^[ \t]*#[ ]第\d+页[ \t]*(?:\r?\n|$)')


def _require(ok, code):
    if not ok:
        raise ValueError('raw_source_' + code)


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def validate_projection(value):
    """Accept only the finite, frozen declaration; preserve its serialized bytes."""
    _require(isinstance(value, dict) and set(value) == {
        'schema_version', 'split_version', 'description_sha256', 'selectors'}, 'projection_invalid')
    _require(value['schema_version'] == SCHEMA and value['split_version'] == SPLIT, 'projection_version')
    _require(isinstance(value['description_sha256'], str)
        and re.fullmatch('[0-9a-f]{64}', value['description_sha256']), 'description_hash_invalid')
    _require(isinstance(value['selectors'], list) and value['selectors'], 'selectors_invalid')
    for selector in value['selectors']:
        _require(isinstance(selector, dict) and not set(selector) - {
            'data_types', 'data_sources', 'fields', 'typed_body', 'headings',
            'exclude_until_next_label', 'code_only_is_structure', 'literal_starts',
            'stop_headings', 'line_per_entry', 'attribute_columns', 'page_continuation',
            'exclude_reason', 'retain_unknown', 'literal_stops',
            'terminal_numbered_item_newline_ends', 'scope_whole_body', 'recorded_time',
            'table_headers', 'table_header_labels', 'empty_heading_document_unknown',
            'join_adjacent_text_units', 'nested_numbered_entries'}, 'selector_invalid')
        if 'recorded_time' in selector:
            from app.services.record_source_raw_time import validate_recorded_time
            validate_recorded_time(selector['recorded_time'])
        for key in ('data_types', 'data_sources', 'fields', 'headings', 'stop_headings'):
            values = selector.get(key, [])
            _require(isinstance(values, list) and all(isinstance(v, str) and v.strip()
                and '\n' not in v and '\r' not in v for v in values)
                and len(values) == len(set(values)), 'selector_values_invalid')
        _require(bool(selector.get('data_types')), 'selector_types_missing')
        _require(isinstance(selector.get('typed_body', False), bool), 'typed_body_invalid')
        _require(isinstance(selector.get('code_only_is_structure', False), bool), 'code_policy_invalid')
        _require(isinstance(selector.get('line_per_entry', False), bool), 'line_policy_invalid')
        _require(type(selector.get('retain_unknown', False)) is bool, 'retain_unknown_invalid')
        _require(type(selector.get('empty_heading_document_unknown', False)) is bool,
            'empty_heading_document_unknown_invalid')
        for key in ('join_adjacent_text_units', 'nested_numbered_entries'):
            _require(type(selector.get(key, False)) is bool, key + '_invalid')
        table_headers = selector.get('table_headers', [])
        _require(isinstance(table_headers, list) and all(isinstance(path, list) and path
            and all(isinstance(v, str) and v.strip() and '\n' not in v and '\r' not in v for v in path)
            for path in table_headers) and len({_digest(p) for p in table_headers})==len(table_headers),
            'table_headers_invalid')
        table_labels = selector.get('table_header_labels', [])
        _require(isinstance(table_labels, list) and all(isinstance(v, str) and v.strip()
            and '\n' not in v and '\r' not in v for v in table_labels)
            and len(set(table_labels))==len(table_labels), 'table_header_labels_invalid')
        for key in ('terminal_numbered_item_newline_ends', 'scope_whole_body'):
            _require(type(selector.get(key, False)) is bool, key + '_invalid')
        starts = selector.get('literal_starts', [])
        for key in ('literal_starts', 'literal_stops'):
            declarations = selector.get(key, [])
            _require(isinstance(declarations, list), key + '_invalid')
            for start in declarations:
                _require(isinstance(start, dict) and set(start) == {'literal', 'position'}
                    and isinstance(start['literal'], str) and start['literal'].strip()
                    and '\n' not in start['literal'] and '\r' not in start['literal']
                    and isinstance(start['position'], str) and start['position'] in {'line_start', 'inline', 'inline_only'},
                    'literal_start_invalid' if key == 'literal_starts' else 'literal_stop_invalid')
        if selector.get('scope_whole_body'):
            _require(selector.get('retain_unknown') is True and starts
                and all(s['position'] == 'inline_only' for s in starts)
                and not selector.get('headings') and not selector.get('typed_body')
                and not selector.get('fields'), 'whole_body_policy_invalid')
        columns = selector.get('attribute_columns', [])
        _require(isinstance(columns, list), 'attribute_columns_invalid')
        fields = []
        for column in columns:
            _require(isinstance(column, dict) and set(column) - {'literal_labels'} in (
                {'field', 'literal_values'}, {'field', 'code_only'})
                and isinstance(column['field'], str) and re.fullmatch('[a-z][a-z0-9_]{0,63}', column['field'])
                and column['field'] not in {'entry_text', 'recorded_time_raw'}, 'attribute_column_invalid')
            fields.append(column['field'])
            if 'literal_values' in column:
                values = column['literal_values']
                _require(isinstance(values, list) and values and all(isinstance(v, str) and v
                    and not any(c.isspace() for c in v) for v in values)
                    and len(values) == len(set(values)), 'attribute_values_invalid')
            else: _require(column['code_only'] is True, 'attribute_code_invalid')
            labels = column.get('literal_labels', [])
            _require(isinstance(labels, list) and all(isinstance(v, str) and v.strip()
                and not any(c in v for c in '\r\n') for v in labels)
                and len(labels) == len(set(labels)), 'attribute_labels_invalid')
        _require(len(fields) == len(set(fields)), 'attribute_fields_duplicate')
        page = selector.get('page_continuation')
        if page is not None:
            _require(isinstance(page, dict) and set(page) == {'page_marker', 'markdown_headers', 'field_labels'}
                and page['page_marker'] == 'hash_zh_page' and page['markdown_headers'] is True
                and isinstance(page['field_labels'], list)
                and all(isinstance(v, str) and v.strip() and not any(c in v for c in '\r\n:：')
                    for v in page['field_labels'])
                and len(page['field_labels']) == len(set(page['field_labels'])), 'page_policy_invalid')
        if 'exclude_reason' in selector:
            _require(isinstance(selector['exclude_reason'], str) and selector['exclude_reason'].strip(),
                'exclusion_reason_invalid')
        _require(selector.get('exclude_until_next_label', True) is True, 'heading_boundary_invalid')
        _require(selector.get('fields') or selector.get('typed_body') or selector.get('headings') or starts or table_headers,
            'selector_scope_missing')
    return value


def _json_string_map(text, start):
    """Map decoded code points to their exact original JSON character ranges."""
    _require(text[start:start + 1] == '"', 'json_string_invalid')
    values, locations, i = [], [], start + 1
    escapes = {'"': '"', '\\': '\\', '/': '/', 'b': '\b', 'f': '\f', 'n': '\n', 'r': '\r', 't': '\t'}
    while i < len(text) and text[i] != '"':
        lo = i
        if text[i] != '\\':
            _require(ord(text[i]) >= 0x20, 'json_control_invalid')
            values.append(text[i]); i += 1
        else:
            _require(i + 1 < len(text), 'json_escape_incomplete')
            char = text[i + 1]
            if char in escapes:
                values.append(escapes[char]); i += 2
            else:
                _require(char == 'u' and i + 6 <= len(text), 'json_unicode_invalid')
                first = int(text[i + 2:i + 6], 16); i += 6
                if 0xD800 <= first <= 0xDBFF:
                    _require(text[i:i + 2] == '\\u' and i + 6 <= len(text), 'json_surrogate_invalid')
                    second = int(text[i + 2:i + 6], 16)
                    _require(0xDC00 <= second <= 0xDFFF, 'json_surrogate_invalid')
                    first = 0x10000 + (first - 0xD800) * 1024 + second - 0xDC00; i += 6
                else:
                    _require(not 0xDC00 <= first <= 0xDFFF, 'json_surrogate_invalid')
                values.append(chr(first))
        locations.append((lo, i))
    _require(i < len(text), 'json_string_unterminated')
    return ''.join(values), locations, i + 1


def _field_map(detail, field):
    raw = detail.get('data_json') if isinstance(detail.get('data_json'), dict) else {}
    if field not in raw or raw[field] is None:
        return None
    value, body = raw[field], detail['data_content']
    if not isinstance(value, str):
        return '', None, 'nonstring_explicit_field'
    if field == 'content' and value == body:
        return value, [(i, i + 1) for i in range(len(value))], 'exact_content_field'
    try:
        # Parse the entire container first, then inspect only top-level key/value
        # positions. Duplicate keys never prove ownership of a selected field.
        _require(isinstance(json.loads(body), dict), 'json_container_invalid')
        decoder = json.JSONDecoder(); i = len(body) - len(body.lstrip()) + 1; found = []
        while True:
            while i < len(body) and body[i].isspace(): i += 1
            if body[i:i + 1] == '}': break
            key, _, i = _json_string_map(body, i)
            while i < len(body) and body[i].isspace(): i += 1
            _require(body[i:i + 1] == ':', 'json_field_invalid'); i += 1
            while i < len(body) and body[i].isspace(): i += 1
            if body[i:i + 1] == '"':
                decoded, locations, end = _json_string_map(body, i)
            else:
                _, end = decoder.raw_decode(body, i); decoded, locations = None, None
            if key == field: found.append((decoded, locations))
            i = end
            while i < len(body) and body[i].isspace(): i += 1
            if body[i:i + 1] == ',': i += 1; continue
            _require(body[i:i + 1] == '}', 'json_separator_invalid'); break
        if len(found) == 1 and found[0][0] == value:
            return value, found[0][1], 'exact_json_field'
    except (ValueError, IndexError, TypeError):
        pass
    return value, None, 'field_source_unbound'


def _headings(text, names):
    """Only declared literal line labels; no open-ended heading grammar."""
    result, offset = [], 0
    for line in text.splitlines(keepends=True):
        plain = line.rstrip('\r\n'); prefix = len(plain) - len(plain.lstrip(' \t#'))
        for name in names:
            if not plain[prefix:].startswith(name): continue
            end = prefix + len(name)
            if end < len(plain) and not (plain[end].isspace() or plain[end] in ':：'): continue
            while end < len(plain) and plain[end] in ' \t': end += 1
            if end < len(plain) and plain[end] in ':：': end += 1
            while end < len(plain) and plain[end] in ' \t': end += 1
            result.append((offset, offset + end))
        offset += len(line)
    # Overlapping names at one start use the longest declared literal.
    return sorted({lo: (lo, hi) for lo, hi in sorted(set(result))}.values())


def _starts(text, selector):
    result = list(_headings(text, selector.get('headings', [])))
    for declaration in selector.get('literal_starts', []):
        literal, position = declaration['literal'], declaration['position']
        cursor = 0
        while True:
            lo = text.find(literal, cursor)
            if lo < 0: break
            line_start = text.rfind('\n', 0, lo) + 1
            prefix = text[line_start:lo]
            if position == 'inline' or (position == 'inline_only' and
                    any(not char.isspace() and char != '#' for char in prefix)) or (
                    position == 'line_start' and not prefix.strip(' \t#')):
                result.append((line_start if position == 'line_start' else lo, lo + len(literal)))
            cursor = lo + len(literal)
    return sorted({lo: (lo, hi) for lo, hi in sorted(set(result))}.values())


def _stops(text, selector):
    return _starts(text, dict(headings=selector.get('stop_headings', []),
        literal_starts=selector.get('literal_stops', [])))


def _eligible_anchors(text, selector):
    """Independent literal scan: scope-matcher failure cannot certify no work."""
    result, offset = [], 0
    names = selector.get('headings', [])
    starts = selector.get('literal_starts', [])
    for line in text.splitlines(keepends=True):
        plain = line.lstrip(' \t#')
        if any(plain.startswith(name) and (len(plain) == len(name)
                or plain[len(name)].isspace() or plain[len(name)] in ':：') for name in names):
            result.append(offset)
        if any(s['position'] == 'line_start' and plain.startswith(s['literal']) for s in starts):
            result.append(offset)
        offset += len(line)
    for declaration in starts:
        if declaration['position'] not in {'inline', 'inline_only'}: continue
        cursor = 0
        while True:
            lo = text.find(declaration['literal'], cursor)
            if lo < 0: break
            line_start = text.rfind('\n', 0, lo) + 1
            if declaration['position'] == 'inline' or any(
                    char != '#' and not char.isspace() for char in text[line_start:lo]):
                result.append(lo)
            cursor = lo + len(declaration['literal'])
    return sorted(set(result))


def _number_marks(text, lo, hi):
    """Propose only typographic list marks, then resolve decimal-shaped marks by sequence."""
    proposed = []
    for match in _NUMBER.finditer(text, lo, hi):
        a = match.start(); previous = text[a - 1] if a else ''
        line = text.rfind('\n', 0, a) + 1
        prefix = text[line:a]
        at_line = not prefix.strip(' \t#')
        if not at_line and (previous.isascii() and previous.isalnum() or previous in '.．_-'):
            continue
        if a > lo and text[a - 1].isdigit(): continue
        end = match.end()
        decimal = bool(match['number'] and end < hi and text[end].isdigit())
        while end < hi and text[end] in ' \t': end += 1
        proposed.append(dict(start=max(lo, line) if at_line else a, end=end,
            number=int(match['number'] or match['paren']),
            family='number' if match['number'] else 'paren',
            indent=prefix.split('#', 1)[0] if at_line else None,
            decimal=decimal, at_line=at_line, hash_prefix=at_line and '#' in prefix))
    # Resolve the complete ascending chain, so a confirmed list can carry
    # several consecutive numeric-first names. Two plain decimals prove no list.
    confirmed = set()
    cursor = 0
    while cursor < len(proposed):
        end = cursor + 1
        while end < len(proposed) and proposed[end]['family'] == proposed[end - 1]['family'] \
                and proposed[end]['number'] == proposed[end - 1]['number'] + 1:
            end += 1
        chain = proposed[cursor:end]
        if len(chain) > 1 and any(not m['decimal'] or m['hash_prefix'] for m in chain):
            confirmed.update(range(cursor, end))
        cursor = end
    result = []
    for i, mark in enumerate(proposed):
        neighbors = proposed[max(0, i - 1):i] + proposed[i + 1:i + 2]
        if mark['family'] == 'paren' and not mark['at_line'] and not any(
                n['family'] == 'paren' and abs(n['number'] - mark['number']) == 1 for n in neighbors): continue
        if mark['decimal'] and i not in confirmed: continue
        result.append(mark)
    if not result:
        for match in _MARK.finditer(text, lo, hi):
            if match['bullet']:
                result.append(dict(start=match.start(), end=match.end(), number=None,
                    family=match['bullet'], indent=match['indent'], decimal=False))
    return result


def _page_header(text, lo, hi, policy):
    """A page marker is mandatory; arbitrary Markdown never proves continuation."""
    if not policy: return None
    page = _PAGE.search(text, lo, hi)
    if not page: return None
    tail = text[page.end():hi]
    labels = policy['field_labels']
    for line in tail.splitlines():
        value = line.strip()
        if not value: continue
        if re.match(r'^#+[ \t]+\S', value): continue
        if any(value.startswith(label + ':') or value.startswith(label + '：') for label in labels): continue
        return None
    return page.start()


def _nested_numbering(text, lo, marks):
    """Accept explicit outer numbering and a consecutive parenthesized sublist."""
    if any(mark['family'] not in ('number', 'paren') for mark in marks):
        return False, False
    outer = [i for i, mark in enumerate(marks) if mark['family'] == 'number']
    if not outer:
        prefix = text[lo:marks[0]['start']].strip()
        parent = (bool(prefix) and len(prefix.splitlines()) == 1 and len(marks) >= 2
            and [mark['number'] for mark in marks] == list(range(1, len(marks) + 1)))
        return parent, parent
    if outer[0] != 0 or len(outer) == len(marks):
        return False, False
    numbers = [marks[i]['number'] for i in outer]
    if any(b != a + 1 for a, b in zip(numbers, numbers[1:])):
        return False, False
    for start, end in zip(outer, outer[1:] + [len(marks)]):
        children = marks[start + 1:end]
        if children and (len(children) < 2 or not text[marks[start]['end']:children[0]['start']].strip()
                or [mark['number'] for mark in children] != list(range(1, len(children) + 1))):
            return False, False
    return True, False


def _semicolons(text, lo, hi):
    pairs = {'(': ')', '（': '）', '[': ']', '【': '】', '{': '}', '《': '》'}
    quotes = {'"': '"', "'": "'", '“': '”', '‘': '’', '「': '」', '『': '』'}
    stack, quote, cuts, i = [], None, [], lo
    while i < hi:
        char = text[i]
        if quote:
            if char == '\\' and quote in {'"', "'"}: i += 2; continue
            if char == quote: quote = None
        elif char in quotes: quote = quotes[char]
        elif char in pairs: stack.append(pairs[char])
        elif char in pairs.values():
            if not stack or stack.pop() != char: return None
        elif char in ';；' and not stack: cuts.append(i)
        i += 1
    return None if stack or quote else cuts


def _partition(text, scope):
    result = []
    def add(state, lo, hi, reason):
        if lo < hi: result.append(dict(state=state, start=lo, end=hi, reason=reason))
    def trim(lo, hi):
        a, b = lo, hi
        while a < b and text[a].isspace(): a += 1
        while b > a and text[b - 1].isspace(): b -= 1
        return a, b
    def attributes_at_end(a, b):
        # Attribute columns are declared source layout, never clinical
        # interpretation. Preserve each original column in the ledger.
        attributes, end, used = {}, b, set()
        while scope.get('attribute_columns'):
            token = re.search(r'(?P<space>[ \t]+)(?P<value>[^\s]+)$', text[a:end])
            if not token: break
            value = token['value']
            matches = [column for column in scope['attribute_columns']
                if column['field'] not in used and value in column.get('literal_values', [])]
            if not matches:
                matches = [column for column in scope['attribute_columns'] if column['field'] not in used
                    and column.get('code_only') and all(_CODE.fullmatch(part) for part in value.split(','))]
            if len(matches) != 1: break
            column = matches[0]; token_start = a + token.start('value')
            attributes[column['field']] = dict(value=value, start=token_start, end=end)
            used.add(column['field']); end = a + token.start('space')
            for label in column.get('literal_labels', []):
                prefix = text[a:end]
                if prefix.endswith(label) and (len(prefix) == len(label)
                        or prefix[-len(label)-1].isspace()):
                    end -= len(label)
                    while end > a and text[end-1] in ' \t': end -= 1
                    break
        return attributes, end
    def segment(lo, hi, reason):
        a, b = trim(lo, hi); add('structural_fragment', lo, a, 'spacing')
        if a < b:
            attributes, end = attributes_at_end(a, b)
            value = text[a:end]
            code = bool(_CODE.fullmatch(value))
            structural = bool(_LABEL.fullmatch(value)) or code and scope.get('code_only_is_structure', False)
            structural |= not any(char.isalnum() for char in value)
            state = 'structural_fragment' if structural else 'unresolved_block' if code else 'candidate_entry'
            add(state, a, end, 'code_heading_or_separator' if structural else 'code_only_boundary_unconfirmed' if code else reason)
            if attributes:
                result[-1]['raw_attributes'] = attributes
                add('structural_fragment', end, b, 'declared_attribute_columns')
        add('structural_fragment', b, hi, 'spacing')
    def plain(lo, hi, reason):
        unknown = next(_LABEL.finditer(text, lo, hi), None)
        if unknown:
            if lo < unknown.start(): plain(lo, unknown.start(), reason)
            add('structural_fragment' if not text[unknown.end():hi].strip() else 'unresolved_block',
                unknown.start(), hi, 'unrecognized_label_boundary')
            return
        cuts = _semicolons(text, lo, hi)
        if cuts is None:
            a, b = trim(lo, hi)
            add('structural_fragment', lo, a, 'spacing')
            add('unresolved_block', a, b, 'unpaired_bracket_or_quote')
            add('structural_fragment', b, hi, 'spacing'); return
        start = lo
        for cut in cuts:
            segment(start, cut, 'explicit_outside_semicolon')
            add('structural_fragment', cut, cut + 1, 'explicit_semicolon'); start = cut + 1
        segment(start, hi, reason)
    def body(lo, hi, physical_line=False):
        # For a declared table layout, strip the physical row's tail columns
        # before proposing list marks. A status value such as "1." is a column.
        if scope.get('line_per_entry') and scope.get('attribute_columns') and not physical_line:
            offset = lo
            for line in text[lo:hi].splitlines(keepends=True):
                body(offset, offset + len(line), True); offset += len(line)
            return
        a, b = trim(lo, hi); add('structural_fragment', lo, a, 'spacing')
        if a == b: return
        attributes, boundary = attributes_at_end(a, b) if physical_line else ({}, b)
        before = len(result)
        marks = _number_marks(text, a, boundary)
        if marks:
            nested, prefix_parent = (_nested_numbering(text, a, marks)
                if scope.get('nested_numbered_entries') else (False, False))
            families = {m['family'] for m in marks}
            indents = {m['indent'] for m in marks if m['indent'] is not None}
            numbers = [m['number'] for m in marks if m['number'] is not None]
            if not nested and (len(families) != 1 or len(indents) > 1):
                add('unresolved_block', a, boundary, 'ambiguous_list_levels')
            elif not nested and any(second != first + 1 for first, second in zip(numbers, numbers[1:])):
                add('unresolved_block', a, boundary, 'out_of_order_numbering')
            else:
                headers = []
                for left, right in zip(marks, marks[1:]):
                    page = (_page_header(text, left['end'], right['start'], scope.get('page_continuation'))
                        if left['number'] is not None else None)
                    if page is not None: headers.append((page, right['start']))
                unconfirmed = next((page for page in _PAGE.finditer(text, a, boundary)
                    if scope.get('page_continuation') and not any(lo <= page.start() < hi for lo, hi in headers)), None)
                if unconfirmed:
                    prior = [mark for mark in marks if mark['start'] < unconfirmed.start()]
                    # The last pre-page item has no proved closing boundary.
                    # Earlier items have already closed at its explicit marker.
                    cut = prior[-1]['start'] if prior else unconfirmed.start()
                    if cut > a: body(a, cut)
                    add('unresolved_block', cut, boundary, 'page_continuation_unconfirmed')
                    add('structural_fragment', b, hi, 'spacing')
                    return
                first = max(a, marks[0]['start']); p, q = trim(a, first)
                add('structural_fragment', a, p, 'spacing')
                if prefix_parent:
                    plain(p, q, 'explicit_sublist_parent')
                else:
                    add('unresolved_block', p, q, 'list_prefix')
                add('structural_fragment', q, first, 'spacing')
                for index, mark in enumerate(marks):
                    add('structural_fragment', max(a, mark['start']), mark['end'], 'explicit_number_or_bullet')
                    end = marks[index + 1]['start'] if index + 1 < len(marks) else boundary
                    page = (_page_header(text, mark['end'], end, scope.get('page_continuation'))
                        if index + 1 < len(marks) and mark['number'] is not None else None)
                    item_end = page if page is not None else end
                    if scope.get('terminal_numbered_item_newline_ends') and index + 1 == len(marks):
                        newline = re.search(r'[\r\n]', text[mark['end']:item_end])
                        if newline: item_end = mark['end'] + newline.start()
                    plain(mark['end'], item_end, 'same_level_numbered_item')
                    if item_end < (page if page is not None else end):
                        tail_end = page if page is not None else end
                        add('unresolved_block' if text[item_end:tail_end].strip() else 'structural_fragment',
                            item_end, tail_end,
                            'declared_numbered_line_tail')
                    if page is not None: add('structural_fragment', page, end, 'declared_page_continuation')
        elif text[a:boundary].strip():
            if scope.get('line_per_entry'):
                offset = a
                for line in text[a:boundary].splitlines(keepends=True):
                    plain(offset, offset + len(line), 'declared_line_per_entry'); offset += len(line)
            elif len([line for line in text[a:boundary].splitlines() if line.strip()]) > 1:
                add('unresolved_block', a, boundary, 'unmarked_multiline_boundary_unproven')
            else: plain(a, boundary, 'single_explicit_value')
        else: add('structural_fragment', a, boundary, 'spacing')
        if attributes:
            entries = [part for part in result[before:] if part['state'] != 'structural_fragment']
            if len(entries) == 1: entries[0]['raw_attributes'] = attributes
            add('structural_fragment', boundary, b, 'declared_attribute_columns')
        add('structural_fragment', b, hi, 'spacing')
    def section(lo, hi):
        stops = [(a, b) for a, b in _stops(text, scope) if lo <= a < hi]
        stop = stops[0][0] if stops else hi
        if stop > lo: body(lo, stop)
        add('structural_fragment', stop, hi, 'declared_stop_region')
    prefix, suffix = scope.get('prefix_end', 0), scope.get('suffix_start', len(text))
    if scope.get('force_unknown'):
        add('unresolved_block', 0, len(text), scope['force_unknown'])
    elif scope.get('exclude_reason'):
        add('structural_fragment', 0, len(text), 'declared_exclusion')
        if result: result[-1]['exclude_reason'] = scope['exclude_reason']
    else:
        marks = _starts(text[:suffix], scope) if not prefix else []
        if marks:
            first = marks[0][0]
            add('unresolved_block' if text[:first].strip() else 'structural_fragment', 0, first, 'heading_prefix')
            for index, (a, b) in enumerate(marks):
                add('structural_fragment', a, b, 'declared_heading')
                section(b, marks[index + 1][0] if index + 1 < len(marks) else suffix)
        else:
            add('structural_fragment', 0, prefix, 'declared_heading')
            section(prefix, suffix)
        add('structural_fragment', suffix, len(text), 'declared_quote_envelope')
    result.sort(key=lambda item: (item['start'], item['end'])); cursor = 0
    for part in result:
        _require(part['start'] == cursor and part['end'] > cursor, 'partition_gap_or_overlap')
        cursor = part['end']
    _require(cursor == len(text), 'partition_incomplete')
    return result


def partition_text_scopes(text, selector, *, selected_value=False):
    """Pure explicit-boundary splitting, with offsets in the supplied text.

    PDF units/cells call this directly; no HIS detail or source identity is
    fabricated. Source adapters own physical provenance and parent coverage.
    """
    marks = _starts(text, selector)
    if selected_value and (not marks or marks[0][0] != 0):
        return [dict(start=0, end=len(text), empty_heading=False,
            segments=_partition(text, selector))] if text else []
    result = []
    stops = _stops(text, selector)
    for index, (lo, prefix) in enumerate(marks):
        end = marks[index + 1][0] if index + 1 < len(marks) else len(text)
        end = min([end] + [a for a, _ in stops if prefix <= a < end])
        scope = dict(selector, prefix_end=prefix-lo)
        if selector.get('retain_unknown'):
            scope['force_unknown'] = 'declared_retain_unknown'
        result.append(dict(start=lo,end=end,empty_heading=not text[prefix:end].strip(),
            segments=_partition(text[lo:end],scope)))
    return result


def _ranges(mapping, lo, hi):
    result = []
    for start, end in (mapping[lo:hi] if mapping is not None else []):
        if result and result[-1][1] == start: result[-1][1] = end
        else: result.append([start, end])
    return result


def _fragments(detail, ranges, units, owners):
    result = []
    for start, end in ranges:
        cursor = start
        for unit in units:
            locator = unit['source']['locator']; a, b = locator['detail_start'], locator['detail_end']
            lo, hi = max(start, a), min(end, b)
            if lo >= hi: continue
            _require(lo >= cursor, 'physical_overlap')
            if lo != cursor or unit['unit_id'] not in owners: return None
            _require(unit['full_text'][lo - a:hi - a] == detail['data_content'][lo:hi], 'physical_literal_mismatch')
            result.append(dict(page_no=unit.get('page_no'), unit_id=unit['unit_id'],
                char_start=lo - a, char_end=hi - a, detail_start=lo, detail_end=hi,
                locator=dict(locator, record_document_id=owners[unit['unit_id']]['document_id']),
                detail_id=detail['id'], source_date=None, recorded_time_raw=None, citation_eligible=False))
            cursor = hi
        if cursor != end: return None
    return result


def _scopes(detail, projection):
    body = detail['data_content']
    raw = detail.get('data_json') if isinstance(detail.get('data_json'), dict) else {}
    body_pointer = '/content' if raw.get('content') == body else None
    selectors = [selector for selector in projection['selectors']
        if detail['data_type'] in selector['data_types'] and (not selector.get('data_sources')
            or detail.get('data_source') in selector['data_sources'])]
    declared_starts = sorted({a for selector in selectors for a, _ in _starts(body, selector)})
    for selector in selectors:
        headings = selector.get('headings', [])
        policy = {key: deepcopy(selector[key]) for key in ('headings', 'code_only_is_structure',
            'literal_starts', 'stop_headings', 'line_per_entry', 'attribute_columns', 'page_continuation',
            'exclude_reason', 'retain_unknown', 'literal_stops', 'terminal_numbered_item_newline_ends',
            'scope_whole_body') if key in selector}
        policy['_selector_sha256'] = _digest(selector)
        fields_present = False
        for field in selector.get('fields', []):
            binding = _field_map(detail, field)
            if binding is not None:
                fields_present = True
                text, mapping, status = binding
                yield dict(field=field, pointer='/' + field.replace('~', '~0').replace('/', '~1'),
                    text=text, mapping=mapping, binding=status, kind='field', **policy)
        if selector.get('typed_body') and not fields_present:
            yield dict(field='data_content', pointer=body_pointer, text=body,
                mapping=[(i, i + 1) for i in range(len(body))], binding='typed_original_body', kind='body', **policy)
        if fields_present or selector.get('typed_body'): continue
        labels = [match for match in _LABEL.finditer(body) if re.fullmatch(
            r'[A-Za-z\u4e00-\u9fff \t_-]{1,12}', match['label'].strip())]
        marks = _starts(body, selector)
        if marks and selector.get('scope_whole_body'):
            yield dict(field='data_content', pointer=body_pointer, text=body,
                mapping=[(i, i + 1) for i in range(len(body))], binding='literal_original_heading',
                kind='whole_body', **policy)
            continue
        for lo, hi in marks:
            next_start = min([len(body)] + [a for a in declared_starts if a >= hi])
            stops = {a for a, _ in _stops(body, selector)}
            stop_start = min([next_start] + [a for a in stops if hi <= a < next_start])
            number_marks = _number_marks(body, hi, next_start)
            headers = []
            for left, right in zip(number_marks, number_marks[1:]):
                if left['number'] is not None and right['number'] == left['number'] + 1:
                    page = _page_header(body, left['end'], right['start'], selector.get('page_continuation'))
                    if page is not None: headers.append((page, right['start']))
            unconfirmed = next((page for page in _PAGE.finditer(body, hi, stop_start)
                if selector.get('page_continuation') and not any(a <= page.start() < b for a, b in headers)), None)
            label_stop = unconfirmed.start() if unconfirmed else stop_start
            boundary = min([next_start] + [m.start() for m in labels if hi <= m.start() < stop_start
                and m.start() < label_stop and not any(a <= m.start() < b for a, b in headers)])
            if selector.get('retain_unknown'): boundary = stop_start
            suffix, unknown = boundary - lo, None
            if hi > lo and body[hi - 1] in '“‘「『"\'':
                closing = {'“':'”', '‘':'’', '「':'」', '『':'』', '"':'"', "'":"'"}[body[hi - 1]]
                close = body.find(closing, hi, boundary)
                if close < 0: unknown = 'unpaired_declared_quote'
                else: boundary, suffix = close + 1, close - lo
            yield dict(field='data_content', pointer=body_pointer, text=body[lo:boundary],
                mapping=[(i, i + 1) for i in range(lo, boundary)], binding='literal_original_heading', kind='heading',
                prefix_end=hi - lo, suffix_start=suffix, force_unknown=unknown, **policy)


def project_detail(snapshot, directory, detail, parent_row, projection):
    validate_projection(projection)
    _require(parent_row['detail_id'] == detail['id'], 'parent_detail_mismatch')
    owners = {}
    for node in directory['items']:
        for uid in node['unit_ids']:
            _require(uid not in owners, 'multiple_structure_owners'); owners[uid] = node
    units = sorted([u for u in snapshot['units'] if u['source']['locator']['detail_id'] == detail['id']],
        key=lambda u: (u['source']['locator']['detail_start'], u['unit_id']))
    manifest = snapshot['manifest']
    base = {key: manifest[key] for key in ('version_id', 'parse_run_id', 'snapshot_sha256')}
    base['manifest_sha256'] = next((u['source']['locator'].get('manifest_sha256') for u in snapshot['units']), None)
    _require(all(u['source']['locator'].get('manifest_sha256') == base['manifest_sha256']
        for u in snapshot['units']), 'manifest_identity_mismatch')
    _require(parent_row['row_id'] == 'rs_' + _digest([base, detail['id']])[:32], 'parent_identity_mismatch')
    identity = dict(schema_version='raw-source-identity/v1', **base,
        structure_document_ids=sorted({owners[u['unit_id']]['document_id'] for u in units if u['unit_id'] in owners}),
        detail_id=detail['id'], split_version=SPLIT, projection_sha256=_digest(projection))
    time_policies = { _digest(selector['recorded_time']): selector['recorded_time']
        for selector in projection['selectors'] if 'recorded_time' in selector
        and detail['data_type'] in selector['data_types'] and (not selector.get('data_sources')
            or detail.get('data_source') in selector['data_sources'])}
    _require(len(time_policies) <= 1, 'recorded_time_policy_conflict')
    time_policy = next(iter(time_policies.values()), None)

    def attach_time(row, ranges):
        if time_policy is None:
            return
        from app.services.record_source_raw_time import bind_recorded_time
        bound = bind_recorded_time(detail['data_content'], ranges, time_policy)
        time_sources = _fragments(detail, bound['source_ranges'], units, owners) or []
        if bound['value'] is not None and not time_sources:
            bound.update(value=None, gap='raw_time_source_unbound')
        value = bound['value']
        row.update(recorded_time_raw=value, recorded_time_sources=deepcopy(time_sources),
            recorded_time=dict(value=value, role='recorded_time_raw', gap=bound['gap'],
                sources=[{key:source.get(key) for key in ('unit_id', 'page_no', 'char_start', 'char_end')}
                    for source in time_sources]))
        row['raw_fields']['recorded_time_raw'] = value
        for key in ('sources', 'source_fragments'):
            for source in row.get(key, []):
                source.update(recorded_time_raw=value, source_date=value)

    attach_time(parent_row, [[0, len(detail['data_content'])]] if detail['data_content'] else [])
    rows, coverage, seen = {}, [], {}
    scopes = list(_scopes(detail, projection))
    whole = [scope for scope in scopes if scope.get('scope_whole_body')]
    if whole:
        # A declared broken layout belongs to one parent-backed unknown, never
        # to simultaneously emitted clear children from a second selector.
        scopes = whole[:1]
    # This backstop deliberately runs outside the scope matcher. A matcher
    # returning no ranges cannot certify that declared literal anchors vanished.
    body = detail['data_content']
    raw = detail.get('data_json') if isinstance(detail.get('data_json'), dict) else {}
    for selector in projection['selectors']:
        if detail['data_type'] not in selector['data_types'] or (selector.get('data_sources')
                and detail.get('data_source') not in selector['data_sources']): continue
        anchors = _eligible_anchors(body, selector)
        selector_hash = _digest(selector)
        bound = [pair for scope in scopes if scope.get('_selector_sha256') == selector_hash
            or scope.get('scope_whole_body')
            for pair in _ranges(scope['mapping'], 0, len(scope['text']))]
        if any(not any(lo <= anchor < hi for lo, hi in bound) for anchor in anchors):
            policy = {key: deepcopy(selector[key]) for key in ('headings', 'code_only_is_structure',
                'literal_starts', 'stop_headings', 'line_per_entry', 'attribute_columns', 'page_continuation',
                'exclude_reason', 'retain_unknown', 'literal_stops', 'terminal_numbered_item_newline_ends',
                'scope_whole_body') if key in selector}
            scopes.append(dict(field='data_content', pointer='/content' if raw.get('content') == body else None,
                text=body, mapping=[(i, i + 1) for i in range(len(body))],
                binding='eligible_anchor_scope_unbound', kind='unbound_heading',
                force_unknown='eligible_anchor_scope_unbound', _selector_sha256=selector_hash, **policy))
    for scope in scopes:
        if scope.get('retain_unknown'):
            scope['force_unknown'] = scope.get('force_unknown') or 'declared_retain_unknown'
    for index, scope in enumerate(scopes):
        physical = _ranges(scope['mapping'], 0, len(scope['text']))
        for other in scopes[index + 1:]:
            ranges = _ranges(other['mapping'], 0, len(other['text']))
            conflict = scope.get('exclude_reason') != other.get('exclude_reason')
            if conflict and any(max(a, c) < min(b, d) for a, b in physical for c, d in ranges):
                scope['force_unknown'] = other['force_unknown'] = 'conflicting_scope_policy'
    for scope in scopes:
        text, mapping = scope['text'], scope['mapping']; ranges = _ranges(mapping, 0, len(text))
        scope_id = 'rss_' + _digest([identity, scope['pointer'], ranges, scope['kind'], _digest(text)])[:32]
        policy = {key: scope.get(key) for key in ('headings', 'code_only_is_structure', 'literal_starts',
            'stop_headings', 'line_per_entry', 'attribute_columns', 'page_continuation', 'exclude_reason',
            'prefix_end', 'suffix_start', 'force_unknown', 'literal_stops', 'terminal_numbered_item_newline_ends',
            'scope_whole_body')}
        if scope_id in seen:
            _require(seen[scope_id] == policy or policy.get('force_unknown') ==
                seen[scope_id].get('force_unknown') == 'conflicting_scope_policy', 'conflicting_scope_policy')
            continue
        seen[scope_id] = policy
        fragments = _fragments(detail, ranges, units, owners)
        unbound = mapping is None or fragments is None
        parts = ([dict(state='unresolved_block', start=0, end=len(text), reason=scope['binding']
            if mapping is None else 'physical_source_unbound')] if unbound else
            _partition(text, scope))
        # A present nonstring field has no character stream; preserve its unknown
        # object without claiming a physical quotation or inventing characters.
        if scope['binding'] == 'nonstring_explicit_field':
            parts = [dict(state='unresolved_block', start=0, end=0, reason=scope['binding'])]
        for part in parts:
            lo, hi = part['start'], part['end']; physical = _ranges(mapping, lo, hi)
            sources = [] if unbound else (_fragments(detail, physical, units, owners) or [])
            part['source_fragments'] = deepcopy(sources)
            if part['state'] == 'structural_fragment': continue
            raw_identity = dict(identity, pointer=scope['pointer'], physical_ranges=physical)
            if not physical:
                raw_fields = detail.get('data_json') if isinstance(detail.get('data_json'), dict) else {}
                raw_identity.update(unbound_scope_sha256=_digest([text, raw_fields.get(scope['field'])]),
                    logical_range=[lo, hi])
            row_id = 'rsr_' + _digest([raw_identity, part['state']])[:32]; part['row_id'] = row_id
            if row_id not in rows:
                fields = dict(entry_text=text[lo:hi], recorded_time_raw=None)
                attributes = part.get('raw_attributes', {})
                fields.update({key: value['value'] for key, value in attributes.items()})
                if scope['binding'] == 'nonstring_explicit_field': fields['raw_field_value'] = deepcopy(detail['data_json'][scope['field']])
                rows[row_id] = dict(row_id=row_id, parent_row_id=parent_row['row_id'], detail_id=detail['id'],
                    data_type=detail['data_type'], source_order=detail['source_order'], raw_fields=fields,
                    recorded_time_raw=None,
                    sources=deepcopy(sources), source_fragments=deepcopy(sources),
                    verified=bool(sources) and bool(parent_row.get('verified')), projection_state=part['state'],
                    raw_identity=raw_identity, source_scope_ids=[])
                if 'source_fields' in parent_row: rows[row_id]['source_fields'] = deepcopy(parent_row['source_fields'])
                if attributes:
                    rows[row_id]['attribute_sources'] = {key: _fragments(detail,
                        _ranges(mapping, value['start'], value['end']), units, owners) or []
                        for key, value in attributes.items()}
            attach_time(rows[row_id], physical)
            rows[row_id]['source_scope_ids'].append(scope_id)
        covered = sum(p['end'] - p['start'] for p in parts)
        _require(covered == len(text), 'scope_incomplete')
        coverage.append(dict(scope_id=scope_id, detail_id=detail['id'], parent_row_id=parent_row['row_id'],
            pointer=scope['pointer'], field=scope['field'],
            binding=scope['binding'], scope_chars=len(text), scope_sha256=_digest(text),
            source_fragments=deepcopy(fragments or []), segments=parts, covered_chars=covered, unexplained_chars=0))
        if scope.get('exclude_reason') and not scope.get('force_unknown'):
            coverage[-1]['exclude_reason'] = scope['exclude_reason']
    return dict(rows=list(rows.values()), coverage=coverage)


def parent_rows(snapshot, all_rows):
    """Validate frozen child ownership before granting protected parent context."""
    index = {row['row_id']: row for row in all_rows}
    _require(len(index) == len(all_rows), 'duplicate_parent_row')
    result = {}
    for obj in snapshot['objects']:
        raw_members = [m for m in obj.get('members', []) if 'parent_row_id' in m or 'raw_identity' in m]
        if raw_members:
            _require(len(obj['members']) == 1 and obj.get('object_id') == raw_members[0]['row_id'],
                'child_object_members_invalid')
        for child in obj.get('members', []):
            pid = child.get('parent_row_id')
            if pid is None:
                _require('raw_identity' not in child, 'child_parent_missing'); continue
            _require(pid in index and pid != child['row_id'], 'child_parent_invalid')
            parent, raw = index[pid], child.get('raw_identity')
            if isinstance(raw, dict) and raw.get('schema_version') == 'pdf-raw-source-identity/v1':
                from app.services.patient_record_pdf_text_entries import validate_parent
                validate_parent(child, parent)
                result[pid] = deepcopy(parent)
                continue
            _require(isinstance(raw, dict) and raw.get('schema_version') == 'raw-source-identity/v1'
                and raw.get('split_version') == SPLIT and child.get('projection_state') in {
                    'candidate_entry', 'unresolved_block'}, 'child_identity_invalid')
            _require(child['row_id'] == 'rsr_' + _digest([raw, child.get('projection_state')])[:32], 'child_identity_changed')
            base = {key: raw.get(key) for key in ('version_id', 'parse_run_id', 'snapshot_sha256', 'manifest_sha256')}
            _require(parent['row_id'] == 'rs_' + _digest([base, parent['detail_id']])[:32]
                and child['detail_id'] == raw.get('detail_id') == parent['detail_id']
                and child.get('data_type') == parent.get('data_type')
                and child.get('source_order') == parent.get('source_order'), 'child_parent_identity_mismatch')
            pointer = raw.get('pointer')
            _require(pointer is None or isinstance(pointer, str) and pointer.startswith('/')
                and '/' not in pointer[1:] and pointer[1:].replace('~1', '/').replace('~0', '~') in parent['raw_fields'],
                'child_pointer_invalid')
            previous = -1
            for pair in raw.get('physical_ranges', []):
                _require(isinstance(pair, list) and len(pair) == 2 and all(type(n) is int for n in pair)
                    and previous <= pair[0] < pair[1], 'child_ranges_invalid')
                cursor = pair[0]
                for source in parent.get('sources', []):
                    loc = source['locator']
                    lo, hi = loc['detail_start'] + source['char_start'], loc['detail_start'] + source['char_end']
                    if lo <= cursor < hi: cursor = min(pair[1], hi)
                _require(cursor == pair[1], 'child_range_outside_parent'); previous = pair[1]
            physical = []
            for source in child.get('sources', []):
                loc = source.get('locator') or {}; lo, hi = source['char_start'], source['char_end']
                _require(isinstance(lo, int) and isinstance(hi, int) and 0 <= lo < hi, 'child_fragment_invalid')
                _require(loc.get('detail_id') == parent['detail_id']
                    and loc.get('manifest_sha256') == raw['manifest_sha256']
                    and loc.get('record_document_id') in raw.get('structure_document_ids', []), 'child_fragment_identity_mismatch')
                matches = [p for p in parent.get('sources', []) if p.get('unit_id') == source['unit_id']
                    and p.get('locator') == loc and p['char_start'] <= lo < hi <= p['char_end']]
                _require(bool(matches) and hi <= loc['detail_end'] - loc['detail_start'], 'child_fragment_outside_parent')
                a, b = loc['detail_start'] + lo, loc['detail_start'] + hi
                _require(source.get('detail_start', a) == a and source.get('detail_end', b) == b, 'child_fragment_physical_mismatch')
                if physical and physical[-1][1] == a: physical[-1][1] = b
                else: physical.append([a, b])
            if child.get('sources'):
                _require(physical == raw.get('physical_ranges'), 'child_ranges_changed')
            else:
                _require(not child.get('verified') and child.get('projection_state') == 'unresolved_block', 'child_source_missing')
            result[pid] = deepcopy(parent)
    return result
