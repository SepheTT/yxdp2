"""The creation assistant: one whole-text look at the author's requirement, and a result-shape proposal.

Model output is advice only. The host keeps quotes verbatim, never asks about what the author already
wrote, maps each question to the form section it belongs to, matches named documents against the
reader's own library deterministically, and builds the shape the author then confirms.
"""
from __future__ import annotations

from copy import deepcopy
import json
import logging
import re
import time
from uuid import uuid4

from pydantic import ValidationError

from app.llm.client import LLMClient
from app.schemas.author_shape import AuthorShape, RESERVED
from app.schemas.authoring_assist import GAPS, ISSUE_KINDS, OBJECTS, OutputDefinitionDraft, RequirementReviewOutput
from app.services import general_authoring_session_service as sessions
from app.services.authoring_form_assembler import SECTIONS, assemble_body
from app.services.authoring_assist_store import item_key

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
- 批量：对一批表格行或一批已导入的病历逐个运行，结果一行一个对象出一张明细 Excel；跑完自动生成汇总 Word，作者可写报告要求，不填用默认汇总。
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
    '如果有 rule_package_summary，它是当前草稿已上传的 decision/v1 规则包摘要，与 author_text 一起审阅。'
    '其中的结论选项、章节与条目、使用者填写项及资料来源已由规则包定义，不要再询问推荐建议如何分级、按哪些维度评分、这些已定义的评价信息从哪来。'
    'source=user_field 的项由使用者运行时填写，source=material 的项从本次材料中核对；不能把使用者已填写的费用等信息改成只从指南检索。'
    '规则包随技能版本保存，计算、阈值及结论匹配由程序执行；不要建议作者每次上传规则包，也不要把已定义的计算再建议交给模型或沙箱。'
    '只问摘要与原文都未覆盖、且确实阻断任务的缺口；原文与规则包存在真实冲突时明确指出。没有摘要时照常审阅原文。'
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
    '涉及计算时，只问作者能明确填写的输入字段、计算条件或判断标准。已有规则包定义的计算无需重新确认。'
    '每次运行会变的内容：作者说明会定期更新的名单或参数写死在需求里，应改成每次运行时提供。'
    '平台做不到：只有作者原文明确要求了 platform_capability“做不到”里的某项（如弹窗、开医嘱时触发、实时抓取、每天自动运行、读取上一次或另一个智能体的结果、联网查文献、上报或写回）才提，并给出替代办法；不要猜作者可能需要什么。'
    '需要病历以外的数据：作者要求用到病历里没有的数据（如医保结算、医师职称）。引用了没给出的内容：提到某张表、某个输出格式，却没有给出。'
    '6. documents：作者点名要依据的资料名称（指南、说明书原文、院内规定等需要上传的文件），逐字摘录；平台自带的药品说明书库、药物相互作用库不算，报告模板、表格模板、结果样例这类格式参照也不算，不要列；没有就留空。'
    '资料有没有上传、能不能检索，以平台查资料库的结果为准：library_documents 是平台事先查到的、需求里点名的资料和状态。'
    'selected 表示作者已选，searchable 表示索引就绪。本次审阅没有读取这些文件正文，不能断言全文或附件已经读到。不要询问已选资料有没有提供。'
    '资料库里没有、或 library_documents 没列到的，平台会在资料一栏提示作者，也不要提 issue 或 question 说它没上传、检索不到。'
    '需求依赖资料里的具体内容时，可以问作者是否完全以它为准，但不要问它在不在。'
    '7. 每条 issue 能直接改的，给出 edit：section 写栏名；op=replace 时 find 从那一栏逐字摘录要换掉的原文（越短越好，但在那一栏里只出现一次），text 写换上去的文字；'
    'op=append 时在那一栏末尾加一句 text。改法拿不准、或要作者自己定口径时 edit 留空。'
    '复制残留的改法：先看需求名称、用途和大部分内容在讲什么，那就是对的一边；和它对不上的少数字样才是残留（例如激素点评里冒出“PPI”）。'
    'edit 只能把残留字样改成和整体一致（如把“PPI（质子泵抑制剂）”改成“糖皮质激素”），绝不能把和整体一致的内容改成残留的内容。'
    '给出 edit 前自查：改完以后这一段和需求名称、用途说的是不是同一件事；不是就说明改反了，换一边改。'
    '8. 每条 issue 和 question 都写 skip_effect：作者先不管的话，结果会怎样，一句大白话。'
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
    '批量跑完自动生成汇总 Word 和明细 Excel；作者可写报告要求，空白用默认汇总。患者或处方抬头由平台提供。'
    '表格或病历技能请根据作者需求起草 batch_report_requirement；要统计的分类最好定义成结果选项列。其他输入留空。'
    '不要自己加“需人工”“待人工判断”选项，平台会统一加；作者自己写了就照抄。'
    '说明里对平台格式的写法（facts、issues、notes、JSON、宿主、台账字段、cells/basis 等）不是作者要的列，'
    '按作者真正要给读者看的内容整理。'
    '整理时还要遵守：'
    '（1）有固定选项的结论（一份材料一个，如合理/不合理、通过/退回）必须做成列，不能写成节。'
    '（2）同一内容只出现一次：不要既做列又做节，不要两张表放同样的内容；输入表格里本来就有的列不用再做成列，平台会把原表的列一起显示。'
    '（3）每一行要写的理由、建议、依据、计算过程都是这张表的列，不要拆出去做节；节只放整段成文的内容。'
    '（4）一行只能是一个处理对象（如“本份材料”“一张处方”“一份病历”），不能是“一个检查项”。作者明确要求结果里逐项写出每个检查项的结论时，'
    '每个检查项做成一列（列名用检查项名，options 用作者给的结论词）；没有这样要求时，检查项只是做事的方法，不做成列，查出的问题写进“存在问题”这类列。'
    '不要做“检查项、结论、理由”这种一个检查项一行的表。'
    '只处理一份材料或一份病历时，材料里的明细（如每种药一行、每个条款一行）也不是处理对象：写成成文的一节（节里可以逐条列出），不要做成表。'
    '（5）汇总报告要求放 batch_report_requirement；导出、正常的只计数、引用原文不是列或节。'
    '（6）结果有哪些项，以“输出要求”一段为准：只有输出要求里要的、或作者在别处明确说“结果/报告里写出”的才做成列或节。'
    '“信息提取”“提取以下信息”“逐一校验以下维度”这类是做事的方法：提取的数据、逐项的判断过程都不做成列；查出的问题写进“存在问题”这类列。'
)


class AssistError(ValueError):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code, self.status = code, status


def _norm(value) -> str:
    return ''.join(str(value or '').split())


def _call(conn, output_model, context, *, user_id, purpose, llm_client=None, error_formatter=None, format_attempts=2,
          retry_exceptions=None, max_attempts=None, accept_parsed_json=False, request_admission=None,
          audit_context=None):
    """Bounded tries on the exact route; subsequent tries see compact format feedback."""
    resolved = sessions._assert_route_stable(conn, {})
    client = llm_client or LLMClient()
    source = dict(source_kind='sandbox', source_id=f'general_authoring:{purpose}_{uuid4().hex}', user_id=user_id)
    source.update(audit_context or {})
    last = None
    for _ in range(format_attempts):
        try:
            output, _ = client.call_structured_exact(task_name=sessions.GENERAL_AUTHORING_TASK, resolved=resolved,
                output_model=output_model, context=deepcopy(context), source_context=source,
                **({'request_admission': lambda payload: request_admission(resolved, payload)}
                   if request_admission is not None else {}),
                **({'max_attempts': max_attempts} if max_attempts is not None else {}))
            return output, None
        except Exception as exc:  # the author's text stays as written; the caller shows "没检查成"
            last = exc
            if accept_parsed_json and isinstance(exc, json.JSONDecodeError):
                # Let the caller's schema distinguish valid JSON from usable output.
                try:
                    parsed = json.loads(exc.doc)
                except json.JSONDecodeError:
                    pass
                else:
                    try:
                        return output_model.model_validate(parsed).model_dump(), None
                    except ValidationError as validation_error:
                        exc = last = validation_error
            logger.warning('%s_failed exception_type=%s', purpose, type(exc).__name__)
            if retry_exceptions is not None and not isinstance(exc, retry_exceptions):
                return None, exc
            context = dict(context, previous_format_error=error_formatter(exc, output_model) if error_formatter else str(exc)[:600], instruction=context['instruction'] +
                '上次提交的结果不符合格式要求（见 previous_format_error），请只按 response_json_schema 的字段重新提交完整结果，不要自创字段。')
    return None, last


def _review_format_error(exc, output_model):
    """Give the exact format location without echoing the author's/model's text."""
    if isinstance(exc, json.JSONDecodeError):
        if exc.msg == 'No JSON object found':
            try:
                json.loads(exc.doc)
            except json.JSONDecodeError as detail:
                exc = detail
        error = dict(error='JSONDecodeError', message=exc.msg, line=exc.lineno,
                     column=exc.colno, position=exc.pos)
    else:
        error = dict(error='ValidationError', errors=[
            dict(type=item['type'], loc=[key for key in item['loc']
                                        if isinstance(key, int) or key in output_model.model_fields])
            for item in exc.errors(include_url=False, include_context=False, include_input=False)[:5]])
    return json.dumps(error, ensure_ascii=False)


# A suggested change names its section by title (as the model saw it) or by key.
SECTION_NAMES = {**{key: key for key, _ in SECTIONS}, **{_norm(title): key for key, title in SECTIONS},
                 **{_norm(title.split('·')[0]): key for key, title in SECTIONS}}
MAX_EDIT_TEXT = 2000


def valid_edit(form, edit) -> dict | None:
    """A suggested change the author can take as shown: its section exists, and a replacement's
    text to find appears exactly once, word for word, in that section. Anything else is advice only."""
    if not isinstance(edit, dict):
        return None
    section = SECTION_NAMES.get(_norm(edit.get('section')))
    op, find, text = edit.get('op'), str(edit.get('find') or ''), str(edit.get('text') or '').strip()
    if section is None or op not in ('replace', 'append') or not text or len(text) > MAX_EDIT_TEXT:
        return None
    if op == 'replace':
        current = getattr(form, section, '') or ''
        at = current.find(find) if find.strip() else -1
        # One starting place only, counting overlapping ones (“aa” in “aaa” starts twice).
        if at < 0 or find == text or current.find(find, at + 1) >= 0:
            return None
    else:
        find = ''
    return dict(section=section, op=op, find=find, text=text)


def _filtered(out, form):
    """Keep only what is grounded in the author's words; never ask about what is already written."""
    text = assemble_body(form)
    body = _norm(text)
    out['job']['object'] = out['job']['object'] if out['job']['object'] in OBJECTS else '其他'
    for key, item in out['written'].items():
        item['verified'] = bool(_norm(item.get('quote'))) and _norm(item['quote']) in body
        if not item['verified']:
            item['quote'] = ''
    issues = []
    discarded = out.setdefault('discarded_items', {})
    out['discarded_source_quotes'] = 0
    for n, issue in enumerate(out['issues']):
        q1, q2 = _norm(issue.get('quote')), _norm(issue.get('quote2'))
        if not q1 or q1 not in body or (issue['kind'] == '前后矛盾' and (not q2 or q2 not in body or q2 == q1)):
            discarded['issues'] = discarded.get('issues', 0) + 1
            out['discarded_source_quotes'] += 1
            continue
        if issue['kind'] == '应由程序计算':
            continue
        issue['kind'] = issue['kind'] if issue['kind'] in ISSUE_KINDS else '其他'
        edit = valid_edit(form, issue.get('edit'))
        proposal = (edit['section'], edit['op'], edit['find'], edit['text']) if edit else (issue.get('suggestion'),)
        issues.append(dict(issue, id=f'issue_{n + 1}', edit=edit,
                           key=item_key('issue', issue['kind'], issue.get('quote'), issue.get('quote2'), *proposal)))
    questions = []
    for n, question in enumerate(out['questions']):
        gap = question['gap'] if question['gap'] in GAPS else '其他'
        if gap in SHAPE_GAPS or (out['written'].get(gap) or {}).get('status') == '写了':
            continue
        # An answer goes at the end of the section the gap belongs to; the suggested sentence is only a start.
        edit = valid_edit(form, dict(section=GAP_SECTION[gap], op='append', text=question.get('suggestion')))
        questions.append(dict(question, gap=gap, id=f'question_{n + 1}', section=GAP_SECTION[gap], edit=edit,
                              key=item_key('question', gap, GAP_SECTION[gap], question.get('question'), question.get('suggestion'))))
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
        files = list_library_files(conn, user_id=user_id, is_admin=is_admin, authoring_bindable_only=True, reference_documents_only=True,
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


TITLE_NOISE = re.compile(r'[《》“”"\'()（）\[\]【】\s]')
# A shorter title (“PPI”, “说明书”) would turn up in almost any requirement without naming that file.
MIN_TITLE_CHARS = 6
LIBRARY_STATUS = {'matched': '资料库已有，可检索', 'not_ready': '资料库已有，尚未完成索引',
                  'ambiguous': '资料库有几份同名，需作者选定', 'missing': '资料库里没有'}


def redact_review_documents(conn, response, *, user_id, is_admin):
    """Recheck cached candidates before a saved review leaves the authoring API."""
    from app.core.database import fetch_all
    from app.core.knowledge_reference_policy import reference_document_where
    from app.services.general_authoring_service import bindable_file_where

    reviews = [response]
    for entry in (response, response.get('draft'), response.get('form'), response.get('current_form')):
        if not isinstance(entry, dict):
            continue
        stored = ((entry.get('assist') or {}).get('review') or {}).get('result')
        if isinstance(stored, dict):
            reviews.append(stored)
    candidates = [c for review in reviews for doc in (review.get('documents') or []) if isinstance(doc, dict)
                  for c in doc.get('candidates', [])]
    ids = list({candidate['file_id'] for candidate in candidates if candidate.get('file_id')})
    if ids:
        where, params = bindable_file_where(user_id=user_id, is_admin=is_admin)
        allowed = {row['file_id'] for row in fetch_all(conn, f"""SELECT DISTINCT f.file_id FROM files f
            JOIN kb_documents d ON d.source_file_id=f.file_id
            WHERE {where} AND {reference_document_where()} AND f.file_id=ANY(%s)""", [*params, ids])}
        for review in reviews:
            if not review.get('documents'):
                continue
            visible = []
            for doc in review['documents']:
                original = doc.get('candidates', [])
                present = [candidate for candidate in original if candidate.get('file_id') in allowed]
                if present or not original:
                    status = doc.get('status')
                    if len(present) == 1 and len(original) > 1:
                        status = 'matched' if present[0].get('searchable') else 'not_ready'
                    visible.append({**doc, 'status': status, 'candidates': present})
            review['documents'] = visible
    return response


def _title_key(name) -> str:
    return TITLE_NOISE.sub('', re.sub(r'\.[A-Za-z0-9]{1,5}$', '', name or ''))


def library_facts(conn, text, *, user_id, is_admin, selected_file_ids=()) -> list[dict]:
    """What the library holds for the documents this text names, looked up before the model reads it,
    so the model never guesses whether something was uploaded. A bindable file is found from the
    library side when its title (or the part before “_作者”) appears in the text, quoted or not;
    a 《quoted》 title found that way is not looked up again."""
    from app.core.database import fetch_all
    from app.services.general_authoring_service import bindable_file_where
    where, params = bindable_file_where(user_id=user_id, is_admin=is_admin)
    from app.core.knowledge_reference_policy import reference_document_where
    rows = fetch_all(conn, f"""
        SELECT f.file_id, f.original_name,
               COALESCE(bool_or(d.is_searchable AND d.index_status = 'success'), false) AS searchable
        FROM files f LEFT JOIN kb_documents d ON d.source_file_id = f.file_id
        WHERE {where} AND {reference_document_where()}
        GROUP BY f.file_id, f.original_name
        """, params)
    body = _title_key(text)
    facts, found = [], set()
    for row in rows:
        key = _title_key(row['original_name'])
        selected = row['file_id'] in selected_file_ids
        if selected or any(len(k) >= MIN_TITLE_CHARS and k in body for k in {key, key.split('_')[0]}):
            found.add(row['file_id'])
            facts.append(dict(name=row['original_name'], status=LIBRARY_STATUS['matched' if row['searchable'] else 'not_ready'],
                              **(dict(selected=True, searchable=row['searchable'], read=False, file_id=row['file_id']) if selected else {})))
    quoted = re.findall(r'《([^》]+)》', text or '')
    for doc in match_documents(conn, quoted, user_id=user_id, is_admin=is_admin):
        if not found & {c['file_id'] for c in doc['candidates']}:
            facts.append(dict(name=doc['name'], status=LIBRARY_STATUS[doc['status']]))
    if set(selected_file_ids) - found:
        facts.append(dict(selected=True, searchable=False, read=False, status="部分已选资料当前不可用"))
    return facts


def rule_package_summary(form):
    """Names and input provenance from the actual package, not inferred from prose."""
    if form.decision is None:
        return None
    rules = form.decision.model_dump(exclude_none=True)
    chapters = {}
    for key in ('inputs', 'calculations', 'checks', 'manual'):
        for node in rules[key]:
            group = node.get('group') or ('需要核对的资料' if key == 'inputs' else
                '哪些情况需要人工判断' if key == 'manual' else '评分办法')
            chapters.setdefault(group, []).append(dict(id=node['id'], label=node['label'], kind=key,
                **({'items': [dict(id=i['id'], label=i['label']) for i in node['items']]} if node.get('items') else {})))
    inputs = [{k: n[k] for k in ('id', 'label', 'group', 'source', 'binding', 'instruction', 'options') if k in n}
              for n in rules['inputs']]
    return dict(title=rules['title'], conclusion={k: rules['conclusion'][k] for k in ('label', 'options')},
        chapters=[dict(label=group, items=items) for group, items in chapters.items()],
        inputs=inputs, user_fields=[n for n in inputs if n['source'] == 'user_field'])


def review_requirement(conn, form, *, user_id, is_admin, llm_client=None) -> dict:
    """One whole-text review of the current form; a model failure returns status=failed, never blocks."""
    text = assemble_body(form)
    started = time.monotonic()
    library = library_facts(conn, text, user_id=user_id, is_admin=is_admin, selected_file_ids=form.basis_file_ids)
    logger.info('requirement_review_library_lookup ms=%d documents=%d', (time.monotonic() - started) * 1000, len(library))
    context = dict(object_type='skill_requirement_review', author_text=text, platform_capability=CAPABILITY,
                   library_documents=[{k: v for k, v in item.items() if k != 'file_id'} for item in library], instruction=REVIEW_INSTRUCTION)
    summary = rule_package_summary(form)
    if summary is not None:
        context['rule_package_summary'] = summary
    out, error = _call(conn, RequirementReviewOutput, context, user_id=user_id, purpose='requirement_review',
                       llm_client=llm_client, error_formatter=_review_format_error, format_attempts=2,
                       retry_exceptions=(json.JSONDecodeError, ValidationError), max_attempts=1, accept_parsed_json=True)
    elapsed = round(time.monotonic() - started, 1)
    if out is None:
        reason = 'output_invalid' if isinstance(error, (json.JSONDecodeError, ValidationError)) else 'model_failed'
        return dict(status='failed', reason=reason, elapsed_s=elapsed)
    if not out['job']['what'].strip():
        out['job']['what'] = form.purpose or form.name
    out = _filtered(out, form)
    if summary is not None:
        out['written']['结论选项'] = dict(status='写了', verified=True,
            quote='、'.join(o['label'] for o in summary['conclusion']['options']))
    out['documents'] = match_documents(conn, out.get('documents') or [], user_id=user_id, is_admin=is_admin,
                                       selected_file_ids=form.basis_file_ids)
    selected = {fact['file_id']: fact for fact in library if fact.get('file_id')}
    seen = set()
    for doc in out['documents']:
        for candidate in doc['candidates']:
            fact = selected.get(candidate['file_id'])
            if fact:
                candidate.update(selected=True, searchable=fact['searchable'])
                seen.add(candidate['file_id'])
    for file_id, fact in selected.items():
        if file_id not in seen:
            out['documents'].append(dict(name=fact['name'], status='matched' if fact['searchable'] else 'not_ready',
                candidates=[dict(file_id=file_id, name=fact['name'], selected=True, searchable=fact['searchable'])]))
    return dict(status='done', elapsed_s=elapsed, **out)


def _single(table) -> bool:
    # The proposal marks a one-object result as “本份材料”; “一份病历” as a row unit means one row per record.
    return any(w in (table.get('row_unit') or '') for w in ('本份', '整份', '本次'))


CONCLUSION_WORDS = re.compile(r'结论|是否|判定|评价|定性|等级|结果|合理')
# A text item that only restates the conclusion (“点评结论”, “总体结论”).
DUPLICATE_CONCLUSION = re.compile(r'^(点评|总体|最终|综合|判断|评价|审核)?结论$')
# A column naming the check itself means the table lists one check per row.
PER_CHECK_COLUMN = re.compile(r'^(检查项|检查维度|维度|方面|检查方面|检查内容|评价项|点评项)$')
PER_CHECK_UNIT = re.compile(r'检查项|维度|方面|评价项|点评项')
PER_CHECK_REASON = re.compile(r'^(理由|说明|原因|依据|判断理由|判定理由)$')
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


def shape_from_definition(definition: dict, *, marked: bool = False, one_object: bool = False) -> tuple[AuthorShape, list[str]]:
    """The author shape a definition proposes, plain notes about what this batch cannot hold, and an
    example value per item for the preview (labelled as an example, never a result).

    marked: a change of an existing shape, where the conclusion is the column carrying the conclusion
    mark (renamed or not), and no other column becomes one by its wording.
    one_object: each run handles one material or one record, so a table listing items inside it is a
    part of the written result, not one row per object.
    """
    notes, used = [], set()
    tables = [t for t in definition.get('tables') or [] if t.get('columns')]
    sections = [s for s in definition.get('sections') or [] if not any(w in s.get('title', '') for w in PLATFORM_WORDS)]
    if one_object:
        # A plain list (no fixed choices, no conclusion) of items inside the one material; the result's own
        # table always carries a conclusion or choices, and stays a table.
        details = [t for t in tables if not _single(t) and not any(c.get('options') or c.get('conclusion') for c in t['columns'])]
        tables = [t for t in tables if t not in details]
        sections = [dict(title=t.get('title') or t.get('row_unit') or '明细', example='；'.join(
            f"{c['name']}：{c['example']}" for c in t['columns'] if c.get('name') and c.get('example'))) for t in details] + sections
    if len(tables) > 1:
        notes.append('助手按描述排出了不止一张表，这里先按第一张出结果；其余的可以用一句话合并进来。')
    columns = [c for c in (tables[0]['columns'] if tables else []) if not any(w in c.get('name', '') for w in PLATFORM_WORDS)]

    def clean(options):
        return [o for o in dict.fromkeys(str(x).strip() for x in options or []) if o and o not in RESERVED and '人工' not in o][:30]

    table = tables[0] if tables else {}
    if (not marked and any(PER_CHECK_COLUMN.match(c.get('name', '')) for c in columns)
            and any(clean(c.get('options')) and not c.get('multi') and CONCLUSION_WORDS.search(c.get('name', ''))
                    and not PER_CHECK_COLUMN.match(c.get('name', '')) for c in columns)
            and (_single(table) or PER_CHECK_UNIT.search(table.get('row_unit') or ''))):
        # A first layout listing one check per row (check, verdict, reason) cannot be one object per row:
        # the verdict stays the conclusion, the per-check lines become one cited item of problems.
        columns = [c for c in columns if not PER_CHECK_COLUMN.match(c.get('name', ''))
                   and not (not c.get('options') and PER_CHECK_REASON.match(c.get('name', '')))]
        if not any(CITED_WORDS.search(c.get('name', '')) for c in columns):
            columns.append(dict(name='存在问题', options=[], multi=False, example=''))

    conclusion = None
    for c in columns:
        if marked and not c.get('conclusion'):
            continue
        # A column naming the checks themselves lists them; it is never the conclusion.
        if (clean(c.get('options')) and not c.get('multi') and not PER_CHECK_COLUMN.match(c.get('name', ''))
                and (marked or CONCLUSION_WORDS.search(c.get('name', '')))):
            conclusion = dict(label=c['name'][:40], options=clean(c['options'])[:12])
            columns = [x for x in columns if x is not c]
            break
    if conclusion:
        # The conclusion is already the shape's own; an item that only repeats it would say it twice.
        columns = [c for c in columns if not DUPLICATE_CONCLUSION.match(_norm(c.get('name')))]
        sections = [x for x in sections if not DUPLICATE_CONCLUSION.match(_norm(x.get('title')))]
    fields = []
    for c in columns:
        options = clean(c.get('options'))
        kind = 'choice' if options else ('cited_text' if CITED_WORDS.search(c.get('name', '')) else 'text')
        fields.append(dict(key=_key(len(fields) + 1, used), label=c['name'][:40], type=kind, options=options if options else [],
                           multi=bool(c.get('multi')) and bool(options)))
    single = bool(tables) and _single(tables[0])
    if sections and (single or not tables):
        parts = [dict(key=f['key'], title=f['label'], cited=f['type'] != 'text') for f in fields]
        for s in sections:
            parts.append(dict(key=_key(len(used) + 1, used), title=s['title'][:40], cited=True))
        shape = dict(kind='sections', conclusion=conclusion, sections=parts[:20])
    else:
        if sections:
            notes.append('一次处理很多份时结果是一行一份，描述里成段的内容已改成表格的列。')
        for s in sections:
            fields.append(dict(key=_key(len(used) + 1, used), label=s['title'][:40], type='cited_text'))
        shape = dict(kind='row', conclusion=conclusion, fields=fields[:20])
    try:
        return AuthorShape.model_validate(shape), notes
    except ValidationError as exc:
        raise AssistError('shape_proposal_invalid', 422) from exc


def propose_shape(conn, form, *, user_id, change_request=None, base=None, llm_client=None) -> dict:
    """Draft the result shape from the author's description, or change the shape the author is looking at
    (base) by one sentence."""
    # The result's items come from what the author asked the result to hold; the rest of the description
    # (what to extract, which aspects to check, the steps) is how the work is done, read only as background.
    instruction = DEFINITION_INSTRUCTION + (
        '结果的项只从 output_requirement（作者写的“输出要求”）里来；author_text 是整篇说明，只用来理解背景和用词，'
        '其中要提取的信息、要校验的维度、处理步骤都不是结果的项。' if form.output.strip() else '')
    context = dict(object_type='output_definition', author_text=assemble_body(form), instruction=instruction,
                   **({'output_requirement': form.output} if form.output.strip() else {}))
    if change_request:
        context.update(previous_definition=definition_from_shape(base) if base else {}, author_change_request=change_request,
                       instruction=instruction + '作者看了 previous_definition 后提出 author_change_request。'
                       '只按这句话修改，其余表、列、节保持不变，返回完整定义。'
                       'previous_definition 里 conclusion=true 的列是结论：改名、改选项时保持 true；作者没要求就不要把别的列标成结论，也不要去掉这个标记。')
    started = time.monotonic()
    out, error = _call(conn, OutputDefinitionDraft, context, user_id=user_id, purpose='output_definition',
                       llm_client=llm_client)
    if out is None or not (out.get('tables') or out.get('sections')):
        return dict(status='failed', reason='model_failed' if out is None else 'empty_definition',
                    elapsed_s=round(time.monotonic() - started, 1))
    shape, notes = shape_from_definition(out, marked=bool(change_request and base),
                                                   one_object=form.processing in ('material', 'encounter'))
    # A material answer/extraction without an overall judgement is a delivery,
    # not a checklist. Every requested answer belongs in the result.
    if form.processing == 'material' and shape.conclusion is None:
        shape = shape.model_copy(update={'show': 'all'})
    if change_request and base:
        shape = _keep_author_choices(shape, base)
    return dict(status='done', elapsed_s=round(time.monotonic() - started, 1), shape=shape.model_dump(),
                batch_report_requirement=str(out.get('batch_report_requirement') or '') if form.processing in ('table', 'encounter') else '',
                notes=notes)


def _current_form(conn, *, form_draft_id, expected_revision, user_id):
    from app.schemas.authoring_form import AuthoringFormInput, parse_form
    from app.services import authoring_form_service as forms
    current = forms._owned(conn, form_draft_id, user_id)
    forms.require_independent_entry(conn, current, current['form_json'])
    if current['revision'] != expected_revision:
        raise forms.AuthoringFormError('form_revision_conflict', 409)
    form = parse_form(current['form_json'])
    if not isinstance(form, AuthoringFormInput):
        raise forms.AuthoringFormError('form_assist_ability_only', 409)
    return form


def review_form(conn, *, form_draft_id, expected_revision, user_id, is_admin=False, llm_client=None):
    from app.services import authoring_assist_store as store
    form = _current_form(conn, form_draft_id=form_draft_id, expected_revision=expected_revision, user_id=user_id)
    from app.services.authoring_form_service import reject_question_form
    reject_question_form({'form_json': form.model_dump()})
    result = dict(review_requirement(conn, form, user_id=user_id, is_admin=is_admin, llm_client=llm_client),
                  revision=expected_revision)
    # Kept beside the draft, so a reload, another device or a later visit sees the same look.
    assist = store.save_review(conn, form_draft_id=form_draft_id, user_id=user_id, revision=expected_revision, review=result)
    return dict(result, assist=assist)


def propose_form_shape(conn, *, form_draft_id, expected_revision, user_id, change_request=None, shape=None,
                       is_admin=False, llm_client=None):
    """shape is what the author is editing now; without it a change starts from the saved shape."""
    form = _current_form(conn, form_draft_id=form_draft_id, expected_revision=expected_revision, user_id=user_id)
    from app.services.authoring_form_service import reject_question_form
    reject_question_form({'form_json': form.model_dump()})
    try:
        base = AuthorShape.model_validate(shape) if shape is not None else form.author_shape
    except ValidationError as exc:
        raise AssistError('author_shape_invalid', 422) from exc
    result = dict(propose_shape(conn, form, user_id=user_id, change_request=change_request, base=base,
                                llm_client=llm_client), revision=expected_revision)
    if result['status'] == 'done':
        from app.services import authoring_assist_store as store
        # The latest layout is kept beside the draft, so step ③ reopens on it instead of asking again.
        result['assist'] = store.save_shape_proposal(conn, form_draft_id=form_draft_id, user_id=user_id,
                                                     revision=expected_revision, proposal=result)
    return result


def confirm_form_shape(conn, *, form_draft_id, expected_revision, shape, user_id, is_admin=False, group_confirmation=None, _workspace=False):
    """Save the shape the author confirmed, bound to the current output text; a new revision."""
    from app.schemas.author_shape import ShapeConfirmation, output_hash, shape_hash
    from app.services import authoring_form_service as forms
    row = forms._owned(conn, form_draft_id, user_id)
    if forms.is_question_form(row):
        return forms.confirm_question_shape(conn, form_draft_id=form_draft_id, expected_revision=expected_revision,
            shape=shape, user_id=user_id, is_admin=is_admin, group_confirmation=group_confirmation)
    forms.require_writing_entry(conn, row, row['form_json'], internal=_workspace)
    form = _current_form(conn, form_draft_id=form_draft_id, expected_revision=expected_revision, user_id=user_id)
    shape = AuthorShape.model_validate(shape)
    from app.services.authoring_writing import require_writing_form
    form = type(form).model_validate({**form.model_dump(), 'author_shape': shape.model_dump()})
    require_writing_form(form, require_confirmation=False)
    receipt = ShapeConfirmation(shape_hash=shape_hash(shape), output_hash=output_hash(form.output, form.batch_report,
        writing_source_priorities=form.writing_section_source_priorities))
    confirmed = form.model_copy(update=dict(author_shape_confirmation=receipt))
    return forms.update_form(conn, form_draft_id=form_draft_id, expected_revision=expected_revision, form=confirmed,
                             user_id=user_id, is_admin=is_admin, _shape_confirmation=receipt, _workspace=_workspace)
