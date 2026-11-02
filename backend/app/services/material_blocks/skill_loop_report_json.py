"""Extract a unique complete JSON object; never invent its content.

The only completion is the outermost brace of a reply the model ended itself."""
import json
import re
from app.services.material_blocks import report_json


def parse(raw, object_pairs, warnings, *, model_stopped=False):
    if not isinstance(raw, str): return raw
    text = raw.strip()
    if text.startswith('<think>'):
        match = re.match(r'<think>.*?</think>', text, flags=re.S)
        if not match: raise ValueError('unclosed_think_block')
        text = text[match.end():].strip()
        warnings.append('report_think_wrapper_removed')
    try:
        return json.loads(text, object_pairs_hook=object_pairs)
    except json.JSONDecodeError:
        pass
    # Clinical prose often quotes the record with bare ASCII quotes. Only escape
    # such a quote or insert a missing comma; truncation is never completed.
    repaired = report_json.repair(text, unwrap=False)
    if isinstance(repaired, dict):
        warnings.append('report_json_syntax_repaired')
        return json.loads(json.dumps(repaired, ensure_ascii=False), object_pairs_hook=object_pairs)
    # Never recover nested objects from incomplete reports, arrays or multiple
    # possible final answers. No key/value, comma or bracket repair occurs.
    objects = []
    start = None
    stack = []
    quoted = escaped = False
    for index, char in enumerate(text):
        if start is None:
            if char not in '{[': continue
            start = index
        if quoted:
            if escaped: escaped = False
            elif char == '\\': escaped = True
            elif char == '"': quoted = False
            continue
        if char == '"': quoted = True
        elif char in '{[': stack.append(char)
        elif char in '}]':
            if not stack or stack.pop() != ('{' if char == '}' else '['):
                raise ValueError('malformed_json_wrapper')
            if not stack:
                candidate = json.loads(text[start:index+1], object_pairs_hook=object_pairs)
                if not isinstance(candidate, dict): raise ValueError('report_object_required')
                objects.append(candidate)
                start = None
    if start is not None:
        # A reply the model ended itself (not cut at max_tokens) that lacks only
        # the outermost brace: close it; any other gap is still truncation.
        if model_stopped and not objects and stack == ['{'] and not quoted:
            try:
                candidate = json.loads(text[start:] + '}', object_pairs_hook=object_pairs)
            except json.JSONDecodeError:
                candidate = None
            if isinstance(candidate, dict):
                warnings.append('report_json_closing_brace_added')
                return candidate
        raise ValueError('report_json_truncated')
    if len(objects) != 1: raise ValueError('report_json_not_unique_or_missing')
    warnings.append('report_json_wrapper_removed')
    return objects[0]
