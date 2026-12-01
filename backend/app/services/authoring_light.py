"""B1 light authoring and source-bound drafting. Does not create or execute a skill."""
from copy import deepcopy
import json
import re
from uuid import uuid4
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.schemas.authoring_light import (Basis, Core1, Core2, Core3, Core4, Core5, Core6,
                                        Core7, Core8, Core9, Core10, CoreAnswer, CoreSuggestion as _CoreSuggestion)
from app.schemas.authoring_questions import DraftAnswer, RegisteredItem

PROFILE = 'b1_light/v1'
CATALOG = 'core_questions/v1'
POLICY_VERSION = 'authoring_platform_policy/v1'
GENERAL_VERSION = 'authoring_general_policy/v1'
ORDER = ('C1', 'C2', 'C3', 'C4', 'C5', 'C6', 'C7', 'C8', 'C10', 'C9')
REQUIRED = ORDER[:3]
TITLES = dict(zip(ORDER, ('检查方面', '对象与范围', '判断标准', '判断所用记录', '一次性记录',
                        '范围外与计划', '时间与先后', '多条记录', '结果用词', '信息不足时')))
PROMPTS = dict(zip(ORDER, ('这次要检查什么？', '检查哪些记录，按什么单位判断？', '每个方面按什么标准判断？',
    '哪些记录能支持判断？', '一次性记录要怎么查？', '范围外的记录和计划怎么算？',
    '需要判断先后或持续多久吗？', '多条记录要放在一起看吗？', '结果用什么词，表示什么？', '信息不全或有矛盾时怎么办？')))
TOPICS = dict(zip(('T1', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'T8'),
    ('特殊对象与范围', '判断条件与例外', '材料与时间细节', '记录合并与计算', '不同说法与冲突', '特定信息不足的情况', '标准与用词说明', '结果栏目与排序')))
PLATFORM = [
    ('出处可以查到', '保留原文、位置、版本与整理过程；换算或合并不覆盖原始记录。'),
    ('没读到与没记载分开', '分别说明尚未读取、没有记载、看不清和记录矛盾，不相互替代。'),
    ('每项检查都有交代', '列出已检查、未检查及不适用的部分；不适用需要有实际范围和记录支持。'),
    ('系统中断不当成检查结论', '系统未完成的部分单独标明；已经完成的其他结果仍保留。'),
    ('核对提醒与检查结论分开', '出处不足等核对提示单独显示，不自动把检查结论改成正常或需人工。'),
    ('只使用有权查看、对应正确的资料', '核对资料权限、版本和所对应的记录；无权使用资料、认错记录或超出约定范围的内容不采纳。'),
    ('保留结果的适用限制', '部分完成时会说明未完成部分，不能把局部结果说成全部检查完成。'),
]
GENERAL_NOTICE = '此项按通常的判断方法处理（尚未补充院内要求）'
GENERAL_TEXT = ('没有填写的细节，在你确定的范围内按已选标准和通常的判断方法处理；结果会标明“' + GENERAL_NOTICE + '”。'
    '信息不足仍按你确认的办法处理，不据此补造事实或默认判正常。')
PURE_PLATFORM = {'G3.locator', 'G6.unread', 'G8.notice', 'G8.coverage', 'G8.completeness', 'G8.raw_derived'}
MIXED = {'G1.inventory', 'G3.context', 'G3.verified', 'G3.time_precision', 'G3.cutoff', 'G3.late', 'G3.version_use',
    'G4.duplicate', 'G4.repeat', 'G4.uncertain_duplicate', 'G4.precision', 'G4.count', 'G6.missing',
    'G6.unreadable', 'G6.conflict', 'G6.invalid', 'G6.ambiguous', 'G7.basis', 'G7.change', 'G8.na', 'G8.overall', 'G8.quote'}
CORE_REFS = {
    'G1.aspects': ['C1'], 'G1.unit': ['C2'], 'G1.include': ['C2', 'C5'], 'G1.exclude': ['C2', 'C5'],
    'G1.boundary': ['C6'], 'G2.purpose': ['C4'], 'G3.roles': ['C4'], 'G3.time_role': ['C7'],
    'G3.window': ['C6', 'C7'], 'G3.time_precision': ['C7'], 'G4.level': ['C2'], 'G4.group': ['C8'],
    'G4.segment': ['C8'], 'G4.summary': ['C8'], 'G6.missing': ['C9'], 'G6.unreadable': ['C9'],
    'G6.conflict': ['C9'], 'G6.ambiguous': ['C9'], 'G6.impact': ['C9'], 'G7.basis': ['C3'],
    'G7.applicability': ['C3'], 'G8.labels': ['C10'], 'G8.limits': ['C10'], 'G8.na': ['C5'],
}
NA = {
    'C5': '单次记录不需要另外一套办法；范围内记录均按已选方面照常检查。',
    'C6': '只检查前面选定范围内的记录；范围外记录、未实施计划和跨界部分不参与本次判断。',
    'C7': '不判断先后、持续时间或阶段变化；日期仅用于识别和展示。',
    'C8': '按前面确定的判断单位各自检查，不另作跨对象合并或汇总。',
}
DEFAULTS = {c().key: c().model_dump() for c in (Core1, Core2, Core3, Core4, Core5, Core6, Core7, Core8, Core9, Core10)}
GENERAL_RESULT_CATEGORIES = {'general-normal': 'no_concern', 'general-issue': 'issue', 'general-manual': 'manual_required'}
MODE_NAMES = {'reference': '使用所选资料', 'input': '使用记录中的标准', 'own': '我来写判断标准', 'combined': '几种办法一起用',
              'package': '按名称查参考数据包'}
RECORD_MODE_NAMES = {**MODE_NAMES, 'reference': '看所选资料', 'input': '看病历里有没有写'}
BOUNDARY = {'exclude': '不参与判断', 'include': '纳入判断', 'background': '仅作背景参考', 'conditional': '有条件参与', 'partial': '只让部分情况参与'}
BOUNDARY_CASES = {'outside': '范围外已发生的记录', 'plan': '尚未实施的计划', 'crossing': '跨越范围的部分'}


class _LightDraft(BaseModel):
    model_config = {'extra': 'forbid'}
    name: str = Field(default='', max_length=40)
    suggestions: list[_CoreSuggestion] = Field(default_factory=list, max_length=10)

    @field_validator('suggestions', mode='before')
    @classmethod
    def valid_suggestion_rows(cls, value):
        if not isinstance(value, list) or len(value) > 10:
            raise ValueError('light_suggestions_invalid')
        valid = []
        for row in value:
            try:
                valid.append(_CoreSuggestion.model_validate(row))
            except ValidationError:
                # Reject the whole malformed row; never repair its key/source
                # or discard independent, strictly valid questions with it.
                continue
        if value and not valid:
            raise ValueError('light_suggestions_invalid')
        return valid


_DRAFT_INSTRUCTION = '''你是创建助手，只把作者原话整理为十项候选，不创建、不执行、不确认。
回答必须符合 response_json_schema。各题最多一项；没有提到的题可以不返回。
name取原话中的一段短句（40字以内）。所有自由文本字段逐字摘录原话，不改写、不补字；
quote保留该题完整的原话句段，包括否定、条件和范围，禁止截掉“不”“只有”等改变意思。
C1列作者明确要分别核对的独立问题，检查对象和范围放C2。原话要求“核对A，以及B”时，
把两个问题分别列为方面，不要只填对象名；“以及”只是一个问题里的并列对象时不拆。
每个方面的label优先逐字摘录完整问题片段，保留各自的条件、否定和范围；并在evidence的
aspects.0.label、aspects.1.label等逐个提供该方面的原话，必须包含在本题quote中。
若label用了概括名称，系统会用这段逐方面原话显示；没有逐方面原话不能补造常见检查项目。
每个非空mode、overview、kind、ref、parts及true的separate、关联选择，都必须在evidence逐字段
提供完整原话依据，路径如mode、standards.0.mode、common.mode、diffs.0.handling.mode。
找不到明确原话依据就留空，不能用“通常”“一般”替作者决定。技术id用a1、l1等并保持内部一致。
advanced_question_ids、file_ids必须空；不能绑定未提供的资料。C3只有作者明确给出的判断标准才能填写，
如“是否超过7天”是作者给定的标准；“检查合理性”“按规定”没有给出实际标准，必须留空。
C3.mode=own表示作者已在原话写了标准，input表示明确使用输入记录中的标准，禁止猜测来源。
C4使用什么事实记录与如何处理概括说明是两件事，没说的字段留空。C7提到疗程可表示需要时间判断，
但未说明的起止时间、足够条件必须留空。C10的输出栏目不等于结论用词，不得自造“正常/异常”。
C5=all、C6=exclude、C7=no、C8=independent分别是明确的“不另设单次办法/排除范围外与计划/
不判断时间/不合并汇总”约定；不能因原话没提就选它们。C9缺信息的办法未说就留空。
“所有/全部/每一条”表示检查范围，不能据此填写一次性记录的处理方式；
C5=all需要作者明确说明单次记录不另设办法。
所有候选仍须作者核对，原话存在不代表已经证明语义正确。'''

_RECORD_DRAFT_INSTRUCTION = '''把作者原话整理为检查方面和对象范围的候选，严格按 response_json_schema 返回。
每个候选都必须有 answer 与 quote，key 放在 answer 内。只返回 C1、C2，不能代作者确认。
C1 的 aspects 中，每行一个独立检查问题，id 用 a1、a2 等，label 逐字摘录完整问题，保留否定、
条件、阈值和判断所用资料。C1 的 quote 必须包含所有摘录。label 从具体要核对的问题开始，
省去句首另列的共同检查对象、判断单位和输出要求。
C2.range 逐字摘录共同检查对象和类别限制，C2.unit 只摘录判断单位（如“每一条”），不要把单位也填进 range。
C2.note 只放对象范围的额外说明，不用它代替 range。
quote 必须逐字摘录对应原话；没有写明的字段留空，不添加原话里没有的事实或规则。'''


_NAME_CLAUSE_BREAK = re.compile(r'[,，。;；!?！？:：\r\n]|(?<![0-9])\.|\.(?![0-9])')


_CLAUSE_END = re.compile(r'[，,。；;：:！!？?\r\n]')
_LAST_JOINER = re.compile(r'(?:以及|和|及|与)')
_PREDICATE_MARKER = re.compile(
    r'不|未|是否|并非|没有|无需|无须|别|勿|莫|禁止|只|仅|必须|应当|应该|需要|允许|可以|能够|可能'
    r'|均|都|分别|各自|单独|一律|[应须需可要能无有]$')


def _distributed_label(label, quote):
    """Find a list item with its shared predicate, or the clause whose predicate would be cut."""
    if not label or label in quote:
        return False, ''
    rejected = ''
    for cut in range(1, len(label) - 1):
        head, tail = label[:cut], label[cut:]
        start = quote.find(tail)
        while start > 0:
            prefix = _CLAUSE_END.split(quote[:start])[-1]
            items = prefix.split('、')
            if len(items) >= 2:
                items[-1:] = _LAST_JOINER.split(items[-1])
                if all(items) and (head in items[1:] or items[0].endswith(head)):
                    if not any(_PREDICATE_MARKER.search(item) for item in items[1:] if item != head):
                        return True, ''
                    clause_end = _CLAUSE_END.search(quote, start)
                    rejected = quote[start - len(prefix):clause_end.start() if clause_end else len(quote)].strip()
            start = quote.find(tail, start + 1)
    return False, rejected


def distributed_label(label, quote):
    """Whether the complete shared predicate follows an enumerated item."""
    return _distributed_label(label, quote)[0]


def _fallback_draft_name(text):
    original = text.strip()
    clauses = map(str.strip, _NAME_CLAUSE_BREAK.split(original))
    return next((clause for clause in clauses if clause), original)[:40]


def draft_from_text(conn, *, text, user_id, llm_client=None, suggest_standard_sources=False):
    """Use the authoring route with one retry for invalid output format."""
    from app.services.authoring_assist_service import _call, _review_format_error
    from app.services.authoring_form_service import AuthoringFormError
    if '\x00' in text:
        raise AuthoringFormError('form_text_invalid_character')
    if not text.strip():
        raise AuthoringFormError('form_describe_text_empty')
    try:
        size = len(text.encode('utf-8'))
    except UnicodeEncodeError as exc:
        raise AuthoringFormError('form_text_invalid_utf8') from exc
    if size > 262144:
        raise AuthoringFormError('form_describe_text_too_large')
    keys = REQUIRED[:2] if suggest_standard_sources else ORDER
    out, failure = _call(conn, _LightDraft, dict(user_text=text,
        instruction=_RECORD_DRAFT_INSTRUCTION if suggest_standard_sources else _DRAFT_INSTRUCTION,
        questions=[dict(key=k, title=TITLES[k], question=PROMPTS[k]) for k in keys]),
        user_id=user_id, purpose='light_draft', llm_client=llm_client, error_formatter=_review_format_error,
        format_attempts=2, retry_exceptions=(json.JSONDecodeError, ValidationError), max_attempts=1)
    return project_draft(text, out, failure=bool(failure), suggest_standard_sources=suggest_standard_sources)


def project_draft(text, out, *, failure=False, suggest_standard_sources=False):
    keys = REQUIRED[:2] if suggest_standard_sources else ORDER
    answers, sources = deepcopy(DEFAULTS), {}
    # A model cannot smuggle a paraphrase, invented threshold, document binding,
    # or unanchored choice into the editable suggestion. Semantics remain advice.
    text_fields = {'label', 'range', 'unit', 'note', 'method', 'facts', 'limit', 'evidence',
                   'enough', 'rule', 'word', 'meaning', 'gap', 'condition'}
    choices = {'mode', 'overview', 'kind', 'ref', 'label_id'}
    distributed = set()
    def clean(value, proof, path=''):
        if isinstance(value, list):
            return [clean(v, proof, f'{path}.{i}') for i, v in enumerate(value)]
        if not isinstance(value, dict):
            return value
        result = {}
        for field, v in value.items():
            p = f'{path}.{field}' if path else field
            witnessed = bool(proof.get(p, '').strip() and proof[p] in text)
            if field in {'advanced_question_ids', 'file_ids'}:
                v = []
            elif field in text_fields and isinstance(v, str) and v and v not in text and not (
                    field == 'label' and v in distributed):
                v = ''
            elif field in choices and v and not witnessed:
                v = ''
            elif field == 'separate' and v and not witnessed:
                v = False
            elif field in {'parts', 'aspect_ids'}:
                v = [x for i, x in enumerate(v) if proof.get(f'{p}.{i}', '').strip() and proof[f'{p}.{i}'] in text]
            result[field] = clean(v, proof, p)
        return result
    seen = set()
    for suggestion in (out or {}).get('suggestions', []):
        a, quote = suggestion['answer'], suggestion['quote']
        key = a['key']
        if key not in keys or key in seen or not quote.strip() or quote not in text:
            continue
        seen.add(key)
        if key == 'C1':
            for i, aspect in enumerate(a['aspects']):
                original = suggestion['evidence'].get(f'aspects.{i}.label', '')
                split, rejected_clause = _distributed_label(aspect['label'], quote)
                if split:
                    # One listed item with the predicate the list shares, e.g.
                    # "甲、乙、丙是否…" -> "乙是否…"; both parts verbatim.
                    distributed.add(aspect['label'])
                elif rejected_clause:
                    aspect['label'] = rejected_clause
                elif aspect['label'] and aspect['label'] not in text and original.strip() and original in quote:
                    # Use the witnessed question itself, never the model's
                    # paraphrase or a topic-wide quote as an inferred aspect.
                    aspect['label'] = original
        a = clean(a, suggestion['evidence'])
        # External references require the later explicit reference picker.
        if key == 'C3':
            for standard in a['standards']:
                if standard['mode'] in ('reference', 'package') or standard['mode'] == 'combined' and (
                        {'reference', 'package'} & set(standard['parts'])):
                    standard['mode'] = ''
                # A package and its sections are the author's choice, never suggested.
                standard.pop('package', None)
        answers[key], sources[key] = a, quote
    if suggest_standard_sources:
        _trim_record_aspect_intro(answers['C1']['aspects'], answers['C2'])
    aspect_map = {x['id']: f'suggested-aspect-{i+1}' for i, x in enumerate(answers['C1']['aspects']) if x['label']}
    label_map = {x['id']: f'suggested-label-{i+1}' for i, x in enumerate(answers['C10']['labels']) if x['word']}
    answers['C1']['aspects'] = [dict(x, id=aspect_map[x['id']]) for x in answers['C1']['aspects'] if x['label']]
    answers['C10']['labels'] = [dict(x, id=label_map[x['id']]) for x in answers['C10']['labels'] if x['word']]
    def link(value):
        if isinstance(value, list):
            return [link(x) for x in value]
        if not isinstance(value, dict):
            return value
        return {k: ([aspect_map[x] for x in v if x in aspect_map] if k == 'aspect_ids'
                    else aspect_map.get(v, '') if k == 'aspect_id'
                    else label_map.get(v, '') if k == 'label_id'
                    else link(v)) for k, v in value.items()}
    answers = {k: link(v) for k, v in answers.items()}
    answers['C3']['standards'] = [s for s in answers['C3']['standards'] if s['aspect_id']]
    if suggest_standard_sources:
        evidence = _suggest_standard_sources(answers['C1']['aspects'], answers['C3']['standards'], text, answers['C2'])
        if evidence:
            sources['C3'] = '\n'.join(dict.fromkeys(evidence.values()))
    # Keep the quote as context. The author chooses the judgment unit.
    answers['C2']['unit'] = ''
    for key in ('C6', 'C9'):
        for i, difference in enumerate(answers[key]['diffs']):
            difference['id'] = f'suggested-{key}-difference-{i+1}'
    state = dict(core_answers=answers)
    name = (out or {}).get('name', '')
    return dict(original_text=text, name=name if name.strip() and name in text else _fallback_draft_name(text),
        answers=[answers[k] for k in ORDER], sources=sources,
        missing={k: errors(state, k, {}, {dep: True for dep in ORDER}) for k in ORDER}, fallback=bool(failure))


def _record_aspect_intro(requirement):
    from app.services.authoring_target_scope import quote_sources

    # Only trim a leading scope already captured separately, followed by the
    # exact unit and a new question. Leave other clause shapes for the author.
    scope = quote_sources(requirement)[0].strip()
    unit = requirement['unit'].strip()
    if not scope or not unit or scope == unit:
        return
    return re.compile(r'^(?:检查|核对|审核)?' + re.escape(scope) + r'[，,：:]\s*'
        r'(?:核对|检查|审核)\s*' + re.escape(unit) + r'\s*(?=是否|有没有|有无)')


def _trim_record_aspect_intro(aspects, requirement):
    intro = _record_aspect_intro(requirement)
    if intro:
        for aspect in aspects:
            aspect['label'] = intro.sub('', aspect['label'], count=1)


def _suggest_standard_sources(areas, standards, original, requirement):
    by_aspect = {s['aspect_id']: s for s in standards}
    intro = _record_aspect_intro(requirement)
    prefix = intro.match(original) if intro else None
    evidence = {}
    for aspect in areas:
        quote = aspect['label'].strip()
        if not quote or quote not in original:
            continue
        leaflet = '说明书' in quote
        record = any(term in quote for term in ('病历', '病程', '记录'))
        source_quote = quote
        if not leaflet and not record and prefix and '病历' in prefix[0] and original.startswith(quote, prefix.end()):
            # The shared scope can ground a documentation check, not a
            # threshold or an external judgment standard.
            if re.match(r'(?:是否(?:写明|记载)|(?:有没有|有无)(?:写明|记载))', quote):
                record = True
                source_quote = original[:prefix.end() + len(quote)]
        if leaflet == record:
            continue
        if re.search(r'(?:不按|不看|不用|不使用|不参照|无需参考)[^，。；]*(?:说明书|病程|病历|记录)', quote):
            continue
        standard = by_aspect.get(aspect['id'])
        if standard and standard['mode']:
            continue
        if standard is None:
            standard = Basis(aspect_id=aspect['id']).model_dump()
            standards.append(standard)
        standard.update(mode='reference' if leaflet else 'input', method=standard['method'] or quote)
        evidence[aspect['id']] = source_quote
    return evidence


def uses_package(standard):
    return standard.get('mode') == 'package' or standard.get('mode') == 'combined' and 'package' in standard.get('parts', [])


def package_adapters():
    from app.services import reference_lookup
    return reference_lookup.adapters()


def package_label(key):
    try:
        return package_adapters()[key].describe()['label']
    except (KeyError, OSError, ValueError):
        return '尚未选择数据包'


def is_light(state):
    return state.get('schema_version') == 'authoring_questions/v3'


def answer(state, key):
    return deepcopy(state.get('core_answers', {}).get(key) or DEFAULTS[key])


def aspects(state):
    return answer(state, 'C1')['aspects']


def record_defaults(state):
    """Use existing valid core shapes so the bridge sees the same ten-rule contract."""
    from app.services.result_display import status_labels

    labels = status_labels()
    settings = {
        'C4': dict(facts='查阅与检查对象对应的原始记录，分别用能支持该事实的记载核对。',
                   overview='limited', limit='只用于核对明确写出的内容；涉及实际发生情况时查对应原始记录。'),
        'C5': dict(mode='all'),
        'C6': dict(mode='exclude'),
        'C7': dict(mode='yes', evidence='判断标准涉及时，查阅对应记录中的日期、时间和相关记载。',
                   enough='只在已确认的标准需要时判断先后或持续时间。时间资料不够计算或核对时，按信息不足处理。'),
        'C8': dict(mode='independent'),
        'C10': dict(labels=[
            dict(id='general-normal', word=labels['no_concern'], meaning='现有依据支持这项检查未见问题。'),
            dict(id='general-issue', word=labels['issue'], meaning='现有依据支持这项检查发现问题。'),
            dict(id='general-manual', word=labels['manual_required'], meaning='现有依据不足以作出确定判断。'),
        ], limit='结论仅适用于本次查到的记录和已确认的检查方面。'),
        'C9': dict(aspect_ids=[a['id'] for a in aspects(state)],
                   common=dict(DEFAULTS['C9']['common'], mode='other',
                               condition='按已确认的标准核对已有记录；证据不足或有矛盾而无法判断时，说明缺口并列为需人工核对。')),
    }
    return {key: {**deepcopy(DEFAULTS[key]), **values} for key, values in settings.items()}


def rules(state):
    a = answer(state, 'C9')
    return [a['common']] + [d['handling'] for d in a['diffs']]


def dependencies(state, key):
    a = answer(state, key)
    deps = {'C3': ['C1', 'C2'], 'C6': ['C2'], 'C8': ['C2']}.get(key, [])[:]
    if key == 'C5' and a['mode'] == 'partial' or key == 'C8' and a['mode'] == 'vary':
        deps.append('C1')
    if key == 'C9':
        deps.append('C1')
        for rule in rules(state):
            if rule['mode'] == 'continue':
                deps.append('C3')
            if rule['mode'] in {'uncertain', 'conditional'}:
                deps.append('C10')
            if rule['mode'] == 'excluded' and rule['ref']:
                deps.append(rule['ref'])
    return sorted(set(deps))


def used_files(a):
    if a.get('key') != 'C3':
        return []
    return list(dict.fromkeys(fid for s in a['standards']
        if s['mode'] == 'reference' or s['mode'] == 'combined' and 'reference' in s['parts'] for fid in s['file_ids'] if fid))


def method_file_ids(state):
    values = [answer(state, 'C3')] + [c['core_answer'] for c in state.get('core_confirmations', []) if c.get('core_answer')]
    return list(dict.fromkeys(fid for a in values for fid in used_files(a)))


def method_sources(conn, row, *, user_id, is_admin, lock=False, method_ids=None):
    """Bind a whole-document METHOD to a real ACL/version, without inventing an excerpt."""
    from app.services.library_file_service import get_file_or_raise
    from app.core.knowledge_reference_policy import is_reference_document
    form = row['form_json']
    if method_ids is None:
        method_ids = method_file_ids(form['authoring_questions'])
    result = {}
    for fid in dict.fromkeys([*form['basis_file_ids'], *method_ids]):
        result[fid] = None
        if fid not in form['basis_file_ids']:
            continue
        try:
            if lock:
                conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR SHARE', (user_id,)).fetchall()
                conn.execute('SELECT file_id FROM files WHERE file_id=%s FOR SHARE', (fid,)).fetchall()
                conn.execute('SELECT doc_id FROM kb_documents WHERE source_file_id=%s FOR SHARE', (fid,)).fetchall()
            file = get_file_or_raise(conn, file_id=fid, user_id=user_id, is_admin=is_admin)
            if file.get('lifecycle_status') != 'active' or not is_reference_document(file):
                continue
            # Upload bytes are immutable by identity; active parse changes are significant too.
            version = str(file.get('active_parse_run_id') or file.get('file_sha256') or file.get('created_at') or '')
            if not version:
                continue
            result[fid] = dict(file_id=fid, name=file['original_name'], version=version,
                document_id=str(file.get('doc_id') or ''), parse_run_id=str(file.get('active_parse_run_id') or ''),
                file_hash=file.get('file_sha256'), category=str(file.get('doc_type') or '依据资料'),
                version_label='保存于 ' + str(file.get('created_at') or '')[:19].replace('T', ' ')
                    + (' · 版本 ' + str(file['active_parse_run_id'])[:8] if file.get('active_parse_run_id') else ''))
        except ValueError:
            pass
    return result


def is_na(a):
    return a.get('mode') == {'C5': 'all', 'C6': 'exclude', 'C7': 'no', 'C8': 'independent'}.get(a['key'], object())


def effective_answer(state, key):
    """Freeze only the active choices; keep inactive writing in the editable original."""
    a=answer(state,key)
    if key=='C3':
        current={x['id'] for x in aspects(state)}
        a['standards']=[s for s in a['standards'] if s['aspect_id'] in current]
        for s in a['standards']:
            if s['mode']!='combined':s['parts']=[]
            if s['mode'] not in {'reference','combined'} or s['mode']=='combined' and 'reference' not in s['parts']:s['file_ids']=[]
            if not uses_package(s):s.pop('package',None)
    elif key=='C4' and a['overview']=='unused':a['limit']=''
    elif key=='C5':
        if a['mode']!='partial':a['aspect_ids']=[]
        if a['mode']=='all':a['note']=''
    elif key=='C6' and a['mode']=='exclude':a.update(note='',separate=False,diffs=[])
    elif key=='C7' and a['mode']=='no':a.update(evidence='',enough='')
    elif key=='C8' and a['mode']=='independent':a['rule']=''
    elif key=='C9':
        for r in [a['common']]+[d['handling'] for d in a['diffs']]:
            if r['mode'] not in {'uncertain','conditional'}:r['label_id']=''
            if r['mode']!='excluded':r['ref']=''
    return a


def errors(state, key, files, valid=None, *, result_labels=None):
    # Retired aspect rows remain editable history, outside the current C3 contract.
    a, out = effective_answer(state, key) if key == 'C3' else answer(state, key), []
    valid = valid or {}
    aspect_ids = [x['id'] for x in aspects(state)]
    def need(ok, field, message):
        if not ok:
            out.append(dict(field=field, message=message))
    def text(v):
        return bool(v.strip())
    def subset(values):
        return bool(values) and len(set(values)) == len(values) and set(values) <= set(aspect_ids)
    if key == 'C1':
        need(a['aspects'] and all(text(x['label']) for x in a['aspects']), 'aspects', '请至少填写一个检查方面，并补全空着的名称。')
        need(len({x['label'].strip() for x in a['aspects']}) == len(a['aspects']), 'aspects', '检查方面的名称重复了，请合并或改成不同名称。')
        need(len(set(aspect_ids)) == len(aspect_ids), 'aspects', '检查方面的名称重复了，请合并或改成不同名称。')
    elif key == 'C2':
        need(text(a['range']), 'range', '请写清这次检查哪些记录。')
        need(text(a['unit']), 'unit', '请写清什么算一个独立的判断对象。')
    elif key == 'C3':
        need(aspect_ids, 'standards', '请先填写检查方面。')
        entries = {s['aspect_id']: s for s in a['standards']}
        need(len(entries) == len(a['standards']) and set(entries) <= set(aspect_ids), 'standards', '检查方面有变化，请核对各方面使用的标准。')
        for aspect in aspects(state):
            s = entries.get(aspect['id'])
            label = re.sub(r'。+(?=\s*$)', '', aspect['label'])
            if not s or not s['mode']:
                need(False, 'standards', f'请为“{label}”选择标准从哪来。')
                continue
            parts = [s['mode']] if s['mode'] != 'combined' else s['parts']
            if s['mode'] == 'combined':
                need(len(set(parts)) == len(parts) and (len(parts) >= 2 or parts == ['reference'] and len(set(s['file_ids'])) >= 2),
                    'standards', f'“{label}”选择了组合使用，请至少选择两种办法，或选两份不同资料。')
            if 'package' in parts:
                choice = s.get('package') or {}
                from app.services import reference_lookup
                if choice.get('adapter') not in package_adapters() or not choice.get('sections'):
                    need(False, 'standards', f'请为“{label}”选择要查的数据包和章节。')
                else:
                    owner = reference_lookup.adapter(choice['adapter'])
                    try:
                        reference_lookup.validate_sections(reference_lookup.declaration_description(owner), choice['sections'])
                    except ValueError as exc:
                        need(False, 'standards', f'“{label}”的数据包配置无效。{exc}。')
            if 'reference' in parts:
                need(s['file_ids'] and all(files.get(fid) for fid in s['file_ids']), 'standards', f'请为“{label}”选择可用的具体资料。')
                need(len(set(s['file_ids'])) == len(s['file_ids']), 'standards', f'“{label}”重复选择了同一份资料，请改选或删除。')
            if s['mode'] != 'reference':
                # These standalone placeholders supply no judgement method or
                # resolvable reference. Do not attempt to interpret free prose.
                method=s['method'].strip().rstrip('。.!！')
                need(bool(method) and method not in {'随便判断','同上','仅供参考'}, 'standards', f'请写清“{label}”具体怎样判断。')
    elif key == 'C4':
        need(text(a['facts']), 'facts', '请说明使用哪些记录，以及它们能支持什么事实。')
        need(a['overview'], 'overview', '请选择怎样使用概括性说明。')
        if a['overview'] in {'limited', 'insufficient'}:
            need(text(a['limit']), 'limit', '请写清概括性说明能判断到哪一步。')
    elif key == 'C5':
        need(a['mode'], 'mode', '请选择一次性记录的处理办法，也可以选择第一项“不涉及”。')
        if a['mode'] == 'partial':
            need(subset(a['aspect_ids']), 'aspect_ids', '请至少选择一个仍需检查的方面。')
        if a['mode'] == 'other':
            need(text(a['note']), 'note', '请写下具体处理办法。')
    elif key == 'C6':
        need(a['mode'], 'mode', '请选择范围外记录与计划的共同处理办法，也可以选择第一项“不涉及”。')
        if a['mode'] == 'conditional':
            need(text(a['note']), 'note', '请说明范围外记录在什么条件下参与。')
        if a['mode'] == 'partial':
            need(any(d['mode'] in {'include', 'conditional'} for d in a['diffs']), 'diffs', '请添加需要参与的情况；如果都不参与，可选择第一项“不涉及”。')
        if a['mode'] not in {'', 'exclude'}:
            need(len({d['id'] for d in a['diffs']}) == len(a['diffs']), 'diffs', '请补全不同处理的情况与参与方式，或删除这条空白内容。')
            need(len({d['kind'] for d in a['diffs']}) == len(a['diffs']), 'diffs', '同一种情况只能有一条不同处理，请合并后填写。')
            for d in a['diffs']:
                need(d['kind'] and d['mode'], 'diffs', '请补全不同处理的情况与参与方式，或删除这条空白内容。')
                if d['mode'] == 'conditional':
                    need(text(d['note']), 'diffs', '请写清这条不同处理的参与条件。')
    elif key == 'C7':
        need(a['mode'], 'mode', '请选择是否需要时间判断，也可以选择第一项“不涉及”。')
        if a['mode'] == 'yes':
            need(text(a['evidence']) and text(a['enough']), 'evidence', '请写清使用什么时间记录，以及怎样才足够判断。')
    elif key == 'C8':
        need(a['mode'], 'mode', '请选择多条记录的处理办法，也可以选择第一项“不涉及”。')
        if a['mode'] not in {'', 'independent'}:
            need(text(a['rule']), 'rule', '请写清哪些记录放在一起，以及怎样判断。')
    elif key == 'C10':
        need(a['labels'], 'labels', '请至少添加一个结论词，并说明它的含义。')
        need(all(text(x['word']) and text(x['meaning']) for x in a['labels']), 'labels', '请补全每个结论词及其含义，或删除空白行。')
        need(len({x['word'].strip() for x in a['labels']}) == len(a['labels']) and len({x['id'] for x in a['labels']}) == len(a['labels']), 'labels', '结论词重复了，请合并或改成不同用词。')
        need(text(a['limit']), 'limit', '请写清这个结果不能说明什么。')
    elif key == 'C9':
        need(aspect_ids, 'aspect_ids', '请先填写检查方面，再约定信息不足时的处理。')
        need(subset(a['aspect_ids']) and set(a['aspect_ids']) == set(aspect_ids), 'aspect_ids', '检查方面有变化，请核对共同办法适用的全部方面。')
        seen = set()
        need(len({d['id'] for d in a['diffs']}) == len(a['diffs']), 'diffs', '请补全差异对应的情况和检查方面，或删除这条空白差异。')
        for d in a['diffs']:
            need(text(d['gap']) and subset(d['aspect_ids']), 'diffs', '请补全差异对应的情况和检查方面，或删除这条空白差异。')
            for aid in d['aspect_ids']:
                pair = (d['gap'].strip(), aid)
                need(pair not in seen, 'diffs', '同一情况与检查方面有重复处理，请合并后填写。')
                seen.add(pair)
        label_ids = {x['id'] for x in (answer(state, 'C10')['labels'] if result_labels is None else result_labels)}
        for r in rules(state):
            need(r['mode'], 'handling', '请选择共同办法或差异行的处理方式。')
            if r['mode'] in {'uncertain', 'conditional'}:
                need(r['label_id'] in label_ids, 'handling', '请选择在“结果用词”中定义的结论词。')
                need(valid.get('C10'), 'handling', '请先确认“结果用词”，再确认这里使用的结论。')
            if r['mode'] == 'continue':
                need(text(r['condition']), 'handling', '请说明缺口为什么不影响继续判断。')
            if r['mode'] == 'conditional':
                need(text(r['condition']), 'handling', '请写清在什么条件下使用这个结论。')
            if r['mode'] in {'other', 'excluded'}:
                need(text(r['condition']), 'handling', '请写清具体条件或处理办法。')
            if r['mode'] == 'excluded':
                need(r['ref'] and valid.get(r['ref']), 'handling', '请引用一项已经确认的范围约定；信息不足本身不能作为不检查的理由。')
    return out


def render_gap(r, state):
    label = next((x['word'] for x in answer(state, 'C10')['labels'] if x['id'] == r['label_id']), '尚未选择结论词')
    mode, condition = r['mode'], r['condition']
    return {
        'continue': '继续按既定标准核对，不代表正常。' + condition,
        'uncertain': f'暂不作确定结论，使用“{label}”。' + condition,
        'conditional': f'满足条件“{condition}”时，使用“{label}”',
        'excluded': f'按“{TITLES.get(r["ref"], "尚未选择范围约定")}”处理：{condition}',
        'other': condition or '尚未写明具体处理办法。',
    }.get(mode, '尚未选择处理方式')


def render(state, key, files):
    a = answer(state, key)
    names = {x['id']: x['label'] for x in aspects(state)}
    listed = lambda ids: '、'.join(names.get(i, '已移除的方面') for i in ids)
    if is_na(a):
        return NA[key]
    if key == 'C1':
        return '本次检查：' + listed(names) + '。' if names else '添加检查方面后，这里会显示本次要查的事。'
    if key == 'C2':
        return '检查范围：' + (a['range'] or '尚未填写') + '\n判断对象：' + (a['unit'] or '尚未填写') + ('\n补充：' + a['note'] if a['note'] else '')
    if key == 'C3':
        lines = []
        mode_names = RECORD_MODE_NAMES if state.get('record_core_defaults') else MODE_NAMES
        for aid, name in names.items():
            s = next((s for s in a['standards'] if s['aspect_id'] == aid), None)
            if not s or not s['mode']:
                lines.append(name + '：尚未选择标准来源。')
                continue
            line = name + '：' + mode_names[s['mode']] + '。'
            if s['mode'] == 'reference' or s['mode'] == 'combined' and 'reference' in s['parts']:
                for fid in s['file_ids']:
                    f = files.get(fid)
                    line += f'将使用：《{f["name"]}》（{f["version_label"]}）。' if f else '尚未选择可用资料。'
            if uses_package(s):
                choice = s.get('package') or {}
                line += f'查「{package_label(choice.get("adapter"))}」，取：' + ('、'.join(choice.get('sections') or []) or '尚未选择章节') + '。'
            if s['mode'] == 'combined':
                line += '一起使用：' + '、'.join(mode_names[p] for p in s['parts']) + '。'
            line += s['method'] or ('按资料中适用于当前检查对象的规定核对。' if s['mode'] == 'reference' else '尚未写明判断方法。')
            if s['note']:
                line += '\n补充说明：' + s['note']
            lines.append(line)
        return '\n\n'.join(lines) or '先确定要检查的方面，才能逐个选择标准。'
    if key == 'C4':
        return '判断所用记录：' + (a['facts'] or '尚未填写') + '\n概括性说明：' + {'limited': '只能支持一部分判断', 'insufficient': '不足以支持这项判断', 'unused': '本任务不采用此类说明'}.get(a['overview'], '尚未选择') + ('。' + a['limit'] if a['overview'] != 'unused' else '')
    if key == 'C5':
        if a['mode'] == 'partial':
            text = '一次性记录检查：' + listed(a['aspect_ids']) + '；其余已选方面在此情形下不评：' + (listed([i for i in names if i not in a['aspect_ids']]) or '无') + '。其他对象仍按各自适用方面检查。'
        else:
            text = {'none': '本任务范围内没有一次性记录。', 'other': a['note']}.get(a['mode'], '尚未选择一次性记录的处理办法。')
        return text + ('\n补充说明：' + a['note'] if a['note'] and a['mode'] != 'other' else '')
    if key == 'C6':
        text = '共同办法：' + BOUNDARY.get(a['mode'], '尚未选择') + ('；' + a['note'] if a['note'] else '') + ('；需要单独列出来说明。' if a['separate'] else '')
        if a['mode']:
            for d in a['diffs']:
                text += '\n不同处理：' + BOUNDARY_CASES.get(d['kind'], '尚未填写情况') + '：' + BOUNDARY.get(d['mode'], '尚未选择') + ('；' + d['note'] if d['note'] else '') + ('；需要单独列出来说明。' if d['separate'] else '')
        return text
    if key == 'C7':
        return '需要时间判断。时间记录：' + a['evidence'] + '\n足够判断的条件：' + a['enough'] if a['mode'] == 'yes' else '尚未选择是否需要时间判断。'
    if key == 'C8':
        return {'combined': '相关记录合在一起判断', 'summary': '各自判断后，再作汇总', 'vary': '不同方面分别处理'}.get(a['mode'], '尚未选择多条记录的处理办法。') + ('；' + a['rule'] if a['rule'] else '')
    if key == 'C10':
        return '\n'.join(f'“{x["word"] or "尚未填写结论词"}”：{x["meaning"] or "尚未填写含义"}' for x in a['labels']) + '\n结论边界：' + (a['limit'] or '尚未填写')
    text = '共同办法用于：' + listed(a['aspect_ids']) + '。\n' + render_gap(a['common'], state)
    for d in a['diffs']:
        text += '\n不同处理：' + (d['gap'] or '尚未填写情况') + ' → ' + (listed(d['aspect_ids']) or '尚未选择方面') + '：' + render_gap(d['handling'], state)
    return text + ('\n没有单独差异，全部沿用这份共同办法。' if not a['diffs'] else '')


def guard_advanced(state, q, a):
    from app.services.authoring_questions import QuestionError
    if q['template_id'] in PURE_PLATFORM:
        raise QuestionError('questionnaire_platform_readonly', question_ids=[q['question_id']])
    if q['template_id'] == 'G1.aspects' or q['template_id'].startswith('scope.'):
        raise QuestionError('questionnaire_light_scope_at_core', question_ids=[q['question_id']])
    if not set(a.get('labels', [])) <= {x['word'] for x in answer(state, 'C10')['labels']}:
        raise QuestionError('questionnaire_light_labels_at_core', question_ids=[q['question_id']])
    current = {x['id'] for x in aspects(state)}
    bound = {i['id'] for i in q['binding_snapshot'] if i['kind'] == 'aspect'}
    if not bound <= current:
        raise QuestionError('questionnaire_light_scope_at_core', question_ids=[q['question_id']])


def freeze_advanced(state, projected):
    """Checkpoint actual definitions once, with only currently effective members.

    A shared decision's public question row is compacted. Its placeholder is not
    a frozen rule, and a future consumer must not need the editing form to read it.
    """
    from app.services import authoring_question_groups as groups, authoring_questions as q
    last=groups.receipts(state)
    result={}
    for row in projected['questions']:
        if row['status'] not in q.RESOLVED:continue
        c=last[row['question_id']]
        did=c.get('decision_id')
        if not did:
            result[row['question_id']]=dict(kind='direct',template_id=row['template_id'],confirmation=deepcopy(c))
            continue
        rule=result.setdefault(did,dict(kind='shared',template_id=row['template_id'],
            decision=deepcopy(state['shared_decisions'][did]),adoptions=[]))
        rule['adoptions'].append({k:deepcopy(c.get(k)) for k in ('question_id','confirmation_id','group_confirmation_id',
            'member_hash','fingerprint','dependencies','decision_dependencies','confirmed_by','confirmed_at','source_revision')})
    return list(result.values())


def general_policy_binding(aspect_ids, unspecified_topics):
    return dict(version=GENERAL_VERSION, notice=GENERAL_NOTICE, text=GENERAL_TEXT,
        aspect_ids=list(aspect_ids), topics=TOPICS, unspecified_topics=list(unspecified_topics),
        remaining_details='已补充主题中未明确的其他细节')


def project(draft_id, state, legacy, valid_advanced, last_advanced, source_contexts):
    from app.services import authoring_questions as q
    files = (source_contexts or {}).get('_light_files', {})
    invalidated = {e.get('confirmation_id') for e in state['invalidations']}
    last = {c['key']: c for c in state.get('core_confirmations', [])}
    defaults = record_defaults(state) if state.get('record_core_defaults') else {}
    default_state = {**state, 'core_answers': {**state.get('core_answers', {}), **defaults}}
    adopted, contexts, visiting = {}, {}, set()

    def default_receipt(key):
        a = defaults[key]
        scope = adopted.get('C2') if key in {'C6', 'C8'} else None
        standard = adopted.get('C1') if key == 'C9' else None
        identity = [q.digest(a)] + [r['confirmation_id'] for r in (scope, standard) if r]
        return dict(key=key, core_answer=a, effective_answer=a, confirmed_by='system',
            question_id=q.stable_id(draft_id, key, []),
            confirmation_id=q.stable_id(draft_id, 'general-default.' + key, identity),
            adopted_text=render(default_state, key, files))

    def label_rows():
        receipt = adopted.get('C10')
        return receipt['core_answer']['labels'] if receipt and defaults else None

    def visit(key):
        if key in adopted:
            return adopted[key]
        if key in visiting:
            raise q.QuestionError('questionnaire_reference_cycle')
        visiting.add(key)
        a, receipt = answer(state, key), last.get(key)
        deps = {}
        for dep in dependencies(state, key):
            upstream = visit(dep)
            deps[dep] = upstream['confirmation_id'] if upstream else None
        adv = {qid: last_advanced.get(qid, {}).get('confirmation_id') if valid_advanced.get(qid) else None for qid in a['advanced_question_ids']}
        refs = {fid: files.get(fid) for fid in used_files(effective_answer(state, key))}
        metadata = dict(requirement=state['original_requirement'] if key in {'C1', 'C2'} else None,
                        material=state.get('light_material', '') if key == 'C2' else None,
                        processing=(source_contexts or {}).get('_light_processing') if key == 'C2' else None)
        context = dict(dependencies=deps, advanced_dependencies=adv, references=refs, metadata=metadata,
                       catalog=CATALOG, platform=POLICY_VERSION, general=GENERAL_VERSION)
        contexts[key] = context
        author_valid = bool(receipt and receipt['confirmation_id'] not in invalidated
            and receipt['answer_hash'] == q.digest(a) and receipt['context_hash'] == q.digest(context)
            and all(deps.values()) and all(adv.values()) and all(refs.values())
            and not errors(state, key, files, adopted, result_labels=label_rows()))
        adopted[key] = receipt if author_valid else default_receipt(key) if key in defaults else None
        visiting.remove(key)
        return adopted[key]
    for key in ORDER:
        visit(key)
    core = []
    display_state = state
    if label_rows() is not None:
        display_state = {**state, 'core_answers': {**state['core_answers'], 'C10': adopted['C10']['core_answer']}}
    for key in ORDER:
        a, c = answer(state, key), last.get(key)
        receipt = adopted[key]
        using_default = key in defaults and receipt is not c
        text = render(display_state if key == 'C9' else state, key, files)
        deps = contexts[key]['dependencies']
        errs = errors(state, key, files, adopted, result_labels=label_rows())
        if any(not value for value in deps.values()):
            errs.append(dict(field='dependencies', message='请先确认这里引用的要求：' + '、'.join(TITLES[k] for k, v in deps.items() if not v) + '。'))
        if any(not value for value in contexts[key]['advanced_dependencies'].values()):
            errs.append(dict(field='advanced_dependencies', message='这里引用的补充已变化，请先核对补充，或移除引用。'))
        disposition = 'not_applicable' if is_na(a) else 'author'
        row = dict(question_id=q.stable_id(draft_id, key, []), template_id='core.' + key, key=key, title=TITLES[key],
            prompt=PROMPTS[key], core_answer=a, fingerprint=q.digest([CATALOG, key]),
            answer=DraftAnswer(requested_disposition=disposition).model_dump(),
            answer_hash=q.digest(a), source_hash=q.digest(contexts[key]), context_hash=q.digest(contexts[key]),
            context_snapshot=contexts[key],
            target_before_hash=q.digest(receipt['adopted_text'] if receipt else ''),
            readback=text, candidate_text=text,
            status=('confirmed_not_applicable' if is_na(receipt['core_answer']) else 'confirmed_author') if receipt else ('stale' if c else 'open'),
            confirmation=deepcopy(receipt), dependencies=deps, errors=errs,
            stale_reason=('你修改了这题的内容，请重新确认。原回答已保留。' if c and c['answer_hash'] != q.digest(a)
                else '这题引用的内容已经变化，请重新核对。原回答已保留。') if c and receipt is not c else '',
            source_unavailable=any(not f for f in contexts[key]['references'].values()),
            bindings=[], unexpanded=False, destination='body_section', target_binding=dict(section='checks', anchor=key),
            affected_question_ids=[q.stable_id(draft_id, k, []) for k in ORDER if key in dependencies(state, k)])
        row['readback_hash'] = q.digest([row['answer_hash'], row['source_hash'], row['target_before_hash'], text])
        if key in defaults:
            row['default_readback'] = default_receipt(key)['adopted_text']
            row['using_general_default'] = using_default
        if key == 'C3' and defaults and not receipt:
            suggestions = []
            evidence = _suggest_standard_sources(aspects(state), suggestions, state['original_requirement'], answer(state, 'C2'))
            standards = {(s['aspect_id'], s['mode'], s['method']) for s in a['standards']}
            row['suggested_basis_source'] = '\n'.join(dict.fromkeys(
                evidence[s['aspect_id']] for s in suggestions if (s['aspect_id'], s['mode'], s['method']) in standards))
        core.append(row)
    supplements = []
    supplement_last = {c['topic']: c for c in state.get('supplement_confirmations', [])}
    # A supplement is constrained by the actual confirmed scope and result agreement.
    constraint = {k: adopted[k]['confirmation_id'] if adopted[k] else None for k in ('C1', 'C2', 'C5', 'C6', 'C8', 'C9', 'C10')}
    for topic, title in TOPICS.items():
        text, c = state.get('supplements', {}).get(topic, ''), supplement_last.get(topic)
        ok = bool(c and c['confirmation_id'] not in invalidated and c['answer_hash'] == q.digest(text)
                  and c['context_hash'] == q.digest(constraint) and all(constraint.values()))
        row = dict(question_id=q.stable_id(draft_id, 'supplement.' + topic, []), template_id='supplement.' + topic,
            topic=topic, title=title, text=text, readback=text, candidate_text=text,
            answer=DraftAnswer().model_dump(), status='confirmed_author' if ok else ('stale' if c else 'open'),
            answer_hash=q.digest(text), source_hash=q.digest(constraint), context_hash=q.digest(constraint),
            target_before_hash=q.digest(c['adopted_text'] if ok else ''), confirmation=deepcopy(c) if ok else None,
            constraints=constraint, bindings=[], unexpanded=False, affected_question_ids=[],
            target_binding=dict(section='checks', anchor=topic), destination='body_section')
        row['readback_hash'] = q.digest([text, row['source_hash'], row['target_before_hash']])
        supplements.append(row)
    sections = deepcopy(legacy['sections'])
    advanced_readback={}
    for row in legacy['questions']:
        qid=row['question_id']
        if not valid_advanced.get(qid):continue
        c=last_advanced[qid]
        identity=(c.get('decision_id') or qid,c.get('content_revision'),row['target_binding']['section'])
        entry=advanced_readback.setdefault(identity,dict(id=q.digest(identity),title=TOPICS.get('T'+row['template_id'][1:2],'补充做法'),
            text=c['adopted_text'] or ('本次未采用这项细则。理由：'+c['answer']['reason']+'；影响范围：'+c['answer']['impact']),scope=[]))
        labels=[i['label'] for i in row['binding_snapshot'] if i['id'] in row['bindings']]
        scope='／'.join(labels) or '整项任务'
        if scope not in entry['scope']:entry['scope'].append(scope)
    for key in ORDER:
        if adopted[key]:
            section = {'C1': 'purpose', 'C2': 'input', 'C3': 'basis', 'C10': 'output'}.get(key, 'checks')
            sections[section] = (sections[section] + '\n\n' if sections[section] else '') + TITLES[key] + '\n' + adopted[key]['adopted_text']
    for s in supplements:
        if s['confirmation']:
            sections['checks'] += '\n\n' + s['title'] + '\n' + s['confirmation']['adopted_text']
    sections['notes'] += ('\n\n' if sections['notes'] else '') + GENERAL_TEXT + '\n系统统一处理（无需填写）\n' + '\n'.join(t + '：' + text for t, text in PLATFORM)
    for r in legacy.get('resolution_map', []):
        tid = r['template_id']
        r.update(responsibility='P' if tid in PURE_PLATFORM else 'M' if tid in MIXED else 'B',
                 platform_policy_ref=POLICY_VERSION if tid in PURE_PLATFORM | MIXED else None,
                 core_refs=CORE_REFS.get(tid, []),
                 within_core_scope=all(i['id'] in {a['id'] for a in aspects(state)} for i in r['bindings'] if i['kind'] == 'aspect'),
                 effective_mode='platform' if tid in PURE_PLATFORM else ('not_applicable' if r['status']=='confirmed_not_applicable' else 'authored') if valid_advanced.get(r['question_id']) else 'general_policy',
                 fallback_reason=None if valid_advanced.get(r['question_id']) else 'previous_answer_stale' if r['status'] == 'stale' else 'candidate_only' if r['status'] in {'draft', 'pending'} else 'not_set')
    unresolved = [r['question_id'] for r in core if r['status'] not in q.RESOLVED]
    adopted_advanced = [(qid, c['confirmation_id']) for qid, c in last_advanced.items() if valid_advanced.get(qid)]
    effective = dict(core=[(k, adopted[k]['confirmation_id']) for k in ORDER if adopted[k]],
        advanced=sorted(adopted_advanced), supplements=[s['confirmation']['confirmation_id'] for s in supplements if s['confirmation']],
        general=dict(version=GENERAL_VERSION, notice=GENERAL_NOTICE, aspect_ids=[x['id'] for x in aspects(state)]), platform=POLICY_VERSION)
    legacy.update(authoring_profile=PROFILE, core_catalog_version=CATALOG, core_questions=core,
        advanced_readback=list(advanced_readback.values()),
        supplements=supplements, reference_options=[f for f in files.values() if f], light_material=state.get('light_material', ''),
        advanced_total=legacy['total'], advanced_unresolved_count=legacy['unresolved_count'],
        total=10, resolved_count=10-len(unresolved), unresolved_count=len(unresolved), unresolved_question_ids=unresolved,
        requirements_complete=not unresolved, core_complete=not unresolved, shape_valid=False,
        sections=sections, body_hash=q.digest(sections), effective_policy_hash=q.digest(effective),
        required_manifest_hash=q.digest([CATALOG, ORDER, sorted(PURE_PLATFORM), sorted(MIXED), CORE_REFS]),
        confirmation_hash=q.digest(effective), platform_policy_binding=dict(version=POLICY_VERSION, statements=PLATFORM),
        template_responsibilities={tid: 'P' if tid in PURE_PLATFORM else 'M' if tid in MIXED else 'B' for tid in q.TEMPLATES},
        general_policy_binding=general_policy_binding((x['id'] for x in aspects(state)),
            (s['topic'] for s in supplements if not s['confirmation'])),
        core_confirmation_count=len(state.get('core_confirmations', [])))
    legacy['readback_hash'] = q.digest([legacy['required_manifest_hash'], legacy['effective_policy_hash'], legacy['body_hash']])
    if defaults:
        legacy['record_core_defaults'] = True
    stale_receipts = {c['confirmation_id'] for qid, c in last_advanced.items() if not valid_advanced.get(qid)}
    upgrade_reasons = {i['reason'] for i in state['invalidations'] if i.get('confirmation_id') in stale_receipts}
    legacy['upgrade_notices'] = [message for reason, message in (
        ('light_profile_platform_readonly', '旧稿中的系统处理说明已改由系统统一处理；原回答和确认历史保留。'),
        ('light_profile_requires_business_readback', '旧稿中混合了系统处理要求的补充暂按通常的判断方法处理。原文保留在进阶中，请核对业务部分后再采用。'),
        ('light_profile_core_conflict', '旧稿中涉及检查范围或结果用词的补充需要回对应的主要问题重新确认；原回答和历史保留。'))
        if reason in upgrade_reasons]
    return legacy


def confirm(state, projected, qid, payload, *, user_id, now, revision):
    from app.services import authoring_questions as q
    row = next((r for r in projected['core_questions'] + projected['supplements'] if r['question_id'] == qid), None)
    if not row:
        return False
    for field in ('answer_hash', 'readback_hash', 'source_hash', 'target_before_hash'):
        if payload[field] != row[field]:
            raise q.QuestionError('questionnaire_readback_changed', 409, question_ids=[qid])
    if payload['disposition'] != row['answer']['requested_disposition']:
        raise q.QuestionError('questionnaire_disposition_changed', 409, question_ids=[qid])
    if row.get('key'):
        if row['errors']:
            raise q.QuestionError('questionnaire_light_answer_invalid', question_ids=[qid])
        record = dict(key=row['key'], core_answer=deepcopy(row['core_answer']), effective_answer=effective_answer(state,row['key']),
                      context_snapshot=deepcopy(row['context_snapshot']))
        target = state['core_confirmations']
    else:
        if not row['text'].strip() or not all(row['constraints'].values()):
            raise q.QuestionError('questionnaire_light_supplement_invalid', question_ids=[qid])
        record = dict(topic=row['topic'], constraints=row['constraints'])
        target = state['supplement_confirmations']
    record.update(confirmation_id=str(uuid4()), question_id=qid, confirmed_by=user_id, confirmed_at=now,
        source_revision=revision, adopted_text=row['readback'], payload_hash=q.digest(payload), request_id=payload['request_id'],
        **{k: row[k] for k in ('answer_hash', 'readback_hash', 'source_hash', 'target_before_hash', 'context_hash')})
    target.append(record)
    return True


def save_core(state, value):
    from app.services import authoring_questions as q, authoring_question_groups as groups
    key = value['key']
    state['core_answers'][key] = deepcopy(value)
    if key == 'C1':
        if state.get('record_core_defaults'):
            standard = answer(state, 'C3')
            if _suggest_standard_sources(value['aspects'], standard['standards'], state['original_requirement'], answer(state, 'C2')):
                state['core_answers']['C3'] = standard
        # Old registrations remain an audit ledger, including removed aspects. Only
        # the explicit core list defines the current task; no historical leaf is lost.
        ids = {x['id']: x for x in state['items']}
        for aspect in value['aspects']:
            if aspect['id'] in ids:
                if ids[aspect['id']]['kind'] != 'aspect':
                    raise q.QuestionError('questionnaire_duplicate_item')
                ids[aspect['id']]['label'] = aspect['label'] or '尚未填写'
                groups.set_scope(state, ids[aspect['id']], dict(state='selected', reason='', impact=''))
            else:
                item = RegisteredItem(id=aspect['id'], kind='aspect', label=aspect['label'] or '尚未填写').model_dump()
                state['items'].append(item)
                groups.set_scope(state, item, dict(state='selected', reason='', impact=''))
