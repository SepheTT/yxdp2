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


def parse(content):
    return unwrap_single(json.loads(content, object_pairs_hook=unique_pairs))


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


def repair(content):
    """Try only comma insertion and escaping a premature value-string quote.

    At most 32 strict parses / 16 inserted characters on <=200k characters.
    No completion of truncated output, key/value invention, removal of prose,
    or duplicate-key tolerance. Ambiguous or other errors stay model repairs.
    """
    if len(content) > 200000:
        return None
    queue = deque([(content, 0)])
    seen = {content}
    for _ in range(32):
        if not queue:
            break
        draft, edits = queue.popleft()
        try:
            return parse(draft)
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
