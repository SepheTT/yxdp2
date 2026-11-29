"""Creation-time advice compiled only from server-approved finite source fields.

No record data, business classifier, expression language or runtime selection state.
"""
from copy import deepcopy
import hashlib
import json
import logging
import re
from typing import Literal

from pydantic import BaseModel, Field

from app.services.skill_brief import digest

VERSION = 'authoring-target-scope/v1'
RULES_PATH = 'references/authoring-rules.md'
QUOTE_FIELDS = ('range', 'unit', 'note')
QUOTE_SEGMENT_KEYS = tuple('C2.' + field for field in QUOTE_FIELDS)
_BARE_UNIT = re.compile(r'(?:逐|每(?:一)?)[条项行笔个份]')


class TargetClassOutput(BaseModel):
    model_config = {'extra':'forbid', 'strict':True}
    class_name: str = Field(min_length=1, max_length=300)
    author_quote: str = Field(min_length=1, max_length=20000)


class TargetScopeOutput(BaseModel):
    model_config = {'extra': 'forbid', 'strict': True}
    status: Literal['suggested', 'unsupported']
    source_id: str | None
    field_values: dict[str, list[str]] = Field(default_factory=dict, max_length=20)
    author_quote: str = Field(min_length=1, max_length=20000)
    unsupported_conditions: list[str] = Field(default_factory=list, max_length=30)
    nonmatching_policy: Literal['retain_unrecognized', 'exclude_nonmatching']
    nonmatching_author_quote: str | None = Field(min_length=1, max_length=20000)
    target_class: TargetClassOutput | None = None


def vocabulary(capabilities):
    return [dict(id=s['id'], label=s['label'], fields=deepcopy(s.get('target_fields', {})))
        for s in capabilities['sources'] if s.get('target_supported', True)]


def binding(checkpoint, capabilities):
    from app.services.authoring_runtime_bridge import effective_checkpoint_hash, capabilities_hash
    return dict(checkpoint_hash=effective_checkpoint_hash(checkpoint),
        capabilities_hash=capabilities_hash(capabilities), vocabulary_hash=digest(vocabulary(capabilities)))


def quote_sources(requirement):
    scope = requirement.get('range', '').strip()
    note = requirement.get('note', '')
    if scope == requirement.get('unit', '').strip() and _BARE_UNIT.fullmatch(scope) and note.strip():
        # Older drafts could store the object in the note and duplicate the unit.
        return (note,)
    return tuple(requirement.get(field, '') for field in QUOTE_FIELDS)


def proposal(checkpoint, capabilities, output):
    """Validate model advice; the model cannot supply a vocabulary or locator."""
    from app.services.authoring_runtime_bridge import core_answers
    out = TargetScopeOutput.model_validate(output).model_dump()
    c2 = core_answers(checkpoint)['C2']
    if not out['author_quote'].strip() or not any(out['author_quote'] in text
            for text in quote_sources(c2)):
        raise ValueError('target_scope_quote_invalid')
    exclude_nonmatching = out['nonmatching_policy'] == 'exclude_nonmatching'
    quote = out['nonmatching_author_quote']
    if exclude_nonmatching:
        if (out['status'] != 'suggested' or len(out['field_values']) != 1
                or not quote or not quote.strip() or quote not in out['author_quote']):
            raise ValueError('target_scope_nonmatching_policy_invalid')
    elif quote is not None:
        raise ValueError('target_scope_nonmatching_policy_invalid')
    source = next((s for s in vocabulary(capabilities) if s['id'] == out['source_id']), None)
    target_class = out.get('target_class')
    if target_class is None:
        out.pop('target_class', None)
    else:
        from app.services.authoring_material_preparation import capability_catalog
        material_source = capability_catalog(capabilities)['sources'].get(out['source_id']) or {}
        if (out['status']!='suggested' or out['field_values'] or exclude_nonmatching
                or target_class['author_quote'] not in out['author_quote']
                or target_class['class_name'] not in target_class['author_quote']
                or not material_source.get('source_lookup')):
            raise ValueError('target_scope_class_binding_invalid')
    if out['status'] == 'unsupported':
        if not out['unsupported_conditions'] or out['source_id'] is not None or out['field_values']:
            raise ValueError('target_scope_unsupported_invalid')
        description = '这段对象范围暂时不能直接选出记录，请修改范围或拆成工作流步骤。'
    else:
        if source is None or out['unsupported_conditions']:
            raise ValueError('target_scope_source_invalid')
        for field, values in out['field_values'].items():
            allowed = source['fields'].get(field)
            if (not allowed or not values or len(values) != len(set(values))
                    or not set(values) <= set(allowed['known_values'])):
                raise ValueError('target_scope_field_value_invalid')
        labels = [source['fields'][f]['label'] + '为' + '、'.join(v) for f, v in out['field_values'].items()]
        description = source['label'] + ('；' + '；'.join(labels) if labels else '，逐条检查') + '；拿不准的记录保留。'
        if target_class:
            description += '按已确认资料核实“'+target_class['class_name']+'”类别；不能确认的记录单列，请人工核对。'
        if exclude_nonmatching:
            description += '其他已写明类别不检查；未写明或原文不能核实的保留核对。'
    if not exclude_nonmatching:
        # Keep existing proposals byte-for-byte stable when no new policy was adopted.
        out.pop('nonmatching_policy')
        out.pop('nonmatching_author_quote')
    value = dict(schema_version=VERSION, **binding(checkpoint, capabilities), **out, description=description)
    return dict(value, proposal_hash=digest(value))


def current(saved, checkpoint, capabilities):
    if not saved:
        return None
    try:
        output = {k: deepcopy(saved[k]) for k in TargetScopeOutput.model_fields if k in saved}
        if 'nonmatching_policy' not in output and 'nonmatching_author_quote' not in output:
            # Only complete historical saved proposals may recover the old default.
            output.update(nonmatching_policy='retain_unrecognized', nonmatching_author_quote=None)
        rebuilt = proposal(checkpoint, capabilities, output)
        if rebuilt != saved:
            return None
        return rebuilt
    except (ValueError, KeyError, TypeError):
        return None


UNKNOWN_SCOPE_NOTICE = '类别归属无法确认的记录单列为范围待确认，不生成检查项，请人工核对。'


def public(value):
    projected = {k: deepcopy(value[k]) for k in ('proposal_hash', 'status', 'source_id',
        'description', 'author_quote', 'unsupported_conditions')}
    if value.get('target_class') and value['status'] == 'suggested':
        projected['description'] += UNKNOWN_SCOPE_NOTICE
    return projected


def resolve(checkpoint, capabilities, target, saved):
    value = current(saved, checkpoint, capabilities)
    if (not value or value['status'] != 'suggested'
            or value['proposal_hash'] != target.get('scope_proposal_hash')
            or value['source_id'] != target.get('source_id') or target.get('exact_names')):
        from app.services.authoring_runtime_bridge import fail
        fail('bridge_target_scope_changed', '检查对象的要求或来源已变化，请重新理解范围并查看样例。')
    return value


def declaration(checkpoint, capabilities, target, saved):
    """One identical text prefix and RowSelection for preview and compilation."""
    value = resolve(checkpoint, capabilities, target, saved)
    source = next(s for s in capabilities['sources'] if s['id'] == value['source_id'])
    header = '## 已确认的检查对象范围\n'
    text = '作者范围原话：' + value['author_quote'] + '\n理解的记录范围：' + value['description']
    # JSON makes the exact finite declaration visible without interpreting prose.
    text += '\n按来源已核准字段选择：' + json.dumps(value['field_values'], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    exclude_nonmatching = value.get('nonmatching_policy') == 'exclude_nonmatching'
    if exclude_nonmatching:
        text += '\n排除其他已写明类别的作者原话：' + value['nonmatching_author_quote']
    loc = dict(path=RULES_PATH, start=len(header), end=len(header) + len(text),
        text_hash=hashlib.sha256(text.encode()).hexdigest())
    selection = dict(data_types=deepcopy(source['data_types']), name_field=source['name_field'], source_locator=loc)
    if source.get('raw_projection'):
        selection['raw_projection'] = deepcopy(source['raw_projection'])
    if value['field_values']:
        selection['field_value_sets'] = {field: dict(values=deepcopy(values),
            known_values=None if exclude_nonmatching else deepcopy(source['target_fields'][field]['known_values']), aliases={},
            confirmed=True, source_locator=deepcopy(loc)) for field, values in value['field_values'].items()}
    result = dict(prefix=header + text + '\n\n', selection=selection, declaration_hash=digest(selection))
    if value.get('target_class'):
        result['target_class'] = deepcopy(value['target_class'])
    return result


def make_suggestion(conn, checkpoint, capabilities, *, user_id, llm_client=None, source_id=None):
    from app.services.authoring_runtime_bridge import core_answers
    from app.services.authoring_assist_service import _call
    from app.services.authoring_material_preparation import capability_catalog
    answers = core_answers(checkpoint)
    allowed_sources = vocabulary(capabilities)
    if source_id is not None:
        allowed_sources = [source for source in allowed_sources if source['id'] == source_id]
        if not allowed_sources:
            raise ValueError('target_scope_source_invalid')
    classification_sources = list(capability_catalog(capabilities)['sources'])
    if source_id is not None:
        classification_sources = [sid for sid in classification_sources if sid == source_id]
    context = dict(instruction=(
        '只把作者C2对象范围映射到允许来源和已有字段正值；一个技能只能有一个共同范围。'
        'source_id仅能选allowed_sources中的id，field_values仅能选其fields的known_values；不按记录名称猜类别。'
        '完整阅读C2.range、C2.unit和C2.note；若范围和单位都只重复判断单位，且备注非空，必须引用备注。'
        '检查对象名称中明确限定的类别也属于范围。如类别不能映射到已允许字段，且来源在classification_sources中，必须提交target_class；'
        'class_name逐字摘录作者类别名，author_quote逐字摘录C2范围原句，field_values必须为空；'
        'target_class只声明目标用途，必须另经作者确认资料类别和样例核实，不能按名称猜成员。'
        'author_quote必须取C2.range、C2.unit、C2.note单个字段中的一段连续原文，优先引用含对象和限制条件的一栏；'
        '不得拼接两栏、概括改写或补词，unsupported时也一样。没有字段限制时field_values为空。'
        '每次必须显式提交nonmatching_policy和nonmatching_author_quote，不能省略任一字段。'
        '字段选择可编译、field_values恰好一个字段，且作者明确表示其他类别不检查时，必须使用exclude_nonmatching并逐字引用排除边界；'
        '其他情况必须使用retain_unrecognized、nonmatching_author_quote=JSON null，不得填写字符串。'
        'nonmatching_author_quote必须逐字摘录该明确排除边界，并包含在author_quote内；不得从只选某类推断排除其他类别。'
        '这只排除原文可核实且已写明的其他字段值，未写明或原文不能核实的记录仍保留核对。'
        '不支持的范围、无字段或多个字段均不能用exclude_nonmatching；默认策略不得附排除边界原话。'
        '不同方面需要不同对象范围、按名称筛选、数值条件、时间先后或对象间关系决定对象范围、没有允许来源，或既无可选字段也无已允许类别能力时，'
        '必须status=unsupported、source_id=null、field_values={}，在unsupported_conditions逐条保留不能编译的条件；禁止退回全部。'
        'C5/C6是必要上下文，不能把需要后续判断的条件暗中当对象选择。'
        '提交根对象只允许这八个字段：status、source_id、field_values、author_quote、unsupported_conditions、nonmatching_policy、nonmatching_author_quote、target_class；'
        '不得增加额外字段、解释字段或包裹外层，也不得输出词表、别名、confirmed、定位器或运行参数。'),
        C2=answers['C2'], context={k: answers[k] for k in ('C1', 'C5', 'C6')},
        allowed_sources=allowed_sources,
        classification_sources=classification_sources,
        response_json_schema=TargetScopeOutput.model_json_schema())
    out, error = _call(conn, TargetScopeOutput, context, user_id=user_id, purpose='target_scope',
        llm_client=llm_client, format_attempts=1, max_attempts=1)
    if error is not None:
        raise ValueError('target_scope_suggestion_failed') from error
    try:
        value = proposal(checkpoint, capabilities, out)
        if source_id is not None and value['status'] == 'suggested' and value['source_id'] != source_id:
            raise ValueError('target_scope_source_invalid')
        return value
    except ValueError as exc:
        allowed_codes = {'target_scope_quote_invalid', 'target_scope_nonmatching_policy_invalid',
            'target_scope_class_binding_invalid', 'target_scope_unsupported_invalid',
            'target_scope_source_invalid', 'target_scope_field_value_invalid'}
        code = exc.args[0] if exc.args and isinstance(exc.args[0], str) else None
        logging.getLogger(__name__).warning('target_scope_binding_rejected reason=%s',
            code if code in allowed_codes else 'target_scope_output_invalid')
        raise
