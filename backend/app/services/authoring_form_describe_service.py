"""Form "describe first": split the author's plain words into the seven sections.

Suggestion only: it writes neither the form nor any authoring draft (the page
saves through the normal PUT); the platform's model-call audit record
(force_audit) is still kept. The model copies spans and suggests
processing/name; the host locates every span, joins each section with line
breaks and puts all uncovered text into notes. Promise: no non-whitespace
character of the original is lost, and the platform adds no non-whitespace
character the original does not have. Whitespace is not preserved exactly
(spans are joined with line breaks; whitespace between spans may be dropped).
"""
from __future__ import annotations

from copy import deepcopy
import logging
import re
import unicodedata
from uuid import uuid4

from pydantic import ValidationError

from app.llm.client import LLMClient
from app.schemas.authoring_form import FormDescribeOutput, WorkspaceDescribeOutput
from app.services import general_authoring_session_service as sessions
from app.services.authoring_form_service import AuthoringFormError

logger = logging.getLogger(__name__)

SECTION_KEYS = ('purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes')
# Same magnitude as one saved section / one bundle text file.
DESCRIBE_TEXT_MAX_BYTES = 262144
NAME_MAX_CHARS = 20

# Section guide mirrors the form page's titles and hints; processing mirrors its type cards.
_SECTION_GUIDE = [
    dict(key='purpose', title='用途 · 什么时候用', hint='要帮谁完成什么工作，以及什么时候使用。'),
    dict(key='input', title='输入说明', hint='用户提供的文件、要上传什么、从哪里取信息；同一条记录怎么认。'),
    dict(key='checks', title='检查项和判断规则', hint='要查什么、凭什么判断；不知道时怎么办。'),
    dict(key='steps', title='处理步骤', hint='按顺序的工作过程，数量或抽样范围。'),
    dict(key='output', title='输出要求', hint='结果给谁看、需要哪些栏目、要交付或导出什么文件。'),
    dict(key='basis', title='依据资料说明', hint='判断应依照什么资料。'),
    dict(key='notes', title='注意事项和举例', hint='容易误解的情况、例外，以及交给人工处理的情况。'),
]
_PROCESSING_OPTIONS = [
    dict(key='material', title='一份材料', hint='读一份 PDF、Word 或文本文件，或一段文字，按要求整理结果；不能读 Excel/CSV 表格。'),
    dict(key='document', title='按文档逐段整理', hint='整理依据资料中绑定的文档，自动切段、逐段整理，再按输出栏目汇总导出。'),
    dict(key='table', title='表格逐行或分组', hint='上传 Excel/CSV 表格，逐行检查，或把同一编号等多行合在一起检查，再汇总。'),
    dict(key='encounter', title='一次住院病历', hint='围绕一次住院的病历，按作者要求检查或组织成文。'),
]
_INSTRUCTION = (
    '把用户用大白话写的工作描述分到表单七栏：sections 只做原文分配，不改写、不补写、不总结；writing_sections 单独提供待确认建议。'
    '另外识别批量流程：用户要求对一批病历每份、表格每行或每组按一个已有或待创建的技能处理，再汇总时，'
    '必须填写 batch_plan：object_kind=table或encounter，grouping=row（每行）、group（同号多行）或unspecified，'
    'child_query=用户指定的单份技能名或单份工作的原话，summary_requirement=汇总要求原话。没有说具体汇总要求可写“汇总每份结论、问题和出处，需人工和没查成单列，提供Word和Excel”。'
    '此类流程multi_step=true。多技能串联、发消息、写回、跨对象关联、复杂分支不在本次范围，unsupported_reason用普通话写具体原因，绝不能删掉该要求后继续。非批量流程batch_plan=null。'
    'sections 每栏是一个片段列表，每个片段都从 user_text 逐字复制：必须是原文中能唯一定位的连续一段，'
    '不改动任何字、标点和空白；片段之间不能重叠，同一段不能放进两栏。一句话里含几栏的内容时，可以按逗号、分号拆成几个片段分别放。'
    '按 section_guide 的说明对号入座：要查什么、怎么判断放检查项，结果给谁看、要哪些栏目放输出要求，用途只放做什么工作、什么时候用。'
    '文件按流向分栏，不按文件格式分栏：用户提供的文件属于输入，要交付或导出的文件属于输出。'
    '例如“读取用户提供的CSV表格”放输入，“将筛选结果交付为CSV文件”放输出；同是CSV也要分别放入输入和输出，不能放在用途里。'
    '放不进任何栏的内容可以不放，平台会把它放进注意事项。'
    'processing 按要处理的对象从 processing_options 选一个。'
    '按文档逐段整理再汇总选择 document，这个固定过程的 multi_step 填 false。'
    '一次住院中的逐台手术或逐次给药属于同一材料内的检查方面；只有作者明确说处理多份独立病历或逐行处理表格并汇总才建议批量。单份结果的筛选与排序放在输出要求。'
    'multi_step：只有描述明显要由几个不同的能力先后完成时填 true；对一份材料逐项检查填false；表格每行或同组多行、病历每份用技能检查再汇总，按batch_plan规则处理。'
    'name：用用户原话里的说法起一个不超过20字的名称，不加原文没有的内容。'
    '检查类默认只详列问题、需人工和没查成，正常项只计数；这是平台规矩，不要求用户补写。'
    '用户说列出所有项或包括正常的仍只分到输出栏，不设置展示勾选；表单会另行提示用户。'
    '同时填写task_intent：kind=checking（逐项检查、核对并给问题或结论）、writing（按要求组织连贯正文、章节或摘要）或clarify（任务或来源不清、矛盾、当前单份任务不能覆盖）。'
    'processing只表示处理什么材料，不能用病历输入推断任务一定是检查。task_intent.source_quotes必须逐字复制证明真实任务的完整原话；不能拿被否定的任务名、示例名称或引用标题当作者任务。'
    '检查结果报告不等于写文章；“不要写药历，只检查问题”是checking；正文中分析问题或给建议仍可以是writing。不要按药历等关键词判定。'
    '单独判断处理对象、任务和交付方式。跨对象关联、先检查再另写一篇等复合需求填clarify，保留完整原话。'
    '有单份主输入的明确原话时，在material_input中分别建议source（selected已选、per_run每次提供、undecided未定）'
    '与granularity（parts_then_merge逐部分处理后汇总、whole整份处理、undecided未定）。'
    'source_quote和granularity_quote逐字复制各自证据；没有证据对应字段留空。参考资料、样例和补充文件不能推断为主输入。'
    'writing_sections给待作者采用的章节候选，每项必须有非空title、非空requirement及source_quotes，不能省略标题或把几节要求合成无标题的一项；作者明确章名和逐节要求时严格逐字保留，不擅自增加章节或业务规则。'
    '作者未明确章节时，根据其原话表达的任务，在同一次回答中提出合适的章表和逐节内容要求，供作者核对修改；建议章名不必出现在原话中。'
    '建议只组织作者要完成的内容，不添加未要求的临床判断、结论、治疗建议或业务标准，不套用固定章表。'
    '每项source_quotes从原文逐字复制能说明这项建议依据的任务要求，不伪称建议标题和要求是原话摘录；不要把建议写入sections。'
    '每节可选填priority_sources，只能用下列可读材料的ID，按该节原话依据的内容确定先读什么。作者明确材料或顺序时照其要求；'
    '可根据该节明确的内容建议相关材料，拿不准则留空。不要套用全局顺序，也不要推定任何具体来源一定存在。'
    '章名与要求都只是助手建议，待作者确认，绝不代表作者已确认；不是writing时writing_sections为空。'
    '需要澄清时clarification_question只问一条关于想写的内容、材料或结果样子的普通话问题，不要求作者选择技术路径。'
)


def _occurrences(raw: str, quote: str) -> list:
    """Every span of one quote; tolerant of width/typography/whitespace like checklist quotes."""
    found, start = [], raw.find(quote)
    while start >= 0:
        found.append((start, start + len(quote)))
        start = raw.find(quote, start + 1)
    if found:
        return found
    normalized, offsets = sessions._quote_text_with_offsets(raw)
    needle, _ = sessions._quote_text_with_offsets(quote)
    start = normalized.find(needle) if needle else -1
    while start >= 0:
        found.append((offsets[start], offsets[start + len(needle) - 1] + 1))
        start = normalized.find(needle, start + 1)
    return found


# Sentence ends and separators (full and half width); quotes/brackets are decided by direction.
_ENDING = set('。，、；：！？….,;:!?')
_ASCII_QUOTES = set('"\'')


def _closes(char: str, span_text: str) -> bool:
    """Whether char ends the span before it: an ending mark, a right bracket or a closing quote."""
    if char in _ASCII_QUOTES:
        # Direction-less quote: it closes only a quote left open inside the span.
        return span_text.count(char) % 2 == 1
    return char in _ENDING or unicodedata.category(char) in ('Pe', 'Pf')


def _opens(char: str) -> bool:
    """Left brackets, opening quotes, and a direction-less quote not taken as a closer."""
    return char in _ASCII_QUOTES or unicodedata.category(char) in ('Ps', 'Pi')


# A line that only labels what follows: a markdown heading, a list marker, a bold caption.
_STRUCTURE_LINE = re.compile(r'\s*(#{1,6}\s*\S[^\n]{0,40}|[-*•·]|\d{1,2}[.、)）]|\*\*[^*\n]{1,40}\*\*[:：]?)\s*')


def _structure_tail(text: str) -> int:
    """Where the trailing run of labelling lines (and blank lines) of text starts."""
    lines = text.split('\n')
    keep = len(lines)
    while keep and (not lines[keep - 1].strip() or _STRUCTURE_LINE.fullmatch(lines[keep - 1])):
        keep -= 1
    if keep == len(lines):
        return len(text)
    # A list marker on the span's own line ("- " then the quote) belongs to it as well.
    return len('\n'.join(lines[:keep])) + (1 if keep else 0)


def place_sections(raw: str, quoted: dict) -> tuple[dict, list]:
    """Host-side placement: locate spans, skip the ones that cannot be placed, keep every
    uncovered character in notes. Errors list the skipped quotes; the rest are still placed."""
    found, errors = [], []
    for key in SECTION_KEYS:
        for number, quote in enumerate(quoted.get(key) or [], 1):
            if not quote.strip():
                continue
            spans = _occurrences(raw, quote)
            if spans:
                found.append((key, number, spans))
            else:
                errors.append(dict(section=key, item=number, reason_code='source_quote_not_found'))
    taken = []

    def free(span):
        return all(span[1] <= other[0] or other[1] <= span[0] for other in taken)

    # Unique quotes first, in source order; the later of two overlapping spans is skipped.
    for key, number, spans in sorted((f for f in found if len(f[2]) == 1), key=lambda f: f[2][0]):
        if free(spans[0]):
            taken.append([spans[0][0], spans[0][1], key, number])
        else:
            errors.append(dict(section=key, item=number, reason_code='source_quote_overlap'))
    # A repeated quote takes the first free occurrence after the section's previous quote
    # (sections list quotes in reading order), else the first free one anywhere.
    for key, number, spans in (f for f in found if len(f[2]) > 1):
        after = max((s[1] for s in taken if s[2] == key and s[3] < number), default=0)
        choice = next((s for s in spans if s[0] >= after and free(s)), None) or next(filter(free, spans), None)
        if choice:
            taken.append([choice[0], choice[1], key, number])
        else:
            errors.append(dict(section=key, item=number, reason_code='source_quote_ambiguous'))
    spans = sorted(taken)
    # Closing punctuation right after a span (a sentence's final "。", a closing quote) stays
    # with it, and an opening quote/bracket right before a span stays with that span, rather
    # than becoming notes lines; any other uncovered text goes to notes, in source order.
    bounds = [0] + [edge for s in spans for edge in (s[0], s[1])] + [len(raw)]
    extra = []
    for gap in range(len(spans) + 1):
        start, end = bounds[2 * gap], bounds[2 * gap + 1]
        if gap:
            previous = spans[gap - 1]
            while start < end and _closes(raw[start], raw[previous[0]:start]):
                start += 1
            previous[1] = start
        if gap < len(spans):
            while end > start and _opens(raw[end - 1]):
                end -= 1
            # Headings, list markers and bold captions right before a span head that span,
            # instead of becoming bare heading lines in notes.
            label = start + _structure_tail(raw[start:end])
            if raw[label:end].strip():
                while raw[label].isspace():
                    label += 1
                end = label
            spans[gap][0] = end
        rest = raw[start:end]
        if not rest.strip():
            continue
        lead = len(rest) - len(rest.lstrip())
        extra.append([start + lead, start + lead + len(rest.strip()), 'notes', 0])
    parts = {key: [] for key in SECTION_KEYS}
    for start, end, key, _ in sorted(spans + extra):
        parts[key].append(raw[start:end])
    return {key: '\n'.join(parts[key]) for key in SECTION_KEYS}, errors


def _result(output: dict | None, sections: dict, *, fallback_reason: str | None = None,
            original_text: str = '', workspace=False) -> dict:
    output = output or dict(processing='material')
    name = ' '.join((output.get('name') or '').split())[:NAME_MAX_CHARS]
    plan = deepcopy(output.get('batch_plan'))
    if plan and not plan.get('unsupported_reason'):
        # Preserving raw words in the form is insufficient: the fixed graph
        # consumes only X and Y. Do not silently discard a further requested
        # action after those exact source spans, even if the model calls it safe.
        child = _occurrences(original_text, plan.get('child_query') or '') if plan.get('child_query') else []
        summary = _occurrences(original_text, plan.get('summary_requirement') or '') if plan.get('summary_requirement') else []
        if len(child) == len(summary) == 1:
            tail = original_text[max(child[0][1], summary[0][1]):].strip(' \t\r\n，,。.;；！!？?')
            if tail:
                plan['unsupported_reason'] = f'还有要求未安排进这三步：“{tail}”。当前流程只能逐项检查再汇总，不能直接按这份需求生成'
    intent, writing_sections = _intent_suggestion(output, original_text, failed=fallback_reason is not None,
                                                   workspace=workspace)
    material_input = {}
    if fallback_reason is None and not (output.get('multi_step') or output.get('batch_plan')):
        suggested = output.get('material_input') or {}
        for axis in ('source', 'granularity'):
            quote = suggested.get(axis + '_quote')
            if suggested.get(axis) and quote and len(_occurrences(original_text, quote)) == 1 and quote in original_text:
                material_input.update({axis: suggested[axis], axis + '_quote': quote})
    organization = output.get('material_organization') if workspace and fallback_reason is None else None
    if organization and original_text.count(organization['quote']) != 1:
        organization = None
    chain = output.get('step_chain') if workspace and fallback_reason is None else None
    # Located against the text by the adapter that may turn them into run-time questions.
    run_questions = output.get('run_questions') if workspace and fallback_reason is None else None
    return dict(processing=output['processing'], multi_step=bool(output.get('multi_step')), name=name,
                sections=sections, empty_sections=[k for k in SECTION_KEYS if not sections[k].strip()],
                fallback=fallback_reason is not None, fallback_reason=fallback_reason, task_intent=intent,
                writing_sections=writing_sections, **({'batch_plan': plan} if plan else {}),
                **({'material_input': material_input} if material_input else {}),
                **({'material_organization': organization} if organization else {}),
                **({'step_chain': deepcopy(chain)} if chain else {}),
                **({'run_questions': deepcopy(run_questions)} if run_questions else {}))


def _intent_suggestion(output: dict, raw: str, *, failed: bool, workspace=False) -> tuple[dict, list]:
    """Require source evidence without guessing task semantics from a word list."""
    intent = deepcopy(output.get('task_intent') or {})
    quotes = intent.get('source_quotes') or []
    grounded = bool(quotes) and all(_occurrences(raw, quote) for quote in quotes)
    supported_writing = ((workspace or output.get('processing') == 'encounter')
                         and not (output.get('multi_step') or output.get('batch_plan')))
    if failed or not grounded or intent.get('kind') not in ('checking', 'writing', 'clarify') or (intent.get('kind') == 'writing' and not supported_writing):
        return dict(kind='clarify', source_quotes=[],
            clarification_question=('要处理哪份材料，希望得到什么结果？' if workspace else
                '请说说这份结果要写哪些内容，或给一小段你想要的样子。')), []
    if intent['kind'] == 'clarify':
        # One host-owned content question avoids returning a multi-question questionnaire.
        question = (intent.get('clarification_question') or '').strip()
        intent['clarification_question'] = (question if workspace and 3 < len(question) <= 180
            and '\n' not in question and question.endswith(('？', '?'))
            and question.count('？') + question.count('?') == 1
            else '要处理哪份材料，希望得到什么结果？' if workspace
            else '请说说这份结果要写哪些内容，或给一小段你想要的样子。')
        return intent, []
    intent['clarification_question'] = ''
    if intent['kind'] != 'writing':
        return intent, []
    candidates = [deepcopy(section) for section in output.get('writing_sections') or []
        if section.get('source_quotes') and all(_occurrences(raw, quote) for quote in section['source_quotes'])]
    # A section proposal has no stable key until the author adopts it.
    return intent, candidates


def _fallback(text: str, output: dict | None, reason: str) -> dict:
    # Whole text in purpose: the author keeps every word and splits it by hand.
    return _result(output, {key: text if key == 'purpose' else '' for key in SECTION_KEYS}, fallback_reason=reason, original_text=text)


def draft_form_from_text(conn, *, text: str, user_id: str, llm_client=None, workspace=False,
                         clarification_answers=()) -> dict:
    if '\x00' in text:
        raise AuthoringFormError('form_text_invalid_character')
    if not text.strip():
        raise AuthoringFormError('form_describe_text_empty')
    try:
        size = len(text.encode('utf-8'))
    except UnicodeEncodeError as exc:
        raise AuthoringFormError('form_text_invalid_utf8') from exc
    if size > DESCRIBE_TEXT_MAX_BYTES:
        raise AuthoringFormError('form_describe_text_too_large')
    # Same exact route and availability check as checklist organizing; route errors map to 409.
    resolved = sessions._assert_route_stable(conn, {})
    client = llm_client or LLMClient()
    from app.services.patient_record_snapshots import writing_source_options
    catalogue = '、'.join(f"{option['id']}（{option['label']}）" for option in writing_source_options())
    context = dict(object_type='form_sections', user_text=text, section_guide=_SECTION_GUIDE,
                   processing_options=_PROCESSING_OPTIONS, instruction=f'{_INSTRUCTION}可读材料：{catalogue}。')
    source = dict(source_kind='sandbox', source_id=f'general_authoring:form_describe_{uuid4().hex}', user_id=user_id)
    if workspace:
        from app.services.authoring_light import _DRAFT_INSTRUCTION, project_draft
        if clarification_answers:
            context['clarification_answers'] = [
                dict(question=entry['question'], answer=entry['answer']) for entry in clarification_answers]
        context['instruction'] += (
            '作者明确每次提供一份材料并阅读整份，再按项目整理或列表交付时，'
            'processing=material、multi_step=false，material_input 分别填写每次提供和整份处理的逐字原话。'
            '无需再问材料和交付方式，结果栏目及所需内容分到 output。'
            '在新创建助手里，作者已经说明表内检查规则、按每行或同号多行检查，整表只汇总同一套结论时，'
            'processing=table、multi_step=false、batch_plan=null、task_intent=checking。'
            '只有每行需要选用或另建一项独立技能再汇总时，才填 batch_plan。'
            '涉及主文件时单独判断material_organization：one_file整篇处理一份，document_parts处理同一份的各段再合并，'
            'files_separate每份独立处理再汇总，files_together多份文件共同写一份，ambiguous确实无法确定。'
            'quote逐字复制原话中证明这种组织方式的唯一连续片段，无法定位就留空。'
            '先后描述文章的内部顺序、明确说无需汇总或附了参考文件，不据此判断需要独立执行步骤、逐份或逐段处理。'
            '作者明确要求先完成一步并交出中间结果、下一步再拿这份结果去做另一件事时，这是先后串联：'
            '设multi_step=true，结合user_text与全部clarification_answers起草2至4步。'
            'step_chain.steps按执行顺序填写，每步用text写清输入、动作和交付，可以改写原话。'
            '每步source为private；第一步input为main_file且只读一份主资料，后续input为previous_result且只接上一步的结果。'
            '作者指定后一步只用上一步结果的一部分时，把这个限制写在后一步的text里。'
            '原话或回答中每个明确交付和动作都要安排到某步，无法安排的原句逐字放到step_chain.unassigned_quotes供作者确认。'
            '有可确认的步骤时，直接给出草案和未安排的原句，无需追问归属。'
            '仅在缺少信息无法起草时，将步骤留空，在step_chain.clarification_question问一个具体问题。'
            'task_intent按最终交付填写。前面“先检查再另写一篇填clarify”的规则在新创建助手里由step_chain承接，不再改填clarify。'
            '同一篇文章的段落顺序、一句话里的几个动作、只是“先看再写”的写作过程都不是串联，step_chain留空。'
            '作者要求把已发布技能作为串联的一步时，设multi_step=true，填写step_chain.unsupported_reason：'
            '目前串联只支持在这里新写的步骤。已发布技能可在表格批量或病历批量里逐份调用。'
            '只有作者要求实际执行超出能力范围的动作时才给提示。起草可执行的步骤，'
            '在step_chain.unsupported_reason用普通话说明不能实际完成的那一项。'
            '串联只读一份主资料并按固定顺序产出文字，不能对外发送、写回、调用别的流程或走条件分支。'
            '摘录或撰写提到这些动作的文字属于正常要求。'
            '一次住院逐项检查时，在 check_suggestions 附同次理解的候选，按下面的整理要求。'
            '先计算并合成分段时，只在 preparations 摘出逐字原话，按范围 scope、时间 time、'
            '合段 group、剂量 dose、对照 comparison、缺信息 missing 分别摘录。不要编写运算或选择字段。'
            '把同一病历的其他记录用作参考、读取已存在的日期，都仍可逐条检查。'
            '如果无法区分作者是要先计算、合并记录，还是要把相关记录作为参考，'
            '用 task_intent 的 clarify 提出一个具体的澄清问题。'
            '原话明确写了某项信息由使用者每次运行或使用时填写、贴入或选择的，才列入 run_questions：'
            'label 用不超过30字写要问使用者什么，source_quote 逐字复制写明这点的一段原话；'
            '这项是一行一项的名单时 name_list=true，list_section 填逐项评价名单内各项的那个 writing_sections 标题。'
            '同一项信息只列一次。原话没有写明就留空，不要臆造。'
            + _DRAFT_INSTRUCTION)
        output = None
        # Transport retries do not cover tool arguments decoding or schema validation.
        for _ in range(2):
            try:
                output, _ = client.call_structured_exact(task_name=sessions.GENERAL_AUTHORING_TASK, resolved=resolved,
                    output_model=WorkspaceDescribeOutput, source_context=source, context=context, max_attempts=1)
            except Exception as exc:
                logger.warning('workspace_describe_failed exception_type=%s', type(exc).__name__)
            if output is not None:
                break
        if output is None:
            result = _result(None, {key: text if key == 'purpose' else '' for key in SECTION_KEYS},
                             fallback_reason='model_failed', original_text=text, workspace=True)
        else:
            sections, _ = place_sections(text, output['sections'])
            result = _result(output, sections, original_text=text, workspace=True)
            preparations = [item for item in output.get('preparations') or []
                            if item.get('quote') and item['quote'] in text
                            and item.get('kind') in ('scope', 'time', 'group', 'dose', 'comparison', 'missing')]
            if preparations:
                result['preparations'] = preparations
            result['check_draft'] = project_draft(text, dict(name=output['name'],
                suggestions=output.get('check_suggestions') or []))
        return result
    output = None
    for attempt in range(2):
        try:
            output, _ = client.call_structured_exact(task_name=sessions.GENERAL_AUTHORING_TASK, resolved=resolved,
                output_model=FormDescribeOutput, source_context=source, context=deepcopy(context))
        except Exception as exc:
            if attempt and output is not None:
                # Correction is optional: the first schema-valid suggestion and
                # its host-placed spans still stand, including uncovered notes.
                logger.warning('form_describe_correction_not_applied source_id=%s exception_type=%s reason_code=correction_not_applied',
                    source['source_id'], type(exc).__name__)
                return _result(output, sections, original_text=text)
            reason = 'form_describe_output_invalid' if isinstance(exc, ValidationError) else 'form_describe_failed'
            # Exception text and tracebacks may contain model output or the author's text.
            logger.warning('form_describe_failed exception_type=%s cause_type=%s reason_code=%s',
                type(exc).__name__, type(exc.__cause__).__name__ if exc.__cause__ else 'none', reason)
            # A model failure is not the author's fault: keep their text and let them split it by hand.
            # Route/availability failures were raised above and still fail closed.
            return _fallback(text, output, 'model_failed')
        sections, errors = place_sections(text, output['sections'])
        # Valid quotes can still be assigned to the wrong column. Repair an
        # explicitly stated input/output before asking the author to repeat it.
        direction_markers = {
            'input': r'输入|上传|提供的[^，。；\n]{0,40}(?:文件|表格|材料)|提供.{0,12}材料',
            'output': r'输出|交付|导出|结果给|回答|列出|原文.{0,8}页码',
        }
        # Include the opposite I/O column: a deliverable can be misplaced in
        # input. Supply both directions to the same correction, so repairing
        # output also moves a provided file out of purpose when needed.
        direction_quotes = {key: [quote for other in SECTION_KEYS if other != key
            for quote in sections[other].splitlines() if re.search(marker, quote)]
            for key, marker in direction_markers.items()}
        misplaced = [key for key in direction_markers if not sections[key].strip() and direction_quotes[key]]
        if not errors and (not misplaced or attempt):
            return _result(output, sections, original_text=text)
        if attempt == 0 and misplaced:
            context.update(misplaced_sections=misplaced, misplaced_source_quotes=direction_quotes,
                previous_sections=output['sections'],
                instruction=_INSTRUCTION + '上次输入输出分栏不准确：misplaced_sections 指出空栏，'
                'misplaced_source_quotes 按目标栏列出可能放错的原文片段。请同时核对输入和输出，'
                '把用户提供的文件放输入、要交付或导出的文件放输出；从原文拆出对应片段移栏，'
                '其他无关片段保留，不重复、不补造；原文确实没有时才留空。')
            continue
        if attempt == 0:
            context.update(quote_errors=errors, previous_sections=output['sections'], instruction=_INSTRUCTION +
                '上次结果中 quote_errors 所列片段未通过定位（找不到、多处匹配或与其他片段重叠）。'
                '请重新返回完整结果，这些片段改为逐字复制原文中可唯一定位、互不重叠的完整一段，不改写标点或空白。')
    logger.info('form_describe_partial reason_codes=%s', ','.join(sorted({e['reason_code'] for e in errors})))
    # Quotes that still cannot be placed leave their text in notes; the placed ones stand.
    # Only when nothing at all was placed does the whole text go back to purpose.
    if any(sections[key].strip() for key in SECTION_KEYS if key != 'notes'):
        return _result(output, sections, original_text=text)
    return _fallback(text, output, 'quote_unlocated')
