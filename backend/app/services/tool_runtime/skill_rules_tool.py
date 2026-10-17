"""The running skill's own rule text as a citable judgement standard.

Business rules live in the skill. Each section of the frozen version's text is
served with an ordinary host receipt, so a conclusion can cite the rule it
applies. A rule states the standard only; it never proves a patient or object fact.
"""
import hashlib
import re

from app.services.tool_runtime.registry import Realm, ToolBuilder, ToolDispatchResult, ToolSpec

NAME = 'read_skill_rules'
MAX_SECTION_CHARS = 4000
WHOLE_TEXT_CHARS = 12000
SPEC = ToolSpec(NAME, Realm.HOST_CONTEXT, 'read', False, True)
SCHEMA = {'type': 'function', 'function': {'name': NAME,
    'description': ('读取本技能自己写明的规则原文（检查要求、判定口径、例外与时限等），按章节返回，带 source_ref 与 content，'
                    '可作为判定标准引用；规则只说明标准，不能证明对象或患者事实，事实仍须引用对象原文。'
                    '不填 sections 时：全文不长则全部返回，否则只返回章节目录，再按序号读取。'),
    'parameters': {'type': 'object', 'properties': {
        'sections': {'type': 'array', 'minItems': 1, 'maxItems': 20, 'items': {'type': 'integer', 'minimum': 0}},
    }, 'additionalProperties': False}}}


def sections(text):
    """Split at markdown headings; long sections split at paragraph boundaries."""
    parts, current = [], []
    for line in (text or '').splitlines(keepends=True):
        if re.match(r'#{1,6}\s', line) and ''.join(current).strip():
            parts.append(''.join(current))
            current = []
        current.append(line)
    if ''.join(current).strip():
        parts.append(''.join(current))
    result = []
    for part in parts:
        title = part.strip().splitlines()[0].lstrip('#').strip()[:80]
        while part.strip():
            if len(part) <= MAX_SECTION_CHARS:
                piece, part = part, ''
            else:
                cut = part.rfind('\n\n', 0, MAX_SECTION_CHARS)
                cut = cut if cut > 0 else MAX_SECTION_CHARS
                piece, part = part[:cut], part[cut:]
            if piece.strip():
                result.append(dict(title=title, text=piece.strip()))
    return result


def build_skill_rules_tool():
    def execute(args, dispatch):
        registry = dispatch.knowledge_receipt_registry
        version = dispatch.version_meta or {}
        version_id = str(version.get('skill_version_id') or version.get('version_id') or '')
        rules = sections(version.get('logic_notes') or '')
        if not rules or registry is None or not version_id:
            return ToolDispatchResult(dict(ok=True, results=[], reason_codes=['skill_rules_unavailable']))
        wanted = args.get('sections')
        if wanted is None and sum(len(r['text']) for r in rules) > WHOLE_TEXT_CHARS:
            return ToolDispatchResult(dict(ok=True, results=[], catalogue=[
                dict(section=i, title=r['title'], chars=len(r['text'])) for i, r in enumerate(rules)],
                notice='规则较长，按 sections 序号读取需要的章节。'))
        indexes = range(len(rules)) if wanted is None else [i for i in dict.fromkeys(wanted) if 0 <= i < len(rules)]
        results = []
        for i in indexes:
            text = rules[i]['text']
            receipt = registry.mint(document_id=f'skill_rule:{version_id}', document_name=f"技能规则·{rules[i]['title']}",
                usage='citation', runtime_owner='tool_runtime', locator_kind='chunk', chunk_id=f'section-{i}',
                excerpt=text, evidence_text_hash=hashlib.sha256(text.encode()).hexdigest(),
                origin_run_id=registry.run_id, channel=NAME,
                delivery_window=(0, len(text)) if registry.windowed_delivery else None)
            results.append(dict(section=i, title=rules[i]['title'], content=text, source_ref=receipt.source_ref))
        return ToolDispatchResult(dict(ok=True, results=results))

    return ToolBuilder(schema=SCHEMA, build_executor=lambda run_ctx, dispatch: lambda args: execute(args, dispatch),
        redact_result=lambda payload: {k: payload[k] for k in ('ok', 'reason_codes') if k in payload}
            | {'result_count': len(payload.get('results') or [])},
        display_projection=lambda *_: dict(display_title='读取技能规则', display_summary='读取本技能写明的规则原文'))
