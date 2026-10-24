"""The creation assistant: one whole-text look at the author's requirement, and a result-shape proposal.

Model output is advice only. The host keeps quotes verbatim, never asks about what the author already
wrote, maps each question to the form section it belongs to, matches named documents against the
reader's own library deterministically, and builds the shape the author then confirms.
"""
from __future__ import annotations

from copy import deepcopy
import logging
import re
import time
from uuid import uuid4

from pydantic import ValidationError

from app.llm.client import LLMClient
from app.schemas.author_shape import AuthorShape, RESERVED
from app.schemas.authoring_assist import GAPS, ISSUE_KINDS, OBJECTS, OutputDefinitionDraft, RequirementReviewOutput
from app.services import general_authoring_session_service as sessions
from app.services.authoring_form_assembler import assemble_body

logger = logging.getLogger(__name__)

# Which form section a missing item belongs to; "用这句" appends the suggestion there.
GAP_SECTION = {'判断标准': 'checks', '结论选项': 'output', '结果样子': 'output', '依据资料': 'basis',
               '需要的数据': 'input', '其他': 'notes'}
MAX_QUESTIONS = 5
# Step ③ lays these out and has the author confirm them; asking here too would also void that confirmation,
# since a taken suggestion is written into the output text the confirmation is bound to.
SHAPE_GAPS = ('结论选项', '结果样子')

CAPABILITY = '''平台现在能做的（运行一个技能时）：
- 读一次住院的病历：病历由用户上传 PDF 或从 HIS 导出后导入平台，按文书、医嘱、检验、护理记录等分好，可以按需读取。是导入时的快照，不会自动更新。
- 读用户上传的 Excel/CSV 表格，逐行或按同一编号合并成组逐个处理；一次最多 300 个对象。
- 读用户上传的一份材料（PDF、Word、文本），或资料库里绑定的文档逐段整理。
- 检索资料库：用户自己上传的指南、说明书、院内规定等，答案可以标出处。
- 查药品说明书库、药物相互作用库。
- 在沙箱里运行程序做计算（打分求和、查表、单位换算、统计）；用户上传的大表格（如几千行的结算明细）可以用程序整体统计汇总。
- 批量：对一批表格行或一批已导入的病历逐个运行，结果一行一个对象出一张表。
- 结果可以是：表格、分节文字、生成的文件（Word/Excel/图片），每条结论可附原文出处。
- 普通对话：可以问答，可按资料库作答，可调用已发布的技能。
- 定时任务：只能定时运行不需要病历或表格输入的技能（输入是固定文字）。

平台现在做不到的：
- 在 HIS 里开医嘱、出化验结果、入院时自动触发运行；在医生工作站弹窗、推送给医生或药师；把结果写回 HIS。
- 实时从 HIS/LIS/EMR 抓取最新数据（只能读导入时的快照）。
- 定时对新病历或在院病人自动运行。
- 读同一病人以前运行过的其他技能或上一次运行的结果（例如“读取入院评估存下的基线”“读取昨天的日志”）。
- 联网检索文献（PubMed 等）。
- 可逐层点开的看板、实时监测、语音输出。
- 线下动作：询问患者、清点药片、电话随访等。
- 读病历以外的系统数据：医师职称与处方权限、医保结算、销量与金额排名、采购库存等，除非用户把它们作为表格或资料上传。'''

REVIEW_INSTRUCTION = (
    '你是技能创建助手。作者写了一个需求，在把它做成技能之前，你要像一位认真、克制的同事那样把关：只指出确实会让结果出错或做不出来的事。'
    '宁可少提，不提没把握的；写得完整的需求通常不需要提问。依据 platform_capability 判断平台能做什么、不能做什么。'
    '按下面顺序做：'
    '1. job：每次运行处理什么对象，一句话说要做什么。'
    '2. split：需求里是几件在不同时间运行或给不同人用的事（如入院一次、每天一次、出院一次；或专业评估、床边速查、家属宣教几种模式），needed=true 并列出拆法；一件事分几步不算。'
    '3. written：先盘点作者已经写了什么，五样逐一标“写了/部分写了/没写”，并摘录原文。'
    '判断标准：每个检查方面有条件、阈值、判定表或明确规则就算写了；只列了“查哪些方面”而没写怎么判，算没写；有的方面写了、有的没写，算部分写了。'
    '结论选项：给了结论词或分级就算写了。结果样子：给了栏目、表头、模板或分节就算写了，不追究列写得细不细。'
    '依据资料：点名了具体指南、说明书或院内规定就算写了。需要的数据：运行要用的名单、参数（如本月要点评的药品名单）给出了，或根本不需要，都算写了。'
    '4. questions：只就 written 里“没写”或“部分写了”的那几样提问，“写了”的那一样不再提问。能合并的合并，最多 5 个，最重要的放前面；没有就留空。'
    'suggestion 写一句作者可以直接写进需求的话（作者口吻的规则句，如“剂量、疗程以药品说明书为准”）；拿不准就留空，不要替作者编临床口径。'
    '5. issues：只在作者原文里能找到依据时才提，quote 必须逐字摘录作者原文（不得改字）。'
    '前后矛盾：摘出两处互相冲突的原文（quote 和 quote2），两处要求不可能同时做到才算；只是写得不够细不算矛盾。'
    '复制残留：文字里的对象和内容对不上，像从别的技能复制没改干净。'
    '应由程序计算：打分求和、按表查结果、按公式算剂量或比值，应交给程序算，不让模型估。'
    '每次运行会变的内容：作者说明会定期更新的名单或参数写死在需求里，应改成每次运行时提供。'
    '平台做不到：只有作者原文明确要求了 platform_capability“做不到”里的某项（如弹窗、开医嘱时触发、实时抓取、每天自动运行、读取上一次或另一个智能体的结果、联网查文献、上报或写回）才提，并给出替代办法；不要猜作者可能需要什么。'
    '需要病历以外的数据：作者要求用到病历里没有的数据（如医保结算、医师职称）。引用了没给出的内容：提到某张表、某个输出格式、某个知识库，却没有给出。'
    '6. documents：作者点名要依据的资料名称（指南、说明书原文、院内规定等需要上传的文件），逐字摘录；平台自带的药品说明书库、药物相互作用库不算，不要列；没有就留空。'
    '不要替作者决定判断标准；可以给建议，但要写成“建议……，请确认”。平台能做的事不要说做不到。'
)

DEFINITION_INSTRUCTION = (
    '把作者写的能力说明里对“结果”的要求，整理成输出定义。结果由若干张表（tables）和若干节成文（sections）组成。'
    '表：title 用作者的叫法；row_unit 写一行是什么（如“一张处方”“一个病人”“一个条件”“一个风险条款”）；'
    'columns 是作者要的列，name 用作者原词，options 是作者给定的固定选项（逐字照抄，没给就留空），'
    'what 一句话写这一列写什么。成文的部分（摘要、理由、建议、通知、说明等）放 sections。'
    '每份材料只有一个值的内容（如结论、抽取的要素）：一次处理很多份（表格很多行、很多份病历）时作为主表的列，'
    '主表一行就是一个对象；只处理一份材料时，放进一张 row_unit 为“本份材料”的表做列。'
    '作者要求的每一项都要落到某张表的列或某一节；不增不减，不改作者的用词。'
    '“检查项/判断规则/处理步骤”里的检查步骤是做事的方法，不是列；只有作者要求在结果里写出来的才是列。'
    '以下由平台自动完成，不要做成列或节：每格的原文出处链接（作者明确要求写出“依据在哪”这类文字时可以保留为列）、'
    '批量跑完的汇总表和数量统计、导出 Word/Excel、截图和红框、患者或处方抬头。'
    '不要自己加“需人工”“待人工判断”选项，平台会统一加；作者自己写了就照抄。'
    '说明里对平台格式的写法（facts、issues、notes、JSON、宿主、台账字段、cells/basis 等）不是作者要的列，'
    '按作者真正要给读者看的内容整理。'
    'suggestions 只在以下情况写一句大白话提醒，否则必须留空：'
    '①看不出结果要什么；②要逐个处理一批对象（表格逐行逐张、很多份病历），却把每个对象的结果写成多段长报告，一行放不下；'
    '③同一个判断前后用了不同说法，或选项含糊，结果会不一致；④输出要求是用平台内部格式写的（facts/issues/notes/JSON 等），'
    '不是读者要看的内容。看不出结果要什么时，也按最可能的理解给出最简单的定义。'
    '整理时还要遵守：'
    '（1）有固定选项的结论（一份材料一个，如合理/不合理、通过/退回）必须做成列，不能写成节。'
    '（2）同一内容只出现一次：不要既做列又做节，不要两张表放同样的内容；输入表格里本来就有的列不用再做成列，平台会把原表的列一起显示。'
    '（3）每一行要写的理由、建议、依据、计算过程都是这张表的列，不要拆出去做节；节只放整段成文的内容。'
    '（4）作者列了固定的检查项或评分项、每项都要写结论和理由时，一项一行（列如：检查项、结论、理由）；'
    'row_unit 必须和列对得上，列名是一个个检查项时，一行就是一个对象（如“本份材料”“一张处方”），不能写成“一个检查项”。'
    '（5）作者对平台的要求（截图、导出、汇总数量、正常的只计数、引用原文）不是列也不是节。'
    '提醒②的例子：表格逐张点评，却要求每张输出包含摘要、分析、结论、建议的完整报告。'
    '提醒③的例子：同一种情况前面写“不符合”，后面又写“不满足”。'
)


class AssistError(ValueError):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code, self.status = code, status


def _norm(value) -> str:
    return ''.join(str(value or '').split())


def _call(conn, output_model, context, *, user_id, purpose, llm_client=None):
    """Two tries on the exact authoring route; the second sees the first one's format error."""
    resolved = sessions._assert_route_stable(conn, {})
    client = llm_client or LLMClient()
    source = dict(source_kind='sandbox', source_id=f'general_authoring:{purpose}_{uuid4().hex}', user_id=user_id)
    last = None
    for _ in range(2):
        try:
            output, _ = client.call_structured_exact(task_name=sessions.GENERAL_AUTHORING_TASK, resolved=resolved,
                output_model=output_model, context=deepcopy(context), source_context=source)
            return output, None
        except Exception as exc:  # the author's text stays as written; the caller shows "没检查成"
            last = exc
            logger.warning('%s_failed exception_type=%s', purpose, type(exc).__name__)
            context = dict(context, previous_format_error=str(exc)[:600], instruction=context['instruction'] +
                '上次提交的结果不符合格式要求（见 previous_format_error），请只按 response_json_schema 的字段重新提交完整结果，不要自创字段。')
    return None, last


def _filtered(out, text):
    """Keep only what is grounded in the author's words; never ask about what is already written."""
    body = _norm(text)
    out['job']['object'] = out['job']['object'] if out['job']['object'] in OBJECTS else '其他'
    for key, item in out['written'].items():
        item['verified'] = bool(_norm(item.get('quote'))) and _norm(item['quote']) in body
        if not item['verified']:
            item['quote'] = ''
    issues = []
    for n, issue in enumerate(out['issues']):
        q1, q2 = _norm(issue.get('quote')), _norm(issue.get('quote2'))
        if not q1 or q1 not in body or (issue['kind'] == '前后矛盾' and (not q2 or q2 not in body or q2 == q1)):
            continue
        issue['kind'] = issue['kind'] if issue['kind'] in ISSUE_KINDS else '其他'
        issues.append(dict(issue, id=f'issue_{n + 1}'))
    questions = []
    for n, question in enumerate(out['questions']):
        gap = question['gap'] if question['gap'] in GAPS else '其他'
        if gap in SHAPE_GAPS or (out['written'].get(gap) or {}).get('status') == '写了':
            continue
        questions.append(dict(question, gap=gap, id=f'question_{n + 1}', section=GAP_SECTION[gap]))
    out['issues'], out['questions'] = issues, questions[:MAX_QUESTIONS]
    return out


def _years(text):
    return re.findall(r'(?:19|20)\d{2}', text or '')


def _core(name):
    """The longest run of Chinese characters/letters/digits, used to narrow the library search."""
    runs = re.findall(r'[一-鿿A-Za-z0-9]{2,}', name or '')
    return max(runs, key=len) if runs else ''


# Data the platform ships with; naming them is not a document the author has to upload.
BUILT_IN_DATA = re.compile(r'说明书库|说明书数据|相互作用库|相互作用数据|药物相互作用$')


def match_documents(conn, names, *, user_id, is_admin, selected_file_ids=()):
    """Each named document against the reader's own bindable library files; only a unique,
    same-edition, searchable hit is offered as ready to use."""
    from app.services.library_file_service import list_library_files
    results = []
    for name in list(dict.fromkeys(n.strip('《》“”"\' ') for n in names if n and n.strip() and not BUILT_IN_DATA.search(n.strip())))[:10]:
        core = _core(name)
        files = list_library_files(conn, user_id=user_id, is_admin=is_admin, authoring_bindable_only=True,
                                   q=core, page_size=20)['items'] if core else []
        key, years = _norm(re.sub(r'[《》“”"\'()（）\[\]【】]', '', name)), _years(name)
        hits = []
        for f in files:
            plain = _norm(re.sub(r'[《》“”"\'()（）\[\]【】]', '', re.sub(r'\.[A-Za-z0-9]{1,5}$', '', f.get('original_name') or '')))
            if key and (key in plain or plain in key) and all(y in (f.get('original_name') or '') for y in years):
                hits.append(dict(file_id=f['file_id'], name=f.get('original_name'), searchable=bool(f.get('is_searchable')),
                                 selected=f['file_id'] in set(selected_file_ids)))
        if len(hits) == 1:
            status = 'matched' if hits[0]['searchable'] else 'not_ready'
        else:
            status = 'ambiguous' if hits else 'missing'
        results.append(dict(name=name, status=status, candidates=hits))
    return results


def review_requirement(conn, form, *, user_id, is_admin, llm_client=None) -> dict:
    """One whole-text review of the current form; a model failure returns status=failed, never blocks."""
    text = assemble_body(form)
    started = time.monotonic()
    context = dict(object_type='skill_requirement_review', author_text=text, platform_capability=CAPABILITY,
                   instruction=REVIEW_INSTRUCTION)
    out, error = _call(conn, RequirementReviewOutput, context, user_id=user_id, purpose='requirement_review',
                       llm_client=llm_client)
    elapsed = round(time.monotonic() - started, 1)
    if out is None:
        reason = 'output_invalid' if isinstance(error, ValidationError) else 'model_failed'
        return dict(status='failed', reason=reason, elapsed_s=elapsed)
    out = _filtered(out, text)
    out['documents'] = match_documents(conn, out.get('documents') or [], user_id=user_id, is_admin=is_admin,
                                       selected_file_ids=form.basis_file_ids)
    return dict(status='done', elapsed_s=elapsed, **out)


def _single(table) -> bool:
    # The proposal marks a one-object result as “本份材料”; “一份病历” as a row unit means one row per record.
    return any(w in (table.get('row_unit') or '') for w in ('本份', '整份', '本次'))


CONCLUSION_WORDS = re.compile(r'结论|是否|判定|评价|定性|等级|结果|合理')
CITED_WORDS = re.compile(r'问题|原因|理由|依据|分析|说明|事实')
PLATFORM_WORDS = ('截图', '红框', '导出', '汇总表', '仅计数', '只计数', '已核实原文事实', 'facts')


def _key(n, used):
    key = f'f{n}'
    while key in used:
        n += 1
        key = f'f{n}'
    used.add(key)
    return key


def definition_from_shape(shape: AuthorShape) -> dict:
    """The shape the author is looking at, in the proposal's own terms, so a one-sentence change starts from it."""
    columns = [dict(name=shape.conclusion.label, options=list(shape.conclusion.options), conclusion=True)] if shape.conclusion else []
    if shape.kind == 'row':
        columns += [dict(name=f.label, options=list(f.options), multi=f.multi) for f in shape.fields]
        return dict(tables=[dict(title='结果', row_unit='每个对象一行', columns=columns)], sections=[])
    return dict(tables=[dict(title='结论', row_unit='本份材料', columns=columns)] if columns else [],
                sections=[dict(title=s.title) for s in shape.sections])


def _keep_author_choices(shape: AuthorShape, base: AuthorShape) -> AuthorShape:
    """What the proposal format cannot carry stays as the author set it: text vs cited per item, and show."""
    types = {f.label: f.type for f in base.fields if f.type != 'choice'}
    cited = {s.title: s.cited for s in base.sections}
    fields = [f.model_copy(update=dict(type=types[f.label])) if f.type != 'choice' and f.label in types else f for f in shape.fields]
    sections = [s.model_copy(update=dict(cited=cited[s.title])) if s.title in cited else s for s in shape.sections]
    return AuthorShape.model_validate(dict(shape.model_dump(), fields=[f.model_dump() for f in fields],
                                           sections=[s.model_dump() for s in sections], show=base.show))


def shape_from_definition(definition: dict, *, marked: bool = False) -> tuple[AuthorShape, list[str]]:
    """The author shape a definition proposes, plus plain notes about what this batch cannot hold.

    marked: a change of an existing shape, where the conclusion is the column carrying the conclusion
    mark (renamed or not), and no other column becomes one by its wording.
    """
    notes, used = [], set()
    tables = [t for t in definition.get('tables') or [] if t.get('columns')]
    sections = [s for s in definition.get('sections') or [] if not any(w in s.get('title', '') for w in PLATFORM_WORDS)]
    if len(tables) > 1:
        notes.append('描述里有不止一张表，这里先按第一张表出结果；其余的表可以用一句话合并进来。')
    columns = [c for c in (tables[0]['columns'] if tables else []) if not any(w in c.get('name', '') for w in PLATFORM_WORDS)]

    def clean(options):
        return [o for o in dict.fromkeys(str(x).strip() for x in options or []) if o and o not in RESERVED and '人工' not in o][:30]

    conclusion = None
    for c in columns:
        if marked and not c.get('conclusion'):
            continue
        if clean(c.get('options')) and not c.get('multi') and (marked or CONCLUSION_WORDS.search(c.get('name', ''))):
            conclusion = dict(label=c['name'][:40], options=clean(c['options'])[:12])
            columns = [x for x in columns if x is not c]
            break
    fields = []
    for c in columns:
        options = clean(c.get('options'))
        kind = 'choice' if options else ('cited_text' if CITED_WORDS.search(c.get('name', '')) else 'text')
        fields.append(dict(key=_key(len(fields) + 1, used), label=c['name'][:40], type=kind, options=options if options else [],
                           multi=bool(c.get('multi')) and bool(options)))
    single = bool(tables) and _single(tables[0])
    if sections and (single or not tables):
        parts = [dict(key=_key(len(used) + 1, used), title=f['label'], cited=f['type'] != 'text') for f in fields]
        parts += [dict(key=_key(len(used) + 1, used), title=s['title'][:40], cited=True) for s in sections]
        shape = dict(kind='sections', conclusion=conclusion, sections=parts[:20])
    else:
        if sections:
            notes.append('一次处理很多份时结果是一行一份，描述里成段的内容已改成表格的列。')
        fields += [dict(key=_key(len(used) + 1, used), label=s['title'][:40], type='cited_text') for s in sections]
        shape = dict(kind='row', conclusion=conclusion, fields=fields[:20])
    try:
        return AuthorShape.model_validate(shape), notes
    except ValidationError as exc:
        raise AssistError('shape_proposal_invalid', 422) from exc


def propose_shape(conn, form, *, user_id, change_request=None, base=None, llm_client=None) -> dict:
    """Draft the result shape from the author's description, or change the shape the author is looking at
    (base) by one sentence."""
    context = dict(object_type='output_definition', author_text=assemble_body(form), instruction=DEFINITION_INSTRUCTION)
    if change_request:
        context.update(previous_definition=definition_from_shape(base) if base else {}, author_change_request=change_request,
                       instruction=DEFINITION_INSTRUCTION + '作者看了 previous_definition 后提出 author_change_request。'
                       '只按这句话修改，其余表、列、节保持不变，返回完整定义；suggestions 留空。'
                       'previous_definition 里 conclusion=true 的列是结论：改名、改选项时保持 true；作者没要求就不要把别的列标成结论，也不要去掉这个标记。')
    started = time.monotonic()
    out, error = _call(conn, OutputDefinitionDraft, context, user_id=user_id, purpose='output_definition',
                       llm_client=llm_client)
    if out is None or not (out.get('tables') or out.get('sections')):
        return dict(status='failed', reason='model_failed' if out is None else 'empty_definition',
                    elapsed_s=round(time.monotonic() - started, 1))
    shape, notes = shape_from_definition(out, marked=bool(change_request and base))
    if change_request and base:
        shape = _keep_author_choices(shape, base)
    return dict(status='done', elapsed_s=round(time.monotonic() - started, 1), shape=shape.model_dump(),
                suggestions=list(out.get('suggestions') or [])[:3], notes=notes)


def _current_form(conn, *, form_draft_id, expected_revision, user_id):
    from app.schemas.authoring_form import AuthoringFormInput, parse_form
    from app.services import authoring_form_service as forms
    current = forms._owned(conn, form_draft_id, user_id)
    if current['revision'] != expected_revision:
        raise forms.AuthoringFormError('form_revision_conflict', 409)
    form = parse_form(current['form_json'])
    if not isinstance(form, AuthoringFormInput):
        raise forms.AuthoringFormError('form_assist_ability_only', 409)
    return form


def review_form(conn, *, form_draft_id, expected_revision, user_id, is_admin=False, llm_client=None):
    form = _current_form(conn, form_draft_id=form_draft_id, expected_revision=expected_revision, user_id=user_id)
    return dict(review_requirement(conn, form, user_id=user_id, is_admin=is_admin, llm_client=llm_client),
                revision=expected_revision)


def propose_form_shape(conn, *, form_draft_id, expected_revision, user_id, change_request=None, shape=None,
                       is_admin=False, llm_client=None):
    """shape is what the author is editing now; without it a change starts from the saved shape."""
    form = _current_form(conn, form_draft_id=form_draft_id, expected_revision=expected_revision, user_id=user_id)
    try:
        base = AuthorShape.model_validate(shape) if shape is not None else form.author_shape
    except ValidationError as exc:
        raise AssistError('author_shape_invalid', 422) from exc
    return dict(propose_shape(conn, form, user_id=user_id, change_request=change_request, base=base,
                              llm_client=llm_client), revision=expected_revision)


def confirm_form_shape(conn, *, form_draft_id, expected_revision, shape, user_id, is_admin=False):
    """Save the shape the author confirmed, bound to the current output text; a new revision."""
    from app.schemas.author_shape import ShapeConfirmation, output_hash, shape_hash
    from app.services import authoring_form_service as forms
    form = _current_form(conn, form_draft_id=form_draft_id, expected_revision=expected_revision, user_id=user_id)
    shape = AuthorShape.model_validate(shape)
    confirmed = form.model_copy(update=dict(author_shape=shape, author_shape_confirmation=ShapeConfirmation(
        shape_hash=shape_hash(shape), output_hash=output_hash(form.output))))
    return forms.update_form(conn, form_draft_id=form_draft_id, expected_revision=expected_revision, form=confirmed,
                             user_id=user_id, is_admin=is_admin)
