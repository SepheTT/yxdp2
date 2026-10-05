"""Bounded syntax repair. No patient text is returned as diagnostic metadata."""
import json
import re
from collections import deque


def unique_pairs(values):
    obj = {}
    for key, value in values:
        if key in obj:
            raise ValueError('duplicate_json_key')
        obj[key] = value
    return obj


def unwrap_single(value):
    return value[0] if isinstance(value, list) and len(value) == 1 else value


def parse(content, *, unwrap=True):
    value = json.loads(content, object_pairs_hook=unique_pairs)
    return unwrap_single(value) if unwrap else value


def diagnostics(content, error):
    char = content[error.pos:error.pos + 1]
    if char == '"':
        kind = 'ASCII quote'
    elif char and ('\u3400' <= char <= '\u9fff' or '\U00020000' <= char <= '\U000323af'):
        kind = 'CJK'
    elif char and char in '0123456789':
        kind = 'digit'
    else:
        kind = 'other'
    return dict(error_type=type(error).__name__, position=error.pos,
                character_class=kind, total_length=len(content))


STRING = re.compile(r'"(?:\\.|[^"\\])*"', re.S)
KEY = re.compile(r'["“＂](?:\\.|[^"”＂\\])*["”＂]\s*:')
TOKEN = re.compile(r'(?:["“＂{\[]|-?\d|true\b|false\b|null\b)')


def _normalize_syntax(content):
    """One linear pass; only value quotes and structural punctuation change.

    Keys are never interpreted as prose. A quote followed by a key/colon is
    left for strict parsing (including duplicate detection). Curly quotes in
    ASCII-delimited clinical text stay intact.
    """
    actions = set()
    text = content.strip()
    if text.startswith('```') and text.endswith('```'):
        text = re.sub(r'^```[a-zA-Z]*\s*', '', text)[:-3].rstrip()
        actions.add('strip_fences')
    out = []
    in_string = False
    key = False
    delimiter = None
    last = ''
    containers = []
    i = 0
    while i < len(text):
        c = text[i]
        if in_string:
            if ord(c) < 32:
                out.append(json.dumps(c)[1:-1])
                actions.add('escape_string_controls')
                i += 1
                continue
            if c == '\\':
                out.append(text[i:i + 2])
                i += 2
                continue
            closing = c == '"' if delimiter == '"' else c in {'”', '＂', '"'}
            if closing:
                j = i + 1
                while j < len(text) and text[j].isspace():
                    j += 1
                following = text[j:j + 1]
                # Recognizable object keys after a value imply a missing
                # separator, which the existing bounded repair handles.
                next_key = KEY.match(text, j)
                separator = following in {'}', ']'}
                if following == ',':
                    k = j + 1
                    while k < len(text) and text[k].isspace(): k += 1
                    separator = (text[k:k + 1] in {'}', ']', ','} or
                                 bool((KEY if containers and containers[-1] == '{' else TOKEN).match(text, k)))
                if key or not following or separator or next_key:
                    out.append('"')
                    if c != '"': actions.add('structural_quotes')
                    in_string = False
                    last = '"'
                else:
                    out.append('\\"' if c == '"' else c)
                    if c == '"': actions.add('escape_value_quotes')
            else:
                out.append(c)
        elif c in {'"', '“', '＂'}:
            delimiter = c
            key = bool(containers) and containers[-1] == '{' and (last in {'{', ','} or KEY.match(text, i) is not None)
            in_string = True
            out.append('"')
            if c != '"': actions.add('structural_quotes')
        elif c == ',':
            j = i + 1
            while j < len(text) and text[j].isspace():
                j += 1
            if text[j:j + 1] in {'}', ']'}:
                actions.add('trailing_comma')
            else:
                out.append(c)
                last = c
        else:
            out.append(c)
            if c in '{[': containers.append(c)
            elif c in '}]' and containers: containers.pop()
            if not c.isspace(): last = c
        i += 1
    return ''.join(out), actions


def repair(content, *, audit=None, unwrap=True):
    """Try only comma insertion and escaping a premature value-string quote.

    Linear punctuation normalization, then at most 32 strict parses / 16 comma
    or quote insertions on <=200k characters. The size/work guards bound host
    CPU only; exceeding them returns None so callers can request model repair.
    No completion of truncated output, key/value invention, removal of prose,
    or duplicate-key tolerance. Ambiguous or other errors stay model repairs.
    """
    if len(content) > 200000:
        return None
    # Never reinterpret a duplicate key that strict parsing already detects.
    try:
        return parse(content, unwrap=unwrap)
    except json.JSONDecodeError:
        pass
    except (ValueError, TypeError):
        return None
    normalized, actions = _normalize_syntax(content)
    queue = deque([(normalized, 0)])
    seen = {normalized}
    for _ in range(32):
        if not queue:
            break
        draft, edits = queue.popleft()
        try:
            result = parse(draft, unwrap=unwrap)
            if audit is not None:
                audit.update(json_repaired=True, repair_actions=sorted(actions | ({'delimiter_repair'} if edits else set())))
            return result
        except json.JSONDecodeError as error:
            if error.msg != "Expecting ',' delimiter" or edits >= 16:
                continue
            pos = error.pos
            candidates = []
            # A missing separator must have a complete value before it and a
            # JSON token after it; all resulting syntax is parsed again.
            before = draft[:pos].rstrip()
            after = draft[pos:]
            if before and before[-1] in '"}]0123456789el' and re.match(r'(?:["{\[]|-?\d|true\b|false\b|null\b)', after):
                candidates.append(draft[:pos] + ',' + draft[pos:])
            # The strict decoder already found a string ending immediately
            # before this unexpected character. Escape only a VALUE's quote.
            match = None
            for match in STRING.finditer(draft, 0, pos):
                pass
            # A following object key is a missing comma, never string content:
            # escaping here could swallow a duplicate key into the value.
            next_key = re.match(r'"(?:\\.|[^"\\])*"\s*:', after)
            if not next_key and match is not None and not draft[match.end():pos].strip():
                prefix = draft[:match.start()].rstrip()
                if prefix and prefix[-1] in ':,[':
                    end = match.end() - 1
                    candidates.append(draft[:end] + '\\' + draft[end:])
        except (ValueError, TypeError):
            return None  # Never reinterpret a detected duplicate as string text.
        for candidate in candidates:
            if candidate not in seen:
                seen.add(candidate)
                queue.append((candidate, edits + 1))
    return None
